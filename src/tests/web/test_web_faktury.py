"""Listy faktur sprzedaży i zakupu: widok równa się
wynikowi `polecenia.pobierz_faktury_sprzedazy` / `pobierz_faktury_zakupu`,
na obu torach księgowych (KPiR i księgi handlowe)."""

from __future__ import annotations

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.web.formaty import kwota, tekst
from tests.conftest import kontekst_testowy
from tests.web import dane_testowe
from tests.web.narzedzia_html import tabele, tekst_widoczny

TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])


@TORY
def test_lista_faktur_sprzedazy_rowna_sie_adapterowi(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    wiersze = polecenia.pobierz_faktury_sprzedazy(ustawienia.cfg, baza_ksiegowa, 2026, kontekst=kontekst_testowy())
    assert len(wiersze) == 2

    odp = klient.get("/faktury-sprzedaz?rok=2026")

    assert odp.status_code == 200
    (tabela,) = tabele(odp.text)
    oczekiwane = [
        [
            w.numer,
            tekst(w.data_wystawienia),
            tekst(w.nabywca_nazwa),
            tekst(w.nabywca_nip),
            kwota(w.brutto),
            w.status_opis,
            tekst(w.nr_ksef),
            f"BRAK: {w.braki_ksiegowania}" if w.braki_ksiegowania else ("—" if w.status == "robocza" else "komplet"),
        ]
        for w in wiersze
    ]
    assert tabela[0] == list(_ETYKIETY_SPRZEDAZY)
    assert tabela[1:] == oczekiwane
    assert f"Faktur w roku: {len(wiersze)}" in tekst_widoczny(odp.text)


@TORY
def test_lista_faktur_zakupu_rowna_sie_adapterowi(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    dane_testowe.zasiej_faktury_zakupu(baza_ksiegowa)
    wiersze = polecenia.pobierz_faktury_zakupu(ustawienia.cfg, baza_ksiegowa, 2026, kontekst=kontekst_testowy())
    assert len(wiersze) == 2

    odp = klient.get("/faktury-zakup?rok=2026")

    assert odp.status_code == 200
    (tabela,) = tabele(odp.text)
    oczekiwane = [
        [
            w.nr_ksef,
            w.numer_faktury,
            tekst(w.sprzedawca_nazwa),
            tekst(w.sprzedawca_nip),
            w.data_wystawienia,
            kwota(w.netto),
            kwota(w.vat),
            kwota(w.brutto),
            w.status_opis,
        ]
        for w in wiersze
    ]
    assert tabela[0] == list(_ETYKIETY_ZAKUPU)
    assert tabela[1:] == oczekiwane


_ETYKIETY_SPRZEDAZY = ("Numer", "Data wystawienia", "Kontrahent", "NIP", "Brutto", "Status", "Nr KSeF", "Księgi")
_ETYKIETY_ZAKUPU = (
    "Nr KSeF",
    "Nr faktury dostawcy",
    "Sprzedawca",
    "NIP sprzedawcy",
    "Data wystawienia",
    "Netto",
    "VAT",
    "Brutto",
    "Status",
)


@TORY
def test_puste_listy_faktur_mowia_o_braku(klient, csrf_sesji, forma_prawna):
    for adres, zdanie in (
        ("/faktury-sprzedaz?rok=2025", "Brak faktur sprzedaży w tym roku."),
        ("/faktury-zakup?rok=2025", "Brak faktur zakupu w tym roku."),
    ):
        odp = klient.get(adres)
        assert odp.status_code == 200
        assert zdanie in tekst_widoczny(odp.text)
        assert not tabele(odp.text)


def test_faktury_sa_w_menu_i_zly_rok_to_400(klient, csrf_sesji):
    menu = tekst_widoczny(klient.get("/").text)
    assert "Faktury sprzedaży" in menu and "Faktury zakupu" in menu
    assert klient.get("/faktury-sprzedaz?rok=jutro").status_code == 400
    assert klient.get("/faktury-zakup?rok=1900").status_code == 400
