"""Furtka „mimo ostrzeżeń” nie pojawia się w miesiącu w toku.

Jedyna blokada miesiąca to duplikat, który wolno obejść. Dotąd furtkę liczyły osobno okno zamknięć i strona, a bez
`_miesiac_trwa`, więc przycisk pokazywał się dla bieżącego miesiąca i kończył się odmową. Teraz
`stan_miesiaca(...).furtka` liczy warunek raz, a okno i strona czytają tylko to pole.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.uslugi import rozliczenie
from tests.test_uslugi_rozliczenie_duplikaty_bramka import (  # noqa: F401 (fixture conn)
    _cfg,
    _dwa_zaksiegowane_dokumenty,
    conn,
)

_DZIS = date(2026, 12, 28)


@pytest.fixture
def dzis(monkeypatch):
    monkeypatch.setattr(rozliczenie, "_dzis", lambda: _DZIS)


def test_miesiac_w_toku_z_jedyna_blokada_obchodzalna_nie_ma_furtki(conn, dzis):
    """Grudzień 2026 w dniu 28.12.2026 jest w toku. Jedyna blokada to duplikat, który wolno obejść, więc
    o furtce decyduje tylko to, że miesiąc trwa. Na starym kodzie pola `furtka` nie było, a okno pokazywało
    przycisk dla tego miesiąca.
    """
    _dwa_zaksiegowane_dokumenty(conn, data="2026-12-15")

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, "2026-12")

    blokady = [p for p in stan.problemy if p.blokuje_zamkniecie]
    assert any(p.kod == "duplikat_dokumentu" for p in blokady)
    assert all(p.obchodzalna for p in blokady)
    assert stan.furtka is False


def test_zakonczony_miesiac_z_ta_sama_blokada_ma_furtke(conn, dzis):
    """Sierpień 2026 jest zakończony, a blokada ta sama co w teście wyżej: furtka ma się pokazać."""
    _dwa_zaksiegowane_dokumenty(conn)

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, "2026-08")

    blokady = [p for p in stan.problemy if p.blokuje_zamkniecie]
    assert blokady and all(p.obchodzalna for p in blokady)
    assert stan.furtka is True
