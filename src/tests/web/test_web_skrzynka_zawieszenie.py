"""Strona skrzynki: zawieszenie działalności spółki wpisywane do KRS.

POST woła tę samą funkcję co CLI (`podatki zawieszenie dodaj`) i okno
(`klienci.polecenia.zapisz_zawieszenie`). Test sprawdza wiersz w bazie, a nie tylko kod
odpowiedzi: rejestr `krs` i zero wierszy przy odmowie.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import wiersze

_AKCJA_ZAWIESZENIE = "/skrzynka/zawieszenie"


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_zawieszenie")
def test_zawieszenie_spolki_zapisuje_okres_w_krs(klient, csrf_sesji, ustawienia: Any) -> None:
    """Od 1.02.2027 do 31.03.2027 (59 dni) przechodzi i trafia do wiersza z rejestrem `krs`."""
    odp = klient.post(
        _AKCJA_ZAWIESZENIE,
        data={"csrf": csrf_sesji, "od": "2027-02-01", "do": "2027-03-31", "podstawa": "wpis KRS 1/2027"},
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
        data={"csrf": csrf_sesji, "od": "2027-02-01", "do": "", "podstawa": "wpis KRS 1/2027"},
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
        data={"csrf": csrf_sesji, "od": "2027-02-01", "do": "2029-02-01", "podstawa": "wpis KRS 1/2027"},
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
        data={"csrf": csrf_sesji, "od": "2027-13-01", "do": "2027-03-31", "podstawa": "wpis KRS 1/2027"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM okres_zawieszenia") == [(0,)]
