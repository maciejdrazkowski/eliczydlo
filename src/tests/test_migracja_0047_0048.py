"""Migracje 0047 (CHECK `dokument.encja_typ` zna `wplata` i `umowa`) i
0048 (`umowa.zamknieta_dnia`).

0047 przebudowuje tabelę `dokument`, więc test podnosi bazę z WIERSZAMI
sprzed migracji: dane, `id`, łańcuch wersji, indeksy, wyzwalacz i klucze
obce innych tabel mają przetrwać, a kopie wskazane przez wpłatę albo
umowę dostają powiązanie."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core import db

_NIP = "1122003017"


def _katalog_do(numer: str, tmp_path):
    katalog = tmp_path / f"migracje_do_{numer[:4]}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] <= numer:  # migracje do `numer` WŁĄCZNIE
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _dokument(conn, sciezka, **kolumny):
    nazwy = ["rodzaj", "sciezka", "zrodlo", *kolumny]
    wartosci = ["inny", sciezka, "recznie", *kolumny.values()]
    return conn.execute(
        f"INSERT INTO dokument ({', '.join(nazwy)}) VALUES ({', '.join('?' * len(nazwy))})",
        wartosci,
    ).lastrowid


def _wplata(conn, dokument_id):
    return conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, dokument_id) "
        "VALUES ('zaliczka_pit', '2026-08-20', '2026-07', '1234.56', ?)",
        (dokument_id,),
    ).lastrowid


def _umowa(conn, dokument_id):
    return conn.execute(
        "INSERT INTO umowa (rodzaj, nazwa, data_wygasniecia, bezterminowa, dokument_id) "
        "VALUES ('polisa', 'OC', '2027-03-31', 0, ?)",
        (dokument_id,),
    ).lastrowid


@pytest.fixture
def stara(tmp_path):
    """Baza na 0046 z dokumentami: kopia wpłaty, kopia umowy, dokument
    zaksięgowany, łańcuch wersji, dokument wskazany przez dwie wpłaty i
    rozstrzygnięcie duplikatu (klucz obcy z innej tabeli)."""
    conn = db.polacz(tmp_path / "stara.db")
    db.migruj(conn, katalog=_katalog_do("0046", tmp_path))
    conn.execute(
        "INSERT OR REPLACE INTO podmiot (id, entity_id, nazwa) VALUES (1, ?, 'Testowa')",
        (_NIP,),
    )
    ids = {}
    ids["wpl_dok"] = _dokument(conn, "z/a.pdf", hash_sha256="h-a", data_dokumentu="2026-08-20")
    ids["wplata"] = _wplata(conn, ids["wpl_dok"])
    ids["umowa_dok"] = _dokument(conn, "z/b.pdf", hash_sha256="h-b", numer_dokumentu="POL/1")
    ids["umowa"] = _umowa(conn, ids["umowa_dok"])
    ids["faktura_dok"] = _dokument(
        conn, "f.xml", hash_sha256="h-f", encja_typ="srodek_trwaly", encja_id=7
    )
    ids["v1"] = _dokument(conn, "v1.pdf", hash_sha256="h-v1")
    ids["v2"] = _dokument(conn, "v2.pdf", hash_sha256="h-v2", wersja=2,
                          poprzednia_wersja_id=ids["v1"])
    ids["dwie_dok"] = _dokument(conn, "z/c.pdf", hash_sha256="h-c")
    _wplata(conn, ids["dwie_dok"])
    _wplata(conn, ids["dwie_dok"])
    conn.execute(
        "INSERT INTO rozstrzygniecie_duplikatu (dokument_a_id, dokument_b_id, rozstrzygniecie) "
        "VALUES (?, ?, 'nie_duplikat')",
        (ids["v1"], ids["v2"]),
    )
    conn.commit()
    yield conn, ids
    conn.close()


def test_0047_zachowuje_wiersze_i_wiaze_kopie(stara):
    conn, ids = stara
    przed = conn.execute(
        "SELECT id, rodzaj, sciezka, hash_sha256, wersja, poprzednia_wersja_id, "
        "data_dokumentu, numer_dokumentu, entity_id, dodano_ts FROM dokument ORDER BY id"
    ).fetchall()

    nowe = db.migruj(conn)

    assert nowe[:2] == ["0047_dokument_encja_wplata_umowa", "0048_umowa_zamknieta"]
    po = conn.execute(
        "SELECT id, rodzaj, sciezka, hash_sha256, wersja, poprzednia_wersja_id, "
        "data_dokumentu, numer_dokumentu, entity_id, dodano_ts FROM dokument ORDER BY id"
    ).fetchall()
    assert po == przed
    encje = {
        w[0]: (w[1], w[2])
        for w in conn.execute("SELECT id, encja_typ, encja_id FROM dokument")
    }
    assert encje[ids["wpl_dok"]] == ("wplata", ids["wplata"])
    assert encje[ids["umowa_dok"]] == ("umowa", ids["umowa"])
    assert encje[ids["faktura_dok"]] == ("srodek_trwaly", 7)  # nietknięte
    assert encje[ids["v1"]] == (None, None)
    # Dwie wpłaty, jeden plik — niejednoznaczne, zostaje bez encji.
    assert encje[ids["dwie_dok"]] == (None, None)


def test_0047_odtwarza_indeksy_wyzwalacz_i_klucze_obce(stara):
    conn, ids = stara
    db.migruj(conn)

    obiekty = {
        w[0]
        for w in conn.execute(
            "SELECT name FROM sqlite_master WHERE tbl_name = 'dokument' "
            "AND type IN ('index', 'trigger') AND name NOT LIKE 'sqlite_%'"
        )
    }
    assert obiekty == {
        "idx_dokument_hash",
        "idx_dokument_nr_ksef",
        "idx_dokument_numer_kontrahent",
        "idx_dokument_encja",
        "idx_dokument_wersja",
        "trg_dokument_entity_id",
    }
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert not conn.execute(
        "SELECT name FROM sqlite_master WHERE sql LIKE '%_dokument_0047%'"
    ).fetchall()
    for tabela in ("wplata", "umowa", "rozstrzygniecie_duplikatu"):
        cele = {w[2] for w in conn.execute(f"PRAGMA foreign_key_list({tabela})")}
        assert "dokument" in cele, tabela
    # Unikalny skrót dalej działa, wyzwalacz znakuje podmiot.
    with pytest.raises(sqlite3.IntegrityError):
        _dokument(conn, "x.pdf", hash_sha256="h-a")
    nowy = _dokument(conn, "y.pdf", hash_sha256="h-y")
    assert conn.execute("SELECT entity_id FROM dokument WHERE id = ?", (nowy,)).fetchone()[0] == _NIP
    # Klucz obcy wpłaty dalej wskazuje `dokument`, nie tabelę tymczasową.
    with pytest.raises(sqlite3.IntegrityError):
        _wplata(conn, 999999)


def test_0047_check_przyjmuje_wplate_i_umowe_odrzuca_obce(tmp_path):
    conn = db.polacz(tmp_path / "swieza.db")
    db.migruj(conn)
    for typ in ("wplata", "umowa"):
        _dokument(conn, f"{typ}.pdf", encja_typ=typ, encja_id=1)
    with pytest.raises(sqlite3.IntegrityError):
        _dokument(conn, "zly.pdf", encja_typ="cos_innego", encja_id=1)
    conn.close()


@pytest.mark.parametrize("usun_wszystko", [False, True])
def test_0047_nie_cofa_licznika_id_usunietego_dokumentu(tmp_path, usun_wszystko):
    """`DROP TABLE dokument` kasuje wiersz licznika AUTOINCREMENT; bez
    przeniesienia `id` usuniętego dokumentu o największym numerze wracałoby
    do obiegu (tu: także gdy tabela jest po usunięciach pusta)."""
    conn = db.polacz(tmp_path / "licznik.db")
    db.migruj(conn, katalog=_katalog_do("0046", tmp_path))
    pierwszy = _dokument(conn, "a.pdf", hash_sha256="h-1")
    ostatni = _dokument(conn, "b.pdf", hash_sha256="h-2")
    najwiekszy = _dokument(conn, "c.pdf", hash_sha256="h-3")
    assert (pierwszy, ostatni, najwiekszy) == (1, 2, 3)
    conn.execute("DELETE FROM dokument WHERE id = ?", (najwiekszy,))
    if usun_wszystko:
        conn.execute("DELETE FROM dokument")
    conn.commit()

    db.migruj(conn)

    assert conn.execute(
        "SELECT seq FROM sqlite_sequence WHERE name = 'dokument'"
    ).fetchall() == [(3,)]
    assert not conn.execute(
        "SELECT 1 FROM sqlite_sequence WHERE name LIKE '%0047%'"
    ).fetchall()
    assert _dokument(conn, "d.pdf", hash_sha256="h-4") == 4
    conn.close()


def test_0047_naruszenie_klucza_obcego_przerywa_migracje(tmp_path):
    """Kontrola kluczy obcych biegnie przed COMMIT i naprawdę odmawia:
    migracja nie zostaje zapisana, `dokument` zostaje stary, połączenie
    wraca do `foreign_keys = ON` i bez otwartej transakcji."""
    conn = db.polacz(tmp_path / "zepsuta.db")
    db.migruj(conn, katalog=_katalog_do("0046", tmp_path))
    _dokument(conn, "a.pdf", hash_sha256="h-1")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    _wplata(conn, 999999)  # wpłata wskazuje dokument, którego nie ma
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")

    with pytest.raises(BazaError, match="klucz_obcy_wskazuje") as odmowa:
        db.migruj(conn)

    assert odmowa.value.kod == "baza.migracja_nieudana"
    assert isinstance(odmowa.value.__cause__, sqlite3.IntegrityError)
    assert "0047_dokument_encja_wplata_umowa" not in db.zastosowane_migracje(conn)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert not conn.in_transaction
    assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 1
    assert not conn.execute("SELECT name FROM sqlite_master WHERE sql LIKE '%_dokument_0047%'").fetchall()
    with pytest.raises(sqlite3.IntegrityError):  # stary CHECK dalej obowiązuje
        _dokument(conn, "w.pdf", encja_typ="wplata", encja_id=1)
    conn.close()


def test_0048_umowy_sprzed_migracji_sa_otwarte(tmp_path):
    conn = db.polacz(tmp_path / "u.db")
    db.migruj(conn, katalog=_katalog_do("0047", tmp_path))
    umowa_id = _umowa(conn, None)
    conn.commit()

    assert "0048_umowa_zamknieta" in db.migruj(conn)

    assert conn.execute(
        "SELECT nazwa, zamknieta_dnia FROM umowa WHERE id = ?", (umowa_id,)
    ).fetchone() == ("OC", None)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE umowa SET zamknieta_dnia = '28.10.2026' WHERE id = ?", (umowa_id,))
    conn.execute("UPDATE umowa SET zamknieta_dnia = '2026-10-28' WHERE id = ?", (umowa_id,))
    conn.close()


def test_0047_osierocony_wiersz_w_niezwiazanej_tabeli_nie_blokuje_migracji(tmp_path):
    """Kontrola kluczy obcych obejmuje tabele z kluczem obcym na `dokument`;
    osierocony wiersz gdzie indziej (tu: `weryfikacja_rachunku` wskazuje
    nieistniejącą fakturę zakupu) nie jest sprawą tej migracji.
    """
    conn = db.polacz(tmp_path / "osierocona.db")
    db.migruj(conn, katalog=_katalog_do("0046", tmp_path))
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, "
        "data_sprawdzenia, faktura_zakupu_id) VALUES ('1', '2', '2', '2026-10-28', 999999)"
    )
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")
    assert conn.execute("PRAGMA foreign_key_check").fetchall() != []

    nowe = db.migruj(conn)

    assert "0047_dokument_encja_wplata_umowa" in nowe
    conn.close()


def test_migruj_po_bledzie_przywraca_foreign_keys_sprzed_migracji(tmp_path):
    """Połączenie, które zaczęło z `foreign_keys = OFF`, nie dostaje ON po
    nieudanej migracji."""
    conn = db.polacz(tmp_path / "off.db")
    db.migruj(conn, katalog=_katalog_do("0046", tmp_path))
    conn.execute("PRAGMA foreign_keys = OFF")
    _wplata(conn, 999999)  # wpłata wskazuje dokument, którego nie ma
    conn.commit()

    with pytest.raises(BazaError, match="klucz_obcy_wskazuje") as odmowa:
        db.migruj(conn)

    assert odmowa.value.kod == "baza.migracja_nieudana"
    assert isinstance(odmowa.value.__cause__, sqlite3.IntegrityError)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 0
    assert not conn.in_transaction
    conn.close()


def test_migruj_wycofuje_cala_migracje_z_begin_po_bledzie(tmp_path):
    """Skrypt w BEGIN/COMMIT zostaje cofnięty w całości, gdy któraś instrukcja
    zawiedzie, i nie trafia do `schema_migrations`."""
    katalog = tmp_path / "wlasne"
    katalog.mkdir()
    (katalog / "0001_a.sql").write_text(
        "BEGIN;\nCREATE TABLE a (x INTEGER);\nINSERT INTO nie_ma_takiej (x) VALUES (1);\nCOMMIT;\n",
        encoding="utf-8",
        newline="\n",
    )
    conn = db.polacz(tmp_path / "w.db")

    with pytest.raises(sqlite3.OperationalError):
        db.migruj(conn, katalog=katalog)

    assert not conn.in_transaction
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'a'").fetchall()
    assert db.zastosowane_migracje(conn) == set()
    conn.close()


@pytest.mark.parametrize("numer", ["0041", "0042", "0043", "0044", "0045", "0046", "0047"])
def test_migracje_wielu_instrukcji_biegna_w_jednej_transakcji(numer):
    """Migracje 0041-0047 mają kilka instrukcji i otwierają transakcję
    jawnie (BEGIN/COMMIT), jak 0030-0040 — bez tego błąd w środku zostawiałby
    skrypt zastosowany w połowie."""
    (plik,) = [p for p in db.dostepne_migracje() if p.stem.startswith(numer)]
    instrukcje = {
        w.strip().upper()
        for w in plik.read_text(encoding="utf-8").splitlines()
        if not w.lstrip().startswith("--")
    }
    assert "BEGIN;" in instrukcje
    assert "COMMIT;" in instrukcje


def test_migruj_po_sukcesie_zostawia_foreign_keys_takie_jak_przed(tmp_path):
    """0047 kończy się `PRAGMA foreign_keys = ON`; połączenie, które zaczęło
    z OFF, wraca do OFF po pętli."""
    conn = db.polacz(tmp_path / "off.db")
    db.migruj(conn, katalog=_katalog_do("0046", tmp_path))
    conn.execute("PRAGMA foreign_keys = OFF")

    nowe = db.migruj(conn)

    assert "0047_dokument_encja_wplata_umowa" in nowe
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 0
    assert not conn.in_transaction
    conn.close()


def test_0047_sierota_w_innym_kluczu_tych_samych_tabel_nie_blokuje_migracji(tmp_path):
    """`pragma_foreign_key_check('dekret')` łapie też `dekret.storno_do_dekretu_id`
    i `dekret.okres_id`; kontrola 0047 liczy tylko klucze na `dokument`."""
    conn = db.polacz(tmp_path / "dekret.db")
    db.migruj(conn, katalog=_katalog_do("0046", tmp_path))
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania, opis, "
        "storno_do_dekretu_id) VALUES (999999, 1, '2026-10-01', '2026-10-01', 'x', 888888)"
    )
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")
    assert conn.execute("PRAGMA foreign_key_check('dekret')").fetchall() != []

    nowe = db.migruj(conn)

    assert "0047_dokument_encja_wplata_umowa" in nowe
    conn.close()


@pytest.mark.parametrize("z_begin", [True, False], ids=["z_begin", "bez_begin"])
def test_migruj_wpis_i_zmiany_migracji_sa_razem_albo_wcale(tmp_path, z_begin):
    """Awaria zapisu do `schema_migrations` po skrypcie (tu: wyzwalacz
    odrzucający INSERT) cofa także zmiany skryptu — inaczej powtórka
    `ALTER TABLE ADD COLUMN` padałaby na `duplicate column`.
    """
    skrypt = "CREATE TABLE a (x INTEGER);\nALTER TABLE a ADD COLUMN y INTEGER;\n"
    if z_begin:
        skrypt = f"BEGIN;\n{skrypt}COMMIT;\n"
    katalog = tmp_path / "wlasne"
    katalog.mkdir()
    (katalog / "0001_a.sql").write_text(skrypt, encoding="utf-8", newline="\n")
    conn = db.polacz(tmp_path / "w.db")
    db.zastosowane_migracje(conn)  # tworzy schema_migrations
    conn.execute(
        "CREATE TRIGGER pada_wpis BEFORE INSERT ON schema_migrations "
        "BEGIN SELECT RAISE(ABORT, 'awaria zapisu wpisu'); END"
    )

    with pytest.raises(BazaError, match="awaria zapisu wpisu"):
        db.migruj(conn, katalog=katalog)

    assert not conn.in_transaction
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'a'").fetchall()
    assert db.zastosowane_migracje(conn) == set()

    conn.execute("DROP TRIGGER pada_wpis")
    assert db.migruj(conn, katalog=katalog) == ["0001_a"]  # powtórka przechodzi
    assert db.zastosowane_migracje(conn) == {"0001_a"}
    assert [r[1] for r in conn.execute("PRAGMA table_info(a)")] == ["x", "y"]
    conn.close()


def test_migracja_naruszajaca_unique_daje_odmowe_bazy_bez_slowa_uszkodzony(tmp_path):
    """Surowy `IntegrityError` z migracji ma wyjść jako odmowa `BazaError` z kodem
    i treścią, która mówi, że baza została wycofana. Ekran nie ma tu nazywać bazy uszkodzoną."""
    katalog = tmp_path / "unique"
    katalog.mkdir()
    (katalog / "0001_a.sql").write_text(
        "BEGIN;\nCREATE TABLE a (x INTEGER UNIQUE);\n"
        "INSERT INTO a (x) VALUES (1);\nINSERT INTO a (x) VALUES (1);\nCOMMIT;\n",
        encoding="utf-8",
        newline="\n",
    )
    conn = db.polacz(tmp_path / "unique.db")

    with pytest.raises(BazaError) as odmowa:
        db.migruj(conn, katalog=katalog)

    assert odmowa.value.kod == "baza.migracja_nieudana"
    assert "uszkodzony" not in str(odmowa.value)
    assert "zrzutem sprzed pierwszej próby" in str(odmowa.value)
    assert "wycofana" in str(odmowa.value)
    assert isinstance(odmowa.value.__cause__, sqlite3.IntegrityError)
    assert not conn.in_transaction
    assert db.zastosowane_migracje(conn) == set()
    conn.close()


def test_migracja_po_czesciowym_zapisie_mowi_ktore_sa_zapisane(tmp_path):
    """Każda migracja idzie we własnej transakcji. Gdy druga w przebiegu padnie, pierwsza jest już
    zapisana i zostaje. Odmowa ma to powiedzieć wprost i nie może mówić o wycofaniu całej bazy."""
    katalog = tmp_path / "czesciowo"
    katalog.mkdir()
    (katalog / "0001_a.sql").write_text(
        "BEGIN;\nCREATE TABLE a (x INTEGER);\nCOMMIT;\n", encoding="utf-8", newline="\n"
    )
    (katalog / "0002_b.sql").write_text(
        "BEGIN;\nCREATE TABLE b (x INTEGER UNIQUE);\n"
        "INSERT INTO b (x) VALUES (1);\nINSERT INTO b (x) VALUES (1);\nCOMMIT;\n",
        encoding="utf-8",
        newline="\n",
    )
    conn = db.polacz(tmp_path / "czesciowo.db")

    with pytest.raises(BazaError) as odmowa:
        db.migruj(conn, katalog=katalog)

    assert odmowa.value.kod == "baza.migracja_czesciowa"
    assert isinstance(odmowa.value.__cause__, sqlite3.IntegrityError)
    assert "0001_a" in str(odmowa.value)
    assert "wycofana" not in str(odmowa.value)
    assert "zrzutem sprzed pierwszej próby" in str(odmowa.value)
    assert db.zastosowane_migracje(conn) == {"0001_a"}
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'a'").fetchone() is not None
    conn.close()
