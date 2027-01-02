"""Zasiłek opiekuńczy w usłudze: przykład 24 z opisu N06-place-2-6 na bazie, okres przez nowy rok.

Podstawę daje wynagrodzenie za pełny miesiąc bez list płac, więc scenariusz nie wymaga payroll.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place.baza_nieobecnosci import dodaj
from eliczydlo.moduly.place.dane_nieobecnosci import KodNieobecnosci, RodzajOpieki, WierszNieobecnosci
from eliczydlo.moduly.place.dane_opieka import PolecenieOpieki, WykorzystaneDni
from eliczydlo.moduly.place.dane_platnik import Wyplacajacy
from eliczydlo.moduly.place.dane_podstawa_zasilku import UzupelnieniePodstawy
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.usluga_opieka import licz_opieke
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)
# Dwa wiersze z 2026 roku po 30 dni dzieci: razem 60, czyli cały roczny limit z art. 33 ust. 1 pkt 1.
MIESIACE_2026 = (Okres(date(2026, 1, 1), date(2026, 1, 30)), Okres(date(2026, 3, 1), date(2026, 3, 30)))
BEZ_DNI_U_INNYCH = WykorzystaneDni(0, 0, 0)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "zasilek_opiekunczy.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=zbior.wczytaj())
    polaczenie.close()


def _umowa(k: Kontekst) -> int:
    osoba = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Pracownik",
            nazwisko="Testowy",
            pesel=None,
            data_urodzenia=date(1980, 1, 1),
            kobieta=False,
            nip=None,
            rola=Rola.PRACOWNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )
    praca = DodajUmowe(
        osoba_id=osoba,
        rodzaj=RodzajUmowy.UMOWA_O_PRACE,
        kontrakt_menedzerski=False,
        od=date(2020, 1, 1),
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
    return dodaj_umowe(k, praca).umowa_id


def _wiersz_2026(umowa_id: int, okres: Okres) -> WierszNieobecnosci:
    # Wiersz wypłacany przez płatnika ma dni w wierszu, więc limit roku liczy się z samych wierszy.
    return WierszNieobecnosci(
        umowa_placowa_id=umowa_id,
        miesiac_naleznosci=f"{okres.od:%Y-%m}",
        kod=KodNieobecnosci.K312,
        okres=okres,
        utworzono=datetime(2026, okres.od.month, 28, 10, 0, tzinfo=UTC),
        wyplaca=Wyplacajacy.PLATNIK,
        dni=30,
        kwota=Decimal("1000.00"),
        rodzaj_opieki=RodzajOpieki.CHORE_DZIECKO_DO_14,
    )


def _polecenie(umowa_id: int, dni_u_innych: WykorzystaneDni = BEZ_DNI_U_INNYCH) -> PolecenieOpieki:
    return PolecenieOpieki(
        umowa_id=umowa_id,
        rodzaj=RodzajOpieki.CHORE_DZIECKO_DO_14,
        okres=Okres(date(2026, 12, 31), date(2027, 1, 1)),
        urodzenie_dziecka=date(2020, 1, 1),
        inni_moga_zapewnic_opieke=False,
        dni_u_innych=dni_u_innych,
        podstawa=UzupelnieniePodstawy(
            miesiace=(),
            wynagrodzenie_pelnego_miesiaca=Decimal("5177.40"),
            kwartalne=Decimal(0),
            roczne=Decimal(0),
            minimalne_ma_zastosowanie=False,
        ),
    )


def _kwoty(wyniki: tuple[Obliczenie, ...]) -> list[Decimal]:
    return [wynik.kwota("zasilek_opiekunczy").wartosc for wynik in wyniki]


# Przykład 24: 60 dni dzieci w 2026 roku z wierszy: grudzień 0 zł, a 1.01.2027 nowy rok, 138,06 zł.
def test_przyklad_24_wiersze_roku_wyczerpuja_limit(k: Kontekst) -> None:
    numer = _umowa(k)
    for okres in MIESIACE_2026:
        dodaj(k.conn, _wiersz_2026(numer, okres))
    assert _kwoty(licz_opieke(k, _polecenie(numer))) == [Decimal("0"), Decimal("138.06")]


# Przykład 24, ta sama liczba dni podana jako dni u innych płatników w roku początku okresu.
def test_przyklad_24_dni_u_innych_wyczerpuja_limit_w_roku_poczatku(k: Kontekst) -> None:
    numer = _umowa(k)
    wyniki = licz_opieke(k, _polecenie(numer, WykorzystaneDni(60, 0, 0)))
    assert _kwoty(wyniki) == [Decimal("0"), Decimal("138.06")]


def test_dni_u_innych_ujemne_odmowa(k: Kontekst) -> None:
    numer = _umowa(k)
    with pytest.raises(Odmowa) as blad:
        licz_opieke(k, _polecenie(numer, WykorzystaneDni(-1, 0, 0)))
    assert blad.value.kod == "place.dni_ujemne"
