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
