"""Funkcje pomocnicze dla wariantów stanów w `zrzuty_gui.py` (
rozdz. 4).

Wydzielone do OSOBNEGO modułu, bez żadnego efektu ubocznego przy samym
imporcie — `zrzuty_gui.py` sam takiego rozdzielenia nie ma: jego docstring
wprost mówi, że przy imporcie zasila piaskownicę i uruchamia
`QApplication.exec`, więc nie da się go zaimportować w teście bez
odpalenia całego biegu ze zrzutami. Ten moduł, w odróżnieniu, składa się
wyłącznie z definicji — bezpieczny do załadowania w `pytest` (patrz
`tests/test_scripts_zrzuty_stany.py`) i do zaimportowania z
`zrzuty_gui.py`, który stawia katalog `scripts/` na `sys.path[0]`
(domyślne zachowanie CPython dla `python scripts/zrzuty_gui.py`).

Dwie funkcje, dwa najtańsze warianty z dziewięciu stanów
:

* `utworz_baze_pusta` — stan 3 (pusty pierwotny): świeża, zmigrowana, ale
  NIEZASILONA baza. Najtańszy ze wszystkich, bo to bieg bez `_zasiej`.
* `pull_ksef_zerwany` — stan 6 (usługa zewnętrzna niedostępna): podmiennik
  polecenia, nie zasiew — rzuca `httpx.ConnectError`, dokładnie tę
  podklasę `httpx.TransportError`, którą `screens/faktury_zakup.py::_blad`
  odróżnia od odmowy KSeF (patrz tam, komentarz „Stan 6, nie stan 5")."""

from __future__ import annotations

from pathlib import Path

import httpx

from eliczydlo.core import db


def utworz_baze_pusta(sciezka_bazy: Path) -> None:
    """Stan 3 (pusty pierwotny) — świeża baza SQLite, zmigrowana do
    ostatniej wersji, bez ani jednego wiersza zasiewu. Woła dokładnie te
    same dwie funkcje co start prawdziwego programu na pustym katalogu
    (`db.polacz` + `db.migruj`), więc pokazuje TEN SAM stan startowy, jaki
    zobaczyłby właściciel przy pierwszym uruchomieniu — nie przybliżenie.

    Idempotentna: drugie wywołanie na tej samej ścieżce nie pada
    (`db.migruj` pomija migracje już zastosowane, patrz jej docstring)."""
    conn = db.polacz(sciezka_bazy)
    try:
        db.migruj(conn)
    finally:
        conn.close()


def pull_ksef_zerwany(*_args: object, **_kwargs: object) -> None:
    """Podmiennik `polecenia.wykonaj_ksef_pull` dla stanu 6 (usługa
    zewnętrzna niedostępna: „dane
    lokalne nadal widoczne; wyszarza się tylko to, co wymaga sieci").

    Przyjmuje i odrzuca DOWOLNE argumenty — `WatekBazy.run` woła każde
    polecenie jako `polecenie(cfg, conn, *args, kontekst=..., **kwargs)`
    (patrz `gui/watek_bazy.py`), a ten podmiennik ma się wywrócić
    WYŁĄCZNIE zamierzonym `httpx.ConnectError`, nigdy `TypeError` o
    niespodziewanym argumencie."""
    raise httpx.ConnectError(
        "DEMO — P3: symulacja zerwanego połączenia z KSeF."
    )
