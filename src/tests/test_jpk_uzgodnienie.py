"""Testy `jpk.uzgodnienie` — stały test antyrozjazdowy KPIR<->JPK (
zadanie): suma netto sprzedaży w JPK_V7M = suma kolumny 9 KPIR za ten
sam okres, z tolerancją na tytuły niepodlegające VAT."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.jpk import uzgodnienie
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, zapisz_xml_sme

_OKRES = "2026-10"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def _zaksieguj_przychod_z_faktury(conn: sqlite3.Connection, faktura_id: int, kwota: str) -> int:
    conn.row_factory = sqlite3.Row
    faktura = conn.execute("SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=_OKRES,
        data_zdarzenia=date.fromisoformat(faktura["data_wystawienia"]),
        kraj_kontrahenta=faktura["nabywca_kod_kraju"],
        nip_kontrahenta=faktura["nabywca_nip"],
        nazwa_kontrahenta=faktura["nabywca_nazwa"],
        opis=f"Faktura {faktura['numer']}",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
        nr_ksef=faktura["nr_ksef"],
        zrodlo_id=faktura_id,
    )


def _wdt_w_eur(conn: sqlite3.Connection, *, kwota_kpir: str, netto_pln_kpir: str) -> int:
    """WDT 1000 EUR: rejestr liczy podstawę po kursie VAT 4,2500 (4250,00 zł), KPiR po kursie PIT
    4,2600 (4260,00 zł) zapisanym na fakturze w `netto_pln_kpir`."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, data="2026-10-05", pozycje=(("0 WDT", "1000.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET waluta = 'EUR', kurs_nbp = '4.2500', netto_pln_kpir = ?, "
        "nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'vat_ue' WHERE id = ?",
        (netto_pln_kpir, faktura_id),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, kwota_kpir)
    return faktura_id


def test_wdt_w_eur_roznica_kursowa_wyjasniona_gdy_kpir_zgodny_z_kursem_pit(conn):
    _wdt_w_eur(conn, kwota_kpir="4260.00", netto_pln_kpir="4260.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("4260.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("4250.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("różnica kursowa 10.00" in linia for linia in raport.wyjasnienia)


def test_wdt_w_eur_kwota_kpir_spoza_kursu_pit_zostaje_niewyjasniona(conn):
    # KPiR 4000,00 przy kursie PIT z faktury 4260,00: to błąd zapisu, nie różnica kursowa.
    _wdt_w_eur(conn, kwota_kpir="4000.00", netto_pln_kpir="4260.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.zgodne is False
    assert raport.roznica_niewyjasniona == Decimal("-250.00")


def test_zgodne_gdy_kpir_i_jpk_sie_pokrywaja(conn):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.zgodne is True
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.wyjasnienia == ()


def test_sprzedaz_sme_bez_kwot_k_wyjasniona_w_uzgodnieniu(conn, tmp_path):
    # Ręcznie: KPiR ma 5 000,00 zł przychodu z faktury SME, a JPK nie ma jej w żadnej kolumnie K
    # (poza terytorium kraju bez prawa do odliczenia). Różnica to skutek zwolnienia, nie błąd.
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("zw", "5000.00", "0.00"),)
    )
    # Faktura w złotych zapisuje netto w złotych dla KPiR (`faktury.wystaw`), tak jak na produkcji.
    conn.execute("UPDATE faktura_sprzedazy SET netto_pln_kpir = '5000.00' WHERE id = ?", (faktura_id,))
    conn.commit()
    zapisz_xml_sme(conn, faktura_id, tmp_path, numer="FV/2026/1", dzien=date(2026, 10, 5), kwota="5000.00")
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "5000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("5000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("bez kwot w JPK" in linia for linia in raport.wyjasnienia)


def test_sprzedaz_sme_z_inna_kwota_w_kpir_zostaje_niewyjasniona(conn, tmp_path):
    # Ręcznie: faktura SME na 5 000,00 zł, a w KPiR zaksięgowano 50 000,00 zł. To błąd zapisu, nie skutek
    # zwolnienia, więc różnica zostaje niewyjaśniona.
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-10-06", pozycje=(("zw", "5000.00", "0.00"),)
    )
    conn.execute("UPDATE faktura_sprzedazy SET netto_pln_kpir = '5000.00' WHERE id = ?", (faktura_id,))
    conn.commit()
    zapisz_xml_sme(conn, faktura_id, tmp_path, numer="FV/2026/2", dzien=date(2026, 10, 6), kwota="5000.00")
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "50000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.roznica_niewyjasniona == Decimal("50000.00")
    assert raport.zgodne is False
    assert any("NIEWYJAŚNIONA" in linia for linia in raport.wyjasnienia)


def test_faktura_niezasilona_do_rejestru_vat_wyjasniona_a_nie_ukryta(conn):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    # Świadomie BRAK rv.zasilanie_sprzedaz — symulacja zaległości.
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.zgodne is False
    assert raport.roznica_niewyjasniona == Decimal("1000.00")
    assert len(raport.wyjasnienia) == 1
    assert "BRAK w rejestrze VAT" in raport.wyjasnienia[0]
    assert str(faktura_id) in raport.wyjasnienia[0]


def test_dowod_wewnetrzny_tolerowany_jako_nie_podlega_vat(conn):
    # Dowód wewnętrzny w kol.9 — tytuł niepodlegający VAT (:
    # dowody wewnętrzne poza ewidencją VAT sprzedaży). Wpisujemy WPROST do
    # kpir_wpis, bez modelu wysokopoziomowego (brak dedykowanej funkcji
    # księgującej dowody wewnętrzne w obecnym zakresie kodu).
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
            kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki,
            kol18_koszty_br, zrodlo_typ
        ) VALUES (2026, 2, ?, '2026-10-15', 'Dowód wewnętrzny testowy',
                  '500.00', '0', '500.00', '0', '0', '0', '0', '0', '0', 'dowod_wewnetrzny')
        """,
        (_OKRES,),
    )
    conn.commit()

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("500.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.zgodne is True  # w pełni wyjaśnione tolerancją
    assert len(raport.wyjasnienia) == 1
    assert "nie podlega VAT" in raport.wyjasnienia[0]


def test_okres_pusty_zgodny_bez_wyjasnien(conn):
    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.zgodne is True
    assert raport.suma_kpir_kol9 == Decimal("0")
    assert raport.wyjasnienia == ()


def test_tekst_raportu_zawiera_okres_i_wynik(conn):
    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    tekst = raport.tekst_raportu()
    assert _OKRES in tekst
    assert "zero niewyjaśnionych rozbieżności" in tekst
