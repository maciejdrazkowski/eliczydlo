"""Miesiąc w nagłówku strony: jeden wybór dla wszystkich ekranów miesięcznych.

Zegar strony ustawiony na 14.12.2026: bez `?okres=` nagłówek pokazuje listopad 2026,
czyli ostatni zakończony miesiąc. Nagłówek czytany jest z elementu `okres-naglowka`,
a odsyłacze menu niosą ten sam miesiąc w `?okres=`.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest

from tests.web.dane_faktur import TOKEN, wstaw_fakture_zakupu


def _naglowek(odpowiedz) -> str:
    trafienie = re.search(r'id="okres-naglowka"[^>]*>([^<]*)<', odpowiedz.text)
    assert trafienie is not None, "strona nie ma nagłówka okresu"
    return trafienie.group(1).strip()


@pytest.fixture
def zegar_14_grudnia(zegar):
    zegar.teraz = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    return zegar


@pytest.fixture
def zegar_10_stycznia(zegar):
    zegar.teraz = datetime(2027, 1, 10, 10, 0, 0, tzinfo=UTC)
    return zegar


def test_bez_okresu_naglowek_pokazuje_ostatni_zakonczony_miesiac(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.get("/bank")
    assert odpowiedz.status_code == 200
    assert _naglowek(odpowiedz) == "listopad 2026"


def test_okres_z_zapytania_zmienia_naglowek_i_odsylacze(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.get("/bank?okres=2026-10")
    assert odpowiedz.status_code == 200
    assert _naglowek(odpowiedz) == "październik 2026"
    assert "?okres=2026-10" in odpowiedz.text
    assert klient.get("/bank?okres=2026-13").status_code == 400


def test_odmowa_zapisu_na_ekranie_banku_zostawia_miesiac_z_formularza(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.post(
        "/bank/mt940",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres": "2026-09"},
        files={"plik": ("wyciag.sta", b"to nie jest wyciag", "application/octet-stream")},
    )
    assert _naglowek(odpowiedz) == "wrzesień 2026"
    assert "?okres=2026-09" in odpowiedz.text


def test_lista_zakupow_bez_parametrow_bierze_rok_z_naglowka(zegar_10_stycznia, klient, csrf_sesji, baza_ksiegowa):
    wstaw_fakture_zakupu(baza_ksiegowa, numer="FV/ZAKUP/GRUDZIEN", data_wystawienia="2026-12-03")
    odpowiedz = klient.get("/faktury-zakup")
    assert odpowiedz.status_code == 200
    assert _naglowek(odpowiedz) == "grudzień 2026"
    assert "FV/ZAKUP/GRUDZIEN" in odpowiedz.text


def _menu(tekst: str) -> str:
    poczatek = tekst.index('<nav id="menu"')
    return tekst[poczatek : tekst.index("</nav>", poczatek)]


@pytest.mark.parametrize(
    ("adres", "okres"),
    [("/bank?okres=2025-12", "2025-12"), ("/bank", "2026-11")],
)
def test_kazdy_odsylacz_menu_niesie_okres(zegar_14_grudnia, klient, csrf_sesji, adres, okres):
    odpowiedz = klient.get(adres)
    assert odpowiedz.status_code == 200
    # Marka (przełącznik podmiotu) i przycisk zamknięcia menu to nie pozycje nawigacji.
    pozycje = [
        href
        for href in re.findall(r'<a href="([^"]*)"', _menu(odpowiedz.text))
        if href.startswith("/") and href != "/centrum/podmioty"
    ]
    assert len(pozycje) >= 10
    assert all(href.endswith(f"?okres={okres}") for href in pozycje), [
        href for href in pozycje if not href.endswith(f"?okres={okres}")
    ]


# Ekrany miesięczne z formularzami POST. Wyliczenia i płatności miesiąca nie mają formularzy w szablonach.
MIESIECZNE_EKRANY = ("/bank", "/wysylki", "/podsumowanie", "/podatki", "/vat-jpk", "/vat-ue", "/zamkniecie", "/dra-rca-platnika")


@pytest.mark.parametrize("sciezka", MIESIECZNE_EKRANY)
def test_formularze_miesieczne_niosa_ukryty_okres_naglowka(zegar_14_grudnia, klient, csrf_sesji, sciezka):
    odpowiedz = klient.get(f"{sciezka}?okres=2026-10")
    assert odpowiedz.status_code == 200
    formularze = [
        trafienie.group(1)
        for trafienie in re.finditer(r'<form\b[^>]*method="post"[^>]*>(.*?)</form>', odpowiedz.text, re.S)
        if 'action="/wyloguj"' not in trafienie.group(0)
    ]
    assert formularze, "strona miesięczna bez formularzy POST"
    for tresc in formularze:
        znaczniki = re.findall(r'<input\b[^>]*name="okres(?:_ekranu)?"[^>]*>', tresc)
        if any('type="hidden"' not in znacznik for znacznik in znaczniki):
            continue  # pole okresu wpisywane przez człowieka (np. okres wpłaty), nie nagłówek
        wartosci = [re.search(r'value="([^"]*)"', znacznik).group(1) for znacznik in znaczniki]
        assert wartosci == ["2026-10"], tresc[:200]


def test_post_bierze_rok_z_formularza_a_pusty_rok_z_zegara(zegar_14_grudnia, klient, csrf_sesji):
    """Trasy POST nie biorą roku z nagłówka: pusty `rok` to rok zegara (2026), a nie rok miesiąca 2025-12."""

    def wyslij(rok: str, token: str, zapytanie: str = ""):
        return klient.post(
            f"/zamkniecia/rok{zapytanie}",
            data={"csrf": csrf_sesji, "token_operacji": token, "rok": rok, "potwierdzenie": "ZAMKNIJ ROK 2026"},
        )

    pusty = wyslij("", "token-rok-pusty-0123456789abcdef", "?okres=2025-12")
    jawny = wyslij("2026", "token-rok-jawny-0123456789abcdef")
    assert pusty.status_code == jawny.status_code
    assert pusty.status_code != 400
