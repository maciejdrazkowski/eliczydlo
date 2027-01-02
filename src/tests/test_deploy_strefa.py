"""Strefa czasu: dzień dokumentu liczy się w Europe/Warsaw, a nowe jednostki usług ustawiają `TZ`.

Dwa zabezpieczenia na jednym wymaganiu: sam zegar niezależny od hosta oraz jawna zmienna w jednostce.
"""

from __future__ import annotations

import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik.zegar import Zegar

REPO = Path(__file__).resolve().parents[2]
SYSTEMD = REPO / "deploy" / "systemd"
NOWE_JEDNOSTKI = ("eliczydlo-strona.service", "eliczydlo-zadania.service")


@pytest.mark.parametrize("jednostka", NOWE_JEDNOSTKI)
def test_jednostka_ustawia_strefe_warszawy_w_sekcji_service(jednostka: str) -> None:
    linie = [linia.strip() for linia in (SYSTEMD / jednostka).read_text(encoding="utf-8").splitlines()]
    poczatek = linie.index("[Service]")
    koniec = next(i for i in range(poczatek + 1, len(linie)) if linie[i].startswith("["))
    assert "Environment=TZ=Europe/Warsaw" in linie[poczatek:koniec]


@pytest.mark.skipif(sys.platform == "win32", reason="Zmiana strefy procesu przez tzset działa tylko na Linuksie.")
@pytest.mark.parametrize("strefa_hosta", ["UTC", "America/Los_Angeles"])
def test_r6_dzien_w_warszawie_niezaleznie_od_strefy_hosta(
    monkeypatch: pytest.MonkeyPatch, strefa_hosta: str
) -> None:
    # 14.03.2027 23:30 UTC to 15.03.2027 00:30 w Warszawie. Host w Los Angeles widziałby to jeszcze 14.03.
    monkeypatch.setenv("TZ", strefa_hosta)
    time.tzset()
    try:
        zegar = Zegar(staly=datetime(2027, 3, 14, 23, 30, tzinfo=UTC))
        assert zegar.dzis() == date(2027, 3, 15)
    finally:
        monkeypatch.undo()
        time.tzset()
