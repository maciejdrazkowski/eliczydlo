"""`konta.magazyn` — `web.db` i jednorazowe tokeny operacji lokalnych."""

from __future__ import annotations

import os
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.bledy import KontoError
from eliczydlo.konta import magazyn

TOKEN = "t" * 32


@pytest.fixture
def web(tmp_path: Path):
    conn = magazyn.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def test_schemat_zakladany_raz_i_wersjonowany(tmp_path):
    sciezka = tmp_path / "web.db"
    magazyn.otworz(sciezka).close()
    conn = magazyn.otworz(sciezka)
    try:
        tabele = {w[0] for w in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"konto", "drugi_skladnik", "sesja", "token_operacji", "dziennik_logowan"} <= tabele
        assert conn.execute("PRAGMA user_version").fetchone()[0] == magazyn.WERSJA_SCHEMATU
    finally:
        conn.close()


def test_plik_nowszy_niz_program_to_odmowa(tmp_path):
    sciezka = tmp_path / "web.db"
    surowe = sqlite3.connect(sciezka)
    surowe.execute(f"PRAGMA user_version = {magazyn.WERSJA_SCHEMATU + 1}")
    surowe.close()
    with pytest.raises(KontoError, match="nowszy|wersji"):
        magazyn.otworz(sciezka)


def test_drugi_post_z_tym_samym_tokenem_dostaje_wynik_pierwszego(web):
    """ dla operacji lokalnej: jeden skutek, drugi POST widzi wynik."""
    skutki = []

    def post() -> dict[str, object]:
        stan = magazyn.zarezerwuj_token(web, TOKEN)
        if stan.stan == "nowy":
            skutki.append("zaksiegowano")
            wynik: dict[str, object] = {"wpis_kpir": 17}
            magazyn.zakoncz_token(web, TOKEN, wynik)
            return wynik
        assert stan.stan == "zakonczony" and stan.wynik is not None
        return stan.wynik

    assert post() == {"wpis_kpir": 17}
    assert post() == {"wpis_kpir": 17}
    assert skutki == ["zaksiegowano"]


def test_token_w_toku_nie_pozwala_wykonac_drugi_raz(web):
    assert magazyn.zarezerwuj_token(web, TOKEN).stan == "nowy"
    assert magazyn.zarezerwuj_token(web, TOKEN).stan == "w_toku"


def test_zakonczenie_bez_rezerwacji_albo_drugi_raz_to_odmowa(web):
    with pytest.raises(KontoError):
        magazyn.zakoncz_token(web, TOKEN, {"x": 1})
    magazyn.zarezerwuj_token(web, TOKEN)
    magazyn.zakoncz_token(web, TOKEN, {"blad": "miesiąc zamknięty"})
    with pytest.raises(KontoError):
        magazyn.zakoncz_token(web, TOKEN, {"x": 2})
    assert magazyn.zarezerwuj_token(web, TOKEN).wynik == {"blad": "miesiąc zamknięty"}


def test_krotki_token_to_odmowa(web):
    with pytest.raises(KontoError):
        magazyn.zarezerwuj_token(web, "krotki")


def test_dziennik_logowan(web):
    magazyn.zapisz_logowanie(
        web,
        teraz=datetime(2026, 10, 1, 12, 0, 0, 123456, tzinfo=UTC),
        login="wlasciciel",
        adres="203.0.113.7",
        klucz_adresu="203.0.113.7",
        etap="haslo",
        wynik="odmowa",
        powod="zle_haslo",
    )
    assert magazyn.dziennik_logowan(web) == [
        magazyn.WpisLogowania(
            "2026-10-01T12:00:00.123Z", "wlasciciel", "203.0.113.7", "203.0.113.7", "haslo", "odmowa", "zle_haslo"
        )
    ]


def test_migracja_schematu_1_do_biezacego(tmp_path):
    """`web.db` założony programem (schemat 1) dociąga się do bieżącego
    bez utraty wpisów dziennika i tokenów operacji."""
    sciezka = tmp_path / "web.db"
    surowe = sqlite3.connect(sciezka, isolation_level=None)
    for instrukcja in magazyn._MIGRACJE[1].split(";"):
        if instrukcja.strip():
            surowe.execute(instrukcja)
    surowe.execute("PRAGMA user_version = 1")
    surowe.execute("INSERT INTO dziennik_logowan (login, adres, wynik) VALUES ('x', '198.51.100.1', 'odmowa')")
    surowe.execute(f"INSERT INTO token_operacji (token, stan) VALUES ('{TOKEN}', 'w_toku')")
    surowe.close()
    conn = magazyn.otworz(sciezka)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == magazyn.WERSJA_SCHEMATU
        wpis = magazyn.dziennik_logowan(conn)[0]
        assert (wpis.login, wpis.etap, wpis.klucz_adresu) == ("x", "haslo", "")
        assert magazyn.zarezerwuj_token(conn, TOKEN).stan == "w_toku"
        tabele = {w[0] for w in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"kod_zapasowy", "link_rejestracji", "sesja"} <= tabele
    finally:
        conn.close()


def test_znacznik_czasu_wymaga_strefy():
    with pytest.raises(KontoError):
        magazyn.ts(datetime(2026, 10, 1))
    chwila = datetime(2026, 10, 1, 12, 0, 0, 5000, tzinfo=UTC)
    assert magazyn.z_ts(magazyn.ts(chwila)) == chwila


@pytest.mark.skipif(os.name == "nt", reason="prawa POSIX: serwer, nie laptop")
def test_swiezy_web_db_i_wal_zapisywalne_dla_grupy(tmp_path):
    """Usługa strony zakłada `web.db`, a `konto-zaloz` (inny użytkownik, ta
    sama grupa) do niego pisze: przy `UMask=0007` plik i `-wal` mają `0660`."""
    sciezka = tmp_path / "web.db"
    poprzednia = os.umask(0o007)
    try:
        conn = magazyn.otworz(sciezka)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS proba_praw (x)")
            for plik in (sciezka, sciezka.with_name("web.db-wal")):
                assert stat.S_IMODE(plik.stat().st_mode) == 0o660, plik.name
        finally:
            conn.close()
    finally:
        os.umask(poprzednia)


@pytest.mark.skipif(os.name == "nt", reason="prawa POSIX: serwer, nie laptop")
def test_otworz_nie_zmienia_praw_istniejacego_pliku(tmp_path):
    # Ustawiam 0600 po pierwszym otwarciu, a drugie otwarcie ma to zostawić. Gdyby `otworz` robiło chmod
    # na 0660 przy każdym wejściu, konto-zaloz (inny użytkownik) dostałoby PermissionError na cudzym pliku.
    sciezka = tmp_path / "web.db"
    magazyn.otworz(sciezka).close()
    sciezka.chmod(0o600)
    magazyn.otworz(sciezka).close()
    assert stat.S_IMODE(sciezka.stat().st_mode) == 0o600
