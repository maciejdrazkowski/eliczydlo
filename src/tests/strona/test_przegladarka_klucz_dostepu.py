"""Klucz dostępu (WebAuthn) na stronie logowania, sprawdzony w prawdziwym Chromium.

Rejestracja i logowanie idą przez wirtualny uwierzytelniacz (DevTools `WebAuthn`), więc skrypt `passkey.js`
przechodzi pełną ceremonię: kodowanie base64url, oba kroki i odpowiedź serwera. Biegną wskazanym zmienną
`CHROMIUM`. Bez niej pomijają się z powodem.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

import eliczydlo.strona as strona
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import Rama
from tests.strona.przegladarka import Przegladarka, Serwer

STATYCZNE = Path(strona.__file__).parent / "statyczne"
CHROMIUM = os.environ.get("CHROMIUM", "")

pytestmark = pytest.mark.skipif(
    not CHROMIUM or not Path(CHROMIUM).exists(),
    reason="brak Chromium w zmiennej CHROMIUM; te punkty biegną w jobie z przeglądarką",
)

RAMA = Rama(
    firma="Firma testowa",
    adres_firm="/firmy",
    okres="Styczeń 2027",
    adres_okresow="/okres?miesiac=2027-01",
    znajdz="/znajdz",
)

JSON = (("Content-Type", "application/json"),)
HTML = (("Content-Type", "text/html; charset=utf-8"),)

# Wyzwania i identyfikator użytkownika w base64url bez dopełnienia, jak wysyła je serwer
WYZWANIE_REJESTRACJI = base64.urlsafe_b64encode(b"0123456789abcdef").rstrip(b"=").decode("ascii")
WYZWANIE_LOGOWANIA = base64.urlsafe_b64encode(b"fedcba9876543210").rstrip(b"=").decode("ascii")
ID_UZYTKOWNIKA = base64.urlsafe_b64encode(b"uzytkownik-1").rstrip(b"=").decode("ascii")

# Wirtualny klucz z możliwością zapisu i weryfikacji, który potwierdza obecność bez udziału człowieka
UWIERZYTELNIACZ = {
    "protocol": "ctap2",
    "transport": "internal",
    "hasResidentKey": True,
    "hasUserVerification": True,
    "isUserVerified": True,
    "automaticPresenceSimulation": True,
}

STRONA_REJESTRACJI = (
    '{% from "skladniki.html" import przycisk_passkey with context %}'
    '{{ przycisk_passkey("Dodaj klucz dostępu", "rejestracja", "/opcje-rejestracji", "/weryfikuj-rejestracji") }}'
    '<script src="/statyczne/passkey.js"></script>'
)

STRONA_LOGOWANIA = (
    '{% from "skladniki.html" import przycisk_passkey with context %}'
    '{{ przycisk_passkey("Zaloguj kluczem", "logowanie", "/opcje-logowania", "/weryfikuj-logowania") }}'
    '<script src="/statyczne/passkey.js"></script>'
)

MIERZ_PRZYCISK = "(() => { const b = document.querySelector('[data-passkey]'); return [getComputedStyle(b).display, b.offsetParent !== null]; })()"


@pytest.fixture
def serwer(tmp_path: Path) -> Iterator[Serwer]:
    katalog = tmp_path / "www"
    katalog.mkdir()
    (katalog / "statyczne").symlink_to(STATYCZNE)
    srv = Serwer(katalog)
    yield srv
    srv.zamknij()


@pytest.fixture
def przegladarka(tmp_path: Path) -> Iterator[Przegladarka]:
    profil = tmp_path / "profil"
    profil.mkdir()
    przegl = Przegladarka(CHROMIUM, profil)
    yield przegl
    przegl.zamknij()


def _renderuj(tresc: str, **kontekst: Any) -> str:
    szablon = (
        '{% extends "baza.html" %}'
        "{% block tresc %}" + tresc + "{% endblock %}"
        "{% block panel %}{% endblock %}"
        "{% block pasek %}{% endblock %}"
    )
    return zbuduj_srodowisko(lambda: "token-testowy").from_string(szablon).render(rama=RAMA, **kontekst)


def _localhost(adres: str) -> str:
    # Klucz dostępu nie przyjmuje adresu IP jako identyfikatora serwisu, więc strona idzie z nazwy localhost
    return adres.replace("127.0.0.1", "localhost", 1)


def _b64u_dekoduj(tekst: str) -> bytes:
    return base64.urlsafe_b64decode(tekst + "=" * (-len(tekst) % 4))


def _opcje_rejestracji() -> str:
    return json.dumps(
        {
            "challenge": WYZWANIE_REJESTRACJI,
            "rp": {"name": "Program testowy", "id": "localhost"},
            "user": {"id": ID_UZYTKOWNIKA, "name": "ala", "displayName": "Ala"},
            "pubKeyCredParams": [{"type": "public-key", "alg": -7}],
            "authenticatorSelection": {"userVerification": "preferred"},
            "timeout": 20000,
        }
    )


def _opcje_logowania(id_klucza: str) -> str:
    return json.dumps(
        {
            "challenge": WYZWANIE_LOGOWANIA,
            "allowCredentials": [{"type": "public-key", "id": id_klucza}],
            "userVerification": "preferred",
            "timeout": 20000,
        }
    )


def _wyslana_odpowiedz(serwer: Serwer, sciezka: str) -> dict[str, Any]:
    wysylki = [z for z in serwer.zapytania if z.sciezka == sciezka]
    assert len(wysylki) == 1
    return json.loads(parse_qs(wysylki[0].cialo)["odpowiedz"][0])


def _zarejestruj(przegladarka: Przegladarka, serwer: Serwer) -> dict[str, Any]:
    serwer.odpowiedz("/opcje-rejestracji", 200, _opcje_rejestracji(), naglowki=JSON)
    serwer.odpowiedz("/weryfikuj-rejestracji", 200, json.dumps({"przekieruj": "/zarejestrowano"}), naglowki=JSON)
    serwer.odpowiedz("/zarejestrowano", 200, "<p>Klucz dodany.</p>", naglowki=HTML)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.strona("WebAuthn.enable", {"enableUI": False})
    przegladarka.strona("WebAuthn.addVirtualAuthenticator", {"options": UWIERZYTELNIACZ})
    przegladarka.idz(_localhost(serwer.strona("rejestracja.html", _renderuj(STRONA_REJESTRACJI))))
    przegladarka.js("document.querySelector('[data-passkey]').click()")
    przegladarka.czekaj_js("location.pathname === '/zarejestrowano'")
    return _wyslana_odpowiedz(serwer, "/weryfikuj-rejestracji")


def test_rejestracja_kluczem_przez_wirtualny_uwierzytelniacz(przegladarka: Przegladarka, serwer: Serwer) -> None:
    odpowiedz = _zarejestruj(przegladarka, serwer)
    assert odpowiedz["type"] == "public-key"
    assert odpowiedz["id"] == odpowiedz["rawId"]
    dane = json.loads(_b64u_dekoduj(odpowiedz["response"]["clientDataJSON"]))
    assert dane["type"] == "webauthn.create"
    assert dane["challenge"] == WYZWANIE_REJESTRACJI
    assert odpowiedz["response"]["attestationObject"]


def test_logowanie_kluczem_uzywa_zarejestrowanego_klucza(przegladarka: Przegladarka, serwer: Serwer) -> None:
    rejestracja = _zarejestruj(przegladarka, serwer)
    serwer.odpowiedz("/opcje-logowania", 200, _opcje_logowania(rejestracja["rawId"]), naglowki=JSON)
    serwer.odpowiedz("/weryfikuj-logowania", 200, json.dumps({"przekieruj": "/zalogowano"}), naglowki=JSON)
    serwer.odpowiedz("/zalogowano", 200, "<p>Zalogowano.</p>", naglowki=HTML)
    przegladarka.idz(_localhost(serwer.strona("logowanie-klucz.html", _renderuj(STRONA_LOGOWANIA))))
    przegladarka.js("document.querySelector('[data-passkey]').click()")
    przegladarka.czekaj_js("location.pathname === '/zalogowano'")
    odpowiedz = _wyslana_odpowiedz(serwer, "/weryfikuj-logowania")
    assert odpowiedz["id"] == rejestracja["rawId"]
    dane = json.loads(_b64u_dekoduj(odpowiedz["response"]["clientDataJSON"]))
    assert dane["type"] == "webauthn.get"
    assert dane["challenge"] == WYZWANIE_LOGOWANIA
    assert odpowiedz["response"]["authenticatorData"]
    assert odpowiedz["response"]["signature"]


def test_odpowiedz_bez_adresu_dalej_to_blad_a_nie_sukces(przegladarka: Przegladarka, serwer: Serwer) -> None:
    serwer.odpowiedz("/opcje-rejestracji", 200, _opcje_rejestracji(), naglowki=JSON)
    serwer.odpowiedz("/weryfikuj-rejestracji", 200, json.dumps({}), naglowki=JSON)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.strona("WebAuthn.enable", {"enableUI": False})
    przegladarka.strona("WebAuthn.addVirtualAuthenticator", {"options": UWIERZYTELNIACZ})
    przegladarka.idz(_localhost(serwer.strona("rejestracja.html", _renderuj(STRONA_REJESTRACJI))))
    przegladarka.js("document.querySelector('[data-passkey]').click()")
    przegladarka.czekaj_js("document.getElementById('passkey-komunikat').textContent.startsWith('Nie udało się')")
    assert przegladarka.js("document.getElementById('passkey-komunikat').textContent") == (
        "Nie udało się: odpowiedź bez adresu dalej"
    )
    assert przegladarka.js("location.pathname") == "/rejestracja.html"
    assert przegladarka.js("document.querySelector('[data-passkey]').disabled") is False


def test_przycisk_klucza_bez_obslugi_jest_niewidoczny_a_z_obsluga_widoczny(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    # Kontrola najpierw: z kluczami dostępu przycisk ma być widoczny, więc jego ukrycie niżej coś dowodzi
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("rejestracja.html", _renderuj(STRONA_REJESTRACJI)))
    widoczny = przegladarka.js(MIERZ_PRZYCISK)
    assert widoczny[0] != "none"
    assert widoczny[1] is True

    przegladarka.dodaj_skrypt_przed_strona("delete window.PublicKeyCredential;")
    przegladarka.idz(serwer.adres("/rejestracja.html"))
    assert przegladarka.js(MIERZ_PRZYCISK) == ["none", False]
