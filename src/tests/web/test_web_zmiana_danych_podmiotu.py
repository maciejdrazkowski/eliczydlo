"""Ustawienia firmy na stronie: zmiana danych w CEIDG i NIP-8 (dzień zmiany).

Test mutacji sprawdza SKUTEK: wpis w `dziennik_zdarzen` z operacją `podmiot.zmiana_danych`.
Druga wysyłka tego samego dnia to odmowa i zero nowych wpisów.
"""

from __future__ import annotations

from tests.web.dane_ekranow import liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "tokenTestowyZmianaDanych01"
OPERACJA = "podmiot.zmiana_danych"


def _zmiana(klient, csrf: str, dzien: str, token: str = TOKEN):
    return klient.post(
        "/centrum/ustawienia-firmy/zmiana-danych",
        data={"csrf": csrf, "token_operacji": token, "data_zmiany": dzien},
    )


@pokrywa_mutacje("zapisz_zmiane_danych_podmiotu")
def test_zmiana_danych_zostawia_wpis_w_dzienniku(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA)

    odp = _zmiana(klient, csrf_sesji, "2027-03-03")

    assert odp.status_code == 200
    assert "Wpisano zmianę danych z dnia 03.03.2027" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA) == przed + 1


def test_ta_sama_data_drugi_raz_nie_dopisuje_wpisu(klient, csrf_sesji, baza_ksiegowa):
    _zmiana(klient, csrf_sesji, "2027-03-03")
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA)

    odp = _zmiana(klient, csrf_sesji, "2027-03-03", token="tokenTestowyZmianaDanych02")

    assert "już wpisana" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA) == przed
