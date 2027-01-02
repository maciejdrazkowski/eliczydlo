"""Tytuł podlegania właściciela (N07-1-3): okres tytułu, zbieg, kody i okna podlegania. Dane są fikcyjne."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.place import usluga_osoba as place_osoba
from eliczydlo.moduly.place.dane_osoba import RodzajStatusu, ZapiszStatus
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_tytul
from eliczydlo.moduly.zus.dane_kartoteka import (
    PodstawaZdrowotnej,
    RodzajUlgi,
    Skladka,
    ZapiszOkres,
    ZmianaPodstawy,
)
from eliczydlo.moduly.zus.dane_tytul import (
    DaneOkresuTytulu,
    DaneZbiegu,
    RodzajRenty,
    RodzajTytulu,
    Swiadczenie,
    ZapiszRodzajRenty,
)
from eliczydlo.moduly.zus.reguly_tytul import WYBOR_OKRESU_TYTULU, WYBOR_ZBIEGU, kod_dla
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NIP_WLASCICIELA = "5260250274"
PESEL_WLASCICIELA = "85030700009"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
MARZEC = Okres.miesiac(2027, 3)
KONIEC_MARCA = date(2027, 3, 31)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "tytul.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR)
    conn.close()


def _zbieg(
    rodzaj: RodzajTytulu = RodzajTytulu.DZIALALNOSC,
    *,
    tytul_od: date = date(2025, 1, 1),
    wybrany: bool = True,
    swiadczenie: Swiadczenie = Swiadczenie.BRAK,
    macierzynski: bool = False,
    etat: Decimal | None = None,
    zlecenie: Decimal | None = None,
    zlecenie_od: date | None = None,
    wybor_zlecenia: bool = False,
    ulgowa: bool = False,
    wniosek_er: bool = False,
    wniosek_chorobowe: bool = False,
) -> DaneZbiegu:
    return DaneZbiegu(
        rodzaj=rodzaj,
        tytul_od=tytul_od,
        wybrany_tytul=wybrany,
        swiadczenie=swiadczenie,
        macierzynski=macierzynski,
        podstawa_etatu=etat,
        podstawa_zlecenia=zlecenie,
        zlecenie_od=zlecenie_od,
        wybor_zlecenia=wybor_zlecenia,
        podstawa_ulgowa=ulgowa,
        wniosek_er=wniosek_er,
        wniosek_chorobowe=wniosek_chorobowe,
    )


def _wynik_zbiegu(przepisy: ZbiorPrzepisow, dane: DaneZbiegu) -> tuple[bool, bool, bool, bool]:
    wynik = policz(WYBOR_ZBIEGU, dane, cechy=JDG, na_dzien=KONIEC_MARCA, przepisy=przepisy)
    return (
        wynik.ustalenie("er_obowiazkowe").wartosc is True,
        wynik.ustalenie("er_dobrowolne").wartosc is True,
        wynik.ustalenie("chorobowe").wartosc is True,
        wynik.ustalenie("wypadkowe").wartosc is True,
    )


# Okres tytułu: dni podlegania w miesiącu i pełny miesiąc.


def test_okres_tytulu_caly_miesiac(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneOkresuTytulu(RodzajTytulu.DZIALALNOSC, MARZEC, date(2025, 1, 1), None, ())
    wynik = policz(WYBOR_OKRESU_TYTULU, dane, cechy=JDG, na_dzien=KONIEC_MARCA, przepisy=przepisy)
    assert wynik.kwota("dni_podlegania").wartosc == Decimal(31)
    assert wynik.ustalenie("pelny_miesiac").wartosc is True
    assert wynik.ustalenie("podlega").wartosc is True


def test_okres_tytulu_od_polowy_miesiaca_to_siedemnascie_dni(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneOkresuTytulu(RodzajTytulu.DZIALALNOSC, MARZEC, date(2027, 3, 15), None, ())
    wynik = policz(WYBOR_OKRESU_TYTULU, dane, cechy=JDG, na_dzien=KONIEC_MARCA, przepisy=przepisy)
    assert wynik.kwota("dni_podlegania").wartosc == Decimal(17)
    assert wynik.ustalenie("pelny_miesiac").wartosc is False


def test_okres_tytulu_zawieszenie_odejmuje_swoje_dni(przepisy: ZbiorPrzepisow) -> None:
    zawieszenie = Okno(date(2027, 3, 1), date(2027, 3, 10))
    dane = DaneOkresuTytulu(RodzajTytulu.DZIALALNOSC, MARZEC, date(2025, 1, 1), None, (zawieszenie,))
    wynik = policz(WYBOR_OKRESU_TYTULU, dane, cechy=JDG, na_dzien=KONIEC_MARCA, przepisy=przepisy)
    assert wynik.kwota("dni_podlegania").wartosc == Decimal(21)
    assert wynik.ustalenie("podlega").wartosc is True


def test_okres_tytulu_caly_miesiac_zawieszony_nie_podlega(przepisy: ZbiorPrzepisow) -> None:
    zawieszenie = Okno(date(2027, 3, 1), date(2027, 3, 31))
    dane = DaneOkresuTytulu(RodzajTytulu.DZIALALNOSC, MARZEC, date(2025, 1, 1), None, (zawieszenie,))
    wynik = policz(WYBOR_OKRESU_TYTULU, dane, cechy=JDG, na_dzien=KONIEC_MARCA, przepisy=przepisy)
    assert wynik.kwota("dni_podlegania").wartosc == Decimal(0)
    assert wynik.ustalenie("podlega").wartosc is False


def test_okres_tytulu_nie_zachodzi_na_miesiac(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneOkresuTytulu(RodzajTytulu.DZIALALNOSC, MARZEC, date(2027, 5, 1), None, ())
    wynik = policz(WYBOR_OKRESU_TYTULU, dane, cechy=JDG, na_dzien=KONIEC_MARCA, przepisy=przepisy)
    assert wynik.ustalenie("podlega").wartosc is False


# Zbieg tytułów: kolejność z ustawy systemowej, art. 9.


def test_zbieg_bez_innego_tytulu_to_obowiazek(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik_zbiegu(przepisy, _zbieg()) == (True, False, False, True)


def test_zbieg_chorobowe_wymaga_obowiazkowego_er(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik_zbiegu(przepisy, _zbieg(wniosek_chorobowe=True)) == (True, False, True, True)


def test_zbieg_niewybrany_tytul_nie_daje_er(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik_zbiegu(przepisy, _zbieg(wybrany=False)) == (False, False, False, False)


def test_zbieg_emerytura_daje_dobrowolne_na_wniosek(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik_zbiegu(przepisy, _zbieg(swiadczenie=Swiadczenie.EMERYTURA, wniosek_er=True)) == (
        False,
        True,
        False,
        True,
    )


def test_zbieg_emerytura_bez_wniosku_nie_daje_er(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik_zbiegu(przepisy, _zbieg(swiadczenie=Swiadczenie.EMERYTURA)) == (False, False, False, False)


def test_zbieg_emerytura_z_chorobowym_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(swiadczenie=Swiadczenie.EMERYTURA, wniosek_er=True, wniosek_chorobowe=True)
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_ZBIEGU, dane, cechy=JDG, na_dzien=KONIEC_MARCA, przepisy=przepisy)
    assert blad.value.kod == "zus.chorobowe_bez_obowiazku"


def test_zbieg_macierzynski_daje_dobrowolne(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(macierzynski=True, wniosek_er=True)
    assert _wynik_zbiegu(przepisy, dane) == (False, True, False, True)


def test_zbieg_renta_niezdolnosci_z_dzialalnosci_zostaje_obowiazkiem(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(swiadczenie=Swiadczenie.RENTA_NIEZDOLNOSC, wniosek_er=True)
    assert _wynik_zbiegu(przepisy, dane) == (True, False, False, True)


def test_zbieg_renta_niezdolnosci_osoby_wspolpracujacej_daje_dobrowolne(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(
        RodzajTytulu.OSOBA_WSPOLPRACUJACA,
        swiadczenie=Swiadczenie.RENTA_NIEZDOLNOSC,
        wniosek_er=True,
    )
    assert _wynik_zbiegu(przepisy, dane) == (False, True, False, True)


def test_zbieg_etat_ponizej_minimum_idzie_dalej(przepisy: ZbiorPrzepisow) -> None:
    # Minimalne wynagrodzenie w 2027 to 4950 zł, więc etat 4000 zł nie daje dobrowolnego tytułu.
    assert _wynik_zbiegu(przepisy, _zbieg(etat=Decimal("4000.00"), wniosek_er=True)) == (True, False, False, True)


def test_zbieg_etat_od_minimum_daje_dobrowolne(przepisy: ZbiorPrzepisow) -> None:
    assert _wynik_zbiegu(przepisy, _zbieg(etat=Decimal("5000.00"), wniosek_er=True)) == (False, True, False, True)


def test_zbieg_zlecenie_ponizej_progu_daje_obowiazek_z_dzialalnosci(przepisy: ZbiorPrzepisow) -> None:
    # Próg działalności to 60 % prognozy 2027 (10033 zł), czyli 6019,80 zł. Zlecenie 5000 zł jest poniżej.
    dane = _zbieg(zlecenie=Decimal("5000.00"), zlecenie_od=date(2027, 6, 1), wniosek_er=True)
    assert _wynik_zbiegu(przepisy, dane) == (True, False, False, True)


def test_zbieg_zlecenie_powyzej_progu_wczesniejsze_daje_dobrowolne(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(
        tytul_od=date(2027, 3, 1),
        zlecenie=Decimal("7000.00"),
        zlecenie_od=date(2026, 12, 1),
        wniosek_er=True,
    )
    assert _wynik_zbiegu(przepisy, dane) == (False, True, False, True)


def test_zbieg_zlecenie_powyzej_progu_pozniejsze_daje_obowiazek(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(zlecenie=Decimal("7000.00"), zlecenie_od=date(2027, 2, 1), wniosek_er=True)
    assert _wynik_zbiegu(przepisy, dane) == (True, False, False, True)


def test_zbieg_wybrane_zlecenie_daje_dobrowolne(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(zlecenie=Decimal("7000.00"), zlecenie_od=date(2027, 2, 1), wybor_zlecenia=True, wniosek_er=True)
    assert _wynik_zbiegu(przepisy, dane) == (False, True, False, True)


def test_zbieg_dzialalnosc_ulgowa_z_zleceniem_zostaje_obowiazkiem(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(
        zlecenie=Decimal("7000.00"),
        zlecenie_od=date(2026, 12, 1),
        tytul_od=date(2027, 3, 1),
        ulgowa=True,
        wniosek_er=True,
    )
    assert _wynik_zbiegu(przepisy, dane) == (True, False, False, True)


def test_zbieg_osoba_wspolpracujaca_ponizej_minimum_to_obowiazek(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(RodzajTytulu.OSOBA_WSPOLPRACUJACA, zlecenie=Decimal("4000.00"), zlecenie_od=date(2026, 1, 1))
    assert _wynik_zbiegu(przepisy, dane) == (True, False, False, True)


def test_zbieg_osoba_wspolpracujaca_od_minimum_wczesniej_daje_dobrowolne(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(
        RodzajTytulu.OSOBA_WSPOLPRACUJACA,
        tytul_od=date(2027, 1, 1),
        zlecenie=Decimal("5000.00"),
        zlecenie_od=date(2026, 1, 1),
        wniosek_er=True,
    )
    assert _wynik_zbiegu(przepisy, dane) == (False, True, False, True)


def test_zbieg_zlecenie_bez_dnia_startu_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = _zbieg(zlecenie=Decimal("7000.00"), zlecenie_od=None)
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_ZBIEGU, dane, cechy=JDG, na_dzien=KONIEC_MARCA, przepisy=przepisy)
    assert blad.value.kod == "zus.brak_dnia_zlecenia"


# Kody tytułu dla etapu.


@pytest.mark.parametrize(
    ("rodzaj", "ulga", "swiadczenie", "kod"),
    [
        (RodzajTytulu.OSOBA_WSPOLPRACUJACA, None, Swiadczenie.BRAK, "0511"),
        (RodzajTytulu.WSPOLNIK_JEDNOOSOBOWEJ_ZOO, None, Swiadczenie.BRAK, "0543"),
        (RodzajTytulu.WSPOLNIK_SPOLKI_OSOBOWEJ, None, Swiadczenie.EMERYTURA, "0543"),
        (RodzajTytulu.DZIALALNOSC, RodzajUlgi.ULGA_NA_START, Swiadczenie.BRAK, "0540"),
        (RodzajTytulu.DZIALALNOSC, None, Swiadczenie.BRAK, "0510"),
        (RodzajTytulu.DZIALALNOSC, None, Swiadczenie.RENTA_NIEZDOLNOSC, "0512"),
        (RodzajTytulu.DZIALALNOSC, RodzajUlgi.PREFERENCYJNE, Swiadczenie.BRAK, "0570"),
        (RodzajTytulu.DZIALALNOSC, RodzajUlgi.PREFERENCYJNE, Swiadczenie.RENTA_NIEZDOLNOSC, "0572"),
        (RodzajTytulu.DZIALALNOSC, RodzajUlgi.MZP, Swiadczenie.BRAK, "0590"),
        (RodzajTytulu.DZIALALNOSC, RodzajUlgi.MZP, Swiadczenie.RENTA_NIEZDOLNOSC, "0592"),
    ],
)
def test_kod_dla_etapu(rodzaj: RodzajTytulu, ulga: RodzajUlgi | None, swiadczenie: Swiadczenie, kod: str) -> None:
    assert kod_dla(rodzaj, ulga, swiadczenie) == kod


# Dane w bazie: okna podlegania i zapis rodzaju renty.


def _potwierdzony(k: Kontekst, podglad: object) -> Kontekst:
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def _jdg(k: Kontekst) -> tuple[Kontekst, int]:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    k = replace(k, firma=firma)
    wlasciciel = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowa",
            pesel=PESEL_WLASCICIELA,
            data_urodzenia=None,
            kobieta=None,
            nip=NIP_WLASCICIELA,
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )
    return k, wlasciciel


def _okres_wlasciciela(k: Kontekst, wlasciciel: int, kod: str = "0510") -> None:
    p = ZapiszOkres(
        id=None,
        osoba_id=wlasciciel,
        kod_tytulu=kod,
        od=date(2026, 1, 1),
        do=None,
        zgloszono=None,
        zakres=(Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE),
        podstawa_zdrowotnej=PodstawaZdrowotnej.DOCHOD,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
        rezygnacja_z_ulgi=False,
        wspolpracuje_z=None,
    )
    podglad = usluga_kartoteka.podglad_zapisz_okres(k, p)
    usluga_kartoteka.zapisz_okres(_potwierdzony(k, podglad), p)


def _status(k: Kontekst, wlasciciel: int, wartosc: str) -> None:
    place_osoba.zapisz_status(
        k,
        ZapiszStatus(
            osoba_id=wlasciciel,
            rodzaj=RodzajStatusu.EMERYTURA_RENTA,
            od=date(2026, 1, 1),
            do=None,
            wartosc=wartosc,
            podstawa="Oświadczenie osoby",
        ),
    )


def test_podleganie_bez_statusu_emerytury_to_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _okres_wlasciciela(k, wlasciciel)
    with pytest.raises(Odmowa) as blad:
        usluga_tytul.podleganie(k, wlasciciel, MARZEC)
    assert blad.value.kod == "zus.brak_prawa_do_swiadczenia"


def test_podleganie_wlasciciela_bez_swiadczenia_to_obowiazek(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _okres_wlasciciela(k, wlasciciel)
    _status(k, wlasciciel, "0")
    okna = usluga_tytul.podleganie(k, wlasciciel, MARZEC)
    assert len(okna) == 1
    okno = okna[0]
    assert okno.okres == MARZEC
    assert okno.er_obowiazkowe is True
    assert okno.er_dobrowolne is False
    assert okno.chorobowe is False
    assert okno.wypadkowe is True
    assert okno.kod_tytulu == "0510"
    assert okno.ulga is None
    assert okno.zawieszone is False


def test_podleganie_dzieli_okres_na_miesiace(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _okres_wlasciciela(k, wlasciciel)
    _status(k, wlasciciel, "0")
    okna = usluga_tytul.podleganie(k, wlasciciel, Okres(date(2027, 2, 1), date(2027, 3, 31)))
    assert [okno.okres for okno in okna] == [Okres.miesiac(2027, 2), Okres.miesiac(2027, 3)]


def test_podleganie_renty_bez_rodzaju_to_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _okres_wlasciciela(k, wlasciciel, kod="0512")
    _status(k, wlasciciel, "2")
    with pytest.raises(Odmowa) as blad:
        usluga_tytul.podleganie(k, wlasciciel, MARZEC)
    assert blad.value.kod == "zus.brak_rodzaju_renty"


def test_zapis_renty_zmienia_kod_na_renta_i_nie_psuje_zbiegu(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _okres_wlasciciela(k, wlasciciel, kod="0512")
    _status(k, wlasciciel, "2")
    p = ZapiszRodzajRenty(osoba_id=wlasciciel, od=date(2026, 1, 1), do=date(2030, 12, 31), rodzaj=RodzajRenty.NIEZDOLNOSC)
    podglad = usluga_tytul.podglad_zapisz_rodzaj_renty(k, p)
    assert podglad.id is None
    usluga_tytul.zapisz_rodzaj_renty(_potwierdzony(k, podglad), p)
    assert usluga_zapisy.oswiadczenie_na_dzien(k, "zus.rodzaj_renty", wlasciciel, MARZEC.do) == "niezdolnosc"
    okna = usluga_tytul.podleganie(k, wlasciciel, MARZEC)
    assert okna[0].kod_tytulu == "0512"
    assert okna[0].er_obowiazkowe is True
