"""Zgłoszenia wspólnej części czujek: gdy obie próby utworzenia padają, ostrzeżenie niesie przyczynę pierwszej."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
# `scripts/` nie jest pakietem, więc test ładuje `_czujka` po ścieżce, jak pozostałe testy czujek.
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import _czujka  # noqa: E402


class GhBezZgody:
    """Tworzenie zgłoszenia zawsze się nie udaje; komunikat zależy od tego, czy próba ma dodatkową etykietę."""

    def __init__(self) -> None:
        self.wywolania: list[tuple[str, ...]] = []

    def __call__(self, *argumenty: str) -> subprocess.CompletedProcess[str]:
        self.wywolania.append(argumenty)
        if argumenty[1] == "list":
            return subprocess.CompletedProcess(argumenty, 0, "[]", "")
        komunikat = "gh: nie ma takiej etykiety" if "nowa-mozliwosc" in argumenty else "gh: HTTP 403"
        return subprocess.CompletedProcess(argumenty, 1, "", komunikat)


def test_dwie_nieudane_proby_zachowuja_przyczyne_pierwszej() -> None:
    gh = GhBezZgody()
    zmiana = _czujka.Zmiana(zrodlo="x", tytul="Przepisy: test", tresc="tre\u015b\u0107", etykiety=("nowa-mozliwosc",))
    raport = _czujka.Raport(zmiany=[zmiana])

    utworzone = _czujka.zglos(raport, wykonaj=gh, etykieta="przepisy")

    assert utworzone == []
    # Druga próba mówi tylko o swoim błędzie, więc pierwsza przyczyna musi być w ostrzeżeniu, a „bez etykiety” nie.
    assert raport.ostrzezenia == [
        "nie utworzono zgłoszenia 'Przepisy: test': gh: nie ma takiej etykiety; bez dodatkowej etykiety: gh: HTTP 403"
    ]
    assert len([w for w in gh.wywolania if w[1] == "create"]) == 2
