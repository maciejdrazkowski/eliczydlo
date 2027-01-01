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
from tests.stare_fikstury import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika, token_formularza, wiersze

_AKCJA_LIKWIDACJA = "/skrzynka/likwidacja"
_AKCJA_OGLOSZENIE = "/skrzynka/likwidacja/ogloszenie"


def _token_likwidacji(klient) -> str:
    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    return token_formularza(strona.text, _AKCJA_LIKWIDACJA)


def _zaloz_okres_i_polityke(
    baza_ksiegowa: Any, nazwa: str, data_od: date, data_do: date, *, polityka_od: date = date(2026, 1, 1)
) -> Any:
    """Okres obrotowy i polityka rachunkowości od `polityka_od` (domyślnie 1.01.2026): zamknięcie okresu wymaga obu.
    Polityka może zacząć się tylko pierwszego dnia okresu, więc okres bez 1.01 dostaje `polityka_od` równe `data_od`."""
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=kontekst, nazwa=nazwa, data_od=data_od, data_do=data_do
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        baza_ksiegowa,
        kontekst=kontekst,
        obowiazuje_od=polityka_od,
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


@pytest.fixture
def spolka_z_okresem(baza_ksiegowa: Any) -> Any:
    """Spółka z okresem 2026 i polityką rachunkowości: zamknięcie okresu wymaga obu."""
    return _zaloz_okres_i_polityke(baza_ksiegowa, "2026", date(2026, 1, 1), date(2026, 12, 31))


@pytest.fixture
def spolka_z_okresem_od_kwietnia(baza_ksiegowa: Any) -> Any:
    """Okres 1.04 do 30.09.2026: nie zaczyna się 1 stycznia i nie trwa dwanaście miesięcy, więc nie wskazuje końca roku."""
    return _zaloz_okres_i_polityke(
        baza_ksiegowa, "2026/II", date(2026, 4, 1), date(2026, 9, 30), polityka_od=date(2026, 4, 1)
    )


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_zamyka_rok_dniem_przed_i_zostawia_slad(
    klient, csrf_sesji, ustawienia, spolka_z_okresem
):
    """POST z 30.09.2026 przekierowuje na skrzynkę (303): okres 2026 kończy się 29.09.2026,
    wpis `otwarcie_likwidacji` jest jeden."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "token_operacji": _token_likwidacji(klient), "data": "2026-09-30", "potwierdzenie": "OTWORZ LIKWIDACJE 2026-09-30", "podstawa": "uchwała 1/2026"},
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
        data={"csrf": csrf_sesji, "token_operacji": _token_likwidacji(klient), "data": "2025-06-01", "potwierdzenie": "OTWORZ LIKWIDACJE 2025-06-01", "podstawa": "uchwała 1/2025"},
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
        data={"csrf": csrf_sesji, "token_operacji": _token_likwidacji(klient), "data": "2099-01-01", "potwierdzenie": "OTWORZ LIKWIDACJE 2099-01-01", "podstawa": "uchwała 1/2099"},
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
        data={"csrf": csrf_sesji, "token_operacji": _token_likwidacji(klient), "data": "2026-13-45", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_powtorka_tokenu_nie_zapisuje_drugi_raz(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    """Drugi POST z tym samym tokenem dostaje wynik pierwszego: przekierowanie bez drugiego
    wpisu i bez drugiej likwidacji."""
    token = _token_likwidacji(klient)
    dane = {"csrf": csrf_sesji, "token_operacji": token, "data": "2026-09-30", "potwierdzenie": "OTWORZ LIKWIDACJE 2026-09-30", "podstawa": "uchwała 1/2026"}

    pierwszy = klient.post(_AKCJA_LIKWIDACJA, data=dane, follow_redirects=False)
    drugi = klient.post(_AKCJA_LIKWIDACJA, data=dane, follow_redirects=False)

    assert pierwszy.status_code == drugi.status_code == 303
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 1
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_skrzynka_po_otwarciu_pokazuje_obowiazki_bez_terminu(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    """Po otwarciu strona skrzynki pokazuje obowiązek bez terminu z KSH art. 281 § 1 (ustawa nie podaje dnia),
    a odpowiedź na POST pozostaje przekierowaniem na skrzynkę (303)."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "token_operacji": _token_likwidacji(klient), "data": "2026-09-30", "potwierdzenie": "OTWORZ LIKWIDACJE 2026-09-30", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )
    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 1

    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    assert "Bilans otwarcia likwidacji do zatwierdzenia (art. 281 § 1 KSH)" in strona.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_bez_tokenu_to_400_bez_zapisu(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "data": "2026-09-30", "potwierdzenie": "OTWORZ LIKWIDACJE 2026-09-30", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_odmowa_zwalnia_token_do_poprawki(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    """Odmowa (dzień bez okresu) nic nie zapisała, więc ten sam token wraca do poprawionego
    wysłania: 409, potem 303 z jednym wpisem."""
    token = _token_likwidacji(klient)
    dane = {"csrf": csrf_sesji, "token_operacji": token, "podstawa": "uchwała 1/2026"}

    zla = klient.post(
        _AKCJA_LIKWIDACJA,
        data={**dane, "data": "2025-06-01", "potwierdzenie": "OTWORZ LIKWIDACJE 2025-06-01"},
        follow_redirects=False,
    )
    poprawna = klient.post(
        _AKCJA_LIKWIDACJA,
        data={**dane, "data": "2026-09-30", "potwierdzenie": "OTWORZ LIKWIDACJE 2026-09-30"},
        follow_redirects=False,
    )

    assert zla.status_code == 409
    assert poprawna.status_code == 303
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 1
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(1,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_bez_potwierdzenia_to_400_bez_zapisu(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    """Poprawny token i data, ale bez pisemnego potwierdzenia: 400, zero wierszy w likwidacji i w dzienniku,
    okres 2026 zostaje otwarty do 31.12.2026. Przed poprawką ten sam POST zamykał okres i zapisywał (303)."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "token_operacji": _token_likwidacji(klient), "data": "2026-09-30", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]
    assert wiersze(ustawienia, "SELECT data_do FROM okres_obrotowy WHERE nazwa = '2026'") == [("2026-12-31",)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_potwierdzenie_z_innym_dniem_to_400_bez_zapisu(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    """Zła data w formularzu: napis potwierdzenia ma 30.06, a pole daty 30.09. Frazy nie ma dla 30.09, więc 400
    i okres 2026 zostaje do 31.12.2026. Ręcznie: okres skrócony do 29.09.2026 tylko przy zgodnej dacie."""
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={
            "csrf": csrf_sesji, "token_operacji": _token_likwidacji(klient), "data": "2026-09-30",
            "potwierdzenie": "OTWORZ LIKWIDACJE 2026-06-30", "podstawa": "uchwała 1/2026",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]
    assert wiersze(ustawienia, "SELECT data_do FROM okres_obrotowy WHERE nazwa = '2026'") == [("2026-12-31",)]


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
        data={"csrf": csrf_sesji, "token_operacji": _token_likwidacji(klient), "data": "2026-09-30", "potwierdzenie": "OTWORZ LIKWIDACJE 2026-09-30", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )
    odp = klient.post(
        _AKCJA_OGLOSZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_ogloszenia(klient), "data": "2026-10-15", "potwierdzenie": "tak"},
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
        data={"csrf": csrf_sesji, "token_operacji": _token_ogloszenia(klient), "data": "2026-10-15", "potwierdzenie": "tak"},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert "Nie ma otwartej likwidacji" in odp.text
    assert liczba_dziennika(ustawienia, "ogloszenie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("wpisz_ogloszenie_likwidacji")
def test_ogloszenie_bez_potwierdzenia_nie_zapisuje_daty(klient, csrf_sesji, ustawienia, spolka_z_okresem):
    """Po otwarciu 30.09.2026 POST z datą 15.10.2026 bez pola potwierdzenia to 400 i zero zapisu.
    Przypadkowe kliknięcie nie może wpisać daty, której potem nie da się poprawić."""
    klient.post(
        _AKCJA_LIKWIDACJA,
        data={"csrf": csrf_sesji, "token_operacji": _token_likwidacji(klient), "data": "2026-09-30", "potwierdzenie": "OTWORZ LIKWIDACJE 2026-09-30", "podstawa": "uchwała 1/2026"},
        follow_redirects=False,
    )
    odp = klient.post(
        _AKCJA_OGLOSZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_ogloszenia(klient), "data": "2026-10-15"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert "Bez potwierdzenia nic nie zapisano" in odp.text
    assert liczba_dziennika(ustawienia, "ogloszenie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT data_ogloszenia FROM likwidacja") == [(None,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_likwidacje")
def test_likwidacja_bez_konca_roku_odmawia_a_z_koncem_zapisuje(
    klient, csrf_sesji, ustawienia, spolka_z_okresem_od_kwietnia
):
    """Okres 1.04 do 30.09.2026 nie wskazuje końca roku, więc otwarcie 1.10.2026 bez pola „Koniec przyjętego roku
    obrotowego” to 409 z nazwą pola i zero zapisów. Z końcem 31.12.2026 zapisuje się likwidacja 1.10 do 31.12.2026,
    a okres 2026/II zostaje bez zmian, bo kończy się dniem przed otwarciem."""
    dane = {
        "csrf": csrf_sesji,
        "data": "2026-10-01",
        "podstawa": "uchwała 2/2026",
        "potwierdzenie": "OTWORZ LIKWIDACJE 2026-10-01",
    }
    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={**dane, "token_operacji": _token_likwidacji(klient)},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert "Koniec przyjętego roku obrotowego" in odp.text
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 0
    assert wiersze(ustawienia, "SELECT COUNT(*) FROM likwidacja") == [(0,)]

    odp = klient.post(
        _AKCJA_LIKWIDACJA,
        data={**dane, "token_operacji": _token_likwidacji(klient), "koniec_roku": "2026-12-31"},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "otwarcie_likwidacji") == 1
    assert wiersze(ustawienia, "SELECT data_do FROM okres_obrotowy WHERE nazwa = '2026/II'") == [("2026-09-30",)]
    assert wiersze(ustawienia, "SELECT data_od, data_do FROM okres_obrotowy WHERE data_od = '2026-10-01'") == [
        ("2026-10-01", "2026-12-31")
    ]
