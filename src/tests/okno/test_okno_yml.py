"""Krok 1: `okno.yml` biegnie tylko jako zadanie `okno` wspólnego biegu `grupa.yml`."""

from __future__ import annotations

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"


def _blok_na_poziomie_zadania(tekst: str, nazwa: str) -> str:
    wynik = re.search(rf"^  {nazwa}:\n((?:(?!  [a-z-]+:\n)[^\n]*\n)*)", tekst, re.M)
    assert wynik is not None, f"brak zadania {nazwa}"
    return wynik.group(1)


def _blok_on(tekst: str) -> str:
    wynik = re.search(r"^on:\n((?:  [^\n]*\n|\n)*)", tekst, re.M)
    assert wynik is not None
    return wynik.group(1).strip()


# Punkt: `okno.yml` ma jedyny wyzwalacz `workflow_call`, więc push ani commit go nie uruchamia.
def test_okno_yml_ma_tylko_workflow_call() -> None:
    tekst = (WORKFLOWS / "okno.yml").read_text(encoding="utf-8")
    assert _blok_on(tekst) == "workflow_call:"


# Punkt: zadanie `okno` w `grupa.yml` woła `okno.yml`, a `wynik` czeka na nie i jest czerwony, gdy nie jest zielone.
def test_grupa_woła_okno_i_wynik_czeka_na_nie() -> None:
    tekst = (WORKFLOWS / "grupa.yml").read_text(encoding="utf-8")
    okno = _blok_na_poziomie_zadania(tekst, "okno")
    assert "uses: ./.github/workflows/okno.yml" in okno
    wynik = _blok_na_poziomie_zadania(tekst, "wynik")
    assert re.search(r"^      - okno$", wynik, re.M)
    assert '"okno": "success"' in wynik
