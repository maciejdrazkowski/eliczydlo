"""Zagraniczne jednostki kontrolowane CIT: przykłady CF-01 do CF-16, CR-01, CR-02, CZ-01, CZ-02 z kroku N09-2-9
oraz ust. 10 i 13 przy rejestrze.

Oczekiwane wartości są przepisane z przykładów (`N09-cit-2z4.przyklady.md`), bez poprawek.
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

from eliczydlo.moduly.cit import usluga_cfc as usluga
from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_cfc import (
    CofnijCfc,
    DaneStatusuCfc,
    KwotyPodatkuCfc,
    PanstwoCfc,
    PokazCfc,
    ZapiszCfc,
)
from eliczydlo.moduly.cit.reguly_cfc import WYBOR_CFC
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.moduly.cit.dane_cfc import ZapisanyCfc
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_ESTONSKI = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
_NA_DZIEN = date(2026, 12, 31)
PRZEPISY = wczytaj_przepisy()


def _dane(**zmiany: object) -> DaneStatusuCfc:
    # Dane wspólne CW z przykładów N09-2-9: państwo pozostałe, udział 0,60, przychody 1 000 000.
    baza = DaneStatusuCfc(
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
        dochod=Decimal("300000"),
        koszty_zatrudnienia=Decimal("0"),
        umorzenie=Decimal("0"),
        przychody_od_niepowiazanych_w_panstwie=Decimal("900000"),
        istotna_dzialalnosc_ue=False,
    )
    return replace(baza, **zmiany)


def _status(dane: DaneStatusuCfc, cechy: Cechy = SPOLKA_CIT) -> Obliczenie:
    return policz(WYBOR_CFC, dane, cechy=cechy, na_dzien=_NA_DZIEN, przepisy=PRZEPISY)


def _jest(dane: DaneStatusuCfc) -> bool:
    wartosc = _status(dane).ustalenie("jest_cfc").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _punkt(dane: DaneStatusuCfc) -> object:
    return _status(dane).ustalenie("punkt").wartosc


# CF-01: kontrola 0,6 > 0,5, pasywne 40 % przy progu 33 %, niski podatek 50 % przy progu 25 %.
def test_cf_01_cw_jest_cfc_pkt_3() -> None:
    assert _jest(_dane()) is True
    assert _punkt(_dane()) == "pkt 3"


# CF-02: kontrola liczy się przy udziale większym niż 50 %, nie przy równym.
@pytest.mark.parametrize(
    ("udzial", "oczekiwana"),
    [
        pytest.param("0.50", False, id="CF-02a"),
        pytest.param("0.51", True, id="CF-02b"),
        pytest.param("0.49", False, id="CF-02c"),
    ],
)
def test_cf_02_kontrola_wiekszy_niz_50_procent(udzial: str, oczekiwana: bool) -> None:
    assert _jest(_dane(udzial=Decimal(udzial))) is oczekiwana


# CF-03: kontrola faktyczna wystarcza przy małym udziale.
def test_cf_03_kontrola_faktyczna_przy_malym_udziale() -> None:
    assert _jest(_dane(udzial=Decimal("0.10"), kontrola_faktyczna=True)) is True


# CF-04: przychody pasywne na progu 33 % liczą się jako spełnione, pod progiem nie.
@pytest.mark.parametrize(
    ("pasywne", "oczekiwana"),
    [
        pytest.param("330000", True, id="CF-04a"),
        pytest.param("329999", False, id="CF-04b"),
        pytest.param("330001", True, id="CF-04c"),
    ],
)
def test_cf_04_przychody_pasywne_na_progu_33_procent(pasywne: str, oczekiwana: bool) -> None:
    assert _jest(_dane(przychody_pasywne=Decimal(pasywne))) is oczekiwana


# CF-05: niski podatek, różnica równa 25 % hipotetycznego jest spełniona.
@pytest.mark.parametrize(
    ("zaplacony", "oczekiwana"),
    [
        pytest.param("75000", True, id="CF-05a"),
        pytest.param("75001", False, id="CF-05b"),
        pytest.param("74999", True, id="CF-05c"),
    ],
)
def test_cf_05_niski_podatek_na_progu_25_procent(zaplacony: str, oczekiwana: bool) -> None:
    assert _jest(_dane(podatek_zaplacony=Decimal(zaplacony))) is oczekiwana


# Dane do pkt 4: przychody pasywne 100 000, aktywa pasywne 1 000 000, aktywa do proporcji 1 000 000.
def _dane_pkt4(**zmiany: object) -> DaneStatusuCfc:
    baza: dict[str, object] = {
        "przychody_pasywne": Decimal("100000"),
        "aktywa_pasywne": Decimal("1000000"),
        "aktywa_do_proporcji": Decimal("1000000"),
    }
    return _dane(**(baza | zmiany))


# CF-06: przychody pasywne 100 000 poniżej 30 % aktywów pasywnych 1 000 000, aktywa do proporcji 50 %.
def test_cf_06_pkt_4() -> None:
    assert _jest(_dane_pkt4()) is True
    assert _punkt(_dane_pkt4()) == "pkt 4"


# CF-07: aktywa do proporcji poniżej 50 % aktywów.
def test_cf_07_aktywa_do_proporcji_ponizej_50_procent() -> None:
    assert _jest(_dane_pkt4(aktywa_do_proporcji=Decimal("999999"))) is False


# CF-08: przychody pasywne na progu 30 % nie są już mniejsze; poniżej są.
@pytest.mark.parametrize(
    ("pasywne", "oczekiwana"),
    [
        pytest.param("300000", False, id="CF-08a"),
        pytest.param("299999", True, id="CF-08b"),
    ],
)
def test_cf_08_przychody_pasywne_mniejsze_niz_30_procent(pasywne: str, oczekiwana: bool) -> None:
    assert _jest(_dane_pkt4(przychody_pasywne=Decimal(pasywne))) is oczekiwana


# Dane do pkt 5: pasywne 100 000, dochód 400 001 (wzór 20 % z 2 000 000), niepowiązani 749 999 z 1 000 000.
def _dane_pkt5(**zmiany: object) -> DaneStatusuCfc:
    baza: dict[str, object] = {
        "przychody_pasywne": Decimal("100000"),
        "dochod": Decimal("400001"),
        "przychody_od_niepowiazanych_w_panstwie": Decimal("749999"),
    }
    return _dane(**(baza | zmiany))


# CF-09: dochód ponad wzór i mniej niż 75 % przychodów od niepowiązanych.
def test_cf_09_pkt_5() -> None:
    assert _jest(_dane_pkt5()) is True
    assert _punkt(_dane_pkt5()) == "pkt 5"


# CF-10: dochód równy wzorowi nie jest większy.
def test_cf_10_dochod_rowny_wzorowi_nie_jest_wiekszy() -> None:
    assert _jest(_dane_pkt5(dochod=Decimal("400000"))) is False


# CF-11: niepowiązani równi 75 % przychodów nie są mniejsi.
def test_cf_11_niepowiazani_rowni_75_procent() -> None:
    assert _jest(_dane_pkt5(przychody_od_niepowiazanych_w_panstwie=Decimal("750000"))) is False


# CF-12: państwo o szkodliwej konkurencji podatkowej jest CFC bez względu na udział.
def test_cf_12_szkodliwe_panstwo_pkt_1() -> None:
    dane = _dane(panstwo=PanstwoCfc.SZKODLIWE, udzial=Decimal("0.10"))
    assert _jest(dane) is True
    assert _punkt(dane) == "pkt 1"


# CF-13: państwo bez wymiany informacji liczy się, gdy spełnione są warunki pkt 3 (ust. 10).
def test_cf_13_bez_wymiany_informacji_z_warunkami_pkt_3() -> None:
    dane = _dane(panstwo=PanstwoCfc.BEZ_WYMIANY_INFORMACJI)
    assert _jest(dane) is True
    assert _punkt(dane) == "pkt 2"


def test_cf_13_bez_wymiany_informacji_bez_warunkow_pkt_3() -> None:
    dane = _dane(panstwo=PanstwoCfc.BEZ_WYMIANY_INFORMACJI, przychody_pasywne=Decimal("100000"))
    assert _jest(dane) is False


# CF-14: istotna działalność gospodarcza w UE wyłącza przepisy ust. 1 (ust. 16).
def test_cf_14_dzialalnosc_w_ue_wylacza_cfc() -> None:
    dane = _dane(istotna_dzialalnosc_ue=True)
    assert _jest(dane) is False
    assert _punkt(dane) == "ust. 16"


# CF-15: bez przychodów nie da się policzyć udziałów.
def test_cf_15_zero_przychodow_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _status(_dane(przychody=Decimal("0")))
    assert blad.value.kod == "cit.cfc_przychody_zero"
    assert blad.value.pole == "przychody"


# CF-16: udział ponad 1 to odmowa, bo udział to ułamek.
def test_cf_16_udzial_powyzej_1_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _status(_dane(udzial=Decimal("1.01")))
    assert blad.value.kod == "cit.cfc_udzial"
    assert blad.value.pole == "udzial"


# Ryczałt z przykładów CF-01-90: spółka na estońskim CIT dostaje ten sam wynik co przy zwykłym CIT.
def test_cf_01_90_estonski_cit_jak_cf_01() -> None:
    wynik = _status(_dane(), cechy=SPOLKA_ESTONSKI)
    assert wynik.ustalenie("jest_cfc").wartosc is True
    assert wynik.ustalenie("punkt").wartosc == "pkt 3"


# Ust. 10 i 13: przy niespełnionym pkt 3 państwo bez wymiany informacji nie jest CFC, ale rejestr zostaje.
def test_ust_10_i_13_rejestr_zostaje_gdy_pkt_2_nie_spelniony() -> None:
    dane = _dane(panstwo=PanstwoCfc.BEZ_WYMIANY_INFORMACJI, przychody_pasywne=Decimal("100000"))
    wynik = _status(dane)
    assert wynik.ustalenie("jest_cfc").wartosc is False
    assert wynik.ustalenie("rejestr_wymagany").wartosc is True


# Ust. 13 zdanie pierwsze: kontrola przy zwykłym państwie wymaga rejestru, bez kontroli nie.
def test_ust_13_rejestr_przy_kontroli() -> None:
    assert _status(_dane()).ustalenie("rejestr_wymagany").wartosc is True
    assert _status(_dane(udzial=Decimal("0.10"))).ustalenie("rejestr_wymagany").wartosc is False


# Ust. 16 i 13 zdanie drugie: w UE rejestr obejmuje tylko jednostki spełniające pkt 3.
def test_ust_16_i_13_w_ue_rejestr_tylko_dla_pkt_3() -> None:
    assert _status(_dane(istotna_dzialalnosc_ue=True)).ustalenie("rejestr_wymagany").wartosc is True
    dane_bez_pkt_3 = _dane(istotna_dzialalnosc_ue=True, przychody_pasywne=Decimal("100000"))
    assert _status(dane_bez_pkt_3).ustalenie("rejestr_wymagany").wartosc is False


# Baza i usługa: migracje programu, jedna spółka z rokiem 2026 i odpowiedziami o roku.
@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "cfc.sqlite")
    yield polaczenie
    polaczenie.close()


def _otworz(k: Kontekst, nazwa: str, od: date, do: date) -> None:
    ksiegi_usluga.otworz_okres(k, OtworzOkres(nazwa, od, do, RodzajOkresu.ZWYKLY, None, None))


def _opisz(k: Kontekst, rok: date) -> None:
    usluga_rok.opisz_rok(
        k,
        OpiszRok(
            rok=rok,
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-cfc",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=PRZEPISY,
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )
    _otworz(kontekst, "2026", date(2026, 1, 1), date(2026, 12, 31))
    _opisz(kontekst, date(2026, 6, 1))
    return kontekst


def _podatek(**zmiany: object) -> KwotyPodatkuCfc:
    baza = KwotyPodatkuCfc(
        udzial_w_zysku=Decimal("0.60"),
        dni_kontroli=365,
        dni_roku=365,
        liczba_podatnikow=2,
        udzial_wykazany=True,
        udzial_dowiedziony=None,
        dywidenda=Decimal("0"),
        dochod_ze_zbycia=Decimal("0"),
        podatek_zagraniczny=Decimal("0"),
        podatek_jednostki_zaleznej=Decimal("0"),
    )
    return replace(baza, **zmiany)


def _zapisz(
    k: Kontekst, *, status: DaneStatusuCfc | None = None, podatek: KwotyPodatkuCfc | None = None
) -> ZapisanyCfc:
    return usluga.zapisz_cfc(
        k,
        ZapiszCfc(
            nazwa="Alfa Sp. z o.o.",
            kraj="Niemcy",
            rok=Okres(date(2026, 1, 1), date(2026, 12, 31)),
            status=status if status is not None else _dane(),
            podatek=podatek if podatek is not None else _podatek(),
        ),
    )


# Usługa: zapis zostaje w bazie, pokazuje się w roku, a cofnięcie zdejmuje go z listy.
def test_usluga_zapis_pokaz_i_cofniecie(k: Kontekst) -> None:
    zapisana = _zapisz(k)
    assert zapisana.status.jest_cfc is True
    assert zapisana.status.punkt == "pkt 3"
    assert zapisana.status.rejestr_wymagany is True

    lista = usluga.pokaz_cfc(k, PokazCfc(dzien=date(2026, 6, 1)))
    assert [w.id for w in lista.wiersze] == [zapisana.id]
    assert lista.wiersze[0].wynik == "Kontrolowana, pkt 3, rejestr wymagany"

    usluga.cofnij_cfc(k, CofnijCfc(cfc_id=zapisana.id, powod="pomyłka w danych"))
    assert usluga.jednostki_cfc(k, Okres(date(2026, 1, 1), date(2026, 12, 31))) == ()


def test_usluga_cofniecie_cofnietej_to_odmowa(k: Kontekst) -> None:
    zapisana = _zapisz(k)
    usluga.cofnij_cfc(k, CofnijCfc(cfc_id=zapisana.id, powod="pomyłka"))
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_cfc(k, CofnijCfc(cfc_id=zapisana.id, powod="drugi raz"))
    assert blad.value.kod == "cit.cfc_nieznana"


def test_usluga_cofniecie_bez_powodu_to_odmowa(k: Kontekst) -> None:
    zapisana = _zapisz(k)
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_cfc(k, CofnijCfc(cfc_id=zapisana.id, powod="  "))
    assert blad.value.kod == "cit.cfc_bez_powodu"


# CZ-01: więcej dni kontroli niż dni roku to odmowa usługi.
def test_cz_01_dni_kontroli_ponad_dni_roku(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, podatek=_podatek(dni_kontroli=366, dni_roku=365))
    assert blad.value.kod == "cit.cfc_dni"
    assert blad.value.pole == "dni_kontroli"


# CZ-02: liczba polskich podatników musi być co najmniej 1.
def test_cz_02_zero_podatnikow_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, podatek=_podatek(liczba_podatnikow=0))
    assert blad.value.kod == "cit.cfc_podatnicy"
    assert blad.value.pole == "liczba_podatnikow"


# CR-01: żądanie w poniedziałek 4.01.2027, 7 dni to 11.01.2027, poniedziałek.
def test_cr_01_termin_rejestrow_z_poniedzialku(k: Kontekst) -> None:
    assert usluga.termin_rejestrow(k, date(2027, 1, 4)).dzien == date(2027, 1, 11)


# CR-02: żądanie w sobotę 2.01.2027, 9.01.2027 to sobota, przesuwa się na poniedziałek 11.01.2027.
def test_cr_02_termin_rejestrow_przesuniety_z_soboty(k: Kontekst) -> None:
    assert usluga.termin_rejestrow(k, date(2027, 1, 2)).dzien == date(2027, 1, 11)
