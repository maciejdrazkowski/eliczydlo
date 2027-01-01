"""`uslugi.przeniesienie` i polecenia `serwis`.

Baza testowa ma ścieżki w stylu laptopa (`E:\\eliczydlo\\...`),
a przepisanie idzie na korzeń serwera (`/var/lib/eliczydlo`). Asercje
sprawdzają wartości w tabelach i wiersze `dziennik_zdarzen`, nie napisy.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import PrzeniesienieError
from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksef.pull import _sciezka_wzgledna
from eliczydlo.uslugi import przeniesienie
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

MIGRACJE = Path(przeniesienie.__file__).resolve().parents[1] / "core" / "migrations"

LAPTOP = "E:\\eliczydlo"
SERWER = "/var/lib/eliczydlo"


# ---------------------------------------------------------------------
# Lista kolumn: PRAGMA table_info kontra grep migracji
# ---------------------------------------------------------------------


def _kolumny_z_migracji() -> set[tuple[str, str]]:
    """Kolumny `sciezka`/`sciezka_*` odtworzone z TEKSTU migracji.

    Symulacja tylko tych instrukcji, które zmieniają zbiór tabel i
    kolumn: `CREATE TABLE`, `ALTER TABLE … RENAME TO`, `ALTER TABLE … ADD
    COLUMN`, `DROP TABLE`. Widoki się nie liczą (`CREATE VIEW`)."""
    tabele: dict[str, set[str]] = {}
    for plik in sorted(MIGRACJE.glob("*.sql")):
        tekst = re.sub(r"--[^\n]*", "", plik.read_bytes().decode("utf-8"))
        for instrukcja in tekst.split(";"):
            if m := re.search(
                r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s*\((.*)",
                instrukcja,
                re.S | re.I,
            ):
                nazwa, cialo = m.group(1), m.group(2)
                if nazwa in tabele and re.search(r"IF\s+NOT\s+EXISTS", instrukcja, re.I):
                    continue
                tabele[nazwa] = {
                    k.group(1)
                    for k in re.finditer(r"^\s*(sciezka(?:_\w+)?)\s+\w+", cialo, re.M)
                }
            elif m := re.search(
                r"ALTER\s+TABLE\s+(\w+)\s+RENAME\s+TO\s+(\w+)", instrukcja, re.I
            ):
                tabele[m.group(2)] = tabele.pop(m.group(1), set())
            elif m := re.search(
                r"ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(sciezka(?:_\w+)?)\s", instrukcja, re.I
            ):
                tabele.setdefault(m.group(1), set()).add(m.group(2))
            elif m := re.search(r"DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?(\w+)", instrukcja, re.I):
                tabele.pop(m.group(1), None)
    return {(t, k) for t, kolumny in tabele.items() for k in kolumny}


def test_kolumny_z_pragma_rowne_grepowi_migracji(tmp_path):
    conn = db.polacz(tmp_path / "k.db")
    db.migruj(conn)
    try:
        z_bazy = set(przeniesienie.kolumny_sciezek(conn))
    finally:
        conn.close()
    z_migracji = _kolumny_z_migracji()
    assert z_bazy == z_migracji
    # Kotwica: dwie kolumny, które muszą być w schemacie.
    assert ("dokument", "sciezka") in z_bazy
    assert ("faktura_zakupu", "sciezka_xml") in z_bazy


# ---------------------------------------------------------------------
# Przepisanie
# ---------------------------------------------------------------------


def _cfg(katalog: Path, *, biezace: str | None = "20_BIEZACE") -> Konfiguracja:
    sciezki = {"baza_danych": "k.db", "eksport": "eksport"}
    if biezace is not None:
        sciezki["biezace"] = biezace
    return Konfiguracja(
        katalog_glowny=katalog,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": sciezki,
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "k.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    for sciezka in (
        f"{LAPTOP}\\20_BIEZACE\\2026\\koszty\\a.xml",
        f"{LAPTOP}\\dane\\eksport\\x.csv",
        "C:\\Users\\ktos\\Pobrane\\obcy.pdf",
        "E:\\eliczydlo\\20_BIEZACE\\2026\\b.pdf",
    ):
        polaczenie.execute(
            "INSERT INTO dokument (rodzaj, sciezka, zrodlo) VALUES ('inny', ?, 'recznie')",
            (sciezka,),
        )
    polaczenie.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             netto, vat, brutto, status, sciezka_xml, sciezka_pdf)
        VALUES ('FS/2026/1', 2026, 1, '2026-01-15', '2222222222', 'Nabywca',
                '100.00', '23.00', '123.00', 'wyslana', ?, ?)
        """,
        (
            f"{LAPTOP}\\20_BIEZACE\\2026\\sprzedaz\\FS1.xml",
            f"{LAPTOP}\\20_BIEZACE\\2026\\sprzedaz\\FS1.pdf",
        ),
    )
    polaczenie.commit()
    yield polaczenie
    polaczenie.close()


def _liczba_dziennika(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0])


def _sciezki(conn: sqlite3.Connection) -> list[str]:
    wynik = [w[0] for w in conn.execute("SELECT sciezka FROM dokument ORDER BY id")]
    wynik += list(conn.execute("SELECT sciezka_xml, sciezka_pdf FROM faktura_sprzedazy").fetchone())
    return wynik


def test_proba_liczy_trzy_kategorie_i_nie_zmienia_bazy(tmp_path, conn):
    przed_sciezki, przed_dziennik = _sciezki(conn), _liczba_dziennika(conn)

    wynik = przeniesienie.przepisz_sciezki(
        _cfg(tmp_path), conn, LAPTOP, SERWER, kontekst=kontekst_testowy()
    )

    assert wynik.proba is True
    assert (wynik.pod_biezacymi, wynik.pod_repo, wynik.poza_repo) == (4, 1, 1)
    assert wynik.juz_pod_celem == 0
    assert wynik.zmienione_wiersze == 4
    assert wynik.przyklady_poza_repo == ("dokument.sciezka#3: C:\\Users\\ktos\\Pobrane\\obcy.pdf",)
    assert _sciezki(conn) == przed_sciezki
    assert _liczba_dziennika(conn) == przed_dziennik


def test_wykonanie_przepisuje_prefiks_i_zapisuje_wiersz_dziennika_na_wiersz(tmp_path, conn):
    przed_dziennik = _liczba_dziennika(conn)

    wynik = przeniesienie.przepisz_sciezki(
        _cfg(tmp_path), conn, LAPTOP, SERWER, kontekst=kontekst_testowy(), proba=False
    )

    assert wynik.zmienione_wiersze == 4
    assert _sciezki(conn) == [
        f"{SERWER}/20_BIEZACE/2026/koszty/a.xml",
        f"{SERWER}/dane/eksport/x.csv",
        "C:\\Users\\ktos\\Pobrane\\obcy.pdf",
        f"{SERWER}/20_BIEZACE/2026/b.pdf",
        f"{SERWER}/20_BIEZACE/2026/sprzedaz/FS1.xml",
        f"{SERWER}/20_BIEZACE/2026/sprzedaz/FS1.pdf",
    ]
    wpisy = conn.execute(
        "SELECT encja, encja_id, dane_przed, dane_po, source FROM dziennik_zdarzen "
        "WHERE operacja = ? ORDER BY id",
        (przeniesienie.OPERACJA_PRZEPISANIA,),
    ).fetchall()
    assert _liczba_dziennika(conn) == przed_dziennik + 4
    assert len(wpisy) == 4
    faktura = [w for w in wpisy if w[0] == "faktura_sprzedazy"]
    assert len(faktura) == 1, "dwie kolumny jednego wiersza to jeden wpis"
    assert "sciezka_xml" in faktura[0][3] and "sciezka_pdf" in faktura[0][3]
    assert all(w[4] == "test" for w in wpisy)

    drugi = przeniesienie.przepisz_sciezki(
        _cfg(tmp_path), conn, LAPTOP, SERWER, kontekst=kontekst_testowy(), proba=False
    )
    assert drugi.zmienione_wiersze == 0
    assert drugi.juz_pod_celem == 5
    assert _liczba_dziennika(conn) == przed_dziennik + 4


def test_wykonanie_jest_jedna_transakcja(tmp_path, conn):
    """Awaria na ostatnim wierszu cofa wszystkie wcześniejsze i ich wpisy."""
    conn.execute(
        "CREATE TRIGGER straz BEFORE UPDATE OF sciezka_xml ON faktura_sprzedazy "
        "BEGIN SELECT RAISE(ABORT, 'straz testu'); END"
    )
    conn.commit()
    przed_sciezki, przed_dziennik = _sciezki(conn), _liczba_dziennika(conn)

    with pytest.raises(sqlite3.IntegrityError):
        przeniesienie.przepisz_sciezki(
            _cfg(tmp_path), conn, LAPTOP, SERWER, kontekst=kontekst_testowy(), proba=False
        )

    assert _sciezki(conn) == przed_sciezki
    assert _liczba_dziennika(conn) == przed_dziennik


def test_brak_klucza_biezace_to_odmowa(tmp_path, conn):
    with pytest.raises(PrzeniesienieError, match="biezace"):
        przeniesienie.przepisz_sciezki(
            _cfg(tmp_path, biezace=None), conn, LAPTOP, SERWER, kontekst=kontekst_testowy()
        )


def test_sprawdz_pliki_liczy_istniejace(tmp_path, conn):
    przeniesienie.przepisz_sciezki(
        _cfg(tmp_path), conn, LAPTOP, str(tmp_path), kontekst=kontekst_testowy(), proba=False
    )
    plik = tmp_path / "20_BIEZACE" / "2026" / "koszty" / "a.xml"
    plik.parent.mkdir(parents=True)
    plik.write_bytes(b"<a/>")

    stan = przeniesienie.sprawdz_pliki(_cfg(tmp_path), conn)

    assert (stan.istnieje, stan.nie_istnieje) == (1, 5)
    assert ("dokument", "sciezka", 1, plik.as_posix()) not in stan.brakujace


# ---------------------------------------------------------------------
# CLI: serwis przepisz-sciezki / sprawdz-pliki
# ---------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "20_BIEZACE"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n',
        encoding="utf-8",
        newline="\n",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _dokument(repo: Path, sciezka: str) -> None:
    assert _uruchom(repo, "diagnostyka", "stan") == 0  # zakłada i migruje bazę
    conn = sqlite3.connect(repo / "dane" / "k.db")
    try:
        conn.execute(
            "INSERT INTO dokument (rodzaj, sciezka, zrodlo) VALUES ('inny', ?, 'recznie')",
            (sciezka,),
        )
        conn.commit()
    finally:
        conn.close()


def _wartosc(repo: Path) -> str:
    conn = sqlite3.connect(repo / "dane" / "k.db")
    try:
        return str(conn.execute("SELECT sciezka FROM dokument").fetchone()[0])
    finally:
        conn.close()


def test_cli_proba_i_wykonanie(repo, capsys):
    _dokument(repo, f"{LAPTOP}\\20_BIEZACE\\2026\\a.pdf")
    capsys.readouterr()

    assert _uruchom(repo, "serwis", "przepisz-sciezki", "--z", LAPTOP, "--na", str(repo)) == 0
    assert "pod katalogiem bieżącym: 1" in capsys.readouterr().out
    assert _wartosc(repo).startswith(LAPTOP)

    assert _uruchom(
        repo, "serwis", "przepisz-sciezki", "--z", LAPTOP, "--na", str(repo), "--wykonaj"
    ) == 0
    assert _wartosc(repo) == f"{repo.as_posix()}/20_BIEZACE/2026/a.pdf"

    assert _uruchom(repo, "serwis", "sprawdz-pliki") == 1
    plik = repo / "20_BIEZACE" / "2026" / "a.pdf"
    plik.parent.mkdir(parents=True)
    plik.write_bytes(b"%PDF")
    capsys.readouterr()
    assert _uruchom(repo, "serwis", "sprawdz-pliki") == 0
    assert "nie istnieje: 0" in capsys.readouterr().out


# ---------------------------------------------------------------------
# `_sciezka_wzgledna` na ścieżce linuksowej (faktury-zakup.csv
# z serwera równa się laptopowemu)
# ---------------------------------------------------------------------


def test_sciezka_wzgledna_na_sciezce_linuksowej():
    cfg = _cfg(Path(SERWER))
    wartosc = f"{SERWER}/20_BIEZACE/2026/koszty/5250001009-FV_1.xml"
    assert _sciezka_wzgledna(cfg, wartosc) == "20_BIEZACE/2026/koszty/5250001009-FV_1.xml"


def test_sciezka_wzgledna_spoza_korzenia_zostaje_bez_zmian():
    cfg = _cfg(Path(SERWER))
    assert _sciezka_wzgledna(cfg, "/opt/inne/a.xml") == "/opt/inne/a.xml"


def test_zagniezdzone_korzenie_przepisuja_wiersze_pod_zrodlem(tmp_path):
    """`--na` jest nadkatalogiem `--z`. Wiersze pod `z` muszą się przepisać, a nie wpaść do
    `juz_pod_celem`. Ręcznie, 4 wiersze: pod `app`/20_BIEZACE (pod_biezacymi), pod `app`/dane
    (pod_repo), pod `na`/20_BIEZACE (już przepisany, juz_pod_celem) i `/opt/obcy` (poza_repo).
    Zmienione wiersze: 2."""
    conn = db.polacz(tmp_path / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    z, na = "/var/lib/eliczydlo/app", "/var/lib/eliczydlo"
    for sciezka in (
        f"{z}/20_BIEZACE/2026/a.xml",
        f"{z}/dane/eksport/x.csv",
        f"{na}/20_BIEZACE/2026/b.xml",
        "/opt/obcy/c.pdf",
    ):
        conn.execute(
            "INSERT INTO dokument (rodzaj, sciezka, zrodlo) VALUES ('inny', ?, 'recznie')",
            (sciezka,),
        )
    conn.commit()
    try:
        proba = przeniesienie.przepisz_sciezki(_cfg(tmp_path), conn, z, na, kontekst=kontekst_testowy())
        assert (proba.pod_biezacymi, proba.pod_repo, proba.poza_repo, proba.juz_pod_celem) == (1, 1, 1, 1)
        assert proba.zmienione_wiersze == 2

        wykonanie = przeniesienie.przepisz_sciezki(
            _cfg(tmp_path), conn, z, na, kontekst=kontekst_testowy(), proba=False
        )
        assert wykonanie.zmienione_wiersze == 2
        assert [w[0] for w in conn.execute("SELECT sciezka FROM dokument ORDER BY id")] == [
            f"{na}/20_BIEZACE/2026/a.xml",
            f"{na}/dane/eksport/x.csv",
            f"{na}/20_BIEZACE/2026/b.xml",
            "/opt/obcy/c.pdf",
        ]
    finally:
        conn.close()
