"""Firma w stanie NOWA, czyli przeniesiona do nowych ksiąg, nie jest czytana starym programem.

Odczyt MCP, stan w zdalnym wykonawcy, kontrola świeżości i migracja z zrzutem nie idą przez `db.polacz`,
więc każda z nich musi odmówić sama. Bez tego testu usunięcie strażnika nie zaczerwieniłoby żadnego testu,
a serwer czytałby księgi, które nie są już aktualne.
"""

from __future__ import annotations

import io
import sqlite3
import uuid
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import sesja, wykonawca_zdalny
from eliczydlo.stan_firmy import sciezka_nowej
from tests.stare_fikstury import NIP_TESTOWY


def _baza_sqlite(sciezka: Path, *, wal: bool = False) -> None:
    # Prawdziwa baza, bo uzupełnienie znacznika otwiera starą bazę pod blokadą, a pusty plik jej nie wystarcza.
    polaczenie = sqlite3.connect(sciezka)
    if wal:
        polaczenie.execute("PRAGMA journal_mode = WAL")
    polaczenie.execute("CREATE TABLE t (x INTEGER)")
    polaczenie.close()


def _firma_w_nowych_ksiegach(tmp_path: Path) -> Konfiguracja:
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nip": NIP_TESTOWY},
            "sciezki": {"baza_danych": "eliczydlo.db"},
            "backup": {"zrzuty_katalog_lokalny": "kopie"},
        },
    )
    stara = cfg.sciezka("baza_danych")
    _baza_sqlite(stara, wal=True)
    # Nowy plik jest, a znacznika nie ma, więc stan to NOWA.
    _baza_sqlite(sciezka_nowej(stara))
    return cfg


def test_odczyt_mcp_odmawia_w_stanie_nowa(tmp_path: Path) -> None:
    cfg = _firma_w_nowych_ksiegach(tmp_path)

    with pytest.raises(BazaError) as blad:
        sesja.otworz_baze_do_odczytu(cfg)

    assert blad.value.kod == "przeniesienie.juz_przelaczona"


def test_stan_zdalny_odmawia_w_stanie_nowa(tmp_path: Path) -> None:
    cfg = _firma_w_nowych_ksiegach(tmp_path)
    zadanie = {"op": "stan", "podmiot": NIP_TESTOWY, "command_id": str(uuid.uuid4())}

    with pytest.raises(BazaError) as blad:
        wykonawca_zdalny._op_stan(wykonawca_zdalny._Wyjscie(io.BytesIO()), zadanie, cfg)

    assert blad.value.kod == "przeniesienie.juz_przelaczona"


def test_kontrola_swiezosci_odmawia_w_stanie_nowa(tmp_path: Path) -> None:
    cfg = _firma_w_nowych_ksiegach(tmp_path)

    with pytest.raises(BazaError) as blad:
        wykonawca_zdalny._sprawdz_swiezosc(cfg, str(uuid.uuid4()), "wersja-kopii")

    assert blad.value.kod == "przeniesienie.juz_przelaczona"


def test_migracja_z_zrzutem_odmawia_w_stanie_nowa_bez_zrzutu(tmp_path: Path) -> None:
    cfg = _firma_w_nowych_ksiegach(tmp_path)

    with pytest.raises(BazaError) as blad:
        sesja.migruj_z_zrzutem(cfg, zrodlo="test")

    assert blad.value.kod == "przeniesienie.juz_przelaczona"
    assert not (tmp_path / "kopie").exists()
