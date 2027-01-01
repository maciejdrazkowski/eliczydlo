"""Typy pozycji miesiąca: zły układ zgłasza ValueError, a para wskazuje jedną pozycję w całym programie.

Dane są fikcyjne. Wartości oczekiwane przepisano z przykładów kroku N13-1-2.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.propozycja import (
    GrupaPozycji,
    ParaPozycji,
    PozycjaMiesiaca,
    WariantPozycji,
)

SKROT = "0" * 64
POWOD = OpisOdmowy(
    kod="doradca.test",
    komunikat="Brak danych do ujęcia.",
    co_dalej="Uzupełnij dane i wróć do miesiąca.",
    pole=None,
    przepisy=(),
)


def _pozycja(
    grupa: GrupaPozycji,
    kod: str | None,
    *,
    powod: OpisOdmowy | None = None,
    warianty: tuple[WariantPozycji, ...] = (),
) -> PozycjaMiesiaca:
    return PozycjaMiesiaca(
        zrodlo="faktury.zakup",
        id="17",
        rodzaj="zakup",
        nazwa="Sklep Testowy",
        dzien=date(2026, 11, 5),
        kwota=Decimal("1230.00"),
        waluta="PLN",
        grupa=grupa,
        kod=kod,
        warianty=warianty,
        pytanie="",
        uwaga="",
        powod=powod,
        zalezy_od=(),
        wplyw_na_vat=True,
        adres="",
        skrot_danych=SKROT,
        operacja_reguly="",
    )


def test_b09_powod_w_grupie_gotowe_daje_blad() -> None:
    with pytest.raises(ValueError):
        _pozycja(GrupaPozycji.GOTOWE, "ok", powod=POWOD)


def test_b10_wariant_o_kodzie_zostaw_daje_blad() -> None:
    warianty = (WariantPozycji(kod="zostaw", nazwa="Zostaw bez zmian"),)
    with pytest.raises(ValueError):
        _pozycja(GrupaPozycji.SPRAWDZ, "ok", warianty=warianty)


def test_zablokowane_wymaga_powodu() -> None:
    with pytest.raises(ValueError):
        _pozycja(GrupaPozycji.ZABLOKOWANE, None)


def test_zablokowane_z_powodem_przechodzi() -> None:
    pozycja = _pozycja(GrupaPozycji.ZABLOKOWANE, None, powod=POWOD)
    assert pozycja.powod == POWOD


def test_sprawdz_i_gotowe_wymagaja_kodu() -> None:
    with pytest.raises(ValueError):
        _pozycja(GrupaPozycji.SPRAWDZ, None)
    with pytest.raises(ValueError):
        _pozycja(GrupaPozycji.GOTOWE, None)


def test_odpowiedz_bez_kodu_przechodzi() -> None:
    assert _pozycja(GrupaPozycji.ODPOWIEDZ, None).kod is None


def test_powtorzony_kod_wariantu_daje_blad() -> None:
    warianty = (WariantPozycji(kod="a", nazwa="Pierwszy"), WariantPozycji(kod="a", nazwa="Drugi"))
    with pytest.raises(ValueError):
        _pozycja(GrupaPozycji.SPRAWDZ, "a", warianty=warianty)


def test_b13_sprzedaz_i_zakup_o_tym_samym_id_to_rozne_pary() -> None:
    sprzedaz = ParaPozycji(zrodlo="faktury.sprzedaz", id="17")
    zakup = ParaPozycji(zrodlo="faktury.zakup", id="17")
    assert sprzedaz != zakup
    assert sprzedaz == ParaPozycji(zrodlo="faktury.sprzedaz", id="17")
