"""Odczyty umów dla list płac i zasiłków: przykłady 22-01 do 22-04 z opisu kroku N06-place-3-22.

Oczekiwane wartości są przepisane z opisu, a nie liczone usługą. Osoby i firmy są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy, ZmienUmowe
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe, zmien_umowe
from eliczydlo.moduly.place.usluga_umowy_odczyt import dzien_ustania, osoby_z_chorobowym
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)
Z_CHOROBOWYM = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)
BEZ_CHOROBOWEGO = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.ZDROWOTNE)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "odczyty.sqlite")
    yield kontekst_testowy(polaczenie)
    polaczenie.close()


def _osoba(k: Kontekst, imie: str, rola: Rola = Rola.PRACOWNIK) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowy",
            pesel=None,
            data_urodzenia=date(1980, 1, 1),
            kobieta=False,
            nip=None,
            rola=rola,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _zlecenie(osoba_id: int, od: date, do: date | None = None, skladki: tuple[Skladka, ...] = ()) -> DodajUmowe:
    return DodajUmowe(
        osoba_id=osoba_id,
        rodzaj=RodzajUmowy.UMOWA_ZLECENIA,
        kontrakt_menedzerski=False,
        od=od,
        do=do,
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
        skladki=skladki,
    )


def _praca(osoba_id: int, od: date) -> DodajUmowe:
    """Umowa o pracę 1/1 ze wszystkimi składkami, jak wymaga reguła umowy o pracę."""
    return replace(
        _zlecenie(osoba_id, od, skladki=WSZYSTKIE_SKLADKI),
        rodzaj=RodzajUmowy.UMOWA_O_PRACE,
        kup=Kup.PODSTAWOWE,
        wymiar_licznik=1,
        wymiar_mianownik=1,
    )


def _zmiana(umowa_id: int, zmiana_od: date, p: DodajUmowe) -> ZmienUmowe:
    """Pełne warunki z `p` od dnia `zmiana_od`. Osoba i rodzaj są stałe, więc zmiana ich nie niesie."""
    return ZmienUmowe(
        umowa_id=umowa_id,
        zmiana_od=zmiana_od,
        wynagradzany=p.wynagradzany,
        kup=p.kup,
        pit2=p.pit2,
        pit2_platnikow=p.pit2_platnikow,
        wniosek_31c=p.wniosek_31c,
        inny_tytul=p.inny_tytul,
        inny_tytul_data=p.inny_tytul_data,
        zarzad_inny_platnik=p.zarzad_inny_platnik,
        wymiar_licznik=p.wymiar_licznik,
        wymiar_mianownik=p.wymiar_mianownik,
        norma_dobowa=p.norma_dobowa,
        dzielo_na_rzecz_pracodawcy=p.dzielo_na_rzecz_pracodawcy,
        zwolnienie_fp=p.zwolnienie_fp,
        zwolnienie_fp_data=p.zwolnienie_fp_data,
        naleznosc_umowy=p.naleznosc_umowy,
        naleznosc_nieokreslona=p.naleznosc_nieokreslona,
        dzialalnosc_oswiadczenie_data=p.dzialalnosc_oswiadczenie_data,
        skladki=p.skladki,
    )


# 22-01: aneks od 1.03 nie kończy umowy, więc dzień ustania to None.
def test_aneks_nie_konczy_umowy(k: Kontekst) -> None:
    osoba = _osoba(k, "Aneks")
    p = _praca(osoba, date(2026, 1, 1))
    numer = dodaj_umowe(k, p).umowa_id
    zmien_umowe(k, _zmiana(numer, date(2026, 3, 1), replace(p, wymiar_mianownik=2)))
    assert dzien_ustania(k, numer) is None


# 22-02: umowa zakończona 30.06.2026 daje ten dzień.
def test_zakonczona_umowa_daje_dzien_konca(k: Kontekst) -> None:
    osoba = _osoba(k, "Koniec")
    numer = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1), date(2026, 6, 30))).umowa_id
    assert dzien_ustania(k, numer) == date(2026, 6, 30)


# 22-03: pracownik, zleceniobiorca z chorobowym, zleceniobiorca bez chorobowego i współpracująca dają 2.
def test_osoby_z_chorobowym_przyklad_czterech_osob(k: Kontekst) -> None:
    dzien = date(2027, 3, 1)
    dodaj_umowe(k, _praca(_osoba(k, "Pracownik"), date(2026, 6, 1)))
    dodaj_umowe(k, _zlecenie(_osoba(k, "Zlecenie"), date(2026, 6, 1), skladki=Z_CHOROBOWYM))
    dodaj_umowe(k, _zlecenie(_osoba(k, "Bez"), date(2026, 6, 1), skladki=BEZ_CHOROBOWEGO))
    wspolpracujaca = _osoba(k, "Wspolpracujaca", rola=Rola.OSOBA_WSPOLPRACUJACA)
    dodaj_umowe(k, _zlecenie(wspolpracujaca, date(2026, 6, 1), skladki=Z_CHOROBOWYM))
    assert osoby_z_chorobowym(k, dzien) == 2


# 22-04: brak umowy o tym numerze to odmowa, a nie dzień ustania.
def test_brak_umowy_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        dzien_ustania(k, 999)
    assert blad.value.kod == "place.brak_umowy"
