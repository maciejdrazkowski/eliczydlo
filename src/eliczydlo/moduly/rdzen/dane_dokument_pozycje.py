"""Kody i adresy pozycji dokumentów w miesiącu.

Kody są umową między propozycją, przyjęciem wyboru i ekranem dokumentów: co propozycja podaje jako kod, to
`przyjmij_pozycje` przyjmuje. Zmiana jednego kodu wymaga zmiany wszystkich miejsc, które go czytają.
Nic tu nie czyta bazy.
"""

from __future__ import annotations

from eliczydlo.moduly.rdzen.dane_dokumenty import CelDokumentu

# Źródło wpina się do miesiąca przez `ZRODLA` w N13-1-3 i tak wskazuje pozycje w całym programie.
ZRODLO = "rdzen.dokument"

PREFIKS_PRZYPNIECIA = "przypnij"
KOD_DUPLIKAT = "duplikat"
KOD_NIE_DUPLIKAT = "nie_duplikat"
# Wariant bez trafienia nie przypina niczego, tylko otwiera ekran dokumentów.
KOD_WYBIERZ = "wybierz"


def kod_przypniecia(cel: CelDokumentu, wiersz_id: int) -> str:
    return f"{PREFIKS_PRZYPNIECIA}:{cel.value}:{wiersz_id}"


def rozbierz_kod_przypniecia(kod: str) -> tuple[CelDokumentu, int] | None:
    """Cel i wiersz z kodu `przypnij:<cel>:<wiersz_id>`. Kod obcy albo zepsuty daje `None`."""
    czesci = kod.split(":")
    if len(czesci) != 3 or czesci[0] != PREFIKS_PRZYPNIECIA:
        return None
    try:
        cel = CelDokumentu(czesci[1])
        wiersz_id = int(czesci[2])
    except ValueError:
        return None
    return cel, wiersz_id


def id_pary(dokument_a_id: int, dokument_b_id: int) -> str:
    return f"{dokument_a_id}:{dokument_b_id}"


def rozbierz_id_pary(id_: str) -> tuple[int, int] | None:
    czesci = id_.split(":")
    if len(czesci) != 2:
        return None
    try:
        return int(czesci[0]), int(czesci[1])
    except ValueError:
        return None


def adres_dokumentu(dokument_id: int) -> str:
    return f"/zakupy/dokumenty?czesc=do_zalatwienia&dokument={dokument_id}"
