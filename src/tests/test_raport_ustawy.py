"""Testy `zmiany_ustawy.raport` i polecenia `mapa_prawa.py --ustawa`: jeden test na każdy punkt „Przyjęcie” kroku N15-3-15.

Teksty 1541 i 1098 są w `dane/ustawy/` (FC-8). Pozostałe przypadki piszą tekst w teście, z wartościami z opisu kroku.
Miejsca w programie są fikcyjne i podaje je test.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import mapa_prawa  # noqa: E402
import zmiany_ustawy as zu  # noqa: E402
from mapa_prawa import Miejsce, RodzajMiejsca  # noqa: E402

DANE = Path(__file__).resolve().parent / "dane" / "ustawy"

PIT_ELI = "DU/1991/350"
CIT_ELI = "DU/1992/86"
RYCZALT_ELI = "DU/1998/930"
ORDYNACJA_ELI = "DU/1997/926"
PROBNY_ELI = "DU/2026/9001"

PIT = "Ustawa z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych."
CIT = "Ustawa z dnia 15 lutego 1992 r. o podatku dochodowym od osób prawnych"
RYCZALT = (
    "Ustawa z dnia 20 listopada 1998 r. o zryczałtowanym podatku dochodowym od niektórych "
    "przychodów osiąganych przez osoby fizyczne."
)
ORDYNACJA = "Ustawa z dnia 29 sierpnia 1997 r. Ordynacja podatkowa."

TYTUL_1541 = (
    "Ustawa z dnia 22 października 2026 r. o zmianie ustawy o podatku dochodowym od osób fizycznych, "
    "ustawy o podatku dochodowym od osób prawnych oraz ustawy o zryczałtowanym podatku dochodowym "
    "od niektórych przychodów osiąganych przez osoby fizyczne"
)
TYTUL_1098 = "Ustawa z dnia 3 lipca 2026 r. o osobistych kontach inwestycyjnych"
TYTUL_PROBNY = "Ustawa z dnia 10 czerwca 2026 r. o zmianie ustawy o podatku dochodowym od osób fizycznych."

AKTY_1541 = {PIT_ELI: PIT, CIT_ELI: CIT, RYCZALT_ELI: RYCZALT}
AKTY_1098 = {ORDYNACJA_ELI: ORDYNACJA, RYCZALT_ELI: RYCZALT, PIT_ELI: PIT}
AKTY_PROBNE = {PIT_ELI: PIT}

NAGLOWEK_NOWE = "Nowe przepisy i zmiany bez miejsca w programie"
NAGLOWEK_POPRAWA = "Do poprawy w programie"
NAGLOWEK_KARTY = "Karty, sposoby i ostrzeżenia do sprawdzenia"
NAGLOWEK_NIEODCZYTANE = "Nieodczytane, do ręcznego sprawdzenia"
NAGLOWKI = (NAGLOWEK_NOWE, NAGLOWEK_POPRAWA, NAGLOWEK_KARTY, NAGLOWEK_NIEODCZYTANE)

# Dane fikcyjne. Jeden punkt zmienia art. 27 ust. 1 PIT, a art. 999 ma tylko uchylenie.
TEKST_ZMIANA_27 = (
    "Art. 1. W ustawie z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych "
    "wprowadza się następujące zmiany:\n"
    "1) w art. 27 w ust. 1 otrzymuje brzmienie:\n"
    "„1. Podatek wynosi 12% podstawy obliczenia.”;\n"
)
TEKST_PROBNY = TEKST_ZMIANA_27 + "2) w art. 999 uchyla się.\n"
TEKST_KARTA_26GB = (
    "Art. 1. W ustawie z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych "
    "wprowadza się następujące zmiany:\n"
    "1) w art. 26gb ust. 2 otrzymuje brzmienie:\n"
    "„2. Nowy tekst.”.\n"
)
TEKST_NIEODCZYTANY = TEKST_ZMIANA_27 + "2) to zdanie nie ma czasownika zmiany.\n"
TEKST_WEJSCIE = TEKST_ZMIANA_27 + "Art. 2. Ustawa wchodzi w życie z dniem 1 stycznia 2027 r.\n"

POLECENIE_AKTY_TOML = f"""
[[akt]]
eli = "{PIT_ELI}"
tytul = "{PIT}"

[[akt]]
eli = "{PROBNY_ELI}"
tytul = "{TYTUL_PROBNY}"
[[akt.tekst]]
eli_tekstu = "{PROBNY_ELI}"
rodzaj = "T"
stan_prawny = 2026-06-10
plik = "akty/DU-2026-9001/DU-2026-9001-T/tekst.txt"
"""


def _tekst(nazwa: str) -> str:
    return (DANE / nazwa).read_text(encoding="utf-8")


def _dzialy(tresc: str) -> dict[str, list[str]]:
    """Wiersze pod każdym nagłówkiem działu, w kolejności z treści. Pierwsza linia to wejście w życie."""
    dzialy: dict[str, list[str]] = {}
    biezacy: list[str] | None = None
    for linia in tresc.splitlines()[1:]:
        if linia in NAGLOWKI:
            biezacy = dzialy.setdefault(linia, [])
        elif biezacy is not None:
            biezacy.append(linia)
    return dzialy


def _wiersze_aktow(tresc: str) -> list[str]:
    """Wiersze zmian: każdy kończy się pełną listą aktu, więc liczy się po tym dopisku."""
    return [linia for linia in tresc.splitlines() if "| pełna lista: " in linia]


def test_10_1_du_2026_1541_dwanascie_wierszy_dodanie_w_pierwszym_dziale() -> None:
    wszystkie = (
        Miejsce(RodzajMiejsca.WARTOSC, "pit.przychod", PIT_ELI, "art. 26 ust. 1"),
        Miejsce(RodzajMiejsca.KARTA, "B02", RYCZALT_ELI, "art. 11 ust. 1"),
    )
    wynik = zu.raport(TYTUL_1541, _tekst("du-2026-1541.txt"), AKTY_1541, wszystkie)
    assert len(_wiersze_aktow(wynik.tresc)) == 12
    dzialy = _dzialy(wynik.tresc)
    assert next(iter(dzialy)) == NAGLOWEK_NOWE
    nowe = dzialy[NAGLOWEK_NOWE]
    assert any(w.startswith(f"{PIT_ELI}, art. 52jb, DODANIE") for w in nowe)
    assert any(w.startswith(f"{CIT_ELI}, art. 38eb, DODANIE") for w in nowe)
    assert wynik.etykiety == ("nowa-mozliwosc",)
    assert wynik.odczytano


def test_10_2_nowa_ustawa_ma_pierwszy_wiersz_i_etykiete() -> None:
    tekst = _tekst("du-2026-1098.txt")
    # Własne artykuły to te, które nie zaczynają się od „W ustawie z dnia”, bo tylko one opisują nowe przepisy.
    wlasne = len(
        re.findall(r"^Art\. \d+[a-z]*\. (?!W ustawie z dnia )", tekst.replace("\f", "\n"), flags=re.MULTILINE)
    )
    wynik = zu.raport(TYTUL_1098, tekst, AKTY_1098, ())
    assert _dzialy(wynik.tresc)[NAGLOWEK_NOWE][0] == f"Nowa ustawa: {TYTUL_1098}, {wlasne} własnych artykułów."
    assert wynik.etykiety == ("nowa-mozliwosc",)


def test_10_3_zmiana_do_poprawy_i_uchylenie_bez_miejsca() -> None:
    wszystkie = (Miejsce(RodzajMiejsca.WARTOSC, "pit.skala", PIT_ELI, "art. 27 ust. 1"),)
    wynik = zu.raport(TYTUL_PROBNY, TEKST_PROBNY, AKTY_PROBNE, wszystkie)
    dzialy = _dzialy(wynik.tresc)
    assert list(dzialy) == [NAGLOWEK_NOWE, NAGLOWEK_POPRAWA]
    uchylenie = dzialy[NAGLOWEK_NOWE]
    assert len(uchylenie) == 1
    assert uchylenie[0].startswith(f"{PIT_ELI}, art. 999, UCHYLENIE")
    assert "| miejsca:" not in uchylenie[0]
    zmiana = dzialy[NAGLOWEK_POPRAWA]
    assert len(zmiana) == 1
    assert zmiana[0].startswith(f"{PIT_ELI}, art. 27, ZMIANA, ust. 1,")
    assert "| miejsca: WARTOSC pit.skala | pełna lista:" in zmiana[0]
    assert wynik.etykiety == ()


def test_10_4_zmiana_znanego_tylko_karcie_idzie_do_kart() -> None:
    wszystkie = (Miejsce(RodzajMiejsca.KARTA, "B01", PIT_ELI, "art. 26gb ust. 2"),)
    wynik = zu.raport(TYTUL_PROBNY, TEKST_KARTA_26GB, AKTY_PROBNE, wszystkie)
    dzialy = _dzialy(wynik.tresc)
    assert list(dzialy) == [NAGLOWEK_KARTY]
    assert len(dzialy[NAGLOWEK_KARTY]) == 1
    assert "| miejsca: KARTA B01 | pełna lista:" in dzialy[NAGLOWEK_KARTY][0]


def test_10_5_dziesiec_miejsc_bez_dopisku_a_jedenascie_z_i_jeszcze_1() -> None:
    dziesiec = tuple(Miejsce(RodzajMiejsca.WARTOSC, f"pit.k{i}", PIT_ELI, f"art. 27 ust. {i}") for i in range(1, 11))
    wiersz = _dzialy(zu.raport(TYTUL_PROBNY, TEKST_ZMIANA_27, AKTY_PROBNE, dziesiec).tresc)[NAGLOWEK_POPRAWA][0]
    assert "i jeszcze" not in wiersz
    assert all(f"WARTOSC pit.k{i}" in wiersz for i in range(1, 11))

    jedenascie = (*dziesiec, Miejsce(RodzajMiejsca.WARTOSC, "pit.k11", PIT_ELI, "art. 27 ust. 11"))
    wiersz = _dzialy(zu.raport(TYTUL_PROBNY, TEKST_ZMIANA_27, AKTY_PROBNE, jedenascie).tresc)[NAGLOWEK_POPRAWA][0]
    assert "; i jeszcze 1 | pełna lista:" in wiersz
    assert "pit.k11" not in wiersz


def test_10_6_pusty_tekst_nie_jest_odczytany() -> None:
    wynik = zu.raport(TYTUL_PROBNY, "", AKTY_PROBNE, ())
    assert wynik.odczytano is False
    assert wynik.etykiety == ()
    assert "do ręcznego sprawdzenia" in wynik.tresc


def test_10_7_nieodczytany_punkt_jest_w_ostatnim_dziale() -> None:
    wynik = zu.raport(TYTUL_PROBNY, TEKST_NIEODCZYTANY, AKTY_PROBNE, ())
    dzialy = _dzialy(wynik.tresc)
    assert next(reversed(dzialy)) == NAGLOWEK_NIEODCZYTANE
    assert dzialy[NAGLOWEK_NIEODCZYTANE] == ["2) to zdanie nie ma czasownika zmiany."]


def test_10_8_wejscie_w_zycie_przed_pierwszym_dzialem() -> None:
    # Zmiana art. 27 ma miejsce w programie, więc trafia do „Do poprawy”; bez miejsca poszłaby do nowych przepisów.
    miejsce = (Miejsce(RodzajMiejsca.WARTOSC, "pit.k1", PIT_ELI, "art. 27 ust. 1"),)
    wynik = zu.raport(TYTUL_PROBNY, TEKST_WEJSCIE, AKTY_PROBNE, miejsce)
    linie = wynik.tresc.splitlines()
    assert linie[0] == "Ustawa wchodzi w życie z dniem 1 stycznia 2027 r."
    assert linie[1] == NAGLOWEK_POPRAWA


def test_polecenie_ustawa_drukuje_raport_z_zapisanego_tekstu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "przepisy" / "dane").mkdir(parents=True)
    (tmp_path / "przepisy" / "akty.toml").write_text(POLECENIE_AKTY_TOML, encoding="utf-8")
    plik = tmp_path / "akty" / "DU-2026-9001" / "DU-2026-9001-T" / "tekst.txt"
    plik.parent.mkdir(parents=True)
    plik.write_text(TEKST_PROBNY, encoding="utf-8")
    monkeypatch.setenv("ELICZYDLO_AKTY_ELI", str(tmp_path))
    monkeypatch.setattr(mapa_prawa, "karty", SimpleNamespace(katalog=lambda: ()))
    monkeypatch.setattr(mapa_prawa, "sposoby", SimpleNamespace(katalog=lambda: ()))

    assert mapa_prawa.main(["--ustawa", PROBNY_ELI], katalog=tmp_path) == 0
    akty = {PIT_ELI: PIT, PROBNY_ELI: TYTUL_PROBNY}
    assert capsys.readouterr().out == zu.raport(TYTUL_PROBNY, TEKST_PROBNY, akty, ()).tresc + "\n"


def test_polecenie_ustawa_bez_zapisanego_tekstu_konczy_sie_bledem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "przepisy" / "dane").mkdir(parents=True)
    (tmp_path / "przepisy" / "akty.toml").write_text(POLECENIE_AKTY_TOML, encoding="utf-8")
    monkeypatch.setenv("ELICZYDLO_AKTY_ELI", str(tmp_path))
    monkeypatch.setattr(mapa_prawa, "karty", SimpleNamespace(katalog=lambda: ()))
    monkeypatch.setattr(mapa_prawa, "sposoby", SimpleNamespace(katalog=lambda: ()))

    assert mapa_prawa.main(["--ustawa", PROBNY_ELI], katalog=tmp_path) == 1
    assert "Brak pliku tekstu" in capsys.readouterr().out
