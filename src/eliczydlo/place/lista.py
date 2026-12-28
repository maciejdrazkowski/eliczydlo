"""Listy płac: zapis i odczyt wierszy (migracja 0074).

Zapis wywołuje wyłącznie `uslugi.place`, w jednej transakcji z dziennikiem
zdarzeń; kwoty przychodzą policzone z `place.obliczenia` i trafiają do bazy
bez ponownego liczenia, więc wiersze i wydruk są zawsze takie same. Odczyty
zwracają kwoty jako `Decimal` (baza trzyma je jako tekst dziesiętny) —
formowanie napisów zostaje warstwie wydruku i klientom.

Odczyty czytają wiersze po pozycji (bez zmiany `conn.row_factory`), bo część
wołających czyta to samo połączenie jako krotki.
"""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.terminarz.model import termin_wplat_ppk

STATUS_ROBOCZY = "roboczy"
STATUS_ZATWIERDZONA = "zatwierdzona"

#: Oświadczenie o nieobecnościach na liście (CHECK w 0089): 'brak' nie dopuszcza
#: nieobecności, 'wystepuja' wymaga ich przy zatwierdzeniu.
NIEOBECNOSCI_BRAK = "brak"
NIEOBECNOSCI_WYSTEPUJA = "wystepuja"
NIEOBECNOSCI_WARTOSCI: tuple[str, ...] = (NIEOBECNOSCI_BRAK, NIEOBECNOSCI_WYSTEPUJA)

#: Kod świadczenia/przerwy z raportu RSA dla wynagrodzenia za czas niezdolności
#: do pracy z powodu choroby, finansowanego przez pracodawcę (wykaz kodów ZUS).
KOD_SWIADCZENIA_CHOROBA = "331"

#: Kolumny kwot pozycji w kolejności zapisu i odczytu. Jedna lista nazw służy
#: do INSERT-a, SELECT-a i budowy `PozycjaListy`, więc dodanie kwoty to zmiana
#: w jednym miejscu plus migracja.
KWOTY_POZYCJI: tuple[str, ...] = (
    "brutto",
    "podstawa_spoeczna",
    "podstawa_er",
    "emerytalne_ubezpieczonego",
    "rentowe_ubezpieczonego",
    "chorobowe_ubezpieczonego",
    "podstawa_zdrowotnej",
    "zdrowotna",
    "kup",
    "podstawa_pit",
    "zaliczka",
    "netto",
    "emerytalne_platnika",
    "rentowe_platnika",
    "wypadkowe_platnika",
    "fp_fs",
    "fgsp",
    "fep",
    "koszt_pracodawcy",
    "zasilek_platnika",
    "zwolniony_art21",
    "zwolniony_152_154",
    "zwolniony_zasilek_148",
    "zwolniony_zasilek_152_154",
    "natura",
    "autorskie",
    "kup_autorski",
    "ppk_pracodawcy",
    "ppk_uczestnika",
    "ppk_przychod",
)

#: Kwoty pozycji zapisywane przy pozycji dla kolejnych list tej samej osoby w miesiącu wypłaty (`sumy_miesiaca_osoby`).
#: Nie są w `KWOTY_POZYCJI`: pozycje sprzed migracji 0268 mają je puste (NULL), a odczyt kwot zamienia każdą na `Decimal`.
KWOTY_MIESIECZNE: tuple[str, ...] = ("kup_staly", "pomniejszenie_pit2")

_KOLUMNY_POZYCJI = (
    "id",
    "lista_plac_id",
    "umowa_placowa_id",
    *KWOTY_POZYCJI,
    "kod_tytulu",
    "data_rachunku",
)

#: Podstawa zaliczki zapisana na pozycji w chwili policzenia (migracja 0241). Od niej zależy, do której
#: deklaracji pozycja wchodzi: zaliczka rezydenta i etat do PIT-4R, PIT-11 i PIT-8AR, ryczałt nierezydenta
#: (art. 29 ust. 1 pkt 1 PIT) do IFT i do wiersza 1 PIT-8AR. Bieżąca rezydencja osoby tu nie wchodzi: zmiana wpisu po
#: zatwierdzeniu nie przenosi pobranego podatku między deklaracjami.
PODSTAWA_REZYDENT = "rezydent"
PODSTAWA_RYCZALT_NIEREZYDENTA = "ryczalt_20"
#: Rodzaje umowy, których wynagrodzenie nierezydenta idzie ryczałtem 20 % (art. 29 ust. 1 pkt 1 PIT obejmuje
#: art. 13 pkt 2 i 6-9, w tym członków zarządu z pkt 7). Jeden zbiór dla listy, zapisu podstawy, zatwierdzenia,
#: deklaracji i zestawienia IFT.
RODZAJE_RYCZALTU_NIEREZYDENTA: tuple[str, ...] = ("umowa_zlecenia", "umowa_o_dzielo", "powolanie")
#: Warunek SQL na `pozycja_listy_plac p`: zaliczka rezydenta, czyli etat i zlecenie, dzieło albo powołanie (także ryczałtowe).
SQL_ZALICZKA_REZYDENTA = f"p.podstawa_zaliczki = '{PODSTAWA_REZYDENT}'"
#: Zaliczka ze skali, idzie do PIT-4R i PIT-11: rezydent bez ryczałtu 12 % na pozycji.
SQL_ZALICZKA_SKALI = f"{SQL_ZALICZKA_REZYDENTA} AND p.ryczalt_zlecenia = 0"
#: Ryczałt 12 % zlecenia, dzieła i powołania, idzie do PIT-8AR (wiersz 6). Flaga zapisana przy liczeniu pozycji.
SQL_RYCZALT_ZLECENIA = f"{SQL_ZALICZKA_REZYDENTA} AND p.ryczalt_zlecenia = 1"
#: Warunek SQL na `pozycja_listy_plac p`: ryczałt nierezydenta, idzie do IFT i do wiersza 1 PIT-8AR.
SQL_RYCZALT_NIEREZYDENTA = f"p.podstawa_zaliczki = '{PODSTAWA_RYCZALT_NIEREZYDENTA}'"


@dataclass(frozen=True)
class ListaPlac:
    """Dokument listy płac za jeden miesiąc należności."""

    id: int
    miesiac_naleznosci: str
    data_wyplaty: date
    numer: str
    status: str
    nieobecnosci: str
    #: Wpis KPiR wynagrodzeń pracowniczych (miesiąc należności).
    kpir_wpis_pracownikow_id: int | None
    #: Wpis KPiR zleceń i zarządu (dzień dowodu); tylko lista mieszana albo sama zlecenia.
    kpir_wpis_zlecenia_id: int | None
    dekret_id: int | None
    zatwierdzono_dnia: date | None = None
    #: Dzień przekazania wpłat PPK pracodawcy tej listy do instytucji finansowej; None znaczy termin z ustawy.
    data_przekazania_ppk: date | None = None
    #: Lista liczona według zasad od migracji 0217: przychód PPK wchodzi w miesiącu przekazania.
    ppk_od_nastepnego: bool = False


@dataclass(frozen=True)
class PozycjaListy:
    """Jedna umowa na liście ze wszystkimi kwotami wyniku (po zaokrągleniach)."""

    id: int
    lista_plac_id: int
    umowa_id: int

    brutto: Decimal
    podstawa_spoeczna: Decimal
    podstawa_er: Decimal
    emerytalne_ubezpieczonego: Decimal
    rentowe_ubezpieczonego: Decimal
    chorobowe_ubezpieczonego: Decimal
    podstawa_zdrowotnej: Decimal
    zdrowotna: Decimal
    kup: Decimal
    podstawa_pit: Decimal
    zaliczka: Decimal
    netto: Decimal
    emerytalne_platnika: Decimal
    rentowe_platnika: Decimal
    wypadkowe_platnika: Decimal
    fp_fs: Decimal
    fgsp: Decimal
    #: Składka na FEP (art. 36 ust. 1 ustawy o emeryturach pomostowych), koszt płatnika; zero bez znacznika.
    fep: Decimal
    koszt_pracodawcy: Decimal
    zasilek_platnika: Decimal
    zwolniony_art21: Decimal
    zwolniony_152_154: Decimal
    #: Część `zwolniony_art21` przypadająca na zasiłek macierzyński (PIT-11 P_113); reszta to wynagrodzenie.
    #: None: wpis sprzed migracji 0267 bez podziału, którego program nie zgaduje.
    zwolniony_zasilek_148: Decimal | None
    #: Część `zwolniony_152_154` przypadająca na zasiłek macierzyński (PIT-11 P_117); reszta to wynagrodzenie.
    #: None: jak przy `zwolniony_zasilek_148`.
    zwolniony_zasilek_152_154: Decimal | None
    natura: Decimal
    #: Część brutto z praw autorskich (PIT-11 P_34); 0 bez udziału. Pozycje sprzed 0343 mają 0.
    autorskie: Decimal
    kup_autorski: Decimal
    ppk_pracodawcy: Decimal
    ppk_uczestnika: Decimal
    #: Przychód PPK tej pozycji w miesiącu wypłaty tej listy (wpłaty PPK z przekazań, a dla list sprzed 0217 własna wpłata).
    ppk_przychod: Decimal

    kod_tytulu: str | None
    #: Data rachunku zlecenia albo zarządu (dowód kosztu w KPiR); None, gdy nie wpisano.
    data_rachunku: date | None = None
    #: Dni przepracowane w części miesiąca (umowa o pracę zatrudnionego od połowy miesiąca);
    #: None znaczy pełny miesiąc.
    dni_przepracowane: int | None = None
    #: Podstawa zaliczki: 'rezydent' (skala jak dla rezydenta) albo 'ryczalt_20' (zlecenie i dzieło nierezydenta);
    #: None to pozycja sprzed zapisu podstawy, której zatwierdzenie nie przepuszcza.
    podstawa_zaliczki: str | None = None
    #: Punkt zwolnienia 152–154 zapisany przy liczeniu (`powrot_152`, `rodzina_153`, `emeryt_154`); None, gdy pozycja
    #: nie ma zwolnienia z tych punktów. PIT-11 czyta go stąd, nie z bieżącej karty zwolnienia (migracja 0302).
    rodzaj_152_154: str | None = None
    #: Rodzaj umowy z chwili naliczenia (migracja 0343). None: pozycja sprzed migracji, której dziennik nie pozwala
    #: uzupełnić z karty. Deklaracje i sumy z niej rodzaju nie wyprowadzają; wpisuje go `ustaw_rodzaj_umowy`.
    rodzaj_umowy: str | None = None
    #: Zlecenie, dzieło albo powołanie liczone ryczałtem 12 % (art. 30 ust. 1 pkt 5a), zapisane przy liczeniu pozycji (migracja 0404).
    ryczalt_zlecenia: bool = False
    #: Należność od uczestnika: zaliczka z przychodu PPK po ustaniu umowy, którą płatnik wpłacił z własnych
    #: środków (potwierdzona pozycja). Netto takiej pozycji to 0, a ta kwota nie jest wypłatą. Zero, gdy brak.
    naleznosc_od_uczestnika: Decimal = Decimal("0")
    #: Podstawa składki chorobowej po przycięciu do limitu, zapisana przy liczeniu. None: pozycja sprzed migracji 0476,
    #: której przyciętej podstawy program nie zna; RCA ją odtwarza tylko tam, gdzie limit nie został przekroczony.
    podstawa_chorobowa: Decimal | None = None
    #: Zwolnienie z FP i FGŚP działało przy liczeniu pozycji (migracja 0482). None: pozycja sprzed tej kolumny.
    zwolniona_fp: bool | None = None
    #: Składki FP, FS albo FGŚP bez stawki z ustawy budżetowej: wpisano zero, do przeliczenia (migracja 0521).
    skladki_fp_fgsp_nieznane: bool = False


def wstaw_liste(
    conn: sqlite3.Connection,
    *,
    miesiac_naleznosci: str,
    data_wyplaty: date,
    numer: str,
    nieobecnosci: str = "brak",
) -> int:
    kursor = conn.execute(
        "INSERT INTO lista_plac (miesiac_naleznosci, data_wyplaty, numer, nieobecnosci, ppk_od_nastepnego) "
        "VALUES (?, ?, ?, ?, 1)",
        (miesiac_naleznosci, data_wyplaty.isoformat(), numer.strip(), nieobecnosci),
    )
    return wymagany_lastrowid(kursor)


def _z_wiersza_listy(w: tuple) -> ListaPlac:
    return ListaPlac(
        id=int(w[0]),
        miesiac_naleznosci=w[1],
        data_wyplaty=date.fromisoformat(w[2]),
        numer=w[3],
        status=w[4],
        nieobecnosci=w[5],
        kpir_wpis_pracownikow_id=None if w[6] is None else int(w[6]),
        kpir_wpis_zlecenia_id=None if w[7] is None else int(w[7]),
        dekret_id=None if w[8] is None else int(w[8]),
        zatwierdzono_dnia=None if w[9] is None else date.fromisoformat(w[9]),
        data_przekazania_ppk=None if w[10] is None else date.fromisoformat(w[10]),
        ppk_od_nastepnego=bool(w[11]),
    )


_SQL_LISTY = (
    "SELECT id, miesiac_naleznosci, data_wyplaty, numer, status, nieobecnosci, "
    "kpir_wpis_pracownikow_id, kpir_wpis_zlecenia_id, dekret_id, zatwierdzono_dnia, "
    "data_przekazania_ppk, ppk_od_nastepnego FROM lista_plac"
)


def odczytaj_liste(conn: sqlite3.Connection, lista_id: int) -> ListaPlac | None:
    w = conn.execute(_SQL_LISTY + " WHERE id = ?", (lista_id,)).fetchone()
    return None if w is None else _z_wiersza_listy(w)


def lista_list(conn: sqlite3.Connection) -> list[ListaPlac]:
    wiersze = conn.execute(_SQL_LISTY + " ORDER BY id DESC").fetchall()
    return [_z_wiersza_listy(w) for w in wiersze]


def zatwierdz(conn: sqlite3.Connection, lista_id: int, dnia: date) -> None:
    """Status i dzień zatwierdzenia w jednym UPDATE: dzień jest dowodem dla KPiR
    (zlecenie i zarząd, art. 22 ust. 6b), więc nie może rozjechać się ze statusem."""
    conn.execute(
        "UPDATE lista_plac SET status = ?, zatwierdzono_dnia = ? WHERE id = ?",
        (STATUS_ZATWIERDZONA, dnia.isoformat(), lista_id),
    )


def ustaw_wpisy_kpir(
    conn: sqlite3.Connection,
    lista_id: int,
    *,
    pracownikow_id: int | None,
    zlecenia_id: int | None,
) -> None:
    """Wiąże listę z wpisami KPiR (pracownicy, zlecenia i zarząd). CHECK w tabeli
    zabrania wiązania KPiR razem z dekretem."""
    conn.execute(
        "UPDATE lista_plac SET kpir_wpis_pracownikow_id = ?, kpir_wpis_zlecenia_id = ? "
        "WHERE id = ?",
        (pracownikow_id, zlecenia_id, lista_id),
    )


def ustaw_dekret(conn: sqlite3.Connection, lista_id: int, dekret_id: int) -> None:
    """Wiąże listę z dekretem ksiąg handlowych. CHECK w tabeli zabrania drugiego wiązania (KPiR)."""
    conn.execute("UPDATE lista_plac SET dekret_id = ? WHERE id = ?", (dekret_id, lista_id))


def stan_zatwierdzonych_osoby(conn: sqlite3.Connection, ubezpieczony_id: int, *, lata: tuple[int, int]) -> str:
    """Id pozycji ZATWIERDZONYCH list tej osoby z wypłatą albo należnością w `lata`, rosnąco, po przecinku.

    Pozycja liczy narastanie (przychód, podstawę, zwolnienie, KUP, 30-krotność) z tych pozycji w chwili dodania.
    Zatwierdzona pozycja się nie zmienia, więc sam zbiór jej id opisuje stan, na którym liczono. `wstaw_pozycje`
    zapisuje ten zbiór, a zatwierdzenie porównuje go z obecnym."""
    wiersze = conn.execute(
        "SELECT p.id FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = 'zatwierdzona' "
        "AND (substr(l.data_wyplaty, 1, 4) IN (?, ?) OR substr(l.miesiac_naleznosci, 1, 4) IN (?, ?)) "
        "AND p.umowa_placowa_id IN (SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?) "
        "ORDER BY p.id",
        (str(lata[0]), str(lata[1]), str(lata[0]), str(lata[1]), ubezpieczony_id),
    ).fetchall()
    return ",".join(str(w[0]) for w in wiersze)


def stan_pozycji(conn: sqlite3.Connection, pozycja_id: int) -> str | None:
    """Zapisany przy dodaniu stan zatwierdzonych list osoby albo `None` dla pozycji sprzed migracji 0339."""
    w = conn.execute("SELECT stan_zatwierdzonych FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()
    return None if w is None else w[0]


def wstaw_pozycje(
    conn: sqlite3.Connection,
    *,
    lista_plac_id: int,
    umowa_id: int,
    kwoty: dict[str, Decimal],
    data_rachunku: date | None,
    godziny: Decimal | None,
    dni_przepracowane: int | None,
    podstawa_zaliczki: str,
    rodzaj_umowy: str,
    stan_zatwierdzonych: str,
    podstawa_chorobowa: Decimal,
    zwolniona_fp: bool | None = None,
    skladki_fp_fgsp_nieznane: bool = False,
    naleznosc_od_uczestnika: Decimal = Decimal("0"),
    rodzaj_152_154: str | None,
    ryczalt_zlecenia: bool,
) -> int:
    """Zapisuje pozycję z kwotami `place.obliczenia.WynikPozycji` jako słownikiem
    po nazwach z `KWOTY_POZYCJI`. Kod tytułu wstawia dopiero zatwierdzenie.
    `godziny` to wejście pozycji, zapisane z dwoma miejscami po przecinku.
    Przed przecinkiem są co najmniej dwie cyfry (zero wiodące przy jednocyfrowych), bo CHECK
    kolumny `godziny` z migracji 0147 odrzuca zapis jednej cyfry, np. „4.00”.
    `rodzaj_umowy` (migracja 0343) i `rodzaj_152_154` (migracja 0302) to rodzaj umowy i punkt zwolnienia z chwili
    naliczenia: deklaracje czytają je z pozycji, a nie z bieżącej karty."""
    nazwy = (*KWOTY_POZYCJI, *KWOTY_MIESIECZNE)
    kolumny = ", ".join(nazwy)
    placeholdery = ", ".join("?" for _ in nazwy)
    wartosci = [str(kwoty[nazwa]) for nazwa in nazwy]
    wartosci_zapisu = (
        lista_plac_id,
        umowa_id,
        *wartosci,
        None if data_rachunku is None else data_rachunku.isoformat(),
        None if godziny is None else f"{godziny:05.2f}",
        dni_przepracowane,
        podstawa_zaliczki,
        rodzaj_umowy,
        rodzaj_152_154,
        stan_zatwierdzonych,
        int(ryczalt_zlecenia),
        str(naleznosc_od_uczestnika),
        str(podstawa_chorobowa),
        None if zwolniona_fp is None else int(zwolniona_fp),
        int(skladki_fp_fgsp_nieznane),
    )
    znaki = ", ".join("?" for _ in wartosci_zapisu)
    kursor = conn.execute(
        f"INSERT INTO pozycja_listy_plac (lista_plac_id, umowa_placowa_id, {kolumny}, "
        f"data_rachunku, godziny, dni_przepracowane, podstawa_zaliczki, rodzaj_umowy, rodzaj_152_154, "
        f"stan_zatwierdzonych, ryczalt_zlecenia, naleznosc_od_uczestnika, podstawa_chorobowa, zwolniona_fp, "
        f"skladki_fp_fgsp_nieznane) VALUES ({znaki})",
        wartosci_zapisu,
    )
    return wymagany_lastrowid(kursor)


def ustaw_kod_tytulu(conn: sqlite3.Connection, pozycja_id: int, kod_tytulu: str) -> None:
    conn.execute(
        "UPDATE pozycja_listy_plac SET kod_tytulu = ? WHERE id = ?",
        (kod_tytulu, pozycja_id),
    )


_INDEKS_KWOTY = {nazwa: indeks for indeks, nazwa in enumerate(KWOTY_POZYCJI, start=3)}
_PODZIAL_ZASILKU = frozenset({"zwolniony_zasilek_148", "zwolniony_zasilek_152_154"})


def _kwota_podzialu(surowa: str | None) -> Decimal | None:
    # NULL to wpis bez podziału zwolnienia: zero udawałoby fakt, którego program nie zna.
    return None if surowa is None else Decimal(surowa)


#: Kolumny w kolejności, której wymaga `_z_wiersza_pozycji`. Każde zapytanie o pozycje bierze ten sam zestaw.
_KOLUMNY_ODCZYTU = (
    *_KOLUMNY_POZYCJI,
    "dni_przepracowane",
    "podstawa_zaliczki",
    "rodzaj_152_154",
    "rodzaj_umowy",
    "ryczalt_zlecenia",
    "naleznosc_od_uczestnika",
    "podstawa_chorobowa",
    "zwolniona_fp",
    "skladki_fp_fgsp_nieznane",
)


def _z_wiersza_pozycji(w: tuple) -> PozycjaListy:
    wartosci = {
        nazwa: Decimal(w[indeks])
        for indeks, nazwa in enumerate(KWOTY_POZYCJI, start=3)
        if nazwa not in _PODZIAL_ZASILKU
    }
    # `kod_tytulu`, `data_rachunku`, `dni_przepracowane`, `podstawa_zaliczki`, `rodzaj_152_154`, `rodzaj_umowy`,
    # `ryczalt_zlecenia`, `naleznosc_od_uczestnika`, `podstawa_chorobowa`, `zwolniona_fp` i `skladki_fp_fgsp_nieznane`
    # są ostatnimi kolumnami zapytania.
    (
        kod_tytulu, data_rachunku, dni, podstawa, rodzaj, rodzaj_umowy, ryczalt, naleznosc, chorobowa, zwolniona,
        nieznane,
    ) = w[-11:]
    return PozycjaListy(
        id=int(w[0]),
        lista_plac_id=int(w[1]),
        umowa_id=int(w[2]),
        **wartosci,
        zwolniony_zasilek_148=_kwota_podzialu(w[_INDEKS_KWOTY["zwolniony_zasilek_148"]]),
        zwolniony_zasilek_152_154=_kwota_podzialu(w[_INDEKS_KWOTY["zwolniony_zasilek_152_154"]]),
        kod_tytulu=None if kod_tytulu is None else str(kod_tytulu),
        data_rachunku=None if data_rachunku is None else date.fromisoformat(data_rachunku),
        dni_przepracowane=None if dni is None else int(dni),
        podstawa_zaliczki=None if podstawa is None else str(podstawa),
        rodzaj_152_154=None if rodzaj is None else str(rodzaj),
        rodzaj_umowy=None if rodzaj_umowy is None else str(rodzaj_umowy),
        ryczalt_zlecenia=bool(ryczalt),
        naleznosc_od_uczestnika=Decimal(str(naleznosc)),
        podstawa_chorobowa=None if chorobowa is None else Decimal(str(chorobowa)),
        zwolniona_fp=None if zwolniona is None else bool(zwolniona),
        skladki_fp_fgsp_nieznane=bool(nieznane),
    )


def pozycje_listy(conn: sqlite3.Connection, lista_id: int) -> list[PozycjaListy]:
    wiersze = conn.execute(
        "SELECT " + ", ".join(_KOLUMNY_ODCZYTU)
        + " FROM pozycja_listy_plac WHERE lista_plac_id = ? ORDER BY id",
        (lista_id,),
    ).fetchall()
    return [_z_wiersza_pozycji(w) for w in wiersze]


def narastajaco_osoby(
    conn: sqlite3.Connection,
    ubezpieczony_id: int,
    *,
    rok: int,
    wedlug: str,
) -> tuple[Decimal, Decimal]:
    """(suma przychodu = brutto + zasiłek płatnika + wpłata PPK pracodawcy, suma podstawy emerytalnej i rentowej po limicie)
    osoby z POZYCJI LIST ZATWIERDZONYCH, narastająco w roku kalendarzowym. Zasiłek płatnika to przychód z innych źródeł
    (art. 20 ust. 2 ustawy o PIT), a wpłata PPK pracodawcy to świadczenie ponoszone za pracownika
    (art. 12 ust. 1 ustawy o PIT); przychód narasta z nimi razem, podstawy składek ich nie mają.

    `wedlug` rozstrzyga, który rok liczy dana kwota: 'data_wyplaty' dla
    przychodów PIT (przychód powstaje w dniu wypłaty) albo
    'miesiac_naleznosci' dla podstawy składki 30-krotności (składka jest
    za miesiąc należności). Pozycje list roboczych nie trafiają do sumy —
    przepisy progów liczą przychody nabyte, nie zapowiedziane; przed
    zatwierdzeniem listy jej pozycje dochodzą osobno.
    """
    if wedlug not in ("data_wyplaty", "miesiac_naleznosci"):
        raise ValueError(f"Nieznana kolumna roku: {wedlug!r}.")
    # Suma kwot dziesiętnych idzie w Pythonie: SUM() w SQLite zamienia
    # teksty na liczby binarne i grosze mogłyby się rozjechać.
    wiersze = conn.execute(
        "SELECT p.brutto, p.zasilek_platnika, p.ppk_przychod, p.podstawa_er "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = 'zatwierdzona' "
        f"AND substr(l.{wedlug}, 1, 4) = ? "
        "AND p.umowa_placowa_id IN "
        "(SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?)",
        (str(rok), ubezpieczony_id),
    ).fetchall()
    return (
        sum((Decimal(w[0]) + Decimal(w[1]) + Decimal(w[2]) for w in wiersze), Decimal(0)),
        sum((Decimal(w[3]) for w in wiersze), Decimal(0)),
    )


#: Kolumny pozycji, z których sumuje się osobą w roku wypłaty (art. 21 ust. 44, art. 22 ust. 9a,
#: art. 31c ust. 3). Tylko te nazwy trafiają do SQL.
_KOLUMNY_ROCZNE = frozenset({"zwolniony_art21", "zwolniony_152_154", "podstawa_pit"})


def suma_roku_wyplaty_osoby(
    conn: sqlite3.Connection, ubezpieczony_id: int, *, rok: int, kolumna: str
) -> Decimal:
    """Suma kolumny `kolumna` pozycji osoby z ZATWIERDZONYCH list z wypłatą w `rok`
    (przychód powstaje w dniu wypłaty). Pozycje list roboczych nie wchodzą do sumy."""
    if kolumna not in _KOLUMNY_ROCZNE:
        raise ValueError(f"Nieznana kolumna roczna: {kolumna!r}.")
    wiersze = conn.execute(
        f"SELECT p.{kolumna} "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = 'zatwierdzona' "
        "AND substr(l.data_wyplaty, 1, 4) = ? "
        "AND p.umowa_placowa_id IN "
        "(SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?)",
        (str(rok), ubezpieczony_id),
    ).fetchall()
    # Suma w Pythonie z Decimal, jak w `narastajaco_osoby`: SUM() w SQLite gubi grosze.
    return sum((Decimal(w[0]) for w in wiersze), Decimal(0))


def zatwierdzone_miesiace_umowy(conn: sqlite3.Connection, umowa_id: int) -> list[tuple[str, int]]:
    """Miesiące należności zatwierdzonych list z pozycją tej umowy, która niesie kod tytułu (składki do DRA),
    z numerem listy, rosnąco.

    Miesiąc wypłaty tu nie wchodzi: DRA za ten miesiąc wymaga osoby z listy także po końcu umowy
    (`place.kartoteka.czy_platnik_skladek`), więc skrócenie umowy go nie wycina. Pozycja bez kodu (dzieło bez
    składek) nie ma składek do DRA i nie blokuje zmiany dat."""
    wiersze = conn.execute(
        "SELECT l.miesiac_naleznosci, l.id FROM pozycja_listy_plac AS p "
        "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = ? AND p.umowa_placowa_id = ? AND p.kod_tytulu IS NOT NULL",
        (STATUS_ZATWIERDZONA, umowa_id),
    ).fetchall()
    return sorted((str(miesiac), int(lista_id)) for miesiac, lista_id in wiersze)


def pozycje_miesiaca_zatwierdzone(
    conn: sqlite3.Connection, umowa_id: int, *, miesiac_naleznosci: str, rok_wyplaty: int
) -> list[PozycjaListy]:
    """Pozycje tej umowy z ZATWIERDZONYCH list za `miesiac_naleznosci` z wypłatą w `rok_wyplaty`, w kolejności
    zapisu. Druga wypłata w miesiącu liczy z nich limit art. 83 narastająco; listy robocze się nie liczą."""
    wiersze = conn.execute(
        "SELECT " + ", ".join(f"p.{kolumna}" for kolumna in _KOLUMNY_ODCZYTU)
        + " FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = 'zatwierdzona' AND l.miesiac_naleznosci = ? "
        "AND substr(l.data_wyplaty, 1, 4) = ? AND p.umowa_placowa_id = ? ORDER BY p.id",
        (miesiac_naleznosci, str(rok_wyplaty), umowa_id),
    ).fetchall()
    return [_z_wiersza_pozycji(w) for w in wiersze]


def dochod_pit_narastajaco_osoby(conn: sqlite3.Connection, ubezpieczony_id: int, *, rok: int) -> Decimal:
    """Dochod PIT (podstawa zaliczki po KUP i składkach) osoby z POZYCJI LIST ZATWIERDZONYCH, narastająco
    w roku wypłaty, tylko z umów o pracę. Od niego zależy, która część zaliczki wchodzi w 32 % (art. 32 ust. 2
    ustawy o PIT). Zlecenie, dzieło i powołanie idą art. 41 ust. 1 po 12 % bez tego progu, więc do sumy nie wchodzą.
    Pozycje list roboczych się nie liczą, jak w `narastajaco_osoby`."""
    odmow_bez_rodzaju(conn, ubezpieczony_id=ubezpieczony_id, wyplaty_od=date(rok, 1, 1), wyplaty_do=date(rok, 12, 31))
    wiersze = conn.execute(
        "SELECT p.podstawa_pit "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
        "WHERE l.status = 'zatwierdzona' AND substr(l.data_wyplaty, 1, 4) = ? "
        "AND p.rodzaj_umowy = 'umowa_o_prace' AND u.ubezpieczony_id = ?",
        (str(rok), ubezpieczony_id),
    ).fetchall()
    # Suma w Pythonie z Decimal, jak w `suma_roku_wyplaty_osoby`: SUM() w SQLite gubi grosze.
    return sum((Decimal(w[0]) for w in wiersze), Decimal(0))


@dataclass(frozen=True)
class SumyMiesiacaOsoby:
    """Suma pozycji jednej osoby za miesiąc wypłaty z list ZATWIERDZONYCH tego miesiąca i z listy, która właśnie
    jest liczona. Roboczej listy innej niż ta nie liczy się: porzucona robocza nie zabiera KUP ani pomniejszenia.
    Druga lista w miesiącu widzi KUP i pomniejszenie, które zużyła pierwsza.

    `kup_staly` to suma stałego KUP tylko z pozycji tego samego tytułu (rodzaju umowy). KUP ze stosunku pracy
    i z powołania to osobne kwoty miesięczne (art. 22 ust. 2 pkt 1 i ust. 9 pkt 5 ustawy o PIT). `fp_fs`, `podstawa`
    i `pomniejszenie_pit2` są na całą osobę: FP liczy się od łącznej podstawy, a pomniejszenie z art. 31b
    dotyczy osoby.

    `pomniejszenie_nieznane` to pozycja z PIT-2 sprzed migracji 0268, bez zapisanego pomniejszenia: ile z niego
    zużyto, nie da się odtworzyć. Pozycja bez PIT-2 nie ma pomniejszenia, więc nie ma czego odtwarzać.
    """

    podstawa: Decimal
    #: Podstawa, od której liczy się FP tej osoby: bez podstaw pozycji zwolnionych z FP (migracja 0482).
    podstawa_fp: Decimal
    fp_fs: Decimal
    kup_staly: Decimal
    pomniejszenie_pit2: Decimal
    pomniejszenie_nieznane: bool
    #: Podstawa dobrowolnego chorobowego z tych pozycji (zlecenie z chorobowym w zakresie). Limit art. 20 ust. 3
    #: u.s.u.s. jest na osobę i miesiąc, więc od niego odejmuje się właśnie tę sumę.
    podstawa_chorobowa_dobrowolna: Decimal
    #: (id, numer listy albo jej id tekstem, gdy numeru nie ma) pierwszej listy tego miesiąca z flagą tej osoby.
    skladki_nieznane_lista: tuple[int, str] | None = None


def _kup_staly_pozycji(
    kup_staly: str | None, *, kup_umowy: str, rodzaj: str, kup: str, kup_autorski: str
) -> Decimal:
    """Stały KUP pozycji. Pozycja sprzed migracji 0268 nie ma zapisanej kolumny `kup_staly`, ale wynika ona
    z kolumn zapisanych: `kup` to stały KUP plus KUP z praw autorskich (`kup_autorski`). Stały KUP jest tylko
    przy KUP podstawowym albo podwyższonym; `tworca` w umowie o pracę liczy się jak podstawowy (jak w usłudze).
    Gdy pozycja miała zwolnienie z art. 21, obie kolumny są już pomniejszone o udział, więc wynik może różnić się
    od pierwotnego stałego KUP o grosz."""
    if kup_staly is not None:
        return Decimal(kup_staly)
    kup_bazowy = kup_umowy
    if kup_umowy == "tworca":
        kup_bazowy = "podstawowe" if rodzaj == "umowa_o_prace" else "procent20"
    if kup_bazowy not in ("podstawowe", "podwyzszone"):
        return Decimal(0)
    return max(Decimal(0), Decimal(kup) - Decimal(kup_autorski))


def sumy_miesiaca_osoby(
    conn: sqlite3.Connection, ubezpieczony_id: int, *, miesiac: str, rodzaj: str, lista_id: int
) -> SumyMiesiacaOsoby:
    """Sumy pozycji osoby z wypłatami w `miesiac` (RRRR-MM) z list zatwierdzonych i z listy `lista_id`.
    Ten sam klucz miesiąca co DRA (`_listy_dra`): miesiąc wypłaty. `rodzaj` to tytuł nowej pozycji, dla którego
    liczy się stały KUP."""
    pierwszy = date.fromisoformat(f"{miesiac}-01")
    odmow_bez_rodzaju(
        conn,
        ubezpieczony_id=ubezpieczony_id,
        wyplaty_od=pierwszy,
        wyplaty_do=pierwszy.replace(day=calendar.monthrange(pierwszy.year, pierwszy.month)[1]),
    )
    wiersze = conn.execute(
        "SELECT p.podstawa_spoeczna, p.fp_fs, p.kup_staly, p.pomniejszenie_pit2, p.kup, p.kup_autorski, "
        "p.rodzaj_umowy, u.kup, u.pit2, "
        "EXISTS (SELECT 1 FROM zakres_skladek_umowy AS z "
        "WHERE z.umowa_placowa_id = u.id AND z.skladka = 'chorobowe'), p.zwolniona_fp, "
        "p.skladki_fp_fgsp_nieznane, l.numer, l.id "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
        "WHERE substr(l.data_wyplaty, 1, 7) = ? AND u.ubezpieczony_id = ? "
        "AND (l.status = 'zatwierdzona' OR l.id = ?)",
        (miesiac, ubezpieczony_id, lista_id),
    ).fetchall()
    kup_staly = Decimal(0)
    pomniejszenie = Decimal(0)
    nieznane = False
    podstawa_chorobowa = Decimal(0)
    podstawa_fp = Decimal(0)
    skladki_nieznane: tuple[int, str] | None = None
    for (
        podstawa_w, _fp, kup_staly_w, pomniejszenie_w, kup, kup_autorski, rodzaj_w, kup_umowy, pit2, chorobowe_w,
        zwolniona_w, nieznane_w, numer_w, lista_w,
    ) in wiersze:
        # Podstawa pozycji zwolnionej z FP nie wchodzi do podstawy, od której następna pozycja liczy FP. NULL to
        # pozycja sprzed migracji 0482: jej podstawa liczy się jak dotychczas.
        if nieznane_w == 1 and skladki_nieznane is None:
            skladki_nieznane = (int(lista_w), str(numer_w) if numer_w else str(lista_w))
        if zwolniona_w != 1:
            podstawa_fp += Decimal(podstawa_w)
        if rodzaj_w == "umowa_zlecenia" and chorobowe_w:
            podstawa_chorobowa += Decimal(podstawa_w)
        if rodzaj_w == rodzaj:
            kup_staly += _kup_staly_pozycji(
                kup_staly_w, kup_umowy=kup_umowy, rodzaj=rodzaj_w, kup=kup, kup_autorski=kup_autorski
            )
        if pomniejszenie_w is not None:
            pomniejszenie += Decimal(pomniejszenie_w)
        elif pit2:
            nieznane = True
    return SumyMiesiacaOsoby(
        podstawa=sum((Decimal(w[0]) for w in wiersze), Decimal(0)),
        podstawa_fp=podstawa_fp,
        fp_fs=sum((Decimal(w[1]) for w in wiersze), Decimal(0)),
        kup_staly=kup_staly,
        pomniejszenie_pit2=pomniejszenie,
        pomniejszenie_nieznane=nieznane,
        podstawa_chorobowa_dobrowolna=podstawa_chorobowa,
        skladki_nieznane_lista=skladki_nieznane,
    )


def obciazenie_limitu_kup_roku(conn: sqlite3.Connection, ubezpieczony_id: int, *, rok: int) -> Decimal:
    """Suma z zatwierdzonych list roku wypłaty, która zajmuje roczny limit art. 22 ust. 9a: KUP z ust. 9
    pkt 1–3 i przychód zwolniony ze stosunku pracy (ust. 9aa, pkt 148 lit. a i pkt 152–154 w części
    ze stosunku pracy). Zasiłek macierzyński zwolniony z tych punktów (pkt 148 lit. e, pkt 152–153 lit. d) do limitu
    nie wchodzi, więc odejmuje się jego część (`zwolniony_zasilek_*`). Stały KUP pracownika z ust. 2 (250 zł albo 300 zł)
    nie jest w ust. 9 pkt 1–3, więc do limitu wchodzi tylko część autorska: kolumna `kup_autorski`, a nie `kup`,
    która zawiera oba. Zlecenie i dzieło z KUP 20% (pkt 4) i powołanie (pkt 5) limitu nie zajmują; zwolnienie z
    zlecenia (pkt 148 lit. b) też nie, a ich część autorska już jest w `kup_autorski`."""
    odmow_bez_rodzaju(conn, ubezpieczony_id=ubezpieczony_id, wyplaty_od=date(rok, 1, 1), wyplaty_do=date(rok, 12, 31))
    wiersze = conn.execute(
        "SELECT p.kup_autorski, p.zwolniony_art21, p.zwolniony_152_154, p.zwolniony_zasilek_148, "
        "p.zwolniony_zasilek_152_154, p.rodzaj_umowy "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
        "WHERE l.status = 'zatwierdzona' AND substr(l.data_wyplaty, 1, 4) = ? "
        "AND u.ubezpieczony_id = ?",
        (str(rok), ubezpieczony_id),
    ).fetchall()
    suma = Decimal(0)
    for kup_autorski, zwolniony, zwolniony_152, zasilek_148, zasilek_152, rodzaj in wiersze:
        if rodzaj == "umowa_o_prace":
            # Wpis sprzed 0267 bez podziału (NULL) z zwolnieniem: bez podziału nie wiadomo, która część wchodzi do limitu.
            if (zasilek_148 is None and Decimal(zwolniony) > 0) or (zasilek_152 is None and Decimal(zwolniony_152) > 0):
                raise NieprawidloweDaneError(
                    "Zatwierdzona pozycja z przychodem zwolnionym z art. 21 ust. 1 pkt 148 albo 152–154, zapisana "
                    "przed migracją 0267, nie ma podziału na zasiłek macierzyński. Limit roczny z art. 22 ust. 9a "
                    "nie da się policzyć bez zgadywania, więc odmowa.",
                    kod="place.limit",
                )
            suma += (
                Decimal(kup_autorski)
                + (Decimal(zwolniony) - (Decimal(zasilek_148) if zasilek_148 is not None else Decimal(0)))
                + (Decimal(zwolniony_152) - (Decimal(zasilek_152) if zasilek_152 is not None else Decimal(0)))
            )
        else:
            suma += Decimal(kup_autorski)
    return suma


def zwolniono_narastajaco_osoby(conn: sqlite3.Connection, ubezpieczony_id: int, *, rok: int) -> Decimal:
    """Suma przychodów zwolnionych z art. 21 ust. 1 pkt 148 i 152–154 osoby z ZATWIERDZONYCH list,
    według roku wypłaty (przychód powstaje w dniu wypłaty), tak jak limit z art. 21 ust. 44: jeden limit
    na oba zwolnienia."""
    return suma_roku_wyplaty_osoby(conn, ubezpieczony_id, rok=rok, kolumna="zwolniony_art21") + (
        suma_roku_wyplaty_osoby(conn, ubezpieczony_id, rok=rok, kolumna="zwolniony_152_154")
    )


def umowa_ma_pozycje_w_miesiacu(conn: sqlite3.Connection, umowa_id: int, miesiac_naleznosci: str) -> bool:
    """Czy umowa ma pozycję na jakiejkolwiek liście (roboczej lub zatwierdzonej) za ten miesiąc."""
    return (
        conn.execute(
            "SELECT 1 FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
            "WHERE p.umowa_placowa_id = ? AND l.miesiac_naleznosci = ? LIMIT 1",
            (umowa_id, miesiac_naleznosci),
        ).fetchone()
        is not None
    )


def zatwierdzone_miesiace_osoby_od(
    conn: sqlite3.Connection, ubezpieczony_id: int, od_miesiaca: str, *, tylko_umowy_o_prace: bool
) -> list[str]:
    """Miesiące należności zatwierdzonych list od `od_miesiaca` (RRRR-MM) włącznie, na których ta osoba ma pozycję.
    `tylko_umowy_o_prace` zawęża do umowy o pracę (znacznik FEP); wtedy pozycja bez rodzaju w tym okresie to odmowa,
    bo nie wiadomo, czy jest z umowy o pracę, a program tego nie zgaduje. Zmiana danej osoby wpisana wstecz na te
    miesiące nie wejdzie do zatwierdzonej listy."""
    if tylko_umowy_o_prace:
        odmow_bez_rodzaju(conn, ubezpieczony_id=ubezpieczony_id, naleznosci_od=od_miesiaca)
    filtr_rodzaju = " AND p.rodzaj_umowy = 'umowa_o_prace'" if tylko_umowy_o_prace else ""
    return [
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT DISTINCT l.miesiac_naleznosci FROM pozycja_listy_plac AS p "
            "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
            "JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
            f"WHERE l.status = 'zatwierdzona' AND u.ubezpieczony_id = ?{filtr_rodzaju} "
            "AND l.miesiac_naleznosci >= ? ORDER BY l.miesiac_naleznosci",
            (ubezpieczony_id, od_miesiaca),
        ).fetchall()
    ]


def zasilek_w_zatwierdzonej_liscie(
    conn: sqlite3.Connection, umowa_id: int, miesiac_naleznosci: str, *, lista_id: int
) -> int | None:
    """Id zatwierdzonej listy innej niż `lista_id`, na której pozycja tej umowy już wypłaca zasiłek płatnika za
    ten miesiąc, albo None. Tylko zatwierdzona lista zeruje zasiłek kolejnej pozycji: jest ostateczna. Robocza
    może zniknąć razem z zasiłkiem, więc jej się nie zeruje."""
    w = conn.execute(
        "SELECT l.id FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE p.umowa_placowa_id = ? AND l.miesiac_naleznosci = ? AND l.id <> ? AND l.status = 'zatwierdzona' "
        "AND CAST(p.zasilek_platnika AS REAL) > 0 ORDER BY l.id LIMIT 1",
        (umowa_id, miesiac_naleznosci, lista_id),
    ).fetchone()
    return None if w is None else int(w[0])


def ustaw_rodzaj_umowy(conn: sqlite3.Connection, pozycja_id: int, rodzaj: str, obecny: str | None) -> int:
    """Zapisuje rodzaj umowy pozycji, o ile nadal ma rodzaj `obecny` (None: brak rodzaju). Zwraca liczbę zmienionych
    wierszy: 0, gdy rodzaj zmienił się od odczytu. Kwot pozycji nie rusza; rodzaju z karty też nie kopiuje (to robi
    migracja 0343 tylko tam, gdzie dziennik na to pozwala)."""
    kursor = conn.execute(
        "UPDATE pozycja_listy_plac SET rodzaj_umowy = ? WHERE id = ? AND rodzaj_umowy IS ?",
        (rodzaj, pozycja_id, obecny),
    )
    return kursor.rowcount


def ustaw_autorskie(conn: sqlite3.Connection, pozycja_id: int, nowa: str, obecny: str) -> int:
    """Zapisuje brutto z praw autorskich pozycji, o ile nadal ma wartość `obecny`. Zwraca liczbę zmienionych wierszy.
    Pozostałych kwot pozycji nie rusza."""
    kursor = conn.execute(
        "UPDATE pozycja_listy_plac SET autorskie = ? WHERE id = ? AND autorskie = ?",
        (nowa, pozycja_id, obecny),
    )
    return kursor.rowcount


def okresy_bez_rodzaju(conn: sqlite3.Connection) -> dict[str, tuple[int, ...]]:
    """Miesiące wypłaty ('RRRR-MM') ZATWIERDZONYCH list, w których pozycja z podstawą zaliczki rezydenta nie ma
    rodzaju umowy: pozycja sprzed migracji 0343 albo rodzaj zmieniony na karcie po naliczeniu (migracja 0343 uzupełnia
    tylko pozycje bez zmiany rodzaju). Rodzaj decyduje, czy kwota jest zaliczką PIT-4 czy ryczałtem 12 % (PIT-8AR),
    a program go z karty nie zgaduje, więc taki miesiąc nie ma żadnej z tych kwot: sumy go pomijają w całości,
    bo częściowa suma byłaby zaniżeniem. Wartość: numery pozycji tego miesiąca, w kolejności wystąpienia."""
    okresy: dict[str, list[int]] = {}
    for data_wyplaty, pozycja_id in conn.execute(
        "SELECT l.data_wyplaty, p.id FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        f"WHERE l.status = 'zatwierdzona' AND p.rodzaj_umowy IS NULL AND {SQL_ZALICZKA_REZYDENTA} "
        "ORDER BY l.data_wyplaty, p.id"
    ).fetchall():
        okresy.setdefault(str(data_wyplaty)[:7], []).append(int(pozycja_id))
    return {okres: tuple(ids) for okres, ids in okresy.items()}


def komunikat_bez_rodzaju(okres: str, pozycje: tuple[int, ...]) -> str:
    """Jeden komunikat ekranów za miesiąc `okres` bez kwot z powodu pozycji bez rodzaju. Bez kwoty, bo kwota bez
    rodzaju byłaby zgadywaniem; wskazuje polecenie, którym właściciel wpisuje rodzaj z dokumentów."""
    numery = ", ".join(str(p) for p in pozycje)
    polecenia = "; ".join(f"`place lista pozycja-rodzaj --id {p} --rodzaj R`" for p in pozycje)
    return (
        f"PIT-4 i PIT-8AR za wypłatę {okres} nie policzone: pozycja listy nr {numery} nie ma rodzaju "
        "umowy (sprzed migracji 0343 albo rodzaj zmieniono na karcie po naliczeniu), a program go nie zgaduje. "
        "Wpisz rodzaj (umowa_o_prace, umowa_zlecenia, powolanie albo umowa_o_dzielo): "
        f"{polecenia}. Kwoty tego miesiąca pojawią się po wpisaniu rodzaju."
    )


_SQL_BEZ_RODZAJU = (
    "SELECT p.id, l.miesiac_naleznosci FROM pozycja_listy_plac AS p "
    "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
    "JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
    "WHERE l.status = 'zatwierdzona' AND p.rodzaj_umowy IS NULL"
)


def odmow_bez_rodzaju(
    conn: sqlite3.Connection,
    *,
    ubezpieczony_id: int | None = None,
    wyplaty_od: date | None = None,
    wyplaty_do: date | None = None,
    naleznosci_od: str | None = None,
) -> None:
    """Odmowa, gdy pozycja ZATWIERDZONEJ listy nie ma rodzaju umowy (pozycja sprzed migracji 0343, po zmianie rodzaju
    na karcie). Sumy i deklaracje nie wyprowadzają go z karty, więc nie pominą takiej pozycji po cichu: odmawiają
    i podają polecenie. `ubezpieczony_id` zawęża odmowę do jednej osoby, `wyplaty_od`/`wyplaty_do` do wypłat z okresu."""
    sql = _SQL_BEZ_RODZAJU
    parametry: tuple[object, ...] = ()
    if ubezpieczony_id is not None:
        sql += " AND u.ubezpieczony_id = ?"
        parametry += (ubezpieczony_id,)
    if wyplaty_od is not None and wyplaty_do is not None:
        sql += " AND l.data_wyplaty BETWEEN ? AND ?"
        parametry += (wyplaty_od.isoformat(), wyplaty_do.isoformat())
    if naleznosci_od is not None:
        sql += " AND l.miesiac_naleznosci >= ?"
        parametry += (naleznosci_od,)
    wiersze = conn.execute(sql + " ORDER BY p.id", parametry).fetchall()
    if wiersze:
        wykaz = ", ".join(f"nr {pozycja} (lista za {miesiac})" for pozycja, miesiac in wiersze)
        raise NieprawidloweDaneError(
            f"Pozycje zatwierdzonych list bez rodzaju umowy: {wykaz}. Rodzaj z chwili naliczenia nie jest zapisany "
            "(pozycja sprzed migracji 0343, a rodzaj umowy zmieniono na karcie po naliczeniu). Program go nie zgaduje: "
            "wpisz rodzaj poleceniem `place lista pozycja-rodzaj --id N --rodzaj R`, a potem ponów polecenie.",
            kod="place.rodzaj",
        )


def lata_pozycji_zaliczki_skali(conn: sqlite3.Connection) -> set[int]:
    """Lata zatwierdzonych list z pozycją wchodzącą do PIT-4R (zaliczka skali, bez zleceń z ryczałtem 12 %).
    Rok z listą z wypłatą, która nie ma takiej pozycji, nie ma PIT-4R do wykazania."""
    wiersze = conn.execute(
        "SELECT DISTINCT substr(l.data_wyplaty, 1, 4) "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        f"WHERE l.status = 'zatwierdzona' AND {SQL_ZALICZKA_SKALI}"
    ).fetchall()
    return {int(rok) for (rok,) in wiersze}


def zaliczki_pit4_po_miesiacu_wyplaty(conn: sqlite3.Connection) -> dict[str, Decimal]:
    """Suma zaliczek PIT z ZATWIERDZONYCH list za każdy miesiąc wypłaty ('RRRR-MM'),
    tylko miesiące, w których ta suma jest dodatnia.

    Zaliczka pobrana przy wypłacie w miesiącu M przekazywana jest do 20. dnia miesiąca
    M+1 (art. 38 ust. 1 i art. 42 ust. 1 ustawy o PIT), więc klucz to miesiąc
    `data_wyplaty`, nie `miesiac_naleznosci`. Pozycje z ryczałtem 12 % są pominięte (flaga zapisana przy
    liczeniu): ich kwota jest podatkiem zryczałtowanym wykazywanym w PIT-8AR (art. 42 ust. 1a), a nie
    zaliczką PIT-4. Suma w Pythonie: SUM() w SQLite zamienia teksty na liczby binarne."""
    bez_rodzaju = okresy_bez_rodzaju(conn)
    wiersze = conn.execute(
        "SELECT l.data_wyplaty, p.zaliczka "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        f"WHERE l.status = 'zatwierdzona' AND {SQL_ZALICZKA_SKALI}"
    ).fetchall()
    sumy: dict[str, Decimal] = {}
    for data_wyplaty, zaliczka in wiersze:
        okres = str(data_wyplaty)[:7]
        if okres in bez_rodzaju:
            continue
        sumy[okres] = sumy.get(okres, Decimal(0)) + Decimal(zaliczka)
    return {okres: suma for okres, suma in sumy.items() if suma > 0}


def ryczalt_po_miesiacu_wyplaty(conn: sqlite3.Connection) -> dict[str, Decimal]:
    """Przychód (brutto) pozycji z ryczałtem 12 % z ZATWIERDZONYCH list za każdy miesiąc wypłaty
    ('RRRR-MM'), tylko miesiące z dodatnią sumą. Podatek liczy PIT-8AR, nie ta funkcja."""
    bez_rodzaju = okresy_bez_rodzaju(conn)
    wiersze = conn.execute(
        "SELECT l.data_wyplaty, p.brutto "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        f"WHERE l.status = 'zatwierdzona' AND {SQL_RYCZALT_ZLECENIA}"
    ).fetchall()
    sumy: dict[str, Decimal] = {}
    for data_wyplaty, brutto in wiersze:
        okres = str(data_wyplaty)[:7]
        if okres in bez_rodzaju:
            continue
        sumy[okres] = sumy.get(okres, Decimal(0)) + Decimal(brutto)
    return {okres: suma for okres, suma in sumy.items() if suma > 0}


def podatek_ryczaltu_po_miesiacu_wyplaty(conn: sqlite3.Connection) -> dict[str, Decimal]:
    """Podatek 12 % z zleceń i dzieł pobrany na ZATWIERDZONYCH listach za każdy miesiąc wypłaty
    ('RRRR-MM'), tylko miesiące z dodatnią sumą. To suma zaliczek pozycji z ryczałtem, które lista
    policzyła i pobrała przy wypłacie (każda zaokrąglona do pełnych złotych), a nie 12 % od sumy
    przychodu: płatnik przekazuje kwoty pobranych zaliczek (art. 42 ust. 1 ustawy o PIT), więc wiersz 6
    PIT-8AR, płatność i zaległość pokazują to samo co lista."""
    bez_rodzaju = okresy_bez_rodzaju(conn)
    wiersze = conn.execute(
        "SELECT l.data_wyplaty, p.zaliczka "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        f"WHERE l.status = 'zatwierdzona' AND {SQL_RYCZALT_ZLECENIA}"
    ).fetchall()
    sumy: dict[str, Decimal] = {}
    for data_wyplaty, zaliczka in wiersze:
        okres = str(data_wyplaty)[:7]
        if okres in bez_rodzaju:
            continue
        sumy[okres] = sumy.get(okres, Decimal(0)) + Decimal(zaliczka)
    return {okres: suma for okres, suma in sumy.items() if suma > 0}


def podatek_nierezydentow_po_miesiacu_wyplaty(conn: sqlite3.Connection) -> dict[str, Decimal]:
    """Ryczałt 20 % nierezydentów (art. 29 ust. 1 pkt 1 ustawy o PIT) pobrany na ZATWIERDZONYCH listach za każdy
    miesiąc wypłaty ('RRRR-MM'), tylko miesiące z dodatnią sumą. Ta sama kwota idzie do wiersza 1 PIT-8AR."""
    sumy: dict[str, Decimal] = {}
    for data_wyplaty, zaliczka in conn.execute(
        "SELECT l.data_wyplaty, p.zaliczka FROM pozycja_listy_plac AS p "
        "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        f"WHERE l.status = 'zatwierdzona' AND {SQL_RYCZALT_NIEREZYDENTA}"
    ).fetchall():
        okres = str(data_wyplaty)[:7]
        sumy[okres] = sumy.get(okres, Decimal(0)) + Decimal(zaliczka)
    return {okres: suma for okres, suma in sumy.items() if suma > 0}


def lata_ryczaltu(conn: sqlite3.Connection) -> tuple[int, ...]:
    """Lata wypłat ZATWIERDZONYCH list z ryczałtem (12 % zlecenia i dzieła, 20 % nierezydenta) z dodatnim podatkiem.
    Bez filtra rodzaju: rok z takim ryczałtem ma roczny PIT-8AR także wtedy, gdy jego miesiąc ma pozycję bez rodzaju.
    Kwoty tego miesiąca nie ma, ale obowiązek złożenia deklaracji jest."""
    wiersze = conn.execute(
        "SELECT DISTINCT substr(l.data_wyplaty, 1, 4) FROM pozycja_listy_plac AS p "
        "JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = 'zatwierdzona' AND CAST(p.zaliczka AS REAL) > 0 "
        f"AND ({SQL_RYCZALT_ZLECENIA} OR {SQL_RYCZALT_NIEREZYDENTA})"
    ).fetchall()
    return tuple(sorted(int(rok) for (rok,) in wiersze))


def wplaty_ppk_po_miesiacu_wyplaty(conn: sqlite3.Connection) -> dict[str, Decimal]:
    """Suma wpłat PPK (pracodawcy i uczestnika) z ZATWIERDZONYCH list za każdy miesiąc wypłaty
    ('RRRR-MM'), tylko miesiące z dodatnią sumą. Wpłaty oblicza się i pobiera w terminie wypłaty
    (art. 28 ust. 3 ustawy o PPK), więc klucz to miesiąc `data_wyplaty`, nie `miesiac_naleznosci`."""
    wiersze = conn.execute(
        "SELECT l.data_wyplaty, p.ppk_pracodawcy, p.ppk_uczestnika "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = 'zatwierdzona'"
    ).fetchall()
    sumy: dict[str, Decimal] = {}
    for data_wyplaty, pracodawcy, uczestnika in wiersze:
        okres = str(data_wyplaty)[:7]
        sumy[okres] = sumy.get(okres, Decimal(0)) + Decimal(pracodawcy) + Decimal(uczestnika)
    return {okres: suma for okres, suma in sumy.items() if suma > 0}


def miesiac_przychodu_ppk_wg_dat(data_wyplaty: date, data_przekazania: date | None) -> str:
    """Miesiąc ('RRRR-MM'), w którym przychód z wpłaty PPK pracodawcy trafia do listy płac: przychód
    powstaje, gdy wpłatę przekazano do instytucji finansowej (art. 11 ust. 1 i art. 12 ust. 1 ustawy
    o PIT). Bez dnia przekazania przyjmuje się termin z ustawy o PPK (art. 28 ust. 4): 15. dnia
    miesiąca po wypłacie, czyli miesiąc następny po wypłacie."""
    if data_przekazania is not None:
        return data_przekazania.strftime("%Y-%m")
    return termin_wplat_ppk(data_wyplaty.strftime("%Y-%m")).data.strftime("%Y-%m")


def miesiac_przychodu_ppk(lista: ListaPlac) -> str:
    return miesiac_przychodu_ppk_wg_dat(lista.data_wyplaty, lista.data_przekazania_ppk)


def przychod_ppk_z_przekazan(conn: sqlite3.Connection, okres: str) -> dict[int, Decimal]:
    """Przychód PPK, który zatwierdzone listy wnoszą do miesiąca `okres` ('RRRR-MM'), per umowa:
    suma wpłat PPK pracodawcy z pozycji list, których miesiąc przychodu to `okres`. Listy sprzed
    migracji 0217 się nie liczą: ich przychód już jest w miesiącu wypłaty."""
    wiersze = conn.execute(
        "SELECT l.data_wyplaty, l.data_przekazania_ppk, p.umowa_placowa_id, p.ppk_pracodawcy "
        "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = ? AND l.ppk_od_nastepnego = 1 AND CAST(p.ppk_pracodawcy AS REAL) > 0",
        (STATUS_ZATWIERDZONA,),
    ).fetchall()
    suma: dict[int, Decimal] = {}
    for wyplata, przekazanie, umowa_id, ppk in wiersze:
        miesiac = miesiac_przychodu_ppk_wg_dat(
            date.fromisoformat(wyplata), None if przekazanie is None else date.fromisoformat(przekazanie)
        )
        if miesiac == okres:
            suma[int(umowa_id)] = suma.get(int(umowa_id), Decimal(0)) + Decimal(ppk)
    return suma


def pozycja_z_przychodem_ppk_w_zatwierdzonej_liscie(
    conn: sqlite3.Connection, umowa_id: int, okres: str, *, lista_id: int
) -> int | None:
    """Id zatwierdzonej listy innej niż `lista_id` z wypłatą w `okres` ('RRRR-MM'), na której pozycja tej umowy
    już niesie przychód PPK, albo None. Przychód z jednej wpłaty wchodzi do jednej listy; jak przy zasiłku
    tylko zatwierdzona lista jest ostateczna."""
    w = conn.execute(
        "SELECT l.id FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE p.umowa_placowa_id = ? AND l.id <> ? AND substr(l.data_wyplaty, 1, 7) = ? "
        "AND l.status = 'zatwierdzona' AND CAST(p.ppk_przychod AS REAL) > 0 ORDER BY l.id LIMIT 1",
        (umowa_id, lista_id, okres),
    ).fetchone()
    return None if w is None else int(w[0])


def ustaw_przekazanie_ppk(conn: sqlite3.Connection, lista_id: int, dnia: date) -> None:
    conn.execute("UPDATE lista_plac SET data_przekazania_ppk = ? WHERE id = ?", (dnia.isoformat(), lista_id))


@dataclass(frozen=True)
class NieobecnoscListy:
    """Nieobecność jednej umowy w liście: okres w miesiącu należności, liczba dni
    i wynagrodzenie wypłacone za te dni (RSA III.B)."""

    id: int
    lista_plac_id: int
    umowa_id: int
    kod_swiadczenia: str
    okres_od: date
    okres_do: date
    liczba_dni: int
    kwota: Decimal


def wstaw_nieobecnosc(
    conn: sqlite3.Connection,
    *,
    lista_plac_id: int,
    umowa_id: int,
    kod_swiadczenia: str,
    okres_od: date,
    okres_do: date,
    liczba_dni: int,
    kwota: Decimal,
    podstawa_wymiaru: Decimal,
) -> int:
    kursor = conn.execute(
        "INSERT INTO nieobecnosc_listy_plac (lista_plac_id, umowa_placowa_id, "
        "kod_swiadczenia, okres_od, okres_do, liczba_dni, kwota, podstawa_wymiaru) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            lista_plac_id,
            umowa_id,
            kod_swiadczenia,
            okres_od.isoformat(),
            okres_do.isoformat(),
            liczba_dni,
            str(kwota),
            str(podstawa_wymiaru),
        ),
    )
    return wymagany_lastrowid(kursor)


_KOLUMNY_NIEOBECNOSCI = (
    "id, lista_plac_id, umowa_placowa_id, kod_swiadczenia, okres_od, okres_do, liczba_dni, kwota"
)


def _z_wiersza_nieobecnosci(w: tuple) -> NieobecnoscListy:
    return NieobecnoscListy(
        id=int(w[0]),
        lista_plac_id=int(w[1]),
        umowa_id=int(w[2]),
        kod_swiadczenia=str(w[3]),
        okres_od=date.fromisoformat(w[4]),
        okres_do=date.fromisoformat(w[5]),
        liczba_dni=int(w[6]),
        kwota=Decimal(w[7]),
    )


def okresy_choroby_wynagrodzenia_osoby(conn: sqlite3.Connection, ubezpieczony_id: int) -> list[tuple[date, date]]:
    """Dni niezdolności opłacone przez płatnika (331) we wszystkich listach wszystkich umów tej osoby. Wchodzą
    do okresu zasiłkowego po osobie, tak samo jak zasiłki ZUS (art. 9 ust. 1 ustawy zasiłkowej)."""
    wiersze = conn.execute(
        "SELECT okres_od, okres_do FROM nieobecnosc_listy_plac WHERE kod_swiadczenia = ? AND umowa_placowa_id IN "
        "(SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?) ORDER BY id",
        (KOD_SWIADCZENIA_CHOROBA, ubezpieczony_id),
    ).fetchall()
    return [(date.fromisoformat(od), date.fromisoformat(do)) for od, do in wiersze]


def nieobecnosci_listy(conn: sqlite3.Connection, lista_id: int) -> list[NieobecnoscListy]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY_NIEOBECNOSCI} FROM nieobecnosc_listy_plac WHERE lista_plac_id = ? ORDER BY id",
        (lista_id,),
    ).fetchall()
    return [_z_wiersza_nieobecnosci(w) for w in wiersze]


def odczytaj_nieobecnosc(conn: sqlite3.Connection, nieobecnosc_id: int) -> NieobecnoscListy | None:
    w = conn.execute(
        f"SELECT {_KOLUMNY_NIEOBECNOSCI} FROM nieobecnosc_listy_plac WHERE id = ?",
        (nieobecnosc_id,),
    ).fetchone()
    return None if w is None else _z_wiersza_nieobecnosci(w)


def usun_nieobecnosc(conn: sqlite3.Connection, nieobecnosc_id: int) -> None:
    conn.execute("DELETE FROM nieobecnosc_listy_plac WHERE id = ?", (nieobecnosc_id,))


def liczba_nieobecnosci_listy(conn: sqlite3.Connection, lista_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM nieobecnosc_listy_plac WHERE lista_plac_id = ?", (lista_id,)
    ).fetchone()[0]


def liczba_nieobecnosci_osoby_w_okresie(conn: sqlite3.Connection, ubezpieczony_id: int, od: date, do: date) -> int:
    """Wpisy wynagrodzenia za czas choroby tej osoby na dowolnej umowie i liście, których okres nachodzi na [od, do]."""
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM nieobecnosc_listy_plac AS n "
            "JOIN umowa_placowa AS u ON u.id = n.umowa_placowa_id "
            "WHERE u.ubezpieczony_id = ? AND n.okres_od <= ? AND n.okres_do >= ?",
            (ubezpieczony_id, do.isoformat(), od.isoformat()),
        ).fetchone()[0]
    )


def usun_pozycje(conn: sqlite3.Connection, pozycja_id: int) -> int:
    """Usuwa pozycję tylko wtedy, gdy jej lista jest robocza. Zwraca liczbę usuniętych wierszy: 0 znaczy, że
    lista jest zatwierdzona (albo pozycji nie ma). Usługa zamienia 0 na odmowę w tej samej transakcji."""
    return conn.execute(
        "DELETE FROM pozycja_listy_plac WHERE id = ? AND lista_plac_id IN "
        "(SELECT id FROM lista_plac WHERE status = ?)",
        (pozycja_id, STATUS_ROBOCZY),
    ).rowcount


def usun_liste(conn: sqlite3.Connection, lista_id: int) -> int:
    """Usuwa roboczą listę z jej pozycjami, ewidencją i ekwiwalentami. Nieobecności usługa usuwa wcześniej.

    Każde DELETE ma warunek na status roboczy: przy zatwierdzonej liście nic nie ginie, a wynikiem jest 0."""
    for tabela in ("ewidencja_czasu_pracy_listy", "ekwiwalent_urlopu_listy", "pozycja_listy_plac"):
        conn.execute(
            f"DELETE FROM {tabela} WHERE lista_plac_id = ? "
            "AND lista_plac_id IN (SELECT id FROM lista_plac WHERE status = ?)",
            (lista_id, STATUS_ROBOCZY),
        )
    return conn.execute(
        "DELETE FROM lista_plac WHERE id = ? AND status = ?", (lista_id, STATUS_ROBOCZY)
    ).rowcount


def pozniejsza_pozycja_osoby(
    conn: sqlite3.Connection, lista_id: int, ubezpieczony_id: int, pozycja_id: int
) -> int | None:
    """Id późniejszej pozycji tej osoby (także z innej umowy) na tej liście, jeśli jest. Późniejsza liczyła
    KUP i pomniejszenie z tej pozycji."""
    w = conn.execute(
        "SELECT p.id FROM pozycja_listy_plac AS p JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
        "WHERE p.lista_plac_id = ? AND u.ubezpieczony_id = ? AND p.id > ? ORDER BY p.id LIMIT 1",
        (lista_id, ubezpieczony_id, pozycja_id),
    ).fetchone()
    return None if w is None else int(w[0])


def inna_robocza_lista_osoby(conn: sqlite3.Connection, lista_id: int, miesiac: str) -> int | None:
    """Id innej ROBOCZEJ listy z wypłatą w `miesiac` (RRRR-MM), która ma pozycję osoby z tej listy. Obie liczyły
    KUP i pomniejszenie bez siebie, więc nie mogą być zatwierdzone."""
    w = conn.execute(
        "SELECT DISTINCT l2.id FROM pozycja_listy_plac AS p1 "
        "JOIN umowa_placowa AS u1 ON u1.id = p1.umowa_placowa_id "
        "JOIN umowa_placowa AS u2 ON u2.ubezpieczony_id = u1.ubezpieczony_id "
        "JOIN pozycja_listy_plac AS p2 ON p2.umowa_placowa_id = u2.id "
        "JOIN lista_plac AS l2 ON l2.id = p2.lista_plac_id "
        "WHERE p1.lista_plac_id = ? AND l2.id <> ? AND l2.status = 'roboczy' "
        "AND substr(l2.data_wyplaty, 1, 7) = ? ORDER BY l2.id LIMIT 1",
        (lista_id, lista_id, miesiac),
    ).fetchone()
    return None if w is None else int(w[0])


@dataclass(frozen=True)
class EwidencjaCzasuListy:
    """Ewidencja czasu pracy umowy za miesiąc należności tej listy (art. 149 § 1 Kodeksu pracy)."""

    id: int
    lista_plac_id: int
    umowa_id: int
    godziny_przepracowane: Decimal
    godziny_wymiaru: Decimal


_KOLUMNY_EWIDENCJI = "id, lista_plac_id, umowa_placowa_id, godziny_przepracowane, godziny_wymiaru"


def ewidencja_listy(conn: sqlite3.Connection, lista_id: int, umowa_id: int) -> EwidencjaCzasuListy | None:
    w = conn.execute(
        f"SELECT {_KOLUMNY_EWIDENCJI} FROM ewidencja_czasu_pracy_listy "
        "WHERE lista_plac_id = ? AND umowa_placowa_id = ?",
        (lista_id, umowa_id),
    ).fetchone()
    if w is None:
        return None
    return EwidencjaCzasuListy(
        id=int(w[0]),
        lista_plac_id=int(w[1]),
        umowa_id=int(w[2]),
        godziny_przepracowane=Decimal(w[3]),
        godziny_wymiaru=Decimal(w[4]),
    )


def wstaw_ewidencje(
    conn: sqlite3.Connection,
    *,
    lista_plac_id: int,
    umowa_id: int,
    godziny_przepracowane: Decimal,
    godziny_wymiaru: Decimal,
) -> int:
    kursor = conn.execute(
        "INSERT INTO ewidencja_czasu_pracy_listy (lista_plac_id, umowa_placowa_id, "
        "godziny_przepracowane, godziny_wymiaru) VALUES (?, ?, ?, ?)",
        (lista_plac_id, umowa_id, str(godziny_przepracowane), str(godziny_wymiaru)),
    )
    return wymagany_lastrowid(kursor)


def aktualizuj_ewidencje(
    conn: sqlite3.Connection, ewidencja_id: int, *, godziny_przepracowane: Decimal, godziny_wymiaru: Decimal
) -> None:
    conn.execute(
        "UPDATE ewidencja_czasu_pracy_listy SET godziny_przepracowane = ?, godziny_wymiaru = ? WHERE id = ?",
        (str(godziny_przepracowane), str(godziny_wymiaru), ewidencja_id),
    )


@dataclass(frozen=True)
class EkwiwalentListy:
    """Ekwiwalent za niewykorzystany urlop jednej umowy wpisany na liście (art. 171 § 1 Kodeksu pracy)."""

    id: int
    lista_plac_id: int
    umowa_id: int
    godziny: int
    #: Miesięczna podstawa z § 15-17. `None` dla wpisu sprzed migracji 0267 (liczonego od sumy 12 miesięcy).
    podstawa_miesieczna: Decimal | None
    wspolczynnik: Decimal
    kwota: Decimal


_KOLUMNY_EKWIWALENTU = "id, lista_plac_id, umowa_placowa_id, godziny, podstawa_miesieczna, wspolczynnik, kwota"


def _z_wiersza_ekwiwalentu(w: tuple) -> EkwiwalentListy:
    return EkwiwalentListy(
        id=int(w[0]),
        lista_plac_id=int(w[1]),
        umowa_id=int(w[2]),
        godziny=int(w[3]),
        podstawa_miesieczna=None if w[4] is None else Decimal(w[4]),
        wspolczynnik=Decimal(w[5]),
        kwota=Decimal(w[6]),
    )


def ekwiwalent_listy(conn: sqlite3.Connection, lista_id: int, umowa_id: int) -> EkwiwalentListy | None:
    w = conn.execute(
        f"SELECT {_KOLUMNY_EKWIWALENTU} FROM ekwiwalent_urlopu_listy "
        "WHERE lista_plac_id = ? AND umowa_placowa_id = ?",
        (lista_id, umowa_id),
    ).fetchone()
    return None if w is None else _z_wiersza_ekwiwalentu(w)


def ekwiwalenty_listy(conn: sqlite3.Connection, lista_id: int) -> list[EkwiwalentListy]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY_EKWIWALENTU} FROM ekwiwalent_urlopu_listy WHERE lista_plac_id = ? ORDER BY id",
        (lista_id,),
    ).fetchall()
    return [_z_wiersza_ekwiwalentu(w) for w in wiersze]


def ekwiwalenty_bez_podstawy(conn: sqlite3.Connection, lista_ids: list[int]) -> list[EkwiwalentListy]:
    """Ekwiwalenty bez miesięcznej podstawy na podanych listach: wpisy sprzed 0267, liczone od sumy 12 miesięcy,
    czyli 12 razy za wysokie. Zatwierdzenie ich nie przepuszcza, ale lista zatwierdzona przed poprawką je niesie."""
    return [e for lista_id in lista_ids for e in ekwiwalenty_listy(conn, lista_id) if e.podstawa_miesieczna is None]


#: CHECK `wspolczynnik` w migracji 0267 wymaga dokładnie dziesięciu miejsc po przecinku, jak w 0153. Współczynnik
#: liczony jest i publikowany do grosza (20,92), więc do bazy idzie z dopełnieniem zerami, a kwota z niego liczy się wcześniej.
_MIEJSC_WSPOLCZYNNIKA = Decimal("0.0000000001")


def _wspolczynnik_zapis(wspolczynnik: Decimal) -> str:
    return format(wspolczynnik.quantize(_MIEJSC_WSPOLCZYNNIKA), "f")


def wstaw_ekwiwalent(
    conn: sqlite3.Connection,
    *,
    lista_plac_id: int,
    umowa_id: int,
    godziny: int,
    podstawa_miesieczna: Decimal,
    wspolczynnik: Decimal,
    kwota: Decimal,
) -> int:
    kursor = conn.execute(
        "INSERT INTO ekwiwalent_urlopu_listy (lista_plac_id, umowa_placowa_id, godziny, podstawa_miesieczna, "
        "wspolczynnik, kwota) VALUES (?, ?, ?, ?, ?, ?)",
        (lista_plac_id, umowa_id, godziny, str(podstawa_miesieczna), _wspolczynnik_zapis(wspolczynnik), str(kwota)),
    )
    return wymagany_lastrowid(kursor)


def aktualizuj_ekwiwalent(
    conn: sqlite3.Connection,
    ekwiwalent_id: int,
    *,
    godziny: int,
    podstawa_miesieczna: Decimal,
    wspolczynnik: Decimal,
    kwota: Decimal,
) -> None:
    conn.execute(
        "UPDATE ekwiwalent_urlopu_listy SET godziny = ?, podstawa_miesieczna = ?, wspolczynnik = ?, kwota = ? WHERE id = ?",
        (godziny, str(podstawa_miesieczna), _wspolczynnik_zapis(wspolczynnik), str(kwota), ekwiwalent_id),
    )


def dni_chorobowe_w_roku(conn: sqlite3.Connection, umowa_id: int, rok: int) -> int:
    """Dni wynagrodzenia za czas choroby, które płatnik wpisał na listach w `rok` dla osoby tej umowy, ze
    WSZYSTKICH jej umów u tego płatnika (art. 92 § 1 pkt 1 KP: limit 33/14 dni jest na pracownika w roku
    kalendarzowym, nie na umowę). Sumuje się po ubezpieczonym, więc nowa umowa tej samej osoby nie zeruje
    licznika. Liczy się wpisy na wszystkich listach, także roboczych."""
    w = conn.execute(
        "SELECT COALESCE(SUM(n.liczba_dni), 0) FROM nieobecnosc_listy_plac AS n "
        "JOIN umowa_placowa AS u ON u.id = n.umowa_placowa_id "
        "WHERE u.ubezpieczony_id = (SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?) "
        "AND n.kod_swiadczenia = ? AND substr(n.okres_od, 1, 4) = ?",
        (umowa_id, KOD_SWIADCZENIA_CHOROBA, f"{rok:04d}"),
    ).fetchone()
    return int(w[0])
