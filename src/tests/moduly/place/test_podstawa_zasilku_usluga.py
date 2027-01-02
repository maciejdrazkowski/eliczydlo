"""Usługa podstawy wymiaru zasiłku: przykład 29 z opisu N06-place-2-3, część z brakującymi danymi bez list płac.

Scenariusz z miesiącem z chorobą bez godzin wymaga list płac i nieobecności, więc nie stoi tutaj.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from eliczydlo.moduly.place.dane_podstawa_zasilku import UzupelnieniePodstawy
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.usluga_podstawa_zasilku import podstawa_dla
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "podstawa_zasilku.sqlite")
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
            data_urodzenia=date(1980, 1, 1),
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


# Przykład 29: brak kwartalnych, rocznych i minimum w usłudze to odmowa z nazwą pola, bez zera.
@pytest.mark.parametrize("pole", ["kwartalne", "roczne", "minimalne_ma_zastosowanie"])
def test_przyklad_29_brak_danych_podstawy(k: Kontekst, pole: str) -> None:
    numer = dodaj_umowe(k, _praca(_osoba(k), date(2020, 1, 1))).umowa_id
    bazowe: dict[str, Any] = {
        "miesiace": (),
        "wynagrodzenie_pelnego_miesiaca": Decimal("5000"),
        "kwartalne": Decimal(0),
        "roczne": Decimal(0),
        "minimalne_ma_zastosowanie": True,
    }
    with pytest.raises(Odmowa) as blad:
        podstawa_dla(k, numer, date(2027, 5, 1), UzupelnieniePodstawy(**{**bazowe, pole: None}))
    assert blad.value.kod == "place.brak_danych_podstawy"
    assert blad.value.pole == pole
