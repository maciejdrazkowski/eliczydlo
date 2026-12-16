"""Dokumentacja polityki na stronie sprawozdania (UoR art. 10).

Przycisk wołał tę samą usługę co CLI `ksiegi polityka dokumentacja` i okno:
test sprawdza plik w odpowiedzi oraz wpis w dzienniku zdarzeń.
"""

from __future__ import annotations

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, zasiej_ksiegi


@pokrywa_mutacje("wydruk_dokumentacji_polityki")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dokumentacja_polityki_zapisuje_plik_i_wpis_dziennika(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    odp = klient.post(
        "/sprawozdanie/dokumentacja-polityki",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN},
    )
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    tekst = odp.content.decode("utf-8")
    assert tekst.startswith("Dokumentacja przyjętych zasad (polityki) rachunkowości\n")
    assert "Brak wpisu: metoda wyceny" in tekst
    assert liczba_dziennika(ustawienia, "dokumentacja_polityki") == 1
