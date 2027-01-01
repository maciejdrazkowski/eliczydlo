"""Koszt samochodu osobowego na stronie: nkup z limitu CIT i dane samochodu na karcie środka.

Strona woła te same funkcje co CLI (`polecenia.ujmij_koszt_samochodu`,
`polecenia.ustaw_dane_samochodu`), więc testy sprawdzają skutek w bazie: wiersz różnicy
z kwotą policzoną ręcznie albo brak zmian przy odmowie.
"""

from __future__ import annotations

import html
from decimal import Decimal

from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import kontekst_testowy
from tests.web.dane_ekranow import ROK, liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN
from tests.web.test_web_cit import SPOLKA, _okres_i_kartoteka


@SPOLKA
@pokrywa_mutacje("ujmij_koszt_samochodu")
def test_nkup_z_uzywania_na_stronie_ujmuje_25_procent(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Pkt 51: 25 % z 1 000 zł kosztów używania to nkup 250,00 zł, jeden wiersz w ewidencji."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/samochod/nkup",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "data_ujecia": f"{ROK}-11-30",
            "rodzaj": "uzywanie",
            "kwota": "1000,00",
            "opis": "Paliwo samochodu służbowego",
        },
    )
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup' AND kwota_grosze = 25000",
    ) == 1


@SPOLKA
@pokrywa_mutacje("ujmij_koszt_samochodu")
def test_leasing_bez_danych_na_stronie_odmawia_bez_wiersza(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Leasing bez wartości samochodu i części objętej limitem: komunikat i zero wierszy."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/samochod/nkup",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "data_ujecia": f"{ROK}-11-30",
            "rodzaj": "leasing",
            "kwota": "4000,00",
            "opis": "Leasing samochodu",
            "naped": "spalinowy",
            "emisja_co2": "120",
        },
    )
    # Odmowa usługi na stronie CIT to 409 bez zapisu.
    assert odp.status_code == 409
    assert "Leasing (pkt 49a) wymaga trzech danych" in html.unescape(odp.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'") == 0


def _zasiej_skladnik(conn, *, kst: str, wartosc: str = "100000") -> int:
    """Składnik przyjęty wprost (jak w `test_cit_samochod_limit`): domyślnie wartość 100 000 zł, stawka 20 %."""
    cur = conn.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna, rodzaj_skladnika
        ) VALUES (?, ?, ?, ?, ?, 'srodek_trwaly')
        """,
        ("Składnik testowy", kst, f"{ROK}-03-01", wartosc, "0.20"),
    )
    conn.commit()
    srodek_id = int(cur.lastrowid or 0)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn, kontekst=kontekst_testowy("stawka bilansowa"), srodek_trwaly_id=srodek_id, stawka=Decimal("0.20")
    )
    return srodek_id


@SPOLKA
@pokrywa_mutacje("ustaw_dane_samochodu")
def test_dane_samochodu_na_karcie_zapisuja_naped_co2_i_dziennik(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Samochód osobowy (KŚT 741): karta środka zapisuje napęd i emisję CO2, które wchodzą do limitu odpisu
    (art. 16 ust. 1 pkt 4 CIT), i zostawia jeden wpis w dzienniku. Usunięcie wywołania usługi albo trasy
    czerwieni ten test."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    srodek_id = _zasiej_skladnik(baza_ksiegowa, kst="741")
    odp = klient.post(
        "/srodki-trwale/samochod",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "id": str(srodek_id),
            "naped": "spalinowy",
            "emisja_co2": "120",
        },
    )
    assert odp.status_code == 200
    assert "Zapisano napęd spalinowy i emisję CO2 samochodu." in html.unescape(odp.text)
    wiersz = baza_ksiegowa.execute(
        "SELECT naped_samochodu, emisja_co2 FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ).fetchone()
    assert (wiersz[0], str(wiersz[1])) == ("spalinowy", "120")
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ustawienie_danych_samochodu'",
    ) == 1


@SPOLKA
@pokrywa_mutacje("ustaw_dane_samochodu")
def test_dane_samochodu_na_innym_skladniku_odmawiaja_409_i_nic_nie_zapisuja(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Składnik KŚT 491 (serwer) nie jest samochodem osobowym: strona pokazuje odmowę usługi ze statusem 409
    i treścią, a zapis nie powstaje."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    srodek_id = _zasiej_skladnik(baza_ksiegowa, kst="491")
    odp = klient.post(
        "/srodki-trwale/samochod",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "id": str(srodek_id),
            "naped": "spalinowy",
            "emisja_co2": "120",
        },
    )
    assert odp.status_code == 409
    assert (
        f"Napęd dotyczy samochodu osobowego (KŚT 741 albo 745 z odpowiedzią osobowy). Składnik {srodek_id} nim nie jest."
        in html.unescape(odp.text)
    )
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly WHERE naped_samochodu IS NOT NULL") == 0
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ustawienie_danych_samochodu'",
    ) == 0


@SPOLKA
@pokrywa_mutacje("ustaw_dane_samochodu")
def test_dane_samochodu_nieistniejacego_skladnika_404_i_nic_nie_zapisuje(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Brak składnika o numerze 999: trasa odpowiada 404 z komunikatem o braku środka (jak `_widok`), a zapis
    nie powstaje."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/srodki-trwale/samochod",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "id": "999",
            "naped": "elektryczny",
            "emisja_co2": "",
        },
    )
    assert odp.status_code == 404
    assert "Nie ma takiego środka trwałego." in html.unescape(odp.text)
    assert "Zapisano" not in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly WHERE naped_samochodu IS NOT NULL") == 0
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ustawienie_danych_samochodu'",
    ) == 0


@SPOLKA
@pokrywa_mutacje("ustaw_dane_samochodu")
def test_naped_na_karcie_pokazuje_zdanie_o_odpisach_sprzed_limitu(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Składnik KŚT 745 za 300 000 zł z odpisem sprzed limitu (bez nkup i bez napędu): po zapisie napędu strona
    pokazuje zdanie z miesiącem i kwotą do dopisania. Ręcznie: 300 000 × 0,20 / 12 = 5 000 zł; udział 225 000 / 300 000
    = 0,75; koszt 3 750 zł; nkup 1 250 zł."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    srodek_id = _zasiej_skladnik(baza_ksiegowa, kst="745", wartosc="300000")
    uslugi_ksiegi.ustaw_dane_samochodu(
        baza_ksiegowa,
        kontekst=kontekst_testowy("dane samochodu"),
        srodek_trwaly_id=srodek_id,
        emisja_co2=None,
        naped="elektryczny",
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        baza_ksiegowa,
        kontekst=kontekst_testowy("odpis"),
        srodek_trwaly_id=srodek_id,
        miesiac=f"{ROK}-04",
    )
    # Stan 0.1.0: napęd i odpowiedź wracają do NULL, nkup nie istnieje.
    baza_ksiegowa.execute(
        "UPDATE srodek_trwaly SET naped_samochodu = NULL, emisja_co2 = NULL, samochod_osobowy = NULL WHERE id = ?",
        (srodek_id,),
    )
    baza_ksiegowa.execute("DELETE FROM roznica_podatkowa WHERE rodzaj = 'nkup'")
    baza_ksiegowa.commit()

    odp = klient.post(
        "/srodki-trwale/samochod",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "id": str(srodek_id),
            "naped": "elektryczny",
            "emisja_co2": "",
        },
    )

    assert odp.status_code == 200
    tekst = html.unescape(odp.text)
    assert "Zapisano napęd elektryczny i emisję CO2 samochodu." in tekst
    assert f"Odpisy za {ROK}-04 (1250,00 zł)" in tekst
    assert "łącznie 1250,00 zł" in tekst
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'") == 0


def _odpis_samochodu_bez_nkup(baza_ksiegowa) -> None:
    """Odpis kwietnia samochodu osobowego za 60 000 zł z napędem spalinowym 120 g/km: rata 1 000 zł mieści się
    w limicie 100 000 zł, więc nkup nie powstaje, a w okresie jest dekret odpisu samochodu."""
    srodek_id = _zasiej_skladnik(baza_ksiegowa, kst="741", wartosc="60000")
    uslugi_ksiegi.ustaw_dane_samochodu(
        baza_ksiegowa,
        kontekst=kontekst_testowy("dane samochodu"),
        srodek_trwaly_id=srodek_id,
        emisja_co2=120,
        naped="spalinowy",
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        baza_ksiegowa,
        kontekst=kontekst_testowy("odpis"),
        srodek_trwaly_id=srodek_id,
        miesiac=f"{ROK}-04",
    )


@SPOLKA
@pokrywa_mutacje("dodaj_roznice_cit")
def test_nkup_bez_dekretu_w_okresie_z_odpisem_odmawia_a_potwierdzenie_tym_tokenem_przechodzi(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Nkup bez numeru dekretu w okresie z odpisem samochodu osobowego: pierwsze wysłanie odmawia i zostawia zero
    wierszy. Ten sam formularz z tym samym tokenem, poprawiony o pole „To inny koszt”, zapisuje jeden wiersz bez dekretu
    i ten zapis ma ślad potwierdzenia w dzienniku."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    _odpis_samochodu_bez_nkup(baza_ksiegowa)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "okres_id": str(okres_id),
        "rodzaj": "nkup",
        "data_ujecia": f"{ROK}-11-30",
        "kwota": "200,00",
        "opis": "Mandat zapłacony z firmowego konta",
        "podstawa_prawna": "art. 16 ust. 1 pkt 18 ustawy o CIT",
        "dra": "",
        "dekret": "",
    }
    odp = klient.post("/cit/roznica/dodaj", data=dane)
    assert odp.status_code == 409
    assert "podaj numer dekretu odpisu" in html.unescape(odp.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa") == 0

    odp = klient.post("/cit/roznica/dodaj", data={**dane, "inny_koszt_niz_limit_samochodu": "1"})
    assert odp.status_code == 200
    assert "Ujęto nkup" in html.unescape(odp.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE dekret_id IS NULL") == 1
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zapis_roznicy_podatkowej' "
        "AND dane_po LIKE '%potwierdzenie_innego_kosztu%'",
    ) == 1


@SPOLKA
@pokrywa_mutacje("dodaj_roznice_cit")
def test_numer_dekretu_razem_z_potwierdzeniem_na_stronie_odmawia_409(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Numer dekretu odpisu i pole „To inny koszt” wykluczają się: strona odmawia 409 bez zapisu."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    _odpis_samochodu_bez_nkup(baza_ksiegowa)
    dekret_id = baza_ksiegowa.execute("SELECT dekret_id FROM odpis_amortyzacyjny").fetchone()[0]
    odp = klient.post(
        "/cit/roznica/dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "rodzaj": "nkup",
            "data_ujecia": f"{ROK}-04-30",
            "kwota": "200,00",
            "opis": "Nkup z limitu odpisu",
            "podstawa_prawna": "art. 16 ust. 1 pkt 4 ustawy o CIT",
            "dra": "",
            "dekret": str(dekret_id),
            "inny_koszt_niz_limit_samochodu": "1",
        },
    )
    assert odp.status_code == 409
    assert "wykluczają się" in html.unescape(odp.text)
    assert "odznacz pole „To inny koszt niż limit odpisu samochodu”" in html.unescape(odp.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa") == 0


@SPOLKA
@pokrywa_mutacje("zaksieguj_odpis")
def test_odpis_na_stronie_pokazuje_ostrzezenie_bez_przeladowania(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Odpis, po którym program dopisał nkup z limitu, a w okresie stoi ręczny nkup bez dekretu: strona pokazuje
    ostrzeżenie z numerem wiersza i nie wysyła `HX-Refresh`, bo przeładowanie zgubiłoby ten tekst."""
    okres_id = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    srodek_id = _zasiej_skladnik(baza_ksiegowa, kst="741", wartosc="300000")
    uslugi_ksiegi.ustaw_dane_samochodu(
        baza_ksiegowa,
        kontekst=kontekst_testowy("dane samochodu"),
        srodek_trwaly_id=srodek_id,
        emisja_co2=None,
        naped="elektryczny",
    )
    odp = klient.post(
        "/cit/roznica/dodaj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "rodzaj": "nkup",
            "data_ujecia": f"{ROK}-04-30",
            "kwota": "1250,00",
            "opis": "Nadwyżka ponad limit wpisana ręcznie",
            "podstawa_prawna": "podstawa testowa: nadwyżka ponad limit zapisana innymi słowami",
            "dra": "",
            "dekret": "",
        },
    )
    assert odp.status_code == 200, odp.text
    wpis_id = baza_ksiegowa.execute("SELECT id FROM roznica_podatkowa").fetchone()[0]

    dane_odpisu = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "o",
        "id": str(srodek_id),
        "miesiac": f"{ROK}-04",
        "potwierdzenie": f"ODPIS {ROK}-04",
    }
    odp = klient.post("/srodki-trwale/odpis", data=dane_odpisu)
    assert odp.status_code == 200, odp.text
    tekst = html.unescape(odp.text)
    assert f"OSTRZEŻENIE: W tym okresie jest ręczny koszt niepodatkowy bez numeru dekretu: wiersz nr {wpis_id} " in tekst
    assert "HX-Refresh" not in odp.headers
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 1

    # Powtórka tego samego formularza z tym samym tokenem dostaje zapisany wynik razem z ostrzeżeniem i nie księguje drugi raz.
    powtorka = klient.post("/srodki-trwale/odpis", data=dane_odpisu)
    assert powtorka.status_code == 200, powtorka.text
    assert f"OSTRZEŻENIE: W tym okresie jest ręczny koszt niepodatkowy bez numeru dekretu: wiersz nr {wpis_id} " in html.unescape(
        powtorka.text
    )
    assert "HX-Refresh" not in powtorka.headers
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 1
