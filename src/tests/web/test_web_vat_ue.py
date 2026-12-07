"""Ekran „VAT-UE” na stronie: okres i formularze, odmowa złego id faktury.

Dowody: strona pokazuje te same formularze, które prowadzą do adapterów
`polecenia.*_vat_ue` (akcje POST, każda z jednorazowym tokenem), a odmowa
zlego id faktury to komunikat na stronie, nie zapis.

MUTACJA-DOWOD: w `web/trasy/vat_ue.py::posrednik` usunięcie sprawdzenia
`isdigit()` → czerwony `test_posrednik_bez_numeru_faktury_to_odmowa`.
"""

from __future__ import annotations

from tests.web.pomocnicze import zaloguj

TOKEN = "token-vat-ue-0123456789abcdef"


def test_strona_vat_ue_pokazuje_okres_i_wszystkie_formularze(klient, konto, zegar):
    zaloguj(klient, zegar)
    odp = klient.get("/vat-ue?okres=2026-09")
    assert odp.status_code == 200
    assert "Informacje za 2026-09" in odp.text
    assert 'action="/vat-ue/generuj"' in odp.text
    assert 'action="/vat-ue/odnotuj"' in odp.text
    assert 'action="/vat-ue/posrednik"' in odp.text


def test_posrednik_bez_numeru_faktury_to_odmowa(klient, konto, zegar):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/posrednik",
        data={"csrf": csrf, "token_operacji": TOKEN, "faktura_id": "abc", "posrednik": "1"},
    )
    assert "Podaj numer id faktury" in odp.text
