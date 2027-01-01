"""Protokół `Przepisy` na przepisach testowych: okna, dziury, terminy i stosowanie."""

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from przepisy_testowe import PrzepisyTestowe


def test_wartosc_wybiera_okno_wedlug_dnia() -> None:
    przepisy = PrzepisyTestowe()
    assert przepisy.wartosc("test.stawka", date(2026, 3, 1)).wartosc == Decimal("0.10")
    assert przepisy.wartosc("test.stawka", date(2026, 9, 1)).wartosc == Decimal("0.12")
    assert przepisy.wartosc("test.stawka", date(2027, 2, 1)).wartosc == Decimal("0.15")


def test_wartosci_w_okresie_zwracaja_kolejne_okna() -> None:
    wartosci = PrzepisyTestowe().wartosci("test.limit", Okres(date(2026, 12, 1), date(2027, 6, 30)))
    assert [wartosc.wartosc for wartosc in wartosci] == [Decimal("5000"), Decimal("6000")]


def test_wartosci_z_dziura_miedzy_oknami_to_odmowa_brak_wartosci() -> None:
    with pytest.raises(Odmowa) as blad:
        PrzepisyTestowe().wartosci("test.stawka", Okres(date(2026, 6, 15), date(2026, 8, 10)))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_wartosc_po_ostatnim_oknie_to_nie_obowiazuje() -> None:
    with pytest.raises(Odmowa) as blad:
        PrzepisyTestowe().wartosc("test.limit", date(2028, 1, 1))
    assert blad.value.kod == "przepisy.nie_obowiazuje"


def test_wartosc_innego_rodzaju_klucza_to_blad_programu() -> None:
    with pytest.raises(KeyError):
        PrzepisyTestowe().wartosc("test.skala", date(2026, 6, 1))


def test_termin_wersja_zalezy_od_dnia_zdarzenia_i_przesuwa_weekend() -> None:
    termin = PrzepisyTestowe().termin("test.termin_zaplaty", date(2026, 11, 10))
    assert termin.dzien_ustawowy == date(2026, 12, 20)
    assert termin.dzien == date(2026, 12, 21)


def test_termin_wersja_na_zmienia_dzien_a_miesiac_bierze_ze_zdarzenia() -> None:
    termin = PrzepisyTestowe().termin("test.termin_zaplaty", date(2026, 12, 10), wersja_na=date(2027, 2, 1))
    assert termin.dzien_ustawowy == date(2027, 1, 15)
    assert termin.dzien == date(2027, 1, 15)


def test_obowiazuje_przed_i_po_oknie_daje_false_a_w_dziurze_odmowe() -> None:
    przepisy = PrzepisyTestowe()
    assert przepisy.obowiazuje("test.ulga", date(2025, 12, 31)).obowiazuje is False
    assert przepisy.obowiazuje("test.ulga", date(2027, 1, 1)).obowiazuje is False
    assert przepisy.obowiazuje("test.ulga", date(2026, 9, 1)).obowiazuje is True
    with pytest.raises(Odmowa) as blad:
        przepisy.obowiazuje("test.ulga", date(2026, 7, 15))
    assert blad.value.kod == "przepisy.brak_wartosci"
