"""Strona skrzynki: decyzje organu o ratach (dodanie, wpłata raty, usunięcie).

Każdy POST woła tę samą funkcję co CLI `podatki decyzja` i okno
(`klienci.polecenia.dodaj_decyzje_organu`, `zaplac_rate_decyzji`, `usun_decyzje_organu`).
Testy sprawdzają wiersze w bazie i wpis dziennika, a nie tylko kod odpowiedzi.

Wartości policzone z przepisów: 20.03.2027 to sobota, więc pierwsza rata wypada 22.03.2027
(art. 12 § 5 OP). Suma sześciu rat po 2000 zł daje 12 000 zł, czyli kwotę decyzji.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import token_formularza, wiersze

_AKCJA_DODAJ = "/skrzynka/decyzje/dodaj"
_AKCJA_ZAPLAC = "/skrzynka/decyzje/zaplac"
_AKCJA_USUN = "/skrzynka/decyzje/usun"

_RATY = "\n".join(
    [
        "2027-03-20:2000",
        "2027-04-20:2000",
        "2027-05-20:2000",
        "2027-06-20:2000",
        "2027-07-20:2000",
        "2027-08-20:2000",
    ]
)


def _token(klient, akcja: str) -> str:
    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    return token_formularza(strona.text, akcja)


def _dane_decyzji(csrf: str, token: str, **zmiany: str) -> dict[str, str]:
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "zobowiazanie": "doplata-zeznania",
        "okres_decyzji": "2026",
        "rodzaj": "podatek",
        "data_decyzji": "2027-03-01",
        "doreczono": "",
        "kwota": "12000",
        "raty": _RATY,
        "oplata_prolongacyjna": "",
        "uwagi": "",
    }
    dane.update(zmiany)
    return dane


def _dodaj_decyzje(klient, csrf: str, **zmiany: str) -> None:
    odp = klient.post(_AKCJA_DODAJ, data=_dane_decyzji(csrf, _token(klient, _AKCJA_DODAJ), **zmiany), follow_redirects=False)
    assert odp.status_code == 303


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
@pokrywa_mutacje("dodaj_decyzje_organu")
def test_decyzja_z_ratami_zapisuje_sie_z_terminem_po_art_12(klient, csrf_sesji, ustawienia: Any) -> None:
    _dodaj_decyzje(klient, csrf_sesji)

    assert wiersze(ustawienia, "SELECT zobowiazanie, okres, CAST(kwota AS REAL) FROM decyzja_organu") == [
        ("doplata-zeznania", "2026", 12000.0)
    ]
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM decyzja_organu_rata") == [(6,)]
    # Pierwsza rata: termin z dokumentu 20.03.2027 (sobota), termin w programie 22.03.2027.
    assert wiersze(
        ustawienia, "SELECT termin_podany, termin FROM decyzja_organu_rata WHERE nr = 1"
    ) == [("2027-03-20", "2027-03-22")]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'decyzja_organu_dodana'"
    ) == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
@pokrywa_mutacje("dodaj_decyzje_organu")
def test_raty_nie_dajace_kwoty_decyzji_to_odmowa_bez_wpisu(klient, csrf_sesji, ustawienia: Any) -> None:
    token = _token(klient, _AKCJA_DODAJ)
    zla = klient.post(
        _AKCJA_DODAJ,
        data=_dane_decyzji(csrf_sesji, token, raty=_RATY.replace("2000", "1999", 1)),
        follow_redirects=False,
    )

    assert zla.status_code == 409
    assert "Raty dają" in zla.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM decyzja_organu") == [(0,)]

    # Odmowa zwalnia token: poprawione raty idą tym samym tokenem.
    poprawna = klient.post(_AKCJA_DODAJ, data=_dane_decyzji(csrf_sesji, token), follow_redirects=False)
    assert poprawna.status_code == 303
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM decyzja_organu") == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["jdg"])
@pokrywa_mutacje("dodaj_decyzje_organu")
def test_brak_tokenu_to_400_bez_wpisu(klient, csrf_sesji, ustawienia: Any) -> None:
    dane = _dane_decyzji(csrf_sesji, "")
    odp = klient.post(_AKCJA_DODAJ, data=dane, follow_redirects=False)

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM decyzja_organu") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
@pokrywa_mutacje("zaplac_rate_decyzji")
def test_wplata_raty_zapisuje_sie_w_ewidencji_rat(klient, csrf_sesji, ustawienia: Any) -> None:
    _dodaj_decyzje(klient, csrf_sesji)

    odp = klient.post(
        _AKCJA_ZAPLAC,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token(klient, _AKCJA_ZAPLAC),
            "decyzja_id": "1",
            "rata_nr": "1",
            "data_wplaty": "2027-03-21",
            "kwota": "2000",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert wiersze(ustawienia, "SELECT rata_id, data_wplaty, CAST(kwota AS REAL) FROM decyzja_organu_wplata") == [
        (1, "2027-03-21", 2000.0)
    ]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'decyzja_organu_rata_zaplacona'"
    ) == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["jdg"])
@pokrywa_mutacje("zaplac_rate_decyzji")
def test_wplata_ponad_rate_to_odmowa_bez_wpisu(klient, csrf_sesji, ustawienia: Any) -> None:
    _dodaj_decyzje(klient, csrf_sesji)

    odp = klient.post(
        _AKCJA_ZAPLAC,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token(klient, _AKCJA_ZAPLAC),
            "decyzja_id": "1",
            "rata_nr": "1",
            "data_wplaty": "2027-03-21",
            "kwota": "2000,01",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert "przekracza" in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM decyzja_organu_wplata") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["jdg"])
@pokrywa_mutacje("zaplac_rate_decyzji")
def test_numer_raty_spoza_liczb_to_400(klient, csrf_sesji, ustawienia: Any) -> None:
    _dodaj_decyzje(klient, csrf_sesji)

    odp = klient.post(
        _AKCJA_ZAPLAC,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token(klient, _AKCJA_ZAPLAC),
            "decyzja_id": "1",
            "rata_nr": "pierwsza",
            "data_wplaty": "2027-03-21",
            "kwota": "2000",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM decyzja_organu_wplata") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
@pokrywa_mutacje("usun_decyzje_organu")
def test_usuniecie_decyzji_kasuje_raty_i_zostawia_slad_w_dzienniku(klient, csrf_sesji, ustawienia: Any) -> None:
    _dodaj_decyzje(klient, csrf_sesji)

    odp = klient.post(
        _AKCJA_USUN,
        data={"csrf": csrf_sesji, "token_operacji": _token(klient, _AKCJA_USUN), "decyzja_id": "1"},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM decyzja_organu") == [(0,)]
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM decyzja_organu_rata") == [(0,)]
    assert wiersze(
        ustawienia, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'decyzja_organu_usunieta'"
    ) == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["jdg"])
@pokrywa_mutacje("usun_decyzje_organu")
def test_usuniecie_nieistniejacej_decyzji_to_odmowa(klient, csrf_sesji, ustawienia: Any) -> None:
    # Formularz usunięcia jest na stronie tylko przy istniejącej decyzji, więc token bierze się z niej.
    _dodaj_decyzje(klient, csrf_sesji)
    odp = klient.post(
        _AKCJA_USUN,
        data={"csrf": csrf_sesji, "token_operacji": _token(klient, _AKCJA_USUN), "decyzja_id": "7"},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert "Nie ma decyzji organu nr 7" in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM decyzja_organu") == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_strona_pokazuje_raty_i_przyciski_wplaty(klient, csrf_sesji, ustawienia: Any) -> None:
    _dodaj_decyzje(klient, csrf_sesji)

    strona = klient.get("/skrzynka")

    assert "Decyzje organu o ratach" in strona.text
    assert "2027-03-22" in strona.text
    assert "Zapłać ratę" in strona.text


def test_token_formularza_nie_bierze_tokenu_z_nastepnego_formularza() -> None:
    """Formularz wpłaty raty bez tokenu nie może dostać tokenu z formularza usunięcia, który stoi
    za nim na stronie. Taki token przechodziłby test HTTP, a przeglądarka dostałaby 400."""
    html = (
        f'<form method="post" action="{_AKCJA_ZAPLAC}"><input type="hidden" name="csrf" value="x"></form>'
        f'<form method="post" action="{_AKCJA_USUN}">'
        '<input type="hidden" name="token_operacji" value="token-usun-0123456789abcdef"></form>'
    )

    with pytest.raises(AssertionError, match="bez token_operacji"):
        token_formularza(html, _AKCJA_ZAPLAC)
    assert token_formularza(html, _AKCJA_USUN) == "token-usun-0123456789abcdef"
