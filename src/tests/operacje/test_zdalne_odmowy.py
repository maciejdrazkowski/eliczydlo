"""Odmowy zdalnego dostępu, które zależą od użytkownika albo konfiguracji: koperta z kodem, bez śladu stosu.

Firma jest fikcyjna, baza prawdziwa, w katalogu tymczasowym. Połączenia ssh nie ma: `obsluz` działa w tym procesie.
"""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.operacje import zdalne
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import KOD_BRAK_BAZY, Srodowisko, baza_firmy
from eliczydlo.operacje.zdalne import ZakresZdalny
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

ID = "a" * 32
CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)


def _srodowisko(tmp_path: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=(rdzen_operacje,)),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: None,
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def _config(tmp_path: Path) -> Path:
    plik = tmp_path / "firma" / "config.toml"
    plik.parent.mkdir(parents=True)
    plik.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return plik


def _zdalnie(sr: Srodowisko, config: Path, *, osoba: str = "Test", zadanie: dict[str, object] | None = None) -> tuple[int, dict[str, object], bytes]:
    linia = json.dumps(zadanie if zadanie is not None else {"wersja": 1, "operacja": "rdzen.kopia", "id_polecenia": ID})
    wyjscie = io.BytesIO()
    kod = zdalne.obsluz(
        io.BytesIO(linia.encode("utf-8") + b"\n"),
        wyjscie,
        config=config,
        zakres=ZakresZdalny.PELNY,
        osoba=osoba,
        sr=sr,
    )
    linia_wyjscia, _, reszta = wyjscie.getvalue().partition(b"\n")
    return kod, json.loads(linia_wyjscia), reszta


def _odmowa(koperta: dict[str, object]) -> dict[str, object]:
    odmowy = koperta["odmowa"]
    assert isinstance(odmowy, list) and odmowy
    pierwsza = odmowy[0]
    assert isinstance(pierwsza, dict)
    return pierwsza


def test_pusty_wlasciciel_to_odmowa_przed_czytaniem_i_bez_bazy(tmp_path: Path) -> None:
    config = _config(tmp_path)
    kod, koperta, _ = _zdalnie(_srodowisko(tmp_path), config, osoba="   ")
    odmowa = _odmowa(koperta)
    assert kod == 2
    assert odmowa["kod"] == zdalne.KOD_BRAK_WLASCICIELA
    assert odmowa["pole"] == "osoba"
    assert "właściciel" in str(odmowa["komunikat"])
    assert not (tmp_path / "firma" / "eliczydlo.ksiegi.sqlite").exists()


def test_firma_bez_pliku_bazy_daje_odmowe_zamiast_wyjatku_sqlite(tmp_path: Path) -> None:
    config = _config(tmp_path)
    kod, koperta, _ = _zdalnie(_srodowisko(tmp_path), config)
    odmowa = _odmowa(koperta)
    assert kod == 1
    assert odmowa["kod"] == KOD_BRAK_BAZY
    assert koperta["stan"] == "odmowa"
    assert "baz" in str(odmowa["komunikat"]).lower()
    assert str(odmowa["co_dalej"]).strip()
    # Odmowa nie zakłada bazy, więc zdalny odczyt nie tworzy pustego pliku
    assert not (tmp_path / "firma" / "eliczydlo.ksiegi.sqlite").exists()


def test_brak_configu_jest_odmowa_w_kopercie(tmp_path: Path) -> None:
    config = tmp_path / "brak" / "config.toml"
    kod, koperta, _ = _zdalnie(_srodowisko(tmp_path), config)
    assert kod == 1
    assert _odmowa(koperta)["kod"] == "operacje.brak_configu"
    assert not (tmp_path / "brak").exists()


def test_zly_json_w_dane_to_odmowa_w_kopercie(tmp_path: Path) -> None:
    config = _config(tmp_path)
    # Baza musi istnieć, bo bez niej odmowa `operacje.brak_bazy` wyprzedza czytanie `dane`
    conn = otworz(baza_firmy(config))
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    zadanie = {"wersja": 1, "operacja": "rdzen.kopia", "id_polecenia": ID, "dane": "{zle"}
    kod, koperta, _ = _zdalnie(_srodowisko(tmp_path), config, zadanie=zadanie)
    assert kod == 1
    assert _odmowa(koperta)["kod"] == "operacje.zly_json"


def test_nie_json_na_wejsciu_to_odmowa_skladni(tmp_path: Path) -> None:
    config = _config(tmp_path)
    wyjscie = io.BytesIO()
    kod = zdalne.obsluz(io.BytesIO(b'{"wersja": 1,\n'), wyjscie, config=config, zakres=ZakresZdalny.PELNY, osoba="Test", sr=_srodowisko(tmp_path))
    koperta = json.loads(wyjscie.getvalue().partition(b"\n")[0])
    assert kod == 2
    assert _odmowa(koperta)["kod"] == "zdalne.zla_skladnia"
