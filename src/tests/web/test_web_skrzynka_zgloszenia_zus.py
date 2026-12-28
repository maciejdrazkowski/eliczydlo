"""Strona skrzynki pokazuje pozycję ZUA z umowy płacowej z terminem 7 dni.

Skrzynka czyta te same terminy co CLI i okno (`terminy_podmiotu`), więc strona nie liczy nic sama. Umowa zaczyna się
za dwa dni od dzisiaj, a termin 7 dni wypada za dziewięć dni, więc nie jest minięty w chwili testu.
"""

from __future__ import annotations

import re

from datetime import date, timedelta

import pytest

from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import kontekst_testowy

PESEL_PRACOWNIK = "90010100009"


def _zapisz_umowe_zua(ustawienia, baza_ksiegowa) -> int:
    start = date.today() + timedelta(days=2)
    return uslugi_place.zapisz_umowe_placowa(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy("umowa do skrzynki"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_PRACOWNIK,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst=start.isoformat(),
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )


def test_skrzynka_pokazuje_zua_umowy_z_terminem_7_dni(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    start = date.today() + timedelta(days=2)
    umowa_id = _zapisz_umowe_zua(ustawienia, baza_ksiegowa)

    strona = klient.get("/skrzynka")

    assert strona.status_code == 200
    assert f"ZUS ZUA, umowa nr {umowa_id} (od {start.isoformat()})" in strona.text
    assert f"python -m eliczydlo zus zgloszenie --rodzaj ZUA --umowa {umowa_id}" in strona.text


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_przycisk_zua_z_umowy_wiedzie_do_osoby_i_umowy_na_stronie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Przycisk „Przejdź” przy ZUA odsyła na stronę „Osoby i umowy” (panel zgłoszeń), nie na „Podatki”, w obu formach."""
    umowa_id = _zapisz_umowe_zua(ustawienia, baza_ksiegowa)

    strona = klient.get("/skrzynka")

    assert strona.status_code == 200
    assert f"ZUS ZUA, umowa nr {umowa_id}" in strona.text
    assert re.search(r'href="/kartoteka-placowa\?okres=[0-9]{4}-[0-9]{2}">Przejdź do ekranu: Osoby i umowy', strona.text)
