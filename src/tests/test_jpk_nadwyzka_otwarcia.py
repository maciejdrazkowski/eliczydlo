"""P_39 bez deklaracji w programie: wpis człowieka albo odmowa przy odczycie kwoty, nigdy zgadywanie zera.

`zbierz` i `zbierz_kwartal` nie rzucają, gdy P_39 jest nieznane: ewidencja, P_37 i P_38 powstają. Kwoty
zależne od P_39 (P_48, P_51, P_53, P_62) odmawiają tym samym kodem i komunikatem, a generator V7M odmawia
przed plikiem i wierszem w bazie.

Kwoty policzone ręcznie: nadwyżka wpisana 4 500 zł, deklaracja za luty 800 zł, deklaracja za marzec 1 200 zł,
wpis kwartalny 2 500 zł. Ewidencja pusta, więc P_38, P_48 i P_51 to same nadwyżki.
"""

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m as jpk_v7m
from eliczydlo.podatki import profil as podatki_profil


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _deklaracja_v7m(conn, okres, p_62):
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'x.xml', '0', '0', '0', '0', '0', ?)",
        (okres, p_62),
    )


_ZALEZNE_OD_P39 = ("p_39", "p_48_podatek_naliczony", "p_51_do_zaplaty", "p_53_nadwyzka_naliczonego", "p_62_do_przeniesienia")


def _odmowa_odczytu(dane, pole):
    with pytest.raises(NieprawidloweDaneError) as blad:
        getattr(dane, pole)
    assert blad.value.kod == "jpk.brak_nadwyzki_otwarcia"
    assert str(blad.value) == dane.p_39_powod


def test_bez_deklaracji_i_bez_wpisu_zbierz_nie_rzuca_a_odczyt_p39_odmawia_z_kodem(conn):
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    assert dane.p_39_powod.startswith("W programie nie ma deklaracji za 2026-03")
    assert "jpk nadwyzka-otwarcia --okres 2026-04" in dane.p_39_powod
    for pole in _ZALEZNE_OD_P39:
        _odmowa_odczytu(dane, pole)


def test_p38_i_ewidencja_dostepne_mimo_nieznanej_nadwyzki(conn):
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.sprzedaz == ()
    assert dane.zakup == ()
    assert dane.p_37_suma_podstaw == Decimal("0")
    assert dane.p_38_podatek_nalezny == Decimal("0")
    assert dane.k_10 == Decimal("0")
    assert dane.k_40 == Decimal("0")


def test_wpisana_kwota_trafia_do_p39_i_p48_bez_deklaracji_w_programie(conn):
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("4500"))
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.p_39 == Decimal("4500")
    assert dane.p_48_podatek_naliczony == Decimal("4500")
    assert dane.p_39_powod == ""


def test_wpisane_zero_jest_kwota_i_nie_odmawia(conn):
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("0"))
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.p_39 == Decimal("0")
    assert dane.p_51_do_zaplaty == Decimal("0")


def test_luka_w_ciagu_nie_bierze_starszej_deklaracji_tylko_zostawia_nieznane(conn):
    # Za luty deklaracja w programie (800 zł), za marzec nie wygenerowano. Stary kod dawał 800 zł po cichu.
    _deklaracja_v7m(conn, "2026-02", "800")
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    _odmowa_odczytu(dane, "p_39")


def test_deklaracja_za_poprzedni_miesiac_ma_pierwszenstwo_przed_wpisem(conn):
    _deklaracja_v7m(conn, "2026-03", "1200")
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("9999"))
    assert jpk_dane.zbierz(conn, "2026-04").p_39 == Decimal("1200")


def test_kwartal_bez_deklaracji_za_poprzedni_kwartal_odmawia_a_wpis_daje_kwote(conn):
    dane = jpk_dane.zbierz_kwartal(conn, "2026-06")
    assert dane.kwartal_dane.p_39_nadwyzka_z_poprzedniej is None
    _odmowa_odczytu(dane.kwartal_dane, "p_48_podatek_naliczony")
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-06", Decimal("2500"))
    dane = jpk_dane.zbierz_kwartal(conn, "2026-06")
    assert dane.kwartal_dane.p_39 == Decimal("2500")


def test_zly_okres_i_kwota_ujemna_odmawiaja_przed_zapisem(conn):
    with pytest.raises(NieprawidloweDaneError):
        jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-13", Decimal("0"))
    with pytest.raises(NieprawidloweDaneError):
        jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("-1"))
    assert jpk_dane.nadwyzka_otwarcia(conn, "2026-04") is None


class _CfgStartu:
    """Konfiguracja z datą startu działalności i statusem VAT czynnym (`czynny_w_okresie` czyta je dla dni
    bez profilu). Profil podatkowy, gdy jest, wygrywa z configu."""

    status_vat_do_uzupelnienia = False
    status_vat = "czynny"

    def __init__(self, data_rozpoczecia):
        self._data = data_rozpoczecia

    @property
    def data_rozpoczecia(self):
        if self._data is None:
            raise KonfiguracjaError(
                "config.toml [dzialalnosc] data_rozpoczecia nie jest ustawiona.", kod="konfiguracja.data_rozpoczecia"
            )
        return self._data


def _profil_czynny_od(conn, od):
    with transakcja(conn):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=od,
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=False,
            kod_urzedu_skarbowego="1471",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )


def test_firma_od_pierwszego_dnia_okresu_ma_p39_zero_bez_wpisu(conn):
    _profil_czynny_od(conn, date(2026, 4, 1))
    dane = jpk_dane.zbierz(conn, "2026-04", cfg=_CfgStartu(date(2026, 4, 1)))
    assert dane.p_39 == Decimal("0")
    assert dane.p_39_powod == ""
    assert jpk_dane.nadwyzka_otwarcia(conn, "2026-04") is None


def test_firma_od_pierwszego_kwartalu_ma_p39_zero_w_deklaracji_kwartalnej(conn):
    _profil_czynny_od(conn, date(2026, 4, 1))
    dane = jpk_dane.zbierz_kwartal(conn, "2026-06", cfg=_CfgStartu(date(2026, 4, 1)))
    assert dane.kwartal_dane.p_39 == Decimal("0")


def test_firma_starsza_bez_deklaracji_nie_zgaduje_a_odczyt_odmawia(conn):
    _profil_czynny_od(conn, date(2026, 1, 1))
    dane = jpk_dane.zbierz(conn, "2026-04", cfg=_CfgStartu(date(2026, 1, 1)))
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    _odmowa_odczytu(dane, "p_39")


def test_nieznana_data_startu_nie_daje_zera(conn):
    _profil_czynny_od(conn, date(2026, 4, 1))
    dane = jpk_dane.zbierz(conn, "2026-04", cfg=_CfgStartu(None))
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    _odmowa_odczytu(dane, "p_39")


def test_generator_v7m_odmawia_bez_p39_i_nie_zostawia_wiersza(conn, tmp_path):
    # Firma starsza niż okres bez deklaracji za poprzedni miesiąc: odmowa przed plikiem i przed wierszem.
    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_v7m.generuj(conn, _CfgStartu(date(2026, 1, 1)), "2026-04")
    assert blad.value.kod == "jpk.brak_nadwyzki_otwarcia"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0
    assert not list(tmp_path.rglob("*.xml"))
