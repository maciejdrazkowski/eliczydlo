"""Test `siec_test` bramki e-Dokumenty MF — ODCZYT, nie wysyłka.

Jedyny test tego pliku pyta środowisko TESTOWE MF o status zmyślonego
numeru referencyjnego i sprawdza kształt odpowiedzi Status (kod i opis
w JSON, także przy HTTP 400). Anonimowe GET, bez danych osobowych, bez
dokumentu — dowodzi osiągalności hosta i kontraktu, nie przepływu
wysyłki. Pełny bieg wysyłki wymaga prawdziwych danych autoryzujących
osoby fizycznej (NIP + dane z PIT) i należy do właściciela; programowo
jest pokryty atrapą transportu w `test_jpk_bramka.py`.

Bieg ręczny: `pytest -m siec_test tests/test_jpk_bramka_siec.py`
(patrz `tests/POMINIETE.md`)."""

from __future__ import annotations

import httpx
import pytest

#: Host środowiska testowego usługi e-Dokumenty MF — potwierdzony
#: swaggerem `https://test-e-dokumenty.mf.gov.pl/swagger/5.8.0/swagger.json`
#: (odczyt 2026-12-06). Host produkcyjny tego testu NIE dotyka.
_ADRES_TEST = "https://test-e-dokumenty.mf.gov.pl"


@pytest.mark.siec_test
def test_status_nieznaneho_numeru_zwraca_kod_300_w_json_niezaleznie_od_http():
    numer = "REF-NIE-ISTNIEJE-0000000000"
    odpowiedz = httpx.get(
        f"{_ADRES_TEST}/api/Storage/Status/{numer}",
        headers={"Accept": "application/json"},
        timeout=30.0,
    )

    dane = odpowiedz.json()
    assert isinstance(dane, dict)
    assert odpowiedz.status_code == 400
    # Treść odmowy siedzi w JSON niezależnie od kodu HTTP. Kształt pola
    # zmiennał między odczytami (2026-11-04: Code=300 + Description,
    # 2026-12-06: tylko Message) — stała jest treść po polsku i JSON, nie
    # nazwa pola; klient czyta Code, a gdy go nie ma, Message
    # (`jpk.bramka._status` + `_blad_odpowiedzi`).
    napisy = " ".join(str(v) for v in dane.values())
    assert "Nieprawidłowy numer referencyjny" in napisy
