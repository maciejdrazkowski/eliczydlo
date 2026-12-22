"""Ekran „JPK_KR_PD” na stronie: odmowy i skutki mutacji.

Każdy test mutacji sprawdza SKUTEK: wpis w `dziennik_zdarzen` albo brak pliku
za okres na dysku, a nie sam kod odpowiedzi. Odmowa to 409 i zero zmian.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.web.dane_ekranow import ROK, liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "tokenTestowyJpkKrPd01"
SPOLKA = pytest.mark.parametrize("forma_prawna", ["sp_zoo"])


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")


def _okres(ustawienia, conn, *, zamknij: bool) -> int:
    kontekst = _kontekst(ustawienia)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=str(ROK), data_od=date(ROK, 1, 1), data_do=date(ROK, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(ROK, 1, 1))
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(ROK, 1, 1),
        uchwala_data=date(ROK - 1, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    if zamknij:
        uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    return okres_id


def _pliki_kr_pd(ustawienia) -> list[Path]:
    katalog = ustawienia.cfg.sciezka("biezace")
    return list(katalog.rglob("JPK_KR_PD_*.xml")) if katalog.exists() else []


def _generuj(klient, csrf: str, okres_id: int):
    return klient.post(
        "/jpk-kr-pd/generuj",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres_id": str(okres_id)},
    )


def _potwierdz(klient, csrf: str, okres_id: int, pola: list[str]):
    return klient.post(
        "/jpk-kr-pd/potwierdz-zera",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres_id": str(okres_id), "pola": pola},
    )


def _potwierdz_zakres(klient, csrf: str, okres_id: int, zakresy: list[str]):
    return klient.post(
        "/jpk-kr-pd/potwierdz-zakres",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres_id": str(okres_id), "zakresy": zakresy},
    )


@SPOLKA
def test_strona_ma_formularz_potwierdzenia_zakresu(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    # Bez tego formularza spółka pracująca przez stronę nie ma jak potwierdzić zakresu,
    # a generator odmawia bez niego. Test szuka formularza w wyrenderowanym HTML.
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=True)
    odp = klient.get(f"/jpk-kr-pd?okres_id={okres_id}")
    assert odp.status_code == 200
    assert 'action="/jpk-kr-pd/potwierdz-zakres"' in odp.text
    assert 'name="zakresy" value="zalacznik_3"' in odp.text


def test_jdg_nie_ma_ekranu_jpk_kr_pd(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    assert klient.get("/jpk-kr-pd").status_code == 404


@pokrywa_mutacje("generuj_jpk_kr_pd")
@SPOLKA
def test_generuj_przy_otwartym_okresie_odmawia_bez_zapisu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=False)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", "jpk.kr_pd.generuj")
    odp = _generuj(klient, csrf_sesji, okres_id)
    assert odp.status_code == 409
    # Odmowa ma być ta z okresu otwartego (`_sprawdz_okres`), a nie np. brak siedziby.
    assert "JPK_KR_PD generuje się wyłącznie z zamkniętego okresu" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", "jpk.kr_pd.generuj") == przed
    assert _pliki_kr_pd(ustawienia) == []


@pokrywa_mutacje("potwierdz_zakres_jpk_kr_pd")
@SPOLKA
def test_potwierdzenie_zakresu_zostawia_wpis_w_dzienniku(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=True)
    zapytanie = "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ? AND encja = ? AND encja_id = ?"
    przed = liczba(baza_ksiegowa, zapytanie, "jpk.kr_pd.potwierdz_zakres", "jpk_kr_pd_zakres", okres_id)
    odp = _potwierdz_zakres(klient, csrf_sesji, okres_id, ["zalacznik_3"])
    assert odp.status_code == 200
    assert "Potwierdzono zakres w dzienniku: zalacznik_3." in odp.text
    assert liczba(baza_ksiegowa, zapytanie, "jpk.kr_pd.potwierdz_zakres", "jpk_kr_pd_zakres", okres_id) == przed + 1


@pokrywa_mutacje("potwierdz_zakres_jpk_kr_pd")
@SPOLKA
def test_nieznany_zakres_na_stronie_odmawia_bez_wpisu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=True)
    zapytanie = "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ? AND encja = ? AND encja_id = ?"
    przed = liczba(baza_ksiegowa, zapytanie, "jpk.kr_pd.potwierdz_zakres", "jpk_kr_pd_zakres", okres_id)
    odp = _potwierdz_zakres(klient, csrf_sesji, okres_id, ["wymyslony"])
    assert odp.status_code == 409
    assert liczba(baza_ksiegowa, zapytanie, "jpk.kr_pd.potwierdz_zakres", "jpk_kr_pd_zakres", okres_id) == przed


@pokrywa_mutacje("potwierdz_zera_jpk_kr_pd")
@SPOLKA
def test_potwierdzenie_zera_zostawia_wpis_w_dzienniku(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=True)
    zapytanie = "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ? AND encja = ? AND encja_id = ?"
    przed = liczba(baza_ksiegowa, zapytanie, "jpk.kr_pd.potwierdz_zera", "jpk_kr_pd_zera", okres_id)
    odp = _potwierdz(klient, csrf_sesji, okres_id, ["K_1"])
    assert odp.status_code == 200
    assert "Potwierdzono zera w dzienniku: K_1." in odp.text
    assert liczba(baza_ksiegowa, zapytanie, "jpk.kr_pd.potwierdz_zera", "jpk_kr_pd_zera", okres_id) == przed + 1


@SPOLKA
def test_potwierdzenie_nieznanego_pola_to_409_i_zero_zapisow(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=True)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", "jpk.kr_pd.potwierdz_zera")
    odp = _potwierdz(klient, csrf_sesji, okres_id, ["K_9"])
    assert odp.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", "jpk.kr_pd.potwierdz_zera") == przed


@SPOLKA
def test_zly_token_albo_brak_okresu_to_400(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=True)
    assert klient.post(
        "/jpk-kr-pd/generuj", data={"csrf": csrf_sesji, "token_operacji": "krotki", "okres_id": str(okres_id)}
    ).status_code == 400
    assert klient.post(
        "/jpk-kr-pd/generuj", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": ""}
    ).status_code == 400
