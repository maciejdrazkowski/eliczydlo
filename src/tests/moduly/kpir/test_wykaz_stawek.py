"""Wykaz stawek amortyzacyjnych z załącznika nr 1 do ustawy o PIT: liczba wierszy, kody i flagi zawężenia."""

from __future__ import annotations

import tomllib
from collections import Counter
from pathlib import Path

from eliczydlo import przepisy as pakiet_przepisow

_PIT_TOML = Path(pakiet_przepisow.__file__).parent / "dane" / "pit.toml"
_KLUCZ = "pit.wykaz_stawek_amortyzacyjnych"

# Kody wierszy, których brzmienie zawęża rodzaj (z wyłączeniem, z wyjątkiem, bez, powyżej, trwale związane).
_WEZSZE = {
    "002", "005", "006", "007", "009", "010", "011", "015", "029", "030", "033", "037", "038",
    "065", "073", "089", "094", "096", "102", "106", "138",
}


def _wiersze() -> tuple[dict[str, object], ...]:
    dane = tomllib.loads(_PIT_TOML.read_text(encoding="utf-8"))
    tabela = next(t for t in dane["tabela"] if t["klucz"] == _KLUCZ)
    return tuple(tabela["wersja"][0]["wiersze"])


def test_wykaz_ma_143_wiersze_z_zalacznika() -> None:
    # Załącznik nr 1 do ustawy o PIT (DU/2026/592, s. 4593 do 4950): 143 wiersze z symbolami KŚT.
    assert len(_wiersze()) == 143


def test_kody_sa_unikalne_i_numerowane_od_001() -> None:
    kody = [str(w["kod"]) for w in _wiersze()]
    assert kody == [f"{i:03d}" for i in range(1, 144)]


def test_rozklad_stawek_zgadza_sie_z_zalacznikiem() -> None:
    rozklad = Counter(str(w["stawka"]) for w in _wiersze())
    assert rozklad == {"0.025": 9, "0.045": 10, "0.07": 16, "0.1": 18, "0.14": 34, "0.18": 22, "0.2": 24, "0.25": 9, "0.3": 1}


def test_flaga_wezszy_niz_rodzaj_tylko_przy_zawezeniu_w_brzmieniu() -> None:
    oznaczone = {str(w["kod"]) for w in _wiersze() if w.get("wezszy_niz_rodzaj") is True}
    assert oznaczone == _WEZSZE


def test_kod_052_to_zespoly_komputerowe_po_30_procent() -> None:
    # Przykłady KPiR odwołują się do tego kodu dla symbolu 487.
    wiersz = next(w for w in _wiersze() if w["kod"] == "052")
    assert (wiersz["symbol"], wiersz["stawka"]) == ("487", "0.3")


def test_nazwy_z_podpozycjami_sa_pelne() -> None:
    nazwy = {str(w["kod"]): str(w["nazwa"]) for w in _wiersze()}
    assert nazwy["059"].endswith("Inne maszyny, urządzenia i aparaty hutnicze")
    assert nazwy["060"].endswith("Kombajny do robót przygotowawczych")
