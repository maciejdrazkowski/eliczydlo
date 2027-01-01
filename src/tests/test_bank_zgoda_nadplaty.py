"""Zgoda na nadpłatę przy ręcznym przypisaniu i rozdział jednego przelewu na faktury zakupu.

Dane fikcyjne, kwoty policzone ręcznie:
- wpłata 1 010,00 zł na fakturę sprzedaży 1 000,00 zł: 1 010,00 - 1 000,00 = 10,00 zł do zwrotu;
- przelew wychodzący 3 000,00 zł na dwie faktury zakupu 1 000,00 zł i 2 000,00 zł: suma 3 000,00 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import model as bank_model
from eliczydlo.bank import rozrachunki
from eliczydlo.bledy import BankError
from eliczydlo.core import db
from tests.stare_fikstury import oznacz_podmiot
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy

NIP_DOSTAWCY = "1112223344"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Rachunek własny „PL0” w PLN: porównanie kwot idzie w walucie rachunku.
    polaczenie.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL0', NULL, 'PLN', 'recznie', 1, 0)"
    )
    polaczenie.commit()
    yield polaczenie
    polaczenie.close()


def _dodaj_pozycje(conn, **nadpisania) -> int:
    domyslne = dict(
        rachunek_wlasny="PL0",
        data_waluty="2026-09-05",
        kwota=Decimal("1230.00"),
        opis="",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    domyslne.update(nadpisania)
    raport = bank_model.importuj(conn, [bank_model.PozycjaWyciagu(**domyslne)])
    return raport.zaimportowane[0]


def _faktura_zakupu(conn, *, nr: str, brutto: str) -> int:
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', '2026-09-01', '2026-09-01',
                  '2026-09-01', '2026-09-01', ?, '0', ?, 'PLN', 'x.xml')
        """,
        (nr, f"FZ/{nr}", NIP_DOSTAWCY, brutto, brutto),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def test_wplata_nadplacajaca_fakture_wymaga_zgody_i_idzie_do_zwrotu(conn):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("0 WDT", "1000.00", "0.00"),)
    )
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1010.00"), opis="zaplata FV/2026/1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, wplata, faktura_id=faktura_id, typ="sprzedaz")

    assert blad.value.kod == "bank.nadplata_faktury"
    assert "zgoda-na-nadplate" in str(blad.value)
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wplata,)).fetchone()[0] is None

    dop.zatwierdz_dopasowanie(conn, wplata, faktura_id=faktura_id, typ="sprzedaz", zgoda_na_nadplate=True)

    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wplata,)).fetchone()[0] == faktura_id
    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    # Ręcznie: 1000,00 - 1010,00 = -10,00 zł, czyli 10,00 zł do zwrotu.
    assert [(f.numer, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [("FV/2026/1", Decimal("-10.00"))]
    assert "10.00 zł do zwrotu" in rozrachunki.sformatuj_tekstowo(raport)


def test_przelew_3000_rozdziela_sie_na_faktury_zakupu_1000_i_2000(conn):
    faktura_1 = _faktura_zakupu(conn, nr="1", brutto="1000.00")
    faktura_2 = _faktura_zakupu(conn, nr="2", brutto="2000.00")
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-3000.00"), opis="przelew zbiorczy dostawcy")

    dop.rozdziel_zaplate_zakupu(conn, przelew, przydzialy=[(faktura_1, Decimal("1000.00")), (faktura_2, Decimal("2000.00"))])

    przydzialy = conn.execute(
        "SELECT faktura_zakupu_id, kwota_grosze FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ? "
        "ORDER BY faktura_zakupu_id",
        (przelew,),
    ).fetchall()
    assert [(int(f), int(k)) for f, k in przydzialy] == [(faktura_1, 100000), (faktura_2, 200000)]


def test_przelew_zakupu_nadplacajacy_fakture_wymaga_zgody(conn):
    faktura = _faktura_zakupu(conn, nr="3", brutto="1000.00")
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-1100.00"), opis="zaplata FZ/3")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_zaplate_zakupu(conn, przelew, przydzialy=[(faktura, Decimal("1100.00"))])
    assert blad.value.kod == "bank.nadplata_faktury"
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup").fetchone()[0] == 0

    dop.rozdziel_zaplate_zakupu(
        conn, przelew, przydzialy=[(faktura, Decimal("1100.00"))], zgoda_na_nadplate=True
    )
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup").fetchone()[0] == 1
