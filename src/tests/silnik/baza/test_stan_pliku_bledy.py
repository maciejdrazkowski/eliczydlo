"""Stan pliku bazy dla strony: zajęta, uszkodzona, bez praw, błąd nośnika i nieznany błąd dają różne odmowy."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.silnik.baza import stan_pliku
from eliczydlo.silnik.baza.stan_pliku import StanBazy, powod_bazy, stan_bazy
from eliczydlo.silnik.odmowa import Odmowa


class _BladNosnika(sqlite3.OperationalError):
    # Kod rozszerzony jak z SQLite przy błędzie odczytu nośnika. Program bierze z niego kod podstawowy maską `& 0xFF`.
    sqlite_errorcode = sqlite3.SQLITE_IOERR_READ
    sqlite_errorname = "SQLITE_IOERR_READ"


@pytest.fixture
def config(tmp_path: Path) -> Path:
    sciezka = tmp_path / "config.toml"
    sciezka.write_text("", encoding="utf-8")
    return sciezka


@pytest.fixture
def plik(tmp_path: Path) -> Path:
    sciezka = tmp_path / "eliczydlo.ksiegi.sqlite"
    sqlite3.connect(sciezka).close()
    return sciezka


def _blad_zajecia(plik: Path) -> sqlite3.OperationalError:
    """Prawdziwy błąd SQLITE_BUSY: drugie połączenie trzyma wyłączną blokadę, a odczyt nie czeka."""
    trzyma = sqlite3.connect(plik, isolation_level=None)
    trzyma.execute("BEGIN EXCLUSIVE")
    try:
        proba = sqlite3.connect(plik, timeout=0, isolation_level=None)
        try:
            proba.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        except sqlite3.OperationalError as blad:
            return blad
        finally:
            proba.close()
    finally:
        trzyma.execute("ROLLBACK")
        trzyma.close()
    raise AssertionError("odczyt zajętej bazy nie zgłosił błędu")


def _blad_otwarcia(sciezka: Path) -> sqlite3.OperationalError:
    """Prawdziwy SQLITE_CANTOPEN: pliku w tej lokalizacji nie da się otworzyć, bo katalog nadrzędny nie istnieje."""
    try:
        sqlite3.connect(f"file:{sciezka.parent / 'brak' / 'baza.sqlite'}?mode=ro", uri=True)
    except sqlite3.OperationalError as blad:
        return blad
    raise AssertionError("otwarcie nieistniejącej bazy nie zgłosiło błędu")


def _nieznany_blad() -> sqlite3.OperationalError:
    try:
        sqlite3.connect(":memory:").execute("SELECT * FROM nie_ma_takiej_tabeli")
    except sqlite3.OperationalError as blad:
        return blad
    raise AssertionError("zapytanie do nieistniejącej tabeli nie zgłosiło błędu")


def test_brak_pliku_to_firma_brak_pliku(tmp_path: Path, config: Path) -> None:
    opis = powod_bazy(tmp_path / "brak.sqlite", config)

    assert opis is not None
    assert opis.kod == "firma.brak_pliku"


def test_plik_nie_bedacy_baza_to_uszkodzona(tmp_path: Path, config: Path) -> None:
    plik = tmp_path / "eliczydlo.ksiegi.sqlite"
    plik.write_bytes(b"to nie jest baza sqlite" * 100)

    opis = powod_bazy(plik, config)

    assert opis is not None
    assert opis.kod == "baza.uszkodzona"
    assert "uszkodzona" in opis.komunikat


def test_zajeta_baza_to_zajeta_a_nie_nieotwieralna(
    plik: Path, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blad = _blad_zajecia(plik)

    def zajeta(_polaczenie: sqlite3.Connection) -> tuple[str, ...]:
        raise blad

    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", zajeta)
    opis = powod_bazy(plik, config)

    assert opis is not None
    assert opis.kod == "baza.zajeta"
    assert "w użyciu" in opis.komunikat


def test_brak_praw_do_otwarcia_to_nieczytelna(
    plik: Path, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blad = _blad_otwarcia(plik)

    def bez_praw(_sciezka: Path, *, tylko_odczyt: bool = False) -> sqlite3.Connection:
        raise blad

    monkeypatch.setattr(stan_pliku, "otworz", bez_praw)
    opis = powod_bazy(plik, config)

    assert opis is not None
    assert opis.kod == "baza.nieczytelna"
    assert "prawa" in opis.co_dalej


def test_blad_nosnika_to_blad_nosnika(plik: Path, config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def nosnik(_polaczenie: sqlite3.Connection) -> tuple[str, ...]:
        raise _BladNosnika("disk I/O error")

    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", nosnik)
    opis = powod_bazy(plik, config)

    assert opis is not None
    assert opis.kod == "baza.blad_nosnika"
    assert "kontroli dysku" in opis.co_dalej


def test_nieznany_blad_sqlite_niesie_swoj_tekst(plik: Path, config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blad = _nieznany_blad()

    def nieznany(_polaczenie: sqlite3.Connection) -> tuple[str, ...]:
        raise blad

    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", nieznany)
    opis = powod_bazy(plik, config)

    assert opis is not None
    assert opis.kod == "baza.nieotwieralna"
    assert "no such table" in opis.komunikat


def test_odmowa_z_bazy_nowszej_niz_program_idzie_swoim_kodem(
    plik: Path, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def nowsza(_polaczenie: sqlite3.Connection) -> tuple[str, ...]:
        raise Odmowa(kod="baza.nowsza_niz_program", komunikat="Baza jest nowsza.", co_dalej="Zainstaluj nowszy program.")

    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", nowsza)
    opis = powod_bazy(plik, config)

    assert opis is not None
    assert opis.kod == "baza.nowsza_niz_program"


def test_stan_bazy_zajeta_to_awaria(plik: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blad = _blad_zajecia(plik)

    def zajeta(_polaczenie: sqlite3.Connection) -> tuple[str, ...]:
        raise blad

    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", zajeta)

    assert stan_bazy(plik) is StanBazy.AWARIA


def test_stan_bazy_nieznany_blad_idzie_dalej_jako_wyjatek(plik: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blad = _nieznany_blad()

    def nieznany(_polaczenie: sqlite3.Connection) -> tuple[str, ...]:
        raise blad

    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", nieznany)

    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        stan_bazy(plik)
