"""Droga logowania przez HTTP: link, hasło, drugi składnik (TOTP albo klucz dostępu), koniec rejestracji
i logowanie, a przy każdym etapie odmowy: zużyty link, brak wyzwania, zły kod, koniec bez składnika,
hasło 401, 403, 423 i 429, ślad w dzienniku także bez adresu klienta.

Dane są fikcyjne. Klucze trafiają do katalogu poświadczeń z testu, a baza kont do katalogu tymczasowego.
Zegar testu stoi, więc drugie logowanie TOTP dostaje późniejszą aplikację na tej samej bazie.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NoReturn

import pyotp
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import sciezka_nowej, sciezka_starej
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.logowanie import haslo as hasla
from eliczydlo.strona.logowanie import konto as konto_logowania
from eliczydlo.strona.logowanie import kody, rejestracja, sesje, totp
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.strona.test_logowanie_passkey import Autentykator

T0 = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
HOST = "eliczydlo.example"
ORIGIN = f"https://{HOST}"
LOGIN = "jan.kowalski"
HASLO = "Fikcyjne-haslo-2027"
ZLE_HASLO = "Fikcyjne-zle-haslo-2027"
KLUCZ_TOTP = bytes(range(32))
KLUCZ_SESJI = bytes(range(32, 64))
CSRF = "c" * 32
NAGLOWKI = {"X-Real-IP": "192.0.2.10"}
ADRES_KODOW = "/logowanie/rejestracja/kody/plik"
CONFIG = f'[strona]\nbaza_kont = "web.db"\norigin = "{ORIGIN}"\nrp_id = "{HOST}"\n'


def _baza(tmp_path: Path) -> Path:
    return tmp_path / "web.db"


def _aplikacja(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, teraz: datetime = T0) -> FastAPI:
    poswiadczenia = tmp_path / "poswiadczenia"
    poswiadczenia.mkdir(exist_ok=True)
    (poswiadczenia / "totp_klucz").write_text(KLUCZ_TOTP.hex(), encoding="ascii")
    (poswiadczenia / "sesja_klucz").write_text(KLUCZ_SESJI.hex(), encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(poswiadczenia))
    cfg = tmp_path / "config.toml"
    cfg.write_text(CONFIG, encoding="utf-8")
    ust = UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=tmp_path / "podmioty.toml",
        config=cfg,
        origin=ORIGIN,
        stan=None,
        zegar=Zegar(staly=teraz),
    )
    sr = Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=Zegar(staly=teraz),
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: "0123456789abcdef0123456789abcdef",
        katalog_danych=tmp_path,
        baza=lambda config: sciezka_nowej(sciezka_starej(config)),
    )
    return utworz(ust, sr, ekrany=())


def _klient(app: FastAPI) -> TestClient:
    return TestClient(app, base_url=ORIGIN, follow_redirects=False)


def _csrf(klient: TestClient) -> str:
    return klient.cookies["__Host-csrf"]


def _start(klient: TestClient) -> str:
    """Otwiera formularz logowania i zwraca token CSRF z ciasteczka."""
    klient.get("/logowanie")
    return _csrf(klient)


def _haslo(klient: TestClient, csrf: str) -> None:
    odp = klient.post("/logowanie", data={"csrf": csrf, "login": LOGIN, "haslo": HASLO}, headers=NAGLOWKI)
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie/drugi-skladnik"


def _konto_z_linkiem(tmp_path: Path) -> tuple[int, str]:
    """Konto bez drugiego składnika i jednorazowy link rejestracji, tak jak po `strona konto-zaloz`."""
    conn = konta.otworz(_baza(tmp_path))
    try:
        link = konto_logowania.zaloz(conn, LOGIN, HASLO, teraz=T0)
        konto = konta.konto_po_loginie(conn, LOGIN)
        assert konto is not None
        return konto.id, link.token
    finally:
        conn.close()


def _konto_z_totp(tmp_path: Path, sekret: str) -> int:
    conn = konta.otworz(_baza(tmp_path))
    try:
        konto_id = konta.zaloz_konto(conn, LOGIN, hasla.skrot(HASLO), teraz=T0)
        konta.dodaj_drugi_skladnik(conn, konto_id, "totp", totp.zaszyfruj(KLUCZ_TOTP, konto_id, sekret), teraz=T0)
        return konto_id
    finally:
        conn.close()


def _sesja(tmp_path: Path, konto_id: int, stan: str, wygasa: timedelta) -> str:
    conn = konta.otworz(_baza(tmp_path))
    try:
        return sesje.zaloz(
            conn,
            KLUCZ_SESJI,
            konto_id=konto_id,
            stan=stan,
            entity_id="",
            csrf=CSRF,
            teraz=T0,
            wygasa=T0 + wygasa,
        )
    finally:
        conn.close()


def _liczba_sesji(tmp_path: Path) -> int:
    conn = konta.otworz(_baza(tmp_path))
    try:
        wiersz = conn.execute("SELECT COUNT(*) FROM sesja").fetchone()
        return int(wiersz[0])
    finally:
        conn.close()


def _ostatni_wpis(tmp_path: Path) -> tuple[str, ...]:
    """Ostatni wpis dziennika jako login, adres, klucz adresu, etap, wynik i powód."""
    conn = konta.otworz(_baza(tmp_path))
    try:
        wiersz = conn.execute(
            "SELECT login, adres, klucz_adresu, etap, wynik, powod FROM dziennik_logowan ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    assert wiersz is not None
    return tuple(str(kolumna) for kolumna in wiersz)


def _dane_sesji_przegladarki(tmp_path: Path, klient: TestClient) -> dict[str, object]:
    token = klient.cookies.get(sesje.CIASTKO_SESJI)
    assert token is not None
    conn = konta.otworz(_baza(tmp_path))
    try:
        return dict(konta.dane_sesji(conn, sesje.skrot_tokenu(KLUCZ_SESJI, token)))
    finally:
        conn.close()


def _sesja_przegladarki(tmp_path: Path, klient: TestClient) -> konta.Sesja | None:
    token = klient.cookies.get(sesje.CIASTKO_SESJI)
    assert token is not None
    conn = konta.otworz(_baza(tmp_path))
    try:
        return konta.sesja_po_skrocie(conn, sesje.skrot_tokenu(KLUCZ_SESJI, token))
    finally:
        conn.close()


def _sekret_rejestracji(tmp_path: Path, klient: TestClient, konto_id: int) -> str:
    """Sekret TOTP czekający w sesji rejestracji, zanim składnik się zapisze."""
    oczekujacy = _dane_sesji_przegladarki(tmp_path, klient)["totp"]
    assert isinstance(oczekujacy, dict)
    return totp.odszyfruj(KLUCZ_TOTP, konto_id, oczekujacy)


def _kody_w_sesji(tmp_path: Path, klient: TestClient) -> list[str]:
    """Kody zapasowe czekające w sesji na pierwsze pokazanie."""
    wartosc = _dane_sesji_przegladarki(tmp_path, klient)["kody"]
    assert isinstance(wartosc, list)
    return [str(kod) for kod in wartosc]


def _przejdz_do_rejestracji(klient: TestClient, token: str) -> None:
    """Link i hasło z adresem klienta: od tej chwili sesja rejestracji drugiego składnika."""
    klient.get(f"/logowanie/link/{token}")
    odp = klient.post(
        f"/logowanie/link/{token}", data={"csrf": _csrf(klient), "login": LOGIN, "haslo": HASLO}, headers=NAGLOWKI
    )
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie/rejestracja"


def _ustaw_wyzwanie(tmp_path: Path, klient: TestClient, wyzwanie: str) -> None:
    """Zapisuje wyzwanie passkey w sesji etapu, tak jak `opcje_passkey` dla klucza, który da się odczytać."""
    token = klient.cookies.get(sesje.CIASTKO_SESJI)
    assert token is not None
    conn = konta.otworz(_baza(tmp_path))
    try:
        konta.zmien_dane_sesji(conn, sesje.skrot_tokenu(KLUCZ_SESJI, token), {"wyzwanie": wyzwanie})
    finally:
        conn.close()


def _rejestruj_klucz(klient: TestClient, autentykator: Autentykator) -> None:
    csrf = _csrf(klient)
    odp = klient.post("/logowanie/rejestracja/passkey/opcje", data={"csrf": csrf})
    assert odp.status_code == 200
    odp = klient.post(
        "/logowanie/rejestracja/passkey",
        data={"csrf": csrf, "odpowiedz": json.dumps(autentykator.rejestracja(odp.json()["challenge"]))},
    )
    assert odp.status_code == 200
    assert odp.json() == {"przekieruj": "/logowanie/rejestracja"}


# --- droga ------------------------------------------------------------------------


def test_droga_link_haslo_totp_koniec_i_logowanie_kodem_z_aplikacji(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    konto_id, token = _konto_z_linkiem(tmp_path)
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    _przejdz_do_rejestracji(klient, token)

    klient.get("/logowanie/rejestracja")
    sekret = _sekret_rejestracji(tmp_path, klient, konto_id)
    dobry = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    zly = "000000" if dobry != "000000" else "111111"
    odp = klient.post("/logowanie/rejestracja/totp", data={"csrf": _csrf(klient), "kod": zly})
    assert odp.status_code == 422
    assert "Zły kod z aplikacji." in odp.text

    odp = klient.post("/logowanie/rejestracja/totp", data={"csrf": _csrf(klient), "kod": dobry})
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie/rejestracja"

    wygenerowane = _kody_w_sesji(tmp_path, klient)
    assert len(wygenerowane) == kody.LICZBA_KODOW
    odp = klient.get("/logowanie/rejestracja")
    assert all(kod in odp.text for kod in wygenerowane)
    odp = klient.post(ADRES_KODOW, data={"csrf": _csrf(klient), "kod": wygenerowane})
    assert odp.status_code == 200
    assert odp.headers["content-disposition"] == 'attachment; filename="kody-zapasowe.txt"'
    assert all(kod in odp.text for kod in wygenerowane)

    odp = klient.post("/logowanie/rejestracja/koniec", data={"csrf": _csrf(klient)})
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie"
    assert klient.cookies.get(sesje.CIASTKO_SESJI) is None
    assert _liczba_sesji(tmp_path) == 0

    # Kod TOTP z tej samej chwili już nie przejdzie, więc logowanie idzie w następnym kroku czasu
    pozniej = T0 + timedelta(seconds=30)
    klient_pozniej = _klient(_aplikacja(tmp_path, monkeypatch, pozniej))
    csrf = _start(klient_pozniej)
    _haslo(klient_pozniej, csrf)
    kod = pyotp.TOTP(sekret).at(int(pozniej.timestamp()))
    odp = klient_pozniej.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": kod}, headers=NAGLOWKI)
    assert odp.status_code == 303
    assert odp.headers["location"] == "/firmy"
    sesja = _sesja_przegladarki(tmp_path, klient_pozniej)
    assert sesja is not None
    assert sesja.stan == "zalogowana"
    assert _ostatni_wpis(tmp_path)[3:] == ("drugi_skladnik", "sukces", "totp")


def test_droga_link_haslo_klucz_dostepu_koniec_i_logowanie_kluczem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    konto_id, token = _konto_z_linkiem(tmp_path)
    app = _aplikacja(tmp_path, monkeypatch)
    klient = _klient(app)
    autentykator = Autentykator()
    _przejdz_do_rejestracji(klient, token)
    _rejestruj_klucz(klient, autentykator)

    odp = klient.post("/logowanie/rejestracja/koniec", data={"csrf": _csrf(klient)})
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie"
    assert klient.cookies.get(sesje.CIASTKO_SESJI) is None
    assert _liczba_sesji(tmp_path) == 0
    conn = konta.otworz(_baza(tmp_path))
    try:
        assert [skladnik.rodzaj for skladnik in konta.drugie_skladniki(conn, konto_id)] == ["webauthn"]
    finally:
        conn.close()

    klient_logowania = _klient(app)
    csrf = _start(klient_logowania)
    _haslo(klient_logowania, csrf)
    odp = klient_logowania.post("/logowanie/passkey/opcje", data={"csrf": csrf}, headers=NAGLOWKI)
    assert odp.status_code == 200
    podpis = autentykator.logowanie(odp.json()["challenge"])
    odp = klient_logowania.post(
        "/logowanie/passkey", data={"csrf": csrf, "odpowiedz": json.dumps(podpis)}, headers=NAGLOWKI
    )
    assert odp.status_code == 200
    assert odp.json() == {"przekieruj": "/firmy"}
    sesja = _sesja_przegladarki(tmp_path, klient_logowania)
    assert sesja is not None
    assert sesja.stan == "zalogowana"
    assert _ostatni_wpis(tmp_path)[3:] == ("drugi_skladnik", "sukces", "passkey")


# --- odmowy rejestracji -----------------------------------------------------------


def test_zuzyty_link_nie_otwiera_rejestracji_drugi_raz(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, token = _konto_z_linkiem(tmp_path)
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    _przejdz_do_rejestracji(klient, token)

    odp = klient.post(
        f"/logowanie/link/{token}", data={"csrf": _csrf(klient), "login": LOGIN, "haslo": HASLO}, headers=NAGLOWKI
    )
    assert odp.status_code == 404
    assert "Link nieważny" in odp.text
    assert _ostatni_wpis(tmp_path)[3:] == ("rejestracja", "odmowa", "link_niewazny")


def test_koniec_rejestracji_bez_skladnika_daje_409_i_zostawia_sesje(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _konto_z_linkiem(tmp_path)
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    _przejdz_do_rejestracji(klient, token)

    odp = klient.post("/logowanie/rejestracja/koniec", data={"csrf": _csrf(klient)})
    assert odp.status_code == 409
    assert "Najpierw dodaj aplikację albo klucz." in odp.text
    assert _liczba_sesji(tmp_path) == 1


def test_rejestracja_passkey_bez_opcji_daje_brak_wyzwania(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, token = _konto_z_linkiem(tmp_path)
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    _przejdz_do_rejestracji(klient, token)

    odp = klient.post("/logowanie/rejestracja/passkey", data={"csrf": _csrf(klient), "odpowiedz": "{}"})
    assert odp.status_code == 400
    assert odp.json() == {"blad": "Najpierw pobierz opcje passkey."}


def test_odmowa_sesji_w_zapisie_passkey_ma_swoj_status_a_nie_400(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _konto_z_linkiem(tmp_path)
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    _przejdz_do_rejestracji(klient, token)
    csrf = _csrf(klient)
    odp = klient.post("/logowanie/rejestracja/passkey/opcje", data={"csrf": csrf})
    assert odp.status_code == 200

    def wygasla(*_args: object, **_kwargs: object) -> None:
        raise Odmowa(
            kod="strona.sesja_wygasla",
            komunikat="Sesja wygasła. Nic nie zapisano.",
            co_dalej="Zaloguj się w nowej karcie i wyślij formularz jeszcze raz.",
        )

    monkeypatch.setattr(rejestracja, "dodaj_passkey", wygasla)
    odp = klient.post("/logowanie/rejestracja/passkey", data={"csrf": csrf, "odpowiedz": "{}"})
    assert odp.status_code == 401
    assert odp.json() == {"blad": "Sesja wygasła. Nic nie zapisano."}


# --- odmowy logowania -------------------------------------------------------------


def test_zle_haslo_daje_401_i_nie_zaklada_sesji(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _konto_z_totp(tmp_path, pyotp.random_base32())
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    odp = klient.post("/logowanie", data={"csrf": csrf, "login": LOGIN, "haslo": ZLE_HASLO}, headers=NAGLOWKI)
    assert odp.status_code == 401
    assert "Zły login albo hasło." in odp.text
    assert klient.cookies.get(sesje.CIASTKO_SESJI) is None
    assert _ostatni_wpis(tmp_path)[3:] == ("haslo", "odmowa", "zle_haslo")


def test_samo_haslo_nie_loguje_konta_bez_drugiego_skladnika(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _konto_z_linkiem(tmp_path)
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    odp = klient.post("/logowanie", data={"csrf": csrf, "login": LOGIN, "haslo": HASLO}, headers=NAGLOWKI)
    assert odp.status_code == 403
    assert "Konto nie ma drugiego składnika." in odp.text
    assert klient.cookies.get(sesje.CIASTKO_SESJI) is None
    assert _liczba_sesji(tmp_path) == 0


def test_zablokowane_konto_z_dobrym_haslem_daje_423(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    konto_id = _konto_z_totp(tmp_path, pyotp.random_base32())
    conn = konta.otworz(_baza(tmp_path))
    try:
        konta.ustaw_blokade(conn, konto_id, zablokowane_do=chwila_utc(T0 + timedelta(minutes=15)), bledy=5)
    finally:
        conn.close()
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    odp = klient.post("/logowanie", data={"csrf": csrf, "login": LOGIN, "haslo": HASLO}, headers=NAGLOWKI)
    assert odp.status_code == 423
    assert "Konto jest zablokowane po błędnych drugich składnikach." in odp.text
    assert "eliczydlo strona konto-odblokuj LOGIN --config PLIK" in odp.text
    assert klient.cookies.get(sesje.CIASTKO_SESJI) is None


def test_po_trzech_zlych_hasel_adres_czeka_429(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _konto_z_totp(tmp_path, pyotp.random_base32())
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    odpowiedzi = [
        klient.post("/logowanie", data={"csrf": csrf, "login": LOGIN, "haslo": ZLE_HASLO}, headers=NAGLOWKI)
        for _ in range(4)
    ]
    assert [odp.status_code for odp in odpowiedzi] == [401, 401, 401, 429]
    assert "Za dużo błędnych haseł z tego adresu." in odpowiedzi[-1].text


def test_wyzwanie_passkey_przy_logowaniu_jest_jednorazowe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, token = _konto_z_linkiem(tmp_path)
    app = _aplikacja(tmp_path, monkeypatch)
    autentykator = Autentykator()
    klient = _klient(app)
    _przejdz_do_rejestracji(klient, token)
    _rejestruj_klucz(klient, autentykator)
    odp = klient.post("/logowanie/rejestracja/koniec", data={"csrf": _csrf(klient)})
    assert odp.status_code == 303

    klient_logowania = _klient(app)
    csrf = _start(klient_logowania)
    _haslo(klient_logowania, csrf)
    odp = klient_logowania.post("/logowanie/passkey/opcje", data={"csrf": csrf}, headers=NAGLOWKI)
    assert odp.status_code == 200
    zly_origin = autentykator.logowanie(odp.json()["challenge"], origin="https://zly.example")
    odp = klient_logowania.post(
        "/logowanie/passkey", data={"csrf": csrf, "odpowiedz": json.dumps(zly_origin)}, headers=NAGLOWKI
    )
    assert odp.status_code == 401
    # Wyzwanie zużywa pierwsza próba, także nieudana: ten sam podpis bez nowych opcji nie przechodzi
    odp = klient_logowania.post(
        "/logowanie/passkey", data={"csrf": csrf, "odpowiedz": json.dumps(zly_origin)}, headers=NAGLOWKI
    )
    assert odp.status_code == 400
    assert odp.json() == {"blad": "Najpierw pobierz opcje passkey."}


def test_logowanie_passkey_bez_opcji_daje_brak_wyzwania(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _konto_z_totp(tmp_path, pyotp.random_base32())
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    _haslo(klient, csrf)
    odp = klient.post("/logowanie/passkey", data={"csrf": csrf, "odpowiedz": "{}"}, headers=NAGLOWKI)
    assert odp.status_code == 400
    assert odp.json() == {"blad": "Najpierw pobierz opcje passkey."}


def test_uszkodzony_klucz_passkey_daje_blad_bez_zlej_proby_a_kod_z_aplikacji_dziala(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    sekret = pyotp.random_base32()
    konto_id = _konto_z_totp(tmp_path, sekret)
    conn = konta.otworz(_baza(tmp_path))
    try:
        # Klucz, którego nie da się odczytać jako klucza publicznego: zapis z błędem w programie albo w bazie
        konta.dodaj_drugi_skladnik(
            conn, konto_id, "webauthn", {"id": "AAAA", "klucz": "nie-klucz-publiczny", "licznik": 0}, teraz=T0
        )
    finally:
        conn.close()
    blad = "Klucz passkey zapisany w programie jest uszkodzony. Zaloguj się kodem z aplikacji albo kodem zapasowym."
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    _haslo(klient, csrf)

    odp = klient.post("/logowanie/passkey/opcje", data={"csrf": csrf}, headers=NAGLOWKI)
    assert odp.status_code == 409
    assert odp.json() == {"blad": blad}

    # Nawet z wyzwaniem w sesji weryfikacja nie rusza licznika prób: zły zapis to nie zła próba osoby
    _ustaw_wyzwanie(tmp_path, klient, "wyzwanie-testowe")
    odp = klient.post("/logowanie/passkey", data={"csrf": csrf, "odpowiedz": "{}"}, headers=NAGLOWKI)
    assert odp.status_code == 409
    assert odp.json() == {"blad": blad}
    assert "ma zły zapis" in caplog.text
    zapisy = [r for r in caplog.records if "ma zły zapis" in r.getMessage()]
    assert zapisy
    assert all(r.exc_info is not None for r in zapisy)
    conn = konta.otworz(_baza(tmp_path))
    try:
        konto = konta.konto_po_id(conn, konto_id)
    finally:
        conn.close()
    assert konto is not None
    assert konto.bledy_drugiego == 0
    assert konto.zablokowane_do is None

    # Kod z aplikacji nadal loguje, bo sesja etapu drugiego składnika stoi
    kod = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": kod}, headers=NAGLOWKI)
    assert odp.status_code == 303
    assert odp.headers["location"] == "/firmy"


def test_blad_bazy_przy_passkey_nie_udaje_uszkodzonego_klucza(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    _konto_z_totp(tmp_path, pyotp.random_base32())
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    _haslo(klient, csrf)

    def baza_zajeta(*_args: object, **_kwargs: object) -> NoReturn:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(konta, "drugie_skladniki", baza_zajeta)
    # Błąd bazy nie jest zapisem klucza: wyjątek trafia do ogólnej obsługi programu, bez komunikatu o uszkodzonym kluczu
    odp = klient.post("/logowanie/passkey/opcje", data={"csrf": csrf}, headers=NAGLOWKI)
    assert odp.status_code == 500
    assert "Błąd programu." in odp.text
    assert "Klucz passkey" not in odp.text
    assert "Błąd w trasie strony" in caplog.text
    assert "sqlite3.OperationalError" in caplog.text
    assert "ma zły zapis" not in caplog.text
    assert "Klucz passkey" not in caplog.text


def test_zly_kod_z_aplikacji_przy_logowaniu_daje_401_z_liczba_prob(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sekret = pyotp.random_base32()
    _konto_z_totp(tmp_path, sekret)
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    _haslo(klient, csrf)
    dobry = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    zly = "000000" if dobry != "000000" else "111111"
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": zly}, headers=NAGLOWKI)
    assert odp.status_code == 401
    assert "Do blokady konta zostało prób: 4." in odp.text
    assert _ostatni_wpis(tmp_path)[3:] == ("drugi_skladnik", "odmowa", "zle_drugi_skladnik")


# --- ślad w dzienniku bez adresu klienta -----------------------------------------


def test_brak_adresu_przy_hasle_zapisuje_etap_haslo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _konto_z_totp(tmp_path, pyotp.random_base32())
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    odp = klient.post("/logowanie", data={"csrf": csrf, "login": LOGIN, "haslo": HASLO})
    assert odp.status_code == 400
    assert _ostatni_wpis(tmp_path) == (LOGIN, "", "", "haslo", "odmowa", "brak_adresu_klienta")


def test_brak_adresu_przy_linku_zapisuje_etap_rejestracja(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, token = _konto_z_linkiem(tmp_path)
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    klient.get(f"/logowanie/link/{token}")
    odp = klient.post(f"/logowanie/link/{token}", data={"csrf": _csrf(klient), "login": LOGIN, "haslo": HASLO})
    assert odp.status_code == 400
    assert _ostatni_wpis(tmp_path) == (LOGIN, "", "", "rejestracja", "odmowa", "brak_adresu_klienta")


def test_brak_adresu_przy_drugim_skladniku_zapisuje_etap_drugi_skladnik(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _konto_z_totp(tmp_path, pyotp.random_base32())
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    csrf = _start(klient)
    _haslo(klient, csrf)
    oczekiwany = (LOGIN, "", "", "drugi_skladnik", "odmowa", "brak_adresu_klienta")

    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": "123456"})
    assert odp.status_code == 400
    assert _ostatni_wpis(tmp_path) == oczekiwany

    odp = klient.post("/logowanie/passkey", data={"csrf": csrf, "odpowiedz": "{}"})
    assert odp.status_code == 400
    assert odp.json()["blad"] == "Brak adresu klienta (X-Real-IP). Strona przyjmuje logowanie wyłącznie przez Caddy."
    assert _ostatni_wpis(tmp_path) == oczekiwany


def test_rejestracja_totp_nie_wymaga_adresu_klienta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    konto_id, token = _konto_z_linkiem(tmp_path)
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    _przejdz_do_rejestracji(klient, token)
    klient.get("/logowanie/rejestracja")
    sekret = _sekret_rejestracji(tmp_path, klient, konto_id)
    dobry = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    zly = "000000" if dobry != "000000" else "111111"

    odp = klient.post("/logowanie/rejestracja/totp", data={"csrf": _csrf(klient), "kod": zly})
    assert odp.status_code == 422
    assert "Zły kod z aplikacji." in odp.text
    # Bez adresu nic nie trafia do dziennika: ostatni wpis to użycie linku z adresem
    assert _ostatni_wpis(tmp_path)[3:] == ("rejestracja", "sukces", "link_uzyty")


def test_wylogowanie_zapisuje_etap_wylogowanie_z_adresem_i_bez(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    konto_id = _konto_z_totp(tmp_path, pyotp.random_base32())
    app = _aplikacja(tmp_path, monkeypatch)

    klient = _klient(app)
    token = _sesja(tmp_path, konto_id, "zalogowana", timedelta(hours=12))
    klient.cookies.set(sesje.CIASTKO_SESJI, token, domain=HOST)
    odp = klient.post("/wyloguj", data={"csrf": CSRF}, headers=NAGLOWKI)
    assert odp.status_code == 303
    assert _ostatni_wpis(tmp_path) == (LOGIN, "192.0.2.10", "192.0.2.10", "wylogowanie", "sukces", "wylogowanie")

    klient = _klient(app)
    token = _sesja(tmp_path, konto_id, "zalogowana", timedelta(hours=12))
    klient.cookies.set(sesje.CIASTKO_SESJI, token, domain=HOST)
    odp = klient.post("/wyloguj", data={"csrf": CSRF})
    assert odp.status_code == 303
    assert _ostatni_wpis(tmp_path) == (LOGIN, "", "", "wylogowanie", "sukces", "wylogowanie")


# --- kody zapasowe ----------------------------------------------------------------


def test_kody_z_uszkodzonym_polem_daja_odmowe_bez_pliku(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    konto_id = _konto_z_totp(tmp_path, pyotp.random_base32())
    klient = _klient(_aplikacja(tmp_path, monkeypatch))
    token = _sesja(tmp_path, konto_id, "rejestracja", timedelta(minutes=15))
    klient.cookies.set(sesje.CIASTKO_SESJI, token, domain=HOST)
    csrf = _start(klient)
    nowe = list(kody.nowe_kody())

    # Ostatni kod ma litery spoza alfabetu kodów, więc nie wygląda na kod
    odp = klient.post(ADRES_KODOW, data={"csrf": csrf, "kod": [*nowe[:9], "iolio-lolol"]})
    assert odp.status_code == 422
    assert "content-disposition" not in odp.headers
    assert "niepełne albo uszkodzone" in odp.text

    odp = klient.post(ADRES_KODOW, data={"csrf": csrf, "kod": nowe[:9]})
    assert odp.status_code == 422
    assert "content-disposition" not in odp.headers

    odp = klient.post(ADRES_KODOW, data={"csrf": csrf, "kod": nowe})
    assert odp.status_code == 200
    assert odp.headers["content-disposition"] == 'attachment; filename="kody-zapasowe.txt"'
    assert all(kod in odp.text for kod in nowe)
