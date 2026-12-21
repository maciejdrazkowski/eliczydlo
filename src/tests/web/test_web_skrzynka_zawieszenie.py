"""Strona skrzynki: zawieszenie działalności spółki wpisywane do KRS.

POST woła tę samą funkcję co CLI (`podatki zawieszenie dodaj`) i okno
(`klienci.polecenia.zapisz_zawieszenie`). Test sprawdza wiersz w bazie, a nie tylko kod
odpowiedzi: rejestr `krs` i zero wierszy przy odmowie.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import token_formularza, wiersze

_AKCJA_ZAWIESZENIE = "/skrzynka/zawieszenie"


def _token_zawieszenia(klient) -> str:
    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    return token_formularza(strona.text, _AKCJA_ZAWIESZENIE)


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_spolki_zapisuje_okres_w_krs(klient, csrf_sesji, ustawienia: Any) -> None:
    """Od 1.02.2027 do 31.03.2027 (59 dni) przechodzi i trafia do wiersza z rejestrem `krs`."""
    odp = klient.post(
        _AKCJA_ZAWIESZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_zawieszenia(klient), "od": "2027-02-01", "do": "2027-03-31", "podstawa": "wpis KRS 1/2027"},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert wiersze(ustawienia, "SELECT od, do, rejestr FROM okres_zawieszenia") == [
        ("2027-02-01", "2027-03-31", "krs")
    ]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_spolki_bez_konca_to_odmowa_bez_wpisu(klient, csrf_sesji, ustawienia: Any) -> None:
    """KRS nie zna zawieszenia bezterminowego: 409 z komunikatem, zero wierszy."""
    odp = klient.post(
        _AKCJA_ZAWIESZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_zawieszenia(klient), "od": "2027-02-01", "do": "", "podstawa": "wpis KRS 1/2027"},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert "ma koniec" in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM okres_zawieszenia") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_spolki_ponad_24_miesiace_to_odmowa_bez_wpisu(klient, csrf_sesji, ustawienia: Any) -> None:
    """Od 1.02.2027 najdalej 31.01.2029; koniec 1.02.2029 odmawia z komunikatem o 24 miesiącach."""
    odp = klient.post(
        _AKCJA_ZAWIESZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_zawieszenia(klient), "od": "2027-02-01", "do": "2029-02-01", "podstawa": "wpis KRS 1/2027"},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert "24 miesięcy" in odp.text
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM okres_zawieszenia") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_zla_data_to_400(klient, csrf_sesji, ustawienia: Any) -> None:
    odp = klient.post(
        _AKCJA_ZAWIESZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_zawieszenia(klient), "od": "2027-13-01", "do": "2027-03-31", "podstawa": "wpis KRS 1/2027"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM okres_zawieszenia") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_powtorka_tokenu_nie_zapisuje_drugi_raz(klient, csrf_sesji, ustawienia: Any) -> None:
    token = _token_zawieszenia(klient)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": token,
        "od": "2027-02-01",
        "do": "2027-03-31",
        "podstawa": "wpis KRS 1/2027",
    }

    pierwszy = klient.post(_AKCJA_ZAWIESZENIE, data=dane, follow_redirects=False)
    drugi = klient.post(_AKCJA_ZAWIESZENIE, data=dane, follow_redirects=False)

    assert pierwszy.status_code == drugi.status_code == 303
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM okres_zawieszenia") == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_bez_tokenu_to_400_bez_wpisu(klient, csrf_sesji, ustawienia: Any) -> None:
    odp = klient.post(
        _AKCJA_ZAWIESZENIE,
        data={"csrf": csrf_sesji, "od": "2027-02-01", "do": "2027-03-31", "podstawa": "wpis KRS 1/2027"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM okres_zawieszenia") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_odmowa_zwalnia_token_do_poprawki(klient, csrf_sesji, ustawienia: Any) -> None:
    """Brak końca w KRS to odmowa bez wpisu: ten sam token wraca do poprawionego wysłania,
    które zapisuje okres z datą końca."""
    token = _token_zawieszenia(klient)
    dane = {"csrf": csrf_sesji, "token_operacji": token, "od": "2027-02-01", "podstawa": "wpis KRS 1/2027"}

    zla = klient.post(_AKCJA_ZAWIESZENIE, data={**dane, "do": ""}, follow_redirects=False)
    poprawna = klient.post(_AKCJA_ZAWIESZENIE, data={**dane, "do": "2027-03-31"}, follow_redirects=False)

    assert zla.status_code == 409
    assert poprawna.status_code == 303
    assert wiersze(ustawienia, "SELECT od, do, rejestr FROM okres_zawieszenia") == [
        ("2027-02-01", "2027-03-31", "krs")
    ]


_AKCJA_USUN = "/skrzynka/zawieszenie/usun"
_FRAZA_USUN = "USUŃ ZAWIESZENIE"


def _wpisz_okres_krs(klient, csrf_sesji) -> None:
    odp = klient.post(
        _AKCJA_ZAWIESZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_zawieszenia(klient), "od": "2027-02-01", "do": "2027-03-31", "podstawa": "wpis KRS 1/2027"},
        follow_redirects=False,
    )
    assert odp.status_code == 303


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("usun_zawieszenie")
def test_lista_pokazuje_wpisany_okres_i_usuniecie_go_kasuje_wiersz(klient, csrf_sesji, ustawienia: Any) -> None:
    _wpisz_okres_krs(klient, csrf_sesji)
    strona = klient.get("/skrzynka").text
    assert "wpis KRS 1/2027" in strona
    numer = wiersze(ustawienia, "SELECT id FROM okres_zawieszenia")[0][0]

    odp = klient.post(
        _AKCJA_USUN,
        data={"csrf": csrf_sesji, "token_operacji": token_formularza(strona, _AKCJA_USUN), "zawieszenie_id": str(numer), "potwierdzenie": _FRAZA_USUN},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM okres_zawieszenia") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("usun_zawieszenie")
def test_usuniecie_bez_potwierdzenia_to_400_bez_zmiany(klient, csrf_sesji, ustawienia: Any) -> None:
    _wpisz_okres_krs(klient, csrf_sesji)
    strona = klient.get("/skrzynka").text
    numer = wiersze(ustawienia, "SELECT id FROM okres_zawieszenia")[0][0]

    odp = klient.post(
        _AKCJA_USUN,
        data={"csrf": csrf_sesji, "token_operacji": token_formularza(strona, _AKCJA_USUN), "zawieszenie_id": str(numer), "potwierdzenie": "tak"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM okres_zawieszenia") == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("usun_zawieszenie")
def test_usuniecie_nieistniejacego_okresu_to_409(klient, csrf_sesji, ustawienia: Any) -> None:
    _wpisz_okres_krs(klient, csrf_sesji)
    strona = klient.get("/skrzynka").text

    odp = klient.post(
        _AKCJA_USUN,
        data={"csrf": csrf_sesji, "token_operacji": token_formularza(strona, _AKCJA_USUN), "zawieszenie_id": "999", "potwierdzenie": _FRAZA_USUN},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM okres_zawieszenia") == [(1,)]
