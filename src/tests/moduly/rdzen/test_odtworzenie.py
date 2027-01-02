"""Próbne odtworzenie kopii i sprawdzenie integralności: przykłady O1 do O16 z planu, odmowy i katalog roboczy.

Dane fikcyjne. Bazy i kopie powstają w katalogu tymczasowym, a prawdziwych kopii i baz nikt nie otwiera.
"""

from __future__ import annotations

import errno
import hashlib
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga, usluga_odtworzenie
from eliczydlo.moduly.rdzen.baza import ostatnia_kopia
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, RodzajKopii, ZalozFirme
from eliczydlo.moduly.rdzen.dane_odtworzenie import (
    RoznicaLiczby,
    SprawdzBaze,
    SprawdzKopie,
    SprawdzPlikKopii,
)
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.baza.klasy import TABELE, Klasa, OpisTabeli
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kontekst import kontekst_testowy
from tests.silnik.przepisy_testowe import PrzepisyTestowe

NIP = "1234563218"
KPIR = "kpir_wpis"
KSIEGA = "ksiega_dokument"
WYPOSAZENIE = "wyposazenie"
CHWILA_STARA = "2027-03-01T09:00:00.000Z"
CHWILA_DZIENNIKA = "2027-03-10T12:00:00.000Z"
CHWILA_PO_DZIENNIKU = "2027-03-11T09:00:00.000Z"
TEKST_BRAK_MIEJSCA = "Brakuje miejsca na próbne odtworzenie. Zwolnij miejsce i spróbuj ponownie."
ZEGAR_ZALOZENIA = Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
ZEGAR_LISTY = datetime(2027, 3, 31, 10, 0, tzinfo=WARSZAWA)


@pytest.fixture(autouse=True)
def gotowe_moduly(monkeypatch: pytest.MonkeyPatch) -> None:
    # Założenie firmy w testach wymaga atrap gotowości modułów, tak jak w testach kopii.
    podmien_gotowe(monkeypatch)


@pytest.fixture
def tabele(monkeypatch: pytest.MonkeyPatch) -> None:
    # Tabele fikcyjne, których nie ma w schemacie programu. Dzięki nim przykłady z planu zachowują swoje nazwy.
    monkeypatch.setitem(TABELE, KPIR, OpisTabeli(Klasa.ZAPIS, "rdzen"))
    monkeypatch.setitem(TABELE, KSIEGA, OpisTabeli(Klasa.DOKUMENT, "rdzen"))
    monkeypatch.setitem(TABELE, WYPOSAZENIE, OpisTabeli(Klasa.ZAPIS, "rdzen"))


@pytest.fixture
def robocza(tmp_path: Path) -> Path:
    katalog = tmp_path / "robocza"
    katalog.mkdir()
    return katalog


@pytest.fixture
def firma(tmp_path: Path) -> Iterator[Kontekst]:
    zalozona = usluga.firma_zaloz(
        _program(tmp_path),
        ZalozFirme(
            nip=NIP,
            nazwa="Firma przykładowa",
            forma=Forma.JDG,
            opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
            vat=StatusVat.ZWOLNIONY,
            data_rozpoczecia=date(2027, 1, 1),
            katalog=str(tmp_path / "firma"),
        ),
    )
    config = Path(zalozona.config)
    conn = otworz(config.parent / NAZWA_NOWEJ_BAZY)
    yield replace(kontekst_testowy(conn), config=config, zegar=Zegar(staly=ZEGAR_LISTY))
    conn.close()


def _program(katalog_danych: Path) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog_danych,
        config=None,
        zegar=ZEGAR_ZALOZENIA,
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia=None,
    )


def _baza(katalog: Path) -> sqlite3.Connection:
    """Żywa baza ze wszystkimi migracjami i tabelami fikcyjnymi, w katalogu tymczasowym."""
    conn = otworz(katalog / "zywa.sqlite")
    migruj(conn, teraz=datetime(2027, 3, 1, 8, 0, tzinfo=UTC))
    conn.execute(f"CREATE TABLE {KPIR} (id INTEGER PRIMARY KEY, utworzono TEXT NOT NULL, kwota_gr INTEGER NOT NULL)")
    conn.execute(
        f"CREATE TABLE {KSIEGA} (id INTEGER PRIMARY KEY, utworzono TEXT NOT NULL, "
        "zatwierdzono TEXT, kwota_gr INTEGER NOT NULL)"
    )
    return conn


def _kpir(conn: sqlite3.Connection, ile: int, utworzono: str) -> None:
    conn.executemany(f"INSERT INTO {KPIR} (utworzono, kwota_gr) VALUES (?, 100)", [(utworzono,)] * ile)


def _dokumenty(conn: sqlite3.Connection, zatwierdzone: int) -> None:
    conn.executemany(
        f"INSERT INTO {KSIEGA} (utworzono, zatwierdzono, kwota_gr) VALUES (?, ?, 100)",
        [(CHWILA_STARA, CHWILA_STARA)] * zatwierdzone,
    )


def _kopia(conn: sqlite3.Connection, katalog: Path) -> Path:
    plik = katalog / "kopia.sqlite"
    conn.execute("VACUUM INTO ?", (str(plik),))
    return plik


def _w_kopii(plik: Path, sql: str, parametry: tuple[object, ...] = ()) -> None:
    """Zmienia kopię tak, jak ją zastaje program, czyli bez udziału żywej bazy."""
    conn = sqlite3.connect(plik, isolation_level=None)
    try:
        conn.execute(sql, parametry)
    finally:
        conn.close()


def _dziennik(plik: Path, czas: str) -> None:
    _w_kopii(
        plik,
        "INSERT INTO dziennik_zdarzen (czas, id_polecenia, operacja, tabela, wejscie, utworzono) "
        "VALUES (?, 'test', 'rdzen.kopia_zrob', 'kopia_zapasowa', 'CLI', ?)",
        (czas, czas),
    )


def _brak_miejsca(*_argumenty: object, **_opcje: object) -> None:
    raise OSError(errno.ENOSPC, "Brak miejsca na dysku")


def test_o1_dobra_kopia_bez_roznic(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    _kpir(zywa, 3, CHWILA_STARA)
    _dokumenty(zywa, 2)
    kopia = _kopia(zywa, tmp_path)

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is True
    assert wynik.porownano is True
    assert wynik.usterki == ()
    assert wynik.roznice == ()
    assert wynik.pominiete_tabele == ()
    assert wynik.nazwa == "kopia.sqlite"
    zywa.close()


def test_o2_mniej_wpisow_w_kopii_to_roznica_informacyjna(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    _kpir(zywa, 10, CHWILA_STARA)
    kopia = _kopia(zywa, tmp_path)
    _kpir(zywa, 2, CHWILA_STARA)

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is True
    assert wynik.roznice == (RoznicaLiczby(tabela=KPIR, w_kopii=10, w_ksiegach=12),)
    zywa.close()


def test_o3_zatwierdzony_wiersz_wiecej_w_kopii_to_usterka(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    _dokumenty(zywa, 6)
    kopia = _kopia(zywa, tmp_path)
    zywa.execute(f"DELETE FROM {KSIEGA} WHERE id = (SELECT max(id) FROM {KSIEGA})")

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is False
    assert wynik.usterki == (f"{KSIEGA}: kopia ma więcej wpisów niż księgi",)
    zywa.close()


def test_o4_uszkodzone_dwie_strony_pliku_daja_usterki(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    _dokumenty(zywa, 3)
    kopia = _kopia(zywa, tmp_path)
    # Nadpisujemy strony 2 i 3. Pierwsza strona z nagłówkiem zostaje, więc plik nadal wygląda na bazę.
    with kopia.open("r+b") as plik:
        plik.seek(4096)
        plik.write(b"\xff" * 8192)

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is False
    assert len(wynik.usterki) >= 1
    zywa.close()


def test_o5_nieznana_migracja_w_kopii_to_nowszy_program(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    kopia = _kopia(zywa, tmp_path)
    _w_kopii(
        kopia,
        "INSERT INTO schemat_migracja (numer, nazwa, sha256, zastosowano) VALUES (9999, '9999_przyszla.sql', 'x', ?)",
        (CHWILA_STARA,),
    )

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is False
    assert wynik.nieznane_migracje == ("9999_przyszla.sql",)
    assert any(usterka.startswith("Kopia jest z nowszego programu") for usterka in wynik.usterki)
    zywa.close()


def test_o6_nip_kopii_inny_niz_firmy_to_usterka(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    kopia = _kopia(zywa, tmp_path)
    _w_kopii(
        kopia,
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1112223344', '2027-01-01', ?)",
        (CHWILA_STARA,),
    )

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=NIP, zywa=zywa)

    assert wynik.udane is False
    assert wynik.nip == "1112223344"
    zywa.close()


def test_o7_bez_zywej_bazy_nie_porownuje_i_nic_nie_tworzy(tmp_path: Path, robocza: Path) -> None:
    zywa = _baza(tmp_path)
    kopia = _kopia(zywa, tmp_path)
    zywa.close()
    przed = sorted(plik.name for plik in tmp_path.iterdir())

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=None)

    assert wynik.udane is True
    assert wynik.porownano is False
    assert sorted(plik.name for plik in tmp_path.iterdir()) == przed
    assert list(robocza.iterdir()) == []


def test_o8_uszkodzona_zywa_baza_nie_przerywa_wyniku_kopii(tmp_path: Path, robocza: Path) -> None:
    zywa = _baza(tmp_path)
    kopia = _kopia(zywa, tmp_path)
    zywa.close()
    zla = tmp_path / "zla.sqlite"
    zla.write_bytes(b"to nie jest baza sqlite " * 100)
    polaczenie = sqlite3.connect(zla)
    try:
        wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=polaczenie)
    finally:
        polaczenie.close()

    assert wynik.udane is True
    assert wynik.porownano is False


def test_o9_plik_tekstowy_to_kopia_nieczytelna(tmp_path: Path) -> None:
    tekst = tmp_path / "tekst.txt"
    tekst.write_text("To jest zwykły tekst, a nie baza SQLite. " * 10, encoding="utf-8")

    with pytest.raises(Odmowa) as blad:
        usluga_odtworzenie.sprawdz_plik_kopii(_program(tmp_path), SprawdzPlikKopii(sciezka=str(tekst)))

    assert blad.value.kod == "rdzen.kopia_nieczytelna"
    assert blad.value.pole == "sciezka"


def test_o9_brak_pliku_to_kopia_nieczytelna(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_odtworzenie.sprawdz_plik_kopii(
            _program(tmp_path), SprawdzPlikKopii(sciezka=str(tmp_path / "nie-ma.sqlite"))
        )

    assert blad.value.kod == "rdzen.kopia_nieczytelna"


def test_o9_nieznana_nazwa_i_brak_kopii_to_odmowy_bez_wpisu(tmp_path: Path, firma: Kontekst) -> None:
    with pytest.raises(Odmowa) as brak:
        usluga_odtworzenie.sprawdz_kopie(firma, SprawdzKopie(nazwa=None))
    assert brak.value.kod == "rdzen.kopii_nie_ma"

    usluga.zrob_kopie_teraz(firma)
    with pytest.raises(Odmowa) as nieznana:
        usluga_odtworzenie.sprawdz_kopie(firma, SprawdzKopie(nazwa="nie-ma-takiej.sqlite"))
    assert nieznana.value.kod == "rdzen.kopia_brak"
    assert nieznana.value.pole == "nazwa"

    wpisy = firma.conn.execute("SELECT count(*) FROM kopia_zapasowa WHERE rodzaj = 'odtworzenie'").fetchone()
    assert wpisy == (0,)


def test_o10_brak_miejsca_daje_wynik_z_wpisem_i_bez_katalogu_roboczego(
    firma: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    usluga.zrob_kopie_teraz(firma)
    katalog = firma.config.parent / "kopie-ksiag"
    monkeypatch.setattr(usluga_odtworzenie.shutil, "copyfile", _brak_miejsca)

    wynik = usluga_odtworzenie.sprawdz_kopie(firma, SprawdzKopie(nazwa=None))

    assert wynik.udane is False
    assert wynik.usterki == (TEKST_BRAK_MIEJSCA,)
    assert list(katalog.glob(".robocza-*")) == []
    wpisy = firma.conn.execute("SELECT udane FROM kopia_zapasowa WHERE rodzaj = 'odtworzenie'").fetchall()
    assert wpisy == [(0,)]


def test_o10_katalog_roboczy_znika_takze_po_wyjatku(tmp_path: Path, robocza: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zywa = _baza(tmp_path)
    kopia = _kopia(zywa, tmp_path)
    monkeypatch.setattr(usluga_odtworzenie.shutil, "copyfile", _brak_miejsca)

    with pytest.raises(OSError):
        usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert list(robocza.iterdir()) == []
    zywa.close()


def test_o11_dobra_baza_jest_spojna_i_zapisuje_wpis(tmp_path: Path) -> None:
    zywa = _baza(tmp_path)

    wynik = usluga_odtworzenie.sprawdz_baze(kontekst_testowy(zywa), SprawdzBaze())

    assert wynik.udane is True
    assert wynik.usterki == ()
    assert wynik.co_dalej == ""
    assert zywa.execute("SELECT udane FROM kopia_zapasowa WHERE rodzaj = 'integralnosc'").fetchall() == [(1,)]
    zywa.close()


def test_o11_uszkodzona_baza_daje_pelna_liste_i_rade(tmp_path: Path) -> None:
    sciezka = tmp_path / "zywa.sqlite"
    zywa = _baza(tmp_path)
    strona = zywa.execute("SELECT rootpage FROM sqlite_master WHERE type = 'table' AND name = 'ustawienie'").fetchone()[0]
    rozmiar = zywa.execute("PRAGMA page_size").fetchone()[0]
    zywa.close()
    # Uszkodzona jest tylko strona tabeli `ustawienie`, więc zapis wpisu do `kopia_zapasowa` nadal się udaje.
    with sciezka.open("r+b") as plik:
        plik.seek((strona - 1) * rozmiar)
        plik.write(b"\xff" * rozmiar)
    zywa = otworz(sciezka)
    try:
        wynik = usluga_odtworzenie.sprawdz_baze(kontekst_testowy(zywa), SprawdzBaze())
        wpisy = zywa.execute("SELECT udane FROM kopia_zapasowa WHERE rodzaj = 'integralnosc'").fetchall()
    finally:
        zywa.close()

    assert wynik.udane is False
    assert len(wynik.usterki) >= 1
    assert wynik.co_dalej == "Niczego nie wpisuj. Odtwórz ostatnią dobrą kopię."
    assert wpisy == [(0,)]


def test_o12_kopia_bez_wpisow_przed_dziennikiem_to_usterka(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    _kpir(zywa, 40, CHWILA_STARA)
    kopia = _kopia(zywa, tmp_path)
    _w_kopii(kopia, f"DELETE FROM {KPIR}")
    _dziennik(kopia, CHWILA_DZIENNIKA)

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is False
    assert wynik.usterki == ("kpir_wpis: w księgach 40, w kopii ani jednego",)
    zywa.close()


def test_o13_szkic_w_kopii_nie_liczy_sie_do_porownania(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    _dokumenty(zywa, 3)
    kopia = _kopia(zywa, tmp_path)
    _w_kopii(
        kopia,
        f"INSERT INTO {KSIEGA} (utworzono, zatwierdzono, kwota_gr) VALUES (?, NULL, 100)",
        (CHWILA_STARA,),
    )

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is True
    assert wynik.roznice == ()
    zywa.close()


def test_o14_kopia_sprzed_migracji_pomija_brakujaca_tabele(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    zywa.execute(f"CREATE TABLE {WYPOSAZENIE} (id INTEGER PRIMARY KEY, utworzono TEXT NOT NULL, kwota_gr INTEGER NOT NULL)")
    zywa.execute(f"INSERT INTO {WYPOSAZENIE} (utworzono, kwota_gr) VALUES (?, 100)", (CHWILA_STARA,))
    kopia = _kopia(zywa, tmp_path)
    _w_kopii(kopia, f"DROP TABLE {WYPOSAZENIE}")
    _w_kopii(kopia, "DELETE FROM schemat_migracja WHERE numer = (SELECT max(numer) FROM schemat_migracja)")

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is True
    assert wynik.pominiete_tabele == (WYPOSAZENIE,)
    zywa.close()


def test_o15_pierwszy_wpis_po_dzienniku_kopii_to_roznica_informacyjna(
    tmp_path: Path, robocza: Path, tabele: None
) -> None:
    zywa = _baza(tmp_path)
    _kpir(zywa, 3, CHWILA_PO_DZIENNIKU)
    kopia = _kopia(zywa, tmp_path)
    _w_kopii(kopia, f"DELETE FROM {KPIR}")
    _dziennik(kopia, CHWILA_DZIENNIKA)

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is True
    assert wynik.roznice == (RoznicaLiczby(tabela=KPIR, w_kopii=0, w_ksiegach=3),)
    zywa.close()


def test_o16_ta_sama_liczba_migracji_brak_tabeli_to_usterka(tmp_path: Path, robocza: Path, tabele: None) -> None:
    zywa = _baza(tmp_path)
    _kpir(zywa, 1, CHWILA_STARA)
    kopia = _kopia(zywa, tmp_path)
    _w_kopii(kopia, f"DROP TABLE {KPIR}")

    wynik = usluga_odtworzenie.odtworz_probnie(kopia, robocza, nip=None, zywa=zywa)

    assert wynik.udane is False
    assert wynik.usterki == ("W kopii brakuje tabeli kpir_wpis",)
    zywa.close()


def test_plik_kopii_nie_zmienia_sie_przy_sprawdzeniu(tmp_path: Path) -> None:
    zywa = _baza(tmp_path)
    kopia = _kopia(zywa, tmp_path)
    zywa.close()
    przed = hashlib.sha256(kopia.read_bytes()).hexdigest()

    wynik = usluga_odtworzenie.sprawdz_plik_kopii(_program(tmp_path), SprawdzPlikKopii(sciezka=str(kopia)))

    assert wynik.udane is True
    assert wynik.porownano is False
    assert hashlib.sha256(kopia.read_bytes()).hexdigest() == przed


def test_plik_kopii_bez_miejsca_to_odmowa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zywa = _baza(tmp_path)
    kopia = _kopia(zywa, tmp_path)
    zywa.close()
    monkeypatch.setattr(usluga_odtworzenie.shutil, "copyfile", _brak_miejsca)

    with pytest.raises(Odmowa) as blad:
        usluga_odtworzenie.sprawdz_plik_kopii(_program(tmp_path), SprawdzPlikKopii(sciezka=str(kopia)))

    assert blad.value.kod == "rdzen.kopia_brak_miejsca"


def test_sprawdz_kopie_zapisuje_wpis_odtworzenia(firma: Kontekst) -> None:
    wpis = usluga.zrob_kopie_teraz(firma)

    wynik = usluga_odtworzenie.sprawdz_kopie(firma, SprawdzKopie(nazwa=None))

    assert wynik.udane is True
    assert wynik.nazwa == wpis.nazwa_pliku
    odtworzenie = ostatnia_kopia(firma, RodzajKopii.ODTWORZENIE)
    assert odtworzenie is not None
    assert odtworzenie.udane is True
