"""Blokada starej bazy: tylko zajętość daje `baza_w_uzyciu`, a inne błędy SQLite zachowują swój kod.

Baza to prawdziwy plik SQLite w katalogu tymczasowym. Połączenie podmieniam tylko tam, gdzie trzeba
wywołać konkretny błąd albo sprawdzić, że zostało zamknięte. Baza zostaje w trybie DELETE: w WAL
`BEGIN EXCLUSIVE` nie blokuje czytania, więc zajętość nie wystąpiłaby.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import blokada
from eliczydlo.silnik import baza
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.stan_firmy import sciezka_nowej, sciezka_znacznika

# Zapytanie, którym blokada sprawdza, czy plik się otwiera
ZAPYTANIE_SPRAWDZAJACE = "SELECT COUNT(*) FROM sqlite_master"


class _Polaczenie:
    """Połączenie do prawdziwej bazy. Zapytanie sprawdzające zgłasza prawdziwy błąd SQLite, nie zajętość."""

    def __init__(self, conn: sqlite3.Connection, *, zepsute_sprawdzenie: bool) -> None:
        self._conn = conn
        self._zepsute = zepsute_sprawdzenie
        self.zamkniete = False

    def setconfig(self, opcja: int, wartosc: bool) -> None:
        self._conn.setconfig(opcja, wartosc)

    def execute(self, sql: str, parametry: tuple[object, ...] = ()) -> sqlite3.Cursor:
        if self._zepsute and sql == ZAPYTANIE_SPRAWDZAJACE:
            # Brak tabeli to błąd SQLite o kodzie SQLITE_ERROR, a nie zajętość
            return self._conn.execute("SELECT * FROM brak_tabeli")
        return self._conn.execute(sql, parametry)

    def close(self) -> None:
        self.zamkniete = True
        self._conn.close()


def _baza(sciezka: Path) -> None:
    # Prawdziwa baza w trybie DELETE, bo uzupełnienie znacznika otwiera ją pod blokadą
    polaczenie = sqlite3.connect(sciezka)
    polaczenie.execute("CREATE TABLE t (x INTEGER)")
    polaczenie.close()


def _podmien_otwarcie(monkeypatch: pytest.MonkeyPatch, *, zepsute_sprawdzenie: bool) -> list[_Polaczenie]:
    oryginalne = baza.otworz_wylacznie
    utworzone: list[_Polaczenie] = []

    def otworz(plik: Path) -> _Polaczenie:  # type: ignore[return-value]
        polaczenie = _Polaczenie(oryginalne(plik), zepsute_sprawdzenie=zepsute_sprawdzenie)
        utworzone.append(polaczenie)
        return polaczenie

    monkeypatch.setattr(baza, "otworz_wylacznie", otworz)
    return utworzone


def test_inny_blad_sqlite_nie_staje_sie_zajetoscia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara = tmp_path / "eliczydlo.db"
    _baza(stara)
    polaczenia = _podmien_otwarcie(monkeypatch, zepsute_sprawdzenie=True)

    # Kod błędu zostaje SQLite-owy: wołający nie dostaje „baza w użyciu”, a połączenie jest zamknięte
    with pytest.raises(sqlite3.OperationalError) as blad:
        blokada.zablokuj(stara)
    assert not isinstance(blad.value, Odmowa)
    assert polaczenia[0].zamkniete


def test_uszkodzony_plik_zamyka_polaczenie_i_nie_jest_zajetoscia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara = tmp_path / "eliczydlo.db"
    stara.write_bytes(b"to nie jest baza SQLite" * 100)
    polaczenia = _podmien_otwarcie(monkeypatch, zepsute_sprawdzenie=False)

    with pytest.raises(sqlite3.DatabaseError) as blad:
        blokada.zablokuj(stara)
    assert not isinstance(blad.value, Odmowa)
    # Połączenie nie zostaje otwarte po błędzie, bo inaczej blokuje plik dla następnych prób
    assert polaczenia and polaczenia[0].zamkniete


def test_uzupelnij_znacznik_otwarcia_nie_radzi_zamykac_programow_przy_innym_bledzie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stara = tmp_path / "eliczydlo.db"
    _baza(stara)
    _podmien_otwarcie(monkeypatch, zepsute_sprawdzenie=True)

    with pytest.raises(Odmowa) as blad:
        blokada.uzupelnij_znacznik_otwarcia(stara)
    assert blad.value.kod == "przeniesienie.znacznik_nieuzupelniony"
    # Zamknięcie innych programów nie naprawi uszkodzenia ani braku prawa zapisu
    assert "Zamknij" not in blad.value.co_dalej


def test_zajeta_baza_pomija_znacznik_bez_bledu(tmp_path: Path) -> None:
    stara = tmp_path / "eliczydlo.db"
    _baza(stara)
    _baza(sciezka_nowej(stara))
    # Zajęcie bez blokady w Pythonie: inne połączenie trzyma bazę na wyłączność
    trzymajacy = sqlite3.connect(stara, isolation_level=None)
    trzymajacy.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(Odmowa) as blad:
            blokada.zablokuj(stara)
        assert blad.value.kod == "przeniesienie.baza_w_uzyciu"
        # Zajętość jest pomijana: nie ma wyjątku, a znacznik się nie zapisuje
        blokada.uzupelnij_znacznik(stara)
        assert not sciezka_znacznika(stara).exists()
    finally:
        trzymajacy.execute("ROLLBACK")
        trzymajacy.close()

    # Kontrola: to samo uzupełnienie bez trzymającego połączenia zapisuje znacznik, więc brak znacznika wyżej to zajętość
    blokada.uzupelnij_znacznik(stara)
    assert sciezka_znacznika(stara).exists()
