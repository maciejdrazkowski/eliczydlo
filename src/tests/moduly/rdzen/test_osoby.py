"""Osoby i numery: NIP i PESEL z wartościami policzonymi ręcznie, dane z PESEL i odmowy zapisu osoby."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from fractions import Fraction
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import (
    Adres,
    AdresZagraniczny,
    AdresZus,
    Rola,
    UdzialWspolnika,
    UstawWspolnikow,
    UzupelnijOsobe,
    ZapiszOsobe,
)
from eliczydlo.moduly.rdzen.numery import dane_z_pesel, sprawdz_nip, sprawdz_pesel
from eliczydlo.moduly.rdzen.usluga_osoby import (
    dane_zus_osoby,
    osoba,
    uzupelnij_osobe,
    ustaw_wspolnikow,
    wspolnicy,
    zapisz_osobe,
)
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "osoby.sqlite")
    yield polaczenie
    polaczenie.close()


def _nowa(
    *,
    osoba_id: int | None = None,
    pesel: str | None = None,
    data_urodzenia: date | None = date(1985, 3, 7),
    kobieta: bool | None = True,
    nip: str | None = None,
    rola: Rola = Rola.WSPOLNIK,
    imie: str = "Anna",
    kraj_zamieszkania: str | None = None,
    adres_zagraniczny: AdresZagraniczny | None = None,
    nr_zagraniczny: str | None = None,
    kraj_wydania_numeru: str | None = None,
) -> ZapiszOsobe:
    return ZapiszOsobe(
        id=osoba_id,
        imie=imie,
        nazwisko="Testowa",
        pesel=pesel,
        data_urodzenia=data_urodzenia,
        kobieta=kobieta,
        nip=nip,
        rola=rola,
        adres=BRAK_ADRESU,
        kod_urzedu_skarbowego=None,
        kraj_zamieszkania=kraj_zamieszkania,
        adres_zagraniczny=adres_zagraniczny,
        nr_zagraniczny=nr_zagraniczny,
        kraj_wydania_numeru=kraj_wydania_numeru,
    )


# Wagi NIP 6, 5, 7, 2, 3, 4, 5, 6, 7 dają dla 123456321 sumę 118, a 118 mod 11 = 8, więc cyfra kontrolna to 8.
@pytest.mark.parametrize(("nip", "oczekiwany"), [("1234563218", True), ("1234563219", False), ("123456321", False)])
def test_nip_suma_kontrolna_i_dlugosc(nip: str, oczekiwany: bool) -> None:
    assert sprawdz_nip(nip) is oczekiwany


@pytest.mark.parametrize("ostatnia", list("0123456789"))
def test_nip_z_reszta_10_nie_istnieje(ostatnia: str) -> None:
    # Suma dla 100000016 to 54 (54 mod 11 = 10), więc żadna cyfra kontrolna nie jest dobra.
    assert sprawdz_nip("100000016" + ostatnia) is False


# PESEL 44051401458: suma z wagami 102, cyfra kontrolna (10 - 2) mod 10 = 8, data 14.05.1944, dziesiąta cyfra 5 to mężczyzna.
def test_pesel_przyklad_z_data_i_plcia() -> None:
    dane = dane_z_pesel("44051401458")
    assert dane is not None
    assert sprawdz_pesel("44051401458") is True
    assert dane.data_urodzenia == date(1944, 5, 14)
    assert dane.kobieta is False


@pytest.mark.parametrize(
    ("pesel", "data_urodzenia"),
    [
        ("85030700009", date(1985, 3, 7)),
        ("00210100004", date(2000, 1, 1)),
        ("10850612302", date(1810, 5, 6)),
        ("00420345606", date(2100, 2, 3)),
    ],
)
def test_pesel_stulecie_z_miesiaca(pesel: str, data_urodzenia: date) -> None:
    dane = dane_z_pesel(pesel)
    assert dane is not None
    assert dane.data_urodzenia == data_urodzenia


def test_pesel_plec_z_dziesiatej_cyfry_parzystej() -> None:
    # Dziesiąta cyfra 0 jest parzysta, więc osoba jest kobietą.
    dane = dane_z_pesel("85030700009")
    assert dane is not None
    assert dane.kobieta is True


def test_pesel_zla_cyfra_kontrolna_dlugosc_i_dzien_spoza_kalendarza() -> None:
    assert sprawdz_pesel("44051401459") is False
    assert sprawdz_pesel("4405140145") is False
    # 30 lutego 1900 ma poprawną cyfrę kontrolną, ale nie jest dniem z kalendarza.
    assert sprawdz_pesel("00023000009") is False


def test_pracownik_bez_pesel_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        zapisz_osobe(k, _nowa(rola=Rola.PRACOWNIK))
    assert blad.value.kod == "rdzen.pesel_wymagany"


def test_pesel_z_innym_dniem_urodzenia_niezgodny(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        zapisz_osobe(k, _nowa(pesel="85030700009", data_urodzenia=date(1985, 3, 8)))
    assert blad.value.kod == "rdzen.pesel_niezgodny"
    assert blad.value.pole == "data_urodzenia"


def _spolka_cywilna(conn: sqlite3.Connection) -> Kontekst:
    cechy = Cechy(
        forma=Forma.SPOLKA_CYWILNA,
        ksiega=Ksiega.KPIR,
        opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
        vat=StatusVat.CZYNNY,
    )
    firma = Firma(
        id="spolka-testowa",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), firma=firma)


def _wspolnik(k: Kontekst, imie: str, nazwisko: str, osoba_id: int | None = None) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=osoba_id,
            imie=imie,
            nazwisko=nazwisko,
            pesel=None,
            data_urodzenia=date(1985, 3, 7),
            kobieta=True,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def test_zmiana_nazwiska_wspolnika_nie_podwaja_udzialu(conn: sqlite3.Connection) -> None:
    # Po zmianie nazwiska jedno okno tej samej osoby obowiązuje w każdym dniu, a udziały sumują się do 1.
    k = _spolka_cywilna(conn)
    anna = _wspolnik(k, "Anna", "Testowa")
    piotr = _wspolnik(k, "Piotr", "Próbny")
    sklad = (
        UdzialWspolnika(anna, 1, 2, Opodatkowanie.LINIOWY),
        UdzialWspolnika(piotr, 1, 2, Opodatkowanie.LINIOWY),
    )
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2026, 1, 1), wspolnicy=sklad))
    _wspolnik(k, "Anna", "Nowa", osoba_id=anna)
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2026, 6, 1), wspolnicy=sklad))

    assert [w.nazwa for w in wspolnicy(k, date(2026, 5, 31)) if w.osoba_id == anna] == ["Anna Testowa"]
    assert [w.nazwa for w in wspolnicy(k, date(2026, 7, 1)) if w.osoba_id == anna] == ["Anna Nowa"]
    assert sum(Fraction(w.licznik, w.mianownik) for w in wspolnicy(k, date(2026, 7, 1))) == 1


def test_pusta_wartosc_przy_zmianie_nie_kasuje_zapisanej(conn: sqlite3.Connection) -> None:
    # Ekran wraca z zapisanymi danymi, a zmiana jednego pola nie może skasować PESEL, urzędu ani adresu zagranicznego.
    # Wartości z przepisów: PESEL 85030700009 daje 7.03.1985 i kobietę, bo dziesiąta cyfra 0 jest parzysta.
    k = kontekst_testowy(conn)
    zagraniczny = AdresZagraniczny(miejscowosc="Berlin", kod="10115", ulica="Unter den Linden", numer="1")
    osoba_id = zapisz_osobe(
        k,
        replace(
            _nowa(pesel="85030700009", data_urodzenia=None, kobieta=None, rola=Rola.OSOBA_WSPOLPRACUJACA),
            kod_urzedu_skarbowego="1435",
            adres=Adres(None, None, None, None, "Długa", "5", None, "31-000"),
            adres_zagraniczny=zagraniczny,
        ),
    )
    zapisz_osobe(
        k,
        replace(
            _nowa(osoba_id=osoba_id, pesel=None, data_urodzenia=date(1985, 3, 7), kobieta=True, rola=Rola.OSOBA_WSPOLPRACUJACA),
            adres=Adres(None, None, None, None, "Nowa", "5", None, "31-000"),
        ),
    )

    zapisana = osoba(k, osoba_id)
    assert zapisana.pesel == "85030700009"
    assert zapisana.kod_urzedu_skarbowego == "1435"
    assert zapisana.adres_zagraniczny == zagraniczny
    assert zapisana.adres.ulica == "Nowa"


def test_usun_nieobowiazkowe_kasuje_puste_pola(conn: sqlite3.Connection) -> None:
    # Jawne usunięcie przez `usun_nieobowiazkowe` zeruje pola nieobowiązkowe, które są puste w formularzu
    k = kontekst_testowy(conn)
    osoba_id = zapisz_osobe(
        k,
        replace(
            _nowa(pesel="85030700009", data_urodzenia=None, kobieta=None, rola=Rola.OSOBA_WSPOLPRACUJACA),
            kod_urzedu_skarbowego="1435",
        ),
    )
    zapisz_osobe(
        k,
        replace(
            _nowa(osoba_id=osoba_id, pesel=None, data_urodzenia=date(1985, 3, 7), kobieta=True, rola=Rola.OSOBA_WSPOLPRACUJACA),
            kod_urzedu_skarbowego=None,
            usun_nieobowiazkowe=True,
        ),
    )

    zapisana = osoba(k, osoba_id)
    assert zapisana.pesel is None
    assert zapisana.kod_urzedu_skarbowego is None


def test_bez_pesel_wymagana_data_urodzenia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        zapisz_osobe(k, _nowa(data_urodzenia=None))
    assert blad.value.kod == "rdzen.osoba_bez_pesel"
    assert blad.value.pole == "data_urodzenia"


def test_wspolnik_z_zagranicy_bez_pesel_i_nip_sie_zapisuje(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    adres = AdresZagraniczny("Berlin", "10115", "Musterstraße", "1")
    osoba_id = zapisz_osobe(
        k,
        _nowa(kraj_zamieszkania="DE", adres_zagraniczny=adres, nr_zagraniczny="C01X00T47", kraj_wydania_numeru="DE"),
    )
    dane = osoba(k, osoba_id)
    assert dane.pesel is None
    assert dane.kraj_zamieszkania == "DE"
    assert dane.adres_zagraniczny == adres


def test_kraj_dwie_wielkie_litery_i_numer_zagraniczny_z_krajem(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as zly_kraj:
        zapisz_osobe(k, _nowa(kraj_zamieszkania="de"))
    assert zly_kraj.value.kod == "rdzen.zly_kraj"
    with pytest.raises(Odmowa) as osobno:
        zapisz_osobe(k, _nowa(nr_zagraniczny="C01X00T47"))
    assert osobno.value.kod == "rdzen.numer_zagraniczny_kraj"


def test_uzupelnij_zmienia_tylko_podane_kolumny(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    osoba_id = zapisz_osobe(k, _nowa(pesel="85030700009", data_urodzenia=None, kobieta=None))
    zameldowanie = AdresZus("0101", "Miasto", "Gmina", "Ulica", "7", None, None)
    with transakcja(conn):
        uzupelnij_osobe(
            k,
            UzupelnijOsobe(
                osoba_id=osoba_id,
                kod_zawodu="2511",
                kod_oddzialu_nfz=None,
                obywatelstwo=None,
                zameldowanie=zameldowanie,
                korespondencja=None,
            ),
        )
    dane_zus = dane_zus_osoby(k, osoba_id)
    assert dane_zus.kod_zawodu == "2511"
    assert dane_zus.kod_oddzialu_nfz is None
    assert dane_zus.zameldowanie == zameldowanie
    assert dane_zus.korespondencja is None
    # Zapis osoby nie rusza danych ZUS, bo te zmienia tylko `uzupelnij_osobe`.
    zapisz_osobe(k, _nowa(osoba_id=osoba_id, pesel="85030700009", data_urodzenia=None, kobieta=None, imie="Ewa"))
    assert dane_zus_osoby(k, osoba_id).kod_zawodu == "2511"
