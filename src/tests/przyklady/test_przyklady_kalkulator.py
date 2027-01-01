"""Kalkulator przelicza ręczny rachunek z pliku i wskazuje krok, który się nie zgadza."""

from __future__ import annotations

from pathlib import Path

import pytest

from przyklady.format import wczytaj
from przyklady.kalkulator import sprawdz_rachunek

WZORCE = Path(__file__).resolve().parent / "wzorce"
PLIKI = sorted(p for p in WZORCE.glob("*/*/*.toml") if p.stem != "opis")

NAGLOWEK = """\
na_dzien = 2027-01-31
[cechy]
forma = "JDG"
ksiega = "KPIR"
opodatkowanie = "SKALA"
vat = "CZYNNY"
"""

OPIS_SUMA = """\
pytanie = "Ile wynosi suma kwot z danych?"
dzien = "dzien_zdarzenia"

[pola]
kwota_a = "pierwsza kwota"
kwota_b = "druga kwota"

[kwoty]
suma = "suma kwot"

[ustalenia]

[odmowy]
"""

OPIS_JEDEN = """\
pytanie = "Ile wynosi jeden plus stawka?"
dzien = "dzien_zdarzenia"

[pola]

[kwoty]
suma = "suma jedynki i stawki"

[ustalenia]

[odmowy]
"""

OPIS_USTAL = """\
pytanie = "Czy kwota jest wnioskiem bez przepisu?"
dzien = "dzien_zdarzenia"

[pola]
kwota_a = "kwota"

[kwoty]

[ustalenia]
ok = "wniosek"

[odmowy]
"""


def _wzorzec(modul: str, regula: str, nr: str) -> str:
    return (WZORCE / modul / regula / f"{nr}.toml").read_text(encoding="utf-8")


def _zapisz(katalog: Path, modul: str, regula: str, tresc: str, opis: str | None = None) -> Path:
    """Zapisuje przykład i opis w układzie `<modul>/<regula>/001.toml`."""
    folder = katalog / modul / regula
    folder.mkdir(parents=True)
    if opis is None:
        opis = (WZORCE / modul / regula / "opis.toml").read_text(encoding="utf-8")
    (folder / "opis.toml").write_text(opis, encoding="utf-8")
    plik = folder / "001.toml"
    plik.write_text(tresc, encoding="utf-8")
    return plik


def _podmien(tresc: str, stare: str, nowe: str) -> str:
    assert tresc.count(stare) == 1, stare
    return tresc.replace(stare, nowe)


@pytest.mark.parametrize("plik", PLIKI, ids=lambda p: "/".join(p.parts[-3:]))
def test_wzorzec_rachunek_jest_zgodny(plik: Path) -> None:
    assert sprawdz_rachunek(wczytaj(plik)) == ()


def test_podatek_od_nadwyzki_3200_65_zamiast_3200_64_wskazuje_krok(tmp_path: Path) -> None:
    tresc = _podmien(
        _wzorzec("pit", "zaliczka_skala", "001"),
        'wynik = "3200.64"',
        'wynik = "3200.65"',
    )
    plik = _zapisz(tmp_path, "pit", "zaliczka_skala", tresc)

    bledy = sprawdz_rachunek(wczytaj(plik))

    assert len(bledy) == 1
    assert "rachunek.podatek_od_nadwyzki.wynik" in bledy[0]


def test_zaliczka_6022_tylko_w_wyniku_wskazuje_wynik(tmp_path: Path) -> None:
    # Zmiana tylko w [wynik]: rachunek zostaje przy 6021, a [sprawdzenie] też, więc oba miejsca zgłaszają różnicę.
    tresc = _podmien(
        _wzorzec("pit", "zaliczka_skala", "001"),
        'zaliczka = "6021"\n\n[autor]',
        'zaliczka = "6022"\n\n[autor]',
    )
    plik = _zapisz(tmp_path, "pit", "zaliczka_skala", tresc)

    bledy = sprawdz_rachunek(wczytaj(plik))

    assert len(bledy) == 2
    assert "wynik.zaliczka" in bledy[0]
    assert "sprawdzenie" in bledy[1]


def test_termin_2027_06_22_w_kroku_wskazuje_krok(tmp_path: Path) -> None:
    tresc = _podmien(
        _wzorzec("pit", "termin_zaliczki_miesiecznej", "001"),
        "wynik = 2027-06-21",
        "wynik = 2027-06-22",
    )
    plik = _zapisz(tmp_path, "pit", "termin_zaliczki_miesiecznej", tresc)

    bledy = sprawdz_rachunek(wczytaj(plik))

    assert len(bledy) == 1
    assert "rachunek.termin.wynik" in bledy[0]


def test_termin_2027_06_22_w_ustaleniach_wskazuje_ustalenie(tmp_path: Path) -> None:
    # Zmiana tylko w [ustalenia]: [sprawdzenie] zostaje przy 21.06, więc autor też zgłasza różnicę.
    tresc = _podmien(
        _wzorzec("pit", "termin_zaliczki_miesiecznej", "001"),
        "termin = 2027-06-21\n\n[autor]",
        "termin = 2027-06-22\n\n[autor]",
    )
    plik = _zapisz(tmp_path, "pit", "termin_zaliczki_miesiecznej", tresc)

    bledy = sprawdz_rachunek(wczytaj(plik))

    assert len(bledy) == 2
    assert "ustalenia.termin" in bledy[0]
    assert "sprawdzenie" in bledy[1]


def test_pole_dane_nieuzyte_w_rachunku_wskazuje_pole(tmp_path: Path) -> None:
    opis = _podmien(
        (WZORCE / "pit" / "prog_zaliczki" / "opis.toml").read_text(encoding="utf-8"),
        "[pola]\n",
        '[pola]\nzbedne = "pole bez użycia w rachunku"\n',
    )
    tresc = _podmien(
        _wzorzec("pit", "prog_zaliczki", "001"),
        "[dane]\n",
        '[dane]\nzbedne = "1"\n',
    )
    plik = _zapisz(tmp_path, "pit", "prog_zaliczki", tresc, opis)

    bledy = sprawdz_rachunek(wczytaj(plik))

    assert len(bledy) == 1
    assert "dane.zbedne" in bledy[0]


def test_jeden_i_suma_z_0_23_daje_1_23(tmp_path: Path) -> None:
    # Przepis jest fikcyjny: test sprawdza tylko arytmetykę `jeden` i `suma`.
    tresc = (
        'opis = "Jeden plus stawka daje 1,23."\n'
        + NAGLOWEK
        + """[[fakt]]
id = "stawka"
klucz = "vat.stawka_fikcyjna"
wartosc = "0.23"
podstawy = [1]
[[podstawa]]
eli = "DU/1900/1"
jednostka = "art. 1"
cytat = "stawka podatku wynosi 23 %"
[[rachunek]]
krok = "jeden"
dzialanie = "jeden"
z = []
wynik = "1"
podstawy = [1]
[[rachunek]]
krok = "suma"
dzialanie = "suma"
z = ["krok.jeden", "fakt.stawka"]
wynik = "1.23"
podstawy = [1]
[wynik]
suma = "1.23"
"""
    )
    plik = _zapisz(tmp_path, "testy", "arytmetyka", tresc, OPIS_JEDEN)

    assert sprawdz_rachunek(wczytaj(plik)) == ()


def test_suma_600_i_400_bez_faktow_i_podstaw_daje_1000(tmp_path: Path) -> None:
    tresc = (
        'opis = "Dwie kwoty z danych dają sumę bez przepisu."\n'
        + NAGLOWEK
        + """[dane]
kwota_a = "600.00"
kwota_b = "400.00"
[[rachunek]]
krok = "suma"
dzialanie = "suma"
z = ["dane.kwota_a", "dane.kwota_b"]
wynik = "1000.00"
podstawy = []
[wynik]
suma = "1000.00"
"""
    )
    plik = _zapisz(tmp_path, "testy", "arytmetyka", tresc, OPIS_SUMA)

    assert sprawdz_rachunek(wczytaj(plik)) == ()


def test_ustal_bez_podstawy_jest_bledem(tmp_path: Path) -> None:
    tresc = (
        'opis = "Wniosek bez przepisu."\n'
        + NAGLOWEK
        + """[dane]
kwota_a = "600.00"
[[rachunek]]
krok = "ok"
dzialanie = "ustal"
z = ["dane.kwota_a"]
wynik = true
podstawy = []
[ustalenia]
ok = true
"""
    )
    plik = _zapisz(tmp_path, "testy", "arytmetyka", tresc, OPIS_USTAL)

    bledy = sprawdz_rachunek(wczytaj(plik))

    assert any("rachunek.ok" in blad and "podstawy" in blad for blad in bledy)
