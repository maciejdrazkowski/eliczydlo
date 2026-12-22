"""Migracja 0049 — `zlozenie.sha256_pliku`.

Sprawdza to, czego nie sprawdzi test usługi: CHECK kolumny (64 znaki,
tylko małe `0-9a-f`), podniesienie bazy z wierszem sprzed migracji
(kolumna NULL) i to, że widok `v_zlozenie` oddaje skrót z rejestru,
a w gałęziach JPK i KSeF ma NULL."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db

BADANA = "0049_zlozenie_sha256"

#: SHA-256 bajtów b"abc" (FIPS 180-2, przykład B.1).
_SHA_ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def _katalog_do(numer: str, tmp_path):
    katalog = tmp_path / f"migracje_do_{numer[:4]}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem <= numer:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _zlozenie(conn, sha256: str | None = None) -> int:
    kursor = conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo, "
        "sha256_pliku) VALUES ('zus_dra', 'ZUS DRA', '2026-09', "
        "'2026-10-20 10:00', 'wyslane', 'recznie', ?)",
        (sha256,),
    )
    return kursor.lastrowid or 0


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "k.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_swieza_baza_ma_kolumne_sha256_pliku(tmp_path):
    polaczenie = db.polacz(tmp_path / "swieza.db")
    assert BADANA in db.migruj(polaczenie)
    kolumny = {k[1] for k in polaczenie.execute("PRAGMA table_info(zlozenie)")}
    assert "sha256_pliku" in kolumny
    polaczenie.close()


def test_wiersz_sprzed_migracji_dostaje_null(tmp_path):
    katalog = _katalog_do("0048", tmp_path)
    polaczenie = db.polacz(tmp_path / "stara.db")
    db.migruj(polaczenie, katalog=katalog)
    polaczenie.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('zus_dra', 'ZUS DRA', '2026-08', '2026-09-20 10:00', "
        "'wyslane', 'recznie')"
    )
    polaczenie.commit()

    assert BADANA in db.migruj(polaczenie)

    wiersz = polaczenie.execute("SELECT okres, sha256_pliku FROM zlozenie").fetchone()
    assert tuple(wiersz) == ("2026-08", None)
    polaczenie.close()


def test_check_przyjmuje_male_litery_hex(conn: sqlite3.Connection):
    id_wiersza = _zlozenie(conn, _SHA_ABC)
    assert conn.execute(
        "SELECT sha256_pliku FROM zlozenie WHERE id = ?", (id_wiersza,)
    ).fetchone()[0] == _SHA_ABC


@pytest.mark.parametrize(
    "zly",
    [
        _SHA_ABC.upper(),
        _SHA_ABC[:-1] + "A",
        _SHA_ABC[:-1] + "g",
        _SHA_ABC[:-1] + " ",
        _SHA_ABC[:-1],
        _SHA_ABC + "0",
        "",
    ],
    ids=["wielkie", "jedna-wielka", "znak-g", "spacja", "63-znaki", "65-znakow", "pusty"],
)
def test_check_odrzuca_wielkie_litery_i_znaki_spoza_hex(conn: sqlite3.Connection, zly: str):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _zlozenie(conn, zly)


def test_widok_oddaje_skrot_z_rejestru_a_w_jpk_i_ksef_null(conn: sqlite3.Connection):
    _zlozenie(conn, _SHA_ABC)
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, "
        "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-08', 'dane/eksport/jpk-2026-08.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, "
        "status, numer_referencyjny, wyslano_ts) "
        "VALUES ('2026-08', 'token_eus', 'prod', 'przetworzone', 'REF-1', "
        "'2026-09-25 09:00')"
    )
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku) "
        "VALUES ('FS/1/2026', 2026, 1)"
    )
    faktura_id = conn.execute("SELECT id FROM faktura_sprzedazy").fetchone()[0]
    conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, zakonczono_ts, "
        "wynik, nr_ksef) VALUES (?, 'prod', '2026-08-10 12:00', 'przyjeta', 'KSEF-1')",
        (faktura_id,),
    )

    wiersze = dict(
        conn.execute("SELECT zrodlo_wiersza, sha256_pliku FROM v_zlozenie").fetchall()
    )
    assert wiersze == {"zus_i_inne": _SHA_ABC, "jpk": None, "ksef": None}


def test_proba_ksef_na_testowy_nie_wchodzi_do_rejestru_zlozen(conn: sqlite3.Connection):
    # Próbna wysyłka na KSeF testowy nie jest złożeniem: urząd niczego nie dostał (migracja 0276).
    conn.execute("INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku) VALUES ('FS/1/2026', 2026, 1)")
    faktura_id = conn.execute("SELECT id FROM faktura_sprzedazy").fetchone()[0]
    for srodowisko in ("test", "prod"):
        conn.execute(
            "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, zakonczono_ts, wynik, nr_ksef) "
            "VALUES (?, ?, '2026-08-10 12:00', 'przyjeta', ?)",
            (faktura_id, srodowisko, f"KSEF-{srodowisko}"),
        )

    ksef = conn.execute(
        "SELECT identyfikator FROM v_zlozenie WHERE zrodlo_wiersza = 'ksef'"
    ).fetchall()

    assert [w[0] for w in ksef] == ["KSEF-prod"]
