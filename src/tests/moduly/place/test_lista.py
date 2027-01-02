"""Lista płac: przykłady L-01 do L-13 z opisu kroku N06-place-1-7 oraz odczyt pozycji zatwierdzonych.

Oczekiwane wartości są przepisane z opisu, a nie liczone usługą. Przykład L-12 wymaga zasiłku, którego tabeli
jeszcze nie ma, więc test usunięcia z zasiłkiem nie jest tu napisany. Osoby i firmy są fikcyjne.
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
from eliczydlo.moduly.place.dane_lista import DodajListe, Skladnik, ZapiszEwidencje
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.usluga_lista import pozycje_zatwierdzone
from eliczydlo.moduly.place.usluga_lista_wejscia import (
    dodaj_liste,
    dodaj_nieobecnosc_331,
    usun_liste,
    ustaw_nieobecnosci,
    wymiar_godzin,
    zapisz_ewidencje,
)
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "lista.sqlite")
    yield kontekst_testowy(polaczenie)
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


def _odmowa(kod: str, pole: str, wywolanie: Callable[[], object]) -> None:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    assert blad.value.kod == kod
    assert blad.value.pole == pole


def _lista_robocza(k: Kontekst, miesiac: Okres, wyplata: date) -> int:
    return dodaj_liste(k, DodajListe(miesiac, wyplata, None, nieobecnosci=False)).id


def _lista_bezposrednio(k: Kontekst, wyplata: date, koryguje_id: int | None = None) -> int:
    """Lista marca 2026 wstawiona wprost, bo usługa nie przyjmuje korekty. Odmowa pilnuje tylko usługi."""
    wartosci: dict[str, SqlWartosc] = {
        "miesiac_naleznosci": "2026-03",
        "data_wyplaty": wyplata.isoformat(),
        "numer": None,
        "nieobecnosci": "brak",
        "dodatkowa": 0,
        "koryguje_id": koryguje_id,
        "powod_korekty": None if koryguje_id is None else "Błąd w kwocie.",
    }
    return baza.wstaw(k.conn, baza.LISTA, wartosci, k.zegar.teraz())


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
    baza.zmien(k.conn, baza.LISTA, lista_id, {"zatwierdzono": "2026-03-31T12:00:00.000Z"})


def _liczba(polaczenie: sqlite3.Connection, zapytanie: str, parametry: tuple[int, ...] = ()) -> int:
    wynik = polaczenie.execute(zapytanie, parametry).fetchone()
    assert wynik is not None
    wartosc = wynik[0]
    assert isinstance(wartosc, int)
    return wartosc


# L-01: data wypłaty przed miesiącem należności.
def test_wyplata_przed_miesiacem_odmawia_i_nie_zapisuje(k: Kontekst) -> None:
    _odmowa(
        "place.wyplata_przed_miesiacem",
        "data_wyplaty",
        lambda: dodaj_liste(k, DodajListe(Okres.miesiac(2026, 3), date(2026, 2, 28), None, nieobecnosci=False)),
    )
    assert _liczba(k.conn, "SELECT COUNT(*) FROM lista_plac") == 0


# L-02: wypłata pierwszego dnia miesiąca należności jest poprawna i lista powstaje robocza.
def test_wyplata_pierwszego_dnia_miesiaca_zapisuje_liste_robocza(k: Kontekst) -> None:
    wynik = dodaj_liste(k, DodajListe(Okres.miesiac(2026, 3), date(2026, 3, 1), None, nieobecnosci=False))
    zatwierdzono = k.conn.execute("SELECT zatwierdzono FROM lista_plac WHERE id = ?", (wynik.id,)).fetchone()
    assert zatwierdzono == (None,)


# L-03: korekta całości zastępuje zatwierdzoną listę, więc odczyt oddaje tylko pozycję z korekty.
def test_korekta_calosci_zastepuje_liste_w_odczycie(k: Kontekst) -> None:
    osoba = _osoba(k, "Korekta")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    pierwotna = _lista_bezposrednio(k, date(2026, 3, 10))
    _pozycja_z_brutto(k, pierwotna, umowa, osoba, 500000)
    _zatwierdz(k, pierwotna)
    korekta = _lista_bezposrednio(k, date(2026, 3, 10), koryguje_id=pierwotna)
    _pozycja_z_brutto(k, korekta, umowa, osoba, 520000)
    _zatwierdz(k, korekta)
    odczyt = pozycje_zatwierdzone(k, Okres.miesiac(2026, 3))
    assert len(odczyt) == 1
    assert odczyt[0].brutto == Decimal("5200")


def _pozycja_z_brutto(k: Kontekst, lista_id: int, umowa_id: int, osoba_id: int, grosze: int) -> None:
    pozycja = _pozycja(k, lista_id, umowa_id, osoba_id)
    _skladnik(k, lista_id, pozycja, Skladnik.BRUTTO, grosze)


# L-04: zapis do zatwierdzonej listy odmawia w usłudze, a baza odrzuca go też bez usługi.
def test_zatwierdzona_lista_nie_przyjmuje_zmian(k: Kontekst) -> None:
    osoba = _osoba(k, "Zatwierdzona")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_bezposrednio(k, date(2026, 3, 10))
    _pozycja_z_brutto(k, lista, umowa, osoba, 100000)
    _zatwierdz(k, lista)
    _odmowa("place.lista_nie_robocza", "lista_id", lambda: ustaw_nieobecnosci(k, lista, True))
    pozycja = k.conn.execute("SELECT id FROM lista_plac_pozycja WHERE lista_plac_id = ?", (lista,)).fetchone()
    assert pozycja is not None
    with pytest.raises(sqlite3.IntegrityError) as blad:
        k.conn.execute(
            "INSERT INTO lista_plac_skladnik (lista_plac_id, pozycja_id, skladnik, kwota_gr, utworzono) "
            "VALUES (?, ?, 'zdrowotna', 100, '2026-03-31T12:00:00.000Z')",
            (lista, pozycja[0]),
        )
    assert "baza.zapis_niezmienny" in str(blad.value)


# L-06: pozycja przeniesiona bez chorobowego ma składki ubezpieczonego nieznane, a nie zero.
def test_przeniesiona_pozycja_bez_chorobowej_daje_nieznane_skladki(k: Kontekst) -> None:
    osoba = _osoba(k, "Przeniesiona")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_bezposrednio(k, date(2026, 3, 10))
    pozycja = _pozycja(k, lista, umowa, osoba)
    _skladnik(k, lista, pozycja, Skladnik.BRUTTO, 100000)
    _skladnik(k, lista, pozycja, Skladnik.EMERYTALNA_UBEZPIECZONY, 9760)
    _skladnik(k, lista, pozycja, Skladnik.RENTOWA_UBEZPIECZONY, 1500)
    _zatwierdz(k, lista)
    odczyt = pozycje_zatwierdzone(k, Okres.miesiac(2026, 3))
    assert odczyt[0].skladki_ubezpieczonego is None
    assert odczyt[0].emerytalna_ubezpieczony == Decimal("97.60")


# Składki ubezpieczonego to suma E, R i C, gdy wszystkie są podane.
def test_skladki_ubezpieczonego_to_suma_e_r_c(k: Kontekst) -> None:
    osoba = _osoba(k, "Suma")
    umowa = dodaj_umowe(k, _praca(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_bezposrednio(k, date(2026, 3, 10))
    pozycja = _pozycja(k, lista, umowa, osoba)
    _skladnik(k, lista, pozycja, Skladnik.BRUTTO, 100000)
    _skladnik(k, lista, pozycja, Skladnik.EMERYTALNA_UBEZPIECZONY, 9760)
    _skladnik(k, lista, pozycja, Skladnik.RENTOWA_UBEZPIECZONY, 1500)
    _skladnik(k, lista, pozycja, Skladnik.CHOROBOWA, 2450)
    _zatwierdz(k, lista)
    odczyt = pozycje_zatwierdzone(k, Okres.miesiac(2026, 3))
    assert odczyt[0].skladki_ubezpieczonego == Decimal("137.10")


# Wynagrodzenie razem to brutto z ekwiwalentem i wynagrodzeniem chorobowym, bez zasiłków.
def test_wynagrodzenie_razem_dodaje_ekwiwalent_i_chorobowe(k: Kontekst) -> None:
    osoba = _osoba(k, "Razem")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_bezposrednio(k, date(2026, 3, 10))
    pozycja = _pozycja(k, lista, umowa, osoba)
    _skladnik(k, lista, pozycja, Skladnik.BRUTTO, 1000000)
    _skladnik(k, lista, pozycja, Skladnik.EKWIWALENT, 100000)
    _skladnik(k, lista, pozycja, Skladnik.WYNAGRODZENIE_CHOROBOWE, 50000)
    _skladnik(k, lista, pozycja, Skladnik.ZASILKI, 20000)
    _zatwierdz(k, lista)
    odczyt = pozycje_zatwierdzone(k, Okres.miesiac(2026, 3))
    assert odczyt[0].wynagrodzenie_razem == Decimal("11500")


# L-07: ekwiwalent z `dni` i `godziny` naraz odrzuca baza, a bez żadnego też.
def test_ekwiwalent_dokladnie_jedno_z_dni_i_godzin(k: Kontekst) -> None:
    osoba = _osoba(k, "Ekwiwalent")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_robocza(k, Okres.miesiac(2026, 3), date(2026, 3, 10))
    zapis = (
        "INSERT INTO lista_plac_ekwiwalent (lista_plac_id, umowa_placowa_id, dni, godziny, w_tym_kwota_gr, utworzono) "
        "VALUES (?, ?, ?, ?, 1000, '2026-03-31T12:00:00.000Z')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        k.conn.execute(zapis, (lista, umowa, 2, "16"))
    with pytest.raises(sqlite3.IntegrityError):
        k.conn.execute(zapis, (lista, umowa, None, None))
    k.conn.execute(zapis, (lista, umowa, 2, None))


# L-08: 720 godzin w czerwcu, a 24 razy 30 dni, się mieści; 721 już nie.
def test_ewidencja_720_godzin_w_czerwcu_przechodzi_721_odmawia(k: Kontekst) -> None:
    osoba = _osoba(k, "Ewidencja")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_robocza(k, Okres.miesiac(2026, 6), date(2026, 7, 5))
    zapisz_ewidencje(k, _ewidencja(lista, umowa, "720"))
    _odmowa("place.za_duzo_godzin", "godziny_przepracowane", lambda: zapisz_ewidencje(k, _ewidencja(lista, umowa, "721")))


# L-09: ewidencja zapisana dwa razy daje jeden wiersz z drugą wartością.
def test_ewidencja_zapisana_dwa_razy_zostaje_jeden_wiersz(k: Kontekst) -> None:
    osoba = _osoba(k, "Dwa")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_robocza(k, Okres.miesiac(2026, 6), date(2026, 7, 5))
    pierwszy = zapisz_ewidencje(k, _ewidencja(lista, umowa, "700"))
    drugi = zapisz_ewidencje(k, _ewidencja(lista, umowa, "710"))
    assert pierwszy == drugi
    assert _liczba(k.conn, "SELECT COUNT(*) FROM lista_plac_ewidencja") == 1
    wartosc = k.conn.execute("SELECT godziny_przepracowane FROM lista_plac_ewidencja").fetchone()
    assert wartosc == ("710",)


# L-10: listopad 2026, pełny etat: 21 dni od poniedziałku do piątku, święto 11.11 w środę, 1.11 w niedzielę.
def test_wymiar_godzin_listopad_2026_pelny_etat(k: Kontekst) -> None:
    osoba = _osoba(k, "Wymiar")
    umowa = dodaj_umowe(k, _praca(osoba, date(2026, 1, 1))).umowa_id
    assert wymiar_godzin(k, umowa, Okres.miesiac(2026, 11)) == Decimal("160")


# Umowa zlecenia nie ma wymiaru, więc podpowiedź godzin jest pusta.
def test_wymiar_godzin_bez_wymiaru_daje_none(k: Kontekst) -> None:
    osoba = _osoba(k, "Bez")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    assert wymiar_godzin(k, umowa, Okres.miesiac(2026, 11)) is None


# L-11: 331 na zatwierdzonej liście odmawia.
def test_nieobecnosc_331_na_zatwierdzonej_liscie_odmawia(k: Kontekst) -> None:
    osoba = _osoba(k, "Chorobowe")
    umowa = dodaj_umowe(k, _praca(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_bezposrednio(k, date(2026, 3, 10))
    _pozycja_z_brutto(k, lista, umowa, osoba, 100000)
    _zatwierdz(k, lista)
    _odmowa(
        "place.lista_nie_robocza",
        "lista_id",
        lambda: dodaj_nieobecnosc_331(
            k, lista, umowa, Okres(date(2026, 3, 2), date(2026, 3, 4)), 3, Decimal("150.00"), Decimal("4000.00")
        ),
    )


# Na roboczej liście 331 zapisuje kwoty w groszach i dzień końca.
def test_nieobecnosc_331_na_roboczej_liscie_zapisuje_kwoty(k: Kontekst) -> None:
    osoba = _osoba(k, "Zapis331")
    umowa = dodaj_umowe(k, _praca(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_robocza(k, Okres.miesiac(2026, 3), date(2026, 3, 10))
    wiersz = dodaj_nieobecnosc_331(
        k, lista, umowa, Okres(date(2026, 3, 2), date(2026, 3, 4)), 3, Decimal("150.00"), Decimal("4000.00")
    )
    wynik = k.conn.execute(
        "SELECT kod_swiadczenia, \"do\", liczba_dni, w_tym_kwota_gr, podstawa_wymiaru_gr "
        "FROM lista_plac_nieobecnosc WHERE id = ?",
        (wiersz,),
    ).fetchone()
    assert wynik == ("331", "2026-03-04", 3, 15000, 400000)


# L-12, druga część: robocza lista bez zasiłku znika razem z pozycjami i ewidencją.
def test_usun_robocza_liste_bez_zasilku_usuwa_wiersze(k: Kontekst) -> None:
    osoba = _osoba(k, "Usuwana")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_robocza(k, Okres.miesiac(2026, 6), date(2026, 7, 5))
    _pozycja_z_brutto(k, lista, umowa, osoba, 100000)
    zapisz_ewidencje(k, _ewidencja(lista, umowa, "100"))
    usun_liste(k, lista)
    assert _liczba(k.conn, "SELECT COUNT(*) FROM lista_plac") == 0
    assert _liczba(k.conn, "SELECT COUNT(*) FROM lista_plac_pozycja") == 0
    assert _liczba(k.conn, "SELECT COUNT(*) FROM lista_plac_skladnik") == 0
    assert _liczba(k.conn, "SELECT COUNT(*) FROM lista_plac_ewidencja") == 0


# L-13: godziny przepracowane nie mogą być ujemne.
def test_godziny_ujemne_odmawia(k: Kontekst) -> None:
    osoba = _osoba(k, "Ujemne")
    umowa = dodaj_umowe(k, _zlecenie(osoba, date(2026, 1, 1))).umowa_id
    lista = _lista_robocza(k, Okres.miesiac(2026, 6), date(2026, 7, 5))
    _odmowa(
        "place.godziny_ewidencji_ujemne",
        "godziny_przepracowane",
        lambda: zapisz_ewidencje(k, _ewidencja(lista, umowa, "-1")),
    )


def _ewidencja(lista: int, umowa: int, godziny: str) -> ZapiszEwidencje:
    return ZapiszEwidencje(
        lista_id=lista,
        umowa_id=umowa,
        godziny_przepracowane=Decimal(godziny),
        godziny_wymiaru=Decimal("160"),
    )
