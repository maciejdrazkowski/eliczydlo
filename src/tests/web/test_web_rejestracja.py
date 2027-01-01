"""Konto z CLI, jednorazowy link rejestracji, TOTP, passkey, kody zapasowe,
reset 2FA.

Konto zakłada wyłącznie `eliczydlo web konto-zaloz` (hasło przez
`getpass`), strona nie ma formularza rejestracji ani odzyskiwania przez
e-mail. Link jest ważny 15 min, jednorazowy, i działa tylko z hasłem konta.
"""

from __future__ import annotations

import re

import pyotp
import pytest

from eliczydlo import __main__ as cli
from eliczydlo.konta import magazyn
from tests.web.autentykator import Autentykator
from tests.web.pomocnicze import HASLO, LOGIN, csrf_z_strony, zaloguj_haslem

WZOR_LINKU = re.compile(r"https://testserver(/logowanie/link/[A-Za-z0-9_-]+)")


def _konto_zaloz(podmiot_web, monkeypatch, capsys, *, haslo=HASLO, powtorzone=None) -> tuple[int, str]:
    odpowiedzi = iter([haslo, haslo if powtorzone is None else powtorzone])
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": next(odpowiedzi))
    kod = cli.main(["--config", str(podmiot_web), "web", "konto-zaloz", "--login", LOGIN])
    return kod, capsys.readouterr().out


def _link(wyjscie: str) -> str:
    trafienie = WZOR_LINKU.search(wyjscie)
    assert trafienie, wyjscie
    return trafienie.group(1)


def _uzyj_linku(klient, sciezka: str, *, haslo: str = HASLO):
    strona = klient.get(sciezka)
    assert strona.status_code == 200, strona.text
    return klient.post(sciezka, data={"login": LOGIN, "haslo": haslo, "csrf": csrf_z_strony(strona.text)})


def _sekret_ze_strony(html: str) -> str:
    trafienie = re.search(r"Klucz do wpisania ręcznie: <code>([A-Z2-7]+)</code>", html)
    assert trafienie, html
    return trafienie.group(1)


def test_konto_zaloz_wymaga_zgodnych_hasel_i_dlugosci(podmiot_web, monkeypatch, capsys, ustawienia):
    kod, wyjscie = _konto_zaloz(podmiot_web, monkeypatch, capsys, powtorzone="inne-haslo-xxxxxx")
    assert kod == 1 and "różnią" in wyjscie
    kod, wyjscie = _konto_zaloz(podmiot_web, monkeypatch, capsys, haslo="krotkie")
    assert kod == 1 and "12" in wyjscie
    conn = magazyn.otworz(ustawienia.konta.baza_kont)
    try:
        assert magazyn.konto_po_loginie(conn, LOGIN) is None
    finally:
        conn.close()


def test_konto_zaloz_bez_sekcji_web_odmawia(tmp_path, monkeypatch, capsys):
    from eliczydlo.uslugi import inicjacja
    from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "bez-web",
        kontekst=kontekst_testowy(),
        nip=NIP_TESTOWY,
        nazwa="BEZ WEB",
        data_rozpoczecia=__import__("datetime").date(2026, 1, 1),
        forma_prawna="jdg",
    )
    kod, wyjscie = _konto_zaloz(wynik.plik_config, monkeypatch, capsys)
    assert kod == 1 and "[web]" in wyjscie and "baza_kont" in wyjscie


def test_pelna_rejestracja_totp_i_logowanie(klient, podmiot_web, monkeypatch, capsys, zegar, web_db):
    kod, wyjscie = _konto_zaloz(podmiot_web, monkeypatch, capsys)
    assert kod == 0, wyjscie
    sciezka = _link(wyjscie)

    # Samo hasło nie loguje: konto nie ma drugiego składnika.
    assert zaloguj_haslem(klient).status_code == 403

    odp = _uzyj_linku(klient, sciezka)
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie/rejestracja"
    # Sesja rejestracji nie otwiera strony.
    assert klient.get("/").status_code == 303

    strona = klient.get("/logowanie/rejestracja")
    assert strona.status_code == 200
    assert "<svg" in strona.text and "otpauth://totp/" in strona.text
    sekret = _sekret_ze_strony(strona.text)
    odp = klient.post(
        "/logowanie/rejestracja/totp",
        data={"kod": "000000" if pyotp.TOTP(sekret).at(zegar()) != "000000" else "111111", "csrf": csrf_z_strony(strona.text)},
    )
    assert odp.headers["location"] == "/logowanie/rejestracja?blad=1"
    odp = klient.post(
        "/logowanie/rejestracja/totp",
        data={"kod": pyotp.TOTP(sekret).at(zegar()), "csrf": csrf_z_strony(strona.text)},
    )
    assert odp.status_code == 303

    # Kody zapasowe: pokazane raz.
    strona = klient.get("/logowanie/rejestracja")
    kody = re.findall(r"<li>([2-9a-z]{5}-[2-9a-z]{5})</li>", strona.text)
    assert len(kody) == 10
    assert "Aplikacja TOTP: 1." in strona.text
    assert not re.findall(r"<li>([2-9a-z]{5}-[2-9a-z]{5})</li>", klient.get("/logowanie/rejestracja").text)
    konto = magazyn.konto_po_loginie(web_db, LOGIN)
    assert konto is not None
    assert all(skrot.startswith("$argon2id$") for _id, skrot in magazyn.niezuzyte_kody_zapasowe(web_db, konto.id))

    odp = klient.post("/logowanie/rejestracja/koniec", data={"csrf": csrf_z_strony(strona.text)})
    assert odp.status_code == 303

    # Logowanie kodem z zarejestrowanej aplikacji (następny krok czasu).
    zegar.przesun(seconds=30)
    assert zaloguj_haslem(klient).status_code == 303
    strona = klient.get("/logowanie/drugi-skladnik")
    odp = klient.post(
        "/logowanie/drugi-skladnik",
        data={"kod": pyotp.TOTP(sekret).at(zegar()), "csrf": csrf_z_strony(strona.text)},
    )
    assert odp.status_code == 303 and odp.headers["location"] == "/"
    # Sekret TOTP w web.db jest zaszyfrowany.
    dane = magazyn.drugie_skladniki(web_db, konto.id)[0].dane
    assert sekret not in str(dane) and set(dane) == {"nonce", "szyfrogram", "ostatni_krok"}
    powody = [w.powod for w in magazyn.dziennik_logowan(web_db) if w.etap == "rejestracja"]
    assert powody == ["haslo_poprawne", "link_uzyty", "totp_zly_kod", "totp"]


def test_link_jednorazowy_i_tylko_z_haslem(klient, podmiot_web, monkeypatch, capsys):
    _kod, wyjscie = _konto_zaloz(podmiot_web, monkeypatch, capsys)
    sciezka = _link(wyjscie)
    assert _uzyj_linku(klient, sciezka, haslo="zle-haslo-xxxxxxxx").status_code == 401
    assert _uzyj_linku(klient, sciezka).status_code == 303  # złe hasło linku nie zużyło
    klient.cookies.clear()
    assert klient.get(sciezka).status_code == 404


def test_link_wygasa_po_15_min(klient, podmiot_web, monkeypatch, capsys, zegar):
    _kod, wyjscie = _konto_zaloz(podmiot_web, monkeypatch, capsys)
    zegar.przesun(minutes=15)
    assert klient.get(_link(wyjscie)).status_code == 404


def test_passkey_rejestracja_i_logowanie(klient, podmiot_web, monkeypatch, capsys, zegar, web_db):
    _kod, wyjscie = _konto_zaloz(podmiot_web, monkeypatch, capsys)
    _uzyj_linku(klient, _link(wyjscie))
    strona = klient.get("/logowanie/rejestracja")
    naglowki = {"X-CSRF-Token": csrf_z_strony(strona.text)}
    autentykator = Autentykator("testserver", "https://testserver")

    opcje = klient.post("/logowanie/rejestracja/passkey/opcje", headers=naglowki).json()
    assert opcje["rp"]["id"] == "testserver"
    odp = klient.post("/logowanie/rejestracja/passkey", json=autentykator.rejestracja(opcje), headers=naglowki)
    assert odp.status_code == 200, odp.text
    assert odp.json() == {"przekieruj": "/logowanie/rejestracja"}
    # Wyzwanie jednorazowe: ta sama odpowiedź drugi raz jest odrzucona.
    assert klient.post("/logowanie/rejestracja/passkey", json=autentykator.rejestracja(opcje), headers=naglowki).status_code == 400
    assert "passkey): 1." in klient.get("/logowanie/rejestracja").text

    klient.cookies.clear()
    assert zaloguj_haslem(klient).status_code == 303
    strona = klient.get("/logowanie/drugi-skladnik")
    assert 'data-passkey="logowanie"' in strona.text
    naglowki = {"X-CSRF-Token": csrf_z_strony(strona.text)}

    # Odpowiedź z cudzego pochodzenia jest złym drugim składnikiem.
    opcje = klient.post("/logowanie/passkey/opcje", headers=naglowki).json()
    odp = klient.post(
        "/logowanie/passkey",
        json=autentykator.logowanie(opcje, origin="https://phishing.example"),
        headers=naglowki,
    )
    assert odp.status_code == 401

    opcje = klient.post("/logowanie/passkey/opcje", headers=naglowki).json()
    odp = klient.post("/logowanie/passkey", json=autentykator.logowanie(opcje), headers=naglowki)
    assert odp.status_code == 200 and odp.json() == {"przekieruj": "/"}
    assert klient.get("/").status_code == 200
    konto = magazyn.konto_po_loginie(web_db, LOGIN)
    assert konto is not None
    skladnik = [s for s in magazyn.drugie_skladniki(web_db, konto.id) if s.rodzaj == "webauthn"][0]
    assert skladnik.dane["licznik"] == autentykator.licznik
    wpisy = [(w.etap, w.wynik, w.powod) for w in magazyn.dziennik_logowan(web_db)]
    assert ("drugi_skladnik", "odmowa", "zly_drugi_skladnik") in wpisy
    assert ("drugi_skladnik", "sukces", "passkey") in wpisy


def test_passkey_bez_naglowka_csrf_to_403(klient, podmiot_web, monkeypatch, capsys):
    _kod, wyjscie = _konto_zaloz(podmiot_web, monkeypatch, capsys)
    _uzyj_linku(klient, _link(wyjscie))
    assert klient.post("/logowanie/rejestracja/passkey/opcje").status_code == 403


def test_konto_resetuj_2fa(klient, konto, podmiot_web, capsys, zegar, web_db):
    from tests.web.pomocnicze import zaloguj

    zaloguj(klient, zegar)
    kod = cli.main(["--config", str(podmiot_web), "web", "konto-resetuj-2fa", "--login", LOGIN])
    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert magazyn.drugie_skladniki(web_db, konto.id) == []
    # Sesje konta usunięte: zalogowana przeglądarka traci dostęp.
    assert klient.get("/").status_code == 303
    klient.cookies.clear()
    assert zaloguj_haslem(klient).status_code == 403
    assert _uzyj_linku(klient, _link(wyjscie)).status_code == 303
    assert any(w.powod.startswith("konto-resetuj-2fa") for w in magazyn.dziennik_logowan(web_db))


@pytest.mark.parametrize("polecenie", ["konto-odblokuj", "konto-resetuj-2fa", "konto-zmien-haslo"])
def test_polecenia_konta_odmawiaja_nieznanemu_loginowi(podmiot_web, capsys, ustawienia, polecenie):
    kod = cli.main(["--config", str(podmiot_web), "web", polecenie, "--login", "nikt"])
    assert kod == 1 and "Nie ma konta" in capsys.readouterr().out


# --- zmiana hasła ------------------------------
#
# MUTACJA-DOWOD: w `konta/magazyn.py::zmien_haslo` usunięte
# `DELETE FROM sesja …` → czerwony
# `test_konto_zmien_haslo_wylogowuje_sesje_i_uniewaznia_link` (stare
# ciasteczko dalej otwiera `/`); usunięte `DELETE FROM link_rejestracji …`
# → czerwony ten sam test (link dalej ważny); po cofnięciu zielone.

NOWE_HASLO = "zupelnie-nowe-haslo-testowe"


def _zmien_haslo(podmiot_web, monkeypatch, capsys, *, haslo=NOWE_HASLO, powtorzone=None) -> tuple[int, str]:
    odpowiedzi = iter([haslo, haslo if powtorzone is None else powtorzone])
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": next(odpowiedzi))
    kod = cli.main(["--config", str(podmiot_web), "web", "konto-zmien-haslo", "--login", LOGIN])
    return kod, capsys.readouterr().out


def test_konto_zmien_haslo_wylogowuje_sesje_i_uniewaznia_link(
    klient, konto, podmiot_web, monkeypatch, capsys, zegar, web_db
):
    from eliczydlo.web.auth import haslo as auth_haslo
    from eliczydlo.web.auth import konto as auth_konto
    from tests.web.pomocnicze import kod_totp, podaj_kod, zaloguj

    zaloguj(klient, zegar)
    assert klient.get("/").status_code == 200
    skrot_linku = auth_konto.skrot_linku(konto.link)  # link z `konto-zaloz`, niezużyty
    assert magazyn.link_rejestracji_wazny(web_db, skrot_linku, teraz=zegar())
    kod, wyjscie = _zmien_haslo(podmiot_web, monkeypatch, capsys)
    assert kod == 0, wyjscie
    # Stare ciasteczko zalogowanej sesji przestało działać.
    odp = klient.get("/")
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie"
    assert not magazyn.link_rejestracji_wazny(web_db, skrot_linku, teraz=zegar())
    assert klient.get(f"/logowanie/link/{konto.link}").status_code == 404
    po = magazyn.konto_po_loginie(web_db, LOGIN)
    assert po is not None and auth_haslo.zgodne(po.haslo_hash, NOWE_HASLO)
    assert magazyn.drugie_skladniki(web_db, konto.id)  # składniki zostają
    assert any(
        w.etap == "serwis" and w.powod == "konto-zmien-haslo: usunięto sesji 1"
        for w in magazyn.dziennik_logowan(web_db)
    )
    # Stare hasło nie loguje, nowe tak.
    klient.cookies.clear()
    assert zaloguj_haslem(klient).status_code == 401
    zegar.przesun(seconds=30)  # nowy krok TOTP (poprzedni kod już zużyty)
    assert zaloguj_haslem(klient, haslo=NOWE_HASLO).status_code == 303
    assert podaj_kod(klient, kod_totp(zegar)).status_code == 303
    assert klient.get("/").status_code == 200


def test_konto_zmien_haslo_odmawia_krotkiemu_i_niezgodnemu(
    klient, konto, podmiot_web, monkeypatch, capsys, zegar, web_db
):
    from tests.web.pomocnicze import zaloguj

    zaloguj(klient, zegar)
    przed = magazyn.konto_po_loginie(web_db, LOGIN)
    kod, wyjscie = _zmien_haslo(podmiot_web, monkeypatch, capsys, powtorzone="inne-haslo-xxxxxx")
    assert kod == 1 and "różnią" in wyjscie
    kod, wyjscie = _zmien_haslo(podmiot_web, monkeypatch, capsys, haslo="krotkie")
    assert kod == 1 and "12" in wyjscie
    assert magazyn.konto_po_loginie(web_db, LOGIN) == przed
    assert klient.get("/").status_code == 200  # odmowa niczego nie wylogowała
    assert not any(w.powod.startswith("konto-zmien-haslo") for w in magazyn.dziennik_logowan(web_db))
