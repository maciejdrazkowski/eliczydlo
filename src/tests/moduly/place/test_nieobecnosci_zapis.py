"""Zapis nieobecności na bazie testowej: przerwy, nakładanie, cofnięcie, dzień wypłaty i zasiłek bez listy.

Przykłady 1, 2, 4, 7, 11 do 16 z N06-place-2-7. Wiersze sprawdza się odczytem wiersza po numerze, nie ręcznym zapisem.
Wyrównanie, listy płac i wypłata listą (przykłady 8 do 10, 17 do 21) wymagają list i nie są tu sprawdzane.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place import baza_nieobecnosci as baza
from eliczydlo.moduly.place.dane_choroba import PolecenieChoroby, ZapiszDniChorobowe
from eliczydlo.moduly.place.dane_nieobecnosci import KodNieobecnosci, PrzyczynaChoroby, WierszNieobecnosci
from eliczydlo.moduly.place.dane_platnik import DaneWyplacajacego, Wyplacajacy
from eliczydlo.moduly.place.dane_podstawa_zasilku import UzupelnieniePodstawy
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.operacje_nieobecnosci import OPERACJE_NIEOBECNOSCI
from eliczydlo.moduly.place.usluga_choroba import zapisz_dni_chorobowe
from eliczydlo.moduly.place.usluga_nieobecnosci import (
    CofnijNieobecnosc,
    DodajPrzerwe,
    OznaczWyplate,
    ZapiszChorobe,
    cofnij_nieobecnosc,
    dodaj_przerwe,
    oznacz_wyplate_recznie,
    zapisz_chorobe,
)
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
PLATNIK = DaneWyplacajacego(po_ustaniu=False, zus_od_poprzedniego_roku=False, liczba_ubezpieczonych=21)
ZUS = DaneWyplacajacego(po_ustaniu=False, zus_od_poprzedniego_roku=False, liczba_ubezpieczonych=20)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "nieobecnosci.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=zbior.wczytaj())
    polaczenie.close()


def _osoba(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Pracownik",
            nazwisko="Testowy",
            pesel=None,
            data_urodzenia=date(1990, 1, 1),
            kobieta=False,
            nip=None,
            rola=Rola.PRACOWNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _umowa(k: Kontekst, osoba_id: int, do: date | None = None) -> int:
    dane = DodajUmowe(
        osoba_id=osoba_id,
        rodzaj=RodzajUmowy.UMOWA_O_PRACE,
        kontrakt_menedzerski=False,
        od=date(2020, 1, 1),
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
        norma_dobowa=None,
        dzielo_na_rzecz_pracodawcy=None,
        zwolnienie_fp=None,
        zwolnienie_fp_data=None,
        naleznosc_umowy=None,
        naleznosc_nieokreslona=False,
        dzialalnosc_oswiadczenie_data=None,
        skladki=WSZYSTKIE_SKLADKI,
    )
    return dodaj_umowe(k, dane).umowa_id


def _d(dzien: int, miesiac: int = 3, rok: int = 2027) -> date:
    return date(rok, miesiac, dzien)


def _ciaza(umowa_id: int, okres: Okres, wyplacajacy: DaneWyplacajacego) -> ZapiszChorobe:
    # Limit 33 dni wykorzystany, więc wynagrodzenia nie ma i zapis idzie bez listy.
    polecenie = PolecenieChoroby(
        umowa_id=umowa_id,
        okres=okres,
        przyczyna=PrzyczynaChoroby.CIAZA,
        bez_wyczekiwania=False,
        zasilek_trwa_z_poprzedniego_roku=None,
        dni_okresu_zasilkowego=0,
        dni_bez_prawa=0,
        stawka_zakladowa=None,
        podstawa=UzupelnieniePodstawy(
            miesiace=(),
            wynagrodzenie_pelnego_miesiaca=Decimal("5177.40"),
            kwartalne=None,
            roczne=None,
            minimalne_ma_zastosowanie=True,
        ),
    )
    return ZapiszChorobe(polecenie=polecenie, wyplacajacy=wyplacajacy, lista_id=None)


def _wiersz(k: Kontekst, wiersz_id: int) -> WierszNieobecnosci | None:
    return baza.wiersz_po_id(k.conn, wiersz_id)


# Przykład 1: przerwa 111 przez dwa miesiące daje dwa wiersze bez wypłaty.
def test_przyklad_1_przerwa_dwa_miesiace(k: Kontekst) -> None:
    umowa_id = _umowa(k, _osoba(k))
    ids = dodaj_przerwe(k, DodajPrzerwe(umowa_id, KodNieobecnosci.K111, Okres(_d(20, 5, 2027), _d(10, 6, 2027))))
    assert len(ids) == 2
    assert all(_wiersz(k, i).wyplaca is None for i in ids)


# Przykład 2: pięć różnych przerw po jednym dniu, każda daje jeden wiersz.
@pytest.mark.parametrize("kod", [KodNieobecnosci.K121, KodNieobecnosci.K122, KodNieobecnosci.K131, KodNieobecnosci.K151, KodNieobecnosci.K152])
def test_przyklad_2_przerwa_jeden_dzien(k: Kontekst, kod: KodNieobecnosci) -> None:
    umowa_id = _umowa(k, _osoba(k))
    assert len(dodaj_przerwe(k, DodajPrzerwe(umowa_id, kod, Okres(_d(1), _d(1))))) == 1


# Przykład 11: przerwa w dniu istniejącego zasiłku to odmowa nakładania.
def test_przyklad_11_przerwa_w_dniu_zasilku_odmowa(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    umowa_id = _umowa(k, osoba_id)
    zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=33))
    zapisz_chorobe(k, _ciaza(umowa_id, Okres(_d(1), _d(3)), PLATNIK))
    with pytest.raises(Odmowa) as blad:
        dodaj_przerwe(k, DodajPrzerwe(umowa_id, KodNieobecnosci.K111, Okres(_d(3), _d(3))))
    assert blad.value.kod == "place.nieobecnosc_naklada_sie"


# Przykład 12: przerwa dzień po zasiłku jest przyjęta.
def test_przyklad_12_przerwa_dzien_po_zasilku(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    umowa_id = _umowa(k, osoba_id)
    zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=33))
    zapisz_chorobe(k, _ciaza(umowa_id, Okres(_d(1), _d(3)), PLATNIK))
    assert len(dodaj_przerwe(k, DodajPrzerwe(umowa_id, KodNieobecnosci.K111, Okres(_d(4), _d(4))))) == 1


# Przykład 13: przerwa dzień po końcu umowy wychodzi poza jej daty.
def test_przyklad_13_przerwa_poza_umowa(k: Kontekst) -> None:
    umowa_id = _umowa(k, _osoba(k), do=date(2027, 5, 31))
    with pytest.raises(Odmowa) as blad:
        dodaj_przerwe(k, DodajPrzerwe(umowa_id, KodNieobecnosci.K111, Okres(_d(1, 6, 2027), _d(1, 6, 2027))))
    assert blad.value.kod == "place.nieobecnosc_poza_umowa"


# Przykład 14: kod zasiłku w formularzu przerwy to odmowa, bo przerwa ma kod przerwy.
def test_przyklad_14_zasilek_nie_jest_przerwa(k: Kontekst) -> None:
    umowa_id = _umowa(k, _osoba(k))
    with pytest.raises(Odmowa) as blad:
        dodaj_przerwe(k, DodajPrzerwe(umowa_id, KodNieobecnosci.K313, Okres(_d(1), _d(1))))
    assert blad.value.kod == "place.kod_nie_jest_przerwa"


# Przykład 15: cofnięcie nieznanego numeru, drugi raz i pusty powód.
def test_przyklad_15_cofniecie_odmowy(k: Kontekst) -> None:
    umowa_id = _umowa(k, _osoba(k))
    (przerwa,) = dodaj_przerwe(k, DodajPrzerwe(umowa_id, KodNieobecnosci.K111, Okres(_d(1), _d(1))))
    with pytest.raises(Odmowa) as nieznane:
        cofnij_nieobecnosc(k, CofnijNieobecnosc(id=9999, powod="Pomyłka"))
    assert nieznane.value.kod == "place.nieobecnosc_nie_istnieje"
    cofniecie = cofnij_nieobecnosc(k, CofnijNieobecnosc(id=przerwa, powod="Pomyłka"))
    assert _wiersz(k, cofniecie).cofa_id == przerwa
    with pytest.raises(Odmowa) as dwa_razy:
        cofnij_nieobecnosc(k, CofnijNieobecnosc(id=przerwa, powod="Pomyłka"))
    assert dwa_razy.value.kod == "place.nieobecnosc_cofnieta"
    with pytest.raises(Odmowa) as pusty:
        cofnij_nieobecnosc(k, CofnijNieobecnosc(id=przerwa, powod="  "))
    assert pusty.value.kod == "place.powod_pusty"


# Przykład 16: dzień wypłaty wpisany ręcznie raz, drugi raz odmowa, a przy ZUS odmowa od razu.
def test_przyklad_16_dzien_wyplaty_recznie(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    umowa_id = _umowa(k, osoba_id)
    zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=33))
    wynik = zapisz_chorobe(k, _ciaza(umowa_id, Okres(_d(1), _d(3)), PLATNIK))
    (zasilek,) = wynik.wiersze
    oznacz_wyplate_recznie(k, OznaczWyplate(nieobecnosc_id=zasilek, dzien=_d(10, 4)))
    assert _wiersz(k, zasilek).data_wyplaty == _d(10, 4)
    with pytest.raises(Odmowa) as dwa_razy:
        oznacz_wyplate_recznie(k, OznaczWyplate(nieobecnosc_id=zasilek, dzien=_d(11, 4)))
    assert dwa_razy.value.kod == "place.wyplata_juz_oznaczona"

    zus = zapisz_chorobe(k, _ciaza(umowa_id, Okres(_d(4), _d(6)), ZUS)).wiersze[0]
    assert _wiersz(k, zus).wyplaca is Wyplacajacy.ZUS
    with pytest.raises(Odmowa) as przy_zus:
        oznacz_wyplate_recznie(k, OznaczWyplate(nieobecnosc_id=zus, dzien=_d(10, 4)))
    assert przy_zus.value.kod == "place.wyplate_oznacza_platnik"


# Przykład 7 i wypłata płatnika: zasiłek ciąży za trzy dni to 517,74 zł w wierszu z dniami i kwotą.
def test_zasilek_platnika_zapisuje_dni_i_kwote(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    umowa_id = _umowa(k, osoba_id)
    zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=33))
    wynik = zapisz_chorobe(k, _ciaza(umowa_id, Okres(_d(1), _d(3)), PLATNIK))
    assert wynik.kwota == Decimal("517.74")
    wiersz = _wiersz(k, wynik.wiersze[0])
    assert wiersz.kod is KodNieobecnosci.K313
    assert wiersz.dni == 3
    assert wiersz.kwota == Decimal("517.74")


# Przy zapisie ZUS wiersz nie ma dni ani kwoty, tak jak w przykładzie 4.
def test_zasilek_zus_bez_dni_i_kwoty(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    umowa_id = _umowa(k, osoba_id)
    zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=33))
    wynik = zapisz_chorobe(k, _ciaza(umowa_id, Okres(_d(1), _d(3)), ZUS))
    wiersz = _wiersz(k, wynik.wiersze[0])
    assert wiersz.wyplaca is Wyplacajacy.ZUS
    assert wiersz.dni is None
    assert wiersz.kwota is None
    assert wynik.kwota == Decimal(0)


def test_zasilek_bez_listy_przy_wynagrodzeniu_odmowa(k: Kontekst) -> None:
    osoba_id = _osoba(k)
    umowa_id = _umowa(k, osoba_id)
    # Zero dni w roku oznacza, że wynagrodzenie jest, a bez listy nie ma gdzie go zapisać.
    zapisz_dni_chorobowe(k, ZapiszDniChorobowe(osoba_id=osoba_id, rok=2027, dni=0))
    polecenie = _ciaza(umowa_id, Okres(_d(1), _d(3)), PLATNIK)
    chorobowa = replace(polecenie, polecenie=replace(polecenie.polecenie, przyczyna=PrzyczynaChoroby.CHOROBA))
    with pytest.raises(Odmowa) as blad:
        zapisz_chorobe(k, chorobowa)
    assert blad.value.kod == "place.chorobowe_wymaga_listy"


def test_operacje_nieobecnosci_klucze() -> None:
    assert {o.klucz for o in OPERACJE_NIEOBECNOSCI} == {
        "place.dodaj_przerwe",
        "place.zapisz_chorobe",
        "place.zapisz_macierzynski",
        "place.zapisz_opieke",
        "place.oznacz_wyplate_zasilku",
        "place.cofnij_nieobecnosc",
        "place.zloz_wniosek_wyrownania",
        "place.cofnij_wniosek_wyrownania",
    }
