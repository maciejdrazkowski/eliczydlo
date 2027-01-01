"""Przeniesienie przy katalogu firmy bez prawa zapisu: blokada, znacznik i ostrzeżenia kopii.

Stara baza i katalog są fikcyjne i powstają w katalogu tymczasowym. Brak zapisu podstawia się w połączeniu
SQLite i w `os.access`, bo root ignoruje chmod. Odmowy przy `sprawdz` i `wykonaj` są w test_przelaczenie.py.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.operacje.blokada import brak_prawa_zapisu
from eliczydlo.przeniesienie import blokada, operacje, przelaczenie
from eliczydlo.przeniesienie.przelaczenie import WynikPrzelaczenia
from eliczydlo.silnik import baza
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.stan_firmy import StanFirmy

CONFIG = '[sciezki]\nbaza_danych = "eliczydlo.db"\n'
ZAKONCZONO = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc).isoformat()


@pytest.fixture
def firma(tmp_path: Path) -> Path:
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    conn = sqlite3.connect(tmp_path / "eliczydlo.db")
    try:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT)")
        conn.commit()
    finally:
        conn.close()
    return tmp_path


def _blad_sqlite() -> sqlite3.OperationalError:
    # Błąd z prawdziwego SQLite, bo `zajeta` czyta kod błędu, a zwykły wyjątek go nie ma.
    try:
        sqlite3.connect(":memory:").execute("SELECT * FROM brak_tabeli")
    except sqlite3.OperationalError as blad:
        return blad
    raise AssertionError("SQLite miał odrzucić zapytanie do brakującej tabeli.")


class _PolaczenieBezZapisu:
    def setconfig(self, *_: object) -> None:
        return None

    def execute(self, zapytanie: str) -> _PolaczenieBezZapisu:
        if zapytanie.startswith("SELECT COUNT"):
            # Tak SQLite zgłasza WAL, gdy nie może utworzyć pliku `-shm` w katalogu bez zapisu.
            raise _blad_sqlite()
        return self

    def close(self) -> None:
        return None


def test_zablokuj_na_katalogu_bez_zapisu_daje_odmowe_ze_sciezka(firma: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(baza, "otworz_wylacznie", lambda _plik: _PolaczenieBezZapisu())
    monkeypatch.setattr(blokada, "os", SimpleNamespace(access=lambda _sciezka, _tryb: False, W_OK=0))

    with pytest.raises(Odmowa) as blad:
        blokada.zablokuj(firma / "eliczydlo.db")

    assert blad.value.kod == "operacje.tylko_do_odczytu"
    assert str(firma) in blad.value.komunikat


def test_zablokuj_blad_sqlite_przy_zapisowym_katalogu_idzie_dalej(firma: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(baza, "otworz_wylacznie", lambda _plik: _PolaczenieBezZapisu())
    monkeypatch.setattr(blokada, "os", SimpleNamespace(access=lambda _sciezka, _tryb: True, W_OK=0))

    with pytest.raises(sqlite3.OperationalError):
        blokada.zablokuj(firma / "eliczydlo.db")


def test_znacznik_nie_ukrywa_braku_prawa_zapisu(firma: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def zablokuj(plik: Path) -> None:
        raise brak_prawa_zapisu(plik.parent)

    monkeypatch.setattr(blokada, "zablokuj", zablokuj)

    with pytest.raises(Odmowa) as blad:
        blokada.uzupelnij_znacznik(firma / "eliczydlo.db")

    assert blad.value.kod == "operacje.tylko_do_odczytu"


def test_znacznik_pomija_zajeta_baze_bez_bledu(firma: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def zablokuj(_plik: Path) -> None:
        raise Odmowa(kod=blokada.KOD_BAZA_W_UZYCIU, komunikat="Stara baza jest w użyciu.", co_dalej="Zamknij.")

    monkeypatch.setattr(blokada, "zablokuj", zablokuj)

    assert blokada.uzupelnij_znacznik(firma / "eliczydlo.db") is None


def test_nieczytelny_katalog_kopii_przy_powtorzeniu_daje_ostrzezenie(
    firma: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def kopie(_katalog: Path) -> tuple[object, ...]:
        raise PermissionError(13, "Odmowa dostępu", str(_katalog))

    monkeypatch.setattr(przelaczenie, "kopie", kopie)

    ostrzezenia = przelaczenie._brak_kopii_po_przelaczeniu(firma / "config.toml", ZAKONCZONO)

    assert len(ostrzezenia) == 1
    assert "Nie da się odczytać katalogu kopii" in ostrzezenia[0]


def test_zdanie_wykonaj_pokazuje_ostrzezenia_przelaczenia() -> None:
    wynik = WynikPrzelaczenia(
        stan_firmy=StanFirmy.NOWA,
        powtorzone=True,
        ostrzezenia=("Stara baza może być w użyciu.", "Nowe księgi nie mają kopii od przełączenia."),
    )

    zdanie = operacje._zdanie_przelaczenia(wynik)

    assert zdanie.startswith("Firma jest w nowych księgach po tym przełączeniu.")
    assert "Stara baza może być w użyciu." in zdanie
    assert "Nowe księgi nie mają kopii od przełączenia." in zdanie
