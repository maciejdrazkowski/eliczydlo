"""Plan kont na stronie: zasianie wzorca, dodanie konta, zamknięcie datą i znacznik JPK_KR.

Każdy POST woła ten sam adapter co okno i CLI `ksiegi konto …`. Test sprawdza skutek w
bazie (wiersz `konto`) i wpis w dzienniku zdarzeń; odmowa (brak daty, zły rodzaj) zostawia
plan bez zmian. Każde kolejne zgłoszenie dostaje nowy token: ten sam oddałby wynik pierwszego.
"""

from __future__ import annotations

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, wiersze, zasiej_ksiegi

ADRES = "/ksiegi/plan-kont"
TOKEN_DRUGI = "token-operacji-fedcba9876543210"
TOKEN_TRZECI = "token-operacji-00aa11bb22cc33dd"


def _zdarzenia(ustawienia) -> int:
    return int(wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen")[0][0])


@pokrywa_mutacje("zasiej_plan_kont")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zasiej_na_pustym_planie_zaklada_konta_i_wpis(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    assert wiersze(ustawienia, "SELECT count(*) FROM konto") == [(0,)]
    zdarzenia_przed = _zdarzenia(ustawienia)

    odp = klient.post(
        f"{ADRES}/zasiej",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "obowiazuje_od_tekst": "2026-01-01"},
    )

    assert odp.status_code == 200
    assert "Zasiano" in odp.text
    assert int(wiersze(ustawienia, "SELECT count(*) FROM konto")[0][0]) > 0
    assert _zdarzenia(ustawienia) > zdarzenia_przed


@pokrywa_mutacje("dodaj_konto")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dodaj_konto_zapisuje_wiersz_a_zly_rodzaj_nie_zapisuje_nic(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)

    odp = klient.post(
        f"{ADRES}/dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "numer": "130.1",
            "nazwa": "Bank testowy",
            "rodzaj": "bilansowe",
            "typ_salda": "Wn",
            "obowiazuje_od_tekst": "2026-01-01",
            "znacznik_jpk_kr": "",
        },
    )
    assert odp.status_code == 200
    assert "dodane do planu kont" in odp.text
    assert wiersze(ustawienia, "SELECT numer, rodzaj, typ_salda FROM konto WHERE numer = ?", ("130.1",)) == [
        ("130.1", "bilansowe", "Wn")
    ]

    # Rodzaj spoza listy to odmowa przed zapisem: konto nie pojawia się w planie.
    zla = klient.post(
        f"{ADRES}/dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_DRUGI,
            "numer": "130.2",
            "nazwa": "Bank drugi",
            "rodzaj": "zlotowkowe",
            "typ_salda": "Wn",
            "obowiazuje_od_tekst": "2026-01-01",
            "znacznik_jpk_kr": "",
        },
    )
    assert "wymaga wyboru z listy" in zla.text
    assert wiersze(ustawienia, "SELECT count(*) FROM konto WHERE numer = ?", ("130.2",)) == [(0,)]


@pokrywa_mutacje("zamknij_konto")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zamknij_konto_ustawia_date_a_pusta_data_nie_zapisuje(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)

    pusta = klient.post(
        f"{ADRES}/zamknij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "numer": "130", "obowiazuje_do_tekst": ""},
    )
    assert "Uzupełnij" in pusta.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM konto WHERE numer = ?", ("130",)) == [(None,)]

    odp = klient.post(
        f"{ADRES}/zamknij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_DRUGI,
            "numer": "130",
            "obowiazuje_do_tekst": "2026-12-31",
        },
    )
    assert "zamknięte z dniem 2026-12-31" in odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM konto WHERE numer = ?", ("130",)) == [("2026-12-31",)]
    assert wiersze(ustawienia, "SELECT count(*) FROM konto WHERE numer = ?", ("130",)) == [(1,)]


@pokrywa_mutacje("ustaw_znacznik_jpk_kr")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_znacznik_zapisuje_sie_w_wierszu_konta_i_w_dzienniku(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)

    odp = klient.post(
        f"{ADRES}/znacznik",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "numer": "130", "znacznik": "Kasa"},
    )

    assert odp.status_code == 200
    assert "znacznik JPK_KR = Kasa" in odp.text
    assert wiersze(ustawienia, "SELECT znacznik_jpk_kr FROM konto WHERE numer = ?", ("130",)) == [("Kasa",)]
    assert liczba_dziennika(ustawienia, "znacznik_jpk_kr") == 1

    pusty = klient.post(
        f"{ADRES}/znacznik",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_TRZECI, "numer": "130", "znacznik": " "},
    )
    assert "Uzupełnij" in pusty.text
    assert wiersze(ustawienia, "SELECT znacznik_jpk_kr FROM konto WHERE numer = ?", ("130",)) == [("Kasa",)]


@pokrywa_mutacje("ustaw_konto_sprawozdania")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_konto_w_sprawozdaniu_zapisuje_sie_i_odmawia_innego_rodzaju(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    baza_ksiegowa.execute(
        "INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, obowiazuje_od) "
        "VALUES ('410', 'Usługi testowe', 4, 'wynikowe', 'Wn', '2026-01-01')"
    )
    baza_ksiegowa.commit()
    pytanie = "SELECT sprawozdanie_jak FROM konto WHERE numer = '410'"

    zle = klient.post(
        f"{ADRES}/sprawozdanie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "numer": "410", "jak": "200"},
    )
    assert "tego samego rodzaju" in zle.text
    assert wiersze(ustawienia, pytanie) == [(None,)]

    odp = klient.post(
        f"{ADRES}/sprawozdanie",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_DRUGI, "numer": "410", "jak": "402"},
    )
    assert "tak jak konto 402" in odp.text
    assert wiersze(ustawienia, pytanie) == [("402",)]
    assert liczba_dziennika(ustawienia, "konto_w_sprawozdaniu") == 1
