"""Wiersze odpisów i kosztów środków trwałych według formy firmy oraz dostępność operacji (N03-3-1).

Cechy firm są fikcyjne. Oczekiwane kody odmów i komunikaty są z opisu kroku.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import usluga_srodki_dostepnosc
from eliczydlo.moduly.kpir.reguly_srodki_wspolne import koszty_pit, odpisy_pit
from eliczydlo.moduly.kpir.usluga_srodki_dostepnosc import dostepnosc_kosztow_pit, dostepnosc_pit
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Dostepnosc, Stan, Wybor
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

OD = date(2024, 2, 9)
DZIEN = date(2027, 1, 2)
KPIR_JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
RYCZALT_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.ZWOLNIONY,
)
ZOO_CIT = Cechy(forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY)


def _nie_wywolana(r: object, d: object) -> Obliczenie:
    # Wybór tylko składa się i pyta o dostępność, więc reguła nie jest wołana.
    raise AssertionError("reguła odpisu nie powinna być wołana w tym teście")


def _wybor_odpisow() -> Wybor[object]:
    return Wybor(klucz="kpir.test_odpisy", od=OD, wiersze=odpisy_pit(_nie_wywolana, Okno(OD, None)))


def _wybor_kosztow() -> Wybor[object]:
    return Wybor(klucz="kpir.test_koszty", od=OD, wiersze=koszty_pit(_nie_wywolana, Okno(OD, None)))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "wspolne.sqlite")
    yield polaczenie
    polaczenie.close()


def test_odpisy_jdg_i_ryczalt_sa_liczone() -> None:
    assert _wybor_odpisow().dostepnosc(KPIR_JDG, DZIEN).stan is Stan.LICZY
    assert _wybor_odpisow().dostepnosc(RYCZALT_JDG, DZIEN).stan is Stan.LICZY


def test_odpisy_spolki_zoo_nie_dotycza_pit_z_kodem_spolka_cit() -> None:
    wynik = _wybor_odpisow().dostepnosc(ZOO_CIT, DZIEN)
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "kpir.spolka_cit"


def test_koszty_przy_ryczalcie_nie_dotycza_z_kodem_ryczalt_bez_kosztow() -> None:
    wynik = _wybor_kosztow().dostepnosc(RYCZALT_JDG, DZIEN)
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "kpir.ryczalt_bez_kosztow"


def test_koszty_spolki_zoo_nie_dotycza_z_kodem_spolka_ma_cit() -> None:
    wynik = _wybor_kosztow().dostepnosc(ZOO_CIT, DZIEN)
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "kpir.spolka_ma_cit"


def test_koszty_kpir_sa_liczone() -> None:
    assert _wybor_kosztow().dostepnosc(KPIR_JDG, DZIEN) == Dostepnosc(Stan.LICZY, None)


@pytest.fixture
def k(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> Kontekst:
    # Baza testowa nie ma wiersza podmiotu, więc firma działa bez daty zakończenia.
    monkeypatch.setattr(usluga_srodki_dostepnosc, "dzien_zaprzestania", lambda _k: None)
    return kontekst_testowy(conn)


def _z_firma(k: Kontekst, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-zoo",
        nazwa="Spółka fikcyjna",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def test_dostepnosc_pit_dla_jdg_liczy(k: Kontekst) -> None:
    assert dostepnosc_pit(k, DZIEN) == Dostepnosc(Stan.LICZY, None)


def test_dostepnosc_pit_dla_spolki_zoo_nie_dotyczy(k: Kontekst) -> None:
    wynik = dostepnosc_pit(_z_firma(k, ZOO_CIT), DZIEN)
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "kpir.spolka_cit"


def test_dostepnosc_kosztow_dla_ryczaltu_nie_dotyczy(k: Kontekst) -> None:
    wynik = dostepnosc_kosztow_pit(_z_firma(k, RYCZALT_JDG), DZIEN)
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "kpir.ryczalt_bez_kosztow"


def test_dostepnosc_kosztow_dla_spolki_zoo_nie_dotyczy_jak_pit(k: Kontekst) -> None:
    wynik = dostepnosc_kosztow_pit(_z_firma(k, ZOO_CIT), DZIEN)
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "kpir.spolka_cit"
