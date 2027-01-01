"""Dane PCC z `dane/pcc.toml`: wczytanie, zgodność kluczy z `moduly/pcc` i wartości z opisu kroków M1a do M2d."""

import ast
from datetime import date
from decimal import Decimal
from pathlib import Path

import eliczydlo
import pytest

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.odmowa import Odmowa

KATALOG_PCC = Path(eliczydlo.__file__).resolve().parent / "moduly" / "pcc"

# Metody, których pierwszym argumentem jest klucz danych przepisów.
METODY_ODCZYTU = frozenset({"przepis", "termin", "obowiazuje", "odcinki", "wiersz_tabeli", "wartosc", "wartosci", "tabela"})
# Funkcje pomocnicze, których klucz stawki jest trzecim argumentem (`stawka` w `_podatek_od_kwoty`).
FUNKCJE_ODCZYTU = frozenset({"_podatek_od_kwoty"})

# Stary rejestr zostaje w danych, dopóki działa stary program. Nowy kod tych kluczy nie czyta.
STARY_REJESTR_PCC = frozenset({"pcc.ruchomosci_prog_zwolnienia", "pcc.pozyczka_prog_zwolnienia", "pcc.zgloszenie_termin_dni"})


def _klucze_odczytu_w_kodzie() -> set[str]:
    klucze: set[str] = set()
    for plik in KATALOG_PCC.glob("*.py"):
        drzewo = ast.parse(plik.read_text(encoding="utf-8"), filename=str(plik))
        for wezel in ast.walk(drzewo):
            if not isinstance(wezel, ast.Call):
                continue
            if isinstance(wezel.func, ast.Name) and wezel.func.id in FUNKCJE_ODCZYTU and len(wezel.args) > 2:
                pierwszy = wezel.args[2]
            elif isinstance(wezel.func, ast.Attribute) and wezel.func.attr in METODY_ODCZYTU and wezel.args:
                pierwszy = wezel.args[0]
            else:
                continue
            if isinstance(pierwszy, ast.Constant) and isinstance(pierwszy.value, str) and pierwszy.value.startswith("pcc."):
                klucze.add(pierwszy.value)
    return klucze


def test_pcc_dane_wczytuja_sie_i_maja_wersje() -> None:
    zbior = wczytaj()
    klucze = [k for k in zbior.klucze() if k.startswith("pcc.")]
    assert klucze
    for klucz in klucze:
        assert zbior.wersje(klucz), klucz


def test_klucze_pcc_w_kodzie_i_w_danych_sa_te_same() -> None:
    w_kodzie = _klucze_odczytu_w_kodzie()
    w_danych = {k for k in wczytaj().klucze() if k.startswith("pcc.")} - STARY_REJESTR_PCC
    assert w_kodzie - w_danych == set(), "klucze użyte w moduly/pcc, których nie ma w danych"
    assert w_danych - w_kodzie == set(), "klucze w danych, których nie czyta moduly/pcc"


def test_zwolnienie_ruchomosci_1000_zl_do_2_11_2026() -> None:
    assert wczytaj().wartosc("pcc.ruchomosci_zwolnienie", date(2026, 11, 2)).wartosc == Decimal("1000")


def test_zwolnienie_ruchomosci_3000_zl_od_3_11_2026() -> None:
    assert wczytaj().wartosc("pcc.ruchomosci_zwolnienie", date(2026, 11, 3)).wartosc == Decimal("3000")


def test_stawka_ruchomosci_2_proc_od_16_02_2026() -> None:
    assert wczytaj().wartosc("pcc.ruchomosci_stawka", date(2026, 2, 16)).wartosc == Decimal("0.02")


def test_stawka_ruchomosci_przed_16_02_2026_to_brak_wartosci() -> None:
    with pytest.raises(Odmowa) as blad:
        wczytaj().wartosc("pcc.ruchomosci_stawka", date(2026, 2, 15))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_pozyczka_ujawniona_20_proc() -> None:
    assert wczytaj().wartosc("pcc.pozyczka_ujawniona_stawka", date(2027, 3, 10)).wartosc == Decimal("0.20")


def test_pozyczka_od_innej_osoby_zwolnienie_1000_zl() -> None:
    assert wczytaj().wartosc("pcc.pozyczka_zwolnienie", date(2026, 11, 10)).wartosc == Decimal("1000")


def test_uzywanie_4_proc_i_10_lat() -> None:
    zbior = wczytaj()
    assert zbior.wartosc("pcc.uzywanie_udzial", date(2027, 3, 3)).wartosc == Decimal("0.04")
    assert zbior.wartosc("pcc.uzywanie_nieokreslone_lata", date(2027, 3, 3)).wartosc == Decimal("10")


def test_zbiorcza_co_najmniej_3_czynnosci() -> None:
    assert wczytaj().wartosc("pcc.zbiorcza_min", date(2027, 3, 1)).wartosc == Decimal("3")


def test_kwota_wolna_i_grupy_36120_zl_i_5_lat() -> None:
    zbior = wczytaj()
    assert zbior.wartosc("pcc.pozyczka_kwota_wolna_i_grupy", date(2026, 11, 10)).wartosc == Decimal("36120")
    assert zbior.wartosc("pcc.pozyczka_sumowanie_lata", date(2026, 11, 10)).wartosc == Decimal("5")


def test_termin_zaplaty_14_dni_bez_przesuniecia_10_11_2026() -> None:
    termin = wczytaj().termin("pcc.termin_zaplaty", date(2026, 11, 10))
    assert termin.dzien_ustawowy == date(2026, 11, 24)
    assert termin.dzien == date(2026, 11, 24)


def test_termin_zaplaty_przesuniety_po_swietach_10_12_2026_na_28_12() -> None:
    # 24 grudnia 2026 jest świętem, 27 to niedziela, więc następny dzień roboczy to 28 grudnia.
    termin = wczytaj().termin("pcc.termin_zaplaty", date(2026, 12, 10))
    assert termin.dzien_ustawowy == date(2026, 12, 24)
    assert termin.dzien == date(2026, 12, 28)


def test_koniec_pieciu_lat_od_terminu_24_03_2026_to_31_12_2031() -> None:
    assert wczytaj().termin("pcc.koniec_pieciu_lat", date(2026, 3, 24)).dzien == date(2031, 12, 31)


def test_okno_zbiorcze_14_dni_od_1_03_2027_to_15_03() -> None:
    assert wczytaj().termin("pcc.zbiorcza_okno", date(2027, 3, 1)).dzien == date(2027, 3, 15)


def test_termin_zbiorczy_7_dnia_nastepnego_miesiaca_7_04_2027() -> None:
    assert wczytaj().termin("pcc.termin_zbiorczy", date(2027, 3, 15)).dzien == date(2027, 4, 7)
