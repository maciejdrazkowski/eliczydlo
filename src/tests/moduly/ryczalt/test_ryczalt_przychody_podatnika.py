"""Przychody podatnika ryczałtu (N02-1-15): przykłady A1 do A14, A20, A24 do A31, A33 do A36 i A40 z opisu kroku.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie policzone funkcjami, które testujemy.
Wpisy idą wprost do tabeli ewidencji, bo zapis przez usługę odrzuciłby część przykładów przed rachunkiem.
Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, wspolnicy, zapisz_osobe
from eliczydlo.moduly.ryczalt import usluga_podatnik as usluga
from eliczydlo.moduly.ryczalt import usluga_ustalenia, usluga_zmniejszenia
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_podatnik import PrzychodyPodatnika, PytaniePrzychodu
from eliczydlo.moduly.ryczalt.dane_ustalenia import (
    KolejnoscDnia,
    PotwierdzPunkt4Poza,
    RozliczenieNajmu,
    SposobWplat,
    ZapiszPunkt4Poza,
    ZapiszRozliczenieNajmu,
)
from eliczydlo.moduly.ryczalt.usluga_zmniejszenia import UWAGA_NAJEM
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
SPOLKA_RYCZALT = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.ZWOLNIONY)

DZIALALNOSC = ZrodloPrzychodu.DZIALALNOSC
NAJEM = ZrodloPrzychodu.NAJEM_PRYWATNY
PESEL_ANNY = "85030700009"
PESEL_BEATY = "44051401458"
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)


@pytest.fixture(autouse=True)
def _sposob_miesieczny(monkeypatch: pytest.MonkeyPatch) -> None:
    # Zmniejszenia w tych przykładach mieszczą się w miesiącu, więc sposób wpłat nie zmienia wyniku.
    monkeypatch.setattr(usluga_zmniejszenia, "sposob_wplat", lambda k, rok, wspolnik_id: SposobWplat.MIESIECZNE)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "przychody.sqlite")
    yield polaczenie
    polaczenie.close()


def _firma(conn: sqlite3.Connection, okresy: tuple[OkresCech, ...]) -> Kontekst:
    k = kontekst_testowy(conn)
    return replace(k, przepisy=PRZEPISY, firma=Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy))


def _od(cechy: Cechy, od: date = date(2025, 1, 1)) -> tuple[OkresCech, ...]:
    return (OkresCech(okno=Okno(od=od, do=None), cechy=cechy),)


def _wpis(
    k: Kontekst,
    data: str,
    rodzaj: str,
    punkt: str,
    kwota: str,
    *,
    zrodlo: str = "dzialalnosc",
    powiazany: bool | None = None,
    stawka: str | None = None,
    koryguje_id: int | None = None,
    rodzaj_zapisu: str = "pierwotny",
) -> int:
    numer = k.conn.execute("SELECT COUNT(*) FROM ryczalt_przychod").fetchone()[0]
    kursor = k.conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, rodzaj_wpisu, zrodlo, punkt, "
        "kwota_gr, podmiot_powiazany, dotyczy_id, punkt_reszty, stawka_przeniesiona, rodzaj_zapisu, koryguje_id, "
        "powod_korekty, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?)",
        (
            data,
            data,
            f"DOK/{numer}",
            rodzaj,
            zrodlo,
            punkt,
            int(Decimal(kwota) * 100),
            None if powiazany is None else int(powiazany),
            stawka,
            rodzaj_zapisu,
            koryguje_id,
            None if rodzaj_zapisu == "pierwotny" else "Korekta testowa.",
            "2026-01-01T00:00:00",
        ),
    )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _potwierdz(
    k: Kontekst,
    zrodlo: ZrodloPrzychodu,
    ma_przychody: bool,
    *,
    wspolnik_id: str | None = None,
    rok: int = 2026,
    do: date = date(2026, 12, 31),
) -> None:
    usluga_ustalenia.potwierdz_punkt4_poza(
        k, PotwierdzPunkt4Poza(zrodlo=zrodlo, wspolnik_id=wspolnik_id, rok=rok, do=do, ma_przychody=ma_przychody)
    )


def _poza(
    k: Kontekst,
    zrodlo: ZrodloPrzychodu,
    kwota: str,
    dzien: date,
    kolejnosc: KolejnoscDnia,
    *,
    wspolnik_id: str | None = None,
) -> None:
    usluga_ustalenia.zapisz_punkt4_poza(
        k,
        ZapiszPunkt4Poza(
            zrodlo=zrodlo,
            wspolnik_id=wspolnik_id,
            dzien=dzien,
            numer="1",
            kwota=Decimal(kwota),
            kolejnosc=kolejnosc,
        ),
    )


def _rozliczenie(
    k: Kontekst,
    sposob: RozliczenieNajmu,
    od: date,
    do: date | None = None,
    *,
    udzial: tuple[int, int] | None = None,
    data_oswiadczenia: date | None = None,
) -> None:
    usluga_ustalenia.zapisz_rozliczenie_najmu(
        k,
        ZapiszRozliczenieNajmu(
            od=od,
            do=do,
            sposob=sposob,
            udzial_licznik=None if udzial is None else udzial[0],
            udzial_mianownik=None if udzial is None else udzial[1],
            data_oswiadczenia=data_oswiadczenia,
        ),
    )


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


def _udzial(
    osoba_id: int, licznik: int, mianownik: int, *, forma: Opodatkowanie = Opodatkowanie.RYCZALT
) -> UdzialWspolnika:
    return UdzialWspolnika(osoba_id=osoba_id, licznik=licznik, mianownik=mianownik, forma=forma)


def _wspolnik_id(k: Kontekst, osoba_id: int, dzien: date) -> str:
    for wiersz in wspolnicy(k, dzien):
        if wiersz.osoba_id == osoba_id:
            return wiersz.id
    raise AssertionError("Na ten dzień nie ma wspólnika tej osoby.")


def _spolka_dwoje(conn: sqlite3.Connection) -> tuple[Kontekst, int, int]:
    """Spółka cywilna na ryczałcie od 2026 r. z Anną i Beatą po 1/2, wczytana z bazy."""
    k = _firma(conn, _od(SPOLKA_RYCZALT))
    anna = _osoba(k, "Anna", PESEL_ANNY)
    beata = _osoba(k, "Beata", PESEL_BEATY)
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(od=date(2026, 1, 1), wspolnicy=(_udzial(anna, 1, 2), _udzial(beata, 1, 2))),
    )
    return _odswiez(k), anna, beata


def _czesci(wynik: PrzychodyPodatnika) -> list[tuple[Decimal, Decimal]]:
    return [(czesc.stawka, czesc.przychod) for czesc in wynik.czesci]


def _okres_miesiac(rok: int, miesiac: int) -> PytaniePrzychodu:
    return PytaniePrzychodu(okres=Okres.miesiac(rok, miesiac), wspolnik_id=None)


# A1: P4, wpis z 1.05 dopisany w lipcu, razem 98 000 przed lipcem; lipiec 10 000 to 2 000 po 8,5 % i 8 000 po 12,5 %.
def test_a1_zalegly_wpis_punktu_4_liczy_sie_do_limitu(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _wpis(k, "2026-05-01", "przychod", "4", "3000")
    _wpis(k, "2026-06-01", "przychod", "4", "95000")
    _wpis(k, "2026-07-01", "przychod", "4", "10000")
    _potwierdz(k, DZIALALNOSC, ma_przychody=False)
    wynik = usluga.przychody_podatnika(k, _okres_miesiac(2026, 7))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("2000")), (Decimal("0.125"), Decimal("8000"))]


# A2: A1 w czerwcu, wcześniej 3 000, razem 98 000: 95 000 po 8,5 %.
def test_a2_czerwiec_przed_zaleglym_wpisem_bez_nadwyzki(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _wpis(k, "2026-05-01", "przychod", "4", "3000")
    _wpis(k, "2026-06-01", "przychod", "4", "95000")
    _potwierdz(k, DZIALALNOSC, ma_przychody=False)
    wynik = usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("95000"))]


# A3: spółka, udział 1/2, P4 120 000 → 60 000 po 8,5 %.
def test_a3_udzial_wspolnika_w_punkcie_4(conn: sqlite3.Connection) -> None:
    k, anna, _ = _spolka_dwoje(conn)
    wid = _wspolnik_id(k, anna, date(2026, 6, 15))
    _wpis(k, "2026-06-15", "przychod", "4", "120000")
    _potwierdz(k, DZIALALNOSC, ma_przychody=False, wspolnik_id=wid)
    wynik = usluga.przychody_podatnika(k, PytaniePrzychodu(Okres.miesiac(2026, 6), wid))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("60000"))]


# A4: udział 1/2; powiązany 150 000 i niepowiązany 150 000 → po udziale 75 000 + 75 000; razem 100 000 po 8,5 %,
# 50 000 po 12,5 %, podatek 8 500 + 6 250 = 14 750.
def test_a4_powiazany_i_niepowiazany_w_dwoch_dniach(conn: sqlite3.Connection) -> None:
    k, anna, _ = _spolka_dwoje(conn)
    wid = _wspolnik_id(k, anna, date(2027, 6, 1))
    _wpis(k, "2027-06-01", "przychod", "4", "150000", powiazany=True)
    _wpis(k, "2027-06-02", "przychod", "4", "150000", powiazany=False)
    _potwierdz(k, DZIALALNOSC, ma_przychody=False, wspolnik_id=wid, rok=2027, do=date(2027, 12, 31))
    wynik = usluga.przychody_podatnika(k, PytaniePrzychodu(Okres.miesiac(2027, 6), wid))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("100000")), (Decimal("0.125"), Decimal("50000"))]
    podatek = sum((czesc.przychod * czesc.stawka for czesc in wynik.czesci), Decimal(0))
    assert podatek == Decimal("14750")


# A5: A4 w odwrotnej kolejności → 100 000 po 8,5 %, 50 000 po 15 %, podatek 16 000.
def test_a5_odwrotna_kolejnosc_daje_stawke_powiazanego_w_nadwyzce(conn: sqlite3.Connection) -> None:
    k, anna, _ = _spolka_dwoje(conn)
    wid = _wspolnik_id(k, anna, date(2027, 6, 1))
    _wpis(k, "2027-06-01", "przychod", "4", "150000", powiazany=False)
    _wpis(k, "2027-06-02", "przychod", "4", "150000", powiazany=True)
    _potwierdz(k, DZIALALNOSC, ma_przychody=False, wspolnik_id=wid, rok=2027, do=date(2027, 12, 31))
    wynik = usluga.przychody_podatnika(k, PytaniePrzychodu(Okres.miesiac(2027, 6), wid))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("100000")), (Decimal("0.15"), Decimal("50000"))]
    podatek = sum((czesc.przychod * czesc.stawka for czesc in wynik.czesci), Decimal(0))
    assert podatek == Decimal("16000")


# A6: najem 150 000, udział 1/2 → 75 000 po 8,5 %; wariant CALOSC_MALZONEK → brak części.
def test_a6_najem_wedlug_udzialu_i_malzonek_pomija_wpis(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _rozliczenie(k, RozliczenieNajmu.WEDLUG_UDZIALU, date(2026, 1, 1), udzial=(1, 2))
    _wpis(k, "2026-06-10", "przychod", "4", "150000", zrodlo="najem_prywatny")
    _potwierdz(k, NAJEM, ma_przychody=False)
    assert _czesci(usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))) == [
        (Decimal("0.085"), Decimal("75000"))
    ]


def test_a6_wariant_calosc_malzonek_brak_czesci(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _rozliczenie(k, RozliczenieNajmu.CALOSC_MALZONEK, date(2026, 1, 1), data_oswiadczenia=date(2026, 2, 10))
    _wpis(k, "2026-06-10", "przychod", "4", "150000", zrodlo="najem_prywatny")
    _potwierdz(k, NAJEM, ma_przychody=False)
    assert usluga.przychody_podatnika(k, _okres_miesiac(2026, 6)).czesci == ()


# A7: CALOSC_PODATNIK, najem 210 000 → 200 000 po 8,5 % (limit małżonków), 10 000 po 12,5 %.
def test_a7_calosc_podatnika_ma_limit_malzonkow(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _rozliczenie(k, RozliczenieNajmu.CALOSC_PODATNIK, date(2026, 1, 1), data_oswiadczenia=date(2026, 2, 10))
    _wpis(k, "2026-06-10", "przychod", "4", "210000", zrodlo="najem_prywatny")
    _potwierdz(k, NAJEM, ma_przychody=False)
    assert _czesci(usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))) == [
        (Decimal("0.085"), Decimal("200000")),
        (Decimal("0.125"), Decimal("10000")),
    ]


# A8: spoza firmy 80 000 z 1.03 i wpis spółki 60 000 z 2.03 (udział 1/1): 20 000 po 8,5 %, 40 000 po 12,5 %.
# Razem z kwotą spoza firmy to 100 000 po 8,5 % i 40 000 po 12,5 %, czyli 13 500 zł, jak w przykładzie.
def test_a8_kwota_spoza_firmy_zuzywa_limit_osoby(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(SPOLKA_RYCZALT))
    anna = _osoba(k, "Anna", PESEL_ANNY)
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2026, 1, 1), wspolnicy=(_udzial(anna, 1, 1),)))
    k = _odswiez(k)
    wid = _wspolnik_id(k, anna, date(2026, 3, 2))
    _wpis(k, "2026-03-02", "przychod", "4", "60000")
    _poza(k, DZIALALNOSC, "80000", date(2026, 3, 1), KolejnoscDnia.PRZED, wspolnik_id=wid)
    _potwierdz(k, DZIALALNOSC, ma_przychody=True, wspolnik_id=wid)
    wynik = usluga.przychody_podatnika(k, PytaniePrzychodu(Okres.miesiac(2026, 3), wid))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("20000")), (Decimal("0.125"), Decimal("40000"))]


# A9: ten sam dzień, spoza firmy 100 000 i wpis 1 000. PRZED: 1 000 po 12,5 %. PO: 1 000 po 8,5 %.
@pytest.mark.parametrize(
    ("kolejnosc", "stawka"),
    [(KolejnoscDnia.PRZED, Decimal("0.125")), (KolejnoscDnia.PO, Decimal("0.085"))],
)
def test_a9_kolejnosc_dnia_wzgledem_kwoty_spoza_firmy(
    conn: sqlite3.Connection, kolejnosc: KolejnoscDnia, stawka: Decimal
) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _wpis(k, "2026-06-15", "przychod", "4", "1000")
    _poza(k, DZIALALNOSC, "100000", date(2026, 6, 15), kolejnosc)
    _potwierdz(k, DZIALALNOSC, ma_przychody=True)
    assert _czesci(usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))) == [(stawka, Decimal("1000"))]


# A10: P4 bez potwierdzenia albo potwierdzenie tylko do 31.03, a pytanie o kwiecień: brak odpowiedzi.
def test_a10_brak_potwierdzenia_punktu_4(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _wpis(k, "2026-04-10", "przychod", "4", "10000")
    with pytest.raises(Odmowa) as blad:
        usluga.przychody_podatnika(k, _okres_miesiac(2026, 4))
    assert blad.value.kod == "ryczalt.brak_odpowiedzi_punkt4"
    assert blad.value.pole == "okres"


def test_a10_potwierdzenie_do_31_03_nie_pokrywa_kwietnia(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _wpis(k, "2026-04-10", "przychod", "4", "10000")
    _potwierdz(k, DZIALALNOSC, ma_przychody=False, do=date(2026, 3, 31))
    with pytest.raises(Odmowa) as blad:
        usluga.przychody_podatnika(k, _okres_miesiac(2026, 4))
    assert blad.value.kod == "ryczalt.brak_odpowiedzi_punkt4"


# A11: P4 wpis 10 000, storno i poprawka 1 000 → 1 000 po 8,5 %.
def test_a11_storno_i_poprawka_zastepuja_wpis(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    oryginal = _wpis(k, "2026-05-10", "przychod", "4", "10000")
    _wpis(k, "2026-05-10", "przychod", "4", "-10000", rodzaj_zapisu="storno", koryguje_id=oryginal)
    _wpis(k, "2026-05-10", "przychod", "4", "1000", rodzaj_zapisu="poprawka", koryguje_id=oryginal)
    _potwierdz(k, DZIALALNOSC, ma_przychody=False)
    assert _czesci(usluga.przychody_podatnika(k, _okres_miesiac(2026, 5))) == [(Decimal("0.085"), Decimal("1000"))]


# A12: JDG na skali, najem 2 000, TYLKO_PODATNIK → 2 000 po 8,5 %.
def test_a12_najem_jdg_na_skali_tylko_podatnik(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    k = replace(k, przepisy=PRZEPISY)
    _rozliczenie(k, RozliczenieNajmu.TYLKO_PODATNIK, date(2026, 1, 1))
    _wpis(k, "2026-06-10", "przychod", "4", "2000", zrodlo="najem_prywatny")
    _potwierdz(k, NAJEM, ma_przychody=False)
    assert _czesci(usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))) == [(Decimal("0.085"), Decimal("2000"))]


# A13: jak A12 bez ustalenia najmu → brak rozliczenia najmu.
def test_a13_najem_bez_ustalenia_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    k = replace(k, przepisy=PRZEPISY)
    _wpis(k, "2026-06-10", "przychod", "4", "2000", zrodlo="najem_prywatny")
    _potwierdz(k, NAJEM, ma_przychody=False)
    with pytest.raises(Odmowa) as blad:
        usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))
    assert blad.value.kod == "ryczalt.brak_rozliczenia_najmu"
    assert blad.value.pole == "wspolnik_id"


# A14: P4 5.05 90 000, 5.06 20 000, rabat 15 000 z 20.06; czerwiec: 20 000 − 15 000 = 5 000 po 8,5 %.
def test_a14_rabat_z_czerwca_obniza_wpis_czerwca(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _wpis(k, "2026-05-05", "przychod", "4", "90000")
    _wpis(k, "2026-06-05", "przychod", "4", "20000")
    _wpis(k, "2026-06-20", "zmniejszenie", "4", "-15000")
    _potwierdz(k, DZIALALNOSC, ma_przychody=False)
    assert _czesci(usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))) == [(Decimal("0.085"), Decimal("5000"))]


# A20: P7 towary 1 000 i zbycie auta 40 000 → 41 000 po 3 %, w tym zbycie 40 000.
def test_a20_zbycie_w_tej_samej_stawce_sumuje_sie(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _wpis(k, "2026-03-05", "przychod", "7", "1000")
    _wpis(k, "2026-03-10", "zbycie", "7", "40000")
    wynik = usluga.przychody_podatnika(k, _okres_miesiac(2026, 3))
    assert len(wynik.czesci) == 1
    assert wynik.czesci[0].stawka == Decimal("0.03")
    assert wynik.czesci[0].przychod == Decimal("41000")
    assert wynik.czesci[0].w_tym_zbycie == Decimal("40000")


# A24: P5 1 000 w styczniu 2025 r. → 1 000 po 8,5 %.
def test_a24_najstarszy_okres_2025(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT, date(2025, 1, 1)))
    _wpis(k, "2025-01-10", "przychod", "5", "1000")
    assert _czesci(usluga.przychody_podatnika(k, _okres_miesiac(2025, 1))) == [(Decimal("0.085"), Decimal("1000"))]


# A25: okresy spoza zakresu albo niepełne miesiące odmawiają kodem zły okres.
@pytest.mark.parametrize(
    "okres",
    [
        Okres(date(2024, 12, 1), date(2024, 12, 31)),
        Okres(date(2026, 1, 15), date(2026, 1, 31)),
        Okres(date(2025, 12, 1), date(2026, 1, 31)),
    ],
)
def test_a25_zly_okres(conn: sqlite3.Connection, okres: Okres) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    with pytest.raises(Odmowa) as blad:
        usluga.przychody_podatnika(k, PytaniePrzychodu(okres=okres, wspolnik_id=None))
    assert blad.value.kod == "ryczalt.zly_okres"
    assert blad.value.pole == "okres"


# A26: spółka bez wspólnika, spółka z o.o. i JDG ze wspólnikiem mają swoje kody.
def test_a26_spolka_bez_wspolnika(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(SPOLKA_RYCZALT))
    with pytest.raises(Odmowa) as blad:
        usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))
    assert blad.value.kod == "ryczalt.u_wspolnika"


def test_a26_spolka_zoo(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(SPOLKA_ZOO))
    with pytest.raises(Odmowa) as blad:
        usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))
    assert blad.value.kod == "ryczalt.spolka_zoo"


def test_a26_jdg_ze_wspolnikiem(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    with pytest.raises(Odmowa) as blad:
        usluga.przychody_podatnika(k, PytaniePrzychodu(okres=Okres.miesiac(2026, 6), wspolnik_id="1"))
    assert blad.value.kod == "ryczalt.wspolnik_w_jdg"
    assert blad.value.pole == "wspolnik_id"


# A27: w jednym roku najem TYLKO_PODATNIK w styczniu i CALOSC_PODATNIK w czerwcu → zmiana w roku, także dla stycznia.
def test_a27_calosc_podatnika_z_innym_sposobem_w_roku(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _rozliczenie(k, RozliczenieNajmu.TYLKO_PODATNIK, date(2026, 1, 1), date(2026, 5, 31))
    _rozliczenie(k, RozliczenieNajmu.CALOSC_PODATNIK, date(2026, 6, 1), data_oswiadczenia=date(2026, 6, 1))
    _wpis(k, "2026-01-10", "przychod", "4", "1000", zrodlo="najem_prywatny")
    _wpis(k, "2026-06-10", "przychod", "4", "1000", zrodlo="najem_prywatny")
    _potwierdz(k, NAJEM, ma_przychody=False)
    for okres in (Okres.miesiac(2026, 6), Okres.miesiac(2026, 1)):
        with pytest.raises(Odmowa) as blad:
            usluga.przychody_podatnika(k, PytaniePrzychodu(okres=okres, wspolnik_id=None))
        assert blad.value.kod == "ryczalt.najem_zmiana_w_roku"


# A28: przeniesiony P4 1 000 ze stawką 0,125 → 1 000 po 8,5 % i uwaga o stawce ze starego programu.
def test_a28_stawka_przeniesiona_rozni_sie_od_przepisu(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _wpis(k, "2026-05-10", "przychod", "4", "1000", stawka="0.125")
    _potwierdz(k, DZIALALNOSC, ma_przychody=False)
    wynik = usluga.przychody_podatnika(k, _okres_miesiac(2026, 5))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("1000"))]
    assert len(wynik.uwagi) == 1
    assert "miał w starym programie stawkę 12,5 %, a z przepisu wychodzi 8,5 %." in wynik.uwagi[0]


# A29: P4 działalność 100 000 i najem prywatny 100 000 w tym samym roku: każde źródło ma swój limit.
def test_a29_limity_zrodel_sa_osobne(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _rozliczenie(k, RozliczenieNajmu.TYLKO_PODATNIK, date(2026, 1, 1))
    _wpis(k, "2026-03-10", "przychod", "4", "100000")
    _wpis(k, "2026-03-10", "przychod", "4", "100000", zrodlo="najem_prywatny")
    _potwierdz(k, DZIALALNOSC, ma_przychody=False, do=date(2026, 12, 31))
    _potwierdz(k, NAJEM, ma_przychody=False, do=date(2026, 12, 31))
    wynik = usluga.przychody_podatnika(k, _okres_miesiac(2026, 3))
    assert [(czesc.zrodlo, czesc.stawka, czesc.przychod) for czesc in wynik.czesci] == [
        (DZIALALNOSC, Decimal("0.085"), Decimal("100000")),
        (NAJEM, Decimal("0.085"), Decimal("100000")),
    ]


def _spolka_dwa_okna(conn: sqlite3.Connection) -> tuple[Kontekst, int]:
    """Anna ma 1/2 do 30.06.2026 i 1/4 od 1.07.2026; Beata dopełnia do całości."""
    k, anna, beata = _spolka_dwoje(conn)
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(od=date(2026, 7, 1), wspolnicy=(_udzial(anna, 1, 4), _udzial(beata, 3, 4))),
    )
    return _odswiez(k), anna


# A30: jedna osoba, udział 1/2 do 30.06, 1/4 od 1.07; P5 po 1 000 w czerwcu i lipcu → 500 + 250 = 750.
def test_a30_dwa_okna_udzialu_w_jednym_okresie(conn: sqlite3.Connection) -> None:
    k, anna = _spolka_dwa_okna(conn)
    wid_lipiec = _wspolnik_id(k, anna, date(2026, 7, 15))
    _wpis(k, "2026-06-10", "przychod", "5", "1000")
    _wpis(k, "2026-07-10", "przychod", "5", "1000")
    wynik = usluga.przychody_podatnika(
        k, PytaniePrzychodu(okres=Okres(date(2026, 6, 1), date(2026, 7, 31)), wspolnik_id=wid_lipiec)
    )
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("750"))]


# A31: osoba jak w A30, P4 czerwiec 180 000 (po 1/2: 90 000), lipiec 200 000 (po 1/4: 50 000).
# Lipiec: 10 000 po 8,5 % i 40 000 po 12,5 %, razem 850 + 5 000 = 5 850.
def test_a31_punkt_4_przez_zmiane_udzialu(conn: sqlite3.Connection) -> None:
    k, anna = _spolka_dwa_okna(conn)
    wid_lipiec = _wspolnik_id(k, anna, date(2026, 7, 15))
    _wpis(k, "2026-06-01", "przychod", "4", "180000")
    _wpis(k, "2026-07-01", "przychod", "4", "200000")
    _potwierdz(k, DZIALALNOSC, ma_przychody=False, wspolnik_id=wid_lipiec)
    wynik = usluga.przychody_podatnika(k, PytaniePrzychodu(Okres.miesiac(2026, 7), wid_lipiec))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("10000")), (Decimal("0.125"), Decimal("40000"))]
    podatek = sum((czesc.przychod * czesc.stawka for czesc in wynik.czesci), Decimal(0))
    assert podatek == Decimal("5850")


# A33: spółka, udział 1/2, P5 1 000 i rabat 200 w tym samym miesiącu → (1 000 − 200) / 2 = 400 po 8,5 %.
def test_a33_rabat_przed_udzialem_wspolnika(conn: sqlite3.Connection) -> None:
    k, anna, _ = _spolka_dwoje(conn)
    wid = _wspolnik_id(k, anna, date(2026, 3, 10))
    _wpis(k, "2026-03-10", "przychod", "5", "1000")
    _wpis(k, "2026-03-10", "zmniejszenie", "5", "-200")
    wynik = usluga.przychody_podatnika(k, PytaniePrzychodu(Okres.miesiac(2026, 3), wid))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("400"))]


# A34: JDG na ryczałcie do 14.05.2027, od 15.05 skala i KPiR; P5 1 000 z 5.05, rabat 200 z 10.05 → 800 po 8,5 %.
def test_a34_utrata_ryczaltu_w_srodku_miesiaca(conn: sqlite3.Connection) -> None:
    k = _firma(
        conn,
        (
            OkresCech(okno=Okno(date(2025, 1, 1), date(2027, 5, 14)), cechy=JDG_RYCZALT),
            OkresCech(okno=Okno(date(2027, 5, 15), None), cechy=JDG_KPIR_SKALA),
        ),
    )
    _wpis(k, "2027-05-05", "przychod", "5", "1000")
    _wpis(k, "2027-05-10", "zmniejszenie", "5", "-200")
    assert _czesci(usluga.przychody_podatnika(k, _okres_miesiac(2027, 5))) == [(Decimal("0.085"), Decimal("800"))]


# A35: JDG na skali, najem 1 000 TYLKO_PODATNIK, przeniesiona korekta −400 w tym miesiącu → 600 po 8,5 %, z uwagą.
def test_a35_przeniesiona_korekta_najmu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    k = replace(k, przepisy=PRZEPISY)
    _rozliczenie(k, RozliczenieNajmu.TYLKO_PODATNIK, date(2026, 1, 1))
    _wpis(k, "2026-06-10", "przychod", "4", "1000", zrodlo="najem_prywatny")
    _wpis(k, "2026-06-10", "zmniejszenie", "4", "-400", zrodlo="najem_prywatny", stawka="0.085")
    _potwierdz(k, NAJEM, ma_przychody=False)
    wynik = usluga.przychody_podatnika(k, _okres_miesiac(2026, 6))
    assert _czesci(wynik) == [(Decimal("0.085"), Decimal("600"))]
    assert UWAGA_NAJEM in wynik.uwagi


# A36: 2027, P4 działalność 100 000 w marcu (powiązany), dodatnia różnica 50 w kwietniu (powiązany) → 50 po 15 %.
def test_a36_nadwyzka_od_podmiotu_powiazanego_w_2027(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    _wpis(k, "2027-03-01", "przychod", "4", "100000", powiazany=True)
    _wpis(k, "2027-04-01", "roznica_kursowa", "4", "50", powiazany=True)
    _potwierdz(k, DZIALALNOSC, ma_przychody=False, rok=2027, do=date(2027, 12, 31))
    assert _czesci(usluga.przychody_podatnika(k, PytaniePrzychodu(Okres.miesiac(2027, 4), None))) == [
        (Decimal("0.15"), Decimal("50"))
    ]


# A40: czesci_wpisow w 2026: P4 95 000 (10.01), P4 10 000 (10.02), P5 1 000 (1.03) ze zmniejszeniem 400.
# Cztery pozycje: 95 000 po 8,5 %; 5 000 po 8,5 % i 5 000 po 12,5 % z tym samym wpis_id; 600 po 8,5 %.
def test_a40_czesci_wpisow_dziela_wpis_punktu_4_na_dwie_pozycje(conn: sqlite3.Connection) -> None:
    k = _firma(conn, _od(JDG_RYCZALT))
    pierwszy = _wpis(k, "2026-01-10", "przychod", "4", "95000")
    drugi = _wpis(k, "2026-02-10", "przychod", "4", "10000")
    trzeci = _wpis(k, "2026-03-01", "przychod", "5", "1000")
    _wpis(k, "2026-03-01", "zmniejszenie", "5", "-400")
    _potwierdz(k, DZIALALNOSC, ma_przychody=False)
    czesci = usluga.czesci_wpisow(k, PytaniePrzychodu(Okres.rok(2026), None))
    assert [(czesc.wpis_id, czesc.stawka, czesc.przychod) for czesc in czesci] == [
        (pierwszy, Decimal("0.085"), Decimal("95000")),
        (drugi, Decimal("0.085"), Decimal("5000")),
        (drugi, Decimal("0.125"), Decimal("5000")),
        (trzeci, Decimal("0.085"), Decimal("600")),
    ]
