"""Katalog kart sytuacji podatkowych w wydaniu: każda karta w jednej partii, w indeksie i przechodzi kontrolę.

Partie wpisuje krok, który dodaje kartę. Test nie zna liczby kart, tylko zgodność plików, partii i indeksu.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from eliczydlo.podatki import karty_sytuacji as ks

SRC = Path(__file__).resolve().parents[1]

PARTIE: dict[str, tuple[str, ...]] = {"D03": ("B01",)}


def _pliki_kart() -> list[Path]:
    return sorted(ks.KATALOG_KART.glob("*.toml"))


def test_partie_obejmuja_kazda_karte_dokladnie_raz() -> None:
    kody = [kod for kody_partii in PARTIE.values() for kod in kody_partii]
    assert len(kody) == len(set(kody))
    assert set(kody) == {sciezka.stem for sciezka in _pliki_kart()}


def test_kazda_karta_jest_w_indeksie() -> None:
    indeks = json.loads((ks.KATALOG_KART / "indeks.json").read_text(encoding="utf-8"))
    assert {wpis["kod"] for wpis in indeks} == {sciezka.stem for sciezka in _pliki_kart()}


def test_kazda_karta_przechodzi_kontrole_i_nie_zawiera_sciezek_roboczych() -> None:
    for sciezka in _pliki_kart():
        karta = ks.wczytaj(sciezka)
        assert ks.bledy_karty(karta, fakty=ks.FAKTY_PROGRAMU, rodzaje_liczen=ks.RODZAJE_LICZEN) == ()
        assert karta.stan == "do_pokazania"
        tekst = sciezka.read_text(encoding="utf-8")
        assert "/root/" not in tekst
        assert "zrodla_robocze" not in tekst
        assert tomllib.loads(tekst)["kod"] == karta.kod


def test_wzorzec_kart_jest_w_package_data() -> None:
    with (SRC / "pyproject.toml").open("rb") as plik:
        wzorce = tomllib.load(plik)["tool"]["setuptools"]["package-data"]["eliczydlo"]
    assert "podatki/karty/*.toml" in wzorce
