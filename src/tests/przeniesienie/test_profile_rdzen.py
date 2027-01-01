"""Profile podatkowe, kartoteka VAT spółki i karta podatkowa w module rdzen.

Każdy test działa na małej starej bazie w katalogu tymczasowym. Dane są fikcyjne.
Tabele nowej bazy są uproszczone do kolumn, których używa moduł, zgodnie z 0001_rdzen.sql.
"""

from __future__ import annotations

import sqlite3
import tomllib
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.przeniesienie.cel import Cel
from eliczydlo.przeniesienie.moduly.rdzen import kartoteki
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))
SRC = Path(__file__).resolve().parents[2]
OPIS_TOML = SRC / "eliczydlo" / "przeniesienie" / "opisy" / "rdzen.toml"
STARY_SCHEMAT = SRC / "eliczydlo" / "przeniesienie" / "stary_schemat.tsv"

STARE_TABELE = """
CREATE TABLE kurs_ebc_waluty (rok INTEGER, waluta TEXT, kurs TEXT, dzien_kursu TEXT, zrodlo TEXT, entity_id TEXT);
CREATE TABLE kurs_euro_sme (rok INTEGER, kurs TEXT, dzien_kursu TEXT, zrodlo TEXT, entity_id TEXT);
CREATE TABLE maly_podatnik_kurs (
  id INTEGER PRIMARY KEY, rok INTEGER, dzien_kursu TEXT, kurs TEXT, tabela TEXT, data_publikacji TEXT,
  wpisano_ts TEXT, entity_id TEXT);
CREATE TABLE oss_kurs_ebc (dzien TEXT, kurs_pln TEXT, zrodlo TEXT, entity_id TEXT);
CREATE TABLE profil_podatkowy (
  id INTEGER PRIMARY KEY AUTOINCREMENT, obowiazuje_od TEXT NOT NULL, obowiazuje_do TEXT,
  forma_opodatkowania TEXT NOT NULL, status_vat TEXT NOT NULL, czestotliwosc_jpk TEXT NOT NULL,
  kod_urzedu_skarbowego TEXT NOT NULL, nazwa_urzedu TEXT NOT NULL, adres_urzedu TEXT NOT NULL, nip_urzedu TEXT,
  utworzono_ts TEXT NOT NULL, entity_id TEXT NOT NULL, wplaty_ryczaltu TEXT NOT NULL DEFAULT 'miesieczna',
  zaliczki_sposob TEXT, posrednik_art2pkt25b INTEGER, wylaczenia_art113 TEXT, metoda_kasowa INTEGER,
  wczesniejsza_dzialalnosc INTEGER);
CREATE TABLE profil_vat_spolki (
  id INTEGER PRIMARY KEY AUTOINCREMENT, obowiazuje_od TEXT NOT NULL, obowiazuje_do TEXT,
  status_vat TEXT NOT NULL, podstawa TEXT NOT NULL, utworzono TEXT NOT NULL, entity_id TEXT NOT NULL,
  czestotliwosc_jpk TEXT, metoda_kasowa INTEGER);
-- Puste tabele, które `kartoteki` czyta razem z profilami. Ten plik testuje tylko profile.
CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT, nazwa TEXT, utworzono_ts TEXT);
CREATE TABLE przeksztalcenie (id INTEGER PRIMARY KEY, data_wpisu_krs TEXT, entity_id TEXT);
CREATE TABLE ubezpieczony (id INTEGER PRIMARY KEY, aktywny INTEGER, utworzono_ts TEXT, entity_id TEXT);
CREATE TABLE umowa (id INTEGER PRIMARY KEY, utworzono TEXT, entity_id TEXT);
CREATE TABLE wspolnik_spolki (id INTEGER PRIMARY KEY, nazwa TEXT, obowiazuje_od TEXT, obowiazuje_do TEXT);
CREATE TABLE okres_zawieszenia (id INTEGER PRIMARY KEY, od TEXT, "do" TEXT, podstawa TEXT, utworzono TEXT);
CREATE TABLE kontrahenci_cache (nip TEXT, nazwa TEXT, adres TEXT, data_zapisu TEXT, status_vat TEXT, entity_id TEXT);
CREATE TABLE kontrahent_powiazany (identyfikator TEXT, podmiot_powiazany INTEGER, utworzono_ts TEXT, entity_id TEXT);
CREATE TABLE zmiana_ustawienia (id INTEGER PRIMARY KEY, klucz TEXT, z_wartosci TEXT, na_wartosc TEXT, obowiazuje_od TEXT);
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
CREATE TABLE profil_pit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, forma TEXT NOT NULL, zaliczki TEXT,
  od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE profil_vat (
  id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL, czestotliwosc_jpk TEXT, metoda_kasowa INTEGER,
  podstawa TEXT, od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
CREATE TABLE profil_urzad (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kod TEXT NOT NULL, nazwa TEXT, adres TEXT, nip TEXT,
  od TEXT NOT NULL, "do" TEXT, utworzono TEXT NOT NULL);
"""

PROFIL_DOMYSLNY: dict[str, str | int | None] = {
    "obowiazuje_od": "2026-01-01",
    "obowiazuje_do": None,
    "forma_opodatkowania": "liniowy",
    "status_vat": "czynny",
    "czestotliwosc_jpk": "miesieczna",
    "kod_urzedu_skarbowego": "1401",
    "nazwa_urzedu": "Urząd Skarbowy Testowy",
    "adres_urzedu": "ul. Próbna 1, 00-001 Testowo",
    "nip_urzedu": None,
    "utworzono_ts": "2026-01-01T00:00:00Z",
    "entity_id": "",
    "wplaty_ryczaltu": "miesieczna",
    "zaliczki_sposob": None,
    "posrednik_art2pkt25b": None,
    "wylaczenia_art113": None,
    "metoda_kasowa": None,
    "wczesniejsza_dzialalnosc": None,
}

SPOLKA_DOMYSLNA: dict[str, str | int | None] = {
    "obowiazuje_od": "2026-01-01",
    "obowiazuje_do": None,
    "status_vat": "czynny",
    "podstawa": "zgłoszenie VAT-R z 2025-12-15",
    "utworzono": "2026-01-01T00:00:00Z",
    "entity_id": "",
    "czestotliwosc_jpk": "kwartalna",
    "metoda_kasowa": 1,
}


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


def _dodaj_profil(stara: sqlite3.Connection, **zmiany: str | int | None) -> int:
    wiersz: dict[str, str | int | None] = {**PROFIL_DOMYSLNY, **zmiany}
    kolumny = ", ".join(wiersz)
    znaki = ", ".join("?" for _ in wiersz)
    kursor = stara.execute(f"INSERT INTO profil_podatkowy ({kolumny}) VALUES ({znaki})", tuple(wiersz.values()))
    return int(kursor.lastrowid or 0)


def _dodaj_spolke(stara: sqlite3.Connection, **zmiany: str | int | None) -> int:
    wiersz: dict[str, str | int | None] = {**SPOLKA_DOMYSLNA, **zmiany}
    kolumny = ", ".join(wiersz)
    znaki = ", ".join("?" for _ in wiersz)
    kursor = stara.execute(f"INSERT INTO profil_vat_spolki ({kolumny}) VALUES ({znaki})", tuple(wiersz.values()))
    return int(kursor.lastrowid or 0)


def _dodaj_zmiane(stara: sqlite3.Connection, id_: int, klucz: str, na: str, od: str) -> None:
    stara.execute(
        "INSERT INTO zmiana_ustawienia (id, klucz, z_wartosci, na_wartosc, obowiazuje_od) VALUES (?, ?, ?, ?, ?)",
        (id_, klucz, "", na, od),
    )


def _przenies(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, konfiguracja: dict[str, object] | None = None
) -> Cel:
    # Forma prawna jest wymagana przez `kartoteki`, a test profilu o nią nie pyta.
    cfg: dict[str, object] = {"firma": {"forma_prawna": "jdg"}, **(konfiguracja or {})}
    cel = Cel(nowa, (), ZEGAR)
    kartoteki(Zrodlo(polaczenie=stara, konfiguracja=cfg), cel)
    return cel


def _wiersze(nowa: sqlite3.Connection, sql: str) -> list[tuple[object, ...]]:
    return [tuple(w) for w in nowa.execute(sql).fetchall()]


def test_profile_od_01_01_i_01_07_2026_daja_okna_pit_vat_i_urzedu(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_profil(stara, obowiazuje_od="2026-01-01", obowiazuje_do="2026-06-30", forma_opodatkowania="liniowy")
    _dodaj_profil(stara, obowiazuje_od="2026-07-01", obowiazuje_do=None, forma_opodatkowania="skala")

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, 'SELECT forma, od, "do" FROM profil_pit ORDER BY od') == [
        ("LINIOWY", "2026-01-01", "2026-06-30"),
        ("SKALA", "2026-07-01", None),
    ]
    assert _wiersze(nowa, 'SELECT status, od, "do" FROM profil_vat ORDER BY od') == [
        ("czynny", "2026-01-01", "2026-06-30"),
        ("czynny", "2026-07-01", None),
    ]
    assert _wiersze(nowa, 'SELECT od, "do" FROM profil_urzad ORDER BY od') == [
        ("2026-01-01", "2026-06-30"),
        ("2026-07-01", None),
    ]


@pytest.mark.parametrize(
    ("stara_forma", "nowa_forma"),
    [("liniowy", "LINIOWY"), ("skala", "SKALA"), ("ryczalt", "RYCZALT")],
)
def test_kazda_forma_z_listy_daje_forme_pit(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, stara_forma: str, nowa_forma: str
) -> None:
    _dodaj_profil(stara, forma_opodatkowania=stara_forma)

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT forma FROM profil_pit") == [(nowa_forma,)]


@pytest.mark.parametrize("zaliczki", ["miesieczne", "kwartalne", "uproszczone", None])
def test_kazdy_sposob_zaliczek_z_listy_przechodzi_bez_zmiany(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, zaliczki: str | None
) -> None:
    _dodaj_profil(stara, zaliczki_sposob=zaliczki)

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT zaliczki FROM profil_pit") == [(zaliczki,)]


@pytest.mark.parametrize("status", ["czynny", "zwolniony", "niezarejestrowany"])
def test_kazdy_status_vat_z_listy_przechodzi_bez_zmiany(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, status: str
) -> None:
    _dodaj_profil(stara, status_vat=status)

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT status FROM profil_vat") == [(status,)]


@pytest.mark.parametrize(
    ("pole", "wartosc"),
    [("czestotliwosc_jpk", "miesieczna"), ("czestotliwosc_jpk", "kwartalna")],
)
def test_czestotliwosc_jpk_z_listy_trafia_do_profil_vat(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, pole: str, wartosc: str
) -> None:
    _dodaj_profil(stara, **{pole: wartosc})

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT czestotliwosc_jpk FROM profil_vat") == [(wartosc,)]


@pytest.mark.parametrize("metoda", [0, 1, None])
def test_metoda_kasowa_z_listy_trafia_do_profil_vat(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, metoda: int | None
) -> None:
    _dodaj_profil(stara, metoda_kasowa=metoda)

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT metoda_kasowa FROM profil_vat") == [(metoda,)]


def test_status_vat_spoza_slownika_daje_odmowe_bez_wiersza(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_profil(stara, status_vat="nieznany")

    cel = _przenies(stara, nowa)

    assert [o.kod for o in cel.odmowy] == ["rdzen.wartosc_nieznana"]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_vat") == [(0,)]


def test_zaliczki_spoza_slownika_daje_odmowe(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _dodaj_profil(stara, zaliczki_sposob="rocznie")

    cel = _przenies(stara, nowa)

    assert [o.kod for o in cel.odmowy] == ["rdzen.wartosc_nieznana"]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_pit") == [(0,)]


def test_karta_w_profilu_daje_odmowe_i_nie_tworzy_ksiag(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _dodaj_profil(stara, forma_opodatkowania="karta")

    cel = _przenies(stara, nowa)

    assert len(cel.odmowy) == 1
    odmowa = cel.odmowy[0]
    assert odmowa.kod == "rdzen.karta_podatkowa"
    assert odmowa.opis == "Program nie prowadzi karty podatkowej."
    assert odmowa.co_dalej == (
        "Rozliczaj kartę poza programem. Gdy firma przejdzie na inną formę opodatkowania, załóż ją z tą formą."
    )
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_pit") == [(0,)]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_vat") == [(0,)]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_urzad") == [(0,)]


def test_karta_w_configu_daje_te_sama_odmowe(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    cel = _przenies(stara, nowa, {"podatki": {"forma_opodatkowania": "karta"}})

    assert [o.kod for o in cel.odmowy] == ["rdzen.karta_podatkowa"]
    assert cel.odmowy[0].opis == "Program nie prowadzi karty podatkowej."
    assert _wiersze(nowa, "SELECT COUNT(*) FROM ustawienie") == [(0,)]


def test_forma_w_configu_spoza_karty_nie_ma_losu(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    cel = _przenies(stara, nowa, {"podatki": {"forma_opodatkowania": "skala"}})

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.nieznany_klucz"]


@pytest.mark.parametrize(
    ("pole", "wartosc"),
    [
        ("wylaczenia_art113", "akcyza,budynki"),
        ("posrednik_art2pkt25b", 0),
        ("posrednik_art2pkt25b", 1),
    ],
)
def test_odpowiedz_bez_miejsca_w_rdzeniu_daje_odmowe_z_nazwa_modulu(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, pole: str, wartosc: str | int
) -> None:
    _dodaj_profil(stara, **{pole: wartosc})

    cel = _przenies(stara, nowa)

    assert [o.kod for o in cel.odmowy] == ["rdzen.odpowiedz_modulu"]
    assert pole in cel.odmowy[0].opis
    assert "moduł vat" in cel.odmowy[0].opis
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_pit") == [(1,)]


@pytest.mark.parametrize(
    ("pole", "wartosc"),
    [
        ("wylaczenia_art113", None),
        ("wylaczenia_art113", ""),
        ("posrednik_art2pkt25b", None),
        ("wplaty_ryczaltu", "miesieczna"),
    ],
)
def test_pusta_lub_domyslna_odpowiedz_nie_blokuje_przeniesienia(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, pole: str, wartosc: str | None
) -> None:
    _dodaj_profil(stara, **{pole: wartosc})

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_pit") == [(1,)]


def test_kwartalne_wplaty_ryczaltu_daja_zaliczki_kwartalne_w_profilu_pit(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_profil(stara, forma_opodatkowania="ryczalt", wplaty_ryczaltu="kwartalna")

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT forma, zaliczki FROM profil_pit") == [("RYCZALT", "kwartalne")]


def test_miesieczne_wplaty_ryczaltu_zostawiaja_zaliczki_z_profilu(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_profil(stara, forma_opodatkowania="ryczalt", wplaty_ryczaltu="miesieczna", zaliczki_sposob="miesieczne")

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT forma, zaliczki FROM profil_pit") == [("RYCZALT", "miesieczne")]


def test_kwartalne_wplaty_na_innej_formie_daja_odmowe_z_modulem_ryczalt(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_profil(stara, forma_opodatkowania="liniowy", wplaty_ryczaltu="kwartalna")

    cel = _przenies(stara, nowa)

    assert [o.kod for o in cel.odmowy] == ["rdzen.odpowiedz_modulu"]
    assert "moduł ryczalt" in cel.odmowy[0].opis
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_pit") == [(0,)]


def test_kwartalne_wplaty_ryczaltu_przy_zaliczkach_miesiecznych_sa_sprzeczne(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_profil(stara, forma_opodatkowania="ryczalt", wplaty_ryczaltu="kwartalna", zaliczki_sposob="miesieczne")

    cel = _przenies(stara, nowa)

    assert [o.kod for o in cel.odmowy] == ["rdzen.wplaty_ryczaltu_sprzeczne"]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_pit") == [(0,)]


def test_zmiana_statusu_vat_dzieli_okno_i_zachowuje_pozostale_pola(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_profil(stara, obowiazuje_od="2026-01-01", status_vat="czynny", czestotliwosc_jpk="kwartalna", metoda_kasowa=1)
    _dodaj_zmiane(stara, 1, "dzialalnosc.status_vat", "zwolniony", "2026-03-01")

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, 'SELECT status, czestotliwosc_jpk, metoda_kasowa, od, "do" FROM profil_vat ORDER BY od') == [
        ("czynny", "kwartalna", 1, "2026-01-01", "2026-02-28"),
        ("zwolniony", "kwartalna", 1, "2026-03-01", None),
    ]


def test_zmiana_statusu_w_dniu_poczatku_okna_zmienia_status_bez_podzialu(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_profil(stara, obowiazuje_od="2026-01-01", status_vat="czynny")
    _dodaj_zmiane(stara, 1, "dzialalnosc.status_vat", "niezarejestrowany", "2026-01-01")

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, 'SELECT status, od, "do" FROM profil_vat') == [("niezarejestrowany", "2026-01-01", None)]


def test_zmiana_statusu_poza_oknem_profilu_daje_odmowe(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _dodaj_profil(stara, obowiazuje_od="2026-01-01", obowiazuje_do="2026-06-30", status_vat="czynny")
    _dodaj_zmiane(stara, 1, "dzialalnosc.status_vat", "zwolniony", "2026-07-01")

    cel = _przenies(stara, nowa)

    assert [o.kod for o in cel.odmowy] == ["rdzen.status_vat_zmiana"]
    assert _wiersze(nowa, 'SELECT status, od, "do" FROM profil_vat') == [("czynny", "2026-01-01", "2026-06-30")]


def test_profil_vat_spolki_daje_wiersz_profil_vat_z_podstawa(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_spolke(stara, obowiazuje_od="2026-03-01", status_vat="zwolniony", czestotliwosc_jpk="kwartalna")

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(
        nowa, 'SELECT status, czestotliwosc_jpk, metoda_kasowa, podstawa, od, "do" FROM profil_vat'
    ) == [("zwolniony", "kwartalna", 1, "zgłoszenie VAT-R z 2025-12-15", "2026-03-01", None)]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_pit") == [(0,)]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_urzad") == [(0,)]


def test_profil_vat_spolki_bez_odpowiedzi_zostaje_pusty(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _dodaj_spolke(stara, czestotliwosc_jpk=None, metoda_kasowa=None)

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT czestotliwosc_jpk, metoda_kasowa FROM profil_vat") == [(None, None)]


def test_nakladajacy_sie_profil_i_kartoteka_spolki_daja_odmowe(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _dodaj_profil(stara, obowiazuje_od="2026-01-01", obowiazuje_do=None)
    _dodaj_spolke(stara, obowiazuje_od="2026-06-01", obowiazuje_do=None)

    cel = _przenies(stara, nowa)

    assert [o.kod for o in cel.odmowy] == ["rdzen.profil_vat_naklada_sie"]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM profil_pit") == [(0,)]


def test_nip_urzedu_nieznany_zostaje_null(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _dodaj_profil(stara, nip_urzedu=None)

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert _wiersze(nowa, "SELECT kod, nazwa, adres, nip FROM profil_urzad") == [
        ("1401", "Urząd Skarbowy Testowy", "ul. Próbna 1, 00-001 Testowo", None)
    ]


def test_opis_toml_ma_kazda_stara_kolumne_obu_profili() -> None:
    kolumny_w_schemacie: dict[str, set[str]] = {}
    for linia in STARY_SCHEMAT.read_text(encoding="utf-8").splitlines():
        czesci = linia.lstrip("*").split("|")
        if len(czesci) == 3 and czesci[0] in ("profil_podatkowy", "profil_vat_spolki"):
            kolumny_w_schemacie.setdefault(czesci[0], set()).add(czesci[1])

    opis = tomllib.loads(OPIS_TOML.read_text(encoding="utf-8"))
    tabele = {t["stara"]: t for t in opis["tabela"]}

    assert set(tabele["profil_podatkowy"]["kolumny"]) == kolumny_w_schemacie["profil_podatkowy"]
    assert set(tabele["profil_vat_spolki"]["kolumny"]) == kolumny_w_schemacie["profil_vat_spolki"]
