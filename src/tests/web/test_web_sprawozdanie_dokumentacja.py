"""Dokumentacja polityki na stronie sprawozdania (UoR art. 10).

Przycisk wołał tę samą usługę co CLI `ksiegi polityka dokumentacja` i okno:
test sprawdza plik w odpowiedzi oraz wpis w dzienniku zdarzeń.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.uslugi import zdarzenia_podmiotu
from tests.conftest import kontekst_testowy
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


@pokrywa_mutacje("wydruk_dokumentacji_polityki")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dokumentacja_polityki_dziala_gdy_sprawozdanie_odmawia(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Spółka z KRS w 2020 i jedynym okresem 2027 odmawia bilansu (brak roku poprzedniego), ale
    # polityka nie zależy od bilansu: plik ma powstać tak samo jak przy zwykłym okresie.
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip, rok=2027)
    zdarzenia_podmiotu.zapisz_zdarzenie(
        baza_ksiegowa,
        rodzaj="wpis_krs",
        data=date(2020, 3, 15),
        kontekst=kontekst_testowy(reason="wpis KRS dokumentacji", nip=ustawienia.cfg.firma_nip),
    )
    odp = klient.post(
        "/sprawozdanie/dokumentacja-polityki",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN},
    )
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    tekst = odp.content.decode("utf-8")
    assert tekst.startswith("Dokumentacja przyjętych zasad (polityki) rachunkowości\n")
    assert "dokumentacja-polityki-2027-12-31.txt" in odp.headers["content-disposition"]
    assert liczba_dziennika(ustawienia, "dokumentacja_polityki") == 1
