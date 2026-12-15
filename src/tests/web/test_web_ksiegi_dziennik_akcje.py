"""Dziennik na stronie: wskazanie osoby odpowiedzialnej (UoR art. 14 ust. 4)
i wydruk dziennika. Oba przyciski wołają te same polecenia co CLI.

Osoba jest wskazywana od początku okresu. `zasiej_ksiegi` wskazuje ją już sam,
więc test, który sprawdza zapis, kasuje to wskazanie na początku.
"""

from __future__ import annotations

from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, wiersze


def test_osoba_bez_okresu_to_odmowa_bez_wpisu(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = klient.post(
        "/ksiegi/dziennik/osoba",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nazwa": "Jan Próbny"},
    )
    assert odp.status_code == 409 and "Nie ma żadnego okresu obrotowego" in odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM osoba_odpowiedzialna_ksiag")[0][0] == 0


def test_osoba_zapisuje_sie_od_poczatku_okresu_i_druga_odmawia(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    baza_ksiegowa.execute("DELETE FROM osoba_odpowiedzialna_ksiag")
    baza_ksiegowa.commit()

    odp = klient.post(
        "/ksiegi/dziennik/osoba",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nazwa": "Jan Próbny"},
    )
    assert odp.status_code == 200
    assert "Osoba odpowiedzialna za zapisy od 2026-01-01: Jan Próbny." in odp.text
    assert wiersze(ustawienia, "SELECT nazwa FROM osoba_odpowiedzialna_ksiag") == [("Jan Próbny",)]

    powtorka = klient.post(
        "/ksiegi/dziennik/osoba",
        data={"csrf": csrf_sesji, "token_operacji": "inny-token", "nazwa": "Anna Testowa"},
    )
    assert "już wskazana" in powtorka.text
    assert wiersze(ustawienia, "SELECT nazwa FROM osoba_odpowiedzialna_ksiag") == [("Jan Próbny",)]


def test_wydruk_dziennika_zapisuje_plik_i_wpis_dziennika(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post("/ksiegi/dziennik/wydruk", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert odp.status_code == 200
    tekst = odp.content.decode("utf-8")
    assert "Strona 1 z 1, pierwsza strona, ostatnia strona" in tekst
    assert liczba_dziennika(ustawienia, "dziennik_wydruk") == 1
