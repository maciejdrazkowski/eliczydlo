""": bez sesji strona oddaje wyłącznie logowanie; nagłówki bezpieczeństwa.

Test przechodzi po WSZYSTKICH trasach `app.routes` (lista składana przy
zbieraniu testów z `zloz_aplikacje`), więc nowa trasa nie ucieknie
sprawdzeniu: każda spoza jawnej listy publicznych musi bez sesji
odpowiedzieć 303 → `/logowanie`, a podmontowana aplikacja inna niż
`/static` czerwieni test od razu.

Ochrona ma dwie warstwy: straż całej aplikacji (`zaleznosci.straz_sesji`)
i `sesja_zalogowana` w trasach, które czytają sesję. Dlatego test sprawdza
osobno odpowiedź HTTP i samą listę wyjątków straży.

MUTACJA-DOWOD :
1. trasa `@router.get("/logowanie/dziennik")` bez sesji dopisana w
   `web/trasy/logowanie.py` (pod publicznym przedrostkiem) → czerwony
   `test_ac1_trasa_bez_sesji_przekierowuje_na_logowanie[GET /logowanie/dziennik]`
   (200 zamiast 303);
2. `app.mount("/eksport", StaticFiles)` w `web/aplikacja.py` →
   czerwony `[MOUNT /eksport]` (podmontowana aplikacja omija straże);
3. `or sciezka == "/"` w `web/zaleznosci.py::publiczna` → czerwony
   `test_straz_nie_przepuszcza_tras_chronionych[GET /]`.
Po cofnięciu każdej zielono, `git grep MUTACJA -- src/eliczydlo/web` pusty.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.routing import Mount

from eliczydlo.core.config import Konfiguracja
from eliczydlo.web.aplikacja import CSP, zloz_aplikacje
from eliczydlo.web.ustawienia import UstawieniaKont, UstawieniaWeb
from eliczydlo.web.zaleznosci import publiczna, straz_csrf, straz_sesji
from tests.web.pomocnicze import KLUCZ_SESJI, KLUCZ_TOTP, zaloguj

# Trasy dostępne bez sesji — wypisane jawnie, nie liczone z kodu.
PUBLICZNE = {
    ("GET", "/logowanie"),
    ("POST", "/logowanie"),
    ("GET", "/logowanie/drugi-skladnik"),
    ("POST", "/logowanie/drugi-skladnik"),
    ("POST", "/logowanie/passkey/opcje"),
    ("POST", "/logowanie/passkey"),
    ("GET", "/logowanie/link/{token}"),
    ("POST", "/logowanie/link/{token}"),
    ("GET", "/logowanie/rejestracja"),
    ("POST", "/logowanie/rejestracja/totp"),
    ("POST", "/logowanie/rejestracja/passkey/opcje"),
    ("POST", "/logowanie/rejestracja/passkey"),
    ("POST", "/logowanie/rejestracja/koniec"),
    ("GET", "/zdrowie"),
}
MONTOWANIA_PUBLICZNE = {"/static"}


def _trasy() -> list[tuple[str, str]]:
    ust = UstawieniaWeb(
        cfg=Konfiguracja(katalog_glowny=Path("."), dane_surowe={}),
        konta=UstawieniaKont(baza_kont=Path("web.db"), rp_id="testserver", origin="https://testserver"),
        klucz_totp=KLUCZ_TOTP,
        klucz_sesji=KLUCZ_SESJI,
    )
    pary = []
    # FastAPI 0.142 trzyma dołączone routery w `app.routes` leniwie
    # (`_IncludedRouter`); `iter_route_contexts` rozwija je do tras, które
    # naprawdę obsługują żądania.
    for kontekst in iter_route_contexts(zloz_aplikacje(ust).routes):
        trasa = kontekst.original_route
        if isinstance(trasa, APIRoute):
            pary.extend((metoda, str(kontekst.path)) for metoda in sorted(kontekst.methods or ()))
        elif isinstance(trasa, Mount):
            pary.append(("MOUNT", trasa.path))
        else:
            pary.append((type(trasa).__name__, str(getattr(trasa, "path", trasa))))
    return pary


TRASY = _trasy()


def _adres(sciezka: str) -> str:
    return re.sub(r"\{[^}]+\}", "x" * 24, sciezka)


def test_lista_publicznych_tras_jest_aktualna():
    """Każda trasa z listy publicznych istnieje (lista nie kłamie)."""
    assert PUBLICZNE <= set(TRASY), sorted(PUBLICZNE - set(TRASY))


@pytest.mark.parametrize(("metoda", "sciezka"), TRASY, ids=[f"{m} {s}" for m, s in TRASY])
def test_ac1_trasa_bez_sesji_przekierowuje_na_logowanie(klient, metoda, sciezka):
    if metoda == "MOUNT":
        assert sciezka in MONTOWANIA_PUBLICZNE, f"podmontowana aplikacja {sciezka} omija straże sesji"
        assert klient.get(f"{sciezka}/htmx.min.js").status_code == 200
        return
    assert metoda in {"GET", "POST"}, f"trasa {metoda} {sciezka}: nieznany rodzaj trasy"
    if (metoda, sciezka) in PUBLICZNE:
        return
    for ciastka in ({}, {"__Host-sesja": "podrobiony-token-sesji-0123456789"}):
        klient.cookies.clear()
        for nazwa, wartosc in ciastka.items():
            klient.cookies.set(nazwa, wartosc, domain="testserver")
        odp = klient.request(metoda, _adres(sciezka))
        assert odp.status_code == 303, (metoda, sciezka, odp.status_code, odp.text[:200])
        assert odp.headers["location"] == "/logowanie"


CHRONIONE = [(m, s) for m, s in TRASY if m != "MOUNT" and (m, s) not in PUBLICZNE]


@pytest.mark.parametrize(("metoda", "sciezka"), CHRONIONE, ids=[f"{m} {s}" for m, s in CHRONIONE])
def test_straz_nie_przepuszcza_tras_chronionych(metoda, sciezka):
    """Lista wyjątków straży (`publiczna`) zgadza się z jawną listą —
    niezależnie od tego, czy trasa sama woła `sesja_zalogowana`."""
    assert not publiczna(_adres(sciezka)), (metoda, sciezka)


def test_straze_sa_zaleznosciami_calej_aplikacji():
    ust = UstawieniaWeb(
        cfg=Konfiguracja(katalog_glowny=Path("."), dane_surowe={}),
        konta=UstawieniaKont(baza_kont=Path("web.db"), rp_id="testserver", origin="https://testserver"),
        klucz_totp=KLUCZ_TOTP,
        klucz_sesji=KLUCZ_SESJI,
    )
    zaleznosci = [d.dependency for d in zloz_aplikacje(ust).router.dependencies]
    assert zaleznosci[:2] == [straz_sesji, straz_csrf]


def test_csp_bez_unsafe_inline_na_kazdej_odpowiedzi(klient):
    for adres in ("/logowanie", "/zdrowie", "/static/styl.css", "/"):
        csp = klient.get(adres).headers["content-security-policy"]
        assert csp == CSP
        assert "default-src 'self'" in csp
        assert "unsafe-inline" not in csp and "unsafe-eval" not in csp


def test_naglowki_bezpieczenstwa_i_brak_cache(klient):
    odp = klient.get("/logowanie")
    assert odp.headers["x-content-type-options"] == "nosniff"
    assert odp.headers["x-frame-options"] == "DENY"
    assert odp.headers["referrer-policy"] == "same-origin"
    assert odp.headers["cache-control"] == "no-store"


def test_zdrowie_bez_sesji(klient):
    odp = klient.get("/zdrowie")
    assert odp.status_code == 200 and odp.text == "ok"


def test_brak_dokumentacji_api(klient):
    for adres in ("/docs", "/redoc", "/openapi.json"):
        assert klient.get(adres).status_code == 404


def test_zalogowany_widzi_pulpit(klient, konto, zegar):
    zaloguj(klient, zegar)
    odp = klient.get("/")
    assert odp.status_code == 200
    assert "Pulpit — rok 2026" in odp.text
