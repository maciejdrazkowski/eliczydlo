"""Ostrzeżenia kart doradcy: format wpisów w `scripts/karty_ostrzezenia` i plan partii kart."""

from __future__ import annotations

import tomllib
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
OSTRZEZENIA = SRC / "scripts" / "karty_ostrzezenia"

# Partie kart z ostrzeżeniami idą po krokach kart, bo skrypt kart wymaga nakładki. Suma i brak powtórzeń pilnują, że żadna karta nie zniknie z podziału.
PARTIE: tuple[tuple[str, ...], ...] = (
    tuple([f"A{n:02d}" for n in range(1, 14)] + ["B01"]),
    tuple(f"B{n:02d}" for n in range(2, 12)),
    tuple([f"C{n:02d}" for n in range(1, 11)] + ["L07", "L08", "L10", "L12"]),
    tuple(f"J{n:02d}" for n in range(1, 11)),
    tuple([f"L{n:02d}" for n in range(1, 7)] + ["L16", "M05", "M06"]),
    tuple([f"H{n:02d}" for n in range(8, 11)] + [f"I{n:02d}" for n in range(1, 6)]),
    tuple([f"I{n:02d}" for n in range(6, 9)] + ["L09", "L11"] + [f"M{n:02d}" for n in range(1, 5)]),
    tuple(f"D{n:02d}" for n in range(1, 9)),
    tuple([f"E{n:02d}" for n in range(1, 9)] + ["I09"]),
    tuple(f"F{n:02d}" for n in range(1, 13)),
    tuple(f"G{n:02d}" for n in range(1, 12)),
    tuple(["D09", "D10"] + [f"H{n:02d}" for n in range(1, 8)] + ["H11"] + [f"K{n:02d}" for n in range(1, 5)] + ["L13", "L14", "L15"]),
    tuple(f"N{n:02d}" for n in range(1, 11)),
)

POLA_WPISU = frozenset({"pole", "numer", "poczatek", "podstawa", "bez_przepisu", "usun"})

KATALOG_KART = SRC / "eliczydlo" / "moduly" / "doradca" / "karty"
_BEZ_PRZEPISU = "Jeszcze nie połączone z przepisem."
# Liczba zdań bez połączenia w katalogu kart. Spada, gdy karta dostaje wpisy, a rośnie tylko wtedy, gdy scalenie dodaje kartę bez pliku ostrzeżeń.
DO_POLACZENIA = 0


def test_do_polaczenia_zgadza_sie_z_katalogiem() -> None:
    liczba = sum(plik.read_text(encoding="utf-8").count(_BEZ_PRZEPISU) for plik in sorted(KATALOG_KART.glob("*.toml")))
    assert liczba == DO_POLACZENIA


def test_partie_maja_141_kart_bez_powtorzen() -> None:
    kody = [kod for partia in PARTIE for kod in partia]
    assert [len(partia) for partia in PARTIE] == [14, 10, 14, 10, 9, 8, 9, 8, 9, 12, 11, 17, 10]
    assert len(kody) == 141
    assert len(set(kody)) == 141


def test_wpis_ma_dokladnie_jedno_z_podstawa_bez_przepisu_usun() -> None:
    for plik in sorted(OSTRZEZENIA.glob("*.toml")):
        dane = tomllib.loads(plik.read_text(encoding="utf-8"))
        for wpis in dane.get("wpis", []):
            assert set(wpis) <= POLA_WPISU, f"{plik.name}: obce pole {set(wpis) - POLA_WPISU}"
            wybrane = [k for k in ("podstawa", "bez_przepisu", "usun") if k in wpis]
            assert len(wybrane) == 1, f"{plik.name} {wpis['pole']} {wpis['numer']}: {wybrane}"


def test_pole_i_numer_wpisu() -> None:
    for plik in sorted(OSTRZEZENIA.glob("*.toml")):
        dane = tomllib.loads(plik.read_text(encoding="utf-8"))
        klucze = [(w["pole"], w["numer"]) for w in dane.get("wpis", [])]
        assert len(klucze) == len(set(klucze)), plik.name
        for pole, numer in klucze:
            assert pole in {"mity", "poza_skala"}, plik.name
            assert isinstance(numer, int) and numer >= 1, plik.name


def test_podstawa_ma_trzy_czesci_i_niepusty_cytat() -> None:
    for plik in sorted(OSTRZEZENIA.glob("*.toml")):
        dane = tomllib.loads(plik.read_text(encoding="utf-8"))
        for wpis in dane.get("wpis", []):
            for podstawa in wpis.get("podstawa", []):
                czesci = [c.strip() for c in podstawa.split(" | ")]
                assert len(czesci) == 3, f"{plik.name}: {podstawa}"
                assert czesci[2], f"{plik.name}: pusty cytat"


def test_poczatek_ma_najwyzej_40_znakow() -> None:
    for plik in sorted(OSTRZEZENIA.glob("*.toml")):
        dane = tomllib.loads(plik.read_text(encoding="utf-8"))
        for wpis in dane.get("wpis", []):
            assert 0 < len(wpis["poczatek"]) <= 40, plik.name
