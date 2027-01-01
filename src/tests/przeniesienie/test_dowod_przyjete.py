"""Dowód przy przyjętej różnicy i przy podwojonym wierszu.

Przyjęta różnica zwalnia tylko swoją komórkę, a podwojony wiersz zawsze zostaje niezgodnością.
Wartości oczekiwane są wpisane ręcznie, nie liczone kodem.
"""

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.przeniesienie.cel import Pochodzenie, PrzyjetaRoznica
from eliczydlo.przeniesienie.dowod import DowodTabeli, RoznicaKomorki, dowod
from eliczydlo.przeniesienie.opis import OpisModulu, OpisTabeli, TypKolumny

STARA = "CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT, kwota TEXT);"
NOWA = (
    "CREATE TABLE kontrahent_nowy (id INTEGER PRIMARY KEY, nazwa TEXT, kwota_gr INTEGER);"
    "CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER);"
)
ODTWORZENIE = "SELECT id, nazwa, kwota_tekst(kwota_gr) AS kwota FROM kontrahent_nowy"

OPIS = OpisModulu(
    tabele=(
        OpisTabeli(
            stara="kontrahent",
            nowe=("kontrahent_nowy",),
            klucz=("id",),
            odtworzenie=ODTWORZENIE,
            kolumny={
                "id": TypKolumny.CALKOWITA,
                "nazwa": TypKolumny.TEKST,
                "kwota": TypKolumny.KWOTA,
            },
            chwile={},
        ),
    ),
    kontrole=(),
    blokady_cofniecia=(),
)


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
    stare: list[tuple[object, ...]],
    nowe: list[tuple[object, ...]],
    mapa: list[tuple[object, ...]],
    przyjete: tuple[PrzyjetaRoznica, ...] = (),
) -> DowodTabeli:
    kopia = _baza(tmp_path / "stara.sqlite", STARA, [("kontrahent", w) for w in stare])
    nowa = _baza(
        tmp_path / "nowa.sqlite",
        NOWA,
        [("kontrahent_nowy", w) for w in nowe] + [("przeniesienie_id", m) for m in mapa],
    )
    (wynik,) = dowod(kopia, nowa, (OPIS,), przyjete=przyjete)
    return wynik


STARA_ANNA = [(1, "Anna", "100.00")]
NOWA_ANIA = [(1, "Ania", 10000)]
MAPA_1 = [("kontrahent", "1", "kontrahent_nowy", 1)]


def _przyjeta(stare_id: str, kolumna: str) -> PrzyjetaRoznica:
    return PrzyjetaRoznica(Pochodzenie("kontrahent", stare_id), kolumna, "sprawa:nazwa")


def test_bez_przyjecia_zmiana_tekstu_to_jedna_niezgodnosc(tmp_path: Path) -> None:
    wynik = _dowod(tmp_path, STARA_ANNA, NOWA_ANIA, MAPA_1)

    assert wynik.roznice == (RoznicaKomorki("kontrahent", "1", "nazwa", "Anna", "Ania"),)


def test_przyjeta_zmiana_tekstu_nie_psuje_zgodnosci(tmp_path: Path) -> None:
    wynik = _dowod(tmp_path, STARA_ANNA, NOWA_ANIA, MAPA_1, przyjete=(_przyjeta("1", "nazwa"),))

    assert wynik.roznice == ()


def test_przyjecie_zwalnia_tylko_swoja_komorke(tmp_path: Path) -> None:
    wynik = _dowod(
        tmp_path,
        [(1, "Anna", "100.00"), (2, "Ola", "50.00")],
        [(1, "Ania", 10000), (2, "Ala", 5000)],
        [("kontrahent", "1", "kontrahent_nowy", 1), ("kontrahent", "2", "kontrahent_nowy", 2)],
        przyjete=(_przyjeta("1", "nazwa"),),
    )

    assert wynik.roznice == (RoznicaKomorki("kontrahent", "2", "nazwa", "Ola", "Ala"),)


def test_podwojony_wiersz_to_niezgodnosc(tmp_path: Path) -> None:
    wynik = _dowod(
        tmp_path,
        STARA_ANNA,
        [(1, "Anna", 10000), (2, "Anna", 10000)],
        [("kontrahent", "1", "kontrahent_nowy", 1), ("kontrahent", "1", "kontrahent_nowy", 2)],
    )

    assert wynik.roznice == (RoznicaKomorki("kontrahent", "1", "*", "wiersz", "podwojony w kontrahent_nowy"),)


def test_podwojony_wiersz_zostaje_mimo_przyjetej_roznicy(tmp_path: Path) -> None:
    wynik = _dowod(
        tmp_path,
        STARA_ANNA,
        [(1, "Ania", 10000), (2, "Ania", 10000)],
        [("kontrahent", "1", "kontrahent_nowy", 1), ("kontrahent", "1", "kontrahent_nowy", 2)],
        przyjete=(_przyjeta("1", "nazwa"),),
    )

    assert wynik.roznice == (RoznicaKomorki("kontrahent", "1", "*", "wiersz", "podwojony w kontrahent_nowy"),)


def test_przyjeta_roznica_w_kwocie_to_blad_programu(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="kwotowa"):
        _dowod(tmp_path, STARA_ANNA, NOWA_ANIA, MAPA_1, przyjete=(_przyjeta("1", "kwota"),))


def test_przyjeta_roznica_w_nieznanej_tabeli_to_blad_programu(tmp_path: Path) -> None:
    kopia = _baza(tmp_path / "stara.sqlite", STARA, [("kontrahent", w) for w in STARA_ANNA])
    nowa = _baza(tmp_path / "nowa.sqlite", NOWA, [("kontrahent_nowy", w) for w in NOWA_ANIA])
    przyjeta = PrzyjetaRoznica(Pochodzenie("inna_tabela", "1"), "nazwa", "sprawa:x")

    with pytest.raises(ValueError, match="nie ma w opisach"):
        dowod(kopia, nowa, (OPIS,), przyjete=(przyjeta,))


def test_podzial_okna_vat_przez_zmiane_nie_jest_podwojeniem(tmp_path: Path) -> None:
    # Zmiana statusu VAT dzieli profil na dwa wiersze profilu VAT. Drugi ma pochodzenie zmiana_ustawienia.
    # Prawdziwe podwojenie (dwa wiersze bez zmiany) zostaje zgłoszone.
    from eliczydlo.przeniesienie.dowod import _podwojone

    nowa = sqlite3.connect(tmp_path / "nowa_podzial.sqlite")
    nowa.executescript(
        "CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER);"
    )
    nowa.executemany(
        "INSERT INTO przeniesienie_id VALUES (?, ?, ?, ?)",
        [
            ("profil_podatkowy", "1", "profil_vat", 10),
            ("profil_podatkowy", "1", "profil_vat", 11),
            ("zmiana_ustawienia", "5", "profil_vat", 11),
            ("profil_podatkowy", "2", "profil_vat", 20),
            ("profil_podatkowy", "2", "profil_vat", 21),
        ],
    )
    try:
        assert _podwojone(nowa, "profil_podatkowy", ("profil_vat",)) == [("2", "profil_vat")]
    finally:
        nowa.close()
