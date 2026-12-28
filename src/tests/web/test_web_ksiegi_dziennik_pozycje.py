"""Dziennik na stronie: dekret i bilans otwarcia przyjmują więcej niż sześć pozycji.

„Dodaj pozycję” pobiera fragment HTMX z kolejnym numerem (największy numer w formularzu + 1), a dekret
z ośmioma pozycjami zapisuje się w tych samych zapisach co dekret z dwiema. Kwoty liczone ręcznie:
Wn 130 100,00 = Ma 700 60,00 + Ma 700 40,00, czyli 10000 groszy po obu stronach.
"""

from __future__ import annotations

import pytest
import re

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, wiersze, zasiej_ksiegi

ADRES = "/ksiegi/dziennik"
TOKEN_OSMIU = "token-pozycje-0f1e2d3c4b5a6979"


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_formularz_ma_przyciski_dokladania_pozycji_dekretu_i_bilansu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)

    strona = klient.get(ADRES).text

    assert re.search(r'hx-get="/ksiegi/dziennik/pozycja\?z_opisem=1(?:&amp;|&)okres=[0-9]{4}-[0-9]{2}"', strona)
    assert re.search(r'hx-get="/ksiegi/dziennik/pozycja(?:\?[^"]*)?"', strona)
    # Sześć wierszy dekretu i sześć bilansu, każdy z ukrytym numerem dla przycisku „Dodaj pozycję”.
    assert strona.count('name="numer_pozycji"') == 12


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_fragment_pozycji_numeruje_od_najwiekszego_plus_jeden(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)

    odp = klient.get(
        f"{ADRES}/pozycja",
        params=[("numer_pozycji", "1"), ("numer_pozycji", "6"), ("numer_pozycji", "4"), ("z_opisem", "1")],
    )

    assert odp.status_code == 200
    assert "Pozycja 7" in odp.text
    assert 'name="numer_pozycji" value="7"' in odp.text
    # Dekret ma pole opisu w każdej pozycji, bilans nie.
    assert 'name="opis"' in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_fragment_bilansu_bez_pola_opisu_zaczyna_od_jednego(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)

    odp = klient.get(f"{ADRES}/pozycja")

    assert odp.status_code == 200
    assert "Pozycja 1" in odp.text
    assert 'name="opis"' not in odp.text


@pokrywa_mutacje("zaksieguj_dekret")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dekret_z_osmioma_pozycjami_zapisuje_wszystkie_niepuste(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekrety_przed = int(wiersze(ustawienia, "SELECT count(*) FROM dekret")[0][0])

    odp = klient.post(
        f"{ADRES}/zaksieguj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_OSMIU,
            "data_operacji_tekst": "2026-06-01",
            "data_zaksiegowania_tekst": "2026-06-01",
            "opis_dekretu": "Wpłata z ośmiu pozycji",
            "dokument_id_tekst": "",
            "typ_dowodu": "",
            "uzasadnienie_dowodu": "",
            "wykaz_dowodow": "",
            "konto": ["130", "", "", "", "", "", "700", "700"],
            "strona": ["Wn", "", "", "", "", "", "Ma", "Ma"],
            "kwota": ["100,00", "", "", "", "", "", "60,00", "40,00"],
            "opis": ["", "", "", "", "", "", "", ""],
        },
    )

    assert odp.status_code == 200
    assert "zaksięgowany" in odp.text
    assert int(wiersze(ustawienia, "SELECT count(*) FROM dekret")[0][0]) == dekrety_przed + 1
    nowy_id = int(wiersze(ustawienia, "SELECT max(id) FROM dekret")[0][0])
    zapisy = wiersze(
        ustawienia,
        "SELECT konto_numer, strona, kwota_grosze FROM zapis WHERE dekret_id = ? ORDER BY lp",
        (nowy_id,),
    )
    assert zapisy == [("130", "Wn", 10000), ("700", "Ma", 6000), ("700", "Ma", 4000)]
