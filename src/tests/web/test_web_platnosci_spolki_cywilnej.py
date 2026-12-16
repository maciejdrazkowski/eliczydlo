"""Ekran „Płatności” (krok 6) spółki cywilnej na stronie: wiersz VAT spółki, bez PIT-36L, a zaliczki
wspólników jako informacja w tekście strony. Strona czyta tę samą funkcję co okno i CLI
(`klienci.polecenia.pobierz_platnosci_miesiaca`), więc liczby i zdania porównuje z nią.
"""

from __future__ import annotations

import pytest

from eliczydlo.klienci import polecenia
from tests.web.pomocnicze_miesiaca import OKRES, kontekst, tekst_strony


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_platnosci_spolki_cywilnej_vat_bez_pit_zaliczki_jako_informacja(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    dane = polecenia.pobierz_platnosci_miesiaca(
        ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst()
    )
    odp = klient.get(f"/platnosci?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)

    # Spółka nie ma PIT-36L ani składki zdrowotnej: pozycje to co najwyżej VAT (zależy od metody
    # z profilu w tej bazie) i nic więcej.
    assert {p.rodzaj for p in dane.pozycje} <= {"vat"}
    assert "PIT-36L" not in tekst
    assert dane.informacje
    for zdanie in dane.informacje:
        assert zdanie in tekst
    assert "nie są policzone" in tekst
