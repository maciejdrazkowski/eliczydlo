"""Przechowywanie dokumentów do przedawnienia (art. 86 § 1 i art. 70 § 1 Ordynacji podatkowej).

Faktura z numerem, która weszła do ksiąg albo do złożonego JPK, nie znika z rejestru przed
przedawnieniem zobowiązania. Zgłoszenie robocze usuwa się bez bramki. Liczba lat (5) jest
w rejestrze reguł, więc testy czytają ją stamtąd i liczą datę ręcznie z przepisu.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.podatki import przechowywanie, rejestr_regul
from eliczydlo.podatki.rejestr_regul import Podstawa


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura(
    conn: sqlite3.Connection,
    *,
    numer: str,
    status: str,
    data_sprzedazy: str | None,
    data_wystawienia: str | None,
) -> int:
    """Wiersz faktury z dokumentem w rejestrze, tak jak zostawia go wystawienie."""
    rok = int(numer.split("/")[2])
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_sprzedazy, data_wystawienia, "
        "status) VALUES (?, ?, ?, ?, ?, ?)",
        (numer, rok, 1, data_sprzedazy, data_wystawienia, status),
    )
    faktura_id = int(kursor.lastrowid or 0)
    dokumenty_model.zapisz_dokument(
        conn,
        rodzaj="faktura_sprzedazy",
        sciezka=f"/dane/{numer.replace('/', '_')}.xml",
        zrodlo="wystawienie",
        numer_dokumentu=numer,
        data_dokumentu=data_wystawienia,
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
    )
    return faktura_id


def _dokumenty(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM dokument").fetchone()[0])


def test_przedawnienie_jest_z_rejestru_z_podstawa_art_70_par_1():
    dzien = date(2026, 12, 16)
    assert rejestr_regul.wartosc(rejestr_regul.PRZEDAWNIENIE_ZOBOWIAZANIA_LAT, dzien) == 5
    regula = rejestr_regul.obowiazujaca(rejestr_regul.PRZEDAWNIENIE_ZOBOWIAZANIA_LAT, dzien)
    assert regula.podstawy == (Podstawa("DU/1997/926", "art. 70 § 1"),)
    assert regula.zakres == rejestr_regul.ZAKRES_INFORMACYJNY


def test_wolno_usunac_od_pierwszego_dnia_po_5_latach_od_konca_roku_platnosci():
    # Rok okresu 2026: termin płatności przypada w 2027, koniec roku 31.12.2027, pięć lat
    # przedawnienia kończy się 31.12.2032, więc wolno od 1.01.2033.
    assert przechowywanie.wolno_usunac_od(2026, date(2026, 12, 16)) == date(2033, 1, 1)


def test_brak_reguly_przed_oknem_odmawia_zamiast_zgadywac():
    with pytest.raises(PodatkiError):
        przechowywanie.wolno_usunac_od(2019, date(2025, 6, 1))


def test_odmowa_podaje_termin_jako_najwczesniejszy_i_nazywa_pominiete_przypadki(
    conn: sqlite3.Connection,
):
    """Data w komunikacie to najwcześniejszy termin, a pominięte przypadki są nazwane (C078#3).
    Ręcznie: rok okresu 2026, płatność w 2027, koniec roku 31.12.2027, pięć lat do 31.12.2032, wolno od 1.01.2033."""
    faktura_id = _faktura(
        conn,
        numer="FV/13/2026",
        status="offline",
        data_sprzedazy="2026-12-10",
        data_wystawienia="2026-12-10",
    )
    with pytest.raises(PodatkiError) as blad:
        dokumenty_model.zapomnij_o_encji(
            conn,
            encja_typ="faktura_sprzedazy",
            encja_id=faktura_id,
            na_dzien=date(2032, 12, 31),
        )
    tekst = str(blad.value)
    assert "najwcześniej od 01.01.2033" in tekst
    assert "art. 70 § 3-6" in tekst
    assert "art. 74" in tekst


def test_faktura_w_jpk_za_12_2026_przed_1_stycznia_2033_odmowa_a_od_tej_daty_przechodzi(
    conn: sqlite3.Connection,
):
    faktura_id = _faktura(
        conn,
        numer="FV/12/2026",
        status="offline",
        data_sprzedazy="2026-12-10",
        data_wystawienia="2026-12-10",
    )
    with pytest.raises(PodatkiError, match="01.01.2033") as blad:
        dokumenty_model.zapomnij_o_encji(
            conn,
            encja_typ="faktura_sprzedazy",
            encja_id=faktura_id,
            na_dzien=date(2032, 12, 31),
        )
    assert blad.value.kod == "podatki.dokument_nieprzedawniony"
    assert "art. 70 § 1" in str(blad.value)
    assert _dokumenty(conn) == 1

    dokumenty_model.zapomnij_o_encji(
        conn,
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
        na_dzien=date(2033, 1, 1),
    )
    assert _dokumenty(conn) == 0


def test_rok_okresu_to_dzien_przychodu_a_nie_rok_wystawienia(conn: sqlite3.Connection):
    # Sprzedaż 30.12.2026, wystawienie 4.01.2027: ujęcie w KPiR i VAT to 2026, więc
    # przechowywanie liczy się od 2026, nie od 2027.
    faktura_id = _faktura(
        conn,
        numer="FV/1/2027",
        status="wyslana",
        data_sprzedazy="2026-12-30",
        data_wystawienia="2027-01-04",
    )
    with pytest.raises(PodatkiError, match="01.01.2033"):
        dokumenty_model.zapomnij_o_encji(
            conn,
            encja_typ="faktura_sprzedazy",
            encja_id=faktura_id,
            na_dzien=date(2032, 12, 31),
        )


def test_faktura_z_2019_roku_wolno_usunac_w_2026(conn: sqlite3.Connection):
    # Rok okresu 2019: płatność w 2020, przedawnienie kończy się 31.12.2025, wolno od 1.01.2026.
    faktura_id = _faktura(
        conn,
        numer="FV/3/2019",
        status="przyjeta",
        data_sprzedazy="2019-03-10",
        data_wystawienia="2019-03-10",
    )
    dokumenty_model.zapomnij_o_encji(
        conn,
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
        na_dzien=date(2026, 12, 16),
    )
    assert _dokumenty(conn) == 0


def test_zgloszenie_robocze_usuwa_sie_bez_bramki(conn: sqlite3.Connection):
    faktura_id = _faktura(
        conn,
        numer="FV/2/2026",
        status="robocza",
        data_sprzedazy="2026-12-16",
        data_wystawienia="2026-12-16",
    )
    dokumenty_model.zapomnij_o_encji(
        conn,
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
        na_dzien=date(2026, 12, 16),
    )
    assert _dokumenty(conn) == 0


def test_faktura_bez_daty_wystawienia_odmowa_bo_nie_ma_roku_okresu(conn: sqlite3.Connection):
    faktura_id = _faktura(
        conn,
        numer="FV/4/2026",
        status="offline",
        data_sprzedazy=None,
        data_wystawienia=None,
    )
    with pytest.raises(PodatkiError) as blad:
        dokumenty_model.zapomnij_o_encji(
            conn,
            encja_typ="faktura_sprzedazy",
            encja_id=faktura_id,
            na_dzien=date(2040, 1, 1),
        )
    assert blad.value.kod == "podatki.dokument_bez_daty"
    assert _dokumenty(conn) == 1


def test_zapomnij_obsluguje_tylko_fakture_sprzedazy(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        dokumenty_model.zapomnij_o_encji(
            conn, encja_typ="wplata", encja_id=1, na_dzien=date(2040, 1, 1)
        )
