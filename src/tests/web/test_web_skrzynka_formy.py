"""Strona Skrzynka: nazwy zeznania i wpłat idą z formy z profilu, nie z domyślnego PIT-36L.

Forma ryczałtu daje zeznanie PIT-28 i wpłaty ryczałtu; PIT-36L na tej stronie się nie pojawia.
Strona czyta to samo, co `polecenia.pobierz_skrzynke_pracy` (ta sama usługa co CLI i okno).
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.web.narzedzia_html import tekst_widoczny

_DZIS = date(2026, 12, 7)
_TERAZ = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _staly_zegar_skrzynki(monkeypatch):
    monkeypatch.setattr(uslugi_skrzynka, "_dzis", lambda: _DZIS)
    monkeypatch.setattr(uslugi_skrzynka, "_teraz", lambda: _TERAZ)


def test_skrzynka_ryczaltu_pokazuje_zeznanie_pit_28_bez_pit_36l(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )

    odp = klient.get("/skrzynka")

    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert "Zeznanie PIT-28 za 2026 i wpłata podatku z zeznania" in tekst
    assert "PIT-36L" not in tekst
    assert "Zaliczka PIT (" not in tekst
