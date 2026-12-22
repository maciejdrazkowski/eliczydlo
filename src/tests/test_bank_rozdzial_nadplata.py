"""Rozdział wypłaty na faktury zakupu i zgoda na nadpłatę (punkt 1 recenzji L002).

Kwoty liczone ręcznie, dane fikcyjne:
- przelew 3000,00 zł na dwie faktury zakupu 1000,00 zł i 2000,00 zł: przydziały 100000 i 200000 gr, suma 3000,00 zł;
- wpływ 1010,00 zł na fakturę sprzedaży 1000,00 zł (813,01 + 186,99): bez zgody odmowa, ze zgodą przypisanie
  i nadpłata 10,00 zł do zwrotu w raporcie rozrachunków.
"""

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import rozrachunki
from eliczydlo.bledy import BankError
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje, conn  # noqa: F401  (fixture)
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

DZIEN_RAPORTU = date(2026, 9, 30)
NR_KSEF_DRUGIEJ = "9999999999-20260905-ABCDEF654321-A1"


def _przydzialy_zakupu(conn, pozycja_id: int) -> list[tuple[int, int]]:
    return [
        (int(w[0]), int(w[1]))
        for w in conn.execute(
            "SELECT faktura_zakupu_id, kwota_grosze FROM wyciag_pozycja_przydzial_zakupu "
            "WHERE pozycja_id = ? ORDER BY faktura_zakupu_id",
            (pozycja_id,),
        ).fetchall()
    ]


def test_wyplata_rozdzielona_na_dwa_zakupy_zdejmuje_obie_faktury(conn):
    zakup_1 = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="0.00")
    zakup_2 = _dodaj_fakture_zakupu(conn, netto="2000.00", vat="0.00", nr_ksef=NR_KSEF_DRUGIEJ)
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-3000.00"), opis="przelew zbiorczy za dwie faktury")

    dop.rozdziel_wplate(
        conn, przelew, przydzialy=[(zakup_1, Decimal("1000.00")), (zakup_2, Decimal("2000.00"))]
    )

    assert _przydzialy_zakupu(conn, przelew) == [(zakup_1, 100000), (zakup_2, 200000)]
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ?", (przelew,)).fetchone()[0] == 0
    assert przelew not in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}
    # Reszta obu faktur to zero, więc kolejna wypłata na którąkolwiek z nich dostanie odmowę jako opłaconej.
    assert dop._reszta_przed_platnoscia(conn, "zakup", zakup_1, DZIEN_RAPORTU) == Decimal("0")
    assert dop._reszta_przed_platnoscia(conn, "zakup", zakup_2, DZIEN_RAPORTU) == Decimal("0")


def test_rozdzial_wyplaty_odmawia_gdy_suma_nie_rowna_sie_platnosci(conn):
    zakup_1 = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="0.00")
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-3000.00"), opis="przelew zbiorczy")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_wplate(conn, przelew, przydzialy=[(zakup_1, Decimal("1000.00"))])

    assert blad.value.kod == "bank.rozdzial_suma"
    assert _przydzialy_zakupu(conn, przelew) == []


def test_wplyw_1010_na_fakture_1000_bez_zgody_odmawia_i_mowi_co_zrobic(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/10", pozycje=(("23", "813.01", "186.99"),))
    wplyw = _dodaj_pozycje(conn, kwota=Decimal("1010.00"), opis="przelew od klienta")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, wplyw, faktura_id=faktura_id, typ="sprzedaz")

    assert blad.value.kod == "bank.nadplata_faktury"
    assert "--zgoda-na-nadplate" in str(blad.value)
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wplyw,)).fetchone()[0] is None


def test_wplyw_1010_na_fakture_1000_ze_zgoda_przypisuje_i_pokazuje_zwrot(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/11", pozycje=(("23", "813.01", "186.99"),))
    wplyw = _dodaj_pozycje(conn, kwota=Decimal("1010.00"), opis="przelew od klienta")

    dop.zatwierdz_dopasowanie(conn, wplyw, faktura_id=faktura_id, typ="sprzedaz", zgoda_na_nadplate=True)

    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wplyw,)).fetchone()[0] == faktura_id
    raport = rozrachunki.zbuduj_raport(conn, DZIEN_RAPORTU)
    wiersze = [f for f in raport.nieoplacone_faktury if f.numer == "FV/2026/11"]
    assert len(wiersze) == 1
    assert wiersze[0].do_zaplaty == Decimal("-10.00")
    tekst = rozrachunki.sformatuj_tekstowo(raport)
    assert "do zwrotu" in tekst and "10.00" in tekst
