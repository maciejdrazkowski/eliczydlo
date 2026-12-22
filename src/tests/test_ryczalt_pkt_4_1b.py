"""Punkt 4 z progiem 100 000 zł i punkt 1b oraz flaga podmiotu powiązanego w ewidencji
ryczałtu (`uslugi.ryczalt`, migracja 0117) na prawdziwej bazie.

Wartości oczekiwane liczone z art. 12 ust. 1 pkt 1 lit. b i pkt 4 (Dz.U. 2025 poz. 843,
zmiana Dz.U. 2026 poz. 1585 art. 3 pkt 3): 8,5 % do progu, 12,5 % od nadwyżki, od
1.01.2027 r. 15 % od nadwyżki dla podmiotu powiązanego i 17 % dla punktu 1b.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.podatki import ryczalt as podatki_ryczalt
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy
from tests.test_uslugi_ryczalt import _zbuduj_baze

DZISIAJ_2027 = date(2027, 12, 31)


@pytest.fixture
def baza(tmp_path):
    cfg, conn = _zbuduj_baze(tmp_path)
    yield cfg, conn
    conn.close()


def _wpisz(conn, *, data, kwota: str, punkt: str, powiazany: bool = False, dowod: str = "FV/1"):
    return uslugi_ryczalt.dodaj_przychod(
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=data,
        kwota=Decimal(kwota),
        punkt=punkt,
        numer_dowodu=dowod,
        data_wpisu=data,
        dzisiaj=DZISIAJ_2027,
        podmiot_powiazany=powiazany,
        # Testy punktu 4 dotyczą progów i stawek punktu 4, które obejmują najem prywatny.
        najem_prywatny=True if punkt == "4" else None,
    )


def _liczba_wierszy(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM ryczalt_przychod").fetchone()[0]


def test_punkt_4_stawka_zalezy_od_progu_narastajaco_w_roku(baza):
    _cfg, conn = baza
    # 60 000 zł po 8,5 % (60 000 do progu), 40 000 zł do progu równo (100 000 zł): 8,5 %.
    assert _wpisz(conn, data=date(2026, 3, 1), kwota="60000", punkt="4", dowod="FV/a").stawka_procent == "8.5"
    assert _wpisz(conn, data=date(2026, 6, 1), kwota="40000", punkt="4", dowod="FV/b").stawka_procent == "8.5"
    # Kolejny wpis w całości ponad próg: 12,5 %.
    assert _wpisz(conn, data=date(2026, 9, 1), kwota="10000", punkt="4", dowod="FV/c").stawka_procent == "12.5"
    assert _liczba_wierszy(conn) == 3


def test_punkt_4_wpis_przez_prog_odmawia_bez_zapisu(baza):
    _cfg, conn = baza
    _wpisz(conn, data=date(2026, 3, 1), kwota="60000", punkt="4", dowod="FV/a")
    with pytest.raises(PodatkiError) as blad:
        _wpisz(conn, data=date(2026, 6, 1), kwota="50000", punkt="4", dowod="FV/b")
    assert blad.value.kod == podatki_ryczalt.KOD_PKT_4_PROG
    assert _liczba_wierszy(conn) == 1


def test_punkt_4_wpis_wsteczny_przed_pozniejszym_odmawia(baza):
    _cfg, conn = baza
    _wpisz(conn, data=date(2026, 6, 1), kwota="1000", punkt="4", dowod="FV/a")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(conn, data=date(2026, 3, 1), kwota="1000", punkt="4", dowod="FV/b")
    assert blad.value.kod == "ryczalt.pkt_4_kolejnosc"
    assert _liczba_wierszy(conn) == 1


def test_punkt_4_podmiot_powiazany_ponad_prog_od_2027_15_procent(baza):
    _cfg, conn = baza
    _wpisz(conn, data=date(2027, 1, 5), kwota="100000", punkt="4", dowod="FV/a")
    wpis = _wpisz(conn, data=date(2027, 2, 5), kwota="10000", punkt="4", dowod="FV/b", powiazany=True)
    assert wpis.stawka_procent == "15"
    assert wpis.podmiot_powiazany is True


def test_punkt_4_flaga_przed_2027_odmawia(baza):
    _cfg, conn = baza
    with pytest.raises(PodatkiError) as blad:
        _wpisz(conn, data=date(2026, 3, 1), kwota="1000", punkt="4", dowod="FV/a", powiazany=True)
    assert blad.value.kod == podatki_ryczalt.KOD_PUNKT_OD_LAT
    assert _liczba_wierszy(conn) == 0


def test_punkt_1b_bez_flagi_odmawia_i_nie_zapisuje(baza):
    _cfg, conn = baza
    with pytest.raises(PodatkiError) as blad:
        _wpisz(conn, data=date(2027, 3, 1), kwota="1000", punkt="1b", dowod="FV/a")
    assert blad.value.kod == podatki_ryczalt.KOD_1B_BEZ_FLAGI
    assert _liczba_wierszy(conn) == 0


def test_punkt_1b_z_flaga_od_2027_17_procent(baza):
    _cfg, conn = baza
    wpis = _wpisz(conn, data=date(2027, 3, 1), kwota="1000", punkt="1b", dowod="FV/a", powiazany=True)
    assert wpis.stawka_procent == "17"
    assert wpis.podmiot_powiazany is True


def test_punkt_1b_w_2026_odmawia(baza):
    _cfg, conn = baza
    with pytest.raises(PodatkiError) as blad:
        _wpisz(conn, data=date(2026, 3, 1), kwota="1000", punkt="1b", dowod="FV/a", powiazany=True)
    assert blad.value.kod == podatki_ryczalt.KOD_PUNKT_OD_LAT
    assert _liczba_wierszy(conn) == 0


def test_korekta_dziedziczy_flage_i_stawke_punktu_4(baza):
    _cfg, conn = baza
    oryginal = _wpisz(conn, data=date(2027, 1, 5), kwota="100000", punkt="4", dowod="FV/a")
    wpis = _wpisz(conn, data=date(2027, 2, 5), kwota="10000", punkt="4", dowod="FV/b", powiazany=True)
    korekta = uslugi_ryczalt.skoryguj_przychod(
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wpis.id,
        kwota=Decimal("10000"),
        numer_dowodu="FV/b-k",
        data_uzyskania=date(2027, 2, 5),
        data_wpisu=date(2027, 2, 5),
        dzisiaj=DZISIAJ_2027,
    )
    assert korekta.stawka_procent == "15"
    assert korekta.podmiot_powiazany is True
    assert korekta.korygowany_id == wpis.id
    assert oryginal.id != wpis.id
