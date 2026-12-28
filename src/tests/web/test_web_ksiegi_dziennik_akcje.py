"""Dziennik na stronie: wskazanie osoby odpowiedzialnej (UoR art. 14 ust. 4)
i wydruk dziennika. Oba przyciski wołają te same polecenia co CLI.

Osoba jest wskazywana od początku okresu. Test zapisu najpierw kasuje wskazanie,
które zakłada `zasiej_ksiegi`, żeby sprawdzić zapis od zera.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, wiersze, zasiej_ksiegi


@pokrywa_mutacje("ustal_osobe_odpowiedzialna")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_osoba_bez_okresu_to_odmowa_bez_wpisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Fikstura podmiotu spółki wskazuje osobę odpowiedzialną od początku historii; ten test
    # sprawdza brak okresu, więc usuwa ten wiersz i dopiero wtedy liczy, że odmowa nic nie zapisała.
    baza_ksiegowa.execute("DELETE FROM osoba_odpowiedzialna_ksiag")
    baza_ksiegowa.commit()
    odp = klient.post(
        "/ksiegi/dziennik/osoba",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nazwa": "Jan Próbny"},
    )
    assert odp.status_code == 200
    assert "Nie ma żadnego okresu obrotowego" in odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM osoba_odpowiedzialna_ksiag")[0][0] == 0


@pokrywa_mutacje("ustal_osobe_odpowiedzialna")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_osoba_zapisuje_sie_od_poczatku_okresu_i_druga_odmawia(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    baza_ksiegowa.execute("DELETE FROM osoba_odpowiedzialna_ksiag")
    baza_ksiegowa.commit()

    odp = klient.post(
        "/ksiegi/dziennik/osoba",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nazwa": "Jan Próbny"},
    )
    assert odp.status_code == 200
    assert "Osoba odpowiedzialna za zapisy od 2026-01-01: Jan Próbny." in odp.text
    assert wiersze(ustawienia, "SELECT nazwa, od FROM osoba_odpowiedzialna_ksiag") == [("Jan Próbny", "2026-01-01")]

    # Druga próba to nowy formularz, więc nowy token: ten sam token oddałby wynik pierwszej.
    token_nowy = "token-operacji-fedcba9876543210"
    powtorka = klient.post(
        "/ksiegi/dziennik/osoba",
        data={"csrf": csrf_sesji, "token_operacji": token_nowy, "nazwa": "Anna Testowa"},
    )
    assert "już jest wskazana od 2026-01-01" in powtorka.text
    assert wiersze(ustawienia, "SELECT nazwa FROM osoba_odpowiedzialna_ksiag") == [("Jan Próbny",)]


@pokrywa_mutacje("ustal_osobe_odpowiedzialna")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odmowa_pustej_nazwy_zwalnia_token_i_poprawiona_osoba_sie_zapisuje(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Pusta nazwa odmawia przed zapisem, więc token zostaje zwolniony. Poprawiona nazwa pod tym samym tokenem
    # ma się zapisać, a nie oddać zapamiętaną odmowę (zablokowany token).
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    baza_ksiegowa.execute("DELETE FROM osoba_odpowiedzialna_ksiag")
    baza_ksiegowa.commit()
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN}

    odmowa = klient.post("/ksiegi/dziennik/osoba", data={**dane, "nazwa": ""})

    assert "musi mieć nazwę" in odmowa.text
    assert wiersze(ustawienia, "SELECT count(*) FROM osoba_odpowiedzialna_ksiag")[0][0] == 0

    poprawiona = klient.post("/ksiegi/dziennik/osoba", data={**dane, "nazwa": "Anna Testowa"})

    assert poprawiona.status_code == 200, poprawiona.text
    assert "Osoba odpowiedzialna za zapisy od 2026-01-01: Anna Testowa." in poprawiona.text
    assert wiersze(ustawienia, "SELECT nazwa, od FROM osoba_odpowiedzialna_ksiag") == [("Anna Testowa", "2026-01-01")]


@pokrywa_mutacje("ustal_osobe_odpowiedzialna")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_osoba_idzie_do_okresu_wybranego_na_stronie(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Dwa okresy, wybrany starszy (2026): osoba zapisuje się od 2026-01-01, a nie od początku ostatniego okresu
    (2027). Formularz niesie id okresu z listy, tak jak okno."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    kontekst = kontekst_testowy(reason="drugi okres na stronie", nip=ustawienia.cfg.firma_nip)
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa,
        kontekst=kontekst,
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    baza_ksiegowa.execute("DELETE FROM osoba_odpowiedzialna_ksiag")
    baza_ksiegowa.commit()
    okres_2026 = next(o for o in uslugi_ksiegi.okresy(baza_ksiegowa) if o.data_od == date(2026, 1, 1))

    odp = klient.post(
        "/ksiegi/dziennik/osoba",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "nazwa": "Jan Próbny",
            "okres_id": str(okres_2026.id),
        },
    )

    assert odp.status_code == 200
    assert "Osoba odpowiedzialna za zapisy od 2026-01-01: Jan Próbny." in odp.text
    assert wiersze(ustawienia, "SELECT nazwa, od FROM osoba_odpowiedzialna_ksiag") == [("Jan Próbny", "2026-01-01")]


@pokrywa_mutacje("wydruk_dziennika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_wydruk_dziennika_zapisuje_plik_i_wpis_dziennika(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    odp = klient.post("/ksiegi/dziennik/wydruk", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    tekst = odp.content.decode("utf-8")
    assert "Strona 1 z 1, pierwsza strona, ostatnia strona" in tekst
    assert liczba_dziennika(ustawienia, "dziennik_wydruk") == 1


def _srodek(conn) -> int:
    """Składnik z ewidencji bez stawki bilansowej, tak jak po przyjęciu środka."""
    kursor = conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, "
        "stawka_amortyzacji_roczna, rodzaj_skladnika) VALUES ('Komputer', '491', '2026-02-01', '12000.00', '0.20', 'srodek_trwaly')"
    )
    conn.commit()
    return int(kursor.lastrowid)


@pokrywa_mutacje("ustal_stawke_amortyzacji_bilansowej")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_stawka_bilansowa_inne_dane_tym_samym_tokenem_to_drugi_zapis_a_powtorka_nie(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    srodek = _srodek(baza_ksiegowa)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "srodek": str(srodek), "umorzenie_poczatkowe_tekst": "0"}

    pierwsza = klient.post("/ksiegi/dziennik/stawka", data={**dane, "stawka": "0,20"})
    assert pierwsza.status_code == 200, pierwsza.text
    assert "zapisana" in pierwsza.text

    # Inna stawka pod tym samym tokenem to nowe dane formularza: drugi zapis w bazie.
    druga = klient.post("/ksiegi/dziennik/stawka", data={**dane, "stawka": "0,25"})
    assert druga.status_code == 200, druga.text
    assert wiersze(ustawienia, "SELECT stawka_amortyzacji_bilansowa FROM srodek_trwaly WHERE id = ?", (srodek,)) == [("0.25",)]
    assert liczba_dziennika(ustawienia, "ustalenie_stawki_amortyzacji_bilansowej") == 2

    # Te same dane i ten sam token to powtórka wyniku: trzeciego zapisu w bazie nie ma.
    powtorka = klient.post("/ksiegi/dziennik/stawka", data={**dane, "stawka": "0,25"})
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert wiersze(ustawienia, "SELECT stawka_amortyzacji_bilansowa FROM srodek_trwaly WHERE id = ?", (srodek,)) == [("0.25",)]
    assert liczba_dziennika(ustawienia, "ustalenie_stawki_amortyzacji_bilansowej") == 2


@pokrywa_mutacje("ustal_stawke_amortyzacji_bilansowej")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_stawka_bez_umorzenia_w_formularzu_zostawia_zapisane_umorzenie(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Składnik ma już umorzenie sprzed ksiąg 2400,00 zł. Zmiana samej stawki z pustym polem umorzenia przechodzi:
    stawka 0,25 się zapisuje, a umorzenie zostaje 2400,00. Ręcznie: puste pole to brak informacji, nie zero.
    Przed poprawką pole było obowiązkowe i formularz odpowiadał „Uzupełnij: umorzenie sprzed ksiąg.”."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    srodek = _srodek(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE srodek_trwaly SET umorzenie_bilansowe_poczatkowe = '2400.00' WHERE id = ?", (srodek,))
    baza_ksiegowa.commit()

    odp = klient.post(
        "/ksiegi/dziennik/stawka",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "srodek": str(srodek), "stawka": "0,25",
            "umorzenie_poczatkowe_tekst": "0",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "zapisana" in odp.text
    assert "Uzupełnij" not in odp.text
    assert wiersze(ustawienia, "SELECT stawka_amortyzacji_bilansowa, umorzenie_bilansowe_poczatkowe FROM srodek_trwaly WHERE id = ?", (srodek,)) == [("0.25", "2400.00")]
