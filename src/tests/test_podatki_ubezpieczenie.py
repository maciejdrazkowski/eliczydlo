"""Testy `podatki.ubezpieczenie` (ekran 22, migracja 0026) — osoby
ubezpieczone, okresy podlegania, zakres składek i ulgi. Blokady
nakładania okresów i unikalności PESEL-u siedzą w schemacie (migracja
0026); te testy dowodzą czytelnego tłumaczenia kolizji."""

from __future__ import annotations

from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import pytest

from eliczydlo.core import db
from eliczydlo.podatki import ubezpieczenie as ub


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _osoba(conn, **nadpisz):
    pola = dict(imie="Jan", nazwisko="Kowalski", pesel="12345678901", rola="wlasciciel")
    pola.update(nadpisz)
    return ub.zapisz_ubezpieczonego(conn, **pola)


def _okres(conn, uid, **nadpisz):
    pola = dict(
        ubezpieczony_id=uid,
        kod_tytulu="05 11 00",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("zdrowotne",),
        podstawa_deklarowana=None,
    )
    pola.update(nadpisz)
    return ub.zapisz_okres(conn, **pola)


def test_zapisz_ubezpieczonego_zwraca_id(tmp_path, conn):
    uid = _osoba(conn)
    lista = ub.lista_ubezpieczonych(conn)
    assert len(lista) == 1
    assert lista[0].id == uid
    assert lista[0].pesel == "12345678901"


def test_duplikat_pesel_rzuca_czytelny_blad(tmp_path, conn):
    _osoba(conn, pesel="12345678901")
    with pytest.raises(PodatkiError, match="123456"):
        _osoba(conn, imie="Inny", nazwisko="Inny", pesel="12345678901")


def test_maskuj_pesel_pokazuje_szesc_pierwszych_cyfr(tmp_path, conn):
    assert ub.maskuj_pesel("87010112345") == "870101•••••"
    assert ub.maskuj_pesel("87010112345").count("•") == 5


def test_zapisz_okres_normalizuje_kod_tytulu(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid, kod_tytulu="05 11 00")

    okres = ub.okresy_osoby(conn, uid)[0]
    assert okres.id == oid
    assert okres.kod_tytulu == "051100"


def test_zapisz_okres_z_kodem_bez_spacji_daje_ten_sam_wynik(tmp_path, conn):
    uid = _osoba(conn)
    _okres(conn, uid, kod_tytulu="051100")

    assert ub.okresy_osoby(conn, uid)[0].kod_tytulu == "051100"


def test_zakres_skladek_zwraca_dokladnie_zapisane(tmp_path, conn):
    uid = _osoba(conn)
    _okres(conn, uid, zakres_skladek=("zdrowotne", "emerytalne", "rentowe"))

    okres = ub.okresy_osoby(conn, uid)[0]
    assert set(okres.zakres_skladek) == {"zdrowotne", "emerytalne", "rentowe"}


def test_okres_bez_zakresu_skladek_odmawia(tmp_path, conn):
    uid = _osoba(conn)
    with pytest.raises(NieprawidloweDaneError, match="przynajmniej jeden"):
        _okres(conn, uid, zakres_skladek=())


def test_nakladajace_sie_okresy_tej_samej_osoby_odmawiaja(tmp_path, conn):
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30))

    with pytest.raises(PodatkiError, match="nachodzi"):
        _okres(conn, uid, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)


def test_obowiazujacy_okres_brak_rzuca_blad(tmp_path, conn):
    uid = _osoba(conn)
    _okres(conn, uid, obowiazuje_od=date(2026, 6, 1), obowiazuje_do=None)

    with pytest.raises(PodatkiError, match="2026-01-01"):
        ub.obowiazujacy_okres(conn, ubezpieczony_id=uid, na_dzien=date(2026, 1, 1))


def test_obowiazujacy_okres_znajduje_otwarty(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)

    okr = ub.obowiazujacy_okres(conn, ubezpieczony_id=uid, na_dzien=date(2030, 1, 1))
    assert okr.id == oid


def test_ulga_na_start_w_granicy_szesciu_miesiecy_przechodzi(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="ulga_na_start",
        obowiazuje_od=date(2026, 1, 13),
        obowiazuje_do=date(2026, 7, 12),
        podstawa_prawna="art. 18 ust. 1 ustawy — Prawo przedsiębiorców",
    )
    assert ulga_id > 0


def test_ulga_na_start_dluzsza_niz_szesc_miesiecy_odmawia(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    with pytest.raises(NieprawidloweDaneError, match="6 miesięcy"):
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 13),
            obowiazuje_do=date(2026, 7, 14),
            podstawa_prawna="art. 18 ust. 1",
        )


def test_ulga_na_start_bez_daty_konca_odmawia(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    with pytest.raises(NieprawidloweDaneError, match="bezterminowo"):
        ub.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=oid,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 13),
            obowiazuje_do=None,
            podstawa_prawna="art. 18 ust. 1",
        )


def test_inny_rodzaj_ulgi_nie_podlega_limitowi_szesciu_miesiecy(tmp_path, conn):
    uid = _osoba(conn)
    oid = _okres(conn, uid)

    ulga_id = ub.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=oid,
        rodzaj="maly_zus_plus",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2027, 12, 31),
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych",
    )
    assert ulga_id > 0
    assert ub.ulgi_okresu(conn, oid)[0].rodzaj == "maly_zus_plus"
