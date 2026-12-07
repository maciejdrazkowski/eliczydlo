"""Ekran „Ryczałt" na stronie: formularze i ewidencja, dopisanie przychodu i
JPK_EWP(4). Mutacje dowodzą skutkiem (wiersz w bazie, dziennik, plik), nie kodem
odpowiedzi. Odmowa punktu poza wersją zostaje w bazie bez wpisu; token
jednorazowy nie dopisuje drugi raz."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika

TOKEN = "token-ryczalt-0123456789abcdef"


def _liczba(baza_ksiegowa, sql: str) -> int:
    return int(baza_ksiegowa.execute(sql).fetchone()[0])


def _przychod(klient, csrf: str, *, punkt: str = "1", kwota: str = "1000,00", token: str = TOKEN):
    return klient.post(
        "/ryczalt/przychod",
        data={
            "csrf": csrf,
            "token_operacji": token,
            "data": "2026-03-01",
            "kwota": kwota,
            "punkt": punkt,
            "dowod": "FV/2026/1",
        },
    )


def test_strona_pokazuje_formularze_ewidencje_i_punkty(klient, csrf_sesji):
    odp = klient.get("/ryczalt")
    assert odp.status_code == 200
    assert 'action="/ryczalt/przychod"' in odp.text
    assert 'action="/ryczalt/jpk-ewp"' in odp.text
    assert "pkt 4 (program tego punktu nie przyjmuje)" in odp.text
    assert "Ewidencja —" in odp.text


@pokrywa_mutacje("dodaj_przychod_ryczalt")
def test_post_przychodu_zapisuje_wiersz_ze_stawka_i_dziennik(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    odp = _przychod(klient, csrf_sesji)
    assert odp.status_code == 200
    assert "Zapisano przychód" in odp.text
    assert "(pkt 1, stawka 17 %)" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod WHERE punkt = '1' AND stawka_procent = '17'") == 1
    assert liczba_dziennika(ustawienia, "ryczalt_przychod_dodaj") == 1


def test_punkt_poza_wersja_odmawia_i_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    odp = _przychod(klient, csrf_sesji, punkt="4")
    assert odp.status_code == 200
    assert "Wpis nie został zapisany." in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod") == 0


def test_powtorne_wyslanie_tego_samego_tokenu_nie_dopisuje_drugi_raz(klient, csrf_sesji, baza_ksiegowa):
    _przychod(klient, csrf_sesji)
    _przychod(klient, csrf_sesji)
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod") == 1


@pokrywa_mutacje("zapisz_jpk_ewp")
def test_post_jpk_zapisuje_plik_i_dziennik(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    uslugi_ryczalt.dodaj_przychod(
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu="FV/2026/1",
        data_wpisu=date(2026, 3, 2),
    )
    odp = klient.post(
        "/ryczalt/jpk-ewp",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2026-01-01", "do": "2026-12-31"},
    )
    assert odp.status_code == 200
    assert "JPK_EWP(4) zapisany jako JPK_EWP_2026-01-01_2026-12-31.xml" in odp.text
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_EWP_2026-01-01_2026-12-31.xml"
    assert plik.is_file()
    assert liczba_dziennika(ustawienia, "ryczalt_jpk_ewp_zapisz") == 1


def test_jpk_okres_bez_wpisow_odmawia_bez_pliku(klient, csrf_sesji, ustawienia):
    odp = klient.post(
        "/ryczalt/jpk-ewp",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2026-01-01", "do": "2026-12-31"},
    )
    assert odp.status_code == 200
    assert "nie ma żadnego wpisu ewidencji" in odp.text
    assert liczba_dziennika(ustawienia, "ryczalt_jpk_ewp_zapisz") == 0
    assert not (ustawienia.cfg.sciezka("biezace") / "2026" / "jpk").exists()
