"""Ekran „Podatki lokalne” na stronie: wpis decyzji i odmowa.

Test mutacji sprawdza SKUTEK: wiersz w `podatek_lokalny_rata` i wpis w `dziennik_zdarzen`,
a nie sam kod odpowiedzi. Odmowa nie zostawia wiersza.
"""

from __future__ import annotations

import json

import pytest

from tests.web.dane_ekranow import liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "tokenTestowyPodatkiLokalne01"
OPERACJA = "podatek_lokalny.zapisz_decyzje"
OPERACJA_KONIEC = "podatek_lokalny.koniec_zapisany"
OPERACJA_COFNIJ = "podatek_lokalny.koniec_cofniety"


def _zapisz(klient, csrf: str, *, raty: str, rok: str = "2027"):
    return klient.post(
        "/podatki-lokalne/zapisz",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "rok": rok,
            "podatek": "nieruchomosci",
            "dokument": "decyzja",
            "raty": raty,
        },
    )


def test_ekran_pokazuje_formularz_i_wpisane_raty(klient, csrf_sesji):
    odp = klient.get("/podatki-lokalne")

    assert odp.status_code == 200
    assert "Wpisz decyzję albo deklarację" in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_spolka_cywilna_zapisuje_decyzje_jak_jdg(klient, csrf_sesji, baza_ksiegowa, forma_prawna):
    """Spółka cywilna płaci podatki lokalne jak JDG (art. 3 ust. 1 ustawy o podatkach i opłatach lokalnych),
    więc ekran jest otwarty i zapis idzie tą samą usługą: wiersz raty i wpis w dzienniku."""
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA)

    odp = _zapisz(klient, csrf_sesji, raty="15.05.2027;1234,56")

    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM podatek_lokalny_rata") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA) == przed + 1


@pokrywa_mutacje("zapisz_decyzje_podatku_lokalnego")
def test_zapis_decyzji_zostawia_raty_i_wpis_w_dzienniku(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA)

    odp = _zapisz(klient, csrf_sesji, raty="15.05.2027;1234,56\n15.09.2027;1234,56")

    assert odp.status_code == 200
    assert "Zapisano: decyzja gminy za 2027 r., rat: 2." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM podatek_lokalny_rata") == 2
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA) == przed + 1


@pokrywa_mutacje("zapisz_decyzje_podatku_lokalnego")
def test_zapis_decyzji_ponowny_zapis_po_innych_ratach_zostawia_pierwsze(klient, csrf_sesji, baza_ksiegowa):
    """A, B, A z jednym tokenem. Trzeci zapis to nowy zapis, a nie powtórka wyniku B, więc w bazie zostaje decyzja A.

    Bez `ustawia_stan` trzeci zapis dostaje zapamiętany wynik pierwszego, a w bazie zostaje decyzja B."""
    for raty in ("15.05.2027;1234,56", "15.05.2027;999,00", "15.05.2027;1234,56"):
        odp = _zapisz(klient, csrf_sesji, raty=raty)
        assert odp.status_code == 200, odp.text
    assert baza_ksiegowa.execute("SELECT termin, kwota_grosze FROM podatek_lokalny_rata").fetchall() == [
        ("2027-05-15", 123456)
    ]


def test_odmowa_bez_dodatniej_kwoty_nie_zostawia_wiersza(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM podatek_lokalny_rata")

    odp = _zapisz(klient, csrf_sesji, raty="15.05.2027;0")

    assert "musi być dodatnia" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM podatek_lokalny_rata") == przed


def _koniec(klient, csrf: str, *, token: str = "tokenTestowyKoniecPodatku01"):
    return klient.post(
        "/podatki-lokalne/koniec",
        data={"csrf": csrf, "token_operacji": token, "rok": "2027", "podatek": "nieruchomosci"},
    )


def _cofnij(klient, csrf: str, *, token: str = "tokenTestowyCofnijKoniec01"):
    return klient.post(
        "/podatki-lokalne/cofnij-koniec",
        data={"csrf": csrf, "token_operacji": token, "podatek": "nieruchomosci"},
    )


@pokrywa_mutacje("zapisz_koniec_podatku_lokalnego")
def test_zapis_konca_obowiazku_zostawia_wiersz_i_wpis_w_dzienniku(klient, csrf_sesji, baza_ksiegowa):
    """Ustanie od 2027 dla nieruchomości: jeden wiersz w `podatek_lokalny_koniec` i jeden wpis `koniec_zapisany`.
    Bez trasy `/podatki-lokalne/koniec` odpowiedź nie zapisuje ani wiersza, ani wpisu."""
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA_KONIEC)

    odp = _koniec(klient, csrf_sesji)

    assert odp.status_code == 200
    assert "Zapisano: podatek od nieruchomości bez obowiązku od 2027 r." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM podatek_lokalny_koniec WHERE od_roku = 2027") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA_KONIEC) == przed + 1


@pokrywa_mutacje("cofnij_koniec_podatku_lokalnego")
def test_cofniecie_konca_obowiazku_kasuje_wiersz_i_zostawia_wpis(klient, csrf_sesji, baza_ksiegowa):
    """Po zapisie ustania od 2027 cofnięcie kasuje wiersz, a wpis `koniec_cofniety` niesie poprzedni rok w `dane_przed`.
    Liczone ręcznie: zapis za 2027, po cofnięciu zero wierszy."""
    _koniec(klient, csrf_sesji)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA_COFNIJ)

    odp = _cofnij(klient, csrf_sesji)

    assert odp.status_code == 200
    assert "Cofnięto: podatek od nieruchomości znowu pilnowany od 2027 r." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM podatek_lokalny_koniec") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA_COFNIJ) == przed + 1
    dane_przed = baza_ksiegowa.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id DESC LIMIT 1", (OPERACJA_COFNIJ,)
    ).fetchone()[0]
    assert json.loads(dane_przed) == {"podatek": "nieruchomosci", "od_roku": 2027}


def test_strona_podpowiada_pierwszy_rok_bez_obowiazku_o_jeden_wiekszy(klient, csrf_sesji):
    """Pole „Pierwszy rok bez obowiązku” podpowiada rok przeglądanego roku + 1: sprzedaż w roku R kończy obowiązek
    od R+1, po wpisie decyzji za R. Dla `?rok=2026` pole podpowiada `value="2027"`. Strona wymaga zalogowania
    (`csrf_sesji`); bez niego klient dostaje przekierowanie bez treści."""
    strona = klient.get("/podatki-lokalne?rok=2026").text

    assert 'id="rok-koniec" name="rok" value="2027"' in strona


def test_strona_pokazuje_zapisane_ustanie_i_zasade_sprzedazy(klient, csrf_sesji, baza_ksiegowa):
    """Po zapisie ustania od 2027 strona pokazuje je w sekcji obowiązku wraz z tą samą zasadą co karta i okno.
    Strona czyta zapisane ustania i pokazuje je tym samym zdaniem co `stan` w CLI."""
    odp = _koniec(klient, csrf_sesji)
    assert odp.status_code == 200

    strona = klient.get("/podatki-lokalne?rok=2026").text

    assert "podatek od nieruchomości: obowiązek ustał od 2027 r." in strona
    assert "Zapis dotyczy sytuacji po sprzedaży ostatniego lokalu albo pojazdu tego rodzaju" in strona
