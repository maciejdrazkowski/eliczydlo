"""Ekran „Faktura zaliczkowa i rozliczeniowa” (ZAL i ROZ) na stronie: zlecenie przez kolejkę.

Skutek mierzony w bazie po POST: wiersz `kolejka_zadan` z rodzajem `faktura_zaliczkowa` i stanem
`oczekuje` (numer rezerwuje dopiero worker), zero wierszy `faktura_sprzedazy`. Ta sama droga dla
KPiR (`jdg`) i spółki (`sp_zoo`): ekran jest `TOR_OBA`, jak faktury sprzedaży.

MUTACJA-DOWOD: zamiana `"faktura_zaliczkowa"` na inny rodzaj w `trasy/faktury_zaliczkowe.py`
→ czerwony `test_zal_zleca_zadanie_jeden_raz_na_token`.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from eliczydlo.worker import petla
from tests.web.dane_faktur import TOKEN, liczba, wiersze
from tests.web.mapa_pokrycia import pokrywa_mutacje

DWA_TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
JDG = pytest.mark.parametrize("forma_prawna", ["jdg"])
NIP = "1111111111"


def _srodowisko_na_stronie(html: str) -> str:
    """Środowisko KSeF z paska/podpowiedzi strony (TEST albo PROD), tak jak kreator FV."""
    dopasowanie = re.search(r"WYSLIJ (TEST|PROD) NIP-NABYWCY", html)
    assert dopasowanie, "strona zaliczki nie pokazuje frazy potwierdzenia wysyłki"
    return dopasowanie.group(1)


def _formularz_zal(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "rodzaj": "ZAL",
        "rok": "2026",
        "nabywca_nip": "1111111111",
        "nabywca_nazwa": "Nabywca Testowy",
        "nabywca_adres_l1": "ul. Nabywcy 5",
        "nabywca_adres_l2": "00-002 Testowo",
        "sprzedawca_adres_l1": "ul. Testowa 1",
        "sprzedawca_adres_l2": "00-001 Testowo",
        "miejsce": "Warszawa",
        "data_wystawienia": "2026-08-25",
        "tryb_vat": "vat",
        "pozycja_nazwa": "Projekt",
        "pozycja_ilosc": "1",
        "pozycja_jm": "szt",
        "pozycja_cena_netto": "3000,00",
        "pozycja_stawka_vat": "23",
        "kwota_zaplaty": "1230,00",
        "stawka_zaliczki": "23",
        "data_otrzymania": "2026-08-25",
        "zaliczki": "",
        "potwierdzenie": f"WYSLIJ TEST {NIP}",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_zleca_zadanie_jeden_raz_na_token(klient, csrf_sesji, ustawienia, forma_prawna):
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}")

    pierwszy = klient.post("/faktury-zaliczkowe/wystaw", data=dane)
    drugi = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("faktura_zaliczkowa", "oczekuje")]
    parametry = json.loads(zadania[0][2])
    assert parametry["rodzaj"] == "ZAL" and parametry["rok"] == 2026
    assert parametry["kwota_zaplaty"] == "1230,00" and parametry["stawka"] == "23"
    assert parametry["nabywca_nip"] == "1111111111"
    # strona niczego nie wystawiła: numer rezerwuje dopiero worker
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zle_potwierdzenie_nie_zleca_zadania(klient, csrf_sesji, ustawienia, forma_prawna):
    """Bez wpisanej frazy `WYSLIJ <ŚRODOWISKO> <NIP>` odmowa PRZED kolejką i bez zużycia tokenu."""
    odp = klient.post("/faktury-zaliczkowe/wystaw", data=_formularz_zal(csrf_sesji, potwierdzenie="zle"))

    assert odp.status_code >= 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_zal_bez_daty_otrzymania_nie_dostaje_daty_wystawienia(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Pusta data otrzymania zapłaty i sprzedaży nie dostaje daty wystawienia (ani w zadaniu, ani w sprzedaży).
    Zadanie nie niesie daty otrzymania, a worker odmawia przed numerem: zero faktur, zadanie w stanie `blad`."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(
        csrf_sesji,
        potwierdzenie=f"WYSLIJ {srodowisko} {NIP}",
        data_otrzymania="",
        data_sprzedazy="",
    )

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 200, odp.text
    (parametry,) = [json.loads(w[0]) for w in wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")]
    assert "data_otrzymania" not in parametry
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "blad", zadanie
    assert "daty otrzymania" in str(zadanie.wynik)
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("wystaw_zaliczke_lub_rozliczenie", "wystaw_zaliczke_z_formularza")
@DWA_TORY
def test_brak_pola_trybu_vat_nie_dostaje_wartosci_z_gory(klient, csrf_sesji, ustawienia, forma_prawna):
    """Strona nie wpisuje „vat” za użytkownika: bez wyboru zadanie niesie pusty tryb, a odmowa idzie z usługi."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-zaliczkowe").text)
    dane = _formularz_zal(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NIP}")
    del dane["tryb_vat"]

    odp = klient.post("/faktury-zaliczkowe/wystaw", data=dane)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")
    assert json.loads(zadania[0][0])["pola"]["tryb_vat"] == ""
