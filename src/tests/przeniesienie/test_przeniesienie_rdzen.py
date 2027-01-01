"""Przeniesienie kursów, profilu VAT i ustawień z modułu rdzen.

Każdy test działa na małej starej bazie w katalogu tymczasowym. Dane są fikcyjne.
Tabele nowej bazy są uproszczone do kolumn, których używa moduł.
"""

from __future__ import annotations

import json
import sqlite3
import tomllib
from collections.abc import Iterator, Mapping
from datetime import datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, RodzajOdpowiedzi, WyborSprawy, id_sprawy
from eliczydlo.przeniesienie.moduly.rdzen import _kursy, kartoteki
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))
OPIS_RDZEN = Path(__file__).resolve().parents[2] / "eliczydlo" / "przeniesienie" / "opisy" / "rdzen.toml"

STARE_TABELE = """
CREATE TABLE kurs_ebc_waluty (rok INTEGER, waluta TEXT, kurs TEXT, dzien_kursu TEXT, zrodlo TEXT, entity_id TEXT);
CREATE TABLE kurs_euro_sme (rok INTEGER, kurs TEXT, dzien_kursu TEXT, zrodlo TEXT, entity_id TEXT);
CREATE TABLE maly_podatnik_kurs (
  id INTEGER PRIMARY KEY, rok INTEGER, dzien_kursu TEXT, kurs TEXT, tabela TEXT, data_publikacji TEXT,
  wpisano_ts TEXT, entity_id TEXT);
CREATE TABLE oss_kurs_ebc (dzien TEXT, kurs_pln TEXT, zrodlo TEXT, entity_id TEXT);
CREATE TABLE profil_podatkowy (
  id INTEGER PRIMARY KEY, obowiazuje_od TEXT, obowiazuje_do TEXT, forma_opodatkowania TEXT, status_vat TEXT,
  czestotliwosc_jpk TEXT, kod_urzedu_skarbowego TEXT, nazwa_urzedu TEXT, adres_urzedu TEXT, nip_urzedu TEXT,
  utworzono_ts TEXT, entity_id TEXT, wplaty_ryczaltu TEXT, zaliczki_sposob TEXT, posrednik_art2pkt25b INTEGER,
  wylaczenia_art113 TEXT, metoda_kasowa INTEGER, wczesniejsza_dzialalnosc INTEGER);
CREATE TABLE profil_vat_spolki (
  id INTEGER PRIMARY KEY, obowiazuje_od TEXT, obowiazuje_do TEXT, status_vat TEXT, podstawa TEXT, utworzono TEXT,
  entity_id TEXT, czestotliwosc_jpk TEXT, metoda_kasowa INTEGER);
CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT, nazwa TEXT, utworzono_ts TEXT);
CREATE TABLE przeksztalcenie (id INTEGER PRIMARY KEY, data_wpisu_krs TEXT, entity_id TEXT);
CREATE TABLE ubezpieczony (
  id INTEGER PRIMARY KEY, imie TEXT, nazwisko TEXT, pesel TEXT, rola TEXT, aktywny INTEGER, utworzono_ts TEXT,
  entity_id TEXT, adres_wojewodztwo TEXT, adres_powiat TEXT, adres_gmina TEXT, adres_miejscowosc TEXT,
  adres_ulica TEXT, adres_nr_domu TEXT, adres_nr_lokalu TEXT, adres_kod_pocztowy TEXT, kod_urzedu_skarbowego TEXT,
  prawo_emerytury_renty TEXT, stopien_niepelnosprawnosci TEXT, nazwisko_rodowe TEXT, obywatelstwo TEXT,
  kod_zawodu TEXT, zameldowanie_kod TEXT, zameldowanie_miejscowosc TEXT, zameldowanie_gmina TEXT,
  zameldowanie_ulica TEXT, zameldowanie_dom TEXT, zameldowanie_lokal TEXT, zameldowanie_telefon TEXT,
  zamieszkanie_kod TEXT, zamieszkanie_miejscowosc TEXT, zamieszkanie_gmina TEXT, zamieszkanie_ulica TEXT,
  zamieszkanie_dom TEXT, zamieszkanie_lokal TEXT, zamieszkanie_telefon TEXT, korespondencja_kod TEXT,
  korespondencja_miejscowosc TEXT, korespondencja_ulica TEXT, korespondencja_dom TEXT, korespondencja_lokal TEXT,
  korespondencja_telefon TEXT, kod_oddzialu_nfz TEXT);
CREATE TABLE umowa (
  id INTEGER PRIMARY KEY, rodzaj TEXT, nazwa TEXT, kontrahent TEXT, numer TEXT, data_wygasniecia TEXT,
  bezterminowa INTEGER, dokument_id INTEGER, uwagi TEXT, utworzono TEXT, entity_id TEXT, zamknieta_dnia TEXT);
CREATE TABLE wspolnik_spolki (
  id INTEGER PRIMARY KEY, nazwa TEXT, udzial_licznik INTEGER, udzial_mianownik INTEGER, forma_opodatkowania TEXT,
  wpisano_ts TEXT, entity_id TEXT, obowiazuje_od TEXT, obowiazuje_do TEXT);
CREATE TABLE okres_zawieszenia (
  id INTEGER PRIMARY KEY, od TEXT, "do" TEXT, podstawa TEXT, utworzono TEXT, entity_id TEXT,
  przychody_kasowe INTEGER, rejestr TEXT);
CREATE TABLE kontrahenci_cache (nip TEXT, nazwa TEXT, adres TEXT, data_zapisu TEXT, status_vat TEXT, entity_id TEXT);
CREATE TABLE kontrahent_powiazany (identyfikator TEXT, podmiot_powiazany INTEGER, utworzono_ts TEXT, entity_id TEXT);
CREATE TABLE zmiana_ustawienia (
  id INTEGER PRIMARY KEY, klucz TEXT, z_wartosci TEXT, na_wartosc TEXT, obowiazuje_od TEXT, zastosowano_ts TEXT,
  dziennik_wpis_id INTEGER, entity_id TEXT);
"""

NOWE_TABELE = """
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id)) STRICT;
CREATE TABLE kurs_waluty (
  id INTEGER PRIMARY KEY AUTOINCREMENT, cel TEXT NOT NULL, waluta TEXT NOT NULL, w_walucie TEXT NOT NULL,
  na TEXT NOT NULL, data_kursu TEXT NOT NULL, kurs TEXT NOT NULL, tabela TEXT, data_publikacji TEXT,
  zrodlo TEXT, utworzono TEXT NOT NULL);
CREATE TABLE ustawienie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, klucz TEXT NOT NULL, wartosc TEXT NOT NULL,
  od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE forma_prawna (
  id INTEGER PRIMARY KEY AUTOINCREMENT, forma TEXT NOT NULL, ksiega TEXT NOT NULL,
  od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE profil_vat (
  id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL,
  od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
"""

PIERWSZY_DZIEN = "2026-01-01"

# Forma prawna jest wymagana przez `kartoteki`, a te testy o nią nie pytają. Dzień i księgę podajemy z góry.
FORMA_KONFIGU: Mapping[str, object] = {"firma": {"forma_prawna": "jdg"}}
_ZRODLO_FORMY = (Pochodzenie("config", "firma.forma_prawna"),)
WYBORY_FORMY = (
    WyborSprawy(id_sprawy("rdzen.forma_prawna_od", _ZRODLO_FORMY), PIERWSZY_DZIEN, "Forma od początku testu"),
    WyborSprawy(id_sprawy("rdzen.forma_prawna_ksiega", _ZRODLO_FORMY), "KPIR", "Księga testowa"),
)


@pytest.fixture
def stara(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    conn.executescript(STARE_TABELE)
    yield conn
    conn.close()


@pytest.fixture
def nowa(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "nowa.sqlite")
    conn.executescript(NOWE_TABELE)
    yield conn
    conn.close()


@pytest.fixture
def nowa_na_migracjach(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    # Prawdziwy schemat z migracji, bo CHECK i wyzwalacze kursu (czynny, niezmienny) działają tylko tutaj.
    conn = otworz(tmp_path / "nowa_migracje.sqlite")
    migruj(conn, teraz=datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))
    yield conn
    conn.close()


def _przenies(
    stara: sqlite3.Connection,
    nowa: sqlite3.Connection,
    konfiguracja: Mapping[str, object] | None = None,
    wybory: tuple[WyborSprawy, ...] = (),
) -> Cel:
    cel = Cel(nowa, (*WYBORY_FORMY, *wybory), ZEGAR)
    kartoteki(Zrodlo(polaczenie=stara, konfiguracja={**FORMA_KONFIGU, **(konfiguracja or {})}), cel)
    return cel


def _liczba(nowa: sqlite3.Connection, sql: str) -> int:
    wynik = nowa.execute(sql).fetchone()
    assert wynik is not None
    return int(wynik[0])


def _dodaj_maly(stara: sqlite3.Connection, wiersze: list[tuple[int, int, str, str]]) -> None:
    stara.executemany(
        "INSERT INTO maly_podatnik_kurs (id, rok, dzien_kursu, kurs) VALUES (?, ?, ?, ?)",
        wiersze,
    )


def test_dwa_jednakowe_kursy_daja_jeden_wiersz_z_dwoma_pochodzeniami(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_maly(stara, [(1, 2026, "2026-03-31", "4.2500"), (2, 2026, "2026-03-31", "4.2500")])

    cel = _przenies(stara, nowa, {"dzialalnosc": {"status_vat": "czynny"}})

    # Status VAT bez profilu pyta o datę, więc sprawdzamy tylko sprawy kursów.
    assert [s for s in cel.sprawy if s.kod.startswith("rdzen.kurs")] == []
    assert _liczba(nowa, "SELECT COUNT(*) FROM kurs_waluty") == 1
    assert _liczba(nowa, "SELECT COUNT(*) FROM przeniesienie_id WHERE nowa_tabela = 'kurs_waluty'") == 2


def test_kursy_o_roznym_cel_daja_dwa_wiersze(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    stara.execute("INSERT INTO kurs_euro_sme (rok, kurs, dzien_kursu) VALUES (2026, '4.2500', '2026-03-31')")
    _dodaj_maly(stara, [(1, 2026, "2026-03-31", "4.2500")])

    _przenies(stara, nowa)

    cele = [r[0] for r in nowa.execute("SELECT cel FROM kurs_waluty ORDER BY cel").fetchall()]
    assert cele == ["maly_podatnik", "sme_euro"]


def test_kod_waluty_zapisany_jako_bajty_przenosi_sie_jako_tekst(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    # BLOB w kolumnie tekstowej wraca z bazy jako bajty. Stara waluta trafia do `w_walucie` jako `CZK`, nie `b'CZK'`.
    stara.execute(
        "INSERT INTO kurs_ebc_waluty (rok, waluta, kurs, dzien_kursu) VALUES (2026, ?, '24.2000', '2026-03-31')",
        (b"CZK",),
    )

    # Same kursy, bez reszty kartotek, bo ta fixture nie ma ich tabel.
    _kursy(Zrodlo(polaczenie=stara, konfiguracja={}), Cel(nowa, (), ZEGAR))

    assert nowa.execute("SELECT cel, waluta, w_walucie FROM kurs_waluty").fetchall() == [("sme_waluta", "EUR", "CZK")]


def test_kursy_ebc_czk_i_sek_z_jednego_dnia_daja_dwa_wiersze_eur_na_walute(
    stara: sqlite3.Connection, nowa_na_migracjach: sqlite3.Connection
) -> None:
    # Stary kurs to jednostki waluty za 1 euro, więc wiersz to 1 EUR = kurs w tej walucie. CZK i SEK to dwa wiersze.
    stara.executemany(
        "INSERT INTO kurs_ebc_waluty (rok, waluta, kurs, dzien_kursu) VALUES (?, ?, ?, ?)",
        [(2026, "CZK", "24.2000", "2026-03-31"), (2026, "SEK", "11.2345", "2026-03-31")],
    )
    cel = Cel(nowa_na_migracjach, (), ZEGAR)

    _kursy(Zrodlo(polaczenie=stara, konfiguracja={}), cel)

    assert cel.odmowy == ()
    assert cel.sprawy == ()
    assert nowa_na_migracjach.execute(
        "SELECT cel, waluta, w_walucie, kurs FROM kurs_waluty ORDER BY w_walucie"
    ).fetchall() == [("sme_waluta", "EUR", "CZK", "24.2000"), ("sme_waluta", "EUR", "SEK", "11.2345")]
    # Klucz dowodu to (rok, waluta, dzień) starej tabeli, zapisany jako lista JSON, jak w `dowod._stare_id`.
    stare_id = sorted(
        json.loads(wiersz[0])
        for wiersz in nowa_na_migracjach.execute(
            "SELECT stare_id FROM przeniesienie_id WHERE stara_tabela = 'kurs_ebc_waluty'"
        ).fetchall()
    )
    assert stare_id == [["2026", "CZK", "2026-03-31"], ["2026", "SEK", "2026-03-31"]]


def test_kursy_4_2500_i_4_2501_na_ten_sam_klucz_to_sprawa(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_maly(stara, [(1, 2026, "2026-03-31", "4.2500"), (2, 2026, "2026-03-31", "4.2501")])

    cel = _przenies(stara, nowa, {"dzialalnosc": {"status_vat": "czynny"}})

    kursy = [s for s in cel.sprawy if s.kod.startswith("rdzen.kurs")]
    assert len(kursy) == 1
    sprawa = kursy[0]
    assert sprawa.rodzaj is RodzajOdpowiedzi.WYBOR
    assert sprawa.wybory == ("4.2500", "4.2501")
    assert _liczba(nowa, "SELECT COUNT(*) FROM kurs_waluty") == 0

    wybor = WyborSprawy(sprawa=sprawa.sprawa, wybor="4.2501", powod="Kurs z komunikatu NBP")
    _przenies(stara, nowa, wybory=(wybor,))

    assert nowa.execute("SELECT kurs FROM kurs_waluty").fetchall() == [("4.2501",)]


def _kontrola(nazwa: str) -> dict[str, object]:
    dane = tomllib.loads(OPIS_RDZEN.read_text(encoding="utf-8"))
    return next(k for k in dane["kontrola"] if k["nazwa"] == nazwa)


def test_kontrole_kursow_zgadzaja_sie_przy_jednakowych_kursach_tego_dnia(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_maly(stara, [(1, 2026, "2026-03-31", "4.2500"), (2, 2026, "2026-03-31", "4.2500")])
    stara.executemany(
        "INSERT INTO oss_kurs_ebc (dzien, kurs_pln) VALUES (?, ?)",
        [("2026-03-31", "4.1000"), ("2026-03-31", "4.1000")],
    )

    cel = _przenies(stara, nowa, {"dzialalnosc": {"status_vat": "czynny"}})

    assert [s for s in cel.sprawy if s.kod.startswith("rdzen.kurs")] == []
    for nazwa in ("kursy małego podatnika", "kursy OSS"):
        kontrola = _kontrola(nazwa)
        przed = stara.execute(str(kontrola["stary"])).fetchone()[0]
        po = nowa.execute(str(kontrola["nowy"])).fetchone()[0]
        assert przed == po


def test_brak_daty_rozpoczecia_zostawia_sprawe_bez_podmiotu(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    stara.execute(
        "INSERT INTO podmiot (id, entity_id, nazwa, utworzono_ts) "
        "VALUES (1, 'e1', 'Firma Próbna', '2019-01-01T10:00:00.000Z')"
    )

    cel = _przenies(
        stara,
        nowa,
        {"firma": {"nip": "1122003017", "forma_prawna": "jdg"}, "dzialalnosc": {"status_vat": "niezarejestrowany"}},
    )

    assert [s.kod for s in cel.sprawy if s.kod == "rdzen.podmiot_data_rozpoczecia"] == [
        "rdzen.podmiot_data_rozpoczecia"
    ]


def test_oss_na_koniec_kwartalu_gdy_pierwsza_publikacja_najwyzej_7_dni_po_nim(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    stara.executemany(
        "INSERT INTO oss_kurs_ebc (dzien, kurs_pln) VALUES (?, ?)",
        [
            ("2026-04-03", "4.1000"),
            ("2026-04-20", "4.1100"),
            ("2026-06-15", "4.1200"),
            ("2026-06-30", "4.1300"),
            ("2026-07-02", "4.1400"),
        ],
    )

    _przenies(stara, nowa)

    na = nowa.execute("SELECT data_kursu, na FROM kurs_waluty WHERE cel = 'oss' ORDER BY data_kursu").fetchall()
    # Brak wiersza na 31.03 przesuwa 03.04 na koniec kwartału. Wiersz na 30.06 blokuje przesunięcie 02.07.
    assert na == [
        ("2026-04-03", "2026-03-31"),
        ("2026-04-20", "2026-04-20"),
        ("2026-06-15", "2026-06-15"),
        ("2026-06-30", "2026-06-30"),
        ("2026-07-02", "2026-07-02"),
    ]


def test_status_vat_bez_daty_daje_sprawe_o_date(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    konfiguracja = {"dzialalnosc": {"status_vat": "niezarejestrowany"}}

    cel = _przenies(stara, nowa, konfiguracja)

    assert len(cel.sprawy) == 1
    assert cel.sprawy[0].rodzaj is RodzajOdpowiedzi.DATA
    assert _liczba(nowa, "SELECT COUNT(*) FROM profil_vat") == 0

    wybor = WyborSprawy(sprawa=cel.sprawy[0].sprawa, wybor=PIERWSZY_DZIEN, powod="Data z zgłoszenia VAT-R")
    _przenies(stara, nowa, konfiguracja, wybory=(wybor,))

    assert nowa.execute("SELECT status, od FROM profil_vat").fetchall() == [("niezarejestrowany", PIERWSZY_DZIEN)]


def test_pusty_status_vat_w_configu_pyta_o_wybor_zamiast_zgadywac(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    # Pusty napis znaczy, że właściciel nie podał statusu. Program nie wpisuje pustej wartości ani nie zgaduje.
    konfiguracja = {"dzialalnosc": {"status_vat": ""}}

    cel = _przenies(stara, nowa, konfiguracja)

    assert [s.kod for s in cel.sprawy] == ["rdzen.profil_vat_status"]
    assert cel.sprawy[0].rodzaj is RodzajOdpowiedzi.WYBOR
    assert cel.sprawy[0].wybory == ("czynny", "niezarejestrowany", "zwolniony")
    assert "rdzen.wartosc_nieznana" not in [o.kod for o in cel.odmowy]
    assert _liczba(nowa, "SELECT COUNT(*) FROM profil_vat") == 0


def test_brak_klucza_status_vat_pyta_o_wybor(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    # Brak klucza i pusty napis znaczą to samo: status nie został podany.
    cel = _przenies(stara, nowa, {"dzialalnosc": {"data_rozpoczecia": "2026-01-01"}})

    assert [s.kod for s in cel.sprawy] == ["rdzen.profil_vat_status"]
    assert _liczba(nowa, "SELECT COUNT(*) FROM profil_vat") == 0


def test_wybor_statusu_vat_i_daty_zapisuje_profil(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    konfiguracja = {"dzialalnosc": {"status_vat": ""}}
    cel = _przenies(stara, nowa, konfiguracja)
    wybor_status = WyborSprawy(sprawa=cel.sprawy[0].sprawa, wybor="zwolniony", powod="Firma bez VAT-R")
    cel = _przenies(stara, nowa, konfiguracja, wybory=(wybor_status,))
    wybor_data = WyborSprawy(sprawa=cel.sprawy[0].sprawa, wybor=PIERWSZY_DZIEN, powod="Data z zgłoszenia")

    _przenies(stara, nowa, konfiguracja, wybory=(wybor_status, wybor_data))

    assert nowa.execute("SELECT status, od FROM profil_vat").fetchall() == [("zwolniony", PIERWSZY_DZIEN)]


def test_status_vat_spoza_trzech_to_odmowa_bez_wiersza(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    # Wpis, którego nowy układ nie zna, to odmowa, a nie błąd CHECK ani wybrana wartość.
    cel = _przenies(stara, nowa, {"dzialalnosc": {"status_vat": "zle"}})

    assert "rdzen.wartosc_nieznana" in [o.kod for o in cel.odmowy]
    assert cel.sprawy == ()
    assert _liczba(nowa, "SELECT COUNT(*) FROM profil_vat") == 0


def test_nip_pracodawcow_po_podaniu_daty_daje_liste_w_ustawieniu(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    konfiguracja = {"podatki": {"nip_pracodawcow": ["1122003017", "1122003052"], "brak_pracodawcow": False}}

    cel = _przenies(stara, nowa, konfiguracja)
    wybor = WyborSprawy(sprawa=cel.sprawy[0].sprawa, wybor=PIERWSZY_DZIEN, powod="Data zatrudnienia")
    _przenies(stara, nowa, konfiguracja, wybory=(wybor,))

    assert nowa.execute("SELECT klucz, wartosc, od FROM ustawienie").fetchall() == [
        ("kpir.nip_pracodawcow", "1122003017,1122003052", PIERWSZY_DZIEN),
    ]


def test_brak_pracodawcow_daje_wiersz_z_pusta_wartoscia(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    konfiguracja = {"podatki": {"nip_pracodawcow": [], "brak_pracodawcow": True}}

    cel = _przenies(stara, nowa, konfiguracja)
    wybor = WyborSprawy(sprawa=cel.sprawy[0].sprawa, wybor=PIERWSZY_DZIEN, powod="Brak pracodawców")
    _przenies(stara, nowa, konfiguracja, wybory=(wybor,))

    assert nowa.execute("SELECT klucz, wartosc FROM ustawienie").fetchall() == [("kpir.nip_pracodawcow", "")]


def test_pusta_lista_bez_deklaracji_nie_daje_wiersza(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    konfiguracja = {"podatki": {"nip_pracodawcow": [], "brak_pracodawcow": False}, "dzialalnosc": {"status_vat": "czynny"}}

    cel = _przenies(stara, nowa, konfiguracja)

    assert [s for s in cel.sprawy if "nip_pracodawcow" in s.kod] == []
    assert _liczba(nowa, "SELECT COUNT(*) FROM ustawienie") == 0


def test_nieznany_klucz_konfiguracji_to_odmowa(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    konfiguracja = {"dzialalnosc": {"nowy_klucz": "x", "status_vat": "czynny"}}

    cel = _przenies(stara, nowa, konfiguracja)

    assert "przeniesienie.nieznany_klucz" in [o.kod for o in cel.odmowy]
    assert _liczba(nowa, "SELECT COUNT(*) FROM ustawienie") == 0


def test_klucz_komputera_zostaje_w_pliku(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    konfiguracja = {"sciezki": {"baza_danych": "dane/eliczydlo.db"}, "dzialalnosc": {"status_vat": "czynny"}}

    cel = _przenies(stara, nowa, konfiguracja)

    assert "przeniesienie.nieznany_klucz" not in [o.kod for o in cel.odmowy]
    assert [s for s in cel.sprawy if s.kod.startswith("rdzen.") and "profil_vat" not in s.kod] == []
    assert _liczba(nowa, "SELECT COUNT(*) FROM ustawienie") == 0
