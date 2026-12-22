"""Stan zakończenia działalności dla okna: spółka cywilna nie zapisuje zakończenia w programie."""

from __future__ import annotations

from types import SimpleNamespace

from eliczydlo.uslugi import zakonczenie


def test_spolka_cywilna_ma_stan_bez_zapisu_w_programie():
    """Okno wyłącza przycisk zapisu dla spółki cywilnej (PIT płacą wspólnicy, a `zapisz_zakonczenie` odmawia),
    więc stan musi to mówić. Bez tego pola przycisk zostawał czynny i kończył się odmową po kliknięciu."""
    cfg = SimpleNamespace(data_zakonczenia=None, forma_prawna="sp_cywilna")

    stan = zakonczenie.stan_zakonczenia(cfg)

    assert stan.spolka_cywilna is True
    assert stan.placi_pit is False


def test_jdg_moze_zapisac_zakonczenie_w_programie():
    cfg = SimpleNamespace(data_zakonczenia=None, forma_prawna="jdg")

    stan = zakonczenie.stan_zakonczenia(cfg)

    assert stan.spolka_cywilna is False
    assert stan.placi_pit is True
