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
