"""Testy `bank.model` — klucz idempotencji i import z deduplikacją,
 kryterium: syntetyczny
MT940 z 20 pozycjami → 100% deduplikacji przy podwójnym imporcie."""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest

from eliczydlo.bank import mt940
from eliczydlo.bank import model as bank_model
from eliczydlo.core import db
from tests.conftest import REPO_ROOT

FIXTURE_20 = REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _przykladowa_pozycja(**nadpisania) -> bank_model.PozycjaWyciagu:
    domyslne = dict(
        rachunek_wlasny="PL61109010140000071219812874",
        data_waluty="2026-09-01",
        kwota=Decimal("1230.00"),
        opis="Zaplata FV/2026/1",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
        saldo_po=Decimal("11230.00"),
    )
    domyslne.update(nadpisania)
    return bank_model.PozycjaWyciagu(**domyslne)


def test_klucz_idempotencji_stabilny_dla_tych_samych_danych():
    a = _przykladowa_pozycja()
    b = _przykladowa_pozycja()
    assert bank_model.klucz_idempotencji(a) == bank_model.klucz_idempotencji(b)


def test_klucz_idempotencji_niewrazliwy_na_biale_znaki_w_opisie():
    a = _przykladowa_pozycja(opis="Zaplata   FV/2026/1")
    b = _przykladowa_pozycja(opis="Zaplata FV/2026/1")
    assert bank_model.klucz_idempotencji(a) == bank_model.klucz_idempotencji(b)


def test_klucz_idempotencji_rozny_dla_roznego_salda_po():
    a = _przykladowa_pozycja(saldo_po=Decimal("11230.00"))
    b = _przykladowa_pozycja(saldo_po=Decimal("99999.00"))
    assert bank_model.klucz_idempotencji(a) != bank_model.klucz_idempotencji(b)


def test_klucz_idempotencji_rozny_dla_roznej_kwoty():
    a = _przykladowa_pozycja(kwota=Decimal("100.00"))
    b = _przykladowa_pozycja(kwota=Decimal("200.00"))
    assert bank_model.klucz_idempotencji(a) != bank_model.klucz_idempotencji(b)


def test_importuj_pojedyncza_pozycje(conn):
    raport = bank_model.importuj(conn, [_przykladowa_pozycja()])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 1

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", raport.zaimportowane).fetchone()
    assert wiersz["kwota"] == "1230.00"
    assert wiersz["opis"] == "Zaplata FV/2026/1"
    assert wiersz["faktura_sprzedazy_id"] is None
    assert wiersz["faktura_zakupu_id"] is None
    assert wiersz["pewnosc_dopasowania"] is None


def test_importuj_ponownie_te_sama_pozycje_jest_no_op(conn):
    pozycja = _przykladowa_pozycja()
    bank_model.importuj(conn, [pozycja])
    raport2 = bank_model.importuj(conn, [pozycja])
    assert raport2.pominiete_duplikaty == 1
    assert raport2.zaimportowane == ()

    liczba = conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0]
    assert liczba == 1


def test_importuj_dwie_rozne_pozycje_o_tej_samej_dacie_kwocie_opisie_ale_innym_saldzie(conn):
    # Patrz README.md modułu bank, sekcja "Klucz idempotencji" — to NIE
    # są duplikaty (saldo bieżące różni się), obie muszą zostać zapisane.
    p1 = _przykladowa_pozycja(saldo_po=Decimal("11230.00"))
    p2 = _przykladowa_pozycja(saldo_po=Decimal("12460.00"))
    raport = bank_model.importuj(conn, [p1, p2])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 2


def test_importuj_zapisuje_do_dziennika_zdarzen(conn):
    raport = bank_model.importuj(conn, [_przykladowa_pozycja()])
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE encja = 'wyciag_pozycja'"
    ).fetchall()
    assert len(wpisy) == 1
    assert wpisy[0]["operacja"] == "import_pozycji_wyciagu"


def test_fixture_20_pozycji_import_podwojny_100_procent_deduplikacji(conn):
    """Syntetyczny MT940 z 20
    pozycjami → 100% deduplikacji przy podwójnym imporcie."""
    pozycje = mt940.parsuj(FIXTURE_20.read_bytes(), "wyciag_syntetyczny_20.sta")
    assert len(pozycje) == 20

    raport1 = bank_model.importuj(conn, pozycje)
    assert raport1.pominiete_duplikaty == 0
    assert len(raport1.zaimportowane) == 20

    raport2 = bank_model.importuj(conn, pozycje)
    assert raport2.pominiete_duplikaty == 20
    assert raport2.zaimportowane == ()

    liczba_w_bazie = conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0]
    assert liczba_w_bazie == 20


def test_unique_hash_pozycji_na_poziomie_bazy_jest_ostatnia_linia_obrony(conn):
    pozycja = _przykladowa_pozycja()
    hash_pozycji = bank_model.klucz_idempotencji(pozycja)
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji
        ) VALUES ('x', '2026-01-01', '1.00', 'x', 'x', 'mt940', ?)
        """,
        (hash_pozycji,),
    )
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO wyciag_pozycja (
                rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji
            ) VALUES ('y', '2026-01-02', '2.00', 'y', 'y', 'csv', ?)
            """,
            (hash_pozycji,),
        )


def test_ta_sama_operacja_bez_salda_na_dwoch_rachunkach_daje_dwa_wiersze(conn):
    # Bez salda i referencji o tożsamości decyduje rachunek własny. Bez niego druga opłata z innego
    # rachunku w osobnym imporcie wyglądałaby jak duplikat i nie trafiłaby do bazy.
    oplata_a = _przykladowa_pozycja(
        rachunek_wlasny="PL61109010140000071219812874", kwota=Decimal("-15.00"),
        opis="Oplata za prowadzenie rachunku", saldo_po=None,
    )
    oplata_b = _przykladowa_pozycja(
        rachunek_wlasny="PL27114020040000300201355387", kwota=Decimal("-15.00"),
        opis="Oplata za prowadzenie rachunku", saldo_po=None,
    )
    bank_model.importuj(conn, [oplata_a])
    raport = bank_model.importuj(conn, [oplata_b])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


def test_ta_sama_operacja_bez_salda_z_innym_rachunkiem_kontrahenta_daje_dwa_wiersze(conn):
    pierwsza = _przykladowa_pozycja(
        kwota=Decimal("-15.00"), saldo_po=None, kontrahent_rachunek="11111111111111111111111111",
    )
    druga = _przykladowa_pozycja(
        kwota=Decimal("-15.00"), saldo_po=None, kontrahent_rachunek="22222222222222222222222222",
    )
    bank_model.importuj(conn, [pierwsza])
    raport = bank_model.importuj(conn, [druga])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


def test_ta_sama_operacja_bez_salda_z_innym_opisem_daje_dwa_wiersze(conn):
    pierwsza = _przykladowa_pozycja(kwota=Decimal("-15.00"), saldo_po=None, opis="Oplata za prowadzenie rachunku")
    druga = _przykladowa_pozycja(kwota=Decimal("-15.00"), saldo_po=None, opis="Oplata za wydanie karty")
    bank_model.importuj(conn, [pierwsza])
    raport = bank_model.importuj(conn, [druga])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2
