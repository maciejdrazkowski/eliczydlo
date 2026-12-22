"""Koszt samochodu osobowego na stronie: nkup z limitu CIT i dane samochodu na karcie środka.

Strona woła te same funkcje co CLI (`polecenia.ujmij_koszt_samochodu`,
`polecenia.ustaw_dane_samochodu`), więc testy sprawdzają skutek w bazie: wiersz różnicy
z kwotą policzoną ręcznie albo brak zmian przy odmowie.
"""

from __future__ import annotations

import html
from datetime import date

from eliczydlo.ksiegi import osoba
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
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


@pokrywa_mutacje("ustaw_dane_samochodu")
def test_dane_samochodu_na_karcie_odmawiaja_dla_nieistniejacego_skladnika(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Bez składnika o tym numerze nic się nie zapisuje, a strona mówi, czego brakuje."""
    kontekst = sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1))
    osoba.ustal(baza_ksiegowa, nazwa="Anna Testowa", od=date(ROK, 1, 1))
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
    # Środka 999 nie ma, więc odmowa idzie jako błąd (widok_wyniku: 409), a strona nie pokazuje sukcesu.
    assert odp.status_code in (400, 404, 409), odp.text[:300]
    assert "Zapisano" not in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly WHERE naped_samochodu IS NOT NULL") == 0
