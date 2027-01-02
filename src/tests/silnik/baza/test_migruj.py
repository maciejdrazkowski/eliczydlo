"""Otwieranie bazy i migrator na bazach tymczasowych i małych migracjach testowych."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik import baza
from eliczydlo.silnik.baza.klasy import TABELE
from eliczydlo.silnik.baza.kontrola_schematu import sprawdz
from eliczydlo.silnik.odmowa import Odmowa

TERAZ = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)

SCHEMAT = (
    "CREATE TABLE schemat_migracja (numer INTEGER PRIMARY KEY, nazwa TEXT NOT NULL, "
    "sha256 TEXT NOT NULL, zastosowano TEXT NOT NULL) STRICT;\n"
)
TABELA_A = "CREATE TABLE a (id INTEGER PRIMARY KEY, kwota_gr INTEGER) STRICT;\n"


@pytest.fixture
def migracje(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    katalog = tmp_path / "migracje"
    katalog.mkdir()
    monkeypatch.setattr(baza, "MIGRACJE_DIR", katalog)
    (katalog / "0001_schemat.sql").write_text(SCHEMAT, encoding="utf-8")
    return katalog


def _tabele(conn: sqlite3.Connection) -> set[str]:
    wiersze: list[tuple[str]] = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    return {nazwa for (nazwa,) in wiersze}


def test_migruj_zwraca_nazwy_i_drugi_raz_pusto(tmp_path: Path, migracje: Path) -> None:
    (migracje / "0002_a.sql").write_text(TABELA_A, encoding="utf-8")
    conn = baza.otworz(tmp_path / "firma.db")

    assert baza.migruj(conn, teraz=TERAZ) == ("0001_schemat.sql", "0002_a.sql")
    assert baza.migruj(conn, teraz=TERAZ) == ()
    zastosowano = conn.execute("SELECT zastosowano FROM schemat_migracja WHERE numer = 2").fetchone()
    assert zastosowano == ("2027-01-02T10:00:00.000Z",)


def test_oczekujace_na_polaczeniu_tylko_do_odczytu(tmp_path: Path, migracje: Path) -> None:
    (migracje / "0002_a.sql").write_text(TABELA_A, encoding="utf-8")
    sciezka = tmp_path / "firma.db"
    baza.otworz(sciezka).close()

    odczyt = baza.otworz(sciezka, tylko_odczyt=True)
    assert baza.oczekujace_migracje(odczyt) == ("0001_schemat.sql", "0002_a.sql")
    odczyt.close()

    conn = baza.otworz(sciezka)
    baza.migruj(conn, teraz=TERAZ)
    conn.close()

    odczyt = baza.otworz(sciezka, tylko_odczyt=True)
    assert baza.oczekujace_migracje(odczyt) == ()
    odczyt.close()


def test_zmieniony_bajt_wydanego_pliku_to_migracja_zmieniona(
    tmp_path: Path, migracje: Path
) -> None:
    conn = baza.otworz(tmp_path / "firma.db")
    baza.migruj(conn, teraz=TERAZ)
    (migracje / "0001_schemat.sql").write_text(SCHEMAT + "-- zmiana\n", encoding="utf-8")

    with pytest.raises(Odmowa) as blad:
        baza.migruj(conn, teraz=TERAZ)
    assert blad.value.kod == "baza.migracja_zmieniona"
    with pytest.raises(Odmowa) as blad_oczekujacych:
        baza.oczekujace_migracje(conn)
    assert blad_oczekujacych.value.kod == "baza.migracja_zmieniona"


def test_baza_z_wyzszym_numerem_to_nowsza_niz_program(tmp_path: Path, migracje: Path) -> None:
    (migracje / "0002_a.sql").write_text(TABELA_A, encoding="utf-8")
    conn = baza.otworz(tmp_path / "firma.db")
    baza.migruj(conn, teraz=TERAZ)
    (migracje / "0002_a.sql").unlink()

    with pytest.raises(Odmowa) as blad:
        baza.migruj(conn, teraz=TERAZ)
    assert blad.value.kod == "baza.nowsza_niz_program"
    with pytest.raises(Odmowa) as blad_oczekujacych:
        baza.oczekujace_migracje(conn)
    assert blad_oczekujacych.value.kod == "baza.nowsza_niz_program"


@pytest.mark.parametrize(
    ("wersja", "odmowa"),
    [((3, 36, 99), True), ((3, 37, 0), False)],
)
def test_sqlite_ponizej_minimum_to_sqlite_za_stary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wersja: tuple[int, int, int], odmowa: bool
) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version_info", wersja)
    if not odmowa:
        baza.otworz(tmp_path / "firma.db").close()
        return
    with pytest.raises(Odmowa) as blad:
        baza.otworz(tmp_path / "firma.db")
    assert blad.value.kod == "baza.sqlite_za_stary"


def test_blad_w_polowie_pliku_nie_zostawia_tabeli_ani_wpisu(tmp_path: Path, migracje: Path) -> None:
    (migracje / "0002_zle.sql").write_text(
        TABELA_A + "INSERT INTO a (id, kwota_gr) VALUES (1, 100);\n"
        "INSERT INTO brak (id) VALUES (1);\n",
        encoding="utf-8",
    )
    conn = baza.otworz(tmp_path / "firma.db")

    with pytest.raises(sqlite3.OperationalError):
        baza.migruj(conn, teraz=TERAZ)

    assert "a" not in _tabele(conn)
    numery: list[tuple[int]] = conn.execute("SELECT numer FROM schemat_migracja").fetchall()
    assert numery == [(1,)]
    assert baza.oczekujace_migracje(conn) == ("0002_zle.sql",)


def test_przebudowa_odtwarza_wyzwalacze_i_przywraca_klucze(tmp_path: Path, migracje: Path) -> None:
    (migracje / "0002_t.sql").write_text(
        "CREATE TABLE t (id INTEGER PRIMARY KEY, a INTEGER) STRICT;\n"
        "CREATE TRIGGER trg_t_stary BEFORE INSERT ON t WHEN NEW.a < 0 "
        "BEGIN SELECT RAISE(ABORT, 'zle|a ujemne'); END;\n",
        encoding="utf-8",
    )
    (migracje / "0003_przebudowa.sql").write_text(
        "-- przebudowa\n"
        "CREATE TABLE t_nowa (id INTEGER PRIMARY KEY, a INTEGER, b INTEGER) STRICT;\n"
        "INSERT INTO t_nowa (id, a) SELECT id, a FROM t;\n"
        "DROP TABLE t;\n"
        "ALTER TABLE t_nowa RENAME TO t;\n"
        "CREATE TRIGGER trg_t_nowy BEFORE INSERT ON t WHEN NEW.b < 0 "
        "BEGIN SELECT RAISE(ABORT, 'zle|b ujemne'); END;\n",
        encoding="utf-8",
    )
    conn = baza.otworz(tmp_path / "firma.db")
    baza.migruj(conn, teraz=TERAZ)

    wyzwalacze: list[tuple[str]] = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger'"
    ).fetchall()
    assert {nazwa for (nazwa,) in wyzwalacze} == {"trg_t_stary", "trg_t_nowy"}
    assert conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
    with pytest.raises(sqlite3.IntegrityError, match="a ujemne"):
        conn.execute("INSERT INTO t (a, b) VALUES (-1, 0)")


def test_otworz_wlacza_klucze_obce(tmp_path: Path) -> None:
    conn = baza.otworz(tmp_path / "firma.db")
    assert conn.execute("PRAGMA foreign_keys").fetchone() == (1,)


@pytest.fixture
def rdzen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Katalog ma tylko rdzeń, żeby migracje innych modułów nie wchodziły do testu rdzenia.
    katalog = tmp_path / "migracje_rdzen"
    katalog.mkdir()
    (katalog / "0001_rdzen.sql").write_bytes((baza.MIGRACJE_DIR / "0001_rdzen.sql").read_bytes())
    monkeypatch.setattr(baza, "MIGRACJE_DIR", katalog)
    return katalog


def _rdzen_zastosowany(tmp_path: Path) -> sqlite3.Connection:
    conn = baza.otworz(tmp_path / "firma.db")
    baza.migruj(conn, teraz=TERAZ)
    return conn


def test_rdzen_pierwsze_migruj_zwraca_nazwe_drugie_pusto(tmp_path: Path, rdzen: Path) -> None:
    conn = baza.otworz(tmp_path / "firma.db")

    assert baza.oczekujace_migracje(conn) == ("0001_rdzen.sql",)
    assert baza.migruj(conn, teraz=TERAZ) == ("0001_rdzen.sql",)
    assert baza.migruj(conn, teraz=TERAZ) == ()
    assert baza.oczekujace_migracje(conn) == ()


def test_rdzen_tworzy_35_tabel_a_sprawdz_nie_zglasza_brakow(
    tmp_path: Path, rdzen: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = _rdzen_zastosowany(tmp_path)
    tabele = {t for t in _tabele(conn) if not t.startswith("sqlite_")}

    assert len(tabele - {"schemat_migracja", "przeniesienie_id"}) == 35
    # `TABELE` opisuje cały schemat, więc kontrola idzie dopiero po wszystkich migracjach.
    monkeypatch.setattr(baza, "MIGRACJE_DIR", Path(baza.__file__).parent / "migracje")
    baza.migruj(conn, teraz=TERAZ)
    assert sprawdz(conn, TABELE) == ()


def test_osoba_bez_pesel_przechodzi_a_pracownik_bez_pesel_i_powtorzony_pesel_nie(
    tmp_path: Path, rdzen: Path
) -> None:
    conn = _rdzen_zastosowany(tmp_path)
    wstaw = "INSERT INTO osoba (imie, nazwisko, rola, pesel, utworzono) VALUES (?, ?, ?, ?, 'T')"
    conn.execute(wstaw, ("Ola", "Nowak", "wlasciciel", None))
    conn.execute(wstaw, ("Ola", "Nowak", "wlasciciel", None))
    conn.execute(
        "INSERT INTO osoba (imie, nazwisko, rola, kraj_zamieszkania, "
        "adres_zagraniczny_miejscowosc, adres_zagraniczny_numer, nr_zagraniczny, utworzono) "
        "VALUES ('Jan', 'Kowalski', 'wlasciciel', 'DE', 'Berlin', '12', 'X1', 'T')"
    )
    conn.execute(wstaw, ("Ewa", "Lis", "wlasciciel", "12345678901"))

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(wstaw, ("Ewa", "Lis", "wlasciciel", "12345678901"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(wstaw, ("Piotr", "Zielony", "pracownik", None))


@pytest.mark.parametrize(("status", "przechodzi"), [("ryczalt", True), ("maly", False)])
def test_profil_cit_bez_zaliczek_przechodzi_tylko_na_ryczalcie(
    tmp_path: Path, rdzen: Path, status: str, przechodzi: bool
) -> None:
    conn = _rdzen_zastosowany(tmp_path)
    wstaw = (
        "INSERT INTO profil_cit (status, podstawa, od, utworzono) "
        "VALUES (?, 'art. 19', '2027-01-01', 'T')"
    )

    if przechodzi:
        conn.execute(wstaw, (status,))
    else:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(wstaw, (status,))


def test_drugie_nakladajace_okno_zawieszenia_odrzucone_a_po_wycofaniu_pierwszego_przechodzi(
    tmp_path: Path, rdzen: Path
) -> None:
    conn = _rdzen_zastosowany(tmp_path)
    wstaw = (
        'INSERT INTO okres_zawieszenia (rejestr, podstawa, od, "do", utworzono) '
        "VALUES ('ceidg', 'art. 1', ?, ?, 'T')"
    )
    conn.execute(wstaw, ("2027-01-01", "2027-06-30"))

    with pytest.raises(sqlite3.IntegrityError, match="baza.okno_naklada_sie"):
        conn.execute(wstaw, ("2027-06-01", "2027-12-31"))
    conn.execute("UPDATE okres_zawieszenia SET wycofano = 'T' WHERE id = 1")
    conn.execute(wstaw, ("2027-06-01", "2027-12-31"))


def test_zatwierdzona_deklaracja_nie_przechodzi_przez_or_replace(
    tmp_path: Path, rdzen: Path
) -> None:
    conn = _rdzen_zastosowany(tmp_path)
    conn.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, utworzono) "
        "VALUES (?, 'deklaracja.xml', 'application/xml', '/fikcyjna/deklaracja.xml', 'T')",
        ("a" * 32,),
    )
    conn.execute(
        "INSERT INTO deklaracja (rodzaj, od, \"do\", numer_korekty, utworzono) "
        "VALUES ('JPK', '2027-01-01', '2027-01-31', 0, 'T')"
    )
    zamien = (
        "INSERT OR REPLACE INTO deklaracja (id, rodzaj, od, \"do\", numer_korekty, utworzono) "
        "VALUES (1, 'JPK', '2027-01-01', '2027-01-31', 0, 'T')"
    )
    conn.execute(zamien)

    conn.execute(
        "UPDATE deklaracja SET zatwierdzono = '2027-02-01T10:00:00.000Z', plik_id = 1 WHERE id = 1"
    )
    with pytest.raises(sqlite3.IntegrityError, match="baza.podmiana"):
        conn.execute(zamien)


def _pelne_migracje(tmp_path: Path) -> sqlite3.Connection:
    # Prawdziwe migracje z pakietu. 0003 przebudowuje wpłatę i zapłatę, więc dopiero
    # ten zestaw pokazuje wyzwalacze, które działają w programie.
    conn = baza.otworz(tmp_path / "firma.db")
    baza.migruj(conn, teraz=TERAZ)
    return conn


def _deklaracja(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO deklaracja (rodzaj, od, \"do\", numer_korekty, utworzono) "
        "VALUES ('JPK', '2027-01-01', '2027-01-31', 0, 'T')"
    )


def _wysylka(conn: sqlite3.Connection, polecenie: str) -> None:
    conn.execute(
        "INSERT INTO wysylka (id_polecenia, kanal, srodowisko, deklaracja_id, rozpoczeto, "
        "utworzono) VALUES (?, 'JPK', 'testowe', 1, '2027-01-02T10:00:00.000Z', 'T')",
        (polecenie,),
    )


def test_druga_proba_po_zakonczonej_przechodzi_a_druga_otwarta_odrzucona(
    tmp_path: Path,
) -> None:
    conn = _pelne_migracje(tmp_path)
    _deklaracja(conn)
    _wysylka(conn, "a" * 32)
    conn.execute(
        "UPDATE wysylka SET zakonczono = '2027-01-02T11:00:00.000Z', wynik = 'odrzucone' "
        "WHERE id_polecenia = ?",
        ("a" * 32,),
    )

    _wysylka(conn, "b" * 32)
    with pytest.raises(sqlite3.IntegrityError, match="baza.podmiana"):
        _wysylka(conn, "c" * 32)


# Kolejność parametrów jest ta sama dla obu tabel: id, kwota_gr, rodzaj_zapisu, koryguje_id,
# powod_korekty. `id` NULL daje wiersz z numerem z bazy, a podany id zastępuje wiersz. Zaplata ma
# jeszcze `faktura_sprzedazy_id` po `id`, bo CHECK wymaga dokładnie jednej faktury (sprzedaży albo zakupu).
_ZAPIS_SQL: dict[str, str] = {
    "wplata": (
        "INSERT INTO wplata (id, rodzaj, data, okres, kwota_gr, rodzaj_zapisu, koryguje_id, "
        "powod_korekty, utworzono) VALUES (?, 'podatek', '2027-01-10', '2027-01', ?, ?, ?, ?, 'T')"
    ),
    "zaplata": (
        "INSERT INTO zaplata (id, faktura_sprzedazy_id, data, kwota_gr, waluta, sposob, rodzaj_zapisu, koryguje_id, "
        "powod_korekty, utworzono) VALUES (?, ?, '2027-01-10', ?, 'PLN', 'wyciag', ?, ?, ?, 'T')"
    ),
}


def _faktura_sprzedazy(conn: sqlite3.Connection) -> int:
    # Szkic sprzedaży wystarcza jako cel klucza obcego zaplaty, bo zatwierdzenie tu nie jest potrzebne.
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy (seria, rodzaj, sprzedawca_nip, nabywca_rodzaj_id, nabywca_kraj, waluta, "
        "tryb_vat, usluga_budowlana, usluga_okresowa, faktura_do_paragonu, posrednik, potwierdzenie_wywozu, "
        "potwierdzono_9a, sumy_z_pozycji, utworzono) VALUES ('FV', 'VAT', '1234563218', 'nip', 'PL', 'PLN', 'vat', "
        "0, 0, 0, 0, 0, 0, 0, 'T')"
    )
    return int(kursor.lastrowid or 0)


def _zapis(
    conn: sqlite3.Connection,
    tabela: str,
    id_: int | None,
    kwota_gr: int,
    rodzaj_zapisu: str,
    koryguje_id: int | None = None,
    powod: str | None = None,
    zastap: bool = False,
    faktura_id: int | None = None,
) -> None:
    sql = _ZAPIS_SQL[tabela]
    if zastap:
        sql = sql.replace("INSERT INTO", "INSERT OR REPLACE INTO", 1)
    if tabela == "zaplata":
        conn.execute(sql, (id_, faktura_id, kwota_gr, rodzaj_zapisu, koryguje_id, powod))
    else:
        conn.execute(sql, (id_, kwota_gr, rodzaj_zapisu, koryguje_id, powod))


@pytest.mark.parametrize("tabela", ["wplata", "zaplata"])
def test_poprawka_po_stornie_przechodzi_a_drugie_storno_i_zamiana_odrzucone(
    tmp_path: Path, tabela: str
) -> None:
    conn = _pelne_migracje(tmp_path)
    faktura_id = _faktura_sprzedazy(conn)
    _zapis(conn, tabela, None, 100000, "pierwotny", faktura_id=faktura_id)
    _zapis(conn, tabela, None, -100000, "storno", 1, "Pomyłka", faktura_id=faktura_id)
    _zapis(conn, tabela, None, 120000, "poprawka", 1, "Poprawiona kwota", faktura_id=faktura_id)

    with pytest.raises(sqlite3.IntegrityError, match="baza.podmiana"):
        _zapis(conn, tabela, None, -100000, "storno", 1, "Pomyłka", faktura_id=faktura_id)
    with pytest.raises(sqlite3.IntegrityError, match="baza.podmiana"):
        _zapis(conn, tabela, 2, -100000, "storno", 1, "Pomyłka", zastap=True, faktura_id=faktura_id)
