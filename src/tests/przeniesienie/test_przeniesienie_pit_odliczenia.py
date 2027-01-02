"""Przeniesienie odliczeń PIT z trzech starych tabel do `zeznanie_odliczenie`.

Stara baza powstaje z prawdziwej migracji 0218 w katalogu tymczasowym, z danymi fikcyjnymi. Wartości oczekiwane
są przepisane z opisu kroku N01-4-17, a nie wyliczone funkcjami z kodu.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.przeniesienie import opis
from eliczydlo.przeniesienie.cel import Cel
from eliczydlo.przeniesienie.moduly.pit import odliczenia
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

KORZEN = Path(eliczydlo.__file__).resolve().parent
MIGRACJA = KORZEN / "core" / "migrations" / "0218_zeznanie_pit36_ulgi.sql"
OPIS = KORZEN / "przeniesienie" / "opisy" / "pit.toml"
ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))


@pytest.fixture
def stara(tmp_path: Path) -> Path:
    kopia = tmp_path / "stara.sqlite"
    conn = sqlite3.connect(kopia)
    conn.executescript(MIGRACJA.read_text(encoding="utf-8"))
    # IKZE: jedna wpłata za 2026 r. z datą i kwotą w groszach.
    conn.execute(
        "INSERT INTO zeznanie_pit36_ikze_wplata (id, rok, data_wplaty, kwota_grosze, wpisano_ts) "
        "VALUES (1, 2026, '2026-03-15', 1695700, '2026-03-15T10:00:00.000Z')"
    )
    # Internet: wydatek 0 zł za 2026 r. zostaje wierszem z zerem, a 2025 r. ma 760 zł.
    conn.execute(
        "INSERT INTO zeznanie_pit36_internet (rok, rok_pierwszego_odliczenia, wydatki_grosze, wpisano_ts) "
        "VALUES (2026, 2026, 0, '2026-03-16T10:00:00.000Z')"
    )
    conn.execute(
        "INSERT INTO zeznanie_pit36_internet (rok, rok_pierwszego_odliczenia, wydatki_grosze, wpisano_ts) "
        "VALUES (2025, 2025, 76000, '2026-03-16T10:00:00.000Z')"
    )
    # Darowizny: krew 58,50 zł (0,45 l) i pożytku publicznego 1000 zł, obie z krajem.
    conn.execute(
        "INSERT INTO zeznanie_pit36_darowizna (id, rok, rodzaj, nazwa_obdarowanego, identyfikator, kraj, kwota_grosze, "
        "wpisano_ts) VALUES (1, 2026, 'krwiodawstwa', 'Bank Krwi Fikcyjny', '1234', 'PL', 5850, "
        "'2026-05-20T10:00:00.000Z')"
    )
    conn.execute(
        "INSERT INTO zeznanie_pit36_darowizna (id, rok, rodzaj, nazwa_obdarowanego, identyfikator, kraj, kwota_grosze, "
        "wpisano_ts) VALUES (2, 2026, 'pozytku', 'Fundacja Fikcyjna', '999', 'PL', 100000, "
        "'2026-05-20T11:00:00.000Z')"
    )
    conn.commit()
    conn.close()
    return kopia


def _przenies(tmp_path: Path, kopia: Path) -> sqlite3.Connection:
    nowa = tmp_path / "nowa.sqlite"
    conn = otworz(nowa)
    migruj(conn, teraz=ZEGAR.teraz())
    conn.execute("BEGIN IMMEDIATE")
    c = Cel(conn, (), ZEGAR)
    polaczenie = sqlite3.connect(f"{kopia.resolve().as_uri()}?mode=ro", uri=True)
    z = Zrodlo(polaczenie=polaczenie, konfiguracja={})
    odliczenia(z, c)
    z.polaczenie.close()
    conn.execute("COMMIT")
    return conn


def test_trzy_tabele_trafiaja_do_jednej_z_zachowaniem_rodzaju(stara: Path, tmp_path: Path) -> None:
    conn = _przenies(tmp_path, stara)
    wiersze = conn.execute(
        "SELECT rok, rodzaj, kwota_gr, litry, rodzaj_darowizny, rok_pierwszego, utworzono FROM zeznanie_odliczenie "
        "ORDER BY rodzaj, rok, kwota_gr"
    ).fetchall()
    assert wiersze == [
        (2026, "darowizna", 5850, "0.45", "krew", None, "2026-05-20T10:00:00.000Z"),
        (2026, "darowizna", 100000, None, "pozytek", None, "2026-05-20T11:00:00.000Z"),
        (2026, "ikze", 1695700, None, None, None, "2026-03-15T10:00:00.000Z"),
        (2025, "internet", 76000, None, None, 2025, "2026-03-16T10:00:00.000Z"),
        (2026, "internet", 0, None, None, 2026, "2026-03-16T10:00:00.000Z"),
    ]
    conn.close()


def test_kontrola_sumy_na_rok_i_rodzaj_zgadza_sie(stara: Path, tmp_path: Path) -> None:
    conn = _przenies(tmp_path, stara)
    stary = sqlite3.connect(stara)
    opis.zarejestruj(stary)
    try:
        kontrole = [k for k in wczytaj(OPIS).kontrole if k.nazwa.startswith("odliczenia")]
        assert len(kontrole) == 1
        (kontrola,) = kontrole
        (po_starym,) = stary.execute(kontrola.stary).fetchone()
        (po_nowym,) = conn.execute(kontrola.nowy).fetchone()
        # Wartości z przykładu: 2025 internet 760 zł, 2026 IKZE 16 957 zł, internet 0 zł, krew 58,50 zł, pożytek 1000 zł.
        oczekiwane = "2025:internet:76000;2026:ikze:1695700;2026:internet:0;2026:krew:5850;2026:pozytek:100000"
        assert po_starym == oczekiwane
        assert po_nowym == oczekiwane
    finally:
        stary.close()
        conn.close()


def test_odtworzenie_zwraca_stare_wiersze_bez_zmian(stara: Path, tmp_path: Path) -> None:
    conn = _przenies(tmp_path, stara)
    stary = sqlite3.connect(stara)
    try:
        for tabela in wczytaj(OPIS).tabele:
            if not tabela.stara.startswith("zeznanie_pit36_"):
                continue
            kolumny = [k for k in tabela.kolumny if k != "entity_id"]
            zapytanie = f"SELECT {', '.join(kolumny)} FROM {tabela.stara} ORDER BY 1, 2"
            oryginal = sorted(stary.execute(zapytanie).fetchall())
            odtworzone = sorted(conn.execute(tabela.odtworzenie).fetchall())
            assert odtworzone == oryginal, tabela.stara
    finally:
        stary.close()
        conn.close()
