"""Usługa chorobowego na bazie testowej: oświadczenie roku, dni z listy i podział na miesiące.

Przykłady 26, 32 i 33 z opisu N06-place-2-4 oraz dwumiesięczna niezdolność. Listę płac zastępuje atrapa
funkcji nieobecności 331, bo baza testowa nie ma zatwierdzonych list.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place import usluga_choroba
from eliczydlo.moduly.place.dane_choroba import PolecenieChoroby, ZapiszDniChorobowe
from eliczydlo.moduly.place.dane_nieobecnosci import PrzyczynaChoroby
from eliczydlo.moduly.place.dane_odczyty import NieobecnoscRsa
from eliczydlo.moduly.place.dane_platnik import Wyplacajacy
from eliczydlo.moduly.place.dane_podstawa_zasilku import UzupelnieniePodstawy
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.operacje_choroba import OPERACJE_CHOROBY, FormaDniChorobowych
from eliczydlo.moduly.place.usluga_choroba import dni_chorobowego_w_roku, licz_chorobe, zapisz_dni_chorobowe
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "choroba.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=zbior.wczytaj())
    polaczenie.close()


def _osoba(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Pracownik",
            nazwisko="Testowy",
            pesel=None,
            data_urodzenia=date(1990, 1, 1),
            kobieta=False,
            nip=None,
            rola=Rola.PRACOWNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _praca(osoba_id: int, od: date) -> DodajUmowe:
    return DodajUmowe(
        osoba_id=osoba_id,
        rodzaj=RodzajUmowy.UMOWA_O_PRACE,
        kontrakt_menedzerski=False,
        od=od,
        do=None,
        wynagradzany=True,
        kup=Kup.PODSTAWOWE,
        pit2=False,
        pit2_platnikow=None,
        wniosek_31c=False,
        inny_tytul=None,
        inny_tytul_data=None,
        zarzad_inny_platnik=None,
        wymiar_licznik=1,
        wymiar_mianownik=1,
        norma_dobowa=None,
        dzielo_na_rzecz_pracodawcy=None,
        zwolnienie_fp=None,
        zwolnienie_fp_data=None,
        naleznosc_umowy=None,
        naleznosc_nieokreslona=False,
        dzialalnosc_oswiadczenie_data=None,
        skladki=WSZYSTKIE_SKLADKI,
    )


def _podstawa_stala(miesiac_pelny: str = "5177.40") -> UzupelnieniePodstawy:
    # Bez list płac podstawa to wynagrodzenie za pełny miesiąc; minimum 2027 jest niższe, więc zostaje 5177,40.
    return UzupelnieniePodstawy(
        miesiace=(),
        wynagrodzenie_pelnego_miesiaca=Decimal(miesiac_pelny),
        kwartalne=Decimal(0),
        roczne=Decimal(0),
        minimalne_ma_zastosowanie=True,
    )


def _polecenie(umowa_id: int, okres: Okres, flaga: bool | None = None, okres_zasilkowy: int = 0) -> PolecenieChoroby:
    return PolecenieChoroby(
        umowa_id=umowa_id,
        okres=okres,
        przyczyna=PrzyczynaChoroby.CHOROBA,
        bez_wyczekiwania=False,
        zasilek_trwa_z_poprzedniego_roku=flaga,
        dni_okresu_zasilkowego=okres_zasilkowy,
        dni_bez_prawa=0,
        stawka_zakladowa=None,
        podstawa=_podstawa_stala(),
    )


def test_zapis_i_odczyt_oswiadczenia_roku(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    assert zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=6)) > 0
    assert dni_chorobowego_w_roku(k, osoba_id, date(2027, 3, 1)) == 6


def test_zapis_ujemnych_dni_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=_osoba(k), rok=2027, dni=-1))
    assert blad.value.kod == "place.dni_ujemne"


# Przykład 32: brak oświadczenia o dniach roku to odmowa, a nie zero.
def test_przyklad_32_brak_oswiadczenia_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        dni_chorobowego_w_roku(k, _osoba(k), date(2027, 3, 1))
    assert blad.value.kod == "place.brak_dni_chorobowych"


# Przykład 33: lista 331 z 20 dniami w lutym 2027 i oświadczenie 6 dni: razem 26 przed 1.03.2027.
def test_przyklad_33_lista_i_oswiadczenie_razem(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    osoba_id = _osoba(k)
    zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=6))
    lista = NieobecnoscRsa(
        id=1,
        osoba_id=osoba_id,
        umowa_placowa_id=1,
        kod="331",
        okres=Okres(date(2027, 2, 1), date(2027, 2, 20)),
        wyplaca=Wyplacajacy.PLATNIK,
        dni=20,
        kwota=None,
    )

    def lista_331(_k: Kontekst, miesiac: Okres) -> tuple[NieobecnoscRsa, ...]:
        return (lista,) if miesiac.od == date(2027, 2, 1) else ()

    monkeypatch.setattr(usluga_choroba, "nieobecnosci_331", lista_331)
    assert dni_chorobowego_w_roku(k, osoba_id, date(2027, 3, 1)) == 26


# Przykład 26: choroba od 1.01.2027 bez odpowiedzi o zasiłek z poprzedniego roku to odmowa przełomu roku.
def test_przyklad_26_przelom_roku_bez_odpowiedzi(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    numer = dodaj_umowe(k, _praca(osoba_id, date(2020, 1, 1))).umowa_id
    with pytest.raises(Odmowa) as blad:
        licz_chorobe(k, _polecenie(numer, Okres(date(2027, 1, 1), date(2027, 1, 10)), flaga=None))
    assert blad.value.kod == "place.przelom_roku"


# Jeden miesiąc: 26 dni z oświadczenia, 10 dni choroby w marcu, kwoty jak w przykładzie 1.
def test_niezdolnosc_w_jednym_miesiacu(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    numer = dodaj_umowe(k, _praca(osoba_id, date(2020, 1, 1))).umowa_id
    zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=26))
    (miesiac,) = licz_chorobe(k, _polecenie(numer, Okres(date(2027, 3, 1), date(2027, 3, 10))))
    assert miesiac.kwota("wynagrodzenie_chorobowe").wartosc == Decimal("966.45")
    assert miesiac.kwota("zasilek_chorobowy").wartosc == Decimal("414.19")


# Niezdolność od 28.03 do 4.04.2027 dzieli się na dwa miesiące. Wynagrodzenie zużywa limit 33 dni (3 z 30 w roku),
# zasiłek idzie dalej bez zmiany podstawy.
def test_niezdolnosc_przez_dwa_miesiace(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    numer = dodaj_umowe(k, _praca(osoba_id, date(2020, 1, 1))).umowa_id
    zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=30))
    marzec, kwiecien = licz_chorobe(k, _polecenie(numer, Okres(date(2027, 3, 28), date(2027, 4, 4))))
    assert marzec.kwota("dni_wynagrodzenia").wartosc == Decimal(3)
    assert marzec.kwota("dni_zasilku").wartosc == Decimal(1)
    assert kwiecien.kwota("dni_wynagrodzenia").wartosc == Decimal(0)
    assert kwiecien.kwota("dni_zasilku").wartosc == Decimal(4)
    assert kwiecien.kwota("zasilek_chorobowy").wartosc == Decimal("552.26")


def test_operacja_zapisu_zapisuje_oswiadczenie(k: Kontekst) -> None:
    (operacja,) = OPERACJE_CHOROBY
    assert operacja.klucz == "place.dni_chorobowe_zapisz"
    osoba_id = _osoba(k)
    operacja.wykonaj(k, FormaDniChorobowych(osoba_id=osoba_id, rok=2027, dni=6))
    assert dni_chorobowego_w_roku(k, osoba_id, date(2027, 3, 1)) == 6
