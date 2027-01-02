"""Przeniesienie kartotek firmy z modułu rdzen: podmiot, forma, osoby, umowy, wspólnicy, okresy, kontrahenci, zmiany.

Każdy test działa na małej starej bazie w katalogu tymczasowym. Dane są fikcyjne.
Nowa baza ma tylko kolumny, których zapisuje moduł.
"""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from datetime import date, datetime, timezone
from fractions import Fraction
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import AdresFirmy, adres_do_json
from eliczydlo.moduly.rdzen.dane_osoby import (
    Adres,
    PrzywrocOsobe,
    Rola,
    UdzialWspolnika,
    UstawWspolnikow,
    WycofajOsobe,
    ZapiszOsobe,
)
from eliczydlo.moduly.rdzen.usluga_firma import biezace_formularz
from eliczydlo.przeniesienie import opis as opis_modulu
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, WyborSprawy
from eliczydlo.przeniesienie.dowod import DowodTabeli, dowod
from eliczydlo.przeniesienie.ladowanie import WynikLadowania, zaladuj
from eliczydlo.przeniesienie.moduly import rdzen as rdzen_modul
from eliczydlo.przeniesienie.moduly.rdzen import kartoteki
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik import baza
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import kontekst_testowy

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))

# Kolumny osoby, które stara tabela ubezpieczony ma pod tymi samymi nazwami.
OSOBA_KOLUMNY = (
    "imie",
    "nazwisko",
    "pesel",
    "rola",
    "adres_wojewodztwo",
    "adres_powiat",
    "adres_gmina",
    "adres_miejscowosc",
    "adres_ulica",
    "adres_nr_domu",
    "adres_nr_lokalu",
    "adres_kod_pocztowy",
    "kod_urzedu_skarbowego",
    "nazwisko_rodowe",
    "obywatelstwo",
    "kod_zawodu",
    "zameldowanie_kod",
    "zameldowanie_miejscowosc",
    "zameldowanie_gmina",
    "zameldowanie_ulica",
    "zameldowanie_dom",
    "zameldowanie_lokal",
    "zameldowanie_telefon",
    "zamieszkanie_kod",
    "zamieszkanie_miejscowosc",
    "zamieszkanie_gmina",
    "zamieszkanie_ulica",
    "zamieszkanie_dom",
    "zamieszkanie_lokal",
    "zamieszkanie_telefon",
    "korespondencja_kod",
    "korespondencja_miejscowosc",
    "korespondencja_ulica",
    "korespondencja_dom",
    "korespondencja_lokal",
    "korespondencja_telefon",
    "kod_oddzialu_nfz",
)

# Stare tabele, które czyta `kartoteki`: kursy, profile (puste tutaj) i kartoteki firmy.
STARE_TABELE: Mapping[str, tuple[str, ...]] = {
    "kurs_ebc_waluty": ("rok INTEGER", "waluta TEXT", "kurs TEXT", "dzien_kursu TEXT", "zrodlo TEXT", "entity_id TEXT"),
    "kurs_euro_sme": ("rok INTEGER", "kurs TEXT", "dzien_kursu TEXT", "zrodlo TEXT", "entity_id TEXT"),
    "maly_podatnik_kurs": (
        "id INTEGER PRIMARY KEY",
        "rok INTEGER",
        "dzien_kursu TEXT",
        "kurs TEXT",
        "tabela TEXT",
        "data_publikacji TEXT",
        "wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
        "entity_id TEXT",
    ),
    "oss_kurs_ebc": ("dzien TEXT", "kurs_pln TEXT", "zrodlo TEXT", "entity_id TEXT"),
    "profil_podatkowy": (
        "id INTEGER PRIMARY KEY",
        "forma_opodatkowania TEXT",
        "status_vat TEXT",
        "czestotliwosc_jpk TEXT",
        "kod_urzedu_skarbowego TEXT",
        "nazwa_urzedu TEXT",
        "adres_urzedu TEXT",
        "nip_urzedu TEXT",
        "wplaty_ryczaltu TEXT",
        "zaliczki_sposob TEXT",
        "posrednik_art2pkt25b INTEGER",
        "wylaczenia_art113 TEXT",
        "metoda_kasowa INTEGER",
        "wczesniejsza_dzialalnosc INTEGER",
        "obowiazuje_od TEXT",
        "obowiazuje_do TEXT",
        "utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
    ),
    "profil_vat_spolki": (
        "id INTEGER PRIMARY KEY",
        "obowiazuje_od TEXT",
        "obowiazuje_do TEXT",
        "status_vat TEXT",
        "podstawa TEXT",
        "utworzono TEXT",
        "entity_id TEXT",
        "czestotliwosc_jpk TEXT",
        "metoda_kasowa INTEGER",
    ),
    "podmiot": ("id INTEGER PRIMARY KEY", "entity_id TEXT", "nazwa TEXT", "utworzono_ts TEXT"),
    "przeksztalcenie": ("id INTEGER PRIMARY KEY", "data_wpisu_krs TEXT", "entity_id TEXT"),
    "ubezpieczony": (
        "id INTEGER PRIMARY KEY",
        "aktywny INTEGER",
        "utworzono_ts TEXT",
        "entity_id TEXT",
        "prawo_emerytury_renty TEXT",
        "stopien_niepelnosprawnosci TEXT",
        *(f"{kolumna} TEXT" for kolumna in OSOBA_KOLUMNY),
    ),
    "umowa": (
        "id INTEGER PRIMARY KEY",
        "rodzaj TEXT",
        "nazwa TEXT",
        "kontrahent TEXT",
        "numer TEXT",
        "data_wygasniecia TEXT",
        "bezterminowa INTEGER",
        "dokument_id INTEGER",
        "uwagi TEXT",
        "utworzono TEXT",
        "entity_id TEXT",
        "zamknieta_dnia TEXT",
    ),
    "wspolnik_spolki": (
        "id INTEGER PRIMARY KEY",
        "nazwa TEXT",
        "udzial_licznik INTEGER",
        "udzial_mianownik INTEGER",
        "forma_opodatkowania TEXT",
        "wpisano_ts TEXT",
        "entity_id TEXT",
        "obowiazuje_od TEXT",
        "obowiazuje_do TEXT",
    ),
    "okres_zawieszenia": (
        "id INTEGER PRIMARY KEY",
        "od TEXT",
        '"do" TEXT',
        "podstawa TEXT",
        "utworzono TEXT",
        "entity_id TEXT",
        "przychody_kasowe INTEGER",
        "rejestr TEXT",
    ),
    "kontrahenci_cache": ("nip TEXT", "nazwa TEXT", "adres TEXT", "data_zapisu TEXT", "status_vat TEXT", "entity_id TEXT"),
    "kontrahent_powiazany": ("identyfikator TEXT", "podmiot_powiazany INTEGER", "utworzono_ts TEXT", "entity_id TEXT"),
    "zmiana_ustawienia": (
        "id INTEGER PRIMARY KEY",
        "klucz TEXT",
        "z_wartosci TEXT",
        "na_wartosc TEXT",
        "obowiazuje_od TEXT",
        "zastosowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
        "dziennik_wpis_id INTEGER",
        "entity_id TEXT",
    ),
}

NOWE_TABELE = f"""
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id));
CREATE TABLE kurs_waluty (
  id INTEGER PRIMARY KEY AUTOINCREMENT, cel TEXT NOT NULL, waluta TEXT NOT NULL, w_walucie TEXT NOT NULL,
  na TEXT NOT NULL, data_kursu TEXT NOT NULL, kurs TEXT NOT NULL, tabela TEXT, data_publikacji TEXT,
  zrodlo TEXT, utworzono TEXT NOT NULL);
CREATE TABLE ustawienie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, klucz TEXT NOT NULL, wartosc TEXT NOT NULL,
  od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE podmiot (
  id INTEGER PRIMARY KEY CHECK (id = 1), nip TEXT NOT NULL, regon TEXT, krs TEXT,
  data_rozpoczecia TEXT NOT NULL, data_zakonczenia TEXT, utworzono TEXT NOT NULL);
CREATE TABLE forma_prawna (
  id INTEGER PRIMARY KEY AUTOINCREMENT, forma TEXT NOT NULL, ksiega TEXT NOT NULL,
  od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE osoba (
  id INTEGER PRIMARY KEY AUTOINCREMENT, {", ".join(f"{k} TEXT" for k in OSOBA_KOLUMNY)},
  wycofano TEXT, utworzono TEXT NOT NULL);
CREATE TABLE umowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, nazwa TEXT NOT NULL, kontrahent TEXT, numer TEXT,
  data_wygasniecia TEXT, bezterminowa INTEGER NOT NULL, zamknieta_dnia TEXT, dokument_id INTEGER,
  uwagi TEXT, wycofano TEXT, utworzono TEXT NOT NULL);
CREATE TABLE wspolnik (
  id INTEGER PRIMARY KEY AUTOINCREMENT, nazwa TEXT NOT NULL, udzial_licznik INTEGER NOT NULL,
  udzial_mianownik INTEGER NOT NULL, forma TEXT NOT NULL, od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE okres_zawieszenia (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rejestr TEXT NOT NULL, podstawa TEXT NOT NULL,
  od TEXT NOT NULL, "do" TEXT, wycofano TEXT, przychody_kasowo INTEGER, utworzono TEXT NOT NULL);
CREATE TABLE kontrahent (
  id INTEGER PRIMARY KEY AUTOINCREMENT, nip TEXT UNIQUE, identyfikator TEXT NOT NULL UNIQUE,
  nazwa TEXT, adres TEXT, powiazany INTEGER, wycofano TEXT, utworzono TEXT NOT NULL);
CREATE TABLE profil_pit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, forma TEXT NOT NULL, zaliczki TEXT,
  od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE profil_vat (
  id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL, czestotliwosc_jpk TEXT, metoda_kasowa INTEGER,
  podstawa TEXT, od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE profil_urzad (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kod TEXT NOT NULL, nazwa TEXT, adres TEXT, nip TEXT,
  od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE oswiadczenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, kod TEXT NOT NULL,
  od TEXT NOT NULL, "do" TEXT, osoba_id INTEGER, wartosc TEXT NOT NULL, data_oswiadczenia TEXT, kto TEXT,
  cofa_id INTEGER, powod_cofniecia TEXT, utworzono TEXT NOT NULL);
"""

# Config firmy w starej bazie: NIP, regon, forma i początek działalności. Dzień jako data TOML.
# Status VAT jest w configu, bo baza testu nie ma profilu VAT. Bez niego program pytałby o status, a test bada co innego.
KONFIG_FIRMY: Mapping[str, object] = {
    "firma": {"nip": "1122003017", "regon": "123456785", "forma_prawna": "sp_cywilna"},
    "dzialalnosc": {"data_rozpoczecia": date(2019, 4, 1), "status_vat": "niezarejestrowany"},
}

# Odpowiedzi użytkownika na sprawy, które program zadaje, gdy stara baza ich nie zna.
ODPOWIEDZI_DOMYSLNE: Mapping[str, str] = {
    "rdzen.forma_prawna_od": "2019-04-01",
    "rdzen.forma_prawna_ksiega": "KPIR",
    "rdzen.osoba_wycofano": "2024-06-30",
}

# Testy bez żadnej otwartej sprawy odpowiadają też, od kiedy obowiązuje status VAT z configu.
ODPOWIEDZI_ZE_STATUSEM_VAT: Mapping[str, str] = {**ODPOWIEDZI_DOMYSLNE, "rdzen.profil_vat_od": "2019-04-01"}

ODPOWIEDZI_LIMIT = 5


@pytest.fixture
def stara(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    for tabela, kolumny in STARE_TABELE.items():
        conn.execute(f"CREATE TABLE {tabela} ({', '.join(kolumny)})")
    yield conn
    conn.close()


@pytest.fixture
def nowa_baza(tmp_path: Path) -> Iterator[Callable[[str], sqlite3.Connection]]:
    polaczenia: list[sqlite3.Connection] = []

    def otworz(nazwa: str) -> sqlite3.Connection:
        conn = sqlite3.connect(tmp_path / nazwa)
        conn.executescript(NOWE_TABELE)
        polaczenia.append(conn)
        return conn

    yield otworz
    for conn in polaczenia:
        conn.close()


def _wstaw(stara: sqlite3.Connection, tabela: str, wiersz: Mapping[str, object]) -> None:
    kolumny = ", ".join(wiersz)
    znaki = ", ".join("?" for _ in wiersz)
    stara.execute(f"INSERT INTO {tabela} ({kolumny}) VALUES ({znaki})", tuple(wiersz.values()))


def _przenies(
    stara: sqlite3.Connection,
    nowa: sqlite3.Connection,
    konfiguracja: Mapping[str, object],
    wybory: tuple[WyborSprawy, ...] = (),
) -> Cel:
    cel = Cel(nowa, wybory, ZEGAR)
    kartoteki(Zrodlo(polaczenie=stara, konfiguracja=konfiguracja), cel)
    return cel


def _przenies_do_konca(
    otworz: Callable[[str], sqlite3.Connection],
    stara: sqlite3.Connection,
    odpowiedzi: Mapping[str, str] = ODPOWIEDZI_DOMYSLNE,
    konfiguracja: Mapping[str, object] = KONFIG_FIRMY,
) -> tuple[Cel, sqlite3.Connection]:
    """Przenosi, podając odpowiedzi po kodzie sprawy, aż żadnej z nich nie będzie otwartej.

    Dzień i księga pojawiają się dopiero po poprzedniej odpowiedzi, więc to jest kilka biegów.
    Zwraca ostatni bieg i jego bazę.
    """
    wybory: tuple[WyborSprawy, ...] = ()
    for runda in range(ODPOWIEDZI_LIMIT):
        nowa = otworz(f"runda{runda}.sqlite")
        cel = _przenies(stara, nowa, konfiguracja, wybory)
        otwarte = [s for s in cel.sprawy if s.kod in odpowiedzi]
        if not otwarte:
            return cel, nowa
        wybory = wybory + tuple(
            WyborSprawy(sprawa=s.sprawa, wybor=odpowiedzi[s.kod], powod="test") for s in otwarte
        )
    raise AssertionError("Sprawy nie kończą się w rozsądnej liczbie biegów.")


def _wiersze(baza: sqlite3.Connection, sql: str) -> list[tuple[object, ...]]:
    return [tuple(wiersz) for wiersz in baza.execute(sql).fetchall()]


def test_podmiot_bierze_nip_regon_i_daty_z_configu(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(stara, "podmiot", {"id": 1, "entity_id": "e1", "nazwa": "Firma Próbna", "utworzono_ts": "2019-01-01T10:00:00.000Z"})

    cel, nowa = _przenies_do_konca(nowa_baza, stara, odpowiedzi=ODPOWIEDZI_ZE_STATUSEM_VAT)

    assert cel.sprawy == ()
    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT id, nip, regon, krs, data_rozpoczecia, data_zakonczenia FROM podmiot") == [
        (1, "1122003017", "123456785", None, "2019-04-01", None)
    ]
    # Forma i status VAT idą z configu, więc ich wiersze mają pochodzenie `config` obok podmiotu.
    assert _wiersze(nowa, "SELECT stara_tabela, stare_id, nowa_tabela, nowe_id FROM przeniesienie_id ORDER BY stara_tabela, stare_id") == [
        ("config", "dzialalnosc.status_vat", "profil_vat", 1),
        ("config", "firma.forma_prawna", "forma_prawna", 1),
        ("podmiot", "1", "podmiot", 1),
    ]
    # Klucze firmy idą do podmiot, a nie do ustawienia.
    assert _wiersze(nowa, "SELECT COUNT(*) FROM ustawienie") == [(0,)]


def test_podmiot_bez_nip_to_odmowa(stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]) -> None:
    _wstaw(stara, "podmiot", {"id": 1, "entity_id": "e1", "nazwa": "Firma Próbna"})
    konfiguracja: Mapping[str, object] = {"firma": {"forma_prawna": "sp_cywilna"}, "dzialalnosc": {"data_rozpoczecia": "2019-04-01"}}

    cel, nowa = _przenies_do_konca(nowa_baza, stara, konfiguracja=konfiguracja)

    assert [o.kod for o in cel.odmowy] == ["rdzen.podmiot_bez_nip"]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM podmiot") == [(0,)]


def test_podmiot_bez_daty_rozpoczecia_pyta_uzytkownika(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(stara, "podmiot", {"id": 1, "entity_id": "e1", "nazwa": "Firma Próbna", "utworzono_ts": "2019-01-01T10:00:00.000Z"})
    konfiguracja: Mapping[str, object] = {
        "firma": {"nip": "1122003017", "forma_prawna": "jdg"},
        "dzialalnosc": {"status_vat": "niezarejestrowany"},
    }
    odpowiedzi = {**ODPOWIEDZI_ZE_STATUSEM_VAT, "rdzen.podmiot_data_rozpoczecia": "2019-04-01"}

    cel, nowa = _przenies_do_konca(nowa_baza, stara, odpowiedzi=odpowiedzi, konfiguracja=konfiguracja)

    assert cel.sprawy == ()
    assert _wiersze(nowa, "SELECT nip, data_rozpoczecia FROM podmiot") == [("1122003017", "2019-04-01")]


def test_przeksztalcenie_daje_forma_prawna_od_wpisu_krs(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(stara, "przeksztalcenie", {"id": 1, "data_wpisu_krs": "2026-03-15", "entity_id": "e1"})
    odpowiedzi = {**ODPOWIEDZI_ZE_STATUSEM_VAT, "rdzen.forma_prawna_ksiega": "KSIEGI_RACHUNKOWE"}

    cel, nowa = _przenies_do_konca(nowa_baza, stara, odpowiedzi=odpowiedzi)

    assert cel.sprawy == ()
    assert _wiersze(nowa, 'SELECT id, forma, ksiega, od, "do" FROM forma_prawna') == [
        (1, "SPOLKA_CYWILNA", "KSIEGI_RACHUNKOWE", "2026-03-15", None)
    ]


def test_przeksztalcenie_bez_wiersza_pyta_o_dzien_formy(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    odpowiedzi = {
        "rdzen.forma_prawna_od": "2019-04-01",
        "rdzen.forma_prawna_ksiega": "KPIR",
        "rdzen.profil_vat_od": "2019-04-01",
    }

    cel, nowa = _przenies_do_konca(nowa_baza, stara, odpowiedzi=odpowiedzi)

    assert cel.sprawy == ()
    assert _wiersze(nowa, "SELECT forma, ksiega, od FROM forma_prawna") == [("SPOLKA_CYWILNA", "KPIR", "2019-04-01")]


KONFIG_JDG: Mapping[str, object] = {
    "firma": {"nip": "1122003017", "forma_prawna": "jdg"},
    "dzialalnosc": {"data_rozpoczecia": date(2019, 4, 1), "status_vat": "niezarejestrowany"},
}


def test_forma_od_po_koncu_pierwszego_okna_jdg_to_odmowa_z_obiema_datami(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    # Profil JDG kończy się 2019-06-30, a odpowiedź daje początek formy 2019-07-01. Okno od > do nie przejdzie CHECK.
    _podmiot_firmy(stara)
    _profil_podatkowy(stara, 1, obowiazuje_do="2019-06-30")

    cel, nowa = _przenies_do_konca(
        nowa_baza, stara, odpowiedzi={"rdzen.forma_prawna_od": "2019-07-01"}, konfiguracja=KONFIG_JDG
    )

    assert [o.kod for o in cel.odmowy] == ["rdzen.forma_prawna_od_po_oknie"]
    odmowa = cel.odmowy[0]
    assert "od 2019-07-01" in odmowa.opis
    assert "koniec pierwszego okna JDG 2019-06-30" in odmowa.opis
    assert odmowa.co_dalej.startswith("Popraw datę początku formy prawnej")
    assert Pochodzenie("config", "firma.forma_prawna") in odmowa.zrodla
    assert Pochodzenie("profil_podatkowy", "1") in odmowa.zrodla
    assert _wiersze(nowa, "SELECT COUNT(*) FROM forma_prawna") == [(0,)]


def test_forma_od_rowny_koncowi_okna_jdg_przechodzi(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    # od == do to jeszcze poprawne okno, bo CHECK wymaga tylko do >= od.
    _podmiot_firmy(stara)
    _profil_podatkowy(stara, 1, obowiazuje_do="2019-06-30")

    cel, nowa = _przenies_do_konca(
        nowa_baza, stara, odpowiedzi={**ODPOWIEDZI_DOMYSLNE, "rdzen.forma_prawna_od": "2019-06-30"}, konfiguracja=KONFIG_JDG
    )

    assert cel.odmowy == ()
    assert _wiersze(nowa, 'SELECT forma, od, "do" FROM forma_prawna') == [("JDG", "2019-06-30", "2019-06-30")]


def test_ubezpieczony_przenosi_osoby_z_flaga_aktywny(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(
        stara,
        "ubezpieczony",
        {
            "id": 1,
            "imie": "Anna",
            "nazwisko": "Kowalska",
            "pesel": "90010112345",
            "rola": "wlasciciel",
            "aktywny": 1,
            "adres_miejscowosc": "Testowo",
            "utworzono_ts": "2019-01-01T10:00:00.000Z",
            "prawo_emerytury_renty": "brak",
        },
    )
    _wstaw(
        stara,
        "ubezpieczony",
        {
            "id": 2,
            "imie": "Jan",
            "nazwisko": "Nowak",
            "pesel": "85050554321",
            "rola": "pracownik",
            "aktywny": 0,
            "utworzono_ts": "2019-01-01T10:00:00.000Z",
        },
    )

    cel, nowa = _przenies_do_konca(nowa_baza, stara, odpowiedzi=ODPOWIEDZI_ZE_STATUSEM_VAT)

    assert cel.sprawy == ()
    assert _wiersze(nowa, "SELECT id, imie, nazwisko, pesel, rola, adres_miejscowosc, wycofano FROM osoba ORDER BY id") == [
        (1, "Anna", "Kowalska", "90010112345", "wlasciciel", "Testowo", None),
        (2, "Jan", "Nowak", "85050554321", "pracownik", None, "2024-06-30"),
    ]


def test_osoba_nieaktywna_bez_daty_zostaje_sprawa(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(
        stara,
        "ubezpieczony",
        {
            "id": 2,
            "imie": "Jan",
            "nazwisko": "Nowak",
            "pesel": "85050554321",
            "rola": "pracownik",
            "aktywny": 0,
            "utworzono_ts": "2019-01-01T10:00:00.000Z",
        },
    )
    nowa = nowa_baza("bez_daty.sqlite")

    cel = _przenies(stara, nowa, KONFIG_FIRMY)

    assert "rdzen.osoba_wycofano" in [s.kod for s in cel.sprawy]
    # Bez odpowiedzi osoba nie wchodzi do bazy, więc aktywny=0 nie staje się aktywną osobą.
    assert _wiersze(nowa, "SELECT COUNT(*) FROM osoba") == [(0,)]


def test_umowa_przenosi_kolumny_dokument_i_czas_zapisu(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(
        stara,
        "umowa",
        {
            "id": 3,
            "rodzaj": "umowa",
            "nazwa": "Najem lokalu",
            "kontrahent": "Testowy Sp.",
            "numer": "U/1",
            "data_wygasniecia": "2028-12-31",
            "bezterminowa": 0,
            "dokument_id": 7,
            "uwagi": "uwaga",
            "utworzono": "2026-01-02 09:00:00",
        },
    )

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert cel.odmowy == ()
    assert _wiersze(
        nowa,
        "SELECT id, rodzaj, nazwa, kontrahent, numer, data_wygasniecia, bezterminowa, dokument_id, uwagi FROM umowa",
    ) == [(3, "umowa", "Najem lokalu", "Testowy Sp.", "U/1", "2028-12-31", 0, 7, "uwaga")]


def test_wspolnik_spolki_przenosi_okno_i_odmawia_nieznanej_formy(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(
        stara,
        "wspolnik_spolki",
        {
            "id": 1,
            "nazwa": "Piotr",
            "udzial_licznik": 1,
            "udzial_mianownik": 2,
            "forma_opodatkowania": "skala",
            "wpisano_ts": "2026-01-01T10:00:00.000Z",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": None,
        },
    )
    _wstaw(
        stara,
        "wspolnik_spolki",
        {
            "id": 2,
            "nazwa": "Ewa",
            "udzial_licznik": 1,
            "udzial_mianownik": 2,
            "forma_opodatkowania": "karta",
            "wpisano_ts": "2026-01-01T10:00:00.000Z",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": None,
        },
    )

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert _wiersze(nowa, 'SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma, od, "do" FROM wspolnik') == [
        (1, "Piotr", 1, 2, "SKALA", "2026-01-01", None)
    ]
    assert [o.kod for o in cel.odmowy] == ["rdzen.wartosc_nieznana"]


def test_okres_zawieszenia_przenosi_okno(stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]) -> None:
    _wstaw(
        stara,
        "okres_zawieszenia",
        {
            "id": 1,
            "od": "2026-03-01",
            "do": "2026-05-31",
            "podstawa": "art. 1 testowy",
            "utworzono": "2026-02-01T10:00:00.000Z",
            "przychody_kasowe": 0,
            "rejestr": "ceidg",
        },
    )

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert cel.odmowy == ()
    assert _wiersze(nowa, 'SELECT id, rejestr, podstawa, od, "do", przychody_kasowo FROM okres_zawieszenia') == [
        (1, "ceidg", "art. 1 testowy", "2026-03-01", "2026-05-31", 0)
    ]


@pytest.mark.parametrize("odpowiedz", [0, 1, None])
def test_okres_zawieszenia_przenosi_odpowiedz_o_przychodach_kasowych(tmp_path: Path, odpowiedz: int | None) -> None:
    # Stara odpowiedź 0, 1 albo brak idzie przez `zaladuj` do `przychody_kasowo` bez zmiany, a dowód porównuje ją.
    plik = _stara_plik(
        tmp_path,
        [
            ("podmiot", PODMIOT),
            (
                "okres_zawieszenia",
                {
                    "id": 1,
                    "rejestr": "ceidg",
                    "podstawa": "choroba",
                    "od": "2026-01-01",
                    "do": "2026-01-31",
                    "utworzono": "2026-01-01T10:00:00.000Z",
                    "przychody_kasowe": odpowiedz,
                },
            ),
        ],
    )

    wynik, nowa = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_BEZ_PROFILU, ODPOWIEDZI_ZE_STATUSEM_VAT)

    assert wynik.odmowy == ()
    assert _zapytanie(nowa, "SELECT przychody_kasowo FROM okres_zawieszenia") == [(odpowiedz,)]
    pelny = opis_modulu.wczytaj(OPIS_RDZEN_PLIK)
    okresy = replace(pelny, tabele=tuple(t for t in pelny.tabele if t.stara == "okres_zawieszenia"), kontrole=())
    assert [r for w in dowod(plik, nowa, (okresy,)) for r in w.roznice] == []


def test_kontrahenci_cache_i_powiazany_daja_jeden_wiersz(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(
        stara,
        "kontrahenci_cache",
        {
            "nip": "1122003017",
            "nazwa": "Dostawca Testowy",
            "adres": "ul. Przykładowa 1",
            "data_zapisu": "2026-09-01 10:00:00",
            "status_vat": "Czynny",
        },
    )
    _wstaw(
        stara,
        "kontrahent_powiazany",
        {"identyfikator": "PL1122003017", "podmiot_powiazany": 1, "utworzono_ts": "2026-01-01T10:00:00.000Z"},
    )

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT nip, identyfikator, nazwa, adres, powiazany FROM kontrahent") == [
        ("1122003017", "PL1122003017", "Dostawca Testowy", "ul. Przykładowa 1", 1)
    ]
    # Forma z configu ma pochodzenie `config`, a kontrahenci dwa wiersze ze starej bazy.
    assert _wiersze(nowa, "SELECT stara_tabela, stare_id FROM przeniesienie_id ORDER BY stara_tabela") == [
        ("config", "firma.forma_prawna"),
        ("kontrahenci_cache", "1122003017"),
        ("kontrahent_powiazany", "PL1122003017"),
    ]


def test_nip_kontrahenta_zlego_ksztaltu_daje_odmowe_bez_wiersza(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(stara, "kontrahenci_cache", {"nip": "12345", "nazwa": "Dostawca Testowy", "adres": "ul. Przykładowa 1"})

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert [o.kod for o in cel.odmowy] == ["rdzen.nip_zly"]
    assert cel.odmowy[0].zrodla == (Pochodzenie("kontrahenci_cache", "12345"),)
    assert _wiersze(nowa, "SELECT COUNT(*) FROM kontrahent") == [(0,)]


def test_ten_sam_nip_z_dwoma_flagami_powiazania_to_odmowa_bez_wiersza(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    # `kontrahent_powiazany` ma klucz identyfikator, więc `1122004005` i `PL1122004005` to dwa wiersze tego
    # samego NIP. Flagi `podmiot_powiazany` różne (0 i 1) to sprzeczne dane: kontrahent nie wchodzi.
    _wstaw(stara, "kontrahent_powiazany", {"identyfikator": "1122004005", "podmiot_powiazany": 0, "utworzono_ts": "2026-01-01T10:00:00.000Z"})
    _wstaw(stara, "kontrahent_powiazany", {"identyfikator": "PL1122004005", "podmiot_powiazany": 1, "utworzono_ts": "2026-01-01T10:00:00.000Z"})

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert [o.kod for o in cel.odmowy] == ["rdzen.kontrahent_sprzeczny"]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM kontrahent") == [(0,)]


def test_data_wpisu_krs_spoza_kalendarza_to_odmowa_bez_przeksztalcenia(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    # CHECK GLOB w starej bazie przepuszcza 2026-13-45, więc data nie jest pewna i czytnik ją odrzuca.
    _wstaw(stara, "przeksztalcenie", {"id": 1, "data_wpisu_krs": "2026-13-45"})

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert "pole data_wpisu_krs ma wartość '2026-13-45'" in cel.odmowy[0].opis
    assert _wiersze(nowa, "SELECT COUNT(*) FROM forma_prawna WHERE id = 1") == [(0,)]


def test_zly_dzien_kursu_malego_podatnika_nie_bierze_dnia_z_poprzedniego_wiersza(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(stara, "maly_podatnik_kurs", {"id": 1, "rok": 2025, "dzien_kursu": "2025-10-01", "kurs": "4.2600"})
    _wstaw(stara, "maly_podatnik_kurs", {"id": 2, "rok": 2026, "dzien_kursu": "2026-13-45", "kurs": "4.2700"})

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert [(o.kod, o.zrodla) for o in cel.odmowy] == [
        ("przeniesienie.zapis_odrzucony", (Pochodzenie("maly_podatnik_kurs", "2"),))
    ]
    assert _wiersze(nowa, "SELECT data_kursu, kurs FROM kurs_waluty") == [("2025-10-01", "4.2600")]


def test_kontrahent_powiazany_z_identyfikatorem_zagranicznym_i_samym_nip(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(stara, "kontrahent_powiazany", {"identyfikator": "DE123456789", "podmiot_powiazany": 0, "utworzono_ts": "2026-01-01T10:00:00.000Z"})
    _wstaw(stara, "kontrahent_powiazany", {"identyfikator": "1122003025", "podmiot_powiazany": 1, "utworzono_ts": "2026-01-01T10:00:00.000Z"})

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT nip, identyfikator, powiazany FROM kontrahent ORDER BY identyfikator") == [
        (None, "DE123456789", 0),
        ("1122003025", "PL1122003025", 1),
    ]


def test_zmiana_ustawienia_daje_okna_do_dnia_przed_nastepna_zmiana(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _wstaw(
        stara,
        "zmiana_ustawienia",
        {"id": 1, "klucz": "kpir.testowy", "z_wartosci": "X", "na_wartosc": "A", "obowiazuje_od": "2026-02-01"},
    )
    _wstaw(
        stara,
        "zmiana_ustawienia",
        {"id": 2, "klucz": "kpir.testowy", "z_wartosci": "A", "na_wartosc": "B", "obowiazuje_od": "2026-07-01"},
    )
    _wstaw(
        stara,
        "zmiana_ustawienia",
        {
            "id": 3,
            "klucz": "dzialalnosc.status_vat",
            "z_wartosci": "czynny",
            "na_wartosc": "zwolniony",
            "obowiazuje_od": "2026-03-01",
        },
    )

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert _wiersze(nowa, 'SELECT klucz, wartosc, od, "do" FROM ustawienie ORDER BY od') == [
        ("kpir.testowy", "A", "2026-02-01", "2026-06-30"),
        ("kpir.testowy", "B", "2026-07-01", None),
    ]
    # Status VAT nie zapisuje się jako ustawienie. Bez okna profilu VAT zmiana nie ma gdzie wejść, więc daje odmowę.
    assert [o.kod for o in cel.odmowy] == ["rdzen.status_vat_zmiana"]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_vat") == [(0,)]


def _profil_podatkowy(stara: sqlite3.Connection, id_: int, **zmiany: object) -> None:
    wiersz: dict[str, object] = {
        "id": id_,
        "forma_opodatkowania": "liniowy",
        "status_vat": "czynny",
        "czestotliwosc_jpk": "miesieczna",
        "kod_urzedu_skarbowego": "1401",
        "nazwa_urzedu": "Urząd Testowy",
        "adres_urzedu": "ul. Próbna 1, 00-001 Testowo",
        "nip_urzedu": None,
        "wplaty_ryczaltu": "miesieczna",
        "zaliczki_sposob": None,
        "posrednik_art2pkt25b": None,
        "wylaczenia_art113": None,
        "metoda_kasowa": None,
        "wczesniejsza_dzialalnosc": None,
        "obowiazuje_od": "2019-04-01",
        "obowiazuje_do": None,
        **zmiany,
    }
    _wstaw(stara, "profil_podatkowy", wiersz)


def _podmiot_firmy(stara: sqlite3.Connection) -> None:
    _wstaw(stara, "podmiot", {"id": 1, "entity_id": "e1", "nazwa": "Firma Próbna", "utworzono_ts": "2019-01-01T10:00:00.000Z"})


def test_wczesniejsza_dzialalnosc_ustawiona_daje_oswiadczenie_na_rok_rozpoczecia(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _podmiot_firmy(stara)
    _profil_podatkowy(stara, 1, wczesniejsza_dzialalnosc=1)

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert cel.odmowy == ()
    assert _wiersze(nowa, 'SELECT rodzaj, kod, od, "do", osoba_id, wartosc FROM oswiadczenie') == [
        ("pit.wczesniejsza_dzialalnosc", "art_22k_11", "2019-01-01", "2019-12-31", None, "1")
    ]


def test_wczesniejsza_dzialalnosc_pusta_nie_daje_oswiadczenia(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _podmiot_firmy(stara)
    _profil_podatkowy(stara, 1, wczesniejsza_dzialalnosc=None)

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT COUNT(*) FROM oswiadczenie") == [(0,)]


def test_rozne_odpowiedzi_o_wczesniejszej_dzialalnosci_sa_sprzeczne(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _podmiot_firmy(stara)
    _profil_podatkowy(stara, 1, wczesniejsza_dzialalnosc=0, obowiazuje_od="2019-04-01", obowiazuje_do="2019-06-30")
    _profil_podatkowy(stara, 2, wczesniejsza_dzialalnosc=1, obowiazuje_od="2019-07-01", obowiazuje_do=None)

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert [o.kod for o in cel.odmowy] == ["rdzen.wczesniejsza_sprzeczna"]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM oswiadczenie") == [(0,)]


def test_zmiana_statusu_vat_w_kartotece_dzieli_okno_profilu_vat(
    stara: sqlite3.Connection, nowa_baza: Callable[[str], sqlite3.Connection]
) -> None:
    _profil_podatkowy(stara, 1, obowiazuje_od="2026-01-01", status_vat="czynny", czestotliwosc_jpk="kwartalna", metoda_kasowa=1)
    _wstaw(
        stara,
        "zmiana_ustawienia",
        {
            "id": 1,
            "klucz": "dzialalnosc.status_vat",
            "z_wartosci": "czynny",
            "na_wartosc": "zwolniony",
            "obowiazuje_od": "2026-03-01",
        },
    )

    cel, nowa = _przenies_do_konca(nowa_baza, stara)

    assert cel.odmowy == ()
    assert _wiersze(nowa, 'SELECT status, czestotliwosc_jpk, metoda_kasowa, od, "do" FROM profil_vat ORDER BY od') == [
        ("czynny", "kwartalna", 1, "2026-01-01", "2026-02-28"),
        ("zwolniony", "kwartalna", 1, "2026-03-01", None),
    ]


def _stara_z_tsv(plik: Path) -> sqlite3.Connection:
    """Stara baza o wszystkich kolumnach z `stary_schemat.tsv`, bo dowód czyta po nazwie każdą kolumnę opisu.

    Bez ograniczeń CHECK, bo testy wstawiają tylko kolumny, których potrzebują.
    """
    from eliczydlo.przeniesienie.zrodlo import STARY_SCHEMAT, ZNACZNIK_MIGRACJI

    tabele: dict[str, list[str]] = {}
    for linia in STARY_SCHEMAT.read_text(encoding="utf-8").splitlines()[1:]:
        tabela, kolumna, typ = linia.split("|")
        if tabela != ZNACZNIK_MIGRACJI:
            domyslnie = " NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))" if (tabela, kolumna) in _CZAS_Z_DEFAULTEM else ""
            tabele.setdefault(tabela, []).append(f'"{kolumna}" {typ}{domyslnie}')
    conn = sqlite3.connect(plik)
    for tabela, kolumny in tabele.items():
        conn.execute(f'CREATE TABLE "{tabela}" ({", ".join(kolumny)})')
    return conn


# Kolumny czasu zapisu, które stara migracja wypełnia domyślnie w UTC z `Z`. Atrapa ma ten sam DEFAULT, bo kod
# czyta je bez wartości tylko wtedy, gdy baza jej nie wypełniła.
_CZAS_Z_DEFAULTEM = {
    ("maly_podatnik_kurs", "wpisano_ts"),
    ("profil_podatkowy", "utworzono_ts"),
    ("profil_vat_spolki", "utworzono"),
    ("zmiana_ustawienia", "zastosowano_ts"),
}


def test_osoba_umowa_okres_kontrahent_odtwarzaja_sie_bez_roznic(tmp_path: Path) -> None:
    # Osoba bez emerytury i niepełnosprawności, umowa z czasem z migracji 0044, okres i powiązany kontrahent.
    # Umowa wskazuje dokument 7, który jest w starej bazie, więc ładowanie idzie tak jak w budowie: z kluczami obcymi wyłączonymi.
    plik = _stara_plik(
        tmp_path,
        [
            ("podmiot", PODMIOT),
            (
                "ubezpieczony",
                {
                    "id": 1,
                    "imie": "Anna",
                    "nazwisko": "Kowalska",
                    "pesel": "90010112345",
                    "rola": "wlasciciel",
                    "aktywny": 1,
                    "utworzono_ts": "2019-01-01T10:00:00.000Z",
                    "prawo_emerytury_renty": "0",
                    "stopien_niepelnosprawnosci": "0",
                },
            ),
            (
                "dokument",
                {
                    "id": 7,
                    "rodzaj": "inny",
                    "numer_dokumentu": "U/1",
                    "kontrahent_nip": "1122004005",
                    "data_dokumentu": "2026-01-02",
                    "kwota_brutto": "100.00",
                    "sciezka": "skany/umowa.pdf",
                    "zrodlo": "import",
                    "wersja": 1,
                    "dodano_ts": "2026-01-02T09:00:00.000Z",
                },
            ),
            (
                "umowa",
                {
                    "id": 3,
                    "rodzaj": "umowa",
                    "nazwa": "Najem lokalu",
                    "kontrahent": "Testowy Sp.",
                    "numer": "U/1",
                    "data_wygasniecia": "2028-12-31",
                    "bezterminowa": 0,
                    "dokument_id": 7,
                    "uwagi": "uwaga",
                    "utworzono": "2026-01-02 09:00:00",
                },
            ),
            (
                "okres_zawieszenia",
                {
                    "id": 1,
                    "rejestr": "ceidg",
                    "podstawa": "choroba",
                    "od": "2026-01-01",
                    "do": "2026-01-31",
                    "utworzono": "2026-01-01T10:00:00.000Z",
                },
            ),
            (
                "kontrahent_powiazany",
                {"identyfikator": "PL1122004005", "podmiot_powiazany": 1, "utworzono_ts": "2026-01-01T10:00:00.000Z"},
            ),
        ],
    )

    wynik, nowa = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_BEZ_PROFILU, ODPOWIEDZI_ZE_STATUSEM_VAT)

    assert wynik.odmowy == ()
    assert wynik.sprawy == ()
    assert _zapytanie(nowa, "SELECT dokument_id FROM umowa") == [(7,)]
    pelny = opis_modulu.wczytaj(OPIS_RDZEN_PLIK)
    wybrany = replace(
        pelny,
        tabele=tuple(
            t for t in pelny.tabele if t.stara in {"ubezpieczony", "umowa", "okres_zawieszenia", "kontrahent_powiazany"}
        ),
        kontrole=(),
    )
    wyniki = {w.tabela: w for w in dowod(plik, nowa, (wybrany,))}

    assert {t: (w.wierszy_przed, w.wierszy_po) for t, w in wyniki.items()} == {
        "ubezpieczony": (1, 1),
        "umowa": (1, 1),
        "okres_zawieszenia": (1, 1),
        "kontrahent_powiazany": (1, 1),
    }
    assert [r for w in wyniki.values() for r in w.roznice] == []


def test_odtworzenie_nie_zwraca_null_jako_entity_id() -> None:
    # Stara kolumna entity_id jest NOT NULL, więc NULL w odtworzeniu to różnica przy każdym wierszu.
    import tomllib
    from pathlib import Path as SciezkaPliku

    from eliczydlo.przeniesienie.moduly import rdzen as rdzen_modul

    opis = tomllib.loads(
        (SciezkaPliku(rdzen_modul.__file__).resolve().parents[1] / "opisy" / "rdzen.toml").read_text(encoding="utf-8")
    )
    for tabela in opis["tabela"]:
        assert "NULL AS entity_id" not in tabela["odtworzenie"], tabela["stara"]


# Scenariusze przez prawdziwe `zaladuj` na świeżej migracji i prawdziwym opisie rdzen.toml, jak w budowie.
OPIS_RDZEN_PLIK = Path(rdzen_modul.__file__).resolve().parents[1] / "opisy" / "rdzen.toml"
PODMIOT = {"id": 1, "entity_id": "1122003017", "nazwa": "Firma Próbna", "utworzono_ts": "2019-01-01T10:00:00.000Z"}
KONFIG_JDG_Z_NAZWA: Mapping[str, object] = {
    "firma": {"nip": "1122003017", "regon": "123456785", "forma_prawna": "jdg", "nazwa": "Firma Próbna"},
    "dzialalnosc": {"data_rozpoczecia": date(2019, 4, 1)},
}
KONFIG_SPOLKA_ZOO: Mapping[str, object] = {
    "firma": {"nip": "1122003017", "regon": "123456785", "forma_prawna": "sp_zoo", "nazwa": "Firma Próbna"},
    "dzialalnosc": {"data_rozpoczecia": date(2019, 4, 1)},
}
# Bez profilu w starej bazie status VAT idzie z configu i pyta o dzień, więc ta konfiguracja ma status.
KONFIG_JDG_BEZ_PROFILU: Mapping[str, object] = {
    "firma": {"nip": "1122003017", "regon": "123456785", "forma_prawna": "jdg", "nazwa": "Firma Próbna"},
    "dzialalnosc": {"data_rozpoczecia": date(2019, 4, 1), "status_vat": "niezarejestrowany"},
}
ODPOWIEDZI_SPOLKA: Mapping[str, str] = {
    **ODPOWIEDZI_ZE_STATUSEM_VAT,
    "rdzen.cit_status_przeksztalcenie": "pozostaly",
    "rdzen.cit_zaliczki_przeksztalcenie": "miesieczna",
    "rdzen.vat_status_przeksztalcenie": "czynny",
    "rdzen.vat_czestotliwosc_przeksztalcenie": "miesieczna",
}
PROFIL_JDG: dict[str, object] = {
    "id": 1,
    "forma_opodatkowania": "liniowy",
    "zaliczki_sposob": "miesieczne",
    "wplaty_ryczaltu": "miesieczna",
    "status_vat": "czynny",
    "czestotliwosc_jpk": "miesieczna",
    "metoda_kasowa": 0,
    "kod_urzedu_skarbowego": "0201",
    "nazwa_urzedu": "Urząd Testowy",
    "adres_urzedu": "ul. Testowa 1",
    "nip_urzedu": "1234567890",
    "utworzono_ts": "2025-12-31T10:00:00.000Z",
}


def _stara_plik(tmp_path: Path, wiersze: list[tuple[str, Mapping[str, object]]]) -> Path:
    plik = tmp_path / "stara.sqlite"
    stara = _stara_z_tsv(plik)
    for tabela, wiersz in wiersze:
        _wstaw(stara, tabela, wiersz)
    stara.commit()
    stara.close()
    return plik


def _zaladuj_rdzen(
    tmp_path: Path,
    stara_plik: Path,
    konfiguracja: Mapping[str, object],
    odpowiedzi: Mapping[str, str],
) -> tuple[WynikLadowania, Path]:
    """Ładuje moduł rdzen przez `zaladuj` tak jak budowa i zwraca wynik oraz plik nowej bazy.

    Odpowiedzi idą po kodzie sprawy, aż żadnej otwartej nie zostanie, bo jedna sprawa potrafi otworzyć następną.
    """
    wybory: tuple[WyborSprawy, ...] = ()
    for runda in range(ODPOWIEDZI_LIMIT):
        nowa_plik = tmp_path / f"nowa{runda}.sqlite"
        nowa = baza.otworz(nowa_plik)
        baza.migruj(nowa, teraz=ZEGAR.teraz())
        # Tak jak budowa: klucze obce wyłączone na ładowanie, bo dokument idzie po wierszach, które na niego wskazują.
        nowa.execute("PRAGMA foreign_keys = OFF")
        nowa.execute("BEGIN IMMEDIATE")
        stara = sqlite3.connect(stara_plik)
        try:
            wynik = zaladuj(Zrodlo(polaczenie=stara, konfiguracja=konfiguracja), nowa, ("rdzen",), wybory, ZEGAR)
        finally:
            stara.close()
        nowa.execute("COMMIT")
        nowa.close()
        otwarte = [s for s in wynik.sprawy if s.kod in odpowiedzi]
        if not otwarte:
            return wynik, nowa_plik
        wybory = wybory + tuple(
            WyborSprawy(sprawa=s.sprawa, wybor=odpowiedzi[s.kod], powod="test") for s in otwarte
        )
    raise AssertionError("Sprawy nie kończą się w rozsądnej liczbie biegów.")


def _zapytanie(plik: Path, sql: str) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(plik)
    try:
        return [tuple(w) for w in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def _dowod_rdzen(stara_plik: Path, nowa_plik: Path) -> tuple[DowodTabeli, ...]:
    return dowod(stara_plik, nowa_plik, (opis_modulu.wczytaj(OPIS_RDZEN_PLIK),))


def _bez_roznic(wyniki: tuple[DowodTabeli, ...]) -> None:
    assert [(w.tabela, r) for w in wyniki for r in w.roznice] == []
    assert [(w.tabela, s.nazwa, s.przed, s.po) for w in wyniki for s in w.sumy if s.przed != s.po] == []


def test_zmiana_statusu_vat_w_polowie_roku_dzieli_okno_bez_podwojenia(tmp_path: Path) -> None:
    # Profil zwolniony od 2026-01-01, a w starym programie status VAT zmieniony na czynny od 2026-07-01.
    profil = {**PROFIL_JDG, "status_vat": "zwolniony", "obowiazuje_od": "2026-01-01", "obowiazuje_do": None}
    plik = _stara_plik(
        tmp_path,
        [
            ("podmiot", PODMIOT),
            ("profil_podatkowy", profil),
            (
                "zmiana_ustawienia",
                {
                    "id": 1,
                    "klucz": "dzialalnosc.status_vat",
                    "z_wartosci": "zwolniony",
                    "na_wartosc": "czynny",
                    "obowiazuje_od": "2026-07-01",
                },
            ),
        ],
    )

    wynik, nowa = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_Z_NAZWA, ODPOWIEDZI_ZE_STATUSEM_VAT)

    assert wynik.odmowy == ()
    assert wynik.sprawy == ()
    assert _zapytanie(nowa, "SELECT status, od, \"do\" FROM profil_vat ORDER BY od") == [
        ("zwolniony", "2026-01-01", "2026-06-30"),
        ("czynny", "2026-07-01", None),
    ]
    assert _zapytanie(nowa, "SELECT forma, od, \"do\" FROM profil_pit") == [("LINIOWY", "2026-01-01", None)]
    _bez_roznic(_dowod_rdzen(plik, nowa))


def test_jdg_przeksztalcona_w_spolke_przycina_profil_i_odtwarza_sie(tmp_path: Path) -> None:
    # JDG od 2019-04-01 bez końca, wpis do KRS 2026-07-01. Profil kończy się dzień przed wpisem.
    plik = _stara_plik(
        tmp_path,
        [
            ("podmiot", PODMIOT),
            ("profil_podatkowy", {**PROFIL_JDG, "obowiazuje_od": "2019-04-01", "obowiazuje_do": None}),
            ("przeksztalcenie", {"id": 1, "data_wpisu_krs": "2026-07-01"}),
        ],
    )

    wynik, nowa = _zaladuj_rdzen(tmp_path, plik, KONFIG_SPOLKA_ZOO, ODPOWIEDZI_SPOLKA)

    assert wynik.odmowy == ()
    assert wynik.sprawy == ()
    assert _zapytanie(nowa, "SELECT forma, od, \"do\" FROM profil_pit") == [("LINIOWY", "2019-04-01", "2026-06-30")]
    assert _zapytanie(nowa, "SELECT status, od, \"do\" FROM profil_vat ORDER BY od") == [
        ("czynny", "2019-04-01", "2026-06-30"),
        ("czynny", "2026-07-01", None),
    ]
    assert _zapytanie(nowa, "SELECT forma, ksiega, od, \"do\" FROM forma_prawna ORDER BY od") == [
        ("JDG", "KPIR", "2019-04-01", "2026-06-30"),
        ("SPOLKA_ZOO", "KSIEGI_RACHUNKOWE", "2026-07-01", None),
    ]
    _bez_roznic(_dowod_rdzen(plik, nowa))


def _stara_dokumenty(tmp_path: Path, dodatkowe: list[tuple[str, Mapping[str, object]]] | None = None) -> Path:
    """Jeden wiersz w każdej tabeli, którą niesie dokument: złożenie, kopia, dwa dokumenty, rozstrzygnięcie,
    plik oczekujący z wpisem dziennika, wpłata i umowa, które oba wskazują dokument."""
    wiersze: list[tuple[str, Mapping[str, object]]] = [
        ("podmiot", PODMIOT),
        (
            "dokument",
            {
                "id": 1,
                "rodzaj": "faktura_zakupu",
                "numer_dokumentu": "FV/1/2026",
                "nr_ksef": None,
                "kontrahent_nip": "1122004005",
                "data_dokumentu": "2026-10-20",
                "kwota_brutto": "1230.00",
                "hash_sha256": base64.b64encode(hashlib.sha256(b"faktura A").digest()).decode("ascii"),
                "rozmiar_bajtow": 2048,
                "sciezka": "skany/faktura.pdf",
                "zrodlo": "import",
                "wersja": 1,
                "poprzednia_wersja_id": None,
                "encja_typ": "wplata",
                "encja_id": 1,
                "dodano_ts": "2027-01-02T09:00:00.000Z",
            },
        ),
        (
            "dokument",
            {
                "id": 2,
                "rodzaj": "faktura_zakupu",
                "numer_dokumentu": "FV/2/2026",
                "nr_ksef": None,
                "kontrahent_nip": "1122004005",
                "data_dokumentu": "2026-10-21",
                "kwota_brutto": "50.00",
                "hash_sha256": base64.b64encode(hashlib.sha256(b"faktura B").digest()).decode("ascii"),
                "rozmiar_bajtow": 512,
                "sciezka": "skany/faktura-b.pdf",
                "zrodlo": "import",
                "wersja": 1,
                "poprzednia_wersja_id": None,
                "encja_typ": None,
                "encja_id": None,
                "dodano_ts": "2027-01-02T09:00:00.000Z",
            },
        ),
        (
            "zlozenie",
            {
                "id": 1,
                "kanal": "ceidg",
                "rodzaj": "CIT-8",
                "okres": "2026",
                "identyfikator": "UPO-7",
                "kwota": "1230.00",
                "zlozono": "2027-01-02 09:00:00",
                "status": "przyjete",
                "zrodlo": "recznie",
                "numer_dokumentu": 3,
                "utworzono": "2027-01-02 09:00:00",
            },
        ),
        (
            "kopia_zapasowa",
            {
                "id": 1,
                "rodzaj": "zrzut",
                "udane": 1,
                "nazwa_pliku": "kopia-testowa.zip",
                "sha256": "c" * 64,
                "rozmiar_bajtow": 2048,
                "lokalizacja": "dysk-testowy",
                "wykonano_ts": "2027-01-02T09:10:00.000Z",
            },
        ),
        (
            "rozstrzygniecie_duplikatu",
            {
                "id": 1,
                "dokument_a_id": 1,
                "dokument_b_id": 2,
                "rozstrzygniecie": "nie_duplikat",
                "rozstrzygnieto_ts": "2027-01-02T09:30:00.000Z",
            },
        ),
        (
            "dziennik_zdarzen",
            {
                "id": 1,
                "ts": "2027-01-02T09:00:00.000Z",
                "operacja": "backup.zrobiono",
                "encja": "backup",
            },
        ),
        (
            "plik_oczekujacy",
            {
                "id": 1,
                "wpis_id": 1,
                "sciezka": "oczekujace/plik.xml",
                "bajty": b"<x/>",
                "utworzono_ts": "2027-01-02 09:05:00",
            },
        ),
        (
            "wplata",
            {
                "id": 1,
                "rodzaj": "zaliczka_pit",
                "data_wplaty": "2026-10-05",
                "okres": "2026-09",
                "kwota": "150.00",
                "utworzono": "2026-10-05 09:00:00",
                "dokument_id": 1,
            },
        ),
        (
            "umowa",
            {
                "id": 1,
                "rodzaj": "umowa",
                "nazwa": "Najem lokalu",
                "kontrahent": "Testowy Sp.",
                "numer": "U/1",
                "data_wygasniecia": "2028-12-31",
                "bezterminowa": 0,
                "dokument_id": 1,
                "uwagi": "uwaga",
                "utworzono": "2026-01-02 09:00:00",
            },
        ),
    ]
    wiersze.extend(dodatkowe or [])
    return _stara_plik(tmp_path, wiersze)


def test_zlozenie_kopia_dokument_rozstrzygniecie_plik_i_umowa_z_wplata_odtwarzaja_sie(tmp_path: Path) -> None:
    plik = _stara_dokumenty(tmp_path)

    wynik, nowa = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_BEZ_PROFILU, ODPOWIEDZI_ZE_STATUSEM_VAT)

    assert wynik.odmowy == ()
    assert wynik.sprawy == ()
    for tabela in ("zlozenie", "kopia_zapasowa", "rozstrzygniecie_duplikatu", "plik_oczekujacy", "umowa", "wplata"):
        assert _zapytanie(nowa, f"SELECT COUNT(*) FROM {tabela}") == [(1,)], tabela
    assert _zapytanie(nowa, "SELECT COUNT(*) FROM dokument") == [(2,)]
    assert _zapytanie(nowa, "SELECT dokument_id FROM umowa") == [(1,)]
    assert _zapytanie(nowa, "SELECT dokument_id FROM wplata") == [(1,)]
    _bez_roznic(_dowod_rdzen(plik, nowa))


def test_umowa_wskazujaca_nieistniejacy_dokument_daje_odmowe_z_wierszem(tmp_path: Path) -> None:
    # Klucz obcy wyłączony na ładowanie, więc naruszenie znajduje dopiero kontrola po załadowaniu.
    plik = _stara_dokumenty(
        tmp_path,
        [("umowa", {"id": 2, "rodzaj": "polisa", "nazwa": "OC", "bezterminowa": 1, "dokument_id": 99, "utworzono": "2026-01-03 09:00:00"})],
    )

    wynik, _nowa = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_BEZ_PROFILU, ODPOWIEDZI_ZE_STATUSEM_VAT)

    assert [o.kod for o in wynik.odmowy] == ["przeniesienie.wiszace_wskazanie"]
    assert "umowa nr 2" in wynik.odmowy[0].opis
    assert "dokument nr 99" in wynik.odmowy[0].opis


BRAK_ADRESU_OSOBY = Adres(None, None, None, None, None, None, None, None)
OSOBA_ANNA_Z_PESEL: dict[str, object] = {
    "id": 1,
    "aktywny": 1,
    "utworzono_ts": "2019-01-01T10:00:00.000Z",
    "entity_id": "e1",
    "imie": "Anna",
    "nazwisko": "Testowa",
    "pesel": "85030700009",
    "rola": "wspolnik",
}


def test_osoba_z_pesel_po_przeniesieniu_da_sie_czytac_i_zmienic(tmp_path: Path) -> None:
    # PESEL 85030700009: data 7.03.1985, dziesiąta cyfra 0, więc kobieta. Stara kartoteka nie niesie tych pól.
    plik = _stara_plik(tmp_path, [("ubezpieczony", OSOBA_ANNA_Z_PESEL)])

    wynik, nowa_plik = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_BEZ_PROFILU, ODPOWIEDZI_ZE_STATUSEM_VAT)

    assert wynik.odmowy == ()
    conn = sqlite3.connect(nowa_plik)
    try:
        k = kontekst_testowy(conn)
        [(osoba_id,)] = conn.execute("SELECT id FROM osoba").fetchall()
        czytana = usluga_osoby.osoba(k, osoba_id)
        assert czytana.data_urodzenia == date(1985, 3, 7)
        assert czytana.kobieta is True
        usluga_osoby.zapisz_osobe(
            k,
            ZapiszOsobe(
                id=osoba_id,
                imie="Anna",
                nazwisko="Nowa",
                pesel="85030700009",
                data_urodzenia=None,
                kobieta=None,
                nip=None,
                rola=Rola.WSPOLNIK,
                adres=BRAK_ADRESU_OSOBY,
                kod_urzedu_skarbowego=None,
            ),
        )
        assert usluga_osoby.osoba(k, osoba_id).nazwisko == "Nowa"
    finally:
        conn.close()


def test_wspolnik_po_przeniesieniu_wskazuje_osobe_po_imieniu_i_nazwisku(tmp_path: Path) -> None:
    # Stara baza wiąże wspólnika tylko nazwą "Imię Nazwisko", więc numer osoby dostaje przez tę nazwę.
    plik = _stara_plik(
        tmp_path,
        [
            ("ubezpieczony", OSOBA_ANNA_Z_PESEL),
            (
                "wspolnik_spolki",
                {
                    "id": 1,
                    "nazwa": "Anna Testowa",
                    "udzial_licznik": 1,
                    "udzial_mianownik": 2,
                    "forma_opodatkowania": "liniowy",
                    "wpisano_ts": "2019-04-01T10:00:00.000Z",
                    "obowiazuje_od": "2019-04-01",
                    "obowiazuje_do": None,
                },
            ),
        ],
    )

    _wynik, nowa_plik = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_BEZ_PROFILU, ODPOWIEDZI_ZE_STATUSEM_VAT)

    conn = sqlite3.connect(nowa_plik)
    try:
        k = kontekst_testowy(conn)
        [(osoba_id,)] = conn.execute("SELECT id FROM osoba").fetchall()
        assert usluga_osoby.osoba_wspolnika(k, "1") == osoba_id
        assert [w.osoba_id for w in usluga_osoby.wspolnicy(k, date(2020, 1, 1))] == [osoba_id]
    finally:
        conn.close()


# Firma z adresem siedziby i PKD w configu, jak w starym programie: adres składa się z `[firma] siedziba_*`.
_FIRMA_Z_SIEDZIBA: dict[str, object] = {
    "nip": "1122003017",
    "regon": "123456785",
    "nazwa": "Firma Próbna",
    "pkd": "62.01.Z",
    "siedziba_wojewodztwo": "małopolskie",
    "siedziba_powiat": "Kraków",
    "siedziba_gmina": "Kraków",
    "siedziba_miejscowosc": "Kraków",
    "siedziba_ulica": "Długa",
    "siedziba_nr_domu": "5",
    "siedziba_kod_pocztowy": "31-000",
}
KONFIG_JDG_Z_SIEDZIBA: Mapping[str, object] = {
    "firma": {**_FIRMA_Z_SIEDZIBA, "forma_prawna": "jdg"},
    "podatnik": {"email": "jan@example.test"},
    "dzialalnosc": {"data_rozpoczecia": date(2019, 4, 1), "status_vat": "niezarejestrowany"},
}
ODPOWIEDZI_FIRMY: Mapping[str, str] = {**ODPOWIEDZI_ZE_STATUSEM_VAT, "rdzen.ustawienie_od": "2019-04-01"}


def test_adres_i_pkd_z_configu_czyta_usluga_firmy(tmp_path: Path) -> None:
    # Config z adresem siedziby i PKD przechodzi przeniesienie, a usługa firmy czyta te same wartości.
    plik = _stara_plik(tmp_path, [("podmiot", PODMIOT)])

    wynik, nowa_plik = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_Z_SIEDZIBA, ODPOWIEDZI_FIRMY)

    assert [o.kod for o in wynik.odmowy if o.kod.startswith(("rdzen.adres", "rdzen.pkd"))] == []
    conn = sqlite3.connect(nowa_plik)
    try:
        formularz = biezace_formularz(kontekst_testowy(conn))
    finally:
        conn.close()
    assert formularz.adres_kraj == "Polska"
    assert formularz.adres_wojewodztwo == "małopolskie"
    assert formularz.adres_powiat == "Kraków"
    assert formularz.adres_gmina == "Kraków"
    assert formularz.adres_miejscowosc == "Kraków"
    assert formularz.adres_ulica == "Długa"
    assert formularz.adres_nr_domu == "5"
    assert formularz.adres_nr_lokalu is None
    assert formularz.adres_kod_pocztowy == "31-000"
    assert formularz.pkd_glowny == "62.01.Z"
    assert formularz.pkd_pozostale == ()
    assert formularz.email == "jan@example.test"


def test_brak_adresu_siedziby_daje_odmowe_a_odczyt_nie_pada(tmp_path: Path) -> None:
    # Bez kluczy siedziba_* przeniesienie zgłasza brak adresu, PKD dalej przechodzi, a odczyt adresu daje pusto.
    konfiguracja: Mapping[str, object] = {
        "firma": {
            **{k: v for k, v in _FIRMA_Z_SIEDZIBA.items() if not k.startswith("siedziba_")},
            "forma_prawna": "jdg",
        },
        "dzialalnosc": {"data_rozpoczecia": date(2019, 4, 1), "status_vat": "niezarejestrowany"},
    }
    plik = _stara_plik(tmp_path, [("podmiot", PODMIOT)])

    wynik, nowa_plik = _zaladuj_rdzen(tmp_path, plik, konfiguracja, ODPOWIEDZI_FIRMY)

    assert [o.kod for o in wynik.odmowy if o.kod == "rdzen.adres_siedziby_brak"] == ["rdzen.adres_siedziby_brak"]
    conn = sqlite3.connect(nowa_plik)
    try:
        k = kontekst_testowy(conn)
        assert biezace_formularz(k).adres_kraj == ""
        assert biezace_formularz(k).pkd_glowny == "62.01.Z"
        # Zapis bez adresu to pusty tekst, jaki zostawia zmiana firmy. Odczyt traktuje go jak brak adresu, nie jak błąd JSON.
        usluga_zapisy.zmien_ustawienie(k, "firma.adres", "", date(2027, 1, 1))
        assert biezace_formularz(k).adres_kraj == ""
    finally:
        conn.close()


def test_email_przenosi_sie_pod_firma_email_wedlug_formy(tmp_path: Path) -> None:
    # Spółka z o.o. bierze e-mail z `[spolka]`, a podatnik z `[podatnik]` jest obcy i nie trafia do bazy.
    konfiguracja: Mapping[str, object] = {
        "firma": {**_FIRMA_Z_SIEDZIBA, "forma_prawna": "sp_zoo"},
        "spolka": {"email": "biuro@spolka.example"},
        "podatnik": {"email": "jan@example.test"},
        "dzialalnosc": {"data_rozpoczecia": date(2019, 4, 1), "status_vat": "niezarejestrowany"},
    }
    plik = _stara_plik(tmp_path, [("podmiot", PODMIOT)])

    _wynik, nowa_plik = _zaladuj_rdzen(tmp_path, plik, konfiguracja, {**ODPOWIEDZI_SPOLKA, "rdzen.ustawienie_od": "2019-04-01"})

    conn = sqlite3.connect(nowa_plik)
    try:
        wiersze = conn.execute("SELECT klucz, wartosc FROM ustawienie WHERE klucz = 'firma.email' ORDER BY id").fetchall()
    finally:
        conn.close()
    assert wiersze == [("firma.email", "biuro@spolka.example")]


def test_zaplanowany_adres_nie_jest_cofany_przez_formularz(tmp_path: Path) -> None:
    # Adres zapisany na przyszły dzień zostaje, a formularz zmiany podstawia ostatnio zapisany, nie dzisiejszy.
    plik = _stara_plik(tmp_path, [("podmiot", PODMIOT)])
    _wynik, nowa_plik = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_Z_SIEDZIBA, ODPOWIEDZI_FIRMY)
    polna = AdresFirmy(
        kraj="Polska",
        wojewodztwo="małopolskie",
        powiat="Kraków",
        gmina="Kraków",
        miejscowosc="Kraków",
        ulica="Polna",
        nr_domu="1",
        nr_lokalu=None,
        kod_pocztowy="31-000",
    )
    conn = sqlite3.connect(nowa_plik)
    try:
        k = kontekst_testowy(conn)
        usluga_zapisy.zmien_ustawienie(k, "firma.adres", adres_do_json(polna), date(2027, 2, 1))
        assert biezace_formularz(k).adres_ulica == "Polna"
        wpisy = conn.execute("SELECT od FROM ustawienie WHERE klucz = 'firma.adres' ORDER BY od").fetchall()
    finally:
        conn.close()
    assert [od for (od,) in wpisy] == ["2019-04-01", "2027-02-01"]


# Spółka cywilna z dwoma wspólnikami, każdy 1/2 od 2019-04-01. Stara baza wiąże ich tylko nazwą.
PIOTR_STARY: dict[str, object] = {
    "id": 2,
    "aktywny": 1,
    "utworzono_ts": "2019-01-01T10:00:00.000Z",
    "entity_id": "e1",
    "imie": "Piotr",
    "nazwisko": "Próbny",
    "pesel": None,
    "rola": "wspolnik",
}


def _stara_spolka(tmp_path: Path) -> Path:
    return _stara_plik(
        tmp_path,
        [
            ("ubezpieczony", OSOBA_ANNA_Z_PESEL),
            ("ubezpieczony", PIOTR_STARY),
            *(
                (
                    "wspolnik_spolki",
                    {
                        "id": id_,
                        "nazwa": nazwa,
                        "udzial_licznik": 1,
                        "udzial_mianownik": 2,
                        "forma_opodatkowania": "liniowy",
                        "wpisano_ts": "2019-04-01T10:00:00.000Z",
                        "obowiazuje_od": "2019-04-01",
                        "obowiazuje_do": None,
                    },
                )
                for id_, nazwa in ((1, "Anna Testowa"), (2, "Piotr Próbny"))
            ),
        ],
    )


def _kontekst_spolki(conn: sqlite3.Connection) -> Kontekst:
    cechy = Cechy(
        forma=Forma.SPOLKA_CYWILNA,
        ksiega=Ksiega.KPIR,
        opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
        vat=StatusVat.CZYNNY,
    )
    firma = Firma(
        id="spolka-testowa",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2019, 1, 1), do=None), cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), firma=firma)


def _id_osob(conn: sqlite3.Connection) -> tuple[int, int]:
    wiersze = dict(conn.execute("SELECT nazwisko, id FROM osoba").fetchall())
    return int(wiersze["Testowa"]), int(wiersze["Próbny"])


def test_spolka_po_przeniesieniu_zapisuje_sklad_z_numerami_osob(tmp_path: Path) -> None:
    # Stare okna dostają numery osób, więc zapis składu od nowego dnia idzie bez błędu przy numerze osoby.
    _wynik, nowa_plik = _zaladuj_rdzen(tmp_path, _stara_spolka(tmp_path), KONFIG_JDG_BEZ_PROFILU, ODPOWIEDZI_ZE_STATUSEM_VAT)
    conn = sqlite3.connect(nowa_plik)
    try:
        k = _kontekst_spolki(conn)
        anna, piotr = _id_osob(conn)
        sklad = (
            UdzialWspolnika(anna, 1, 2, Opodatkowanie.LINIOWY),
            UdzialWspolnika(piotr, 1, 2, Opodatkowanie.LINIOWY),
        )
        usluga_osoby.ustaw_wspolnikow(k, UstawWspolnikow(od=date(2027, 1, 1), wspolnicy=sklad))
        po = usluga_osoby.wspolnicy(k, date(2027, 1, 2))
    finally:
        conn.close()
    assert sorted((w.osoba_id, w.licznik, w.mianownik) for w in po) == [(anna, 1, 2), (piotr, 1, 2)]


def test_zmiana_nazwiska_wspolnika_po_przeniesieniu_nie_podwaja_udzialu(tmp_path: Path) -> None:
    _wynik, nowa_plik = _zaladuj_rdzen(tmp_path, _stara_spolka(tmp_path), KONFIG_JDG_BEZ_PROFILU, ODPOWIEDZI_ZE_STATUSEM_VAT)
    conn = sqlite3.connect(nowa_plik)
    try:
        k = _kontekst_spolki(conn)
        anna, piotr = _id_osob(conn)
        sklad = (
            UdzialWspolnika(anna, 1, 2, Opodatkowanie.LINIOWY),
            UdzialWspolnika(piotr, 1, 2, Opodatkowanie.LINIOWY),
        )
        usluga_osoby.ustaw_wspolnikow(k, UstawWspolnikow(od=date(2026, 1, 1), wspolnicy=sklad))
        usluga_osoby.zapisz_osobe(
            k,
            ZapiszOsobe(
                id=anna,
                imie="Anna",
                nazwisko="Nowa",
                pesel="85030700009",
                data_urodzenia=None,
                kobieta=None,
                nip=None,
                rola=Rola.WSPOLNIK,
                adres=BRAK_ADRESU_OSOBY,
                kod_urzedu_skarbowego=None,
            ),
        )
        usluga_osoby.ustaw_wspolnikow(k, UstawWspolnikow(od=date(2026, 6, 1), wspolnicy=sklad))
        przed = [w.nazwa for w in usluga_osoby.wspolnicy(k, date(2026, 5, 31)) if w.osoba_id == anna]
        po = [w.nazwa for w in usluga_osoby.wspolnicy(k, date(2026, 6, 1)) if w.osoba_id == anna]
        suma = sum(Fraction(w.licznik, w.mianownik) for w in usluga_osoby.wspolnicy(k, date(2026, 6, 1)))
    finally:
        conn.close()
    assert przed == ["Anna Testowa"]
    assert po == ["Anna Nowa"]
    assert suma == 1


def test_przywrocenie_drugiego_wlasciciela_odmawia(tmp_path: Path) -> None:
    # Stary właściciel (Jan) wraca po wycofaniu, a w tym czasie Anna jest już czynnym właścicielem.
    plik = _stara_plik(
        tmp_path,
        [
            (
                "ubezpieczony",
                {
                    "id": 1,
                    "aktywny": 1,
                    "utworzono_ts": "2019-01-01T10:00:00.000Z",
                    "entity_id": "e1",
                    "imie": "Jan",
                    "nazwisko": "Pierwszy",
                    "pesel": "44051401458",
                    "rola": "wlasciciel",
                },
            )
        ],
    )
    _wynik, nowa_plik = _zaladuj_rdzen(tmp_path, plik, KONFIG_JDG_BEZ_PROFILU, ODPOWIEDZI_ZE_STATUSEM_VAT)
    conn = sqlite3.connect(nowa_plik)
    try:
        k = kontekst_testowy(conn)
        usluga_osoby.wycofaj_osobe(k, WycofajOsobe(osoba_id=1))
        usluga_osoby.zapisz_osobe(
            k,
            ZapiszOsobe(
                id=None,
                imie="Anna",
                nazwisko="Druga",
                pesel="85030700009",
                data_urodzenia=None,
                kobieta=None,
                nip=None,
                rola=Rola.WLASCICIEL,
                adres=BRAK_ADRESU_OSOBY,
                kod_urzedu_skarbowego=None,
            ),
        )
        with pytest.raises(Odmowa) as blad:
            usluga_osoby.przywroc_osobe(k, PrzywrocOsobe(osoba_id=1))
        wycofany = usluga_osoby.osoba(k, 1).wycofana
    finally:
        conn.close()
    assert blad.value.kod == "rdzen.wlasciciel_juz_jest"
    assert wycofany is True
