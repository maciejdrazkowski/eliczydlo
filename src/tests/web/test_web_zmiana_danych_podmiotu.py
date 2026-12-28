"""Ustawienia firmy na stronie: zmiana danych w CEIDG i NIP-8 (dzień zmiany).

Test mutacji sprawdza SKUTEK: wpis w `dziennik_zdarzen` z operacją `podmiot.zmiana_danych`.
Druga wysyłka tego samego dnia to odmowa i zero nowych wpisów.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import zmiana_danych_podmiotu as uslugi_zmiana
from tests.web.dane_ekranow import liczba
from tests.web.narzedzia_html import tekst_widoczny
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "tokenTestowyZmianaDanych01"
OPERACJA = "podmiot.zmiana_danych"


def _zmiana(klient, csrf: str, dzien: str, token: str = TOKEN):
    return klient.post(
        "/centrum/ustawienia-firmy/zmiana-danych",
        data={"csrf": csrf, "token_operacji": token, "data_zmiany": dzien},
    )


@pokrywa_mutacje("zapisz_zmiane_danych_podmiotu")
def test_zmiana_danych_zostawia_wpis_w_dzienniku(klient, csrf_sesji, baza_ksiegowa, monkeypatch):
    monkeypatch.setattr(uslugi_zmiana, "_dzis", lambda: date(2027, 3, 4))
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA)

    odp = _zmiana(klient, csrf_sesji, "2027-03-03")

    assert odp.status_code == 200
    assert "Termin 10.03.2027 jest w skrzynce pracy i na pulpicie." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA) == przed + 1
    # Termin w skrzynce liczy się z dziennika, nie z komunikatu: sprawdzamy datę zapisaną w wpisie.
    dane_po = baza_ksiegowa.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id DESC LIMIT 1", (OPERACJA,)
    ).fetchone()[0]
    assert json.loads(dane_po)["data_zmiany"] == "2027-03-03"


def test_strona_pokazuje_liczbe_dni_zmiany_z_rejestru(klient, csrf_sesji, monkeypatch):
    """Zdanie o terminie CEIDG ma liczbę dni z rejestru, a nie znacznik `{{ termin_dni }}` w tekście."""
    zmienione = tuple(
        replace(r, wartosc=Decimal("9")) if r.klucz == rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)

    odp = klient.get("/centrum/ustawienia-firmy")

    assert odp.status_code == 200
    assert "w ciągu 9 dni od zmiany" in odp.text
    assert "{{ termin_dni }}" not in odp.text


def test_ta_sama_data_drugi_raz_nie_dopisuje_wpisu(klient, csrf_sesji, baza_ksiegowa):
    _zmiana(klient, csrf_sesji, "2027-03-03")
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA)

    odp = _zmiana(klient, csrf_sesji, "2027-03-03", token="tokenTestowyZmianaDanych02")

    assert "już wpisana" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA) == przed


def test_strona_zmiany_danych_nie_podstawia_dzisiejszej_daty(klient, csrf_sesji):
    """Pole „Dzień zmiany danych” jest puste i wymagane: dzień zmiany wpisuje człowiek, a nie strona.
    Ręcznie: w tagu pola `data_zmiany` nie ma atrybutu `value`, a pole jest `required`."""
    odp = klient.get("/centrum/ustawienia-firmy")
    assert odp.status_code == 200
    tag = odp.text[odp.text.index('<input type="date" id="data_zmiany"'):]
    tag = tag[: tag.index(">") + 1]
    assert "value=" not in tag and "required" in tag, tag


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_zmiana_danych_spolki_cywilnej_mowi_o_nip2_w_karcie_i_w_dzienniku(
    klient, csrf_sesji, baza_ksiegowa, monkeypatch
):
    """Strona spółki cywilnej: karta i jej objaśnienie mówią o zgłoszeniu NIP-2, bez CEIDG, a powód w dzienniku
    nazywa NIP-2. Przed poprawką karta i powód zawsze mówiły o CEIDG i NIP-8, bo strona miała stały tekst dla każdej formy."""
    monkeypatch.setattr(uslugi_zmiana, "_dzis", lambda: date(2027, 3, 4))

    strona = klient.get("/centrum/ustawienia-firmy")

    assert strona.status_code == 200, strona.text
    widoczny = tekst_widoczny(strona.text)
    assert "Zmiana danych w NIP-2" in widoczny
    assert "zgłosić NIP-2" in widoczny
    assert "Zmiana danych w CEIDG i NIP-8" not in widoczny
    assert "wnioskiem o zmianę wpisu w CEIDG" not in widoczny

    odp = _zmiana(klient, csrf_sesji, "2027-03-03")

    assert odp.status_code == 200, odp.text
    assert "Termin 10.03.2027 jest w skrzynce pracy i na pulpicie." in odp.text
    powod = baza_ksiegowa.execute(
        "SELECT reason FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id DESC LIMIT 1", (OPERACJA,)
    ).fetchone()[0]
    assert "NIP-2" in powod
    assert "CEIDG" not in powod
