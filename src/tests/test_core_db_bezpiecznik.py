"""Testy bezpiecznika `core.db.polacz`: pod pytest zapis do bazy POZA
katalogiem tymczasowym systemu jest zablokowany bez jawnego opt-in
(patrz `eliczydlo/core/db.py`, docstring
`ZapisDoProdukcjiWTestachError`).

Testy NIE dotykają prawdziwego repo — żeby przetestować gałąź
"ścieżka POZA katalogiem tymczasowym", podszywamy się pod
`tempfile.gettempdir` (monkeypatch), więc nawet ścieżka fizycznie
leżąca pod `tmp_path` może na potrzeby testu udawać "produkcyjną"."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from eliczydlo.core import db


def test_polacz_pod_pytest_blokuje_sciezke_spoza_tmp_bez_optin(tmp_path, monkeypatch):
    # PYTEST_CURRENT_TEST jest już ustawione przez sam pytest — nie
    # trzeba go symulować. Podszywamy tylko gettempdir, żeby ścieżka
    # w tmp_path (fizycznie bezpieczna) na potrzeby TEGO testu wyglądała
    # jak leżąca POZA katalogiem tymczasowym.
    inny_tmp = tmp_path / "udawany-gettempdir"
    inny_tmp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(inny_tmp))

    sciezka_wygladajaca_na_produkcje = tmp_path / "wyglada-jak-repo" / "eliczydlo.db"

    with pytest.raises(db.ZapisDoProdukcjiWTestachError) as exc_info:
        db.polacz(sciezka_wygladajaca_na_produkcje)

    komunikat = str(exc_info.value)
    assert "ELICZYDLO_DOPUSC_PRODUKCJE_W_TESTACH" in komunikat
    assert "tmp_path" in komunikat
    # Dowód, że blokada zadziałała PRZED otwarciem/utworzeniem pliku —
    # nie tylko rzuciła wyjątek, ale i nic nie zapisała na dysk.
    assert not sciezka_wygladajaca_na_produkcje.exists()
    assert not sciezka_wygladajaca_na_produkcje.parent.exists()


def test_polacz_z_jawnym_optin_przechodzi(tmp_path, monkeypatch):
    inny_tmp = tmp_path / "udawany-gettempdir"
    inny_tmp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(inny_tmp))
    monkeypatch.setenv(db.ZMIENNA_DOPUSC_PRODUKCJE_W_TESTACH, "1")

    sciezka = tmp_path / "wyglada-jak-repo" / "eliczydlo.db"
    conn = db.polacz(sciezka)
    try:
        assert sciezka.exists()
    finally:
        conn.close()


def test_polacz_normalnie_pod_tmp_path_dziala_bez_zadnego_optin(tmp_path):
    # Domyślne, codzienne użycie testów w tym repo (wszystkie inne testy
    # tak robią) — bezpiecznik nie może tego blokować.
    sciezka = tmp_path / "test.db"
    conn = db.polacz(sciezka)
    try:
        assert sciezka.exists()
    finally:
        conn.close()


def test_bezpiecznik_nieaktywny_poza_pytest(tmp_path, monkeypatch):
    # Symulacja "nie jesteśmy pod pytest": usuwamy PYTEST_CURRENT_TEST
    # z env na czas jednego wywołania. Ścieżka POZA (udawanym) tmp
    # musi mimo to przejść, bo bezpiecznik dotyczy WYŁĄCZNIE pytest.
    inny_tmp = tmp_path / "udawany-gettempdir"
    inny_tmp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(inny_tmp))
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    sciezka = tmp_path / "wyglada-jak-repo" / "eliczydlo.db"
    conn = db.polacz(sciezka)
    try:
        assert sciezka.exists()
    finally:
        conn.close()


def test_regresja_incydentu_25_08_2026_config_bez_argumentow_pod_pytest(monkeypatch):
    """Odtworzenie DOKŁADNIE tego, co się stało: `config.wczytaj` bez
    żadnego argumentu (stare, "niewinne" wywołanie z CLI/scratchu) pod
    pytest, bez `ELICZYDLO_CONFIG` — szukanie w górę i tak znajduje
    prawdziwe repo, `cfg.sciezka("baza_danych")` wskazuje na prawdziwą
    `dane/eliczydlo.db`. Przed poprawką `db.polacz` na tej ścieżce po
    prostu by ją otworzył/utworzył. Teraz MUSI rzucić, i to zanim
    dotknie dysku — żadnego monkeypatcha `gettempdir`, prawdziwy
    katalog tymczasowy systemu naprawdę nie zawiera prawdziwego repo."""
    from eliczydlo.core import config

    monkeypatch.delenv(config.ZMIENNA_SRODOWISKOWA_CONFIG, raising=False)

    cfg = config.wczytaj()  # dokładnie to wywołanie — wywołanie bez ustawionej zmiennej
    sciezka_produkcyjna = cfg.sciezka("baza_danych")
    # to naprawdę prawdziwe repo: korzeń liczony od położenia tego pliku
    # (src/tests/ → korzeń), a nie po nazwie katalogu, bo repo żyje też
    # w worktree `eliczydlo-wt-*` i w katalogu CI na serwerze
    korzen_repo = Path(__file__).resolve().parents[2]
    assert sciezka_produkcyjna.resolve().is_relative_to(korzen_repo)

    with pytest.raises(db.ZapisDoProdukcjiWTestachError):
        db.polacz(sciezka_produkcyjna)
