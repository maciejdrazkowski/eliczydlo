"""Ekran „JPK_KR_PD” na stronie: odmowy i skutki mutacji.

Każdy test mutacji sprawdza SKUTEK: wpis w `dziennik_zdarzen` albo brak pliku
za okres na dysku, a nie sam kod odpowiedzi. Odmowa to 409 i zero zmian.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import dziennik
from eliczydlo.core import pliki as core_pliki
from eliczydlo.jpk import kr_pd
from eliczydlo.ksiegi import osoba
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.test_jpk_kr_pd import _dane, _dodaj_dekrety_testowe, _xml
from tests.web.dane_ekranow import ROK, liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "tokenTestowyJpkKrPd01"
SPOLKA = pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
# Adres formularza może nieść `?okres=`, więc test przyjmuje adres z okresem i bez; cudzysłów zamyka dopasowanie.
_FORMULARZ_ZAKRESU = re.compile(r'action="/jpk-kr-pd/potwierdz-zakres\?okres=[0-9]{4}-[0-9]{2}"')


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


def _zapisz_plik_jpk(ustawienia, bajty: bytes) -> None:
    # Plik za okres leży tam, gdzie zapisuje go usługa: biezace/<rok>/jpk/JPK_KR_PD_<od>_<do>.xml.
    katalog = ustawienia.cfg.sciezka("biezace") / str(ROK) / "jpk"
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / f"JPK_KR_PD_{ROK}-01-01_{ROK}-12-31.xml").write_bytes(bajty)


def _pobierz(klient, csrf: str, okres_id: int):
    return klient.post(
        "/jpk-kr-pd/pobierz",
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
    assert _FORMULARZ_ZAKRESU.search(odp.text) is not None
    assert 'name="zakresy" value="zalacznik_3"' in odp.text
    # Etykieta mówi wprost, co się potwierdza, jak okno, a nie surowy kod zakresu.
    assert "Potwierdzam, że spółka NIE jest jednostką z Załącznika nr 3" in odp.text
    assert "<span>zalacznik_3</span>" not in odp.text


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
    # Spółka potwierdza zakres formularzem na stronie: najpierw strona musi go pokazać, dopiero potem wysyłka.
    strona = klient.get(f"/jpk-kr-pd?okres_id={okres_id}")
    assert _FORMULARZ_ZAKRESU.search(strona.text) is not None
    assert 'name="zakresy" value="zalacznik_3"' in strona.text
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


@SPOLKA
def test_pobranie_oddaje_plik_za_okres_bajt_w_bajt(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    # Plik idzie z dysku z `biezace/<rok>/jpk`, jak zapisała usługa; bajty bez zmian.
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=True)
    bajty = _xml(_dane())
    _zapisz_plik_jpk(ustawienia, bajty)
    odp = _pobierz(klient, csrf_sesji, okres_id)
    assert odp.status_code == 200
    assert odp.content == bajty
    assert odp.headers["content-disposition"].startswith("attachment")
    assert f"JPK_KR_PD_{ROK}-01-01_{ROK}-12-31.xml" in odp.headers["content-disposition"]


@SPOLKA
def test_pobranie_bez_pliku_odmawia_409_i_nic_nie_tworzy(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=True)
    odp = _pobierz(klient, csrf_sesji, okres_id)
    assert odp.status_code == 409
    assert "Najpierw wygeneruj go." in odp.text
    assert _pliki_kr_pd(ustawienia) == []


@SPOLKA
def test_podglad_na_stronie_pokazuje_rpd_z_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    # Ręcznie: K_1 = 123456 gr = 1234,56 zł; K_6 = -50000 gr = -500,00 zł. Zera zostają 0,00.
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=True)
    rpd = {"K_1": 123456, "K_2": 0, "K_3": 0, "K_4": 0, "K_5": 0, "K_6": -50000, "K_7": 0, "K_8": 0}
    _zapisz_plik_jpk(ustawienia, _xml(replace(_dane(), rpd_grosze=rpd)))
    odp = klient.get(f"/jpk-kr-pd?okres_id={okres_id}")
    assert odp.status_code == 200
    assert "<dt>RPD K_1</dt><dd>1234.56</dd>" in odp.text
    assert "<dt>RPD K_6</dt><dd>-500.00</dd>" in odp.text
    assert "<dt>RPD K_2</dt><dd>0.00</dd>" in odp.text


@pokrywa_mutacje("generuj_jpk_kr_pd")
@SPOLKA
def test_generuj_zapisuje_plik_a_nadpisanie_wymaga_zgody(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Okres z dekretami jak w testach usługi. Konta z obrotami (100, 400, 700) mają znaczniki JPK_KR_PD.
    okres_id = _okres(ustawienia, baza_ksiegowa, zamknij=False)
    kontekst = _kontekst(ustawienia)
    # Zamknięcie okresu przenosi wynik na 860, więc 860 wchodzi do ZOiS i musi mieć znacznik (generator odmawia
    # kont bez znacznika). Wartość testowa, jak w test_jpk_kr_pd.py, a nie domyślne mapowanie programu.
    for numer, znacznik in (("100", "BABIII1c1_SPKR"), ("400", "RPBVII"), ("700", "RPAI_RKAI_POZ"), ("860", "BPAVI")):
        uslugi_ksiegi.ustaw_znacznik_jpk_kr(baza_ksiegowa, kontekst=kontekst, numer=numer, znacznik=znacznik)
    _dodaj_dekrety_testowe(baza_ksiegowa, kontekst)
    uslugi_ksiegi.zamknij_okres(baza_ksiegowa, kontekst=kontekst, okres_id=okres_id)
    # Zera RPD i zakres potwierdza strona, tak jak właściciel przed generowaniem.
    assert _potwierdz(klient, csrf_sesji, okres_id, list(kr_pd.POLA_RPD)).status_code == 200
    assert _potwierdz_zakres(klient, csrf_sesji, okres_id, ["zalacznik_3"]).status_code == 200

    nazwa = f"JPK_KR_PD_{ROK}-01-01_{ROK}-12-31.xml"
    zapis = "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?"
    przed = liczba(baza_ksiegowa, zapis, "jpk.kr_pd.generuj")

    odp = _generuj(klient, csrf_sesji, okres_id)
    assert odp.status_code == 200
    assert f"Zapisano plik {nazwa}." in odp.text
    assert [p.name for p in _pliki_kr_pd(ustawienia)] == [nazwa]
    assert liczba(baza_ksiegowa, zapis, "jpk.kr_pd.generuj") == przed + 1
    # Wpisy generacji niosą skrót pliku; skrót pliku na dysku ma być jednym z nich.
    skroty = {
        json.loads(str(wpis["dane_po"]))["sha256"]
        for wpis in dziennik.wpisy_encji(baza_ksiegowa, encja="jpk_kr_pd", encja_id=okres_id)
    }
    assert hashlib.sha256(_pliki_kr_pd(ustawienia)[0].read_bytes()).hexdigest() in skroty

    # Drugie generowanie bez zgody na nadpisanie: odmowa, plik i wpisy bez zmian.
    odp = _generuj(klient, csrf_sesji, okres_id)
    assert odp.status_code == 409
    assert "już istnieje" in odp.text
    assert liczba(baza_ksiegowa, zapis, "jpk.kr_pd.generuj") == przed + 1
    assert liczba(baza_ksiegowa, zapis, "jpk.kr_pd.nadpisanie") == 0

    # Z zaznaczonym „Nadpisz” plik zostaje zastąpiony, a wpis idzie jako nadpisanie.
    odp = klient.post(
        "/jpk-kr-pd/generuj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": str(okres_id), "nadpisz": "1"},
    )
    assert odp.status_code == 200
    assert f"Zapisano plik {nazwa}." in odp.text
    assert liczba(baza_ksiegowa, zapis, "jpk.kr_pd.nadpisanie") == 1
    assert liczba(baza_ksiegowa, zapis, "jpk.kr_pd.generuj") == przed + 1
    assert [p.name for p in _pliki_kr_pd(ustawienia)] == [nazwa]


def _przygotuj_okres_do_generowania(klient, csrf: str, ustawienia, baza) -> int:
    """Zamknięty okres z dekretami, zera RPD i zakres potwierdzone na stronie, jak przed generowaniem."""
    okres_id = _okres(ustawienia, baza, zamknij=False)
    kontekst = _kontekst(ustawienia)
    for numer, znacznik in (("100", "BABIII1c1_SPKR"), ("400", "RPBVII"), ("700", "RPAI_RKAI_POZ"), ("860", "BPAVI")):
        uslugi_ksiegi.ustaw_znacznik_jpk_kr(baza, kontekst=kontekst, numer=numer, znacznik=znacznik)
    _dodaj_dekrety_testowe(baza, kontekst)
    uslugi_ksiegi.zamknij_okres(baza, kontekst=kontekst, okres_id=okres_id)
    assert _potwierdz(klient, csrf, okres_id, list(kr_pd.POLA_RPD)).status_code == 200
    assert _potwierdz_zakres(klient, csrf, okres_id, ["zalacznik_3"]).status_code == 200
    return okres_id


@SPOLKA
def test_nadpisanie_z_nieudanym_zapisem_pokazuje_przyczyne_a_nie_podglad(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Zapis przy nadpisaniu pada na pliku. Odmowa generowania ma mówić, że wpis jest, a plik nie został zapisany
    i jak go domknąć. Podgląd tego samego okresu odmawia z `jpk.plik_zalegly_zapis`, ale ta odmowa nie może zastąpić
    odmowy z generowania. Przed poprawką strona pokazywała „a potem pobierz plik ponownie” zamiast przyczyny zapisu."""
    okres_id = _przygotuj_okres_do_generowania(klient, csrf_sesji, ustawienia, baza_ksiegowa)
    assert _generuj(klient, csrf_sesji, okres_id).status_code == 200

    def padnij(_zrodlo, _cel):
        raise OSError("przerwano")

    monkeypatch.setattr(core_pliki.os, "replace", padnij)
    odp = klient.post(
        "/jpk-kr-pd/generuj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": str(okres_id), "nadpisz": "1"},
    )

    assert odp.status_code == 409
    assert "NIE został zapisany" in odp.text
    assert "Zamknij program, który może go blokować" in odp.text
    assert "Zapisz zaległe pliki" in odp.text
    assert "pobierz plik ponownie" not in odp.text
