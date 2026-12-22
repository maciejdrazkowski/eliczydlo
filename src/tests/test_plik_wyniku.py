"""Plik wynikowy z wpisem w dzienniku: skutek awarii zapisu i ponowienia.

Sprawdzamy stan bazy i dysku, a nie wywołania. Awarię zapisu pliku
symuluje atrapa `os.replace`, która zachowuje się jak cel otwarty w innym
programie (na Windows `os.replace` pada właśnie tak).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from eliczydlo.core import db, dziennik
from eliczydlo.core.plik_wyniku import PlikWynikuError, ponow_oczekujace, zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja

_BAJTY = b"<JPK>tresc</JPK>"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapisz(conn, cel: Path) -> int:
    return zapisz_wpis_z_plikiem(
        conn, operacja="test_zapis", encja="test_plik", sciezka=cel, bajty=_BAJTY
    )


def _oczekujace(conn) -> list[int]:
    return [r[0] for r in conn.execute("SELECT wpis_id FROM plik_oczekujacy ORDER BY id")]


def _cel_otwarty(*_argumenty, **_slowa):
    raise PermissionError("plik otwarty w innym programie")


def test_plik_powstaje_dopiero_po_zatwierdzeniu_wpisu(conn, tmp_path):
    cel = tmp_path / "jpk" / "JPK.xml"
    with transakcja(conn):
        _zapisz(conn, cel)
        assert not cel.exists(), "plik nie może powstać przed commitem wpisu"
    assert cel.read_bytes() == _BAJTY
    assert _oczekujace(conn) == []


def test_wycofanie_nie_zostawia_pliku_ani_wpisu(conn, tmp_path):
    cel = tmp_path / "JPK.xml"
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            _zapisz(conn, cel)
            raise RuntimeError("awaria po zapisaniu wpisu")
    assert not cel.exists()
    assert dziennik.wpisy(conn, encja="test_plik") == []
    assert _oczekujace(conn) == []


def test_awaria_zapisu_zostawia_wpis_i_bajty_do_ponowienia(conn, tmp_path, monkeypatch):
    cel = tmp_path / "JPK.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)

    with pytest.raises(PlikWynikuError) as blad:
        _zapisz(conn, cel)

    wpis_id = blad.value.wpis_id
    assert not cel.exists()
    wpisy = dziennik.wpisy(conn, encja="test_plik")
    assert [w["id"] for w in wpisy] == [wpis_id]
    plik = json.loads(wpisy[0]["dane_po"])["plik_wynikowy"]
    assert plik["sha256"] == hashlib.sha256(_BAJTY).hexdigest()
    assert plik["bajtow"] == len(_BAJTY)
    assert _oczekujace(conn) == [wpis_id]
    assert list(tmp_path.glob(".*.tmp")) == [], "plik tymczasowy zostaje po awarii"
    assert "NIE został zapisany" in str(blad.value)
    assert "plik ponow" in str(blad.value)


def test_ponowienie_zapisuje_plik_z_bazy_i_oprozni_kolejke(conn, tmp_path, monkeypatch):
    cel = tmp_path / "JPK.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)
    monkeypatch.undo()

    zapisane, bledy = ponow_oczekujace(conn)

    assert zapisane == [cel]
    assert bledy == []
    assert cel.read_bytes() == _BAJTY
    assert _oczekujace(conn) == []
    assert len(dziennik.wpisy(conn, encja="test_plik")) == 1, "ponowienie nie dopisuje wpisu"


def test_ponowienie_przy_dalszej_awarii_zostawia_wiersz(conn, tmp_path, monkeypatch):
    cel = tmp_path / "JPK.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)

    zapisane, bledy = ponow_oczekujace(conn)

    assert zapisane == []
    assert len(bledy) == 1
    assert _oczekujace(conn) != [], "wiersz z bajtami musi przetrwać kolejną awarię"


def test_nowszy_zapis_tej_samej_sciezki_kasuje_starszy_oczekujacy(conn, tmp_path, monkeypatch):
    """Ponowienie nie może przywrócić starej deklaracji na miejsce nowej."""
    cel = tmp_path / "JPK.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)
    monkeypatch.undo()

    zapisz_wpis_z_plikiem(conn, operacja="test", encja="test_plik", sciezka=cel, bajty=b"nowa tresc")
    assert ponow_oczekujace(conn) == ([], [])
    assert cel.read_bytes() == b"nowa tresc"
