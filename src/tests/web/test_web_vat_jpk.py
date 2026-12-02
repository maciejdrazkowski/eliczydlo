"""Ekran „VAT i JPK” i dialogi JPK na stronie.

Dowody: rejestry, sumy P_37..P_62 i uzgodnienie = wynik tych samych funkcji
`polecenia.*`; pliki JPK_V7M / JPK_PKPiR / JPK_ST oddawane przez stronę są
bajt w bajt tym, co robi ten sam adapter (zegar wytworzenia zamrożony, bo
`DataWytworzeniaJPK` jest w pliku), a walidację XSD robi generator — odmowa
(brak remanentów) to 409, nie plik. Firma nie jest dziś czynnym podatnikiem
VAT: strona mówi to wprost, nie ma formularza wysyłki i żaden test nie
wysyła niczego.

MUTACJA-DOWOD: w `web/trasy/vat_jpk.py::generuj_v7m` zamiana
`napis` na stały okres → czerwony `test_v7m_z_strony_to_bajty_adaptera`; w
`_plik_albo_blad` pominięty `except` → czerwony
`test_pkpir_bez_remanentow_to_409_a_nie_plik`; `dostepny(TOR_KPIR)` zdjęte z
`generuj_pkpir` → czerwony test spółki. Po cofnięciu zielono.
"""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path

import pytest

from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web.srodowisko_ksef import srodowisko_domyslne
from tests.web.dane_ekranow import ROK, liczba, rok_gotowy_do_zamkniecia
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "token-jpk-0123456789abcdef"
OKRES = "2026-09"
WYTWORZENIE = datetime(2026, 10, 1, 12, 0, 0)


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")


@pytest.fixture
def zamrozone_wytworzenie(monkeypatch):
    """`DataWytworzeniaJPK` z zegara modułu — zamrożona, żeby dwa pliki dały się porównać bajtami."""

    class _Zegar(datetime):
        @classmethod
        def now(cls, tz=None):
            return WYTWORZENIE

    for modul in ("v7m", "pkpir", "st"):
        monkeypatch.setattr(f"eliczydlo.jpk.{modul}.datetime", _Zegar)


def _dane(csrf, **reszta):
    return {"csrf": csrf, "token_operacji": TOKEN, **reszta}


def test_widok_okresu_zgadza_sie_z_adapterem_a_wysylka_nie_dotyczy(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    status = polecenia.pobierz_status_vat_biezacy(ustawienia.cfg, baza_ksiegowa, kontekst=_kontekst(ustawienia))
    assert status == "niezarejestrowany"
    odp = klient.get(f"/vat-jpk?okres={OKRES}")
    assert odp.status_code == 200
    assert "NIE jest zarejestrowana jako czynny podatnik VAT" in odp.text
    dane = polecenia.pobierz_dane_okresu_jpk(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=_kontekst(ustawienia))
    assert (len(dane.sprzedaz), len(dane.zakup)) == (0, 0)
    assert "Brak wpisów w rejestrze sprzedaży." in odp.text and "Brak wpisów w rejestrze zakupów." in odp.text
    assert "P_51 (do zapłaty)" in odp.text
    # Wprost „nie dotyczy”, bez formularza i bez przycisku wysyłki.
    assert "Wysyłka JPK_V7M nie dotyczy tej firmy" in odp.text
    assert "/vat-jpk/wyslij" not in odp.text
    assert "WYSLIJ JPK" not in odp.text


def test_uzgodnienie_to_raport_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    raport = polecenia.uzgodnij_kpir_jpk(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=_kontekst(ustawienia))
    odp = klient.get(f"/vat-jpk?okres={OKRES}&uzgodnij=1")
    assert odp.status_code == 200
    assert "Uzgodnienie KPIR" in odp.text
    pierwsza_linia = raport.tekst_raportu().splitlines()[0]
    assert html.escape(pierwsza_linia.strip()) in odp.text


@pytest.mark.parametrize("zly", ["2026-13", "2026", "wrzesien", "2026-9", "1999-01"])
def test_zly_okres_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa, zly):
    csrf = zaloguj(klient, zegar)
    assert klient.get(f"/vat-jpk?okres={zly}").status_code == 400
    assert klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=zly)).status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja") == 0


@pokrywa_mutacje("generuj_jpk_v7m")
def test_v7m_z_strony_to_bajty_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja")
    odp = klient.post("/vat-jpk/generuj-v7m", data=_dane(csrf, okres=OKRES))
    assert odp.status_code == 200, odp.text[:300]
    assert odp.headers["content-disposition"].startswith("attachment")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja") == przed + 1
    bezposrednio = polecenia.generuj_jpk_v7m(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=_kontekst(ustawienia))
    assert odp.content == Path(bezposrednio.sciezka_xml).read_bytes()
    assert b"2026-10-01" in odp.content  # zamrożona data wytworzenia
    WalidatorXSD(ustawienia.cfg.sciezka("xsd") / "JPK_V7M(3)_schemat.xsd").waliduj_lub_wyjatek(odp.content)
    # Ponowne generowanie to UPSERT jednego wiersza okresu, nie drugi wiersz.
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM jpk_v7m_deklaracja") == przed + 1


@pokrywa_mutacje("generuj_jpk_st")
def test_st_z_strony_to_bajty_adaptera_i_wpis_w_dzienniku(klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_st'")
    odp = klient.post("/vat-jpk/generuj-st", data=_dane(csrf, rok=str(ROK)))
    assert odp.status_code == 200, odp.text[:300]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_st'") == przed + 1
    bezposrednio = polecenia.generuj_jpk_st(ustawienia.cfg, baza_ksiegowa, ROK, kontekst=_kontekst(ustawienia))
    assert odp.content == Path(bezposrednio.sciezka_xml).read_bytes()
    assert b"JPK_ST" in odp.content


@pokrywa_mutacje("generuj_jpk_pkpir")
def test_pkpir_z_strony_to_bajty_adaptera(klient, konto, zegar, ustawienia, baza_ksiegowa, zamrozone_wytworzenie):
    rok_gotowy_do_zamkniecia(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_pkpir'")
    odp = klient.post("/vat-jpk/generuj-pkpir", data=_dane(csrf, rok=str(ROK)))
    assert odp.status_code == 200, odp.text[:300]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_pkpir'") == przed + 1
    bezposrednio = polecenia.generuj_jpk_pkpir(ustawienia.cfg, baza_ksiegowa, ROK, kontekst=_kontekst(ustawienia))
    assert odp.content == Path(bezposrednio.sciezka_xml).read_bytes()
    WalidatorXSD(ustawienia.cfg.sciezka("xsd") / "JPK_PKPiR(3).xsd").waliduj_lub_wyjatek(odp.content)


def test_pkpir_bez_remanentow_to_409_a_nie_plik(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post("/vat-jpk/generuj-pkpir", data=_dane(csrf, rok=str(ROK)))
    assert odp.status_code == 409
    # Odmowa jako zdanie po polsku, bez nazwy wyjątku na ekranie.
    assert "Rok nie jest jeszcze kompletny" in odp.text
    assert "RokNiekompletnyError" not in odp.text
    assert "attachment" not in odp.headers.get("content-disposition", "")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_pkpir'") == 0


def test_generowanie_wymaga_csrf_i_tokenu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-st", data={"token_operacji": TOKEN, "rok": str(ROK)}).status_code == 403
    odp = klient.post("/vat-jpk/generuj-st", data={"csrf": csrf, "token_operacji": "", "rok": str(ROK)})
    assert odp.status_code in (400, 409, 422)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_st'") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_pkpir_nie_dotyczy_spolki(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    assert klient.post("/vat-jpk/generuj-pkpir", data=_dane(csrf, rok=str(ROK))).status_code == 404
    strona = klient.get("/vat-jpk")
    assert strona.status_code == 200
    assert "/vat-jpk/generuj-pkpir" not in strona.text


@pytest.fixture
def firma_czynna(monkeypatch):
    """Status VAT „czynny” (zdarzenie spoza ekranu: decyzja VAT-R). Podstawiamy tylko odczyt statusu."""
    monkeypatch.setattr(polecenia, "pobierz_status_vat_biezacy", lambda *a, **k: "czynny")


def _zadania(conn):
    return conn.execute("SELECT rodzaj, parametry, stan FROM kolejka_zadan").fetchall()


def test_wysylka_nie_dotyczy_firmy_niebedacej_czynnym_podatnikiem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-jpk/wyslij", data=_dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK {OKRES}", tryb="token_eus")
    )
    assert odp.status_code == 409
    assert "nie dotyczy tej firmy" in odp.text
    assert _zadania(baza_ksiegowa) == []  # nic nie zlecono, nic nie wyszło


@pokrywa_mutacje("wyslij_jpk_v7m")
def test_wysylka_czynnego_to_wiersz_w_kolejce_ze_srodowiskiem_z_sesji(klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna):
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/vat-jpk?okres={OKRES}")
    assert f"WYSLIJ JPK {OKRES}" in strona.text and "/vat-jpk/wyslij" in strona.text
    dane = _dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK {OKRES}", tryb="dane_autoryzujace")
    odp = klient.post("/vat-jpk/wyslij", data=dane)
    assert odp.status_code == 200, odp.text[:300]
    (wiersz,) = _zadania(baza_ksiegowa)
    assert wiersz[0] == "jpk_wyslij_v7m"
    parametry = json.loads(wiersz[1])
    assert parametry["okres"] == OKRES and parametry["tryb_autoryzacji"] == "dane_autoryzujace"
    assert parametry["srodowisko"] == srodowisko_domyslne(ustawienia.cfg)
    #: ten sam token = to samo zadanie, bez drugiego wiersza.
    klient.post("/vat-jpk/wyslij", data=dane)
    assert len(_zadania(baza_ksiegowa)) == 1
    # Ten sam token z innym okresem: konflikt, nie nowe zadanie.
    inny = klient.post("/vat-jpk/wyslij", data={**dane, "okres": "2026-08", "potwierdzenie": "WYSLIJ JPK 2026-08"})
    assert inny.status_code == 409
    assert len(_zadania(baza_ksiegowa)) == 1


@pytest.mark.parametrize(
    "zle",
    [{"potwierdzenie": ""}, {"potwierdzenie": "wyslij jpk 2026-09"}, {"potwierdzenie": "WYSLIJ JPK 2026-08"}, {"tryb": "inny"}, {"okres": "2026-13"}],
)
def test_wysylka_zle_dane_to_400_bez_zadania(klient, konto, zegar, ustawienia, baza_ksiegowa, firma_czynna, zle):
    csrf = zaloguj(klient, zegar)
    dane = _dane(csrf, okres=OKRES, potwierdzenie=f"WYSLIJ JPK {OKRES}", tryb="token_eus")
    assert klient.post("/vat-jpk/wyslij", data={**dane, **zle}).status_code == 400
    assert _zadania(baza_ksiegowa) == []
