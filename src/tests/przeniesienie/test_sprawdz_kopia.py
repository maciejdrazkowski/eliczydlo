"""Sprawdzenie przeniesienia przy zajętej bazie i przy braku miejsca: odmowa, stara baza bez zmian, bez śladu pracy.

Świat jest minimalny i fikcyjny: sama stara baza i config. Zajęcie bazy robi osobny proces z `tests.atrapy.zajecie_bazy`.
Budowa nowego pliku to jedyny krok, który trzeba podmienić, żeby wywołać brak miejsca w tym miejscu.
"""

from __future__ import annotations

import errno
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Never, cast

import pytest

from eliczydlo.przeniesienie import przelaczenie
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.zajecie_bazy import wylaczna

ZEGAR = Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc))


@pytest.fixture
def firma(tmp_path: Path) -> Path:
    (tmp_path / "config.toml").write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    conn = sqlite3.connect(tmp_path / "eliczydlo.db", isolation_level=None)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT)")
    conn.execute("INSERT INTO kontrahent (nazwa) VALUES ('Kontrahent Próbny')")
    conn.close()
    return tmp_path


def _kontekst(katalog: Path) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog,
        config=katalog / "config.toml",
        zegar=ZEGAR,
        przepisy=cast(Przepisy, object()),
        wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.CLI),
        id_polecenia="polecenie-1",
        potwierdzony_podglad=None,
    )


def _brak_sladu_pracy(katalog: Path) -> bool:
    katalog_pracy = katalog / "przeniesienie"
    return not any(
        (katalog_pracy / nazwa).exists() for nazwa in ("sprawdzenie", "raport.json", "raport.json.tmp")
    )


def test_sprawdz_przy_zajetej_bazie_odmawia_bez_zmian_starej(firma: Path) -> None:
    stara = firma / "eliczydlo.db"
    przed = stara.read_bytes()

    with wylaczna(stara), pytest.raises(Odmowa) as blad:
        przelaczenie.sprawdz(_kontekst(firma), ())

    assert blad.value.kod == "przeniesienie.baza_w_uzyciu"
    assert "Zamknij stary program" in blad.value.co_dalej
    # Bajty czytamy dopiero po zwolnieniu blokady, bo na Windows zajęte zakresy nie czytają się z zewnątrz.
    assert stara.read_bytes() == przed
    assert _brak_sladu_pracy(firma)


def _zbuduj_bez_miejsca(*_: object, **__: object) -> Never:
    raise OSError(errno.ENOSPC, "No space left on device")


def _zbuduj_pelny_sqlite(
    kopia: Path,
    config: Path,
    nowa: Path,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
    *,
    czesciowo: bool,
) -> Raport:
    # Prawdziwy SQLITE_FULL: limit stron sprawia, że SQLite sam odmawia zapisu, bez podstawiania błędu.
    conn = sqlite3.connect(nowa, isolation_level=None)
    try:
        conn.execute("PRAGMA max_page_count = 2")
        conn.execute("CREATE TABLE x (v TEXT)")
        for _ in range(400):
            conn.execute("INSERT INTO x VALUES (?)", ("y" * 1000,))
    finally:
        conn.close()
    raise AssertionError("limit stron nie zgłosił pełnego dysku")


def test_sprawdz_brak_miejsca_z_enospc_daje_odmowe_i_sprząta(firma: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara = firma / "eliczydlo.db"
    przed = stara.read_bytes()
    monkeypatch.setattr(przelaczenie, "zbuduj", _zbuduj_bez_miejsca)

    with pytest.raises(Odmowa) as blad:
        przelaczenie.sprawdz(_kontekst(firma), ())

    assert blad.value.kod == "przeniesienie.brak_miejsca"
    assert isinstance(blad.value.__cause__, OSError)
    assert stara.read_bytes() == przed
    assert _brak_sladu_pracy(firma)


def test_sprawdz_brak_miejsca_z_sqlite_full_daje_odmowe_i_sprząta(firma: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara = firma / "eliczydlo.db"
    przed = stara.read_bytes()
    monkeypatch.setattr(przelaczenie, "zbuduj", _zbuduj_pelny_sqlite)

    with pytest.raises(Odmowa) as blad:
        przelaczenie.sprawdz(_kontekst(firma), ())

    assert blad.value.kod == "przeniesienie.brak_miejsca"
    assert isinstance(blad.value.__cause__, sqlite3.OperationalError)
    assert stara.read_bytes() == przed
    assert _brak_sladu_pracy(firma)
