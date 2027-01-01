"""Stan zakończenia działalności dla okna: spółka cywilna nie zapisuje zakończenia w programie.

Konfiguracja i baza są prawdziwe (jak w `test_likwidacja_jdg.py`): `Konfiguracja` z `dane_surowe`
i migrowana baza z `db.polacz`/`db.migruj`, bez atrap."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import zakonczenie
from tests.stare_fikstury import oznacz_podmiot


def _cfg(tmp_path, *, forma: str, zakonczenie_dnia: date | None = None) -> Konfiguracja:
    dzialalnosc: dict = {"data_rozpoczecia": date(2026, 7, 14), "status_vat": "czynny"}
    if zakonczenie_dnia is not None:
        dzialalnosc["data_zakonczenia"] = zakonczenie_dnia
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": forma},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_spolka_cywilna_ma_stan_bez_zapisu_w_programie(tmp_path, conn):
    """Okno wyłącza przycisk zapisu dla spółki cywilnej (PIT płacą wspólnicy, a `zapisz_zakonczenie` odmawia),
    więc stan musi to mówić. Bez tego pola przycisk zostawał czynny i kończył się odmową po kliknięciu."""
    cfg = _cfg(tmp_path, forma="sp_cywilna")

    stan = zakonczenie.stan_zakonczenia(cfg, conn)

    assert stan.spolka_cywilna is True
    assert stan.data_zakonczenia is None
    assert stan.wykaz_dotyczy is True
    assert stan.wymaga_kwoty_wspolnikom is True


def test_jdg_moze_zapisac_zakonczenie_w_programie(tmp_path, conn):
    cfg = _cfg(tmp_path, forma="jdg")

    stan = zakonczenie.stan_zakonczenia(cfg, conn)

    assert stan.spolka_cywilna is False
    assert stan.wykaz_dotyczy is True
    assert stan.wymaga_kwoty_wspolnikom is False


def test_spolka_zoo_nie_jest_spolka_cywilna_i_nie_ma_wykazu(tmp_path, conn):
    """Kontrola: spółka z o.o. ma inny kontrakt niż spółka cywilna. Nie jest spółką cywilną, więc przycisk
    zapisu zostaje czynny, a wykaz składników jej nie dotyczy."""
    cfg = _cfg(tmp_path, forma="sp_zoo")

    stan = zakonczenie.stan_zakonczenia(cfg, conn)

    assert stan.spolka_cywilna is False
    assert stan.wykaz_dotyczy is False


@pytest.mark.parametrize(("forma", "spolka"), [("sp_cywilna", True), ("jdg", False)])
def test_z_data_zakonczenia_stan_liczy_konsekwencje_i_flaga_zostaje(tmp_path, conn, forma, spolka):
    """Z datą w configu stan przechodzi przez `konsekwencje_zakonczenia` (ZWUA, wycena, zaliczka, zeznanie) na prawdziwej
    bazie bez profilu. Flaga spółki nie zależy od tej ścieżki: po policzeniu konsekwencji dalej mówi to samo."""
    cfg = _cfg(tmp_path, forma=forma, zakonczenie_dnia=date(2027, 9, 30))

    stan = zakonczenie.stan_zakonczenia(cfg, conn)

    assert stan.data_zakonczenia == date(2027, 9, 30)
    assert stan.spolka_cywilna is spolka
    assert stan.konsekwencje
    assert any("ZWUA" in zdanie for zdanie in stan.konsekwencje)
