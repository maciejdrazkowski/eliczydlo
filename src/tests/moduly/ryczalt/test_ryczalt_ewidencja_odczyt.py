"""Odczyt ewidencji ryczałtu: przypadki H1 do H4 i H6 do H15, bez H5, którego nie ma w przykładach.

Oczekiwane wartości są wpisane z przykładów, a nie z kodu. Reguły czyta prawdziwy zbiór przepisów.
Dzień programu to 15.07.2027, więc wpisy z 2024 i 2026 r. nie są z przyszłości. Uwagi terminu zapisu mogą dopisać
się do uwag wiersza, więc tam, gdzie chodzi o konkretną uwagę, sprawdza się zawieranie, a nie równość.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ryczalt import baza
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu, RodzajWpisu, RodzajZapisu
from eliczydlo.moduly.ryczalt.dane_odczyt import PokazEwidencje, WierszEwidencji
from eliczydlo.moduly.ryczalt.dane_poprawki import PoprawPrzychod, PozycjaZmniejszenia, ZmniejszPrzychod
from eliczydlo.moduly.ryczalt.dane_ustalenia import PotwierdzPunkt4Poza, RozliczenieNajmu, ZapiszRozliczenieNajmu
from eliczydlo.moduly.ryczalt.operacje import OPERACJE_ODCZYTU
from eliczydlo.moduly.ryczalt.usluga import dodaj_przychod, popraw_przychod, zmniejsz_przychod
from eliczydlo.moduly.ryczalt.usluga_odczyt import (
    UWAGA_PRZED_POCZATKIEM,
    dostepnosc_ewidencji,
    ewidencja,
    liczba_wpisow,
    numery_dowodow,
)
from eliczydlo.moduly.ryczalt.usluga_ustalenia import potwierdz_punkt4_poza, zapisz_rozliczenie_najmu
from eliczydlo.operacje.deklaracja import Menu, Skutek
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PROGRAMU = datetime(2027, 7, 15, 10, 0, tzinfo=UTC)
OD_2024 = Okno(date(2024, 1, 1), None)
OKRES_LIPIEC = Okres.miesiac(2026, 7)

DZIALALNOSC = ZrodloPrzychodu.DZIALALNOSC
NAJEM = ZrodloPrzychodu.NAJEM_PRYWATNY
P085 = Decimal("0.085")
P125 = Decimal("0.125")
P03 = Decimal("0.03")

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_SKALA_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA_EWIDENCJA = Cechy(
    Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY
)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY)
SPOLKA_ZOO_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.ZWOLNIONY)

WSPOLNIK_NA_RYCZALCIE = Wspolnik(
    id="wspolnik-1",
    nazwa="Wspólnik fikcyjny",
    udzial_licznik=1,
    udzial_mianownik=1,
    opodatkowanie=Opodatkowanie.RYCZALT,
    okno=OD_2024,
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza_firmy = baza_testowa(tmp_path / "firma.sqlite")
    yield baza_firmy
    baza_firmy.close()


def _firma(cechy: Cechy, wspolnicy: tuple[Wspolnik, ...] = ()) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=OD_2024, cechy=cechy),),
        wspolnicy=wspolnicy,
    )


def _kontekst(conn: sqlite3.Connection, firma: Firma) -> Kontekst:
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(DZIEN_PROGRAMU))


def _brak_przychodow_spoza_firmy(k: Kontekst) -> None:
    # Gdy nie podano inaczej, firma ma potwierdzenie „nie” o punkcie 4 spoza firmy, do końca 2026 r.
    for zrodlo in ZrodloPrzychodu:
        potwierdz_punkt4_poza(
            k,
            PotwierdzPunkt4Poza(
                zrodlo=zrodlo,
                wspolnik_id=None,
                rok=2026,
                do=date(2026, 12, 31),
                ma_przychody=False,
            ),
        )


def _pozycja(punkt: Punkt, kwota: str) -> PozycjaPrzychodu:
    return PozycjaPrzychodu(punkt=punkt, kwota=Decimal(kwota), vat_nalezny=None, powiazany=None)


def _dodaj(
    k: Kontekst,
    numer: str,
    data: date,
    *pozycje: PozycjaPrzychodu,
    zrodlo: ZrodloPrzychodu = DZIALALNOSC,
) -> int:
    wpis = DodajPrzychod(
        data_uzyskania=data,
        numer_dowodu=numer,
        zrodlo=zrodlo,
        bez_kontrahenta=None,
        nr_ksef=None,
        kontrahent_kraj=None,
        kontrahent_numer=None,
        data_otrzymania=None,
        uwagi=None,
        pozycje=pozycje,
    )
    return dodaj_przychod(k, wpis).wpisy[0]


def _popraw(k: Kontekst, wpis_id: int, kwota: Decimal | None = None) -> int:
    # Zwraca numer storna, a przy podanej kwocie także poprawki, jak w usłudze.
    wynik = popraw_przychod(
        k,
        PoprawPrzychod(
            wpis_id=wpis_id,
            powod="Omyłka we wpisie",
            kwota=kwota,
            vat_nalezny=None,
            punkt=None,
            powiazany=None,
            zrodlo=None,
            kontrahent_kraj=None,
            kontrahent_numer=None,
        ),
    )
    return wynik.wpisy[0]


def _surowy_roznica(conn: sqlite3.Connection, numer: str, data: date, punkt: Punkt, kwota: str) -> None:
    # Różnica kursowa wymaga kursów NBP, których ten test nie ma. Wiersz wpisany wprost ma te same pola co zapis usługi.
    naglowek: dict[str, SqlWartosc] = {
        "data_wpisu": DZIEN_PROGRAMU.date().isoformat(),
        "data_uzyskania": data.isoformat(),
        "numer_dowodu": numer,
        "rodzaj_wpisu": RodzajWpisu.ROZNICA_KURSOWA.value,
        "zrodlo": DZIALALNOSC.value,
        "punkt": punkt.value,
        "kwota_gr": na_grosze(Decimal(kwota)),
        "podmiot_powiazany": None,
        "dotyczy_id": None,
        "punkt_reszty": None,
        "stawka_przeniesiona": None,
        "nr_ksef": None,
        "kontrahent_kraj": None,
        "kontrahent_numer": None,
        "bez_kontrahenta": None,
        "data_otrzymania": None,
        "uwagi": None,
        "rodzaj_zapisu": RodzajZapisu.PIERWOTNY.value,
        "koryguje_id": None,
        "powod_korekty": None,
    }
    with transakcja(conn):
        baza.dodaj(conn, naglowek, DZIEN_PROGRAMU)


def _ewidencja(k: Kontekst, okres: Okres) -> tuple[WierszEwidencji, ...]:
    return ewidencja(k, PokazEwidencje(okres)).wiersze


def _czesci(w: WierszEwidencji) -> list[tuple[Decimal, Decimal]]:
    return [(czesc.stawka, czesc.kwota) for czesc in w.czesci]


# H1: działalność P5 1 000, storno −1 000, poprawka 900 i najem 2 000 w lipcu: suma 900, najem 2 000, Lp. 1 do 3.
def test_h1_storno_poprawka_i_najem(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _brak_przychodow_spoza_firmy(k)
    wpis = _dodaj(k, "FV/1", date(2026, 7, 10), _pozycja(Punkt.P5, "1000"))
    _popraw(k, wpis, Decimal("900"))
    _dodaj(k, "NAJ/1", date(2026, 7, 10), _pozycja(Punkt.P4, "2000"), zrodlo=NAJEM)
    wynik = ewidencja(k, PokazEwidencje(OKRES_LIPIEC))
    assert wynik.suma == Decimal("900")
    assert wynik.suma_najmu == Decimal("2000")
    dzialalnosc = [w for w in wynik.wiersze if w.zrodlo is DZIALALNOSC]
    assert [w.lp for w in dzialalnosc] == [1, 2, 3]
    assert [w.kwota for w in dzialalnosc] == [Decimal("1000"), Decimal("-1000"), Decimal("900")]
    assert [w.wycofany for w in dzialalnosc] == [True, False, False]
    assert [_czesci(w) for w in dzialalnosc] == [
        [(P085, Decimal("1000"))],
        [(P085, Decimal("-1000"))],
        [(P085, Decimal("900"))],
    ]
    assert [w.lp for w in wynik.wiersze if w.zrodlo is NAJEM] == [None]


# H2: A1 z lipca: wcześniej 98 000 z maja i czerwca, wpis 10 000 daje 2 000 po 8,5 % i 8 000 po 12,5 %.
def test_h2_wpis_przekracza_limit_punktu_4_w_jednym_wierszu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _brak_przychodow_spoza_firmy(k)
    _dodaj(k, "FV/5", date(2026, 5, 1), _pozycja(Punkt.P4, "3000"))
    _dodaj(k, "FV/6", date(2026, 6, 1), _pozycja(Punkt.P4, "95000"))
    _dodaj(k, "FV/7", date(2026, 7, 1), _pozycja(Punkt.P4, "10000"))
    wiersze = _ewidencja(k, OKRES_LIPIEC)
    assert len(wiersze) == 1
    assert _czesci(wiersze[0]) == [(P085, Decimal("2000")), (P125, Decimal("8000"))]


# H3: spółka cywilna z P4 100 i P5 50: P4 ma jedną część 8,5 % z uwagą o wspólniku, P5 50 po 8,5 %.
def test_h3_spolka_cywilna_punkt_4_jedna_czesc_z_uwaga(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(SPOLKA_CYWILNA_EWIDENCJA, (WSPOLNIK_NA_RYCZALCIE,)))
    _dodaj(k, "FV/1", date(2026, 7, 10), _pozycja(Punkt.P4, "100"))
    _dodaj(k, "FV/2", date(2026, 7, 10), _pozycja(Punkt.P5, "50"))
    punkt4, punkt5 = _ewidencja(k, OKRES_LIPIEC)
    assert _czesci(punkt4) == [(P085, Decimal("100"))]
    assert punkt4.uwagi is not None
    assert "Limit punktu 4 ustala się u wspólnika." in punkt4.uwagi
    assert _czesci(punkt5) == [(P085, Decimal("50"))]


# H4: wpis z 2024 r. 500 daje sumę 500, a części są puste z uwagą o wpisie sprzed 2025 r.
def test_h4_wpis_sprzed_2025_bez_czesci(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _dodaj(k, "FV/2024", date(2024, 5, 10), _pozycja(Punkt.P5, "500"))
    wynik = ewidencja(k, PokazEwidencje(Okres.rok(2024)))
    assert wynik.suma == Decimal("500")
    assert wynik.wiersze[0].czesci == ()
    assert wynik.wiersze[0].uwagi is not None
    assert UWAGA_PRZED_POCZATKIEM in wynik.wiersze[0].uwagi


# H6: JDG z P4 bez potwierdzenia: wiersz bez części, a uwaga niesie odmowę.
def test_h6_punkt_4_bez_potwierdzenia_bez_czesci_z_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _dodaj(k, "FV/1", date(2026, 7, 10), _pozycja(Punkt.P4, "100"))
    wiersz = _ewidencja(k, OKRES_LIPIEC)[0]
    assert wiersz.czesci == ()
    assert wiersz.uwagi is not None
    assert "Limit punktu 4 jest wspólny dla wszystkich firm podatnika" in wiersz.uwagi
    assert "ryczalt.brak_odpowiedzi_punkt4" not in wiersz.uwagi


# H7: P7 1 000 i rabat 100 w tym samym miesiącu: wiersze 1 000 i −100, oba po 3 %; suma 900.
def test_h7_rabat_w_tym_samym_miesiacu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _brak_przychodow_spoza_firmy(k)
    wpis = _dodaj(k, "FV/7", date(2026, 7, 10), _pozycja(Punkt.P7, "1000"))
    zmniejsz_przychod(
        k,
        ZmniejszPrzychod(
            numer_dokumentu="KOR/7",
            dzien_dokumentu=date(2026, 7, 20),
            pozycje=(PozycjaZmniejszenia(wpis_id=wpis, kwota=Decimal("100"), vat_nalezny=None, punkt_reszty=None),),
        ),
    )
    wynik = ewidencja(k, PokazEwidencje(OKRES_LIPIEC))
    assert [w.kwota for w in wynik.wiersze] == [Decimal("1000"), Decimal("-100")]
    assert [_czesci(w) for w in wynik.wiersze] == [[(P03, Decimal("1000"))], [(P03, Decimal("-100"))]]
    assert wynik.suma == Decimal("900")


# H8: P4 95 000 w czerwcu, potem 10 000 w lipcu; rabat 6 000 do drugiego zdejmuje najpierw część po 12,5 %.
def test_h8_rabat_zdejmuje_najpierw_czesc_z_wyzsza_stawka(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _brak_przychodow_spoza_firmy(k)
    _dodaj(k, "FV/1", date(2026, 6, 10), _pozycja(Punkt.P4, "95000"))
    drugi = _dodaj(k, "FV/2", date(2026, 7, 10), _pozycja(Punkt.P4, "10000"))
    zmniejsz_przychod(
        k,
        ZmniejszPrzychod(
            numer_dokumentu="KOR/2",
            dzien_dokumentu=date(2026, 7, 20),
            pozycje=(PozycjaZmniejszenia(wpis_id=drugi, kwota=Decimal("6000"), vat_nalezny=None, punkt_reszty=None),),
        ),
    )
    wpis_drugi, rabat = _ewidencja(k, OKRES_LIPIEC)
    assert _czesci(wpis_drugi) == [(P085, Decimal("5000")), (P125, Decimal("5000"))]
    assert _czesci(rabat) == [(P125, Decimal("-5000")), (P085, Decimal("-1000"))]


# H9: H8 i storno rabatu: części storna to części rabatu ze zmienionym znakiem, czyli 5 000 po 12,5 % i 1 000 po 8,5 %.
def test_h9_storno_rabatu_odwraca_czesci(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _brak_przychodow_spoza_firmy(k)
    _dodaj(k, "FV/1", date(2026, 6, 10), _pozycja(Punkt.P4, "95000"))
    drugi = _dodaj(k, "FV/2", date(2026, 7, 10), _pozycja(Punkt.P4, "10000"))
    rabat = zmniejsz_przychod(
        k,
        ZmniejszPrzychod(
            numer_dokumentu="KOR/2",
            dzien_dokumentu=date(2026, 7, 20),
            pozycje=(PozycjaZmniejszenia(wpis_id=drugi, kwota=Decimal("6000"), vat_nalezny=None, punkt_reszty=None),),
        ),
    ).wpisy[0]
    _popraw(k, rabat)
    storna = [w for w in _ewidencja(k, OKRES_LIPIEC) if w.rodzaj_zapisu is RodzajZapisu.STORNO]
    assert len(storna) == 1
    assert _czesci(storna[0]) == [(P125, Decimal("5000")), (P085, Decimal("1000"))]


# H10: ujemna różnica 50 w P5 i w P4: każda część ma stawkę punktu, 8,5 %.
def test_h10_ujemna_roznica_ma_stawke_punktu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _surowy_roznica(conn, "RK/1", date(2026, 7, 31), Punkt.P5, "-50")
    _surowy_roznica(conn, "RK/2", date(2026, 7, 31), Punkt.P4, "-50")
    wiersze = _ewidencja(k, OKRES_LIPIEC)
    assert [_czesci(w) for w in wiersze] == [[(P085, Decimal("-50"))], [(P085, Decimal("-50"))]]


# H11: liczba wpisów w czerwcu (wpis, storno i poprawka) 1, w lipcu (sam wpis ze stornem) 0, w sierpniu (sam najem) 0.
def test_h11_liczba_wpisow(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _brak_przychodow_spoza_firmy(k)
    wpis_czerwiec = _dodaj(k, "FV/1", date(2026, 6, 10), _pozycja(Punkt.P5, "1000"))
    _popraw(k, wpis_czerwiec, Decimal("900"))
    assert liczba_wpisow(k, Okres.miesiac(2026, 6)) == 1
    wpis_lipiec = _dodaj(k, "FV/2", date(2026, 7, 10), _pozycja(Punkt.P5, "1000"))
    _popraw(k, wpis_lipiec)
    assert liczba_wpisow(k, OKRES_LIPIEC) == 0
    _dodaj(k, "NAJ/1", date(2026, 8, 10), _pozycja(Punkt.P4, "2000"), zrodlo=NAJEM)
    assert liczba_wpisow(k, Okres.miesiac(2026, 8)) == 0


# H12: dostępność: JDG na ryczałcie i na skali liczy się, spółka cywilna z KPiR to `ryczalt.inna_forma`,
# spółka z o.o. to `ryczalt.spolka_zoo`.
def test_h12_dostepnosc_ewidencji_wedlug_formy(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 10)
    dostepnosc_jdg = dostepnosc_ewidencji(_kontekst(conn, _firma(JDG_RYCZALT)), dzien)
    assert dostepnosc_jdg.stan is Stan.LICZY
    assert dostepnosc_jdg.odmowa is None
    dostepnosc_skala = dostepnosc_ewidencji(_kontekst(conn, _firma(JDG_SKALA_KPIR)), dzien)
    assert dostepnosc_skala.stan is Stan.LICZY
    dostepnosc_cywilna = dostepnosc_ewidencji(_kontekst(conn, _firma(SPOLKA_CYWILNA_KPIR)), dzien)
    assert dostepnosc_cywilna.stan is Stan.NIE_DOTYCZY
    assert dostepnosc_cywilna.odmowa is not None
    assert dostepnosc_cywilna.odmowa.kod == "ryczalt.inna_forma"
    dostepnosc_zoo = dostepnosc_ewidencji(_kontekst(conn, _firma(SPOLKA_ZOO_CIT)), dzien)
    assert dostepnosc_zoo.stan is Stan.NIE_DOTYCZY
    assert dostepnosc_zoo.odmowa is not None
    assert dostepnosc_zoo.odmowa.kod == "ryczalt.spolka_zoo"


# H13: P4 95 000, wpis 10 000 wycofany stornem, potem 4 000: wycofany 5 000 i 5 000, storno −5 000 i −5 000,
# ostatni 4 000 po 8,5 %. Wpis 10 000 nie podnosi stanu punktu 4.
def test_h13_wycofany_wpis_nie_podnosi_stanu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _brak_przychodow_spoza_firmy(k)
    _dodaj(k, "FV/1", date(2026, 6, 10), _pozycja(Punkt.P4, "95000"))
    wycofany = _dodaj(k, "FV/2", date(2026, 7, 10), _pozycja(Punkt.P4, "10000"))
    _popraw(k, wycofany)
    _dodaj(k, "FV/3", date(2026, 7, 12), _pozycja(Punkt.P4, "4000"))
    wiersze = _ewidencja(k, OKRES_LIPIEC)
    [pierwotny] = [w for w in wiersze if w.wycofany]
    [storno] = [w for w in wiersze if w.rodzaj_zapisu is RodzajZapisu.STORNO]
    [ostatni] = [w for w in wiersze if w.rodzaj_zapisu is RodzajZapisu.PIERWOTNY and not w.wycofany]
    assert _czesci(pierwotny) == [(P085, Decimal("5000")), (P125, Decimal("5000"))]
    assert _czesci(storno) == [(P085, Decimal("-5000")), (P125, Decimal("-5000"))]
    assert _czesci(ostatni) == [(P085, Decimal("4000"))]


# H14: najem P4 210 000, małżonkowie po 1/2: udział 105 000 daje w wierszu 200 000 po 8,5 % i 10 000 po 12,5 %.
# Przy CALOSC_MALZONEK części są puste z uwagą.
def test_h14_najem_malzonkow_po_pol_i_calosc_malzonka(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _brak_przychodow_spoza_firmy(k)
    zapisz_rozliczenie_najmu(
        k,
        ZapiszRozliczenieNajmu(
            od=date(2026, 1, 1),
            do=None,
            sposob=RozliczenieNajmu.WEDLUG_UDZIALU,
            udzial_licznik=1,
            udzial_mianownik=2,
            data_oswiadczenia=None,
        ),
    )
    _dodaj(k, "NAJ/1", date(2026, 7, 10), _pozycja(Punkt.P4, "210000"), zrodlo=NAJEM)
    wiersz = [w for w in _ewidencja(k, OKRES_LIPIEC) if w.zrodlo is NAJEM][0]
    assert _czesci(wiersz) == [(P085, Decimal("200000")), (P125, Decimal("10000"))]

    baza_malzonka = baza_testowa(tmp_path / "malzonek.sqlite")
    try:
        k_malzonka = _kontekst(baza_malzonka, _firma(JDG_RYCZALT))
        _brak_przychodow_spoza_firmy(k_malzonka)
        zapisz_rozliczenie_najmu(
            k_malzonka,
            ZapiszRozliczenieNajmu(
                od=date(2026, 1, 1),
                do=None,
                sposob=RozliczenieNajmu.CALOSC_MALZONEK,
                udzial_licznik=None,
                udzial_mianownik=None,
                data_oswiadczenia=date(2026, 1, 15),
            ),
        )
        _dodaj(k_malzonka, "NAJ/1", date(2026, 7, 10), _pozycja(Punkt.P4, "210000"), zrodlo=NAJEM)
        wiersz_malzonka = [w for w in _ewidencja(k_malzonka, OKRES_LIPIEC) if w.zrodlo is NAJEM][0]
        assert wiersz_malzonka.czesci == ()
        assert wiersz_malzonka.uwagi == "Najem rozlicza małżonek."
    finally:
        baza_malzonka.close()


# H15: numery dowodów: FV/2 z 5.01, FV/1 z 10.01 (dwie pozycje), najem RN/1 poza listą.
def test_h15_numery_dowodow_w_kolejnosci_pierwszego_wystapienia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT))
    _dodaj(k, "FV/2", date(2026, 1, 5), _pozycja(Punkt.P5, "100"))
    _dodaj(k, "FV/1", date(2026, 1, 10), _pozycja(Punkt.P5, "100"), _pozycja(Punkt.P7, "200"))
    _dodaj(k, "RN/1", date(2026, 1, 12), _pozycja(Punkt.P4, "500"), zrodlo=NAJEM)
    assert numery_dowodow(k, Okres.rok(2026)) == ("FV/2", "FV/1")


def test_operacja_ewidencji_jest_odczytem_z_menu_i_dostepnoscia() -> None:
    (operacja,) = [op for op in OPERACJE_ODCZYTU if op.klucz == "ryczalt.ewidencja"]
    assert operacja.skutek is Skutek.ODCZYT
    assert operacja.menu == Menu("Ryczałt", 10)
    assert operacja.dostepnosc is dostepnosc_ewidencji
