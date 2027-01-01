"""Dane do zasiewania piaskownicy testów ekranów (przez usługi albo SQL).

Funkcje biorą `cfg` i połączenie z `baza_ksiegowa` (fikstura) i zostawiają
dane takie, jakie zostawiłby program; testy porównują potem widok strony z
wynikiem tej samej funkcji `klienci.polecenia.*`, nie z liczbami stąd.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from typing import Any

from eliczydlo.faktury import numeracja
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

ROK = 2026


def zasiej_kpir(cfg: Any, conn: sqlite3.Connection) -> None:
    """Tor KPiR: remanent początkowy i dwa przychody w dwóch miesiącach."""
    kontekst = kontekst_testowy("zasiew KPiR")
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, kontekst=kontekst, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for miesiac, dzien, opis, kwota in (
        ("2026-08", date(2026, 8, 20), "Faktura 1", "1000.00"),
        ("2026-09", date(2026, 9, 5), "Faktura 2", "500.50"),
    ):
        uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst,
            rok=ROK,
            miesiac=miesiac,
            data_zdarzenia=dzien,
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis=opis,
            kwota_netto=Decimal(kwota),
            nip_pracodawcow=[],
            nr_dowodu="FV 1/TEST",
        )


def zasiej_faktury_zakupu(conn: sqlite3.Connection) -> None:
    for faktura_id, nr_ksef, numer, brutto in (
        (1, "KSEF-ZAKUP-1", "FV/ZAKUP/1", "1230.00"),
        (2, "KSEF-ZAKUP-2", "FV/ZAKUP/2", "246.00"),
    ):
        conn.execute(
            """
            INSERT INTO faktura_zakupu (
                id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
                data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
                status_walidacji_xsd
            ) VALUES (?, ?, ?, '1112223344', 'Dostawca Testowy', '1122003017',
                      '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                      '1000.00', '230.00', ?, 'PLN', 'zakup.xml', 'ok')
            """,
            (faktura_id, nr_ksef, numer, brutto),
        )
    conn.commit()


def zasiej_faktury_sprzedazy(conn: sqlite3.Connection) -> None:
    """Dwie faktury: przyjęta z numerem KSeF i przerwany szkic."""
    for status, nr_ksef, brutto in (("przyjeta", "KSEF-SPRZEDAZ-1", "20000.00"), ("robocza", None, "1000.00")):
        szkic = numeracja.zarezerwuj_numer(conn, ROK)
        conn.execute(
            """
            UPDATE faktura_sprzedazy SET
                data_wystawienia = ?, sprzedawca_nip = ?, nabywca_nip = ?, nabywca_nazwa = ?, nabywca_adres = ?,
                tryb_vat = 'zwolniony_113', netto = ?, vat = '0.00', brutto = ?, status = ?, nr_ksef = ?,
                gtu = '', tp = 0
            WHERE id = ?
            """,
            ("2026-08-20", NIP_TESTOWY, "1111111111", "Gmina Testowa", "ul. Urzędowa 5, 00-002 Testowo", brutto, brutto, status, nr_ksef, szkic.id),
        )
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15
            ) VALUES (?, 1, 'Laptop', '1', 'szt', ?, ?, 'zw', '0.00', ?, 1)
            """,
            (szkic.id, brutto, brutto, brutto),
        )
    conn.commit()
