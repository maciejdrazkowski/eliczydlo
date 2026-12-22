"""Strona skrzynki: wpis przekształcenia w spółkę (tylko baza spółki).

POST woła tę samą funkcję co CLI (`przeksztalcenie zapisz`) i okno
(`klienci.polecenia.zapisz_przeksztalcenia`). Test sprawdza wiersz w `przeksztalcenie` i wpis
w dzienniku, a nie tylko kod odpowiedzi. Baza JDG nie dostaje sekcji na Skrzynce: wpis JDG
zostaje na Remanentach."""

from __future__ import annotations

from typing import Any

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika, token_formularza, wiersze

_AKCJA = "/skrzynka/przeksztalcenie/data"
_FRAZA = "ZAPISZ WPIS PRZEKSZTAŁCENIA"
_SEKCJA = 'id="naglowek-przeksztalcenie"'


def _strona(klient) -> str:
    odp = klient.get("/skrzynka")
    assert odp.status_code == 200
    return odp.text


def _dane(csrf: str, token: str, **zmiany: str) -> dict[str, str]:
    return {"csrf": csrf, "token_operacji": token, "data": "2026-07-01", "potwierdzenie": _FRAZA, **zmiany}


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_przeksztalcenia")
def test_wpis_przeksztalcenia_zapisuje_date_w_bazie_spolki(klient, csrf_sesji, ustawienia: Any, forma_prawna) -> None:
    token = token_formularza(_strona(klient), _AKCJA)

    odp = klient.post(_AKCJA, data=_dane(csrf_sesji, token), follow_redirects=False)

    assert odp.status_code == 303
    assert wiersze(ustawienia, "SELECT data_wpisu_krs FROM przeksztalcenie") == [("2026-07-01",)]
    assert liczba_dziennika(ustawienia, "przeksztalcenie") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_przeksztalcenia")
def test_wpis_bez_potwierdzenia_to_400_bez_wpisu(klient, csrf_sesji, ustawienia: Any, forma_prawna) -> None:
    token = token_formularza(_strona(klient), _AKCJA)

    odp = klient.post(_AKCJA, data=_dane(csrf_sesji, token, potwierdzenie="tak"), follow_redirects=False)

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM przeksztalcenie") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_przeksztalcenia")
def test_drugi_wpis_to_409_i_zostaje_jeden_wiersz(klient, csrf_sesji, ustawienia: Any, forma_prawna) -> None:
    """Dwa ważne tokeny pobrane przed pierwszym zapisem: drugi wpis to odmowa usługi (409), nie drugi wiersz."""
    token_pierwszy = token_formularza(_strona(klient), _AKCJA)
    token_drugi = token_formularza(_strona(klient), _AKCJA)
    assert token_pierwszy != token_drugi

    pierwszy = klient.post(_AKCJA, data=_dane(csrf_sesji, token_pierwszy), follow_redirects=False)
    drugi = klient.post(
        _AKCJA, data=_dane(csrf_sesji, token_drugi, data="2026-08-01"), follow_redirects=False
    )

    assert pierwszy.status_code == 303
    assert drugi.status_code == 409
    assert wiersze(ustawienia, "SELECT data_wpisu_krs FROM przeksztalcenie") == [("2026-07-01",)]


_AKCJA_KOREKTY = "/skrzynka/przeksztalcenie/korekta"
_FRAZA_KOREKTY = "KORYGUJ WPIS PRZEKSZTAŁCENIA"


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("korekta_przeksztalcenia")
def test_korekta_wpisu_w_bazie_spolki(klient, csrf_sesji, ustawienia: Any, forma_prawna) -> None:
    token = token_formularza(_strona(klient), _AKCJA)
    assert klient.post(_AKCJA, data=_dane(csrf_sesji, token), follow_redirects=False).status_code == 303
    token_korekty = token_formularza(_strona(klient), _AKCJA_KOREKTY)

    odp = klient.post(
        _AKCJA_KOREKTY,
        data={
            "csrf": csrf_sesji,
            "token_operacji": token_korekty,
            "data": "2026-06-30",
            "potwierdzenie": _FRAZA_KOREKTY,
        },
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert wiersze(ustawienia, "SELECT data_wpisu_krs FROM przeksztalcenie") == [("2026-06-30",)]
    assert liczba_dziennika(ustawienia, "przeksztalcenie.korekta") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_sekcja_przeksztalcenia_jest_na_skrzynce_spolki(klient, csrf_sesji, ustawienia: Any, forma_prawna) -> None:
    assert _SEKCJA in _strona(klient)


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_sekcja_przeksztalcenia_nie_jest_na_skrzynce_jdg(klient, csrf_sesji, ustawienia: Any, forma_prawna) -> None:
    """Wpis JDG zostaje na Remanentach, więc Skrzynka JDG go nie pokazuje."""
    assert _SEKCJA not in _strona(klient)
