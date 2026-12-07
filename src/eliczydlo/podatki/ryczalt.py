"""Ryczałt od przychodów ewidencjonowanych: które punkty art. 12 ust. 1 program
zapisuje w ewidencji i jaką stawkę im przypisuje.

Stawkę czyta się z rejestru reguł na dzień uzyskania przychodu. Punkty, których
program nie liczy, dostają ODMOWĘ z przepisem, a nie brak wiedzy: rejestr ich
nie zawiera celowo, a odmowa mówi, dlaczego wpisu nie ma. Kod odmowy zostaje
stały, żeby okno i strona rozpoznawały ją bez czytania treści.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul as rr

KOD_PUNKT_NIEOBSLUGIWANY = "ryczalt.punkt_nieobslugiwany"
KOD_PUNKT_NIEZNANY = "ryczalt.punkt_nieznany"

#: Punkty art. 12 ust. 1, które ewidencja przyjmuje, z kluczem stawki w rejestrze.
#: Punkt 1 ma dwie reguły pod jednym kluczem (granica 31.12.2026/1.01.2027).
STAWKI_PUNKTOW: dict[str, str] = {
    "1": rr.RYCZALT_STAWKA_PKT_1,
    "2": rr.RYCZALT_STAWKA_PKT_2,
    "2a": rr.RYCZALT_STAWKA_PKT_2A,
    "2b": rr.RYCZALT_STAWKA_PKT_2B,
    "3": rr.RYCZALT_STAWKA_PKT_3,
    "5": rr.RYCZALT_STAWKA_PKT_5,
    "6": rr.RYCZALT_STAWKA_PKT_6,
    "7": rr.RYCZALT_STAWKA_PKT_7,
}

#: Punkty, których program nie przyjmuje w tej wersji. Każda odmowa niesie
#: przepis, żeby użytkownik wiedział, czego szukać w ustawie, a nie tylko że
#: program „nie umie".
ODMOWY_PUNKTOW: dict[str, str] = {
    "1b": (
        "Punkt 1 lit. b art. 12 ust. 1 ustawy o zryczałtowanym podatku "
        "dochodowym (od 1.01.2027 r.: najem, dzierżawa i własność intelektualna "
        "od podmiotu powiązanego, 17%; Dz.U. 2026 poz. 1585 art. 3 pkt 3) nie jest "
        "jeszcze obsługiwany. Wpis nie został zapisany."
    ),
    "4": (
        "Punkt 4 art. 12 ust. 1 ustawy o zryczałtowanym podatku dochodowym "
        "(8,5% do 100 000 zł i 12,5% od nadwyżki; od 1.01.2027 r. 15% od nadwyżki "
        "dla podmiotu powiązanego, Dz.U. 2026 poz. 1585 art. 3 pkt 3) wymaga progu "
        "100 000 zł liczonego narastająco w roku, którego program jeszcze nie "
        "prowadzi. Wpis nie został zapisany."
    ),
    "8": (
        "Punkt 8 art. 12 ust. 1 ustawy o zryczałtowanym podatku dochodowym "
        "(2% przychodów z art. 6 ust. 1d) nie ma wartości w schemacie JPK_EWP(4): "
        "pole K_9 przyjmuje 17, 15, 14, 12.5, 12, 10, 8.5, 5.5 i 3. Wpis nie został "
        "zapisany."
    ),
}


def stawka_punktu(punkt: str, na_dzien: date) -> Decimal:
    """Stawka ułamkowa punktu art. 12 ust. 1 na dzień uzyskania przychodu
    (np. `0.17`). Odmawia `PodatkiError`, gdy punkt jest poza tą wersją albo
    nie istnieje; brak wartości w rejestrze na ten dzień też jest odmową."""
    if punkt in ODMOWY_PUNKTOW:
        raise PodatkiError(ODMOWY_PUNKTOW[punkt], kod=KOD_PUNKT_NIEOBSLUGIWANY)
    klucz = STAWKI_PUNKTOW.get(punkt)
    if klucz is None:
        raise PodatkiError(
            f"Nie ma punktu {punkt!r} w art. 12 ust. 1 ustawy o zryczałtowanym podatku "
            f"dochodowym. Punkty przyjmowane przez program: {', '.join(STAWKI_PUNKTOW)}.",
            kod=KOD_PUNKT_NIEZNANY,
        )
    return rr.wartosc(klucz, na_dzien)


def stawka_procent_tekst(stawka: Decimal) -> str:
    """Stawka jako napis procentu bez zbędnych zer (`17`, `8.5`, `3`, `10`).

    Format `f` zamiast `str`: `Decimal("10")` po `normalize()` daje `1E+1`,
    a schemat JPK_EWP(4) w polu K_9 takiej notacji nie przyjmie."""
    return format((stawka * 100).normalize(), "f")
