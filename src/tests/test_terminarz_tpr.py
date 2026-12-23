"""Przypomnienie o informacji TPR w terminarzu.

JDG (art. 23zf ust. 1 pkt 2 ustawy o PIT): rok ze znacznikiem TP → termin
30.11.R+1 (przesuwany na dzień roboczy), rok bez znacznika → brak.

Spółka (art. 11t ust. 1 ustawy o CIT): okres obrotowy ze sprzedażą TP → termin
koniec jedenastego miesiąca po `data_do` okresu, bez sprzedaży TP → brak,
sprzedaż TP poza okresami → brak z powodem."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi.model import OkresObrotowy
from eliczydlo.terminarz import najblizsze, tpr_jdg, tpr_spolka
from eliczydlo.uslugi import tpr as uslugi_tpr


def _cfg(forma_prawna: str | None) -> Konfiguracja:
    firma: dict[str, Any] = {} if forma_prawna is None else {"forma_prawna": forma_prawna}
    return cast(Konfiguracja, SimpleNamespace(dane_surowe={"firma": firma}))


@pytest.fixture
def conn(tmp_path: Path):
    # Prawdziwy schemat z migracji: zapytanie łączy rejestr z fakturą (korekty).
    c = db.polacz(tmp_path / "eliczydlo.db")
    db.migruj(c)
    yield c
    c.close()


def _wstaw(c: sqlite3.Connection, okres: str, tp: int, *, korekta_do: int | None = None) -> int:
    """Wiersz rejestru sprzedaży z fakturą; `korekta_do` = id faktury korygowanej
    (wtedy seria FK, TypKorekty=2). Zwraca id faktury."""
    seria = "FK" if korekta_do is not None else "FV"
    rok = int(okres[:4])
    nr = c.execute(
        "SELECT COUNT(*) + 1 FROM faktura_sprzedazy WHERE seria = ? AND rok = ?", (seria, rok)
    ).fetchone()[0]
    numer = f"{seria}/{rok}/{nr}"
    fid = c.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria, koryguje_fakture_id, "
        "typ_korekty) VALUES (?, ?, ?, ?, ?, ?)",
        (numer, rok, nr, seria, korekta_do, 2 if korekta_do is not None else None),
    ).lastrowid
    c.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, tp) "
        "VALUES (?, ?, '1111111111', 'Nabywca', ?, ?, ?)",
        (okres, fid, numer, f"{okres}-15", tp),
    )
    assert fid is not None
    return fid


def _tpr(od: date, terminy: list[tuple[date, str]]):
    return najblizsze(od, reguly_cykliczne=(), terminy_jednorazowe=terminy)


def test_rok_ze_znacznikiem_tp_daje_pozycje_30_11_nastepnego_roku(conn):
    _wstaw(conn, "2026-03", 1)
    terminy = _tpr(date(2026, 10, 27), uslugi_tpr.terminy_tpr(_cfg("jdg"), conn))
    assert len(terminy) == 1
    assert terminy[0].data == date(2027, 11, 30)  # wtorek, bez przesunięcia
    assert terminy[0].data_ustawowa == date(2027, 11, 30)
    assert terminy[0].opis.startswith("Informacja TPR za 2026 r.")
    assert "znacznik TP" in terminy[0].opis


def test_rok_bez_znacznika_tp_nie_daje_pozycji(conn):
    _wstaw(conn, "2026-03", 0)
    assert uslugi_tpr.terminy_tpr(_cfg("jdg"), conn) == []


def test_tylko_lata_ze_znacznikiem(conn):
    _wstaw(conn, "2025-12", 1)
    _wstaw(conn, "2026-01", 0)
    _wstaw(conn, "2027-02", 1)
    _wstaw(conn, "2027-05", 1)
    assert uslugi_tpr.lata_ze_znacznikiem_tp(conn) == [2025, 2027]
    daty = [d for d, _ in uslugi_tpr.terminy_tpr(_cfg("jdg"), conn)]
    assert daty == [date(2026, 11, 30), date(2028, 11, 30)]


def test_korekta_z_tp_w_kolejnym_roku_nie_daje_terminu_za_ten_rok(conn):
    pierwotna = _wstaw(conn, "2026-12", 1)
    _wstaw(conn, "2027-01", 1, korekta_do=pierwotna)  # korekta in minus, TypKorekty=2
    assert uslugi_tpr.lata_ze_znacznikiem_tp(conn) == [2026]
    daty = [d for d, _ in uslugi_tpr.terminy_tpr(_cfg("jdg"), conn)]
    assert daty == [date(2027, 11, 30)]


def test_brak_pola_forma_prawna_to_tor_jdg(conn):
    _wstaw(conn, "2026-03", 1)
    assert len(uslugi_tpr.terminy_tpr(_cfg(None), conn)) == 1


def test_spolka_nie_dostaje_terminu_w_torze_jdg(conn):
    _wstaw(conn, "2026-03", 1)
    assert uslugi_tpr.terminy_tpr(_cfg("sp_zoo"), conn) == []


def _okres(nazwa: str, od: date, do: date) -> OkresObrotowy:
    return OkresObrotowy(id=1, nazwa=nazwa, data_od=od, data_do=do, status="otwarty")


def test_spolka_rok_kalendarzowy_z_tp_ma_termin_30_11_za_rok_plus_dwa(conn):
    # Spółka, rok 2027, sprzedaż z TP. Koniec 11. miesiąca po 31.12.2027 to
    # 30.11.2028, czwartek, bez przesunięcia.
    _wstaw(conn, "2027-03", 1)
    okresy = [_okres("2027", date(2027, 1, 1), date(2027, 12, 31))]
    terminy, bez_okresu = uslugi_tpr.terminy_tpr_spolki(conn, okresy)
    assert bez_okresu is None
    # Rok okresu wchodzi do polecenia odnotowania (`zlozenia dodaj --okres`), więc niesie go każdy termin.
    assert [(d, rok) for d, _, rok in terminy] == [(date(2028, 11, 30), "2027")]
    assert date(2028, 11, 30).weekday() == 3
    wynik = _tpr(date(2028, 1, 10), [(d, opis) for d, opis, _rok in terminy])
    assert wynik[0].data == date(2028, 11, 30)
    assert "Informacja TPR za okres obrotowy „2027”" in wynik[0].opis
    assert "przekroczono progi dokumentacyjne (art. 11k ust. 2 i 2a" in wynik[0].opis


def test_spolka_rok_obrotowy_1_07_do_30_06_ma_termin_31_05(conn):
    # Okres 1.07.2027 do 30.06.2028 z TP. Koniec 11. miesiąca po 30.06.2028 to
    # 31.05.2029, czwartek.
    _wstaw(conn, "2028-02", 1)
    okresy = [_okres("2027/2028", date(2027, 7, 1), date(2028, 6, 30))]
    terminy, bez_okresu = uslugi_tpr.terminy_tpr_spolki(conn, okresy)
    assert bez_okresu is None
    assert [d for d, *_ in terminy] == [date(2029, 5, 31)]
    assert date(2029, 5, 31).weekday() == 3


def test_spolka_bez_tp_nie_ma_pozycji(conn):
    # Spółka bez TP nie dostaje ani terminu, ani braku.
    _wstaw(conn, "2027-03", 0)
    okresy = [_okres("2027", date(2027, 1, 1), date(2027, 12, 31))]
    assert uslugi_tpr.terminy_tpr_spolki(conn, okresy) == ([], None)


def test_spolka_sprzedaz_tp_poza_okresem_daje_brak_z_data(conn):
    _wstaw(conn, "2026-03", 1)
    okresy = [_okres("2027", date(2027, 1, 1), date(2027, 12, 31))]
    assert uslugi_tpr.terminy_tpr_spolki(conn, okresy) == ([], date(2026, 3, 15))


def test_spolka_rok_terminu_z_wczesniejszej_z_dat_wystawienia_i_sprzedazy(conn):
    # Wystawiona 30.12.2027, sprzedana 5.01.2028: przychód powstaje najpóźniej przy wystawieniu faktury (art. 12 ust. 3a
    # CIT), więc wiersz wpada w okres 2027. Termin: koniec 11. miesiąca po 31.12.2027, czyli 30.11.2028
    # (czwartek, bez przesunięcia).
    fid = _wstaw(conn, "2027-12", 1)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET data_wystawienia = '2027-12-30', "
        "data_sprzedazy = '2028-01-05' WHERE faktura_sprzedazy_id = ?",
        (fid,),
    )
    okresy = [
        _okres("2027", date(2027, 1, 1), date(2027, 12, 31)),
        _okres("2028", date(2028, 1, 1), date(2028, 12, 31)),
    ]
    terminy, bez_okresu = uslugi_tpr.terminy_tpr_spolki(conn, okresy)
    assert bez_okresu is None
    assert [d for d, *_ in terminy] == [date(2028, 11, 30)]


def test_spolka_korekta_z_tp_w_kolejnym_okresie_nie_daje_terminu_za_ten_okres(conn):
    pierwotna = _wstaw(conn, "2027-12", 1)
    _wstaw(conn, "2028-01", 1, korekta_do=pierwotna)
    okresy = [
        _okres("2027", date(2027, 1, 1), date(2027, 12, 31)),
        _okres("2028", date(2028, 1, 1), date(2028, 12, 31)),
    ]
    terminy, bez_okresu = uslugi_tpr.terminy_tpr_spolki(conn, okresy)
    assert bez_okresu is None
    assert [d for d, *_ in terminy] == [date(2028, 11, 30)]


def test_spolka_termin_w_sobote_przesuwany_na_poniedzialek():
    # Okres do 31.12.2029: koniec 11. miesiąca to 30.11.2030, sobota.
    terminy = tpr_spolka([("2029", date(2029, 12, 31))])
    wynik = najblizsze(date(2030, 1, 1), reguly_cykliczne=(), terminy_jednorazowe=terminy)
    assert wynik[0].data == date(2030, 12, 2)
    assert wynik[0].data_ustawowa == date(2030, 11, 30)


@pytest.mark.parametrize(
    ("koniec", "oczekiwany"),
    [
        (date(2027, 1, 31), date(2027, 12, 31)),  # 11 miesięcy po styczniu to grudzień
        (date(2027, 2, 28), date(2028, 1, 31)),  # rok przechodzi, koniec luty + 11 to styczeń
        (date(2027, 12, 31), date(2028, 11, 30)),  # listopad ma 30 dni
    ],
)
def test_spolka_koniec_jedenastego_miesiaca_to_ostatni_dzien_miesiaca(koniec, oczekiwany):
    assert [d for d, _ in tpr_spolka([("x", koniec)])] == [oczekiwany]


def test_rok_tp_z_daty_sprzedazy_a_nie_z_okresu_vat(conn):
    # Usługa z TP wykonana 20.12.2026, wystawiona 10.01.2027: okres VAT to 2027-01, ale
    # przychód PIT jest w 2026, więc pozycja TPR to 30.11.2027 (wtorek), a nie 30.11.2028.
    fid = _wstaw(conn, "2027-01", 1)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET data_wystawienia = '2027-01-10', "
        "data_sprzedazy = '2026-12-20' WHERE faktura_sprzedazy_id = ?",
        (fid,),
    )
    assert uslugi_tpr.lata_ze_znacznikiem_tp(conn) == [2026]
    daty = [d for d, _ in uslugi_tpr.terminy_tpr(_cfg("jdg"), conn)]
    assert daty == [date(2027, 11, 30)]
    assert date(2027, 11, 30).weekday() == 1


def test_rok_tp_wczesniejsza_z_dat_faktura_wystawiona_w_grudniu_wykonana_w_styczniu(conn):
    # Faktura wystawiona 30.12.2026, usługa wykonana 4.01.2027. Przychód PIT powstaje najpóźniej w dniu wystawienia
    # faktury (art. 14 ust. 1c PIT, art. 12 ust. 3a CIT), więc rok TPR to 2026 i pozycja to 30.11.2027 (wtorek).
    # Przed poprawką rok brał datę sprzedaży, terminu za 2026 nie było i nic nie przypominało o TPR.
    fid = _wstaw(conn, "2026-12", 1)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET data_wystawienia = '2026-12-30', "
        "data_sprzedazy = '2027-01-04' WHERE faktura_sprzedazy_id = ?",
        (fid,),
    )
    assert uslugi_tpr.lata_ze_znacznikiem_tp(conn) == [2026]
    daty = [d for d, _ in uslugi_tpr.terminy_tpr(_cfg("jdg"), conn)]
    assert daty == [date(2027, 11, 30)]


def test_termin_przypadajacy_w_weekend_jest_przesuwany():
    # Rok 2029: 30.11.2030 to sobota -> poniedziałek 2.12.2030.
    assert date(2030, 11, 30).weekday() == 5
    terminy = najblizsze(
        date(2030, 1, 1), reguly_cykliczne=(), terminy_jednorazowe=tpr_jdg([2029])
    )
    assert terminy[0].data == date(2030, 12, 2)
    assert terminy[0].data_ustawowa == date(2030, 11, 30)


def test_minionego_terminu_nie_ma_na_liscie():
    terminy = najblizsze(
        date(2027, 12, 1), reguly_cykliczne=(), terminy_jednorazowe=tpr_jdg([2026])
    )
    assert terminy == []


def test_usluga_okresowa_rok_z_konca_okresu_a_nie_z_wystawienia(conn):
    # Faktura wystawiona 15.12.2026 za okres kończący się 31.12.2027 (art. 14 ust. 1e PIT): przychód
    # jest w 2027, więc terminem jest 30.11.2028 (czwartek). Z wystawienia wyszłoby 30.11.2027.
    fid = _wstaw(conn, "2026-12", 1)
    conn.execute(
        "UPDATE faktura_sprzedazy SET usluga_okresowa = 1 WHERE id = ?",
        (fid,),
    )
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET data_wystawienia = '2026-12-15', data_sprzedazy = '2027-12-31' "
        "WHERE faktura_sprzedazy_id = ?",
        (fid,),
    )
    assert uslugi_tpr.lata_ze_znacznikiem_tp(conn) == [2027]
    daty = [d for d, _ in uslugi_tpr.terminy_tpr(_cfg("jdg"), conn)]
    assert daty == [date(2028, 11, 30)]
    assert date(2028, 11, 30).weekday() == 3


def test_zaliczka_wykonana_w_nastepnym_roku_daje_termin_za_rok_wykonania(conn):
    # Zaliczka 100 % z 10.12.2026 z TP. Wykonanie 15.03.2027 wpisało przychód do KPiR w 2027
    # (`zaksieguj_wykonanie_zaliczki`). Termin za 2026 (30.11.2027, wtorek) zostaje, a za 2027 dochodzi
    # 30.11.2028 (czwartek).
    fid = _wstaw(conn, "2026-12", 1)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET data_wystawienia = '2026-12-10', data_sprzedazy = '2026-12-10' "
        "WHERE faktura_sprzedazy_id = ?",
        (fid,),
    )
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ, zrodlo_id) "
        "VALUES (2027, 1, '2027-03', '2027-03-15', 'Wykonanie zamówienia', 'faktura_sprzedazy', ?)",
        (fid,),
    )
    assert uslugi_tpr.lata_ze_znacznikiem_tp(conn) == [2026, 2027]
    daty = [d for d, _ in uslugi_tpr.terminy_tpr(_cfg("jdg"), conn)]
    assert daty == [date(2027, 11, 30), date(2028, 11, 30)]
