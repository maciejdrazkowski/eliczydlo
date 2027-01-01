"""Miesiąc wpisu KPiR dla faktury KSeF w walucie obcej (koszt w roku poniesienia, art. 22 ust. 4 PIT).

Kurs ustawia `uslugi.kursy.uzupelnij_kurs_zakupu`, ta sama funkcja co okno, strona i `kurs uzupelnij`.
Liczby policzone ręcznie: 100,00 EUR × 4,3100 = 431,00 zł (art. 11a ust. 2 PIT), kurs z dnia
7.09.2026, czyli z dnia roboczego przed wystawieniem faktury 8.09.2026."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kursy as uslugi_kursy
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def _faktura(conn: sqlite3.Connection, *, data_wystawienia: str = "2026-09-08") -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, zrodlo,
            status_walidacji_xsd, status_ksiegowania
        ) VALUES ('EUR1', 'FV/EUR1', '1112223344', 'Dostawca Testowy', '1122003017', ?, ?, ?, ?,
                  '100.00', '0.00', '100.00', 'EUR', 'zakup.xml', 'ksef', 'ok', 'niezaksiegowana')
        """,
        (data_wystawienia, f"{data_wystawienia}T10:00:00+00:00", f"{data_wystawienia}T10:00:05+00:00",
         f"{data_wystawienia}T10:00:05+00:00"),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _uzupelnij_kurs(conn: sqlite3.Connection, faktura_id: int) -> None:
    uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, faktura_id, kontekst=kontekst_testowy(), kurs=Decimal("4.3100"), tabela="170/A/NBP/2026"
    )


def test_wpis_w_pazdzierniku_przechodzi_z_kosztem_431(conn):
    f = _faktura(conn)
    _uzupelnij_kurs(conn, f)

    wynik = kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-10", kolumna_kosztu="15")

    assert wynik.koszt_w_kpir == Decimal("431.00")
    assert tuple(conn.execute("SELECT miesiac, rok FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()) == (
        "2026-10",
        2026,
    )


def test_wpis_w_nastepnym_roku_odmawia(conn):
    f = _faktura(conn)
    _uzupelnij_kurs(conn, f)

    with pytest.raises(kpir_model.KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2027-01", kolumna_kosztu="15")

    assert blad.value.kod == "kpir.rok_inny_niz_wystawienia"
    assert "art. 22 ust. 4" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0


def test_wpis_przed_miesiacem_wystawienia_odmawia(conn):
    f = _faktura(conn)
    _uzupelnij_kurs(conn, f)

    with pytest.raises(kpir_model.KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-08", kolumna_kosztu="15")

    assert blad.value.kod == "kpir.miesiac_przed_wystawieniem"
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0


def test_bez_kursu_odmawia_z_poleceniem_uzupelnienia(conn):
    f = _faktura(conn)

    with pytest.raises(kpir_model.KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-09", kolumna_kosztu="15")

    assert blad.value.kod == "kpir.brak_kursu_nbp"
    assert f"kurs uzupelnij --faktura {f} --z-nbp" in str(blad.value)


def test_faktura_z_grudnia_w_grudniu_daje_koszt_grudnia(conn):
    # Dzień poniesienia kosztu to dzień wystawienia faktury (art. 22 ust. 6b PIT), 28.12.2026,
    # więc koszt idzie do grudnia 2026, także gdy wpis robi się 5.01.2027 i podaje miesiąc 2026-12.
    f = _faktura(conn, data_wystawienia="2026-12-28")
    _uzupelnij_kurs(conn, f)

    wynik = kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-12", kolumna_kosztu="15")

    assert wynik.koszt_w_kpir == Decimal("431.00")
    assert tuple(conn.execute("SELECT miesiac, rok FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()) == (
        "2026-12",
        2026,
    )


def test_faktura_z_grudnia_nie_wchodzi_do_roku_nastepnego(conn):
    # Koszt z 28.12.2026 jest kosztem roku 2026 (art. 22 ust. 4 i 6b PIT): wpis w styczniu 2027 odmawia.
    f = _faktura(conn, data_wystawienia="2026-12-28")
    _uzupelnij_kurs(conn, f)

    with pytest.raises(kpir_model.KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2027-01", kolumna_kosztu="15")

    assert blad.value.kod == "kpir.rok_inny_niz_wystawienia"
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0
