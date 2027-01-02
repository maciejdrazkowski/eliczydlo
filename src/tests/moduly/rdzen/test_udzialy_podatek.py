"""Aport i udziały po przekształceniu: wartości z tabel kroku N10-4-7 oraz odmowy i usługa.

Oczekiwane kwoty są przepisane z planu i nie są liczone funkcją testowaną. Cechy domyślne to spółka z o.o. z księgami rachunkowymi, CIT i VAT czynnym.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.rdzen.dane_udzialy_podatek import (
    AportDochodPolecenie,
    AportWyrownaniePolecenie,
    DaneAportu,
    DaneWyrownania,
    DaneZbycia,
    PrzedmiotAportu,
    ZbyciePolecenie,
)
from eliczydlo.moduly.rdzen.operacje_udzialy_podatek import OPERACJE_UDZIALOW
from eliczydlo.moduly.rdzen.reguly_udzialy_podatek import (
    APORT_DOCHOD,
    APORT_WYROWNANIE,
    ZBYCIE_PO_PRZEKSZTALCENIU,
)
from eliczydlo.moduly.rdzen.usluga_udzialy_podatek import aport_dochod, aport_wyrownanie, zbycie_po_przeksztalceniu
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor
from tests.atrapy.kontekst import kontekst_testowy

PRZEPISY = wczytaj()
DZIEN = date(2027, 3, 1)

ZOO = Cechy(forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY)
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)

SRODEK = PrzedmiotAportu.SRODEK_TRWALY
INNY = PrzedmiotAportu.INNY_SKLADNIK
PRZEDSIEBIORSTWO = PrzedmiotAportu.PRZEDSIEBIORSTWO
WIERZYTELNOSC = PrzedmiotAportu.WIERZYTELNOSC_ALBO_UDZIALY


def _aport(
    przedmiot: PrzedmiotAportu,
    wartosc_z_umowy: str | None,
    wartosc_rynkowa: str,
    podstawa_kosztu: str,
    *,
    odpisy: str = "0",
    ksiegi: bool = False,
    ue: bool = False,
    uzasadnienie: bool | None = None,
) -> DaneAportu:
    return DaneAportu(
        przedmiot=przedmiot,
        wartosc_z_umowy=None if wartosc_z_umowy is None else Decimal(wartosc_z_umowy),
        wartosc_rynkowa=Decimal(wartosc_rynkowa),
        podstawa_kosztu=Decimal(podstawa_kosztu),
        odpisy=Decimal(odpisy),
        przejete_wartosci_z_ksiag=ksiegi,
        spolka_opodatkowana_w_ue=ue,
        uzasadnienie_ekonomiczne=uzasadnienie,
    )


def _licz[D](wybor: Wybor[D], dane: D, cechy: Cechy, dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _odmowa[D](wybor: Wybor[D], dane: D, cechy: Cechy, dzien: date) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _licz(wybor, dane, cechy, dzien)
    return blad.value


# Wiersze tabeli aportu, nr 001 do 013 z planu. Odmowy są osobno niżej.
@pytest.mark.parametrize(
    ("dane", "cechy", "dzien", "dochod", "zeznanie"),
    [
        (_aport(SRODEK, "100000", "90000", "80000", odpisy="30000"), ZOO, DZIEN, "50000", "PIT-38"),
        (_aport(INNY, "90000", "100000", "60000"), ZOO, DZIEN, "40000", "PIT-38"),
        (_aport(INNY, None, "20000", "25000"), ZOO, DZIEN, "-5000", "PIT-38"),
        (_aport(PRZEDSIEBIORSTWO, "300000", "300000", "200000", ksiegi=True, ue=True, uzasadnienie=True), ZOO, DZIEN, "0", "brak"),
        (_aport(PRZEDSIEBIORSTWO, "300000", "300000", "200000", ue=True, uzasadnienie=True), ZOO, DZIEN, "100000", "PIT-38"),
        (_aport(PRZEDSIEBIORSTWO, "300000", "300000", "200000", ksiegi=True, uzasadnienie=True), ZOO, DZIEN, "100000", "PIT-38"),
        (_aport(PRZEDSIEBIORSTWO, "300000", "300000", "350000"), ZOO, DZIEN, "0", "PIT-38"),
        (_aport(INNY, "90000", "100000", "60000"), JDG, DZIEN, "40000", "PIT-38"),
        (_aport(INNY, "90000", "100000", "60000"), ZOO, date(2026, 4, 1), "40000", "PIT-38"),
        (
            _aport(PRZEDSIEBIORSTWO, "300000", "300000", "200000", ksiegi=True, ue=True, uzasadnienie=False),
            ZOO,
            DZIEN,
            "100000",
            "PIT-38",
        ),
    ],
    ids=["001", "002", "003", "004", "005", "006", "007", "010", "011", "013"],
)
def test_aport_dochod_wartosci_z_tabeli(
    dane: DaneAportu, cechy: Cechy, dzien: date, dochod: str, zeznanie: str
) -> None:
    ob = _licz(APORT_DOCHOD, dane, cechy, dzien)
    assert ob.kwota("dochod").wartosc == Decimal(dochod)
    assert ob.ustalenie("zeznanie").wartosc == zeznanie


def test_aport_zwolniony_przedsiebiorstwo_zwalnia_z_pit() -> None:
    dane = _aport(PRZEDSIEBIORSTWO, "300000", "300000", "200000", ksiegi=True, ue=True, uzasadnienie=True)
    ob = _licz(APORT_DOCHOD, dane, ZOO, DZIEN)
    assert ob.ustalenie("zwolnienie").wartosc is True


@pytest.mark.parametrize(
    ("dane", "cechy", "dzien", "kod", "pole"),
    [
        (_aport(WIERZYTELNOSC, "100000", "90000", "80000"), ZOO, DZIEN, "rdzen.aport_nieobslugiwany", "przedmiot"),
        (_aport(SRODEK, None, "10000", "10000", odpisy="10001"), ZOO, DZIEN, "rdzen.aport_odpisy_za_duze", "odpisy"),
        (
            _aport(PRZEDSIEBIORSTWO, "300000", "300000", "200000", ksiegi=True, ue=True),
            ZOO,
            DZIEN,
            "rdzen.aport_brak_uzasadnienia",
            "uzasadnienie_ekonomiczne",
        ),
    ],
    ids=["008", "009", "012"],
)
def test_aport_dochod_odmowy(
    dane: DaneAportu, cechy: Cechy, dzien: date, kod: str, pole: str
) -> None:
    blad = _odmowa(APORT_DOCHOD, dane, cechy, dzien)
    assert (blad.kod, blad.pole) == (kod, pole)


def test_aport_wartosci_niematerialnej_i_prawnej_liczy_sie_jak_srodek_trwaly() -> None:
    # Licencja: wartość początkowa 100 000 zł, odpisy 60 000 zł, wartość w umowie i rynkowa po 150 000 zł.
    # Ręcznie: przychód 150 000 (art. 17 ust. 1 pkt 9), koszt 100 000 minus 60 000, czyli 40 000 (art. 22 ust. 1e pkt 1), dochód 110 000.
    dane = _aport(SRODEK, "150000", "150000", "100000", odpisy="60000")
    ob = _licz(APORT_DOCHOD, dane, JDG, DZIEN)
    assert ob.kwota("dochod").wartosc == Decimal("110000")
    assert ob.ustalenie("zeznanie").wartosc == "PIT-38"


def test_aport_innego_skladnika_z_odpisami_odmawia_zamiast_je_pomijac() -> None:
    blad = _odmowa(APORT_DOCHOD, _aport(INNY, "150000", "150000", "100000", odpisy="60000"), JDG, DZIEN)
    assert (blad.kod, blad.pole) == ("rdzen.aport_odpisy_przy_innym", "odpisy")


def test_aport_dochod_przed_poczatkiem_przepisu_odmawia() -> None:
    blad = _odmowa(APORT_DOCHOD, _aport(INNY, "90000", "100000", "60000"), ZOO, date(2026, 3, 31))
    assert blad.kod == "przepisy.brak_reguly"


@pytest.mark.parametrize(
    ("wartosc_zbywcza", "dzien", "zawyzony", "brakuje"),
    [
        ("50001", DZIEN, False, "0"),
        ("50000", DZIEN, False, "0"),
        ("30000", DZIEN, True, "20000"),
        ("49999", DZIEN, True, "1"),
        ("30000", date(2025, 1, 2), True, "20000"),
    ],
    ids=["001", "002", "003", "004", "006"],
)
def test_aport_wyrownanie_wartosci_z_tabeli(
    wartosc_zbywcza: str, dzien: date, zawyzony: bool, brakuje: str
) -> None:
    dane = DaneWyrownania(wartosc_wkladu=Decimal("50000"), wartosc_zbywcza=Decimal(wartosc_zbywcza))
    ob = _licz(APORT_WYROWNANIE, dane, ZOO, dzien)
    assert ob.ustalenie("zawyzony").wartosc is zawyzony
    assert ob.kwota("brakuje").wartosc == Decimal(brakuje)


def test_aport_wyrownanie_w_jdg_odmawia_tylko_spolka() -> None:
    dane = DaneWyrownania(wartosc_wkladu=Decimal("50000"), wartosc_zbywcza=Decimal("30000"))
    blad = _odmowa(APORT_WYROWNANIE, dane, JDG, DZIEN)
    assert blad.kod == "rdzen.aport_tylko_spolka"


@pytest.mark.parametrize(
    ("dane", "cechy", "dzien", "dochod", "koszt"),
    [
        (DaneZbycia(Decimal("70000"), Decimal("120000"), Decimal("100000"), 40, 100), ZOO, DZIEN, "30000", "40000"),
        (DaneZbycia(Decimal("70000"), Decimal("80000"), Decimal("100000"), 100, 100), ZOO, DZIEN, "-10000", "80000"),
        (DaneZbycia(Decimal("70000"), Decimal("120000"), Decimal("100000"), 40, 100), SPOLKA_CYWILNA, DZIEN, "30000", "40000"),
        (DaneZbycia(Decimal("70000"), Decimal("120000"), Decimal("100000"), 40, 100), ZOO, date(2026, 4, 1), "30000", "40000"),
        (DaneZbycia(Decimal("100000"), Decimal("100000"), Decimal("100000"), 99, 100), ZOO, DZIEN, "1000", "99000"),
    ],
    ids=["001", "002", "004", "005", "006"],
)
def test_zbycie_wartosci_z_tabeli(
    dane: DaneZbycia, cechy: Cechy, dzien: date, dochod: str, koszt: str
) -> None:
    ob = _licz(ZBYCIE_PO_PRZEKSZTALCENIU, dane, cechy, dzien)
    assert ob.kwota("dochod").wartosc == Decimal(dochod)
    assert ob.kwota("koszt").wartosc == Decimal(koszt)
    assert ob.ustalenie("zeznanie").wartosc == "PIT-38"


def test_zbycie_za_duzo_udzialow_odmawia() -> None:
    dane = DaneZbycia(Decimal("70000"), Decimal("120000"), Decimal("100000"), 101, 100)
    blad = _odmowa(ZBYCIE_PO_PRZEKSZTALCENIU, dane, ZOO, DZIEN)
    assert (blad.kod, blad.pole) == ("rdzen.zbycie_za_duzo", "udzialy_zbywane")


@pytest.fixture
def kontekst() -> Iterator[Kontekst]:
    conn = sqlite3.connect(":memory:")
    try:
        yield kontekst_testowy(conn)
    finally:
        conn.close()


def test_usluga_aportu_liczy_dochod_i_zdanie(kontekst: Kontekst) -> None:
    polecenie = AportDochodPolecenie(
        przedmiot=SRODEK,
        wartosc_z_umowy=Decimal("100000.00"),
        wartosc_rynkowa=Decimal("90000.00"),
        podstawa_kosztu=Decimal("80000.00"),
        odpisy=Decimal("30000.00"),
        przejete_wartosci_z_ksiag=False,
        spolka_opodatkowana_w_ue=False,
        uzasadnienie_ekonomiczne=None,
        dzien=DZIEN,
    )
    wynik = aport_dochod(kontekst, polecenie)
    assert wynik.obliczenie.kwota("dochod").wartosc == Decimal("50000")
    assert wynik.zdanie.startswith("Dochód z wkładu: ")


@pytest.mark.parametrize("kwota", ["-1.00", "10.001"], ids=["ujemna", "ulamek_grosza"])
def test_usluga_odrzuca_kwote_ujemna_albo_z_ulamkiem_grosza(kontekst: Kontekst, kwota: str) -> None:
    polecenie = AportDochodPolecenie(
        przedmiot=SRODEK,
        wartosc_z_umowy=None,
        wartosc_rynkowa=Decimal(kwota),
        podstawa_kosztu=Decimal("80000.00"),
        odpisy=Decimal("0.00"),
        przejete_wartosci_z_ksiag=False,
        spolka_opodatkowana_w_ue=False,
        uzasadnienie_ekonomiczne=None,
        dzien=DZIEN,
    )
    with pytest.raises(Odmowa) as blad:
        aport_dochod(kontekst, polecenie)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.udzialy_kwota", "wartosc_rynkowa")


@pytest.mark.parametrize(
    ("zbywane", "razem", "pole"),
    [(0, 100, "udzialy_zbywane"), (40, 0, "udzialy_razem")],
    ids=["zbywane_zero", "razem_zero"],
)
def test_usluga_zbycia_odrzuca_zerowa_liczbe_udzialow(
    kontekst: Kontekst, zbywane: int, razem: int, pole: str
) -> None:
    polecenie = ZbyciePolecenie(
        przychod=Decimal("70000.00"),
        wartosc_podatkowa_majatku=Decimal("120000.00"),
        wartosc_z_objecia=Decimal("100000.00"),
        udzialy_zbywane=zbywane,
        udzialy_razem=razem,
        dzien=DZIEN,
    )
    with pytest.raises(Odmowa) as blad:
        zbycie_po_przeksztalceniu(kontekst, polecenie)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.udzialy_liczba", pole)


def test_usluga_wyrownania_liczy_brakujaca_wartosc_w_spolce(kontekst: Kontekst) -> None:
    firma = Firma(
        id="spolka-testowa",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=ZOO),),
    )
    polecenie = AportWyrownaniePolecenie(
        wartosc_wkladu=Decimal("50000.00"),
        wartosc_zbywcza=Decimal("30000.00"),
        dzien=DZIEN,
    )
    wynik = aport_wyrownanie(replace(kontekst, firma=firma), polecenie)
    assert wynik.obliczenie.kwota("brakuje").wartosc == Decimal("20000")
    assert wynik.zdanie.startswith("Wkład jest wyższy o ")


def test_operacje_udzialow_sa_odczytem() -> None:
    assert {operacja.klucz for operacja in OPERACJE_UDZIALOW} == {
        "rdzen.aport_dochod",
        "rdzen.aport_wyrownanie",
        "rdzen.zbycie_po_przeksztalceniu",
    }
    assert all(operacja.skutek is Skutek.ODCZYT for operacja in OPERACJE_UDZIALOW)
