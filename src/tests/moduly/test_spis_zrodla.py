from datetime import date

import pytest

from eliczydlo.moduly import spis
from eliczydlo.silnik.kontekst import Kontekst, ZrodloSpraw, ZrodloTerminow, ZrodloZobowiazan
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zobowiazanie import PodatekPrzedawnienia, Sprawa, Zobowiazanie


def test_pusty_spis_daje_puste_zrodla(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spis, "ZRODLA_ZOBOWIAZAN_MODULOW", ())
    monkeypatch.setattr(spis, "ZRODLA_TERMINOW_MODULOW", ())
    monkeypatch.setattr(spis, "ZRODLA_SPRAW_MODULOW", ())
    assert spis.zrodla_zobowiazan() == ()
    assert spis.zrodla_terminow() == ()
    assert spis.zrodla_spraw() == ()


def test_zrodla_ida_w_kolejnosci_spisu_z_grup_modulow(monkeypatch: pytest.MonkeyPatch) -> None:
    def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        return ()

    def termin(k: Kontekst, podatek: PodatekPrzedawnienia, okres: Okres) -> date | None:
        return None

    def sprawy(k: Kontekst) -> tuple[Sprawa, ...]:
        return ()

    zobowiazanie_a = ZrodloZobowiazan(modul="a", zobowiazania=zobowiazania)
    zobowiazanie_b = ZrodloZobowiazan(modul="b", zobowiazania=zobowiazania)
    termin_a = ZrodloTerminow(modul="a", termin_platnosci=termin)
    sprawa_a = ZrodloSpraw(modul="a", sprawy=sprawy)
    sprawa_b = ZrodloSpraw(modul="b", sprawy=sprawy)

    monkeypatch.setattr(spis, "ZRODLA_ZOBOWIAZAN_MODULOW", ((zobowiazanie_a,), (zobowiazanie_b,)))
    monkeypatch.setattr(spis, "ZRODLA_TERMINOW_MODULOW", ((termin_a,),))
    monkeypatch.setattr(spis, "ZRODLA_SPRAW_MODULOW", ((sprawa_a, sprawa_b),))

    assert spis.zrodla_zobowiazan() == (zobowiazanie_a, zobowiazanie_b)
    assert spis.zrodla_terminow() == (termin_a,)
    assert spis.zrodla_spraw() == (sprawa_a, sprawa_b)
