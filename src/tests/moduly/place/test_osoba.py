"""Statusy osób płatnika i stopa wypadkowa: okna na dzień, nakładanie, wycofanie i stopa od roku składkowego."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place.dane_osoba import (
    DaneWypadkowe,
    PoprawStope,
    RodzajStatusu,
    UstawStope,
    WycofajStatus,
    ZakonczStatus,
    ZapiszLiczbeUbezpieczonych,
    ZapiszNiepelnosprawnosc,
    ZapiszStatus,
)
from eliczydlo.moduly.place.usluga_osoba import (
    dane_wypadkowe,
    popraw_stope_wypadkowa,
    status_osoby,
    statusy_osoby,
    ustaw_stope_wypadkowa,
    wycofaj_status,
    zakoncz_status,
    zapisz_liczbe_ubezpieczonych,
    zapisz_niepelnosprawnosc,
    zapisz_status,
)
from eliczydlo.moduly.rdzen.dane_osoby import Adres, ZapiszOsobe, Rola
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PODSTAWA = "Podstawa testowa"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "place.sqlite")
    yield kontekst_testowy(polaczenie)
    polaczenie.close()


@pytest.fixture
def osoba(k: Kontekst) -> int:
    # Status wskazuje osobę z kartoteki, więc każdy test zakłada fikcyjnego wspólnika.
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Anna",
            nazwisko="Testowa",
            pesel=None,
            data_urodzenia=date(1985, 3, 7),
            kobieta=True,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _ustaw(k: Kontekst, od: date, stopa: str, do: date | None = None, bez_konca: bool = True) -> int:
    return ustaw_stope_wypadkowa(
        k,
        UstawStope(od=od, do=do, bez_konca=bez_konca, stopa=Decimal(stopa), podstawa=PODSTAWA),
    )


# Przyjęcie: otwarta od 2025-04-01, nowa od 2026-04-01 kończy tamtą na 2026-03-31.
def test_nowa_stopa_konczy_otwarta_na_dzien_przed_od(k: Kontekst) -> None:
    _ustaw(k, date(2025, 4, 1), "0.0167")
    _ustaw(k, date(2026, 4, 1), "0.0150")
    assert dane_wypadkowe(k, date(2026, 3, 31)).stopa_z_zus == Decimal("0.0167")
    assert dane_wypadkowe(k, date(2026, 4, 1)).stopa_z_zus == Decimal("0.0150")
    assert dane_wypadkowe(k, date(2040, 1, 1)).stopa_z_zus == Decimal("0.0150")


# Przyjęcie: nowa od 2025-04-01 odmawia i niczego nie zmienia.
def test_stopa_od_dnia_otwartej_odmawia_i_nic_nie_zmienia(k: Kontekst) -> None:
    _ustaw(k, date(2025, 4, 1), "0.0167")
    with pytest.raises(Odmowa) as blad:
        _ustaw(k, date(2025, 4, 1), "0.0150")
    assert blad.value.kod == "place.stopa_pozniejsza"
    assert blad.value.pole == "od"
    assert blad.value.komunikat == "Ta stopa zaczyna się 01.04.2025. Popraw ją zamiast dodawać nową."
    assert dane_wypadkowe(k, date(2025, 4, 1)).stopa_z_zus == Decimal("0.0167")
    assert dane_wypadkowe(k, date(2030, 1, 1)).stopa_z_zus == Decimal("0.0167")


@pytest.mark.parametrize("stopa", ["0", "1", "1.67"])
def test_stopa_poza_zakresem_odmawia(k: Kontekst, stopa: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _ustaw(k, date(2025, 4, 1), stopa)
    assert blad.value.kod == "place.stopa_poza_zakresem"
    assert blad.value.pole == "stopa"


def test_poprawka_bez_daty_konca_odmawia_i_zostawia_date(k: Kontekst) -> None:
    stopa_id = _ustaw(k, date(2025, 4, 1), "0.0167", do=date(2026, 3, 31), bez_konca=False)
    with pytest.raises(Odmowa) as blad:
        popraw_stope_wypadkowa(
            k,
            PoprawStope(
                id=stopa_id,
                od=date(2025, 4, 1),
                do=None,
                bez_konca=False,
                stopa=Decimal("0.0150"),
                podstawa=PODSTAWA,
            ),
        )
    assert blad.value.kod == "place.stopa_bez_konca"
    assert dane_wypadkowe(k, date(2026, 3, 31)).stopa_z_zus == Decimal("0.0167")
    assert dane_wypadkowe(k, date(2026, 4, 1)).stopa_z_zus is None


def test_liczba_ubezpieczonych_liczy_sie_od_1_kwietnia(k: Kontekst) -> None:
    zapisz_liczbe_ubezpieczonych(k, ZapiszLiczbeUbezpieczonych(rok_skladkowy=2026, liczba=9))
    assert dane_wypadkowe(k, date(2026, 3, 31)).liczba_ubezpieczonych is None
    assert dane_wypadkowe(k, date(2026, 4, 1)).liczba_ubezpieczonych == 9


def test_brak_liczby_i_stopy_nie_odmawia(k: Kontekst) -> None:
    assert dane_wypadkowe(k, date(2026, 4, 1)) == DaneWypadkowe(None, None)


def test_statusy_osoby_zwracaja_okna_bez_przycinania(k: Kontekst, osoba: int) -> None:
    zapisz_status(
        k,
        ZapiszStatus(osoba, RodzajStatusu.EMERYTURA_RENTA, date(2025, 1, 1), date(2026, 2, 10), "1", PODSTAWA),
    )
    zapisz_status(
        k,
        ZapiszStatus(osoba, RodzajStatusu.EMERYTURA_RENTA, date(2026, 2, 11), None, "0", PODSTAWA),
    )
    okna = statusy_osoby(k, osoba, Okres(date(2026, 2, 1), date(2026, 2, 28)))
    assert [(okno.od, okno.do, okno.wartosc) for okno in okna] == [
        (date(2025, 1, 1), date(2026, 2, 10), "1"),
        (date(2026, 2, 11), None, "0"),
    ]
    assert status_osoby(k, osoba, RodzajStatusu.EMERYTURA_RENTA, date(2026, 2, 10)) == "1"
    assert status_osoby(k, osoba, RodzajStatusu.EMERYTURA_RENTA, date(2026, 2, 11)) == "0"


def test_dwa_okna_tego_samego_rodzaju_nie_nakladaja_sie(k: Kontekst, osoba: int) -> None:
    zapisz_status(
        k,
        ZapiszStatus(osoba, RodzajStatusu.EMERYTURA_RENTA, date(2025, 1, 1), date(2026, 2, 10), "1", PODSTAWA),
    )
    with pytest.raises(Odmowa) as blad:
        zapisz_status(
            k,
            ZapiszStatus(osoba, RodzajStatusu.EMERYTURA_RENTA, date(2026, 2, 10), None, "0", PODSTAWA),
        )
    assert blad.value.kod == "place.status_naklada_sie"


def test_otwarte_orzeczenie_blokuje_nowe_i_nic_nie_zapisuje(k: Kontekst, osoba: int) -> None:
    zapisz_niepelnosprawnosc(
        k,
        ZapiszNiepelnosprawnosc(
            osoba_id=osoba,
            od=date(2025, 1, 1),
            do=None,
            cyfra_tytulu="1",
            stopien="lekki",
            podstawa=PODSTAWA,
        ),
    )
    with pytest.raises(Odmowa) as blad:
        zapisz_niepelnosprawnosc(
            k,
            ZapiszNiepelnosprawnosc(
                osoba_id=osoba,
                od=date(2026, 5, 1),
                do=None,
                cyfra_tytulu="2",
                stopien="znaczny",
                podstawa=PODSTAWA,
            ),
        )
    assert blad.value.kod == "place.orzeczenie_otwarte"
    assert blad.value.pole == "od"
    wartosci = {okno.wartosc for okno in statusy_osoby(k, osoba, Okres(date(2026, 5, 1), date(2026, 5, 31)))}
    assert wartosci == {"1", "lekki"}


def test_zakonczenie_statusu_ustawia_ostatni_dzien(k: Kontekst, osoba: int) -> None:
    zapisz_status(
        k,
        ZapiszStatus(osoba, RodzajStatusu.EMERYTURA_RENTA, date(2025, 1, 1), None, "1", PODSTAWA),
    )
    zakoncz_status(k, ZakonczStatus(osoba, RodzajStatusu.EMERYTURA_RENTA, date(2026, 2, 10)))
    assert status_osoby(k, osoba, RodzajStatusu.EMERYTURA_RENTA, date(2026, 2, 10)) == "1"
    assert status_osoby(k, osoba, RodzajStatusu.EMERYTURA_RENTA, date(2026, 2, 11)) is None


def test_wycofanie_bez_powodu_i_drugi_raz_odmawia(k: Kontekst, osoba: int) -> None:
    wynik = zapisz_status(
        k,
        ZapiszStatus(osoba, RodzajStatusu.FEP, date(2026, 3, 1), None, "1", PODSTAWA),
    )
    with pytest.raises(Odmowa) as bez_powodu:
        wycofaj_status(k, WycofajStatus(status_id=wynik.id, powod=""))
    assert bez_powodu.value.kod == "place.powod_pusty"
    wycofaj_status(k, WycofajStatus(status_id=wynik.id, powod="Wpisano omyłkowo"))
    with pytest.raises(Odmowa) as drugi_raz:
        wycofaj_status(k, WycofajStatus(status_id=wynik.id, powod="Wpisano omyłkowo"))
    assert drugi_raz.value.kod == "place.status_wycofany"
    assert status_osoby(k, osoba, RodzajStatusu.FEP, date(2026, 3, 1)) is None
