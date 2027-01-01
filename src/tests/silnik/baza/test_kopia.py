"""Kopia ksiąg i odtworzenie nowej bazy na bazach tymczasowych, także z uszkodzoną kopią."""

import hashlib
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza.kopia import (
    Kopia,
    kopie,
    odtworz_kopie,
    ostatni_wpis,
    sprawdz_kopie,
    zrob_kopie,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import (
    StanFirmy,
    StanZnacznika,
    Znacznik,
    sciezka_nowej,
    stan_firmy,
    zapisz_znacznik,
)

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(staly=datetime(2027, 1, 2, 10, 0, tzinfo=WARSZAWA))
NUMERACJA = "faktury.numeracja_do_potwierdzenia"

SCHEMAT = """
CREATE TABLE ustawienie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, klucz TEXT NOT NULL, wartosc TEXT NOT NULL,
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE zapis (id INTEGER PRIMARY KEY AUTOINCREMENT, kwota_gr INTEGER NOT NULL) STRICT;
"""


def _baza_firmy(sciezka: Path) -> sqlite3.Connection:
    conn = otworz(sciezka)
    conn.executescript(SCHEMAT)
    conn.execute(
        "INSERT INTO ustawienie (klucz, wartosc, od, utworzono) "
        "VALUES (?, 'nie', '2026-12-01', '2026-12-01T00:00:00.000Z')",
        (NUMERACJA,),
    )
    conn.execute("INSERT INTO zapis (kwota_gr) VALUES (123000)")
    return conn


def _skroty_tabel(conn: sqlite3.Connection) -> dict[str, str]:
    nazwy: list[tuple[str]] = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name"
    ).fetchall()
    skroty: dict[str, str] = {}
    for (nazwa,) in nazwy:
        wiersze = conn.execute(f'SELECT * FROM "{nazwa}" ORDER BY rowid').fetchall()
        skroty[nazwa] = hashlib.sha256(repr(wiersze).encode("utf-8")).hexdigest()
    return skroty


def _numeracja(sciezka: Path) -> list[tuple[str, str, str | None]]:
    with closing(otworz(sciezka, tylko_odczyt=True)) as conn:
        wiersze: list[tuple[str, str, str | None]] = conn.execute(
            'SELECT wartosc, od, "do" FROM ustawienie WHERE klucz = ? ORDER BY od',
            (NUMERACJA,),
        ).fetchall()
    return wiersze


def _kopia_zywej_bazy(katalog: Path, zywa: Path) -> Path:
    """Kopia z osobnej, żywej bazy. Nowa baza tej firmy w tym czasie nie istnieje."""
    conn = _baza_firmy(zywa)
    try:
        return zrob_kopie(conn, katalog, ZEGAR)
    finally:
        conn.close()


@pytest.fixture
def firma(tmp_path: Path) -> Iterator[tuple[Path, Path, Path, Path]]:
    """Stara baza (jeszcze nieistniejąca), nowa baza, katalog kopii i żywa baza do kopiowania."""
    stara = tmp_path / "eliczydlo.db"
    yield stara, sciezka_nowej(stara), tmp_path / "kopie", tmp_path / "zywa.sqlite"


def test_kopia_ma_ten_sam_skrot_kazdej_tabeli(tmp_path: Path) -> None:
    conn = _baza_firmy(tmp_path / "zywa.sqlite")
    skroty = _skroty_tabel(conn)
    plik = zrob_kopie(conn, tmp_path / "kopie", ZEGAR)
    conn.close()

    with closing(otworz(plik, tylko_odczyt=True)) as kopia_conn:
        assert _skroty_tabel(kopia_conn) == skroty
    sprawdz_kopie(plik)


def test_dwie_kopie_tego_samego_dnia_maja_rozne_nazwy(tmp_path: Path) -> None:
    conn = _baza_firmy(tmp_path / "zywa.sqlite")
    katalog = tmp_path / "kopie"
    pierwsza = zrob_kopie(conn, katalog, ZEGAR)
    druga = zrob_kopie(conn, katalog, ZEGAR)
    conn.close()

    assert pierwsza != druga
    assert [k.plik for k in kopie(katalog)] == [pierwsza, druga]


def test_lista_kopii_pomija_obce_pliki_i_czyta_czas_z_nazwy(tmp_path: Path) -> None:
    katalog = tmp_path / "kopie"
    katalog.mkdir()
    (katalog / "notatka.txt").write_text("nie kopia", encoding="utf-8")
    (katalog / "ksiegi-kopia-zle.sqlite").write_bytes(b"x")
    conn = _baza_firmy(tmp_path / "zywa.sqlite")
    plik = zrob_kopie(conn, katalog, ZEGAR)
    conn.close()

    assert kopie(katalog) == (
        Kopia(
            nazwa=plik.name,
            plik=plik,
            utworzono=datetime(2027, 1, 2, 9, 0, tzinfo=UTC),
        ),
    )
    assert kopie(tmp_path / "brak") == ()


def test_sprawdz_odrzuca_plik_ktory_nie_jest_baza(tmp_path: Path) -> None:
    plik = tmp_path / "smiec.sqlite"
    plik.write_bytes(b"to nie jest baza SQLite" * 400)

    with pytest.raises(Odmowa) as blad:
        sprawdz_kopie(plik)
    assert blad.value.kod == "baza.kopia_uszkodzona"


def test_sprawdz_odrzuca_brakujacy_plik(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_kopie(tmp_path / "nie-ma.sqlite")
    assert blad.value.kod == "baza.kopia_uszkodzona"


def test_sprawdz_nie_zmienia_pliku(tmp_path: Path) -> None:
    conn = _baza_firmy(tmp_path / "zywa.sqlite")
    plik = zrob_kopie(conn, tmp_path / "kopie", ZEGAR)
    conn.close()
    przed = plik.read_bytes()

    sprawdz_kopie(plik)

    assert plik.read_bytes() == przed


def test_odtworzenie_po_utracie_nowej_bazy_ustawia_numeracje_od_dzis(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    przed = kopia.read_bytes()
    assert not nowa.exists()

    odtworz_kopie(stara, kopia, Zegar(staly=datetime(2027, 1, 5, 8, 0, tzinfo=WARSZAWA)))

    # Kopia miała "nie". Od dnia odtworzenia jest "tak", stare okno kończy się dzień wcześniej.
    assert _numeracja(nowa) == [
        ("nie", "2026-12-01", "2027-01-04"),
        ("tak", "2027-01-05", None),
    ]
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert not nowa.with_suffix(".robocza").exists()
    assert kopia.read_bytes() == przed
    with closing(otworz(nowa, tylko_odczyt=True)) as conn:
        assert conn.execute("SELECT kwota_gr FROM zapis").fetchall() == [(123000,)]


def test_odtworzenie_odsuwa_uszkodzona_nowa_baze_pod_nowa_nazwa(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    nowa.write_bytes(b"uszkodzona baza" * 300)
    uszkodzona_bajty = nowa.read_bytes()

    odtworz_kopie(stara, kopia, ZEGAR)

    odsuniete = list(nowa.parent.glob("eliczydlo.ksiegi-uszkodzona-*.sqlite"))
    assert len(odsuniete) == 1
    assert odsuniete[0].read_bytes() == uszkodzona_bajty
    sprawdz_kopie(nowa)
    assert _numeracja(nowa)[-1] == ("tak", "2027-01-02", None)


def test_odtworzenie_odmawia_przy_sprawnej_nowej_bazie(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    _baza_firmy(nowa).close()
    przed = nowa.read_bytes()

    with pytest.raises(Odmowa) as blad:
        odtworz_kopie(stara, kopia, ZEGAR)

    assert blad.value.kod == "baza.nowa_baza_sprawna"
    assert nowa.read_bytes() == przed
    assert not list(nowa.parent.glob("eliczydlo.ksiegi-uszkodzona-*.sqlite"))


@pytest.mark.parametrize("nowa_bajty", [None, b"smiec" * 500])
def test_uszkodzona_kopia_odrzucona_i_nic_nie_zmienia(
    firma: tuple[Path, Path, Path, Path], nowa_bajty: bytes | None
) -> None:
    stara, nowa, katalog, _zywa = firma
    katalog.mkdir()
    kopia = katalog / "ksiegi-kopia-2027-01-02T09-00-00-000000Z.sqlite"
    kopia.write_bytes(b"uszkodzona kopia" * 300)
    if nowa_bajty is not None:
        nowa.write_bytes(nowa_bajty)

    with pytest.raises(Odmowa) as blad:
        odtworz_kopie(stara, kopia, ZEGAR)

    assert blad.value.kod == "baza.kopia_uszkodzona"
    if nowa_bajty is None:
        assert not nowa.exists()
    else:
        assert nowa.read_bytes() == nowa_bajty
    assert not list(nowa.parent.glob("eliczydlo.ksiegi-uszkodzona-*.sqlite"))


def test_przerwanie_przed_zmiana_nazwy_zostawia_brak_nowej_bazy(
    firma: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    # Firma była już przełączona, więc stary plik zniknął, a znacznik wskazuje nową bazę.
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

    def przerwij(_zrodlo: str | os.PathLike[str], _cel: str | os.PathLike[str]) -> None:
        raise RuntimeError("przerwanie przed zmianą nazwy")

    monkeypatch.setattr(os, "replace", przerwij)
    with pytest.raises(RuntimeError):
        odtworz_kopie(stara, kopia, ZEGAR)

    assert not nowa.exists()
    assert not nowa.with_suffix(".robocza").exists()
    assert kopia.exists()
    assert stan_firmy(stara) is StanFirmy.ZAGUBIONA


def test_ostatni_wpis_to_najnowsze_utworzono_we_wszystkich_tabelach(tmp_path: Path) -> None:
    conn = _baza_firmy(tmp_path / "zywa.sqlite")
    conn.execute(
        "CREATE TABLE zdarzenie (id INTEGER PRIMARY KEY, utworzono TEXT NOT NULL) STRICT"
    )
    conn.execute(
        "INSERT INTO zdarzenie (utworzono) VALUES ('2027-01-01T08:15:00.000Z')"
    )
    conn.execute(
        "INSERT INTO zdarzenie (utworzono) VALUES ('2027-01-02T09:30:00.500Z')"
    )
    plik = zrob_kopie(conn, tmp_path / "kopie", ZEGAR)
    conn.close()

    assert ostatni_wpis(plik) == datetime(2027, 1, 2, 9, 30, 0, 500000, tzinfo=UTC)


def test_ostatni_wpis_brak_gdy_zadna_tabela_nie_ma_utworzono(tmp_path: Path) -> None:
    conn = otworz(tmp_path / "zywa.sqlite")
    conn.execute("CREATE TABLE zapis (id INTEGER PRIMARY KEY, kwota_gr INTEGER NOT NULL) STRICT")
    plik = zrob_kopie(conn, tmp_path / "kopie", ZEGAR)
    conn.close()

    assert ostatni_wpis(plik) is None
