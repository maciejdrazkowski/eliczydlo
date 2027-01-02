"""Odczyty z list płac: przykłady B-01 do B-09 z opisu kroku N06-place-1-13.

Oczekiwane wartości są przepisane z przykładów, a nie liczone usługą. Osoby i firmy są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place import baza_lista as baza
from eliczydlo.moduly.place.dane_lista import Skladnik
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.usluga_odczyty import (
    lata_z_wyplatami,
    miesiace_bez_listy,
    nieobecnosci_331,
    srednie_wynagrodzenie,
    wynagrodzenia_do_podstawy,
    zatrudnienie_bez_wspolnikow,
)
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.baza import wstaw_podmiot
from eliczydlo.moduly.rdzen.dane_ksiega_udzialow import DodajUdzialowca, ObejmijUdzialy, ObjecieUdzialow
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, NoweZdarzenie, RodzajZdarzenia
from eliczydlo.moduly.rdzen.usluga_ksiega_udzialow import dodaj_udzialowca, obejmij_udzialy
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP = "1234567890"
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)
_CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "odczyty.sqlite")
    kontekst = kontekst_testowy(polaczenie)
    with transakcja(polaczenie):
        wstaw_podmiot(polaczenie, NIP, date(2025, 1, 1), kontekst.zegar.teraz())
    yield kontekst
    polaczenie.close()


def _osoba(k: Kontekst, imie: str) -> int:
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
            rola=Rola.PRACOWNIK,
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
        skladki=(),
    )


def _praca(osoba_id: int, od: date) -> DodajUmowe:
    return replace(
        _zlecenie(osoba_id, od),
        rodzaj=RodzajUmowy.UMOWA_O_PRACE,
        kup=Kup.PODSTAWOWE,
        wymiar_licznik=1,
        wymiar_mianownik=1,
        skladki=WSZYSTKIE_SKLADKI,
    )


def _pozycja(k: Kontekst, lista_id: int, umowa_id: int, osoba_id: int) -> int:
    wartosci: dict[str, SqlWartosc] = {
        "lista_plac_id": lista_id,
        "umowa_placowa_id": umowa_id,
        "osoba_id": osoba_id,
        "tytul_obcy": "brak",
        "dzialalnosc_ulgowa": 0,
        "stawka_miesieczna": 0,
        "dobrowolne_er": 0,
        "wylaczenie_stawki": 0,
    }
    return baza.wstaw(k.conn, baza.POZYCJA, wartosci, k.zegar.teraz())


def _skladnik(k: Kontekst, lista_id: int, pozycja_id: int, skladnik: Skladnik, grosze: int) -> None:
    wartosci: dict[str, SqlWartosc] = {
        "lista_plac_id": lista_id,
        "pozycja_id": pozycja_id,
        "skladnik": skladnik.name.lower(),
        "kwota_gr": grosze,
    }
    baza.wstaw(k.conn, baza.SKLADNIK, wartosci, k.zegar.teraz())


def _zatwierdz(k: Kontekst, lista_id: int) -> None:
    baza.zmien(k.conn, baza.LISTA, lista_id, {"zatwierdzono": "2026-12-31T12:00:00.000Z"})


def _lista(
    k: Kontekst,
    umowa_id: int,
    osoba_id: int,
    miesiac: str,
    wyplata: date,
    skladniki: dict[Skladnik, int],
    *,
    koryguje_id: int | None = None,
    zatwierdz: bool = True,
) -> int:
    """Lista z jedną pozycją i podanymi składnikami w groszach. Zatwierdzenie dopiero po wpisach."""
    wartosci: dict[str, SqlWartosc] = {
        "miesiac_naleznosci": miesiac,
        "data_wyplaty": wyplata.isoformat(),
        "numer": None,
        "nieobecnosci": "brak",
        "dodatkowa": 0,
        "koryguje_id": koryguje_id,
        "powod_korekty": None if koryguje_id is None else "Błąd w kwocie.",
    }
    lista = baza.wstaw(k.conn, baza.LISTA, wartosci, k.zegar.teraz())
    pozycja = _pozycja(k, lista, umowa_id, osoba_id)
    for skladnik, grosze in skladniki.items():
        _skladnik(k, lista, pozycja, skladnik, grosze)
    if zatwierdz:
        _zatwierdz(k, lista)
    return lista


def _wynagrodzenie(zmienne: int | None) -> dict[Skladnik, int]:
    """Pensja 5000 zł z trzema składkami ubezpieczonego. Zmienne podane w groszach albo bez nich."""
    skladniki = {
        Skladnik.BRUTTO: 500000,
        Skladnik.EMERYTALNA_UBEZPIECZONY: 25000,
        Skladnik.RENTOWA_UBEZPIECZONY: 7500,
        Skladnik.CHOROBOWA: 1250,
    }
    if zmienne is not None:
        skladniki[Skladnik.ZMIENNE] = zmienne
    return skladniki


# B-01: listy z wypłatą 2025-12-31 i 2026-01-10 dają lata (2025, 2026).
def test_przyklad_b01_lata_z_wyplatami_rosnaco(k: Kontekst) -> None:
    osoba = _osoba(k, "Lata")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2025, 1, 1))).umowa_id
    _lista(k, umowa, osoba, "2025-12", date(2025, 12, 31), {Skladnik.BRUTTO: 100000})
    _lista(k, umowa, osoba, "2026-01", date(2026, 1, 10), {Skladnik.BRUTTO: 100000})
    assert lata_z_wyplatami(k) == (2025, 2026)


# B-02: 331 w czerwcu, lista wypłacona 10 lipca: wiersz w lipcu, brak w czerwcu.
def test_przyklad_b02_331_liczy_sie_w_miesiacu_wyplaty(k: Kontekst) -> None:
    osoba = _osoba(k, "Chorobowe")
    umowa = dodaj_umowe(k, _praca(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista(k, umowa, osoba, "2026-06", date(2026, 7, 10), {Skladnik.BRUTTO: 500000}, zatwierdz=False)
    k.conn.execute(
        'INSERT INTO lista_plac_nieobecnosc (lista_plac_id, umowa_placowa_id, kod_swiadczenia, od, "do", '
        "liczba_dni, w_tym_kwota_gr, utworzono) "
        "VALUES (?, ?, '331', '2026-06-02', '2026-06-04', 3, 15000, '2026-07-10T12:00:00.000Z')",
        (lista, umowa),
    )
    _zatwierdz(k, lista)
    assert nieobecnosci_331(k, Okres.miesiac(2026, 6)) == ()
    wiersze = nieobecnosci_331(k, Okres.miesiac(2026, 7))
    assert len(wiersze) == 1
    assert wiersze[0].dni == 3
    assert wiersze[0].kwota == Decimal("150.00")


# B-03: ze zmiennymi stałe 4200 i zmienne 800.
def test_przyklad_b03_ze_zmiennymi_stale_i_zmienne(k: Kontekst) -> None:
    osoba = _osoba(k, "Zmienne")
    umowa = dodaj_umowe(k, _praca(osoba, date(2026, 1, 1))).umowa_id
    _lista(k, umowa, osoba, "2026-03", date(2026, 3, 10), _wynagrodzenie(80000))
    wynik = wynagrodzenia_do_podstawy(k, umowa, Okres(date(2026, 3, 1), date(2026, 3, 31)))
    assert len(wynik) == 1
    assert wynik[0].stale == Decimal("4200")
    assert wynik[0].zmienne == Decimal("800")


# B-03: bez ZMIENNE stałe 5000 i zmienne None.
def test_przyklad_b03_bez_zmiennych_stale_pelne_zmienne_none(k: Kontekst) -> None:
    osoba = _osoba(k, "Stale")
    umowa = dodaj_umowe(k, _praca(osoba, date(2026, 1, 1))).umowa_id
    _lista(k, umowa, osoba, "2026-04", date(2026, 4, 10), _wynagrodzenie(None))
    wynik = wynagrodzenia_do_podstawy(k, umowa, Okres(date(2026, 4, 1), date(2026, 4, 30)))
    assert len(wynik) == 1
    assert wynik[0].stale == Decimal("5000")
    assert wynik[0].zmienne is None


# B-04: etat przez cały rok, brak list za marzec i kwiecień, w kwietniu robocza lista: marzec i kwiecień.
def test_przyklad_b04_miesiace_bez_listy_przy_pelnym_etacie(k: Kontekst) -> None:
    osoba = _osoba(k, "Etat")
    umowa = dodaj_umowe(k, _praca(osoba, date(2026, 1, 1))).umowa_id
    for miesiac in (1, 2, 5, 6, 7, 8, 9, 10, 11, 12):
        _lista(k, umowa, osoba, f"2026-{miesiac:02d}", date(2026, miesiac, 10), {Skladnik.BRUTTO: 100000})
    _lista(k, umowa, osoba, "2026-04", date(2026, 4, 10), {Skladnik.BRUTTO: 100000}, zatwierdz=False)
    assert miesiace_bez_listy(k, Okres.rok(2026)) == (Okres.miesiac(2026, 3), Okres.miesiac(2026, 4))


# B-05: samo zlecenie, bez list: pusty wynik.
def test_przyklad_b05_samo_zlecenie_bez_list_daje_pusto(k: Kontekst) -> None:
    osoba = _osoba(k, "Zlecenie")
    dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1)))
    assert miesiace_bez_listy(k, Okres.rok(2026)) == ()


# B-05: to samo zlecenie z roboczą listą: wynikiem jest ten miesiąc.
def test_przyklad_b05_zlecenie_z_robocza_lista_daje_ten_miesiac(k: Kontekst) -> None:
    osoba = _osoba(k, "ZlecenieRobocza")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    _lista(k, umowa, osoba, "2026-06", date(2026, 6, 30), {Skladnik.BRUTTO: 100000}, zatwierdz=False)
    assert miesiace_bez_listy(k, Okres.rok(2026)) == (Okres.miesiac(2026, 6),)


# B-06: marzec zatwierdzony, potem zatwierdzona korekta: marca nie ma w wyniku.
def test_przyklad_b06_korekta_zastepuje_oryginal_i_zamyka_miesiac(k: Kontekst) -> None:
    osoba = _osoba(k, "Korekta")
    umowa = dodaj_umowe(k, _praca(osoba, date(2026, 1, 1))).umowa_id
    marzec = _lista(k, umowa, osoba, "2026-03", date(2026, 3, 10), {Skladnik.BRUTTO: 500000})
    _lista(k, umowa, osoba, "2026-03", date(2026, 3, 10), {Skladnik.BRUTTO: 520000}, koryguje_id=marzec)
    assert miesiace_bez_listy(k, Okres.rok(2026)) == tuple(Okres.miesiac(2026, m) for m in range(1, 13) if m != 3)


# B-07: zaprzestanie 2026-05-15, etat do tego dnia, pytanie o cały rok: po maju nic.
def test_przyklad_b07_po_zaprzestaniu_nie_ma_miesiecy(k: Kontekst) -> None:
    osoba = _osoba(k, "Zaprzestanie")
    dodaj_umowe(k, replace(_praca(osoba, date(2026, 1, 1)), do=date(2026, 5, 15)))
    k.conn.execute("UPDATE podmiot SET data_zakonczenia = ? WHERE id = 1", ("2026-05-15",))
    assert miesiace_bez_listy(k, Okres.rok(2026)) == tuple(Okres.miesiac(2026, m) for m in range(1, 6))


# B-08: dwa pełne etaty i etat wspólnika: wspólnik pominięty, etaty_na_koniec 2.
def test_przyklad_b08_wspolnik_z_udzialem_pomijany_w_etatach(k: Kontekst) -> None:
    firma = Firma(
        id="firma-place-zoo",
        nazwa="Przykładowa spółka",
        okresy=(OkresCech(okno=Okno(od=date(2025, 1, 1), do=None), cechy=_CECHY_ZOO),),
    )
    spolka = replace(k, firma=firma)
    wspolnik = _osoba(spolka, "Wspolnik")
    dodaj_umowe(spolka, _praca(wspolnik, date(2026, 1, 1)))
    for imie in ("Pierwszy", "Drugi"):
        dodaj_umowe(spolka, _praca(_osoba(spolka, imie), date(2026, 1, 1)))
    udzialowiec = dodaj_udzialowca(
        spolka,
        DodajUdzialowca(nazwa="Wspolnik Testowy", osoba_fizyczna=True, osoba_id=wspolnik, adres="ul. Testowa 1"),
    )
    usluga_zlozenia.zapisz_zdarzenie(
        spolka,
        NoweZdarzenie(
            RodzajZdarzenia.UMOWA_SPOLKI,
            data=date(2026, 1, 10),
            forma=FormaUmowy.NOTARIALNA,
            kapital=Decimal("5000"),
            udzial=Decimal("50"),
        ),
    )
    obejmij_udzialy(
        spolka,
        ObejmijUdzialy(
            date(2026, 1, 10),
            False,
            (
                ObjecieUdzialow(
                    udzialowiec_id=udzialowiec,
                    liczba=100,
                    wartosc_nominalna=Decimal("50"),
                    cena_objecia=Decimal("50"),
                    glosow_na_udzial=1,
                    mnoznik_dywidendy=Decimal("1"),
                    uprzywilejowanie_likwidacja=False,
                ),
            ),
        ),
    )
    assert zatrudnienie_bez_wspolnikow(spolka, Okres.rok(2026)).etaty_na_koniec == Decimal("2")


# B-09: wypłaty 5000 i 1000 dwóch osób dają 3000,00.
def test_przyklad_b09_srednia_z_dwoch_osob(k: Kontekst) -> None:
    pierwsza = _osoba(k, "Srednia1")
    druga = _osoba(k, "Srednia2")
    umowa_pierwsza = dodaj_umowe(k, _zlecenie(pierwsza, date(2026, 1, 1))).umowa_id
    umowa_druga = dodaj_umowe(k, _zlecenie(druga, date(2026, 1, 1))).umowa_id
    platnik = {Skladnik.EMERYTALNA_PLATNIK: 10000}
    _lista(k, umowa_pierwsza, pierwsza, "2026-05", date(2026, 5, 10), {Skladnik.BRUTTO: 500000} | platnik)
    _lista(k, umowa_druga, druga, "2026-05", date(2026, 5, 10), {Skladnik.BRUTTO: 100000} | platnik)
    assert srednie_wynagrodzenie(k, Okres.miesiac(2026, 5)) == Decimal("3000.00")


# B-09: miesiąc bez wypłat daje 0.
def test_przyklad_b09_miesiac_bez_wyplat_daje_zero(k: Kontekst) -> None:
    assert srednie_wynagrodzenie(k, Okres.miesiac(2026, 6)) == Decimal(0)
