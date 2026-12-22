"""Ostrzeżenie o wypłacie z rachunku walutowego także przy automatycznym dopasowaniu (uwaga 4 recenzji L002).

Faktura zakupu 1230,00 EUR (1000,00 + 230,00) z numerem w opisie i wypłata -1230,00 EUR z rachunku w EUR. Na księgach
rachunkowych (bez KPiR) automat przypisuje ją jako pewną. Ręczne zatwierdzenie już wtedy dawało ostrzeżenie, a automat
nie: wypłata zmniejsza środki własne w EUR, a różnicy od nich program nie liczy.
"""

from decimal import Decimal
from pathlib import Path

from eliczydlo.bank import dopasowanie as dop
from tests.test_bank_dopasowanie import _dodaj_pozycje, _rachunek_wlasny, conn  # noqa: F401  (fixture)
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

IBAN_EUR = "DE89370400440532013000"


def test_automat_wyplata_walutowa_dostaje_ostrzezenie_w_raporcie(conn):
    _rachunek_wlasny(conn, IBAN_EUR, "EUR")
    # Płatność z 2026-09-05 (data domyślna pozycji) musi być po wystawieniu, inaczej automat jej nie dopasuje.
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-09-01")
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', numer_faktury = 'FAKT/9/2026' WHERE id = ?", (faktura_id,)
    )
    conn.commit()
    # P_18A = 2 w dokumencie: bez tej odpowiedzi i bez kursu automat nie wie, czy zapłata wymaga MPP, i oddaje parę
    # człowiekowi.
    xml = Path(conn.execute("SELECT sciezka_xml FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0])
    tresc = xml.read_text(encoding="utf-8")
    assert "</Adnotacje>" in tresc
    xml.write_text(tresc.replace("</Adnotacje>", "<P_18A>2</P_18A></Adnotacje>"), encoding="utf-8")
    pozycja_id = _dodaj_pozycje(
        conn, rachunek_wlasny=IBAN_EUR, kwota=Decimal("-1230.00"), opis="Platnosc za FAKT/9/2026"
    )

    raport = dop.dopasuj_wszystkie(conn, roznica_w_kpir=False)

    assert raport.dopasowane_automatycznie == (pozycja_id,)
    assert len(raport.ostrzezenia) == 1
    assert "Wypłata z rachunku w walucie EUR" in raport.ostrzezenia[0]
    assert "art. 15a ust. 3 pkt 3 oraz ust. 2 pkt 3 ustawy o CIT" in raport.ostrzezenia[0]


def test_automat_bez_wyplaty_walutowej_nie_daje_ostrzezenia(conn):
    # Wpływ z rachunku w złotych nie zmniejsza środków w walucie obcej: raport zostaje bez ostrzeżeń.
    # Płatność z 2026-09-05 (data domyślna pozycji) musi być po wystawieniu, inaczej automat jej nie dopasuje.
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-09-01")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = 'FAKT/10/2026' WHERE id = ?", (faktura_id,))
    conn.commit()
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc za FAKT/10/2026")

    raport = dop.dopasuj_wszystkie(conn, roznica_w_kpir=False)

    assert raport.dopasowane_automatycznie == (pozycja_id,)
    assert raport.ostrzezenia == ()
