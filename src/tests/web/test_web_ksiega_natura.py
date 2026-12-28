"""Strona KPiR: wynagrodzenie w naturze wpisu zapisuje ta sama funkcja co CLI i okno.

Wpis z wynagrodzeniem księgujemy przez `kpir_model` (lista płac), a kwotę podajemy formularzem
tak jak przeglądarka: tekstem z przecinkiem. Odmowę sprawdzamy na skutku w bazie, nie w tekście.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from eliczydlo.kpir import model as kpir_model
from tests.web import dane_testowe
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "token-natury-0123456789abcdef"

_FORMULARZ_NATURY = re.compile(r'<form method="post" action="/ksiega/natura\?okres=[0-9]{4}-[0-9]{2}"[^>]*>(.*?)</form>', re.S)
_POLE_UKRYTE = re.compile(r'<input type="hidden" name="([^"]+)" value="([^"]*)">')


def _pola_formularza_natury(html: str) -> dict[str, str]:
    """Pola ukryte formularza z wyrenderowanej strony, dokładnie tak jak wysyła je przeglądarka.

    Brak pola `csrf` w szablonie zostaje tu widoczny: POST bez niego dostaje 403."""
    formularz = _FORMULARZ_NATURY.search(html)
    assert formularz is not None, "na stronie KPiR nie ma formularza wynagrodzenia w naturze"
    return dict(_POLE_UKRYTE.findall(formularz.group(1)))


def _wynagrodzenie(baza_ksiegowa) -> int:
    return kpir_model.zaksieguj_wynagrodzenia_listy(
        baza_ksiegowa,
        rok=2026,
        miesiac="2026-03",
        data_zdarzenia=date(2026, 3, 31),
        numer_dowodu="Lista płac nr 1",
        opis="Lista płac nr 1 za 03.2026",
        kol14=Decimal("4826.00"),
        zrodlo_id=1,
    )


@pokrywa_mutacje("ustaw_wynagrodzenie_natura")
def test_ksiega_natura_zapisuje_kwote_i_odmawia_ponad_kol14(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    wpis = _wynagrodzenie(baza_ksiegowa)

    strona = klient.get("/ksiega?rok=2026")
    assert strona.status_code == 200
    assert "Wynagrodzenie w naturze z kol. 14" in strona.text

    dane = {**_pola_formularza_natury(strona.text), "kwota": "4826,00"}
    assert dane["wpis_id"] == str(wpis)
    odp = klient.post("/ksiega/natura", data=dane)
    assert odp.status_code == 200, odp.text
    kwota = baza_ksiegowa.execute(
        "SELECT kwota FROM wynagrodzenie_natura WHERE kpir_wpis_id = ?", (wpis,)
    ).fetchone()[0]
    assert kwota == "4826.00"

    odp = klient.post(
        "/ksiega/natura",
        data={**dane, "token_operacji": TOKEN + "x", "kwota": "4826,01"},
    )
    assert odp.status_code == 400
    assert baza_ksiegowa.execute("SELECT kwota FROM wynagrodzenie_natura").fetchone()[0] == "4826.00"


def test_ten_sam_token_z_inna_kwota_zmienia_wynagrodzenie_w_naturze(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Inna kwota w tym samym formularzu to nowy zapis (skrót danych), a wpis zostaje jeden: ON CONFLICT ustawia kwotę.
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    wpis = _wynagrodzenie(baza_ksiegowa)
    dane = {**_pola_formularza_natury(klient.get("/ksiega?rok=2026").text), "kwota": "4826,00"}
    assert klient.post("/ksiega/natura", data=dane).status_code == 200

    zmiana = klient.post("/ksiega/natura", data={**dane, "kwota": "1000,00"})

    assert zmiana.status_code == 200, zmiana.text
    assert [tuple(w) for w in baza_ksiegowa.execute("SELECT kwota FROM wynagrodzenie_natura WHERE kpir_wpis_id = ?", (wpis,)).fetchall()] == [("1000.00",)]


def test_odmowa_ponad_kol14_zwalnia_token_i_poprawiona_kwota_zapisuje_sie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Odmowa pada przed zapisem (kwota ponad kolumnę 14), więc poprawiona kwota z tym samym tokenem ma się zapisać.
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    wpis = _wynagrodzenie(baza_ksiegowa)
    dane = _pola_formularza_natury(klient.get("/ksiega?rok=2026").text)

    odmowa = klient.post("/ksiega/natura", data={**dane, "kwota": "4826,01"})

    assert odmowa.status_code == 400
    assert baza_ksiegowa.execute("SELECT count(*) FROM wynagrodzenie_natura").fetchone()[0] == 0

    poprawiona = klient.post("/ksiega/natura", data={**dane, "kwota": "4826,00"})

    assert poprawiona.status_code == 200, poprawiona.text
    assert [tuple(w) for w in baza_ksiegowa.execute("SELECT kwota FROM wynagrodzenie_natura WHERE kpir_wpis_id = ?", (wpis,)).fetchall()] == [("4826.00",)]
