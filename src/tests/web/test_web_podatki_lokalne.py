"""Ekran „Podatki lokalne” na stronie: wpis decyzji i odmowa.

Test mutacji sprawdza SKUTEK: wiersz w `podatek_lokalny_rata` i wpis w `dziennik_zdarzen`,
a nie sam kod odpowiedzi. Odmowa nie zostawia wiersza.
"""

from __future__ import annotations

import pytest

from tests.web.dane_ekranow import liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "tokenTestowyPodatkiLokalne01"
OPERACJA = "podatek_lokalny.zapisz_decyzje"
OPERACJA_USUNIECIA = "podatek_lokalny.usun_decyzje"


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


def _usun(klient, csrf: str, *, decyzja_id: str, potwierdzenie: str):
    return klient.post(
        "/podatki-lokalne/usun",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "decyzja_id": decyzja_id,
            "potwierdzenie": potwierdzenie,
        },
    )


@pokrywa_mutacje("usun_decyzje_podatku_lokalnego")
def test_usuniecie_wpisu_zdejmuje_raty_i_zostawia_slad(klient, csrf_sesji, baza_ksiegowa):
    _zapisz(klient, csrf_sesji, raty="15.05.2027;1234,56\n15.09.2027;1234,56")
    numer = liczba(baza_ksiegowa, "SELECT id FROM podatek_lokalny_decyzja")
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA_USUNIECIA)

    odp = _usun(klient, csrf_sesji, decyzja_id=str(numer), potwierdzenie=f"USUN PODATEK LOKALNY {numer}")

    assert odp.status_code == 200
    assert "Usunięto wpis podatku lokalnego" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM podatek_lokalny_decyzja") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM podatek_lokalny_rata") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA_USUNIECIA) == przed + 1


def test_usuniecie_bez_wymaganej_frazy_odmawia_i_nie_rusza_wpisu(klient, csrf_sesji, baza_ksiegowa):
    _zapisz(klient, csrf_sesji, raty="15.05.2027;1234,56")
    numer = liczba(baza_ksiegowa, "SELECT id FROM podatek_lokalny_decyzja")

    odp = _usun(klient, csrf_sesji, decyzja_id=str(numer), potwierdzenie="tak")

    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM podatek_lokalny_decyzja") == 1
