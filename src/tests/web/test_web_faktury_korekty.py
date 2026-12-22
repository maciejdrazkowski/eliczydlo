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
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.worker import petla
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
    # Cały słownik parametrów, nie wybrane klucze. `srodowisko_ksef` zwraca "test"/"prod" (strona pokazuje wielkimi literami).
    # Puste wybory i pusta data przyczyny to null, tak jak robi to trasa.
    assert json.loads(zadania[0][2]) == {
        "numer_korygowanej": NUMER,
        "srodowisko": "test",
        "pozycje": ["1:900,00"],
        "kwota_zaplaty": None,
        "przyczyna": "Błędna cena na fakturze pierwotnej",
        "typ_korekty": 1,
        "data_wystawienia": "2026-10-19",
        "termin": None,
        "przyczyna_od_wystawienia": None,
        "data_przyczyny": None,
    }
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
@pytest.mark.parametrize(
    ("zmiany", "oczekiwane_netto", "oczekiwana_kwota", "oczekiwany_termin"),
    [
        # Korekta FV: pozycja LP 1 na 900,00 zł, termin 30.11.2026.
        ({"termin": "2026-11-30"}, {1: Decimal("900.00")}, None, date(2026, 11, 30)),
        # Korekta zaliczki: bez pozycji, kwota zapłaty 150,50 zł, bez terminu.
        ({"pozycje": "", "kwota_zaplaty": "150,50"}, None, Decimal("150.50"), None),
    ],
)
def test_zlecenie_korekty_dociera_do_koryguj_fakture_z_pelnymi_danymi(
    klient,
    csrf_sesji,
    ustawienia,
    baza_ksiegowa,
    monkeypatch,
    forma_prawna,
    zmiany,
    oczekiwane_netto,
    oczekiwana_kwota,
    oczekiwany_termin,
):
    """Worker przekazuje `koryguj_fakture` to, co strona zleciła: pozycje jako słownik LP→netto, kwotę jako
    `Decimal`, datę i termin jako `date`. Atrapa KSeF tylko zapisuje argumenty i kończy zadanie błędem, więc
    nic nie wychodzi do KSeF. Bez tego testu zgubiony termin albo zła kwota w adapterze są niewidoczne."""
    srodowisko = _srodowisko_na_stronie(klient.get("/faktury-korekty").text)
    odp = klient.post(
        "/faktury-korekty/koryguj",
        data=_formularz_korekty(csrf_sesji, potwierdzenie=f"WYSLIJ {srodowisko} {NUMER}", **zmiany),
    )
    assert odp.status_code == 200, odp.text

    wywolania: list[dict] = []

    def atrapa_ksef(cfg, conn, **argumenty):
        wywolania.append(argumenty)
        raise RuntimeError("atrapa KSeF: argumenty zapisane")

    monkeypatch.setattr(polecenia, "koryguj_fakture", atrapa_ksef)
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)

    assert zadanie is not None and zadanie.stan == "blad", zadanie
    assert len(wywolania) == 1
    argumenty = wywolania[0]
    argumenty.pop("kontekst")
    assert argumenty == {
        "numer_korygowanej": NUMER,
        "nowe_netto": oczekiwane_netto,
        "nowa_kwota_zaplaty": oczekiwana_kwota,
        "przyczyna": "Błędna cena na fakturze pierwotnej",
        "typ_korekty": 1,
        "data_wystawienia": date(2026, 10, 19),
        "termin_platnosci": oczekiwany_termin,
        "srodowisko": "test",
        "http": None,
        # Formularz bez wyboru przyczyny i bez daty przyczyny zleca oba pola jako puste: worker przekazuje je dalej.
        "przyczyna_od_wystawienia": None,
        "data_przyczyny": None,
    }


@DWA_TORY
def test_etykieta_terminu_mowi_kiedy_termin_jest_wymagany(klient, csrf_sesji, ustawienia, forma_prawna):
    """Etykieta terminu na stronie: ten sam warunek co w oknie i w adapterze (spółka: FV i ROZ, art. 19a także w JDG)."""
    html = klient.get("/faktury-korekty").text
    assert "Termin płatności (FV i ROZ w księgach spółki; FV i ROZ z art. 19a także w JDG)" in html
