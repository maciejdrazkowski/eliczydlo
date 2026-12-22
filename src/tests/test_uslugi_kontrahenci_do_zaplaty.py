"""Lista „Do zapłaty” (`uslugi.kontrahenci.do_zaplaty`): ta sama pozycja z tytułem przelewu i
komunikatem MPP w CLI, oknie i na stronie. Próg 15 000 zł i odmowa MPP bez pliku faktury."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_ksef_zakup_kurs_okres import _faktura_zakupu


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


def test_pozycja_powyzej_progu_niesie_tytul_z_numerem_ksef(conn):
    # Brutto 20 000,00 zł: powyżej 15 000 zł, więc na liście i z tytułem przelewu z numerem KSeF
    # (art. 108g ustawy o VAT). Plik XML nie istnieje w tym teście, więc komunikat MPP mówi, dlaczego go nie ma.
    _faktura_zakupu(conn, nr="KSEF-DUZA", netto="20000.00", data_wystawienia="2026-12-01")
    _faktura_zakupu(conn, nr="KSEF-MALA", netto="100.00", data_wystawienia="2026-12-01")

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))

    assert [p.faktura.nr_ksef for p in pozycje] == ["KSEF-DUZA"]
    assert "KSEF-DUZA" in pozycje[0].tytul_przelewu
    assert pozycje[0].komunikat_mpp is not None
    assert pozycje[0].komunikat_mpp.startswith("komunikat MPP nie powstaje:")


def _faktura_spoza_ksef(conn, *, numer: str, brutto: str) -> None:
    # Wzór z `rejestr_vat.import_uslug.zapisz_fakture` (migracja 0050): sztuczny numer
    # POZA-KSEF w `nr_ksef`, brak NIP dostawcy i pusty XML. Numer nie jest numerem KSeF.
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            zrodlo, kraj_dostawcy, dostawca_nr_vat, netto_pln
        ) VALUES (?, ?, NULL, 'Dostawca Alfa Ireland, Limited', '1122003017',
                  '2026-12-01', '2026-12-01', '2026-12-01', '2026-12-01', ?, '0.00', ?,
                  'PLN', '', 'poza_ksef', 'IE', 'IE1234567FA', ?)
        """,
        (f"POZA-KSEF/IE1234567FA/{numer}", numer, brutto, brutto, brutto),
    )
    conn.commit()


def test_zaplata_gotowka_na_pelna_kwote_zostaje_do_cofniecia(conn):
    # Faktura 2 000 zł, poniżej progu, zapłacona gotówką w całości: wypada z „Do zapłaty”, ale zapis zostaje
    # na liście do cofnięcia, żeby pomyłkę dało się cofnąć w oknie i na stronie.
    _faktura_zakupu(conn, nr="KSEF-GOTOWKA", netto="2000.00", data_wystawienia="2026-12-01")
    faktura = int(conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = 'KSEF-GOTOWKA'").fetchone()[0])
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        data=date(2026, 12, 10),
        kwota_tekst="2000,00",
        kontekst=kontekst_testowy("zaplata gotowka pelna"),
    )

    assert uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20)) == ()
    lista = uslugi_kontrahenci.faktury_z_zaplata_bez_rachunku(conn)
    assert [(p.faktura_zakupu_id, p.data_ostatniej, p.kwota_ostatniej) for p in lista] == [
        (faktura, date(2026, 12, 10), Decimal("2000.00"))
    ]

    uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        powod="pomyłka",
        kontekst=kontekst_testowy("cofnij zaplate"),
    )
    assert uslugi_kontrahenci.faktury_z_zaplata_bez_rachunku(conn) == ()


def test_faktury_spoza_ksef_nie_niosa_sztucznego_numeru_ani_tytulu_zbiorczego(conn):
    # Dwie faktury spoza KSeF od jednego dostawcy, każda powyżej progu. Numer POZA-KSEF nie jest
    # numerem KSeF: nie trafia do tytułu przelewu ani do przelewu zbiorczego (art. 108g ustawy o VAT).
    _faktura_spoza_ksef(conn, numer="FV 1", brutto="20000.00")
    _faktura_spoza_ksef(conn, numer="FV 2", brutto="20000.00")

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))

    assert len(pozycje) == 2
    for pozycja in pozycje:
        assert pozycja.faktura.nr_ksef is None
        assert pozycja.tytul_przelewu is None
        assert pozycja.przelew_zbiorczy is None
