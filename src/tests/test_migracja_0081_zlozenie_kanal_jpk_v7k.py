"""Migracja 0081 — `zlozenie.kanal` dopuszcza 'jpk_v7k'.

Kwartalny JPK_V7K złożony poza programem miał dotąd w rejestrze ręcznym
tylko kanał 'inny': CHECK kanału z migracji 0038 jego wartości nie
dopuszczał, a gałąź widoku `v_zlozenie` z migracji 0057 opisuje wysyłki
programu kanałem 'jpk_v7k'. Po migracji rejestr i widok mają jedną nazwę
dla tego toru złożenia, którą czyta `zlozenia.model.WARUNEK_JPK_V7K`
(`kanal = 'jpk_v7k' OR rodzaj = 'JPK_V7K'`).
"""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db
from eliczydlo.zlozenia import model

BADANA = "0081_zlozenie_kanal_jpk_v7k"


def _katalog_do(numer: str, tmp_path):
    katalog = tmp_path / f"migracje_do_{numer[:4]}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem <= numer:
            shutil.copy(plik, katalog / plik.name)
    return katalog


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "k.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_swieza_baza_przyjmuje_kanal_jpk_v7k(tmp_path):
    polaczenie = db.polacz(tmp_path / "swieza.db")
    assert BADANA in db.migruj(polaczenie)
    kursor = polaczenie.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('jpk_v7k', 'JPK_V7K', '2026-09', '2026-10-27 10:00', "
        "'przyjete', 'recznie')"
    )
    assert kursor.lastrowid
    polaczenie.close()


def test_baza_do_0080_odmawia_kanalu_a_0081_go_dopuszcza(tmp_path):
    katalog = _katalog_do("0080", tmp_path)
    polaczenie = db.polacz(tmp_path / "stara.db")
    db.migruj(polaczenie, katalog=katalog)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        polaczenie.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('jpk_v7k', 'JPK_V7K', '2026-09', '2026-10-27 10:00', "
            "'przyjete', 'recznie')"
        )
    polaczenie.commit()

    assert BADANA in db.migruj(polaczenie)
    kursor = polaczenie.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('jpk_v7k', 'JPK_V7K', '2026-09', '2026-10-27 10:00', "
        "'przyjete', 'recznie')"
    )
    assert kursor.lastrowid
    polaczenie.close()


def test_przebudowa_zachowuje_wiersz_indeksy_i_widok(tmp_path):
    """Przebudowa tabeli (wzór 0029) nie kopiuje niczego, czego się jawnie
    nie wypisze: wiersz sprzed migracji, oba indeksy i wyzwalacz wracają,
    a widok `v_zlozenie` dalej scala rejestr z torami wysyłki."""
    katalog = _katalog_do("0080", tmp_path)
    polaczenie = db.polacz(tmp_path / "stara.db")
    db.migruj(polaczenie, katalog=katalog)
    polaczenie.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, identyfikator, kwota, "
        "zlozono, status, zrodlo, sciezka_potwierdzenia, uwagi, sha256_pliku) "
        "VALUES ('zus_dra', 'ZUS DRA', '2026-08', '01 08-2026', '200.00', "
        "'2026-09-20 10:00', 'przyjete', 'recznie', 'dane/eksport/dra.xml', "
        "'import ePłatnik', "
        "'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')"
    )
    polaczenie.commit()

    assert BADANA in db.migruj(polaczenie)

    wiersz = polaczenie.execute(
        "SELECT kanal, rodzaj, okres, identyfikator, kwota, zlozono, status, "
        "zrodlo, sciezka_potwierdzenia, uwagi, sha256_pliku, entity_id "
        "FROM zlozenie"
    ).fetchone()
    assert tuple(wiersz) == (
        "zus_dra",
        "ZUS DRA",
        "2026-08",
        "01 08-2026",
        "200.00",
        "2026-09-20 10:00",
        "przyjete",
        "recznie",
        "dane/eksport/dra.xml",
        "import ePłatnik",
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        "",
    )
    indeksy = {
        row[0]
        for row in polaczenie.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='zlozenie'"
        ).fetchall()
    }
    assert {"idx_zlozenie_okres", "idx_zlozenie_entity"} <= indeksy
    pozycje = model.zestawienie(polaczenie)
    assert [p.kanal for p in pozycje] == ["zus_dra"]
    polaczenie.close()


def test_wyzwalacz_entity_id_dziala_po_przebudowie(conn):
    """DROP TABLE zabiera wyzwalacz `trg_zlozenie_entity_id`; po przebudowie
    ma dalej uzupełniać `entity_id` z podmiotu przy wstawianiu."""
    from tests.stare_fikstury import oznacz_podmiot

    oznacz_podmiot(conn)
    kursor = conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('jpk_v7k', 'JPK_V7K', '2026-09', '2026-10-27 10:00', "
        "'przyjete', 'recznie')"
    )
    entity_id = conn.execute(
        "SELECT entity_id FROM zlozenie WHERE id = ?", (kursor.lastrowid,)
    ).fetchone()[0]
    assert entity_id != ""


def test_check_po_migracji_dalej_odmawia_nieznanego_kanalu(conn):
    """Kanał 'jpk_v7m' w rejestrze ręcznym nadal nie istnieje: miesięczny
    JPK_V7M odnotowuje się o kanale 'inny' (rodzaj 'JPK_V7M'), tak jak przed
    tą migracją — zadanie rozszerza tylko kanał kwartalnego toru."""
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('jpk_v7m', 'JPK_V7M', '2026-08', '2026-09-25 10:00', "
            "'przyjete', 'recznie')"
        )
