"""Odmowa zagubionych ksiąg wskazuje katalog kopii z configu firmy, a nie stałą nazwę.

Kopia nowych ksiąg leży w katalogu z `[backup] zrzuty_katalog_lokalny`. Komunikat z inną nazwą wysyła
użytkownika po kopię tam, gdzie jej nie ma, i może zasugerować, że kopia przepadła.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core import db
from eliczydlo.core.backup import zrob_snapshot
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import sesja
from eliczydlo.stan_firmy import StanZnacznika, Znacznik, zapisz_znacznik
from tests.stare_fikstury import NIP_TESTOWY

KATALOG_WLASNY = "archiwum-ksiag"
KOD_ZAGUBIONA = "przeniesienie.zagubiona"


def _baza_sqlite(sciezka: Path) -> None:
    polaczenie = sqlite3.connect(sciezka)
    polaczenie.execute("CREATE TABLE t (x INTEGER)")
    polaczenie.close()


def _zagubiona(tmp_path: Path, backup: dict[str, str] | None) -> Konfiguracja:
    # Stara baza z przełączonym znacznikiem i bez nowego pliku to stan ZAGUBIONA.
    dane: dict[str, object] = {
        "firma": {"nip": NIP_TESTOWY},
        "sciezki": {"baza_danych": "eliczydlo.db"},
    }
    if backup is not None:
        dane["backup"] = backup
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)
    stara = cfg.sciezka("baza_danych")
    _baza_sqlite(stara)
    zapisz_znacznik(
        stara,
        Znacznik(
            stan=StanZnacznika.PRZELACZONO,
            czas=None,
            id_polecenia=None,
            stary_rozmiar=None,
            stary_zmieniono_ns=None,
            wal_rozmiar=None,
            wal_zmieniono_ns=None,
        ),
    )
    return cfg


def test_odmowa_zagubionej_podaje_katalog_kopii_z_configu(tmp_path: Path) -> None:
    cfg = _zagubiona(tmp_path, {"zrzuty_katalog_lokalny": KATALOG_WLASNY})

    with pytest.raises(BazaError) as blad:
        db.odmow_przy_przeniesieniu(cfg.sciezka("baza_danych"), cfg=cfg)

    assert blad.value.kod == KOD_ZAGUBIONA
    assert KATALOG_WLASNY in str(blad.value)
    assert "kopie-ksiag" not in str(blad.value)


def test_mcp_odczyt_podaje_katalog_kopii_z_configu(tmp_path: Path) -> None:
    cfg = _zagubiona(tmp_path, {"zrzuty_katalog_lokalny": KATALOG_WLASNY})

    with pytest.raises(BazaError) as blad:
        sesja.otworz_baze_do_odczytu(cfg)

    assert blad.value.kod == KOD_ZAGUBIONA
    assert KATALOG_WLASNY in str(blad.value)
    assert "kopie-ksiag" not in str(blad.value)


def test_zrzut_zagubionej_podaje_katalog_kopii_z_configu_i_nie_tworzy_katalogu(tmp_path: Path) -> None:
    cfg = _zagubiona(tmp_path, {"zrzuty_katalog_lokalny": KATALOG_WLASNY})

    with pytest.raises(BazaError) as blad:
        zrob_snapshot(cfg)

    assert blad.value.kod == KOD_ZAGUBIONA
    assert KATALOG_WLASNY in str(blad.value)
    assert not (tmp_path / KATALOG_WLASNY).exists()


def test_polacz_bez_configu_wskazuje_klucz_zamiast_nazwy_katalogu(tmp_path: Path) -> None:
    # `polacz` zna tylko ścieżkę bazy, więc nazwy katalogu nie zgaduje, tylko wskazuje klucz.
    cfg = _zagubiona(tmp_path, {"zrzuty_katalog_lokalny": KATALOG_WLASNY})

    with pytest.raises(BazaError) as blad:
        db.polacz(cfg.sciezka("baza_danych"))

    assert blad.value.kod == KOD_ZAGUBIONA
    assert "[backup] zrzuty_katalog_lokalny" in str(blad.value)
    assert KATALOG_WLASNY not in str(blad.value)
    assert "kopie-ksiag" not in str(blad.value)


def test_brak_klucza_katalogu_wskazuje_klucz_zamiast_zgadywania(tmp_path: Path) -> None:
    cfg = _zagubiona(tmp_path, None)

    with pytest.raises(BazaError) as blad:
        db.odmow_przy_przeniesieniu(cfg.sciezka("baza_danych"), cfg=cfg)

    assert blad.value.kod == KOD_ZAGUBIONA
    assert "[backup] zrzuty_katalog_lokalny" in str(blad.value)
    assert "kopie-ksiag" not in str(blad.value)
