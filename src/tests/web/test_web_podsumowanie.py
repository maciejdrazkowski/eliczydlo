"""Ekran „Podsumowanie miesiąca" na stronie.

Strona niczego nie liczy: tekst przychodzi z tego samego adaptera co
okno (`pobierz_podsumowanie`), PDF idzie POST-em przez ten sam adapter
(`zapisz_podsumowanie_pdf`) i jest jednocześnie plikiem w dokumentach
bieżącego roku, a e-mail jest ZLECANY rodzajem `podsumowanie_email` do
kolejki workera (`uslugi.kolejka.zlec`), bo strona nie ma sieci —
dowodem zlecenia jest wiersz w `kolejka_zadan` i wpis
`kolejka_zlecono` w dzienniku zdarzeń, nie wysłany list.
"""

from __future__ import annotations

import json
import re
from datetime import date

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.web.dane_faktur import liczba, wiersze
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import (
    OKRES,
    PRODUKCJA_ZDANIE,
    TOKEN,
    kontekst,
    podmien_platnosci,
    pozycje_z_produkcji,
    tekst_strony,
    zasiej_przychod,
)

OKRES_PRZED_DZIALALNOSCIA = "2025-12"


def _post(klient, csrf: str, sciezka: str, token: str = TOKEN, **pola: str):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_podsumowanie_zgodne_z_adapterem(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Tor: ekran KPiR jest tylko dla jdg (spółka dostaje 404 od bramy
    toru, zanim cokolwiek policzy się), a treść strony to dokładnie te
    same akapity, które zwraca adapter okna."""
    odp = klient.get(f"/podsumowanie?okres={OKRES}")
    if forma_prawna == "sp_zoo":
        assert odp.status_code == 404
        return

    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    odp = klient.get(f"/podsumowanie?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)

    dane = polecenia.pobierz_podsumowanie(
        ustawienia.cfg,
        baza_ksiegowa,
        OKRES,
        kontekst=kontekst(),
        dzisiaj=ustawienia.zegar().date(),
    )
    # Miesiąc 2026-09 nie jest zamknięty, więc dane są wstępne. Dopisek w
    # podtytule sprawdzam wprost, a nie słowem „wstępne” w tekście, bo to słowo
    # stoi też w akapicie. Baner pokrywa resztę strony.
    assert dane.wstepne is True
    assert " — wstępne</p>" in odp.text
    # Baner strony to ten sam napis co w oknie (`DanePodsumowania.baner`).
    assert dane.baner in tekst
    for akapit in dane.tekst.split("\n\n"):
        assert akapit in tekst, akapit
    assert re.search(r'action="/podsumowanie/pdf(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/podsumowanie/email(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)


def test_formularz_pdf_to_zwykly_post_bez_htmx(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Odpowiedź PDF to załącznik (Content-Disposition). htmx nie pobiera plików, tylko wstawia treść
    odpowiedzi do celu, więc formularz „Zapisz PDF” nie może mieć `hx-post` ani `hx-target`."""
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    odp = klient.get(f"/podsumowanie?okres={OKRES}")
    assert odp.status_code == 200
    formularz = re.search(r'<form[^>]*action="/podsumowanie/pdf(?:\?okres=[0-9]{4}-[0-9]{2})"[^>]*>', odp.text)
    assert formularz is not None
    assert 'method="post"' in formularz.group(0)
    assert "hx-post" not in formularz.group(0)
    assert "hx-target" not in formularz.group(0)


def test_podsumowanie_przed_dzialalnoscia_to_odmowa_na_stronie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Odmowa domeny (2025-12 jest przed działalnością) to strona z treścią
    odmowy, nie 500 ani zgadywanie kwot."""
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    odp = klient.get(f"/podsumowanie?okres={OKRES_PRZED_DZIALALNOSCIA}")
    assert odp.status_code == 200
    assert "Nie udało się złożyć podsumowania" in tekst_strony(odp)


def test_zamkniety_miesiac_z_otwartym_wczesniejszym_ma_wstepny_podtytul(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Wrzesień zamknięty, a miesiące od początku działalności (1 stycznia)
    do sierpnia otwarte: kwoty narastająco są wstępne, więc podtytuł też, a
    zdanie o zamknięciu wymienia otwarte miesiące."""
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    uslugi_kpir.zamknij_miesiac_i_eksportuj(
        ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst()
    )
    odp = klient.get(f"/podsumowanie?okres={OKRES}")
    assert odp.status_code == 200
    assert " — wstępne</p>" in odp.text
    assert (
        "jeszcze otwarte wcześniejsze miesiące (2026-01, 2026-02, 2026-03, "
        "2026-04, 2026-05, 2026-06, 2026-07, 2026-08)." in tekst_strony(odp)
    )


# --- PDF -----------------------------------------------------------------


@pokrywa_mutacje("zapisz_podsumowanie_pdf")
def test_pdf_z_strony_to_ten_sam_plik_co_adapter_i_wpis_dziennika(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/podsumowanie/pdf", okres=OKRES)

    assert odp.status_code == 200
    sciezka = (
        ustawienia.cfg.sciezka("biezace")
        / "2026"
        / "podsumowania"
        / f"{OKRES}-podsumowanie.pdf"
    )
    assert sciezka.is_file()
    # Odpowiedź to bajty TEGO SAMEGO pliku, który trafił do dokumentów roku.
    assert odp.content == sciezka.read_bytes()
    assert odp.content.startswith(b"%PDF")
    assert liczba(
        ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'podsumowanie_pdf_zapisane'"
    ) == 1


def test_pdf_odmowa_domeny_to_409_bez_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    odp = _post(
        klient, csrf_sesji, "/podsumowanie/pdf", okres=OKRES_PRZED_DZIALALNOSCIA
    )
    assert odp.status_code == 409
    assert "Działalność nie istniała" in odp.text
    assert not (
        ustawienia.cfg.sciezka("biezace") / "2025" / "podsumowania"
    ).exists()


def test_pdf_zle_wejscie(klient, csrf_sesji):
    assert _post(klient, csrf_sesji, "/podsumowanie/pdf", okres="").status_code == 400
    assert _post(
        klient, csrf_sesji, "/podsumowanie/pdf", okres="sierpień"
    ).status_code == 400
    assert klient.get("/podsumowanie/pdf").status_code == 405


def test_pdf_bez_csrf_odmowa(klient, csrf_sesji):
    odp = klient.post(
        "/podsumowanie/pdf",
        data={"okres": OKRES, "token_operacji": TOKEN},
    )
    assert odp.status_code in (400, 403)


# --- e-mail przez kolejkę ------------------------------------------------


@pokrywa_mutacje("wyslij_podsumowanie_email")
def test_email_z_strony_to_wiersz_kolejki_podsumowanie_email_jeden_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "okres": OKRES,
        "odbiorcy": "wlasciciel@example.test, ksiegowa@example.test",
        "tresc": "Proszę o rzut oka.",
    }

    pierwszy = klient.post("/podsumowanie/email", data=dane)
    drugi = klient.post("/podsumowanie/email", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("podsumowanie_email", "oczekuje")]
    assert json.loads(zadania[0][2]) == {
        "okres": OKRES,
        "odbiorcy": ["wlasciciel@example.test", "ksiegowa@example.test"],
        "tresc": "Proszę o rzut oka.",
    }
    # zlecenie zostawia ślad w dzienniku zdarzeń, ale list wysyła dopiero worker
    assert liczba(
        ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_zlecono'"
    ) == 1
    assert liczba(
        ustawienia,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'podsumowanie_email_wyslane'",
    ) == 0


def test_email_rozdziela_odbiorcow_z_jednego_pola(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    odp = klient.post(
        "/podsumowanie/email",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres": OKRES,
            "odbiorcy": "a@example.test, b@example.test;;c@example.test",
            "tresc": "",
        },
    )
    assert odp.status_code == 200, odp.text
    (parametry,) = wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")
    assert json.loads(parametry[0])["odbiorcy"] == [
        "a@example.test",
        "b@example.test",
        "c@example.test",
    ]


def test_email_bez_odbiorcow_to_400_bez_zadania(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    for puste in ("", "   ", ", ; ,"):
        odp = _post(
            klient, csrf_sesji, "/podsumowanie/email", okres=OKRES, odbiorcy=puste
        )
        assert odp.status_code == 400, (puste, odp.text)
        assert "odbiorcę" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_email_zly_okres_to_400_bez_zadania(klient, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/podsumowanie/email",
        okres="sierpień",
        odbiorcy="wlasciciel@example.test",
    )
    assert odp.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


# --- wiersz sum ----------------------------------------------------------


def test_strona_pokazuje_wiersz_sum_z_produkcji(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    """Strona bierze wiersz sum z tej samej usługi co okno i CLI: przypadek z
    produkcji (`pozycje_z_produkcji`) ma na stronie te same trzy liczby. Firma
    jest czynna w VAT, więc pozycja VAT z produkcji wchodzi do sum."""
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa)
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
        adres_urzedu="ul. Testowa 1",
    )
    podmien_platnosci(monkeypatch, pozycje_z_produkcji())

    odp = klient.get(f"/podsumowanie?okres={OKRES}")

    assert odp.status_code == 200
    assert PRODUKCJA_ZDANIE in tekst_strony(odp)
