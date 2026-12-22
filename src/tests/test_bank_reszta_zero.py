"""Reszta zero to nic do zapłacenia, a nie brak danych (uwaga 2 recenzji L002).

Faktura zakupu 1230,00 zł (1000,00 netto + 230,00 VAT) zapłacona gotówką bez rachunku w całości. Reszta przed
przelewem to 1230,00 - 1230,00 = 0,00 zł, więc kolejny przelew 1230,00 zł nie ma czego pokryć. Stara
`_reszta_przed_platnoscia` zwracała `None` i dla zera, i dla braku danych, więc przelew przechodził.
"""

from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bledy import BankError
from tests.test_bank_dopasowanie import _dodaj_pozycje, conn  # noqa: F401  (fixture)
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu


def _zaplata_gotowka_w_calosci(conn, faktura_id: int) -> None:
    """Zapłata gotówką bez rachunku na całe brutto 1230,00 zł (wiersz `zaplata_bez_rachunku`)."""
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, ?, ?)",
        (faktura_id, "2026-09-01", "1230.00"),
    )
    conn.commit()


def test_zakup_zaplacony_gotowka_odmawia_przelewu_recznie(conn):
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    _zaplata_gotowka_w_calosci(conn, faktura_id)
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="przelew bez tytulu")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, przelew, faktura_id=faktura_id, typ="zakup")

    assert blad.value.kod == "bank.faktura_juz_oplacona"
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (przelew,)).fetchone()[0] is None


def test_automat_nie_przypisuje_przelewu_za_fakture_zaplacona_gotowka(conn):
    # Numer faktury w tytule daje kandydata „pewne”. Bez reszty automat ma go zostawić do przejrzenia, nie zapisać.
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = 'FAKT/7/2026' WHERE id = ?", (faktura_id,))
    conn.commit()
    _zaplata_gotowka_w_calosci(conn, faktura_id)
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc za FAKT/7/2026")

    raport = dop.dopasuj_wszystkie(conn)

    assert przelew not in raport.dopasowane_automatycznie
    assert [wiersz.pozycja_id for wiersz in raport.do_przejrzenia] == [przelew]
    assert "już czego zapłacić" in raport.do_przejrzenia[0].kandydat.powod
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (przelew,)).fetchone()[0] is None


def _faktura_o_numerze(conn, numer: str, nr_ksef: str) -> int:
    """Faktura zakupu 1230,00 zł o podanym numerze dostawcy."""
    faktura_id = _dodaj_fakture_zakupu(conn, nr_ksef=nr_ksef, netto="1000.00", vat="230.00")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = ? WHERE id = ?", (numer, faktura_id))
    conn.commit()
    return faktura_id


def test_przelew_pasujacy_tylko_kwota_nie_dostaje_kandydata_zaplaconego_gotowka(conn):
    gotowkowa = _faktura_o_numerze(conn, "FAKT/7/2026", "9999999999-20260901-ABCDEF123456-A1")
    _zaplata_gotowka_w_calosci(conn, gotowkowa)
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="przelew bez tytulu")

    assert dop.dopasuj_pozycje(conn, przelew) is None


def test_faktura_zaplacona_gotowka_nie_psuje_pewnosci_niezaplaconej(conn):
    # Opis wskazuje obie faktury po 1230,00 zł. Jedna jest zapłacona gotówką, więc przelew dotyczy tej drugiej.
    gotowkowa = _faktura_o_numerze(conn, "FAKT/7/2026", "9999999999-20260901-ABCDEF123456-A1")
    otwarta = _faktura_o_numerze(conn, "FAKT/8/2026", "9999999999-20260901-ABCDEF123456-B2")
    _zaplata_gotowka_w_calosci(conn, gotowkowa)
    # Faktury mają datę 10.09.2026, więc przelew z 20.09 nie jest sprzed wystawienia.
    przelew = _dodaj_pozycje(
        conn, kwota=Decimal("-1230.00"), opis="FAKT/7/2026 i FAKT/8/2026", data_waluty="2026-09-20"
    )

    kandydat = dop.dopasuj_pozycje(conn, przelew)

    assert (kandydat.faktura_id, kandydat.pewnosc) == (otwarta, "pewne")


def test_opis_z_numerem_zaplaconej_gotowka_wygrywa_z_sama_kwota(conn):
    # Druga faktura ma tę samą kwotę, ale opis jej nie wskazuje. Człowiek ma zobaczyć, że przelew za FAKT/7/2026
    # byłby drugą zapłatą, a nie propozycję opłacenia FAKT/8/2026.
    gotowkowa = _faktura_o_numerze(conn, "FAKT/7/2026", "9999999999-20260901-ABCDEF123456-A1")
    _faktura_o_numerze(conn, "FAKT/8/2026", "9999999999-20260901-ABCDEF123456-B2")
    _zaplata_gotowka_w_calosci(conn, gotowkowa)
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc za FAKT/7/2026")

    kandydat = dop.dopasuj_pozycje(conn, przelew)

    assert (kandydat.faktura_id, kandydat.pewnosc) == (gotowkowa, "niepewne")
    assert "już czego zapłacić" in kandydat.powod


def test_pominieta_faktura_zaplacona_gotowka_nie_jest_kandydatem(conn):
    faktura_id = _faktura_o_numerze(conn, "FAKT/7/2026", "9999999999-20260901-ABCDEF123456-A1")
    _zaplata_gotowka_w_calosci(conn, faktura_id)
    conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) VALUES (?, 'zakup prywatny')", (faktura_id,)
    )
    conn.commit()
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc za FAKT/7/2026")

    assert dop.dopasuj_pozycje(conn, przelew) is None
