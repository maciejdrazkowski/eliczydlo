"""Klucze `zus.*` z N07-2-1: każdy obowiązuje od dnia stanu prawnego, a wartości i daty są z opisu kroku."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.odmowa import Odmowa

# Terminy z SUS czytane z DU/2024/497 (stan 3.04.2024) i z DU/2026/1474 od 4.10.2026.
TERMINY_SUS = (
    "zus.termin_skladek_osoby_prawnej",
    "zus.termin_skladek_pozostali",
    "zus.termin_zgloszenia",
    "zus.termin_zgloszenia_mzp_styczen",
    "zus.termin_zgloszenia_mzp",
    "zus.termin_przechowywania_dokumentow",
    "zus.termin_informacji_rocznej",
    "zus.termin_korekty",
    "zus.termin_korekty_po_kontroli",
    "zus.termin_po_zawiadomieniu",
    "zus.termin_zwrotu_skladek",
)
# Terminy z WYP czytane z DU/2025/1644 (stan 6.11.2025).
TERMINY_WYP = ("zus.termin_iwa", "zus.termin_zawiadomienia_stopy")
OD_SUS = date(2024, 4, 3)
OD_WYP = date(2025, 11, 6)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.mark.parametrize(
    ("klucz", "od"),
    [(klucz, OD_SUS) for klucz in TERMINY_SUS] + [(klucz, OD_WYP) for klucz in TERMINY_WYP],
)
def test_termin_obowiazuje_od_dnia_stanu_prawnego(przepisy: ZbiorPrzepisow, klucz: str, od: date) -> None:
    assert przepisy.termin(klucz, od).klucz == klucz
    with pytest.raises(Odmowa) as blad:
        przepisy.termin(klucz, od - timedelta(days=1))
    assert blad.value.kod == "przepisy.brak_wartosci"


@pytest.mark.parametrize(
    ("klucz", "wartosc"),
    [
        ("zus.wakacje_limit_osob", Decimal("10")),
        ("zus.wakacje_limit_przychodu", Decimal("2000000")),
        ("zus.korekta_prog_podstawy", Decimal("2.20")),
        ("zus.odsetki_prog_udzial", Decimal("0.01")),
        ("zus.dokument_papierowy_limit", Decimal("5")),
        ("zus.przedawnienie_lata", Decimal("5")),
        ("zus.zwrot_przedawnienie_lata", Decimal("5")),
        ("zus.opieka_lata", Decimal("3")),
        ("zus.opieka_lata_orzeczenie", Decimal("6")),
        ("zus.opieka_wiek", Decimal("6")),
        ("zus.opieka_wiek_orzeczenie", Decimal("18")),
        ("zus.opieka_czesci", Decimal("5")),
        ("zus.opieka_staz", Decimal("6")),
    ],
)
def test_wartosc_faktu_z_opisu_kroku(przepisy: ZbiorPrzepisow, klucz: str, wartosc: Decimal) -> None:
    assert przepisy.wartosc(klucz, date(2026, 12, 31)).wartosc == wartosc


def test_liczba_ubezpieczonych_iwa_od_dnia_stanu_prawnego_wyp(przepisy: ZbiorPrzepisow) -> None:
    assert przepisy.wartosc("zus.iwa_liczba_ubezpieczonych", OD_WYP).wartosc == Decimal("10")
    with pytest.raises(Odmowa) as blad:
        przepisy.wartosc("zus.iwa_liczba_ubezpieczonych", OD_WYP - timedelta(days=1))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_przechowywanie_dokumentow_5_lat_od_przekazania(przepisy: ZbiorPrzepisow) -> None:
    # Dzień z przykładu: dokument przekazany 20.01.2027, przechowywanie do 20.01.2032.
    assert przepisy.termin("zus.termin_przechowywania_dokumentow", date(2027, 1, 20)).dzien == date(2032, 1, 20)


def test_informacja_roczna_do_28_lutego_roku_nastepnego(przepisy: ZbiorPrzepisow) -> None:
    # Przykład: informacja roczna za 2026 r. do 28.02.2027.
    assert przepisy.termin("zus.termin_informacji_rocznej", date(2026, 12, 31)).dzien == date(2027, 2, 28)
