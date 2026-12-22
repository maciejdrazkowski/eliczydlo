"""Ekran „Korekta faktury” na stronie: zlecenie przez kolejkę (brief, pkt 1).

Skutek mierzony w bazie po POST: wiersz `kolejka_zadan` z rodzajem `faktura_korekta` i stanem
`oczekuje` (numer korekty rezerwuje dopiero worker), zero wierszy `faktura_sprzedazy`. Ta sama
droga dla KPiR (`jdg`) i spółki (`sp_zoo`): ekran jest `TOR_OBA`, jak faktury sprzedaży.

MUTACJA-DOWOD: zamiana `"faktura_korekta"` na inny rodzaj w `trasy/faktury_korekty.py`
→ czerwony `test_korekta_zleca_zadanie_jeden_raz_na_token`.
"""

from __future__ import annotations

import json
import re

import pytest

from tests.web.dane_faktur import TOKEN, liczba, wiersze
from tests.web.mapa_pokrycia import pokrywa_mutacje

DWA_TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
NUMER = "FV/2026/2"


def _srodowisko_na_stronie(html: str) -> str:
    """Środowisko KSeF z podpowiedzi strony (TEST albo PROD), tak jak na ekranie wystawienia."""
    dopasowanie = re.search(r"WYSLIJ (TEST|PROD) numer faktury korygowanej", html)
    assert dopasowanie, "strona korekty nie pokazuje frazy potwierdzenia wysyłki"
    return dopasowanie.group(1)


def _formularz_korekty(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "numer_korygowanej": NUMER,
        "typ_korekty": "1",
        "przyczyna": "Błędna cena na fakturze pierwotnej",
        "data_wystawienia": "2026-10-19",
        "termin": "",
        "pozycje": "1:900,00",
        "kwota_zaplaty": "",
        "potwierdzenie": f"WYSLIJ TEST {NUMER}",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("koryguj_fakture", "koryguj_fakture_z_formularza")
@DWA_TORY
def test_korekta_zleca_zadanie_jeden_raz_na_token(klient, csrf_sesji, ustawienia, forma_prawna):
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-korekty").text)
    dane = _formularz_korekty(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NUMER}")

    pierwszy = klient.post("/faktury-korekty/koryguj", data=dane)
    drugi = klient.post("/faktury-korekty/koryguj", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("faktura_korekta", "oczekuje")]
    parametry = json.loads(zadania[0][2])
    assert parametry["numer_korygowanej"] == NUMER
    assert parametry["typ_korekty"] == 1
    assert parametry["pozycje"] == ["1:900,00"]
    # `srodowisko_ksef` zwraca wartość z SRODOWISKA ("test"/"prod"); strona pokazuje ją wielkimi literami
    assert parametry["srodowisko"] == "test"
    assert parametry["kwota_zaplaty"] is None
    # pusta data przyczyny to null, tak jak trasa (`data_przyczyny.strip() or None`)
    assert parametry["data_przyczyny"] is None
    # strona niczego nie wysłała: numer korekty rezerwuje dopiero worker
    assert liczba(ustawienia, "SELECT count(*) FROM faktura_sprzedazy") == 0


@pokrywa_mutacje("koryguj_fakture", "koryguj_fakture_z_formularza")
@DWA_TORY
def test_zle_potwierdzenie_nie_zleca_zadania(klient, csrf_sesji, ustawienia, forma_prawna):
    """Bez wpisanej frazy `WYSLIJ <ŚRODOWISKO> <NUMER>` odmowa PRZED kolejką i bez zużycia tokenu."""
    odp = klient.post("/faktury-korekty/koryguj", data=_formularz_korekty(csrf_sesji, potwierdzenie="zle"))

    assert odp.status_code >= 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@pokrywa_mutacje("koryguj_fakture", "koryguj_fakture_z_formularza")
@DWA_TORY
def test_typ_korekty_spoza_fa3_nie_zleca_zadania(klient, csrf_sesji, ustawienia, forma_prawna):
    """Program obsługuje TypKorekty 1 i 2 (jak `faktury koryguj --typ-korekty`); inna wartość to odmowa."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-korekty").text)
    dane = _formularz_korekty(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NUMER}", typ_korekty="3")

    odp = klient.post("/faktury-korekty/koryguj", data=dane)

    assert odp.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@DWA_TORY
def test_formularz_nie_ma_domyslnego_typu_korekty(klient, csrf_sesji, ustawienia, forma_prawna):
    """Przeglądarka wysyła pierwszą opcję listy, więc bez pustej pozycji typ 1 wybierałby się sam (reguła 5)."""
    html = klient.get("/faktury-korekty").text

    assert re.search(r'<select id="typ_korekty"[^>]*>\s*<option value="" selected disabled>', html)


@pokrywa_mutacje("koryguj_fakture", "koryguj_fakture_z_formularza")
@DWA_TORY
@pytest.mark.parametrize("wybor, oczekiwane", [("tak", True), ("nie", False), ("", None)])
def test_przyczyna_od_wystawienia_trafia_do_zadania_jako_wartosc_logiczna(
    klient, csrf_sesji, ustawienia, forma_prawna, wybor, oczekiwane
):
    """Podwyżka w innym miesiącu wymaga wyboru (C027#7): `tak` i `nie` idą do zadania jako logiczne, brak wyboru jako null,
    a adapter odmawia dopiero w usłudze (reguła 5)."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-korekty").text)
    dane = _formularz_korekty(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NUMER}", przyczyna_od_wystawienia=wybor)

    odp = klient.post("/faktury-korekty/koryguj", data=dane)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("faktura_korekta", "oczekuje")]
    assert json.loads(zadania[0][2])["przyczyna_od_wystawienia"] is oczekiwane


@DWA_TORY
def test_data_przyczyny_trafia_do_zadania_jako_tekst_iso(klient, csrf_sesji, ustawienia, forma_prawna):
    """Data, w której przyczyna powstała (przy `nie`), idzie do zadania jako tekst ISO, a pusta jako null."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-korekty").text)
    dane = _formularz_korekty(
        csrf_sesji,
        potwierdzenie=f"WYSLIJ {srodowisko} {NUMER}",
        przyczyna_od_wystawienia="nie",
        data_przyczyny="2026-04-05",
    )

    odp = klient.post("/faktury-korekty/koryguj", data=dane)

    assert odp.status_code == 200, odp.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert json.loads(zadania[0][2])["data_przyczyny"] == "2026-04-05"


@DWA_TORY
def test_przyczyna_od_wystawienia_spoza_wyboru_nie_zleca_zadania(klient, csrf_sesji, ustawienia, forma_prawna):
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-korekty").text)
    dane = _formularz_korekty(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NUMER}", przyczyna_od_wystawienia="moze")

    odp = klient.post("/faktury-korekty/koryguj", data=dane)

    assert odp.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


@DWA_TORY
def test_etykieta_terminu_mowi_kiedy_termin_jest_wymagany(klient, csrf_sesji, ustawienia, forma_prawna):
    """Etykieta terminu na stronie: ten sam warunek co w oknie i w adapterze (spółka: FV i ROZ, art. 19a także w JDG)."""
    html = klient.get("/faktury-korekty").text
    assert "Termin płatności (FV i ROZ w księgach spółki; FV i ROZ z art. 19a także w JDG)" in html
