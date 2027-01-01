"""Kontrola schematu: każde naruszenie z opisu ma tu próbę na bazie w pamięci. Dane są fikcyjne."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import replace

import pytest

from eliczydlo.silnik.baza.klasy import Klasa, Klucz, OpisTabeli
from eliczydlo.silnik.baza.kontrola_schematu import sprawdz
from eliczydlo.silnik.baza.wzorce import wyzwalacze
from tabele_probne import DDL, OPISY

# Tabele pozycji dostają własne opisy, bo `sprawdz` zgłasza tabelę bez opisu. Mają klasę
# rodzica, a ich wyzwłacze generuje opis rodzica, nie one same. Klucze wymieniają
# każdy UNIQUE, także częściowy z warunkiem i `cofa_id`.
STORNO = ("rodzaj_zapisu", "= 'storno'")
PELNE: dict[str, OpisTabeli] = {
    **OPISY,
    "probny_zapis": replace(
        OPISY["probny_zapis"],
        klucze=(Klucz(("rok", "lp")), Klucz(("koryguje_id",), gdy=(STORNO,))),
    ),
    "probny_przychod": replace(
        OPISY["probny_przychod"], klucze=(Klucz(("koryguje_id",), gdy=(STORNO,)),)
    ),
    "probny_decyzja": replace(OPISY["probny_decyzja"], klucze=(Klucz(("cofa_id",)),)),
    "zamkniecie": replace(OPISY["zamkniecie"], klucze=(Klucz(("cofa_id",)),)),
    "probny_zapis_kwota": OpisTabeli(
        klasa=Klasa.ZAPIS, tworzy="rdzen", klucze=(Klucz(("zapis_id", "kolumna")),)
    ),
    "probny_decyzja_punkt": OpisTabeli(
        klasa=Klasa.DECYZJA, tworzy="rdzen", klucze=(Klucz(("decyzja_id", "lp")),)
    ),
    "probny_dokument_pozycja": OpisTabeli(
        klasa=Klasa.DOKUMENT, tworzy="rdzen", klucze=(Klucz(("dokument_id", "lp")),)
    ),
    "probny_dokument_kwota": OpisTabeli(
        klasa=Klasa.DOKUMENT, tworzy="rdzen", klucze=(Klucz(("pozycja_id", "kolumna")),)
    ),
}


def _baza(ddl: str = DDL, tabele: Mapping[str, OpisTabeli] = PELNE) -> sqlite3.Connection:
    # Tak samo jak migracja: najpierw tabele, potem wyzwalacze z opisu.
    conn = sqlite3.connect(":memory:")
    conn.executescript(ddl)
    pozycje = {poz.tabela for opis in tabele.values() for poz in opis.pozycje}
    for tabela, opis in tabele.items():
        if tabela in pozycje:
            # Wyzwalacze pozycji generuje opis rodzica.
            continue
        kolumny = tuple(str(w[1]) for w in conn.execute(f"PRAGMA table_info({tabela})"))
        conn.executescript(wyzwalacze(tabela, opis, kolumny))
    return conn


def test_zgodna_baza_nie_ma_naruszen() -> None:
    assert sprawdz(_baza(), PELNE) == ()


def test_kolumna_real_daje_jeden_brak() -> None:
    ddl = DDL + (
        "CREATE TABLE probny_kurs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "kurs REAL, utworzono TEXT NOT NULL) STRICT;"
    )
    tabele = {**PELNE, "probny_kurs": OpisTabeli(klasa=Klasa.DZIENNIK, tworzy="rdzen")}
    uwagi = sprawdz(_baza(ddl, tabele), tabele)
    assert len(uwagi) == 1
    assert "kurs" in uwagi[0] and "REAL" in uwagi[0]


def test_usuniety_wyzwalacz_daje_jeden_brak() -> None:
    conn = _baza()
    conn.execute("DROP TRIGGER trg_probny_okno_okno_wstaw")
    uwagi = sprawdz(conn, PELNE)
    assert len(uwagi) == 1
    assert "trg_probny_okno_okno_wstaw" in uwagi[0]


def test_wyzwalacz_o_innym_tekscie_daje_jeden_brak() -> None:
    conn = _baza()
    conn.execute("DROP TRIGGER trg_probny_okno_okno_wstaw")
    conn.execute(
        "CREATE TRIGGER trg_probny_okno_okno_wstaw BEFORE INSERT ON probny_okno "
        "BEGIN SELECT 1; END"
    )
    uwagi = sprawdz(conn, PELNE)
    assert len(uwagi) == 1
    assert "różni się od wzorca" in uwagi[0]


def test_wyzwalacz_spoza_wzorca_i_wlasne_daje_jeden_brak() -> None:
    conn = _baza()
    conn.execute(
        "CREATE TRIGGER trg_probny_okno_reczny AFTER INSERT ON probny_okno "
        "BEGIN SELECT 1; END"
    )
    uwagi = sprawdz(conn, PELNE)
    assert len(uwagi) == 1
    assert "trg_probny_okno_reczny" in uwagi[0]


WLASNY_DDL = (
    "CREATE TABLE probny_wlasny (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "opis TEXT NOT NULL, utworzono TEXT NOT NULL) STRICT;"
)
WLASNY_WYZWALACZ = (
    "CREATE TRIGGER trg_probny_wlasny_reczny BEFORE DELETE ON probny_wlasny "
    "BEGIN SELECT RAISE(ABORT, 'baza.reczny|Ręczny wyzwalacz.'); END;"
)
WLASNE_TABELE = {
    **PELNE,
    "probny_wlasny": OpisTabeli(
        klasa=Klasa.DZIENNIK, tworzy="rdzen", wlasne=("trg_probny_wlasny_reczny",)
    ),
}


def test_wlasny_wyzwalacz_przechodzi() -> None:
    conn = _baza(DDL + WLASNY_DDL + WLASNY_WYZWALACZ, WLASNE_TABELE)
    assert sprawdz(conn, WLASNE_TABELE) == ()


def test_brak_wlasnego_wyzwalacza_daje_jeden_brak() -> None:
    conn = _baza(DDL + WLASNY_DDL, WLASNE_TABELE)
    uwagi = sprawdz(conn, WLASNE_TABELE)
    assert len(uwagi) == 1
    assert "trg_probny_wlasny_reczny" in uwagi[0]


def test_tabela_bez_opisu_daje_jeden_brak() -> None:
    ddl = DDL + (
        "CREATE TABLE probny_bez_opisu (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "utworzono TEXT NOT NULL) STRICT;"
    )
    uwagi = sprawdz(_baza(ddl), PELNE)
    assert len(uwagi) == 1
    assert "probny_bez_opisu" in uwagi[0]


def test_tabela_bez_strict_daje_jeden_brak() -> None:
    ddl = DDL + (
        "CREATE TABLE probny_zwykla (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "opis TEXT NOT NULL, utworzono TEXT NOT NULL);"
    )
    tabele = {**PELNE, "probny_zwykla": OpisTabeli(klasa=Klasa.DZIENNIK, tworzy="rdzen")}
    uwagi = sprawdz(_baza(ddl, tabele), tabele)
    assert len(uwagi) == 1
    assert "probny_zwykla" in uwagi[0] and "STRICT" in uwagi[0]


def test_now_w_definicji_daje_jeden_brak() -> None:
    ddl = DDL + (
        "CREATE TABLE probny_chwila (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "chwila TEXT NOT NULL DEFAULT 'now', utworzono TEXT NOT NULL) STRICT;"
    )
    tabele = {**PELNE, "probny_chwila": OpisTabeli(klasa=Klasa.DZIENNIK, tworzy="rdzen")}
    uwagi = sprawdz(_baza(ddl, tabele), tabele)
    assert len(uwagi) == 1
    assert "now" in uwagi[0]


def test_tabela_bez_utworzono_daje_jeden_brak() -> None:
    ddl = DDL + (
        "CREATE TABLE probny_bez_czasu (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "opis TEXT NOT NULL) STRICT;"
    )
    tabele = {**PELNE, "probny_bez_czasu": OpisTabeli(klasa=Klasa.DZIENNIK, tworzy="rdzen")}
    uwagi = sprawdz(_baza(ddl, tabele), tabele)
    assert len(uwagi) == 1
    assert "utworzono" in uwagi[0]


def test_widok_daje_jeden_brak() -> None:
    conn = _baza()
    conn.execute("CREATE VIEW probny_widok AS SELECT 1 AS x")
    uwagi = sprawdz(conn, PELNE)
    assert len(uwagi) == 1
    assert "probny_widok" in uwagi[0]


def test_tabele_techniczne_sa_pomijane() -> None:
    ddl = DDL + (
        "CREATE TABLE schemat_migracja (nazwa TEXT);"
        "CREATE TABLE przeniesienie_id (stare_id TEXT);"
        "CREATE TABLE przeniesienie_ksiag (ksiega TEXT);"
        "CREATE TABLE przeniesienie_dziennik (opis TEXT);"
    )
    assert sprawdz(_baza(ddl), PELNE) == ()


@pytest.mark.parametrize(
    "klucze",
    [
        pytest.param((Klucz(("rok", "lp")),), id="brak-czesciowego-indeksu"),
        pytest.param(
            (
                Klucz(("rok", "lp")),
                Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),
                Klucz(("zatwierdzono",)),
            ),
            id="nadmiar",
        ),
        pytest.param(
            (Klucz(("rok", "lp")), Klucz(("koryguje_id",))),
            id="warunek-czesciowego-indeksu-pominiety",
        ),
    ],
)
def test_klucze_rozne_od_indeksow_daja_jeden_brak(klucze: tuple[Klucz, ...]) -> None:
    # Wyzwalacze podmiany zależą od `klucze` i ich warunku, więc baza i opis muszą mieć to samo.
    tabele = {**PELNE, "probny_zapis": replace(PELNE["probny_zapis"], klucze=klucze)}
    uwagi = sprawdz(_baza(tabele=tabele), tabele)
    assert len(uwagi) == 1
    assert "probny_zapis" in uwagi[0] and "klucze" in uwagi[0]


# Wyrażenie w kluczu to `ifnull(kolumna, stała)`, jedyna postać, którą zna generator wyzwalaczy.
EXPR_DDL = (
    "CREATE TABLE probny_kod (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "kod TEXT NOT NULL, nazwa TEXT, utworzono TEXT NOT NULL) STRICT;"
    "CREATE UNIQUE INDEX uq_probny_kod ON probny_kod (kod, ifnull(nazwa, 0));"
)


def test_klucz_z_wyrazeniem_czytany_z_definicji_indeksu() -> None:
    tabele = {
        **PELNE,
        "probny_kod": OpisTabeli(
            klasa=Klasa.DZIENNIK, tworzy="rdzen", klucze=(Klucz(("kod", "ifnull(nazwa, 0)")),)
        ),
    }
    assert sprawdz(_baza(DDL + EXPR_DDL, tabele), tabele) == ()


def test_klucz_wyrazenia_zapisany_jak_kolumna_daje_jeden_brak() -> None:
    tabele = {
        **PELNE,
        "probny_kod": OpisTabeli(
            klasa=Klasa.DZIENNIK, tworzy="rdzen", klucze=(Klucz(("kod", "nazwa")),)
        ),
    }
    uwagi = sprawdz(_baza(DDL + EXPR_DDL, tabele), tabele)
    assert len(uwagi) == 1
    assert "probny_kod" in uwagi[0]
