"""E2E strony na `api-test.ksef.mf.gov.pl`: kreator faktury -> kolejka ->
worker -> KSeF-test (marker `ksef_test`, POMIJANY w zwykłym biegu).

Uruchomienie (na serwerze, z prawdziwym config.toml i sekretami KSeF
środowiska TEST): `pytest -m ksef_test tests/web/test_web_ksef_test.py -v -s`.
Lokalnie ten plik jest tylko zbierany (`--collect-only`), nie uruchamiany.

Dowodzi kontraktu po stronie wysyłki: faktura FA(3) zbudowana z napisów
formularza przechodzi walidację XSD, wraca z numerem KSeF, jest wierszem w
`faktura_sprzedazy` i zostawia wpisy w `dziennik_zdarzen` oraz wpis KPiR.

Bezpiecznik: test NIGDY nie wysyła na produkcję. Przed zleceniem sprawdza, że
strona pokazuje środowisko TEST (potwierdzenie `WYSLIJ TEST <NIP>`), a worker
dostaje config z środowiskiem testowym; przy czymkolwiek innym test pada
zanim cokolwiek trafi do kolejki.

Konfiguracja: strona działa na piaskownicy (`conftest`), ale WORKER dostaje
config złożony z piaskownicy i prawdziwych sekcji `firma`, `ksef`, `sekrety`
repozytorium (NIP sprzedawcy i dane uwierzytelnienia muszą być prawdziwe, a
baza i katalogi zostają w `tmp_path`). Gniazda: ten plik nadpisuje autouse
`_zablokuj_gniazda` z `conftest` (marker `ksef_test` zwalnia też blokadę
httpx z `tests/conftest.py`).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.kpir import model as kpir_model
from eliczydlo.worker import petla
from tests.stare_fikstury import REPO_ROOT, XSD_DIR, wstaw_rachunek_wlasny_domyslny
from tests.web.dane_faktur import TOKEN, liczba, wiersz
from tests.web.narzedzia_html import tekst_widoczny

pytestmark = pytest.mark.ksef_test

NIP_NABYWCY = "1111111111"


@pytest.fixture(autouse=True)
def _zablokuj_gniazda() -> None:
    """Nadpisuje blokadę gniazd z `tests/web/conftest.py` (test rozmawia z siecią)."""
    return None


def _cfg_workera(cfg_strony: Konfiguracja) -> Konfiguracja:
    prawdziwy = core_config.wczytaj(katalog_glowny=REPO_ROOT)
    dane = dict(cfg_strony.dane_surowe)
    for sekcja in ("firma", "ksef", "sekrety"):
        dane[sekcja] = prawdziwy.dane_surowe[sekcja]
    dane["sciezki"] = {**cfg_strony.dane_surowe["sciezki"], "xsd": str(XSD_DIR)}
    return Konfiguracja(katalog_glowny=cfg_strony.katalog_glowny, dane_surowe=dane)


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_faktura_z_kreatora_przechodzi_xsd_i_wraca_z_numerem_ksef_test(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    kpir_model.zapisz_remanent_poczatkowy(
        baza_ksiegowa, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    wstaw_rachunek_wlasny_domyslny(baza_ksiegowa)
    dane = {
        "csrf": csrf_sesji,
        "rok": "2026",
        "nabywca_nip": NIP_NABYWCY,
        "termin": "2026-10-15",
        "nabywca_nazwa": "Gmina Testowa WWW E2E",
        "nabywca_adres_l1": "ul. Urzędowa 5",
        "nabywca_adres_l2": "00-002 Testowo",
        "miejsce_wystawienia": "Warszawa",
        "data_wystawienia": "2026-10-01",
        "data_sprzedazy": "2026-10-01",
        "tryb_vat": "zwolniony_113",
        "tryb": "online",
        "usluga_budowlana": "nie",
        "waluta": "PLN",
        "nabywca_kod_kraju": "PL",
        "nabywca_rodzaj_id": "nip",
        "jst": "nie",
        "gv": "nie",
        "sprzedawca_adres_l1": "ul. Testowa WWW E2E 1",
        "sprzedawca_adres_l2": "00-001 Warszawa",
        "poz_nazwa": ["Usługa testowa WWW E2E"],
        "poz_ilosc": ["1"],
        "poz_jm": ["szt"],
        "poz_cena_netto": ["100,00"],
        "poz_stawka_vat": ["zw"],
        "poz_zalacznik_15": ["nie"],
    }
    podsumowanie = klient.post("/faktury-sprzedaz/nowa/podsumowanie", data=dane)
    assert podsumowanie.status_code == 200, podsumowanie.text
    fraza = re.search(r"WYSLIJ (TEST|PROD) \d+", podsumowanie.text)
    assert fraza is not None
    if fraza.group(1) != "TEST":
        pytest.fail("Strona pokazuje środowisko inne niż TEST — test E2E nie wysyła na produkcję.")

    odp = klient.post(
        "/faktury-sprzedaz/nowa/wystaw",
        data={**dane, "token_operacji": TOKEN, "potwierdzenie": fraza.group(0)},
    )
    assert odp.status_code == 200, odp.text

    cfg_workera = _cfg_workera(ustawienia.cfg)
    assert cfg_workera.dane_surowe["ksef"]["srodowiska"]["test"]["base_url"].startswith("https://api-test.ksef.mf.gov.pl")
    zadanie = petla.obsluz_jedno(cfg_workera, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie

    numer, status, nr_ksef, sciezka_xml = wiersz(
        ustawienia, "SELECT numer, status, nr_ksef, sciezka_xml FROM faktura_sprzedazy"
    )
    assert status == "przyjeta" and nr_ksef, (numer, status, nr_ksef)
    walidacja = WalidatorXSD(XSD_DIR / "schemat_FA(3)_v1-0E.xsd").waliduj(cfg_workera.katalog_glowny / sciezka_xml)
    assert walidacja.ok, walidacja.bledy
    # R196#1: remanent początkowy też jest wierszem kpir_wpis, więc samo liczenie wierszy nie dowodzi
    # wpisu z faktury. Sprawdzamy wpis tej faktury: przychód 100,00 zł (1 x 100,00, zwolnienie).
    faktura_id = wiersz(ustawienia, "SELECT id FROM faktura_sprzedazy")[0]
    wpis = wiersz(
        ustawienia,
        "SELECT zrodlo_typ, zrodlo_id, kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'",
    )
    assert wpis[:2] == ("faktura_sprzedazy", faktura_id), wpis
    assert Decimal(str(wpis[2])) == Decimal("100.00")
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja LIKE 'faktura_%'") >= 1

    token = odp.text.split("/zadania/")[1].split('"')[0]
    assert f"numer KSeF: {nr_ksef}" in tekst_widoczny(klient.get(f"/zadania/{token}").text)
