"""Poprawki z recenzji H05 w rejestrze dokumentów i w komunikacie odmowy KSeF.

Liczby i wartości oczekiwane są wpisane ręcznie z zapisu w testach, nie
odczytane z kodu pod testem.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import FakturaOdrzuconaError
from eliczydlo.core import db
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _plik(tmp_path: Path, nazwa: str) -> Path:
    sciezka = tmp_path / nazwa
    sciezka.write_bytes(nazwa.encode("utf-8"))
    return sciezka


def _zarejestruj(conn, sciezka: Path, **pola):
    domyslne = {
        "rodzaj": "faktura_zakupu",
        "kontekst": kontekst_testowy("test-h05-dokumenty"),
        "numer_dokumentu": "FV/1",
        "kontrahent_nip": "1234563218",
        "data_dokumentu": "2026-10-09",
        "kwota_brutto": Decimal("1230.00"),
    }
    domyslne.update(pola)
    return uslugi_dokumenty.zarejestruj_plik(conn, sciezka, **domyslne)


def _liczba_dokumentow(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM dokument").fetchone()[0])


@pytest.mark.parametrize("zla_data", ["09.10.2026", "2026-10-9", "2026-02-30", "20261009"])
def test_data_dokumentu_spoza_rrrr_mm_dd_odmawia_bez_zapisu(conn, tmp_path, zla_data):
    with pytest.raises(ValueError, match="RRRR-MM-DD|kalendarzu"):
        _zarejestruj(conn, _plik(tmp_path, f"f-{zla_data}.pdf"), data_dokumentu=zla_data)
    assert _liczba_dokumentow(conn) == 0


def test_data_dokumentu_rrrr_mm_dd_przechodzi(conn, tmp_path):
    _zarejestruj(conn, _plik(tmp_path, "poprawna.pdf"), data_dokumentu="2026-10-09")
    assert conn.execute("SELECT data_dokumentu FROM dokument").fetchone()[0] == "2026-10-09"


def test_nip_z_myslnikami_i_prefiksem_to_ten_sam_kontrahent_co_same_cyfry(conn, tmp_path):
    _zarejestruj(conn, _plik(tmp_path, "z-ksef.xml"), kontrahent_nip="1234563218")
    wynik = _zarejestruj(
        conn,
        _plik(tmp_path, "z-maila.pdf"),
        kontrahent_nip="PL 123-456-32-18",
    )
    assert conn.execute(
        "SELECT kontrahent_nip FROM dokument WHERE id = ?", (wynik.dokument_id,)
    ).fetchone()[0] == "1234563218"
    assert any("MOŻLIWY DUPLIKAT" in tekst for tekst in wynik.ostrzezenia)


def test_zapomnij_nie_kasuje_skanu_powiazanego_recznie(conn):
    # Robocza faktura z wierszem wystawienia i ręcznie przypiętym skanem o tym
    # samym encja_id. Wznowienie szkicu ma usunąć tylko wiersz wystawienia.
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_sprzedazy, "
        "data_wystawienia, status) VALUES ('FV/3/2026', 2026, 3, NULL, NULL, 'robocza')"
    )
    faktura_id = int(kursor.lastrowid or 0)
    dokumenty_model.zapisz_dokument(
        conn,
        rodzaj="faktura_sprzedazy",
        sciezka="/dane/FV_3_2026.xml",
        zrodlo="wystawienie",
        numer_dokumentu="FV/3/2026",
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
    )
    dokumenty_model.zapisz_dokument(
        conn,
        rodzaj="faktura_sprzedazy",
        sciezka="/dane/skan.pdf",
        zrodlo="recznie",
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
    )
    dokumenty_model.zapomnij_o_encji(
        conn,
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
        na_dzien=date(2026, 12, 21),
    )
    recznie = conn.execute("SELECT count(*) FROM dokument WHERE zrodlo = 'recznie'").fetchone()[0]
    wystawienia = conn.execute(
        "SELECT count(*) FROM dokument WHERE zrodlo = 'wystawienie'"
    ).fetchone()[0]
    assert recznie == 1
    assert wystawienia == 0


def test_odmowa_ksef_wskazuje_polecenie_ktore_istnieje():
    blad = FakturaOdrzuconaError.z_odmowy(
        faktura_id=7, numer="FV/2026/3", powod="błędny NIP nabywcy"
    )
    tresc = str(blad)
    assert "faktury zastap" not in tresc
    assert "faktury wystaw ... --zastepuje FV/2026/3" in tresc


def test_odmowa_ksef_zaliczki_i_korekty_podaje_ich_polecenie_zastepcze():
    """Odrzucona zaliczka i korekta mają własne polecenie zastępcze: zaliczka `faktury zaliczka ... --zastepuje`,
    korekta `faktury koryguj ...`. Przed poprawką obie mówiły `faktury wystaw`."""
    zaliczka = FakturaOdrzuconaError.z_odmowy(faktura_id=8, numer="ZAL/2026/2", powod="błędny NIP nabywcy")
    tresc_zaliczki = str(zaliczka)
    assert "faktury zaliczka ... --zastepuje ZAL/2026/2" in tresc_zaliczki
    assert "faktury wystaw" not in tresc_zaliczki

    korekta = FakturaOdrzuconaError.z_odmowy(faktura_id=9, numer="FK/2026/1", powod="błędna stawka")
    tresc_korekty = str(korekta)
    assert "faktury koryguj ..." in tresc_korekty
    assert "faktury wystaw" not in tresc_korekty
