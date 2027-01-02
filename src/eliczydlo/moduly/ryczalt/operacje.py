"""Operacje modułu ryczałt. Składa je ze zbiorczych plików `operacje_<temat>.py`, bez skanowania katalogu."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ryczalt import usluga
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu, RodzajZapisu
from eliczydlo.moduly.ryczalt.dane_odczyt import Ewidencja, PokazEwidencje, WierszEwidencji
from eliczydlo.moduly.ryczalt.operacje_ewidencja import OPERACJE_EWIDENCJI, OperacjaEwidencji
from eliczydlo.moduly.ryczalt.operacje_odliczenia import OPERACJE_ODLICZENIA, OperacjaOdliczen
from eliczydlo.moduly.ryczalt.operacje_poprawki import (
    OPERACJE_POPRAWKI,
    OperacjaNabywcy,
    OperacjaPoprawy,
    OperacjaZmniejszenia,
)
from eliczydlo.moduly.ryczalt.operacje_reguly import OPERACJE_REGULY, OperacjaRegul
from eliczydlo.moduly.ryczalt.operacje_roznice import OPERACJE_ROZNICY, OperacjaRoznicy, OperacjaZbycia
from eliczydlo.moduly.ryczalt.operacje_ustalenia import OPERACJE_USTALENIA, OperacjaUstalen
from eliczydlo.moduly.ryczalt.operacje_sankcja import OPERACJE_SANKCJA, OperacjaSankcji
from eliczydlo.moduly.ryczalt.operacje_nowi import OPERACJE_NOWI, OperacjaNowych
from eliczydlo.moduly.ryczalt.operacje_zagranica import OPERACJE_ZAGRANICA, OperacjaZagranicy
from eliczydlo.moduly.ryczalt.operacje_zamkniecie import OPERACJE_ZAMKNIECIA, OperacjaZamkniecia
from eliczydlo.moduly.ryczalt.operacje_jpk_ewp import OPERACJE_JPK_EWP, OperacjaJpkEwp
from eliczydlo.moduly.ryczalt.operacje_karty import OPERACJE_KARTY, OperacjaKarty
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikLista,
)

_NAZWY_ZRODLA = (
    (ZrodloPrzychodu.DZIALALNOSC, "Działalność"),
    (ZrodloPrzychodu.NAJEM_PRYWATNY, "Najem prywatny"),
)
_NAZWY_PUNKTU = (
    (Punkt.P1, "Punkt 1"),
    (Punkt.P1B, "Punkt 1b"),
    (Punkt.P2, "Punkt 2"),
    (Punkt.P2A, "Punkt 2a"),
    (Punkt.P2B, "Punkt 2b"),
    (Punkt.P3, "Punkt 3"),
    (Punkt.P4, "Punkt 4"),
    (Punkt.P5, "Punkt 5"),
    (Punkt.P6, "Punkt 6"),
    (Punkt.P7, "Punkt 7"),
    (Punkt.P8, "Punkt 8"),
    (Punkt.ZBYCIE_PRAW, "Zbycie praw"),
)
_NAZWY_RODZAJU = (
    (RodzajWpisu.PRZYCHOD, "Przychód"),
    (RodzajWpisu.ZMNIEJSZENIE, "Zmniejszenie"),
    (RodzajWpisu.ROZNICA_KURSOWA, "Różnica kursowa"),
    (RodzajWpisu.ZBYCIE, "Zbycie"),
)


def _blokada_korekty(w: WierszEwidencji) -> str:
    if w.rodzaj_zapisu is RodzajZapisu.STORNO:
        return "To jest storno."
    if w.wycofany:
        return "Ten wpis jest już wycofany."
    return ""


def _blokada_nabywcy(w: WierszEwidencji) -> str:
    blokada = _blokada_korekty(w)
    if blokada:
        return blokada
    if w.kontrahent_numer is not None or w.bez_kontrahenta is not None:
        return "Nabywca jest już wpisany."
    return ""


type OperacjaOdczytu = Operacja[PokazEwidencje, Ewidencja, WierszEwidencji, Never]

OPERACJE_ODCZYTU: tuple[OperacjaOdczytu, ...] = (
    Operacja(
        klucz="ryczalt.ewidencja",
        nazwa="Ewidencja przychodów",
        opis="Wpisy ewidencji ryczałtu w okresie z częściami stawek, sumą i stanem zmniejszeń.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazEwidencje,
        wykonaj=usluga.ewidencja,
        pola=(
            PoleWejscia(
                "okres",
                "Okres",
                podpowiedz="Miesiąc RRRR-MM, rok RRRR albo zakres dat RRRR-MM-DD..RRRR-MM-DD.",
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("data_uzyskania", "Data uzyskania"),
                KolumnaWyniku("numer_dowodu", "Numer dowodu"),
                KolumnaWyniku("nabywca", "Nabywca"),
                KolumnaWyniku("stawki", "Stawka"),
                KolumnaWyniku("rodzaj_wpisu", "Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku("kwota", "Kwota"),
            ),
            pusto="Nie ma wpisów w tym okresie.",
            dodaj="ryczalt.przychod_dodaj",
            panel=(
                KolumnaWyniku("punkt", "Punkt", nazwy=_NAZWY_PUNKTU),
                KolumnaWyniku("zrodlo", "Źródło przychodu", nazwy=_NAZWY_ZRODLA),
                KolumnaWyniku("lp", "Lp."),
                KolumnaWyniku("data_wpisu", "Data wpisu"),
                KolumnaWyniku("nr_ksef", "Numer KSeF"),
                KolumnaWyniku("data_otrzymania", "Data otrzymania dokumentu"),
                KolumnaWyniku("uwagi", "Uwagi"),
            ),
            czynnosci=(
                CzynnoscWiersza("ryczalt.przychod_popraw", (("wpis_id", "id"),), _blokada_korekty),
                CzynnoscWiersza("ryczalt.przychod_zmniejsz", (("wpis_id", "id"),), _blokada_korekty),
                CzynnoscWiersza("ryczalt.nabywca_uzupelnij", (("wpis_id", "id"),), _blokada_nabywcy),
            ),
            suma=(("kwota", "suma"),),
        ),
        menu=Menu("Ryczałt", 10),
        dzien=lambda p: p.okres.do,
        dostepnosc=usluga.dostepnosc_ewidencji,
    ),
)

OPERACJE: tuple[
    OperacjaOdliczen
    | OperacjaEwidencji
    | OperacjaOdczytu
    | OperacjaZagranicy
    | OperacjaPoprawy
    | OperacjaZmniejszenia
    | OperacjaNabywcy
    | OperacjaRoznicy
    | OperacjaZbycia
    | OperacjaUstalen
    | OperacjaSankcji
    | OperacjaNowych
    | OperacjaZamkniecia
    | OperacjaRegul
    | OperacjaKarty
    | OperacjaJpkEwp,
    ...,
] = (
    *OPERACJE_ODLICZENIA,
    *OPERACJE_EWIDENCJI,
    *OPERACJE_ODCZYTU,
    *OPERACJE_ZAGRANICA,
    *OPERACJE_POPRAWKI,
    *OPERACJE_ROZNICY,
    *OPERACJE_USTALENIA,
    *OPERACJE_SANKCJA,
    *OPERACJE_NOWI,
    *OPERACJE_ZAMKNIECIA,
    *OPERACJE_REGULY,
    *OPERACJE_KARTY,
    *OPERACJE_JPK_EWP,
)
