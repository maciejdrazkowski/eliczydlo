"""Kopia bazy firmy przy zajętej bazie i przy braku miejsca: odmowa `rdzen.kopia_nieudana`, bez oddanego pliku.

Zajęcie bazy robi osobny proces z `tests.atrapy.zajecie_bazy`. Kontekst to tylko połączenie, bo `kopia` czyta z niego bazę.
"""

from __future__ import annotations

import errno
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import AktualizujBaze, ZrobKopie
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.srodowisko import srodowisko_bez_operacji
from tests.atrapy.zajecie_bazy import wylaczna

WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
ID = "a" * 32


@pytest.fixture
def baza(tmp_path: Path) -> Path:
    plik = tmp_path / "eliczydlo.db"
    conn = sqlite3.connect(plik)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("CREATE TABLE t (x INTEGER)")
        conn.execute("INSERT INTO t (x) VALUES (1)")
        conn.commit()
    finally:
        conn.close()
    return plik


def _kontekst(conn: sqlite3.Connection) -> Kontekst:
    return cast(Kontekst, SimpleNamespace(conn=conn))


def test_kopia_przy_zajetej_bazie_odmawia_w_limicie(baza: Path) -> None:
    conn = otworz(baza)
    try:
        with wylaczna(baza), pytest.raises(Odmowa) as blad:
            usluga.kopia(_kontekst(conn), usluga.Kopia())

        assert blad.value.kod == "rdzen.kopia_nieudana"
        assert "zajęta" in blad.value.komunikat
        assert not conn.in_transaction
    finally:
        conn.close()


def test_kopia_przy_braku_miejsca_odmawia_z_jego_przyczyna(baza: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def bez_miejsca(*_: object, **__: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(usluga, "skopiuj_baze", bez_miejsca)
    conn = otworz(baza)
    try:
        with pytest.raises(Odmowa) as blad:
            usluga.kopia(_kontekst(conn), usluga.Kopia())
    finally:
        conn.close()

    assert blad.value.kod == "rdzen.kopia_nieudana"
    assert "na dysku zabrakło miejsca" in blad.value.komunikat


def _firma_z_configiem(tmp_path: Path) -> tuple[Srodowisko, Path]:
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    otworz(tmp_path / "eliczydlo.ksiegi.sqlite").close()
    return srodowisko_bez_operacji(tmp_path), config


def _zlecenie(klucz: str, dane: Any, config: Path) -> Zlecenie[Any, Any, Any, Any]:
    op = next(op for op in rdzen_operacje.OPERACJE_RDZENIA if op.klucz == klucz)
    return Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=dane, id_polecenia=ID)


def test_kopia_zrob_przy_wylacznej_bazie_odmawia_baza_zajeta(tmp_path: Path) -> None:
    # Sesja czyta migracje przed kopią, a zamek wyłączny blokuje ten odczyt, więc odmowa idzie z sesji
    sr, config = _firma_z_configiem(tmp_path)
    with wylaczna(tmp_path / "eliczydlo.ksiegi.sqlite"):
        wynik = wykonaj(sr, _zlecenie("rdzen.kopia_zrob", ZrobKopie(), config))

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "baza.zajeta"


def test_aktualizacja_przy_wylacznej_bazie_odmawia_baza_zajeta(tmp_path: Path) -> None:
    # Aktualizacja sprawdza migracje przed kopią, więc zajęta baza odmawia bez kopii i bez zmian
    sr, config = _firma_z_configiem(tmp_path)
    with wylaczna(tmp_path / "eliczydlo.ksiegi.sqlite"):
        wynik = wykonaj(sr, _zlecenie("rdzen.baza_aktualizuj", AktualizujBaze(), config))

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "baza.zajeta"
