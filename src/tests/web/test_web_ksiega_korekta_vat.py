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
TOKEN_BEZ_POTWIERDZENIA = "token-korekty-vat-fedcba9876543210"


@pokrywa_mutacje("korekta_vat_po_utracie")
def test_korekta_vat_bez_utraty_odmawia_i_nie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)

    strona = klient.get("/ksiega?rok=2026")
    assert strona.status_code == 200
    assert "Korekta VAT po utracie zwolnienia" in strona.text
    assert "zmniejszy koszty roku, do którego należy ten miesiąc" in strona.text
    # Etykieta potwierdzenia: bez roku, bo wpis z grudnia idzie do KPiR roku następnego.
    assert "zmniejszy koszty roku, do którego należy ten miesiąc; nie ma przeksięgowania" in strona.text
    assert "zmniejszy koszty roku 2026" not in strona.text

    odp = klient.post(
        "/ksiega/korekta-vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026", "potwierdz_korekte": "on"},
    )

    assert odp.status_code == 400, odp.text
    assert "Nie ma czego korygować" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE kol8_opis LIKE 'Korekta kosztu o VAT%'") == 0


def test_korekta_vat_bez_potwierdzenia_odmawia_przed_tokenem(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Wysłanie bez zaznaczonego potwierdzenia dostaje odmowę przed usługą i nie zużywa tokenu:
    wysłanie z tym samym tokenem, już z potwierdzeniem, dochodzi do usługi (tu: „Nie ma czego korygować”,
    bo bez utraty zwolnienia korekty nie ma)."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)

    bez_potwierdzenia = klient.post(
        "/ksiega/korekta-vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_BEZ_POTWIERDZENIA, "rok": "2026"},
    )
    assert bez_potwierdzenia.status_code == 400, bez_potwierdzenia.text
    assert "Zaznacz potwierdzenie" in bez_potwierdzenia.text
    # Odmowa podaje ten sam sens co etykieta: rok zmniejszany wynika z miesiąca wpisu, nie z roku w widoku.
    assert "zmniejszy koszty roku, do którego należy ten miesiąc" in bez_potwierdzenia.text
    assert "zmniejszy koszty roku 2026" not in bez_potwierdzenia.text
    assert "Nie ma czego korygować" not in bez_potwierdzenia.text

    z_potwierdzeniem = klient.post(
        "/ksiega/korekta-vat",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_BEZ_POTWIERDZENIA,
            "rok": "2026",
            "potwierdz_korekte": "on",
        },
    )
    assert "Nie ma czego korygować" in z_potwierdzeniem.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE kol8_opis LIKE 'Korekta kosztu o VAT%'") == 0
