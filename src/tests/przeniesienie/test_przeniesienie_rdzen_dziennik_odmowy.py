"""Odmowy zdarzeń dziennika: wymagane pola przed CHECK, zły wpis bez przerywania reszty i rozdzielone przypadki wycofania."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo.przeniesienie.moduly.rdzen_dziennik as dziennik_modul
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
KOD = "przeniesienie.zapis_odrzucony"
KOD_WISZACE = "przeniesienie.wiszace_wskazanie"
ENT_PODMIOTU = "ENT-TEST-1"

# Stara tabela dziennika i podmiot w kształcie z pozostałych testów dziennika.
STARY_DZIENNIK = """
CREATE TABLE dziennik_zdarzen (
  id INTEGER PRIMARY KEY, ts TEXT, operacja TEXT, encja TEXT, dane_przed TEXT, dane_po TEXT,
  command_id TEXT, source TEXT, reason TEXT, entity_id TEXT, encja_id INTEGER);
CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT, nazwa TEXT, utworzono_ts TEXT);
"""

# Nowe tabele z CHECK migracji 0001 i 0003. Bez nich test nie pokaże, czy odmowa przychodzi przed INSERT.
NOWE_TABELE = """
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id));
CREATE TABLE przeniesienie_dziennik (
  dziennik_id INTEGER NOT NULL REFERENCES dziennik_zdarzen (id),
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, PRIMARY KEY (dziennik_id, stara_tabela, stare_id));
CREATE TABLE dziennik_zdarzen (
  id INTEGER PRIMARY KEY AUTOINCREMENT, czas TEXT NOT NULL, id_polecenia TEXT NOT NULL, operacja TEXT NOT NULL,
  tabela TEXT NOT NULL, wiersz_id INTEGER, przed_json TEXT, po_json TEXT, osoba TEXT,
  wejscie TEXT NOT NULL, powod TEXT, utworzono TEXT NOT NULL);
CREATE TABLE zdarzenie_podmiotu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('wpis_krs','zbycie_udzialow','zmiana_krs','umowa_spolki','uchwala_zatwierdzenia','wykreslenie',
    'otwarcie_likwidacji','ogloszenie_likwidacji','zatwierdzenie_likwidacji','ogloszenie_upadlosci','przeksztalcenie')),
  data TEXT NOT NULL CHECK (date(data) IS data),
  forma TEXT CHECK (forma IN ('s24','notarialna')),
  kapital_gr INTEGER, udzial_gr INTEGER, oplaty_gr INTEGER,
  bilans TEXT CHECK (bilans IS NULL OR date(bilans) IS bilans),
  cofa_id INTEGER UNIQUE REFERENCES zdarzenie_podmiotu (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK (rodzaj <> 'umowa_spolki' OR (forma IS NOT NULL AND kapital_gr IS NOT NULL AND udzial_gr IS NOT NULL)),
  CHECK (rodzaj <> 'umowa_spolki' OR forma IS NOT 's24' OR oplaty_gr IS NOT NULL),
  CHECK (rodzaj <> 'uchwala_zatwierdzenia' OR bilans IS NOT NULL),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL)));
CREATE TABLE faktura_sprzedazy (
  id INTEGER PRIMARY KEY AUTOINCREMENT, numer TEXT NOT NULL, utworzono TEXT NOT NULL);
"""

ZDARZENIE_UMOWA = {
    "rodzaj": "umowa_spolki",
    "data": "2026-03-01",
    "forma": "s24",
    "kapital_grosze": 500000,
    "udzial_grosze": 500000,
    "oplaty_grosze": 1000,
    "bilans": None,
}


@pytest.fixture
def stara(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    conn.executescript(STARY_DZIENNIK)
    conn.execute(f"INSERT INTO podmiot (id, entity_id, nazwa, utworzono_ts) VALUES (1, '{ENT_PODMIOTU}', 'Firma', '')")
    yield conn
    conn.close()


@pytest.fixture
def nowa(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "nowa.sqlite")
    conn.executescript(NOWE_TABELE)
    yield conn
    conn.close()


def _wpis(
    stara: sqlite3.Connection,
    id_: int,
    encja: str | None,
    operacja: str | None,
    *,
    encja_id: int | None = None,
    dane_po: str | None = None,
    dane_przed: str | None = None,
    entity_id: str = ENT_PODMIOTU,
) -> None:
    stara.execute(
        "INSERT INTO dziennik_zdarzen (id, ts, operacja, encja, dane_przed, dane_po, command_id, source, reason, "
        "entity_id, encja_id) VALUES (?, ?, ?, ?, ?, ?, NULL, 'cli', NULL, ?, ?)",
        (id_, "2026-10-05T09:00:00.000Z", operacja, encja, dane_przed, dane_po, entity_id, encja_id),
    )


def _przenies(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> Cel:
    cel = Cel(nowa, (), ZEGAR)
    # Faktura ładuje się przed dziennikiem, jak w fazie zapisów, bo wpis może na nią wskazywać.
    cel.wstaw("faktura_sprzedazy", {"numer": "1/2026"}, zrodla=(Pochodzenie("faktura_sprzedazy", "5"),))
    dziennik_modul.dziennik(Zrodlo(polaczenie=stara, konfiguracja={}), cel)
    return cel


def _numery_odmow(cel: Cel) -> list[str]:
    return [z.stare_id for odmowa in cel.odmowy for z in odmowa.zrodla]


def test_uchwala_bez_bilansu_i_z_zla_data_daja_odmowe_z_numerem_wiersza(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    uchwala = {"rodzaj": "uchwala_zatwierdzenia", "data": "2026-03-01"}
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.uchwala_zatwierdzenia", dane_po=json.dumps(uchwala))
    _wpis(
        stara, 2, "zdarzenie_podmiotu", "podmiot.zdarzenie.uchwala_zatwierdzenia",
        dane_po=json.dumps({**uchwala, "bilans": "31.12.2025"}),
    )
    _wpis(
        stara, 3, "zdarzenie_podmiotu", "podmiot.zdarzenie.uchwala_zatwierdzenia",
        dane_po=json.dumps({**uchwala, "bilans": "2025-12-31"}),
    )
    _wpis(stara, 4, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps({**ZDARZENIE_UMOWA, "data": "2026-02-30"}))
    cel = _przenies(stara, nowa)

    # Trzy złe wiersze trafiają do raportu naraz, każdy z własnym numerem. Dobra uchwała przechodzi.
    assert _numery_odmow(cel) == ["1", "2", "4"]
    assert all(odmowa.kod == KOD for odmowa in cel.odmowy)
    assert "Wiersz dziennik_zdarzen nr 1 ma zdarzenie „uchwala_zatwierdzenia” bez wymaganych pól: bilans." in (
        cel.odmowy[0].opis
    )
    assert "Wiersz dziennik_zdarzen nr 2: pole bilans ma wartość '31.12.2025'" in cel.odmowy[1].opis
    assert "Wiersz dziennik_zdarzen nr 4: pole data ma wartość '2026-02-30'" in cel.odmowy[2].opis
    assert nowa.execute("SELECT rodzaj, bilans FROM zdarzenie_podmiotu").fetchall() == [
        ("uchwala_zatwierdzenia", "2025-12-31"),
    ]


@pytest.mark.parametrize(
    ("zmiana", "brak"),
    [
        ({"forma": None}, "forma"),
        ({"kapital_grosze": None}, "kapital_grosze"),
        ({"udzial_grosze": None}, "udzial_grosze"),
        ({"oplaty_grosze": None}, "oplaty_grosze"),
    ],
    ids=["forma", "kapital", "udzial", "oplaty_s24"],
)
def test_umowa_bez_wymaganego_pola_daje_odmowe_zamiast_bledu_sqlite(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, zmiana: dict[str, object], brak: str
) -> None:
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps({**ZDARZENIE_UMOWA, **zmiana}))
    cel = _przenies(stara, nowa)

    assert [odmowa.kod for odmowa in cel.odmowy] == [KOD]
    assert f"bez wymaganych pól: {brak}." in cel.odmowy[0].opis
    assert nowa.execute("SELECT COUNT(*) FROM zdarzenie_podmiotu").fetchone() == (0,)


def test_wpis_z_czasem_bez_milisekund_daje_odmowe_wpisu(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _wpis(stara, 1, "backup", "kopia.wykonana")
    stara.execute("UPDATE dziennik_zdarzen SET ts = ? WHERE id = 1", ("2026-10-05 09:00:00",))
    cel = _przenies(stara, nowa)

    assert [(o.kod, o.opis) for o in cel.odmowy] == [
        (KOD, "Wpis dziennika nie ma operacji albo czasu w formacie UTC z milisekundami."),
    ]
    assert _numery_odmow(cel) == ["1"]
    assert nowa.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone() == (0,)


def test_wpis_bez_operacji_daje_odmowe_wpisu(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _wpis(stara, 1, "backup", None)
    cel = _przenies(stara, nowa)

    assert [(o.kod, o.opis) for o in cel.odmowy] == [
        (KOD, "Wpis dziennika nie ma operacji albo czasu w formacie UTC z milisekundami."),
    ]
    assert nowa.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone() == (0,)


def test_zdarzenie_bez_danych_po_zapisie_daje_odmowe(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki")
    cel = _przenies(stara, nowa)

    assert [(o.kod, o.opis) for o in cel.odmowy] == [(KOD, "Zdarzenie podmiotu nie ma danych po zapisie.")]
    assert nowa.execute("SELECT COUNT(*) FROM zdarzenie_podmiotu").fetchone() == (0,)


def test_wycofanie_bez_danych_przed_daje_jedna_odmowe_zapisu(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    # Brak danych przed cofnięciem to własny powód. Nie wolno go mylić z zdarzeniem, którego nie ma w nowej bazie.
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.wycofanie", encja_id=3, dane_po='{"wycofuje": 3}')
    cel = _przenies(stara, nowa)

    assert [(o.kod, o.opis) for o in cel.odmowy] == [
        (KOD, "Wycofanie nie ma danych zdarzenia z chwili cofnięcia."),
    ]
    assert nowa.execute("SELECT COUNT(*) FROM zdarzenie_podmiotu").fetchone() == (0,)


def test_wycofanie_wskazujace_brakujace_zdarzenie_daje_wiszace_wskazanie(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.wycofanie", encja_id=77,
          dane_przed=json.dumps(ZDARZENIE_UMOWA), dane_po='{"wycofuje": 77}')
    cel = _przenies(stara, nowa)

    assert [(o.kod, o.opis) for o in cel.odmowy] == [
        (KOD_WISZACE, "Wycofanie wskazuje zdarzenie podmiotu, którego nie ma w nowej bazie."),
    ]
    assert nowa.execute("SELECT COUNT(*) FROM zdarzenie_podmiotu").fetchone() == (0,)


def test_wycofanie_ze_zlym_zdarzeniem_daje_tylko_odmowe_zdarzenia(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    # Zły rodzaj w danych przed cofnięciem zgłasza wiersz zdarzenia. Nie dokłada już wiszącego wskazania.
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.wycofanie", encja_id=77,
          dane_przed=json.dumps({**ZDARZENIE_UMOWA, "rodzaj": "zle"}), dane_po='{"wycofuje": 77}')
    cel = _przenies(stara, nowa)

    assert [o.kod for o in cel.odmowy] == [KOD]
    assert cel.odmowy[0].opis.startswith("Wiersz dziennik_zdarzen nr 1 ma w danych zdarzenia rodzaj 'zle'")


def test_wycofanie_bez_wskazania_daje_odmowe_zapisu(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.wycofanie",
          dane_przed=json.dumps(ZDARZENIE_UMOWA), dane_po="{}")
    cel = _przenies(stara, nowa)

    assert [(o.kod, o.opis) for o in cel.odmowy] == [
        (KOD, "Wycofanie nie wskazuje cofniętego zdarzenia."),
    ]
