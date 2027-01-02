"""Okres rozliczeniowy VAT, limit spółki i ostrzeżenie o limicie z przykładów N04-2-4 (M, Q, R, L).

Oczekiwane wartości są przepisane z przykładów i nie są liczone funkcją testowaną. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_kurs
from eliczydlo.moduly.rdzen.baza import wstaw_podmiot
from eliczydlo.moduly.rdzen.dane_kurs import WpiszKurs
from eliczydlo.moduly.vat import usluga_kasowa, usluga_okres
from eliczydlo.moduly.vat.dane import RodzajMalego, ZapiszSprzedazBrutto
from eliczydlo.moduly.vat.dane_okres import (
    DaneLimituSpolki,
    DaneOkresu,
    DaneOstrzezenia,
    DanePowrotu,
    Droga,
    MiesiacZal15,
    OkresRozliczenia,
    ZapiszZal15Brak,
    ZapiszZawiadomienie,
)
from eliczydlo.moduly.vat.reguly_okres import (
    WYBOR_LIMIT_SPOLKI,
    WYBOR_OKRES,
    WYBOR_OSTRZEZENIE,
    WYBOR_POWROT,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

CZYNNY_JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
ZWOLNIONY_JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
JDG_LINIOWY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
CIT_ESTONSKI = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)

Q3_2026 = Okres.kwartal(2026, 3)
Q4_2026 = Okres.kwartal(2026, 4)
Q1_2027 = Okres.kwartal(2027, 1)
Q2_2027 = Okres.kwartal(2027, 2)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _miesiac(rok: int, miesiac: int, o: int = 0) -> Okres:
    rok_przesuniety, miesiac_0 = divmod(rok * 12 + (miesiac - 1) + o, 12)
    return Okres.miesiac(rok_przesuniety, miesiac_0 + 1)


def _zal15(kwartal: Okres, zmiany: dict[tuple[int, int], Decimal] | None = None) -> tuple[MiesiacZal15, ...]:
    # Dwanaście miesięcy sprzed kwartału i jego trzy miesiące, domyślnie bez sprzedaży.
    zmiany = zmiany or {}
    miesiace = [_miesiac(kwartal.od.year, kwartal.od.month, o) for o in range(-12, 3)]
    return tuple(
        MiesiacZal15(miesiac=miesiac, netto=zmiany.get((miesiac.od.year, miesiac.od.month), Decimal(0)))
        for miesiac in miesiace
    )


def _dane(kwartal: Okres, **zmiany: object) -> DaneOkresu:
    bazowe = DaneOkresu(
        kwartal=kwartal,
        droga=Droga.ZAWIADOMIENIE,
        zawiadomienie=None,
        pierwszy_kwartal=False,
        maly_podatnik=True,
        spolka_w_limicie=False,
        rejestracja=date(2020, 1, 1),
        zal15=_zal15(kwartal),
        importy_33a=(),
        naruszenia=(),
        utrata_prawa=None,
    )
    return replace(bazowe, **zmiany)


def _okres(dane: DaneOkresu, przepisy: ZbiorPrzepisow) -> Obliczenie:
    return policz(WYBOR_OKRES, dane, cechy=CZYNNY_JDG, na_dzien=dane.kwartal.do, przepisy=przepisy)


def _rodzaj(obliczenie: Obliczenie) -> tuple[str, str]:
    return str(obliczenie.ustalenie("okres").wartosc), str(obliczenie.ustalenie("powod").wartosc)


# M-01 do M-04: limit spółki na ryczałcie, kurs 4,2586 i sprzedaż w złotych.
@pytest.mark.parametrize(
    ("sprzedaz", "w_limicie"),
    [
        (Decimal("17033999"), True),
        (Decimal("17034000"), True),
        (Decimal("17034001"), False),
        (Decimal("0"), True),
    ],
)
def test_limit_spolki_na_dzien_kursu(przepisy: ZbiorPrzepisow, sprzedaz: Decimal, w_limicie: bool) -> None:
    obliczenie = policz(
        WYBOR_LIMIT_SPOLKI,
        DaneLimituSpolki(sprzedaz_brutto=sprzedaz, kurs_euro=Decimal("4.2586")),
        cechy=CIT_ESTONSKI,
        na_dzien=date(2026, 1, 1),
        przepisy=przepisy,
    )
    assert obliczenie.kwota("limit_zl").wartosc == Decimal("17034000")
    assert obliczenie.ustalenie("w_limicie").wartosc is w_limicie


def test_limit_spolki_nie_dotyczy_jdg(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_LIMIT_SPOLKI,
            DaneLimituSpolki(sprzedaz_brutto=Decimal("1"), kurs_euro=Decimal("4.2586")),
            cechy=JDG_LINIOWY,
            na_dzien=date(2026, 1, 1),
            przepisy=przepisy,
        )
    assert blad.value.kod == "vat.limit_spolki_nie_dotyczy"


def test_limit_spolki_brak_sprzedazy_i_kursu(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as brak_sprzedazy:
        policz(
            WYBOR_LIMIT_SPOLKI,
            DaneLimituSpolki(sprzedaz_brutto=None, kurs_euro=None),
            cechy=CIT_ESTONSKI,
            na_dzien=date(2026, 1, 1),
            przepisy=przepisy,
        )
    assert brak_sprzedazy.value.kod == "vat.sprzedaz_nieznana"
    with pytest.raises(Odmowa) as brak_kursu:
        policz(
            WYBOR_LIMIT_SPOLKI,
            DaneLimituSpolki(sprzedaz_brutto=Decimal("1"), kurs_euro=None),
            cechy=CIT_ESTONSKI,
            na_dzien=date(2026, 1, 1),
            przepisy=przepisy,
        )
    assert brak_kursu.value.kod == "vat.kurs_nieznany"


# Q-01: zawiadomienie za Q4 2026, termin 25.11.2026.
@pytest.mark.parametrize(
    ("zawiadomienie", "rodzaj", "powod"),
    [
        (date(2026, 11, 24), "KWARTAL", "zawiadomienie"),
        (date(2026, 11, 25), "KWARTAL", "zawiadomienie"),
        (date(2026, 11, 26), "MIESIAC", "po_terminie"),
    ],
)
def test_zawiadomienie_przed_i_po_terminie(
    przepisy: ZbiorPrzepisow, zawiadomienie: date, rodzaj: str, powod: str
) -> None:
    wynik = _okres(_dane(Q4_2026, zawiadomienie=zawiadomienie, pierwszy_kwartal=True), przepisy)
    assert _rodzaj(wynik) == (rodzaj, powod)



# Q-02: metoda kasowa, mały podatnik, bez zawiadomienia.
def test_metoda_kasowa_daje_kwartal_bez_zawiadomienia(przepisy: ZbiorPrzepisow) -> None:
    wynik = _okres(_dane(Q4_2026, droga=Droga.KASOWA, maly_podatnik=True), przepisy)
    assert _rodzaj(wynik) == ("KWARTAL", "metoda_kasowa")


# Q-03: droga pusta, firma wybrała miesiące.
def test_brak_wyboru_daje_miesiace(przepisy: ZbiorPrzepisow) -> None:
    wynik = _okres(_dane(Q4_2026, droga=None), przepisy)
    assert _rodzaj(wynik) == ("MIESIAC", "bez_wyboru")


# Q-04: rejestracja 15.10.2025 wyłącza miesiące 10.2025 do 09.2026 włącznie.
def test_rejestracja_wylacza_kwartal_w_oknie(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(Q3_2026, rejestracja=date(2025, 10, 15))
    assert _rodzaj(_okres(dane, przepisy)) == ("MIESIAC", "rejestracja")
    wynik = _okres(_dane(Q4_2026, rejestracja=date(2025, 10, 15), pierwszy_kwartal=True,
                         zawiadomienie=date(2026, 11, 20)), przepisy)
    assert _rodzaj(wynik) == ("KWARTAL", "zawiadomienie")


# Q-05: rejestracja 15.11.2025, wyłączenie do 10.2026 i Q4 2026 zaczyna się w nim.
def test_rejestracja_listopadowa_obejmuje_poczatek_czwartego_kwartalu(przepisy: ZbiorPrzepisow) -> None:
    assert _rodzaj(_okres(_dane(Q4_2026, rejestracja=date(2025, 11, 15)), przepisy)) == ("MIESIAC", "rejestracja")


# Q-06: załącznik 15 w 05.2026, Q3 2026. Próg jest „nie przekroczyła 50 000 zł”, więc 50 000 to jeszcze kwartał.
@pytest.mark.parametrize(
    ("netto", "oczekiwany"),
    [
        (Decimal("49999"), ("KWARTAL", "zawiadomienie")),
        (Decimal("50000"), ("KWARTAL", "zawiadomienie")),
        (Decimal("50001"), ("MIESIAC", "zalacznik_15")),
    ],
)
def test_zal15_prog_piecdziesiat_tysiecy(przepisy: ZbiorPrzepisow, netto: Decimal, oczekiwany: tuple[str, str]) -> None:
    dane = _dane(Q3_2026, zal15=_zal15(Q3_2026, {(2026, 5): netto}))
    assert _rodzaj(_okres(dane, przepisy)) == oczekiwany


# Q-07: 50 001 w 09.2026, trzeci miesiąc Q3. Q3 zostaje kwartalny, Q4 już nie.
def test_przekroczenie_w_trzecim_miesiacu_nie_zmienia_biezacego_kwartalu(przepisy: ZbiorPrzepisow) -> None:
    dane_q3 = _dane(Q3_2026, zal15=_zal15(Q3_2026, {(2026, 9): Decimal("50001")}))
    assert _rodzaj(_okres(dane_q3, przepisy)) == ("KWARTAL", "zawiadomienie")
    dane_q4 = _dane(Q4_2026, zal15=_zal15(Q4_2026, {(2026, 9): Decimal("50001")}))
    assert _rodzaj(_okres(dane_q4, przepisy)) == ("MIESIAC", "zalacznik_15")


# Q-08: 50 001 w 08.2026, drugi miesiąc Q3. Deklaracja za 07 do 25.09.2026.
def test_przekroczenie_w_drugim_miesiacu_daje_termin_pierwszego_miesiaca(przepisy: ZbiorPrzepisow) -> None:
    wynik = _okres(_dane(Q3_2026, zal15=_zal15(Q3_2026, {(2026, 8): Decimal("50001")})), przepisy)
    assert _rodzaj(wynik) == ("MIESIAC", "zalacznik_15")
    termin = wynik.termin("termin_pierwszego_miesiaca")
    assert termin is not None
    assert termin.dzien == date(2026, 9, 25)


# Q-09: import 10.02.2026, Q1 2027 objęty wyłączeniem do 03.2027, Q2 2027 już nie.
def test_import_33a_wylacza_do_konca_dwunastu_miesiecy(przepisy: ZbiorPrzepisow) -> None:
    importy = (date(2026, 2, 10),)
    assert _rodzaj(_okres(_dane(Q1_2027, importy_33a=importy), przepisy)) == ("MIESIAC", "import_33a")
    assert _rodzaj(_okres(_dane(Q2_2027, importy_33a=importy, pierwszy_kwartal=False), przepisy)) == (
        "KWARTAL",
        "zawiadomienie",
    )


# Q-10: naruszenie 10.02.2026, 6 miesięcy: 04 do 09.2026.
def test_naruszenie_platnosci_wylacza_sześć_miesięcy(przepisy: ZbiorPrzepisow) -> None:
    naruszenia = (date(2026, 2, 10),)
    assert _rodzaj(_okres(_dane(Q3_2026, naruszenia=naruszenia), przepisy)) == ("MIESIAC", "platnosci")
    assert _rodzaj(_okres(_dane(Q4_2026, naruszenia=naruszenia, pierwszy_kwartal=False), przepisy)) == (
        "KWARTAL",
        "zawiadomienie",
    )


# Q-11: utrata 5.07.2026 działa od Q3, utrata 5.09.2026 (3. miesiąc) dopiero od Q4.
def test_utrata_prawa_w_pierwszym_i_trzecim_miesiacu(przepisy: ZbiorPrzepisow) -> None:
    assert _rodzaj(_okres(_dane(Q3_2026, utrata_prawa=date(2026, 7, 5)), przepisy)) == ("MIESIAC", "utrata_prawa")
    assert _rodzaj(_okres(_dane(Q3_2026, utrata_prawa=date(2026, 9, 5), pierwszy_kwartal=False), przepisy)) == (
        "KWARTAL",
        "zawiadomienie",
    )
    assert _rodzaj(_okres(_dane(Q4_2026, utrata_prawa=date(2026, 9, 5)), przepisy)) == ("MIESIAC", "utrata_prawa")


# Q-12: mały podatnik fałsz i spółka fałsz to miesiące, a oba puste to odmowa.
def test_nie_maly_i_brak_statusu(przepisy: ZbiorPrzepisow) -> None:
    wynik = _okres(_dane(Q4_2026, maly_podatnik=False, spolka_w_limicie=False), przepisy)
    assert _rodzaj(wynik) == ("MIESIAC", "nie_maly")
    with pytest.raises(Odmowa) as blad:
        _okres(_dane(Q4_2026, maly_podatnik=None, spolka_w_limicie=None), przepisy)
    assert blad.value.kod == "vat.status_malego_nieznany"


# Q-13: brak rejestracji i brak zawiadomienia to odmowy.
def test_brak_rejestracji_i_zawiadomienia(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as brak_rejestracji:
        _okres(_dane(Q4_2026, rejestracja=None), przepisy)
    assert brak_rejestracji.value.kod == "vat.rejestracja_nieznana"
    with pytest.raises(Odmowa) as brak_zawiadomienia:
        _okres(_dane(Q4_2026, pierwszy_kwartal=True, zawiadomienie=None), przepisy)
    assert brak_zawiadomienia.value.kod == "vat.brak_zawiadomienia"


# Q-15: dwa importy, lutowy wyłącza do 03.2027.
def test_dwa_importy_wylaczaja_od_najwczesniejszego(przepisy: ZbiorPrzepisow) -> None:
    wynik = _okres(_dane(Q3_2026, importy_33a=(date(2026, 2, 10), date(2026, 9, 10))), przepisy)
    assert _rodzaj(wynik) == ("MIESIAC", "import_33a")


# Q-16: utrata 5.07.2026, zawiadomienie 10.02.2027 dla Q1 2027 znosi utratę. Termin 25.02.2027.
def test_zawiadomienie_po_utracie_znosi_ja_dla_nowego_kwartalu(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(Q1_2027, pierwszy_kwartal=True, utrata_prawa=date(2026, 7, 5), zawiadomienie=date(2027, 2, 10))
    assert _rodzaj(_okres(dane, przepisy)) == ("KWARTAL", "zawiadomienie")


# Q-17: spółka w limicie, nie mały podatnik. Zawiadomienie daje kwartał, metoda kasowa wymaga małego.
def test_spolka_w_limicie_daje_kwartal_bez_malego(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(Q3_2026, maly_podatnik=False, spolka_w_limicie=True, zawiadomienie=date(2026, 8, 20),
                 pierwszy_kwartal=True)
    assert _rodzaj(_okres(dane, przepisy)) == ("KWARTAL", "zawiadomienie")
    dane_kasowa = _dane(Q3_2026, droga=Droga.KASOWA, maly_podatnik=False, spolka_w_limicie=True)
    assert _rodzaj(_okres(dane_kasowa, przepisy)) == ("MIESIAC", "nie_maly")


# Q-18: w zal15 brak 05.2026 to odmowa.
def test_brak_miesiaca_zal15_odmawia(przepisy: ZbiorPrzepisow) -> None:
    zal15 = tuple(wpis for wpis in _zal15(Q3_2026) if (wpis.miesiac.od.year, wpis.miesiac.od.month) != (2026, 5))
    with pytest.raises(Odmowa) as blad:
        _okres(_dane(Q3_2026, zal15=zal15), przepisy)
    assert blad.value.kod == "vat.zal15_nieznany"


# Q-20: zwolniony nie ma okresu rozliczeniowego.
def test_zwolniony_nie_ma_okresu(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_OKRES, _dane(Q4_2026), cechy=ZWOLNIONY_JDG, na_dzien=Q4_2026.do, przepisy=przepisy)
    assert blad.value.kod == "vat.tylko_czynny"


# R-01: pierwszy kwartał Q1 2026, cztery kwartały to 12 miesięcy: powrót od 01.2027, a nie od 12.2026.
def test_powrot_po_czterech_kwartalach(przepisy: ZbiorPrzepisow) -> None:
    pierwszy = Okres.kwartal(2026, 1)
    with pytest.raises(Odmowa) as za_wczesnie:
        policz(
            WYBOR_POWROT,
            DanePowrotu(pierwszy_kwartalny=pierwszy, od_miesiaca=Okres.miesiac(2026, 12)),
            cechy=CZYNNY_JDG,
            na_dzien=date(2026, 12, 31),
            przepisy=przepisy,
        )
    assert za_wczesnie.value.kod == "vat.powrot_za_wczesnie"
    dozwolony = policz(
        WYBOR_POWROT,
        DanePowrotu(pierwszy_kwartalny=pierwszy, od_miesiaca=Okres.miesiac(2027, 1)),
        cechy=CZYNNY_JDG,
        na_dzien=date(2027, 1, 31),
        przepisy=przepisy,
    )
    assert dozwolony.ustalenie("najwczesniej").wartosc == date(2027, 1, 1)


# L-01 do L-03: limit 240 000, progi 80 % i 95 %.
@pytest.mark.parametrize(
    ("sprzedaz", "poziom"),
    [
        (Decimal("191999"), "brak"),
        (Decimal("192000"), "ostrzezenie"),
        (Decimal("192001"), "ostrzezenie"),
        (Decimal("227999"), "ostrzezenie"),
        (Decimal("228000"), "alarm"),
        (Decimal("228001"), "alarm"),
    ],
)
def test_limit_ostrzezenie_progi(przepisy: ZbiorPrzepisow, sprzedaz: Decimal, poziom: str) -> None:
    wynik = policz(
        WYBOR_OSTRZEZENIE,
        DaneOstrzezenia(sprzedaz=sprzedaz, limit=Decimal("240000")),
        cechy=ZWOLNIONY_JDG,
        na_dzien=date(2026, 12, 31),
        przepisy=przepisy,
    )
    assert wynik.ustalenie("poziom").wartosc == poziom


def test_limit_ostrzezenie_nie_dotyczy_czynnego(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_OSTRZEZENIE,
            DaneOstrzezenia(sprzedaz=Decimal("1"), limit=Decimal("240000")),
            cechy=CZYNNY_JDG,
            na_dzien=date(2026, 12, 31),
            przepisy=przepisy,
        )
    assert blad.value.kod == "vat.limit_nie_dotyczy"


# Okres rozliczenia liczony z miesiąca, na bazie testowej. Firma czynna od 2026 r., jeśli test nie mówi inaczej.


NIP_TESTOWY = "1234563218"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        kontekst = replace(kontekst_testowy(conn), przepisy=wczytaj())
        # Działalność trwa od 2025 r., więc testy z firmą od 2026 r. nie trafiają w dni przed jej początkiem.
        with transakcja(conn):
            wstaw_podmiot(conn, NIP_TESTOWY, date(2025, 1, 1), kontekst.zegar.teraz())
        yield kontekst
    finally:
        conn.close()


def _firma(*okresy: OkresCech) -> Firma:
    return Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy)


def _profil_vat(k: Kontekst, od: date, czestotliwosc: str | None, metoda_kasowa: int | None = 0) -> None:
    with transakcja(k.conn):
        zmien_od(
            k.conn,
            "profil_vat",
            od,
            {"status": "czynny", "czestotliwosc_jpk": czestotliwosc, "metoda_kasowa": metoda_kasowa, "podstawa": "test"},
            teraz=k.zegar.teraz(),
        )


def _przygotuj_male_podatnika(k: Kontekst) -> None:
    # Status małego podatnika na 2026 r. bierze sprzedaż z 2025 r. i kurs EUR na 1.10.2025. Zero to poprawna sprzedaż.
    usluga_kasowa.zapisz_sprzedaz_brutto(k, ZapiszSprzedazBrutto(rok=2025, rodzaj=RodzajMalego.SPRZEDAZ, kwota=Decimal("0.00")))
    usluga_kurs.wpisz_kurs(
        k,
        WpiszKurs(waluta="EUR", dzien=date(2025, 10, 1), jednostek=1, kurs=Decimal("4.2586"), tabela="191/A/NBP/2025", data=date(2025, 10, 1)),
    )


def _kwartalna_czynna(k: Kontekst, firma: Firma | None = None) -> Kontekst:
    # Firma kwartalna z zawiadomieniem za IV kwartał 2026, złożonym w terminie do 25.11.2026.
    k = replace(k, firma=firma or _firma(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=CZYNNY_JDG)))
    _profil_vat(k, date(2025, 1, 1), "kwartalna")
    _przygotuj_male_podatnika(k)
    usluga_okres.zapisz_zal15_brak(k, ZapiszZal15Brak(od=date(2025, 1, 1), do=date(2026, 12, 31)))
    usluga_okres.zapisz_zawiadomienie(k, ZapiszZawiadomienie(rok=2026, kwartal=4, dzien=date(2026, 11, 20)))
    return k


# Firma kwartalna w listopadzie: IV kwartał, deklaracja dopiero w grudniu.
def test_kwartalna_czynna_w_listopadzie_nie_sklada_deklaracji(k: Kontekst) -> None:
    wynik = usluga_okres.okres_rozliczenia(_kwartalna_czynna(k), Okres.miesiac(2026, 11))
    assert wynik == OkresRozliczenia(
        okres=Okres.kwartal(2026, 4), kwartalna=True, z_deklaracja=False, pierwszy_miesiac_po_utracie=False
    )


# Ten sam kwartał w grudniu: deklaracja za cały kwartał.
def test_kwartalna_czynna_w_grudniu_sklada_deklaracje_za_kwartal(k: Kontekst) -> None:
    wynik = usluga_okres.okres_rozliczenia(_kwartalna_czynna(k), Okres.miesiac(2026, 12))
    assert wynik == OkresRozliczenia(
        okres=Okres.kwartal(2026, 4), kwartalna=True, z_deklaracja=True, pierwszy_miesiac_po_utracie=False
    )


# Firma niczynna w całym kwartale: zwykły miesiąc z deklaracją, bez pytania o częstotliwość.
# Kwartalna firma czynna do 15.11.2026 i zwolniona od 16.11: w grudniu deklaracja za cały kwartał.
def test_kwartalna_czynna_do_listopada_sklada_deklaracje_w_grudniu(k: Kontekst) -> None:
    firma = _firma(
        OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 11, 15)), cechy=CZYNNY_JDG),
        OkresCech(okno=Okno(od=date(2026, 11, 16), do=None), cechy=ZWOLNIONY_JDG),
    )
    wynik = usluga_okres.okres_rozliczenia(_kwartalna_czynna(k, firma), Okres.miesiac(2026, 12))
    assert wynik == OkresRozliczenia(
        okres=Okres.kwartal(2026, 4), kwartalna=True, z_deklaracja=True, pierwszy_miesiac_po_utracie=False
    )


def test_niczynna_w_kwartale_ma_zwykly_miesiac(k: Kontekst) -> None:
    k = replace(
        k,
        firma=_firma(
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 9, 30)), cechy=CZYNNY_JDG),
            OkresCech(okno=Okno(od=date(2026, 10, 1), do=None), cechy=ZWOLNIONY_JDG),
        ),
    )
    wynik = usluga_okres.okres_rozliczenia(k, Okres.miesiac(2026, 11))
    assert wynik == OkresRozliczenia(
        okres=Okres.miesiac(2026, 11), kwartalna=False, z_deklaracja=True, pierwszy_miesiac_po_utracie=False
    )


def test_byla_czynna_podaje_dni_przed_zwolnieniem(k: Kontekst) -> None:
    k = replace(
        k,
        firma=_firma(
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 10, 15)), cechy=CZYNNY_JDG),
            OkresCech(okno=Okno(od=date(2026, 10, 16), do=None), cechy=ZWOLNIONY_JDG),
        ),
    )
    assert usluga_okres.byla_czynna(k, Okres.kwartal(2026, 4)) == Okres(date(2026, 10, 1), date(2026, 10, 15))


def test_dzien_bez_statusu_w_dzialalnosci_odmawia(k: Kontekst) -> None:
    # Działalność trwa od 2025 r., a cechy firmy są od 1.11.2026, więc 1.10.2026 to dzień w działalności bez statusu.
    k = replace(k, firma=_firma(OkresCech(okno=Okno(od=date(2026, 11, 1), do=None), cechy=CZYNNY_JDG)))
    with pytest.raises(Odmowa) as blad:
        usluga_okres.byla_czynna(k, Okres.kwartal(2026, 4))
    assert blad.value.kod == "firma.brak_cech"


def test_luka_statusu_w_srodku_dzialalnosci_odmawia(k: Kontekst) -> None:
    # Od 15.10 do 20.10.2026 firma ma działalność, ale żadnego statusu: to luka w danych, więc odmowa.
    k = replace(
        k,
        firma=_firma(
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 10, 14)), cechy=CZYNNY_JDG),
            OkresCech(okno=Okno(od=date(2026, 10, 21), do=None), cechy=CZYNNY_JDG),
        ),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_okres.byla_czynna(k, Okres.kwartal(2026, 4))
    assert blad.value.kod == "firma.brak_cech"


def test_firma_od_15_11_czynna_w_iv_kwartale_ma_okres_od_15_11(tmp_path: Path) -> None:
    # Działalność zaczyna się 15.11.2026, więc dni wcześniej w kwartale nie mają statusu i to nie jest błąd.
    conn = baza_testowa(tmp_path / "firma-od-listopada.sqlite")
    try:
        k = replace(kontekst_testowy(conn), przepisy=wczytaj())
        with transakcja(conn):
            wstaw_podmiot(conn, NIP_TESTOWY, date(2026, 11, 15), k.zegar.teraz())
        k = replace(k, firma=_firma(OkresCech(okno=Okno(od=date(2026, 11, 15), do=None), cechy=CZYNNY_JDG)))
        assert usluga_okres.byla_czynna(k, Okres.kwartal(2026, 4)) == Okres(date(2026, 11, 15), date(2026, 12, 31))
    finally:
        conn.close()


def test_brak_czestotliwosci_przechodzi_dalej(k: Kontekst) -> None:
    k = replace(k, firma=_firma(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=CZYNNY_JDG)))
    _profil_vat(k, date(2025, 1, 1), None, None)
    with pytest.raises(Odmowa) as blad:
        usluga_okres.okres_rozliczenia(k, Okres.miesiac(2026, 11))
    assert blad.value.kod == "vat.czestotliwosc_nieznana"
