"""Wyrównanie macierzyńskiego na bazie: przykłady 24 do 29, 33 i 34 z opisu kroku N06-place-2-5.

Części to wiersze 311 z bazy, a osoba i umowy powstają przez usługi, jak w produkcji. Wartości oczekiwane są z przykładów.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place.baza_nieobecnosci import dodaj
from eliczydlo.moduly.place.dane_macierzynski import PolecenieWyrownania
from eliczydlo.moduly.place.dane_nieobecnosci import KodNieobecnosci, WierszNieobecnosci
from eliczydlo.moduly.place.dane_platnik import Wyplacajacy
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.usluga_macierzynski import licz_wyrownanie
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
POROD = date(2026, 6, 1)
# 140 dni od porodu, bo tyle dni ma część macierzyńskiego z przykładu 24.
CZESC = Okres(date(2026, 6, 1), date(2026, 10, 18))
TERAZ = datetime(2027, 1, 12, 10, 30, tzinfo=UTC)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "macierzynski.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=zbior.wczytaj())
    polaczenie.close()


def _osoba(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Pracownica",
            nazwisko="Testowa",
            pesel=None,
            data_urodzenia=date(1990, 1, 1),
            kobieta=True,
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


def _wiersz311(umowa_id: int, wyplaca: Wyplacajacy = Wyplacajacy.PLATNIK) -> WierszNieobecnosci:
    """Zasiłek macierzyński za 140 dni z podstawą 6000 zł i kwotą wypłaconą 22 820 zł, czyli 81,5 %."""
    zus = wyplaca is Wyplacajacy.ZUS
    return WierszNieobecnosci(
        umowa_placowa_id=umowa_id,
        miesiac_naleznosci="2026-06",
        kod=KodNieobecnosci.K311,
        okres=CZESC,
        utworzono=TERAZ,
        wyplaca=wyplaca,
        dni=None if zus else 140,
        kwota=None if zus else Decimal("22820"),
        podstawa_wymiaru=Decimal("6000"),
    )


def _wyrownanie(k: Kontekst, umowa_id: int, zlozono: date = date(2027, 6, 1), poza_firma: bool = False) -> Decimal:
    polecenie = PolecenieWyrownania(
        umowa_id=umowa_id, porod=POROD, zlozono=zlozono, rodzicielski_poza_firma=poza_firma,
    )
    return licz_wyrownanie(k, polecenie).kwota("wyrownanie").wartosc


# Przykład 24: 28 000 zł w 100 % minus 22 820 zł wypłaconych daje 5 180 zł.
def test_przyklad_24_wyrownanie_z_wierszy_311(k: Kontekst) -> None:
    umowa = dodaj_umowe(k, _praca(_osoba(k), date(2020, 1, 1))).umowa_id
    dodaj(k.conn, _wiersz311(umowa))
    assert _wyrownanie(k, umowa) == Decimal("5180")


# Przykład 25: wniosek 31.05.2027 przed końcem pierwszego roku życia dziecka to odmowa.
def test_przyklad_25_wniosek_przed_rokiem_z_bazy(k: Kontekst) -> None:
    umowa = dodaj_umowe(k, _praca(_osoba(k), date(2020, 1, 1))).umowa_id
    dodaj(k.conn, _wiersz311(umowa))
    with pytest.raises(Odmowa) as blad:
        _wyrownanie(k, umowa, zlozono=date(2027, 5, 31))
    assert blad.value.kod == "place.wyrownanie_przed_rokiem"


# Przykład 26: wniosek 2.06.2027 jest przyjęty, kwota zostaje 5 180 zł.
def test_przyklad_26_wniosek_po_roku_z_bazy(k: Kontekst) -> None:
    umowa = dodaj_umowe(k, _praca(_osoba(k), date(2020, 1, 1))).umowa_id
    dodaj(k.conn, _wiersz311(umowa))
    assert _wyrownanie(k, umowa, zlozono=date(2027, 6, 2)) == Decimal("5180")


# Przykład 28: brak wierszy 311 to odmowa, a nie zero.
def test_przyklad_28_brak_wierszy_311(k: Kontekst) -> None:
    umowa = dodaj_umowe(k, _praca(_osoba(k), date(2020, 1, 1))).umowa_id
    with pytest.raises(Odmowa) as blad:
        _wyrownanie(k, umowa)
    assert blad.value.kod == "place.brak_czesci_do_wyrownania"
    assert blad.value.pole == "porod"


# Przykład 29: zasiłek wypłacał ZUS, więc wyrównanie też jest po stronie ZUS.
def test_przyklad_29_zasilek_wyplacany_przez_zus(k: Kontekst) -> None:
    umowa = dodaj_umowe(k, _praca(_osoba(k), date(2020, 1, 1))).umowa_id
    dodaj(k.conn, _wiersz311(umowa, wyplaca=Wyplacajacy.ZUS))
    with pytest.raises(Odmowa) as blad:
        _wyrownanie(k, umowa)
    assert blad.value.kod == "place.wyrownanie_wyplaca_zus"
    assert blad.value.pole == "umowa_id"


# Przykład 33: wiersz 319 w pierwszym roku ma druga umowa tej samej osoby, więc wyrównanie nie przysługuje.
def test_przyklad_33_rodzicielski_w_drugiej_umowie_tej_osoby(k: Kontekst) -> None:
    osoba = _osoba(k)
    umowa = dodaj_umowe(k, _praca(osoba, date(2020, 1, 1))).umowa_id
    druga = dodaj_umowe(k, _praca(osoba, date(2026, 7, 1))).umowa_id
    dodaj(k.conn, _wiersz311(umowa))
    dodaj(
        k.conn,
        WierszNieobecnosci(
            umowa_placowa_id=druga,
            miesiac_naleznosci="2026-08",
            kod=KodNieobecnosci.K319,
            okres=Okres(date(2026, 8, 1), date(2026, 8, 31)),
            utworzono=TERAZ,
            wyplaca=Wyplacajacy.PLATNIK,
            dni=31,
            kwota=Decimal("4200"),
        ),
    )
    with pytest.raises(Odmowa) as blad:
        _wyrownanie(k, umowa)
    assert blad.value.kod == "place.wyrownanie_nie_przysluguje"


# Przykład 34: osoba miała zasiłek za urlop rodzicielski u innego płatnika w pierwszym roku życia dziecka.
def test_przyklad_34_rodzicielski_poza_firma(k: Kontekst) -> None:
    umowa = dodaj_umowe(k, _praca(_osoba(k), date(2020, 1, 1))).umowa_id
    dodaj(k.conn, _wiersz311(umowa))
    with pytest.raises(Odmowa) as blad:
        _wyrownanie(k, umowa, poza_firma=True)
    assert blad.value.kod == "place.wyrownanie_nie_przysluguje"
