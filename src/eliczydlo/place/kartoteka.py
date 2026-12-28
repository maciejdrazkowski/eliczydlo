"""Kartoteka płacowa: osoby zgłaszane przez płatnika i ich umowy.

Tabele z migracji 0073: `umowa_placowa`, `zakres_skladek_umowy` i
`stopa_wypadkowa_platnika`. Moduł zapisuje i czyta wiersze oraz trzyma
reguły, które muszą być prawdziwe niezależnie od drogi wejścia: kod tytułu
z rodzajem umowy, zakres składek z tytułem i oświadczeniem, rozłączność umów
jednej osoby. Odmowę z komunikatem wydaje `uslugi.place` przed pierwszym
zapisem, także przy korekcie i zakończeniu.

Odczyty zwracają wiersze po pozycji (bez zmiany `conn.row_factory`), bo
część wołających czyta to samo połączenie jako krotki.
"""

from __future__ import annotations

import calendar
import math
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.place import obliczenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.ubezpieczenie import maskuj_pesel
from eliczydlo.zus.kedu import pesel_ma_poprawna_cyfre_kontrolna

RODZAJE_UMOWY: tuple[str, ...] = ("umowa_o_prace", "umowa_zlecenia", "powolanie", "umowa_o_dzielo")
#: `tworca`: KUP 50% z praw autorskich (art. 22 ust. 9 pkt 3) z resztą według rodzaju umowy.
KUP_ZNANE: tuple[str, ...] = ("podstawowe", "podwyzszone", "procent20", "tworca", "brak")
PPK_ZNANE: tuple[str, ...] = ("nie_uczestniczy", "uczestniczy")
#: Zwolnienia z art. 21 ust. 1 pkt 152–154 ustawy o PIT, które płatnik stosuje po oświadczeniu pracownika.
ZWOLNIENIA_ART21: tuple[str, ...] = ("powrot_152", "rodzina_153", "emeryt_154")
SKLADKI: tuple[str, ...] = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")
OSWIADCZENIA_INNEGO_TYTULU: tuple[str, ...] = ("student_do_26", "zbieg_z_etatem")

#: Kod tytułu każdego rodzaju odpłatnej umowy: postać kanoniczna, sześć cyfr,
#: sufiks `00` (bez prawa do emerytury i bez stopnia niepełnosprawności).
KOD_UMOWY_O_PRACE = "011000"
KOD_ZLECENIA = "041100"
KOD_POWOLANIA_Z_WYNAGRODZENIEM = "225000"

#: Pary rodzajów, które wolno mieć naraz u tego płatnika. Pracownik bywa też
#: członkiem zarządu z wynagrodzeniem (kod 22 50), więc to nie jest nakładanie.
#: Każda inna para nachodząca to odmowa. Wyzwalacz w migracji 0073 ma tę samą listę.
PARY_DOPUSZCZALNE_NAKLADANIE: frozenset[frozenset[str]] = frozenset(
    {frozenset({"umowa_o_prace", "powolanie"})}
)


_KONIEC_SWIATA = "9999-12-31"
_OKRES = re.compile(r"[0-9]{4}-[0-9]{2}")
_STOPA = re.compile(r"[0-9]{1,2}(\.[0-9]{1,2})?")
#: Przesunięcie miesiąca w PESEL dla stulecia urodzenia (miesiąc + przesunięcie).
_PRZESUNIECIE_STULECIA: tuple[tuple[int, int], ...] = (
    (1800, 80),
    (1900, 0),
    (2000, 20),
    (2100, 40),
    (2200, 60),
)

_SQL_UMOWY = (
    "SELECT u.id, u.ubezpieczony_id, p.imie, p.nazwisko, p.pesel, u.rodzaj, "
    "u.obowiazuje_od, u.obowiazuje_do, u.wynagradzany, u.kod_tytulu, u.kup, "
    "u.pit2, u.ppk, u.oswiadczenie_innego_tytulu, u.oswiadczenie_data, "
    "u.zarzad_inny_platnik, u.wymiar_etatu, u.pit2_platnikow, u.wniosek_31c, u.ppk_rezygnacja, "
    "z.rodzaj, z.data_oswiadczenia, z.rok_od, z.dzieci, u.dzielo_na_rzecz_pracodawcy, "
    "u.naleznosc_umowy, u.naleznosc_nieokreslona, u.zwolnienie_fp, u.zwolnienie_fp_data "
    "FROM umowa_placowa AS u JOIN ubezpieczony AS p ON p.id = u.ubezpieczony_id "
    "LEFT JOIN umowa_zwolnienie_art21 AS z ON z.umowa_placowa_id = u.id "
)
_SQL_KOLEJNOSC_UMOW = " ORDER BY p.nazwisko, p.imie, u.obowiazuje_od, u.id"


@dataclass(frozen=True)
class UmowaPlacowa:
    """Wiersz kartoteki bez pełnego PESEL-u: GUI i web dostają tylko
    `pesel_zamaskowany`."""

    id: int
    ubezpieczony_id: int
    imie: str
    nazwisko: str
    pesel_zamaskowany: str
    rodzaj: str
    obowiazuje_od: date
    obowiazuje_do: date | None
    wynagradzany: bool
    kod_tytulu: str | None
    kup: str
    pit2: bool
    ppk: str
    oswiadczenie: str | None
    oswiadczenie_data: date | None
    zarzad_inny_platnik: bool | None
    #: Wymiar etatu jako „licznik/mianownik” (np. „1/2”); `None` tylko dla wierszy sprzed migracji 0104
    #: i dla umów innych niż o pracę.
    wymiar_etatu: str | None
    #: Data deklaracji rezygnacji z PPK (art. 23 ust. 2 ustawy o PPK); `None`, gdy jej nie ma.
    ppk_rezygnacja: date | None
    zakres: tuple[str, ...]
    #: Ilu płatników obejmuje oświadczenie PIT-2 (art. 31b ust. 3): 1, 2 albo 3.
    pit2_platnikow: int = 1
    #: Wniosek o niepobieranie zaliczek (art. 31c ust. 1) w tym roku.
    wniosek_31c: bool = False
    #: Zwolnienie z art. 21 ust. 1 pkt 152–154 z oświadczenia pracownika; `None`, gdy go nie ma.
    zwolnienie_art21: str | None = None
    zwolnienie_data: date | None = None
    #: Pierwszy rok czterech lat z pkt 152 (tylko dla `powrot_152`).
    zwolnienie_rok_od: int | None = None
    #: Liczba dzieci z pkt 153 (tylko dla `rodzina_153`).
    zwolnienie_dzieci: int | None = None
    #: Dzieło wykonywane na rzecz własnego pracodawcy (art. 8 ust. 2a); `None` przy innym rodzaju
    #: i przy dziele bez odpowiedzi sprzed migracji 0219.
    dzielo_na_rzecz_pracodawcy: bool | None = None
    #: Kwota należności określona w umowie zlecenia, dzieła albo powołania, od której zależy ryczałt 12 % (art. 30
    #: ust. 1 pkt 5a ustawy o PIT). `None` przy odpowiedzi „nieokreślona” i przy braku odpowiedzi.
    naleznosc_umowy: Decimal | None = None
    #: Odpowiedź „w umowie kwota nie jest określona”. Razem z `naleznosc_umowy` równe `None`: brak odpowiedzi.
    naleznosc_nieokreslona: bool = False
    #: Zwolnienie umowy o pracę z FP i FGŚP (`ZWOLNIENIA_FP` w `obliczenia`); `None`, gdy go nie ma.
    zwolnienie_fp: str | None = None
    #: Zdarzenie, od którego liczy się okres zwolnienia: powrót z urlopu albo zawarcie umowy o pracę.
    zwolnienie_fp_data: date | None = None


@dataclass(frozen=True)
class StopaWypadkowa:
    """Stopa w procentach jako tekst (`'1.67'`): liczbę dziesiętną zamienia
    warstwa liczenia, nie kartoteka i nie ekran."""

    id: int
    obowiazuje_od: date
    obowiazuje_do: date | None
    stopa: str
    podstawa: str


def ppk_mozliwy(rodzaj: str, zakres: tuple[str, ...]) -> bool:
    """Czy umowa może mieć PPK: pracownik (umowa o pracę) albo zleceniobiorca podlegający obowiązkowo
    emerytalnemu i rentowym (ustawa o PPK, art. 2 ust. 1 pkt 18 lit. d). Dzieło, powołanie i student do 26 lat
    do PPK nie należą, bo nie podlegają tym składkom."""
    return rodzaj == "umowa_o_prace" or (
        rodzaj == "umowa_zlecenia" and "emerytalne" in zakres and "rentowe" in zakres
    )


def kod_tytulu_dla(rodzaj: str, *, wynagradzany: bool, oswiadczenie: str | None = None) -> str | None:
    """Kod tytułu, jaki niesie rodzaj umowy. `None` dla nieodpłatnego powołania, dla umowy o dzieło
    i dla zlecenia studenta do 26 lat: taka osoba nie podlega składkom u tego płatnika, więc nie ma tytułu."""
    if rodzaj == "umowa_o_prace":
        return KOD_UMOWY_O_PRACE
    if rodzaj == "umowa_zlecenia":
        # Student do 26 lat (art. 6 ust. 4 u.s.u.s.) nie podlega ubezpieczeniom z tytułu zlecenia, a zdrowotne
        # z art. 66 ust. 1 pkt 1 lit. e u.ś.o.z. wymaga warunków do ubezpieczeń społecznych. Kod zostaje pusty.
        return None if oswiadczenie == "student_do_26" else KOD_ZLECENIA
    if rodzaj == "powolanie":
        return KOD_POWOLANIA_Z_WYNAGRODZENIEM if wynagradzany else None
    if rodzaj == "umowa_o_dzielo":
        # Umowa o dzieło nie jest tytułem ubezpieczenia (art. 6 ust. 1 u.s.u.s. jej nie wymienia). Dzieło z własnym
        # pracodawcą (art. 8 ust. 2a) traktuje się jak zatrudnienie, a takie umowy usługa odmawia przy zapisie.
        return None
    raise NieprawidloweDaneError(f"Rodzaj umowy „{rodzaj}” jest nieznany.", kod="place.rodzaj")


def zakres_skladek_dla(
    rodzaj: str,
    *,
    wynagradzany: bool,
    dobrowolne_chorobowe: bool,
    oswiadczenie: str | None = None,
) -> tuple[str, ...]:
    """Składki, od których płatnik liczy i zgłasza tę osobę.

    Pracownik podlega wszystkim pięciu (chorobowe jest obowiązkowe). Zleceniobiorca
    bez oświadczenia ma cztery obowiązkowe: emerytalne, rentowe, wypadkowe (art. 12
    ust. 1 u.s.u.s.) i zdrowotne; chorobowe zależy od oświadczenia (art. 6 ust. 1 pkt 4
    u.s.u.s.). Student do 26 lat (art. 6 ust. 4) nie podlega emerytalnemu, rentowemu ani wypadkowemu
    (art. 12 ust. 1), a zdrowotne przepada razem z nim, bo art. 66 ust. 1 pkt 1 lit. e ustawy o świadczeniach
    wymaga warunków do ubezpieczeń społecznych: zakres pusty, bez kodu tytułu i bez zgłoszenia. Powołanie
    z wynagrodzeniem podlega tylko zdrowotnemu: art. 66 ust. 1 pkt 35a ustawy o świadczeniach
    opieki zdrowotnej (t.j. Dz.U. 2025 poz. 1461). Ustawa o systemie ubezpieczeń społecznych
    (t.j. Dz.U. 2026 poz. 1474) nie wymienia członka zarządu w art. 6 ust. 1 ani w art. 8."""
    if rodzaj == "umowa_o_prace":
        return SKLADKI
    if rodzaj == "umowa_zlecenia":
        # Zbieg z etatem (art. 9 ust. 1a u.s.u.s.) zostawia zlecenie tylko przy zdrowotnej, o ile
        # podstawa z etatu za miesiąc nie jest niższa od minimalnego wynagrodzenia. Ten warunek
        # sprawdza się w każdej pozycji listy, a nie w zakresie umowy.
        if oswiadczenie == "student_do_26":
            return ()
        if oswiadczenie == "zbieg_z_etatem":
            return ("zdrowotne",)
        bazowy = ("emerytalne", "rentowe", "wypadkowe", "zdrowotne")
        return (*bazowy, "chorobowe") if dobrowolne_chorobowe else bazowy
    if rodzaj == "powolanie" and wynagradzany:
        return ("zdrowotne",)
    return ()


def kup_dozwolone(rodzaj: str, *, wynagradzany: bool) -> tuple[str, ...]:
    """Koszty uzyskania przychodu, jakie wolno wpisać do umowy danego rodzaju.

    Członek zarządu z wynagrodzeniem ma koszty z art. 22 ust. 9 pkt 5 ustawy o PIT,
    czyli kwotę z ust. 2 pkt 1 (250 zł miesięcznie). Ustawa nie odsyła tu do ust. 2 pkt 3
    (300 zł dla dojazdu do zakładu pracy), więc 300 zł i brak kosztów nie wchodzą w grę:
    koszty są z mocy ustawy, a nie z wyboru płatnika.
    """
    if rodzaj == "umowa_o_prace":
        return ("podstawowe", "podwyzszone", "tworca")
    if rodzaj == "umowa_zlecenia":
        return ("procent20", "brak", "tworca")
    if rodzaj == "umowa_o_dzielo":
        # Dzieło: 20% (art. 22 ust. 9 pkt 4) albo 50% z praw autorskich (pkt 3), bez KUP stałego.
        return ("procent20", "tworca")
    if rodzaj == "powolanie" and wynagradzany:
        return ("podstawowe",)
    return ("brak",)


def granice_miesiaca(okres: str) -> tuple[date, date]:
    """Pierwszy i ostatni dzień miesiąca z okresu w postaci RRRR-MM."""
    if not _OKRES.fullmatch(okres):
        raise NieprawidloweDaneError(f"Okres {okres!r} nie ma postaci RRRR-MM.", kod="place.okres")
    rok, miesiac = int(okres[:4]), int(okres[5:])
    if not 1 <= miesiac <= 12:
        raise NieprawidloweDaneError(f"Okres {okres!r}: miesiąc spoza 01–12.", kod="place.okres")
    ostatni = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, 1), date(rok, miesiac, ostatni)


def data_urodzenia_z_pesel(pesel: str) -> date:
    """Data urodzenia zakodowana w jedenastocyfrowym PESEL-u.

    Suma kontrolna nie sprawdza daty, więc ta funkcja odmawia, gdy miesiąc
    nie mieści się w żadnym stuleciu albo dzień nie istnieje w tym miesiącu."""
    rok_dwucyfrowy, miesiac_kodowany, dzien = int(pesel[0:2]), int(pesel[2:4]), int(pesel[4:6])
    for stulecie, przesuniecie in _PRZESUNIECIE_STULECIA:
        miesiac = miesiac_kodowany - przesuniecie
        if 1 <= miesiac <= 12:
            rok = stulecie + rok_dwucyfrowy
            if not 1 <= dzien <= calendar.monthrange(rok, miesiac)[1]:
                raise NieprawidloweDaneError(
                    "PESEL ma dzień urodzenia, którego nie ma w tym miesiącu.", kod="place.pesel"
                )
            return date(rok, miesiac, dzien)
    raise NieprawidloweDaneError(
        "PESEL ma miesiąc urodzenia spoza zakresu (01–12 z przesunięciem stulecia).",
        kod="place.pesel",
    )


def dzien_konca_wieku_studenta(pesel: str, na_dzien: date) -> date:
    """Dzień 26. urodzin osoby z PESEL-u: od niego student nie jest wyjęty.

    Wiek z rejestru czyta się na `na_dzien` (początek umowy), a nie na datę urodzenia: przepis może
    wejść później niż urodzenie osoby. Dla urodzonej 29 lutego w roku bez tego dnia odmowa: program nie zgaduje,
    którego dnia wypada granica."""
    urodzony = data_urodzenia_z_pesel(pesel)
    try:
        wiek = int(rejestr_regul.wartosc(rejestr_regul.STUDENT_WIEK_DO_UKONCZENIA, na_dzien))
        return urodzony.replace(year=urodzony.year + wiek)
    except ValueError as blad:
        raise NieprawidloweDaneError(
            "Data 26. urodzin tej osoby nie istnieje w tym roku (urodzona 29 lutego). "
            "Program nie zgaduje dnia granicy.",
            kod="place.oswiadczenie",
        ) from blad


def sprawdz_pesel(pesel: str) -> str:
    """PESEL oczyszczony ze spacji i myślników, albo odmowa. Komunikat nie
    zawiera numeru: to dana osobowa, a komunikat idzie na stronę."""
    oczyszczony = pesel.replace(" ", "").replace("-", "")
    if len(oczyszczony) != 11 or not (oczyszczony.isascii() and oczyszczony.isdigit()):
        raise NieprawidloweDaneError("PESEL nie ma kształtu jedenastu cyfr.", kod="place.pesel")
    if not pesel_ma_poprawna_cyfre_kontrolna(oczyszczony):
        raise NieprawidloweDaneError("PESEL ma błędną cyfrę kontrolną.", kod="place.pesel")
    data_urodzenia_z_pesel(oczyszczony)
    return oczyszczony


def normalizuj_stope(tekst: str, *, najmniejsza: Decimal, najwieksza: Decimal) -> str:
    """`'1,67'` -> `'1.67'`. Odmowa dla wszystkiego, co nie jest procentem
    z najwyżej dwoma miejscami po przecinku i spoza zakresu z rejestru (w procentach)."""
    kanoniczna = tekst.strip().replace(",", ".")
    if not _STOPA.fullmatch(kanoniczna) or not najmniejsza <= Decimal(kanoniczna) <= najwieksza:
        raise NieprawidloweDaneError(
            f"Stopa wypadkowa „{tekst}” nie jest procentem z zakresu od {najmniejsza} do {najwieksza} % "
            "(art. 22 ust. 1 pkt 4 ustawy o systemie ubezpieczeń społecznych, np. 1,67).",
            kod="place.stopa",
        )
    return kanoniczna


_WYMIAR = re.compile(r"\s*([0-9]{1,3})\s*/\s*([0-9]{1,3})\s*")


def normalizuj_wymiar(tekst: str) -> str:
    """`'2/4'` -> `'1/2'`: wymiar etatu jako ułamek zredukowany, w postaci „licznik/mianownik”.

    Odmowa dla wszystkiego, co nie jest ułamkiem z zakresem (0, 1]: program nie zna etatu
    większego niż pełny, a zero etatu nie ma wynagrodzenia z art. 45 ust. 1."""
    dopasowanie = _WYMIAR.fullmatch(tekst)
    if dopasowanie is None:
        raise NieprawidloweDaneError(
            f"Wymiar etatu „{tekst}” nie jest ułamkiem licznik/mianownik (np. 1/1 albo 1/2).",
            kod="place.wymiar",
        )
    licznik, mianownik = int(dopasowanie[1]), int(dopasowanie[2])
    if mianownik == 0 or not 0 < licznik <= mianownik:
        raise NieprawidloweDaneError(
            f"Wymiar etatu „{tekst}” jest poza zakresem (0, 1]: licznik musi być dodatni i nie większy niż mianownik.",
            kod="place.wymiar",
        )
    nod = math.gcd(licznik, mianownik)
    return f"{licznik // nod}/{mianownik // nod}"


def _zakres(conn: sqlite3.Connection, umowa_id: int) -> tuple[str, ...]:
    wiersze = conn.execute(
        "SELECT skladka FROM zakres_skladek_umowy WHERE umowa_placowa_id = ? ORDER BY skladka",
        (umowa_id,),
    ).fetchall()
    return tuple(w[0] for w in wiersze)


def _z_wiersza(conn: sqlite3.Connection, w: tuple) -> UmowaPlacowa:
    umowa_id = int(w[0])
    return UmowaPlacowa(
        id=umowa_id,
        ubezpieczony_id=int(w[1]),
        imie=w[2],
        nazwisko=w[3],
        pesel_zamaskowany=maskuj_pesel(w[4]),
        rodzaj=w[5],
        obowiazuje_od=date.fromisoformat(w[6]),
        obowiazuje_do=None if w[7] is None else date.fromisoformat(w[7]),
        wynagradzany=bool(w[8]),
        kod_tytulu=w[9],
        kup=w[10],
        pit2=bool(w[11]),
        ppk=w[12],
        oswiadczenie=w[13],
        oswiadczenie_data=None if w[14] is None else date.fromisoformat(w[14]),
        zarzad_inny_platnik=None if w[15] is None else bool(w[15]),
        wymiar_etatu=w[16],
        ppk_rezygnacja=None if w[19] is None else date.fromisoformat(w[19]),
        zakres=_zakres(conn, umowa_id),
        pit2_platnikow=int(w[17]),
        wniosek_31c=bool(w[18]),
        zwolnienie_art21=w[20],
        zwolnienie_data=None if w[21] is None else date.fromisoformat(w[21]),
        zwolnienie_rok_od=None if w[22] is None else int(w[22]),
        zwolnienie_dzieci=None if w[23] is None else int(w[23]),
        dzielo_na_rzecz_pracodawcy=None if w[24] is None else bool(w[24]),
        naleznosc_umowy=None if w[25] is None else Decimal(w[25]),
        naleznosc_nieokreslona=bool(w[26]),
        zwolnienie_fp=w[27],
        zwolnienie_fp_data=None if w[28] is None else date.fromisoformat(w[28]),
    )


def znajdz_osobe(conn: sqlite3.Connection, pesel: str) -> tuple[int, str, str, str] | None:
    """`(id, imie, nazwisko, rola)` osoby o tym PESEL-u albo `None`."""
    wiersz = conn.execute(
        "SELECT id, imie, nazwisko, rola FROM ubezpieczony WHERE pesel = ?", (pesel,)
    ).fetchone()
    return None if wiersz is None else (int(wiersz[0]), wiersz[1], wiersz[2], wiersz[3])


#: Prawo do emerytury lub renty w kodzie tytułu (zał. nr 24 cz. I pkt 2 DU 2026 poz. 518).
PRAWO_EMERYTURY_RENTY: tuple[str, ...] = ("0", "1", "2")
#: Stopień niepełnosprawności w kodzie tytułu (zał. nr 24 cz. I pkt 3 DU 2026 poz. 518).
STOPNIE_NIEPELNOSPRAWNOSCI: tuple[str, ...] = ("0", "1", "2", "3", "4")


def status_osoby(conn: sqlite3.Connection, ubezpieczony_id: int, miesiac: str) -> tuple[str, str]:
    """`(prawo emerytury lub renty, stopień niepełnosprawności)` obowiązujące w miesiącu `miesiac` (RRRR-MM):
    wpis z najpóźniejszą datą od nie późniejszą niż pierwszy dzień miesiąca (migracja 0302).
    Osoba bez żadnego wpisu historii ma status z karty, jak przed wprowadzeniem historii. Gdy wpisy są, ale żaden
    nie obowiązuje w tym miesiącu, odmowa: karta trzyma najnowszy status, więc nie wolno jej podać za wcześniejszy miesiąc."""
    wiersz = conn.execute(
        "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony_status_historia "
        "WHERE ubezpieczony_id = ? AND od_dnia <= ? ORDER BY od_dnia DESC LIMIT 1",
        (ubezpieczony_id, f"{miesiac}-01"),
    ).fetchone()
    if wiersz is None:
        ma_historie = conn.execute(
            "SELECT 1 FROM ubezpieczony_status_historia WHERE ubezpieczony_id = ? LIMIT 1", (ubezpieczony_id,)
        ).fetchone()
        if ma_historie is not None:
            raise NieprawidloweDaneError(
                f"Status osoby za {miesiac} nie jest znany: najwcześniejszy wpis obowiązuje później. Program nie zgaduje "
                "statusu sprzed pierwszego wpisu.",
                kod="place.status",
            )
        wiersz = conn.execute(
            "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony WHERE id = ?",
            (ubezpieczony_id,),
        ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError("Nie ma takiej osoby w kartotece.", kod="place.osoba")
    return str(wiersz[0]), str(wiersz[1])


def kod_tytulu_dla_osoby(conn: sqlite3.Connection, ubezpieczony_id: int, kod: str, miesiac: str) -> str:
    """Kod tytułu z DRA, RCA, ZUA i ZWUA: pierwsze cztery znaki (podmiot) z kodu umowy, a piąty i szósty
    to status osoby obowiązujący w miesiącu, którego dotyczy pozycja (prawo do emerytury lub renty, stopień
    niepełnosprawności). Kod umowy niesie 0 0, więc bez zmiany statusu nic się nie zmienia.
    Zakres składek z tego się nie wylicza: status tylko opisuje osobę w dokumencie."""
    prawo, stopien = status_osoby(conn, ubezpieczony_id, miesiac)
    return kod[:4] + prawo + stopien


def ustaw_status_osoby(
    conn: sqlite3.Connection, ubezpieczony_id: int, *, prawo: str, stopien: str, od_dnia: date
) -> None:
    """Wpis statusu od `od_dnia` (pierwszego dnia miesiąca). Ponowny wpis na ten dzień zastępuje poprzedni.
    Karta osoby (`ubezpieczony`) dostaje najnowszy wpis: ten sam status, co wpisany ostatnio, z dowolną datą od."""
    conn.execute(
        "INSERT INTO ubezpieczony_status_historia "
        "(ubezpieczony_id, od_dnia, prawo_emerytury_renty, stopien_niepelnosprawnosci) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (ubezpieczony_id, od_dnia) DO UPDATE SET "
        "prawo_emerytury_renty = excluded.prawo_emerytury_renty, "
        "stopien_niepelnosprawnosci = excluded.stopien_niepelnosprawnosci",
        (ubezpieczony_id, od_dnia.isoformat(), prawo, stopien),
    )
    najnowszy = conn.execute(
        "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony_status_historia "
        "WHERE ubezpieczony_id = ? ORDER BY od_dnia DESC LIMIT 1",
        (ubezpieczony_id,),
    ).fetchone()
    conn.execute(
        "UPDATE ubezpieczony SET prawo_emerytury_renty = ?, stopien_niepelnosprawnosci = ? WHERE id = ?",
        (najnowszy[0], najnowszy[1], ubezpieczony_id),
    )


#: Kolumny danych do zgłoszenia ZUA i ZZA z migracji 0249, w kolejności odczytu i zapisu.
KOLUMNY_DANYCH_ZGLOSZENIA: tuple[str, ...] = (
    "nazwisko_rodowe",
    "obywatelstwo",
    "kod_zawodu",
    "kod_oddzialu_nfz",
    "zameldowanie_kod",
    "zameldowanie_miejscowosc",
    "zameldowanie_gmina",
    "zameldowanie_ulica",
    "zameldowanie_dom",
    "zameldowanie_lokal",
    "zameldowanie_telefon",
    "zamieszkanie_kod",
    "zamieszkanie_miejscowosc",
    "zamieszkanie_gmina",
    "zamieszkanie_ulica",
    "zamieszkanie_dom",
    "zamieszkanie_lokal",
    "zamieszkanie_telefon",
    "korespondencja_kod",
    "korespondencja_miejscowosc",
    "korespondencja_ulica",
    "korespondencja_dom",
    "korespondencja_lokal",
    "korespondencja_telefon",
)


def dane_zgloszenia_osoby(conn: sqlite3.Connection, ubezpieczony_id: int) -> dict[str, str | None]:
    """Kolumny z `KOLUMNY_DANYCH_ZGLOSZENIA` z karty osoby; `None` tam, gdzie człowiek jeszcze nie wpisał."""
    kursor = conn.execute(
        f"SELECT {', '.join(KOLUMNY_DANYCH_ZGLOSZENIA)} FROM ubezpieczony WHERE id = ?",
        (ubezpieczony_id,),
    )
    wiersz = kursor.fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError("Nie ma takiej osoby w kartotece.", kod="place.osoba")
    return dict(zip(KOLUMNY_DANYCH_ZGLOSZENIA, wiersz, strict=True))


def ustaw_dane_zgloszenia_osoby(
    conn: sqlite3.Connection, ubezpieczony_id: int, wartosci: dict[str, str | None]
) -> None:
    """Zapisuje wszystkie kolumny danych zgłoszenia naraz. Pusta wartość to NULL: program nie podstawia wartości
    domyślnej, a adres zamieszkania albo korespondencji pusty znaczy, że jest taki jak zameldowania."""
    if set(wartosci) != set(KOLUMNY_DANYCH_ZGLOSZENIA):
        raise ValueError("Zapis danych zgłoszenia musi podać wszystkie kolumny naraz.")
    conn.execute(
        f"UPDATE ubezpieczony SET {', '.join(f'{k} = ?' for k in KOLUMNY_DANYCH_ZGLOSZENIA)} WHERE id = ?",
        (*(wartosci[k] for k in KOLUMNY_DANYCH_ZGLOSZENIA), ubezpieczony_id),
    )


def pesel_osoby(conn: sqlite3.Connection, ubezpieczony_id: int) -> str:
    """Pełny PESEL osoby z kartoteki. Wyłącznie do sprawdzeń usługi, nigdy na ekran."""
    wiersz = conn.execute(
        "SELECT pesel FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError("Nie ma takiej osoby w kartotece.", kod="place.osoba")
    return wiersz[0]


def umowy_osoby_nakladajace(
    conn: sqlite3.Connection,
    ubezpieczony_id: int,
    od: date,
    do: date | None,
    *,
    pomin_id: int | None = None,
) -> list[tuple[int, str]]:
    """Umowy tej osoby, które nachodzą na przedział `[od, do]` (`do=None` = trwa).
    `pomin_id` wyłącza jedną umowę, czyli tę, którą właśnie się koryguje.
    Zwraca `(id, rodzaj)`. Dla `pomin_id=None` warunek `id IS NOT NULL` jest prawdziwy
    dla każdego wiersza."""
    wiersze = conn.execute(
        "SELECT id, rodzaj FROM umowa_placowa "
        "WHERE ubezpieczony_id = ? AND ? <= COALESCE(obowiazuje_do, ?) "
        "AND COALESCE(?, ?) >= obowiazuje_od AND id IS NOT ? ORDER BY id",
        (
            ubezpieczony_id,
            od.isoformat(),
            _KONIEC_SWIATA,
            None if do is None else do.isoformat(),
            _KONIEC_SWIATA,
            pomin_id,
        ),
    ).fetchall()
    return [(int(w[0]), w[1]) for w in wiersze]


def ma_umowe_o_prace_w_miesiacu(conn: sqlite3.Connection, ubezpieczony_id: int, pierwszy: date, ostatni: date) -> bool:
    """Czy osoba jest pracownikiem tego płatnika, czyli ma umowę o pracę obowiązującą w miesiącu. Taka osoba nie
    dostaje ryczałtu 12 % od zlecenia (art. 30 ust. 1 pkt 5a ustawy o PIT)."""
    return (
        conn.execute(
            "SELECT 1 FROM umowa_placowa WHERE ubezpieczony_id = ? AND rodzaj = 'umowa_o_prace' "
            "AND obowiazuje_od <= ? AND (obowiazuje_do IS NULL OR obowiazuje_do >= ?) LIMIT 1",
            (ubezpieczony_id, ostatni.isoformat(), pierwszy.isoformat()),
        ).fetchone()
        is not None
    )


def _kwota_umowy_do_bazy(kwota: Decimal | None) -> str | None:
    """Kwota należności z umowy jako tekst z dwoma miejscami po przecinku, jak kwoty pozycji."""
    return None if kwota is None else str(kwota.quantize(Decimal("0.01")))


def ryczalt_wedlug_umowy(
    conn: sqlite3.Connection,
    *,
    umowa_id: int,
    miesiac_naleznosci: str,
    przychod: Decimal,
    gotowka: Decimal,
) -> bool | None:
    """Predykat ryczałtu 12 % (art. 30 ust. 1 pkt 5a) z kwotą należności z UMOWY, nie z pozycji (pozycja może być
    jedną z rat). Osobą pracownika płatnika jest ta, która ma umowę o pracę w tym miesiącu. `przychod` to cały
    przychód pozycji z naturą, od niego liczy się 12 %. `gotowka` to wynagrodzenie bez natury i tylko ono porównuje
    się z kwotą z umowy.

    `None` to brak rozstrzygnięcia: zlecenie albo dzieło z przychodem dodatnim, a powołanie z przychodem dodatnim
    i wynagrodzeniem w progu, bez kwoty i bez odpowiedzi „nieokreślona”. Program nie wybiera wtedy stawki za
    użytkownika; wołający decyduje, czy odmówić (dodanie pozycji) czy uznać zapis pozycji sprzed migracji
    (zatwierdzenie).

    Wynagrodzenie większe od kwoty z umowy, która mieści się w progu, to odmowa i przy dodaniu, i przy
    zatwierdzeniu: kwota jest nieaktualna, a od niej zależy ryczałt."""
    wiersz = conn.execute(
        "SELECT rodzaj, ubezpieczony_id, naleznosc_umowy, naleznosc_nieokreslona FROM umowa_placowa WHERE id = ?",
        (umowa_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma umowy nr {umowa_id}.", kod="place.umowa")
    rodzaj, ubezpieczony_id, naleznosc_tekst, nieokreslona = wiersz
    pierwszy, ostatni = granice_miesiaca(miesiac_naleznosci)
    prog = rejestr_regul.wartosc(rejestr_regul.RYCZALT_ZLECENIA_PROG, pierwszy)
    pracownik = ma_umowe_o_prace_w_miesiacu(conn, int(ubezpieczony_id), pierwszy, ostatni)
    naleznosc = None if naleznosc_tekst is None else Decimal(naleznosc_tekst)
    if (
        naleznosc is None
        and not int(nieokreslona)
        and not pracownik
        and przychod > Decimal("0")
        and (rodzaj in ("umowa_zlecenia", "umowa_o_dzielo") or (rodzaj == "powolanie" and gotowka <= prog))
    ):
        return None
    if not pracownik and naleznosc is not None and naleznosc <= prog and gotowka > naleznosc:
        raise NieprawidloweDaneError(
            f"Wynagrodzenie pozycji {gotowka} zł przekracza kwotę należności z umowy nr {umowa_id} "
            f"({naleznosc} zł), a ta kwota mieści się w progu {prog} zł, od którego zależy ryczałt 12 % "
            "(art. 30 ust. 1 pkt 5a ustawy o PIT). Kwota z umowy jest nieaktualna: program nie wybiera między nią "
            f"a pozycją. Popraw kwotę należności (`place umowa skoryguj --id {umowa_id} --naleznosc KWOTA`, "
            "w oknie albo na stronie) i dopiero potem dodaj pozycję; gdy już jest na liście, przelicz ją (`place lista przelicz --lista NUMER`, w oknie i na stronie „Przelicz listę”). "
            "Albo błędna jest pozycja: `place lista pozycja-usun --id NUMER` (numer z `place lista pozycje`), "
            "a potem dodaj ją ponownie.",
            kod="place.naleznosc",
        )
    return obliczenia.czy_ryczalt_zlecenia(
        rodzaj, przychod, naleznosc, prog, pracownik_platnika=pracownik
    )


def pozycja_idzie_ryczaltem(
    conn: sqlite3.Connection,
    *,
    umowa_id: int,
    miesiac_naleznosci: str,
    przychod: Decimal,
    gotowka: Decimal,
) -> bool:
    """Predykat ryczałtu przy DODANIU pozycji. Brak rozstrzygnięcia z `ryczalt_wedlug_umowy` (umowa bez kwoty
    i bez odpowiedzi „nieokreślona”) odmawia z komunikatem: program nie wybiera stawki za użytkownika."""
    wynik = ryczalt_wedlug_umowy(
        conn, umowa_id=umowa_id, miesiac_naleznosci=miesiac_naleznosci, przychod=przychod, gotowka=gotowka
    )
    if wynik is None:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa_id} nie ma kwoty należności ani odpowiedzi, że nie jest określona. Od tej kwoty "
            "zależy ryczałt 12 % (art. 30 ust. 1 pkt 5a ustawy o PIT), więc program nie wybiera stawki. "
            f"Uzupełnij umowę: place umowa skoryguj --id {umowa_id} --naleznosc KWOTA "
            "albo --naleznosc-nieokreslona.",
            kod="place.naleznosc",
        )
    return wynik


def pobierz_umowe(conn: sqlite3.Connection, umowa_id: int) -> UmowaPlacowa | None:
    w = conn.execute(_SQL_UMOWY + "WHERE u.id = ?", (umowa_id,)).fetchone()
    return None if w is None else _z_wiersza(conn, w)


def liczba_zgloszonych_do_chorobowego(conn: sqlite3.Connection, od: date, do: date) -> int:
    """Osoby, których umowa z chorobową składką (obowiązkową albo dobrowolną) obejmuje
    choć jeden dzień z `[od, do]`. Liczą się osoby, nie umowy: art. 61 ust. 2 ustawy
    zasiłkowej liczy ubezpieczonych, więc człowiek z dwiema umowami to jeden.
    Osoba na tytule właściciela (art. 61 ust. 1 pkt 2 lit. b) nie ma tu umowy i się nie liczy."""
    wynik = conn.execute(
        "SELECT COUNT(DISTINCT u.ubezpieczony_id) FROM umowa_placowa AS u "
        "JOIN zakres_skladek_umowy AS z ON z.umowa_placowa_id = u.id AND z.skladka = 'chorobowe' "
        "WHERE u.obowiazuje_od <= ? AND COALESCE(u.obowiazuje_do, ?) >= ?",
        (do.isoformat(), _KONIEC_SWIATA, od.isoformat()),
    ).fetchone()
    return int(wynik[0])


def liczba_zgloszonych_do_wypadkowego(conn: sqlite3.Connection, od: date, do: date) -> int:
    """Osoby, których umowa obejmuje składkę wypadkową choć jeden dzień z `[od, do]`.
    Liczą się osoby, nie umowy: art. 28 ust. 1 i 2 ustawy wypadkowej dzieli płatników według
    liczby ubezpieczonych. Właściciel JDG nie ma umowy w kartotece, więc wołający dolicza go sam."""
    wynik = conn.execute(
        "SELECT COUNT(DISTINCT u.ubezpieczony_id) FROM umowa_placowa AS u "
        "JOIN zakres_skladek_umowy AS z ON z.umowa_placowa_id = u.id AND z.skladka = 'wypadkowe' "
        "WHERE u.obowiazuje_od <= ? AND COALESCE(u.obowiazuje_do, ?) >= ?",
        (do.isoformat(), _KONIEC_SWIATA, od.isoformat()),
    ).fetchone()
    return int(wynik[0])


def chorobowe_zaczete_do(conn: sqlite3.Connection, dzien: date) -> bool:
    """Czy płatnik zgłaszał kogoś do chorobowego do `dzien` włącznie, także przez umowy już wygasłe."""
    wynik = conn.execute(
        "SELECT 1 FROM umowa_placowa AS u "
        "JOIN zakres_skladek_umowy AS z ON z.umowa_placowa_id = u.id AND z.skladka = 'chorobowe' "
        "WHERE u.obowiazuje_od <= ? LIMIT 1",
        (dzien.isoformat(),),
    ).fetchone()
    return wynik is not None


def pierwszy_poczatek_chorobowego_po(conn: sqlite3.Connection, dzien: date) -> date | None:
    """Najwcześniejszy początek umowy z chorobową składką, który wypada po `dzien`,
    albo `None`, gdy takiej umowy nie ma."""
    wynik = conn.execute(
        "SELECT MIN(u.obowiazuje_od) FROM umowa_placowa AS u "
        "JOIN zakres_skladek_umowy AS z ON z.umowa_placowa_id = u.id AND z.skladka = 'chorobowe' "
        "WHERE u.obowiazuje_od > ?",
        (dzien.isoformat(),),
    ).fetchone()
    return None if wynik[0] is None else date.fromisoformat(wynik[0])


def lista_umow(conn: sqlite3.Connection) -> list[UmowaPlacowa]:
    wiersze = conn.execute(_SQL_UMOWY + _SQL_KOLEJNOSC_UMOW.strip()).fetchall()
    return [_z_wiersza(conn, w) for w in wiersze]


def umowy_w_miesiacu(conn: sqlite3.Connection, okres: str) -> list[UmowaPlacowa]:
    """Umowy obejmujące cały miesiąc albo jego część, z datami brzegowymi
    włącznie (umowa od 16 listopada obejmuje listopad)."""
    pierwszy, ostatni = granice_miesiaca(okres)
    wiersze = conn.execute(
        _SQL_UMOWY
        + "WHERE u.obowiazuje_od <= ? AND COALESCE(u.obowiazuje_do, ?) >= ?"
        + _SQL_KOLEJNOSC_UMOW,
        (ostatni.isoformat(), _KONIEC_SWIATA, pierwszy.isoformat()),
    ).fetchall()
    return [_z_wiersza(conn, w) for w in wiersze]


def przychod_ppk_po_ustaniu_umowy(
    obowiazuje_do: date | None, pierwszy: date, *, brutto: Decimal, natura: Decimal, ppk_przychod: Decimal
) -> bool:
    """Pozycja niesie tylko przychód PPK z przekazania (brutto 0, bez natury), a umowa skończyła się przed
    miesiącem należności `pierwszy`. Nie ma wynagrodzenia, więc nie ma składek liczonych za cały miesiąc umowy
    i pozycja nie czyni płatnikiem ani nie wchodzi do RCA. Ten predykat jest jeden dla zapisu pozycji,
    `czy_platnik_skladek` i zbioru osób DRA/RCA."""
    return (
        brutto == 0
        and natura == 0
        and ppk_przychod > 0
        and obowiazuje_do is not None
        and obowiazuje_do < pierwszy
    )


def czy_platnik_skladek(
    conn: sqlite3.Connection, okres: str, *, z_roboczymi: bool = False, tylko_wyplaty: bool = False
) -> bool:
    """Czy w tym miesiącu płatnik ma kogoś do zgłoszenia w DRA.

    True, gdy umowa z kodem tytułu nachodzi na miesiąc albo zatwierdzona lista z pozycją z kodem
    tytułu jest wypłacona w tym miesiącu. Składki z takiej listy idą do DRA miesiąca wypłaty, więc
    DRA za ten miesiąc wymaga osoby także wtedy, gdy jej umowa już się skończyła (wypłata po końcu
    umowy). Nieodpłatne powołanie (bez kodu) nie liczy się. Właściciel JDG też się nie liczy: jego
    tytuł żyje w `okres_ubezpieczenia`, nie tutaj.

    `tylko_wyplaty=True` (spółka po wykreśleniu z KRS) liczy wyłącznie zatwierdzoną wypłatę w tym miesiącu, bez umowy.

    Pozycja z samym przychodem PPK po ustaniu umowy (`przychod_ppk_po_ustaniu_umowy`) nie czyni płatnikiem.
    Listy robocze liczą się tylko z `z_roboczymi=True`: tak liczy termin DRA w Skrzynce i odmowę DRA z powodem,
    że lista jest robocza. Kod tytułu na pozycji wstawia dopiero zatwierdzenie, więc na roboczej liście bierze się
    z umowy. Kwoty, zaległości i stopa idą z zatwierdzonych list, więc reszta wołających zostaje przy domyślnym
    `False`.

    Zawieszenie działalności w całym miesiącu nie wpływa na tę odpowiedź: zdejmuje obowiązek
    właściciela (art. 36a ust. 3 ustawy o systemie ubezpieczeń), a osoby z umową z kodem tytułu
    dalej są zgłaszane przez płatnika."""
    pierwszy, ostatni = granice_miesiaca(okres)
    umowa = None if tylko_wyplaty else conn.execute(
        "SELECT 1 FROM umowa_placowa WHERE kod_tytulu IS NOT NULL "
        "AND obowiazuje_od <= ? AND COALESCE(obowiazuje_do, ?) >= ? LIMIT 1",
        (ostatni.isoformat(), _KONIEC_SWIATA, pierwszy.isoformat()),
    ).fetchone()
    if umowa is not None:
        return True
    stany = ("zatwierdzona", "roboczy") if z_roboczymi else ("zatwierdzona",)
    pozycje = conn.execute(
        "SELECT p.brutto, p.natura, p.ppk_przychod, l.miesiac_naleznosci, u.obowiazuje_do "
        "FROM pozycja_listy_plac AS p "
        "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "LEFT JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
        f"WHERE l.status IN ({', '.join('?' * len(stany))}) "
        "AND (p.kod_tytulu IS NOT NULL OR (l.status = 'roboczy' AND u.kod_tytulu IS NOT NULL)) "
        "AND substr(l.data_wyplaty, 1, 7) = ?",
        (*stany, okres),
    ).fetchall()
    for brutto, natura, ppk, miesiac_naleznosci, obowiazuje_do in pozycje:
        if przychod_ppk_po_ustaniu_umowy(
            None if obowiazuje_do is None else date.fromisoformat(obowiazuje_do),
            granice_miesiaca(miesiac_naleznosci)[0],
            brutto=Decimal(str(brutto)),
            natura=Decimal(str(natura)),
            ppk_przychod=Decimal(str(ppk)),
        ):
            continue
        return True
    return False


def wstaw_umowe(
    conn: sqlite3.Connection,
    *,
    ubezpieczony_id: int,
    rodzaj: str,
    od: date,
    do: date | None,
    wynagradzany: bool,
    kod_tytulu: str | None,
    kup: str,
    pit2: bool,
    ppk: str,
    oswiadczenie: str | None,
    oswiadczenie_data: date | None,
    zarzad_inny_platnik: bool | None,
    wymiar_etatu: str | None,
    ppk_rezygnacja: date | None,
    zakres: tuple[str, ...],
    pit2_platnikow: int = 1,
    wniosek_31c: bool = False,
    dzielo_na_rzecz_pracodawcy: bool | None,
    naleznosc_umowy: Decimal | None = None,
    naleznosc_nieokreslona: bool = False,
    zwolnienie_fp: str | None = None,
    zwolnienie_fp_data: date | None = None,
) -> int:
    """Zapisuje umowę i jej zakres składek. Wywołuje to wyłącznie `uslugi.place`
    w jednej transakcji z osobą i dziennikiem."""
    kursor = conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, "
        "obowiazuje_do, wynagradzany, kod_tytulu, kup, pit2, ppk, "
        "oswiadczenie_innego_tytulu, oswiadczenie_data, zarzad_inny_platnik, wymiar_etatu, "
        "pit2_platnikow, wniosek_31c, ppk_rezygnacja, dzielo_na_rzecz_pracodawcy, "
        "naleznosc_umowy, naleznosc_nieokreslona, zwolnienie_fp, zwolnienie_fp_data) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            ubezpieczony_id,
            rodzaj,
            od.isoformat(),
            None if do is None else do.isoformat(),
            int(wynagradzany),
            kod_tytulu,
            kup,
            int(pit2),
            ppk,
            oswiadczenie,
            None if oswiadczenie_data is None else oswiadczenie_data.isoformat(),
            None if zarzad_inny_platnik is None else int(zarzad_inny_platnik),
            wymiar_etatu,
            pit2_platnikow,
            int(wniosek_31c),
            None if ppk_rezygnacja is None else ppk_rezygnacja.isoformat(),
            None if dzielo_na_rzecz_pracodawcy is None else int(dzielo_na_rzecz_pracodawcy),
            _kwota_umowy_do_bazy(naleznosc_umowy),
            int(naleznosc_nieokreslona),
            zwolnienie_fp,
            None if zwolnienie_fp_data is None else zwolnienie_fp_data.isoformat(),
        ),
    )
    umowa_id = wymagany_lastrowid(kursor)
    conn.executemany(
        "INSERT INTO zakres_skladek_umowy (umowa_placowa_id, skladka) VALUES (?, ?)",
        [(umowa_id, skladka) for skladka in zakres],
    )
    return umowa_id


def aktualizuj_umowe(
    conn: sqlite3.Connection,
    umowa_id: int,
    *,
    rodzaj: str,
    od: date,
    do: date | None,
    wynagradzany: bool,
    kod_tytulu: str | None,
    kup: str,
    pit2: bool,
    ppk: str,
    oswiadczenie: str | None,
    oswiadczenie_data: date | None,
    zarzad_inny_platnik: bool | None,
    wymiar_etatu: str | None,
    ppk_rezygnacja: date | None,
    zakres: tuple[str, ...],
    pit2_platnikow: int = 1,
    wniosek_31c: bool = False,
    dzielo_na_rzecz_pracodawcy: bool | None,
    naleznosc_umowy: Decimal | None = None,
    naleznosc_nieokreslona: bool = False,
    zwolnienie_fp: str | None = None,
    zwolnienie_fp_data: date | None = None,
) -> None:
    """Korekta pól umowy i jej zakresu. Wyzwalacz nakładania pilnuje zmiany dat
    i rodzaju; usługa pilnuje reszty przed zapisem. Zakres wymienia się w całości."""
    conn.execute(
        "UPDATE umowa_placowa SET rodzaj = ?, obowiazuje_od = ?, obowiazuje_do = ?, "
        "wynagradzany = ?, kod_tytulu = ?, kup = ?, pit2 = ?, ppk = ?, "
        "oswiadczenie_innego_tytulu = ?, oswiadczenie_data = ?, zarzad_inny_platnik = ?, "
        "wymiar_etatu = ?, pit2_platnikow = ?, wniosek_31c = ?, ppk_rezygnacja = ?, "
        "dzielo_na_rzecz_pracodawcy = ?, naleznosc_umowy = ?, naleznosc_nieokreslona = ?, zwolnienie_fp = ?, "
        "zwolnienie_fp_data = ? WHERE id = ?",
        (
            rodzaj,
            od.isoformat(),
            None if do is None else do.isoformat(),
            int(wynagradzany),
            kod_tytulu,
            kup,
            int(pit2),
            ppk,
            oswiadczenie,
            None if oswiadczenie_data is None else oswiadczenie_data.isoformat(),
            None if zarzad_inny_platnik is None else int(zarzad_inny_platnik),
            wymiar_etatu,
            pit2_platnikow,
            int(wniosek_31c),
            None if ppk_rezygnacja is None else ppk_rezygnacja.isoformat(),
            None if dzielo_na_rzecz_pracodawcy is None else int(dzielo_na_rzecz_pracodawcy),
            _kwota_umowy_do_bazy(naleznosc_umowy),
            int(naleznosc_nieokreslona),
            zwolnienie_fp,
            None if zwolnienie_fp_data is None else zwolnienie_fp_data.isoformat(),
            umowa_id,
        ),
    )
    conn.execute("DELETE FROM zakres_skladek_umowy WHERE umowa_placowa_id = ?", (umowa_id,))
    conn.executemany(
        "INSERT INTO zakres_skladek_umowy (umowa_placowa_id, skladka) VALUES (?, ?)",
        [(umowa_id, skladka) for skladka in zakres],
    )


def termin_ponownego_zapisu_ppk(dzien: date) -> date:
    """Najbliższy ostatni dzień lutego, w którym wypada informacja o ponownym zapisie, w dniu
    `dzien` włącznie albo później. Cykle to lata 2023 + 4k (art. 23 ust. 5 i art. 144 pkt 4)."""
    rok = dzien.year
    cykl = int(rejestr_regul.wartosc(rejestr_regul.PPK_CYKL_REZYGNACJI_LAT, dzien))
    poczatek = int(rejestr_regul.wartosc(rejestr_regul.PPK_ROK_POCZATKU_CYKLU, dzien))
    while True:
        if (rok - poczatek) % cykl == 0:
            koniec = date(rok, 2, calendar.monthrange(rok, 2)[1])
            if koniec >= dzien:
                return koniec
        rok += 1


def wznowienie_wplat_ppk(dzien_rezygnacji: date) -> date:
    """Pierwszy dzień, od którego wpłaty PPK wracają po rezygnacji złożonej `dzien_rezygnacji`: 1 kwietnia
    roku cyklu, który wypada po terminie informacji (art. 23 ust. 5 i 6 ustawy o PPK)."""
    return date(termin_ponownego_zapisu_ppk(dzien_rezygnacji).year, 4, 1)


def ustaw_zwolnienie_umowy(
    conn: sqlite3.Connection,
    umowa_id: int,
    *,
    rodzaj: str | None,
    data: date | None,
    rok_od: int | None,
    dzieci: int | None,
) -> None:
    """Zapisuje albo kasuje (`rodzaj` None) zwolnienie z art. 21 ust. 1 pkt 152–154 w umowie.
    Zgodność z rodzajem i wiekiem sprawdza usługa; CHECK w tabeli pilnuje pary rodzaj i data."""
    if rodzaj is None:
        conn.execute("DELETE FROM umowa_zwolnienie_art21 WHERE umowa_placowa_id = ?", (umowa_id,))
        return
    if data is None:
        raise ValueError("Zwolnienie z art. 21 wymaga daty oświadczenia pracownika.")
    conn.execute(
        "INSERT OR REPLACE INTO umowa_zwolnienie_art21 "
        "(umowa_placowa_id, rodzaj, data_oswiadczenia, rok_od, dzieci) VALUES (?, ?, ?, ?, ?)",
        (umowa_id, rodzaj, data.isoformat(), rok_od, dzieci),
    )


def zakoncz_umowe(conn: sqlite3.Connection, umowa_id: int, do: date) -> None:
    conn.execute(
        "UPDATE umowa_placowa SET obowiazuje_do = ? WHERE id = ?",
        (do.isoformat(), umowa_id),
    )


def wstaw_stope(
    conn: sqlite3.Connection, *, od: date, do: date | None, stopa: str, podstawa: str
) -> int:
    kursor = conn.execute(
        "INSERT INTO stopa_wypadkowa_platnika (obowiazuje_od, obowiazuje_do, stopa, podstawa) "
        "VALUES (?, ?, ?, ?)",
        (od.isoformat(), None if do is None else do.isoformat(), stopa, podstawa.strip()),
    )
    return wymagany_lastrowid(kursor)


def aktualizuj_stope(
    conn: sqlite3.Connection,
    stopa_id: int,
    *,
    od: date,
    do: date | None,
    stopa: str,
    podstawa: str,
) -> None:
    """Korekta stopy. Wyzwalacz nakładania pilnuje zmiany okresu."""
    conn.execute(
        "UPDATE stopa_wypadkowa_platnika SET obowiazuje_od = ?, obowiazuje_do = ?, "
        "stopa = ?, podstawa = ? WHERE id = ?",
        (od.isoformat(), None if do is None else do.isoformat(), stopa, podstawa.strip(), stopa_id),
    )


def zakoncz_stope(conn: sqlite3.Connection, stopa_id: int, do: date) -> None:
    conn.execute(
        "UPDATE stopa_wypadkowa_platnika SET obowiazuje_do = ? WHERE id = ?",
        (do.isoformat(), stopa_id),
    )


def _z_wiersza_stopy(w: tuple) -> StopaWypadkowa:
    return StopaWypadkowa(
        id=int(w[0]),
        obowiazuje_od=date.fromisoformat(w[1]),
        obowiazuje_do=None if w[2] is None else date.fromisoformat(w[2]),
        stopa=w[3],
        podstawa=w[4],
    )


def pobierz_stope(conn: sqlite3.Connection, stopa_id: int) -> StopaWypadkowa | None:
    w = conn.execute(
        "SELECT id, obowiazuje_od, obowiazuje_do, stopa, podstawa "
        "FROM stopa_wypadkowa_platnika WHERE id = ?",
        (stopa_id,),
    ).fetchone()
    return None if w is None else _z_wiersza_stopy(w)



def lata_z_potwierdzona_ciagloscia(conn: sqlite3.Connection) -> tuple[int, ...]:
    """Lata, za które człowiek potwierdził ciągłość zgłoszenia w ZUS (art. 31 ust. 7)."""
    return tuple(
        int(w[0])
        for w in conn.execute("SELECT rok FROM iwa_ciaglosc_zgloszenia ORDER BY rok").fetchall()
    )


def wstaw_ciaglosc_zgloszenia(conn: sqlite3.Connection, rok: int) -> None:
    conn.execute("INSERT INTO iwa_ciaglosc_zgloszenia (rok) VALUES (?)", (rok,))


def _ubezpieczeni_roku(
    zgloszone: list[UmowaPlacowa], rok: int, dodatkowe_miesiace: frozenset[int] = frozenset()
) -> tuple[int, int]:
    """`(suma ubezpieczonych do wypadkowego z miesięcy, liczba miesięcy ze zgłoszeniem)` jednego roku.
    `dodatkowe_miesiace` to miesiące, w których właściciel JDG podlega ubezpieczeniu wypadkowemu. Liczy się tam jako
    jedna osoba, bo jego składkę wypadkową niesie okres ubezpieczenia (art. 28 ust. 3 ustawy wypadkowej)."""
    miesiace = 0
    ubezpieczonych = 0
    for miesiac in range(1, 13):
        pierwszy, ostatni = granice_miesiaca(f"{rok:04d}-{miesiac:02d}")
        nachodzace = [
            u
            for u in zgloszone
            if u.obowiazuje_od <= ostatni and (u.obowiazuje_do is None or u.obowiazuje_do >= pierwszy)
        ]
        if not nachodzace and miesiac not in dodatkowe_miesiace:
            continue
        miesiace += 1
        ubezpieczonych += len({u.ubezpieczony_id for u in nachodzace if "wypadkowe" in u.zakres})
        if miesiac in dodatkowe_miesiace:
            ubezpieczonych += 1
    return ubezpieczonych, miesiace


def _miesiace_wlasciciela_roku(conn: sqlite3.Connection, rok: int) -> frozenset[int]:
    """Miesiące roku, w których właściciel JDG podlega ubezpieczeniu wypadkowemu: jego okres ubezpieczenia
    obejmuje miesiąc i ma składkę wypadkową w zakresie (`zakres_skladek_okresu`). Okres bez wypadkowego (zdrowotna
    sama, ulga na start, zbieg z etatem) nie daje ani osoby, ani miesiąca w średniej."""
    okresy = conn.execute(
        "SELECT o.obowiazuje_od, o.obowiazuje_do FROM okres_ubezpieczenia o "
        "WHERE EXISTS (SELECT 1 FROM zakres_skladek_okresu z "
        "WHERE z.okres_ubezpieczenia_id = o.id AND z.skladka = 'wypadkowe')"
    ).fetchall()
    return frozenset(
        m
        for m in range(1, 13)
        if any(
            str(od)[:7] <= f"{rok:04d}-{m:02d}" and (do is None or str(do)[:7] >= f"{rok:04d}-{m:02d}")
            for od, do in okresy
        )
    )


def liczba_ubezpieczonych_do_stopy(
    conn: sqlite3.Connection, dzien: date, *, dolicz_wlasciciela: bool
) -> Fraction:
    """Liczba ubezpieczonych, od której zależy stopa wypadkowa w `dzien` (art. 28 ust. 1-4 ustawy wypadkowej).

    Stopę ustala się na rok składkowy od 1 kwietnia do 31 marca, a liczba ubezpieczonych to średnia
    z miesięcy roku kalendarzowego przed jego początkiem, w których płatnik był zgłoszony. Płatnik bez
    zgłoszenia w tamtym roku ma liczbę z miesiąca, w którym zgłosił się pierwszy raz. Właściciela JDG
    nie ma w umowach, więc `dolicz_wlasciciela` dodaje jedną osobę w każdym miesiącu."""
    zgloszone = [u for u in lista_umow(conn) if u.kod_tytulu is not None]
    rok = (dzien.year if dzien.month >= 4 else dzien.year - 1) - 1
    miesiace_wlasciciela: frozenset[int] = frozenset()
    poczatki = [u.obowiazuje_od for u in zgloszone]
    if dolicz_wlasciciela:
        okresy = conn.execute("SELECT obowiazuje_od, obowiazuje_do FROM okres_ubezpieczenia").fetchall()
        poczatki += [date.fromisoformat(str(od)) for od, _ in okresy]
        miesiace_wlasciciela = _miesiace_wlasciciela_roku(conn, rok)
    suma, miesiace = _ubezpieczeni_roku(zgloszone, rok, miesiace_wlasciciela)
    if miesiace:
        return Fraction(suma, miesiace)
    if not poczatki:
        return Fraction(0)
    pierwszy, ostatni = granice_miesiaca(min(poczatki).strftime("%Y-%m"))
    wlasciciel_w_pierwszym = 1 if dolicz_wlasciciela and _wlasciciel_wypadkowy_w(conn, pierwszy, ostatni) else 0
    return Fraction(liczba_zgloszonych_do_wypadkowego(conn, pierwszy, ostatni) + wlasciciel_w_pierwszym)


def _wlasciciel_wypadkowy_w(conn: sqlite3.Connection, pierwszy: date, ostatni: date) -> bool:
    """Czy właściciel JDG podlega ubezpieczeniu wypadkowemu w jakimkolwiek dniu z `pierwszy`..`ostatni`."""
    return (
        conn.execute(
            "SELECT 1 FROM okres_ubezpieczenia o "
            "WHERE o.obowiazuje_od <= ? AND COALESCE(o.obowiazuje_do, ?) >= ? "
            "AND EXISTS (SELECT 1 FROM zakres_skladek_okresu z "
            "WHERE z.okres_ubezpieczenia_id = o.id AND z.skladka = 'wypadkowe') LIMIT 1",
            (ostatni.isoformat(), _KONIEC_SWIATA, pierwszy.isoformat()),
        ).fetchone()
        is not None
    )


def lata_z_informacja_iwa(
    conn: sqlite3.Connection, dzisiaj: date, *, dolicz_wlasciciela: bool
) -> tuple[int, ...]:
    """Lata, za które płatnik przekazuje informację ZUS-IWA (art. 31 ust. 6 ustawy o
    ubezpieczeniach wypadkowych), czyli te, w których średnia liczba ubezpieczonych podlegających
    wypadkowemu wynosi co najmniej 10 (art. 28 ust. 2 i 3).

    Średnia to suma ubezpieczonych w miesiącach z co najmniej jednym zgłoszonym dniem, podzielona
    przez liczbę tych miesięcy. Zgłoszenie to umowa z kodem tytułu, a ubezpieczony podlega
    wypadkowemu, gdy jego umowa niesie składkę wypadkową. Nieprzerwanego zgłoszenia od 1 stycznia
    do 31 grudnia (art. 31 ust. 7) kartoteka nie pokazuje, więc program tego nie sprawdza.
    Rok bieżący liczy się ze stanu na dzisiaj.

    `dolicz_wlasciciela` (JDG) dodaje właściciela w każdym miesiącu, w którym ma okres ubezpieczenia:
    jest jedną z osób w średniej, a nie ma go w umowach."""
    zgloszone = [u for u in lista_umow(conn) if u.kod_tytulu is not None]
    if not zgloszone:
        return ()
    wynik: list[int] = []
    for rok in range(min(u.obowiazuje_od.year for u in zgloszone), dzisiaj.year + 1):
        miesiace_wlasciciela = _miesiace_wlasciciela_roku(conn, rok) if dolicz_wlasciciela else frozenset()
        ubezpieczonych, miesiace = _ubezpieczeni_roku(zgloszone, rok, miesiace_wlasciciela)
        # Próg z art. 28 ust. 2 ustawy wypadkowej: płatnik zgłaszający co najmniej tylu ubezpieczonych ma stopę ustalaną
        # przez ZUS i przekazuje informację ZUS-IWA (art. 31 ust. 6).
        prog = int(rejestr_regul.wartosc(rejestr_regul.WYPADKOWA_PROG_IWA_UBEZPIECZONYCH, date(rok, 1, 1)))
        if miesiace and ubezpieczonych >= prog * miesiace:
            wynik.append(rok)
    return tuple(wynik)


def stopa_na_dzien(conn: sqlite3.Connection, dzien: date) -> StopaWypadkowa | None:
    """Stopa obowiązująca w dniu `dzien`. Brak wiersza to `None`, a nie
    domyślna stopa: wołający odmawia i nie zgaduje."""
    w = conn.execute(
        "SELECT id, obowiazuje_od, obowiazuje_do, stopa, podstawa "
        "FROM stopa_wypadkowa_platnika "
        "WHERE obowiazuje_od <= ? AND COALESCE(obowiazuje_do, ?) >= ? "
        "ORDER BY obowiazuje_od DESC LIMIT 1",
        (dzien.isoformat(), _KONIEC_SWIATA, dzien.isoformat()),
    ).fetchone()
    return None if w is None else _z_wiersza_stopy(w)


def lista_stop(conn: sqlite3.Connection) -> list[StopaWypadkowa]:
    wiersze = conn.execute(
        "SELECT id, obowiazuje_od, obowiazuje_do, stopa, podstawa "
        "FROM stopa_wypadkowa_platnika ORDER BY obowiazuje_od DESC, id DESC"
    ).fetchall()
    return [_z_wiersza_stopy(w) for w in wiersze]


#: Wymiar etatu „licznik/mianownik” (`1/2`) na ułamek. Wymiar, którego nie ma, to odmowa:
#: wyliczenie etatów z domyślnego pełnego etatu zgadywałoby wymiar, którego nikt nie wpisał.
def etat_umowy(umowa: UmowaPlacowa) -> Decimal:
    if umowa.wymiar_etatu is None:
        raise NieprawidloweDaneError(
            f"Umowa {umowa.imie} {umowa.nazwisko} nie ma wymiaru etatu, a bez niego "
            "nie ma etatów do wpłaty na PFRON ani do odpisu na ZFŚS. Wpisz go poleceniem "
            f"`place umowa skoryguj --id {umowa.id} --wymiar-etatu L/M` z pozostałymi polami umowy.",
            kod="place.wymiar",
        )
    licznik, mianownik = umowy_wymiar_czesci(umowa.wymiar_etatu)
    return Decimal(licznik) / Decimal(mianownik)


def umowy_wymiar_czesci(wymiar: str) -> tuple[int, int]:
    licznik, mianownik = wymiar.split("/")
    return int(licznik), int(mianownik)


def umowy_o_prace_w_okresie(conn: sqlite3.Connection, pierwszy: date, ostatni: date) -> list[UmowaPlacowa]:
    """Umowy o pracę, które obejmują choć jeden dzień z `[pierwszy, ostatni]`. Tylko etatowi pracownicy:
    zlecenie i dzieło nie wchodzą do liczby zatrudnionych w przeliczeniu na etaty (art. 21 ust. 1 PFRON,
    art. 3 ust. 1 ZFŚS)."""
    return [
        umowa
        for umowa in lista_umow(conn)
        if umowa.rodzaj == "umowa_o_prace"
        and umowa.obowiazuje_od <= ostatni
        and (umowa.obowiazuje_do is None or umowa.obowiazuje_do >= pierwszy)
    ]


def etaty_w_okresie(conn: sqlite3.Connection, pierwszy: date, ostatni: date) -> Decimal:
    """Przeciętny stan etatów z umów o pracę w `[pierwszy, ostatni]`: suma etatów każdego dnia podzielona przez
    liczbę dni (art. 21 ust. 1 ustawy o rehabilitacji, przeciętne miesięczne zatrudnienie). Umowa liczy się tylko
    w dniach, w których obowiązuje, więc dwie kolejne umowy jednej osoby nie dublują etatu, a umowa od 31. dnia
    daje 1/31. Dla jednego dnia to stan tego dnia. Umowa bez wymiaru to odmowa (`etat_umowy`)."""
    return _przecietny_stan(conn, pierwszy, ostatni, tylko_niepelnosprawni=False)


def etaty_niepelnosprawnych_w_okresie(conn: sqlite3.Connection, pierwszy: date, ostatni: date) -> Decimal:
    """Przeciętny stan etatów pracowników ze znacznikiem niepełnosprawności, liczony dzień po dniu: w dniu liczy
    się tylko umowa osoby, której znacznik w tym dniu obowiązuje (znacznik z jednym dniem daje jeden dzień)."""
    return _przecietny_stan(conn, pierwszy, ostatni, tylko_niepelnosprawni=True)


def _przecietny_stan(
    conn: sqlite3.Connection, pierwszy: date, ostatni: date, *, tylko_niepelnosprawni: bool
) -> Decimal:
    umowy = umowy_o_prace_w_okresie(conn, pierwszy, ostatni)
    etaty = {u.id: etat_umowy(u) for u in umowy}
    znaczniki: list[tuple[int, date, date | None]] = []
    if tylko_niepelnosprawni:
        znaczniki = [
            (int(w[0]), date.fromisoformat(str(w[1])), None if w[2] is None else date.fromisoformat(str(w[2])))
            for w in conn.execute(
                "SELECT ubezpieczony_id, od, do FROM znacznik_niepelnosprawnosci "
                "WHERE od <= ? AND (do IS NULL OR do >= ?)",
                (ostatni.isoformat(), pierwszy.isoformat()),
            ).fetchall()
        ]
    dni = (ostatni - pierwszy).days + 1
    suma = Decimal("0")
    for i in range(dni):
        dzien = date.fromordinal(pierwszy.toordinal() + i)
        for u in umowy:
            if u.obowiazuje_od > dzien or (u.obowiazuje_do is not None and u.obowiazuje_do < dzien):
                continue
            if tylko_niepelnosprawni and not any(
                osoba == u.ubezpieczony_id and od <= dzien and (do is None or do >= dzien)
                for osoba, od, do in znaczniki
            ):
                continue
            suma += etaty[u.id]
    return suma / Decimal(dni)


@dataclass(frozen=True)
class ZnacznikNiepelnosprawnosci:
    id: int
    ubezpieczony_id: int
    imie: str
    nazwisko: str
    stopien: str
    od: date
    do: date | None
    podstawa: str


def znaczniki_osoby(conn: sqlite3.Connection, ubezpieczony_id: int) -> list[ZnacznikNiepelnosprawnosci]:
    wiersze = conn.execute(
        "SELECT z.id, z.ubezpieczony_id, p.imie, p.nazwisko, z.stopien, z.od, z.do, z.podstawa "
        "FROM znacznik_niepelnosprawnosci AS z "
        "JOIN ubezpieczony AS p ON p.id = z.ubezpieczony_id "
        "WHERE z.ubezpieczony_id = ? ORDER BY z.od",
        (ubezpieczony_id,),
    ).fetchall()
    return [_z_wiersza_znacznika(w) for w in wiersze]


def lista_znacznikow(conn: sqlite3.Connection) -> list[ZnacznikNiepelnosprawnosci]:
    wiersze = conn.execute(
        "SELECT z.id, z.ubezpieczony_id, p.imie, p.nazwisko, z.stopien, z.od, z.do, z.podstawa "
        "FROM znacznik_niepelnosprawnosci AS z "
        "JOIN ubezpieczony AS p ON p.id = z.ubezpieczony_id "
        "ORDER BY p.nazwisko, p.imie, z.od"
    ).fetchall()
    return [_z_wiersza_znacznika(w) for w in wiersze]


def _z_wiersza_znacznika(w: tuple) -> ZnacznikNiepelnosprawnosci:
    return ZnacznikNiepelnosprawnosci(
        id=int(w[0]),
        ubezpieczony_id=int(w[1]),
        imie=w[2],
        nazwisko=w[3],
        stopien=w[4],
        od=date.fromisoformat(w[5]),
        do=None if w[6] is None else date.fromisoformat(w[6]),
        podstawa=w[7],
    )


def wstaw_znacznik(
    conn: sqlite3.Connection,
    *,
    ubezpieczony_id: int,
    stopien: str,
    od: date,
    do: date | None,
    podstawa: str,
) -> int:
    """Zapisuje znacznik. Nakładanie okien odrzuca wyzwalacz migracji 0237 (IntegrityError)."""
    kursor = conn.execute(
        "INSERT INTO znacznik_niepelnosprawnosci (ubezpieczony_id, stopien, od, do, podstawa) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            ubezpieczony_id,
            stopien,
            od.isoformat(),
            None if do is None else do.isoformat(),
            podstawa,
        ),
    )
    return wymagany_lastrowid(kursor)


def pobierz_znacznik(conn: sqlite3.Connection, znacznik_id: int) -> ZnacznikNiepelnosprawnosci | None:
    w = conn.execute(
        "SELECT z.id, z.ubezpieczony_id, p.imie, p.nazwisko, z.stopien, z.od, z.do, z.podstawa "
        "FROM znacznik_niepelnosprawnosci AS z "
        "JOIN ubezpieczony AS p ON p.id = z.ubezpieczony_id "
        "WHERE z.id = ?",
        (znacznik_id,),
    ).fetchone()
    return None if w is None else _z_wiersza_znacznika(w)


def ustaw_koniec_znacznika(conn: sqlite3.Connection, znacznik_id: int, do: date) -> None:
    """Zapisuje ostatni dzień okna. Nakładanie na inny znacznik pilnuje wyzwalacz UPDATE z migracji 0237."""
    conn.execute(
        "UPDATE znacznik_niepelnosprawnosci SET do = ? WHERE id = ?",
        (do.isoformat(), znacznik_id),
    )


def usun_znacznik(conn: sqlite3.Connection, znacznik_id: int) -> None:
    conn.execute("DELETE FROM znacznik_niepelnosprawnosci WHERE id = ?", (znacznik_id,))


def zfss_dobrowolny(conn: sqlite3.Connection) -> bool:
    """Czy pracodawca wybrał Fundusz na wniosek, mimo że nie ma obowiązku. Brak wiersza to „nie”."""
    wiersz = conn.execute("SELECT dobrowolny FROM zfss_fundusz WHERE id = 1").fetchone()
    return wiersz is not None and int(wiersz[0]) == 1


def niepelnosprawni_ze_stopniem_w_okresie(conn: sqlite3.Connection, pierwszy: date, ostatni: date) -> int:
    """Ile osób ze znacznikiem w stopniu znacznym albo umiarkowanym przypada na jakikolwiek dzień okresu."""
    return int(
        conn.execute(
            "SELECT COUNT(DISTINCT ubezpieczony_id) FROM znacznik_niepelnosprawnosci "
            "WHERE stopien IN ('znaczny', 'umiarkowany') AND od <= ? AND (do IS NULL OR do >= ?)",
            (ostatni.isoformat(), pierwszy.isoformat()),
        ).fetchone()[0]
    )


def fep_w_roku(conn: sqlite3.Connection, rok: int) -> int:
    """Ile osób ma znacznik FEP (prace w szczególnych warunkach), którego okres przecina `rok`, i ma umowę o pracę
    nakładającą się na tę część wspólną roku i okresu FEP. Były pracownik ze znacznikiem bez końca nie wchodzi do liczby:
    jego odpis na ZFŚS nie zależy od FEP (art. 5 ust. 3 ustawy o ZFŚS)."""
    pierwszy_roku = date(rok, 1, 1)
    ostatni_roku = date(rok, 12, 31)
    wiersze = conn.execute(
        "SELECT ubezpieczony_id, od_dnia, do_dnia FROM ubezpieczony_fep WHERE od_dnia <= ? AND (do_dnia IS NULL OR do_dnia >= ?)",
        (ostatni_roku.isoformat(), pierwszy_roku.isoformat()),
    ).fetchall()
    liczba = 0
    for ubezpieczony_id, od_dnia, do_dnia in wiersze:
        pierwszy = max(pierwszy_roku, date.fromisoformat(od_dnia))
        ostatni = ostatni_roku if do_dnia is None else min(ostatni_roku, date.fromisoformat(do_dnia))
        if any(u.ubezpieczony_id == ubezpieczony_id for u in umowy_o_prace_w_okresie(conn, pierwszy, ostatni)):
            liczba += 1
    return liczba


def ustaw_zfss_dobrowolny(conn: sqlite3.Connection, wlaczony: bool) -> None:
    conn.execute(
        "INSERT INTO zfss_fundusz (id, dobrowolny) VALUES (1, ?) "
        "ON CONFLICT(id) DO UPDATE SET dobrowolny = excluded.dobrowolny",
        (1 if wlaczony else 0,),
    )
