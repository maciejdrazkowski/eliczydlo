"""Spis modułów: wybory i kody odmów składane z jawnej listy."""

from __future__ import annotations

import ast
import importlib
from datetime import date
from pathlib import Path
from typing import Never

import pytest

from eliczydlo.moduly import spis
from eliczydlo.moduly.pcc import reguly as pcc_reguly
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wybor

OD = date(2026, 1, 1)


def _wybor_z_brakiem(klucz: str, kod: str) -> Wybor[Never]:
    brak = Brak(
        gdy=Gdy(),
        stan=Stan.NIEOBSLUGIWANE,
        kod=kod,
        komunikat="Tej operacji program nie obsługuje.",
        co_dalej="Wybierz inną operację.",
        okno=Okno(OD, None),
    )
    return Wybor(klucz=klucz, od=OD, wiersze=(brak,))


def test_spis_bez_modulow_daje_puste_krotki(monkeypatch: pytest.MonkeyPatch):
    # Spis zawiera realne moduły, więc test ustawia pusty spis i nie zależy od ich wpisów.
    monkeypatch.setattr(spis, "WYBORY_MODULOW", ())
    monkeypatch.setattr(spis, "KODY_MODULOW", ())

    assert spis.wybory() == ()
    assert spis.kody_odmow() == ()


def test_wybory_skladaja_sie_z_modulow_w_kolejnosci_spisu(monkeypatch: pytest.MonkeyPatch):
    pierwszy = _wybor_z_brakiem("test.pierwszy", "test.pierwszy_brak")
    drugi = _wybor_z_brakiem("test.drugi", "test.drugi_brak")
    monkeypatch.setattr(spis, "WYBORY_MODULOW", ((pierwszy,), (drugi,)))

    assert spis.wybory() == (pierwszy, drugi)


def test_kody_odmow_dokladaja_kody_z_brak_bez_duplikatow(monkeypatch: pytest.MonkeyPatch):
    wybor = _wybor_z_brakiem("test.brak", "test.brak_kod")
    monkeypatch.setattr(spis, "WYBORY_MODULOW", ((wybor,),))
    monkeypatch.setattr(spis, "KODY_MODULOW", (("test.modul_kod", "test.brak_kod"),))

    assert spis.kody_odmow() == ("test.modul_kod", "test.brak_kod")


def test_zrodla_przy_pustym_spisie_oddaja_puste_krotki(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(spis, "ZRODLA_ZOBOWIAZAN_MODULOW", ())
    monkeypatch.setattr(spis, "ZRODLA_TERMINOW_MODULOW", ())
    monkeypatch.setattr(spis, "ZRODLA_SPRAW_MODULOW", ())

    assert spis.zrodla_zobowiazan() == ()
    assert spis.zrodla_terminow() == ()
    assert spis.zrodla_spraw() == ()


def test_prawdziwy_spis_oddaje_wybory_modulow_pcc():
    # Osobno od testów z pustym spisem: bez tego test pustego spisu nie sprawdzałby prawdziwego wpisu.
    assert all(any(wybor is w for w in spis.wybory()) for wybor in pcc_reguly.WYBORY)


def _moduly_z_kody_odmow() -> list[str]:
    # Nazwy modułów z `moduly/`, które na poziomie modułu mają `KODY_ODMOW`.
    korzen = Path(spis.__file__).parent
    nazwy: list[str] = []
    for plik in sorted(korzen.rglob("*.py")):
        if "__pycache__" in plik.parts or plik.name == "spis.py":
            continue
        drzewo = ast.parse(plik.read_text(encoding="utf-8"))
        if any(_nazywa_kody_odmow(wezel) for wezel in drzewo.body):
            czesci = plik.relative_to(korzen.parent.parent).with_suffix("").parts
            if czesci[-1] == "__init__":
                czesci = czesci[:-1]
            nazwy.append(".".join(czesci))
    return nazwy


def _nazywa_kody_odmow(wezel: ast.stmt) -> bool:
    if isinstance(wezel, ast.Assign):
        return any(isinstance(cel, ast.Name) and cel.id == "KODY_ODMOW" for cel in wezel.targets)
    if isinstance(wezel, ast.AnnAssign):
        return isinstance(wezel.target, ast.Name) and wezel.target.id == "KODY_ODMOW"
    return False


def test_kazdy_modul_z_kody_odmow_jest_w_spisie():
    # Każdy kod z `KODY_ODMOW` modułu ma być w sumie `KODY_MODULOW`. Sprawdzamy kody, a nie tożsamość krotek:
    # moduł składany przez nadrzędny oddaje swoje kody w jego krotce, więc osobnej krotki nie ma.
    w_spisie = {kod for grupa in spis.KODY_MODULOW for kod in grupa}
    nazwy = _moduly_z_kody_odmow()
    assert "eliczydlo.moduly.pcc.reguly" in nazwy
    assert "eliczydlo.moduly.rdzen.usluga" in nazwy
    assert "eliczydlo.moduly.rdzen.usluga_zapisy" in nazwy
    for nazwa in nazwy:
        modul = importlib.import_module(nazwa)
        poza_spisem = [kod for kod in modul.KODY_ODMOW if kod not in w_spisie]
        assert not poza_spisem, f"moduł {nazwa} ma kody odmów spoza spis.KODY_MODULOW: {poza_spisem}"
