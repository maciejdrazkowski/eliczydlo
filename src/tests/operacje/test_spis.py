"""Spis kluczy operacji: `eliczydlo operacje [--json]`.

Rejestr programu jest pusty, więc spis sprawdza mały rejestr zbudowany w teście. Każda reguła spisu
ma próbę kontrolną: zepsuty spis musi dawać naruszenie, a nie zielony wynik.
"""

from __future__ import annotations

import json
import types
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from eliczydlo.operacje import cli
from eliczydlo.operacje.deklaracja import Operacja, Skutek, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar

ID = "0123456789abcdef0123456789abcdef"


@dataclass(frozen=True, slots=True)
class Brak:
    """Polecenie bez pól, bo spis nie czyta danych wejściowych."""


@dataclass(frozen=True, slots=True)
class Wynik:
    numer: str


# Dwanaście operacji z kształtem modułu próbnego: różne skutki, te same prefiksy modułów
OPERACJE_PROBNE: tuple[tuple[str, str, Skutek], ...] = (
    ("bank.rachunki", "Rachunki bankowe", Skutek.ODCZYT),
    ("bank.rachunek_dodaj", "Dodaj rachunek", Skutek.ZAPIS),
    ("vat.jpk_wyslij", "Wyślij JPK_V7M", Skutek.SIEC),
    ("faktury.zakup_zapisz", "Dodaj zakup", Skutek.ZAPIS),
    ("bank.rachunek_domyslny", "Ustaw domyślny rachunek", Skutek.ZAPIS),
    ("vat.jpk_sprawdz_stan", "Sprawdź stan JPK", Skutek.SIEC),
    ("vat.jpk_zamknij_probe", "Zamknij próbę JPK", Skutek.ZAPIS),
    ("faktury.sprzedaz", "Lista sprzedaży", Skutek.ODCZYT),
    ("faktury.ksef_wyslij", "Wyślij do KSeF", Skutek.SIEC),
    ("faktury.ksef_sprawdz_stan", "Sprawdź stan w KSeF", Skutek.SIEC),
    ("bank.wyciag_wgraj", "Wgraj wyciąg", Skutek.ZAPIS),
    ("rdzen.haslo_zapisz", "Zapisz hasło", Skutek.ZAPIS),
)
KLUCZE = tuple(sorted(klucz for klucz, _, _ in OPERACJE_PROBNE))


def _operacja(klucz: str, nazwa: str, skutek: Skutek) -> Operacja[Brak, Wynik, Wynik, Wynik]:
    return Operacja(
        klucz=klucz,
        nazwa=nazwa,
        opis=f"Opis operacji: {nazwa}.",
        skutek=skutek,
        polecenie=Brak,
        wykonaj=lambda k, d: Wynik(numer="1"),
        pola=(),
        wynik=WynikKarta(lambda w: "Gotowe."),
    )


def _modul(operacje: tuple[Operacja[Brak, Wynik, Wynik, Wynik], ...]) -> types.ModuleType:
    modul = types.ModuleType("modul_probny")
    modul.OPERACJE = operacje
    return modul


def _sr(tmp_path: Path, operacje: tuple[Operacja[Brak, Wynik, Wynik, Wynik], ...]) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=(_modul(operacje),)),
        zegar=Zegar(),
        porty=lambda config: Porty.zabronione(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def _sr_probny(tmp_path: Path) -> Srodowisko:
    return _sr(tmp_path, tuple(_operacja(*wiersz) for wiersz in OPERACJE_PROBNE))


def _naruszenia_spisu(wiersze: list[str], klucze: tuple[str, ...]) -> list[str]:
    """Reguły spisu: jedna linia na operację, bez powtórek, same klucze z rejestru, po kluczu, cztery pola."""
    naruszenia: list[str] = []
    pola = [wiersz.split("\t") for wiersz in wiersze]
    znalezione = [kolumny[0] for kolumny in pola if kolumny]
    if len(wiersze) != len(klucze):
        naruszenia.append(f"liczba wierszy {len(wiersze)} zamiast {len(klucze)}")
    powtorki = sorted({klucz for klucz in znalezione if znalezione.count(klucz) > 1})
    if powtorki:
        naruszenia.append(f"powtórzony klucz: {', '.join(powtorki)}")
    obce = sorted(set(znalezione) - set(klucze))
    if obce:
        naruszenia.append(f"klucz spoza rejestru: {', '.join(obce)}")
    brakujace = sorted(set(klucze) - set(znalezione))
    if brakujace:
        naruszenia.append(f"brak operacji w spisie: {', '.join(brakujace)}")
    if any(len(kolumny) != 4 for kolumny in pola):
        naruszenia.append("wiersz nie ma czterech pól")
    if znalezione != sorted(znalezione):
        naruszenia.append("kolejność inna niż po kluczu")
    return naruszenia


def _wiersze_spisu(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    kod = cli.main(["operacje"], _sr_probny(tmp_path))
    assert kod == 0
    return capsys.readouterr().out.splitlines()


def test_spis_modulu_probnego_ma_dwanascie_wierszy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wiersze = _wiersze_spisu(tmp_path, capsys)
    assert len(wiersze) == 12
    assert _naruszenia_spisu(wiersze, KLUCZE) == []


def test_wiersz_spisu_ma_klucz_nazwe_skutek_i_zakres(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wiersze = _wiersze_spisu(tmp_path, capsys)
    assert wiersze[KLUCZE.index("bank.rachunki")] == "bank.rachunki\tRachunki bankowe\todczyt\tfirma"
    assert wiersze[KLUCZE.index("vat.jpk_sprawdz_stan")] == "vat.jpk_sprawdz_stan\tSprawdź stan JPK\tsiec\tfirma"


def test_spis_jest_posortowany_po_kluczu_niezaleznie_od_kolejnosci_rejestru(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    odwrocone = tuple(_operacja(*wiersz) for wiersz in reversed(OPERACJE_PROBNE))
    kod = cli.main(["operacje"], _sr(tmp_path, odwrocone))
    assert kod == 0
    wiersze = capsys.readouterr().out.splitlines()
    assert [wiersz.split("\t")[0] for wiersz in wiersze] == list(KLUCZE)


def test_json_ma_wersje_i_te_same_klucze_co_tekst(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wiersze = _wiersze_spisu(tmp_path, capsys)
    kod = cli.main(["operacje", "--json"], _sr_probny(tmp_path))
    assert kod == 0
    dane = json.loads(capsys.readouterr().out)
    assert dane["wersja"] == 1
    assert [wiersz["klucz"] for wiersz in dane["operacje"]] == [wiersz.split("\t")[0] for wiersz in wiersze]
    assert {wiersz["skutek"] for wiersz in dane["operacje"]} == {"odczyt", "zapis", "siec"}
    rachunki = next(wiersz for wiersz in dane["operacje"] if wiersz["klucz"] == "bank.rachunki")
    assert rachunki == {
        "klucz": "bank.rachunki",
        "nazwa": "Rachunki bankowe",
        "skutek": "odczyt",
        "zakres": "firma",
    }


def test_pusty_rejestr_daje_pusty_spis(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    kod = cli.main(["operacje"], _sr(tmp_path, ()))
    assert kod == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("zepsuty", "naruszenie"),
    [
        pytest.param(lambda w: w[:-1], "liczba wierszy 11", id="brak-wiersza"),
        pytest.param(
            lambda w: [*w, next(wiersz for wiersz in w if wiersz.startswith("bank.rachunki\t"))],
            "powtórzony klucz: bank.rachunki",
            id="powtorka",
        ),
        pytest.param(lambda w: [*w[:-1], "obce.klucz\tNazwa\todczyt\tfirma"], "klucz spoza rejestru", id="obcy-klucz"),
        pytest.param(lambda w: [*w[:-1], w[-1] + "\tjeszcze"], "czterech pól", id="pole-za-duzo"),
        pytest.param(lambda w: list(reversed(w)), "kolejność inna niż po kluczu", id="kolejnosc"),
    ],
)
def test_kontrola_zepsuty_spis_daje_naruszenie(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    zepsuty: Callable[[list[str]], list[str]],
    naruszenie: str,
) -> None:
    wiersze = _wiersze_spisu(tmp_path, capsys)
    psuje = zepsuty(wiersze)
    assert any(naruszenie in opis for opis in _naruszenia_spisu(psuje, KLUCZE))


def test_kontrola_brak_operacji_nazywa_klucz(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wiersze = _wiersze_spisu(tmp_path, capsys)
    bez_rachunkow = [wiersz for wiersz in wiersze if not wiersz.startswith("bank.rachunki\t")]
    naruszenia = _naruszenia_spisu(bez_rachunkow, KLUCZE)
    assert "brak operacji w spisie: bank.rachunki" in naruszenia
