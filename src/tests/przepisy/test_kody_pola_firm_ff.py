"""Kody pola ewidencji używane w fikcyjnych firmach FF istnieją na dzień początku każdego okresu firmy (FC-12).

Firmy leżą w `src/porownanie/firmy/<id>/`. Każdy `<modul>.toml` tej firmy, który wymienia kod `K_<n>`, musi mieć ten kod
w tabeli `vat.pola_ewidencji` na dzień `od` każdego okresu. Dziś firmy niosą tylko `firma.toml` i `rdzen.toml`, więc
zbiór kodów firmy może być pusty; wtedy test sprawdza samą obecność tabeli na dzień okresu.
"""

from __future__ import annotations

import re
import tomllib
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy.zbior import wczytaj

FIRMY = Path(__file__).resolve().parents[2] / "porownanie" / "firmy"
KOD_POLA = re.compile(r"K_\d+")


def _katalogi_firm() -> list[Path]:
    return sorted(katalog for katalog in FIRMY.iterdir() if (katalog / "firma.toml").is_file())


def _kody_w_modulach(katalog: Path) -> set[str]:
    kody: set[str] = set()
    for plik in katalog.glob("*.toml"):
        if plik.name != "firma.toml":
            kody |= set(KOD_POLA.findall(plik.read_text(encoding="utf-8")))
    return kody


@pytest.mark.parametrize("katalog", _katalogi_firm(), ids=lambda katalog: katalog.name)
def test_kody_firmy_ff_istnieja_na_dzien_kazdego_okresu(katalog: Path) -> None:
    firma = tomllib.loads((katalog / "firma.toml").read_text(encoding="utf-8"))
    okresy = firma.get("okres", [])
    assert okresy, f"{katalog.name}: firma bez okresów"
    zbior = wczytaj()
    kody = _kody_w_modulach(katalog)
    for okres in okresy:
        dzien = date.fromisoformat(str(okres["od"]))
        na_dzien = {wiersz.kod for wiersz in zbior.tabela("vat.pola_ewidencji", dzien).wiersze}
        assert na_dzien, f"{katalog.name}: brak pól ewidencji {dzien}"
        brak = kody - na_dzien
        assert not brak, f"{katalog.name}: kody {sorted(brak)} nie istnieją {dzien}"
