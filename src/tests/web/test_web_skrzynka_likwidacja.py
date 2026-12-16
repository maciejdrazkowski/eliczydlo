"""Strona skrzynki: otwarcie likwidacji spółki.

POST wołą tę samą funkcję co CLI (`ksiegi likwidacja otworz`) i okno. Test sprawdza skutek
w bazie (granica okresu, dziennik), nie sam kod odpowiedzi.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika, wiersze

_AKCJA_LIKWIDACJA = "/skrzynka/likwidacja"


@pytest.fixture
def spolka_z_okresem(baza_ksiegowa: Any) -> Any:
    """Spółka z okresem 2027 i polityką rachunkowości: zamknięcie okresu wymaga obu."""
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        baza_ksiegowa,
        kontekst=kontekst,
        obowiazuje_od=date(2027, 1, 1),
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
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
    """POST z 30.09.2027 przekierowuje na skrzynkę (303): okres 2027 kończy się 29.09.2027,
    wpis `otwarcie_likwidacji` jest jeden."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2027-09-30", "podstawa": "uchwała 1/2027"},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 1
    assert wiersze(ustawienia, "SELECT data_do FROM okres_obrotowy WHERE nazwa = '2027'") == [("2027-09-29",)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_dnia_bez_okresu_to_odmowa_bez_zapisu(
    klient, csrf_sesji, ustawienia, spolka_z_okresem
):
    """Dzień przed 1.06.2028 nie leży w żadnym okresie: 409 i zero wierszy w likwidacji."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2028-06-01", "podstawa": "uchwała 1/2028"},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_zla_data_to_400(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2027-13-45", "podstawa": "uchwała 1/2027"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]
