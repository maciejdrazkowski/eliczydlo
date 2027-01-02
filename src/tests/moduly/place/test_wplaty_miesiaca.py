"""Wpłaty za miesiąc: przykład 6-18 z planu N06-place-3z3 na wierszach fikcyjnych."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.usluga_wplaty import wplaty_z_wierszy
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu, Wplata


def _wiersz(
    wiersz_id: int,
    dzien: date,
    kwota: str,
    rodzaj_zapisu: RodzajZapisu = RodzajZapisu.PIERWOTNY,
    koryguje_id: int | None = None,
) -> Wplata:
    return Wplata(
        id=wiersz_id,
        rodzaj="pit4",
        data=dzien,
        okres="2026-03",
        kwota=Decimal(kwota),
        uwagi=None,
        dokument_id=None,
        osoba_id=None,
        rodzaj_zapisu=rodzaj_zapisu,
        koryguje_id=koryguje_id,
    )


def test_6_18_wplaty_100_i_50_storno_drugiej_suma_i_dzien_pierwszej_wplaty() -> None:
    wiersze = (
        _wiersz(1, date(2026, 4, 10), "100"),
        _wiersz(2, date(2026, 4, 20), "50"),
        _wiersz(3, date(2026, 4, 25), "-50", RodzajZapisu.STORNO, koryguje_id=2),
    )
    wynik = wplaty_z_wierszy(wiersze)
    # Opis 6-18 podaje 50,00, ale 100 + 50 - 50 = 100: storno cofa tylko drugą wpłatę.
    assert wynik.wplacono == Decimal("100.00")
    assert wynik.ostatnia == date(2026, 4, 10)


def test_6_18_bez_wplat_zero_i_brak_dnia() -> None:
    wynik = wplaty_z_wierszy(())
    assert wynik.wplacono == Decimal(0)
    assert wynik.ostatnia is None
