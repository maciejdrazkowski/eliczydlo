"""Kopia ksiąg i odtworzenie nowej bazy na bazach tymczasowych, także z uszkodzoną kopią."""

import errno
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import eliczydlo.silnik.baza.kopia as kopia_modul
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, otworz_sprawdzona
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza.kopia import (
    KATALOG_KOPII,
    POWOD_WIERSZA_Z_KOPII,
    ROBOCZA_NOWEJ,
    Kopia,
    katalog_kopii_firmy,
    kopie,
    odtworz_kopie,
    ostatni_wpis,
    sprawdz_kopie,
    sprawdz_odtworzenie,
    zrob_kopie,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import Porty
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
CREATE TABLE wykonanie_operacji (
  id INTEGER PRIMARY KEY AUTOINCREMENT, id_polecenia TEXT NOT NULL, operacja TEXT NOT NULL,
  stan TEXT NOT NULL, zakonczono TEXT) STRICT;
CREATE TABLE dziennik_zdarzen (
  id INTEGER PRIMARY KEY AUTOINCREMENT, czas TEXT NOT NULL, id_polecenia TEXT NOT NULL,
  operacja TEXT NOT NULL, tabela TEXT NOT NULL, wiersz_id INTEGER, przed_json TEXT, po_json TEXT,
  osoba TEXT, wejscie TEXT NOT NULL, powod TEXT, utworzono TEXT NOT NULL) STRICT;
"""

# Polecenie, które wywołało odtworzenie. Dziennik dostaje je przy wierszach zamykanych z kopii.
KONTEKST = {"id_polecenia": "f" * 32, "osoba": "test", "wejscie": "CLI"}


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


def test_sprawdz_odrzuca_brakujacy_plik_bez_mowienia_o_uszkodzeniu(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_kopie(tmp_path / "nie-ma.sqlite")
    assert blad.value.kod == "baza.kopia_nieczytelna"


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

    odtworz_kopie(stara, kopia, Zegar(staly=datetime(2027, 1, 5, 8, 0, tzinfo=WARSZAWA)), **KONTEKST)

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

    odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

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
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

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
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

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
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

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


def test_katalog_kopii_bez_klucza_to_kopie_ksiag_obok_configu(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")

    assert katalog_kopii_firmy(config) == tmp_path / KATALOG_KOPII


def test_katalog_kopii_z_configu_liczy_sie_wobec_configu(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[backup]\nzrzuty_katalog_lokalny = "archiwum"\n', encoding="utf-8")

    assert katalog_kopii_firmy(config) == tmp_path / "archiwum"


@pytest.mark.parametrize(
    "tresc",
    ['[backup]\nzrzuty_katalog_lokalny = ""\n', "[backup]\nzrzuty_katalog_lokalny = 7\n", 'backup = "tekst"\n'],
)
def test_katalog_kopii_zly_wpis_to_odmowa(tmp_path: Path, tresc: str) -> None:
    config = tmp_path / "config.toml"
    config.write_text(tresc, encoding="utf-8")

    with pytest.raises(Odmowa) as blad:
        katalog_kopii_firmy(config)

    assert blad.value.kod == "baza.katalog_kopii_zly"


def test_odtworzenie_zamyka_wiersz_w_toku_z_kopii_jako_blad(firma: tuple[Path, Path, Path, Path]) -> None:
    stara, nowa, katalog, zywa = firma
    conn = _baza_firmy(zywa)
    conn.execute(
        "INSERT INTO wykonanie_operacji (id_polecenia, operacja, stan) VALUES (?, 'rdzen.kopia_wyslij', 'w_toku')",
        ("a" * 32,),
    )
    conn.execute(
        "INSERT INTO wykonanie_operacji (id_polecenia, operacja, stan, zakonczono) "
        "VALUES (?, 'rdzen.kopia_zrob', 'wykonane', '2027-01-02T09:00:00.000Z')",
        ("b" * 32,),
    )
    kopia = zrob_kopie(conn, katalog, ZEGAR)
    conn.close()
    przed = kopia.read_bytes()

    odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    # Wiersz w toku nie zostaje w toku, bo kolejka wykonałaby go ponownie i wysłała kopię jeszcze raz.
    with closing(otworz(nowa, tylko_odczyt=True)) as baza:
        wiersze = baza.execute(
            "SELECT id_polecenia, stan, zakonczono IS NOT NULL FROM wykonanie_operacji ORDER BY id"
        ).fetchall()
        dziennik = baza.execute(
            "SELECT id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, osoba, wejscie, powod "
            "FROM dziennik_zdarzen"
        ).fetchall()
    assert wiersze == [("a" * 32, "blad", 1), ("b" * 32, "wykonane", 1)]
    assert len(dziennik) == 1
    id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, osoba, wejscie, powod = dziennik[0]
    assert (id_polecenia, operacja, tabela, wiersz_id) == ("f" * 32, "przeniesienie.odtworz_kopie", "wykonanie_operacji", 1)
    assert (json.loads(przed_json), json.loads(po_json)) == ("w_toku", "blad")
    assert (osoba, wejscie) == ("test", "CLI")
    assert powod == f"Wiersz rdzen.kopia_wyslij ({'a' * 32}) był w toku w chwili kopii. {POWOD_WIERSZA_Z_KOPII}"
    # Kopia na dysku zostaje taka, jaka była.
    assert kopia.read_bytes() == przed


def _kwoty(sciezka: Path) -> list[tuple[int]]:
    with closing(otworz(sciezka, tylko_odczyt=True)) as conn:
        return conn.execute("SELECT kwota_gr FROM zapis ORDER BY id").fetchall()


def _zawartosc(katalog: Path) -> dict[str, bytes]:
    return {p.relative_to(katalog).as_posix(): p.read_bytes() for p in katalog.rglob("*") if p.is_file()}


def _znacznik_stanu(stan: StanZnacznika) -> Znacznik:
    return Znacznik(
        stan=stan,
        czas=None,
        id_polecenia=None,
        stary_rozmiar=None,
        stary_zmieniono_ns=None,
        wal_rozmiar=None,
        wal_zmieniono_ns=None,
    )


def _przerwany_zapis(zrodlo: Path, cel: Path) -> None:
    """Zostawia w `cel` bazę i dziennik jak po przerwanym zapisie: transakcja otwarta, strony zrzucone na dysk.

    Mała pamięć podręczna wymusza zrzut brudnych stron w trakcie transakcji. Dziennik dostaje wtedy
    oryginalne strony, a baza zawiera zmiany, których nikt nie zatwierdził. Pliki kopiuje się przed wycofaniem,
    a źródło wraca do stanu sprzed zapisu.
    """
    dziennik = zrodlo.with_name(zrodlo.name + "-journal")
    conn = otworz(zrodlo)
    try:
        conn.execute("PRAGMA cache_size = 10")
        conn.execute("BEGIN IMMEDIATE")
        for kwota in range(20000):
            conn.execute("INSERT INTO zapis (kwota_gr) VALUES (?)", (kwota,))
        # Sam nagłówek dziennika ma 512 bajtów. Większy plik znaczy, że strony już trafiły do dziennika.
        assert dziennik.stat().st_size > 512
        shutil.copyfile(zrodlo, cel)
        shutil.copyfile(dziennik, cel.with_name(cel.name + "-journal"))
        conn.execute("ROLLBACK")
    finally:
        conn.close()


def test_goracy_dziennik_nowej_bazy_daje_nowa_baza_sprawna_i_zachowuje_zatwierdzony_wpis(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    _przerwany_zapis(zywa, nowa)
    dziennik = nowa.with_name(nowa.name + "-journal")
    assert dziennik.exists()
    przed = _zawartosc(nowa.parent)

    with pytest.raises(Odmowa) as blad:
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert blad.value.kod == "baza.nowa_baza_sprawna"
    # Odmowa nic nie zmienia. Dziennik cofa się dopiero przy najbliższym otwarciu bazy, a wtedy wraca zatwierdzony stan.
    assert _zawartosc(nowa.parent) == przed
    with closing(otworz(nowa)) as conn:
        assert conn.execute("SELECT kwota_gr FROM zapis ORDER BY id").fetchall() == [(123000,)]
    assert not dziennik.exists()


def test_podglad_nie_rusza_uszkodzonej_bazy_z_dziennikiem(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    # Podgląd woła to samo sprawdzenie co odtworzenie. Dziennik uszkodzonej bazy ma zostać bajt w bajt.
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    for koncowka in ("", "-journal", "-wal", "-shm"):
        nowa.with_name(nowa.name + koncowka).write_bytes(b"uszkodzona " * 200 + koncowka.encode())
    przed = _zawartosc(nowa.parent)

    sprawdz_odtworzenie(stara, kopia)

    assert _zawartosc(nowa.parent) == przed


def test_podglad_nie_cofa_sprawnej_bazy_z_goracym_dziennikiem(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    # Odmowa z podglądu nie zmienia plików. Cofnięcie zostaje dopiero dla prawdziwego odtworzenia.
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    _przerwany_zapis(zywa, nowa)
    dziennik = nowa.with_name(nowa.name + "-journal")
    przed = _zawartosc(nowa.parent)

    with pytest.raises(Odmowa) as blad:
        sprawdz_odtworzenie(stara, kopia)

    assert blad.value.kod == "baza.nowa_baza_sprawna"
    assert dziennik.exists()
    assert _zawartosc(nowa.parent) == przed


def _nazwy(katalog: Path) -> set[str]:
    return {plik.name for plik in katalog.iterdir()}


def test_podglad_nie_rusza_sprawnej_bazy(firma: tuple[Path, Path, Path, Path]) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    _baza_firmy(nowa).close()
    przed = _zawartosc(nowa.parent)

    with pytest.raises(Odmowa) as blad:
        sprawdz_odtworzenie(stara, kopia)

    assert blad.value.kod == "baza.nowa_baza_sprawna"
    assert _zawartosc(nowa.parent) == przed


@pytest.mark.parametrize("sprawdzenie", ["podglad", "odtworzenie"])
def test_wpis_z_drugiego_polaczenia_w_trakcie_sprawdzenia_zostaje(
    firma: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch, sprawdzenie: str
) -> None:
    # Sprawna baza z gorącym dziennikiem: odczyt odmawia, więc sprawdza się kopię. Drugie połączenie dopisuje
    # wiersz, gdy kopia jest już sprawdzana. Odmowa nie może tego wiersza zgubić.
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    _przerwany_zapis(zywa, nowa)
    przeglad_kopii = kopia_modul._przeglad_kopii

    def z_wpisem(plik: Path) -> bool:
        with closing(otworz(nowa)) as conn:
            conn.execute("INSERT INTO zapis (kwota_gr) VALUES (999)")
        return przeglad_kopii(plik)

    monkeypatch.setattr(kopia_modul, "_przeglad_kopii", z_wpisem)

    with pytest.raises(Odmowa) as blad:
        if sprawdzenie == "podglad":
            sprawdz_odtworzenie(stara, kopia)
        else:
            odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert blad.value.kod == "baza.nowa_baza_sprawna"
    assert _kwoty(nowa) == [(123000,), (999,)]


def test_odtworzenie_uszkodzonej_nie_zostawia_zapasow_w_katalogu_firmy(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    for koncowka in ("", "-journal", "-wal", "-shm"):
        nowa.with_name(nowa.name + koncowka).write_bytes(b"uszkodzona " * 200 + koncowka.encode())
    przed = _nazwy(nowa.parent)

    odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    # Jedyne nowe pliki to odsunięta grupa. Zapasy sprawdzania leżą poza katalogiem firmy.
    nowe = _nazwy(nowa.parent) - przed
    assert nowe == {n for n in _nazwy(nowa.parent) if n.startswith("eliczydlo.ksiegi-uszkodzona-")}
    # Baza, -journal, -wal i -shm przechodzą zmianą nazwy razem, więc żaden z nich nie zostaje przy nowej bazie.
    assert len(nowe) == 4


def test_goracy_dziennik_przy_otwarciu_tylko_do_odczytu_to_zrozumiala_odmowa(tmp_path: Path) -> None:
    zywa = tmp_path / "zywa.sqlite"
    baza = tmp_path / "firma.sqlite"
    _baza_firmy(zywa).close()
    _przerwany_zapis(zywa, baza)
    dziennik = baza.with_name(baza.name + "-journal")
    przed = dziennik.read_bytes()
    sr = Srodowisko(
        rejestr=REJESTR,
        zegar=ZEGAR,
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: "0" * 32,
        katalog_danych=tmp_path,
        baza=lambda _config: baza,
    )

    with pytest.raises(Odmowa) as blad:
        otworz_sprawdzona(sr, tmp_path / "config.toml", tylko_odczyt=True)

    assert blad.value.kod == "baza.goracy_dziennik"
    # Odczyt tylko do odczytu niczego nie cofa, więc dziennik zostaje taki, jaki był.
    assert dziennik.read_bytes() == przed


def _uszkodz_strone(plik: Path, tabela: str) -> None:
    """Psuje stronę tabeli, której zapis w teście nie dotyka. Nagłówek zostaje, więc plik dalej jest bazą."""
    with closing(sqlite3.connect(plik)) as conn:
        (korzen,) = conn.execute(
            "SELECT rootpage FROM sqlite_master WHERE type = 'table' AND name = ?", (tabela,)
        ).fetchone()
        (rozmiar,) = conn.execute("PRAGMA page_size").fetchone()
    with plik.open("r+b") as strumien:
        strumien.seek((korzen - 1) * rozmiar)
        strumien.write(b"\xff" * rozmiar)


def _dodaj_i_uszkodz_tabele(plik: Path) -> None:
    with closing(sqlite3.connect(plik)) as conn:
        conn.execute("CREATE TABLE inna (x INTEGER NOT NULL) STRICT")
        conn.executemany("INSERT INTO inna (x) VALUES (?)", [(i,) for i in range(200)])
        conn.commit()
    _uszkodz_strone(plik, "inna")


def _zapis_z_gorakim_dziennikiem_uszkodzonej(katalog: Path, zywa: Path, nowa: Path) -> tuple[Path, dict[str, bytes]]:
    """Uszkodzona nowa baza z prawdziwym gorącym dziennikiem i plikiem -wal. Zwraca kopię i bajty grupy."""
    kopia = _kopia_zywej_bazy(katalog, zywa)
    _dodaj_i_uszkodz_tabele(zywa)
    _przerwany_zapis(zywa, nowa)
    nowa.with_name(nowa.name + "-wal").write_bytes(b"wal-bajty" * 50)
    przed = {koncowka: nowa.with_name(nowa.name + koncowka).read_bytes() for koncowka in ("", "-journal", "-wal")}
    return kopia, przed


def test_uszkodzona_nowa_baza_z_goracym_dziennikiem_odsuwa_sie_bajt_w_bajt(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia, przed = _zapis_z_gorakim_dziennikiem_uszkodzonej(katalog, zywa, nowa)
    assert nowa.with_name(nowa.name + "-journal").exists()

    odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    odsuniete = list(nowa.parent.glob("eliczydlo.ksiegi-uszkodzona-*.sqlite"))
    assert len(odsuniete) == 1
    # Odsunięta grupa ma bazę, -journal i -wal dokładnie takie, jak przed sprawdzeniem.
    for koncowka, bajty in przed.items():
        assert odsuniete[0].with_name(odsuniete[0].name + koncowka).read_bytes() == bajty
    assert _kwoty(nowa) == [(123000,)]


def test_zmiana_miedzy_sprawdzeniem_a_odsunieciem_daje_zajeta_i_nic_nie_znika(
    firma: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia, przed = _zapis_z_gorakim_dziennikiem_uszkodzonej(katalog, zywa, nowa)
    prawdziwe = kopia_modul._bez_zmian

    def zmien_i_porownaj(plik: Path, migawka: Path) -> bool:
        # Inny proces dopisuje do bazy po sprawdzeniu, zanim odsunięcie ją porówna.
        plik.write_bytes(plik.read_bytes() + b"zmiana")
        return prawdziwe(plik, migawka)

    monkeypatch.setattr(kopia_modul, "_bez_zmian", zmien_i_porownaj)

    with pytest.raises(Odmowa) as blad:
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert blad.value.kod == "baza.zajeta"
    assert nowa.read_bytes() == przed[""] + b"zmiana"
    for koncowka in ("-journal", "-wal"):
        assert nowa.with_name(nowa.name + koncowka).read_bytes() == przed[koncowka]
    assert not list(nowa.parent.glob("eliczydlo.ksiegi-uszkodzona-*"))


def _osobny_katalog_tymczasowy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    systemowy = tmp_path / "systmp"
    systemowy.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systemowy))
    return systemowy


def _przerwij_druga_zmiane_nazwy(nowa: Path, wyjatek: BaseException, monkeypatch: pytest.MonkeyPatch) -> None:
    # Pierwsza zmiana nazwy w grupie przechodzi, druga rzuca `wyjatek`. Inne `os.replace` działają normalnie.
    wywolania: list[Path] = []
    prawdziwa = os.replace

    def zmiana(zrodlo: str | os.PathLike[str], cel: str | os.PathLike[str]) -> None:
        zrodlo_sciezka = Path(zrodlo)
        if zrodlo_sciezka.parent == nowa.parent and zrodlo_sciezka.name.startswith(nowa.name):
            wywolania.append(zrodlo_sciezka)
            if len(wywolania) == 2:
                raise wyjatek
        prawdziwa(zrodlo, cel)

    monkeypatch.setattr(os, "replace", zmiana)


def test_blad_drugiej_zmiany_nazwy_zostawia_cala_grupe_na_miejscu(
    firma: tuple[Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia, przed = _zapis_z_gorakim_dziennikiem_uszkodzonej(katalog, zywa, nowa)
    systemowy = _osobny_katalog_tymczasowy(tmp_path, monkeypatch)
    _przerwij_druga_zmiane_nazwy(nowa, OSError(errno.EIO, "błąd nośnika"), monkeypatch)

    with pytest.raises(Odmowa) as blad:
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert blad.value.kod == "baza.blad_nosnika"
    assert {koncowka: nowa.with_name(nowa.name + koncowka).read_bytes() for koncowka in przed} == przed
    assert not list(nowa.parent.glob("eliczydlo.ksiegi-uszkodzona-*"))
    assert list(systemowy.iterdir()) == []


def test_wyjatek_w_drugiej_zmianie_nazwy_zostawia_cala_grupe_i_sprzata_zapas(
    firma: tuple[Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia, przed = _zapis_z_gorakim_dziennikiem_uszkodzonej(katalog, zywa, nowa)
    systemowy = _osobny_katalog_tymczasowy(tmp_path, monkeypatch)
    _przerwij_druga_zmiane_nazwy(nowa, RuntimeError("przerwanie"), monkeypatch)

    with pytest.raises(RuntimeError):
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert {koncowka: nowa.with_name(nowa.name + koncowka).read_bytes() for koncowka in przed} == przed
    assert not list(nowa.parent.glob("eliczydlo.ksiegi-uszkodzona-*"))
    assert list(systemowy.iterdir()) == []


@pytest.mark.parametrize(
    ("numer", "kod"),
    [(errno.ENOSPC, "baza.brak_miejsca"), (errno.EIO, "baza.blad_nosnika")],
)
def test_brak_miejsca_i_blad_nosnika_maja_wlasne_komunikaty(
    firma: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch, numer: int, kod: str
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    nowa.write_bytes(b"uszkodzona " * 200)

    def kopiuj(_zrodlo: object, _cel: object, *, follow_symlinks: bool = True) -> None:
        raise OSError(numer, os.strerror(numer))

    monkeypatch.setattr(shutil, "copyfile", kopiuj)
    with pytest.raises(Odmowa) as blad:
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert blad.value.kod == kod
    assert nowa.read_bytes() == b"uszkodzona " * 200


def test_brak_katalogu_roboczego_to_odmowa_z_wlasnym_kodem(
    firma: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    nowa.write_bytes(b"uszkodzona " * 200)

    def nie_utworzy(*_args: object, **_kwargs: object) -> str:
        raise PermissionError(errno.EACCES, "brak praw")

    monkeypatch.setattr(kopia_modul.tempfile, "mkdtemp", nie_utworzy)
    with pytest.raises(Odmowa) as blad:
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert blad.value.kod == "baza.zapas_nieutworzony"
    assert nowa.read_bytes() == b"uszkodzona " * 200


def test_katalog_roboczy_znika_po_podgladzie_i_odtworzeniu(
    firma: tuple[Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    nowa.write_bytes(b"uszkodzona " * 200)
    systemowy = tmp_path / "systmp"
    systemowy.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systemowy))

    sprawdz_odtworzenie(stara, kopia)
    assert list(systemowy.iterdir()) == []

    odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)
    assert list(systemowy.iterdir()) == []


def test_osierocony_dziennik_nowej_bazy_nie_trafia_do_odtworzonej(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    dziennik = nowa.with_name(nowa.name + "-journal")
    dziennik.write_bytes(b"resztka dziennika" * 40)

    odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    # Dziennik bez bazy odsuwa się sam, bo odtworzona baza nie może go dostać.
    assert not dziennik.exists()
    odsuniete = list(nowa.parent.glob("eliczydlo.ksiegi-uszkodzona-*.sqlite-journal"))
    assert [p.read_bytes() for p in odsuniete] == [b"resztka dziennika" * 40]
    assert _kwoty(nowa) == [(123000,)]


def test_zajeta_nowa_baza_to_odmowa_bez_zmian_plikow(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    _baza_firmy(nowa).close()
    przed = _zawartosc(katalog.parent)
    blokada = otworz(nowa)
    blokada.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(Odmowa) as blad:
            odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)
    finally:
        blokada.execute("ROLLBACK")
        blokada.close()

    assert blad.value.kod == "baza.zajeta"
    assert _zawartosc(katalog.parent) == przed


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="Bity uprawnień nie blokują odczytu na Windows ani u roota",
)
def test_brak_praw_do_nowej_bazy_to_odmowa_a_nie_uszkodzenie(firma: tuple[Path, Path, Path, Path]) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    _baza_firmy(nowa).close()
    przed = nowa.read_bytes()
    nowa.chmod(0o000)
    try:
        with pytest.raises(Odmowa) as blad:
            odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)
    finally:
        nowa.chmod(0o600)

    # Baza, do której program nie ma praw, nie jest uszkodzona, więc nie zostaje odsunięta.
    assert blad.value.kod == "baza.nieczytelna"
    assert nowa.read_bytes() == przed
    assert not list(nowa.parent.glob("eliczydlo.ksiegi-uszkodzona-*.sqlite"))


def test_odtworzenie_po_cofnieciu_odmawia_bez_zmian_plikow(
    firma: tuple[Path, Path, Path, Path],
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    stara.write_bytes(b"stara baza")
    zapisz_znacznik(stara, _znacznik_stanu(StanZnacznika.COFNIETO))
    przed = _zawartosc(stara.parent)

    with pytest.raises(Odmowa) as blad:
        odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert blad.value.kod == "firma.w_starym_programie"
    assert not nowa.exists()
    assert _zawartosc(stara.parent) == przed


def test_osierocony_dziennik_pliku_roboczego_nie_przeszkadza_odtworzeniu(
    firma: tuple[Path, Path, Path, Path], tmp_path: Path
) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    # Przerwane wcześniej odtworzenie zostawiło plik roboczy z gorącym dziennikiem.
    robocza = nowa.with_suffix(ROBOCZA_NOWEJ)
    roboczy_zrodlo = tmp_path / "zrodlo-roboczej.sqlite"
    shutil.copyfile(kopia, roboczy_zrodlo)
    _przerwany_zapis(roboczy_zrodlo, robocza)
    dziennik = robocza.with_name(robocza.name + "-journal")
    assert dziennik.exists()

    odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert _kwoty(nowa) == [(123000,)]
    assert _numeracja(nowa)[-1] == ("tak", "2027-01-02", None)
    assert not robocza.exists()
    assert not dziennik.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Tryb pliku z chmod istnieje tylko poza Windows")
def test_odtworzona_baza_ma_prawa_starej_bazy(firma: tuple[Path, Path, Path, Path]) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    stara.write_bytes(b"stara baza")
    stara.chmod(0o600)
    zapisz_znacznik(stara, _znacznik_stanu(StanZnacznika.PRZELACZONO))
    nowa.write_bytes(b"uszkodzona " * 200)
    nowa.chmod(0o644)

    odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert nowa.stat().st_mode & 0o7777 == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="Prawa pliku po umasce istnieją tylko poza Windows")
def test_nowa_baza_i_kopia_maja_prawa_pod_umaska(tmp_path: Path) -> None:
    przed = os.umask(0o007)
    try:
        nowa = tmp_path / "nowa.sqlite"
        otworz(nowa).close()
        zywa = _baza_firmy(tmp_path / "zywa.sqlite")
        try:
            kopia = zrob_kopie(zywa, tmp_path / "kopie", ZEGAR)
        finally:
            zywa.close()
    finally:
        os.umask(przed)

    assert nowa.stat().st_mode & 0o777 == 0o660
    assert kopia.stat().st_mode & 0o777 == 0o660


@pytest.mark.skipif(sys.platform == "win32", reason="Prawa pliku po umasce istnieją tylko poza Windows")
def test_otwarcie_do_zapisu_nie_rusza_istniejacego_pliku(tmp_path: Path) -> None:
    plik = tmp_path / "istnieje.sqlite"
    plik.write_bytes(b"")
    plik.chmod(0o600)

    otworz(plik).close()

    assert plik.stat().st_mode & 0o777 == 0o600


def test_otwarcie_tylko_do_odczytu_niczego_nie_zaklada(tmp_path: Path) -> None:
    brakujacy = tmp_path / "brak.sqlite"

    with pytest.raises(sqlite3.OperationalError):
        otworz(brakujacy, tylko_odczyt=True)
    assert not brakujacy.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Tryb pliku z chmod istnieje tylko poza Windows")
def test_odtworzona_baza_bez_starej_ma_prawa_odsunietej(firma: tuple[Path, Path, Path, Path]) -> None:
    stara, nowa, katalog, zywa = firma
    kopia = _kopia_zywej_bazy(katalog, zywa)
    nowa.write_bytes(b"uszkodzona " * 200)
    nowa.chmod(0o640)

    odtworz_kopie(stara, kopia, ZEGAR, **KONTEKST)

    assert nowa.stat().st_mode & 0o7777 == 0o640
