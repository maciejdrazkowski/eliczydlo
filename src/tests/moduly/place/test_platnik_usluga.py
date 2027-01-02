"""Płatnik przy zasiłkach, usługa: przykłady 15 do 19 z opisu kroku N06-place-2-1, wartości przepisane z opisu.

Osoby, firmy i umowy są fikcyjne. Okna podlegania właściciela i osób współpracujących podstawia atrapa, bo ich
kartoteka ZUS ma własny test w module zus.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.place import usluga_platnik
from eliczydlo.moduly.place.dane_platnik import DaneWyplacajacego, Wyplacajacy
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.usluga_platnik import kto_wyplaca
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
# NIP fikcyjny z poprawną sumą kontrolną.
NIP_WLASCICIELA = "1234563218"
Z_CHOROBOWYM = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)
DZIEN_ZASILKU = date(2027, 1, 4)
CECHY_JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
CECHY_SPOLKI_CYWILNEJ = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


@dataclass(frozen=True, slots=True)
class _Okno:
    """Fragment okna podlegania: tylko pola, których czyta usługa."""

    okres: Okres
    chorobowe: bool
    zawieszone: bool


def _atrapa_podlegania(z_chorobowym: frozenset[int]) -> Callable[[Kontekst, int, Okres], tuple[_Okno, ...]]:
    def podleganie(_k: Kontekst, osoba_id: int, okres: Okres) -> tuple[_Okno, ...]:
        return (_Okno(okres=okres, chorobowe=osoba_id in z_chorobowym, zawieszone=False),)

    return podleganie


def _firma(forma: Forma, od: date, cechy: Cechy) -> Firma:
    return Firma(
        id=f"firma-{forma.name.lower()}-{od.year}",
        nazwa="Firma fikcyjna",
        okresy=(OkresCech(okno=Okno(od=od, do=None), cechy=cechy),),
    )


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "platnik.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=zbior.wczytaj())
    polaczenie.close()


def _osoba(k: Kontekst, imie: str, rola: Rola = Rola.PRACOWNIK, nip: str | None = None) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowy",
            pesel=None,
            data_urodzenia=date(1980, 1, 1),
            kobieta=False,
            nip=nip,
            rola=rola,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _zlecenie(osoba_id: int, od: date) -> DodajUmowe:
    return DodajUmowe(
        osoba_id=osoba_id,
        rodzaj=RodzajUmowy.UMOWA_ZLECENIA,
        kontrakt_menedzerski=False,
        od=od,
        do=None,
        wynagradzany=True,
        kup=Kup.BRAK,
        pit2=False,
        pit2_platnikow=None,
        wniosek_31c=False,
        inny_tytul=None,
        inny_tytul_data=None,
        zarzad_inny_platnik=None,
        wymiar_licznik=None,
        wymiar_mianownik=None,
        norma_dobowa=None,
        dzielo_na_rzecz_pracodawcy=None,
        zwolnienie_fp=None,
        zwolnienie_fp_data=None,
        naleznosc_umowy=None,
        naleznosc_nieokreslona=False,
        dzialalnosc_oswiadczenie_data=None,
        skladki=Z_CHOROBOWYM,
    )


def _umowy_z_chorobowym(k: Kontekst, liczba: int) -> int:
    """Zapisuje `liczba` osób z umową zlecenia z chorobowym i zwraca numer pierwszej umowy."""
    pierwsza = 0
    for nr in range(liczba):
        osoba = _osoba(k, f"Pracownik {nr}")
        umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
        if nr == 0:
            pierwsza = umowa
    return pierwsza


def _wyplaca(obliczenie: Obliczenie) -> str:
    wartosc = obliczenie.ustalenie("wyplaca").wartosc
    assert isinstance(wartosc, str)
    return wartosc


def _bez_liczby() -> DaneWyplacajacego:
    return DaneWyplacajacego(po_ustaniu=False, zus_od_poprzedniego_roku=False, liczba_ubezpieczonych=None)


# Przykład 15: w JDG 20 osób z umów i właściciel z chorobowym na 30.11.2026, razem 21, więc płatnik.
def test_jdg_20_umow_i_wlasciciel_z_chorobowym_daje_21_i_platnika(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch,
) -> None:
    umowa_id = _umowy_z_chorobowym(k, 20)
    wlasciciel = _osoba(k, "Właściciel", Rola.WLASCICIEL, NIP_WLASCICIELA)
    monkeypatch.setattr(usluga_platnik, "podleganie", _atrapa_podlegania(frozenset({wlasciciel})))

    obliczenie = kto_wyplaca(k, umowa_id, DZIEN_ZASILKU, _bez_liczby())

    assert obliczenie.kwota("liczba_ubezpieczonych").wartosc == 21
    assert _wyplaca(obliczenie) == Wyplacajacy.PLATNIK.value


# Przykład 16: jak 15, ale właściciel bez chorobowego, więc 20 i ZUS.
def test_jdg_20_umow_i_wlasciciel_bez_chorobowego_daje_20_i_zus(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch,
) -> None:
    umowa_id = _umowy_z_chorobowym(k, 20)
    _osoba(k, "Właściciel", Rola.WLASCICIEL, NIP_WLASCICIELA)
    monkeypatch.setattr(usluga_platnik, "podleganie", _atrapa_podlegania(frozenset()))

    obliczenie = kto_wyplaca(k, umowa_id, DZIEN_ZASILKU, _bez_liczby())

    assert obliczenie.kwota("liczba_ubezpieczonych").wartosc == 20
    assert _wyplaca(obliczenie) == Wyplacajacy.ZUS.value


# Przykład 17: w spółce cywilnej 20 osób z umów, wspólnicy są osobnymi płatnikami, więc zostaje 20 i ZUS.
def test_spolka_cywilna_20_umow_zostaje_20_i_zus(k: Kontekst) -> None:
    umowa_id = _umowy_z_chorobowym(k, 20)
    k_sc = replace(k, firma=_firma(Forma.SPOLKA_CYWILNA, date(2026, 1, 1), CECHY_SPOLKI_CYWILNEJ))

    obliczenie = kto_wyplaca(k_sc, umowa_id, DZIEN_ZASILKU, _bez_liczby())

    assert obliczenie.kwota("liczba_ubezpieczonych").wartosc == 20
    assert _wyplaca(obliczenie) == Wyplacajacy.ZUS.value


# Przykład 18: dane firmy zaczynają się 1.01.2027, po 30 listopada 2026, a liczby nie podano: odmowa.
def test_dane_firmy_po_30_listopada_bez_liczby_odmowa(k: Kontekst) -> None:
    umowa_id = _umowy_z_chorobowym(k, 1)
    k_2027 = replace(k, firma=_firma(Forma.JDG, date(2027, 1, 1), CECHY_JDG))

    with pytest.raises(Odmowa) as blad:
        kto_wyplaca(k_2027, umowa_id, DZIEN_ZASILKU, _bez_liczby())

    assert blad.value.kod == "place.brak_liczby_ubezpieczonych"


# Przykład 19: ta sama firma, liczba podana przez użytkownika (21), więc płatnik.
def test_dane_firmy_po_30_listopada_z_podana_liczba_platnik(k: Kontekst) -> None:
    umowa_id = _umowy_z_chorobowym(k, 1)
    k_2027 = replace(k, firma=_firma(Forma.JDG, date(2027, 1, 1), CECHY_JDG))
    dane = DaneWyplacajacego(po_ustaniu=False, zus_od_poprzedniego_roku=False, liczba_ubezpieczonych=21)

    obliczenie = kto_wyplaca(k_2027, umowa_id, DZIEN_ZASILKU, dane)

    assert obliczenie.kwota("liczba_ubezpieczonych").wartosc == 21
    assert _wyplaca(obliczenie) == Wyplacajacy.PLATNIK.value
