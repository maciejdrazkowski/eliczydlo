"""Testy `faktury.widok` — lista faktur sprzedaży i wznowienie
przerwanego szkicu dla ekranu GUI Faktury sprzedaży.

Fixture buduje wiersze BEZPOŚREDNIO przez SQL (nie przez pełny
`faktury.wystaw.wystaw` z mockiem KSeF) — `widok.py` jest czysto
odczytowe i nie obchodzi go, jak dane trafiły do bazy; to jest dokładnie
stan, w jakim `wystaw` zostawia bazę PO zapisaniu nagłówka i pozycji,
a PRZED (albo zamiast) wysyłką do KSeF (patrz `faktury/wystaw.py`,
kolejność kroków w docstringu modułu, krok przed krokiem 6) —
symulacja przerwania w tym dokładnie miejscu."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.faktury import numeracja
from eliczydlo.faktury.widok import faktura_po_id, faktury_roku, szkic_do_wznowienia
from eliczydlo.oss.model import OssPozycja


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapisz_naglowek_i_pozycje(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    nabywca_nip: str,
    nabywca_nazwa: str,
    nabywca_adres_l1: str,
    nabywca_adres_l2: str,
    brutto: str,
    status: str = "robocza",
    nr_ksef: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE faktura_sprzedazy SET
            data_wystawienia = ?, nabywca_nip = ?, nabywca_nazwa = ?,
            nabywca_adres = ?, tryb_vat = 'zwolniony_113',
            netto = ?, vat = '0.00', brutto = ?, status = ?, nr_ksef = ?
        WHERE id = ?
        """,
        (
            date(2026, 8, 20).isoformat(),
            nabywca_nip,
            nabywca_nazwa,
            f"{nabywca_adres_l1}, {nabywca_adres_l2}",
            brutto,
            brutto,
            status,
            nr_ksef,
            faktura_id,
        ),
    )
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15
        ) VALUES (?, 1, 'Laptop', '1', 'szt', ?, ?, 'zw', '0.00', ?, 1)
        """,
        (faktura_id, brutto, brutto, brutto),
    )
    conn.commit()


def test_faktura_po_id_rowna_sie_wierszowi_z_listy_roku(conn):
    # Dwie faktury roku: wysłana i szkic. Wiersz po id ma być dokładnie tym wierszem, który zwraca lista roku.
    # Nieistniejące id daje None, bez wyjątku. Najpierw wysłana: otwarty szkic blokuje rezerwację kolejnego numeru.
    wyslana = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        wyslana.id,
        nabywca_nip="2222222222",
        nabywca_nazwa="Firma Testowa",
        nabywca_adres_l1="ul. Lipowa 2",
        nabywca_adres_l2="00-003 Testowo",
        brutto="1230.00",
        status="wyslana",
        nr_ksef="KSEF-TEST-1",
    )
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="20000.00",
    )

    lista = {w.id: w for w in faktury_roku(conn, 2026)}
    assert len(lista) == 2
    for faktura_id, wiersz in lista.items():
        assert faktura_po_id(conn, faktura_id) == wiersz
    assert faktura_po_id(conn, 999999) is None


def test_faktury_roku_pokazuje_szkic_jako_przerwana(conn):
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="20000.00",
    )

    wiersze = faktury_roku(conn, 2026)
    assert len(wiersze) == 1
    (wiersz,) = wiersze
    assert wiersz.numer == szkic.numer
    assert wiersz.status == "robocza"
    assert wiersz.status_opis == "przerwana — do dokończenia"
    assert wiersz.nabywca_nazwa == "Gmina Testowa"
    assert wiersz.brutto == Decimal("20000.00")
    assert wiersz.nr_ksef is None


@pytest.mark.parametrize(
    "status,opis_oczekiwany",
    [
        ("wyslana", "wysłana"),
        ("przyjeta", "przyjęta"),
        # Status odrzucenia ma mówić, co dalej: samo słowo
        # „odrzucona" zostawia właściciela bez następnego kroku.
        ("odrzucona", "odrzucona przez KSeF — wymaga faktury zastępczej"),
        ("offline", "offline"),
    ],
)
def test_faktury_roku_mapuje_pozostale_statusy(conn, status, opis_oczekiwany):
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="1000.00",
        status=status,
        nr_ksef="KSEF-1" if status in ("wyslana", "przyjeta") else None,
    )

    (wiersz,) = faktury_roku(conn, 2026)
    assert wiersz.status_opis == opis_oczekiwany


def test_szkic_do_wznowienia_brak_gdy_wszystko_dokonczone(conn):
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="1000.00",
        status="przyjeta",
        nr_ksef="KSEF-1",
    )

    assert szkic_do_wznowienia(conn, 2026) is None


def test_szkic_do_wznowienia_odtwarza_naglowek_i_pozycje_z_zalacznikiem_15(conn):
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="20000.00",
    )

    wznowienie = szkic_do_wznowienia(conn, 2026)
    assert wznowienie is not None
    assert wznowienie.numer == szkic.numer
    assert wznowienie.nabywca_nip == "1111111111"
    assert wznowienie.nabywca_nazwa == "Gmina Testowa"
    assert wznowienie.nabywca_adres_l1 == "ul. Urzędowa 5"
    assert wznowienie.nabywca_adres_l2 == "00-002 Testowo"
    assert wznowienie.tryb_vat == "zwolniony_113"
    assert len(wznowienie.pozycje) == 1
    (pozycja,) = wznowienie.pozycje
    assert pozycja.nazwa == "Laptop"
    assert pozycja.ilosc == Decimal("1")
    assert pozycja.cena_netto == Decimal("20000.00")
    assert pozycja.zalacznik_15 is True  # migracja 0011 — znacznik przetrwał zapis/odczyt


def test_szkic_wznawia_miejsce_termin_rozliczenie_vat_ue_i_zwolnienie_sme(conn):
    # Migracja 0336: pola nagłówka zapisane przed wysyłką wracają do wznowienia. Dane wpisane ręcznie w teście,
    # wartości takie, jak je zapisałby formularz (termin RRRR-MM-DD, „tak”/„nie”, kraj SME dwuliterowy).
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="20000.00",
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET miejsce_wystawienia = ?, termin_platnosci = ?, "
        "nabywca_rozlicza_podatek = ?, vat_ue_ostatni = ?, zwolnienie_sme_kraj = ? WHERE id = ?",
        ("Gdańsk", "2026-01-31", "tak", "DE123456789", "DE", szkic.id),
    )
    conn.commit()

    wznowienie = szkic_do_wznowienia(conn, 2026)
    assert wznowienie is not None
    assert (
        wznowienie.miejsce_wystawienia,
        wznowienie.termin_platnosci,
        wznowienie.nabywca_rozlicza_podatek,
        wznowienie.vat_ue_ostatni,
        wznowienie.zwolnienie_sme_kraj,
    ) == ("Gdańsk", "2026-01-31", "tak", "DE123456789", "DE")


def test_szkic_odtwarza_okres_uslugi_art19a(conn):
    """Przerwany szkic z usługą z art. 19a ust. 5 pkt 4 wraca z okresem rozliczeniowym i flagą usługi.
    Okres ręcznie: 01.10.2026 do 31.10.2026, data sprzedaży 31.10.2026 (koniec okresu, bo P_6 zastępuje OkresFa).
    Bez odtworzenia okresu wznowiona faktura wyszłaby bez okresu, a program odmawia takiej przed numerem."""
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="20000.00",
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET usluga_art19a_5pkt4 = 1, data_sprzedazy = ?, okres_od = ?, okres_do = ?, "
        "termin_platnosci = ? WHERE id = ?",
        ("2026-10-31", "2026-10-01", "2026-10-31", "2026-11-15", szkic.id),
    )
    conn.commit()

    wznowienie = szkic_do_wznowienia(conn, 2026)
    assert wznowienie is not None
    assert wznowienie.usluga_art19a_5pkt4 is True
    assert (wznowienie.okres_od, wznowienie.okres_do) == ("2026-10-01", "2026-10-31")


def test_szkic_odtwarza_flage_ust3_4_bez_ust5_pkt4(conn):
    """Przerwany szkic z usługą z art. 19a ust. 3 i 4 wraca z własną flagą i okresem, a nie jako ust. 5 pkt 4.
    Okres ręcznie: 01.01.2026 do 31.12.2026, koniec okresu to data sprzedaży. Bez flagi wznowienie zgubiłoby wyjątek
    od 60 dni, a faktura roczna wystawiona wcześniej odmówiłaby przy ponownym wystawieniu."""
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="20000.00",
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET usluga_art19a_ust3_4 = 1, data_sprzedazy = ?, okres_od = ?, okres_do = ? "
        "WHERE id = ?",
        ("2026-12-31", "2026-01-01", "2026-12-31", szkic.id),
    )
    conn.commit()

    wznowienie = szkic_do_wznowienia(conn, 2026)
    assert wznowienie is not None
    assert wznowienie.usluga_art19a_ust3_4 is True
    assert wznowienie.usluga_art19a_5pkt4 is False
    assert (wznowienie.okres_od, wznowienie.okres_do) == ("2026-01-01", "2026-12-31")


def test_szkic_odtwarza_oznaczenie_oss_pozycji_wsto(conn):
    """Przerwany szkic z pozycją WSTO wraca z oznaczeniem OSS: rodzaj, stawka państwa i źródło z zapisu.
    Bez tego wznowiona faktura do konsumenta z UE wyszłaby po cichu jako poza OSS."""
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="20000.00",
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET oss_rodzaj = 'wsto', oss_stawka_panstwa = '19', "
        "oss_zrodlo_stawki = 'DE: 19 %' WHERE faktura_id = ?",
        (szkic.id,),
    )
    conn.commit()

    (pozycja,) = szkic_do_wznowienia(conn, 2026).pozycje
    assert pozycja.oss == OssPozycja("wsto", Decimal("19"), "DE: 19 %")


def test_szkic_bez_rodzaju_oss_to_pozycja_poza_oss(conn):
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="20000.00",
    )

    (pozycja,) = szkic_do_wznowienia(conn, 2026).pozycje
    assert pozycja.oss is None


def test_szkic_odtwarza_pola_naglowka_z_wartosciami_innymi_niz_domyslne(conn):
    """Szkic z datą sprzedaży innym niż wystawienia, walutą EUR, nabywcą z UE, usługą budowlaną, pośrednikiem
    i fakturą do paragonu. Wartości domyślne (data wystawienia, PLN, PL, nie) dałyby inny wynik, więc każde pole
    musi wrócić z zapisu. Bez tego wznowiona faktura poszłaby do KSeF z treścią inną niż szkic."""
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        brutto="20000.00",
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET data_sprzedazy = ?, waluta = ?, nabywca_kod_kraju = ?, "
        "nabywca_rodzaj_id = ?, usluga_budowlana = ?, vat_ue_posrednik = ?, faktura_do_paragonu = ? WHERE id = ?",
        ("2026-08-18", "EUR", "DE", "vat_ue", 1, 1, 1, szkic.id),
    )
    conn.commit()

    wznowienie = szkic_do_wznowienia(conn, 2026)

    assert wznowienie is not None
    assert (
        wznowienie.data_wystawienia,
        wznowienie.data_sprzedazy,
        wznowienie.waluta,
        wznowienie.nabywca_kod_kraju,
        wznowienie.nabywca_rodzaj_id,
        wznowienie.usluga_budowlana,
        wznowienie.vat_ue_posrednik,
        wznowienie.faktura_do_paragonu,
    ) == ("2026-08-20", "2026-08-18", "EUR", "DE", "vat_ue", True, True, True)
