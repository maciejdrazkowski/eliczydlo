"""Ekran „Kontrola” (krok 3) na stronie: widok = ten sam adapter co okno
i `rozliczenie status` w CLI; `oznacz_kontrole_zakonczona` zostawia wpis
w `dziennik_zdarzen`, a drugi POST z tym samym tokenem nie
dopisuje drugiego.

MUTACJA-DOWOD: w `web/trasy/kontrola_miesiaca.py`
`operacje.jednorazowo` zastąpione bezpośrednim `wykonaj` → czerwony
`test_zakonczenie_kontroli_zostawia_wpis_w_dzienniku_i_jest_jednorazowe`
(drugi POST dopisuje drugi wpis); po cofnięciu zielony.
"""

from __future__ import annotations

import pytest

from eliczydlo.klienci import polecenia
from tests.conftest import zasiej_zbieg_tytulow
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import OKRES, TOKEN, kontekst, liczba_dziennika, tekst_strony, uruchom_cli


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Zaliczka i składka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    zasiej_zbieg_tytulow(baza_ksiegowa)


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_widok_kontroli_zgodny_z_adapterem_i_cli(klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys):
    stan = polecenia.pobierz_stan_rozliczenia_miesiaca(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    odp = klient.get(f"/kontrola?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    for krok in stan.kroki:
        assert f"{krok.nazwa}: {krok.status}" in tekst
    for problem in stan.kroki[2].problemy:
        assert problem.opis in tekst
    assert ('action="/kontrola/zakoncz"' in odp.text) == (not stan.kroki[2].problemy)
    _, wyjscie = uruchom_cli(podmiot_web, capsys, "rozliczenie", "status", "--okres", OKRES)
    for krok in stan.kroki:
        assert f"{krok.numer}. {krok.nazwa}: {krok.status}" in wyjscie
        assert f"{krok.nazwa}: {krok.status}" in tekst


def test_okres_spoza_kształtu_to_400(klient, csrf_sesji):
    assert klient.get("/kontrola?okres=2026-13").status_code == 400
    assert klient.get("/kontrola?okres=abc").status_code == 400


@pokrywa_mutacje("oznacz_kontrole_zakonczona")
@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_zakonczenie_kontroli_zostawia_wpis_w_dzienniku_i_jest_jednorazowe(
    klient, csrf_sesji, baza_ksiegowa, podmiot_web, forma_prawna, capsys
):
    if forma_prawna == "sp_zoo":
        # Spółka potrzebuje otwartego okresu obrotowego, inaczej krok 3 ma problem „brak okresu”.
        kod, wyjscie = uruchom_cli(
            podmiot_web, capsys, "ksiegi", "okres", "otworz", "--nazwa", "2026", "--od", "2026-01-01", "--do", "2026-12-31"
        )
        uruchom_cli(podmiot_web, capsys, "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2026-01-01")
        assert kod == 0, wyjscie
    przed = liczba_dziennika(baza_ksiegowa, "kontrola_miesiaca.zakonczona")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "okres": OKRES}
    pierwszy = klient.post("/kontrola/zakoncz", data=dane)
    drugi = klient.post("/kontrola/zakoncz", data=dane)
    assert pierwszy.status_code == drugi.status_code == 200
    assert "oznaczona jako zakończona" in pierwszy.text
    assert "nie została wykonana drugi raz" in drugi.text
    wiersz = baza_ksiegowa.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'kontrola_miesiaca.zakonczona' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert OKRES in wiersz[0]
    assert liczba_dziennika(baza_ksiegowa, "kontrola_miesiaca.zakonczona") == przed + 1


def test_zakonczenie_bez_okresu_i_z_zlym_tokenem(klient, csrf_sesji):
    assert klient.post("/kontrola/zakoncz", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres": "zly"}).status_code == 400
    assert klient.post("/kontrola/zakoncz", data={"csrf": csrf_sesji, "token_operacji": "krotki", "okres": OKRES}).status_code == 400
