"""Strona KPiR: korekta kosztu o VAT po utracie zwolnienia idzie tą samą funkcją co CLI i okno.

Bez utraty zwolnienia nie ma czego korygować: strona odmawia (400) i nie zapisuje wpisu.
Dodatnie scenariusze (utrata i decyzja o VAT) testuje `tests/test_kpir_korekta_vat_utrata.py`
na tej samej usłudze, bo budowa pełnego scenariusza sprzedaży jest w jego fixturach.
"""

from __future__ import annotations

from tests.web import dane_testowe
from tests.web.dane_faktur import liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "token-korekty-vat-0123456789abcdef"


@pokrywa_mutacje("korekta_vat_po_utracie")
def test_korekta_vat_bez_utraty_odmawia_i_nie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)

    strona = klient.get("/ksiega?rok=2026")
    assert strona.status_code == 200
    assert "Korekta VAT po utracie zwolnienia" in strona.text

    odp = klient.post(
        "/ksiega/korekta-vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"},
    )

    assert odp.status_code == 400, odp.text
    assert "Nie ma czego korygować" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE kol8_opis LIKE 'Korekta kosztu o VAT%'") == 0
