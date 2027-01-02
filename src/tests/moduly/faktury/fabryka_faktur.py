"""Fikcyjne wiersze faktur, prób KSeF, komunikatów i zakupów do testów stanu i odczytów.

Wartości wpisuje się ręcznie w testach. Nic tu nie liczy reguł, więc nie ma czego przepisywać z kodu do oczekiwań.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from pathlib import Path

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

CHWILA = "2026-12-31T21:30:00.000Z"
NIP = "1234563218"
PRZEPISY = wczytaj()


def nowa_baza(katalog: Path) -> sqlite3.Connection:
    return baza_testowa(katalog / "faktury.sqlite")


def kontekst(conn: sqlite3.Connection) -> Kontekst:
    # Przepisy prawdziwe, a nie testowe: reguły dosłania i dat czytają klucze z tekstów aktów.
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY)


def _wstaw(conn: sqlite3.Connection, tabela: str, pola: dict[str, object]) -> int:
    kolumny = ", ".join(pola)
    znaki = ", ".join("?" for _ in pola)
    kursor = conn.execute(f"INSERT INTO {tabela} ({kolumny}) VALUES ({znaki})", tuple(pola.values()))
    return int(kursor.lastrowid or 0)


def szkic(conn: sqlite3.Connection) -> int:
    return _wstaw(
        conn,
        "faktura_sprzedazy",
        {
            "seria": "FV",
            "rodzaj": "VAT",
            "sprzedawca_nip": NIP,
            "nabywca_rodzaj_id": "nip",
            "nabywca_kraj": "PL",
            "waluta": "PLN",
            "tryb_vat": "vat",
            "usluga_budowlana": 0,
            "usluga_okresowa": 0,
            "faktura_do_paragonu": 0,
            "posrednik": 0,
            "potwierdzenie_wywozu": 0,
            "potwierdzono_9a": 0,
            "sumy_z_pozycji": 0,
            "utworzono": CHWILA,
        },
    )


def faktura(
    conn: sqlite3.Connection,
    *,
    numer: str,
    data_wystawienia: date,
    sposob: str,
    nr: int = 1,
    seria: str = "FV",
    rodzaj: str = "VAT",
    srodowisko: str | None = None,
    komunikat_id: int | None = None,
    nr_ksef: str | None = None,
    nr_ksef_nadano: str | None = None,
    data_sprzedazy: date | None = None,
    okres: tuple[date, date] | None = None,
    zaplata_przed_sprzedaza: date | None = None,
    tryb_vat: str = "vat",
    podstawa_zwolnienia: str | None = None,
    nabywca_ust4: int | None = None,
    otrzymano_poza_ksef: date | None = None,
    netto_gr: int | None = 10000,
    vat_gr: int | None = 2300,
    usluga_budowlana: int = 0,
    usluga_art19a_ust3_4: int | None = None,
    usluga_art19a_5pkt4: int | None = None,
    zastepuje_id: int | None = None,
    koryguje_id: int | None = None,
    zatwierdzona: bool = True,
) -> int:
    """Faktura sprzedaży w kolejności bazy: najpierw zapis roboczy, potem pozycja, potem zatwierdzenie.

    Z `zatwierdzona=False` zostaje sam zapis roboczy; test dokłada pozycje i wywołuje `zatwierdz`.
    """
    korekta = koryguje_id is not None
    brutto_gr = None if netto_gr is None or vat_gr is None else netto_gr + vat_gr
    faktura_id = _wstaw(
        conn,
        "faktura_sprzedazy",
        {
            "seria": seria,
            "rok": 2026,
            "nr_w_roku": nr,
            "numer": numer,
            "rodzaj": rodzaj,
            "typ_korekty": 1 if korekta else None,
            "koryguje_id": koryguje_id,
            "powod_korekty": "Błędna cena" if korekta else None,
            "dzien_przyczyny": data_wystawienia.isoformat() if korekta else None,
            "wyjatek_potwierdzenia": "BRAK" if korekta else None,
            "korekta_omylka": 0 if korekta else None,
            "zastepuje_id": zastepuje_id,
            "sposob": sposob,
            "komunikat_id": komunikat_id,
            "wylaczenie": "BRAK",
            "dokument_kasowy": "NIE",
            "srodowisko": srodowisko,
            "data_wystawienia": data_wystawienia.isoformat(),
            "data_sprzedazy": None if data_sprzedazy is None else data_sprzedazy.isoformat(),
            "okres_od": None if okres is None else okres[0].isoformat(),
            "okres_do": None if okres is None else okres[1].isoformat(),
            "zaplata_przed_sprzedaza": None
            if zaplata_przed_sprzedaza is None
            else zaplata_przed_sprzedaza.isoformat(),
            "sprzedawca_nip": NIP,
            "nabywca_rodzaj_id": "nip",
            "nabywca_numer": NIP,
            "nabywca_kraj": "PL",
            "nabywca_ust4": nabywca_ust4,
            "waluta": "PLN",
            "netto_gr": netto_gr,
            "vat_gr": vat_gr,
            "brutto_gr": brutto_gr,
            "tryb_vat": tryb_vat,
            "podstawa_zwolnienia": podstawa_zwolnienia,
            "usluga_budowlana": usluga_budowlana,
            "usluga_art19a_ust3_4": usluga_art19a_ust3_4,
            "usluga_art19a_5pkt4": usluga_art19a_5pkt4,
            "usluga_okresowa": 0,
            "faktura_do_paragonu": 0,
            "posrednik": 0,
            "potwierdzenie_wywozu": 0,
            "potwierdzono_9a": 0,
            "sumy_z_pozycji": 0,
            "otrzymano_poza_ksef": None if otrzymano_poza_ksef is None else otrzymano_poza_ksef.isoformat(),
            "nr_ksef": nr_ksef,
            "nr_ksef_nadano": nr_ksef_nadano,
            "utworzono": CHWILA,
        },
    )
    if zatwierdzona:
        _pozycja_startowa(conn, faktura_id)
        zatwierdz(conn, faktura_id)
    return faktura_id


def zatwierdz(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Zatwierdza zapis roboczy, który ma już pozycję. Trigger `baza.zapis_pusty` odrzuca zapis bez pozycji."""
    conn.execute("UPDATE faktura_sprzedazy SET zatwierdzono = ? WHERE id = ?", (CHWILA, faktura_id))


def _pozycja_startowa(conn: sqlite3.Connection, faktura_id: int) -> None:
    _wstaw(
        conn,
        "faktura_sprzedazy_pozycja",
        {"faktura_id": faktura_id, "czesc": "pozycja", "lp": 1, "stawka": "23", "zalacznik_15": 0, "utworzono": CHWILA},
    )


def pozycja_suma(conn: sqlite3.Connection, faktura_id: int, stawka: str, netto_gr: int, vat_gr: int) -> None:
    _wstaw(
        conn,
        "faktura_sprzedazy_pozycja",
        {
            "faktura_id": faktura_id,
            "czesc": "suma",
            "lp": 1,
            "stawka": stawka,
            "netto_gr": netto_gr,
            "vat_gr": vat_gr,
            "brutto_gr": netto_gr + vat_gr,
            "zalacznik_15": 0,
            "utworzono": CHWILA,
        },
    )


def pozycja(conn: sqlite3.Connection, faktura_id: int, stawka: str, netto_gr: int, vat_gr: int) -> None:
    _wstaw(
        conn,
        "faktura_sprzedazy_pozycja",
        {
            "faktura_id": faktura_id,
            "czesc": "pozycja",
            "lp": 1,
            "nazwa": "Usługa fikcyjna",
            "jm": "szt",
            "ilosc": "1",
            "cena_wal": "100.00",
            "stawka": stawka,
            "netto_gr": netto_gr,
            "vat_gr": vat_gr,
            "brutto_gr": netto_gr + vat_gr,
            "zalacznik_15": 0,
            "utworzono": CHWILA,
        },
    )


def komunikat(conn: sqlite3.Connection, rodzaj: str, zamieszczono: date, zakonczono: date | None = None) -> int:
    return _wstaw(
        conn,
        "ksef_komunikat",
        {
            "rodzaj": rodzaj,
            "zamieszczono": zamieszczono.isoformat(),
            "zakonczono": None if zakonczono is None else zakonczono.isoformat(),
            "zrodlo": "Dane fikcyjne",
            "utworzono": CHWILA,
        },
    )


def proba(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    nr: int,
    wynik: str | None = None,
    wyslano: str | None = None,
    numer_referencyjny: str | None = None,
) -> int:
    """Próba wysyłki. Bez `wynik` jest otwarta, a wtedy nie ma też `zakonczono`."""
    return _wstaw(
        conn,
        "wysylka",
        {
            "id_polecenia": f"{nr:032d}",
            "kanal": "KSEF",
            "srodowisko": "prod",
            "rozpoczeto": CHWILA,
            "wyslano": wyslano,
            "numer_referencyjny": numer_referencyjny,
            "zakonczono": None if wynik is None else CHWILA,
            "wynik": wynik,
            "utworzono": CHWILA,
            "faktura_sprzedazy_id": faktura_id,
        },
    )


def zakup(
    conn: sqlite3.Connection,
    *,
    numer: str,
    data_wystawienia: date,
    nr_ksef: str | None = None,
    srodowisko: str | None = None,
    data_obowiazku: date | None = None,
    nadano: str | None = None,
    data_przyjecia: date | None = None,
    vat_gr: int | None = 2300,
    zatwierdzony: bool = True,
    anulowany: bool = False,
) -> int:
    zakup_id = _wstaw(
        conn,
        "faktura_zakupu",
        {
            "zrodlo": "ksef" if nr_ksef is not None else "poza_ksef",
            "nr_ksef": nr_ksef,
            "srodowisko": srodowisko,
            "numer": numer,
            "sprzedawca_kraj": "PL",
            "data_wystawienia": data_wystawienia.isoformat(),
            "data_obowiazku": None if data_obowiazku is None else data_obowiazku.isoformat(),
            "nadano": nadano,
            "data_przyjecia": None if data_przyjecia is None else data_przyjecia.isoformat(),
            "waluta": "PLN",
            "netto_gr": 10000,
            "vat_gr": vat_gr,
            "brutto_gr": None if vat_gr is None else 10000 + vat_gr,
            "srodek_trwaly_bez_rejestru": 0,
            "utworzono": CHWILA,
            "anulowano": CHWILA if anulowany else None,
            "powod_anulowania": "Pomyłka w dokumencie" if anulowany else None,
        },
    )
    if zatwierdzony:
        conn.execute("UPDATE faktura_zakupu SET zatwierdzono = ? WHERE id = ?", (CHWILA, zakup_id))
    return zakup_id
