"""CLI `podatki ulga-skladkowa --byly-pracodawca`: odpowiedź o byłego pracodawcę
trafia do zapisu ulgi na start, a brak odpowiedzi albo odpowiedź „tak” to odmowa
z komunikatem i bez wiersza w kartotece. Ta sama funkcja co okno i strona."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from tests.test_pit36l_xml import _config


def _baza(tmp_path: Path) -> tuple[Path, int]:
    plik_config = _config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    oid = podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 40 00",
        obowiazuje_od=date(2026, 1, 13),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=("zdrowotne",),
    )
    conn.close()
    return plik_config, oid


def _ulga(plik_config: Path, oid: int, *dodatkowe: str) -> list[str]:
    return [
        "--config", str(plik_config), "podatki", "ulga-skladkowa",
        "--okres-ubezpieczenia", str(oid), "--rodzaj", "ulga_na_start",
        "--od", "2026-01-13", "--do", "2026-07-12",
        "--podstawa-prawna", "art. 18 ust. 1 ustawy", *dodatkowe,
    ]


def _liczba_ulg(plik_config: Path) -> int:
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return conn.execute("SELECT COUNT(*) FROM ulga_skladkowa").fetchone()[0]
    finally:
        conn.close()


def test_ulga_na_start_bez_odpowiedzi_odmawia(tmp_path: Path, capsys):
    plik_config, oid = _baza(tmp_path)

    kod = main(_ulga(plik_config, oid))

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wyjscie and "wymaga odpowiedzi" in wyjscie
    assert "Traceback" not in wyjscie
    assert _liczba_ulg(plik_config) == 0


def test_ulga_na_start_dla_bylego_pracodawcy_odmawia(tmp_path: Path, capsys):
    plik_config, oid = _baza(tmp_path)

    kod = main(_ulga(plik_config, oid, "--byly-pracodawca", "tak"))

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "nie przysługuje" in wyjscie
    assert _liczba_ulg(plik_config) == 0


def test_ulga_na_start_z_odpowiedzia_nie_zapisuje_wiersza(tmp_path: Path, capsys):
    plik_config, oid = _baza(tmp_path)

    kod = main(_ulga(plik_config, oid, "--byly-pracodawca", "nie"))

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "Zapisano ulgę składkową" in wyjscie
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wiersz = conn.execute("SELECT rodzaj, byly_pracodawca FROM ulga_skladkowa").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersz] == [("ulga_na_start", 0)]
