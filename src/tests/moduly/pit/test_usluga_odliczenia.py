"""Usługa odliczeń PIT na bazie SQLite: przykłady Z01 do Z12 z opisu kroku N01-4-8 i kryteria przyjęcia.

Wartości oczekiwane są przepisane z planu i z przykładów, nie policzone funkcjami, które testujemy. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_odliczenia as usluga
from eliczydlo.moduly.pit.dane_odliczenia import DodajIkze, PytanieOdliczen, RodzajDarowizny, RodzajRehabilitacji
from eliczydlo.moduly.pit.operacje_odliczenia import OPERACJE_ODLICZEN
from eliczydlo.operacje import wykonanie
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, wspolnicy, zapisz_osobe
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.porty import Porty
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

DZIEN = date(2026, 12, 31)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PESEL_ANNY = "85030700009"
PESEL_BEATY = "44051401458"

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.ZWOLNIONY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.ZWOLNIONY,
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "odliczenia.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection, przepisy: Przepisy) -> Kontekst:
    return replace(kontekst_testowy(conn), przepisy=przepisy, porty=Porty.zabronione())


def _firma(k: Kontekst, okresy: tuple[OkresCech, ...], wspolnicy: tuple[Wspolnik, ...] = ()) -> Kontekst:
    return replace(k, firma=Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy, wspolnicy=wspolnicy))


def _caly_rok(cechy: Cechy) -> tuple[OkresCech, ...]:
    return (OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),)


def _odswiez(k: Kontekst) -> Kontekst:
    """Firma wczytuje wspólników z bazy, tak jak przy każdym poleceniu programu."""
    wiersze = k.conn.execute(
        'SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma, od, "do" FROM wspolnik ORDER BY id'
    ).fetchall()
    wspolnicy_firmy = tuple(
        Wspolnik(
            id=str(wid),
            nazwa=nazwa,
            udzial_licznik=licznik,
            udzial_mianownik=mianownik,
            opodatkowanie=Opodatkowanie[forma],
            okno=Okno(date.fromisoformat(od), None if do is None else date.fromisoformat(do)),
        )
        for wid, nazwa, licznik, mianownik, forma, od, do in wiersze
    )
    return replace(k, firma=replace(k.firma, wspolnicy=wspolnicy_firmy))


def _osoba(k: Kontekst, imie: str, pesel: str) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _udzial(osoba_id: int) -> UdzialWspolnika:
    return UdzialWspolnika(osoba_id=osoba_id, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA)


def _spolka(k: Kontekst) -> tuple[Kontekst, int, int]:
    """Spółka cywilna od 2026 roku z dwiema osobami po 1/2, wczytana z bazy."""
    k = _firma(k, _caly_rok(SPOLKA_CYWILNA))
    anna = _osoba(k, "Anna", PESEL_ANNY)
    beata = _osoba(k, "Beata", PESEL_BEATY)
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2026, 1, 1), wspolnicy=(_udzial(anna), _udzial(beata))))
    return _odswiez(k), anna, beata


def _wspolnik_id(k: Kontekst, osoba_id: int) -> str:
    for wiersz in wspolnicy(k, DZIEN):
        if wiersz.osoba_id == osoba_id:
            return wiersz.id
    raise AssertionError("Na ten dzień nie ma wspólnika tej osoby.")


def _roczne(k: Kontekst, wspolnik_id: str | None = None, dochod: str = "100000") -> PytanieOdliczen:
    return PytanieOdliczen(rok=2026, wspolnik_id=wspolnik_id, dochod=Decimal(dochod), opodatkowanie=None)


# Z01: wpłata na IKZE 16 957 w 2026 r. jest zapisana, a odliczenie wynosi 16 956.
def test_z01_ikze_powyzej_limitu_obcina_do_limitu(k: Kontekst) -> None:
    usluga.dodaj_ikze(k, date(2026, 3, 15), Decimal("16957"), None)
    wynik = usluga.odliczenia_roku(k, _roczne(k))
    assert wynik.ikze.kwota("odliczenie").wartosc == Decimal("16956")


# Z02: internet za 2026 z pierwszym rokiem 2000 kończy się odmową i nic nie zostaje zapisane (C409/Y07-09).
def test_z02_internet_bez_prawa_odmawia_przed_zapisem(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_internet(k, 2026, Decimal("500"), 2000, None)
    assert blad.value.kod == "pit.internet_brak_prawa"
    assert blad.value.pole == "internet_pierwszy_rok"
    assert usluga.lista_odliczen(k, 2026, None).wiersze == ()


# Z04: cofnięcie wpisu pozwala dodać internet za ten sam rok ponownie.
def test_z04_po_cofnieciu_internet_za_rok_zapisuje_sie_ponownie(k: Kontekst) -> None:
    pierwszy = usluga.dodaj_internet(k, 2026, Decimal("500"), 2026, None)
    usluga.cofnij_odliczenie(k, pierwszy, "Pomyłka w roku.")
    usluga.dodaj_internet(k, 2026, Decimal("500"), 2026, None)
    assert len(usluga.lista_odliczen(k, 2026, None).wiersze) == 1


# Z05: drugi czynny wpis internetu za rok tej samej osoby odmawia wyzwalaczem bazy.
def test_z05_drugi_czynny_internet_za_rok_odmawia_baza(k: Kontekst) -> None:
    usluga.dodaj_internet(k, 2026, Decimal("500"), 2026, None)
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_internet(k, 2026, Decimal("500"), 2026, None)
    assert blad.value.kod == "baza.jest_czynny"
    assert len(usluga.lista_odliczen(k, 2026, None).wiersze) == 1


# Z06 i kryterium przyjęcia: dwaj wspólnicy z tą samą ulgą w roku mają osobne wpisy, a wpis jednego nie zmienia
# wyniku drugiego.
def test_dwaj_wspolnicy_maja_osobne_wpisy_i_wyniki(k: Kontekst) -> None:
    spolka, anna, beata = _spolka(k)
    id_anny = _wspolnik_id(spolka, anna)
    id_beaty = _wspolnik_id(spolka, beata)
    usluga.dodaj_internet(spolka, 2026, Decimal("500"), 2026, id_anny)
    przed = usluga.odliczenia_roku(spolka, _roczne(spolka, id_anny)).pozostale
    assert przed is not None
    usluga.dodaj_internet(spolka, 2026, Decimal("500"), 2026, id_beaty)
    po = usluga.odliczenia_roku(spolka, _roczne(spolka, id_anny)).pozostale
    assert po is not None
    assert po.kwota("internet").wartosc == przed.kwota("internet").wartosc
    assert len(usluga.lista_odliczen(spolka, 2026, id_anny).wiersze) == 1
    assert len(usluga.lista_odliczen(spolka, 2026, id_beaty).wiersze) == 1


# Z07: dwie formy w roku bez wskazania zeznania odmawia, a Z08 wskazany ryczałt liczy z jego cech.
def test_z07_dwie_formy_bez_wyboru_odmawia(k: Kontekst) -> None:
    dwie = _firma(
        k,
        (
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 6, 30)), cechy=JDG_SKALA),
            OkresCech(okno=Okno(od=date(2026, 7, 1), do=None), cechy=JDG_RYCZALT),
        ),
    )
    with pytest.raises(Odmowa) as blad:
        usluga.odliczenia_roku(dwie, _roczne(dwie))
    assert blad.value.kod == "pit.odliczenie_wybierz_zeznanie"
    assert blad.value.pole == "opodatkowanie"


def test_z08_wskazany_ryczalt_liczy_z_cech_ryczaltu(k: Kontekst) -> None:
    dwie = _firma(
        k,
        (
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 6, 30)), cechy=JDG_SKALA),
            OkresCech(okno=Okno(od=date(2026, 7, 1), do=None), cechy=JDG_RYCZALT),
        ),
    )
    wynik = usluga.odliczenia_roku(
        dwie,
        PytanieOdliczen(rok=2026, wspolnik_id=None, dochod=Decimal("100000"), opodatkowanie=Opodatkowanie.RYCZALT),
    )
    assert wynik.pozostale is not None


# Z09: darowizna na kult bez kraju obdarowanego odmawia, a pole kraju jest wskazane.
def test_z09_darowizna_bez_kraju_odmawia_przy_polu_kraj(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_darowizne(
            k,
            date(2026, 5, 20),
            RodzajDarowizny.KULT,
            Decimal("500"),
            None,
            None,
            None,
            None,
            False,
            False,
            None,
        )
    assert blad.value.kod == "pit.darowizna_brak_kraju"
    assert blad.value.pole == "kraj"


def test_darowizna_z_krajem_w_zlym_zapisie_tez_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_darowizne(
            k,
            date(2026, 5, 20),
            RodzajDarowizny.POZYTEK,
            Decimal("500"),
            None,
            None,
            None,
            "pl",
            False,
            False,
            None,
        )
    assert blad.value.kod == "pit.darowizna_brak_kraju"


# Z10: krew 0,45 l bez kraju jest zapisana, a kwotę liczy reguła: 130 x 0,45 = 58,50 zł.
def test_z10_krew_bez_kraju_zapisana_i_liczona_z_litrow(k: Kontekst) -> None:
    usluga.dodaj_darowizne(
        k,
        date(2026, 5, 20),
        RodzajDarowizny.KREW,
        None,
        Decimal("0.45"),
        None,
        None,
        None,
        None,
        None,
        None,
    )
    wynik = usluga.odliczenia_roku(k, _roczne(k))
    assert wynik.pozostale is not None
    assert wynik.pozostale.kwota("darowizny").wartosc == Decimal("58.50")


# Z11: krew z siedmioma miejscami po przecinku odmawia, a nie zapisuje się zaokrąglona.
def test_z11_krew_z_siedmioma_miejscami_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_darowizne(
            k,
            date(2026, 5, 20),
            RodzajDarowizny.KREW,
            None,
            Decimal("0.1234567"),
            None,
            None,
            None,
            None,
            None,
            None,
        )
    assert blad.value.kod == "pit.darowizna_brak_ilosci"
    assert blad.value.pole == "litry"


# Z12: spółka cywilna bez wspólnika nie ma odliczeń do policzenia ani pokazania.
def test_z12_spolka_bez_wspolnika_odmawia_w_odczycie_i_liscie(k: Kontekst) -> None:
    spolka = _firma(k, _caly_rok(SPOLKA_CYWILNA))
    with pytest.raises(Odmowa) as blad:
        usluga.odliczenia_roku(spolka, _roczne(spolka))
    assert blad.value.kod == "pit.licz_dla_wspolnika"
    with pytest.raises(Odmowa) as blad_listy:
        usluga.lista_odliczen(spolka, 2026, None)
    assert blad_listy.value.kod == "pit.licz_dla_wspolnika"


# Kryterium przyjęcia: brakująca odpowiedź to odmowa z numerem pozycji, nigdy zero.
def test_brak_odpowiedzi_o_orzeczeniu_odmawia_z_numerem_pozycji(k: Kontekst) -> None:
    usluga.dodaj_rehabilitacje(
        k,
        date(2026, 7, 10),
        RodzajRehabilitacji.BEZ_LIMITU,
        Decimal("1000"),
        Decimal("0"),
        None,
        True,
        None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga.odliczenia_roku(k, _roczne(k))
    assert blad.value.kod == "pit.rehabilitacja_brak_odpowiedzi"
    assert blad.value.pole == "wydatki.0.orzeczenie"


def test_brak_odpowiedzi_o_obdarowanym_odmawia_z_numerem_pozycji(k: Kontekst) -> None:
    usluga.dodaj_darowizne(
        k,
        date(2026, 5, 20),
        RodzajDarowizny.POZYTEK,
        Decimal("500"),
        None,
        None,
        None,
        "PL",
        None,
        False,
        None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga.odliczenia_roku(k, _roczne(k))
    assert blad.value.kod == "pit.darowizna_brak_odpowiedzi"
    assert blad.value.pole == "darowizny.0.obdarowany_wylaczony"


def test_internet_bez_pierwszego_roku_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_internet(k, 2026, Decimal("500"), None, None)
    assert blad.value.kod == "pit.internet_brak_roku"


# Ulga rehabilitacyjna: turnus 3 000 zł z dofinansowaniem 1 200 zł daje 1 800 zł (R08).
def test_rehabilitacja_odejmuje_dofinansowanie(k: Kontekst) -> None:
    usluga.dodaj_rehabilitacje(
        k,
        date(2026, 7, 10),
        RodzajRehabilitacji.BEZ_LIMITU,
        Decimal("3000"),
        Decimal("1200"),
        True,
        True,
        None,
    )
    wynik = usluga.odliczenia_roku(k, _roczne(k))
    assert wynik.rehabilitacja is not None
    assert wynik.rehabilitacja.kwota("odliczenie").wartosc == Decimal("1800")


def test_przy_liniowym_odliczenia_od_dochodu_i_rehabilitacji_nie_ma(k: Kontekst) -> None:
    liniowy = _firma(
        k,
        _caly_rok(Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.ZWOLNIONY)),
    )
    wynik = usluga.odliczenia_roku(liniowy, _roczne(liniowy))
    assert wynik.pozostale is None
    assert wynik.rehabilitacja is None


# Przypadek z uwagi r036 W1, odwrotny: przy liniowym darowizna na kształcenie nie wchodzi do odliczeń i odmawia tu.
def test_darowizna_zawodowa_przy_liniowym_odmawia_w_odliczeniach(k: Kontekst) -> None:
    liniowy = _firma(k, _caly_rok(JDG_LINIOWY))
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_darowizne(
            liniowy,
            date(2026, 5, 20),
            RodzajDarowizny.KSZTALCENIE,
            Decimal("10000"),
            None,
            None,
            None,
            "PL",
            False,
            False,
            None,
        )
    assert blad.value.kod == "pit.darowizna_zawodowa_nie_tu"
    assert blad.value.pole == "rodzaj"
    assert "pit.zeznanie_kwota_zapisz" in blad.value.co_dalej


# Ta sama darowizna przy skali zostaje w odliczeniach.
def test_darowizna_zawodowa_przy_skali_zapisuje_sie_w_odliczeniach(k: Kontekst) -> None:
    skala = _firma(k, _caly_rok(JDG_SKALA))
    wpis = usluga.dodaj_darowizne(
        skala,
        date(2026, 5, 20),
        RodzajDarowizny.KSZTALCENIE,
        Decimal("500"),
        None,
        None,
        None,
        "PL",
        False,
        False,
        None,
    )
    assert wpis > 0


# Przypadek z uwagi r036 W2: JDG od 1.03.2026 wpłaca na IKZE 15.01.2026. Odliczenie należy do roku 2026,
# więc dzień cech to koniec roku, a data wpłaty zostaje prawdziwa.
def test_wydatek_sprzed_zalozenia_firmy_w_tym_roku_zapisuje_sie(k: Kontekst) -> None:
    od_marca = _firma(k, (OkresCech(okno=Okno(od=date(2026, 3, 1), do=None), cechy=JDG_SKALA),))
    assert usluga.dodaj_ikze(od_marca, date(2026, 1, 15), Decimal("11000"), None) > 0
    assert len(usluga.lista_odliczen(od_marca, 2026, None).wiersze) == 1


# Przypadek: firma zakończona 30.06.2026. Wcześniej sprawdzenie cech szukało 31.12 i odmawiało `firma.brak_cech`,
# mimo że odliczenie z tego roku jest poprawne. Dzień sprawdzenia to ostatni dzień działalności.
def test_firma_zakonczona_w_roku_odliczenie_sie_zapisuje_i_liczy(k: Kontekst) -> None:
    zakonczona = _firma(k, (OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 6, 30)), cechy=JDG_SKALA),))
    operacja = next(op for op in OPERACJE_ODLICZEN if op.klucz == "pit.odliczenie_ikze_dodaj")
    assert operacja.dzien_firmy is not None
    dane = DodajIkze(data=date(2026, 3, 15), kwota=Decimal("11000"), wspolnik=None)
    assert operacja.dzien_firmy(zakonczona, dane) == date(2026, 6, 30)
    assert wykonanie._sprawdz_wejscie(zakonczona, operacja, dane) is None
    usluga.dodaj_ikze(zakonczona, date(2026, 3, 15), Decimal("11000"), None)
    wynik = usluga.odliczenia_roku(zakonczona, _roczne(zakonczona))
    assert wynik.ikze.kwota("odliczenie").wartosc == Decimal("11000")


def test_dzien_operacji_odliczenia_to_rok_zeznania() -> None:
    operacja = next(op for op in OPERACJE_ODLICZEN if op.klucz == "pit.odliczenie_ikze_dodaj")
    assert operacja.dzien(DodajIkze(data=date(2026, 1, 15), kwota=Decimal("11000"), wspolnik=None)) == date(2026, 12, 31)


def test_cofniecie_nieczynnego_wpisu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_odliczenie(k, 999, "Pomyłka w kwocie.")
    assert blad.value.kod == "pit.odliczenie_brak_wpisu"
