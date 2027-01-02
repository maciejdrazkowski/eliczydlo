"""Decyzje organu i raty: usługa, baza i operacje. Oczekiwane wartości z przykładów usługi N11-1-5 (5-10 do 5-34)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import usluga_decyzja as usluga
from eliczydlo.moduly.ordynacja.dane_decyzja import (
    NosicielRat,
    NowaRata,
    WycofajDecyzje,
    Zobowiazanie67a,
    ZapiszDecyzje,
)
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.ordynacja.operacje import OPERACJE
from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

# Raty z przykładu 5-10: trzy po 1 000 zł. Daty terminów są fikcyjne, ważne są tylko kwoty i kolejność.
RATY_TRZY = (
    NowaRata(nr=1, termin_podany=date(2026, 6, 22), kwota=Decimal("1000")),
    NowaRata(nr=2, termin_podany=date(2026, 7, 20), kwota=Decimal("1000")),
    NowaRata(nr=3, termin_podany=date(2026, 8, 20), kwota=Decimal("1000")),
)


BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PESEL_ANNY = "85030700009"
PESEL_BEATY = "44051401458"


@dataclass(frozen=True, slots=True)
class _OsobaTestowa:
    imie: str
    nazwisko: str


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "decyzja.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture(autouse=True)
def osoby(monkeypatch: pytest.MonkeyPatch) -> None:
    # Wspólnicy i osoby leżą w tabelach rdzenia, których ten test nie zakłada. Numer wspólnika + 10 to numer osoby.
    def wspolnik(k: Kontekst, wspolnik_id: str | None) -> int | None:
        return None if wspolnik_id is None else 10 + int(wspolnik_id)

    def osoba(k: Kontekst, osoba_id: int) -> _OsobaTestowa:
        return _OsobaTestowa(imie="Osoba", nazwisko=f"numer {osoba_id}")

    monkeypatch.setattr(usluga, "osoba_wspolnika", wspolnik)
    monkeypatch.setattr(usluga, "osoba", osoba)


def _firma(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Firma:
    cechy = Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.ZWOLNIONY)
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )


def _kontekst(conn: sqlite3.Connection, firma: Firma | None = None) -> Kontekst:
    k = replace(kontekst_testowy(conn), przepisy=PRZEPISY)
    return k if firma is None else replace(k, firma=firma)


def _zoo(conn: sqlite3.Connection) -> Kontekst:
    return _kontekst(conn, _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT))


def _spolka_cywilna(conn: sqlite3.Connection) -> Kontekst:
    return _kontekst(conn, _firma(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW))


def _zapisz(
    k: Kontekst,
    *,
    zobowiazanie: Zobowiazanie67a = Zobowiazanie67a.ZALICZKA_CIT,
    okres: str = "2026-05",
    kwota: Decimal = Decimal("3000"),
    raty: tuple[NowaRata, ...] = RATY_TRZY,
    rodzaj: RodzajUlgi = RodzajUlgi.PODATEK,
    wspolnik_id: str | None = None,
    osoba_id: int | None = None,
    data_decyzji: date = date(2026, 6, 1),
    termin_pierwotny: date = date(2026, 6, 22),
) -> int:
    polecenie = ZapiszDecyzje(
        zobowiazanie=zobowiazanie,
        okres=okres,
        wspolnik_id=wspolnik_id,
        rodzaj=rodzaj,
        wniosek=None,
        data_decyzji=data_decyzji,
        doreczono=None,
        kwota=kwota,
        oplata_prolongacyjna=None,
        termin_pierwotny=termin_pierwotny,
        raty=raty,
        uwagi=None,
        osoba_id=osoba_id,
    )
    return usluga.zapisz_decyzje(k, polecenie)


def _osoba(k: Kontekst, imie: str, pesel: str) -> int:
    # Decyzja wskazuje osobę kluczem obcym, więc osoba musi leżeć w bazie, a nie tylko w podmianie odczytu.
    return usluga_osoby.zapisz_osobe(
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


def _wplac(conn: sqlite3.Connection, rata_id: int, dzien: date, kwota: str, koryguje: int | None = None) -> int:
    # Wpłaty na raty pisze osobna usługa N11-1-10. Tu wiersz dopisuje test, zachowując reguły schematu.
    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO decyzja_organu_wplata "
            "(rata_id, data, kwota_gr, utworzono, rodzaj_zapisu, koryguje_id, powod_korekty) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                rata_id,
                dzien.isoformat(),
                int(Decimal(kwota) * 100),
                "2026-06-10T12:00:00",
                "pierwotny" if koryguje is None else "storno",
                koryguje,
                None if koryguje is None else "Pomyłka w wpłacie",
            ),
        )
    return int(kursor.lastrowid or 0)


def _id_rat(k: Kontekst, decyzja_id: int) -> tuple[int, ...]:
    return tuple(rata.id for rata in usluga.raty(k, NosicielRat.DECYZJA_ORGANU, decyzja_id))


# 5-10: zapis CIT zaliczki 2026-05 na 3 000 w trzech ratach po 1 000, raty są na liście zobowiązań.
def test_5_10_zapis_zaliczki_cit_daje_trzy_raty_na_liscie(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    _zapisz(k)
    zobowiazania = usluga.zobowiazania_rat(k, Okres.rok(2026))
    assert [z.kwota for z in zobowiazania] == [Decimal("1000")] * 3
    assert [z.nazwa for z in zobowiazania] == [
        "Rata 1 z 3: zaliczka CIT za 2026-05, pierwotny termin 22.06.2026",
        "Rata 2 z 3: zaliczka CIT za 2026-05, pierwotny termin 22.06.2026",
        "Rata 3 z 3: zaliczka CIT za 2026-05, pierwotny termin 22.06.2026",
    ]
    assert all(z.klucz == "ordynacja.rata" and z.encja == "rata" for z in zobowiazania)


# 5-11: ta sama decyzja drugi raz to odmowa o decyzji, która już jest.
def test_5_11_druga_decyzja_tego_samego_zobowiazania_i_okresu_to_decyzja_jest(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    _zapisz(k)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k)
    assert blad.value.kod == "ordynacja.decyzja_jest"
    assert blad.value.pole == "okres"


# 5-12: po wycofaniu pierwszej decyzji zapis tej samej wraca.
def test_5_12_po_wycofaniu_zapis_jest_znowu_mozliwy(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    pierwsza = _zapisz(k)
    usluga.wycofaj_decyzje(k, WycofajDecyzje(decyzja_id=pierwsza, powod="Błędny wpis"))
    assert usluga.decyzje(k).wiersze == ()
    assert _zapisz(k) != pierwsza


# 5-13: suma rat 2 999,99 przy kwocie 3 000 to ordynacja.raty_suma.
def test_5_13_suma_rat_rozni_sie_od_kwoty(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    raty = (
        NowaRata(nr=1, termin_podany=date(2026, 6, 22), kwota=Decimal("1000")),
        NowaRata(nr=2, termin_podany=date(2026, 7, 20), kwota=Decimal("1999.99")),
    )
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, raty=raty)
    assert blad.value.kod == "ordynacja.raty_suma"
    assert blad.value.pole == "raty"


# 5-14: termin 31.10.2026 (sobota) przesuwa się na poniedziałek 2.11.2026.
def test_5_14_termin_raty_w_sobote_przesuwa_sie_na_poniedzialek(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    decyzja_id = _zapisz(
        k,
        zobowiazanie=Zobowiazanie67a.CIT_BUDYNKI,
        okres="2026-10",
        kwota=Decimal("3000"),
        raty=(NowaRata(nr=1, termin_podany=date(2026, 10, 31), kwota=Decimal("3000")),),
        termin_pierwotny=date(2026, 10, 31),
    )
    rata = usluga.rata(k, _id_rat(k, decyzja_id)[0])
    assert rata.rata.termin_podany == date(2026, 10, 31)
    assert rata.rata.termin == date(2026, 11, 2)


# 5-17: pierwsza rata zapłacona; zostało 0 i załatwiona, raty 2 i 3 po 1 000 (pozycja podatku 0 to rachunek wołającego).
def test_5_17_zostalo_i_zalatwiono_po_wplacie_pierwszej_raty(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    decyzja_id = _zapisz(k)
    _wplac(conn, _id_rat(k, decyzja_id)[0], date(2026, 6, 10), "1000")
    zobowiazania = usluga.zobowiazania_rat(k, Okres.rok(2026))
    assert [(z.zostalo, z.zalatwiono) for z in zobowiazania] == [
        (Decimal("0"), date(2026, 6, 10)),
        (Decimal("1000"), None),
        (Decimal("1000"), None),
    ]


# 5-18: po stornie wpłaty rata 1 ma zostało 1 000 i nie jest załatwiona.
def test_5_18_storno_wplaty_wraca_do_zostalo(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    decyzja_id = _zapisz(k)
    pierwsza = _id_rat(k, decyzja_id)[0]
    wplata = _wplac(conn, pierwsza, date(2026, 6, 10), "1000")
    _wplac(conn, pierwsza, date(2026, 6, 30), "-1000", koryguje=wplata)
    pierwsze = usluga.zobowiazania_rat(k, Okres.rok(2026))[0]
    assert pierwsze.zostalo == Decimal("1000")
    assert pierwsze.zalatwiono is None


# 5-19: wycofanie decyzji z wpłatą to ordynacja.decyzja_ma_wplaty.
def test_5_19_wycofanie_z_wplata_daje_odmowe(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    decyzja_id = _zapisz(k)
    _wplac(conn, _id_rat(k, decyzja_id)[0], date(2026, 6, 10), "1000")
    with pytest.raises(Odmowa) as blad:
        usluga.wycofaj_decyzje(k, WycofajDecyzje(decyzja_id=decyzja_id, powod="Błędny wpis"))
    assert blad.value.kod == "ordynacja.decyzja_ma_wplaty"
    assert blad.value.pole == "decyzja_id"


# 5-20: terminy malejące, numer powtórzony, kwota 0 i drugi zapis rat na tej samej decyzji.
def test_5_20_bledy_rat_maja_swoje_kody(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    malejace = (
        NowaRata(nr=1, termin_podany=date(2026, 7, 20), kwota=Decimal("1000")),
        NowaRata(nr=2, termin_podany=date(2026, 6, 22), kwota=Decimal("1000")),
        NowaRata(nr=3, termin_podany=date(2026, 8, 20), kwota=Decimal("1000")),
    )
    with pytest.raises(Odmowa) as kolejnosc:
        _zapisz(k, raty=malejace)
    assert kolejnosc.value.kod == "ordynacja.raty_kolejnosc"
    assert kolejnosc.value.pole == "raty.1.termin_podany"

    powtorzony = (
        NowaRata(nr=1, termin_podany=date(2026, 6, 22), kwota=Decimal("1000")),
        NowaRata(nr=1, termin_podany=date(2026, 7, 20), kwota=Decimal("1000")),
        NowaRata(nr=3, termin_podany=date(2026, 8, 20), kwota=Decimal("1000")),
    )
    with pytest.raises(Odmowa) as numer:
        _zapisz(k, raty=powtorzony)
    assert numer.value.kod == "ordynacja.raty_numer"
    assert numer.value.pole == "raty.1.nr"

    zerowa = (
        NowaRata(nr=1, termin_podany=date(2026, 6, 22), kwota=Decimal("0")),
        NowaRata(nr=2, termin_podany=date(2026, 7, 20), kwota=Decimal("3000")),
    )
    with pytest.raises(Odmowa) as kwota:
        _zapisz(k, raty=zerowa)
    assert kwota.value.kod == "ordynacja.kwota_raty"
    assert kwota.value.pole == "raty.0.kwota"

    decyzja_id = _zapisz(k, zobowiazanie=Zobowiazanie67a.CIT_BUDYNKI, okres="2026-11", kwota=Decimal("1750"),
                         raty=(NowaRata(nr=1, termin_podany=date(2026, 12, 20), kwota=Decimal("1750")),))
    with pytest.raises(Odmowa) as zapis:
        with transakcja(conn):
            usluga.zapisz_raty_w_transakcji(k, NosicielRat.DECYZJA_ORGANU, decyzja_id, RATY_TRZY)
    assert zapis.value.kod == "ordynacja.raty_sa"


# 5-21: VAT z okresem 2026 to ordynacja.decyzja_okres; VAT z rodzajem SKLADKA to ordynacja.decyzja_rodzaj.
def test_5_21_okres_i_rodzaj_nie_pasuja_do_zobowiazania(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    with pytest.raises(Odmowa) as okres:
        _zapisz(k, zobowiazanie=Zobowiazanie67a.VAT, okres="2026")
    assert okres.value.kod == "ordynacja.decyzja_okres"
    assert okres.value.pole == "okres"

    with pytest.raises(Odmowa) as rodzaj:
        _zapisz(k, zobowiazanie=Zobowiazanie67a.VAT, okres="2026-05", rodzaj=RodzajUlgi.SKLADKA)
    assert rodzaj.value.kod == "ordynacja.decyzja_rodzaj"
    assert rodzaj.value.pole == "rodzaj"


# 5-22: pierwotny termin płatności jest polem wymaganym w operacji, więc pusty formularz się zatrzymuje.
def test_5_22_pierwotny_termin_jest_polem_wymaganym(conn: sqlite3.Connection) -> None:
    pola = next(operacja.pola for operacja in OPERACJE if operacja.klucz == "ordynacja.decyzja_dodaj")
    pole = next(pole for pole in pola if pole.nazwa == "termin_pierwotny")
    assert pole.nieobowiazkowe is False


# 5-23: zaliczka 3 000 zapłacona trzema ratami daje zaplacono_ratami 3 000.
def test_5_23_zaplacono_ratami_sumuje_naleznosc_zaplacona(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA))
    decyzja_id = _zapisz(k, zobowiazanie=Zobowiazanie67a.ZALICZKA_PIT, okres="2026-12")
    for rata_id, dzien in zip(_id_rat(k, decyzja_id), (date(2026, 6, 10), date(2026, 7, 10), date(2026, 8, 10))):
        _wplac(conn, rata_id, dzien, "1000")
    assert usluga.zaplacono_ratami(k, Zobowiazanie67a.ZALICZKA_PIT, Okres.miesiac(2026, 12)) == Decimal("3000")


# 5-24: należność 3 000, rata 2 zapłacona, raty 1 i 3 nie: objęte 3 000, zostało 1 000, 0 i 1 000.
def test_5_24_objete_i_zostalo_przy_jednej_zaplaconej_racie(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    decyzja_id = _zapisz(k)
    _wplac(conn, _id_rat(k, decyzja_id)[1], date(2026, 7, 10), "1000")
    assert usluga.objete_decyzja(k, Zobowiazanie67a.ZALICZKA_CIT, Okres.miesiac(2026, 5)) == Decimal("3000")
    assert [z.zostalo for z in usluga.zobowiazania_rat(k, Okres.rok(2026))] == [
        Decimal("1000"),
        Decimal("0"),
        Decimal("1000"),
    ]


# 5-25: zaległość 10 000 z odsetkami 500 w dwóch ratach po 5 250 (odsetki 250): objęte 10 000, zapłacone pierwszą 5 000.
def test_5_25_zaleglosc_z_odsetkami_w_racie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    decyzja_id = _zapisz(
        k,
        zobowiazanie=Zobowiazanie67a.VAT,
        okres="2026-01",
        kwota=Decimal("10500"),
        rodzaj=RodzajUlgi.ZALEGLOSC,
        raty=(
            NowaRata(nr=1, termin_podany=date(2026, 6, 22), kwota=Decimal("5250"), w_tym_odsetki=Decimal("250")),
            NowaRata(nr=2, termin_podany=date(2026, 7, 20), kwota=Decimal("5250"), w_tym_odsetki=Decimal("250")),
        ),
    )
    _wplac(conn, _id_rat(k, decyzja_id)[0], date(2026, 6, 10), "5250")
    assert usluga.objete_decyzja(k, Zobowiazanie67a.VAT, Okres.miesiac(2026, 1)) == Decimal("10000")
    assert usluga.zaplacono_ratami(k, Zobowiazanie67a.VAT, Okres.miesiac(2026, 1)) == Decimal("5000")


# 5-26: spółka cywilna, dwóch wspólników, ZALICZKA_PIT 2026-01: obie decyzje zapisane, każda objęta osobno.
def test_5_26_dwoch_wspolnikow_ma_osobne_decyzje(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    spolka = _spolka_cywilna(conn)
    osoby_wspolnikow = {"1": _osoba(spolka, "Anna", PESEL_ANNY), "2": _osoba(spolka, "Beata", PESEL_BEATY)}

    def osoba_wspolnika(_k: Kontekst, wspolnik_id: str | None) -> int | None:
        return None if wspolnik_id is None else osoby_wspolnikow[wspolnik_id]

    monkeypatch.setattr(usluga, "osoba_wspolnika", osoba_wspolnika)
    raty = (NowaRata(nr=1, termin_podany=date(2026, 5, 20), kwota=Decimal("1000")),)
    for wspolnik in ("1", "2"):
        _zapisz(
            spolka,
            zobowiazanie=Zobowiazanie67a.ZALICZKA_PIT,
            okres="2026-01",
            kwota=Decimal("1000"),
            raty=raty,
            wspolnik_id=wspolnik,
            termin_pierwotny=date(2026, 5, 20),
        )
    styczen = Okres.miesiac(2026, 1)
    assert usluga.objete_decyzja(spolka, Zobowiazanie67a.ZALICZKA_PIT, styczen, wspolnik_id="1") == Decimal("1000")
    assert usluga.objete_decyzja(spolka, Zobowiazanie67a.ZALICZKA_PIT, styczen, wspolnik_id="2") == Decimal("1000")
    assert len(usluga.decyzje(spolka).wiersze) == 2


def test_5_26_decyzja_bez_wspolnika_w_spolce_cywilnej_to_odmowa(conn: sqlite3.Connection) -> None:
    spolka = _spolka_cywilna(conn)
    with pytest.raises(Odmowa) as blad:
        _zapisz(spolka, zobowiazanie=Zobowiazanie67a.ZALICZKA_PIT, okres="2026-01")
    assert blad.value.kod == "ordynacja.decyzja_bez_wspolnika"
    assert blad.value.pole == "wspolnik_id"


# 5-27: decyzja na 2 000 z należności VAT 3 000: objęte 2 000 i raty razem 2 000.
def test_5_27_decyzja_obejmuje_tylko_czesc_zobowiazania(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    _zapisz(
        k,
        zobowiazanie=Zobowiazanie67a.VAT,
        okres="2026-01",
        kwota=Decimal("2000"),
        raty=(
            NowaRata(nr=1, termin_podany=date(2026, 6, 22), kwota=Decimal("1000")),
            NowaRata(nr=2, termin_podany=date(2026, 7, 20), kwota=Decimal("1000")),
        ),
    )
    assert usluga.objete_decyzja(k, Zobowiazanie67a.VAT, Okres.miesiac(2026, 1)) == Decimal("2000")


# 5-28: RYCZALT za II kwartał 2026 zapisuje się pod okresem 2026-06.
def test_5_28_okres_ryczaltu_za_kwartal_to_ostatni_miesiac(conn: sqlite3.Connection) -> None:
    assert usluga.okres_zobowiazania(Zobowiazanie67a.RYCZALT, Okres.kwartal(2026, 2)) == "2026-06"


# 5-29: decyzja z 10.04.2026, raty 30.06, 31.07 i 31.08.2026: wydano 10.04, ostatni termin 31.08.
def test_5_29_decyzja_ulgi_ma_dzien_wydania_i_ostatni_termin(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    _zapisz(
        k,
        zobowiazanie=Zobowiazanie67a.VAT,
        okres="2026-01",
        data_decyzji=date(2026, 4, 10),
        termin_pierwotny=date(2026, 6, 30),
        raty=(
            NowaRata(nr=1, termin_podany=date(2026, 6, 30), kwota=Decimal("1000")),
            NowaRata(nr=2, termin_podany=date(2026, 7, 31), kwota=Decimal("1000")),
            NowaRata(nr=3, termin_podany=date(2026, 8, 31), kwota=Decimal("1000")),
        ),
        kwota=Decimal("3000"),
    )
    ulgi = usluga.decyzje_ulgi(k, Zobowiazanie67a.VAT, Okres.miesiac(2026, 1))
    assert [(u.wydano, u.ostatni_termin) for u in ulgi] == [(date(2026, 4, 10), date(2026, 8, 31))]


# 5-30: rata 1 000 z odsetkami 1 000,01 to ordynacja.odsetki_raty.
def test_5_30_odsetki_wieksze_od_raty_to_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    raty = (NowaRata(nr=1, termin_podany=date(2026, 6, 22), kwota=Decimal("1000"), w_tym_odsetki=Decimal("1000.01")),)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, kwota=Decimal("1000"), raty=raty)
    assert blad.value.kod == "ordynacja.odsetki_raty"
    assert blad.value.pole == "raty.0.w_tym_odsetki"


# 5-31: rata przeniesiona bez podziału: objete_decyzja to ordynacja.podzial_raty_nieznany, a rata jest na liście.
def test_5_31_rata_bez_podzialu_jest_na_liscie_a_objete_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO decyzja_organu (zobowiazanie, okres, rodzaj, data_decyzji, kwota_gr, termin_pierwotny, utworzono) "
            "VALUES ('vat', '2026-03', 'podatek', '2026-04-10', 100000, '2026-05-20', '2026-04-10T12:00:00')"
        )
        decyzja_id = int(kursor.lastrowid or 0)
        conn.execute(
            "INSERT INTO rata (decyzja_organu_id, nr, termin_podany, termin, kwota_gr, w_tym_odsetki_gr, utworzono) "
            "VALUES (?, 1, '2026-05-20', '2026-05-20', 100000, NULL, '2026-04-10T12:00:00')",
            (decyzja_id,),
        )
    zobowiazania = usluga.zobowiazania_rat(k, Okres.miesiac(2026, 5))
    assert [z.kwota for z in zobowiazania] == [Decimal("1000")]
    with pytest.raises(Odmowa) as blad:
        usluga.objete_decyzja(k, Zobowiazanie67a.VAT, Okres.miesiac(2026, 3))
    assert blad.value.kod == "ordynacja.podzial_raty_nieznany"


# 5-32: sp. z o.o., CIT od budynków 2026-11, należność 1 750 w jednej racie: objęte 1 750, rata na liście.
def test_5_32_jedna_rata_objeta_cala_kwota(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    _zapisz(
        k,
        zobowiazanie=Zobowiazanie67a.CIT_BUDYNKI,
        okres="2026-11",
        kwota=Decimal("1750"),
        raty=(NowaRata(nr=1, termin_podany=date(2026, 12, 20), kwota=Decimal("1750")),),
        termin_pierwotny=date(2026, 12, 20),
    )
    assert usluga.objete_decyzja(k, Zobowiazanie67a.CIT_BUDYNKI, Okres.miesiac(2026, 11)) == Decimal("1750")
    assert len(usluga.zobowiazania_rat(k, Okres.rok(2026))) == 1


# 5-33: sp. z o.o., jedyny wspólnik osoba_id=7, składka 400 w racie; wspolnik_id i osoba_id naraz to odmowa.
def test_5_33_osoba_skladek_jedynego_wspolnika(conn: sqlite3.Connection) -> None:
    k = _zoo(conn)
    osoba_id = _osoba(k, "Anna", PESEL_ANNY)
    _zapisz(
        k,
        zobowiazanie=Zobowiazanie67a.SKLADKA_ZDROWOTNA,
        okres="2026-03",
        kwota=Decimal("400"),
        raty=(NowaRata(nr=1, termin_podany=date(2026, 5, 20), kwota=Decimal("400")),),
        rodzaj=RodzajUlgi.SKLADKA,
        osoba_id=osoba_id,
        termin_pierwotny=date(2026, 5, 20),
    )
    marzec = Okres.miesiac(2026, 3)
    assert usluga.objete_decyzja(k, Zobowiazanie67a.SKLADKA_ZDROWOTNA, marzec, osoba_id=osoba_id) == Decimal("400")
    assert usluga.objete_decyzja(k, Zobowiazanie67a.SKLADKA_ZDROWOTNA, marzec) == Decimal("0")
    with pytest.raises(Odmowa) as odczyt:
        usluga.objete_decyzja(k, Zobowiazanie67a.SKLADKA_ZDROWOTNA, marzec, wspolnik_id="1", osoba_id=osoba_id)
    assert odczyt.value.kod == "ordynacja.decyzja_dwie_osoby"
    with pytest.raises(Odmowa) as zapis:
        _zapisz(
            k,
            zobowiazanie=Zobowiazanie67a.ZUS_DRA,
            okres="2026-04",
            kwota=Decimal("400"),
            raty=(NowaRata(nr=1, termin_podany=date(2026, 5, 20), kwota=Decimal("400")),),
            rodzaj=RodzajUlgi.SKLADKA,
            wspolnik_id="1",
            osoba_id=osoba_id,
        )
    assert zapis.value.kod == "ordynacja.decyzja_dwie_osoby"


# 5-34: decyzja VAT pod 2026-03 na 900 jest objęta przez I kwartał 2026.
def test_5_34_decyzja_pod_ostatnim_miesiacem_kwartalu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    _zapisz(
        k,
        zobowiazanie=Zobowiazanie67a.VAT,
        okres="2026-03",
        kwota=Decimal("900"),
        raty=(NowaRata(nr=1, termin_podany=date(2026, 5, 20), kwota=Decimal("900")),),
        termin_pierwotny=date(2026, 5, 20),
    )
    assert usluga.okres_zobowiazania(Zobowiazanie67a.VAT, Okres.kwartal(2026, 1)) == "2026-03"
    assert usluga.objete_decyzja(k, Zobowiazanie67a.VAT, Okres.kwartal(2026, 1)) == Decimal("900")


def test_operacje_decyzji_sa_zarejestrowane() -> None:
    klucze = {operacja.klucz for operacja in OPERACJE}
    assert {"ordynacja.decyzje", "ordynacja.decyzja_dodaj", "ordynacja.decyzja_wycofaj"} <= klucze


@dataclass(frozen=True, slots=True)
class _OsobaFirmy:
    id: int
    imie: str
    nazwisko: str
    wycofana: bool


def test_osoba_id_w_formularzu_to_wybor_osob_spolki_zoo(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    osoby = (
        _OsobaFirmy(id=7, imie="Anna", nazwisko="Fikcyjna", wycofana=False),
        _OsobaFirmy(id=9, imie="Jan", nazwisko="Testowy", wycofana=True),
    )
    monkeypatch.setattr(usluga_osoby, "osoby", lambda k, rola: osoby)
    pola = next(operacja.pola for operacja in OPERACJE if operacja.klucz == "ordynacja.decyzja_dodaj")
    pole = next(pole for pole in pola if pole.nazwa == "osoba_id")

    # Formularz pokazuje wybór osoby, nie pole z numerem, a wycofana osoba nie wchodzi na listę.
    assert pole.wybory is not None
    assert pole.wybory(_zoo(conn), date(2026, 6, 1)) == (("7", "Anna Fikcyjna"),)
    zoo = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.ZWOLNIONY)
    jdg = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
    assert pole.gdy.pasuje(zoo)
    assert not pole.gdy.pasuje(jdg)
