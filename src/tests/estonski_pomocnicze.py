"""Wspólne przygotowanie spółki CIT do testów estońskiego CIT: config z siedzibą i migrowana baza.

Testy usługi, CLI i strony używają tego samego podmiotu (sp. z o.o., księgi handlowe, rok 2026
w ryczałcie od 1.01.2026), żeby odmowy i skutki dało się porównać między kanałami.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja, wczytaj
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import estonski as uslugi_estonski
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot


def plik_konfiguracji(katalog: Path) -> Path:
    (katalog / "dane").mkdir(exist_ok=True)
    plik = katalog / "config.toml"
    plik.write_text(
        "[firma]\n"
        'nazwa = "Testowa Spółka"\n'
        f'nip = "{NIP_TESTOWY}"\n'
        'forma_prawna = "sp_zoo"\n'
        'siedziba_wojewodztwo = "mazowieckie"\n'
        'siedziba_powiat = "Warszawa"\n'
        'siedziba_gmina = "Warszawa"\n'
        'siedziba_miejscowosc = "Warszawa"\n'
        'siedziba_kod_pocztowy = "00-001"\n'
        'siedziba_nr_domu = "1"\n'
        'siedziba_ulica = "Testowa"\n'
        'osoba_odpowiedzialna = "Jan Kowalski"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n',
        encoding="utf-8",
        newline="\n",
    )
    conn = db.polacz(katalog / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    return plik


def konfiguracja(katalog: Path) -> Konfiguracja:
    return wczytaj(sciezka_config=plik_konfiguracji(katalog))


def otworz_baze(katalog: Path) -> sqlite3.Connection:
    conn = db.polacz(katalog / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    return conn


def spolka_pozostala_do_2025(conn: sqlite3.Connection, nip: str = NIP_TESTOWY) -> None:
    """Kartoteka CIT przed ryczałtem: spółka pozostała, zaliczki miesięczne od 1.01.2020.

    `nip` to podmiot bazy: usługi odmawiają zapisu, gdy kopertę podpisuje inny NIP."""
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka przed ryczałtem", nip=nip),
        obowiazuje_od=date(2020, 1, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="Testowa podstawa statusu: spółka z ograniczoną odpowiedzialnością",
    )


_WSZYSTKIE_TAK_ESTONSKI = {
    o: True
    for o in (
        "przychody_pasywne_ponizej_50",
        "zatrudnienie_lub_wydatki",
        "wspolnicy_osoby_fizyczne",
        "brak_udzialow_w_innych_podmiotach",
        "brak_sprawozdan_msr",
        "brak_wylaczen_art_28k",
    )
}


def ryczalt_z_podzialem_2027(conn: sqlite3.Connection) -> int:
    """Spółka na ryczałcie od 1.01.2026 z podziałem zysku 100 000 zł uchwalonym 30.06.2027 (rok zysku 2026).
    Zwraca id pozycji podziału. Ryczałt 10 % = 10 000 zł, pomniejszenie PIT 90 % z 10 000 zł = 9 000 zł."""
    spolka_pozostala_do_2025(conn)
    okres = date(2026, 1, 1)
    uslugi_estonski.zapisz_oswiadczenia(
        conn,
        kontekst=kontekst_testowy("oświadczenia"),
        okres_od=okres,
        odpowiedzi=dict(_WSZYSTKIE_TAK_ESTONSKI),
    )
    uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst_testowy("ZAW-RD"),
        okres_od=okres,
        data_zlozenia=date(2026, 1, 20),
        status_stawki="maly",
        data_rozpoczecia=date(2026, 1, 1),
        dzisiaj=date(2026, 1, 25),
    )
    uslugi_estonski.zapisz_status_roku(
        conn,
        kontekst=kontekst_testowy("status 2027"),
        rok=2027,
        status_stawki="maly",
        data_rozpoczecia=date(2026, 1, 1),
    )
    wynik = uslugi_estonski.dodaj_podstawe(
        conn,
        kontekst=kontekst_testowy("podział"),
        rodzaj="podzielony_zysk",
        data=date(2027, 6, 30),
        kwota=Decimal("100000"),
        rok_zysku=2026,
        opis="Uchwała nr 1/2027",
    )
    return wynik.podstawa.id
