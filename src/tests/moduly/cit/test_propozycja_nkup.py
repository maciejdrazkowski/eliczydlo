"""Różnice od płac w propozycji miesiąca na bazie z migracjami: przykłady PM-01 do PM-05 z N09-cit-2z4.przyklady.md.

Dane wejściowe są z przykładów SK-01, SK-02, SK-05, SP-07 i ryczałtu. Listę płac i fixtury bierze się z testów N09-2-12.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.usluga_propozycja_nkup import (
    adres_pozycji,
    cofnij_pozycje,
    pozycje_miesiaca,
    przyjmij_pozycje,
    skutek_trwa,
)
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.silnik.firma import Firma, OkresCech
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.propozycja import GrupaPozycji, ParaPozycji, WyborPozycji
# Fixtury i pomocnicze z testów N09-2-12 (noqa: F401, bo fixtur nie widać w kodzie tego pliku).
from tests.moduly.cit.test_usluga_roznice_plac import (  # noqa: F401
    RYCZALT_SPOLKI,
    _dzis,
    _nkupy,
    _pozycja,
    _wplac,
    conn,
    k,
    ustaw_listy,
)

MAJ = Okres.miesiac(2026, 5)
PARA = ParaPozycji("cit.nkup", "2026-05")
ADRES = "/op/cit/roznice_plac_zapisz?miesiac=2026-05"
WYBOR_ZAPISU = WyborPozycji("cit.nkup", "2026-05", "zapisz")


def _sk_01(ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("2000")))


def _dwie_grupy(ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(
        _pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), skladki=Decimal("1200")),
        _pozycja(
            pozycja_id=2,
            naleznosc=MAJ,
            wyplata=date(2026, 5, 29),
            rodzaj=RodzajUmowy.UMOWA_ZLECENIA,
            skladki=Decimal("800"),
        ),
    )


# PM-01: dane SK-01, dziś 1.07.2026. Jedna pozycja GOTOWE z kwotą 2000,00 i id miesiąca wypłaty.
def test_pm_01_bez_wplat_jedna_pozycja_gotowa_z_kwota(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    _sk_01(ustaw_listy)
    (poz,) = pozycje_miesiaca(_dzis(k, date(2026, 7, 1)), MAJ)
    assert (poz.zrodlo, poz.id, poz.rodzaj) == ("cit.nkup", "2026-05", "nkup")
    assert poz.grupa is GrupaPozycji.GOTOWE
    assert poz.kwota == Decimal("2000")
    assert poz.kod == "zapisz"
    assert poz.dzien == date(2026, 5, 31)
    assert poz.waluta == "PLN"
    assert poz.warianty[0].kod == "zapisz"
    assert poz.adres == ADRES


# PM-02: przyjęcie PM-01 zapisuje NKUP 2000,00, koszt pusty, skutek trwa, drugi odczyt pusty.
def test_pm_02_przyjecie_zapisuje_nkup_i_drugi_odczyt_pusty(
    k: Kontekst, ustaw_listy: Callable[..., None]
) -> None:
    _sk_01(ustaw_listy)
    dzis = _dzis(k, date(2026, 7, 1))
    (skutek,) = przyjmij_pozycje(dzis, MAJ, (WYBOR_ZAPISU,))
    assert skutek.koszt is None
    assert skutek.vat_odliczony is None
    assert skutek.do_przelewu is False
    assert skutek.opis == "Koszt niepodatkowy 2 000,00 zł"
    assert _nkupy(k, MAJ) == [(date(2026, 5, 31), Decimal("2000.00"), "2026-05")]
    assert skutek_trwa(dzis, PARA) is True
    assert pozycje_miesiaca(dzis, MAJ) == ()


# PM-03: cofnięcie po PM-02 cofa wiersze, skutek nie trwa, pozycja wraca na listę.
def test_pm_03_cofniecie_cofa_wiersze_i_pozycja_wraca(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    _sk_01(ustaw_listy)
    dzis = _dzis(k, date(2026, 7, 1))
    przyjmij_pozycje(dzis, MAJ, (WYBOR_ZAPISU,))
    opisy = cofnij_pozycje(dzis, PARA, "Pomyłka w liście.")
    assert len(opisy) == 1
    assert _nkupy(k, MAJ) == []
    assert skutek_trwa(dzis, PARA) is False
    (poz,) = pozycje_miesiaca(dzis, MAJ)
    assert poz.grupa is GrupaPozycji.GOTOWE
    assert poz.kwota == Decimal("2000")


# PM-04: dane SK-05 (dwie grupy, bez podziału). Pozycja ODPOWIEDZ z adresem operacji zapisu.
def test_pm_04_dwie_grupy_bez_podzialu_odpowiedz_z_adresem(
    k: Kontekst, ustaw_listy: Callable[..., None]
) -> None:
    _dwie_grupy(ustaw_listy)
    _wplac(k, date(2026, 6, 15), "1500")
    dzis = _dzis(k, date(2026, 7, 1))
    (poz,) = pozycje_miesiaca(dzis, MAJ)
    assert poz.grupa is GrupaPozycji.ODPOWIEDZ
    assert poz.kod is None
    assert poz.kwota is None
    assert poz.pytanie == "Ile składek zapłacono w terminie za każdą grupę?"
    assert poz.warianty[0].adres == ADRES
    assert poz.adres == ADRES
    assert adres_pozycji(dzis, PARA) == ADRES


def test_pm_04_przyjecie_odpowiedzi_bez_podzialu_odmowa(
    k: Kontekst, ustaw_listy: Callable[..., None]
) -> None:
    _dwie_grupy(ustaw_listy)
    _wplac(k, date(2026, 6, 15), "1500")
    with pytest.raises(Odmowa) as blad:
        przyjmij_pozycje(_dzis(k, date(2026, 7, 1)), MAJ, (WYBOR_ZAPISU,))
    assert blad.value.kod == "cit.skladki_podzial"


# PM-05: dane SK-02 (wpłata w terminie) i ryczałt od dochodów spółek. Oba dają pusty wynik.
def test_pm_05_wplata_w_terminie_pusty_wynik(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    _sk_01(ustaw_listy)
    _wplac(k, date(2026, 6, 15), "2000")
    assert pozycje_miesiaca(_dzis(k, date(2026, 7, 1)), MAJ) == ()


def test_pm_05_ryczalt_od_dochodow_spolek_pusty_wynik(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    _sk_01(ustaw_listy)
    ryczalt = replace(
        k,
        firma=Firma(
            id="spolka-ryczalt-propozycja",
            nazwa="Spółka ryczałtowa",
            okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=RYCZALT_SPOLKI),),
        ),
    )
    assert pozycje_miesiaca(_dzis(ryczalt, date(2026, 7, 1)), MAJ) == ()


# SP-07: pozycja bez wypadkowej. Pozycja ZABLOKOWANE z powodem z usługi, bez wariantów i kodu.
def test_brak_wypadkowej_pozycja_zablokowana_z_powodem(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    ustaw_listy(_pozycja(pozycja_id=1, naleznosc=MAJ, wyplata=date(2026, 5, 29), wypadkowa=None))
    (poz,) = pozycje_miesiaca(_dzis(k, date(2026, 7, 1)), MAJ)
    assert poz.grupa is GrupaPozycji.ZABLOKOWANE
    assert poz.kod is None
    assert poz.warianty == ()
    assert poz.powod is not None
    assert poz.powod.kod == "cit.skladki_bez_kwoty"


def test_przyjecie_innego_wyboru_odmowa(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    _sk_01(ustaw_listy)
    with pytest.raises(Odmowa) as blad:
        przyjmij_pozycje(_dzis(k, date(2026, 7, 1)), MAJ, (WyborPozycji("cit.nkup", "2026-05", "zostaw"),))
    assert blad.value.kod == "cit.roznice_plac_wybor"


def test_przyjecie_bez_roznicy_odmowa(k: Kontekst, ustaw_listy: Callable[..., None]) -> None:
    _sk_01(ustaw_listy)
    dzis = _dzis(k, date(2026, 7, 1))
    przyjmij_pozycje(dzis, MAJ, (WYBOR_ZAPISU,))
    with pytest.raises(Odmowa) as blad:
        przyjmij_pozycje(dzis, MAJ, (WYBOR_ZAPISU,))
    assert blad.value.kod == "cit.roznice_plac_brak"
