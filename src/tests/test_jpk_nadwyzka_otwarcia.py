"""P_39 bez deklaracji w programie (C029#5): wpis człowieka albo odmowa, nigdy zgadywanie zera.

Kwoty policzone ręcznie: nadwyżka wpisana 4 500 zł, deklaracja za luty 800 zł, deklaracja za marzec 1 200 zł,
wpis kwartalny 2 500 zł. Bez poprawki (stary `_p62_poprzedniej_deklaracji`, P_39 = 0 albo najstarsza
deklaracja w programie) każdy test poniżej jest czerwony: brak wyjątku, brak funkcji zapisu albo zła kwota.
"""

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.jpk import dane as jpk_dane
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


def test_bez_deklaracji_i_bez_wpisu_zbierz_odmawia_z_kodem(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_dane.zbierz(conn, "2026-04")
    assert blad.value.kod == "jpk.brak_nadwyzki_otwarcia"


def test_wpisana_kwota_trafia_do_p39_bez_deklaracji_w_programie(conn):
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("4500"))
    assert jpk_dane.zbierz(conn, "2026-04").p_39_nadwyzka_z_poprzedniej == Decimal("4500")


def test_wpisane_zero_jest_kwota_i_nie_odmawia(conn):
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("0"))
    assert jpk_dane.zbierz(conn, "2026-04").p_39_nadwyzka_z_poprzedniej == Decimal("0")


def test_luka_w_ciagu_nie_bierze_starszej_deklaracji_tylko_odmawia(conn):
    # Za luty deklaracja w programie (800 zł), za marzec nie wygenerowano. Stary kod dawał 800 zł po cichu.
    _deklaracja_v7m(conn, "2026-02", "800")
    with pytest.raises(NieprawidloweDaneError):
        jpk_dane.zbierz(conn, "2026-04")


def test_deklaracja_za_poprzedni_miesiac_ma_pierwszenstwo_przed_wpisem(conn):
    _deklaracja_v7m(conn, "2026-03", "1200")
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("9999"))
    assert jpk_dane.zbierz(conn, "2026-04").p_39_nadwyzka_z_poprzedniej == Decimal("1200")


def test_kwartal_bez_deklaracji_za_poprzedni_kwartal_odmawia_a_wpis_daje_kwote(conn):
    with pytest.raises(NieprawidloweDaneError):
        jpk_dane.zbierz_kwartal(conn, "2026-06")
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-06", Decimal("2500"))
    dane = jpk_dane.zbierz_kwartal(conn, "2026-06")
    assert dane.kwartal_dane.p_39_nadwyzka_z_poprzedniej == Decimal("2500")


def test_zly_okres_i_kwota_ujemna_odmawiaja_przed_zapisem(conn):
    with pytest.raises(NieprawidloweDaneError):
        jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-13", Decimal("0"))
    with pytest.raises(NieprawidloweDaneError):
        jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("-1"))
    assert jpk_dane.nadwyzka_otwarcia(conn, "2026-04") is None


class _CfgStartu:
    """Konfiguracja z samą datą startu działalności. Profil podatkowy pokrywa okresy testu,
    więc status VAT z configu nie jest czytany."""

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
    assert dane.p_39_nadwyzka_z_poprzedniej == Decimal("0")
    assert jpk_dane.nadwyzka_otwarcia(conn, "2026-04") is None


def test_firma_od_pierwszego_kwartalu_ma_p39_zero_w_deklaracji_kwartalnej(conn):
    _profil_czynny_od(conn, date(2026, 4, 1))
    dane = jpk_dane.zbierz_kwartal(conn, "2026-06", cfg=_CfgStartu(date(2026, 4, 1)))
    assert dane.kwartal_dane.p_39_nadwyzka_z_poprzedniej == Decimal("0")


def test_firma_starsza_bez_deklaracji_odmawia_jpk_bez_zgadywania(conn):
    _profil_czynny_od(conn, date(2026, 1, 1))
    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_dane.zbierz(conn, "2026-04", cfg=_CfgStartu(date(2026, 1, 1)))
    assert blad.value.kod == "jpk.brak_nadwyzki_otwarcia"


def test_nieznana_data_startu_nie_daje_zera(conn):
    _profil_czynny_od(conn, date(2026, 4, 1))
    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_dane.zbierz(conn, "2026-04", cfg=_CfgStartu(None))
    assert blad.value.kod == "jpk.brak_nadwyzki_otwarcia"
