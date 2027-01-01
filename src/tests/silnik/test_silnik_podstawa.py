"""Typy odczytu przepisów: podstawa i tabela progów."""

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.silnik.podstawa import Podstawa
from przepisy_testowe import PrzepisyTestowe


def test_podstawa_nie_porownuje_cytatu() -> None:
    assert Podstawa("DU/2099/1", "art. 1", "pierwszy cytat") == Podstawa("DU/2099/1", "art. 1", "drugi cytat")


def test_tabela_progu_wybiera_wiersz_wedlug_granic_i_wlaczenia() -> None:
    tabela = PrzepisyTestowe().tabela("test.skala", date(2026, 6, 1))
    assert tabela.dla_kwoty(Decimal("5000")).kod == "1"
    assert tabela.dla_kwoty(Decimal("5000.01")).kod == "2"
    assert tabela.dla_kwoty(Decimal("49999.99")).kod == "2"
    assert tabela.dla_kwoty(Decimal("50000")).kod == "3"


def test_tabela_progu_dla_kwoty_ujemnej_to_blad_programu() -> None:
    tabela = PrzepisyTestowe().tabela("test.skala", date(2026, 6, 1))
    with pytest.raises(ValueError):
        tabela.dla_kwoty(Decimal("-1"))
