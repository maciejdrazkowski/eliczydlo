"""Dowód przy odtworzeniu: kolumna bez wyniku, literówka w aliasie i wiersz przypięty do nieistniejącego starego numeru.

Bazy są fikcyjne i leżą w katalogu tymczasowym. Oczekiwane różnice wpisano ręcznie, nie liczy ich kod.
"""

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.przeniesienie.dowod import DowodTabeli, RoznicaKomorki, dowod
from eliczydlo.przeniesienie.opis import OpisModulu, OpisTabeli, TypKolumny

STARA = "CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT, kwota TEXT);"
NOWA = (
    "CREATE TABLE kontrahent_nowy (id INTEGER PRIMARY KEY, nazwa TEXT, kwota_gr INTEGER);"
    "CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER);"
)
# Klucz idzie z przeniesienie_id, bo tylko tak wiersz nowej bazy wskazuje swój stary numer.
ODTWORZENIE = (
    "SELECT CAST(m.stare_id AS INTEGER) AS id, k.nazwa, kwota_tekst(k.kwota_gr) AS kwota "
    "FROM kontrahent_nowy k JOIN przeniesienie_id m "
    "ON m.nowa_tabela = 'kontrahent_nowy' AND m.nowe_id = k.id AND m.stara_tabela = 'kontrahent'"
)
KOLUMNY = {"id": TypKolumny.CALKOWITA, "nazwa": TypKolumny.TEKST, "kwota": TypKolumny.KWOTA}
STARE = [(1, "Anna", "100.00")]
NOWE = [(1, "Anna", 10000)]
MAPA = [("kontrahent", "1", "kontrahent_nowy", 1)]


def _opis(
    odtworzenie: str = ODTWORZENIE,
    kolumny: dict[str, TypKolumny] = KOLUMNY,
    nieodtworzone: dict[str, str] | None = None,
) -> OpisModulu:
    tabela = OpisTabeli(
        stara="kontrahent",
        nowe=("kontrahent_nowy",),
        klucz=("id",),
        odtworzenie=odtworzenie,
        kolumny=kolumny,
        chwile={},
        nieodtworzone=nieodtworzone or {},
    )
    return OpisModulu(tabele=(tabela,), kontrole=(), blokady_cofniecia=())


def _baza(plik: Path, schemat: str, dane: list[tuple[str, tuple[object, ...]]]) -> Path:
    conn = sqlite3.connect(plik)
    try:
        conn.executescript(schemat)
        for tabela, wartosci in dane:
            znaki = ", ".join("?" * len(wartosci))
            conn.execute(f"INSERT INTO {tabela} VALUES ({znaki})", wartosci)
        conn.commit()
    finally:
        conn.close()
    return plik


def _dowod(
    tmp_path: Path,
    opis: OpisModulu,
    stare: list[tuple[object, ...]] = STARE,
    nowe: list[tuple[object, ...]] = NOWE,
    mapa: list[tuple[object, ...]] = MAPA,
) -> DowodTabeli:
    kopia = _baza(tmp_path / "stara.sqlite", STARA, [("kontrahent", w) for w in stare])
    nowa = _baza(
        tmp_path / "nowa.sqlite",
        NOWA,
        [("kontrahent_nowy", w) for w in nowe] + [("przeniesienie_id", m) for m in mapa],
    )
    (wynik,) = dowod(kopia, nowa, (opis,))
    return wynik


def test_bez_zmian_dowod_przechodzi(tmp_path: Path) -> None:
    assert _dowod(tmp_path, _opis()).zgodna


def test_literowka_w_aliasie_daje_blad(tmp_path: Path) -> None:
    # `kwotaa` zamiast `kwota`: kolumna opisu znika z odtworzenia, a dowód nie może tego pominąć po cichu.
    odtworzenie = ODTWORZENIE.replace("AS kwota ", "AS kwotaa ")

    with pytest.raises(ValueError, match="nie zwraca kolumn kwota, a opis nie podaje powodu"):
        _dowod(tmp_path, _opis(odtworzenie=odtworzenie))


def test_kolumna_bez_wyniku_z_powodem_nie_jest_porownywana(tmp_path: Path) -> None:
    wynik = _dowod(
        tmp_path,
        _opis(
            odtworzenie="SELECT CAST(m.stare_id AS INTEGER) AS id, k.nazwa FROM kontrahent_nowy k "
            "JOIN przeniesienie_id m ON m.nowa_tabela = 'kontrahent_nowy' AND m.nowe_id = k.id AND m.stara_tabela = 'kontrahent'",
            nieodtworzone={"kwota": "kwota jest objęta kontrolą sum, a nowa tabela nie ma tej kolumny"},
        ),
    )

    assert wynik.roznice == ()


def test_entity_id_bez_wyniku_nie_jest_bledem(tmp_path: Path) -> None:
    kolumny = {**KOLUMNY, "entity_id": TypKolumny.ENTITY_ID}

    assert _dowod(tmp_path, _opis(kolumny=kolumny)).zgodna


def test_wiersz_przypiety_do_nieistniejacego_starego_numeru_daje_roznice(tmp_path: Path) -> None:
    wynik = _dowod(
        tmp_path,
        _opis(),
        nowe=[(1, "Anna", 10000), (2, "Anna", 10000)],
        mapa=[("kontrahent", "1", "kontrahent_nowy", 1), ("kontrahent", "99", "kontrahent_nowy", 2)],
    )

    assert wynik.roznice == (
        RoznicaKomorki("kontrahent", "99", "*", "brak w starej tabeli", "wiersz w odtworzeniu"),
    )
