"""Przeniesienie umów płacowych: umowa, rezygnacja z PPK, zwolnienia z art. 21 i zakres składek.

Stara baza jest fikcyjna i leży w katalogu tymczasowym. Wartości oczekiwane są przepisane z opisu przykładów,
a nie wyliczone funkcjami z kodu.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przeniesienie.dowod import DowodTabeli, dowod
from eliczydlo.przeniesienie.ladowanie import WynikLadowania, zaladuj
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.przeniesienie.wartosci import KOD_ZLA_WARTOSC
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

KORZEN = Path(eliczydlo.__file__).resolve().parent
OPIS = KORZEN / "przeniesienie" / "opisy" / "place.toml"
STARY_SCHEMAT = KORZEN / "przeniesienie" / "stary_schemat.tsv"
LOS_TABEL = KORZEN / "silnik" / "baza" / "los_tabel.tsv"
ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))

# Stara baza nie ma klucza na zwolnieniach ani zakresie, więc zdublowany wiersz w niej może się trafić.
STARA_BAZA = """
CREATE TABLE umowa_placowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ubezpieczony_id INTEGER NOT NULL,
  rodzaj TEXT NOT NULL,
  obowiazuje_od TEXT NOT NULL,
  obowiazuje_do TEXT,
  wynagradzany INTEGER NOT NULL,
  kod_tytulu TEXT,
  kup TEXT NOT NULL,
  pit2 INTEGER NOT NULL,
  ppk TEXT,
  oswiadczenie_innego_tytulu TEXT,
  oswiadczenie_data TEXT,
  utworzono_ts TEXT,
  entity_id TEXT NOT NULL DEFAULT '',
  zarzad_inny_platnik INTEGER,
  wymiar_etatu TEXT,
  pit2_platnikow INTEGER,
  wniosek_31c INTEGER NOT NULL,
  ppk_rezygnacja TEXT,
  dzielo_na_rzecz_pracodawcy INTEGER,
  naleznosc_umowy TEXT,
  naleznosc_nieokreslona INTEGER,
  zwolnienie_fp TEXT,
  zwolnienie_fp_data TEXT
);
CREATE TABLE umowa_zwolnienie_art21 (
  umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
  rodzaj TEXT NOT NULL,
  data_oswiadczenia TEXT NOT NULL,
  rok_od INTEGER,
  dzieci INTEGER,
  entity_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE zakres_skladek_umowy (
  umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
  skladka TEXT NOT NULL,
  entity_id TEXT NOT NULL DEFAULT ''
);
"""

UMOWA_DOMYSLNA: dict[str, object] = {
    "ubezpieczony_id": 1,
    "rodzaj": "umowa_o_prace",
    "obowiazuje_od": "2026-01-05",
    "obowiazuje_do": None,
    "wynagradzany": 1,
    "kod_tytulu": "1110",
    "kup": "podstawowe",
    "pit2": 0,
    "ppk": "nie_uczestniczy",
    "oswiadczenie_innego_tytulu": None,
    "oswiadczenie_data": None,
    "utworzono_ts": "2026-01-05T08:00:00.000Z",
    "zarzad_inny_platnik": None,
    "wymiar_etatu": None,
    "pit2_platnikow": None,
    "wniosek_31c": 0,
    "ppk_rezygnacja": None,
    "dzielo_na_rzecz_pracodawcy": None,
    "naleznosc_umowy": None,
    "naleznosc_nieokreslona": 0,
    "zwolnienie_fp": None,
    "zwolnienie_fp_data": None,
}


def _stara(plik: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(plik)
    conn.executescript(STARA_BAZA)
    return conn


def _dodaj_umowe(stara: sqlite3.Connection, **zmiany: object) -> int:
    pola = {**UMOWA_DOMYSLNA, **zmiany}
    kolumny = ", ".join(pola)
    znaki = ", ".join("?" for _ in pola)
    kursor = stara.execute(f"INSERT INTO umowa_placowa ({kolumny}) VALUES ({znaki})", tuple(pola.values()))
    stara.commit()
    return int(kursor.lastrowid or 0)


def _dodaj_zwolnienie(
    stara: sqlite3.Connection,
    *,
    umowa: int,
    rodzaj: str,
    data: str,
    rok_od: int | None = None,
    dzieci: int | None = None,
) -> None:
    stara.execute(
        "INSERT INTO umowa_zwolnienie_art21 (umowa_placowa_id, rodzaj, data_oswiadczenia, rok_od, dzieci) "
        "VALUES (?, ?, ?, ?, ?)",
        (umowa, rodzaj, data, rok_od, dzieci),
    )
    stara.commit()


def _dodaj_zakres(stara: sqlite3.Connection, *, umowa: int, skladka: str) -> None:
    stara.execute("INSERT INTO zakres_skladek_umowy (umowa_placowa_id, skladka) VALUES (?, ?)", (umowa, skladka))
    stara.commit()


def _przenies(
    tmp_path: Path,
    stara: Path,
    nazwa: str,
    wybory: tuple[WyborSprawy, ...] = (),
) -> tuple[WynikLadowania, Path]:
    nowa = tmp_path / f"{nazwa}.sqlite"
    conn = otworz(nowa)
    migruj(conn, teraz=ZEGAR.teraz())
    # Osoba ma być w nowej bazie przed umowami, bo klucz obcy `osoba_id` sprawdza dopiero `zaladuj`.
    conn.execute(
        "INSERT INTO osoba (id, imie, nazwisko, rola, utworzono) VALUES (1, 'Jan', 'Fikcyjny', 'wlasciciel', ?)",
        (ZEGAR.teraz().isoformat(),),
    )
    conn.commit()
    # Tak jak budowa przed ładowaniem: klucze obce wyłączone, a naruszenia zgłasza `zaladuj` jako odmowy.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN IMMEDIATE")
    zrodlo = Zrodlo(
        polaczenie=sqlite3.connect(f"{stara.resolve().as_uri()}?mode=ro", uri=True),
        konfiguracja={},
    )
    try:
        wynik = zaladuj(zrodlo, conn, ("place",), wybory, ZEGAR)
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


def test_opis_pokrywa_kolumny_i_los_tabel() -> None:
    opis = {t.stara: t for t in wczytaj(OPIS).tabele}
    kolumny: dict[str, set[str]] = {}
    for linia in STARY_SCHEMAT.read_text(encoding="utf-8").splitlines()[1:]:
        tabela, nazwa, _typ = linia.split("|")
        kolumny.setdefault(tabela, set()).add(nazwa)
    los: dict[str, set[str]] = {}
    for linia in LOS_TABEL.read_text(encoding="utf-8").splitlines()[1:]:
        stara, _los, nowa, _modul, _powod = linia.split("|")
        los.setdefault(stara, set()).add(nowa)
    for stara in ("umowa_placowa", "umowa_zwolnienie_art21", "zakres_skladek_umowy"):
        assert set(opis[stara].kolumny) == kolumny[stara]
        assert frozenset(opis[stara].nowe) == frozenset(los[stara])


def test_ulga_po_powrocie_z_rok_od_2025_daje_rok_do_2028_i_jedna_sprawe(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    umowa = _dodaj_umowe(stara)
    _dodaj_zwolnienie(stara, umowa=umowa, rodzaj="powrot_152", data="2025-03-10", rok_od=2025)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "ulga")

    assert [s.kod for s in wynik.sprawy] == ["place.zwolnienie_rok_zakonczenia"]
    assert _zapytanie(nowa, 'SELECT punkt, stosuj, rok_od, rok_do, od, "do" FROM umowa_zwolnienie_art21') == [
        ("powrot_152", 1, 2025, 2028, "2025-03-10", None)
    ]


def test_emeryt_154_daje_senior_154(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    umowa = _dodaj_umowe(stara)
    _dodaj_zwolnienie(stara, umowa=umowa, rodzaj="emeryt_154", data="2026-02-11")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "emeryt")

    assert wynik.odmowy == ()
    assert _zapytanie(nowa, "SELECT punkt, rok_od, rok_do FROM umowa_zwolnienie_art21") == [
        ("senior_154", None, None)
    ]


def test_rezygnacja_z_ppk_z_10_03_2026_daje_jedno_zdarzenie(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _dodaj_umowe(stara, ppk_rezygnacja="2026-03-10")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "ppk")

    assert wynik.odmowy == ()
    assert _zapytanie(nowa, "SELECT rodzaj, dzien FROM ppk_zdarzenie") == [("rezygnacja", "2026-03-10")]


def test_rodzina_z_trojka_dzieci_daje_sprawe(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    umowa = _dodaj_umowe(stara)
    _dodaj_zwolnienie(stara, umowa=umowa, rodzaj="rodzina_153", data="2026-01-20", dzieci=3)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "rodzina")

    assert [s.kod for s in wynik.sprawy] == ["place.zwolnienie_dzieci"]
    assert _zapytanie(nowa, "SELECT punkt, rok_od FROM umowa_zwolnienie_art21") == [("rodzina_153", None)]


def test_liczby_umow_i_zakresu_sa_rowne_po_obu_stronach(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    pierwsza = _dodaj_umowe(stara)
    druga = _dodaj_umowe(stara, ubezpieczony_id=1, rodzaj="umowa_zlecenia", obowiazuje_od="2026-03-01")
    _dodaj_zakres(stara, umowa=pierwsza, skladka="emerytalne")
    _dodaj_zakres(stara, umowa=pierwsza, skladka="rentowe")
    _dodaj_zakres(stara, umowa=druga, skladka="chorobowe")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "liczby")
    sumy = {s.nazwa: s for t in _dowod(stara_plik, nowa, wynik) for s in t.sumy}

    assert wynik.odmowy == ()
    assert sumy["umowy: liczba"].zgodna
    assert sumy["składki umów: liczba"].zgodna
    assert _zapytanie(nowa, "SELECT COUNT(*) FROM umowa_placowa") == [(2,)]
    assert _zapytanie(nowa, "SELECT COUNT(*) FROM zakres_skladek WHERE umowa_placowa_id IS NOT NULL") == [(3,)]


def test_roznica_kwoty_nie_jest_przyjmowana_tylko_odmawia_z_obiema_kwotami(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _dodaj_umowe(stara, naleznosc_umowy="1200.00")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "roznica")
    assert wynik.przyjete == ()
    assert _zapytanie(nowa, "SELECT naleznosc_umowy_gr FROM umowa_placowa") == [(120000,)]

    # Nowa baza rozjechała się po ładowaniu, więc dowód musi pokazać obie kwoty i nie przyjąć żadnej.
    polaczenie = sqlite3.connect(nowa)
    polaczenie.execute("UPDATE umowa_placowa SET naleznosc_umowy_gr = 120001")
    polaczenie.commit()
    polaczenie.close()
    wynik_dowodu = _dowod(stara_plik, nowa, wynik)

    suma = {s.nazwa: s for t in wynik_dowodu for s in t.sumy}["umowy: suma należności"]
    assert not suma.zgodna
    assert (suma.przed, suma.po) == ("1200.00", "1200.01")
    roznice = [r for t in wynik_dowodu for r in t.roznice if r.kolumna == "naleznosc_umowy"]
    assert [(r.przed, r.po) for r in roznice] == [("1200.00", "1200.01")]


def test_nieczytelna_kwota_odmawia_wiersz_bez_zaokraglania(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _dodaj_umowe(stara, naleznosc_umowy="1200.005")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "nieczytelna")

    assert [o.kod for o in wynik.odmowy] == ["przeniesienie.kwota_nieczytelna"]
    assert _zapytanie(nowa, "SELECT COUNT(*) FROM umowa_placowa") == [(0,)]


def test_czas_utworzono_w_utc_z_milisekundami_przechodzi_bez_zmian(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _dodaj_umowe(stara)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "czas_ok")

    assert wynik.odmowy == ()
    assert _zapytanie(nowa, "SELECT utworzono FROM umowa_placowa") == [("2026-01-05T08:00:00.000Z",)]


def test_czas_zlego_ksztaltu_odmawia_wiersz(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    _dodaj_umowe(stara, utworzono_ts="2026-01-05 08:00:00")
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "czas_zly")

    assert [o.kod for o in wynik.odmowy] == [KOD_ZLA_WARTOSC]
    assert _zapytanie(nowa, "SELECT COUNT(*) FROM umowa_placowa") == [(0,)]


def test_dwa_takie_same_zwolnienia_drugi_dostaje_odmowe_i_dowod_pokazuje_klucz(tmp_path: Path) -> None:
    stara_plik = tmp_path / "stara.sqlite"
    stara = _stara(stara_plik)
    umowa = _dodaj_umowe(stara)
    _dodaj_zwolnienie(stara, umowa=umowa, rodzaj="rodzina_153", data="2026-01-20", dzieci=4)
    _dodaj_zwolnienie(stara, umowa=umowa, rodzaj="rodzina_153", data="2026-01-20", dzieci=4)
    stara.close()

    wynik, nowa = _przenies(tmp_path, stara_plik, "dwa_zwolnienia")

    assert [o.kod for o in wynik.odmowy] == [KOD_ZLA_WARTOSC]
    assert _zapytanie(nowa, "SELECT punkt FROM umowa_zwolnienie_art21") == [("rodzina_153",)]
    roznice = [(r.przed, r.po) for t in _dowod(stara_plik, nowa, wynik) for r in t.roznice]
    assert ("klucz główny", "nie jest unikalny") in roznice
