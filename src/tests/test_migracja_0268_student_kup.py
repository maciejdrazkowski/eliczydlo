"""Migracja 0268: student do 26 lat na zleceniu bez kodu tytułu i kolumny pomniejszenia/KUP przy pozycji.

Przebudowa `umowa_placowa` idzie przez nową tabelę, więc test podnosi bazę do 0267 z WIERSZAMI każdego
rodzaju umowy (także z kolumnami dopisanymi po 0149: `ppk_rezygnacja`, `pit2_platnikow`, `wniosek_31c`,
`dzielo_na_rzecz_pracodawcy`), uruchamia 0268 i sprawdza, że każdy wiersz i każda kolumna wróciły bez zmiany,
poza kodem tytułu i zakresem studenta. Dzieci wskazujące tabelę (`zakres_skladek_umowy`) mają zostać
poprawnie powiązane po zmianie nazwy."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db
from tests.stare_fikstury import oznacz_podmiot


def _katalog_do_0267(tmp_path):
    return _katalog_przed(tmp_path, "0268")


def _katalog_przed(tmp_path, numer):
    katalog = tmp_path / f"migracje_przed_{numer}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < numer:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _osoba(conn, imie: str, pesel: str) -> int:
    return conn.execute(
        "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) VALUES (?, 'Testowa', ?, 'pracownik')",
        (imie, pesel),
    ).lastrowid


def _umowa(conn, osoba: int, **kolumny) -> int:
    nazwy = ["ubezpieczony_id", *kolumny]
    wartosci = [osoba, *kolumny.values()]
    return conn.execute(
        f"INSERT INTO umowa_placowa ({', '.join(nazwy)}) VALUES ({', '.join('?' * len(nazwy))})",
        wartosci,
    ).lastrowid


def _dane_przed_0268(conn):
    """Po jednym wierszu każdego rodzaju, student w środku i zakres składek jako wiersze dzieci.

    Podmiot zapisany przed wierszami: wyzwalacz `trg_umowa_placowa_entity_id` nadaje każdej umowie niepusty
    `entity_id`, więc gubienie tej kolumny przy przebudowie daje czerwony test."""
    oznacz_podmiot(conn)
    pracownik = _osoba(conn, "Anna", "85122000011")
    student = _osoba(conn, "Ewa", "05261500014")
    zleceniobiorca = _osoba(conn, "Jan", "90010100015")
    powolanie = _osoba(conn, "Piotr", "70050500019")
    dzielo = _osoba(conn, "Ola", "88020200018")

    id_pracownika = _umowa(
        conn, pracownik, rodzaj="umowa_o_prace", obowiazuje_od="2026-01-01", wynagradzany=1,
        kod_tytulu="011000", kup="podstawowe", pit2=1, ppk="nie_uczestniczy", wymiar_etatu="1/2",
        pit2_platnikow=2, wniosek_31c=1, ppk_rezygnacja="2026-01-15",
    )
    id_studenta = _umowa(
        conn, student, rodzaj="umowa_zlecenia", obowiazuje_od="2026-01-01", obowiazuje_do="2026-06-30",
        wynagradzany=1, kod_tytulu="041100", kup="procent20", pit2=0, ppk="nie_uczestniczy",
        oswiadczenie_innego_tytulu="student_do_26", oswiadczenie_data="2026-01-01",
    )
    id_zleceniobiorcy = _umowa(
        conn, zleceniobiorca, rodzaj="umowa_zlecenia", obowiazuje_od="2026-01-01", wynagradzany=1,
        kod_tytulu="041100", kup="procent20", pit2=0, ppk="nie_uczestniczy",
    )
    id_powolania = _umowa(
        conn, powolanie, rodzaj="powolanie", obowiazuje_od="2026-01-01", wynagradzany=1,
        kod_tytulu="225000", kup="podstawowe", pit2=0, ppk="nie_uczestniczy", zarzad_inny_platnik=1,
    )
    id_dziela = _umowa(
        conn, dzielo, rodzaj="umowa_o_dzielo", obowiazuje_od="2026-01-01", wynagradzany=1,
        kod_tytulu=None, kup="tworca", pit2=0, ppk="nie_uczestniczy", dzielo_na_rzecz_pracodawcy=0,
    )
    zakresy = {
        id_pracownika: ("chorobowe", "emerytalne", "rentowe", "wypadkowe", "zdrowotne"),
        id_studenta: ("zdrowotne",),
        id_zleceniobiorcy: ("emerytalne", "rentowe", "wypadkowe", "zdrowotne"),
        id_powolania: ("zdrowotne",),
    }
    for id_umowy, skladki in zakresy.items():
        for skladka in skladki:
            conn.execute(
                "INSERT INTO zakres_skladek_umowy (umowa_placowa_id, skladka) VALUES (?, ?)",
                (id_umowy, skladka),
            )
    return id_studenta, id_zleceniobiorcy


def _kolumny(conn) -> list[str]:
    return [wiersz[1] for wiersz in conn.execute("PRAGMA table_info(umowa_placowa)")]


def _wiersze_umow(conn, kolumny: list[str]) -> list[tuple]:
    return conn.execute(
        f"SELECT {', '.join(kolumny)} FROM umowa_placowa ORDER BY id"
    ).fetchall()


@pytest.fixture
def baza(tmp_path):
    conn = db.polacz(tmp_path / "przed_0268.db")
    db.migruj(conn, katalog=_katalog_do_0267(tmp_path))
    yield conn
    conn.close()


def test_przebudowa_zachowuje_wszystkie_wiersze_i_kolumny(baza, tmp_path):
    id_studenta, id_zleceniobiorcy = _dane_przed_0268(baza)
    kolumny = _kolumny(baza)
    przed = _wiersze_umow(baza, kolumny)
    zakresy_przed = baza.execute(
        "SELECT umowa_placowa_id, skladka FROM zakres_skladek_umowy ORDER BY 1, 2"
    ).fetchall()
    assert len(przed) == 5
    # Kolumny, których INSERT ... SELECT mógłby zgubić, muszą mieć w danych wartości inne niż domyślne.
    i_ppk_rezygnacja = kolumny.index("ppk_rezygnacja")
    i_entity_id = kolumny.index("entity_id")
    assert [w[i_ppk_rezygnacja] for w in przed].count("2026-01-15") == 1
    assert all(w[i_entity_id] != "" for w in przed)

    assert db.migruj(baza, katalog=_katalog_przed(tmp_path, "0269")) == ["0268_student_bez_tytulu_kup_pomniejszenie"]

    # Ta sama lista kolumn: przebudowa nie gubi żadnej (ppk_rezygnacja zgubiła 0149 i przywróciła 0156).
    assert _kolumny(baza) == kolumny
    # Każdy wiersz zachowuje wszystkie wartości; zmienia się tylko kod studenta.
    oczekiwane = []
    for wiersz in przed:
        dane = dict(zip(kolumny, wiersz))
        if dane["oswiadczenie_innego_tytulu"] == "student_do_26":
            dane["kod_tytulu"] = None
        oczekiwane.append(tuple(dane[k] for k in kolumny))
    assert _wiersze_umow(baza, kolumny) == oczekiwane
    assert len(_wiersze_umow(baza, kolumny)) == 5

    # Zakres studenta znika, pozostałe zakresy zostają przypisane do tych samych umów.
    zakresy_po = baza.execute(
        "SELECT umowa_placowa_id, skladka FROM zakres_skladek_umowy ORDER BY 1, 2"
    ).fetchall()
    assert zakresy_po == [z for z in zakresy_przed if z[0] != id_studenta]
    assert id_zleceniobiorcy in {z[0] for z in zakresy_po}
    assert baza.execute("PRAGMA foreign_key_check").fetchall() == []


def test_po_0268_student_bez_kodu_pozostale_kody_bez_zmian(baza, tmp_path):
    _dane_przed_0268(baza)
    db.migruj(baza)
    osoba = _osoba(baza, "Ewa", "05261500021")
    baza.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, wynagradzany, "
        "kod_tytulu, kup, pit2, ppk, oswiadczenie_innego_tytulu, oswiadczenie_data) "
        "VALUES (?, 'umowa_zlecenia', '2027-01-01', '2027-06-30', 1, NULL, 'procent20', 0, "
        "'nie_uczestniczy', 'student_do_26', '2027-01-01')",
        (osoba,),
    )
    # Student z kodem 041100 już się nie zapisze: kod pusty jest częścią reguły.
    with pytest.raises(sqlite3.IntegrityError):
        baza.execute(
            "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, wynagradzany, "
            "kod_tytulu, kup, pit2, ppk, oswiadczenie_innego_tytulu, oswiadczenie_data) "
            "VALUES (?, 'umowa_zlecenia', '2027-07-01', '2027-12-31', 1, '041100', 'procent20', 0, "
            "'nie_uczestniczy', 'student_do_26', '2027-07-01')",
            (osoba,),
        )
    # Zlecenie bez oświadczenia nadal musi mieć kod 041100.
    with pytest.raises(sqlite3.IntegrityError):
        baza.execute(
            "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, wynagradzany, kod_tytulu, "
            "kup, pit2, ppk) VALUES (?, 'umowa_zlecenia', '2028-01-01', 1, NULL, 'procent20', 0, "
            "'nie_uczestniczy')",
            (osoba,),
        )


def test_przebudowa_zostawia_triggery_i_indeks_umowy(baza, tmp_path):
    db.migruj(baza)
    nazwy = {
        wiersz[0]
        for wiersz in baza.execute("SELECT name FROM sqlite_master WHERE tbl_name = 'umowa_placowa'")
    }
    assert {
        "idx_umowa_placowa_osoba",
        "trg_umowa_placowa_nakladanie_insert",
        "trg_umowa_placowa_nakladanie_update",
        "trg_umowa_placowa_entity_id",
    } <= nazwy


def test_kolumny_pozycji_nullowe_bez_domyslnej_wartosci(baza, tmp_path):
    db.migruj(baza)
    # PRAGMA table_info: (cid, nazwa, typ, notnull, domyslna, pk). Pozycje sprzed migracji nie mają
    # zapisanego KUP ani pomniejszenia, więc kolumny są nullowe i bez domyślnej wartości (NULL, nie zero).
    kolumny = {wiersz[1]: wiersz for wiersz in baza.execute("PRAGMA table_info(pozycja_listy_plac)")}
    for nazwa in ("kup_staly", "pomniejszenie_pit2"):
        assert kolumny[nazwa][3] == 0
        assert kolumny[nazwa][4] is None
