"""Zmiana danych JDG w CEIDG: data w dzienniku zdarzeń i jeden termin 7 dni.

Termin jest nieprzesuwany: 6.03.2027 (sobota) daje 13.03.2027 (sobota) bez przesunięcia.
Dowód idzie przez `terminy_podmiotu`, czyli tę samą listę, którą widzi skrzynka i pulpit.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db, dziennik
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zmiana_danych_podmiotu as uslugi_zmiana
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)


def _zaloz(tmp_path: Path, forma_prawna: str):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / forma_prawna,
        kontekst=kontekst_testowy("zmiana danych: założenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Zmiana danych",
        data_rozpoczecia=_START,
        forma_prawna=forma_prawna,
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    return cfg, conn


@pytest.fixture
def jdg(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "jdg")
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "sp_zoo")
    yield cfg, conn
    conn.close()


def _zapisz(cfg, conn, dzien: date) -> None:
    uslugi_zmiana.zapisz(cfg, conn, dzien, kontekst=kontekst_testowy("zmiana danych"))


def _wpisy_zmian(conn) -> int:
    return sum(
        1
        for wpis in dziennik.wpisy(conn, encja=uslugi_zmiana.ENCJA)
        if wpis["operacja"] == uslugi_zmiana.OPERACJA
    )


def test_zmiana_3_03_2027_daje_jeden_termin_10_03_2027_wniosku_w_ceidg(jdg):
    cfg, conn = jdg
    _zapisz(cfg, conn, date(2027, 3, 3))

    terminy = uslugi_zmiana.terminy(conn)

    # 3.03.2027 + 7 dni (art. 15 ust. 1 pkt 1 lit. a ustawy o CEIDG) = 10.03.2027.
    assert [dzien for dzien, _ in terminy] == [date(2027, 3, 10)]
    [(_, opis)] = terminy
    assert opis.startswith("Wniosek o zmianę wpisu w CEIDG (aktualizuje też dane zgłoszenia NIP)")


def test_zmiana_6_03_2027_termin_13_03_nie_przesuwa_sie_z_soboty(jdg):
    cfg, conn = jdg
    assert date(2027, 3, 13).weekday() == 5  # sobota: bez przesunięcia wypada tu dokładnie
    _zapisz(cfg, conn, date(2027, 3, 6))

    daty = {dzien for dzien, _ in uslugi_zmiana.terminy(conn)}

    assert daty == {date(2027, 3, 13)}


def test_termin_zmiany_jest_w_terminach_podmiotu_bez_przesuniecia(jdg):
    cfg, conn = jdg
    _zapisz(cfg, conn, date(2027, 3, 6))

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 3, 1))

    trafienia = [t for t in terminy if t.data == date(2027, 3, 13)]
    assert len(trafienia) == 1
    assert all(t.data_ustawowa == date(2027, 3, 13) for t in trafienia)


def test_termin_znika_po_dniu_terminu(jdg):
    cfg, conn = jdg
    _zapisz(cfg, conn, date(2027, 3, 3))

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 3, 11))

    assert not [t for t in terminy if t.data == date(2027, 3, 10)]


def test_ta_sama_data_drugi_raz_jest_odmowa_i_nie_dopisuje_wpisu(jdg):
    cfg, conn = jdg
    _zapisz(cfg, conn, date(2027, 3, 3))

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, date(2027, 3, 3))

    assert blad.value.kod == "podmiot.zmiana_danych_juz_wpisana"
    assert _wpisy_zmian(conn) == 1


def test_spolka_nie_wpisuje_zmiany_w_ceidg(spolka):
    cfg, conn = spolka

    with pytest.raises(KsiegiError) as blad:
        _zapisz(cfg, conn, date(2027, 3, 3))

    assert blad.value.kod == "podmiot.zmiana_danych_tylko_jdg"
    assert _wpisy_zmian(conn) == 0


def test_zmiana_danych_wpisuje_polecenie_zrodlo_i_powod_do_dziennika(jdg):
    cfg, conn = jdg
    kontekst = kontekst_testowy("zmiana danych z okna")

    uslugi_zmiana.zapisz(cfg, conn, date(2027, 3, 3), kontekst=kontekst)

    wpis = [w for w in dziennik.wpisy(conn, encja=uslugi_zmiana.ENCJA) if w["operacja"] == uslugi_zmiana.OPERACJA][-1]
    assert (wpis["command_id"], wpis["source"], wpis["reason"]) == (kontekst.command_id, "test", "zmiana danych z okna")


def test_zmiana_danych_odmawia_bazy_innego_podmiotu(jdg):
    cfg, conn = jdg

    with pytest.raises(BazaError):
        uslugi_zmiana.zapisz(cfg, conn, date(2027, 3, 3), kontekst=kontekst_testowy("obca baza", nip="1111111111"))

    assert _wpisy_zmian(conn) == 0
