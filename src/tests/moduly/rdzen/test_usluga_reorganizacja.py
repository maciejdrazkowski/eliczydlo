"""Usługa planu przekształcenia spółki: zdanie przy zakazie z art. 551 § 4 i przy zwykłym przekształceniu.

Oczekiwane zdania są przepisane z przykładów 010, 011 i 001, a nie liczone funkcjami testowanymi.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_reorganizacja
from eliczydlo.moduly.rdzen.dane_reorganizacja import DanePrzeksztalceniaSpolki, WynikPlanu
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

UCHWALA = date(2027, 6, 10)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "przeksztalcenie.sqlite")
    cechy = Cechy(
        forma=Forma.SPOLKA_ZOO,
        ksiega=Ksiega.KSIEGI_RACHUNKOWE,
        opodatkowanie=Opodatkowanie.CIT,
        vat=StatusVat.CZYNNY,
    )
    firma = Firma(
        id="firma-przeksztalcenia",
        nazwa="Przykładowa spółka",
        okresy=(OkresCech(okno=Okno(od=date(2023, 1, 1), do=None), cechy=cechy),),
    )
    yield replace(kontekst_testowy(conn), przepisy=wczytaj(), firma=firma)
    conn.close()


def _dane(*, w_upadlosci: bool = False, dzieli: bool = False) -> DanePrzeksztalceniaSpolki:
    return DanePrzeksztalceniaSpolki(
        uchwala=UCHWALA,
        pierwsze=None,
        drugie=None,
        dzieli_majatek_w_likwidacji=dzieli,
        w_upadlosci=w_upadlosci,
        wszyscy_prowadza_sprawy=None,
    )


def _wartosc(wynik: WynikPlanu, klucz: str) -> object:
    return next(u.wartosc for u in wynik.ustalenia if u.klucz == klucz)


def test_przeksztalcenie_w_upadlosci_zdanie_o_zakazie_010(k: Kontekst) -> None:
    wynik = usluga_reorganizacja.przeksztalcenie_plan(k, _dane(w_upadlosci=True))
    assert wynik.zdanie == "Tej spółki nie można przekształcić."
    assert _wartosc(wynik, "przeksztalcenie_dozwolone") is False
    assert not any(u.klucz == "zawiadomienia_wymagane" for u in wynik.ustalenia)


def test_przeksztalcenie_dzielacej_majatek_zdanie_o_zakazie_011(k: Kontekst) -> None:
    wynik = usluga_reorganizacja.przeksztalcenie_plan(k, _dane(dzieli=True))
    assert wynik.zdanie == "Tej spółki nie można przekształcić."
    assert _wartosc(wynik, "przeksztalcenie_dozwolone") is False
    assert not any(u.klucz == "zawiadomienia_wymagane" for u in wynik.ustalenia)


def test_przeksztalcenie_bez_zakazu_zdanie_o_pierwszym_zawiadomieniu_001(k: Kontekst) -> None:
    wynik = usluga_reorganizacja.przeksztalcenie_plan(k, _dane())
    assert wynik.zdanie == "Pierwsze zawiadomienie wysłać najpóźniej 10.05.2027."
    assert _wartosc(wynik, "przeksztalcenie_dozwolone") is True
    assert _wartosc(wynik, "zawiadomienia_wymagane") is True


def test_przeksztalcenie_spozniony_pierwsze_i_za_krotki_odstep_pisze_to_w_zdaniu(k: Kontekst) -> None:
    # KSH art. 560 § 1: pierwsze najpóźniej miesiąc przed uchwałą (10.05.2027), drugie co najmniej dwa tygodnie po pierwszym.
    # Pierwsze 30.05 jest po terminie, a drugie 31.05 jest przed upływem dwóch tygodni od 30.05 (13.06).
    wynik = usluga_reorganizacja.przeksztalcenie_plan(
        k, replace(_dane(), pierwsze=date(2027, 5, 30), drugie=date(2027, 5, 31))
    )
    assert wynik.zdanie == (
        "Pierwsze zawiadomienie wysłać najpóźniej 10.05.2027. "
        "Pierwsze zawiadomienie przyszło po terminie. "
        "Drugie zawiadomienie przyszło przed upływem odstępu."
    )
    assert _wartosc(wynik, "pierwsze_w_terminie") is False
    assert _wartosc(wynik, "odstep_zachowany") is False
