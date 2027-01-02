"""Zwolnienia z wakacji składkowych: przypadki A-08 i A-09 z kroku N07-2-10.

Oczekiwane wartości są przepisane z tabeli kroku, a nie liczone funkcją testowaną.
Wniosek i rozstrzygnięcie zapisuje rdzeń, a kod obu to `wakacje`. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zapisy import cofnij_oswiadczenie, zapisz_oswiadczenie
from eliczydlo.moduly.zus.usluga_zwolnienie import chorobowe_zwolnione, miesiac_zwolniony
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NIP_WLASCICIELA = "5260250274"
PESEL_WLASCICIELA = "85030700009"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
RODZAJ_WNIOSKU = "zus.wakacje_wniosek"
RODZAJ_ROZSTRZYGNIECIA = "zus.wakacje_rozstrzygniecie"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zwolnienie.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def _jdg(k: Kontekst) -> tuple[Kontekst, int]:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    k = replace(k, firma=firma)
    wlasciciel = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowa",
            pesel=PESEL_WLASCICIELA,
            data_urodzenia=None,
            kobieta=None,
            nip=NIP_WLASCICIELA,
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )
    return k, wlasciciel


def _oswiadczenie(k: Kontekst, rodzaj: str, miesiac: Okres, wartosc: str, osoba_id: int) -> int:
    return zapisz_oswiadczenie(
        k,
        rodzaj=rodzaj,
        kod="wakacje",
        okres=miesiac,
        wartosc=wartosc,
        data_oswiadczenia=date(2026, 12, 20),
        osoba_id=osoba_id,
    )


def test_a08_wniosek_i_rozstrzygniecie_daja_zwolnienie_i_chorobowe_jak_w_tabeli(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    sam_wniosek = Okres.miesiac(2027, 1)
    z_chorobowym = Okres.miesiac(2027, 2)
    bez_chorobowego = Okres.miesiac(2027, 3)
    odmowa = Okres.miesiac(2027, 4)
    miesiace = (sam_wniosek, z_chorobowym, bez_chorobowego, odmowa)
    for miesiac in miesiace:
        _oswiadczenie(k, RODZAJ_WNIOSKU, miesiac, "zlozony", wlasciciel)
    _oswiadczenie(k, RODZAJ_ROZSTRZYGNIECIA, z_chorobowym, "przyznane_z_chorobowym", wlasciciel)
    _oswiadczenie(k, RODZAJ_ROZSTRZYGNIECIA, bez_chorobowego, "przyznane_bez_chorobowego", wlasciciel)
    _oswiadczenie(k, RODZAJ_ROZSTRZYGNIECIA, odmowa, "odmowa", wlasciciel)

    assert [miesiac_zwolniony(k, wlasciciel, m) for m in miesiace] == [False, True, True, False]
    assert [chorobowe_zwolnione(k, wlasciciel, m) for m in miesiace] == [False, True, False, False]


def test_a09_cofniete_przyznanie_nie_zwalnia(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    miesiac = Okres.miesiac(2027, 2)
    rozstrzygniecie_id = _oswiadczenie(k, RODZAJ_ROZSTRZYGNIECIA, miesiac, "przyznane_z_chorobowym", wlasciciel)
    assert miesiac_zwolniony(k, wlasciciel, miesiac)
    cofnij_oswiadczenie(k, rozstrzygniecie_id, "Pomyłka w decyzji")
    assert not miesiac_zwolniony(k, wlasciciel, miesiac)
    assert not chorobowe_zwolnione(k, wlasciciel, miesiac)
