"""Strona skrzynki pokazuje pozycję ZUA z umowy płacowej z terminem 7 dni.

Skrzynka czyta te same terminy co CLI i okno (`terminy_podmiotu`), więc strona nie liczy nic sama. Umowa zaczyna się
za dwa dni od dzisiaj, a termin 7 dni wypada za dziewięć dni, więc nie jest minięty w chwili testu.
"""

from __future__ import annotations

from datetime import date, timedelta

from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import kontekst_testowy

PESEL_PRACOWNIK = "90010100009"


def test_skrzynka_pokazuje_zua_umowy_z_terminem_7_dni(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    start = date.today() + timedelta(days=2)
    umowa_id = uslugi_place.zapisz_umowe_placowa(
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

    strona = klient.get("/skrzynka")

    assert strona.status_code == 200
    assert f"ZUS ZUA, umowa nr {umowa_id} (od {start.isoformat()})" in strona.text
    assert f"python -m eliczydlo zus zgloszenie --rodzaj ZUA --umowa {umowa_id}" in strona.text
