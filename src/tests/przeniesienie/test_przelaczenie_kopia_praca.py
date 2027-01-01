"""Przełączenie: pierwsza kopia, ostrzeżenia powtórzenia, znacznik i praca w toku przed zmianą stanu.

Dane są fikcyjne. Baza i katalog kopii powstają w katalogu tymczasowym, a zegar jest stały.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import przelaczenie
from eliczydlo.silnik.baza.kopia import KATALOG_KOPII, PREFIKS_KOPII
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import StanZnacznika, Znacznik, zapisz_znacznik

PORANEK = datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc)
ZAKONCZONO = "2026-10-05T08:30:00.000Z"
BRAK_KOPII = "Nowe księgi nie mają kopii od przełączenia."
BRAK_ZNACZNIKA = "Znacznik przełączenia nie jest uzupełniony"


def _config(katalog: Path) -> Path:
    config = katalog / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return config


def _kopia(katalog: Path, znacznik: str) -> None:
    kopie = katalog / KATALOG_KOPII
    kopie.mkdir(exist_ok=True)
    # Sama nazwa niesie czas kopii, a treść nie jest czytana przy liście kopii.
    (kopie / f"{PREFIKS_KOPII}{znacznik}Z.sqlite").write_bytes(b"")


def _baza_kolejki(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE kolejka_zadan (id INTEGER PRIMARY KEY, stan TEXT)")
    conn.execute("CREATE TABLE plik_oczekujacy (id INTEGER PRIMARY KEY)")
    for tabela in przelaczenie.TABELE_WYSYLEK:
        conn.execute(f"CREATE TABLE {tabela} (id INTEGER PRIMARY KEY, wynik TEXT)")


@pytest.mark.parametrize("zatrzymuje", ["plik_oczekujacy", *przelaczenie.TABELE_WYSYLEK])
def test_plik_oczekujacy_i_wysylka_bez_wyniku_zatrzymuja_przelaczenie(zatrzymuje: str) -> None:
    conn = sqlite3.connect(":memory:")
    _baza_kolejki(conn)
    if zatrzymuje == "plik_oczekujacy":
        conn.execute("INSERT INTO plik_oczekujacy DEFAULT VALUES")
    else:
        conn.execute(f"INSERT INTO {zatrzymuje} (wynik) VALUES (NULL)")

    opisy = przelaczenie._praca_w_toku(conn)

    oczekiwany = "plików oczekujących" if zatrzymuje == "plik_oczekujacy" else zatrzymuje
    assert any(oczekiwany in opis for opis in opisy)


@pytest.mark.parametrize("tabela", przelaczenie.TABELE_WYSYLEK)
def test_wysylka_z_wynikiem_nie_zatrzymuje(tabela: str) -> None:
    conn = sqlite3.connect(":memory:")
    _baza_kolejki(conn)
    conn.execute(f"INSERT INTO {tabela} (wynik) VALUES ('ok')")

    assert przelaczenie._praca_w_toku(conn) == ()


def test_nieudana_pierwsza_kopia_mowi_co_dalej(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def pelny_dysk(*_args: object) -> Path:
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(przelaczenie, "zrob_kopie", pelny_dysk)
    nowa = tmp_path / "eliczydlo.ksiegi.sqlite"
    sqlite3.connect(nowa).close()

    ostrzezenia = przelaczenie._pierwsza_kopia(nowa, tmp_path / "eliczydlo.db", _config(tmp_path), Zegar(staly=PORANEK))

    assert len(ostrzezenia) == 1
    tekst = ostrzezenia[0]
    assert "Pierwsza kopia nowych ksiąg się nie udała: database or disk is full" in tekst
    assert "Kopia dzienna powstaje przy starcie programu" in tekst
    assert "Zrób kopię teraz operacją" in tekst


def test_brak_kopii_od_przelaczenia_ostrzega_a_kopia_po_nim_zdejmuje_ostrzezenie(tmp_path: Path) -> None:
    config = _config(tmp_path)
    (bez_kopii,) = przelaczenie._brak_kopii_po_przelaczeniu(config, ZAKONCZONO)
    assert BRAK_KOPII in bez_kopii

    # Kopia sprzed przełączenia to stary stan, więc nie zdejmuje ostrzeżenia.
    _kopia(tmp_path, "2026-10-05T08-29-00-000000")
    assert BRAK_KOPII in przelaczenie._brak_kopii_po_przelaczeniu(config, ZAKONCZONO)[0]

    _kopia(tmp_path, "2026-10-05T08-31-00-000000")
    assert przelaczenie._brak_kopii_po_przelaczeniu(config, ZAKONCZONO) == ()


def test_powtorka_bez_znacznika_ostrzega_z_poleceniem(tmp_path: Path) -> None:
    stara = tmp_path / "eliczydlo.db"
    config = _config(tmp_path)
    _kopia(tmp_path, "2026-10-05T08-31-00-000000")

    ostrzezenia = przelaczenie._ostrzezenia_powtorki(stara, config, ZAKONCZONO)

    assert len(ostrzezenia) == 1
    assert ostrzezenia[0].startswith(BRAK_ZNACZNIKA)
    assert "uruchom przełączenie ponownie" in ostrzezenia[0]


@pytest.mark.parametrize("stan", [StanZnacznika.PRZELACZONO, StanZnacznika.COFNIETO])
def test_powtorka_sprawdza_stan_znacznika(tmp_path: Path, stan: StanZnacznika) -> None:
    stara = tmp_path / "eliczydlo.db"
    config = _config(tmp_path)
    _kopia(tmp_path, "2026-10-05T08-31-00-000000")
    zapisz_znacznik(
        stara,
        Znacznik(
            stan=stan,
            czas=PORANEK,
            id_polecenia="p1",
            stary_rozmiar=None,
            stary_zmieniono_ns=None,
            wal_rozmiar=None,
            wal_zmieniono_ns=None,
        ),
    )

    ostrzezenia = przelaczenie._ostrzezenia_powtorki(stara, config, ZAKONCZONO)

    # Przy `cofnieto` firma nie ma znacznika przełączenia, więc ostrzeżenie zostaje.
    assert any(tekst.startswith(BRAK_ZNACZNIKA) for tekst in ostrzezenia) == (stan is StanZnacznika.COFNIETO)
    assert not any(tekst.startswith(BRAK_KOPII) for tekst in ostrzezenia)
