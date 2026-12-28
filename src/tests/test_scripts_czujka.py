"""Testy wspólnej części czujek (`scripts/_czujka.py`): etykiety zgłoszeń i długość treści.

Atrapa `gh` nie łączy się z siecią: zapisuje wywołania tworzenia zgłoszeń i odmawia,
gdy polecenie niesie etykietę, której w repozytorium nie ma.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
#: `scripts/` nie jest pakietem; test kładzie ten katalog na `sys.path`, jak `test_scripts_sprawdz_przepisy.py`.
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import _czujka  # noqa: E402

ETYKIETA_GLOWNA = "przepisy"


class FikcyjnyGh:
    """Atrapa `gh`: brak otwartych zgłoszeń; tworzenie odmawia przy etykiecie z `odrzucane`."""

    def __init__(self, odrzucane: frozenset[str] = frozenset()) -> None:
        self.odrzucane = odrzucane
        self.utworzone: list[tuple[str, ...]] = []

    def __call__(self, *argumenty: str) -> subprocess.CompletedProcess[str]:
        if argumenty[1] == "list":
            return subprocess.CompletedProcess(argumenty, 0, json.dumps([]), "")
        assert argumenty[1] == "create"
        if any(etykieta in self.odrzucane for etykieta in _etykiety(argumenty)):
            return subprocess.CompletedProcess(argumenty, 1, "", "gh: nie ma takiej etykiety")
        self.utworzone.append(argumenty)
        return subprocess.CompletedProcess(argumenty, 0, "", "")


def _etykiety(argumenty: tuple[str, ...]) -> list[str]:
    return [argumenty[i + 1] for i, argument in enumerate(argumenty[:-1]) if argument == "--label"]


def _tresc(argumenty: tuple[str, ...]) -> str:
    return argumenty[argumenty.index("--body") + 1]


def test_zmiana_z_dodatkowa_etykieta_dostaje_obie_a_zwykla_tylko_glowna() -> None:
    raport = _czujka.Raport()
    raport.zmiany.append(_czujka.Zmiana("ELI", "Tytuł z etykietą", "treść", ("nowa-mozliwosc",)))
    raport.zmiany.append(_czujka.Zmiana("ELI", "Tytuł zwykły", "treść"))
    gh = FikcyjnyGh()

    utworzone = _czujka.zglos(raport, gh, etykieta=ETYKIETA_GLOWNA)

    assert utworzone == ["Tytuł z etykietą", "Tytuł zwykły"]
    assert [_etykiety(wywolanie) for wywolanie in gh.utworzone] == [["przepisy", "nowa-mozliwosc"], ["przepisy"]]
    assert gh.utworzone[1] == ("issue", "create", "--label", "przepisy", "--title", "Tytuł zwykły", "--body", "treść")
    assert raport.ostrzezenia == []


def test_atrapa_odmawia_przy_nowa_mozliwosc_zgloszenie_powstaje_z_glowna_etykieta() -> None:
    raport = _czujka.Raport()
    raport.zmiany.append(_czujka.Zmiana("ELI", "Tytuł", "treść", ("nowa-mozliwosc",)))
    gh = FikcyjnyGh(odrzucane=frozenset({"nowa-mozliwosc"}))

    assert _czujka.zglos(raport, gh, etykieta=ETYKIETA_GLOWNA) == ["Tytuł"]

    assert [_etykiety(wywolanie) for wywolanie in gh.utworzone] == [["przepisy"]]
    assert raport.ostrzezenia == ["zgłoszenie bez etykiety nowa-mozliwosc: Tytuł"]


def test_krotka_tresc_zostaje_bez_zmian() -> None:
    assert _czujka.skroc_tresc("krótka treść\ndruga linia\n") == "krótka treść\ndruga linia\n"


def test_treść_70000_znakow_skracana_na_pelnych_wierszach() -> None:
    tresc = "".join(f"wiersz {i:04d} ".ljust(99, "x") + "\n" for i in range(700))
    assert len(tresc) == 70_000

    wynik = _czujka.skroc_tresc(tresc)

    assert len(wynik) <= _czujka.GRANICA_TRESCI
    zachowana = wynik[: wynik.index("Treść skrócona")]
    assert len(zachowana) % 100 == 0
    assert tresc.startswith(zachowana)
    pominiete = 700 - len(zachowana) // 100
    assert wynik == zachowana + f"Treść skrócona, pominięto {pominiete} wierszy. Pełna jest w logu biegu."
    # Najdłuższy początek, który się mieści: do limitu brakuje mniej niż jednego wiersza z dopiskiem.
    assert len(wynik) > _czujka.GRANICA_TRESCI - 200


def test_zgloszenie_z_dluga_trescia_idzie_skrocone_a_pelna_trafia_do_logu(capsys: pytest.CaptureFixture[str]) -> None:
    tresc = "".join(f"wiersz {i:04d} ".ljust(99, "x") + "\n" for i in range(700))
    raport = _czujka.Raport()
    raport.zmiany.append(_czujka.Zmiana("ELI", "Tytuł", tresc))
    gh = FikcyjnyGh()

    _czujka.zglos(raport, gh, etykieta=ETYKIETA_GLOWNA)

    body = _tresc(gh.utworzone[0])
    assert len(body) <= _czujka.GRANICA_TRESCI
    assert "Treść skrócona, pominięto" in body
    assert tresc in capsys.readouterr().out
