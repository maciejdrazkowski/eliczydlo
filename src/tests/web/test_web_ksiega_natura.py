"""Strona KPiR: wynagrodzenie w naturze wpisu zapisuje ta sama funkcja co CLI i okno.

Wpis z wynagrodzeniem księgujemy przez `kpir_model` (lista płac), a kwotę podajemy formularzem
tak jak przeglądarka: tekstem z przecinkiem. Odmowę sprawdzamy na skutku w bazie, nie w tekście.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.kpir import model as kpir_model
from tests.web import dane_testowe
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "token-natury-0123456789abcdef"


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

    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "wpis_id": str(wpis), "kwota": "4826,00"}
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
