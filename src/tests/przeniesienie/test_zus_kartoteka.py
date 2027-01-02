"""Przeniesienie kartoteki ZUS właściciela: okresy, ulgi, zakres, wspólnik, etat, MZP i zgłoszenia.

Stara baza jest fikcyjna i leży w katalogu tymczasowym. Wartości oczekiwane są przepisane z opisu przykładów
X-01 do X-06 w N07-zus-wlasciciela-1z3, a nie wyliczone funkcjami z kodu.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import eliczydlo
from eliczydlo.przeniesienie.cel import Pochodzenie, WyborSprawy, id_sprawy
from eliczydlo.przeniesienie.dowod import DowodTabeli, dowod
from eliczydlo.przeniesienie.ladowanie import WynikLadowania, zaladuj
from eliczydlo.przeniesienie.moduly.zus import (
    KOD_ER_BEZ_ETATU,
    KOD_STATUSU,
    KOD_WAKACJE,
    KOD_ZGLOSZENIE_BEZ_PLIKU,
    KOD_WSPOLPRACUJACA,
)
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

KORZEN = Path(eliczydlo.__file__).resolve().parent
OPIS = KORZEN / "przeniesienie" / "opisy" / "zus.toml"
STARY_SCHEMAT = KORZEN / "przeniesienie" / "stary_schemat.tsv"
ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
CZAS = "2026-01-05T08:00:00.000Z"

STARA_BAZA = """
CREATE TABLE ubezpieczony (
  id INTEGER PRIMARY KEY AUTOINCREMENT, imie TEXT, nazwisko TEXT, rola TEXT NOT NULL,
  prawo_emerytury_renty TEXT, stopien_niepelnosprawnosci TEXT, utworzono_ts TEXT,
  entity_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE okres_ubezpieczenia (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ubezpieczony_id INTEGER NOT NULL, kod_tytulu TEXT NOT NULL,
  obowiazuje_od TEXT NOT NULL, obowiazuje_do TEXT, podstawa_zdrowotnej TEXT NOT NULL, utworzono_ts TEXT NOT NULL,
  entity_id TEXT NOT NULL DEFAULT '', podstawa_deklarowana TEXT, podstawa_er_z_etatu TEXT
);
CREATE TABLE ulga_skladkowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, okres_ubezpieczenia_id INTEGER NOT NULL, rodzaj TEXT NOT NULL,
  obowiazuje_od TEXT NOT NULL, obowiazuje_do TEXT, podstawa_prawna TEXT NOT NULL, utworzono_ts TEXT NOT NULL,
  entity_id TEXT NOT NULL DEFAULT '', byly_pracodawca INTEGER, liczona_od TEXT
);
CREATE TABLE zakres_skladek_okresu (
  okres_ubezpieczenia_id INTEGER NOT NULL, skladka TEXT NOT NULL, entity_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE okres_wspolnika (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ubezpieczony_id INTEGER NOT NULL, obowiazuje_od TEXT NOT NULL,
  obowiazuje_do TEXT, utworzono_ts TEXT NOT NULL, entity_id TEXT NOT NULL DEFAULT '', chorobowa INTEGER
);
CREATE TABLE okres_wspolnika_chorobowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, okres_wspolnika_id INTEGER NOT NULL, od TEXT NOT NULL,
  chorobowa INTEGER NOT NULL, entity_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE wspolnik_tytul_skladek (
  id INTEGER PRIMARY KEY AUTOINCREMENT, okres_id INTEGER NOT NULL, od_miesiaca TEXT NOT NULL,
  tytul_skladek TEXT NOT NULL, entity_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE podstawa_etatu (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ubezpieczony_id INTEGER NOT NULL, miesiac_od TEXT NOT NULL,
  miesiac_do TEXT, kwota TEXT NOT NULL, utworzono_ts TEXT NOT NULL, entity_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE podstawa_mzp_roku (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ubezpieczony_id INTEGER NOT NULL, rok INTEGER NOT NULL,
  kwota TEXT NOT NULL, utworzono_ts TEXT NOT NULL, entity_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE wspolnik_zgloszenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, okres_id INTEGER NOT NULL, rodzaj TEXT NOT NULL, sciezka TEXT,
  utworzono_ts TEXT NOT NULL, entity_id TEXT NOT NULL DEFAULT ''
);
"""


def _stara(plik: Path, *, prawo: str | None = None, rola_drugiej: str = "osoba_wspolpracujaca") -> sqlite3.Connection:
    """Stara baza z dwiema osobami: właścicielem o numerze 1 i drugą osobą o numerze 2."""
    conn = sqlite3.connect(plik)
    conn.executescript(STARA_BAZA)
    _wstaw(
        conn,
        "ubezpieczony",
        id=1,
        imie="Jan",
        nazwisko="Fikcyjny",
        rola="wlasciciel",
        prawo_emerytury_renty=prawo,
        stopien_niepelnosprawnosci=None,
        utworzono_ts=CZAS,
    )
    _wstaw(
        conn,
        "ubezpieczony",
        id=2,
        imie="Anna",
        nazwisko="Fikcyjna",
        rola=rola_drugiej,
        prawo_emerytury_renty=None,
        stopien_niepelnosprawnosci=None,
        utworzono_ts=CZAS,
    )
    return conn


def _wstaw(conn: sqlite3.Connection, tabela: str, **pola: object) -> int:
    kolumny = ", ".join(pola)
    znaki = ", ".join("?" for _ in pola)
    kursor = conn.execute(f"INSERT INTO {tabela} ({kolumny}) VALUES ({znaki})", tuple(pola.values()))
    conn.commit()
    return int(kursor.lastrowid or 0)


def _okres(
    conn: sqlite3.Connection,
    *,
    kod: str,
    od: str,
    do: str | None = None,
    podstawa_er_z_etatu: str | None = None,
) -> int:
    return _wstaw(
        conn,
        "okres_ubezpieczenia",
        ubezpieczony_id=1,
        kod_tytulu=kod,
        obowiazuje_od=od,
        obowiazuje_do=do,
        podstawa_zdrowotnej="dochod",
        utworzono_ts=CZAS,
        podstawa_deklarowana=None,
        podstawa_er_z_etatu=podstawa_er_z_etatu,
    )


def _przenies(
    tmp_path: Path,
    stara: Path,
    nazwa: str,
    wybory: tuple[WyborSprawy, ...] = (),
) -> tuple[WynikLadowania, Path]:
    nowa = tmp_path / f"{nazwa}.sqlite"
    conn = otworz(nowa)
    migruj(conn, teraz=ZEGAR.teraz())
    # Osoby są w nowej bazie przed kartoteką, bo klucz obcy `osoba_id` sprawdza dopiero `zaladuj`.
    for numer, rola in ((1, "wlasciciel"), (2, "osoba_wspolpracujaca")):
        conn.execute(
            "INSERT INTO osoba (id, imie, nazwisko, rola, utworzono) VALUES (?, 'Jan', 'Fikcyjny', ?, ?)",
            (numer, rola, ZEGAR.teraz().isoformat()),
        )
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN IMMEDIATE")
    zrodlo = Zrodlo(
        polaczenie=sqlite3.connect(f"{stara.resolve().as_uri()}?mode=ro", uri=True),
        konfiguracja={},
    )
    try:
        wynik = zaladuj(zrodlo, conn, ("zus",), wybory, ZEGAR)
        conn.execute("COMMIT")
    finally:
        zrodlo.zamknij()
        conn.close()
    return wynik, nowa


def _dowod(stara: Path, nowa: Path, wynik: WynikLadowania) -> tuple[DowodTabeli, ...]:
    return dowod(stara, nowa, (wczytaj(OPIS),), przyjete=wynik.przyjete)


def _zapytanie(nowa: Path, sql: str) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(nowa)
    try:
        return list(conn.execute(sql).fetchall())
    finally:
        conn.close()


def test_opis_pokrywa_kolumny_tabel_zus() -> None:
    kolumny: dict[str, set[str]] = {}
    for linia in STARY_SCHEMAT.read_text(encoding="utf-8").splitlines()[1:]:
        tabela, nazwa, _typ = linia.split("|")
        kolumny.setdefault(tabela, set()).add(nazwa)
    for tabela in wczytaj(OPIS).tabele:
        assert set(tabela.kolumny) == kolumny[tabela.stara], tabela.stara


def test_kod_bez_statusu_przenosi_cztery_cyfry_bez_sprawy(tmp_path: Path) -> None:
    # X-01: kod 051000 bez statusu osoby. Kod tytułu to 0510, a brak statusu nie daje sprawy.
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _okres(stara, kod="051000", od="2026-01-01")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "bez_statusu")

    assert wynik.odmowy == ()
    assert [s.kod for s in wynik.sprawy] == []
    assert _zapytanie(nowa, "SELECT kod_tytulu FROM okres_ubezpieczenia") == [("0510",)]


def test_status_inny_niz_kod_daje_sprawe_i_zapisuje_kod_czterocyfrowy(tmp_path: Path) -> None:
    # X-02: kod 051220 przy statusie osoby 0. Piąta cyfra 2 nie zgadza się ze statusem, więc to sprawa.
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik, prawo="0")
    _okres(stara, kod="051220", od="2026-01-01")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "status")

    assert [s.kod for s in wynik.sprawy] == [KOD_STATUSU]
    assert _zapytanie(nowa, "SELECT kod_tytulu FROM okres_ubezpieczenia") == [("0512",)]


def test_podstawa_mzp_roku_zostaje_kwota_wpisana_za_rok(tmp_path: Path) -> None:
    # X-03: podstawa MZP za 2026 r. to 1441,80 zł, czyli 144180 groszy, za cały rok.
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _wstaw(stara, "podstawa_mzp_roku", ubezpieczony_id=1, rok=2026, kwota="1441.80", utworzono_ts=CZAS)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "mzp")

    assert wynik.odmowy == ()
    assert _zapytanie(
        nowa,
        'SELECT rodzaj, kod, od, "do", kwota_gr, zrodlo FROM kwota_wpisana',
    ) == [("zus.podstawa_mzp", "podstawa", "2026-01-01", "2026-12-31", 144180, "przeniesione")]
    suma = {s.nazwa: s for t in _dowod(stara_plik, nowa, wynik) for s in t.sumy}["podstawy MZP: suma kwot"]
    assert suma.zgodna


def test_etat_od_marca_do_maja_daje_pelne_miesiace(tmp_path: Path) -> None:
    # X-04: etat od 2026-03 do 2026-05, 5000,00 zł. Okres to 1.03 do 31.05.2026, czyli 500000 groszy.
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _wstaw(
        stara,
        "podstawa_etatu",
        ubezpieczony_id=1,
        miesiac_od="2026-03",
        miesiac_do="2026-05",
        kwota="5000.00",
        utworzono_ts=CZAS,
    )
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "etat")

    assert wynik.odmowy == ()
    assert _zapytanie(nowa, 'SELECT osoba_id, od, "do", kwota_gr FROM podstawa_etatu') == [
        (1, "2026-03-01", "2026-05-31", 500000)
    ]


def test_ulga_na_start_bez_konca_zostaje_bez_konca(tmp_path: Path) -> None:
    # X-05: ulga na start od 1.10.2026 bez końca. Puste `do` zostaje puste.
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    okres = _okres(stara, kod="011000", od="2026-10-01")
    _wstaw(
        stara,
        "ulga_skladkowa",
        okres_ubezpieczenia_id=okres,
        rodzaj="ulga_na_start",
        obowiazuje_od="2026-10-01",
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ust. 1",
        utworzono_ts=CZAS,
        byly_pracodawca=0,
        liczona_od="2026-10-01",
    )
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "ulga")

    assert wynik.odmowy == ()
    assert _zapytanie(nowa, 'SELECT rodzaj, od, "do", rolnik_art_5a FROM ulga_skladkowa') == [
        ("ulga_na_start", "2026-10-01", None, None)
    ]


def test_er_z_etatu_bez_wiersza_etatu_daje_sprawe(tmp_path: Path) -> None:
    # X-06: podstawa emerytalna z etatu 3000,00 zł bez wiersza etatu za te dni to sprawa dla użytkownika.
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _okres(stara, kod="011000", od="2026-01-01", podstawa_er_z_etatu="3000.00")
    stara.close()

    wynik, _nowa = _przenies(tmp_path, stara_plik, "er_bez_etatu")

    assert [s.kod for s in wynik.sprawy] == [KOD_ER_BEZ_ETATU]


def test_wakacje_bez_wiedzy_o_chorobowym_daja_sprawe_i_miesiac_po_miesiacu(tmp_path: Path) -> None:
    # Wakacje od 1.06.2026 do 31.07.2026 są w starej `ulga_skladkowa`. Bez odpowiedzi to sprawa, a z odpowiedzią
    # każdy miesiąc dostaje własne oświadczenie z tą samą wartością.
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    okres = _okres(stara, kod="011000", od="2026-01-01")
    _wstaw(
        stara,
        "ulga_skladkowa",
        okres_ubezpieczenia_id=okres,
        rodzaj="wakacje_skladkowe",
        obowiazuje_od="2026-06-01",
        obowiazuje_do="2026-07-31",
        podstawa_prawna="art. 17a",
        utworzono_ts=CZAS,
        byly_pracodawca=None,
        liczona_od=None,
    )
    stara.close()

    wynik_bez, nowa_bez = _przenies(tmp_path, stara_plik, "wakacje_bez")
    assert [s.kod for s in wynik_bez.sprawy] == [KOD_WAKACJE]
    assert _zapytanie(nowa_bez, "SELECT COUNT(*) FROM oswiadczenie") == [(0,)]

    wybor = WyborSprawy(
        sprawa=id_sprawy(KOD_WAKACJE, (Pochodzenie("ulga_skladkowa", "2"),)),
        wybor="przyznane_z_chorobowym",
        powod="Sprawdzono w rozstrzygnięciu ZUS.",
    )
    wynik, nowa = _przenies(tmp_path, stara_plik, "wakacje", (wybor,))

    assert wynik.sprawy == ()
    assert _zapytanie(nowa, 'SELECT od, "do", wartosc FROM oswiadczenie ORDER BY od') == [
        ("2026-06-01", "2026-06-30", "przyznane_z_chorobowym"),
        ("2026-07-01", "2026-07-31", "przyznane_z_chorobowym"),
    ]


def test_wspolpracujaca_z_jedynym_wlascicielem_wskazuje_go(tmp_path: Path) -> None:
    # Jedyny właściciel w starej bazie to osoba 1, więc osoba współpracująca 2 wskazuje na niego bez pytania.
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _wstaw(
        stara,
        "okres_ubezpieczenia",
        ubezpieczony_id=2,
        kod_tytulu="051000",
        obowiazuje_od="2026-01-01",
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        utworzono_ts=CZAS,
        podstawa_deklarowana=None,
        podstawa_er_z_etatu=None,
    )
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "wspolpracujaca")

    assert KOD_WSPOLPRACUJACA not in [s.kod for s in wynik.sprawy]
    assert _zapytanie(nowa, "SELECT osoba_id, wspolpracuje_z_osoba_id FROM okres_ubezpieczenia") == [(2, 1)]


def test_zgloszenie_bez_pliku_daje_sprawe(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _wstaw(
        stara,
        "okres_wspolnika",
        ubezpieczony_id=1,
        obowiazuje_od="2026-01-01",
        obowiazuje_do=None,
        utworzono_ts=CZAS,
        chorobowa=0,
    )
    _wstaw(stara, "wspolnik_zgloszenie", okres_id=1, rodzaj="ZUA", sciezka="", utworzono_ts=CZAS)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "zgloszenie_bez_pliku")

    assert [s.kod for s in wynik.sprawy] == [KOD_ZGLOSZENIE_BEZ_PLIKU]
    assert _zapytanie(nowa, "SELECT COUNT(*) FROM okres_wspolnika_zgloszenie") == [(0,)]


def test_zgloszenie_z_plikiem_przechodzi_z_typem_pdf(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _wstaw(
        stara,
        "okres_wspolnika",
        ubezpieczony_id=1,
        obowiazuje_od="2026-01-01",
        obowiazuje_do=None,
        utworzono_ts=CZAS,
        chorobowa=0,
    )
    _wstaw(
        stara,
        "wspolnik_zgloszenie",
        okres_id=1,
        rodzaj="ZUA",
        sciezka="/var/tmp/zgloszenia/zua.pdf",
        utworzono_ts=CZAS,
    )
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "zgloszenie_z_plikiem")

    assert wynik.odmowy == ()
    assert _zapytanie(nowa, "SELECT rodzaj, zlozono, zlozenie_id FROM okres_wspolnika_zgloszenie") == [
        ("ZUA", None, None)
    ]
    assert _zapytanie(nowa, "SELECT nazwa, typ_mime, sciezka FROM plik") == [
        ("zua.pdf", "application/pdf", "/var/tmp/zgloszenia/zua.pdf")
    ]
