"""Podgląd i odnotowanie zgłoszenia ZUS: przykłady 3 do 7 z opisu kroku N06-place-2-17.

Daty i odmowy są przepisane z przykładów opisu, a nie liczone usługą. Osoba i firma są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place.dane_kedu_zgloszenia import RodzajZgloszenia
from eliczydlo.moduly.place.dane_odnotowanie import CofnijOdnotowanie, OdnotujZgloszenie
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.usluga_odnotowanie import cofnij_odnotowanie, odnotuj_zgloszenie
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.baza_zlozenia import zlozenia_czynne
from eliczydlo.moduly.rdzen.dane_osoba import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zlozenia import zlozenia
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import WARSZAWA
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "odnotowanie.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2024, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(polaczenie), firma=firma, przepisy=przepisy)
    polaczenie.close()


def _odmowa(kod: str, wywolanie: Callable[[], object]) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    assert blad.value.kod == kod
    return blad.value


def _osoba(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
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


def _umowa(k: Kontekst, osoba_id: int, od: date, do: date | None) -> int:
    return dodaj_umowe(
        k,
        DodajUmowe(
            osoba_id=osoba_id,
            rodzaj=RodzajUmowy.UMOWA_O_PRACE,
            kontrakt_menedzerski=False,
            od=od,
            do=do,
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
            norma_dobowa=Decimal(8),
            dzielo_na_rzecz_pracodawcy=None,
            zwolnienie_fp=None,
            zwolnienie_fp_data=None,
            naleznosc_umowy=None,
            naleznosc_nieokreslona=False,
            dzialalnosc_oswiadczenie_data=None,
            skladki=WSZYSTKIE_SKLADKI,
        ),
    ).umowa_id


def _odnotowanie(
    umowa_id: int,
    rodzaj: RodzajZgloszenia,
    zdarzenie: date,
    numer: str | None = None,
) -> OdnotujZgloszenie:
    return OdnotujZgloszenie(
        umowa_id=umowa_id,
        rodzaj=rodzaj,
        zdarzenie=zdarzenie,
        zlozono=datetime(2027, 6, 2, tzinfo=WARSZAWA),
        numer=numer,
    )


# Przykład 3: odnotowanie ZUA od dnia początku i ZWUA od dnia końca umowy daje po jednym złożeniu w kanale ZUS.


def test_przyklad_3_odnotowanie_zua_i_zwua_w_kanale_zus(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, date(2027, 6, 1), date(2027, 12, 31))

    odnotuj_zgloszenie(k, _odnotowanie(umowa, RodzajZgloszenia.ZUA, date(2027, 6, 1), "ZUA-1"))
    odnotuj_zgloszenie(k, _odnotowanie(umowa, RodzajZgloszenia.ZWUA, date(2027, 12, 31), "ZWUA-1"))

    assert len(zlozenia(k, KanalZlozenia.ZUS, "ZUA", "2027-06-01")) == 1
    assert len(zlozenia(k, KanalZlozenia.ZUS, "ZWUA", "2027-12-31")) == 1


# Przykład 4: odnotowanie bez numeru jest przyjęte, a identyfikator zostaje pusty.


def test_przyklad_4_odnotowanie_bez_numeru_jest_przyjete(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, date(2027, 6, 1), None)

    odnotuj_zgloszenie(k, _odnotowanie(umowa, RodzajZgloszenia.ZUA, date(2027, 6, 1), None))

    (wpis,) = zlozenia(k, KanalZlozenia.ZUS, "ZUA", "2027-06-01")
    assert wpis.status is StatusZlozenia.PRZYJETE
    assert wpis.identyfikator is None


# Przykład 5: drugie odnotowanie tego samego zgłoszenia odmawia.


def test_przyklad_5_drugi_raz_odmowa_juz_odnotowane(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, date(2027, 6, 1), None)
    odnotuj_zgloszenie(k, _odnotowanie(umowa, RodzajZgloszenia.ZUA, date(2027, 6, 1)))

    _odmowa(
        "place.zgloszenie_juz_odnotowane",
        lambda: odnotuj_zgloszenie(k, _odnotowanie(umowa, RodzajZgloszenia.ZUA, date(2027, 6, 1))),
    )


# Przykład 6: dzień, który nie jest ani początkiem, ani końcem umowy, odmawia.


def test_przyklad_6_dzien_inny_niz_poczatek_i_koniec_odmowa(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, date(2027, 6, 1), None)

    _odmowa(
        "place.zgloszenie_inny_dzien",
        lambda: odnotuj_zgloszenie(k, _odnotowanie(umowa, RodzajZgloszenia.ZUA, date(2027, 6, 2))),
    )


# Przykład 7: cofnięcie bez powodu odmawia, a z powodem zdejmuje wpis z czynnych złożeń.


def test_przyklad_7_cofniecie_bez_powodu_odmowa(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, date(2027, 6, 1), None)
    zlozenie_id = odnotuj_zgloszenie(k, _odnotowanie(umowa, RodzajZgloszenia.ZUA, date(2027, 6, 1)))

    _odmowa("place.powod_pusty", lambda: cofnij_odnotowanie(k, CofnijOdnotowanie(zlozenie_id, "   ")))


def test_przyklad_7_cofniecie_z_powodem_wraca_na_liste(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = _umowa(k, osoba, date(2027, 6, 1), None)
    zlozenie_id = odnotuj_zgloszenie(k, _odnotowanie(umowa, RodzajZgloszenia.ZUA, date(2027, 6, 1)))

    cofnij_odnotowanie(k, CofnijOdnotowanie(zlozenie_id, "Pomyłka w dacie"))

    assert all(z.id != zlozenie_id for z in zlozenia_czynne(k.conn))
