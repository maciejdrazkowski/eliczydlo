"""Podatek od zagranicznych jednostek kontrolowanych CIT: przykłady CP-01 do CP-20 i CK-01, CK-02 z kroku N09-2-15.

Oczekiwane wartości są przepisane z przykładów (`N09-cit-2z4.przyklady.md`), bez poprawek. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import usluga_cfc, usluga_cfc_podatek, usluga_rok
from eliczydlo.moduly.cit.dane_cfc import (
    DaneStatusuCfc,
    KwotyPodatkuCfc,
    PanstwoCfc,
    PokazCfc,
    ZapiszCfc,
)
from eliczydlo.moduly.cit.dane_cfc_podatek import (
    DanePodatkuCfc,
    KwotaZLat,
    OdnotujZeznanieCfc,
    ZapiszNieodliczoneCfc,
)
from eliczydlo.moduly.cit.reguly_cfc_podatek import WYBOR_PODATEK_CFC
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_ESTONSKI = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
_NA_DZIEN = date(2026, 12, 31)
PRZEPISY = wczytaj_przepisy()


def _dane(**zmiany: object) -> DanePodatkuCfc:
    # Dane wspólne CP z przykładów: państwo pozostałe, punkt 3, dochód 300 000, udział 0,6, cały rok.
    baza = DanePodatkuCfc(
        panstwo=PanstwoCfc.POZOSTALE,
        punkt=3,
        dochod=Decimal("300000"),
        aktywa_pasywne=Decimal("0"),
        udzial_w_zysku=Decimal("0.6"),
        dni_kontroli=365,
        dni_roku=365,
        liczba_podatnikow=1,
        udzial_wykazany=True,
        udzial_dowiedziony=None,
        dywidenda=Decimal("0"),
        dochod_ze_zbycia=Decimal("0"),
        nieodliczone_z_lat=(),
        podatek_zagraniczny=Decimal("0"),
        podatek_jednostki_zaleznej=Decimal("0"),
        koniec_roku=date(2026, 12, 31),
    )
    return replace(baza, **zmiany)


def _podatek(dane: DanePodatkuCfc, cechy: Cechy = SPOLKA_CIT) -> Obliczenie:
    return policz(WYBOR_PODATEK_CFC, dane, cechy=cechy, na_dzien=_NA_DZIEN, przepisy=PRZEPISY)


def _kwota(obliczenie: Obliczenie, klucz: str) -> Decimal:
    return obliczenie.kwota(klucz).wartosc


# CP-01: dochód 300 000, udział 0,6, podatek zagraniczny 50 000. Podstawa 180 000, podatek 4200, termin 30.09.2027.
def test_cp_01_podstawa_podatek_i_termin() -> None:
    obl = _podatek(_dane(podatek_zagraniczny=Decimal("50000")))
    assert _kwota(obl, "podstawa") == Decimal("180000")
    assert _kwota(obl, "podatek") == Decimal("4200")
    assert obl.termin("cit.cfc_termin_zeznania").dzien == date(2027, 9, 30)


def test_cp_01_ryczalt_ten_sam_wynik_co_cp_01() -> None:
    obl = _podatek(_dane(podatek_zagraniczny=Decimal("50000")), SPOLKA_ESTONSKI)
    assert _kwota(obl, "podatek") == Decimal("4200")


def test_cp_01_jdg_to_odmowa_nie_podatnik() -> None:
    with pytest.raises(Odmowa) as blad:
        _podatek(_dane(), JDG)
    assert blad.value.kod == "cit.nie_podatnik"


# CP-02: dochód 100 000,83, udział 0,6. Podstawa zaokrąglona do złotych: 60 000, podatek 11 400.
def test_cp_02_podstawa_zaokraglona_w_dol() -> None:
    obl = _podatek(_dane(dochod=Decimal("100000.83")))
    assert _kwota(obl, "podstawa") == Decimal("60000")
    assert _kwota(obl, "podatek") == Decimal("11400")


# CP-03: dochód 300 000, udział 0,6, dywidenda 20 000, z lat 10 000 (5 lat). Podatek 28 500.
def test_cp_03_odliczenia_dywidenda_i_kwota_z_5_lat() -> None:
    obl = _podatek(
        _dane(dywidenda=Decimal("20000"), nieodliczone_z_lat=(KwotaZLat(2021, Decimal("10000")),)),
    )
    assert _kwota(obl, "podatek") == Decimal("28500")


# CP-04: punkt 4, aktywa pasywne 1 000 000, udział 1. Dochód 8 % aktywów: 80 000, podatek 15 200.
def test_cp_04_punkt_4_dochod_z_aktywow() -> None:
    obl = _podatek(_dane(punkt=4, aktywa_pasywne=Decimal("1000000"), udzial_w_zysku=Decimal("1")))
    assert _kwota(obl, "podatek") == Decimal("15200")


# CP-04 z zdaniem drugim ust. 6a: dochód 300 000 zł już wszedł do podstawy z pkt 1 do 3 albo 5, więc 8 % nie wchodzi.
# Podstawa to dochód 300 000, podatek 19 % z niego: 57 000.
def test_cp_04_zdanie_drugie_ust_6a_wylacza_8_procent() -> None:
    obl = _podatek(
        _dane(
            punkt=4, aktywa_pasywne=Decimal("1000000"), udzial_w_zysku=Decimal("1"),
            dochod_uwzgledniony_wczesniej=True,
        ),
    )
    assert _kwota(obl, "podstawa") == Decimal("300000")
    assert _kwota(obl, "podatek") == Decimal("57000")


# CP-05: dochód 100 i 150, udział 1. Podatek 19,00 i 28,50 zaokrąglone od 50 groszy: 19 i 29.
@pytest.mark.parametrize(("dochod", "podatek"), [(Decimal("100"), Decimal("19")), (Decimal("150"), Decimal("29"))])
def test_cp_05_podatek_zaokraglony_od_50_groszy(dochod: Decimal, podatek: Decimal) -> None:
    obl = _podatek(_dane(dochod=dochod, udzial_w_zysku=Decimal("1")))
    assert _kwota(obl, "podatek") == podatek


# CP-06: dochód 116,00 i 118,42, udział 1. Podatek 22 i 22.
@pytest.mark.parametrize(("dochod", "podatek"), [(Decimal("116.00"), Decimal("22")), (Decimal("118.42"), Decimal("22"))])
def test_cp_06_podatek_z_podstawy_zaokraglonej(dochod: Decimal, podatek: Decimal) -> None:
    obl = _podatek(_dane(dochod=dochod, udzial_w_zysku=Decimal("1")))
    assert _kwota(obl, "podatek") == podatek


# CP-07: kontrola 73 z 365 dni, dochód 100 000, udział 1. Podstawa 20 000, podatek 3800.
def test_cp_07_udzial_w_dniach_kontroli() -> None:
    obl = _podatek(_dane(dochod=Decimal("100000"), udzial_w_zysku=Decimal("1"), dni_kontroli=73))
    assert _kwota(obl, "podstawa") == Decimal("20000")
    assert _kwota(obl, "podatek") == Decimal("3800")


# CP-08: dochód 100,50, udział 1. Podstawa 101, podatek 19.
def test_cp_08_podstawa_50_groszy_w_gore() -> None:
    obl = _podatek(_dane(dochod=Decimal("100.50"), udzial_w_zysku=Decimal("1")))
    assert _kwota(obl, "podstawa") == Decimal("101")
    assert _kwota(obl, "podatek") == Decimal("19")


# CP-09: dochód -5. Podstawa 0, podatek 0.
def test_cp_09_ujemny_dochod_to_zero() -> None:
    obl = _podatek(_dane(dochod=Decimal("-5"), udzial_w_zysku=Decimal("1")))
    assert _kwota(obl, "podstawa") == Decimal("0")
    assert _kwota(obl, "podatek") == Decimal("0")


# CP-10: dochód 100 000, udział 1, podatek zagraniczny 19 001. Nie mniej niż zero: podatek 0.
def test_cp_10_podatek_zagraniczny_ponad_podatek_to_zero() -> None:
    obl = _podatek(_dane(dochod=Decimal("100000"), udzial_w_zysku=Decimal("1"), podatek_zagraniczny=Decimal("19001")))
    assert _kwota(obl, "podatek") == Decimal("0")


# CP-11: udział 1,01 to odmowa cit.cfc_udzial.
def test_cp_11_udzial_powyzej_1_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _podatek(_dane(udzial_w_zysku=Decimal("1.01")))
    assert blad.value.kod == "cit.cfc_udzial"


# CP-12: dni kontroli 366 z 365 to odmowa cit.cfc_dni.
def test_cp_12_dni_ponad_rok_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _podatek(_dane(dni_kontroli=366))
    assert blad.value.kod == "cit.cfc_dni"


# CP-13: państwo szkodliwe, punkt 1, dochód 300 000, udział 0,10, jeden podatnik. Udział 1 (ust. 8): podatek 57 000.
def test_cp_13_szkodliwe_bez_dowodu_udzial_1() -> None:
    obl = _podatek(_dane(panstwo=PanstwoCfc.SZKODLIWE, punkt=1, udzial_w_zysku=Decimal("0.10")))
    assert _kwota(obl, "podstawa") == Decimal("300000")
    assert _kwota(obl, "podatek") == Decimal("57000")


# CP-14: jak CP-13, dwóch podatników: udział 1/2, podstawa 150 000, podatek 28 500.
def test_cp_14_szkodliwe_dwoch_podatnikow_udzial_polowa() -> None:
    obl = _podatek(_dane(panstwo=PanstwoCfc.SZKODLIWE, punkt=1, udzial_w_zysku=Decimal("0.10"), liczba_podatnikow=2))
    assert _kwota(obl, "podstawa") == Decimal("150000")
    assert _kwota(obl, "podatek") == Decimal("28500")


# CP-15: bez wymiany informacji, punkt 2, udział wykazany 0,6, reszta jak CP-01. Podstawa 180 000, podatek 4200.
def test_cp_15_bez_wymiany_z_wykazanym_udzialem() -> None:
    obl = _podatek(
        _dane(panstwo=PanstwoCfc.BEZ_WYMIANY_INFORMACJI, punkt=2, podatek_zagraniczny=Decimal("50000"), udzial_wykazany=True),
    )
    assert _kwota(obl, "podstawa") == Decimal("180000")
    assert _kwota(obl, "podatek") == Decimal("4200")


# CP-16: bez wymiany, udział niewykazany, 73 dni, jeden podatnik. Cały zysk i cały rok: 57 000 - 50 000 = 7000.
def test_cp_16_bez_wymiany_bez_wykazania_cały_zysk() -> None:
    obl = _podatek(
        _dane(
            panstwo=PanstwoCfc.BEZ_WYMIANY_INFORMACJI, punkt=2, dni_kontroli=73,
            podatek_zagraniczny=Decimal("50000"), udzial_wykazany=False,
        ),
    )
    assert _kwota(obl, "podstawa") == Decimal("300000")
    assert _kwota(obl, "podatek") == Decimal("7000")


# CP-17: jak CP-03, kwota z lat sprzed 6 lat nie odlicza się. 160 000 x 19 % = 30 400.
def test_cp_17_kwota_sprzed_6_lat_nie_odlicza_sie() -> None:
    obl = _podatek(
        _dane(dywidenda=Decimal("20000"), nieodliczone_z_lat=(KwotaZLat(2020, Decimal("10000")),)),
    )
    assert _kwota(obl, "podatek") == Decimal("30400")


# CP-18: jak CP-13, dwóch podatników, udział dowiedziony 0,10. Podstawa 30 000, podatek 5700.
def test_cp_18_szkodliwe_udzial_dowiedziony() -> None:
    obl = _podatek(
        _dane(
            panstwo=PanstwoCfc.SZKODLIWE, punkt=1, liczba_podatnikow=2, udzial_dowiedziony=Decimal("0.10"),
        ),
    )
    assert _kwota(obl, "podstawa") == Decimal("30000")
    assert _kwota(obl, "podatek") == Decimal("5700")


# CP-19: udział dowiedziony 1,01 to odmowa cit.cfc_udzial_dowiedziony.
def test_cp_19_udzial_dowiedziony_powyzej_1_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _podatek(_dane(panstwo=PanstwoCfc.SZKODLIWE, punkt=1, udzial_dowiedziony=Decimal("1.01")))
    assert blad.value.kod == "cit.cfc_udzial_dowiedziony"


# CP-20: liczba podatników 0 to odmowa cit.cfc_podatnicy.
def test_cp_20_zero_podatnikow_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _podatek(_dane(liczba_podatnikow=0))
    assert blad.value.kod == "cit.cfc_podatnicy"


def _oblicz(rok: int = 2026, **zmiany: object) -> Obliczenie:
    # Jednostka z pełnym udziałem: podstawa to dochód, bo udział 1 i cały rok.
    dane = _dane(udzial_w_zysku=Decimal("1"), koniec_roku=date(rok, 12, 31), **zmiany)
    return _podatek(dane)


# Odliczenia: najpierw kwoty z lat ubiegłych od najstarszej, potem dywidenda. Reszta z lat ubiegłych zostaje osobno.
def test_stara_kwota_odliczona_przed_biezacymi_reszta_zostaje_dla_roku_powstania() -> None:
    obl = _oblicz(dochod=Decimal("40000"), dywidenda=Decimal("10000"),
                  nieodliczone_z_lat=(KwotaZLat(2025, Decimal("50000")),))
    assert _kwota(obl, "odliczenie.2025.wziete") == Decimal("40000")
    assert _kwota(obl, "odliczenie.biezace.wziete") == Decimal("0")
    assert _kwota(obl, "nieodliczone.2025") == Decimal("10000")
    assert _kwota(obl, "nieodliczone") == Decimal("10000")
    assert _kwota(obl, "podstawa") == Decimal("0")
    assert _kwota(obl, "podatek") == Decimal("0")


# Dwa kolejne lata: stan po pierwszym roku, czyli reszta z 2025 i nieodliczone z 2026, daje odliczenia w drugim roku.
def test_dwa_kolejne_lata_czesciowe_zuzycie_starej_kwoty() -> None:
    pierwszy = _oblicz(2026, dochod=Decimal("40000"), dywidenda=Decimal("10000"),
                       nieodliczone_z_lat=(KwotaZLat(2025, Decimal("50000")),))
    stan = (
        KwotaZLat(2025, _kwota(pierwszy, "nieodliczone.2025")),
        KwotaZLat(2026, _kwota(pierwszy, "nieodliczone")),
    )
    drugi = _oblicz(2027, dochod=Decimal("15000"), nieodliczone_z_lat=stan)
    # Z 2025 zostało 10 000 i zjada całe 10 000 z dochodu, z 2026 zostaje 5 000 ponad dochód.
    assert _kwota(drugi, "odliczenie.2025.wziete") == Decimal("10000")
    assert _kwota(drugi, "odliczenie.2026.wziete") == Decimal("5000")
    assert _kwota(drugi, "nieodliczone.2026") == Decimal("5000")
    assert _kwota(drugi, "nieodliczone.2025") == Decimal("0")
    assert _kwota(drugi, "podstawa") == Decimal("0")


# Granica: kwota z 2021 odlicza się w 2026 (piąty rok), w 2027 (szósty rok) już nie i nie wchodzi do wyniku.
@pytest.mark.parametrize(
    ("rok", "podstawa", "podatek", "ma_reszte"),
    [
        (2026, Decimal("95000"), Decimal("18050"), True),
        (2027, Decimal("100000"), Decimal("19000"), False),
    ],
)
def test_granica_piatego_i_szostego_roku(rok: int, podstawa: Decimal, podatek: Decimal, ma_reszte: bool) -> None:
    obl = _oblicz(rok, dochod=Decimal("100000"), nieodliczone_z_lat=(KwotaZLat(2021, Decimal("5000")),))
    assert _kwota(obl, "podstawa") == podstawa
    assert _kwota(obl, "podatek") == podatek
    klucze = {kwota.klucz for kwota in obl.kwoty}
    assert ("nieodliczone.2021" in klucze) is ma_reszte


# Usługa: dwie jednostki w roku, wpłaty rodzaju `cit_cfc` przydzielają się w kolejności numeru, nadwyżka osobno.
@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "cfc_podatek.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-cfc-podatek",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=PRZEPISY,
        zegar=Zegar(datetime(2027, 10, 31, 12, 0, tzinfo=WARSZAWA)),
    )
    ksiegi_usluga.otworz_okres(
        kontekst, OtworzOkres("2026", date(2026, 1, 1), date(2026, 12, 31), RodzajOkresu.ZWYKLY, None, None),
    )
    usluga_rok.opisz_rok(
        kontekst,
        OpiszRok(
            rok=date(2026, 6, 1),
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )
    return kontekst


def _status(dochod: Decimal = Decimal("300000")) -> DaneStatusuCfc:
    # Status CP-01: kontrola 0,6, przychody pasywne 40 % przy progu 33 %, niski podatek 50 % przy progu 25 %.
    return DaneStatusuCfc(
        panstwo=PanstwoCfc.POZOSTALE,
        udzial=Decimal("0.60"),
        kontrola_faktyczna=False,
        przychody=Decimal("1000000"),
        przychody_pasywne=Decimal("400000"),
        podatek_zaplacony=Decimal("50000"),
        podatek_polski_hipotetyczny=Decimal("100000"),
        aktywa=Decimal("2000000"),
        aktywa_pasywne=Decimal("0"),
        aktywa_do_proporcji=Decimal("0"),
        dochod=dochod,
        koszty_zatrudnienia=Decimal("0"),
        umorzenie=Decimal("0"),
        przychody_od_niepowiazanych_w_panstwie=Decimal("900000"),
        istotna_dzialalnosc_ue=False,
    )


def _podatek_jednostki(**zmiany: object) -> KwotyPodatkuCfc:
    baza = KwotyPodatkuCfc(
        udzial_w_zysku=Decimal("0.60"),
        dni_kontroli=365,
        dni_roku=365,
        liczba_podatnikow=1,
        udzial_wykazany=True,
        udzial_dowiedziony=None,
        dywidenda=Decimal("0"),
        dochod_ze_zbycia=Decimal("0"),
        podatek_zagraniczny=Decimal("0"),
        podatek_jednostki_zaleznej=Decimal("0"),
    )
    return replace(baza, **zmiany)


def _zapisz_jednostke(
    k: Kontekst, nazwa: str, dochod: Decimal, podatek: KwotyPodatkuCfc | None = None, rok: int = 2026,
) -> int:
    return usluga_cfc.zapisz_cfc(
        k,
        ZapiszCfc(
            nazwa=nazwa,
            kraj="Niemcy",
            rok=Okres(date(rok, 1, 1), date(rok, 12, 31)),
            status=_status(dochod),
            podatek=podatek if podatek is not None else _podatek_jednostki(),
        ),
    ).id


def _wplac(k: Kontekst, kwota: Decimal, dzien: date) -> None:
    with transakcja(k.conn):
        usluga_zapisy.zapisz_wplate(
            k,
            NowaWplata(rodzaj=RodzajWplaty.CIT_CFC, data=dzien, okres="2026-12", kwota=kwota),
        )


def test_dwie_jednostki_wplata_czesciowa_przydzial_w_kolejnosci_numeru(k: Kontekst) -> None:
    # Alfa ma podatek 34 200 (dochód 300 000), Beta 11 400 (dochód 100 000). Wpłata 20 000 idzie cała do Alfy.
    alfa = _zapisz_jednostke(k, "Alfa Sp. z o.o.", Decimal("300000"))
    beta = _zapisz_jednostke(k, "Beta Sp. z o.o.", Decimal("100000"))
    _wplac(k, Decimal("20000"), date(2027, 3, 10))

    wynik = usluga_cfc_podatek.pokaz_podatek_cfc(k, PokazCfc(dzien=date(2026, 6, 1)))

    wiersz_alfy, wiersz_bety = wynik.wiersze
    assert (wiersz_alfy.id, wiersz_alfy.podatek, wiersz_alfy.wplacono, wiersz_alfy.zostalo) == (
        alfa, Decimal("34200"), Decimal("20000"), Decimal("14200"),
    )
    assert (wiersz_bety.id, wiersz_bety.podatek, wiersz_bety.wplacono, wiersz_bety.zostalo) == (
        beta, Decimal("11400"), Decimal("0"), Decimal("11400"),
    )
    assert wynik.nadwyzka == Decimal("0")


def test_dwie_jednostki_nadwyzka_ponad_sume_podatkow_pokazana_osobno(k: Kontekst) -> None:
    _zapisz_jednostke(k, "Alfa Sp. z o.o.", Decimal("300000"))
    _zapisz_jednostke(k, "Beta Sp. z o.o.", Decimal("100000"))
    _wplac(k, Decimal("20000"), date(2027, 3, 10))
    _wplac(k, Decimal("30000"), date(2027, 6, 30))

    wynik = usluga_cfc_podatek.pokaz_podatek_cfc(k, PokazCfc(dzien=date(2026, 6, 1)))

    wiersz_alfy, wiersz_bety = wynik.wiersze
    # Alfa dostaje resztę swojego podatku, Beta cały, a 4 400 zostaje nadwyżką, bo suma podatków to 45 600.
    assert (wiersz_alfy.wplacono, wiersz_alfy.zostalo) == (Decimal("34200"), Decimal("0"))
    assert (wiersz_bety.wplacono, wiersz_bety.zostalo) == (Decimal("11400"), Decimal("0"))
    assert wynik.nadwyzka == Decimal("4400")
    assert any("4400" in uwaga.replace(" ", "").replace("\u00a0", "") for uwaga in wynik.uwagi)


def test_ck_02_zlozono_i_wplacono_daja_dzien_zalatwienia(k: Kontekst) -> None:
    # CK-02: podatek 4200 (jak CP-01), złożono 20.09.2027, wpłata 4200 dnia 28.09.2027: zostało 0, załatwiono 28.09.2027.
    alfa = usluga_cfc.zapisz_cfc(
        k,
        ZapiszCfc(
            nazwa="Alfa Sp. z o.o.",
            kraj="Niemcy",
            rok=Okres(date(2026, 1, 1), date(2026, 12, 31)),
            status=_status(),
            podatek=_podatek_jednostki(podatek_zagraniczny=Decimal("50000")),
        ),
    ).id
    usluga_cfc_podatek.odnotuj_zeznanie_cfc(k, OdnotujZeznanieCfc(cfc_id=alfa, dzien=date(2027, 9, 20), numer=None))
    _wplac(k, Decimal("4200"), date(2027, 9, 28))

    pozycje = usluga_cfc_podatek.zobowiazania_cfc(k, Okres(date(2027, 1, 1), date(2027, 12, 31)))

    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert pozycja.klucz == "cit.cfc"
    assert pozycja.encja == "cfc"
    assert pozycja.encja_id == str(alfa)
    assert pozycja.kwota == Decimal("4200")
    assert pozycja.termin.dzien == date(2027, 9, 30)
    assert pozycja.zostalo == Decimal("0")
    assert pozycja.zalatwiono == date(2027, 9, 28)


def test_zobowiazanie_bez_zlozenia_nie_jest_zalatwione(k: Kontekst) -> None:
    _zapisz_jednostke(k, "Alfa Sp. z o.o.", Decimal("300000"))
    _wplac(k, Decimal("34200"), date(2027, 9, 28))

    pozycje = usluga_cfc_podatek.zobowiazania_cfc(k, Okres(date(2027, 1, 1), date(2027, 12, 31)))

    assert pozycje[0].zostalo == Decimal("0")
    assert pozycje[0].zalatwiono is None


def _rok(rok: int) -> Okres:
    return Okres(date(rok, 1, 1), date(rok, 12, 31))


def _jedyne(obliczenia: tuple[Obliczenie, ...]) -> Obliczenie:
    assert len(obliczenia) == 1
    return obliczenia[0]


def test_ponowne_liczenie_roku_nie_zalezy_od_pozniejszych_zapisow(k: Kontekst) -> None:
    _zapisz_jednostke(
        k, "Alfa Sp. z o.o.", Decimal("40000"), _podatek_jednostki(udzial_w_zysku=Decimal("1"), dywidenda=Decimal("10000")),
    )
    usluga_cfc_podatek.zapisz_nieodliczone(
        k, ZapiszNieodliczoneCfc("Alfa Sp. z o.o.", rok_stanu=2025, rok_powstania=2025, kwota=Decimal("50000")),
    )
    pierwszy = _jedyne(usluga_cfc_podatek.podatek_cfc_roku(k, _rok(2026)))
    assert _kwota(pierwszy, "nieodliczone.2025") == Decimal("10000")
    # Stan po 2026: z 2025 zostało 10 000, a z 2026 nieodliczone 10 000.
    usluga_cfc_podatek.zapisz_nieodliczone(
        k, ZapiszNieodliczoneCfc("Alfa Sp. z o.o.", rok_stanu=2026, rok_powstania=2025, kwota=Decimal("10000")),
    )
    usluga_cfc_podatek.zapisz_nieodliczone(
        k, ZapiszNieodliczoneCfc("Alfa Sp. z o.o.", rok_stanu=2026, rok_powstania=2026, kwota=Decimal("10000")),
    )
    _zapisz_jednostke(
        k, "Alfa Sp. z o.o.", Decimal("15000"), _podatek_jednostki(udzial_w_zysku=Decimal("1")), rok=2027,
    )
    drugi = _jedyne(usluga_cfc_podatek.podatek_cfc_roku(k, _rok(2027)))
    assert _kwota(drugi, "nieodliczone.2026") == Decimal("5000")
    # Zapis stanu po 2027 nie zmienia 2026, bo rok 2026 czyta tylko stan po 2025.
    usluga_cfc_podatek.zapisz_nieodliczone(
        k, ZapiszNieodliczoneCfc("Alfa Sp. z o.o.", rok_stanu=2027, rok_powstania=2026, kwota=Decimal("5000")),
    )
    usluga_cfc_podatek.zapisz_nieodliczone(
        k, ZapiszNieodliczoneCfc("Alfa Sp. z o.o.", rok_stanu=2027, rok_powstania=2027, kwota=Decimal("999")),
    )
    ponownie = _jedyne(usluga_cfc_podatek.podatek_cfc_roku(k, _rok(2026)))
    assert _kwota(ponownie, "nieodliczone.2025") == _kwota(pierwszy, "nieodliczone.2025")
    assert _kwota(ponownie, "nieodliczone") == _kwota(pierwszy, "nieodliczone")
    assert _kwota(ponownie, "podstawa") == Decimal("0")
    assert _kwota(ponownie, "podatek") == Decimal("0")


def test_nazwa_z_dwukropkiem_nie_miesza_kwot_innej_jednostki(k: Kontekst) -> None:
    _zapisz_jednostke(k, "Alfa Sp. z o.o.", Decimal("5000"), _podatek_jednostki(udzial_w_zysku=Decimal("1")))
    _zapisz_jednostke(k, "Beta: Sp. z o.o.", Decimal("40000"), _podatek_jednostki(udzial_w_zysku=Decimal("1")))
    usluga_cfc_podatek.zapisz_nieodliczone(
        k, ZapiszNieodliczoneCfc("Alfa Sp. z o.o.", rok_stanu=2025, rok_powstania=2025, kwota=Decimal("7000")),
    )
    usluga_cfc_podatek.zapisz_nieodliczone(
        k, ZapiszNieodliczoneCfc("Beta: Sp. z o.o.", rok_stanu=2025, rok_powstania=2025, kwota=Decimal("10000")),
    )
    alfa, beta = usluga_cfc_podatek.podatek_cfc_roku(k, _rok(2026))
    # Alfa ma 5 000 dochodu, więc 2 000 zostaje. Beta ma 10 000 z 2025 w całości, a z cudzej kwoty nic nie wchodzi.
    assert _kwota(alfa, "nieodliczone.2025") == Decimal("2000")
    assert _kwota(beta, "odliczenie.2025.wziete") == Decimal("10000")
    assert _kwota(beta, "nieodliczone.2025") == Decimal("0")


def test_rok_powstania_pozniejszy_niz_rok_stanu_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_cfc_podatek.zapisz_nieodliczone(
            k, ZapiszNieodliczoneCfc("Alfa Sp. z o.o.", rok_stanu=2025, rok_powstania=2026, kwota=Decimal("1")),
        )
    assert blad.value.kod == "cit.cfc_rok_powstania"
    assert blad.value.pole == "rok_powstania"


def _status_pkt4(dochod: Decimal = Decimal("300000")) -> DaneStatusuCfc:
    # Dane punktu 4 z CP-04 i z testów pkt 4: przychody pasywne 100 000, aktywa pasywne 1 000 000, do proporcji 1 000 000.
    return replace(
        _status(dochod),
        przychody_pasywne=Decimal("100000"),
        aktywa_pasywne=Decimal("1000000"),
        aktywa_do_proporcji=Decimal("1000000"),
    )


def _zapisz_pkt4(k: Kontekst, nazwa: str, rok: int) -> None:
    wynik = usluga_cfc.zapisz_cfc(
        k,
        ZapiszCfc(
            nazwa=nazwa,
            kraj="Niemcy",
            rok=_rok(rok),
            status=_status_pkt4(),
            podatek=_podatek_jednostki(udzial_w_zysku=Decimal("1")),
        ),
    )
    assert wynik.status.punkt == "pkt 4"


# Zdanie drugie ust. 6a: dwa kolejne lata tej samej jednostki. Rok 2026 liczy dochód z pkt 3, więc 2027 z pkt 4 nie dodaje
# 8 % aktywów. Podstawa to dochód 300 000, podatek 19 % z niego: 57 000.
def test_ust_6a_zdanie_drugie_dwa_kolejne_lata_wylacza_8_procent(k: Kontekst) -> None:
    wczesniej = usluga_cfc.zapisz_cfc(
        k,
        ZapiszCfc(
            nazwa="Alfa Sp. z o.o.",
            kraj="Niemcy",
            rok=_rok(2026),
            status=_status(Decimal("300000")),
            podatek=_podatek_jednostki(udzial_w_zysku=Decimal("1")),
        ),
    )
    assert wczesniej.status.punkt == "pkt 3"
    _zapisz_pkt4(k, "Alfa Sp. z o.o.", 2027)

    obl = _jedyne(usluga_cfc_podatek.podatek_cfc_roku(k, _rok(2027)))

    assert _kwota(obl, "podstawa") == Decimal("300000")
    assert _kwota(obl, "podatek") == Decimal("57000")


# Bez wcześniejszego roku ta sama jednostka liczy 8 % aktywów, jak w CP-04: 80 000, podatek 15 200.
def test_ust_6a_bez_wczesniejszego_roku_liczy_8_procent(k: Kontekst) -> None:
    _zapisz_pkt4(k, "Alfa Sp. z o.o.", 2027)

    obl = _jedyne(usluga_cfc_podatek.podatek_cfc_roku(k, _rok(2027)))

    assert _kwota(obl, "podstawa") == Decimal("80000")
    assert _kwota(obl, "podatek") == Decimal("15200")


# Zmiana nazwy przerywa ciągłość: Beta nie dziedziczy wyjątku po Alfie, więc liczy 8 % aktywów.
def test_ust_6a_zmiana_nazwy_przerywa_ciaglosc(k: Kontekst) -> None:
    wczesniej = usluga_cfc.zapisz_cfc(
        k,
        ZapiszCfc(
            nazwa="Alfa Sp. z o.o.",
            kraj="Niemcy",
            rok=_rok(2026),
            status=_status(Decimal("300000")),
            podatek=_podatek_jednostki(udzial_w_zysku=Decimal("1")),
        ),
    )
    assert wczesniej.status.punkt == "pkt 3"
    _zapisz_pkt4(k, "Beta Sp. z o.o.", 2027)

    obl = _jedyne(usluga_cfc_podatek.podatek_cfc_roku(k, _rok(2027)))

    assert _kwota(obl, "podstawa") == Decimal("80000")
    assert _kwota(obl, "podatek") == Decimal("15200")


def test_ck_01_podatek_zero_zostaje_na_liscie_z_kwota_zero(k: Kontekst) -> None:
    # CK-01: dochód ujemny daje podatek 0, a pozycja zostaje na liście z kwotą 0 i terminem 30.09.2027.
    _zapisz_jednostke(k, "Gamma Sp. z o.o.", Decimal("-5"))

    pozycje = usluga_cfc_podatek.zobowiazania_cfc(k, Okres(date(2027, 1, 1), date(2027, 12, 31)))

    assert len(pozycje) == 1
    assert pozycje[0].kwota == Decimal("0")
    assert pozycje[0].termin.dzien == date(2027, 9, 30)
    assert pozycje[0].zostalo == Decimal("0")
    assert pozycje[0].zalatwiono is None
