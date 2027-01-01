"""Stan prawny zbioru nie może być późniejszy niż najstarsze sprawdzenie aktu w akty.toml.

Fikcyjne akty są wpisane w plik testu, a prawdziwy wykaz czyta się tylko odczytem.
"""

from __future__ import annotations

import tomllib
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy import zbior


def _akty(tmp_path: Path, stan: str, sprawdzone: list[str | None]) -> Path:
    linie = [f"stan_prawny = {stan}", ""]
    for numer, sprawdzono in enumerate(sprawdzone, start=1):
        linie.append("[[akt]]")
        linie.append(f'eli = "DU/2020/{numer}"')
        if sprawdzono is not None:
            linie.append(f"sprawdzono = {sprawdzono}")
        linie.append("")
    plik = tmp_path / "akty.toml"
    plik.write_text("\n".join(linie) + "\n", encoding="utf-8")
    return plik


def test_stan_prawny_rowny_najstarszemu_sprawdzeniu_wczytuje_sie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plik = _akty(tmp_path, "2026-12-15", ["2027-01-01", "2026-12-15"])
    monkeypatch.setattr(zbior, "AKTY_PLIK", plik)
    assert zbior._czytaj_akty().stan_prawny == date(2026, 12, 15)


def test_stan_prawny_pozniejszy_niz_najstarsze_sprawdzenie_odmawia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plik = _akty(tmp_path, "2026-12-15", ["2026-12-13", "2027-01-01"])
    monkeypatch.setattr(zbior, "AKTY_PLIK", plik)
    with pytest.raises(ValueError, match="najstarsze sprawdzono 2026-12-13"):
        zbior._czytaj_akty()


def test_akt_bez_sprawdzenia_nie_wplywa_na_granice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plik = _akty(tmp_path, "2026-12-15", [None, "2026-12-15"])
    monkeypatch.setattr(zbior, "AKTY_PLIK", plik)
    assert zbior._czytaj_akty().stan_prawny == date(2026, 12, 15)


def test_prawdziwy_wykaz_przechodzi_kontrole_granicy() -> None:
    assert zbior._czytaj_akty().stan_prawny <= min(
        sprawdzono for sprawdzono in _sprawdzenia_z_wykazu() if sprawdzono is not None
    )


def _sprawdzenia_z_wykazu() -> list[date | None]:
    with zbior.AKTY_PLIK.open("rb") as plik:
        dane = tomllib.load(plik)
    return [akt.get("sprawdzono") for akt in dane["akt"]]
