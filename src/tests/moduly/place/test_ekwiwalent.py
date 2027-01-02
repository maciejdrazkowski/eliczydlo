"""Ekwiwalent za urlop: przykłady 1 do 25 z opisu N06-place-2-9.

Oczekiwane wartości są przepisane z przykładów w `N06-place-2z3.przyklady.md`, a nie liczone usługą. Zbiór przepisów
jest prawdziwy, bo wartości i terminy czytają się z `dane/place.toml`. Osoby i firmy są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place import baza_lista as baza
from eliczydlo.moduly.place.dane_ekwiwalent import (
    DaneEkwiwalentu,
    DaneTerminuEkwiwalentu,
    PoliczEkwiwalent,
    SkladnikiZmienne,
    UsunEkwiwalent,
    ZapiszEkwiwalent,
)
from eliczydlo.moduly.place.dane_lista import DodajListe, Skladnik
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.reguly_ekwiwalent import WYBOR_EKWIWALENTU, WYBOR_TERMIN_EKWIWALENTU
from eliczydlo.moduly.place.usluga_ekwiwalent import (
    podglad_zapisz_ekwiwalent,
    policz_ekwiwalent,
    usun_ekwiwalent,
    zapisz_ekwiwalent,
)
from eliczydlo.moduly.place.usluga_lista_robocza import lista_dla_zapisu, termin_wyplaty_dzien
from eliczydlo.moduly.place.usluga_lista_wejscia import dodaj_liste
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import OkresCech
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)
BEZ_SKLADNIKOW = SkladnikiZmienne(Decimal(0), 0, 0)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "ekwiwalent.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=wczytaj())
    polaczenie.close()


def _odmowa(kod: str, wywolanie: Callable[[], object]) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    assert blad.value.kod == kod
    return blad.value


def _dane(
    *,
    stale: str = "6000",
    zmienne: SkladnikiZmienne = BEZ_SKLADNIKOW,
    dluzsze: SkladnikiZmienne = BEZ_SKLADNIKOW,
    dni_roku: int = 365,
    niedziele: int = 52,
    swieta: int = 10,
    dni_wolne: int = 52,
    norma: str = "8",
    godziny: str = "64",
) -> DaneEkwiwalentu:
    """Dane rachunku z przykładów: pełny etat, gdy nie podano inaczej. Święta i niedziele jak w przykładzie 1."""
    return DaneEkwiwalentu(
        stale=Decimal(stale),
        zmienne=zmienne,
        dluzsze=dluzsze,
        dni_roku=dni_roku,
        niedziele=niedziele,
        swieta=swieta,
        dni_wolne_z_rozkladu=dni_wolne,
        etat_licznik=1,
        etat_mianownik=1,
        norma_dobowa=Decimal(norma),
        godziny=Decimal(godziny),
    )


def _kwota(k: Kontekst, dane: DaneEkwiwalentu, ustanie: date) -> Decimal:
    o = policz(WYBOR_EKWIWALENTU, dane, cechy=k.firma.na_dzien(ustanie), na_dzien=ustanie, przepisy=k.przepisy)
    return o.kwota("ekwiwalent").wartosc


def _termin(k: Kontekst, ustanie: date, firma: date | None) -> date:
    o = policz(
        WYBOR_TERMIN_EKWIWALENTU,
        DaneTerminuEkwiwalentu(ustanie=ustanie, dzien_wyplaty_firmy=firma),
        cechy=k.firma.na_dzien(ustanie),
        na_dzien=ustanie,
        przepisy=k.przepisy,
    )
    wartosc = o.ustalenie("termin").wartosc
    assert isinstance(wartosc, date)
    return wartosc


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


def _umowa(osoba_id: int, rodzaj: RodzajUmowy, norma: Decimal | None) -> DodajUmowe:
    return DodajUmowe(
        osoba_id=osoba_id,
        rodzaj=rodzaj,
        kontrakt_menedzerski=False,
        od=date(2026, 1, 1),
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
        norma_dobowa=norma,
        dzielo_na_rzecz_pracodawcy=None,
        zwolnienie_fp=None,
        zwolnienie_fp_data=None,
        naleznosc_umowy=None,
        naleznosc_nieokreslona=False,
        dzialalnosc_oswiadczenie_data=None,
        skladki=WSZYSTKIE_SKLADKI,
    )


def _zatwierdzona_lista(k: Kontekst, osoba_id: int, umowa_id: int, miesiac: str, wyplata: str) -> int:
    """Lista wstawiona wprost, z jedną pozycją, i zatwierdzona. Usługa zatwierdzania jest w innym kroku."""
    lista_id = baza.wstaw(
        k.conn,
        baza.LISTA,
        {
            "miesiac_naleznosci": miesiac,
            "data_wyplaty": wyplata,
            "numer": None,
            "nieobecnosci": "brak",
            "dodatkowa": 0,
            "koryguje_id": None,
            "powod_korekty": None,
        },
        k.zegar.teraz(),
    )
    pozycja_id = baza.wstaw(
        k.conn,
        baza.POZYCJA,
        {
            "lista_plac_id": lista_id,
            "umowa_placowa_id": umowa_id,
            "osoba_id": osoba_id,
            "tytul_obcy": "brak",
            "dzialalnosc_ulgowa": 0,
            "stawka_miesieczna": 0,
            "dobrowolne_er": 0,
            "wylaczenie_stawki": 0,
        },
        k.zegar.teraz(),
    )
    wartosci: dict[str, SqlWartosc] = {
        "lista_plac_id": lista_id,
        "pozycja_id": pozycja_id,
        "skladnik": Skladnik.BRUTTO.name.lower(),
        "kwota_gr": 600000,
    }
    baza.wstaw(k.conn, baza.SKLADNIK, wartosci, k.zegar.teraz())
    baza.zmien(k.conn, baza.LISTA, lista_id, {"zatwierdzono": "2026-12-31T12:00:00.000Z"})
    return lista_id


def _liczba(polaczenie: sqlite3.Connection, zapytanie: str) -> int:
    wynik = polaczenie.execute(zapytanie).fetchone()
    assert wynik is not None
    wartosc = wynik[0]
    assert isinstance(wartosc, int)
    return wartosc


# Przykład 1: pełny etat, 31.05.2027, 64 godziny, norma 8.
def test_przyklad_1_stale_2027(k: Kontekst) -> None:
    assert _kwota(k, _dane(), date(2027, 5, 31)) == Decimal("2294.82")


# Przykład 2: to samo na 31.12.2026, bo w 2026 r. też wychodzi 251 dni.
def test_przyklad_2_koniec_2026(k: Kontekst) -> None:
    dane = _dane(dni_roku=365, niedziele=52, swieta=10, dni_wolne=52)
    assert _kwota(k, dane, date(2026, 12, 31)) == Decimal("2294.82")


# Przykład 3: pół etatu, 44 godziny, norma 8.
def test_przyklad_3_pol_etatu(k: Kontekst) -> None:
    dane = replace(_dane(stale="3000", godziny="44"), etat_licznik=1, etat_mianownik=2)
    assert _kwota(k, dane, date(2027, 5, 31)) == Decimal("1577.69")


# Przykład 4: jeden dzień przy normie 7 i 7 godzinach.
def test_przyklad_4_jeden_dzien_przy_normie_7(k: Kontekst) -> None:
    assert _kwota(k, _dane(stale="6000", norma="7", godziny="7"), date(2027, 5, 31)) == Decimal("286.85")


# Przykład 5: zmienne 900 za cały okres, dłuższe 1200 za cały okres, 8 godzin.
def test_przyklad_5_zmienne_i_dluzsze_w_calosci(k: Kontekst) -> None:
    dane = _dane(
        zmienne=SkladnikiZmienne(Decimal("900"), 60, 60),
        dluzsze=SkladnikiZmienne(Decimal("1200"), 365, 365),
        norma="8",
        godziny="8",
    )
    assert _kwota(k, dane, date(2027, 5, 31)) == Decimal("305.98")


# Przykład 6: zmienne 900 z 45 dni z 60, przeliczone na 60 dni i podzielone przez 3.
def test_przyklad_6_zmienne_z_45_dni_z_60(k: Kontekst) -> None:
    dane = _dane(zmienne=SkladnikiZmienne(Decimal("900"), 45, 60), norma="8", godziny="8")
    assert _kwota(k, dane, date(2027, 5, 31)) == Decimal("305.98")


# Przykład 7: zero godzin to odmowa.
def test_przyklad_7_zero_godzin_odmawia(k: Kontekst) -> None:
    blad = _odmowa("place.ekwiwalent_godziny", lambda: _kwota(k, _dane(godziny="0"), date(2027, 5, 31)))
    assert blad.pole == "godziny"


# Przykład 8: norma 0 i norma 25 to odmowa normy. Umowę bez normy sprawdza test usługi.
def test_przyklad_8_norma_poza_zakresem(k: Kontekst) -> None:
    for norma in ("0", "25"):
        blad = _odmowa("place.norma_dobowa_bledna", lambda norma=norma: _kwota(k, _dane(norma=norma), date(2027, 5, 31)))
        assert blad.pole == "norma_dobowa"


# Przykład 8, umowa bez normy: zlecenie nie ma normy dobowej, więc usługa odmawia przed liczeniem.
def test_przyklad_8_umowa_bez_normy(k: Kontekst) -> None:
    osoba = _osoba(k, "Bez")
    umowa = dodaj_umowe(k, _umowa(osoba, RodzajUmowy.UMOWA_ZLECENIA, None)).umowa_id
    polecenie = PoliczEkwiwalent(
        umowa_id=umowa,
        ustanie=date(2027, 5, 31),
        godziny=Decimal("64"),
        stale=Decimal("6000"),
        zmienne=BEZ_SKLADNIKOW,
        dluzsze=BEZ_SKLADNIKOW,
        dni_wolne_z_rozkladu=None,
    )
    blad = _odmowa("place.brak_normy_dobowej", lambda: policz_ekwiwalent(k, polecenie))
    assert blad.pole == "umowa_id"


# Przykład 9: przy wypłaconych składnikach dni pracy muszą być od 1 do dni obowiązujących.
def test_przyklad_9_dni_pracy_poza_zakresem(k: Kontekst) -> None:
    zero = SkladnikiZmienne(Decimal("900"), 0, 60)
    za_duzo = SkladnikiZmienne(Decimal("900"), 61, 60)
    for zmienne in (zero, za_duzo):
        blad = _odmowa(
            "place.dni_pracy_bledne",
            lambda zmienne=zmienne: _kwota(k, _dane(zmienne=zmienne), date(2027, 5, 31)),
        )
        assert blad.pole == "zmienne.dni_pracy"


# Przykład 10: dzień wypłaty firmy po ustaniu daje termin z dnia wypłaty.
def test_przyklad_10_termin_dzien_wyplaty_po_ustaniu(k: Kontekst) -> None:
    assert _termin(k, date(2027, 5, 31), date(2027, 6, 10)) == date(2027, 6, 10)


# Przykład 11: wypłata firmy przed ustaniem daje dziesięć dni od ustania.
def test_przyklad_11_wyplata_przed_ustaniem_daje_dziesiec_dni(k: Kontekst) -> None:
    assert _termin(k, date(2027, 5, 31), date(2027, 5, 28)) == date(2027, 6, 10)


# Przykład 12: wypłata w dniu ustania nie jest przed ustaniem, więc termin to ten dzień.
def test_przyklad_12_wyplata_w_dniu_ustania(k: Kontekst) -> None:
    assert _termin(k, date(2027, 5, 28), date(2027, 5, 28)) == date(2027, 5, 28)


# Przykład 13: dziesiąty dzień to niedziela, więc termin przechodzi na wcześniejszy dzień roboczy.
def test_przyklad_13_dziesiacty_dzien_niedziela(k: Kontekst) -> None:
    assert _termin(k, date(2027, 9, 30), date(2027, 9, 28)) == date(2027, 10, 8)


# Przykład 14: termin wypłaty wynagrodzenia, art. 85 KP, z przesunięciem na dzień roboczy.
def test_przyklad_14_termin_wyplaty_wynagrodzenia(k: Kontekst) -> None:
    assert termin_wyplaty_dzien(k, Okres.miesiac(2027, 9)) == date(2027, 10, 8)
    assert termin_wyplaty_dzien(k, Okres.miesiac(2027, 5)) == date(2027, 6, 10)


# Przykład 14a: grudzień 2025, 10.01.2026 to sobota, więc wypłata do 9.01.2026.
def test_przyklad_14a_termin_wyplaty_grudzien_2025(k: Kontekst) -> None:
    # Firma testowa zaczyna się 2026 r., a przykład dotyczy grudnia 2025, więc dajemy jej cechy od 2025 r.
    cechy = k.firma.na_dzien(date(2026, 1, 1))
    firma = replace(k.firma, okresy=(OkresCech(okno=Okno(date(2025, 1, 1), None), cechy=cechy),))
    assert termin_wyplaty_dzien(replace(k, firma=firma), Okres.miesiac(2025, 12)) == date(2026, 1, 9)


# Przykład 15: najstarszy okres, ustanie 27.08.2026, wartość od pierwszego dnia obowiązywania reguły.
def test_przyklad_15_pierwszy_dzien_obowiazywania(k: Kontekst) -> None:
    assert _kwota(k, _dane(), date(2026, 8, 27)) == Decimal("2294.82")


# Przykład 16: ustanie przed 27.08.2026 to brak reguły, nie zero.
def test_przyklad_16_przed_obowiazywaniem_brak_reguly(k: Kontekst) -> None:
    blad = _odmowa("przepisy.brak_reguly", lambda: _kwota(k, _dane(), date(2026, 8, 26)))
    assert blad.kod == "przepisy.brak_reguly"


# Przykład 17: lista_id puste, jedna robocza lista maja 2027, wybiera się ta lista.
def test_przyklad_17_jedna_robocza_lista(k: Kontekst) -> None:
    osoba = _osoba(k, "Jedna")
    lista_id = dodaj_liste(k, DodajListe(Okres.miesiac(2027, 5), date(2027, 6, 10), None, nieobecnosci=False)).id
    wybor = lista_dla_zapisu(k, osoba, Okres.miesiac(2027, 5), None, None)
    assert (wybor.lista_id, wybor.data_wyplaty, wybor.nowa) == (lista_id, date(2027, 6, 10), False)


# Przykład 18: dwie robocze listy maja 2027 to odmowa z pytaniem.
def test_przyklad_18_dwie_robocze_listy(k: Kontekst) -> None:
    osoba = _osoba(k, "Dwie")
    dodaj_liste(k, DodajListe(Okres.miesiac(2027, 5), date(2027, 6, 10), None, nieobecnosci=False))
    dodaj_liste(k, DodajListe(Okres.miesiac(2027, 5), date(2027, 6, 10), None, nieobecnosci=False))
    blad = _odmowa(
        "place.kilka_list_roboczych",
        lambda: lista_dla_zapisu(k, osoba, Okres.miesiac(2027, 5), None, None),
    )
    assert blad.pole == "lista_id"


# Przykład 19: brak listy, ostatnia lista za kwiecień z wypłatą 10.05.2027, nowa za maj wypłacona 10.06.2027.
def test_przyklad_19_wzor_z_ostatniej_listy(k: Kontekst) -> None:
    osoba = _osoba(k, "Wzor")
    umowa = dodaj_umowe(k, _umowa(osoba, RodzajUmowy.UMOWA_O_PRACE, Decimal("8"))).umowa_id
    _zatwierdzona_lista(k, osoba, umowa, "2027-04", "2027-05-10")
    wybor = lista_dla_zapisu(k, osoba, Okres.miesiac(2027, 5), None, None)
    assert (wybor.lista_id, wybor.data_wyplaty, wybor.nowa) == (None, date(2027, 6, 10), True)


# Przykład 20: wzór z sierpnia z wypłatą 10.09.2027, nowa lista za wrzesień, wypłata 8.10.2027.
def test_przyklad_20_dzien_wolny_przesuwa_sie_wczesniej(k: Kontekst) -> None:
    osoba = _osoba(k, "Niedziela")
    umowa = dodaj_umowe(k, _umowa(osoba, RodzajUmowy.UMOWA_O_PRACE, Decimal("8"))).umowa_id
    _zatwierdzona_lista(k, osoba, umowa, "2027-08", "2027-09-10")
    wybor = lista_dla_zapisu(k, osoba, Okres.miesiac(2027, 9), None, None)
    assert wybor.data_wyplaty == date(2027, 10, 8)


# Przykład 21: wzór z kwietnia z wypłatą 15.05.2027, nowa za maj, wypłata 10.06.2027, bo 15.06 jest po terminie.
def test_przyklad_21_wzor_po_terminie_art_85(k: Kontekst) -> None:
    osoba = _osoba(k, "Termin")
    umowa = dodaj_umowe(k, _umowa(osoba, RodzajUmowy.UMOWA_O_PRACE, Decimal("8"))).umowa_id
    _zatwierdzona_lista(k, osoba, umowa, "2027-04", "2027-05-15")
    wybor = lista_dla_zapisu(k, osoba, Okres.miesiac(2027, 5), None, None)
    assert wybor.data_wyplaty == date(2027, 6, 10)


# Przykład 22: brak listy i wzoru to odmowa, a podany dzień tworzy nową listę.
def test_przyklad_22_brak_wzoru_i_podany_dzien(k: Kontekst) -> None:
    osoba = _osoba(k, "Nowa")
    blad = _odmowa(
        "place.brak_dnia_wyplaty",
        lambda: lista_dla_zapisu(k, osoba, Okres.miesiac(2027, 6), None, None),
    )
    assert blad.pole == "data_wyplaty"
    wybor = lista_dla_zapisu(k, osoba, Okres.miesiac(2027, 6), None, date(2027, 6, 9))
    assert (wybor.lista_id, wybor.data_wyplaty, wybor.nowa) == (None, date(2027, 6, 9), True)


# Przykład 23: lista za inny miesiąc i lista zatwierdzona to dwie różne odmowy.
def test_przyklad_23_lista_innego_miesiaca_i_zatwierdzona(k: Kontekst) -> None:
    osoba = _osoba(k, "Kwiecien")
    kwiecien = dodaj_liste(k, DodajListe(Okres.miesiac(2027, 4), date(2027, 5, 10), None, nieobecnosci=False)).id
    _odmowa(
        "place.lista_innego_miesiaca",
        lambda: lista_dla_zapisu(k, osoba, Okres.miesiac(2027, 5), kwiecien, None),
    )
    umowa = dodaj_umowe(k, _umowa(osoba, RodzajUmowy.UMOWA_O_PRACE, Decimal("8"))).umowa_id
    zatwierdzona = _zatwierdzona_lista(k, osoba, umowa, "2027-05", "2027-06-10")
    _odmowa("place.lista_nie_robocza", lambda: lista_dla_zapisu(k, osoba, Okres.miesiac(2027, 5), zatwierdzona, None))


# Przykład 24: brak listy i zero godzin: odmowa przed założeniem listy, nic nie powstaje.
def test_przyklad_24_zero_godzin_nie_zaklada_listy(k: Kontekst) -> None:
    osoba = _osoba(k, "Zero")
    umowa = dodaj_umowe(k, _umowa(osoba, RodzajUmowy.UMOWA_O_PRACE, Decimal("8"))).umowa_id
    przed = _liczba(k.conn, "SELECT COUNT(*) FROM lista_plac")
    polecenie = PoliczEkwiwalent(
        umowa_id=umowa,
        ustanie=date(2027, 5, 31),
        godziny=Decimal("0"),
        stale=Decimal("6000"),
        zmienne=BEZ_SKLADNIKOW,
        dluzsze=BEZ_SKLADNIKOW,
        dni_wolne_z_rozkladu=None,
    )
    _odmowa(
        "place.ekwiwalent_godziny",
        lambda: zapisz_ekwiwalent(k, ZapiszEkwiwalent(polecenie, None, date(2027, 6, 10))),
    )
    assert _liczba(k.conn, "SELECT COUNT(*) FROM lista_plac") == przed


# Usunięcie ekwiwalentu, którego na liście nie ma, to odmowa, a nie cicha zgoda.
def test_usuniecie_bez_ekwiwalentu_odmawia(k: Kontekst) -> None:
    osoba = _osoba(k, "Usun")
    umowa = dodaj_umowe(k, _umowa(osoba, RodzajUmowy.UMOWA_O_PRACE, Decimal("8"))).umowa_id
    lista_id = dodaj_liste(k, DodajListe(Okres.miesiac(2027, 5), date(2027, 6, 10), None, nieobecnosci=False)).id
    blad = _odmowa("place.ekwiwalent_brak", lambda: usun_ekwiwalent(k, UsunEkwiwalent(lista_id, umowa)))
    assert blad.pole == "umowa_id"


# Przykład 25: wypłata firmy 28.05.2027, lista ekwiwalentu z wypłatą 11.06.2027, podgląd z uwagą o terminie.
def test_przyklad_25_podglad_z_uwaga_o_terminie(k: Kontekst) -> None:
    osoba = _osoba(k, "Podglad")
    umowa = dodaj_umowe(k, _umowa(osoba, RodzajUmowy.UMOWA_O_PRACE, Decimal("8"))).umowa_id
    _zatwierdzona_lista(k, osoba, umowa, "2027-05", "2027-05-28")
    lista_id = dodaj_liste(k, DodajListe(Okres.miesiac(2027, 5), date(2027, 6, 11), None, nieobecnosci=False)).id
    polecenie = PoliczEkwiwalent(
        umowa_id=umowa,
        ustanie=date(2027, 5, 31),
        godziny=Decimal("64"),
        stale=Decimal("6000"),
        zmienne=BEZ_SKLADNIKOW,
        dluzsze=BEZ_SKLADNIKOW,
        dni_wolne_z_rozkladu=None,
    )
    podglad = podglad_zapisz_ekwiwalent(k, ZapiszEkwiwalent(polecenie, lista_id, None))
    assert podglad.termin == date(2027, 6, 10)
    assert podglad.data_wyplaty == date(2027, 6, 11)
    assert podglad.uwagi == ("Dzień wypłaty jest po terminie ekwiwalentu.",)
    assert podglad.kwota == Decimal("2294.82")
