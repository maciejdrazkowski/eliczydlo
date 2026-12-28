"""Zasiłek macierzyński według art. 31 ust. 3f-4a ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854).

Wartości oczekiwane liczone ręcznie z przepisów: zasiłek za 30 dni to podstawa × stopa, bo miesiąc zasiłkowy
to 30 dni (art. 11 ust. 5), a dzień ma 1/30 podstawy.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.place import zasilki

DZIEN = date(2026, 11, 1)
PODSTAWA = Decimal("6000.00")


def _pola(
    *,
    dni_czesci: int | None = 0,
    wymiar: str | None = "0",
    nie_wykorzystano: bool | None = False,
    wyrownanie: bool | None = None,
) -> zasilki.PolaMacierzynskiego:
    return zasilki.PolaMacierzynskiego(
        dni_czesci_drugiego_rodzica=dni_czesci,
        wymiar_pracy=None if wymiar is None else Decimal(wymiar),
        nie_wykorzystano_urlopu_rodzicielskiego=nie_wykorzystano,
        wyrownanie_do_100=wyrownanie,
    )


def test_przypadek_9_tygodni_czesci_drugiego_rodzica_70_procent_4200():
    # Podstawa 6000 zł, cały miesiąc (30 dni) w części drugiego rodzica (art. 31 ust. 3f): 70 % × 6000 = 4200,00 zł.
    kwota = zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "319", "art_30a", _pola(dni_czesci=30), na_dzien=DZIEN
    )
    assert kwota == Decimal("4200.00")


def test_319_bez_czesci_drugiego_rodzica_przy_81_5_procent_i_70_gdy_nie_wykorzystano():
    # Bez dni w części drugiego rodzica: 81,5 % × 6000 = 4890,00 (art. 31 ust. 3). Gdy nie wykorzystano ani
    # jednego dnia urlopu rodzicielskiego w pierwszym roku, cała część to 70 % (art. 31 ust. 3g): 4200,00.
    assert zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "319", "art_30a", _pola(dni_czesci=0), na_dzien=DZIEN
    ) == Decimal("4890.00")
    assert zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "319", "art_30a", _pola(dni_czesci=0, nie_wykorzystano=True), na_dzien=DZIEN
    ) == Decimal("4200.00")


def test_319_czesciowo_drugiego_rodzica_wazy_stopy_po_dniach():
    # 10 dni po 70 % i 20 dni po 81,5 %: 6000 × 10 × 0,70 / 30 = 1400,00 i 6000 × 20 × 0,815 / 30 = 3260,00.
    kwota = zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "319", "art_30a", _pola(dni_czesci=10), na_dzien=DZIEN
    )
    assert kwota == Decimal("4660.00")


def test_wyrownanie_do_100_nie_wchodzi_do_kwoty_miesiecznej():
    # 311 przy wniosku z art. 30a: 81,5 % × 6000 = 4890,00 również z wnioskiem o wyrównanie. Wyrównanie do 100 %
    # (art. 31 ust. 4) to 100 % × 6000 minus pobrane 4890,00 = 1110,00, osobna kwota płatna po pierwszym roku życia dziecka.
    bez = zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "311", "art_30a", _pola(dni_czesci=None, wymiar=None, nie_wykorzystano=None, wyrownanie=False),
        na_dzien=DZIEN,
    )
    z = zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "311", "art_30a", _pola(dni_czesci=None, wymiar=None, nie_wykorzystano=None, wyrownanie=True),
        na_dzien=DZIEN,
    )
    assert bez == Decimal("4890.00")
    assert z == Decimal("4890.00")
    assert zasilki.kwota_wyrownania_macierzynskiego(PODSTAWA, 30, Decimal("4890.00"), na_dzien=DZIEN) == Decimal("1110.00")


def test_pierwszy_rok_zycia_przechodzi_na_1_marca_po_29_lutego():
    assert zasilki.koniec_pierwszego_roku_zycia(date(2025, 10, 20)) == date(2026, 10, 20)
    assert zasilki.koniec_pierwszego_roku_zycia(date(2024, 2, 29)) == date(2025, 3, 1)


def test_zmniejszenie_przy_laczeniu_z_praca_pol_etatu_ust_4a():
    # Urlop rodzicielski 70 % (4200,00) przy pracy na pół etatu: zasiłek zmniejsza się proporcjonalnie, 4200 × 0,5 = 2100,00.
    kwota = zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "319", "standard", _pola(dni_czesci=0, wymiar="0.5"), na_dzien=DZIEN
    )
    assert kwota == Decimal("2100.00")


def test_podwyzszenie_3a_liczy_sie_z_miesiecznej_stopy_wazonej_dniami():
    # Miesięczna stopa z ust. 1-3 bez wyrównania i bez ust. 4a: (10 × 0,70 + 20 × 0,815) / 30 = 23,30 / 30 = 0,7767.
    stopa = zasilki.stopa_srednia_macierzynskiego(
        "319", "art_30a", 30, _pola(dni_czesci=10), na_dzien=DZIEN
    )
    assert stopa.quantize(Decimal("0.0001")) == Decimal("0.7767")


@pytest.mark.parametrize(
    "kod, wariant, pola, fragment",
    [
        ("319", "standard", _pola(dni_czesci=None), "liczby dni przypadających na część drugiego rodzica"),
        ("319", "standard", _pola(dni_czesci=0, wymiar=None), "wymiaru czasu pracy"),
        ("319", "standard", _pola(dni_czesci=0, wymiar="1"), "ułamek etatu z przedziału 0 do mniej niż 1"),
        ("319", "standard", _pola(dni_czesci=0, nie_wykorzystano=None), "wykorzystano ani jednego dnia"),
        ("319", "standard", _pola(dni_czesci=31), "mieścić się w długości"),
        ("311", "art_30a", _pola(dni_czesci=0, wymiar=None, nie_wykorzystano=None, wyrownanie=None), "dotyczą zasiłku za urlop rodzicielski (319)"),
        ("311", "art_30a", _pola(dni_czesci=None, wymiar=None, nie_wykorzystano=True, wyrownanie=True), "Brak wykorzystania"),
        ("311", "standard", _pola(dni_czesci=None, wymiar=None, nie_wykorzystano=None, wyrownanie=True), "dotyczą zasiłku za urlop rodzicielski"),
        ("319", "standard", _pola(dni_czesci=0, wymiar="0", nie_wykorzystano=False, wyrownanie=True), "Wyrównanie do 100 %"),
    ],
)
def test_brak_pola_albo_pole_obce_kodowi_odmawia(kod, wariant, pola, fragment):
    with pytest.raises(NieprawidloweDaneError, match=re.escape(fragment)):
        zasilki.sprawdz_pola_macierzynskiego(kod, wariant, 30, pola)


def test_311_art_30a_bez_wniosku_o_wyrownanie_zostaje_815_procent():
    # Bez wniosku z ust. 4 nie ma wyrównania: 81,5 % × 6000 = 4890,00. Program nie dopisuje go z góry.
    kwota = zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "311", "art_30a", _pola(dni_czesci=None, wymiar=None, nie_wykorzystano=None, wyrownanie=None),
        na_dzien=DZIEN,
    )
    assert kwota == Decimal("4890.00")


def test_311_standard_bez_pol_przechodzi():
    # Urlop macierzyński przy standardowym wniosku ma 100 %: żadnych dodatkowych pól, więc nic nie odmawia.
    zasilki.sprawdz_pola_macierzynskiego(
        "311", "standard", 30, _pola(dni_czesci=None, wymiar=None, nie_wykorzystano=None, wyrownanie=None)
    )
    assert zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "311", "standard", _pola(dni_czesci=None, wymiar=None, nie_wykorzystano=None),
        na_dzien=DZIEN,
    ) == Decimal("6000.00")


def test_zmniejszenie_ust_4a_przy_wymiarze_jeden_czwarty_nie_jest_mnozeniem_przez_wymiar():
    # Praca na 1/4 etatu przy urlopie rodzicielskim 70 % (4200,00): zasiłek zmniejsza się o wymiar pracy, czyli
    # 4200 × (1 − 0,25) = 3150,00 (art. 31 ust. 4a). Mnożenie przez wymiar dałoby 1050,00.
    kwota = zasilki.kwota_macierzynskiego(
        PODSTAWA, 30, "319", "standard", _pola(dni_czesci=0, wymiar="0.25"), na_dzien=DZIEN
    )
    assert kwota == Decimal("3150.00")