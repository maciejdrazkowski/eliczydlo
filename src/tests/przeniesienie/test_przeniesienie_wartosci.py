"""Czytnik wartości ze starej bazy: każdy rodzaj wartości daje odmowę wiersza, a dobra wartość przechodzi."""

from __future__ import annotations

import pytest

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.silnik.zegar import Zegar
from datetime import datetime, timezone

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))


def test_data_poprawna_przechodzi() -> None:
    assert odczyt.data("data", "2026-03-01").isoformat() == "2026-03-01"


@pytest.mark.parametrize("zla", ["2026-13-01", "2026-02-30", "01.03.2026", "", None, 20260301])
def test_zla_data_zglasza_zla_wartosc(zla: object) -> None:
    with pytest.raises(odczyt.ZlaWartosc) as blad:
        odczyt.data("data", zla)
    assert blad.value.kod == odczyt.KOD_ZLA_WARTOSC


def test_calkowita_przyjmuje_liczbe_i_brak() -> None:
    assert odczyt.calkowita("id", 7) == 7
    assert odczyt.calkowita_lub_brak("id", None) is None


@pytest.mark.parametrize("zla", ["7", 1.5, True])
def test_calkowita_odrzuca_tekst_ulamek_i_logiczna(zla: object) -> None:
    with pytest.raises(odczyt.ZlaWartosc):
        odczyt.calkowita("id", zla)


def test_kwota_poprawna_w_groszach() -> None:
    assert odczyt.kwota_gr_lub_brak("kwota", "10.50") == 1050


def test_kwota_z_ulamkiem_grosza_to_zla_wartosc_z_kodem_kwoty() -> None:
    with pytest.raises(odczyt.ZlaWartosc) as blad:
        odczyt.kwota_gr_lub_brak("kwota", "10.005")
    assert blad.value.kod == "przeniesienie.kwota_nieczytelna"


def test_kurs_liczba_przechodzi_a_tekst_nie() -> None:
    assert str(odczyt.kurs("kurs", "4.2500")) == "4.2500"
    with pytest.raises(odczyt.ZlaWartosc):
        odczyt.kurs("kurs", "cztery")


def test_numer_dokumentu_poza_1_do_99_to_zla_wartosc() -> None:
    # CHECK `BETWEEN 1 AND 99` w migracji 0127: 100 nie przejdzie do zlozenie.
    assert odczyt.numer_1_99("numer_dokumentu", 99) == 99
    with pytest.raises(odczyt.ZlaWartosc):
        odczyt.numer_1_99("numer_dokumentu", 100)


def test_wiersz_starej_zamienia_zla_wartosc_w_odmowe_tylko_tego_wiersza() -> None:
    cel = Cel(_baza_pusta(), (), ZEGAR)

    with odczyt.wiersz_starej(cel, "wplata", 4):
        odczyt.data("data", "2026-13-45")
    with odczyt.wiersz_starej(cel, "wplata", 5):
        odczyt.data("data", "2026-02-02")

    assert [o.kod for o in cel.odmowy] == [odczyt.KOD_ZLA_WARTOSC]
    assert cel.odmowy[0].zrodla == (Pochodzenie("wplata", "4"),)
    assert "Wiersz wplata nr 4: pole data ma wartość '2026-13-45'" in cel.odmowy[0].opis


def _baza_pusta():  # noqa: ANN202 - połączenie do testu czytnika
    import sqlite3

    polaczenie = sqlite3.connect(":memory:")
    polaczenie.execute("CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER)")
    return polaczenie
