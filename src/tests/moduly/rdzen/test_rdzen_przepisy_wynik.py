"""Wynik przepisu pokazuje wiersze tabeli i mówi wprost, że okres obowiązuje; kody odmów przepisów są w spisie."""

from __future__ import annotations

import dataclasses
import sqlite3
from datetime import date

import pytest

from eliczydlo.moduly import spis
from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import przepisy as rdzen_przepisy
from eliczydlo.moduly.rdzen.przepisy import BrakPrzepisu, PokazPrzepis, pokaz_przepis
from eliczydlo.operacje.deklaracja import WynikKarta
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import kontekst_testowy


def _kontekst() -> Kontekst:
    return dataclasses.replace(kontekst_testowy(sqlite3.connect(":memory:")), przepisy=wczytaj())


def _pokaz(klucz: str, dzien: date) -> rdzen_przepisy.WynikPrzepisu:
    return pokaz_przepis(_kontekst(), PokazPrzepis(klucz=klucz, eli=None, jednostka=None, dzien=dzien))


def _zdanie(wynik: rdzen_przepisy.WynikPrzepisu) -> str:
    op = next(o for o in rdzen_operacje.OPERACJE_RDZENIA if o.klucz == "rdzen.przepis_pokaz")
    assert isinstance(op.wynik, WynikKarta)
    return op.wynik.zdanie(wynik)


def test_tabela_progow_pokazuje_kazdy_wiersz() -> None:
    wynik = _pokaz("pit.skala", date(2026, 12, 31))

    assert len(wynik.tabela_opis) == 2
    assert wynik.tabela_opis[0] == (
        "do 120 000 zł (kod 1): stala 0,00 zł; stawka 12 %; zmniejszenie 3 600,00 zł; do 120 000,00 zł."
    )
    assert wynik.tabela_opis[1] == (
        "ponad 120 000 zł (kod 2): stala 10 800,00 zł; stawka 32 %; zmniejszenie 0,00 zł; ponad 120 000,00 zł."
    )


def test_zdanie_pokazuje_wiersze_tabeli_a_nie_tylko_nazwe() -> None:
    zdanie = _zdanie(_pokaz("pit.skala", date(2026, 12, 31)))

    assert "stawka 12 %" in zdanie
    assert "stawka 32 %" in zdanie


def test_tabela_bez_kolumn_pokazuje_wiersze_po_nazwie() -> None:
    wynik = _pokaz("kpir.kolumny", date(2026, 12, 31))

    assert len(wynik.tabela_opis) == 19
    assert wynik.tabela_opis[0] == "Lp. (kod 1)."


def test_okres_obowiazujacy_mowi_ze_obowiazuje() -> None:
    wynik = _pokaz("vat.mpp_numer_ksef_w_komunikacie", date(2027, 1, 1))

    assert wynik.obowiazuje is True
    assert wynik.odmowa is None
    assert "Przepis obowiązuje w tym dniu." in _zdanie(wynik)


def test_okres_nieobowiazujacy_nie_mowi_ze_obowiazuje() -> None:
    wynik = _pokaz("vat.mpp_numer_ksef_w_komunikacie", date(2026, 6, 1))

    assert wynik.obowiazuje is False
    assert wynik.odmowa is not None
    assert "obowiązuje" not in _zdanie(wynik)


def test_pole_dotyczy_zostaje_w_kontrakcie_brakow() -> None:
    # Plan odczytu braków nazywa to pole, więc zostaje; dane nie opisują jeszcze, czego brak dotyczy.
    assert [pole.name for pole in dataclasses.fields(BrakPrzepisu)] == ["klucz", "nazwa", "od", "dotyczy", "gdzie_szukac"]


def test_kody_odmow_przepisow_sa_w_spisie_modulow() -> None:
    assert set(rdzen_przepisy.KODY_ODMOW) <= set(spis.kody_odmow())


@pytest.mark.parametrize(
    ("klucz", "eli", "jednostka"),
    [("rdzen.nie_ma_takiego", None, None), (None, None, None)],
)
def test_odmowy_wejscia_i_nieznanego_klucza_maja_kod_z_listy(
    klucz: str | None, eli: str | None, jednostka: str | None
) -> None:
    with pytest.raises(Odmowa) as blad:
        pokaz_przepis(_kontekst(), PokazPrzepis(klucz=klucz, eli=eli, jednostka=jednostka, dzien=date(2026, 12, 31)))

    assert blad.value.kod in rdzen_przepisy.KODY_ODMOW
