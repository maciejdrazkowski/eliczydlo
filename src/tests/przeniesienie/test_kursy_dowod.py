"""Kursy walut z modułu rdzen: dowód przez prawdziwe migracje, prawdziwy opis i prawdziwe ładowanie kursów.

Nowa baza powstaje z migracji, więc trigger `trg_kurs_waluty_czynny` działa tak jak w programie.
Stara baza ma tylko tabele kursów. Dane są fikcyjne, a wartości oczekiwane wpisane ręcznie.

Gałąź sprawy rdzen.kurs_roznica jest obroną przed danymi spoza schematu: testy z dwoma kursami tego samego roku
łamią UNIQUE (rok) starej tabeli maly_podatnik_kurs, więc opisują tę gałąź, a nie dane, które program dostaje.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import eliczydlo.przeniesienie.moduly.rdzen as rdzen_modul
from eliczydlo.przeniesienie.cel import Cel, WyborSprawy
from eliczydlo.przeniesienie.dowod import DowodTabeli, dowod
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik import baza
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
OPIS_RDZEN = Path(rdzen_modul.__file__).resolve().parents[1] / "opisy" / "rdzen.toml"
KURSY = frozenset(("kurs_ebc_waluty", "kurs_euro_sme", "maly_podatnik_kurs", "oss_kurs_ebc"))

STARA_SCHEMAT = """
CREATE TABLE kurs_ebc_waluty (rok INTEGER, waluta TEXT, kurs TEXT, dzien_kursu TEXT, zrodlo TEXT, entity_id TEXT);
CREATE TABLE kurs_euro_sme (rok INTEGER, kurs TEXT, dzien_kursu TEXT, zrodlo TEXT, entity_id TEXT);
CREATE TABLE maly_podatnik_kurs (
  id INTEGER PRIMARY KEY, rok INTEGER, dzien_kursu TEXT, kurs TEXT, tabela TEXT, data_publikacji TEXT,
  wpisano_ts TEXT NOT NULL DEFAULT '2026-04-01T08:00:00.000Z', entity_id TEXT);
CREATE TABLE oss_kurs_ebc (dzien TEXT, kurs_pln TEXT, zrodlo TEXT, entity_id TEXT);
"""

EBC_SEK_2026 = (
    "INSERT INTO kurs_ebc_waluty (rok, waluta, kurs, dzien_kursu, zrodlo) "
    "VALUES (2026, 'SEK', '11.2345', '2026-01-05', 'EBC')"
)


def _stara(tmp_path: Path, *wstawienia: str) -> Path:
    plik = tmp_path / "stara.sqlite"
    with closing(sqlite3.connect(plik)) as conn:
        conn.executescript(STARA_SCHEMAT)
        for sql in wstawienia:
            conn.execute(sql)
        conn.commit()
    return plik


def _nowa(tmp_path: Path) -> Path:
    plik = tmp_path / "nowa.sqlite"
    with closing(baza.otworz(plik)) as conn:
        baza.migruj(conn, teraz=ZEGAR.teraz())
    return plik


def _zaladuj(stara: Path, nowa: Path, wybory: tuple[WyborSprawy, ...] = ()) -> Cel:
    with closing(sqlite3.connect(stara)) as kopia, closing(baza.otworz(nowa)) as conn:
        cel = Cel(conn, wybory, ZEGAR)
        conn.execute("BEGIN IMMEDIATE")
        rdzen_modul._kursy(Zrodlo(polaczenie=kopia, konfiguracja={}), cel)
        conn.execute("COMMIT")
    return cel


def _sprawdz(stara: Path, nowa: Path, cel: Cel) -> tuple[DowodTabeli, ...]:
    opis = wczytaj(OPIS_RDZEN)
    kursy = replace(opis, tabele=tuple(t for t in opis.tabele if t.stara in KURSY), kontrole=())
    return dowod(stara, nowa, (kursy,), przyjete=cel.przyjete)


def _zgodny(wyniki: tuple[DowodTabeli, ...]) -> bool:
    return all(t.zgodna for t in wyniki)


def _wiersze(nowa: Path, sql: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(nowa)) as conn:
        return [tuple(w) for w in conn.execute(sql).fetchall()]


MALY_4_2500 = "INSERT INTO maly_podatnik_kurs (id, rok, dzien_kursu, kurs) VALUES (1, 2026, '2026-03-31', '4.2500')"
MALY_4_2501 = "INSERT INTO maly_podatnik_kurs (id, rok, dzien_kursu, kurs) VALUES (2, 2026, '2026-03-31', '4.2501')"


def test_dwa_rozne_kursy_jednego_dnia_i_wybor_daja_zgodnosc(tmp_path: Path) -> None:
    stara = _stara(tmp_path, MALY_4_2500, MALY_4_2501)
    nowa = _nowa(tmp_path)

    pytanie = _zaladuj(stara, nowa)

    (sprawa,) = pytanie.sprawy
    assert sprawa.kod == "rdzen.kurs_roznica"
    assert sprawa.wybory == ("2026-03-31 4.2500", "2026-03-31 4.2501")

    wybor = WyborSprawy(sprawa=sprawa.sprawa, wybor="2026-03-31 4.2501", powod="Kurs z komunikatu NBP")
    cel = _zaladuj(stara, nowa, (wybor,))

    assert cel.sprawy == ()
    assert _wiersze(nowa, "SELECT data_kursu, kurs FROM kurs_waluty") == [("2026-03-31", "4.2501")]
    assert _zgodny(_sprawdz(stara, nowa, cel))


def test_bez_wyboru_zostaje_sprawa_i_dowod_nie_jest_zgodny(tmp_path: Path) -> None:
    stara = _stara(tmp_path, MALY_4_2500, MALY_4_2501)
    nowa = _nowa(tmp_path)

    cel = _zaladuj(stara, nowa)

    assert [s.kod for s in cel.sprawy] == ["rdzen.kurs_roznica"]
    assert _wiersze(nowa, "SELECT COUNT(*) FROM kurs_waluty") == [(0,)]
    assert not _zgodny(_sprawdz(stara, nowa, cel))


def test_kurs_zmieniony_w_nowej_bazie_daje_zgodny_false(tmp_path: Path) -> None:
    stara = _stara(tmp_path, EBC_SEK_2026)
    nowa = _nowa(tmp_path)
    cel = _zaladuj(stara, nowa)
    assert _zgodny(_sprawdz(stara, nowa, cel))

    with closing(sqlite3.connect(nowa)) as conn:
        # Zmiana kursu jest tym, co dowód ma wykryć, więc trigger blokujący zmianę wyłączamy tylko tutaj.
        conn.execute("DROP TRIGGER trg_kurs_waluty_zmiana")
        conn.execute("UPDATE kurs_waluty SET kurs = '11.9999'")
        conn.commit()

    assert not _zgodny(_sprawdz(stara, nowa, cel))


def test_4_25_i_4_2500_w_tym_samym_dniu_bez_pytania_sa_zgodne(tmp_path: Path) -> None:
    stara = _stara(
        tmp_path,
        "INSERT INTO maly_podatnik_kurs (id, rok, dzien_kursu, kurs) VALUES (1, 2026, '2026-03-31', '4.25')",
        "INSERT INTO maly_podatnik_kurs (id, rok, dzien_kursu, kurs) VALUES (2, 2026, '2026-03-31', '4.2500')",
    )
    nowa = _nowa(tmp_path)

    cel = _zaladuj(stara, nowa)

    assert cel.sprawy == ()
    assert _wiersze(nowa, "SELECT COUNT(*) FROM kurs_waluty") == [(1,)]
    assert _zgodny(_sprawdz(stara, nowa, cel))


def test_ten_sam_dzien_w_dwoch_latach_to_dwa_wiersze(tmp_path: Path) -> None:
    stara = _stara(
        tmp_path,
        "INSERT INTO kurs_ebc_waluty (rok, waluta, kurs, dzien_kursu, zrodlo) "
        "VALUES (2025, 'SEK', '11.1000', '2025-03-31', 'EBC')",
        "INSERT INTO kurs_ebc_waluty (rok, waluta, kurs, dzien_kursu, zrodlo) "
        "VALUES (2026, 'SEK', '11.2000', '2026-03-31', 'EBC')",
    )
    nowa = _nowa(tmp_path)

    cel = _zaladuj(stara, nowa)

    assert cel.sprawy == ()
    assert _wiersze(nowa, "SELECT na, data_kursu FROM kurs_waluty ORDER BY na") == [
        ("2025", "2025-03-31"),
        ("2026", "2026-03-31"),
    ]
    assert _zgodny(_sprawdz(stara, nowa, cel))


def test_odrzucony_wiersz_z_innym_dniem_zostaje_przyjety(tmp_path: Path) -> None:
    stara = _stara(
        tmp_path,
        MALY_4_2500,
        "INSERT INTO maly_podatnik_kurs (id, rok, dzien_kursu, kurs) VALUES (2, 2026, '2026-03-30', '4.2501')",
    )
    nowa = _nowa(tmp_path)
    (sprawa,) = _zaladuj(stara, nowa).sprawy
    wybor = WyborSprawy(sprawa=sprawa.sprawa, wybor="2026-03-30 4.2501", powod="Dzień z komunikatu NBP")

    cel = _zaladuj(stara, nowa, (wybor,))

    assert cel.sprawy == ()
    assert _wiersze(nowa, "SELECT data_kursu, kurs FROM kurs_waluty") == [("2026-03-30", "4.2501")]
    assert _zgodny(_sprawdz(stara, nowa, cel))


MALY_NBP = "INSERT INTO maly_podatnik_kurs (id, rok, dzien_kursu, kurs, tabela, data_publikacji) VALUES (1, 2026, '2026-03-31', '4.2500', 'NBP', '2026-03-31')"
MALY_EBC_4_2501 = "INSERT INTO maly_podatnik_kurs (id, rok, dzien_kursu, kurs, tabela, data_publikacji) VALUES (2, 2026, '2026-03-31', '4.2501', 'EBC', '2026-03-31')"
MALY_EBC_4_2500 = "INSERT INTO maly_podatnik_kurs (id, rok, dzien_kursu, kurs, tabela, data_publikacji) VALUES (2, 2026, '2026-03-31', '4.2500', 'EBC', '2026-03-31')"


def test_odrzucony_wiersz_z_innym_kursem_i_opisem_zostaje_przyjety(tmp_path: Path) -> None:
    stara = _stara(tmp_path, MALY_NBP, MALY_EBC_4_2501)
    nowa = _nowa(tmp_path)
    (sprawa,) = _zaladuj(stara, nowa).sprawy
    wybor = next(o for o in sprawa.wybory if "tabela EBC" in o)

    cel = _zaladuj(stara, nowa, (WyborSprawy(sprawa=sprawa.sprawa, wybor=wybor, powod="Kurs z EBC"),))

    assert cel.sprawy == ()
    assert sorted((p.z.stare_id, p.kolumna) for p in cel.przyjete) == [("1", "kurs"), ("1", "tabela")]
    assert _wiersze(nowa, "SELECT tabela, kurs FROM kurs_waluty") == [("EBC", "4.2501")]
    assert _zgodny(_sprawdz(stara, nowa, cel))


def test_ten_sam_dzien_i_kurs_a_inny_opis_to_sprawa_i_przyjeta_roznica_opisu(tmp_path: Path) -> None:
    stara = _stara(tmp_path, MALY_NBP, MALY_EBC_4_2500)
    nowa = _nowa(tmp_path)
    pytanie = _zaladuj(stara, nowa)
    (sprawa,) = pytanie.sprawy
    assert len(sprawa.wybory) == 2
    wybor = next(o for o in sprawa.wybory if "tabela EBC" in o)

    cel = _zaladuj(stara, nowa, (WyborSprawy(sprawa=sprawa.sprawa, wybor=wybor, powod="Źródło z EBC"),))

    assert cel.sprawy == ()
    assert [(p.z.stare_id, p.kolumna) for p in cel.przyjete] == [("1", "tabela")]
    assert _wiersze(nowa, "SELECT tabela, kurs FROM kurs_waluty") == [("EBC", "4.2500")]
    assert _zgodny(_sprawdz(stara, nowa, cel))
