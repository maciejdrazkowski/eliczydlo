"""Strona skrzynki: otwarcie likwidacji spółki.

POST wołą tę samą funkcję co CLI (`ksiegi likwidacja otworz`) i okno. Test sprawdza skutek
w bazie (granica okresu, dziennik), nie sam kod odpowiedzi. Strona nie przyjmuje dnia
dzisiejszego, więc daty w testach leżą w przeszłości (rok 2026), a datę z przyszłości
sprawdza osobny test.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika, token_formularza, wiersze

_AKCJA_LIKWIDACJA = "/skrzynka/likwidacja"
_AKCJA_OGLOSZENIE = "/skrzynka/likwidacja/ogloszenie"


@pytest.fixture
def spolka_z_okresem(baza_ksiegowa: Any) -> Any:
    """Spółka z okresem 2026 i polityką rachunkowości: zamknięcie okresu wymaga obu."""
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31)
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        baza_ksiegowa,
        kontekst=kontekst,
        obowiazuje_od=date(2026, 1, 1),
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    return baza_ksiegowa


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_zamyka_rok_dniem_przed_i_zostawia_slad(
    klient, csrf_sesji, ustawienia, spolka_z_okresem
):
    """POST z 30.09.2026 przekierowuje na skrzynkę (303): okres 2026 kończy się 29.09.2026,
    wpis `otwarcie_likwidacji` jest jeden."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2026-09-30", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 1
    assert wiersze(ustawienia, "SELECT data_do FROM okres_obrotowy WHERE nazwa = '2026'") == [("2026-09-29",)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_dnia_bez_okresu_to_odmowa_bez_zapisu(
    klient, csrf_sesji, ustawienia, spolka_z_okresem
):
    """Dzień przed 1.06.2025 (31.05.2025) nie leży w żadnym okresie: 409 i zero wierszy w likwidacji."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2025-06-01", "podstawa": "uchwała 1/2025"},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_z_przyszlosci_to_odmowa_bez_zapisu(
    klient, csrf_sesji, ustawienia, spolka_z_okresem
):
    """Data 2099-01-01 jest po dzisiejszym dniu: 409 z prośbą o wpis w dniu uchwały albo później,
    okres 2026 zostaje otwarty, zero wierszy w likwidacji i w dzienniku."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2099-01-01", "podstawa": "uchwała 1/2099"},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert "wpisz otwarcie w dniu uchwały albo później" in odp.text
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]
    assert wiersze(ustawienia, "SELECT data_do, status FROM okres_obrotowy WHERE nazwa = '2026'") == [
        ("2026-12-31", "otwarty")
    ]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_zla_data_to_400(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2026-13-45", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_skrzynka_po_otwarciu_pokazuje_obowiazki_bez_terminu(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    """Po otwarciu strona skrzynki pokazuje obowiązek bez terminu z KSH art. 281 § 1 (ustawa nie podaje dnia),
    a odpowiedź na POST pozostaje przekierowaniem na skrzynkę (303)."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2026-09-30", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )
    assert odp.status_code == 303

    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    assert "Bilans otwarcia likwidacji do zatwierdzenia (art. 281 § 1 KSH)" in strona.text


def _token_ogloszenia(klient) -> str:
    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    return token_formularza(strona.text, _AKCJA_OGLOSZENIE)


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("wpisz_ogloszenie_likwidacji")
def test_ogloszenie_zapisuje_date_i_zostawia_slad(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    """Po otwarciu 30.09.2026 POST z datą ogłoszenia 15.10.2026 przekierowuje na skrzynkę (303):
    wiersz likwidacji niesie datę, a dziennik ma jeden wpis `ogloszenie_likwidacji`."""
    klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2026-09-30", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )
    odp = klient.post(
        _AKCJA_OGLOSZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_ogloszenia(klient), "data": "2026-10-15"},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "ogloszenie_likwidacji") == 1
    assert wiersze(ustawienia, "SELECT data_ogloszenia FROM likwidacja") == [("2026-10-15",)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("wpisz_ogloszenie_likwidacji")
def test_ogloszenie_bez_otwarcia_to_odmowa_bez_zapisu(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    odp = klient.post(
        _AKCJA_OGLOSZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_ogloszenia(klient), "data": "2026-10-15"},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert "Nie ma otwartej likwidacji" in odp.text
    assert liczba_dziennika(ustawienia, "ogloszenie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]
