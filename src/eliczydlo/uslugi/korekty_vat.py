"""Korekty odliczenia i ulgi VAT: pojazd (art. 86a), zmiana przeznaczenia środka trwałego
(art. 91 ust. 2, 7a, 7b i 7c), ulga na złe długi wierzyciela (art. 89a) i korekta nabywcy (art. 89b).

Zapis (pojazd, zmiana, ulga) to decyzja człowieka: program nie wie, czy pojazd jest
wyłącznie firmowy ani kiedy zmieniło się przeznaczenie, więc to wpisuje się przez CLI,
okno albo stronę, a każdy z tych klientów woła tę samą funkcję (reguła 4 AGENTS.md).
Liczenie w tej warstwie: `wiersze_okresu` dokłada korekty do ewidencji JPK okresu, a
korekta nabywcy (art. 89b) wynika wyłącznie z dat i z dopasowań bankowych, więc nie ma
dla niej zapisu.

Brak danych wymaganych przez przepis to odmowa z komunikatem, nie wartość domyślna."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal, NamedTuple

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik, odczyt, zegar
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.jpk.dane import WierszSprzedazy, WierszZakupu, znacznik_nabycia, znacznik_sprzedazy, znacznik_zakupu
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
from eliczydlo.podatki.momenty import dzien_w_polsce
from eliczydlo.rejestr_vat import korekty as rv_korekty
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.uslugi.zakup_kwarantanna import wymagaj_xsd_zakupu
from eliczydlo.zlozenia.model import WARUNEK_JPK, WARUNEK_JPK_V7K

_ZERO = Decimal("0")
_JEDEN = Decimal("1")
#: Podstawy pełnego odliczenia z pojazdu przy zmianie z 50 % (te same co przy wpisie, art. 86a ust. 3-5). Zapisują
#: się w zmianie, bo ewidencja albo konstrukcja mogły powstać dopiero po wpisie pojazdu.
PODSTAWY_POJAZDU_PELNE = ("ewidencja", "konstrukcja", "przewoz10", "odprzedaz")
#: Rodzaj wiersza pojazdu: `nabycie` to zakup pojazdu, którego zmiana wykorzystania daje korektę z art. 90b (K_44);
#: `wydatek` to koszt na pojazd, np. paliwo, odliczany z wejścia bez korekty z art. 90b.
RODZAJE_WIERSZA_POJAZDU = ("nabycie", "wydatek")
_GROSZ = Decimal("0.01")

#: Wybór zwrotu nadwyżki z P_53 przy generowaniu JPK_V7M (art. 87 ustawy o VAT). `None` to
#: przeniesienie na następny okres (P_62). Okno i strona biorą stąd napisy wyboru.
OPCJE_ZWROTU: tuple[tuple[str | None, str], ...] = (
    (None, "Bez zwrotu: nadwyżka do przeniesienia (P_62)"),
    ("rozliczeniowy-40", "Zwrot na rachunek rozliczeniowy w 40 dni (P_560)"),
    ("rozliczeniowy-25", "Zwrot na rachunek rozliczeniowy w 25 dni (P_56)"),
    ("vat-25", "Zwrot na rachunek VAT w 25 dni (P_55)"),
    ("rozliczeniowy-180", "Zwrot na rachunek rozliczeniowy w 180 dni (P_58)"),
)

#: Kolumny rejestru sprzedaży (K_podstawa, K_podatek) każdej stawki, w której program
#: może wpisać ulgę. Stawki 0%, zw. i np nie mają podatku należnego do skorygowania.
_STAWKI_SPRZEDAZY: tuple[tuple[str, str, str], ...] = (
    ("23", "k_19", "k_20"),
    ("8", "k_17", "k_18"),
    ("5", "k_15", "k_16"),
)

#: Rada, gdy metody JPK (miesięczna albo kwartalna) nie ma. Jeden tekst dla firmy i spółki: funkcje korekt nie dostają
#: konfiguracji, więc nie rozstrzygają formy podmiotu. Spółka nie ma profilu podatkowego, stąd wzmianka o kartotece.
_RADA_METODY_JPK = "uzupełnij profil podatkowy, a w spółce kartotekę statusu VAT"


@dataclass(frozen=True)
class TerminVat26:
    """Termin informacji VAT-26 o pojeździe (art. 86a ust. 12) dla jednego zakupu, bez odnotowanej daty złożenia.
    `po_terminie` to dzień po terminie: pozycja zostaje do odnotowania daty złożenia."""

    faktura_zakupu_id: int
    dowod: str
    termin: date
    numer_pojazdu: str
    po_terminie: bool


class _ZdarzenieVat26(NamedTuple):
    """Zdarzenie rodzące termin VAT-26: wydatek na pojazd albo zmiana na pełne z ewidencją. `zlozone` to złożona
    informacja: data w rejestrze pojazdu albo w wierszu zmiany przeznaczenia."""

    dzien: date
    numer: str
    faktura_zakupu_id: int
    dowod: str
    termin: date
    zlozone: bool


@dataclass(frozen=True)
class ProporcjaRoku:
    """Proporcja art. 90 dla roku `rok`, liczona z obrotu roku poprzedzającego (ust. 4).

    `proporcja` to None, gdy obowiązuje prewspółczynnik szacunkowy z ust. 8 (brak obrotu
    w roku poprzednim albo poniżej 30 000 zł): wtedy szacunek podaje podatnik i zawiadamia
    urząd. `alternatywa` to wartość z ust. 10, którą przepis pozwala przyjąć zamiast
    wyliczonej; program jej nie stosuje sam."""

    rok: int
    obrot_z_prawem: Decimal
    obrot_calkowity: Decimal
    proporcja: Decimal | None
    alternatywa: Decimal | None
    nieodliczony_w_roku: Decimal


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _udzial_prawa(prawo: str, proporcja: str | Decimal | None) -> Decimal:
    """Część VAT objęta prawem do odliczenia: 1, 0 albo proporcja (art. 86 ust. 2a, 90)."""
    if prawo == "pelne":
        return _JEDEN
    if prawo == "brak":
        return _ZERO
    return _dec(proporcja)


def _waliduj_prawo(prawo: str, proporcja: Decimal | None) -> None:
    if prawo not in ("pelne", "czesciowe", "brak"):
        raise NieprawidloweDaneError(
            f"Nieznane prawo do odliczenia {prawo!r}: pełne, częściowe albo brak.",
            kod="korekty.prawo_nieznane",
        )
    if prawo == "czesciowe":
        if proporcja is None or not (_ZERO < proporcja < _JEDEN):
            raise NieprawidloweDaneError(
                "Odliczenie częściowe wymaga proporcji w przedziale (0, 1) (art. 90 ust. 3 "
                "ustawy o VAT). Dla 0 wybierz brak, dla 1 pełne.",
                kod="korekty.proporcja_zla",
            )
    elif proporcja is not None:
        raise NieprawidloweDaneError(
            "Proporcja ma sens wyłącznie przy częściowym prawie do odliczenia.",
            kod="korekty.proporcja_bez_czesciowego",
        )


def _zakup_z_rejestru(conn: sqlite3.Connection, faktura_zakupu_id: int) -> sqlite3.Row:
    """Aktywny wiersz rejestru zakupu. Wycofana dostawa (`anulowany_powod`) nie ma korekt: jej VAT nie wchodzi do JPK."""
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = conn.execute(
        "SELECT r.* FROM rejestr_vat_zakup r WHERE r.faktura_zakupu_id = ? AND r.anulowany_powod IS NULL",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Faktura zakupu #{faktura_zakupu_id} nie ma aktywnego wpisu w rejestrze VAT (brak wpisu albo "
            "wycofana). Korektę wpisuje się tylko do aktywnego wpisu zakupu.",
            kod="korekty.brak_wpisu_zakupu",
        )
    return wiersz


def _vat_faktury_pln(
    conn: sqlite3.Connection, faktura_id: int, do_roku: int | None = None, do_okresu: str | None = None
) -> Decimal:
    """VAT zakupu w złotych (kurs VAT dla faktury w walucie) razem z VAT zaksięgowanych korekt tego środka.
    Kwoty w walucie obcej nie są złotymi. `do_roku` ogranicza korekty do roku (rata K_44 i wyjaśnienia), `do_okresu`
    do okresu rejestru (jednorazowa korekta i pojazd)."""
    return rv.netto_i_vat_zakupu_pln(conn, faktura_id)[1] + rv.korekty_srodka_w_zlotych(
        conn, faktura_id, do_roku=do_roku, do_okresu=do_okresu
    )[1]


def _vat_zakupu_pln(
    conn: sqlite3.Connection, zakup: sqlite3.Row, do_roku: int | None = None, do_okresu: str | None = None
) -> Decimal:
    """VAT zakupu w złotych dla wiersza zakupu (patrz `_vat_faktury_pln`)."""
    return _vat_faktury_pln(conn, zakup["faktura_zakupu_id"], do_roku, do_okresu)


def _czy_maly_do_roku(conn: sqlite3.Connection, zakup: sqlite3.Row, rok: int) -> bool:
    """Czy środek jest mały (art. 91 ust. 7a, próg 15 000 zł) według wartości z korektami do roku `rok`.
    Jedna reguła dla zapisu oddania, zmiany przeznaczenia i odczytu K_44: korekta z późniejszego roku nie
    zmienia drogi za `rok`. Próg z rejestru reguł jest stały, więc data zakupu nie zmienia wyniku."""
    prog = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, date.fromisoformat(zakup["data_zakupu"]))
    return _wartosc_poczatkowa(conn, zakup, do_roku=rok) <= prog


def _wartosc_poczatkowa(
    conn: sqlite3.Connection,
    zakup: sqlite3.Row,
    *,
    z_korektami: bool = True,
    do_roku: int | None = None,
    do_dnia: date | None = None,
    do_okresu: str | None = None,
) -> Decimal:
    """Wartość początkowa środka trwałego: netto plus VAT nieodliczony (art. 22g ust. 3 PIT), oba w złotych.
    To ją porównuje art. 91 ust. 7a z progiem 15 000 zł, a nie samo netto. Domyślnie wlicza zaksięgowane korekty
    tego środka; `z_korektami=False` to wartość samej faktury sprzed korekt, a `do_roku` to korekty z okresem rejestru
    do końca tego roku (K_44 za rok)."""
    faktura_id = zakup["faktura_zakupu_id"]
    netto, vat = rv.netto_i_vat_zakupu_pln(conn, faktura_id)
    if z_korektami:
        netto_korekt, vat_korekt = rv.korekty_srodka_w_zlotych(
            conn, faktura_id, do_roku=do_roku, do_dnia=do_dnia, do_okresu=do_okresu
        )
        netto += netto_korekt
        vat += vat_korekt
    nieodliczony = rv.vat_nieodliczony(
        vat,
        zakup["prawo_do_odliczenia"],
        _dec(zakup["proporcja_odliczenia"]) if zakup["proporcja_odliczenia"] is not None else None,
    )
    return netto + nieodliczony


# --- Pojazd (art. 86a) ---


def udzial_pojazdu_mieszanego(na_dzien: date) -> Decimal:
    """Udział VAT do odliczenia z pojazdu używanego także poza działalnością (art. 86a ust. 1), z rejestru stawek.

    Jedna wartość dla zapisu, zmiany przeznaczenia i wyboru „pojazd-50” w formularzach. Etykiety w oknie i na
    stronie biorą ją z tego samego rejestru, więc zapis nie może przyjąć innej (dziś 50 %)."""
    return rejestr_regul.wartosc(rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, na_dzien)


#: Odmowa `_obroty_roku`, gdy sprzedaż roku poprzedniego ma „np I” obok zwolnionej.
_KOD_NP_BEZ_WSKAZANIA = "korekty.np_bez_wskazania"

#: Co podać przy tej odmowie, gdy podatnik nie podał szacunku. Nie radzi „np II” dla każdej sprzedaży: to wyłącznie
#: usługa z art. 28b dla podatnika zidentyfikowanego do VAT UE (art. 100 ust. 1 pkt 4), więc poprawia się tylko
#: fakturę błędnie oznaczoną.
_CO_PODAC_PRZY_NP = (
    "Poprawia się tylko faktura błędnie oznaczona: jeśli to usługa z art. 28b dla podatnika zidentyfikowanego "
    "do VAT UE (art. 100 ust. 1 pkt 4), a na fakturze stoi „np I”, trzeba ją poprawić. Faktury wysłanej do KSeF "
    "nie zmienia się, tylko koryguje. Jeśli oznaczenie jest prawidłowe, podaj jako proporcję szacunkową "
    "(art. 90 ust. 8) proporcję z obrotu roku {rok_poprzedni} policzoną według art. 90 ust. 3, w której sprzedaż "
    "poza krajem wchodzi do licznika, jeżeli w kraju dawałaby prawo do odliczenia (art. 86 ust. 8 pkt 1). "
    "Bez niej program nie policzy proporcji za {rok}."
)


def _sprawdzony_szacunek(szacunek: Decimal) -> Decimal:
    if not (_ZERO <= szacunek <= _JEDEN):
        raise NieprawidloweDaneError(
            "Szacunek proporcji (art. 90 ust. 8) to ułamek od 0 do 1.",
            kod="korekty.szacunek_zly",
        )
    return szacunek


def proporcja_roku_albo_szacunek(
    conn: sqlite3.Connection, rok: int, szacunek: Decimal | None, kod: str
) -> tuple[Decimal, Literal["art90", "szacunek_ust8"]]:
    """Proporcja art. 90 roku `rok` z danych rejestru (`proporcja_roku`, źródło `art90`) albo szacunek podatnika z
    ust. 8 (`szacunek_ust8`), i jej źródło.

    Gdy program proporcji nie zna, a `szacunek` jest pusty, odmawia z kodem `kod`: nie zgaduje. Szacunek przy znanej
    proporcji to odmowa, a nie ciche zastąpienie: art. 90 ust. 9 (obrót niereprezentatywny) program nie obsługuje.
    Sprzedaż roku poprzedniego z „np I” obok zwolnionej (`korekty.np_bez_wskazania`) też nie daje proporcji. Wtedy
    szacunek podatnika jest proporcją, a bez niego odmowa mówi, co podać.

    Bez sprzedaży w roku poprzednim i w `rok` odmowa pyta wprost o czynności zwolnione. Szacunek 100 % w takim roku
    to proporcja z danych (`art90`), a nie szacunek z ust. 8."""
    try:
        proporcja = proporcja_roku(conn, rok).proporcja
    except NieprawidloweDaneError as blad:
        if blad.kod != _KOD_NP_BEZ_WSKAZANIA:
            raise
        if szacunek is None:
            raise NieprawidloweDaneError(
                f"{blad} {_CO_PODAC_PRZY_NP.format(rok=rok, rok_poprzedni=rok - 1)}",
                kod=_KOD_NP_BEZ_WSKAZANIA,
            ) from blad
        return _sprawdzony_szacunek(szacunek), "szacunek_ust8"
    if proporcja is not None:
        if szacunek is not None:
            raise NieprawidloweDaneError(
                f"Za {rok} program zna proporcję z art. 90 ({proporcja}) z danych rejestru. Szacunek z ust. 8 "
                "stosuje się tylko, gdy obrotu roku poprzedniego nie ma albo jest poniżej 30 000 zł. Program nie "
                "obsługuje przypadku z art. 90 ust. 9 ustawy o VAT (obrót niereprezentatywny), więc przy znanej "
                "proporcji nie przyjmuje proporcji szacunkowej. Usuń ją: wtedy liczy się proporcja z programu.",
                kod="korekty.szacunek_zbedny",
            )
        return proporcja, "art90"
    if _brak_sprzedazy_w_latach(conn, rok):
        if szacunek is None:
            raise NieprawidloweDaneError(
                f"Za {rok} nie ma sprzedaży ani w {rok - 1}, ani w {rok}. Czy firma wykonuje czynności zwolnione od VAT? "
                "Jeśli nie, podaj proporcję 100% (ze znakiem %). Jeśli tak, podaj proporcję szacunkową (art. 90 ust. 8). "
                "Program tej odpowiedzi nie zgaduje.",
                kod=kod,
            )
        if szacunek == _JEDEN:
            return _JEDEN, "art90"
    if szacunek is None:
        raise NieprawidloweDaneError(
            f"Za {rok} program nie ma proporcji z art. 90: obrót roku {rok - 1} jest poniżej 30 000 zł albo go "
            "nie ma, a z danych nie wynika proporcja 100 % (jest sprzedaż zwolniona albo brak sprzedaży w "
            f"{rok}). Proporcję wylicza się wtedy szacunkowo (art. 90 ust. 8). Program jej nie zgaduje: zakup nie "
            "zostanie zapisany z tym prawem, dopóki proporcja nie jest znana. Podaj ją jako proporcję szacunkową, "
            "np. 60 %.",
            kod=kod,
        )
    return _sprawdzony_szacunek(szacunek), "szacunek_ust8"


def _proporcja_pojazdu(
    conn: sqlite3.Connection, rok: int, szacunek: Decimal | None, kod: str
) -> tuple[Decimal, Literal["art90", "szacunek_ust8"]]:
    """Proporcja art. 90 dla pojazdu w `rok` i jej źródło. Bez sprzedaży zwolnionej (K_10) w roku poprzednim
    działalność jest w pełni opodatkowana i art. 90 się nie stosuje: odliczenie idzie z samego udziału. Inaczej
    `proporcja_roku_albo_szacunek`."""
    if _sprzedaz_bez_zwolnien(conn, rok - 1):
        if szacunek is not None:
            raise NieprawidloweDaneError(
                f"Za {rok} nie ma sprzedaży zwolnionej w roku {rok - 1}: proporcja art. 90 wynosi 100 %, więc szacunek "
                "z ust. 8 nie jest potrzebny.",
                kod="korekty.szacunek_zbedny",
            )
        return _JEDEN, "art90"
    return proporcja_roku_albo_szacunek(conn, rok, szacunek, kod)


def odliczenie_pojazdu(
    conn: sqlite3.Connection, *, rok: int, udzial: Decimal, kod: str, szacunek: Decimal | None = None
) -> tuple[Literal["pelne", "czesciowe", "brak"], Decimal | None, Literal["art90", "szacunek_ust8"]]:
    """Prawo, proporcja i źródło proporcji art. 90 dla odliczenia z pojazdu: udział (50 % z rejestru albo 100 %)
    razy proporcja art. 90 roku odliczenia (art. 86a ust. 1 i 3 w związku z art. 90). Wpis pojazdu i wybór
    „pojazd-50” w formularzach idą tą samą funkcją, więc liczą tak samo. Bez proporcji i bez `szacunek` odmowa
    z kodem `kod`: program nie zgaduje."""
    proporcja_art90, zrodlo = _proporcja_pojazdu(conn, rok, szacunek, kod)
    odliczany = udzial * proporcja_art90
    if odliczany == _JEDEN:
        return "pelne", None, zrodlo
    if odliczany == _ZERO:
        return "brak", None, zrodlo
    return "czesciowe", odliczany, zrodlo


def wejscie_pojazdu(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    numer_pojazdu: str,
    udzial_procent: int,
    ewidencja_przebiegu: bool,
    przewoz_10_osob: bool,
    srodek_trwaly: bool,
    rodzaj_wiersza: str,
    kontekst: Kontekst,
    konstrukcja_wyklucza_prywatne: bool = False,
    odprzedaz_najem_bez_ewidencji: bool = False,
    proporcja_szacunkowa: Decimal | None = None,
) -> str | None:
    """Zapisuje pojazd z zakupu i jego odliczenie do rejestru VAT. Zwraca zdanie o wpisie człowieka różniącym się od kursu
    z programu (`None`, gdy takiego nie ma); to samo zdanie zapisuje dziennik. `rodzaj_wiersza` mówi, czy wiersz to nabycie
    pojazdu (korekta z art. 90b przy zmianie) czy wydatek na pojazd, np. paliwo (bez tej korekty). Program nie
    zgaduje: bez jednego z dwóch rodzajów odmawia.

    Udział mnoży się przez proporcję art. 90 roku odliczenia (`odliczenie_pojazdu`): bez sprzedaży zwolnionej w
    roku poprzednim to 100 %, a przy działalności mieszanej bez obrotu za ten rok program przyjmuje
    `proporcja_szacunkowa` (art. 90 ust. 8), bez niej odmawia.
    Udział 50 % to udział z rejestru stawek (dziś połowa VAT, art. 86a ust. 1) i nie wymaga dowodu. Udział 100 %
    wymaga jednej
    z podstaw: przewozu co najmniej 10 osób (ust. 3 pkt 1 lit. b), wyłącznego użycia do działalności
    potwierdzonego ewidencją przebiegu (ust. 4 pkt 1), konstrukcji wykluczającej użycie prywatne
    (ust. 4 pkt 2 i ust. 9) albo przeznaczenia wyłącznie do odprzedaży albo najmu, dzierżawy, leasingu
    bez ewidencji (ust. 5 pkt 1). Bez żadnej program odmawia, zamiast przyjąć deklarację. Podstawy
    z pojazdu deklaruje człowiek, a program ich nie sprawdza: pojazd z ust. 9 ma dokument z ust. 10.

    Faktura z KSeF w kwarantannie (XSD bez `ok`) odmawia, tak jak przy księgowaniu.

    Pojazd wpisuje się PRZED zaksięgowaniem faktury: wpis rejestru tworzy się tu, a
    księgowanie w KPiR albo w księgach musi zgadzać się z nim (wpis VAT nieodliczonego w
    koszcie zależy od tego samego udziału)."""
    if udzial_procent not in (50, 100):
        raise NieprawidloweDaneError(
            "Udział odliczenia z pojazdu to 50 albo 100 % (art. 86a ust. 1 i 3 ustawy o VAT).",
            kod="korekty.udzial_pojazdu",
        )
    # Numer identyfikuje pojazd: terminarz VAT-26 liczy jeden termin na numer. Bez niego program nie wie, czy
    # dwie faktury dotyczą tego samego auta, więc odmawia zamiast zgadywać.
    numer = _numer_pojazdu(numer_pojazdu)
    if rodzaj_wiersza not in RODZAJE_WIERSZA_POJAZDU:
        raise NieprawidloweDaneError(
            "Podaj, czy wiersz to nabycie pojazdu (wtedy zmiana wykorzystania daje korektę z art. 90b ustawy o VAT) "
            "czy wydatek na pojazd, np. paliwo (bez tej korekty). Program nie zgaduje.",
            kod="korekty.rodzaj_wiersza",
        )
    # 100 % wymaga jednej z podstaw z ustawy. Bez żadnej program nie przyjmuje 100 %.
    if udzial_procent == 100 and not (
        przewoz_10_osob
        or ewidencja_przebiegu
        or konstrukcja_wyklucza_prywatne
        or odprzedaz_najem_bez_ewidencji
    ):
        raise NieprawidloweDaneError(
            "Pełne odliczenie z pojazdu program przyjmuje tylko z jedną z podstaw: przewóz co najmniej 10 osób "
            "łącznie z kierowcą (art. 86a ust. 3 pkt 1 lit. b), wyłączne użycie do działalności z ewidencją "
            "przebiegu (art. 86a ust. 4 pkt 1), konstrukcja pojazdu wykluczająca użycie prywatne (art. 86a "
            "ust. 4 pkt 2 i ust. 9) albo przeznaczenie wyłącznie do odprzedaży albo najmu, dzierżawy lub "
            "leasingu bez ewidencji (art. 86a ust. 5 pkt 1). Bez żadnej z nich pojazd odlicza 50 % VAT.",
            kod="korekty.pojazd_bez_podstawy",
        )

    with operacja(conn, kontekst), transakcja(conn):
        conn.row_factory = sqlite3.Row
        faktura = conn.execute(
            "SELECT status_ksiegowania, data_wystawienia FROM faktura_zakupu WHERE id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        if faktura is None:
            raise NieprawidloweDaneError(
                f"Brak faktury zakupu #{faktura_zakupu_id}.", kod="korekty.faktura_nieznana"
            )
        wymagaj_xsd_zakupu(conn, faktura_zakupu_id)
        if faktura["status_ksiegowania"] == "zaksiegowana":
            raise NieprawidloweDaneError(
                f"Faktura #{faktura_zakupu_id} jest już zaksięgowana: udział z pojazdu musi "
                "być znany przed księgowaniem, bo od niego zależy koszt w KPiR.",
                kod="korekty.pojazd_po_ksiegowaniu",
            )
        # Wyjątek od filtra `anulowany_powod IS NULL`: wycofany wiersz zostaje w rejestrze do audytu, więc faktura z nim
        # nadal ma wpis, a pojazd wpisuje się tylko do faktury bez wpisu rejestru.
        if conn.execute(
            "SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
        ).fetchone() is not None:
            raise NieprawidloweDaneError(
                f"Faktura #{faktura_zakupu_id} ma już wpis w rejestrze VAT, więc jej odliczenia "
                "nie zmieni się tutaj. Pojazd wpisuje się przed zaksięgowaniem.",
                kod="korekty.pojazd_juz_w_rejestrze",
            )
        if udzial_procent == 100:
            _wymagaj_pelnego_po_zlozeniu_vat26(conn, numer, date.fromisoformat(faktura["data_wystawienia"]))
        udzial = (
            udzial_pojazdu_mieszanego(date.fromisoformat(faktura["data_wystawienia"]))
            if udzial_procent == 50
            else _JEDEN
        )
        conn.execute(
            "INSERT INTO rejestr_vat_pojazd (faktura_zakupu_id, przewoz_10_osob, "
            "ewidencja_przebiegu, konstrukcja_wyklucza_prywatne, odprzedaz_najem_bez_ewidencji, udzial, "
            "numer_pojazdu, rodzaj_wiersza) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                faktura_zakupu_id,
                1 if przewoz_10_osob else 0,
                1 if ewidencja_przebiegu else 0,
                1 if konstrukcja_wyklucza_prywatne else 0,
                1 if odprzedaz_najem_bez_ewidencji else 0,
                str(udzial),
                numer,
                rodzaj_wiersza,
            ),
        )
        # Odliczenie z pojazdu to udział 50 albo 100 % razy proporcja art. 90 roku odliczenia (art. 86a ust. 1 i 3
        # w związku z art. 90). Bez proporcji nie wiadomo, ile VAT wolno odliczyć, więc program odmawia.
        rok = int(rv.okres_odliczenia_zakupu(conn, faktura_zakupu_id)[:4])
        prawo, proporcja, podstawa = odliczenie_pojazdu(
            conn, rok=rok, udzial=udzial, kod="korekty.proporcja_brak", szacunek=proporcja_szacunkowa
        )
        # Rozbieżność wpisu człowieka z kursem oryginału liczy się przed zapisem rejestru, bo zasilenie zapisuje już
        # kurs z programu. Zdanie idzie do dziennika i do wyniku wejścia pojazdu.
        zdanie = rv.zapisz_rozbieznosc_wpisu_z_programem(conn, faktura_zakupu_id)
        rv.zasilanie_zakup(
            conn,
            faktura_zakupu_id,
            prawo_do_odliczenia=prawo,
            proporcja=proporcja,
            srodek_trwaly=srodek_trwaly,
            podstawa_czesciowego=podstawa if prawo == "czesciowe" else None,
        )
        return zdanie


def zdanie_terminu_vat26(termin: TerminVat26) -> str:
    """Wiersz terminu VAT-26 do wydruku. Ta sama treść w wierszu poleceń, oknie i na stronie."""
    zdanie = f"{termin.termin.isoformat()}  VAT-26 za zakup {termin.dowod} (faktura #{termin.faktura_zakupu_id})"
    if termin.po_terminie:
        return f"{zdanie}, po terminie, brak odnotowanej daty złożenia"
    return zdanie


#: Zdanie dla pustej listy terminów. Pusta lista nie znaczy, że nie ma pojazdów: pojazd z 50 %, bez ewidencji
#: albo z przewozem 10 osób jest wpisany i terminu nie ma. Zdanie jest prawdziwe w obu przypadkach, więc klienci
#: nie muszą pytać bazy o liczbę pojazdów.
ZDANIE_BRAKU_TERMINOW_VAT26 = (
    "Nie ma terminów VAT-26. Termin ma tylko pojazd wyłącznie do działalności z ewidencją przebiegu "
    "(art. 86a ust. 12 ustawy o VAT). Pojazd z udziałem 50 % albo z przewozem 10 osób takiego terminu nie ma."
)


def wskaz_fakture(conn: sqlite3.Connection, rodzaj: Literal["zakup", "sprzedaz"], wskazanie: int | str) -> int:
    """Id faktury wskazanej w formularzu numerem z dokumentu albo numerem w programie. Numer dostawcy bywa
    złożony z samych cyfr, więc gdy ten sam napis pasuje do dwóch faktur, program odmawia zamiast wybierać."""
    if isinstance(wskazanie, int):
        return wskazanie
    tekst = wskazanie.strip()
    zapytanie = (
        "SELECT id, numer_faktury, COALESCE(sprzedawca_nazwa, '') FROM faktura_zakupu "
        "WHERE (numer_faktury = ? OR id = ?) AND anulowany_powod IS NULL"
        if rodzaj == "zakup"
        else "SELECT id, numer, COALESCE(nabywca_nazwa, '') FROM faktura_sprzedazy WHERE numer = ? OR id = ?"
    )
    numer_w_programie = int(tekst) if tekst.isascii() and tekst.isdigit() else None
    wiersze = conn.execute(zapytanie, (tekst, numer_w_programie)).fetchall()
    if not wiersze:
        raise NieprawidloweDaneError(
            f"Nie ma faktury {tekst!r}. Podaj numer z faktury albo jej numer w programie.",
            kod="korekty.faktura_nieznana",
        )
    if len(wiersze) > 1:
        lista = "; ".join(f"{w[0]}: {w[1]}, {w[2]}" for w in wiersze)
        raise NieprawidloweDaneError(
            f"„{tekst}” pasuje do kilku faktur (numer w programie: numer faktury, kontrahent): {lista}. "
            "Podaj numer w programie, który nie jest numerem żadnej innej faktury, albo pełny numer faktury.",
            kod="korekty.faktura_niejednoznaczna",
        )
    return int(wiersze[0][0])


def _zdarzenia_vat26(conn: sqlite3.Connection) -> list[_ZdarzenieVat26]:
    """Zdarzenia pojazdów z obowiązkiem VAT-26 (wydatki i zmiany na pełne z ewidencją), także złożone.
    Terminy wybiera `terminy_vat26`."""
    conn.row_factory = sqlite3.Row
    zlozone_pojazdy = {w[0] for w in conn.execute("SELECT numer_pojazdu FROM rejestr_vat_pojazd_vat26").fetchall()}
    # Zmiana z datą złożenia w swoim wierszu zamyka pojazd od dnia zmiany: wydatki z tego dnia i późniejsze są już
    # objęte złożoną informacją (art. 86a ust. 14), więc nie otwierają nowego terminu. Wcześniejsze zostają otwarte.
    zlozenie_od_zmiany: dict[str, date] = {}
    for w in conn.execute(
        "SELECT p.numer_pojazdu, z.data_zmiany FROM rejestr_vat_zmiana_przeznaczenia z "
        "JOIN rejestr_vat_pojazd p ON p.faktura_zakupu_id = z.faktura_zakupu_id "
        "WHERE z.data_zlozenia_vat26 IS NOT NULL"
    ).fetchall():
        dzien_zmiany = date.fromisoformat(w["data_zmiany"])
        poprzedni = zlozenie_od_zmiany.get(w["numer_pojazdu"])
        if poprzedni is None or dzien_zmiany < poprzedni:
            zlozenie_od_zmiany[w["numer_pojazdu"]] = dzien_zmiany
    zdarzenia: list[_ZdarzenieVat26] = []
    for w in conn.execute(
        "SELECT p.faktura_zakupu_id, p.numer_pojazdu, r.data_zakupu, r.dowod_zakupu, r.okres "
        "FROM rejestr_vat_pojazd p JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = p.faktura_zakupu_id "
        "WHERE p.udzial = '1' AND p.ewidencja_przebiegu = 1 AND p.przewoz_10_osob = 0 "
        "AND r.anulowany_powod IS NULL"
    ).fetchall():
        dzien = date.fromisoformat(w["data_zakupu"])
        wyslano = _data_wyslania_jpk(conn, w["okres"])
        zdarzenia.append(
            _ZdarzenieVat26(
                dzien=dzien,
                numer=w["numer_pojazdu"],
                faktura_zakupu_id=w["faktura_zakupu_id"],
                dowod=w["dowod_zakupu"],
                termin=rv_korekty.termin_vat26(dzien, data_wyslania_jpk=wyslano),
                zlozone=w["numer_pojazdu"] in zlozone_pojazdy
                or (w["numer_pojazdu"] in zlozenie_od_zmiany and dzien >= zlozenie_od_zmiany[w["numer_pojazdu"]]),
            )
        )
    for w in conn.execute(
        "SELECT z.data_zmiany, z.faktura_zakupu_id, p.numer_pojazdu, r.dowod_zakupu, z.data_zlozenia_vat26 "
        "FROM rejestr_vat_zmiana_przeznaczenia z "
        "JOIN rejestr_vat_pojazd p ON p.faktura_zakupu_id = z.faktura_zakupu_id "
        "JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = z.faktura_zakupu_id "
        # Podstawę pełnego użycia zapisuje się także przy proporcji poniżej 100 % (wtedy prawo to `czesciowe` z
        # odliczeniem udział × proporcja), więc rozpoznaje ją podstawa, a nie prawo.
        "WHERE z.podstawa_pelnego = 'ewidencja' AND r.anulowany_powod IS NULL"
    ).fetchall():
        dzien = date.fromisoformat(w["data_zmiany"])
        zdarzenia.append(
            _ZdarzenieVat26(
                dzien=dzien,
                numer=w["numer_pojazdu"],
                faktura_zakupu_id=w["faktura_zakupu_id"],
                dowod=w["dowod_zakupu"],
                termin=_koniec_miesiaca(_okres_dnia(dzien)),
                # Zmiana z datą złożenia w swoim wierszu jest złożona; pojazd z datą w tabeli złożony jest w całości.
                zlozone=w["data_zlozenia_vat26"] is not None or w["numer_pojazdu"] in zlozone_pojazdy,
            )
        )
    return zdarzenia


def _termin_pojazdu_vat26(conn: sqlite3.Connection, numer: str) -> date | None:
    """Termin VAT-26 pojazdu, złożonego czy nie: najwcześniejsze zdarzenie tego numeru. Od niego zależy, czy data
    złożenia jest po terminie (art. 86a ust. 13 ustawy o VAT)."""
    return min((z.termin for z in _zdarzenia_vat26(conn) if z.numer == numer), default=None)


def terminy_vat26(conn: sqlite3.Connection, *, dzisiaj: date | None = None) -> tuple[TerminVat26, ...]:
    """Terminy VAT-26 dla pojazdów z obowiązkiem informacji: 25. dzień miesiąca po pierwszym wydatku,
    a nie później niż wysłanie JPK za ten miesiąc (`rv_korekty.termin_vat26`). Obowiązek ma tylko pojazd
    wykorzystywany wyłącznie do działalności (udział 100 %) z ewidencją przebiegu i bez przewozu 10 osób
    (art. 86a ust. 3 pkt 1 lit. b i ust. 12 ustawy o VAT). Pojazd z 50 %, bez ewidencji albo z przewozem 10 osób
    nie ma terminu.

    Termin jest jeden na pojazd, czyli na `numer_pojazdu`: liczy się od pierwszego wydatku na ten numer, a kolejne
    faktury tego auta go nie mnożą (art. 86a ust. 12 dotyczy pojazdu).

    Pojazd przechodzący na pełne odliczenie z ewidencją przy zmianie (art. 86a ust. 14) ma termin od zmiany:
    aktualizację informacji składa się najpóźniej do końca miesiąca zmiany. Gdy pojazd ma już termin z wydatku,
    zostaje ten wcześniejszy.

    Pojazd z odnotowaną datą złożenia (`rejestr_vat_pojazd_vat26`) i zmiana z datą złożenia w wierszu nie mają
    terminu do odnotowania. `po_terminie` liczy się względem `dzisiaj`, domyślnie z zegara programu."""
    if dzisiaj is None:
        dzisiaj = zegar.teraz().date()
    wynik: list[TerminVat26] = []
    pojazdy_z_terminem: set[str] = set()
    for z in sorted(_zdarzenia_vat26(conn), key=lambda z: (z.dzien, z.faktura_zakupu_id)):
        if z.zlozone or z.numer in pojazdy_z_terminem:
            continue
        pojazdy_z_terminem.add(z.numer)
        wynik.append(
            TerminVat26(
                faktura_zakupu_id=z.faktura_zakupu_id,
                dowod=z.dowod,
                termin=z.termin,
                numer_pojazdu=z.numer,
                po_terminie=dzisiaj > z.termin,
            )
        )
    return tuple(wynik)


def _numer_pojazdu(numer_pojazdu: str) -> str:
    """Numer pojazdu tak, jak zapisuje go rejestr: bez białych znaków, wielkimi literami. Bez numeru program nie wie,
    czy dwie faktury dotyczą tego samego auta, więc odmawia zamiast zgadywać (art. 86a ust. 12 ustawy o VAT)."""
    numer = "".join(numer_pojazdu.split()).upper()
    if not numer or numer.startswith("BRAK:"):
        raise NieprawidloweDaneError(
            "Podaj numer rejestracyjny albo VIN pojazdu (bez spacji, nie zaczynaj od „brak:”). Bez numeru terminarz "
            "VAT-26 nie odróżni dwóch faktur tego samego auta od dwóch aut (art. 86a ust. 12 ustawy o VAT).",
            kod="korekty.pojazd_bez_numeru",
        )
    return numer


def _numer_pojazdu_do_odnotowania(numer_pojazdu: str) -> str:
    """Numer pojazdu do odnotowania złożenia VAT-26. Oprócz zwykłego numeru przyjmuje etykietę `brak:<id faktury>`
    nadaną przez migrację 0335 pojazdom wpisanym przed numerem: taka etykieta już jest w rejestrze, więc przyjmuje się
    ją dokładnie, bez zmiany wielkości liter. Nowe wpisy pojazdu etykiety nie dostają (`_numer_pojazdu`)."""
    etykieta = numer_pojazdu.strip()
    if re.fullmatch(r"brak:\d+", etykieta):
        return etykieta
    return _numer_pojazdu(numer_pojazdu)


def _wymagaj_pelnego_po_zlozeniu_vat26(conn: sqlite3.Connection, numer: str, data_zakupu: date) -> None:
    """Zakup na 100 % sprzed pierwszego dnia miesiąca złożenia VAT-26, które było po terminie: do tego dnia pojazd
    liczy się jako mieszany (art. 86a ust. 13), więc program nie przyjmuje takiego zakupu z 100 %."""
    wiersz = conn.execute(
        "SELECT data_zlozenia FROM rejestr_vat_pojazd_vat26 WHERE numer_pojazdu = ?", (numer,)
    ).fetchone()
    if wiersz is None:
        return
    zlozenie = date.fromisoformat(wiersz[0])
    termin = _termin_pojazdu_vat26(conn, numer)
    if termin is None or zlozenie <= termin:
        return
    pierwszy = date(zlozenie.year, zlozenie.month, 1)
    if data_zakupu < pierwszy:
        raise NieprawidloweDaneError(
            f"Informacja VAT-26 za pojazd {numer} złożona {zlozenie.isoformat()} jest po terminie "
            f"{termin.isoformat()}, więc pełne odliczenie działa od {pierwszy.isoformat()}. Zakup z "
            f"{data_zakupu.isoformat()} nie może mieć 100 %: wpisz 50 %.",
            kod="korekty.pojazd_vat26_spozniony",
        )


def _zdanie_o_spoznieniu_vat26(conn: sqlite3.Connection, numer: str, zlozenie: date, termin: date) -> str:
    """Zdanie o skutku spóźnionej informacji: do końca miesiąca przed złożeniem pojazd liczy się jako mieszany, a zakupy
    tego pojazdu sprzed pierwszego dnia miesiąca złożenia zostają na 100 %, więc zdanie je wymienia."""
    pierwszy = date(zlozenie.year, zlozenie.month, 1)
    koniec = pierwszy - timedelta(days=1)
    zakupy = conn.execute(
        "SELECT r.dowod_zakupu FROM rejestr_vat_pojazd p "
        "JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = p.faktura_zakupu_id "
        "WHERE p.numer_pojazdu = ? AND p.udzial = '1' AND r.anulowany_powod IS NULL AND r.data_zakupu < ? "
        "ORDER BY r.data_zakupu, r.faktura_zakupu_id",
        (numer, pierwszy.isoformat()),
    ).fetchall()
    zdanie = (
        f"Informacja VAT-26 za pojazd {numer} złożona {zlozenie.isoformat()} jest po terminie {termin.isoformat()}. "
        f"Pojazd liczy się jako mieszany (50 %) do {koniec.isoformat()}, a pełne odliczenie działa od "
        f"{pierwszy.isoformat()} (art. 86a ust. 13 ustawy o VAT)."
    )
    if zakupy:
        lista = ", ".join(w[0] for w in zakupy)
        zdanie += (
            f" Zakupy tego pojazdu z datą przed {pierwszy.isoformat()} zostają na 100 %: {lista}. "
            "Program ich nie przelicza, różnicę rozlicz ręcznie."
        )
    return zdanie


def odnotuj_vat26(
    conn: sqlite3.Connection, *, kontekst: Kontekst, numer_pojazdu: str, data_zlozenia: date
) -> str:
    """Odnotowuje datę złożenia informacji VAT-26 o pojeździe (art. 86a ust. 12 i 13 ustawy o VAT). Zwraca zdanie o
    skutku spóźnienia, a przy złożeniu w terminie pusty napis. Odmawia przed zapisem: gdy data jest z przyszłości
    (dzień z zegara programu), gdy pojazdu nie ma w rejestrze VAT albo gdy data dla tego pojazdu jest już zapisana.
    Zapis i wpis w dzienniku są w tej samej transakcji."""
    numer = _numer_pojazdu_do_odnotowania(numer_pojazdu)
    if data_zlozenia > zegar.teraz().date():
        raise NieprawidloweDaneError(
            f"Data złożenia VAT-26 ({data_zlozenia.isoformat()}) jest z przyszłości. Odnotować można tylko złożoną informację.",
            kod="korekty.vat26_z_przyszlosci",
        )
    with operacja(conn, kontekst), transakcja(conn):
        if conn.execute(
            "SELECT 1 FROM rejestr_vat_pojazd WHERE numer_pojazdu = ? LIMIT 1", (numer,)
        ).fetchone() is None:
            raise NieprawidloweDaneError(
                f"W rejestrze VAT nie ma pojazdu {numer}. Najpierw wpisz pojazd z zakupu, potem jego datę złożenia.",
                kod="korekty.pojazd_nieznany",
            )
        if conn.execute(
            "SELECT 1 FROM rejestr_vat_pojazd_vat26 WHERE numer_pojazdu = ?", (numer,)
        ).fetchone() is not None:
            raise NieprawidloweDaneError(
                f"Data złożenia VAT-26 dla pojazdu {numer} jest już zapisana. Drugiej daty program nie przyjmuje.",
                kod="korekty.vat26_juz_zapisany",
            )
        conn.execute(
            "INSERT INTO rejestr_vat_pojazd_vat26 (numer_pojazdu, data_zlozenia) VALUES (?, ?)",
            (numer, data_zlozenia.isoformat()),
        )
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_pojazd_vat26_odnotowany",
            encja="rejestr_vat_pojazd_vat26",
            dane_po={"numer_pojazdu": numer, "data_zlozenia": data_zlozenia.isoformat()},
        )
        termin = _termin_pojazdu_vat26(conn, numer)
        if termin is None or data_zlozenia <= termin:
            return ""
        return _zdanie_o_spoznieniu_vat26(conn, numer, data_zlozenia, termin)



def _suma_kolumn(wiersz: sqlite3.Row, kolumny: tuple[str, ...]) -> Decimal:
    return sum((_dec(wiersz[k] or 0) for k in kolumny), _ZERO)


def _obroty_roku(conn: sqlite3.Connection, rok: int) -> tuple[Decimal, Decimal]:
    """Obrót z prawem do odliczenia i obrót ogółem roku `rok` z rejestru sprzedaży, bez VAT.

    Z prawem: sprzedaż opodatkowana 23, 8 i 5 % oraz 0 %, WDT (K_21), eksport (K_22) i świadczenia
    „np II” (K_12, art. 100 ust. 1 pkt 4). Bez prawa: zwolniona (K_10) i zwolniona z raportu kasy (RO zw). Wyłączenia z ust. 5 i 6
    program nie zna, więc wchodzą do obrotu w pełnej wysokości.

    „np I” zapisuje się w K_11 bez K_12. Dałoby prawo tylko wtedy, gdyby w kraju była to czynność
    opodatkowana (art. 86 ust. 8 pkt 1), a tego program nie wie. Gdy w tym roku są też zwolnienia
    (K_10), odmawia z komunikatem. Bez zwolnień każda czynność w kraju dawałaby prawo, więc np I
    wlicza się z prawem.

    Sprzedaż OSS (WSTO, TBE ze stawką państwa, z dnia w rejestracji) nie ma K_xx, ale jest opodatkowana w kraju
    konsumenta, więc wchodzi do obrotu z prawem i do mianownika, bez podwójnego liczenia z K_xx. Odmowy jak przy np I
    program nie stosuje do niej: to decyzja właściciela, bo zakłada, że czynność w kraju byłaby opodatkowana."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE okres >= ? AND okres <= ?",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchall()
    z_prawem = sum(
        (_suma_kolumn(w, ("k_13", "k_15", "k_17", "k_19", "k_21", "k_22")) for w in wiersze),
        _ZERO,
    )
    # Raporty dobowe z kasy (RO) bez faktury: 23, 8, 5 i 0 % wchodzą do obrotu z prawem i do mianownika tak jak rejestr
    # sprzedaży (K_13 do K_20 w JPK_V7M). Zwolniona z kasy (zw, K_10) to obrót bez prawa do odliczenia.
    raporty_kasy = conn.execute(
        "SELECT stawka, netto FROM rejestr_vat_raport_kasy WHERE okres >= ? AND okres <= ?",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchall()
    z_prawem += sum((_dec(netto) for stawka, netto in raporty_kasy if stawka != "zw"), _ZERO)
    np_ii = sum((_suma_kolumn(w, ("k_12",)) for w in wiersze), _ZERO)
    np_wszystkie = sum((_suma_kolumn(w, ("k_11",)) for w in wiersze), _ZERO)
    zwolnione = sum((_suma_kolumn(w, ("k_10",)) for w in wiersze), _ZERO)
    zwolnione += sum((_dec(netto) for stawka, netto in raporty_kasy if stawka == "zw"), _ZERO)
    np_i = np_wszystkie - np_ii
    z_prawem += np_ii
    z_prawem += rv.netto_oss_w_procedurze_pln(conn, rok)
    if np_i != _ZERO:
        if zwolnione != _ZERO:
            raise NieprawidloweDaneError(
                f"W {rok} r. jest sprzedaż poza krajem bez oznaczenia np II ({np_i} zł) obok sprzedaży "
                "zwolnionej. Czy taka czynność dałaby prawo do odliczenia w kraju, zależy od tego, czy "
                "w kraju byłaby zwolniona (art. 86 ust. 8 pkt 1 ustawy o VAT). Program tego nie wie, "
                "więc proporcji nie liczy.",
                kod="korekty.np_bez_wskazania",
            )
        z_prawem += np_i
    return z_prawem, z_prawem + zwolnione


def _vat_nieodliczony_roku(conn: sqlite3.Connection, rok: int) -> Decimal:
    """VAT z zakupów roku `rok`, którego program nie odlicza (art. 90 ust. 10 pkt 1)."""
    wiersze = conn.execute(
        "SELECT r.faktura_zakupu_id, r.prawo_do_odliczenia, r.proporcja_odliczenia "
        "FROM rejestr_vat_zakup r "
        "WHERE r.okres >= ? AND r.okres <= ? AND r.anulowany_powod IS NULL",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchall()
    return sum(
        (
            rv.vat_nieodliczony(
                rv.netto_i_vat_zakupu_pln(conn, faktura_id)[1],
                prawo,
                _dec(proporcja) if proporcja is not None else None,
            )
            for faktura_id, prawo, proporcja in wiersze
        ),
        _ZERO,
    )


def _sprzedaz_bez_zwolnien(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy w `rok` jest sprzedaż i żadna nie jest zwolniona. „np I” obok zwolnionej, przy której `_obroty_roku` odmawia,
    to też rok ze zwolnieniem."""
    try:
        z_prawem, calkowity = _obroty_roku(conn, rok)
    except NieprawidloweDaneError as blad:
        if blad.kod != _KOD_NP_BEZ_WSKAZANIA:
            raise
        return False
    return calkowity > _ZERO and calkowity == z_prawem


def _brak_sprzedazy_w_latach(conn: sqlite3.Connection, rok: int) -> bool:
    """Brak jakiejkolwiek sprzedaży w `rok - 1` i w `rok`. Wtedy nie ma działalności mieszanej, a czy są czynności
    zwolnione, wie tylko podatnik. Rok z „np I” bez wskazania nie jest pusty, więc nie wchodzi tutaj."""
    try:
        return _obroty_roku(conn, rok - 1)[1] == _ZERO and _obroty_roku(conn, rok)[1] == _ZERO
    except NieprawidloweDaneError as blad:
        if blad.kod != _KOD_NP_BEZ_WSKAZANIA:
            raise
        return False


def proporcja_roku(conn: sqlite3.Connection, rok: int) -> ProporcjaRoku:
    """Proporcja art. 90 dla `rok` z obrotu roku poprzedniego (ust. 3 i 4, zaokrąglona w górę).

    Brak obrotu w roku poprzednim albo poniżej 30 000 zł daje `proporcja=None`: wtedy
    prewspółczynnik szacunkowy (ust. 8) podaje podatnik, a jego zawiadomienie idzie do
    25. dnia miesiąca po pierwszym zastosowaniu. Odczyt, niczego nie zapisuje.

    Wyjątek: gdy w roku poprzednim i w `rok` nie ma sprzedaży zwolnionej (K_10), a w `rok` jest sprzedaż, proporcja
    to 100 % z samych danych (art. 90 ust. 3: udział obrotu z prawem w całym obrocie). Nie jest to szacunek z ust. 8.
    Zwolnienie pojawiające się później w `rok` zmienia proporcję roku, więc różnicę wyrównuje korekta roczna."""
    z_prawem, calkowity = _obroty_roku(conn, rok - 1)
    nieodliczony = _vat_nieodliczony_roku(conn, rok)
    if calkowity < rejestr_regul.wartosc(rejestr_regul.VAT_PROG_OBROTU_UST8, date(rok, 1, 1)):
        # Bieżący rok czyta się dopiero tutaj: gdy obrót roku poprzedniego wystarcza, sprzedaż z `rok` niczego nie zmienia.
        return ProporcjaRoku(
            rok=rok,
            obrot_z_prawem=z_prawem,
            obrot_calkowity=calkowity,
            proporcja=_JEDEN if calkowity == z_prawem and _sprzedaz_bez_zwolnien(conn, rok) else None,
            alternatywa=None,
            nieodliczony_w_roku=nieodliczony,
        )
    proporcja = rv_korekty.proporcja_art90(z_prawem, calkowity)
    return ProporcjaRoku(
        rok=rok,
        obrot_z_prawem=z_prawem,
        obrot_calkowity=calkowity,
        proporcja=proporcja,
        alternatywa=rv_korekty.korekta_proporcji_ust10(
            proporcja, nieodliczony, na_dzien=date(rok, 1, 1)
        ),
        nieodliczony_w_roku=nieodliczony,
    )


def zdania_proporcji(p: ProporcjaRoku) -> tuple[str, ...]:
    """Zdania o proporcji art. 90 dla okna, strony i CLI: jedno miejsce na tekst."""
    if p.proporcja is None:
        zdania: tuple[str, ...] = (
            f"Proporcja za {p.rok}: szacunkowa (art. 90 ust. 8), bo obrót roku poprzedniego to "
            f"{p.obrot_calkowity} zł, czyli poniżej 30 000 zł albo brak. Podatnik podaje szacunek "
            "przy zakupie i zawiadamia urząd do 25. dnia miesiąca po pierwszym zastosowaniu.",
        )
    elif p.obrot_calkowity == _ZERO:
        zdania = (
            f"Proporcja za {p.rok}: {p.proporcja * 100:.0f} %, bo w roku poprzednim nie było obrotu, a w {p.rok} "
            "nie ma sprzedaży zwolnionej (art. 90 ust. 3).",
        )
    else:
        zdania = (
            f"Proporcja za {p.rok}: {p.proporcja * 100:.0f} % (art. 90 ust. 4): obrót z prawem "
            f"{p.obrot_z_prawem} zł z {p.obrot_calkowity} zł roku poprzedniego.",
        )
        if p.alternatywa is not None:
            zdania += (
                f"Art. 90 ust. 10 pozwala przyjąć {p.alternatywa * 100:.0f} %; "
                "program tej wartości nie stosuje sam.",
            )
    return zdania + (f"Nieodliczony VAT z zakupów roku {p.rok}: {p.nieodliczony_w_roku} zł.",)


def zdania_harmonogramu(kwoty: dict[str, Decimal]) -> tuple[str, ...]:
    """Zdania o K_44 z zmiany przeznaczenia: w której deklaracji i ile (art. 91 ust. 3)."""
    if not kwoty:
        return ("Ta faktura nie ma korekty K_44 z zmiany przeznaczenia w okresie korekty.",)
    return tuple(f"K_44 {kwota} zł w deklaracji za {okres}" for okres, kwota in kwoty.items())


def korekty_nabywcy_okresu(conn: sqlite3.Connection, okres: str) -> tuple[WierszZakupu, ...]:
    """Wiersze korekty nabywcy (art. 89b, K_46 i K_47) z tym okresem, dla skrzynki pracy."""
    _, zakup = wiersze_okresu(conn, okres)
    return tuple(w for w in zakup if "k_46" in w.kwoty or "k_47" in w.kwoty)


def _data_wyslania_jpk(conn: sqlite3.Connection, okres: str) -> date | None:
    """Dzień, w którym JPK_V7M albo JPK_V7K za `okres` (miesiąc pliku) został przyjęty przez urząd albo
    odnotowany jako złożony. Brak takiego złożenia to None: termin wtedy zostaje 25. dniem. Kwartalny podatnik
    wysyła ten sam miesięczny plik w JPK_V7K, więc wcześniejsza wysyłka skraca termin tak samo."""
    wiersz = conn.execute(
        f"SELECT zlozono FROM v_zlozenie WHERE ({WARUNEK_JPK} OR {WARUNEK_JPK_V7K}) "
        "AND okres = ? AND status = 'przyjete' ORDER BY zlozono LIMIT 1",
        (okres,),
    ).fetchone()
    if wiersz is None or not wiersz[0]:
        return None
    return date.fromisoformat(str(wiersz[0])[:10])


RodzajWyjasnienia = Literal[
    "nadwyzka",
    "korekta_na_minus",
    "data_w_xml",
    "brak_zlozenia",
    "wiele_terminow",
    "brak_xml",
    "korekta_po_uldze",
    "zaplata_po_uldze",
    "podstawa_nieznana",
    "udzial_nieznany",
    "zmiana_przeznaczenia",
    "proporcja_roku_nieznana",
    "srodek_nabycia",
    "pojazd_86a_bez_wiersza",
    "zbycie_w_okresie_korekty",
]


@dataclass(frozen=True)
class WyjasnienieKorekty:
    """Pozycja do wyjaśnienia w ewidencji korekt: program nie rozstrzyga jej sam. Nie blokuje JPK; `kwota`
    to kwota, której dotyczy uwaga. `data_w_xml`: zapłata z XML i wpis ewidencji o tej samej kwocie, inna data,
    obie liczone. `nadwyzka`: zapłaty z XML ponad brutto. `korekta_na_minus`: faktura korygująca bez
    powiązania albo po okresie 90. dnia. `brak_zlozenia`: zapłata po końcu okresu deklaracji, przed jej
    terminem, bez wpisu złożenia (liczona jako przed złożeniem). `wiele_terminow`: faktura zakupu z kilkoma
    terminami (raty), której nie liczy się K_46, bo nie wiadomo, która część VAT jest nieuregulowana.
    `brak_xml`: faktura zakupu bez czytelnego XML (spoza KSeF, bez ścieżki albo z brakującym plikiem). Nie wiadomo,
    czy minęło 90 dni od terminu, więc K_46 nie jest liczony, a pozycja zostaje do rozstrzygnięcia.
    `udzial_nieznany`: wiersz z częściowym prawem zapisany przed udziałem pojazdu (strona `nabycie`: `faktura_id`
    to id wiersza nabycia WNT albo IMP). Korekta rocznej kwoty nie liczy, bo nie wie, czy to pojazd-50.
    `proporcja_roku_nieznana`: korekta z proporcji środka za rok bez obrotu, którego proporcji nie da się policzyć
    (art. 90 ust. 3); reszta lat liczy się dalej."""

    okres: str
    rodzaj: RodzajWyjasnienia
    strona: Literal["sprzedaz", "zakup", "nabycie"]
    faktura_id: int
    dowod: str
    kwota: Decimal
    powod: str


def _koniec_kwartalu(okres: str) -> str:
    """Ostatni miesiąc kwartału `okres` ('RRRR-MM'): tam leży deklaracja JPK_V7K (art. 99 ust. 2 i 3)."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    return f"{rok:04d}-{(miesiac - 1) // 3 * 3 + 3:02d}"


def _najwczesniejsze_zlozenie(conn: sqlite3.Connection, warunek: str, okres: str) -> date | None:
    """Dzień najwcześniejszego nieodrzuconego złożenia spełniającego `warunek` za `okres`.
    Wysyłka programu zapisuje chwilę w UTC (`wyslano_ts` z końcówką Z), więc dzień liczy się w Polsce;
    wpis ręczny ma datę z UPO, którą wpisał człowiek."""
    wiersz = conn.execute(
        f"SELECT zlozono, zrodlo FROM v_zlozenie WHERE ({warunek}) AND okres = ? "
        "AND status <> 'odrzucone' ORDER BY zlozono LIMIT 1",
        (okres,),
    ).fetchone()
    if wiersz is None or not wiersz[0]:
        return None
    if wiersz[1] == "program":
        return dzien_w_polsce(str(wiersz[0]))
    return date.fromisoformat(str(wiersz[0])[:10])


def _data_zlozenia_deklaracji(conn: sqlite3.Connection, okres: str) -> date | None:
    """Dzień złożenia deklaracji, w której wchodzi korekta za `okres` ulgi (art. 89a ust. 3 i 4): JPK_V7M
    za ten miesiąc, a przy kwartalnym JPK_V7K za ostatni miesiąc kwartału. Źródło to `v_zlozenie`, czyli
    wysyłki programu i wpisy ręczne wszystkich kanałów. Brak wpisu to None: co to znaczy, rozstrzyga
    `_przed_i_po_zlozeniu`. Oba wpisy naraz to odmowa, bo nie wiadomo, który jest deklaracją."""
    v7m = _najwczesniejsze_zlozenie(conn, WARUNEK_JPK, okres)
    v7k = _najwczesniejsze_zlozenie(conn, WARUNEK_JPK_V7K, _koniec_kwartalu(okres))
    if v7m is not None and v7k is not None:
        raise NieprawidloweDaneError(
            f"Za {okres} są dwa złożenia: JPK_V7M za ten miesiąc ({v7m.isoformat()}) i JPK_V7K za "
            f"kwartał ({v7k.isoformat()}). Program nie wie, które jest deklaracją tego okresu: popraw wpis "
            "w rejestrze złożeń.",
            kod="korekty.zlozenie_sprzeczne",
        )
    return v7m or v7k


def _deklaracja_za(conn: sqlite3.Connection, okres: str) -> tuple[str, str]:
    """Okres deklaracji obejmujący `okres` i rodzaj JPK: JPK_V7K za ostatni miesiąc kwartału przy kwartalnym
    profilu, JPK_V7M za ten miesiąc przy miesięcznym (art. 99 ust. 1–3 ustawy o VAT). Brak metody z profilu to
    odmowa: program nie zakłada metody miesięcznej."""
    kwartalny = podatki_profil.jpk_kwartalny(conn, okres, date.min)
    if kwartalny is None:
        raise NieprawidloweDaneError(
            f"Za {okres} program nie ustala z profilu albo kartoteki statusu VAT spółki, "
            "czy podatnik składa JPK miesięcznie czy kwartalnie. "
            "Od tego zależy koniec okresu rozliczeniowego (art. 89a ust. 3 i 4, art. 89b ust. 1a), "
            f"więc {_RADA_METODY_JPK}.",
            kod="korekty.brak_metody_jpk",
        )
    if kwartalny:
        return _koniec_kwartalu(okres), "JPK_V7K"
    return okres, "JPK_V7M"


def _koniec_okresu_gdy_trzeba(conn: sqlite3.Connection, okres: str, daty: Sequence[date]) -> date:
    """Ostatni dzień okresu rozliczeniowego, w którym leży `okres`. Metoda z profilu jest potrzebna tylko, gdy
    któraś z `daty` wypada po końcu miesiąca `okres`: do tego miesiąca obie metody dają ten sam wynik, więc
    faktura sprzed lat bez profilu nie blokuje JPK, dopóki jej zapłaty są w tym miesiącu."""
    koniec_miesiaca = _koniec_miesiaca(okres)
    if all(dzien <= koniec_miesiaca for dzien in daty):
        return koniec_miesiaca
    okres_deklaracji, _ = _deklaracja_za(conn, okres)
    return _koniec_miesiaca(okres_deklaracji)


def _koniec_90_i_miejsce_k46(conn: sqlite3.Connection, okres_90: str, okres: str) -> tuple[date, str]:
    """Koniec okresu rozliczeniowego, w którym upływa 90. dzień od terminu (art. 89b ust. 1 i 1a), i okres JPK,
    w którym wchodzi K_46. Miesięczny podatnik: miesiąc 90. dnia. Kwartalny: ostatni miesiąc kwartału, bo zapłata
    do końca kwartału jest w terminie (ust. 1a). Metoda z profilu jest potrzebna tylko dla `okres` w tym samym
    kwartale co 90. dzień i tylko wtedy, gdy koniec kwartału różni się od końca miesiąca. Bez profilu odmowa:
    program nie wie, w którym okresie wpisać K_46."""
    koniec_miesiaca = _koniec_miesiaca(okres_90)
    ostatni_miesiac_kwartalu = _koniec_kwartalu(okres_90)
    if ostatni_miesiac_kwartalu == okres_90 or _koniec_kwartalu(okres) != ostatni_miesiac_kwartalu:
        return koniec_miesiaca, okres_90
    kwartalny = podatki_profil.jpk_kwartalny(conn, okres, date.min)
    if kwartalny is None:
        raise NieprawidloweDaneError(
            f"Za {okres} program nie ustala z profilu albo kartoteki statusu VAT spółki, "
            "czy podatnik składa JPK miesięcznie czy kwartalnie. "
            "Od tego zależy, czy korekta art. 89b (K_46) wchodzi w miesiąc 90. dnia czy na koniec kwartału, "
            f"więc {_RADA_METODY_JPK}.",
            kod="korekty.brak_metody_jpk",
        )
    if kwartalny:
        return _koniec_miesiaca(ostatni_miesiac_kwartalu), ostatni_miesiac_kwartalu
    return koniec_miesiaca, okres_90


def _brutto_zdarzenia(zdarzenie: podatki_vat_kasowy.Zdarzenie) -> Decimal:
    """Brutto zapłaty: suma kwot K wszystkich kolumn zdarzenia (podstawa i VAT)."""
    return sum((_dec(kwota) for kwota in zdarzenie.kwoty.values()), _ZERO)


def _termin_deklaracji(okres_deklaracji: str) -> date:
    """Termin złożenia deklaracji za `okres_deklaracji`: 25. dzień miesiąca następującego po okresie, przesunięty
    na dzień roboczy (art. 99 ust. 1–3 ustawy o VAT)."""
    pierwszy_dzien_po = _koniec_miesiaca(okres_deklaracji) + timedelta(days=1)
    return terminarz_model.przesun_na_dzien_roboczy(pierwszy_dzien_po.replace(day=25))


def _przed_i_po_zlozeniu(
    conn: sqlite3.Connection,
    okres_ulgi: str,
    okres: str,
    zdarzenia: Sequence[podatki_vat_kasowy.Zdarzenie],
    faktura_id: int,
    wyjasnienia: list[WyjasnienieKorekty],
) -> tuple[list[podatki_vat_kasowy.Zdarzenie], list[podatki_vat_kasowy.Zdarzenie]]:
    """Zapłaty ulgi przed złożeniem deklaracji za `okres_ulgi` i po nim (art. 89a ust. 3 i 4).

    Z wpisem złożenia rozstrzyga data. Bez wpisu zapłata do końca okresu deklaracji jest przed złożeniem, bo
    deklaracja za okres nie może być złożona przed jego końcem. Zapłata po tym końcu, a przed terminem złożenia,
    liczy się jako przed złożeniem, ale idzie do wyjaśnień: deklaracja mogła już pójść. Zapłata po terminie bez
    wpisu to odmowa, bo deklaracja powinna już być złożona, a program nie wie, kiedy."""
    if not zdarzenia:
        return [], []
    data = _data_zlozenia_deklaracji(conn, okres_ulgi)
    if data is not None:
        return [z for z in zdarzenia if z.data <= data], [z for z in zdarzenia if z.data > data]
    koniec = _koniec_okresu_gdy_trzeba(conn, okres_ulgi, [z.data for z in zdarzenia])
    if all(z.data <= koniec for z in zdarzenia):
        return list(zdarzenia), []
    okres_deklaracji, rodzaj = _deklaracja_za(conn, okres_ulgi)
    termin = _termin_deklaracji(okres_deklaracji)
    po_terminie = [z for z in zdarzenia if z.data > termin]
    if po_terminie:
        raise NieprawidloweDaneError(
            f"Za okres ulgi {okres_ulgi} nie ma w rejestrze złożeń deklaracji, a zapłata z dnia "
            f"{po_terminie[0].data.isoformat()} przypada po terminie złożenia {rodzaj} za {okres_deklaracji} "
            f"({termin.isoformat()}), więc deklaracja powinna być już złożona. Zapłata przed złożeniem znosi ulgę, "
            "po złożeniu daje zwrot w okresie zapłaty (art. 89a ust. 3 i 4), a program nie zgaduje daty. "
            f"Odnotuj złożenie: python -m eliczydlo zlozenia dodaj --kanal inny --rodzaj {rodzaj} "
            f"--okres {okres_deklaracji} --zlozono <data z UPO>.",
            kod="korekty.brak_zlozenia",
        )
    for z in zdarzenia:
        if z.okres == okres and z.data > koniec:
            wyjasnienia.append(
                WyjasnienieKorekty(
                    okres=okres,
                    rodzaj="brak_zlozenia",
                    strona="sprzedaz",
                    faktura_id=faktura_id,
                    dowod=_dowod(conn, "sprzedaz", faktura_id),
                    kwota=_brutto_zdarzenia(z),
                    powod=(
                        f"zapłata z dnia {z.data.isoformat()} jest po końcu okresu deklaracji ({koniec.isoformat()}), "
                        f"a nie ma wpisu złożenia {rodzaj} za {okres_deklaracji}: liczona jako przed złożeniem, "
                        "więc znosi ulgę. Jeśli deklaracja była złożona przed tą zapłatą, odnotuj złożenie"
                    ),
                )
            )
    return list(zdarzenia), []


def _ogranicz_do_brutto(
    zaplaty: list[tuple[date, Decimal]], brutto: Decimal
) -> tuple[list[tuple[date, Decimal]], Decimal]:
    """Zapłaty do brutto (od najwcześniejszej) i nadwyżka ponad brutto. Używane tylko dla zapłat z XML
    po uzgodnieniu z ewidencją: zapłata z ewidencji ponad brutto to odmowa wcześniej. Nadwyżka nie wchodzi do
    K_46 ani K_47 i idzie do wyjaśnienia."""
    uzyte: list[tuple[date, Decimal]] = []
    pozostalo = brutto
    nadwyzka = _ZERO
    for dzien, kwota in sorted(zaplaty):
        if kwota <= _ZERO:
            continue
        czesc = min(kwota, max(pozostalo, _ZERO))
        if czesc > _ZERO:
            uzyte.append((dzien, czesc))
        pozostalo -= czesc
        nadwyzka += kwota - czesc
    return uzyte, nadwyzka


def _dowod(conn: sqlite3.Connection, strona: str, faktura_id: int) -> str:
    """Numer dokumentu z rejestru VAT, do opisu pozycji do wyjaśnienia."""
    if strona == "sprzedaz":
        wiersz = conn.execute(
            "SELECT dowod_sprzedazy FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
        ).fetchone()
    else:
        wiersz = conn.execute(
            "SELECT dowod_zakupu FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL", (faktura_id,)
        ).fetchone()
    return str(wiersz[0]) if wiersz is not None and wiersz[0] else f"#{faktura_id}"


# --- Zmiana przeznaczenia środka trwałego (art. 91 ust. 7a i 7b) ---


def _data_przyjecia_z_ewidencji(conn: sqlite3.Connection, faktura_zakupu_id: int) -> date | None:
    """Przyjęcie do użytkowania z ewidencji środka tej faktury (`data_przyjecia`), albo None."""
    wiersz = conn.execute(
        "SELECT data_przyjecia FROM srodek_trwaly WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchone()
    return None if wiersz is None else date.fromisoformat(str(wiersz[0])[:10])


def _odmowa_innej_wartosci_skladnika(conn: sqlite3.Connection, zakup: sqlite3.Row) -> None:
    """Gdy faktura ma wpis środka w ewidencji, jej wartość początkowa z ewidencji musi być równa wartości całej
    faktury (netto plus VAT nieodliczony). Różnica znaczy, że faktura ma więcej niż ten jeden składnik (np. kilka
    laptopów na jednej fakturze). Wtedy próg 15 000 zł i K_44 liczyłyby się od całej faktury, a program nie dzieli
    kwoty faktury między składniki, więc odmawia (art. 91 ust. 2 i 7a ustawy o VAT)."""
    wiersz = conn.execute(
        "SELECT wartosc_poczatkowa, data_przyjecia FROM srodek_trwaly WHERE faktura_zakupu_id = ?",
        (zakup["faktura_zakupu_id"],),
    ).fetchone()
    if wiersz is None:
        return
    wartosc_skladnika = _zaokr(Decimal(str(wiersz[0])))
    # Składnik przyjęty przed korektą niesie wartość faktury sprzed korekty, a przyjęty po niej wartość z korektami
    # zaksięgowanymi do dnia przyjęcia albo ze wszystkimi. Obie to ta sama faktura i jeden składnik, więc zmiana
    # przeznaczenia po korekcie nie jest odmową.
    dopuszczalne = {
        _zaokr(_wartosc_poczatkowa(conn, zakup, z_korektami=False)),
        _zaokr(_wartosc_poczatkowa(conn, zakup)),
    }
    if wiersz[1]:
        przyjecie = date.fromisoformat(str(wiersz[1])[:10])
        dopuszczalne.add(_zaokr(_wartosc_poczatkowa(conn, zakup, do_dnia=przyjecie)))
    wartosc_faktury = _zaokr(_wartosc_poczatkowa(conn, zakup))
    if wartosc_skladnika not in dopuszczalne:
        raise NieprawidloweDaneError(
            f"Wartość początkowa składnika w ewidencji ({wartosc_skladnika} zł) różni się od wartości całej faktury "
            f"#{zakup['faktura_zakupu_id']} ({wartosc_faktury} zł netto i VAT nieodliczony). Faktura ma więcej niż jeden "
            "składnik albo składnik nie jest całą fakturą. Program nie dzieli kwoty faktury między składniki, "
            "więc korekty nie liczy.",
            kod="korekty.wartosc_skladnika_nie_faktury",
        )


@dataclass(frozen=True)
class DaneSrodkaKorekty:
    """Oddanie do użytkowania i rodzaj środka, od których liczy się korekta. Miesiąc potrzebny
    jest przy wartości do 15 000 zł (12 miesięcy z ust. 7c), rodzaj przy wyższej (5 albo 10 lat).
    Pole, którego przepis nie wymaga, zostaje None."""

    rok_oddania: int
    miesiac_oddania: int | None
    nieruchomosc: bool | None


def _dane_srodka(conn: sqlite3.Connection, faktura_zakupu_id: int) -> DaneSrodkaKorekty:
    """Dane korekty tej faktury. Rok i miesiąc oddania biorą się z ewidencji środka, a gdy środka tam nie ma, z wpisu
    danych środka albo zmiany przeznaczenia. Ewidencja nie niesie rodzaju (nieruchomość), więc rodzaj bierze się tylko
    z wpisu, a jego brak to brak rodzaju, nie wartość domyślna. Brak roku oddania to odmowa."""
    brak = NieprawidloweDaneError(
        f"Faktura zakupu #{faktura_zakupu_id} nie ma roku oddania: środka nie ma w ewidencji i nie wpisano danych "
        "środka. Program nie zgaduje. Podaj rok poleceniem `korekty-vat dane-srodka --rok-oddania RRRR` "
        "(a przy wartości do 15 000 zł także `--miesiac-oddania`).",
        kod="korekty.brak_danych_srodka",
    )
    zapisane = conn.execute(
        "SELECT rok_oddania, miesiac_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty "
        "WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    data_ewidencji = _data_przyjecia_z_ewidencji(conn, faktura_zakupu_id)
    rok: int | None
    miesiac: int | None
    if data_ewidencji is not None:
        if zapisane is not None and (
            zapisane["rok_oddania"] not in (None, data_ewidencji.year)
            or zapisane["miesiac_oddania"] not in (None, data_ewidencji.month)
        ):
            raise NieprawidloweDaneError(
                f"Oddanie w ewidencji ({data_ewidencji.isoformat()}) różni się od oddania podanego "
                "przy zmianie albo przy danych środka. Korekty liczy się z jednych danych.",
                kod="korekty.rok_rozni_sie_od_ewidencji",
            )
        rok, miesiac = data_ewidencji.year, data_ewidencji.month
    elif zapisane is not None:
        rok, miesiac = zapisane["rok_oddania"], zapisane["miesiac_oddania"]
    else:
        raise brak
    if rok is None:
        raise brak
    nieruchomosc = None if zapisane is None else zapisane["nieruchomosc"]
    return DaneSrodkaKorekty(
        rok_oddania=int(rok),
        miesiac_oddania=None if miesiac is None else int(miesiac),
        nieruchomosc=None if nieruchomosc is None else bool(nieruchomosc),
    )


def _odmow_poprawki_srodka(conn: sqlite3.Connection, faktura_zakupu_id: int, roki: Sequence[int]) -> None:
    """Poprawka roku oddania albo rodzaju przepisuje K_44 tego środka, bo korekta idzie w każdym roku po roku oddania
    przez okres (art. 91 ust. 2 i 3). Przechodzi tylko przed złożeniem: odmawia, gdy faktura ma zmianę przeznaczenia,
    gdy JPK za pierwszy okres roku po najwcześniejszym z `roki` albo późniejszy jest złożony, albo gdy wysyłka za
    ten okres nie ma wyniku. Kontrole to te same funkcje co przy wierszu zamkniętym. Komunikat podaje okres."""
    if conn.execute(
        "SELECT 1 FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ? LIMIT 1", (faktura_zakupu_id,)
    ).fetchone() is not None:
        raise NieprawidloweDaneError(
            "Faktura ma zmianę przeznaczenia, więc jej korekta liczy się ze zmiany. Poprawka danych środka zmieniłaby ją "
            "po cichu, dlatego odmawia.",
            kod="korekty.dane_srodka_zablokowane",
        )
    _odmow_po_zlozeniu_jpk(conn, roki)


def _odmow_po_zlozeniu_jpk(conn: sqlite3.Connection, roki: Sequence[int]) -> None:
    """Kontrola wspólna dla danych środka: poprawka przechodzi tylko, gdy JPK za pierwszy okres roku po najwcześniejszym
    z `roki` nie jest złożony i wysyłka za ten okres nie czeka na wynik. Dotyczy też poprawy oddania przy zmianie."""
    okres = _pierwszy_okres_roku(conn, min(roki) + 1)
    if rv.jpk_zlozony_od(conn, okres):
        raise NieprawidloweDaneError(
            f"Złożono JPK za {okres} albo późniejszy, a w okresie {okres} wchodzi korekta K_44 tego środka. "
            "Poprawka danych odmawia, a korekta idzie poza programem.",
            kod="korekty.dane_srodka_zablokowane",
        )
    if rv.wysylka_w_drodze_od(conn, okres):
        raise NieprawidloweDaneError(
            f"Wysyłka JPK za {okres} na bramkę produkcyjną nie ma wyniku, a w tym okresie wchodzi korekta K_44 tego "
            "środka. Sprawdź w e-Urzędzie Skarbowym, czy deklaracja jest zarejestrowana; gdy nie, zamknij próbę "
            "poleceniem `jpk zamknij-probe`, a potem wpisz dane.",
            kod="korekty.dane_srodka_zablokowane",
        )


def _wartosc_poczatkowa_nabycia(wiersz: sqlite3.Row) -> Decimal:
    """Wartość początkowa środka z nabycia: netto plus VAT nieodliczony, oba w złotych (art. 22g ust. 3 PIT,
    art. 91 ust. 7a). Netto i podatek nabycia są już w złotych, więc kursu nie trzeba przeliczać."""
    nieodliczony = rv.vat_nieodliczony(
        _dec(wiersz["podatek_pln"]),
        wiersz["prawo_do_odliczenia"],
        _dec(wiersz["proporcja_odliczenia"]) if wiersz["proporcja_odliczenia"] is not None else None,
    )
    return _dec(wiersz["netto_pln"]) + nieodliczony


def _odmow_poprawki_srodka_nabycia(conn: sqlite3.Connection, roki: Sequence[int]) -> None:
    """Poprawka danych nabycia przechodzi tak samo jak zakupu, z ta różnicą, że nabycie nie ma zmiany przeznaczenia
    (zmiana zapisuje się tylko dla zakupu), więc sprawdza się wyłącznie złożenie JPK i wysyłkę."""
    _odmow_po_zlozeniu_jpk(conn, roki)


def _nabycie_srodka(conn: sqlite3.Connection, nabycie_id: int, *, do_okresu: str | None = None) -> sqlite3.Row:
    """Wiersz nabycia WNT albo importu towarów, który jest środkiem trwałym z częściowym prawem. Inny wiersz to odmowa.
    Netto i podatek obejmują niewycofane korekty nabycia, bo to one razem dają wartość środka i podatek do rozliczenia.
    `do_okresu` (RRRR-MM) bierze tylko korekty z okresem do tego miesiąca włącznie. Nota z późniejszego okresu nie
    zmienia wartości środka za lata minione, bo korekta zmniejsza podatek naliczony w okresie otrzymania noty (art. 86 ust. 19a)."""
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = conn.execute(
        # Kwoty mają dwa miejsca po przecinku, więc suma w REAL zapisana z dwoma miejscami jest dokładna.
        "SELECT n.id, n.okres, n.dowod, printf('%.2f', SUM(CAST(k.netto_pln AS REAL))) AS netto_pln, "
        "printf('%.2f', SUM(CAST(k.podatek_pln AS REAL))) AS podatek_pln, n.prawo_do_odliczenia, n.proporcja_odliczenia, "
        "n.srodek_trwaly, n.udzial_pojazdu, n.wycofane_dnia, n.koryguje_id "
        "FROM rejestr_vat_nabycie_towarow n JOIN rejestr_vat_nabycie_towarow k "
        "ON k.id = n.id OR (k.koryguje_id = n.id AND k.wycofane_dnia IS NULL AND (? IS NULL OR k.okres <= ?)) "
        "WHERE n.id = ? GROUP BY n.id",
        (do_okresu, do_okresu, nabycie_id),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Nabycia #{nabycie_id} nie ma w rejestrze VAT.", kod="korekty.nabycie_brak"
        )
    if wiersz["wycofane_dnia"] is not None:
        raise NieprawidloweDaneError(
            f"Nabycie #{nabycie_id} jest wycofane, więc nie ma dla niego danych środka.", kod="korekty.nabycie_wycofane"
        )
    if wiersz["koryguje_id"] is not None:
        raise NieprawidloweDaneError(
            f"Nabycie #{nabycie_id} jest korektą. Dane środka wpisuje się przy nabyciu pierwotnym "
            f"#{wiersz['koryguje_id']}, a korekta zmienia jego kwoty.",
            kod="korekty.nabycie_korekta",
        )
    if not wiersz["srodek_trwaly"]:
        raise NieprawidloweDaneError(
            "Dane środka wpisuje się dla nabycia środka trwałego. To nabycie nie jest oznaczone jako środek trwały.",
            kod="korekty.nie_srodek_trwaly",
        )
    if wiersz["prawo_do_odliczenia"] != "czesciowe":
        raise NieprawidloweDaneError(
            "Dane środka do korekty z proporcji dotyczą tylko częściowego odliczenia. Przy pełnym albo braku prawa "
            "korekty z proporcji nie ma.",
            kod="korekty.nabycie_nie_czesciowe",
        )
    return wiersz


def zapisz_dane_srodka_nabycia(
    conn: sqlite3.Connection,
    *,
    nabycie_id: int,
    rok_oddania: int | None,
    miesiac_oddania: int | None,
    nieruchomosc: bool | None,
    kontekst: Kontekst,
) -> str:
    """Zapisuje rok oddania, miesiąc i rodzaj środka z WNT albo importu towarów (art. 91 ust. 1 i 3). Nabycie nie ma
    ewidencji, więc rok i miesiąc podaje człowiek. Ta sama reguła co dla zakupu: brak roku to odmowa, a rodzaj i
    miesiąc według progu 15 000 zł (art. 91 ust. 2 i 7c). Zmiana zapisanych danych to poprawka, z śladem w dzienniku."""
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = _nabycie_srodka(conn, nabycie_id, do_okresu=f"{rok_oddania}-12" if rok_oddania is not None else None)
        if rok_oddania is not None:
            _wymagaj_roku_oddania(rok_oddania)
        if miesiac_oddania is not None and not 1 <= miesiac_oddania <= 12:
            raise NieprawidloweDaneError(
                f"Miesiąc oddania musi być liczbą od 1 do 12, jest {miesiac_oddania}.",
                kod="korekty.miesiac_oddania_zly",
            )
        if rok_oddania is None:
            raise NieprawidloweDaneError(
                "Podaj rok oddania do użytkowania, od którego liczy się okres korekty (art. 91 ust. 2). Program nie "
                "zgaduje: nabycie nie ma ewidencji, z której rok by się wziął.",
                kod="korekty.brak_roku_oddania",
            )
        maly = _wartosc_poczatkowa_nabycia(wiersz) <= rejestr_regul.wartosc(
            rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, date.fromisoformat(wiersz["okres"] + "-01")
        )
        if maly and nieruchomosc is not None:
            raise NieprawidloweDaneError(
                "Rodzaj nieruchomości wpisuje się tylko przy wartości powyżej 15 000 zł. Korekta środka do "
                "15 000 zł nie zależy od okresu korekty (art. 91 ust. 7b i 7c).",
                kod="korekty.nieruchomosc_zbedna",
            )
        if not maly and nieruchomosc is None:
            raise NieprawidloweDaneError(
                "Podaj, czy środek jest nieruchomością albo prawem wieczystego użytkowania gruntu: od tego zależy "
                "okres korekty (5 albo 10 lat, art. 91 ust. 2).",
                kod="korekty.brak_nieruchomosci",
            )
        if not maly and miesiac_oddania is not None:
            raise NieprawidloweDaneError(
                "Miesiąc oddania wpisuje się tylko przy wartości do 15 000 zł (art. 91 ust. 7c). Przy wyższej "
                "wartości okres korekty liczy się od roku oddania.",
                kod="korekty.miesiac_zbedny",
            )
        nieruchomosc_zapis = None if nieruchomosc is None else int(nieruchomosc)
        zapisane = conn.execute(
            "SELECT rok_oddania, miesiac_oddania, nieruchomosc FROM rejestr_vat_srodek_nabycia WHERE nabycie_id = ?",
            (nabycie_id,),
        ).fetchone()
        po = {"nabycie_id": nabycie_id, "rok_oddania": rok_oddania, "miesiac_oddania": miesiac_oddania,
              "nieruchomosc": nieruchomosc}
        if zapisane is None:
            conn.execute(
                "INSERT INTO rejestr_vat_srodek_nabycia (nabycie_id, rok_oddania, miesiac_oddania, nieruchomosc) "
                "VALUES (?, ?, ?, ?)",
                (nabycie_id, rok_oddania, miesiac_oddania, nieruchomosc_zapis),
            )
            dziennik.zapisz(
                conn,
                operacja="rejestr_vat_srodek_nabycia_zapisany",
                encja="rejestr_vat_srodek_nabycia",
                encja_id=nabycie_id,
                dane_po=po,
            )
            return _zdanie_o_srodku(conn, rok_oddania)
        if (zapisane["rok_oddania"], zapisane["miesiac_oddania"], zapisane["nieruchomosc"]) == (
            rok_oddania,
            miesiac_oddania,
            nieruchomosc_zapis,
        ):
            return _zdanie_o_srodku(conn, rok_oddania)
        przed = {
            "nabycie_id": nabycie_id,
            "rok_oddania": zapisane["rok_oddania"],
            "miesiac_oddania": zapisane["miesiac_oddania"],
            "nieruchomosc": None if zapisane["nieruchomosc"] is None else bool(zapisane["nieruchomosc"]),
        }
        _odmow_poprawki_srodka_nabycia(conn, [rok_oddania, zapisane["rok_oddania"]])
        conn.execute(
            "UPDATE rejestr_vat_srodek_nabycia SET rok_oddania = ?, miesiac_oddania = ?, nieruchomosc = ? "
            "WHERE nabycie_id = ?",
            (rok_oddania, miesiac_oddania, nieruchomosc_zapis, nabycie_id),
        )
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_srodek_nabycia_poprawiony",
            encja="rejestr_vat_srodek_nabycia",
            encja_id=nabycie_id,
            dane_przed=przed,
            dane_po=po,
        )
    return _zdanie_o_srodku(conn, rok_oddania)


def zapisz_dane_srodka(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    rok_oddania: int | None,
    miesiac_oddania: int | None,
    nieruchomosc: bool | None,
    kontekst: Kontekst,
) -> str:
    """Zapisuje rok oddania, miesiąc i rodzaj środka tej faktury: to, czego ewidencja nie niesie. Korekta z proporcji
    (K_44, art. 91 ust. 1 i 3) i zmiana przeznaczenia czytają te dane stąd. Rok i miesiąc z ewidencji nie są
    przepisywane do wiersza, bo bierze je ewidencja. Zmiana zapisanych danych to poprawka: przechodzi tylko przed
    złożeniem JPK za okres korekty i bez zmiany przeznaczenia, zostawia ślad w dzienniku z danymi przed i po."""
    with operacja(conn, kontekst), transakcja(conn):
        zakup = _zakup_z_rejestru(conn, faktura_zakupu_id)
        if not zakup["srodek_trwaly"]:
            raise NieprawidloweDaneError(
                "Dane środka wpisuje się dla zakupu środka trwałego. Ta faktura nie jest oznaczona jako środek trwały.",
                kod="korekty.nie_srodek_trwaly",
            )
        if _jest_pojazdem(conn, faktura_zakupu_id):
            raise NieprawidloweDaneError(
                "Pojazd nie ma danych środka: jego korektę liczy się z udziału (art. 90b), a nie z roku oddania.",
                kod="korekty.dane_srodka_pojazd",
            )
        if rok_oddania is not None:
            _wymagaj_roku_oddania(rok_oddania)
        if miesiac_oddania is not None and not 1 <= miesiac_oddania <= 12:
            raise NieprawidloweDaneError(
                f"Miesiąc oddania musi być liczbą od 1 do 12, jest {miesiac_oddania}.",
                kod="korekty.miesiac_oddania_zly",
            )
        data_ewidencji = _data_przyjecia_z_ewidencji(conn, faktura_zakupu_id)
        if data_ewidencji is not None:
            if rok_oddania is not None and rok_oddania != data_ewidencji.year:
                raise NieprawidloweDaneError(
                    f"Podany rok oddania {rok_oddania} różni się od roku z ewidencji ({data_ewidencji.year}).",
                    kod="korekty.rok_rozni_sie_od_ewidencji",
                )
            if miesiac_oddania is not None and miesiac_oddania != data_ewidencji.month:
                raise NieprawidloweDaneError(
                    f"Podany miesiąc oddania {miesiac_oddania} różni się od miesiąca z ewidencji "
                    f"({data_ewidencji.month}).",
                    kod="korekty.miesiac_rozni_sie_od_ewidencji",
                )
            rok_zapis, miesiac_zapis = None, None
        else:
            if rok_oddania is None:
                raise NieprawidloweDaneError(
                    "Środka nie ma w ewidencji, więc podaj rok oddania do użytkowania, od którego liczy się okres "
                    "korekty (art. 91 ust. 2). Program nie zgaduje.",
                    kod="korekty.brak_roku_oddania",
                )
            rok_zapis, miesiac_zapis = rok_oddania, miesiac_oddania
        rok_progu = data_ewidencji.year if data_ewidencji is not None else rok_oddania
        maly = rok_progu is not None and _czy_maly_do_roku(conn, zakup, rok_progu)
        if maly and nieruchomosc is not None:
            raise NieprawidloweDaneError(
                "Rodzaj nieruchomości wpisuje się tylko przy wartości powyżej 15 000 zł. Korekta środka do "
                "15 000 zł nie zależy od okresu korekty (art. 91 ust. 7b i 7c).",
                kod="korekty.nieruchomosc_zbedna",
            )
        if not maly and nieruchomosc is None:
            raise NieprawidloweDaneError(
                "Podaj, czy środek jest nieruchomością albo prawem wieczystego użytkowania gruntu: od tego zależy "
                "okres korekty (5 albo 10 lat, art. 91 ust. 2).",
                kod="korekty.brak_nieruchomosci",
            )
        if not maly and miesiac_oddania is not None:
            raise NieprawidloweDaneError(
                "Miesiąc oddania wpisuje się tylko przy wartości do 15 000 zł (art. 91 ust. 7c). Przy wyższej "
                "wartości okres korekty liczy się od roku oddania.",
                kod="korekty.miesiac_zbedny",
            )
        nieruchomosc_zapis = None if nieruchomosc is None else int(nieruchomosc)
        zapisane = conn.execute(
            "SELECT rok_oddania, miesiac_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty "
            "WHERE faktura_zakupu_id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        rok_skuteczny = data_ewidencji.year if data_ewidencji is not None else rok_zapis
        miesiac_skuteczny = data_ewidencji.month if data_ewidencji is not None else miesiac_zapis
        po = {
            "faktura_zakupu_id": faktura_zakupu_id,
            "rok_oddania": rok_skuteczny,
            "miesiac_oddania": miesiac_skuteczny,
            "nieruchomosc": nieruchomosc,
        }
        if zapisane is None:
            conn.execute(
                "INSERT INTO rejestr_vat_srodek_korekty (faktura_zakupu_id, rok_oddania, miesiac_oddania, nieruchomosc) "
                "VALUES (?, ?, ?, ?)",
                (faktura_zakupu_id, rok_zapis, miesiac_zapis, nieruchomosc_zapis),
            )
            dziennik.zapisz(
                conn,
                operacja="rejestr_vat_srodek_korekty_zapisany",
                encja="rejestr_vat_srodek_korekty",
                encja_id=faktura_zakupu_id,
                dane_po=po,
            )
            return _zdanie_o_srodku(conn, rok_skuteczny)
        if (zapisane["rok_oddania"], zapisane["miesiac_oddania"], zapisane["nieruchomosc"]) == (
            rok_zapis,
            miesiac_zapis,
            nieruchomosc_zapis,
        ):
            return _zdanie_o_srodku(conn, rok_skuteczny)
        przed = {
            "faktura_zakupu_id": faktura_zakupu_id,
            "rok_oddania": rok_skuteczny if data_ewidencji is not None else zapisane["rok_oddania"],
            "miesiac_oddania": miesiac_skuteczny if data_ewidencji is not None else zapisane["miesiac_oddania"],
            "nieruchomosc": None if zapisane["nieruchomosc"] is None else bool(zapisane["nieruchomosc"]),
        }
        roki = [rok_skuteczny] + ([przed["rok_oddania"]] if przed["rok_oddania"] is not None else [])
        _odmow_poprawki_srodka(conn, faktura_zakupu_id, roki)
        conn.execute(
            "UPDATE rejestr_vat_srodek_korekty SET rok_oddania = ?, miesiac_oddania = ?, nieruchomosc = ? "
            "WHERE faktura_zakupu_id = ?",
            (rok_zapis, miesiac_zapis, nieruchomosc_zapis, faktura_zakupu_id),
        )
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_srodek_korekty_poprawiony",
            encja="rejestr_vat_srodek_korekty",
            encja_id=faktura_zakupu_id,
            dane_przed=przed,
            dane_po=po,
        )
    return _zdanie_o_srodku(conn, rok_skuteczny)


def _lata_korekty(dane: DaneSrodkaKorekty) -> int:
    """Okres korekty z rejestru reguł (art. 91 ust. 2): 5 lat, a 10 dla nieruchomości. Reguła
    obowiązująca w roku oddania. Brak reguły to odmowa, nie wyjątek złego typu."""
    if dane.nieruchomosc is None:
        raise NieprawidloweDaneError(
            "Okres korekty zależy od rodzaju środka (5 albo 10 lat, art. 91 ust. 2), a tego nie podano.",
            kod="korekty.brak_nieruchomosci",
        )
    klucz = (
        rejestr_regul.VAT_LATA_KOREKTY_NIERUCHOMOSCI
        if dane.nieruchomosc
        else rejestr_regul.VAT_LATA_KOREKTY_SRODKA
    )
    try:
        return int(rejestr_regul.wartosc(klucz, date(dane.rok_oddania, 1, 1)))
    except PodatkiError as blad:
        raise NieprawidloweDaneError(
            f"Nie ma okresu korekty dla roku oddania {dane.rok_oddania}: {blad}",
            kod="korekty.brak_okresu",
        ) from blad


def _okres_do_pozycji(dane: DaneSrodkaKorekty) -> int:
    """Ile lat od roku oddania pozycja do wyjaśnień może wejść dla zmiany przeznaczenia albo braku danych. Z rodzajem
    środka to okres z `_lata_korekty`, a mały środek (ust. 7c) mieści się w pierwszym roku, ale tego nie wiadomo bez
    wartości, więc przy braku rodzaju przyjmuje się najdłuższy okres."""
    if dane.nieruchomosc is None:
        return _NAJDLUZSZY_OKRES_KOREKTY
    return _lata_korekty(dane)


def zmiana_przeznaczenia(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    data_zmiany: date,
    prawo_do_odliczenia: str,
    proporcja: Decimal | None,
    rok_oddania: int | None,
    miesiac_oddania: int | None = None,
    nieruchomosc: bool | None,
    podstawa_pelnego: str | None = None,
    data_zlozenia_vat26: date | None = None,
    kontekst: Kontekst,
) -> tuple[int, str]:
    """Zapisuje zmianę prawa do odliczenia środka trwałego. Wartość początkowa powyżej 15 000 zł
    to korekta wieloletnia (art. 91 ust. 7a): rok oddania i rodzaj środka są wymagane, a korekta idzie
    do K_44 w pierwszym okresie roku następnego, przez pozostałe lata okresu. Wartość do 15 000 zł
    to korekta jednorazowa (art. 91 ust. 7b i 7c): potrzebny jest miesiąc oddania, a zmiana musi być
    wyłączna (pełne albo brak). Rok i miesiąc biorą się z ewidencji, jeśli środek tam jest.
    Przy pojeździe na pełne z ewidencją przebiegu `data_zlozenia_vat26` to dzień złożenia aktualizacji VAT-26
    (art. 86a ust. 14); spóźnienie przesuwa skutek zmiany (ust. 13), patrz `_zapisz_zmiane_pojazdu`.
    Zwraca id wiersza zmiany i zdanie o korekcie JPK za okresy, które już poszły do urzędu (pusty napis, gdy nie)."""
    _waliduj_prawo(prawo_do_odliczenia, proporcja)
    with operacja(conn, kontekst), transakcja(conn):
        zakup = _zakup_z_rejestru(conn, faktura_zakupu_id)
        przed = _kwoty_zmian_przed_zapisem(conn, faktura_zakupu_id)
        if _jest_pojazdem(conn, faktura_zakupu_id):
            zmiana_id = _zapisz_zmiane_pojazdu(
                conn, zakup, data_zmiany, prawo_do_odliczenia, proporcja, podstawa_pelnego, data_zlozenia_vat26
            )
            return zmiana_id, _zdanie_o_zmianie(conn, faktura_zakupu_id, data_zmiany, przed)
        if podstawa_pelnego is not None:
            raise NieprawidloweDaneError(
                "Podstawa pełnego odliczenia dotyczy pojazdu. Środek trwały jej nie wymaga.",
                kod="korekty.podstawa_nie_pojazd",
            )
        if data_zlozenia_vat26 is not None:
            raise NieprawidloweDaneError(
                "Data złożenia VAT-26 dotyczy pojazdu na pełne z ewidencją przebiegu. Środek trwały jej nie wymaga.",
                kod="korekty.vat26_nie_pojazd",
            )
        if not zakup["srodek_trwaly"]:
            raise NieprawidloweDaneError(
                "Zmiana przeznaczenia z art. 91 ust. 7a dotyczy środków trwałych. Korekta "
                "pozostałych towarów (art. 91 ust. 7b do 7d) nie jest tu liczona.",
                kod="korekty.nie_srodek_trwaly",
            )
        # Próg z korektami do roku tej zmiany: korekta z późniejszego roku nie wybiera drogi (ta sama reguła co odczyt).
        maly = _czy_maly_do_roku(conn, zakup, data_zmiany.year)
        if data_zmiany < date.fromisoformat(zakup["data_zakupu"]):
            raise NieprawidloweDaneError(
                "Data zmiany nie może być wcześniejsza niż data zakupu.",
                kod="korekty.data_zmiany_przed_zakupem",
            )
        _odmowa_innej_wartosci_skladnika(conn, zakup)
        data_ewidencji = _data_przyjecia_z_ewidencji(conn, faktura_zakupu_id)
        if rok_oddania is not None:
            _wymagaj_roku_oddania(rok_oddania)
        if miesiac_oddania is not None and not 1 <= miesiac_oddania <= 12:
            raise NieprawidloweDaneError(
                f"Miesiąc oddania musi być liczbą od 1 do 12, jest {miesiac_oddania}.",
                kod="korekty.miesiac_oddania_zly",
            )
        if data_ewidencji is not None:
            if rok_oddania is not None and rok_oddania != data_ewidencji.year:
                raise NieprawidloweDaneError(
                    f"Podany rok oddania {rok_oddania} różni się od roku z ewidencji ({data_ewidencji.year}).",
                    kod="korekty.rok_rozni_sie_od_ewidencji",
                )
            if miesiac_oddania is not None and miesiac_oddania != data_ewidencji.month:
                raise NieprawidloweDaneError(
                    f"Podany miesiąc oddania {miesiac_oddania} różni się od miesiąca z ewidencji "
                    f"({data_ewidencji.month}).",
                    kod="korekty.miesiac_rozni_sie_od_ewidencji",
                )
        rok_efektywny = data_ewidencji.year if data_ewidencji is not None else rok_oddania
        miesiac_efektywny = data_ewidencji.month if data_ewidencji is not None else miesiac_oddania
        if not maly and nieruchomosc is None:
            raise NieprawidloweDaneError(
                "Podaj, czy środek jest nieruchomością albo prawem wieczystego użytkowania gruntu: "
                "od tego zależy okres korekty (5 albo 10 lat, art. 91 ust. 2).",
                kod="korekty.brak_nieruchomosci",
            )
        if maly and nieruchomosc is not None:
            raise NieprawidloweDaneError(
                "Rodzaj nieruchomości wpisuje się tylko przy wartości powyżej 15 000 zł. Korekta "
                "środka do 15 000 zł jest jednorazowa i nie zależy od okresu korekty (art. 91 ust. 7b i 7c).",
                kod="korekty.nieruchomosc_zbedna",
            )
        if not maly and miesiac_oddania is not None:
            raise NieprawidloweDaneError(
                "Miesiąc oddania wpisuje się tylko przy wartości do 15 000 zł (art. 91 ust. 7c). Przy "
                "wyższej wartości okres korekty liczy się od roku oddania.",
                kod="korekty.miesiac_zbedny",
            )
        if rok_efektywny is None:
            raise NieprawidloweDaneError(
                "Brak roku oddania do użytkowania: środka nie ma w ewidencji, więc podaj rok, "
                "od którego liczy się okres korekty (art. 91 ust. 2). Program nie zgaduje.",
                kod="korekty.brak_roku_oddania",
            )
        # Przed rokiem oddania nie ma okresu korekty z ust. 2. Przy wartości do 15 000 zł tę samą granicę pilnuje
        # miesiąc oddania niżej, z własnym komunikatem.
        if not maly and data_zmiany.year < rok_efektywny:
            raise NieprawidloweDaneError(
                f"Zmiana z {data_zmiany.year} jest przed oddaniem środka do użytkowania "
                f"({rok_efektywny}). Okres korekty z art. 91 ust. 2 liczy się od roku oddania, "
                "a korekta przed nim nie jest liczona przez program: rozlicz ją ręcznie w okresie zmiany.",
                kod="korekty.zmiana_przed_oddaniem",
            )
        zapisane = conn.execute(
            "SELECT rok_oddania, miesiac_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty "
            "WHERE faktura_zakupu_id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        nieruchomosc_zapis = None if nieruchomosc is None else int(nieruchomosc)
        if zapisane is None:
            conn.execute(
                "INSERT INTO rejestr_vat_srodek_korekty "
                "(faktura_zakupu_id, rok_oddania, miesiac_oddania, nieruchomosc) VALUES (?, ?, ?, ?)",
                (
                    faktura_zakupu_id,
                    rok_oddania if data_ewidencji is None else None,
                    miesiac_oddania if data_ewidencji is None else None,
                    nieruchomosc_zapis,
                ),
            )
        elif zapisane["nieruchomosc"] != nieruchomosc_zapis or (
            data_ewidencji is None
            and (
                zapisane["rok_oddania"] != rok_oddania
                or zapisane["miesiac_oddania"] != miesiac_oddania
            )
        ):
            raise NieprawidloweDaneError(
                "Rok oddania, miesiąc albo rodzaj środka różnią się od danych podanych przy poprzedniej "
                "zmianie tej faktury. Korekty każdej zmiany liczą się z jednych danych.",
                kod="korekty.dane_srodka_inne",
            )
        ostatni = conn.execute(
            "SELECT data_zmiany, prawo_do_odliczenia, proporcja_odliczenia "
            "FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ? "
            "ORDER BY data_zmiany DESC, id DESC LIMIT 1",
            (faktura_zakupu_id,),
        ).fetchone()
        if ostatni is not None and data_zmiany < date.fromisoformat(ostatni["data_zmiany"]):
            raise NieprawidloweDaneError(
                f"Poprzednia zmiana przeznaczenia jest z {ostatni['data_zmiany']}. Zmiany "
                "wpisuje się w kolejności dat.",
                kod="korekty.zmiana_nie_po_kolei",
            )
        obecny = (
            (ostatni["prawo_do_odliczenia"], ostatni["proporcja_odliczenia"])
            if ostatni is not None
            else (zakup["prawo_do_odliczenia"], zakup["proporcja_odliczenia"])
        )
        if _udzial_prawa(*obecny) == _udzial_prawa(prawo_do_odliczenia, proporcja):
            raise NieprawidloweDaneError(
                "Prawo do odliczenia po zmianie jest takie samo jak przed nią: nie ma czego "
                "korygować.",
                kod="korekty.zmiana_bez_zmiany",
            )
        if maly:
            if miesiac_efektywny is None:
                raise NieprawidloweDaneError(
                    "Brak miesiąca oddania do użytkowania: środka nie ma w ewidencji, więc podaj "
                    "miesiąc, od którego liczy się 12 miesięcy z art. 91 ust. 7c. Program nie zgaduje.",
                    kod="korekty.brak_miesiaca_oddania",
                )
            if "czesciowe" in (obecny[0], prawo_do_odliczenia):
                raise NieprawidloweDaneError(
                    "Przy wartości do 15 000 zł korekta jednorazowa dotyczy zmiany wyłącznie na czynności "
                    "opodatkowane albo wyłącznie na czynności zwolnione lub niepodlegające (art. 91 ust. 7c). "
                    "Częściowe odliczenie środka liczy się rocznie z ust. 2 zdanie trzecie, a program tej "
                    "korekty nie liczy.",
                    kod="korekty.maly_czesciowe",
                )
            if data_zmiany < date(rok_efektywny, miesiac_efektywny, 1):
                raise NieprawidloweDaneError(
                    "Zmiana przed miesiącem oddania do użytkowania nie ma podstawy w art. 91 ust. 7c, "
                    "który liczy 12 miesięcy od końca okresu oddania, a program tej korekty nie liczy.",
                    kod="korekty.zmiana_przed_oddaniem",
                )
            # Odmowa bez profilu metody JPK, zanim zmiana trafi do rejestru: koniec okresu
            # z ust. 7c zależy od tego, czy podatnik jest kwartalny.
            _ostatni_okres_7c(conn, rok_efektywny, miesiac_efektywny)
        cur = conn.execute(
            "INSERT INTO rejestr_vat_zmiana_przeznaczenia (faktura_zakupu_id, data_zmiany, "
            "prawo_do_odliczenia, proporcja_odliczenia) VALUES (?, ?, ?, ?)",
            (
                faktura_zakupu_id,
                data_zmiany.isoformat(),
                prawo_do_odliczenia,
                str(proporcja) if proporcja is not None else None,
            ),
        )
        zmiana_id = int(cur.lastrowid or 0)
        return zmiana_id, _zdanie_o_zmianie(conn, faktura_zakupu_id, data_zmiany, przed)


def _wymagaj_roku_oddania(rok_oddania: int) -> None:
    """Rok oddania leży w zakresie ustawy o VAT z 2004 r. Ta sama odmowa przy danych środka, zmianie przeznaczenia i
    poprawie oddania, bo wszystkie zapisują rok, od którego liczy się okres korekty."""
    if not 2004 <= rok_oddania <= 2100:
        raise NieprawidloweDaneError(
            f"Rok oddania {rok_oddania} jest poza zakresem 2004-2100 (ustawa o VAT z 2004 r.).",
            kod="korekty.rok_oddania_zly",
        )


def _odmowa_zmiany_przed_oddaniem(
    conn: sqlite3.Connection, faktura_zakupu_id: int, rok: int, miesiac: int | None, *, z_ewidencja: bool
) -> None:
    """Oddanie, przed którym leży zmiana przeznaczenia, nie zostaje zapisane. Dla dużego środka okres liczy się
    od roku oddania, dla małego od miesiąca (art. 91 ust. 2 i 7c), więc zmiana w tym roku (albo w tym miesiącu
    małego) jest w okresie korekty, a wcześniejsza nie.

    Przykład: zakup 05.03.2025, wartość 20 000 zł, zmiana 10.06.2025, oddanie wpisane jako 2026. Najwcześniejsza
    zmiana jest przed 1.01.2026, więc program odmawia: ust. 2 nie obejmuje zmiany z 2025, a taka korekta jest do ręcznego rozliczenia.
    Bez tej odmowy zapisane oddanie wywala `korekty_art91_ust7a` i blokuje JPK każdego okresu."""
    wczesniejsza = conn.execute(
        "SELECT MIN(data_zmiany) FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()[0]
    if wczesniejsza is None:
        return
    poczatek = date(rok, 1, 1) if miesiac is None else date(rok, miesiac, 1)
    if date.fromisoformat(wczesniejsza) >= poczatek:
        return
    oddanie = f"{rok}" if miesiac is None else f"{rok}-{miesiac:02d}"
    if z_ewidencja:
        # Przyjęcie z ewidencji wyznacza oddanie, więc `oddanie-popraw` tu nie pomaga. Program tej zmiany nie liczy,
        # więc odmowa mówi wprost, że rozlicza się ją ręcznie.
        raise NieprawidloweDaneError(
            f"Zmiana z {wczesniejsza} jest przed przyjęciem środka do użytkowania ({oddanie}). Program tej korekty "
            "nie liczy: rozlicz ją ręcznie w okresie zmiany. Nic nie zapisano.",
            kod="korekty.zmiana_przed_oddaniem",
        )
    raise NieprawidloweDaneError(
        f"Zmiana z {wczesniejsza} jest przed oddaniem środka do użytkowania ({oddanie}). Okres korekty liczy się "
        "od oddania, a korekty przed nim program nie liczy. Nic nie zapisano. Podaj oddanie nie późniejsze niż "
        "zmiana: `korekty-vat oddanie-popraw` z `--rok-oddania` (dla wartości do 15 000 zł także "
        "`--miesiac-oddania`). Gdy oddanie jest prawidłowe, zmiana przed nim jest do ręcznego rozliczenia w okresie zmiany.",
        kod="korekty.zmiana_przed_oddaniem",
    )


def popraw_oddanie_korekty(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    rok_oddania: int,
    miesiac_oddania: int | None,
    kontekst: Kontekst,
) -> None:
    """Poprawia oddanie zapisane przy zmianie przeznaczenia (`rejestr_vat_srodek_korekty`), gdy kłóci się z ewidencją
    albo ma być wyrównane przed przyjęciem środka. Ślad idzie do dziennika (`operacja`). Bez zmiany przeznaczenia
    odmawia: takie dane poprawia `zapisz_dane_srodka`, które pilnuje złożonych JPK.

    Gdy środek jest w ewidencji, jego data przyjęcia jest źródłem prawdy: podane oddanie musi jej odpowiadać, a zapisane
    wartości zeruje się, bo `_dane_srodka` i tak czyta ewidencję. Bez ewidencji program zapisuje podane rok i miesiąc,
    ale tylko gdy żadna zmiana przeznaczenia nie wypada przed tym oddaniem (`_odmowa_zmiany_przed_oddaniem`). Miesiąc
    jest wymagany przy wartości do 15 000 zł i zostaje zerowany przy wyższej."""
    if miesiac_oddania is not None and not 1 <= miesiac_oddania <= 12:
        raise NieprawidloweDaneError(
            f"Miesiąc oddania musi być liczbą od 1 do 12, jest {miesiac_oddania}.",
            kod="korekty.miesiac_oddania_zly",
        )
    _wymagaj_roku_oddania(rok_oddania)
    with operacja(conn, kontekst), transakcja(conn):
        zakup = _zakup_z_rejestru(conn, faktura_zakupu_id)
        if not zakup["srodek_trwaly"]:
            raise NieprawidloweDaneError(
                "Oddanie korekty dotyczy środka trwałego. Ta faktura nie ma środka.",
                kod="korekty.nie_srodek_trwaly",
            )
        zapisane = conn.execute(
            "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        if zapisane is None:
            raise NieprawidloweDaneError(
                f"Faktura zakupu #{faktura_zakupu_id} nie ma zapisanego oddania przy zmianie przeznaczenia, "
                "więc nie ma czego poprawiać.",
                kod="korekty.brak_oddania_do_poprawy",
            )
        if conn.execute(
            "SELECT 1 FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ? LIMIT 1",
            (faktura_zakupu_id,),
        ).fetchone() is None:
            raise NieprawidloweDaneError(
                f"Faktura zakupu #{faktura_zakupu_id} nie ma zmiany przeznaczenia. Dane środka bez zmiany poprawia "
                "`korekty-vat dane-srodka`, które pilnuje złożonych JPK.",
                kod="korekty.brak_oddania_do_poprawy",
            )
        data_ewidencji = _data_przyjecia_z_ewidencji(conn, faktura_zakupu_id)
        # Próg z korektami do roku oddania: z ewidencji, a bez niej z podanego roku. Stary rok zapisany przed poprawką
        # nie rozstrzyga progu.
        rok_progu = data_ewidencji.year if data_ewidencji is not None else rok_oddania
        if rok_progu is None:
            raise NieprawidloweDaneError(
                "Podaj rok oddania do użytkowania, od którego liczy się próg 15 000 zł (art. 91 ust. 2).",
                kod="korekty.brak_roku_oddania",
            )
        maly = _czy_maly_do_roku(conn, zakup, rok_progu)
        if not maly:
            # Przy wartości powyżej 15 000 zł okres korekty liczy się od roku oddania (art. 91 ust. 2), więc miesiąc
            # nie jest daną korekty i nie zostaje zapisany.
            miesiac_oddania = None
        if data_ewidencji is not None:
            if rok_oddania != data_ewidencji.year or (
                miesiac_oddania is not None and miesiac_oddania != data_ewidencji.month
            ):
                raise NieprawidloweDaneError(
                    f"Środek jest w ewidencji z przyjęciem {data_ewidencji.isoformat()}, a podano oddanie "
                    f"{rok_oddania}-{miesiac_oddania or '??'}. Korekty liczy się z ewidencji: podaj jej datę.",
                    kod="korekty.oddanie_inne_niz_ewidencja",
                )
            _odmowa_zmiany_przed_oddaniem(
                conn, faktura_zakupu_id, data_ewidencji.year, data_ewidencji.month if maly else None, z_ewidencja=True
            )
            rok_zapis, miesiac_zapis = None, None
        else:
            if maly and miesiac_oddania is None:
                raise NieprawidloweDaneError(
                    "Środek do 15 000 zł ma korektę jednorazową z miesiącem oddania (art. 91 ust. 7c), a podano "
                    "tylko rok. Podaj też miesiąc, od którego liczy się 12 miesięcy. Program nie zgaduje.",
                    kod="korekty.brak_miesiaca_oddania",
                )
            _odmowa_zmiany_przed_oddaniem(
                conn, faktura_zakupu_id, rok_oddania, miesiac_oddania if maly else None, z_ewidencja=False
            )
            rok_zapis, miesiac_zapis = rok_oddania, miesiac_oddania
        if (zapisane[0], zapisane[1]) == (rok_zapis, miesiac_zapis):
            return
        # Oddanie skuteczne to z ewidencji, gdy środek tam jest, inaczej zapisane. Korekta K_44 idzie od roku po oddaniu,
        # więc kontrola JPK patrzy na oba lata: przed zmianą i po niej. Zmiana samych zapisanych pól bez zmiany oddania
        # skutecznego (zgodna ewidencja) nie zmienia K_44, więc nie blokuje JPK.
        przed_rok = data_ewidencji.year if data_ewidencji is not None else zapisane[0]
        przed_miesiac = data_ewidencji.month if data_ewidencji is not None else zapisane[1]
        po_rok = data_ewidencji.year if data_ewidencji is not None else rok_oddania
        po_miesiac = data_ewidencji.month if data_ewidencji is not None else miesiac_zapis
        if (przed_rok, przed_miesiac) != (po_rok, po_miesiac):
            _odmow_po_zlozeniu_jpk(conn, [rok for rok in (przed_rok, po_rok) if rok is not None])
        conn.execute(
            "UPDATE rejestr_vat_srodek_korekty SET rok_oddania = ?, miesiac_oddania = ? WHERE faktura_zakupu_id = ?",
            (rok_zapis, miesiac_zapis, faktura_zakupu_id),
        )
        dziennik.zapisz(
            conn,
            operacja="rejestr_vat_srodek_korekty_poprawiony",
            encja="rejestr_vat_srodek_korekty",
            encja_id=faktura_zakupu_id,
            dane_przed={
                "faktura_zakupu_id": faktura_zakupu_id,
                "rok_oddania": przed_rok,
                "miesiac_oddania": przed_miesiac,
            },
            dane_po={
                "faktura_zakupu_id": faktura_zakupu_id,
                "rok_oddania": po_rok,
                "miesiac_oddania": po_miesiac,
            },
        )


def _jest_pojazdem(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    """Czy faktura zakupu ma wpis pojazdu (`rejestr_vat_pojazd`): wtedy korekta idzie z art. 90b."""
    return (
        conn.execute(
            "SELECT 1 FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
        ).fetchone()
        is not None
    )


def _zapisz_zmiane_pojazdu(
    conn: sqlite3.Connection,
    zakup: sqlite3.Row,
    data_zmiany: date,
    prawo_do_odliczenia: str,
    proporcja: Decimal | None,
    podstawa_pelnego: str | None,
    data_zlozenia_vat26: date | None,
) -> int:
    """Zapisuje zmianę wykorzystania pojazdu (art. 90b ust. 1 pkt 1). Zmiana na pełne wymaga podstawy
    z `PODSTAWY_POJAZDU_PELNE` i zapisuje ją razem ze zmianą: bez podstawy program nie wie, czy pojazd jest
    wyłącznie firmowy, więc odmawia (art. 86a ust. 4 pkt 1 i art. 86a ust. 13 ustawy o VAT). Z pełnego odliczenia na 50 %
    (użytek mieszany, art. 86a ust. 1) zmiana jest korektą w dół, którą liczy `_korekty_pojazdu`.
    Udział po zmianie mnoży się przez proporcję art. 90 z chwili nabycia (art. 90b ust. 5), więc zapis niesie
    odliczenie efektywne: 1 to pełne, a inna wartość to częściowe z tą proporcją. Częściowe odliczenie inne niż
    50 % odmawia (udział z rejestru stawek). Zmiana dotyczy tylko nabycia pojazdu: wydatek (np. paliwo) nie ma korekty z art. 90b.
    Zwraca id wiersza zmiany."""
    rodzaj = conn.execute(
        "SELECT rodzaj_wiersza FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (zakup["faktura_zakupu_id"],)
    ).fetchone()[0]
    if rodzaj != "nabycie":
        raise NieprawidloweDaneError(
            "Zmiana wykorzystania dotyczy nabycia pojazdu (art. 90b ust. 1 ustawy o VAT). Ten wiersz to wydatek "
            "na pojazd, np. paliwo: jego odliczenie idzie z wejścia i nie ma korekty z art. 90b.",
            kod="korekty.zmiana_wydatku",
        )
    if data_zmiany < date.fromisoformat(zakup["data_zakupu"]):
        raise NieprawidloweDaneError(
            "Data zmiany nie może być wcześniejsza niż data zakupu.",
            kod="korekty.data_zmiany_przed_zakupem",
        )
    ostatni = conn.execute(
        "SELECT data_zmiany, prawo_do_odliczenia, proporcja_odliczenia "
        "FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ? "
        "ORDER BY data_zmiany DESC, id DESC LIMIT 1",
        (zakup["faktura_zakupu_id"],),
    ).fetchone()
    if ostatni is not None and data_zmiany < date.fromisoformat(ostatni["data_zmiany"]):
        raise NieprawidloweDaneError(
            f"Poprzednia zmiana przeznaczenia jest z {ostatni['data_zmiany']}. Zmiany "
            "wpisuje się w kolejności dat.",
            kod="korekty.zmiana_nie_po_kolei",
        )
    obecny = (
        (ostatni["prawo_do_odliczenia"], ostatni["proporcja_odliczenia"])
        if ostatni is not None
        else (zakup["prawo_do_odliczenia"], zakup["proporcja_odliczenia"])
    )
    # Odliczenie nabycia to udział razy proporcja art. 90 z chwili odliczenia. Art. 90b ust. 5 każe liczyć korektę z tej
    # samej proporcji, więc zapis niesie odliczenie po zmianie już pomnożone przez nią (efektywny udział).
    udzial_bazowy = Decimal(
        conn.execute(
            "SELECT udzial FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (zakup["faktura_zakupu_id"],)
        ).fetchone()[0]
    )
    proporcja_nabycia = _udzial_prawa(zakup["prawo_do_odliczenia"], zakup["proporcja_odliczenia"]) / udzial_bazowy
    efektywny = _udzial_prawa(prawo_do_odliczenia, proporcja) * proporcja_nabycia
    if _udzial_prawa(*obecny) == efektywny:
        raise NieprawidloweDaneError(
            "Prawo do odliczenia po zmianie jest takie samo jak przed nią: nie ma czego "
            "korygować.",
            kod="korekty.zmiana_bez_zmiany",
        )
    # Zmiana na brak odliczenia idzie torem art. 91 ust. 7 i 7a–7c, a nie art. 90b: ten obejmuje tylko zmianę między
    # pełnym a 50 % (ust. 1 pkt 1–2). Program dla pojazdu liczy wyłącznie art. 90b, więc art. 91 ust. 7 nie jest tu
    # podpięty. Odmowa zamiast kwoty z innego przepisu.
    if prawo_do_odliczenia == "brak":
        raise NieprawidloweDaneError(
            "Zmiana pojazdu na brak odliczenia idzie torem art. 91 ust. 7 i 7a–7c ustawy o VAT, nie art. 90b (ten "
            "obejmuje zmianę między pełnym a 50 %). Program dla pojazdu tej korekty jeszcze nie liczy, więc nie zapisuje "
            "kwoty w zastępstwie.",
            kod="korekty.pojazd_na_brak",
        )
    if prawo_do_odliczenia == "pelne":
        if podstawa_pelnego is None:
            raise NieprawidloweDaneError(
                "Zmiana pojazdu na pełne odliczenie wymaga podstawy: ewidencja przebiegu (art. 86a ust. 4 pkt 1), "
                "konstrukcja wykluczająca użytek prywatny (art. 86a ust. 4 pkt 2 i ust. 9), przewóz co najmniej 10 osób "
                "(art. 86a ust. 3 pkt 1 lit. b) albo przeznaczenie wyłącznie do odprzedaży lub najmu bez ewidencji "
                "(art. 86a ust. 5 pkt 1). Bez niej program nie zmienia odliczenia, bo nie wie, czy pojazd jest wyłącznie firmowy.",
                kod="korekty.pojazd_pelne_bez_podstawy",
            )
        if podstawa_pelnego not in PODSTAWY_POJAZDU_PELNE:
            raise NieprawidloweDaneError(
                f"Podstawa {podstawa_pelnego!r} nie jest znana. Wybierz jedną z: "
                f"{', '.join(PODSTAWY_POJAZDU_PELNE)}.",
                kod="korekty.podstawa_zla",
            )
    elif podstawa_pelnego is not None:
        raise NieprawidloweDaneError(
            "Podstawa dotyczy tylko zmiany na pełne odliczenie. Przy innym prawie nie ma czego uzasadniać.",
            kod="korekty.podstawa_zbedna",
        )
    # Zmiana na pełne z ewidencją jest w informacji VAT-26 (art. 86a ust. 12 i 14 ustawy o VAT). Data złożenia
    # tej aktualizacji decyduje o skutku zmiany: spóźniona informacja odsuwa pojazd wyłącznie firmowy do
    # pierwszego dnia miesiąca złożenia (ust. 13). Program tej daty nie zgaduje, więc odmawia bez niej.
    if prawo_do_odliczenia == "pelne" and podstawa_pelnego == "ewidencja":
        if data_zlozenia_vat26 is None:
            raise NieprawidloweDaneError(
                "Zmiana pojazdu na pełne z ewidencją przebiegu wymaga daty złożenia aktualizacji VAT-26 "
                "(art. 86a ust. 14 ustawy o VAT). Bez niej program nie wie, od którego miesiąca pojazd jest wyłącznie "
                "firmowy (art. 86a ust. 13).",
                kod="korekty.vat26_brak_daty",
            )
        if data_zlozenia_vat26 < data_zmiany:
            raise NieprawidloweDaneError(
                "Data złożenia VAT-26 nie może być wcześniejsza niż data zmiany.",
                kod="korekty.vat26_przed_zmiana",
            )
    elif data_zlozenia_vat26 is not None:
        raise NieprawidloweDaneError(
            "Data złożenia VAT-26 dotyczy zmiany na pełne z ewidencją przebiegu. Przy innej zmianie nie ma czego podać.",
            kod="korekty.vat26_zbedna",
        )
    if prawo_do_odliczenia == "czesciowe":
        _wymagaj_zmiany_na_pol_na_pol(conn, zakup, proporcja)
    # Bez metody JPK program nie wie, w której deklaracji wejdzie korekta (art. 90b ust. 4): odmowa przed zapisem.
    _okres_rozliczeniowy(conn, data_zmiany)
    # Efektywny udział 1 to pełne odliczenie, a każdy inny (np. 50 % razy proporcja 80 %) to częściowe z tą proporcją.
    # Podstawa pełnego użycia zostaje zapisana także przy `czesciowe`: rozpoznaje ją VAT-26 i odczyt pojazdu.
    cur = conn.execute(
        "INSERT INTO rejestr_vat_zmiana_przeznaczenia (faktura_zakupu_id, data_zmiany, "
        "prawo_do_odliczenia, proporcja_odliczenia, podstawa_pelnego, data_zlozenia_vat26) VALUES (?, ?, ?, ?, ?, ?)",
        (
            zakup["faktura_zakupu_id"],
            data_zmiany.isoformat(),
            "pelne" if efektywny == _JEDEN else "czesciowe",
            None if efektywny == _JEDEN else str(efektywny),
            podstawa_pelnego,
            data_zlozenia_vat26.isoformat() if data_zlozenia_vat26 is not None else None,
        ),
    )
    return int(cur.lastrowid or 0)


def _wymagaj_zmiany_na_pol_na_pol(conn: sqlite3.Connection, zakup: sqlite3.Row, proporcja: Decimal | None) -> None:
    """Odmowa, gdy zmiana na 50 % nie jest korektą z art. 90b ust. 1 pkt 1 i 2 (udział 50 %, bez przewozu 10 osób).

    Korekta dotyczy zmiany między pełnym a 50 % (pkt 1 i 2). Pojazd przewożący co najmniej 10 osób (lit. b) nie ma
    tej korekty. Proporcja z art. 90 wchodzi w korektę tylko przez odliczenie z chwili nabycia (ust. 5), więc
    sprzedaże zwolnione w roku zmiany nie blokują zapisu."""
    wystawiona = conn.execute(
        "SELECT data_wystawienia FROM faktura_zakupu WHERE id = ?", (zakup["faktura_zakupu_id"],)
    ).fetchone()
    if proporcja != udzial_pojazdu_mieszanego(date.fromisoformat(wystawiona[0])):
        raise NieprawidloweDaneError(
            "Pojazd używany w połowie do firmy odlicza 50 % VAT (art. 86a ust. 1). Inna proporcja wymagałaby "
            "art. 90, a program jej dla pojazdu nie liczy.",
            kod="korekty.pojazd_proporcja",
        )
    przewoz = conn.execute(
        "SELECT przewoz_10_osob FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?",
        (zakup["faktura_zakupu_id"],),
    ).fetchone()
    if przewoz is not None and przewoz[0]:
        raise NieprawidloweDaneError(
            "Pojazd przewozi co najmniej 10 osób: odliczenie z niego nie zależy od użytku prywatnego "
            "(art. 86a ust. 3 pkt 1 lit. b), więc zmiana na 50 % nie daje korekty z art. 90b ust. 1 pkt 1.",
            kod="korekty.pojazd_10_osob",
        )


def _dzien_skutku_zmiany_pojazdu(dzien_zmiany: date, zlozenie_vat26: str | None) -> date:
    """Dzień, od którego zmiana na pełne z ewidencją działa. Informacja VAT-26 złożona po końcu miesiąca
    zmiany (art. 86a ust. 14) odsuwa skutek do pierwszego dnia miesiąca złożenia (art. 86a ust. 13). Dla zmian
    bez daty złożenia skutek jest w dniu zmiany. Termin to koniec miesiąca przesunięty na dzień roboczy (art. 12 § 5
    Ordynacji podatkowej), więc złożenie w pierwszym dniu roboczym po weekendzie czy święcie jest w terminie."""
    if zlozenie_vat26 is None:
        return dzien_zmiany
    zlozenie = date.fromisoformat(zlozenie_vat26)
    if zlozenie > terminarz_model.przesun_na_dzien_roboczy(_koniec_miesiaca(_okres_dnia(dzien_zmiany))):
        return date(zlozenie.year, zlozenie.month, 1)
    return dzien_zmiany


def _korekty_pojazdu(conn: sqlite3.Connection, zakup: sqlite3.Row) -> dict[str, Decimal]:
    """K_44 z art. 90b: zmiana wykorzystania pojazdu w ciągu 60 miesięcy od miesiąca nabycia.
    Korekta to różnica udziału VAT (np. 50 % na 100 %) razy VAT faktury, w kwocie proporcjonalnej
    do pozostałego okresu korekty (ust. 4): `pozostalo / okres`. Pojazd o wartości początkowej do 15 000 zł
    koryguje się tylko przy zmianie w ciągu 12 miesięcy od miesiąca nabycia (ust. 6), a jego okres korekty
    to te same 12 miesięcy. Klucz to miesiąc skutku `RRRR-MM` (przy spóźnionym VAT-26 miesiąc złożenia), bo korekta
    idzie w deklaracji za ten okres."""
    m0 = date.fromisoformat(zakup["data_zakupu"])
    okres_60 = rejestr_regul.wartosc(rejestr_regul.VAT_MIESIECY_KOREKTY_POJAZDU, m0)
    prog = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_POJAZDU_UST6, m0)
    okres_ust6 = rejestr_regul.wartosc(rejestr_regul.VAT_MIESIECY_POJAZDU_UST6, m0)
    udzial = _udzial_prawa(zakup["prawo_do_odliczenia"], zakup["proporcja_odliczenia"])
    zmiany = conn.execute(
        "SELECT data_zmiany, prawo_do_odliczenia, proporcja_odliczenia, data_zlozenia_vat26 "
        "FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ? ORDER BY data_zmiany, id",
        (zakup["faktura_zakupu_id"],),
    ).fetchall()
    kwoty: dict[str, Decimal] = {}
    for zmiana in zmiany:
        nowy = _udzial_prawa(zmiana["prawo_do_odliczenia"], zmiana["proporcja_odliczenia"])
        dzien = _dzien_skutku_zmiany_pojazdu(
            date.fromisoformat(zmiana["data_zmiany"]), zmiana["data_zlozenia_vat26"]
        )
        miesiace = (dzien.year - m0.year) * 12 + (dzien.month - m0.month)
        # Próg i okres liczą się z korektami do okresu tej zmiany: korekta zaksięgowana w tym samym roku, po zmianie,
        # nie przełącza drogi. VAT bierze korekty do tego samego okresu.
        klucz = _okres_rozliczeniowy(conn, dzien)
        maly = _wartosc_poczatkowa(conn, zakup, do_okresu=klucz) <= prog
        okres_korekty = okres_ust6 if maly else okres_60
        pozostalo = int(okres_korekty) - miesiace
        w_oknie = not maly or miesiace < int(okres_ust6)
        if pozostalo > 0 and w_oknie and nowy != udzial:
            klucz = _okres_rozliczeniowy(conn, dzien)
            vat = _zaokr(_vat_zakupu_pln(conn, zakup, do_okresu=klucz))
            kwota = _zaokr(vat * (nowy - udzial) * Decimal(pozostalo) / Decimal(int(okres_korekty)))
            if kwota != _ZERO:
                kwoty[klucz] = kwoty.get(klucz, _ZERO) + kwota
        udzial = nowy
    return kwoty


def _kwoty_dla_okresu(
    kwoty: dict[str, Decimal], odmowy: dict[str, NieprawidloweDaneError], okres_jpk: str | None
) -> dict[str, Decimal]:
    """Odmowa zmiany wypada tylko w jej okresie, a nie w każdym JPK. Bez okresu (widok harmonogramu) każda odmowa
    zatrzymuje odczyt, bo harmonogram bez niej byłby niepełny."""
    if okres_jpk is None and odmowy:
        raise next(iter(odmowy.values()))
    if okres_jpk is not None and okres_jpk in odmowy:
        raise odmowy[okres_jpk]
    return kwoty


def korekty_zmiany_przeznaczenia(
    conn: sqlite3.Connection, faktura_zakupu_id: int, okres_jpk: str | None = None
) -> dict[str, Decimal]:
    """Kwoty K_44 z zmian przeznaczenia tej faktury. Każda zmiana ma własną drogę, wybieraną według wartości początkowej
    z korektami do roku tej zmiany. Powyżej 15 000 zł klucz to `RRRR-01` (pierwszy okres roku następnego, art. 91
    ust. 3), a każda rata ma VAT z korektami do roku poprzedniego, nie wcześniej niż rok zmiany. Do 15 000 zł klucz to
    miesiąc zmiany `RRRR-MM`, bo korekta jest jednorazowa w deklaracji za ten okres (art. 91 ust. 7c), z VAT do tego okresu.
    Pojazd liczy się z art. 90b (`_korekty_pojazdu`). Brak danych środka to odmowa.

    Zmiana przed oddaniem (program jej nie liczy, do ręcznego rozliczenia) odmawia tylko okresu, w którym leży. Podany `okres_jpk`
    to okres budowanego JPK: jego odmowa przerywa, a pozostałe okresy liczą się z pozostałych zmian."""
    zakup = _zakup_z_rejestru(conn, faktura_zakupu_id) if _ma_wpis(conn, faktura_zakupu_id) else None
    if zakup is not None and _jest_pojazdem(conn, faktura_zakupu_id):
        return _korekty_pojazdu(conn, zakup)
    if zakup is None or not zakup["srodek_trwaly"]:
        return {}
    conn.row_factory = sqlite3.Row
    zmiany = conn.execute(
        "SELECT data_zmiany, prawo_do_odliczenia, proporcja_odliczenia "
        "FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ? "
        "ORDER BY data_zmiany, id",
        (faktura_zakupu_id,),
    ).fetchall()
    if not zmiany:
        return {}
    dane = _dane_srodka(conn, faktura_zakupu_id)
    # Każda zmiana liczy się od stanu udziału, który był przed nią (łańcuch zmian, nie jedna różnica do pierwszego stanu).
    pozycje: list[tuple[sqlite3.Row, Decimal, Decimal]] = []
    udzial = _udzial_prawa(zakup["prawo_do_odliczenia"], zakup["proporcja_odliczenia"])
    for zmiana in zmiany:
        nowy = _udzial_prawa(zmiana["prawo_do_odliczenia"], zmiana["proporcja_odliczenia"])
        pozycje.append((zmiana, udzial, nowy))
        udzial = nowy
    # Droga (mały albo duży) to decyzja zapisana przy zmianie: `zmiana_przeznaczenia` wymusza, żeby brak rodzaju
    # (`nieruchomosc is None`) oznaczał mały środek. Odczyt jej nie przelicza, więc korekta z roku zmiany, zaksięgowana
    # po zmianie, nie przełącza drogi. Próg 15 000 zł przy zapisie został w `zmiana_przeznaczenia`.
    male = [pozycja for pozycja in pozycje if dane.nieruchomosc is None]
    duze = [pozycja for pozycja in pozycje if not any(pozycja is m for m in male)]
    odmowy: dict[str, NieprawidloweDaneError] = {}
    wynik: dict[str, Decimal] = {}
    if male:
        if dane.miesiac_oddania is None:
            # Bez miesiąca oddania nie ma K_44 w żadnym okresie: każdy miesiąc zmiany to odmowa tego miesiąca.
            for zmiana, _, _ in male:
                odmowy.setdefault(
                    str(zmiana["data_zmiany"])[:7],
                    NieprawidloweDaneError(
                        f"Faktura zakupu #{faktura_zakupu_id} nie ma miesiąca oddania, a korekta do 15 000 zł od niego "
                        "zależy. Program nie zgaduje: podaj miesiąc przy kolejnej zmianie.",
                        kod="korekty.brak_danych_srodka",
                    ),
                )
        else:
            # Zmiana przed miesiącem oddania nie wchodzi w 12-miesięczne okno art. 91 ust. 7c, które liczy się od oddania.
            # Program jej nie liczy: jej okres dostaje odmowę do ręcznego rozliczenia, a kwota nie wchodzi do wyniku.
            oddanie = f"{dane.rok_oddania}-{dane.miesiac_oddania:02d}"
            for zmiana, _, _ in male:
                if str(zmiana["data_zmiany"])[:7] < oddanie:
                    odmowy.setdefault(
                        str(zmiana["data_zmiany"])[:7],
                        NieprawidloweDaneError(
                            f"Zmiana z {zmiana['data_zmiany']} jest przed oddaniem środka do użytkowania ({oddanie}). Korekta do "
                            "15 000 zł liczy się od miesiąca oddania (art. 91 ust. 7c), a program tej zmiany nie liczy: rozlicz ją "
                            "ręcznie w okresie zmiany. Okres tej zmiany nie wchodzi do JPK.",
                            kod="korekty.zmiana_przed_oddaniem",
                        ),
                    )
            for okres, kwota in _korekty_do_15000(conn, zakup, male, dane.rok_oddania, dane.miesiac_oddania).items():
                if okres not in odmowy:
                    wynik[okres] = wynik.get(okres, _ZERO) + kwota
    if duze:
        lata = _lata_korekty(dane)
        # Z ewidencji oddanie to przyjęcie, które `oddanie-popraw` odmawia tak samo, więc polecenia nie ma.
        wskazowka = (
            "" if _data_przyjecia_z_ewidencji(conn, faktura_zakupu_id) is not None
            else "Jeśli oddanie jest błędne, popraw je `korekty-vat oddanie-popraw` (oddanie nie późniejsze niż zmiana). "
        )
        for pozycja in duze:
            zmiana = pozycja[0]
            rok = int(zmiana["data_zmiany"][:4])
            if rok < dane.rok_oddania:
                odmowy.setdefault(
                    str(zmiana["data_zmiany"])[:7],
                    NieprawidloweDaneError(
                        f"Zmiana z {zmiana['data_zmiany']} jest przed oddaniem środka do użytkowania ({dane.rok_oddania}). "
                        "Okres korekty z art. 91 ust. 2 liczy się od roku oddania, a korekta przed nim nie jest "
                        f"liczona przez program: rozlicz ją ręcznie w okresie zmiany. {wskazowka}Okres tej zmiany nie wchodzi do JPK.",
                        kod="korekty.zmiana_przed_oddaniem",
                    ),
                )
                continue
            for okres, kwota in _raty_zmiany_powyzej_progu(conn, zakup, pozycja, dane.rok_oddania, lata).items():
                wynik[okres] = wynik.get(okres, _ZERO) + kwota
    return _kwoty_dla_okresu(
        {okres: kwota for okres, kwota in wynik.items() if kwota != _ZERO}, odmowy, okres_jpk
    )


def _raty_zmiany_powyzej_progu(
    conn: sqlite3.Connection,
    zakup: sqlite3.Row,
    pozycja: tuple[sqlite3.Row, Decimal, Decimal],
    rok_oddania: int,
    lata: int,
) -> dict[str, Decimal]:
    """Raty K_44 jednej zmiany dużego środka (art. 91 ust. 3 i 7a). Droga (duży środek) jest już rozstrzygnięta
    zapisaną decyzją zmiany, więc próg tu się nie liczy. Klucz `RRRR-01` dostaje ratę z VAT do roku poprzedniego,
    nie wcześniej niż rok zmiany. Przykład z testu: VAT 4 600 zł, zmiana w 2027 na pełne, korekta w 2029 zmniejsza VAT
    do 3 450 zł. Raty: 2028-01 = 2029-01 = 4 600 / 5 = 920,00 zł, 2030-01 = 2031-01 = 3 450 / 5 = 690,00 zł."""
    zmiana, udzial, nowy = pozycja
    rok_zmiany = int(zmiana["data_zmiany"][:4])
    wynik: dict[str, Decimal] = {}
    # Klucze `RRRR-01` z harmonogramu idą od roku zmiany + 1 do roku końca okresu.
    for rok_raty in range(rok_zmiany + 1, rok_oddania + lata + 1):
        klucz = f"{rok_raty:04d}-01"
        vat = _vat_zakupu_pln(conn, zakup, do_roku=max(rok_raty - 1, rok_zmiany))
        roznica = _zaokr(vat * (nowy - udzial))
        if roznica == _ZERO:
            continue
        kwota = rv_korekty.harmonogram_art91_ust7a(
            vat=abs(roznica),
            rok_oddania=rok_oddania,
            lata=lata,
            rok_zmiany=rok_zmiany,
        ).get(klucz)
        if kwota is None or kwota == _ZERO:
            continue
        # Korekta w dół (utrata prawa do odliczenia) to ta sama rata ze znakiem minus.
        znak = _JEDEN if roznica >= _ZERO else -_JEDEN
        wynik[klucz] = wynik.get(klucz, _ZERO) + znak * kwota
    return wynik


def _ostatni_okres_7c(conn: sqlite3.Connection, rok_oddania: int, miesiac_oddania: int) -> str:
    """Ostatni okres `RRRR-MM`, w którym zmiana środka do 15 000 zł mieści się w terminie z art. 91 ust. 7c.

    Koniec okresu oddania zależy od metody JPK z profilu (miesięczna albo kwartalna), a 12 miesięcy
    z rejestru reguł. Brak metody to odmowa: program nie zakłada metody miesięcznej."""
    okres = f"{rok_oddania:04d}-{miesiac_oddania:02d}"
    kwartalny = podatki_profil.jpk_kwartalny(conn, okres, date.min)
    if kwartalny is None:
        raise NieprawidloweDaneError(
            f"Za {okres} program nie ustala z profilu albo kartoteki statusu VAT spółki, czy podatnik składa JPK "
            "miesięcznie czy kwartalnie. Od tego zależy koniec okresu z art. 91 ust. 7c, "
            f"więc {_RADA_METODY_JPK}.",
            kod="korekty.brak_metody_jpk",
        )
    try:
        miesiecy = int(
            rejestr_regul.wartosc(rejestr_regul.VAT_MIESIECY_KOREKTY_7C, date(rok_oddania, 1, 1))
        )
    except PodatkiError as blad:
        raise NieprawidloweDaneError(
            f"Nie ma terminu korekty dla roku oddania {rok_oddania}: {blad}",
            kod="korekty.brak_okresu",
        ) from blad
    return rv_korekty.ostatni_okres_korekty_7c(okres, kwartalny=kwartalny, miesiecy=miesiecy)


def _korekty_do_15000(
    conn: sqlite3.Connection,
    zakup: sqlite3.Row,
    pozycje: list[tuple[sqlite3.Row, Decimal, Decimal]],
    rok_oddania: int,
    miesiac_oddania: int,
) -> dict[str, Decimal]:
    """Korekta jednorazowa środka do 15 000 zł (art. 91 ust. 7b i 7c). Każda zmiana na czynności
    wyłącznie opodatkowane albo wyłącznie zwolnione lub niepodlegające daje różnicę VAT w deklaracji za
    okres zmiany, jeśli zaszła w terminie 12 miesięcy od końca okresu oddania. Po terminie zmiana
    nie daje kwoty, ale zmienia stan, od którego liczy się następna. VAT bierze korekty z okresem rejestru do okresu
    zmiany: przykład z testu, VAT 2 300 zł, zmiana we wrześniu 2026, korekta -115 zł w listopadzie: 2 300,00 zł."""
    ostatni = _ostatni_okres_7c(conn, rok_oddania, miesiac_oddania)
    wynik: dict[str, Decimal] = {}
    for zmiana, udzial, nowy in pozycje:
        okres = _okres_rozliczeniowy(conn, date.fromisoformat(str(zmiana["data_zmiany"])[:10]))
        if okres <= ostatni:
            vat = _vat_zakupu_pln(conn, zakup, do_okresu=okres)
            wynik[okres] = wynik.get(okres, _ZERO) + _zaokr(vat * (nowy - udzial))
    return {okres: kwota for okres, kwota in wynik.items() if kwota != _ZERO}


def _ma_wpis(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
            (faktura_zakupu_id,),
        ).fetchone()
        is not None
    )


# --- Ulga na złe długi wierzyciela (art. 89a) ---


def _status_vat_nabywcy(weryfikacja: str | None) -> str | None:
    """Status VAT nabywcy z wykazu zapisany przy wystawieniu faktury (JSON), albo None."""
    if not weryfikacja:
        return None
    try:
        dane = json.loads(weryfikacja)
    except json.JSONDecodeError:
        return None
    status = dane.get("status_vat") if isinstance(dane, dict) else None
    return status if isinstance(status, str) else None


def zastosuj_ulge_zle_dlugi(
    conn: sqlite3.Connection,
    *,
    faktura_sprzedazy_id: int,
    dzisiaj: date,
    kontekst: Kontekst,
) -> tuple[str, str]:
    """Stosuje ulgę na złe długi do faktury sprzedaży i zwraca okres `RRRR-MM` JPK, w którym
    korekta podatku należnego wejdzie ze znakiem minus (art. 89a ust. 1 i 3), oraz zdanie o korekcie, gdy ten JPK
    jest już złożony (pusty napis, gdy nie).

    Odmowa, gdy: nie upłynęło 90 dni od terminu płatności (ust. 1a); faktura jest zapłacona w całości (zapłaty
    z wyciągu i ręczne sumują się do brutto do dnia ulgi); nie ma terminu w dokumencie (program nie zgaduje kredytu);
    minęły 3 lata od końca roku wystawienia (ust. 2 pkt 5); nabywca nie jest VAT czynny
    według wykazu (ust. 2a wymaga orzeczenia albo rejestru długów, których program nie zna);
    faktura na metodzie kasowej (podatek należny nie był wykazany); faktura, która ma korektę
    albo sama jest korektą (ulga liczy się od salda grupy, a program go nie liczy).
    Status nabywcy jest z chwili wystawienia faktury, nie z dnia złożenia deklaracji."""
    with operacja(conn, kontekst), transakcja(conn):
        conn.row_factory = sqlite3.Row
        faktura = conn.execute(
            "SELECT id, data_wystawienia, nabywca_nip, nabywca_rodzaj_id, weryfikacja_bialej_listy, "
            "koryguje_fakture_id, brutto FROM faktura_sprzedazy WHERE id = ?",
            (faktura_sprzedazy_id,),
        ).fetchone()
        if faktura is None:
            raise NieprawidloweDaneError(
                f"Brak faktury sprzedaży #{faktura_sprzedazy_id}.", kod="korekty.faktura_nieznana"
            )
        rejestr = conn.execute(
            "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
            (faktura_sprzedazy_id,),
        ).fetchone()
        if rejestr is None:
            raise NieprawidloweDaneError(
                f"Faktura #{faktura_sprzedazy_id} nie ma wpisu w rejestrze VAT sprzedaży, więc "
                "nie ma podatku należnego do skorygowania.",
                kod="korekty.brak_rejestru_sprzedazy",
            )
        if rejestr["kasowa"]:
            raise NieprawidloweDaneError(
                f"Faktura #{faktura_sprzedazy_id} jest na metodzie kasowej: podatek należny z niej powstaje z "
                "zapłaty, a bez zapłaty nie został wykazany, więc nie ma czego korygować (art. 89a ust. 1 "
                "ustawy o VAT).",
                kod="korekty.ulga_kasowa",
            )
        korekty_faktury = conn.execute(
            "SELECT id FROM faktura_sprzedazy WHERE koryguje_fakture_id = ?", (faktura_sprzedazy_id,)
        ).fetchall()
        if korekty_faktury or faktura["koryguje_fakture_id"] is not None:
            numery = [str(w[0]) for w in korekty_faktury] or [str(faktura["koryguje_fakture_id"])]
            raise NieprawidloweDaneError(
                f"Faktura #{faktura_sprzedazy_id} jest w grupie z korektą (faktury #{', #'.join(numery)}). Ulga "
                "liczy się od salda faktury z korektami, a program tego nie liczy: rozlicz ją ręcznie.",
                kod="korekty.ulga_grupa_z_korekta",
            )
        try:
            termin = faktury_odtworz.termin_platnosci_z_xml(conn, faktura_sprzedazy_id)
        except (ValueError, OSError) as blad:
            raise NieprawidloweDaneError(
                f"Nie da się odczytać terminu płatności faktury #{faktura_sprzedazy_id}: {blad}. "
                "Bez terminu nie ma 90 dni, a program nie zgaduje.",
                kod="korekty.brak_terminu",
            ) from blad
        if termin is None:
            raise NieprawidloweDaneError(
                f"Faktura #{faktura_sprzedazy_id} nie ma terminu płatności w dokumencie: nie da "
                "się policzyć 90 dni (art. 89a ust. 1a).",
                kod="korekty.brak_terminu",
            )
        dni_ulgi = int(rejestr_regul.wartosc(rejestr_regul.VAT_DNI_ULGI_ZLE_DLUGI, termin))
        koniec_okna = termin + timedelta(days=dni_ulgi)
        if dzisiaj <= koniec_okna:
            raise NieprawidloweDaneError(
                f"Nie upłynęło 90 dni od terminu płatności {termin.isoformat()}: ulga od "
                f"{(koniec_okna + timedelta(days=1)).isoformat()} (art. 89a ust. 1a).",
                kod="korekty.za_wczesnie",
            )
        # Zapłaty do dnia ulgi zmniejszają podstawę (art. 89a ust. 1): ulga idzie od części nieuregulowanej.
        zaplacone_przed_ulga = _zaplacone_do(conn, faktura_sprzedazy_id, dzisiaj)
        brutto_faktury = _dec(faktura["brutto"])
        if zaplacone_przed_ulga >= brutto_faktury:
            raise NieprawidloweDaneError(
                f"Faktura #{faktura_sprzedazy_id} jest zapłacona w całości ({zaplacone_przed_ulga} zł z "
                f"{brutto_faktury} zł): wierzytelność nie jest nieściągalna.",
                kod="korekty.zaplacona",
            )
        frac = (brutto_faktury - zaplacone_przed_ulga) / brutto_faktury
        rok_wystawienia = int(faktura["data_wystawienia"][:4])
        if dzisiaj > date(rok_wystawienia + 3, 12, 31):
            raise NieprawidloweDaneError(
                f"Od końca roku wystawienia {rok_wystawienia} minęły 3 lata: ulga nie przysługuje "
                "(art. 89a ust. 2 pkt 5).",
                kod="korekty.za_stara_faktura",
            )
        if faktura["nabywca_rodzaj_id"] != "nip" or _status_vat_nabywcy(
            faktura["weryfikacja_bialej_listy"]
        ) != "Czynny":
            raise NieprawidloweDaneError(
                f"Nabywca faktury #{faktura_sprzedazy_id} nie jest podatnikiem VAT czynnym według "
                "wykazu. Ulga wobec takiego nabywcy wymaga orzeczenia sądu albo wpisu do rejestru "
                "długów (art. 89a ust. 2a), a program tego nie zna.",
                kod="korekty.nabywca_nieczynny",
            )
        okres = rv_korekty.okres_ulgi_zle_dlugi(termin)
        zastosowano = 0
        for stawka, kol_netto, kol_vat in _STAWKI_SPRZEDAZY:
            netto = rejestr[kol_netto]
            vat = rejestr[kol_vat]
            if netto is None or vat is None or _dec(vat) == _ZERO:
                continue
            try:
                conn.execute(
                    "INSERT INTO rejestr_vat_zle_dlugi (faktura_sprzedazy_id, stawka, okres, "
                    "netto, vat, data_zastosowania, zaplacone_brutto_do_ulgi) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        faktura_sprzedazy_id,
                        stawka,
                        okres,
                        str(_zaokr(_dec(netto) * frac)),
                        str(_zaokr(_dec(vat) * frac)),
                        dzisiaj.isoformat(),
                        str(zaplacone_przed_ulga),
                    ),
                )
            except sqlite3.IntegrityError as blad:
                raise NieprawidloweDaneError(
                    f"Ulga na złe długi dla faktury #{faktura_sprzedazy_id} jest już zastosowana.",
                    kod="korekty.ulga_juz_zastosowana",
                ) from blad
            zastosowano += 1
        if zastosowano == 0:
            raise NieprawidloweDaneError(
                f"Faktura #{faktura_sprzedazy_id} nie ma podatku należnego do skorygowania "
                "(sprzedaż 0 %, zwolniona albo bez VAT).",
                kod="korekty.brak_podatku_naleznego",
            )
        return okres, _zdanie_o_korekcie_jpk(conn, okres)


# --- Wiersze korekt okresu dla ewidencji JPK ---


_ZDANIE_KOREKTY_JPK = "Za {okres} JPK jest już złożony, więc trzeba złożyć korektę tego okresu."


def _zdanie_o_korekcie_jpk(conn: sqlite3.Connection, okres: str) -> str:
    """Zdanie dla okresu, za który JPK jest już złożony albo wysłany bez wyniku: taka zmiana idzie korektą JPK,
    a nie zwykłą pozycją. Pusty napis, gdy okres jeszcze nie poszedł do urzędu."""
    if rv.jpk_zlozony_od(conn, okres) or rv.wysylka_w_drodze_od(conn, okres):
        return _ZDANIE_KOREKTY_JPK.format(okres=okres)
    return ""


def _kwoty_zmian_przed_zapisem(conn: sqlite3.Connection, faktura_zakupu_id: int) -> dict[str, Decimal] | None:
    """Kwoty K_44 tej faktury przed zapisem nowej zmiany, do porównania po zapisie. None, gdy program ich nie liczy
    (odmowa okresu), bo wtedy zdanie sprawdza tylko miesiąc zmiany."""
    try:
        return dict(korekty_zmiany_przeznaczenia(conn, faktura_zakupu_id))
    except NieprawidloweDaneError:
        return None


def _zdanie_o_zmianie(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    data_zmiany: date,
    przed: dict[str, Decimal] | None,
) -> str:
    """Zdania o korekcie JPK za okresy, których kwota K_44 zmieniła się przez tę zmianę. Okres, który już był w JPK
    z tą samą kwotą, nie wchodzi do zdania: nic w nim nie trzeba korygować. Gdy program jej nie liczy (odmowa bez
    okresu), zapis zostaje, a zdanie sprawdza tylko miesiąc zmiany."""
    try:
        po = dict(korekty_zmiany_przeznaczenia(conn, faktura_zakupu_id))
    except NieprawidloweDaneError:
        po = None
    if po is None:
        okresy = [_okres_dnia(data_zmiany)]
    else:
        okresy = sorted(okres for okres, kwota in po.items() if (przed or {}).get(okres) != kwota)
    zdania = [_zdanie_o_korekcie_jpk(conn, okres) for okres in okresy]
    return " ".join(zdanie for zdanie in zdania if zdanie)


def _zdanie_o_srodku(conn: sqlite3.Connection, rok: int | None) -> str:
    """Zdanie o korekcie JPK za pierwszy okres roku następującego po oddaniu (K_44 z proporcji, art. 91 ust. 3).
    Bez roku nie ma okresu do wskazania. Bez metody JPK program nie wie, który to okres: wtedy pusty napis."""
    if rok is None:
        return ""
    try:
        okres = _pierwszy_okres_roku(conn, rok + 1)
    except NieprawidloweDaneError as blad:
        if blad.kod == "korekty.brak_metody_jpk":
            return ""
        raise
    return _zdanie_o_korekcie_jpk(conn, okres)


def _koniec_miesiaca(okres: str) -> date:
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    nastepny = date(rok + (miesiac // 12), miesiac % 12 + 1, 1)
    return nastepny - timedelta(days=1)


def _okres_dnia(dzien: date) -> str:
    return f"{dzien.year:04d}-{dzien.month:02d}"


def _okres_rozliczeniowy(conn: sqlite3.Connection, dzien: date) -> str:
    """Okres `RRRR-MM` deklaracji, w której wchodzi korekta zmiany wykorzystania (art. 90b ust. 4 i art. 91 ust. 7c).
    Przy miesięcznym JPK to miesiąc zmiany, a przy kwartalnym ostatni miesiąc kwartału, bo tak JPK kluczuje swój okres
    (`_pierwszy_okres_roku`). Bez metody z profilu odmowa, bo program nie wie, w którym okresie wpisać korektę."""
    okres = _okres_dnia(dzien)
    kwartalny = podatki_profil.jpk_kwartalny(conn, okres, date.min)
    if kwartalny is None:
        raise NieprawidloweDaneError(
            f"Za {okres} program nie ustala z profilu albo kartoteki statusu VAT spółki, czy podatnik składa JPK "
            "miesięcznie czy kwartalnie. Od tego zależy, "
            "w której deklaracji wchodzi korekta pojazdu (art. 90b ust. 4), "
            f"więc {_RADA_METODY_JPK}.",
            kod="korekty.brak_metody_jpk",
        )
    if not kwartalny:
        return okres
    return f"{dzien.year:04d}-{(dzien.month - 1) // 3 * 3 + 3:02d}"


def _zaplacone_do(conn: sqlite3.Connection, faktura_sprzedazy_id: int, dzien: date) -> Decimal:
    """Suma zapłat brutto faktury sprzedaży z datą do `dzien` włącznie (wyciąg, gotówka, ręczne wpisy)."""
    return sum(
        (kwota for data_zaplaty, kwota in podatki_vat_kasowy.zaplaty_sprzedazy(conn, faktura_sprzedazy_id)
         if data_zaplaty <= dzien),
        _ZERO,
    )


def _sprzedaz_zle_dlugi(
    conn: sqlite3.Connection, okres: str, wyjasnienia: list[WyjasnienieKorekty]
) -> list[WierszSprzedazy]:
    """Ulga z tym okresem (minus) i jej zwrot z zapłat po złożeniu deklaracji za ten okres (plus w okresie
    zapłaty, art. 89a ust. 3 i 4).

    Zapłata do złożenia deklaracji za okres ulgi znosi ulgę w zapłaconej części, więc minus to ulga
    pomniejszona o tę część. Data złożenia to `_data_zlozenia_deklaracji`, a jej brak rozstrzyga
    `_przed_i_po_zlozeniu`. Części liczy `rozloz_zakup`, więc minus i późniejsze plusy zamykają się co do grosza.
    Zapłaty ponad brutto to odmowa (`_sprawdz_nie_ponad_brutto`), a nie cięcie."""
    conn.row_factory = sqlite3.Row
    wiersze: list[WierszSprzedazy] = []
    ulgi = conn.execute(
        "SELECT z.faktura_sprzedazy_id, z.stawka, z.okres, z.netto, z.vat, z.data_zastosowania, "
        "z.zaplacone_brutto_do_ulgi FROM rejestr_vat_zle_dlugi z WHERE z.okres <= ? ORDER BY z.id",
        (okres,),
    ).fetchall()
    for u in ulgi:
        faktura_id = u["faktura_sprzedazy_id"]
        kol_netto, kol_vat = next((k, v) for s, k, v in _STAWKI_SPRZEDAZY if s == u["stawka"])
        ulga = {kol_netto: _dec(u["netto"]), kol_vat: _dec(u["vat"])}
        # Podstawa ulgi to brutto minus zapłaty do dnia ulgi, a zapłaty późniejsze dzielą ją proporcjonalnie.
        data_ulgi = date.fromisoformat(u["data_zastosowania"])
        brutto = _dec(conn.execute("SELECT brutto FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0])
        zaplacone_teraz = _zaplacone_do(conn, faktura_id, data_ulgi)
        baza = brutto - zaplacone_teraz
        zapisane = u["zaplacone_brutto_do_ulgi"]
        if zapisane is not None and _dec(zapisane) != zaplacone_teraz:
            # Zapłata z datą do dnia ulgi dopisana po jej zastosowaniu zmniejsza nieuregulowaną część, a zamrożona
            # kwota ulgi jest policzona od części sprzed dopisania. Ulga idzie więc proporcjonalnie od nowej części.
            roznica = zaplacone_teraz - _dec(zapisane)
            if u["okres"] == okres:
                wyjasnienia.append(
                    WyjasnienieKorekty(
                        okres=okres,
                        rodzaj="zaplata_po_uldze",
                        strona="sprzedaz",
                        faktura_id=faktura_id,
                        dowod=_dowod(conn, "sprzedaz", faktura_id),
                        kwota=roznica,
                        powod="zapłata z dniem do zastosowania ulgi dopisana po niej: ulga przeliczona od nieuregulowanej "
                        "części. Sprawdź, czy deklaracja za okres ulgi już złożona, bo wtedy minus w tym okresie jest od starej kwoty.",
                    )
                )
            if baza <= _ZERO:
                continue
            ulga = {k: _zaokr(v * baza / (brutto - _dec(zapisane))) for k, v in ulga.items()}
        zaplaty = [z for z in podatki_vat_kasowy.zaplaty_sprzedazy(conn, faktura_id) if z[0] > data_ulgi]
        # Ponad podstawę to odmowa tylko przy ulgi dotyczącej tego okresu albo zapłaty w tym okresie: stara
        # nadpłata nie blokuje późniejszych JPK.
        if u["okres"] == okres or any(d.isoformat()[:7] == okres for d, _ in zaplaty):
            _sprawdz_nie_ponad_brutto(zaplaty, baza, f"za fakturę sprzedaży #{faktura_id}")
        zdarzenia = podatki_vat_kasowy.rozloz_zakup(ulga, baza, zaplaty)
        if u["okres"] != okres and not any(z.okres == okres for z in zdarzenia):
            continue
        przed_zlozeniem, po_zlozeniu = _przed_i_po_zlozeniu(
            conn, u["okres"], okres, zdarzenia, faktura_id, wyjasnienia
        )
        # Faktura korygująca wystawiona po uldze zmniejsza podatek należny drugi raz (minus z ulgi i minus z korekty).
        # Program nie zmienia JPK, bo nie tworzy faktur korygujących: zgłasza to jako pozycję do wyjaśnienia.
        if u["okres"] == okres and _korekta_po_uldze(conn, faktura_id):
            wyjasnienia.append(
                WyjasnienieKorekty(
                    okres=okres,
                    rodzaj="korekta_po_uldze",
                    strona="sprzedaz",
                    faktura_id=faktura_id,
                    dowod=_dowod(conn, "sprzedaz", faktura_id),
                    kwota=_dec(u["vat"]),
                    powod="istnieje faktura korygująca tę fakturę po zastosowaniu ulgi: jej korekta na minus zmniejsza "
                    "VAT należny drugi raz. Sprawdź fakturę korygującą.",
                )
            )
        if u["okres"] == okres:
            zaplacone = {k: sum((z.kwoty.get(k, _ZERO) for z in przed_zlozeniem), _ZERO) for k in ulga}
            minus = {k: -(ulga[k] - zaplacone[k]) for k in ulga if ulga[k] != zaplacone[k]}
            if minus:
                wiersze.append(
                    _wiersz_sprzedazy(
                        conn, faktura_id, minus, termin_platnosci=_termin_ulgi(conn, faktura_id)
                    )
                )
        for zdarzenie in po_zlozeniu:
            if zdarzenie.okres == okres:
                wiersze.append(
                    _wiersz_sprzedazy(
                        conn,
                        faktura_id,
                        dict(zdarzenie.kwoty),
                        data_zaplaty=zdarzenie.data.isoformat(),
                    )
                )
    return wiersze


def _korekta_po_uldze(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> bool:
    """Czy istnieje faktura korygująca tę fakturę sprzedaży (`koryguje_fakture_id`)."""
    return (
        conn.execute(
            "SELECT 1 FROM faktura_sprzedazy WHERE koryguje_fakture_id = ?", (faktura_sprzedazy_id,)
        ).fetchone()
        is not None
    )


def _termin_ulgi(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> str:
    """Termin płatności z dokumentu faktury sprzedaży: `TerminPlatnosci` wiersza ulgi (art. 89a ust. 1).
    Bez terminu w XML korekty nie da się wysłać, więc to odmowa, nie wartość domyślna."""
    try:
        termin = faktury_odtworz.termin_platnosci_z_xml(conn, faktura_sprzedazy_id)
    except (ValueError, OSError) as blad:
        raise NieprawidloweDaneError(
            f"Nie da się odczytać terminu płatności faktury #{faktura_sprzedazy_id}: {blad}. Bez terminu "
            "nie ma korekty w JPK (art. 89a ust. 1), a program nie zgaduje.",
            kod="korekty.brak_terminu",
        ) from blad
    if termin is None:
        raise NieprawidloweDaneError(
            f"Faktura #{faktura_sprzedazy_id} nie ma terminu płatności w dokumencie: korekta w JPK wymaga "
            "TerminPlatnosci (art. 89a ust. 1).",
            kod="korekty.brak_terminu",
        )
    return termin.isoformat()


def _wiersz_sprzedazy(
    conn: sqlite3.Connection,
    faktura_sprzedazy_id: int,
    kwoty: dict[str, Decimal],
    *,
    termin_platnosci: str | None = None,
    data_zaplaty: str | None = None,
) -> WierszSprzedazy:
    """Wiersz ewidencji korekty: identyfikatory faktury z rejestru, kwoty korekty. `termin_platnosci`
    to ulga art. 89a ust. 1, `data_zaplaty` to zwrot z zapłaty art. 89a ust. 4; wiersz ma co najwyżej jedno."""
    r = conn.execute(
        "SELECT w.*, f.offline_przypadek, f.nr_ksef AS nr_ksef_faktury FROM rejestr_vat_sprzedaz w "
        "LEFT JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id "
        "WHERE w.faktura_sprzedazy_id = ?",
        (faktura_sprzedazy_id,),
    ).fetchone()
    return WierszSprzedazy(
        lp=0,
        nr_kontrahenta=r["nr_kontrahenta"],
        nazwa_kontrahenta=r["nazwa_kontrahenta"],
        dowod_sprzedazy=r["dowod_sprzedazy"],
        data_wystawienia=r["data_wystawienia"],
        data_sprzedazy=r["data_sprzedazy"],
        nr_ksef=r["nr_ksef_faktury"],
        typ_dokumentu=None,
        gtu=(),
        tp=False,
        kwoty=kwoty,
        znacznik=znacznik_sprzedazy(
            nr_ksef=r["nr_ksef_faktury"], off=r["off"], offline_przypadek=r["offline_przypadek"]
        ),
        termin_platnosci=termin_platnosci,
        data_zaplaty=data_zaplaty,
    )


def _zakup_zle_dlugi(
    conn: sqlite3.Connection, okres: str, wyjasnienia: list[WyjasnienieKorekty]
) -> list[WierszZakupu]:
    """Korekta nabywcy (art. 89b): VAT odliczony od faktury, której nie zapłacono w 90 dni od
    terminu, wraca w okresie, w którym minął 90. dzień (K_46, ze znakiem minus). Zapłata
    przypisana najpóźniej w ostatnim dniu tego okresu znosi korektę (ust. 1a). Zapłata
    późniejsza daje ponowne odliczenie w okresie zapłaty (K_47, ust. 4).

    Kandydaci to faktury zakupu z ostatnich dwóch lat: 90 dni od terminu nie wypada dalej
    od wystawienia. Faktury bez terminu w dokumencie nie dostają korekty (brak terminu), a takie,
    których XML nie da się przeczytać, to odmowa. Bez XML pozycja `brak_xml` zostaje, chyba że
    `_brak_xml_pomijany` ją wyklucza. Metoda kasowa (`kasowa = 1`) nie ma korekty:
    VAT odliczono dopiero przy zapłacie.

    Zapłaty biorą się z `_zaplaty_zakupu_pelne`. Nieuregulowana część VAT na koniec miesiąca
    90. dnia to K_46 (ust. 1), a późniejsze części dają K_47 w okresie zapłaty (ust. 4)."""
    conn.row_factory = sqlite3.Row
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    poczatek_okna = date(rok - 2, miesiac, 1)
    # Okno do końca kwartału okresu: korekta z KOR w późniejszym miesiącu tego kwartału może leżeć przed
    # końcem okresu 90. dnia kwartalnego podatnika (art. 89b ust. 1a).
    korekty = _korekty_zakupu_na_minus(
        conn, poczatek_okna, _koniec_miesiaca(_koniec_kwartalu(okres)), okres, wyjasnienia
    )
    kandydaci = conn.execute(
        "SELECT r.*, f.brutto AS brutto_faktury, f.data_wystawienia AS data_wystawienia_faktury, "
        "f.art17_dostawa, f.waluta AS waluta_faktury FROM rejestr_vat_zakup r "
        "JOIN faktura_zakupu f ON f.id = r.faktura_zakupu_id "
        "WHERE r.prawo_do_odliczenia != 'brak' AND r.kasowa = 0 AND r.anulowany_powod IS NULL "
        "AND r.data_zakupu <= ? ORDER BY r.faktura_zakupu_id",
        (_koniec_miesiaca(okres).isoformat(),),
    ).fetchall()
    wiersze: list[WierszZakupu] = []
    for r in kandydaci:
        brutto = _dec(r["brutto_faktury"])
        if brutto <= _ZERO:
            # Faktura korygująca na minus nie ma własnego K_46 ani K_47: zmniejsza fakturę pierwotną,
            # którą `_korekty_zakupu_na_minus` przypisało przez XML.
            continue
        faktura_id = int(r["faktura_zakupu_id"])
        if r["art17_dostawa"] == 1 or r["dokument_zakupu"] == "VAT_RR" or _jest_importem_uslug(conn, faktura_id):
            # Te faktury nie dostają K_46 ani K_47 z tej funkcji (odwrotne obciążenie, VAT RR, import usług),
            # więc nie ma czego sprawdzać w XML ani w ewidencji.
            continue
        if date.fromisoformat(r["data_zakupu"]) < poczatek_okna and not _zaplacona_w_okresie_starszej(
            conn, faktura_id, brutto, okres
        ):
            # Starsza faktura wchodzi tylko przez zapłatę w tym okresie: art. 89b ust. 4 pozwala zwiększyć podatek
            # naliczony w okresie zapłaty bez limitu od daty faktury. Bez zapłaty w okresie nie ma czego liczyć.
            continue
        vat = _vat_wiersza(r)
        kor = korekty.get(faktura_id, [])
        if vat == _ZERO and not kor:
            continue
        try:
            termin = _termin_zakupu(conn, faktura_id)
        except faktury_odtworz.WieleTerminowError as blad:
            # Raty: program nie wie, która część VAT jest po 90 dniach, więc nie liczy K_46 od pierwszej raty.
            # Faktura zapłacona w całości nie ma nic do rozliczenia, więc pozycja by się nie zamknęła.
            zaplaty_surowe_raty, _, _ = _zaplaty_zakupu_pelne(conn, faktura_id, brutto)
            zaplaty_raty, _ = _uzgodnij_do_brutto(zaplaty_surowe_raty, brutto)
            if sum((kwota for _, kwota in zaplaty_raty), _ZERO) >= brutto:
                continue
            if blad.terminy and not _raty_w_okresie(conn, blad.terminy, okres):
                # Każda rata ma własne 90 dni: pozycja idzie tylko w okresie, w którym którąś z nich mija. Gdy
                # terminy nie dają się odczytać (`blad.terminy` puste), zostaje pozycja w każdym okresie.
                continue
            wyjasnienia.append(
                WyjasnienieKorekty(
                    okres=okres,
                    rodzaj="wiele_terminow",
                    strona="zakup",
                    faktura_id=faktura_id,
                    dowod=_dowod(conn, "zakup", faktura_id),
                    kwota=vat,
                    powod=str(blad),
                )
            )
            continue
        except _BrakXmlZakupuError as blad:
            # Bez XML program nie zna terminu i nie liczy K_46. Pozycja idzie do wyjaśnień, a JPK się składa,
            # chyba że 90 dni nie mogło upłynąć w tym okresie, faktura jest odwrotnym obciążeniem albo już zapłacona.
            if _brak_xml_pomijany(conn, r, okres, kor):
                continue
            wyjasnienia.append(
                WyjasnienieKorekty(
                    okres=okres,
                    rodzaj="brak_xml",
                    strona="zakup",
                    faktura_id=faktura_id,
                    dowod=_dowod(conn, "zakup", faktura_id),
                    kwota=vat,
                    powod=str(blad),
                )
            )
            continue
        if termin is None:
            continue
        okres_90 = rv_korekty.okres_ulgi_zle_dlugi(termin)
        zaplaty_surowe, uwagi, ewidencja = _zaplaty_zakupu_pelne(conn, faktura_id, brutto)
        koniec_90, miejsce_k46 = _koniec_90_i_miejsce_k46(conn, okres_90, okres)
        # Ewidencja ponad brutto to odmowa, ale tylko przy wierszu dotyczącym tego okresu: stara nadpłata
        # nie może blokować późniejszych JPK.
        if miejsce_k46 == okres or any(d.isoformat()[:7] == okres for d, _ in ewidencja) or any(
            k["data_zakupu"][:7] == okres for k in kor
        ):
            _sprawdz_nie_ponad_brutto(ewidencja, brutto, f"w ewidencji faktury zakupu #{faktura_id}")
        kor_do_90: list[sqlite3.Row] = []
        for k in kor:
            if date.fromisoformat(k["data_zakupu"]) <= koniec_90:
                kor_do_90.append(k)
            elif k["data_zakupu"][:7] == okres:
                # KOR po końcu okresu 90. dnia: K_46 już liczono od kwot przed korektą. Program nie rozdziela
                # tej korekty między okresy sam, więc pytanie.
                kor_id = int(k["faktura_zakupu_id"])
                wyjasnienia.append(
                    WyjasnienieKorekty(
                        okres=okres,
                        rodzaj="korekta_na_minus",
                        strona="zakup",
                        faktura_id=kor_id,
                        dowod=_dowod(conn, "zakup", kor_id),
                        kwota=_vat_wiersza(k),
                        powod=(
                            f"faktura korygująca na minus po końcu okresu 90. dnia faktury #{faktura_id}: "
                            "K_46 liczono od kwot przed korektą, rozlicz ją ręcznie"
                        ),
                    )
                )
        brutto_eff = brutto + sum((_dec(k["brutto_faktury"]) for k in kor_do_90), _ZERO)
        vat_eff = vat + sum((_vat_wiersza(k) for k in kor_do_90), _ZERO)
        # Odmowa tylko dla brutto poniżej zera i tylko w okresie, którego dotyczy wiersz. Brutto zero z VAT innym niż
        # zero (inna proporcja w korekcie) to pozycja do wyjaśnienia: odmowa blokowałaby cały JPK za wszystkie okresy.
        dotyczy_okresu = miejsce_k46 == okres or any(k["data_zakupu"][:7] == okres for k in kor)
        if brutto_eff < _ZERO:
            if dotyczy_okresu:
                raise NieprawidloweDaneError(
                    f"Korekty na minus przewyższają fakturę zakupu #{faktura_id} (brutto po korekcie {brutto_eff} zł, "
                    f"VAT {vat_eff} zł). Sprawdź faktury korygujące.",
                    kod="korekty.korekty_przewyzszaja_fakture",
                )
            continue
        if brutto_eff == _ZERO:
            if vat_eff != _ZERO and dotyczy_okresu:
                wyjasnienia.append(
                    WyjasnienieKorekty(
                        okres=okres,
                        rodzaj="korekta_na_minus",
                        strona="zakup",
                        faktura_id=faktura_id,
                        dowod=_dowod(conn, "zakup", faktura_id),
                        kwota=vat_eff,
                        powod="korekty na minus zerowe brutto faktury, a VAT po nich nie jest zerem: sprawdź "
                        "prawo do odliczenia w fakturach korygujących",
                    )
                )
            continue
        if vat_eff == _ZERO:
            continue
        zaplaty, nadwyzka = _uzgodnij_do_brutto(zaplaty_surowe, brutto_eff)
        zdarzenia = podatki_vat_kasowy.rozloz_zakup({"vat": vat_eff}, brutto_eff, zaplaty)
        zaplacone_do_90 = sum(
            (z.kwoty.get("vat", _ZERO) for z in zdarzenia if z.data <= koniec_90), _ZERO
        )
        if miejsce_k46 == okres:
            for opis, kwota in uwagi:
                wyjasnienia.append(
                    WyjasnienieKorekty(
                        okres=okres,
                        strona="zakup",
                        faktura_id=faktura_id,
                        dowod=_dowod(conn, "zakup", faktura_id),
                        kwota=kwota,
                        rodzaj="data_w_xml",
                        powod=opis,
                    )
                )
            if nadwyzka != _ZERO:
                wyjasnienia.append(
                    WyjasnienieKorekty(
                        okres=okres,
                        strona="zakup",
                        faktura_id=faktura_id,
                        dowod=_dowod(conn, "zakup", faktura_id),
                        kwota=nadwyzka,
                        rodzaj="nadwyzka",
                        powod="zapłaty z XML przekraczają brutto po korekcie: nadwyżka nie wchodzi do K_46 ani K_47",
                    )
                )
            if zaplacone_do_90 != vat_eff:
                wiersze.append(_wiersz_zakupu(r, {"k_46": -(vat_eff - zaplacone_do_90)}))
        for zdarzenie in zdarzenia:
            vat_czesci = zdarzenie.kwoty.get("vat", _ZERO)
            if zdarzenie.data > koniec_90 and zdarzenie.okres == okres and vat_czesci != _ZERO:
                wiersze.append(_wiersz_zakupu(r, {"k_47": vat_czesci}))
    return wiersze


def _koniec_okresu_jpk(conn: sqlite3.Connection, okres: str) -> date | None:
    """Ostatni dzień okresu JPK, do którego należy `okres`: miesiąc, a dla kwartalnego jego kwartał. `None`, gdy
    metody nie da się ustalić z profilu."""
    kwartalny = podatki_profil.jpk_kwartalny(conn, okres, date.min)
    if kwartalny is None:
        return None
    return _koniec_miesiaca(_koniec_kwartalu(okres) if kwartalny else okres)


def _jest_importem_uslug(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    """Czy faktura zakupu to import usług (wiersz `rejestr_vat_import_uslug`). Ten VAT idzie przez odwrotne obciążenie,
    a nie przez zapłatę z terminu, więc K_46 nie dotyczy."""
    return (
        conn.execute(
            "SELECT 1 FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
            (faktura_zakupu_id,),
        ).fetchone()
        is not None
    )


def _zaplacona_w_okresie_starszej(
    conn: sqlite3.Connection, faktura_zakupu_id: int, brutto: Decimal, okres: str
) -> bool:
    """Czy zapłata starszej faktury (sprzed okna dwóch lat) wypada w `okres`. XML czyta się raz. Brak albo
    nieczytelny dokument (`ValueError` albo `OSError` z odczytu) to zapłaty tylko z ewidencji, bez zgadywania z XML.
    Data zapłaty z XML albo z ewidencji w `okres` wystarcza: scalanie w `_zaplaty_zakupu_pelne` tylko usuwa dublety o tej
    samej dacie, więc nie zmienia tego wyniku. Pełne zapłaty liczy dopiero gałąź z K_46/K_47."""
    try:
        z_xml = faktury_odtworz.zaplaty_zakupu_z_xml(conn, faktura_zakupu_id, brutto)
    except (ValueError, OSError):
        z_xml = []
    daty = [d for d, _ in podatki_vat_kasowy.zaplaty_zakupu(conn, faktura_zakupu_id)] + [z.data for z in z_xml]
    return any(d.isoformat()[:7] == okres for d in daty)


def _brak_xml_pomijany(conn: sqlite3.Connection, r: sqlite3.Row, okres: str, kor: list[sqlite3.Row]) -> bool:
    """Czy faktura zakupu bez XML nie daje w `okres` pozycji `brak_xml`.

    Odwrotne obciążenie (art. 17), VAT RR i import usług są wyłączone wcześniej, w `_zakup_zle_dlugi`. Tu pomijane są:
    - okres, którego koniec jest przed wystawieniem plus 90 dni (termin płatności nie jest wcześniejszy niż faktura,
      więc 90 dni od terminu nie może się skończyć przed wystawieniem plus 90 dni, art. 89b ust. 1);
    - faktura zapłacona w całości według ewidencji, z ostatnią zapłatą nie później niż w dniu wystawienia plus
      90 dni (art. 89b ust. 1a), liczona od brutto po korektach na minus (`kor`, art. 89b ust. 1). Zapłata późniejsza
      albo częściowa pozycji nie usuwa.
    Faktura w walucie obcej nie jest porównywana: zapłaty (wyciąg, gotówka, ręczne) są w złotych, a brutto w walucie,
      więc pozycja zostaje.

    Data wystawienia jest zawsze znana (`faktura_zakupu.data_wystawienia` jest NOT NULL). Gdy metody JPK nie da się
    ustalić z profilu, koniec okresu jest nieznany i pozycja zostaje: program nie zgaduje."""
    faktura_id = int(r["faktura_zakupu_id"])
    dzien_90 = date.fromisoformat(r["data_wystawienia_faktury"]) + timedelta(days=90)
    koniec = _koniec_okresu_jpk(conn, okres)
    if koniec is not None and koniec < dzien_90:
        return True
    if r["waluta_faktury"] != "PLN":
        return False
    zaplaty = podatki_vat_kasowy.zaplaty_zakupu(conn, faktura_id)
    if not zaplaty:
        return False
    zaplacone = sum((kwota for _, kwota in zaplaty), _ZERO)
    # Korekta na minus zmniejsza brutto faktury pierwotnej (art. 89b), więc porównuje się z kwotą po korektach.
    brutto_po_korektach = _dec(r["brutto_faktury"]) + sum((_dec(k["brutto_faktury"]) for k in kor), _ZERO)
    return zaplacone >= brutto_po_korektach and max(data for data, _ in zaplaty) <= dzien_90


class _BrakXmlZakupuError(ValueError):
    """Faktura zakupu bez czytelnego XML: bez terminu nie ma 90 dni, więc K_46 się nie liczy. Nie jest to odmowa
    JPK, tylko pozycja do wyjaśnienia (`rodzaj` `brak_xml`)."""


def _raty_w_okresie(conn: sqlite3.Connection, terminy: tuple[date, ...], okres: str) -> bool:
    """Czy w `okres` mija 90. dzień którejś z rat, czyli czy w nim wchodzi K_46 tej raty (art. 89b ust. 1 i 1a)."""
    return any(
        _koniec_90_i_miejsce_k46(conn, rv_korekty.okres_ulgi_zle_dlugi(termin), okres)[1] == okres
        for termin in terminy
    )


def _termin_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> date | None:
    """Termin z XML faktury zakupu, pamiętany na czas bloku `odczyt`."""
    return odczyt.raz(
        ("_termin_zakupu", id(conn), faktura_zakupu_id),
        lambda: _termin_zakupu_z_xml(conn, faktura_zakupu_id),
    )


def _termin_zakupu_z_xml(conn: sqlite3.Connection, faktura_zakupu_id: int) -> date | None:
    """Termin z XML faktury zakupu. `None` znaczy, że dokument nie ma elementu terminu. Brak ścieżki albo pliku to
    `_BrakXmlZakupuError`: program nie zakłada, że 90 dni nie minęło, i nie pomija faktury po cichu. Plik, który jest,
    ale nie daje się odczytać, to odmowa: bez terminu nie ma 90 dni (art. 89b ust. 1a), a program nie zgaduje."""
    try:
        return faktury_odtworz.termin_platnosci_zakupu_z_xml(conn, faktura_zakupu_id)
    except faktury_odtworz.WieleTerminowError:
        raise
    except (ValueError, OSError) as blad:
        sciezka = conn.execute(
            "SELECT sciezka_xml FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()[0]
        if not sciezka:
            raise _BrakXmlZakupuError(
                f"Faktura zakupu #{faktura_zakupu_id} nie ma zapisanego XML (spoza KSeF albo bez ścieżki), więc program "
                "nie zna terminu płatności i nie wie, czy minęło 90 dni (art. 89b ust. 1). K_46 nie jest liczony. "
                "Sprawdź na fakturze termin i datę zapłaty. Zapłata w całości najpóźniej w dniu wystawienia plus "
                "90 dni, zapisana w ewidencji (`kontrahenci zaplata-bez-rachunku` albo dopasowanie wpłaty z wyciągu), "
                "zamyka pozycję; inaczej pozycja zostaje w wyjaśnieniach okresu, bo program nie wpisuje K_46 ręcznie."
            ) from blad
        if not Path(sciezka).is_file():
            raise _BrakXmlZakupuError(
                f"Brak pliku XML faktury zakupu #{faktura_zakupu_id} ({sciezka}), więc nie wiadomo, czy minęło 90 dni "
                "od terminu (art. 89b ust. 1). K_46 nie jest liczony. Program nie ma polecenia, które odtwarza brakujący "
                "plik: sprawdź go w katalogu faktur albo w kopii zapasowej. Zapłata w całości zapisana w ewidencji, "
                "najpóźniej w dniu wystawienia plus 90 dni, zamyka pozycję."
            ) from blad
        raise NieprawidloweDaneError(
            f"Nie da się odczytać XML faktury zakupu #{faktura_zakupu_id}: {blad}. Bez terminu nie ma "
            "90 dni (art. 89b ust. 1a), a program nie zgaduje.",
            kod="korekty.brak_terminu_zakupu",
        ) from blad


class _ZaplataZakupu(NamedTuple):
    """Zapłata za zakup do korekty art. 89b. `dublet`: zapłata z XML o kwocie wpisu ewidencji z inną datą. Gdy
    suma zapłat przekroczy brutto, można ją uznać za tę samą wpłatę i policzyć raz."""

    data: date
    kwota: Decimal
    dublet: bool


def _vat_wiersza(r: sqlite3.Row) -> Decimal:
    """VAT do odliczenia wiersza rejestru zakupu (K_41 i K_43), tak jak liczy go JPK."""
    return _dec(r["k_41"] or 0) + _dec(r["k_43"] or 0)


def _sprawdz_nie_ponad_brutto(zaplaty: Sequence[tuple[date, Decimal]], brutto: Decimal, dokument: str) -> None:
    """Zapłaty z ewidencji ponad brutto to odmowa, a nie cięcie: program nie wie, która część to zapłata za
    fakturę (np. odsetki w tym samym przelewie, pomyłka w dopasowaniu). Naprawa to cofnięcie dopasowania pozycji
    wyciągu albo usunięcie ręcznego wpisu zapłaty."""
    suma = sum((kwota for _, kwota in zaplaty), _ZERO)
    if suma > brutto:
        raise NieprawidloweDaneError(
            f"Zapłaty {dokument} ({suma} zł) przekraczają brutto faktury ({brutto} zł). Program nie wie, która "
            "część to zapłata za fakturę, więc nie tnie kwoty do brutto. Cofnij dopasowanie pozycji wyciągu albo "
            "usuń ręczny wpis zapłaty, który jest za duży.",
            kod="korekty.zaplata_ponad_brutto",
        )


def _zaplaty_zakupu_pelne(
    conn: sqlite3.Connection, faktura_zakupu_id: int, brutto: Decimal
) -> tuple[tuple[_ZaplataZakupu, ...], tuple[tuple[str, Decimal], ...], tuple[tuple[date, Decimal], ...]]:
    """Zapłaty za zakup do korekty art. 89b, pamiętane na czas bloku `odczyt`. Szczegóły w `_zaplaty_zakupu_pelne_z_bazy`."""
    return odczyt.raz(
        ("_zaplaty_zakupu_pelne", id(conn), faktura_zakupu_id, brutto),
        lambda: _zaplaty_zakupu_pelne_z_bazy(conn, faktura_zakupu_id, brutto),
    )


def _zaplaty_zakupu_pelne_z_bazy(
    conn: sqlite3.Connection, faktura_zakupu_id: int, brutto: Decimal
) -> tuple[tuple[_ZaplataZakupu, ...], tuple[tuple[str, Decimal], ...], tuple[tuple[date, Decimal], ...]]:
    """Zapłaty za zakup do korekty art. 89b: wyciąg, gotówka i ręczne wpisy (wspólne źródło metody kasowej)
    oraz zapłaty z XML faktury (`Platnosc`). Zwraca zapłaty bez cięcia do brutto, uwagi (opis, kwota) o zapłatach
    z XML o innej dacie niż w ewidencji i samą ewidencję (sprawdza ją wołający, `_sprawdz_nie_ponad_brutto`).

    Zapłata z XML to ta sama wpłata co wpis ewidencji tylko przy tej samej kwocie i dacie. Inna data: zapłata z XML
    liczy się osobno, a program nie wie, czy to dwie raty, czy jedna wpłata zapisana dwa razy, więc idzie do uwag."""
    ewidencja = list(podatki_vat_kasowy.zaplaty_zakupu(conn, faktura_zakupu_id))
    try:
        z_xml = faktury_odtworz.zaplaty_zakupu_z_xml(conn, faktura_zakupu_id, brutto)
    except (ValueError, OSError) as blad:
        raise NieprawidloweDaneError(
            f"Nie da się odczytać płatności w XML faktury zakupu #{faktura_zakupu_id}: {blad}. "
            "Bez tego nie wiadomo, czy korekta art. 89b należy, a program nie zgaduje.",
            kod="korekty.platnosc_xml_nieczytelna",
        ) from blad
    zaplaty = [_ZaplataZakupu(d, k, False) for d, k in ewidencja]
    wolne = list(ewidencja)
    uwagi: list[tuple[str, Decimal]] = []
    for pozycja in z_xml:
        if pozycja.calosc:
            # `Zaplacono` to całe brutto z datą. Ewidencja już pokrywa część, więc dopisuje się tylko reszta.
            brak = brutto - sum((kwota for _, kwota in ewidencja), _ZERO)
            if brak > _ZERO:
                zaplaty.append(_ZaplataZakupu(pozycja.data, brak, False))
            continue
        dopasowana = next((w for w in wolne if w == (pozycja.data, pozycja.kwota)), None)
        if dopasowana is not None:
            wolne.remove(dopasowana)
            continue
        wpis = next((w for w in wolne if w[1] == pozycja.kwota), None)
        zaplaty.append(_ZaplataZakupu(pozycja.data, pozycja.kwota, wpis is not None))
        if wpis is not None:
            uwagi.append(
                (
                    f"zapłata z XML {pozycja.kwota} zł z {pozycja.data.isoformat()} i wpis ewidencji {wpis[1]} zł z "
                    f"{wpis[0].isoformat()}: nie wiadomo, czy to dwie raty, czy jedna wpłata. Program liczy obie, "
                    "a gdy to przekracza brutto, uznaje zapłatę z XML za tę samą wpłatę; jeśli to dwie raty, "
                    "popraw ewidencję",
                    pozycja.kwota,
                )
            )
    return tuple(zaplaty), tuple(uwagi), tuple(ewidencja)


def _uzgodnij_do_brutto(
    zaplaty: Sequence[_ZaplataZakupu], brutto: Decimal
) -> tuple[list[tuple[date, Decimal]], Decimal]:
    """Zapłaty do brutto i nadwyżka. Gdy suma przekracza brutto, zapłata z XML, która dubluje wpis ewidencji o tej
    samej kwocie, nie jest liczona: zostaje data z ewidencji. Reszta ponad brutto idzie do nadwyżki."""
    wybrane = list(zaplaty)
    suma = sum((z.kwota for z in wybrane), _ZERO)
    for z in list(wybrane):
        if suma <= brutto:
            break
        if z.dublet:
            wybrane.remove(z)
            suma -= z.kwota
    return _ogranicz_do_brutto([(z.data, z.kwota) for z in wybrane], brutto)


def _korekty_zakupu_na_minus(
    conn: sqlite3.Connection,
    poczatek: date,
    koniec: date,
    okres: str,
    wyjasnienia: list[WyjasnienieKorekty],
) -> dict[int, list[sqlite3.Row]]:
    """Faktury korygujące na minus z oknem `poczatek`..`koniec`, pogrupowane po id faktury, którą korygują.
    Powiązanie to `DaneFaKorygowanej/NrKSeFFaKorygowanej` z XML korekty i `faktura_zakupu.nr_ksef`. Korekta bez
    powiązania (brak XML, numer spoza KSeF, faktury nie ma w rejestrze) idzie do wyjaśnień w miesiącu wpisu:
    program nie zgaduje, której faktury dotyczy. Tak samo korekta zbiorcza, która wskazuje kilka faktur."""
    conn.row_factory = sqlite3.Row
    korekty: dict[int, list[sqlite3.Row]] = {}
    kandydaci = conn.execute(
        "SELECT r.*, f.brutto AS brutto_faktury FROM rejestr_vat_zakup r "
        "JOIN faktura_zakupu f ON f.id = r.faktura_zakupu_id "
        "WHERE r.kasowa = 0 AND r.anulowany_powod IS NULL AND r.data_zakupu >= ? AND r.data_zakupu <= ? "
        "ORDER BY r.faktura_zakupu_id",
        (poczatek.isoformat(), koniec.isoformat()),
    ).fetchall()
    for kor in kandydaci:
        if _dec(kor["brutto_faktury"]) > _ZERO:
            continue
        kor_id = int(kor["faktura_zakupu_id"])
        try:
            numery = faktury_odtworz.korygowane_zakupu_z_xml(conn, kor_id)
        except (ValueError, OSError) as blad:
            raise NieprawidloweDaneError(
                f"Nie da się odczytać faktury korygowanej w XML korekty #{kor_id}: {blad}. Bez tego nie wiadomo, "
                "której faktury korekta dotyczy (art. 89b), a program nie zgaduje.",
                kod="korekty.korekta_xml_nieczytelna",
            ) from blad
        # Korekta zbiorcza (np. rabat za okres) nie podaje podziału na faktury w sposób, który program umie przypisać.
        # Jest zgodna z prawem, więc nie zatrzymuje JPK: idzie do wyjaśnień jak korekta bez powiązania.
        powod = (
            f"faktura korygująca na minus wskazuje {len(numery)} faktury: program nie wie, jak rozdzielić między nie "
            "kwoty, więc nie zmniejsza ich korekty art. 89b"
            if len(numery) > 1
            else "faktura korygująca na minus bez powiązania z fakturą zakupu (brak XML albo numer KSeF "
            "faktury korygowanej spoza rejestru): program nie wie, której faktury dotyczy"
        )
        cel: int | None = None
        if len(numery) == 1:
            wiersz = conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = ?", (numery[0],)).fetchone()
            if wiersz is not None:
                cel = int(wiersz[0])
        if cel is None:
            if kor["data_zakupu"][:7] == okres:
                wyjasnienia.append(
                    WyjasnienieKorekty(
                        okres=okres,
                        rodzaj="korekta_na_minus",
                        strona="zakup",
                        faktura_id=kor_id,
                        dowod=_dowod(conn, "zakup", kor_id),
                        kwota=_vat_wiersza(kor),
                        powod=powod,
                    )
                )
            continue
        korekty.setdefault(cel, []).append(kor)
    return korekty


def _wiersz_zakupu(r: sqlite3.Row, kwoty: dict[str, Decimal]) -> WierszZakupu:
    """Wiersz zakupu z korektą (K_44 albo K_45). Niesie id faktury zakupu z rejestru, tak jak zwykły wiersz zakupu
    w `jpk.dane`: bez niego wiersz nie wskazuje, z której faktury pochodzi korekta."""
    return WierszZakupu(
        lp=0,
        nr_dostawcy=r["nr_dostawcy"],
        nazwa_dostawcy=r["nazwa_dostawcy"],
        dowod_zakupu=r["dowod_zakupu"],
        data_zakupu=r["data_zakupu"],
        data_wplywu=r["data_wplywu"],
        nr_ksef=r["nr_ksef"],
        dokument_zakupu=r["dokument_zakupu"],
        imp=bool(r["imp"]),
        srodek_trwaly=bool(r["srodek_trwaly"]),
        kwoty=kwoty,
        kod_kraju_tin=r["kod_kraju_tin"],
        znacznik=znacznik_zakupu(
            nr_ksef=r["nr_ksef"], bfk=bool(r["bfk"]), dokument_zakupu=r["dokument_zakupu"]
        ),
        faktura_zakupu_id=int(r["faktura_zakupu_id"]),
    )


def wiersze_okresu(
    conn: sqlite3.Connection, okres: str
) -> tuple[tuple[WierszSprzedazy, ...], tuple[WierszZakupu, ...]]:
    """Wiersze korekt, które wchodzą do ewidencji JPK okresu `okres` ('RRRR-MM'):
    ulga na złe długi i jej zwrot (sprzedaż), korekta nabywcy i zmiana przeznaczenia
    (zakup). Puste, gdy żadna korekta nie wypada w tym okresie."""
    sprzedaz, zakup, _ = _korekty_okresu(conn, okres)
    return sprzedaz, zakup


def wyjasnienia_okresu(conn: sqlite3.Connection, okres: str) -> tuple[WyjasnienieKorekty, ...]:
    """Pozycje do wyjaśnienia okresu `okres`: nadwyżki zapłat, korekty na minus i zapłaty z XML o innej dacie.
    Nie zmieniają JPK; skrzynka pokazuje je jako do decyzji."""
    _, _, wyjasnienia = _korekty_okresu(conn, okres)
    return tuple(wyjasnienia)


def _nieodliczony_przy_proporcji(vat: Decimal, proporcja: Decimal) -> Decimal:
    """VAT nieodliczony przy proporcji z art. 90. Zero to brak prawa, 1 to pełne odliczenie (`vat_nieodliczony`
    nie przyjmuje ich jako 'czesciowe')."""
    if proporcja == _ZERO:
        return rv.vat_nieodliczony(vat, "brak")
    if proporcja == _JEDEN:
        return rv.vat_nieodliczony(vat, "pelne")
    return rv.vat_nieodliczony(vat, "czesciowe", proporcja)


# --- Źródło proporcji zakupu częściowego (art. 90 ust. 4 i 8) ---

#: Źródła, które wpisuje się do zakupu sprzed migracji 0407: wszystkie kody z migracji. Zdanie po zapisie mówi, co
#: program z danym źródłem robi: K_45 liczy art90 i szacunek_ust8, pojazd_86a wpisany tą drogą nie ma udziału pojazdu,
#: więc bez wiersza pojazdu idzie do wyjaśnień zamiast do K_45 albo K_44, a prewspółczynnik idzie do wyjaśnień w okresie
#: korekty.
ZRODLA_UZUPELNIANE: tuple[str, ...] = rv.PODSTAWY_CZESCIOWEGO
ZDANIE_BRAKU_ZAKUPOW_BEZ_ZRODLA = "Nie ma zakupów z częściowym odliczeniem bez źródła proporcji."
ZDANIE_WYBORU_ZRODLA = (
    "Źródło wpisz poleceniem `korekty-vat zrodlo uzupelnij --faktura-zakup <numer> --podstawa <źródło>`, gdzie "
    "źródło to art90, szacunek_ust8, pojazd_86a albo prewspolczynnik_86_2a. Kwoty wiersza się nie zmienią."
)


@dataclass(frozen=True)
class ZakupBezZrodla:
    """Zakup z częściowym odliczeniem bez źródła proporcji (wiersz sprzed migracji 0407)."""

    faktura_zakupu_id: int
    dowod: str
    data_zakupu: date
    kwota_vat: Decimal
    proporcja: Decimal


def _procent_tekst(ulamek: Decimal) -> str:
    return format((ulamek * 100).normalize(), "f")


def zakupy_bez_zrodla(conn: sqlite3.Connection) -> tuple[ZakupBezZrodla, ...]:
    """Zakupy z częściowym odliczeniem bez źródła proporcji, także środki trwałe. Pomija pojazdy, bo ich korektę
    liczy się z udziału, a wiersz pojazdu ma źródło od wpisu. Czysty odczyt."""
    wiersze = conn.execute(
        "SELECT r.faktura_zakupu_id, r.data_zakupu, r.proporcja_odliczenia FROM rejestr_vat_zakup r "
        "WHERE r.prawo_do_odliczenia = 'czesciowe' AND r.podstawa_czesciowego IS NULL AND r.anulowany_powod IS NULL "
        "AND r.faktura_zakupu_id NOT IN (SELECT faktura_zakupu_id FROM rejestr_vat_pojazd) "
        "ORDER BY r.data_zakupu, r.faktura_zakupu_id"
    ).fetchall()
    return tuple(
        ZakupBezZrodla(
            faktura_zakupu_id=int(faktura_id),
            dowod=_dowod(conn, "zakup", int(faktura_id)),
            data_zakupu=date.fromisoformat(str(data_zakupu)),
            kwota_vat=rv.netto_i_vat_zakupu_pln(conn, int(faktura_id))[1],
            proporcja=_dec(proporcja),
        )
        for faktura_id, data_zakupu, proporcja in wiersze
    )


def zdania_zakupow_bez_zrodla(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Lista zakupów bez źródła jako zdania: numer faktury w programie, dowód, data, VAT i proporcja."""
    zakupy = zakupy_bez_zrodla(conn)
    if not zakupy:
        return (ZDANIE_BRAKU_ZAKUPOW_BEZ_ZRODLA,)
    return (
        ZDANIE_WYBORU_ZRODLA,
        *(
            f"#{z.faktura_zakupu_id}  {z.dowod}  z {z.data_zakupu.isoformat()}  VAT {z.kwota_vat} zł  "
            f"proporcja {_procent_tekst(z.proporcja)} %"
            for z in zakupy
        ),
    )


def uzupelnij_zrodlo_proporcji(
    conn: sqlite3.Connection, *, faktura_zakupu_id: int, podstawa: str, kontekst: Kontekst
) -> str:
    """Dopisuje źródło proporcji zakupowi z częściowym odliczeniem, który go nie ma (sprzed migracji 0407).
    Zmienia tylko pole źródła: prawo, proporcja i kwoty zostają, a zapis idzie do dziennika zdarzeń. Źródła
    już zapisanego nie zmienia, także na to samo (odmowa w modelu).

    Złożony JPK tego nie blokuje: źródło nie wchodzi do K_40–K_43 wiersza, tylko do korekty rocznej (art. 91 ust. 1)
    w okresie po roku zakupu. Gdy ten okres ma złożony JPK, zdanie to mówi, że złożony plik się nie zmienia, a korekta
    idzie poza programem, tak jak przy każdym wierszu w złożonym pliku."""
    if podstawa not in ZRODLA_UZUPELNIANE:
        raise NieprawidloweDaneError(
            f"Nieznane źródło proporcji {podstawa!r}. Dozwolone: {', '.join(ZRODLA_UZUPELNIANE)}.",
            kod="korekty.zrodlo_nieobslugiwane",
        )
    with operacja(conn, kontekst), transakcja(conn):
        rv.uzupelnij_podstawe_czesciowego(conn, faktura_zakupu_id, podstawa)
        return _zdanie_po_uzupelnieniu(conn, faktura_zakupu_id)


def _zdanie_po_uzupelnieniu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> str:
    """Zdanie o zapisanym źródle, prawdziwe dla każdego źródła: co program z tym wierszem zrobi w korekcie rocznej."""
    wiersz = conn.execute(
        "SELECT r.podstawa_czesciowego, r.data_zakupu, r.srodek_trwaly, r.udzial_pojazdu FROM rejestr_vat_zakup r "
        "WHERE r.faktura_zakupu_id = ? AND r.anulowany_powod IS NULL",
        (faktura_zakupu_id,),
    ).fetchone()
    podstawa, data_zakupu, srodek = str(wiersz[0]), str(wiersz[1]), bool(wiersz[2])
    nieznany_udzial = wiersz[3] == UDZIAL_NIEZNANY
    zdanie = (
        f"Źródło proporcji zakupu #{faktura_zakupu_id} ({_dowod(conn, 'zakup', faktura_zakupu_id)}): "
        f"{rv.OPISY_PODSTAW_CZESCIOWEGO[podstawa]}. Kwoty wiersza się nie zmieniły."
    )
    rok = int(data_zakupu[:4])
    if podstawa == "pojazd_86a" and not srodek:
        if nieznany_udzial:
            return zdanie + (
                " Udziału pojazdu przy tym wierszu nie zapisano, więc korekta roczna art. 91 ust. 1 go nie liczy i "
                "pokazuje w wyjaśnieniach w okresie korekty."
            )
        if conn.execute(
            "SELECT 1 FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
        ).fetchone():
            return zdanie + " Udział pojazdu jest w wierszu pojazdu, więc korekta roczna art. 91 ust. 1 liczy go z tego wiersza."
        return zdanie + (
            " Bez wiersza pojazdu program nie ma kwoty korekty rocznej: zakup trafia do wyjaśnień w pierwszym okresie roku "
            "następnego, z powodem."
        )
    if podstawa == "pojazd_86a" and (nieznany_udzial or wiersz[3] is None):
        return zdanie + (
            " Dla środka trwałego bez zapisanego udziału pojazdu korekta z proporcji nie wchodzi do K_44: pozycja "
            "idzie do wyjaśnień w pierwszym okresie roku po zakupie."
        )
    kwartalny = podatki_profil.jpk_kwartalny(conn, f"{rok + 1:04d}-01", date.min)
    if podstawa == "prewspolczynnik_86_2a":
        if kwartalny is None:
            return zdanie + (
                " Korekty z art. 90c program nie liczy. Z profilu albo kartoteki statusu VAT spółki nie wynika, "
                "czy JPK jest miesięczny czy kwartalny, "
                f"więc nie wiadomo, w którym okresie zakup pojawi się w wyjaśnieniach; {_RADA_METODY_JPK}."
            )
        okres_wyjasnien = f"{rok + 1:04d}-{'03' if kwartalny else '01'}"
        return zdanie + (
            f" Korekty z art. 90c program nie liczy: w okresie korekty rocznej {okres_wyjasnien} zakup pojawi się "
            "w wyjaśnieniach jako pozycja do rozliczenia ręcznie, a po tym okresie nie wraca."
        )
    if srodek:
        zdanie += (
            " Dla środka trwałego korekta idzie w K_44 z danych środka (rok oddania i rodzaj); bez nich zakup "
            "idzie do wyjaśnień."
        )
    if kwartalny is None:
        return zdanie
    okres_korekty = f"{rok + 1:04d}-{'03' if kwartalny else '01'}"
    if rv.jpk_zlozony_od(conn, okres_korekty):
        zdanie += (
            f" Za {okres_korekty} złożono już JPK: korekta roczna za {rok} z tego zakupu nie zmienia złożonego pliku "
            "i idzie poza programem (sprawdź ją uzgodnieniem JPK)."
        )
    return zdanie


def zdanie_pojazdu_vat(conn: sqlite3.Connection, faktura_zakupu_id: int) -> str:
    """Odczyt pojazdu zapisanego przez `wejscie_pojazdu` i jego zmiany (art. 90b): udział VAT, odliczenie i proporcję
    art. 90 z chwili nabycia. Zapisane odliczenie to udział razy proporcja (art. 86a ust. 1 i 3 w związku z art. 90),
    więc proporcję wyciąga się dzieląc odliczenie przez udział. Gdy pojazd zmienił wykorzystanie, zdanie podaje
    udział po zmianie z tej samej proporcji. Ta sama treść w CLI, oknie i na stronie."""
    wiersz = conn.execute(
        "SELECT p.udzial, r.prawo_do_odliczenia, r.proporcja_odliczenia, r.podstawa_czesciowego "
        "FROM rejestr_vat_pojazd p JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = p.faktura_zakupu_id "
        "WHERE p.faktura_zakupu_id = ? AND r.anulowany_powod IS NULL",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Faktura zakupu #{faktura_zakupu_id} nie ma zapisanego pojazdu.", kod="korekty.pojazd_brak"
        )
    udzial, prawo, proporcja, podstawa = wiersz
    udzial_wpisu = _dec(udzial)
    odliczenie = _udzial_prawa(prawo, proporcja)
    proporcja_art90 = odliczenie / udzial_wpisu
    zmiana = conn.execute(
        "SELECT data_zmiany, prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_zmiana_przeznaczenia "
        "WHERE faktura_zakupu_id = ? ORDER BY data_zmiany DESC, id DESC LIMIT 1",
        (faktura_zakupu_id,),
    ).fetchone()
    zdanie = f"Pojazd z faktury zakupu #{faktura_zakupu_id}: udział {_procent_tekst(udzial_wpisu)} % VAT"
    if zmiana is not None:
        odliczenie = _udzial_prawa(zmiana[1], zmiana[2])
        if proporcja_art90 != _ZERO:
            udzial_po = odliczenie / proporcja_art90
            zdanie += f" przy zakupie, od {zmiana[0]} udział {_procent_tekst(udzial_po)} %"
    zdanie += (
        f", odliczenie {_procent_tekst(odliczenie)} % (udział × proporcja art. 90 {_procent_tekst(proporcja_art90)} %)"
    )
    if podstawa is not None:
        zdanie += f", źródło: {rv.OPISY_PODSTAW_CZESCIOWEGO[podstawa]}"
    return zdanie + "."


# --- Korekta roczna proporcji (art. 91 ust. 1) ---

#: Wartość `udzial_pojazdu` wiersza z częściowym prawem sprzed migracji 0452: udziału nie zapisano i nie da się
#: go odtworzyć z proporcji (0,5 może być udziałem pojazdu albo zwykłą proporcją).
UDZIAL_NIEZNANY = "nieznany"


class NieznanyUdzial(NamedTuple):
    """Wiersz, którego korekta roczna nie liczy, tylko wskazuje: z częściowym prawem bez zapisanego udziału pojazdu
    (`KorektyRoczne.nieznane`) albo pojazd po zmianie przeznaczenia, którego proporcja po zmianie nie jest 100 %
    (`KorektyRoczne.zmiany_pojazdu`)."""

    strona: Literal["zakup", "nabycie"]
    wiersz_id: int
    dowod: str
    vat: Decimal


class KorektyRoczne(NamedTuple):
    """Korekta roczna art. 91 ust. 1 za rok: kwota K_45 po id wiersza zakupu, po id nabycia (WNT, IMP) i wiersze
    z nieznanym udziałem pojazdu, do wyjaśnienia przy korekcie. `zmiany_pojazdu` to pojazdy po zmianie przeznaczenia,
    których proporcja po zmianie nie jest 100 % (przy 100 % korekta idzie przez K_44, a wiersz pomija)."""

    zakup: dict[int, Decimal]
    nabycie: dict[int, Decimal]
    nieznane: tuple[NieznanyUdzial, ...]
    zmiany_pojazdu: tuple[NieznanyUdzial, ...] = ()


def _udzial_wiersza(udzial_wpisu: str | None, udzial_wiersza: str | None) -> Decimal | str:
    """Udział pojazdu (art. 86a ust. 1) przy wierszu: z wpisu pojazdu, z zapisanego wyboru pojazd-50, a bez nich
    1 (zwykły zakup). `UDZIAL_NIEZNANY` to wiersz sprzed migracji 0452 bez zapisanego udziału: nie zgadujemy."""
    if udzial_wpisu is not None:
        return Decimal(udzial_wpisu)
    if udzial_wiersza is None:
        return _JEDEN
    if udzial_wiersza == UDZIAL_NIEZNANY:
        return UDZIAL_NIEZNANY
    return Decimal(udzial_wiersza)


def _roznica_roczna(vat: Decimal, proporcja_wstepna: Decimal, udzial: Decimal, proporcja_roku: Decimal) -> Decimal:
    """Art. 91 ust. 1: VAT nieodliczony przy proporcji wstępnej minus VAT nieodliczony przy proporcji roku, obie
    proporcje po udziale pojazdu. `proporcja_wstepna` ma już udział wbudowany (zapisany przy wyborze pojazdu), więc
    tylko proporcję roku mnoży się przez udział. Dodatnia różnica: więcej odliczenia."""
    return _nieodliczony_przy_proporcji(vat, proporcja_wstepna) - _nieodliczony_przy_proporcji(
        vat, udzial * proporcja_roku
    )


def _wiersz_nabycia(conn: sqlite3.Connection, nabycie_id: int, kwoty: dict[str, Decimal]) -> WierszZakupu:
    """Wiersz zakupu JPK dla korekty nabycia WNT albo importu towarów: te same dane identyfikujace co wiersz nabycia."""
    conn.row_factory = sqlite3.Row
    r = conn.execute(
        "SELECT rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod, data_wystawienia "
        "FROM rejestr_vat_nabycie_towarow WHERE id = ?",
        (nabycie_id,),
    ).fetchone()
    return WierszZakupu(
        lp=0,
        nr_dostawcy=r["nr_kontrahenta"],
        nazwa_dostawcy=r["nazwa_kontrahenta"],
        dowod_zakupu=r["dowod"],
        data_zakupu=r["data_wystawienia"],
        data_wplywu=None,
        nr_ksef=None,
        dokument_zakupu=None,
        imp=r["rodzaj"] == "IMP",
        srodek_trwaly=False,
        kwoty=kwoty,
        kod_kraju_tin=r["kod_kraju_tin"],
        znacznik=znacznik_nabycia(r["rodzaj"]),
    )


def _proporcja_roku_zakonczonego(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Proporcja art. 90 zakończonego roku `rok` z jego własnego obrotu (ust. 3 i 4). Bez obrotu odmowa, bo proporcji nie da się
    policzyć."""
    z_prawem, calkowity = _obroty_roku(conn, rok)
    if calkowity <= _ZERO:
        raise NieprawidloweDaneError(
            f"Za {rok} rok nie ma obrotu ogółem, a zakupy z częściowym odliczeniem wymagają proporcji roku "
            "do korekty rocznej (art. 91 ust. 1 ustawy o VAT). Program nie zgaduje proporcji.",
            kod="korekty.brak_obrotu_roku",
        )
    return rv_korekty.proporcja_art90(z_prawem, calkowity)


def korekty_roczne(conn: sqlite3.Connection, rok: int) -> KorektyRoczne:
    """Korekta roczna art. 91 ust. 1 ustawy o VAT za `rok`, z proporcji zakończonego roku (art. 90 ust. 2–6).

    Obejmuje zakupy bez środków trwałych (korekta ust. 2): zakupy z częściowym prawem z proporcji art. 90
    (`art90`, `szacunek_ust8`), wpisy pojazdu (`rejestr_vat_pojazd`, także z prawem pełnym), zakupy z wyborem
    pojazd-50 (import usług, art. 17), WNT i import towarów. Każdy wiersz liczy się po swoim udziale pojazdu
    (art. 86a ust. 1): proporcja roku mnoży się przez ten sam udział, co odliczenie wstępne już zawiera. Zakup
    bez udziału z połową VAT (`pojazd_86a`), z prewspółczynnikiem i bez źródła proporcji nie wchodzi. Wiersz
    bez udziału sprzed migracji 0452 nie dostaje kwoty, tylko trafia do `nieznane`. Wynik: id wiersza → różnica
    ze znakiem (dodatnia: więcej odliczenia, ujemna: mniej). Brak obrotu w roku przy takich wierszach to odmowa,
    bo proporcji nie da się policzyć. Program nie stosuje ust. 1a (pominięcie korekty przy różnicy do 2
    punktów): to wybór podatnika, a pełna korekta zawsze wystarcza."""
    wiersze_zakupu = conn.execute(
        "SELECT r.faktura_zakupu_id, r.prawo_do_odliczenia, r.proporcja_odliczenia, r.udzial_pojazdu, p.udzial "
        "FROM rejestr_vat_zakup r LEFT JOIN rejestr_vat_pojazd p ON p.faktura_zakupu_id = r.faktura_zakupu_id "
        "WHERE r.okres >= ? AND r.okres <= ? AND r.srodek_trwaly = 0 AND r.anulowany_powod IS NULL "
        "AND (p.faktura_zakupu_id IS NOT NULL OR (r.prawo_do_odliczenia = 'czesciowe' "
        "AND (r.udzial_pojazdu IS NOT NULL OR r.podstawa_czesciowego IN ('art90', 'szacunek_ust8')))) "
        "ORDER BY r.faktura_zakupu_id",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchall()
    wiersze_nabycia = conn.execute(
        "SELECT id, dowod, podatek_pln, proporcja_odliczenia, udzial_pojazdu FROM rejestr_vat_nabycie_towarow "
        "WHERE okres >= ? AND okres <= ? AND prawo_do_odliczenia = 'czesciowe' "
        "AND COALESCE(srodek_trwaly, 0) = 0 AND proporcja_odliczenia IS NOT NULL AND wycofane_dnia IS NULL ORDER BY id",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchall()
    if not wiersze_zakupu and not wiersze_nabycia:
        return KorektyRoczne({}, {}, ())
    znane = any(w[4] is not None or w[3] != UDZIAL_NIEZNANY for w in wiersze_zakupu) or any(
        w[4] != UDZIAL_NIEZNANY for w in wiersze_nabycia
    )
    # Proporcja roku potrzebna tylko wierszom o znanym udziale. Same wiersze „nieznany” nie wymagają obrotu.
    proporcja_roku_zakonczonego = _proporcja_roku_zakonczonego(conn, rok) if znane else _ZERO
    zakup: dict[int, Decimal] = {}
    nabycie: dict[int, Decimal] = {}
    nieznane: list[NieznanyUdzial] = []
    zmiany_pojazdu: list[NieznanyUdzial] = []
    for faktura_id, prawo, proporcja_wstepna, udzial_wiersza, udzial_wpisu in wiersze_zakupu:
        vat = rv.netto_i_vat_zakupu_pln(conn, faktura_id)[1]
        ostatnia_zmiana = (
            conn.execute(
                "SELECT prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_zmiana_przeznaczenia "
                "WHERE faktura_zakupu_id = ? ORDER BY data_zmiany DESC, id DESC LIMIT 1",
                (faktura_id,),
            ).fetchone()
            if udzial_wpisu is not None
            else None
        )
        if ostatnia_zmiana is not None:
            # Zmiana wykorzystania zmienia odliczenie pojazdu, a wiersz zakupu niesie odliczenie z chwili wpisu. Korekta
            # roczna z tego wiersza byłaby zła. Wiersz pomija się, gdy proporcja roku i proporcja art. 90 wpisu są równe
            # 1 (wtedy odliczenie z wpisu jest już pełne, a korekta idzie przez K_44). W pozostałych przypadkach idzie do
            # wyjaśnień jak środek trwały.
            if proporcja_roku_zakonczonego != _JEDEN or _udzial_prawa(prawo, proporcja_wstepna) != _JEDEN:
                zmiany_pojazdu.append(
                    NieznanyUdzial("zakup", int(faktura_id), _dowod(conn, "zakup", faktura_id), vat)
                )
            continue
        udzial = _udzial_wiersza(udzial_wpisu, udzial_wiersza)
        if isinstance(udzial, str):
            nieznane.append(NieznanyUdzial("zakup", int(faktura_id), _dowod(conn, "zakup", faktura_id), vat))
            continue
        roznica = _roznica_roczna(vat, _udzial_prawa(prawo, proporcja_wstepna), udzial, proporcja_roku_zakonczonego)
        if roznica != _ZERO:
            zakup[int(faktura_id)] = roznica
    for nabycie_id, dowod, podatek, proporcja_wstepna, udzial_wiersza in wiersze_nabycia:
        vat = _dec(podatek)
        udzial = _udzial_wiersza(None, udzial_wiersza)
        if isinstance(udzial, str):
            nieznane.append(NieznanyUdzial("nabycie", int(nabycie_id), str(dowod), vat))
            continue
        roznica = _roznica_roczna(vat, _dec(proporcja_wstepna), udzial, proporcja_roku_zakonczonego)
        if roznica != _ZERO:
            nabycie[int(nabycie_id)] = roznica
    return KorektyRoczne(zakup, nabycie, tuple(nieznane), tuple(zmiany_pojazdu))


#: Powody wyjaśnień korekty z proporcji (K_44), gdy kwoty nie da się policzyć.
_POWOD_BRAKU_DANYCH_SRODKA = (
    "Brak danych środka do korekty z proporcji: rok oddania i rodzaj (nieruchomość czy nie). Program ich nie "
    "zgaduje. Wpisz je poleceniem `korekty-vat dane-srodka`."
)
#: Najdłuższy okres korekty z proporcji (art. 91 ust. 2: 10 lat dla nieruchomości). Gdy rodzaju środka brak, okres nie jest
#: znany, więc pozycje idą przez cały najdłuższy okres. Uzupełnienie danych zastępuje je wpisem z właściwym okresem.
_NAJDLUZSZY_OKRES_KOREKTY = 10
_POWOD_ZMIANY_PRZEZNACZENIA = (
    "Środek ze zmianą przeznaczenia: korekty z proporcji nie liczy się obok zmiany, bo obie dotyczą tego samego "
    "odliczenia i liczyłyby je dwa razy. Rozlicz ją ręcznie."
)
_POWOD_NIEZNANEGO_UDZIALU_SRODKA = (
    "Środek z częściowym prawem zapisany przed udziałem pojazdu (import usług albo dostawa z art. 17): nie wiadomo, "
    "czy to pojazd-50, więc korekty z proporcji (K_44) nie liczy się. Import usług wybierasz ponownie: rejestr-vat "
    "import-uslug-odliczenie. Dostawy z art. 17 prawo wybiera się przy zapisie, więc tę pozycję rozstrzyga się ręcznie."
)


def _powod_braku_obrotu(rok: int) -> str:
    return (
        f"Za {rok} rok nie ma obrotu ogółem, więc proporcji tego roku nie da się policzyć (art. 90 ust. 3). Program nie "
        "zgaduje tej proporcji: ta część korekty idzie do wyjaśnień, a pozostałe lata liczą się bez zmian."
    )


@dataclass(frozen=True)
class _KorektaSrodkaZaRok:
    """Pozycja korekty z proporcji środka w pierwszym okresie roku, za rok poprzedni (art. 91 ust. 1 i 3). `kwota` to część
    K_44 ze znakiem. Gdy kwoty nie da się policzyć, `powod` idzie do wyjaśnień z `rodzaj`."""

    faktura_id: int
    kwota: Decimal | None
    powod: str | None
    rodzaj: Literal[
        "podstawa_nieznana", "udzial_nieznany", "zmiana_przeznaczenia", "proporcja_roku_nieznana", "srodek_nabycia"
    ] = "podstawa_nieznana"


def _pierwszy_okres_roku(conn: sqlite3.Connection, rok: int) -> str:
    """Okres `RRRR-MM` pierwszego okresu roku `rok` (art. 91 ust. 3): RRRR-01 przy miesięcznym JPK, RRRR-03 przy kwartalnym.
    Bez metody z profilu odmowa, bo program nie wie, w którym okresie wpisać korektę. Ten sam format co `okres` JPK,
    bo `rv.jpk_zlozony_od` i `rv.wysylka_w_drodze_od` przyjmują `RRRR-MM`."""
    kwartalny = podatki_profil.jpk_kwartalny(conn, f"{rok:04d}-01", date.min)
    if kwartalny is None:
        raise NieprawidloweDaneError(
            f"Za {rok} program nie ustala z profilu albo kartoteki statusu VAT spółki, czy podatnik składa JPK "
            "miesięcznie czy kwartalnie. Od tego zależy, "
            "w którym okresie wchodzi korekta z proporcji (K_44) środka trwałego, "
            f"więc {_RADA_METODY_JPK}.",
            kod="korekty.brak_metody_jpk",
        )
    return f"{rok:04d}-03" if kwartalny else f"{rok:04d}-01"


def _roznica_proporcji_za_rok(
    conn: sqlite3.Connection, zakup: sqlite3.Row, udzial: Decimal, rok: int
) -> Decimal | None:
    """Różnica odliczenia za rok `rok` (art. 91 ust. 1) dla środka: odliczenie według proporcji tego roku minus
    odliczenie według proporcji zakupu, z VAT z faktury, w groszach. `udzial` to udział pojazdu (art. 86a ust. 1), a 1
    dla zwykłego środka. Proporcja zakupu ma go już wbudowaną, więc mnoży się tylko proporcję roku (`_roznica_roczna`).
    Dodatnia to więcej podatku naliczonego do korekty. None, gdy za ten rok nie ma obrotu i proporcji nie da się policzyć
    (art. 90 ust. 3)."""
    z_prawem, calkowity = _obroty_roku(conn, rok)
    if calkowity <= _ZERO:
        return None
    proporcja = rv_korekty.proporcja_art90(z_prawem, calkowity)
    vat = _vat_zakupu_pln(conn, zakup, do_roku=rok)
    return _roznica_roczna(
        vat, _udzial_prawa(zakup["prawo_do_odliczenia"], zakup["proporcja_odliczenia"]), udzial, proporcja
    )


def _moze_byc_niezerowa(roznica_za_rok: Callable[[int], Decimal | None], rok: int) -> bool:
    """Czy korekta za `rok` może być różna od zera: różnica proporcji roku względem proporcji zakupu albo brak obrotu tego
    roku (art. 90 ust. 3, wtedy proporcji nie da się policzyć). Gdy obie proporcje są równe, korekta i kwota są zerem, więc
    pozycja do wyjaśnień byłaby szumem. Ta sama reguła dla zakupu, nabycia i każdej pozycji rocznej."""
    roznica = roznica_za_rok(rok)
    return roznica is None or roznica != _ZERO


def _czesc_korekty_za_rok(
    roznica_za_rok: Callable[[int], Decimal | None], rok_y: int, rok: int, lata: int
) -> Decimal | None:
    """Część K_44 za rok `rok` przy okresie `lata` od roku oddania `rok_y` (art. 91 ust. 2): 1/lata różnicy tego roku.
    Ostatni rok okresu dostaje też resztę zaokrągleń wcześniejszych części, więc przy stałej proporcji suma części
    równa się całej różnicy co do grosza. `roznica_za_rok` liczy różnicę jednego roku (zakup albo nabycie tym
    samym wzorem co K_45). None, gdy za ten rok nie da się policzyć proporcji."""
    roznica = roznica_za_rok(rok)
    if roznica is None:
        return None
    czesc = roznica / lata
    if rok < rok_y + lata - 1:
        return _zaokr(czesc)
    reszta = _ZERO
    for poprzedni in range(rok_y, rok):
        roznica_poprzedniego = roznica_za_rok(poprzedni)
        if roznica_poprzedniego is not None:
            czesc_poprzedniego = roznica_poprzedniego / lata
            reszta += czesc_poprzedniego - _zaokr(czesc_poprzedniego)
    return _zaokr(czesc + reszta)


_POWOD_UDZIALU_POJAZDU_BEZ_ZAPISU = (
    "Środek z połową VAT z pojazdu (źródło pojazd_86a) bez zapisanego udziału: nie wiadomo, czy to pojazd-50 (udział 50 %), "
    "więc korekty z proporcji (K_44) nie liczy się. Rozlicz ją ręcznie."
)


def _powod_nieznanego_udzialu(zakup: sqlite3.Row) -> str:
    if zakup["podstawa_czesciowego"] == "pojazd_86a":
        return _POWOD_UDZIALU_POJAZDU_BEZ_ZAPISU
    return _POWOD_NIEZNANEGO_UDZIALU_SRODKA


def _udzial_srodka(conn: sqlite3.Connection, zakup: sqlite3.Row) -> Decimal | str:
    """Udział pojazdu (art. 86a ust. 1) przy środku z częściowym prawem: z wpisu pojazdu (`rejestr_vat_pojazd`), a bez
    niego z wiersza zakupu. Połowa VAT z pojazdu (`pojazd_86a`) bez zapisanego udziału to `UDZIAL_NIEZNANY`: nie wiadomo,
    czy to pojazd-50, więc nie zgadujemy. Zwykły środek bez udziału ma 1."""
    wpis = conn.execute(
        "SELECT udzial FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (zakup["faktura_zakupu_id"],)
    ).fetchone()
    if wpis is not None:
        return Decimal(wpis[0])
    if zakup["udzial_pojazdu"] is None and zakup["podstawa_czesciowego"] == "pojazd_86a":
        return UDZIAL_NIEZNANY
    return _udzial_wiersza(None, zakup["udzial_pojazdu"])


def _po_sprzedazy(conn: sqlite3.Connection, faktura_zakupu_id: int, rok_korygowany: int) -> bool:
    """Czy `rok_korygowany` przypada na rok sprzedaży środka albo później. Wtedy część roczna się nie należy: korekta
    jednorazowa z art. 91 ust. 4 i 5 obejmuje cały pozostały okres (`_zbycia_srodkow_w_okresie`), więc pozycja
    bez kwoty za ten rok byłaby drugim zgłoszeniem tego samego VAT."""
    rok_sprzedazy = _rok_sprzedazy_srodka(conn, faktura_zakupu_id)
    return rok_sprzedazy is not None and rok_korygowany >= rok_sprzedazy


def _rok_sprzedazy_srodka(conn: sqlite3.Connection, faktura_zakupu_id: int) -> int | None:
    """Rok, w którym sprzedano wszystkie środki z tej faktury (ewidencja: sprzedaż `S` albo wkład niepieniężny `N`, który
    też jest odpłatną dostawą), albo None. Likwidacja, kradzież, niedobór i darowizna nie są sprzedażą z art. 91 ust. 4."""
    wiersze = conn.execute(
        "SELECT data_zbycia, przyczyna_zbycia FROM srodek_trwaly WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchall()
    if not wiersze or any(data is None or przyczyna not in ("S", "N") for data, przyczyna in wiersze):
        return None
    return max(int(str(data)[:4]) for data, _ in wiersze)


def _korekta_srodka_w_roku(
    conn: sqlite3.Connection, faktura_zakupu_id: int, rok: int
) -> _KorektaSrodkaZaRok | None:
    """Korekta z proporcji środka wchodząca w pierwszy okres roku `rok`, za rok `rok - 1` (art. 91 ust. 1 i 3). None, gdy
    w tym roku nic nie wchodzi. Wartość do 15 000 zł: jedna kwota po roku oddania. Wyżej: 1/5 albo 1/10 w każdym roku
    okresu od roku oddania (art. 91 ust. 2); po sprzedaży części roczne kończą się na roku przed sprzedażą (ust. 4 i 5).
    Nieznany udział pojazdu, zmiana przeznaczenia i brak danych środka to wyjaśnienie, bez kwoty i bez zera."""
    zakup = _zakup_z_rejestru(conn, faktura_zakupu_id)
    rok_zakupu = int(zakup["data_zakupu"][:4])
    udzial = _udzial_srodka(conn, zakup)
    if isinstance(udzial, str):
        if rok != rok_zakupu + 1:
            return None
        return _KorektaSrodkaZaRok(faktura_zakupu_id, None, _powod_nieznanego_udzialu(zakup), "udzial_nieznany")
    try:
        dane = _dane_srodka(conn, faktura_zakupu_id)
    except NieprawidloweDaneError as blad:
        if blad.kod != "korekty.brak_danych_srodka":
            raise
        # Rodzaj środka nieznany, więc okres korekty nie jest znany: program nie wie, który rok to ostatni z art. 91 ust. 2.
        # Pozycja wchodzi w pierwszy okres każdego roku od roku po zakupie do dziesiątego (najdłuższy okres, 10 lat),
        # gdy różnica za rok poprzedni jest niezerowa albo nie da się jej policzyć. Uzupełnienie danych kończy pozycje.
        if not rok_zakupu < rok <= rok_zakupu + _NAJDLUZSZY_OKRES_KOREKTY:
            return None
        if not _moze_byc_niezerowa(lambda rok_roznicy: _roznica_proporcji_za_rok(conn, zakup, udzial, rok_roznicy), rok - 1):
            return None
        return _KorektaSrodkaZaRok(faktura_zakupu_id, None, _POWOD_BRAKU_DANYCH_SRODKA)
    rok_y = dane.rok_oddania
    if conn.execute(
        "SELECT 1 FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchone() is not None:
        # Zmiana przeznaczenia nie zna kwoty K_44 tego środka, więc pozycja idzie w każdym roku okresu korekty, w którym
        # różnica jest niezerowa albo nieznana. Mały środek (do progu 15 000 zł, ust. 7c) ma jeden rok, duży okres z rodzaju
        # środka, a bez rodzaju najdłuższy (ust. 2).
        maly = _wartosc_poczatkowa(conn, zakup, do_roku=rok - 1) <= rejestr_regul.wartosc(
            rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, date(rok_y, 1, 1)
        )
        okres_pozycji = 1 if maly else _okres_do_pozycji(dane)
        if not rok_y < rok <= rok_y + okres_pozycji:
            return None
        if _po_sprzedazy(conn, faktura_zakupu_id, rok - 1):
            return None
        if not _moze_byc_niezerowa(lambda rok_roznicy: _roznica_proporcji_za_rok(conn, zakup, udzial, rok_roznicy), rok - 1):
            return None
        return _KorektaSrodkaZaRok(faktura_zakupu_id, None, _POWOD_ZMIANY_PRZEZNACZENIA, "zmiana_przeznaczenia")
    rok_korygowany = rok - 1
    if rok_korygowany < rok_y:
        return None
    # Wartość do progu i okresu liczy się z korektami zaksięgowanymi do końca roku korygowanego: korekta z późniejszego roku
    # nie zmienia K_44 za wcześniejszy rok, także gdy JPK za ten rok generuje się ponownie.
    wartosc = _wartosc_poczatkowa(conn, zakup, do_roku=rok_korygowany)
    prog = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, date(rok_y, 1, 1))
    if wartosc <= prog:
        if rok_korygowany != rok_y:
            return None
        roznica = _roznica_proporcji_za_rok(conn, zakup, udzial, rok_y)
        if roznica is None:
            return _KorektaSrodkaZaRok(faktura_zakupu_id, None, _powod_braku_obrotu(rok_y), "proporcja_roku_nieznana")
        return None if roznica == _ZERO else _KorektaSrodkaZaRok(faktura_zakupu_id, roznica, None)
    try:
        lata = _lata_korekty(dane)
    except NieprawidloweDaneError as blad:
        # Brak rodzaju środka albo reguły okresu to brak danych, a nie błąd całego JPK: pozycja do wyjaśnień. Bez rodzaju
        # okres nie jest znany, więc pozycje idą w każdym roku do najdłuższego okresu (ust. 2), jak przy braku danych.
        # Brak reguły okresu przy znanym rodzaju zostaje przy pierwszym roku.
        if dane.nieruchomosc is None:
            if not rok_y < rok <= rok_y + _NAJDLUZSZY_OKRES_KOREKTY:
                return None
            if _po_sprzedazy(conn, faktura_zakupu_id, rok_korygowany):
                return None
            if not _moze_byc_niezerowa(lambda rok_roznicy: _roznica_proporcji_za_rok(conn, zakup, udzial, rok_roznicy), rok_korygowany):
                return None
            return _KorektaSrodkaZaRok(faktura_zakupu_id, None, f"Brak danych do korekty z proporcji: {blad}")
        if rok != rok_y + 1:
            return None
        return _KorektaSrodkaZaRok(faktura_zakupu_id, None, f"Brak danych do korekty z proporcji: {blad}")
    if rok_korygowany > rok_y + lata - 1:
        return None
    rok_sprzedazy = _rok_sprzedazy_srodka(conn, faktura_zakupu_id)
    if rok_sprzedazy is not None and rok_korygowany >= rok_sprzedazy:
        # Rok sprzedaży i cały pozostały okres obejmuje korekta jednorazowa (art. 91 ust. 4 i 5), którą zgłasza
        # `_zbycia_srodkow_w_okresie`. Część roczna obok niej liczyłaby ten sam VAT drugi raz.
        return None
    czesc = _czesc_korekty_za_rok(
        lambda rok_roznicy: _roznica_proporcji_za_rok(conn, zakup, udzial, rok_roznicy), rok_y, rok_korygowany, lata
    )
    if czesc is None:
        return _KorektaSrodkaZaRok(faktura_zakupu_id, None, _powod_braku_obrotu(rok_korygowany), "proporcja_roku_nieznana")
    return None if czesc == _ZERO else _KorektaSrodkaZaRok(faktura_zakupu_id, czesc, None)


def _roznica_nabycia_za_rok(
    conn: sqlite3.Connection, wiersz: sqlite3.Row, udzial: Decimal, rok: int
) -> Decimal | None:
    """Różnica odliczenia za rok `rok` dla środka z nabycia, tym samym wzorem co K_45 (`_roznica_roczna`): udział
    pojazdu mnoży proporcję roku, a proporcja wstępna już go zawiera. None, gdy za ten rok nie ma obrotu."""
    if wiersz["proporcja_odliczenia"] is None:
        raise NieprawidloweDaneError(
            f"Nabycie #{wiersz['id']} z częściowym prawem nie ma zapisanej proporcji, więc korekty z niej nie policzę.",
            kod="korekty.nabycie_brak_proporcji",
        )
    z_prawem, calkowity = _obroty_roku(conn, rok)
    if calkowity <= _ZERO:
        return None
    proporcja_roku = rv_korekty.proporcja_art90(z_prawem, calkowity)
    return _roznica_roczna(
        _dec(wiersz["podatek_pln"]), _dec(wiersz["proporcja_odliczenia"]), udzial, proporcja_roku
    )


def _korekta_srodka_nabycia_w_roku(
    conn: sqlite3.Connection, nabycie_id: int, rok: int
) -> _KorektaSrodkaZaRok | None:
    """Kwota K_44 z proporcji środka z WNT albo importu towarów, wchodząca w pierwszy okres roku `rok`, za rok `rok - 1`
    (art. 91 ust. 1 i 3). Ta sama droga co zakup: kwota rozłożona na lata od roku oddania (ust. 2), a udział pojazdu
    mnoży proporcję roku. Gdy kwoty nie ma (brak danych albo udział nieznany), zwraca None: tę pozycję do wyjaśnień
    daje `_srodki_bez_korekty_k44`, żeby jeden wiersz nie dostał dwóch pozycji."""
    wiersz = _nabycie_srodka(conn, nabycie_id)
    udzial = _udzial_wiersza(None, wiersz["udzial_pojazdu"])
    if isinstance(udzial, str):
        return None
    dane = conn.execute(
        "SELECT rok_oddania, miesiac_oddania, nieruchomosc FROM rejestr_vat_srodek_nabycia WHERE nabycie_id = ?",
        (nabycie_id,),
    ).fetchone()
    if dane is None:
        # Brak danych środka nabycia: rok oddania nie jest znany, więc pozycja idzie w każdym roku od roku po nabyciu,
        # gdy różnica za rok poprzedni jest niezerowa albo nieznana, najdłużej przez 10 lat (ust. 2). Uzupełnienie kończy pozycje.
        rok_nabycia = int(wiersz["okres"][:4])
        if not rok_nabycia < rok <= rok_nabycia + _NAJDLUZSZY_OKRES_KOREKTY:
            return None
        if not _moze_byc_niezerowa(
            lambda rok_roznicy: _roznica_nabycia_za_rok(
                conn, _nabycie_srodka(conn, nabycie_id, do_okresu=f"{rok_roznicy}-12"), udzial, rok_roznicy
            ),
            rok - 1,
        ):
            return None
        return _KorektaSrodkaZaRok(nabycie_id, None, _POWOD_SRODKA_NABYCIA_BEZ_DANYCH, "srodek_nabycia")
    rok_y = int(dane["rok_oddania"])
    rok_korygowany = rok - 1
    if rok_korygowany < rok_y:
        return None
    # Wartość i próg za `rok_korygowany` liczą się z korektami do końca tego roku: późniejsza nota ich nie zmienia.
    wartosc = _wartosc_poczatkowa_nabycia(_nabycie_srodka(conn, nabycie_id, do_okresu=f"{rok_korygowany}-12"))
    prog = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, date(rok_y, 1, 1))
    nieruchomosc = None if dane["nieruchomosc"] is None else bool(dane["nieruchomosc"])
    dane_srodka = DaneSrodkaKorekty(
        rok_oddania=rok_y, miesiac_oddania=dane["miesiac_oddania"], nieruchomosc=nieruchomosc
    )

    def roznica(rok_roznicy: int) -> Decimal | None:
        # Każdy rok liczy się od wartości z korektami do jego końca: lata następne od wartości po nocie, minione bez niej.
        return _roznica_nabycia_za_rok(
            conn, _nabycie_srodka(conn, nabycie_id, do_okresu=f"{rok_roznicy}-12"), udzial, rok_roznicy
        )

    if wartosc <= prog:
        if rok_korygowany != rok_y:
            return None
        roznica_y = roznica(rok_y)
        if roznica_y is None:
            return _KorektaSrodkaZaRok(nabycie_id, None, _powod_braku_obrotu(rok_y), "proporcja_roku_nieznana")
        return None if roznica_y == _ZERO else _KorektaSrodkaZaRok(nabycie_id, roznica_y, None)
    try:
        lata = _lata_korekty(dane_srodka)
    except NieprawidloweDaneError as blad:
        # Bez rodzaju okres nie jest znany: pozycje w każdym roku do najdłuższego okresu, jak dla zakupu (ust. 2).
        if nieruchomosc is None:
            if not rok_y < rok <= rok_y + _NAJDLUZSZY_OKRES_KOREKTY:
                return None
            if not _moze_byc_niezerowa(roznica, rok_korygowany):
                return None
            return _KorektaSrodkaZaRok(nabycie_id, None, f"Brak danych do korekty z proporcji: {blad}")
        if rok != rok_y + 1:
            return None
        return _KorektaSrodkaZaRok(nabycie_id, None, f"Brak danych do korekty z proporcji: {blad}")
    if rok_korygowany > rok_y + lata - 1:
        return None
    czesc = _czesc_korekty_za_rok(roznica, rok_y, rok_korygowany, lata)
    if czesc is None:
        return _KorektaSrodkaZaRok(nabycie_id, None, _powod_braku_obrotu(rok_korygowany), "proporcja_roku_nieznana")
    return None if czesc == _ZERO else _KorektaSrodkaZaRok(nabycie_id, czesc, None)


def _nabycia_srodkow(conn: sqlite3.Connection) -> list[int]:
    """Id nabycć WNT albo importu towarów, które są środkami trwałymi z częściowym prawem i nie są wycofane."""
    return [
        int(r[0])
        for r in conn.execute(
            "SELECT id FROM rejestr_vat_nabycie_towarow WHERE srodek_trwaly = 1 AND koryguje_id IS NULL "
            "AND prawo_do_odliczenia = 'czesciowe' AND wycofane_dnia IS NULL ORDER BY id"
        ).fetchall()
    ]


def _korekta_w_srodku_oryginalu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    """Czy ta faktura jest korektą (KOR, KOR_ROZ), której oryginał jest środkiem w programie: wskazuje w XML numer KSeF
    faktury z czynnym wierszem rejestru i `srodek_trwaly = 1`. Taka korekta nie jest osobnym kandydatem K_44, bo jej kwoty
    wchodzą do wartości i VAT oryginału (`korekty_srodka_w_zlotych`). Korekta bez takiego oryginału zostaje kandydatem:
    inaczej jej VAT zniknąłby z K_44 bez pozycji do wyjaśnień. Korekta bez XML (`ZakupXmlError`) też zostaje, a odmowa
    przychodzi później, przy liczeniu wartości."""
    rodzaj = conn.execute(
        "SELECT rodzaj_faktury FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()[0]
    if rodzaj not in ("KOR", "KOR_ROZ"):
        return False
    # Korekta bez pliku XML nie wskazuje swojego oryginału. `korygowane_zakupu_z_xml` daje wtedy pustą listę, więc bez tej
    # kontroli korekta cicho wypadłaby z K_44 albo wróciłaby do wartości sprzed korekty. Odmowa idzie z
    # `faktury.zakup_bez_xml`, jak przy innych odczytach XML zakupu.
    numery = faktury_odtworz.korygowane_zakupu_z_xml(conn, faktura_zakupu_id)
    if not numery:
        sciezka = conn.execute(
            "SELECT sciezka_xml FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()[0]
        if not sciezka or not Path(sciezka).is_file():
            numer = conn.execute("SELECT numer_faktury FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()[0]
            raise faktury_odtworz.ZakupXmlError(
                f"Korekta środka id={faktura_zakupu_id} (numer {numer}) nie ma pliku XML, więc nie wiadomo, który środek "
                "koryguje. Pobierz XML tej korekty z KSeF.",
                kod="faktury.zakup_bez_xml",
            )
        return False
    for nr_ksef in numery:
        if nr_ksef is None:
            continue
        oryginal = conn.execute(
            "SELECT 1 FROM faktura_zakupu f JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = f.id "
            "WHERE f.nr_ksef = ? AND r.srodek_trwaly = 1 AND r.anulowany_powod IS NULL",
            (nr_ksef,),
        ).fetchone()
        if oryginal is not None:
            return True
    return False


def _korekty_proporcji_srodkow(
    conn: sqlite3.Connection, okres: str, wyjasnienia: list[WyjasnienieKorekty]
) -> list[tuple[str, int, Decimal]]:
    """K_44 z proporcji dla środków trwałych z częściowym odliczeniem (zakup i nabycie WNT albo importu towarów), w okresie
    `okres` (pierwszy okres roku, art. 91 ust. 3). Zwraca trójki (strona, id wiersza, kwota ze znakiem). Pozycje do
    wyjaśnień dla tego samego roku dopisuje do `wyjasnienia`. Samochód używany także poza działalnością (art. 86a ust. 1) to środek z
    korektą z proporcji z art. 91 ust. 1 i 2, a nie z art. 90b (ten dotyczy zmiany wykorzystania). Wchodzi tu, gdy ma źródło
    art90, szacunek_ust8 albo pojazd_86a, albo wpis pojazdu z prawem częściowym, pełnym albo `brak`. Wpis z `brak` to proporcja roku 0 %: korekta na plus się należy, a wiersz bez wpisu
    z `brak` to zakup bez prawa, którego korekta nie dotyczy. Prewspółczynnik (art. 86 ust. 2a)
    nie wchodzi: idzie do wyjaśnień w `_podstawy_nieznane_k45`. Korekta roczna K_45 (`korekty_roczne`) bierze wyłącznie
    `srodek_trwaly = 0`, a ta funkcja wyłącznie `srodek_trwaly = 1`, więc jeden zakup nie wchodzi obiema drogami."""
    if okres[5:7] not in ("01", "03"):
        return []
    rok = int(okres[:4])
    kandydaci = [
        int(r[0])
        for r in conn.execute(
            "SELECT r.faktura_zakupu_id FROM rejestr_vat_zakup r "
            "LEFT JOIN rejestr_vat_pojazd p ON p.faktura_zakupu_id = r.faktura_zakupu_id "
            "WHERE r.srodek_trwaly = 1 AND r.anulowany_powod IS NULL AND ("
            "(r.prawo_do_odliczenia = 'czesciowe' AND r.podstawa_czesciowego IN ('art90', 'szacunek_ust8', 'pojazd_86a')) "
            "OR (p.faktura_zakupu_id IS NOT NULL AND r.prawo_do_odliczenia IN ('czesciowe', 'pelne', 'brak'))) "
            "ORDER BY r.faktura_zakupu_id"
        ).fetchall()
        if not _korekta_w_srodku_oryginalu(conn, int(r[0]))
    ]
    korekty_zakupu = [k for k in (_korekta_srodka_w_roku(conn, faktura_id, rok) for faktura_id in kandydaci) if k is not None]
    korekty_nabycia = [
        k
        for k in (_korekta_srodka_nabycia_w_roku(conn, nabycie_id, rok) for nabycie_id in _nabycia_srodkow(conn))
        if k is not None
    ]
    if not korekty_zakupu and not korekty_nabycia:
        return []
    if okres != _pierwszy_okres_roku(conn, rok):
        return []
    wynik: list[tuple[str, int, Decimal]] = []
    for korekta in korekty_zakupu:
        if korekta.powod is not None:
            wyjasnienia.append(
                WyjasnienieKorekty(
                    okres=okres,
                    rodzaj=korekta.rodzaj,
                    strona="zakup",
                    faktura_id=korekta.faktura_id,
                    dowod=_dowod(conn, "zakup", korekta.faktura_id),
                    kwota=_vat_faktury_pln(conn, korekta.faktura_id, do_roku=rok - 1),
                    powod=korekta.powod,
                )
            )
        if korekta.kwota is not None:
            wynik.append(("zakup", korekta.faktura_id, korekta.kwota))
    for korekta in korekty_nabycia:
        if korekta.powod is not None:
            wiersz = _nabycie_srodka(conn, korekta.faktura_id)
            wyjasnienia.append(
                WyjasnienieKorekty(
                    okres=okres,
                    rodzaj=korekta.rodzaj,
                    strona="nabycie",
                    faktura_id=korekta.faktura_id,
                    dowod=str(wiersz["dowod"]),
                    kwota=_dec(wiersz["podatek_pln"]),
                    powod=korekta.powod,
                )
            )
        if korekta.kwota is not None:
            wynik.append(("nabycie", korekta.faktura_id, korekta.kwota))
    return wynik


def _wyjasnienie_udzialu(okres: str, nieznany: NieznanyUdzial) -> WyjasnienieKorekty:
    """Pozycja przy korekcie rocznej dla wiersza bez udziału pojazdu. Program nie zgaduje, czy to pojazd-50."""
    if nieznany.strona == "nabycie":
        powod = (
            "Nabycie z częściowym prawem zapisane przed udziałem pojazdu: nie wiadomo, czy to pojazd-50 (udział 50 %), "
            "czy zwykła proporcja, więc korekty rocznej nie liczy się. Wybierz prawo ponownie: rejestr-vat nabycie-odliczenie "
            f"--id {nieznany.wiersz_id} --odliczenie pojazd-50|proporcja-art90 (zapisze się udział)."
        )
    else:
        powod = (
            "Zakup z częściowym prawem zapisany przed udziałem pojazdu (import usług albo dostawa z art. 17): nie wiadomo, "
            "czy to pojazd-50, więc korekty rocznej nie liczy się. Import usług wybierasz ponownie: rejestr-vat "
            "import-uslug-odliczenie. Dostawy z art. 17 prawo wybiera się przy zapisie, więc tę pozycję rozstrzyga się ręcznie."
        )
    return WyjasnienieKorekty(
        okres=okres,
        rodzaj="udzial_nieznany",
        strona=nieznany.strona,
        faktura_id=nieznany.wiersz_id,
        dowod=nieznany.dowod,
        kwota=nieznany.vat,
        powod=powod,
    )


def _wyjasnienie_zmiany_pojazdu(okres: str, zmiana: NieznanyUdzial) -> WyjasnienieKorekty:
    """Pozycja przy korekcie rocznej dla pojazdu po zmianie przeznaczenia, którego proporcja nie jest 100 %: tak jak
    dla środka trwałego, bo korekta z proporcji i zmiana dotyczą tego samego odliczenia."""
    return WyjasnienieKorekty(
        okres=okres,
        rodzaj="zmiana_przeznaczenia",
        strona=zmiana.strona,
        faktura_id=zmiana.wiersz_id,
        dowod=zmiana.dowod,
        kwota=zmiana.vat,
        powod=_POWOD_ZMIANY_PRZEZNACZENIA,
    )


def _korekty_roczne_okresu(conn: sqlite3.Connection, okres: str) -> KorektyRoczne:
    """Korekty roczne (K_45) wchodzące w `okres`: pierwszy okres roku następnego (art. 91 ust. 3). Podatnik
    miesięczny składa go w styczniu, kwartalny w deklaracji za pierwszy kwartał (marzec). Bez metody JPK z profilu
    przy niezerowej korekcie odmowa, bo program nie wie, który okres wybrać."""
    pusta = KorektyRoczne({}, {}, ())
    if okres[5:7] not in ("01", "03"):
        return pusta
    rok = int(okres[:4]) - 1
    kwoty = korekty_roczne(conn, rok)
    if not (kwoty.zakup or kwoty.nabycie or kwoty.nieznane or kwoty.zmiany_pojazdu):
        return pusta
    kwartalny = podatki_profil.jpk_kwartalny(conn, f"{rok + 1:04d}-01", date.min)
    if kwartalny is None:
        raise NieprawidloweDaneError(
            f"Za {rok + 1} program nie ustala z profilu albo kartoteki statusu VAT spółki, czy podatnik składa JPK "
            "miesięcznie czy kwartalnie. "
            "Od tego zależy, w którym okresie wchodzi korekta roczna art. 91 ust. 1 (K_45), "
            f"więc {_RADA_METODY_JPK}.",
            kod="korekty.brak_metody_jpk",
        )
    pierwszy = "03" if kwartalny else "01"
    return kwoty if okres[5:7] == pierwszy else pusta


def _korekty_okresu(
    conn: sqlite3.Connection, okres: str
) -> tuple[tuple[WierszSprzedazy, ...], tuple[WierszZakupu, ...], list[WyjasnienieKorekty]]:
    wyjasnienia: list[WyjasnienieKorekty] = []
    zakup: list[WierszZakupu] = _zakup_zle_dlugi(conn, okres, wyjasnienia)
    conn.row_factory = sqlite3.Row
    for faktura_zakupu_id in _faktury_ze_zmianami(conn):
        for okres_k44, kwota in korekty_zmiany_przeznaczenia(conn, faktura_zakupu_id, okres).items():
            if okres_k44 == okres:
                r = conn.execute(
                    "SELECT * FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
                    (faktura_zakupu_id,),
                ).fetchone()
                zakup.append(_wiersz_zakupu(r, {"k_44": kwota}))
    roczne = _korekty_roczne_okresu(conn, okres)
    for faktura_zakupu_id, kwota in roczne.zakup.items():
        r = conn.execute(
            "SELECT * FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL", (faktura_zakupu_id,)
        ).fetchone()
        zakup.append(_wiersz_zakupu(r, {"k_45": kwota}))
    for nabycie_id, kwota in roczne.nabycie.items():
        zakup.append(_wiersz_nabycia(conn, nabycie_id, {"k_45": kwota}))
    for nieznany in roczne.nieznane:
        wyjasnienia.append(_wyjasnienie_udzialu(okres, nieznany))
    for zmiana in roczne.zmiany_pojazdu:
        wyjasnienia.append(_wyjasnienie_zmiany_pojazdu(okres, zmiana))
    for strona, id_wiersza, kwota in _korekty_proporcji_srodkow(conn, okres, wyjasnienia):
        if strona == "nabycie":
            zakup.append(_wiersz_nabycia(conn, id_wiersza, {"k_44": kwota}))
            continue
        r = conn.execute(
            "SELECT * FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL", (id_wiersza,)
        ).fetchone()
        zakup.append(_wiersz_zakupu(r, {"k_44": kwota}))
    _podstawy_nieznane_k45(conn, okres, wyjasnienia)
    _srodki_bez_korekty_k44(conn, okres, wyjasnienia)
    _zbycia_srodkow_w_okresie(conn, okres, wyjasnienia)
    sprzedaz = _sprzedaz_zle_dlugi(conn, okres, wyjasnienia)
    return tuple(sprzedaz), tuple(zakup), wyjasnienia


def czy_korekty_zle_dlugi_w_okresie(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy okres ma wiersz korekty z art. 89a (zwrot ulgi po zapłacie) albo art. 89b (K_46, K_47 nabywcy).

    Zawieszenie (art. 99 ust. 7b pkt 5) pyta o to, bo te wiersze nie mają wpisu w tabeli okresu: liczy się dynamicznie
    z dat i zapłat. Używa tych samych funkcji co JPK, a wyjaśnień nie zbiera."""
    wyjasnienia: list[WyjasnienieKorekty] = []
    zakup = _zakup_zle_dlugi(conn, okres, wyjasnienia)
    sprzedaz = _sprzedaz_zle_dlugi(conn, okres, wyjasnienia)
    return bool(zakup) or bool(sprzedaz)


def _podstawy_nieznane_k45(conn: sqlite3.Connection, okres: str, wyjasnienia: list[WyjasnienieKorekty]) -> None:
    """Zakupy z częściowym odliczeniem bez źródła proporcji (sprzed migracji 0407), z prewspółczynnikiem z art. 86 ust. 2a
    i z źródłem `pojazd_86a` bez wiersza pojazdu (zakup bez środka trwałego). Nie wchodzą do K_45 ani do K_44 z proporcji,
    bo program nie zna ich kwoty korekty (art. 90c, art. 91 ust. 1 i 2): idą do wyjaśnień w pierwszym okresie roku
    następnego po roku zakupu, z powodem. Bez profilu z metodą JPK odmowa, bo nie wiadomo, który to okres."""
    if okres[5:7] not in ("01", "03"):
        return
    rok = int(okres[:4]) - 1
    wiersze = conn.execute(
        "SELECT r.faktura_zakupu_id, r.podstawa_czesciowego FROM rejestr_vat_zakup r "
        "WHERE r.okres >= ? AND r.okres <= ? AND r.anulowany_powod IS NULL AND r.prawo_do_odliczenia = 'czesciowe' "
        "AND (r.podstawa_czesciowego IS NULL OR r.podstawa_czesciowego = 'prewspolczynnik_86_2a' "
        "OR (r.podstawa_czesciowego = 'pojazd_86a' AND r.srodek_trwaly = 0 AND r.udzial_pojazdu IS NULL)) "
        # Zakup bez środka trwałego z nieznanym udziałem pojazdu zgłasza już korekta roczna (`udzial_nieznany`).
        # Środków ona nie czyta, więc te zostają tutaj.
        "AND NOT (r.srodek_trwaly = 0 AND COALESCE(r.udzial_pojazdu, '') = 'nieznany') "
        # Wpis pojazdu liczy się osobno: K_45 dla zakupu bez środka, K_44 dla środka (`_korekty_proporcji_srodkow`).
        "AND r.faktura_zakupu_id NOT IN (SELECT faktura_zakupu_id FROM rejestr_vat_pojazd) "
        "ORDER BY r.faktura_zakupu_id",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchall()
    if not wiersze:
        return
    kwartalny = podatki_profil.jpk_kwartalny(conn, f"{rok + 1:04d}-01", date.min)
    if kwartalny is None:
        raise NieprawidloweDaneError(
            f"Za {rok + 1} program nie ustala z profilu albo kartoteki statusu VAT spółki, czy podatnik składa JPK "
            "miesięcznie czy kwartalnie. Od tego zależy, w którym okresie zakup "
            "z częściowym odliczeniem idzie do wyjaśnień, "
            f"więc {_RADA_METODY_JPK}.",
            kod="korekty.brak_metody_jpk",
        )
    if okres[5:7] != ("03" if kwartalny else "01"):
        return
    for faktura_id, podstawa in wiersze:
        faktura_id = int(faktura_id)
        rodzaj: RodzajWyjasnienia = "podstawa_nieznana"
        if podstawa is None:
            powod = (
                "Brak źródła proporcji przy częściowym odliczeniu: korekta nie jest policzona. "
                f"Wpisz źródło poleceniem `korekty-vat zrodlo uzupelnij --faktura-zakup {faktura_id} --podstawa ŹRÓDŁO`, "
                "gdzie źródło to art90, szacunek_ust8, pojazd_86a albo prewspolczynnik_86_2a; "
                "lista zakupów bez źródła: `korekty-vat zrodlo lista`."
            )
        elif podstawa == "pojazd_86a":
            rodzaj = "pojazd_86a_bez_wiersza"
            powod = (
                "Zakup z połową VAT z art. 86a ust. 1 bez wiersza pojazdu: program nie ma udziału pojazdu do obliczenia "
                "korekty, więc K_45 i K_44 tego zakupu nie zawierają kwoty. Sprawdź, czy wykorzystanie pojazdu w roku "
                "zakupu się nie zmieniło (art. 90b), i rozlicz korektę ręcznie."
            )
        else:
            powod = (
                "Prewspółczynnik z art. 86 ust. 2a: korekty z art. 90c program nie liczy, rozlicz ją ręcznie."
            )
        wyjasnienia.append(
            WyjasnienieKorekty(
                okres=okres,
                rodzaj=rodzaj,
                strona="zakup",
                faktura_id=faktura_id,
                dowod=_dowod(conn, "zakup", faktura_id),
                kwota=_vat_faktury_pln(conn, faktura_id, do_roku=int(okres[:4])),
                powod=powod,
            )
        )


_POWOD_SRODKA_NABYCIA = (
    "Środek trwały z WNT albo importu towarów z częściowym prawem z nieznanym udziałem pojazdu: korekty z proporcji "
    "(art. 91 ust. 1 i 2) program nie liczy i nie zgaduje kwoty. Rozlicz ją ręcznie w K_44 za każdy rok okresu korekty."
)
_POWOD_SRODKA_NABYCIA_BEZ_DANYCH = (
    "Środek trwały z WNT albo importu towarów z częściowym prawem bez danych środka: korekty z proporcji (art. 91 ust. 1 "
    "i 2) program nie liczy i nie zgaduje kwoty. Rok oddania i rodzaj wpisz poleceniem `korekty-vat dane-srodka-nabycia`."
)


_POWOD_ZBYCIA_W_OKRESIE_KOREKTY = (
    "Środek trwały zbyty albo sprzedany w okresie korekty. Po sprzedaży (także aporcie) środka o wartości początkowej "
    "powyżej 15 000 zł korekta za rok sprzedaży i cały pozostały okres jest jednorazowa, w deklaracji za okres sprzedaży "
    "(art. 91 ust. 4 i 5 ustawy o VAT): program jej nie liczy, rozlicz ją ręcznie. Od roku sprzedaży wszystkich środków "
    "z faktury program nie nalicza części rocznych, a przy innej przyczynie zbycia nalicza je jak dotąd: sprawdź, czy tak "
    "ma być."
)


def _zbycie_w_oknie_korekty(conn: sqlite3.Connection, faktura_zakupu_id: int, dzien_zbycia: date) -> bool:
    """Czy zbycie wchodzi w okres korekty środka (art. 91 ust. 4 i 5 ustawy o VAT). Zbycie po końcu okresu korekty, czyli
    po 5 albo 10 latach od roku oddania, nie daje korekty, bo ona już się skończyła. Środek do 15 000 zł nie ma okresu
    rozłożonego (art. 91 ust. 2 wyłącza go z korekty z ust. 2), a jego zmiana wykorzystania liczy się w roku oddania
    i następnym (art. 91 ust. 7c), więc zbycie po roku oddania nie daje pozycji. Gdy danych środka nie da się odczytać,
    pozycja zostaje: nie wiadomo, czy zbycie jest w oknie, a program nie zgaduje."""
    try:
        dane = _dane_srodka(conn, faktura_zakupu_id)
        # Próg z korektami do roku oddania, tak samo jak przy zapisie: korekta z roku zbycia nie zmienia okna.
        maly = _czy_maly_do_roku(conn, _zakup_z_rejestru(conn, faktura_zakupu_id), dane.rok_oddania)
        ostatni_rok = dane.rok_oddania if maly else dane.rok_oddania + _lata_korekty(dane) - 1
    except NieprawidloweDaneError:
        return True
    return dzien_zbycia.year <= ostatni_rok


def _zbycia_srodkow_w_okresie(conn: sqlite3.Connection, okres: str, wyjasnienia: list[WyjasnienieKorekty]) -> None:
    """Środki trwałe z częściowym odliczeniem (i samochody z wpisem pojazdu także przy pełnym) zbyte w tym okresie, gdy
    zbycie wypada w oknie korekty (art. 91 ust. 4 i 5).
    Ewidencja (`srodek_trwaly.data_zbycia`) zna datę zbycia, ale korekty jednorazowej program nie liczy, więc zbycie idzie
    do wyjaśnień w miesiącu zbycia, bez kwoty. Dotyczy zakupu, który ma wpis środka (`faktura_zakupu_id`)."""
    wiersze = conn.execute(
        "SELECT s.faktura_zakupu_id, s.data_przyjecia, s.data_zbycia FROM srodek_trwaly s "
        "JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = s.faktura_zakupu_id AND r.anulowany_powod IS NULL "
        "WHERE s.data_zbycia IS NOT NULL "
        "AND (r.prawo_do_odliczenia = 'czesciowe' OR (r.prawo_do_odliczenia IN ('pelne', 'brak') "
        "AND r.faktura_zakupu_id IN (SELECT faktura_zakupu_id FROM rejestr_vat_pojazd))) ORDER BY s.faktura_zakupu_id"
    ).fetchall()
    for faktura_id, data_przyjecia, data_zbycia in wiersze:
        faktura_id = int(faktura_id)
        dzien_zbycia = date.fromisoformat(str(data_zbycia)[:10])
        # Zbycie przed rokiem przyjęcia nie wchodzi w okres korekty tego środka (art. 91 ust. 2).
        if dzien_zbycia < date.fromisoformat(str(data_przyjecia)[:10]):
            continue
        # Korekta zbycia idzie w deklaracji okresu rozliczeniowego zbycia, a przy JPK kwartalnym w kwartale (luty trafia
        # do marca). Porównanie miesiąca zbycia z okresem zgubiłoby takie zbycie.
        if _okres_rozliczeniowy(conn, dzien_zbycia) != okres:
            continue
        if not _zbycie_w_oknie_korekty(conn, faktura_id, dzien_zbycia):
            continue
        wyjasnienia.append(
            WyjasnienieKorekty(
                okres=okres,
                rodzaj="zbycie_w_okresie_korekty",
                strona="zakup",
                faktura_id=faktura_id,
                dowod=_dowod(conn, "zakup", faktura_id),
                kwota=_vat_faktury_pln(conn, faktura_id, do_roku=int(okres[:4])),
                powod=_POWOD_ZBYCIA_W_OKRESIE_KOREKTY,
            )
        )


def _srodki_bez_korekty_k44(conn: sqlite3.Connection, okres: str, wyjasnienia: list[WyjasnienieKorekty]) -> None:
    """Środki trwałe z WNT albo importu towarów z częściowym prawem i nieznanym udziałem pojazdu, których korekty z proporcji
    (K_44) program nie liczy, bo nie zna kwoty. Idą do wyjaśnień w pierwszym okresie roku następnego po roku nabycia (art. 91
    ust. 3), tak samo jak zakup z nieznanym udziałem. Brak danych środka nabycia obsługuje `_korekta_srodka_nabycia_w_roku` w każdym
    roku okresu, a środki z faktur zakupu, także samochody, `_korekty_proporcji_srodkow`."""
    if okres[5:7] not in ("01", "03"):
        return
    rok = int(okres[:4]) - 1
    nabycia = conn.execute(
        "SELECT n.id FROM rejestr_vat_nabycie_towarow n "
        "WHERE n.okres >= ? AND n.okres <= ? AND n.srodek_trwaly = 1 AND n.prawo_do_odliczenia = 'czesciowe' "
        "AND n.wycofane_dnia IS NULL AND n.koryguje_id IS NULL AND n.udzial_pojazdu = 'nieznany' ORDER BY n.id",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchall()
    if not nabycia:
        return
    kwartalny = podatki_profil.jpk_kwartalny(conn, f"{rok + 1:04d}-01", date.min)
    if kwartalny is None:
        raise NieprawidloweDaneError(
            f"Za {rok + 1} program nie ustala z profilu albo kartoteki statusu VAT spółki, czy podatnik składa JPK "
            "miesięcznie czy kwartalnie. Od tego zależy, w którym okresie środek "
            "z częściowym odliczeniem idzie do wyjaśnień, "
            f"więc {_RADA_METODY_JPK}.",
            kod="korekty.brak_metody_jpk",
        )
    if okres[5:7] != ("03" if kwartalny else "01"):
        return
    for (nabycie_id,) in nabycia:
        nabycie_id = int(nabycie_id)
        # Kwota z korektami nabycia do końca roku, za który jest korekta, jak przy K_44. Nota zwracająca cały VAT nie
        # zostaje w wyjaśnieniu z kwotą zero, a nota z późniejszego roku nie zmienia tej pozycji.
        podatek = _dec(_nabycie_srodka(conn, nabycie_id, do_okresu=f"{rok:04d}-12")["podatek_pln"])
        if podatek == _ZERO:
            continue
        dowod = conn.execute("SELECT dowod FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,)).fetchone()[0]
        wyjasnienia.append(
            WyjasnienieKorekty(
                okres=okres,
                rodzaj="srodek_nabycia",
                strona="nabycie",
                faktura_id=nabycie_id,
                dowod=str(dowod),
                kwota=_dec(podatek),
                powod=_POWOD_SRODKA_NABYCIA,
            )
        )


def _faktury_ze_zmianami(conn: sqlite3.Connection) -> list[int]:
    return [
        int(r[0])
        for r in conn.execute(
            "SELECT DISTINCT faktura_zakupu_id FROM rejestr_vat_zmiana_przeznaczenia "
            "ORDER BY faktura_zakupu_id"
        ).fetchall()
    ]
