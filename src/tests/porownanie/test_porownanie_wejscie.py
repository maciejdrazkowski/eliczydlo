"""Polecenie `przypadki`: kod 2 przy złym drzewie, przy zerze przypadków i przy błędzie przykładu."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

import eliczydlo
import porownanie.__main__ as wejscie
import przyklady.format
from przyklady.format import BladPrzykladu, Oczekiwane, Przyklad, Sprawdzenie

SRC = Path(eliczydlo.__file__).resolve().parents[1]

_BEZ_SPRAWDZENIA = Przyklad(
    id="pit/prog_zaliczki/001",
    opis="Dochód od początku roku równy kwocie, od której powstaje obowiązek zaliczki.",
    na_dzien=date(2027, 3, 31),
    cechy={"forma": "JDG", "ksiega": "KPIR", "opodatkowanie": "SKALA", "vat": "CZYNNY"},
    dane={},
    brak=(),
    dni_wolne=(),
    fakty=(),
    okresy=(),
    podstawy=(),
    pominiete=(),
    rachunek=(),
    oczekiwane=Oczekiwane(kwoty=(), ustalenia=(("prog_przekroczony", False),), odmowa=None),
    autor=None,
    sprawdzenie=None,
    uzgodnienie=None,
)
_Z_SPRAWDZENIEM = replace(
    _BEZ_SPRAWDZENIA,
    sprawdzenie=Sprawdzenie(
        sesja="B",
        dzien=date(2027, 4, 1),
        skrot="0" * 64,
        podstawy=(),
        rachunek="",
        oczekiwane=_BEZ_SPRAWDZENIA.oczekiwane,
    ),
)


def _przypadki(katalog: Path, drzewo: Path, modul: str = "pit") -> int:
    return wejscie.main(
        ["przypadki", "--modul", modul, "--katalog", str(katalog), "--drzewo", str(drzewo)]
    )


def test_zero_przypadkow_modulu_to_kod_2(tmp_path: Path) -> None:
    assert _przypadki(tmp_path, SRC, modul="nieistniejacy") == 2
    assert not (tmp_path / "przypadki.json").exists()


def test_przyklady_bez_sprawdzenia_nie_wchodzą_i_dają_kod_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(przyklady.format, "wczytaj_modul", lambda modul: (_BEZ_SPRAWDZENIA,))

    assert _przypadki(tmp_path, SRC) == 2
    assert not (tmp_path / "przypadki.json").exists()


def test_eliczydlo_spoza_drzewa_to_kod_2(tmp_path: Path) -> None:
    drzewo_obce = tmp_path / "inne_drzewo"
    drzewo_obce.mkdir()

    assert _przypadki(tmp_path / "wynik", drzewo_obce) == 2
    assert not (tmp_path / "wynik").exists()


def test_zgodne_drzewo_zapisuje_przypadki_z_sprawdzeniem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(przyklady.format, "wczytaj_modul", lambda modul: (_BEZ_SPRAWDZENIA, _Z_SPRAWDZENIEM))

    assert _przypadki(tmp_path, SRC) == 0

    zapisane = json.loads((tmp_path / "przypadki.json").read_text(encoding="utf-8"))
    assert [p["id"] for p in zapisane] == ["przyklad:pit/prog_zaliczki/001"]


def test_błąd_przykładu_przy_wczytaniu_to_kod_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def zepsuty(modul: str) -> tuple[Przyklad, ...]:
        raise BladPrzykladu("pit/prog_zaliczki/001", "dane", "brak pola")

    monkeypatch.setattr(przyklady.format, "wczytaj_modul", zepsuty)

    assert _przypadki(tmp_path, SRC) == 2
