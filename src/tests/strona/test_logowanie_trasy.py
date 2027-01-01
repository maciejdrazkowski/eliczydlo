"""Trasy logowania na serwerze: 401 dla HTMX, 303 dla zwykłego żądania, kod zapasowy tylko raz,
wygasły link i konto założone starym schematem, które loguje się bez rejestracji.

Dane są fikcyjne. Klucze trafiają do katalogu poświadczeń z testu, a baza kont do katalogu tymczasowego.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import sqlite3
import types
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
import pyotp
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

import eliczydlo.strona as strona

from eliczydlo.operacje.deklaracja import KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import przygotuj
from eliczydlo.silnik.baza import konta, migruj, otworz
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY, sciezka_nowej, sciezka_starej
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.operacje import podlacz_operacje
from eliczydlo.strona.firmy import dostep
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.logowanie import haslo as hasla
from eliczydlo.strona.logowanie import konto as konto_logowania
from eliczydlo.strona.logowanie import kody, sesje, totp
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony

T0 = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
HOST = "eliczydlo.example"
ORIGIN = f"https://{HOST}"
LOGIN = "jan.kowalski"
LOGIN_ANNY = "anna.nowak"
HASLO = "Fikcyjne-haslo-2027"
KLUCZ_TOTP = bytes(range(32))
NIP_FIRMY = "1122004005"
ID_POLECENIA = "0123456789abcdef0123456789abcdef"
ADRES_OPERACJI = "/op/bank/zapis_dwa/wykonaj"
KLUCZ_SESJI = bytes(range(32, 64))
CSRF = "c" * 32
NAGLOWKI = {"X-Real-IP": "192.0.2.10"}
CONFIG = f'[strona]\nbaza_kont = "web.db"\norigin = "{ORIGIN}"\nrp_id = "{HOST}"\n'


def _srodowisko(tmp_path: Path, moduly: tuple[types.ModuleType, ...] = ()) -> Srodowisko:
    # Domyślnie pusty rejestr: fabryka czyta z niego rejestr i ekrany, a trasy tych testów nie wołają operacji.
    # Test zapisu podaje moduł z operacją, bo jego trasa operacji stoi na tym samym rejestrze.
    return Srodowisko(
        rejestr=Rejestr(moduly=moduly),
        zegar=Zegar(staly=T0),
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: ID_POLECENIA,
        katalog_danych=tmp_path,
        baza=lambda config: sciezka_nowej(sciezka_starej(config)),
    )


@pytest.fixture
def serwer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    yield _zbuduj_serwer(tmp_path, monkeypatch)


def _zbuduj_serwer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moduly: tuple[types.ModuleType, ...] = ()
) -> FastAPI:
    poswiadczenia = tmp_path / "poswiadczenia"
    poswiadczenia.mkdir()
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
        zegar=Zegar(staly=T0),
    )
    sr = _srodowisko(tmp_path, moduly)
    app = utworz(ust, sr, ekrany=())

    @app.get("/probe")
    def probe() -> dict[str, str]:
        return {"ok": "tak"}

    # Trasy operacji dokłada się tak jak w `utworz_serwerowa`, czyli po `utworz`
    if moduly:
        podlacz_operacje(app, ust, sr)
    return app


@dataclass(frozen=True, slots=True)
class _DodajRachunek:
    nazwa: str
    iban: str


@dataclass(frozen=True, slots=True)
class _DodanyRachunek:
    nazwa: str


@dataclass(frozen=True, slots=True)
class _Podglad:
    skutki: tuple[str, ...]
    pokaz: str


def _operacja_zapisu(zapisy: list[str]) -> Operacja:
    # Każde wywołanie to jeden skutek, więc liczymy wywołania zapisu, a nie odpowiedzi strony
    def zapisz(k: Kontekst, dane: _DodajRachunek) -> _DodanyRachunek:
        zapisy.append(dane.nazwa)
        return _DodanyRachunek(nazwa=dane.nazwa)

    def podglad(k: Kontekst, dane: _DodajRachunek) -> _Podglad:
        return _Podglad(skutki=("Dopisanie rachunku",), pokaz=dane.nazwa)

    return Operacja(
        klucz="bank.zapis_dwa",
        nazwa="Dodaj rachunek testowo",
        skutek=Skutek.ZAPIS,
        opis="Zapis z potwierdzeniem do testu formularza po zalogowaniu.",
        polecenie=_DodajRachunek,
        wykonaj=zapisz,
        pola=(PoleWejscia("nazwa", "Nazwa"), PoleWejscia("iban", "IBAN")),
        wynik=WynikKarta(zdanie=lambda w: f"Dodano {w.nazwa}."),
        cofniecie="Cofnięcie testowe.",
        potwierdzenie=KrokPotwierdzenia(podglad=podglad, pytanie=lambda p: "Zapisać?", dane=(), przycisk="Zapisz"),
    )


def _klient(app: FastAPI) -> TestClient:
    return TestClient(app, base_url=ORIGIN, follow_redirects=False)


def _ustaw_sesje(klient: TestClient, token: str) -> None:
    klient.cookies.set(sesje.CIASTKO_SESJI, token, domain=HOST)


def _baza(tmp_path: Path) -> Path:
    return tmp_path / "web.db"


def _wpis_starej_strony(konto_id: int, sekret: str) -> dict[str, object]:
    """Składnik TOTP tak, jak zapisuje go stara strona: AES-256-GCM, AAD `eliczydlo-totp:<id>`, base64."""
    nonce = os.urandom(12)
    aad = f"eliczydlo-totp:{konto_id}".encode("ascii")
    szyfrogram = AESGCM(KLUCZ_TOTP).encrypt(nonce, sekret.encode("ascii"), aad)
    return {
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "szyfrogram": base64.b64encode(szyfrogram).decode("ascii"),
        "ostatni_krok": 0,
    }


def _konto_z_totp(tmp_path: Path, sekret: str, login: str = LOGIN) -> int:
    """Konto z aplikacją TOTP zapisane starym sposobem, bez linku rejestracji."""
    conn = konta.otworz(_baza(tmp_path))
    try:
        konto_id = konta.zaloz_konto(conn, login, hasla.skrot(HASLO), teraz=T0)
        konta.dodaj_drugi_skladnik(conn, konto_id, "totp", _wpis_starej_strony(konto_id, sekret), teraz=T0)
        return konto_id
    finally:
        conn.close()


def _sesja(
    tmp_path: Path, konto_id: int, *, ostatnia: datetime, wygasa: datetime, firma: str, csrf: str = CSRF
) -> str:
    """Zalogowana sesja w bazie. `ostatnia` ustawia bezczynność, a `wygasa` limit 12 h."""
    token = sesje.nowy_token()
    conn = konta.otworz(_baza(tmp_path))
    try:
        konta.zapisz_sesje(
            conn,
            skrot=sesje.skrot_tokenu(KLUCZ_SESJI, token),
            konto_id=konto_id,
            stan="zalogowana",
            entity_id=firma,
            csrf=csrf,
            teraz=ostatnia,
            wygasa=wygasa,
        )
    finally:
        conn.close()
    return token


def _liczba_sesji(tmp_path: Path) -> int:
    conn = konta.otworz(_baza(tmp_path))
    try:
        wiersz = conn.execute("SELECT COUNT(*) FROM sesja").fetchone()
        return int(wiersz[0])
    finally:
        conn.close()


def _start(klient: TestClient) -> str:
    """Otwiera formularz logowania i zwraca token CSRF z ciasteczka."""
    klient.get("/logowanie")
    return klient.cookies["__Host-csrf"]


def _haslo(klient: TestClient, csrf: str, login: str = LOGIN) -> None:
    odp = klient.post("/logowanie", data={"csrf": csrf, "login": login, "haslo": HASLO}, headers=NAGLOWKI)
    assert odp.status_code == 303, odp.text
    assert odp.headers["location"] == "/logowanie/drugi-skladnik"


def test_wygasla_sesja_htmx_dostaje_401_i_nic_nie_zapisuje(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    token = _sesja(
        tmp_path, konto_id, ostatnia=T0 - timedelta(minutes=31), wygasa=T0 + timedelta(hours=12), firma="firma-1"
    )
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.get("/probe", headers={"HX-Request": "true"})
    assert odp.status_code == 401
    assert "Sesja wygasła. Nic nie zapisano." in odp.text
    # Wygasła sesja zostaje w bazie: czytanie jej nie usuwa ani nie zmienia
    assert _liczba_sesji(tmp_path) == 1


def test_wygasla_sesja_zwykle_zadanie_dostaje_303_na_logowanie(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    token = _sesja(
        tmp_path, konto_id, ostatnia=T0 - timedelta(minutes=31), wygasa=T0 + timedelta(hours=12), firma="firma-1"
    )
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.get("/probe")
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie"


def test_zywa_sesja_z_firma_przechodzi(serwer: FastAPI, tmp_path: Path) -> None:
    # Kontrola dla dwóch powyższych: bez niej 401 i 303 mogłyby wynikać z błędnego zapytania
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    token = _sesja(tmp_path, konto_id, ostatnia=T0, wygasa=T0 + timedelta(hours=12), firma="firma-1")
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.get("/probe")
    assert odp.status_code == 200
    assert odp.json() == {"ok": "tak"}


def test_pisanie_po_29_min_przedluza_bezczynnosc(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    token = _sesja(
        tmp_path, konto_id, ostatnia=T0 - timedelta(minutes=29), wygasa=T0 + timedelta(hours=12), firma="firma-1"
    )
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.post("/sesja/aktywna", data={"csrf": CSRF}, headers={"HX-Request": "true"})
    assert odp.status_code == 204


def test_token_csrf_bez_firmy_przechodzi(serwer: FastAPI, tmp_path: Path) -> None:
    # Sesja bez firmy ma token od chwili powstania, więc pisanie przed wyborem firmy przechodzi
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    token = _sesja(tmp_path, konto_id, ostatnia=T0, wygasa=T0 + timedelta(hours=12), firma="")
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.post("/sesja/aktywna", data={"csrf": CSRF})
    assert odp.status_code == 204


def _firma_nowa(tmp_path: Path, nip: str) -> None:
    """Firma z bazą po migracjach w katalogu testu, dopisana do rejestru."""
    dom = tmp_path / nip
    dom.mkdir()
    config = dom / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    conn = otworz(dom / NAZWA_NOWEJ_BAZY)
    try:
        migruj(conn, teraz=T0)
        # Bez podmiotu i danych firmy `przygotuj` odmawia, a księgi czyta się z tych samych tabel co w `wczytaj_firme`
        with conn:
            conn.execute(
                "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, ?, ?, ?)",
                (nip, "2026-01-01", "2026-01-01T00:00:00.000Z"),
            )
            conn.execute(
                "INSERT INTO ustawienie (klucz, wartosc, od, utworzono) VALUES ('firma.nazwa', ?, ?, ?)",
                (f"Firma {nip}", "2026-01-01", "2026-01-01T00:00:00.000Z"),
            )
            conn.execute(
                "INSERT INTO forma_prawna (forma, ksiega, od, utworzono) VALUES ('JDG', 'KPIR', ?, ?)",
                ("2026-01-01", "2026-01-01T00:00:00.000Z"),
            )
            conn.execute(
                "INSERT INTO profil_pit (forma, od, utworzono) VALUES ('SKALA', ?, ?)",
                ("2026-01-01", "2026-01-01T00:00:00.000Z"),
            )
            conn.execute(
                "INSERT INTO profil_vat (status, od, utworzono) VALUES ('zwolniony', ?, ?)",
                ("2026-01-01", "2026-01-01T00:00:00.000Z"),
            )
    finally:
        conn.close()
    dopisz_firme(tmp_path / "podmioty.toml", WpisFirmy(id=nip, nazwa=f"Firma {nip}", config=config.resolve()))


def _zapis(request: Request) -> JSONResponse:
    # Trasa operacji w teście: oddaje bazę, którą sesja otwiera przez środowisko strony (`sr.baza`)
    sr = request.app.state.srodowisko
    return JSONResponse({"baza": str(sr.baza(dostep(request).config))})


def _token_firmy(klient: TestClient) -> str:
    odpowiedz = klient.get("/firmy", headers=NAGLOWKI)
    assert odpowiedz.status_code == 200
    dopasowanie = re.search(r'name="csrf" value="([^"]+)"', odpowiedz.text)
    assert dopasowanie is not None
    return dopasowanie.group(1)


def test_zapis_do_danych_firmy_bez_wybranej_firmy_odrzucany_mimo_tokenu(serwer: FastAPI, tmp_path: Path) -> None:
    # Token CSRF sesji bez firmy jest ważny, ale zapis do danych firmy wymaga wybranej firmy
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    token = _sesja(tmp_path, konto_id, ostatnia=T0, wygasa=T0 + timedelta(hours=12), firma="")
    serwer.add_api_route("/op/test/zapis", _zapis, methods=["POST"])
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.post("/op/test/zapis", data={"csrf": CSRF}, headers=NAGLOWKI)
    assert odp.status_code == 303
    assert odp.headers["location"] == "/firmy"


def test_etap_po_hasle_nie_daje_pelnej_sesji(serwer: FastAPI, tmp_path: Path) -> None:
    # Po haśle sesja czeka na drugi składnik, więc strona z danymi firmy nie przechodzi
    sekret = totp.nowy_sekret()
    _konto_z_totp(tmp_path, sekret)
    klient = _klient(serwer)
    csrf = _start(klient)
    _haslo(klient, csrf)
    odp = klient.get("/firmy", headers=NAGLOWKI)
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie"


def test_droga_na_serwerze_zapis_w_a_przejscie_na_b_i_stary_formularz_odpada(
    serwer: FastAPI, tmp_path: Path
) -> None:
    nip_a, nip_b = "1122004005", "1234563218"
    _firma_nowa(tmp_path, nip_a)
    _firma_nowa(tmp_path, nip_b)
    serwer.add_api_route("/op/test/zapis", _zapis, methods=["POST"])
    sekret = totp.nowy_sekret()
    _konto_z_totp(tmp_path, sekret)
    klient = _klient(serwer)

    # Zalogowanie: hasło, potem drugi składnik
    csrf = _start(klient)
    _haslo(klient, csrf)
    kod = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": kod}, headers=NAGLOWKI)
    assert odp.status_code == 303
    assert odp.headers["location"] == "/firmy"

    # Wybór firmy A z formularza strony
    odp = klient.post(f"/firmy/{nip_a}/otworz", data={"csrf": _token_firmy(klient)}, headers=NAGLOWKI)
    assert odp.status_code == 303

    # Zapis w firmie A trafia do bazy A
    token_a = _token_firmy(klient)
    odp = klient.post("/op/test/zapis", data={"csrf": token_a}, headers=NAGLOWKI)
    assert odp.status_code == 200
    katalog = tmp_path.resolve()
    assert odp.json() == {"baza": str(katalog / nip_a / NAZWA_NOWEJ_BAZY)}

    # Przejście na B: formularz z A dostaje 403 na wyborze firmy i na zapisie
    assert klient.post(f"/firmy/{nip_b}/otworz", data={"csrf": token_a}, headers=NAGLOWKI).status_code == 303
    assert klient.post("/op/test/zapis", data={"csrf": token_a}, headers=NAGLOWKI).status_code == 403
    assert klient.post(f"/firmy/{nip_a}/otworz", data={"csrf": token_a}, headers=NAGLOWKI).status_code == 403

    # Zapis z formularza firmy B trafia do bazy B
    odp = klient.post("/op/test/zapis", data={"csrf": _token_firmy(klient)}, headers=NAGLOWKI)
    assert odp.status_code == 200
    assert odp.json() == {"baza": str(katalog / nip_b / NAZWA_NOWEJ_BAZY)}


def _konto_bez_skladnika(tmp_path: Path) -> int:
    """Konto bez drugiego składnika, tak jak po `strona konto-zaloz`."""
    conn = konta.otworz(_baza(tmp_path))
    try:
        return konta.zaloz_konto(conn, LOGIN, hasla.skrot(HASLO), teraz=T0)
    finally:
        conn.close()


def _sesja_rejestracji(tmp_path: Path, konto_id: int) -> str:
    """Sesja etapu rejestracji drugiego składnika, z linku, przed zapisem kodów."""
    token = sesje.nowy_token()
    conn = konta.otworz(_baza(tmp_path))
    try:
        konta.zapisz_sesje(
            conn,
            skrot=sesje.skrot_tokenu(KLUCZ_SESJI, token),
            konto_id=konto_id,
            stan="rejestracja",
            entity_id="",
            csrf=CSRF,
            teraz=T0,
            wygasa=T0 + timedelta(minutes=15),
        )
    finally:
        conn.close()
    return token


def test_brak_adresu_klienta_przy_logowaniu_daje_400(serwer: FastAPI, tmp_path: Path) -> None:
    _konto_z_totp(tmp_path, totp.nowy_sekret())
    klient = _klient(serwer)
    csrf = _start(klient)
    odp = klient.post("/logowanie", data={"csrf": csrf, "login": LOGIN, "haslo": HASLO})
    assert odp.status_code == 400
    assert "Otwórz stronę przez adres, pod którym działa program." in odp.text


def test_nowe_logowanie_przejmuje_csrf_wygaslej_sesji(serwer: FastAPI, tmp_path: Path) -> None:
    sekret = totp.nowy_sekret()
    konto_id = _konto_z_totp(tmp_path, sekret)
    wygasla = _sesja(
        tmp_path, konto_id, ostatnia=T0 - timedelta(minutes=31), wygasa=T0 + timedelta(hours=12), firma="firma-1"
    )
    klient = _klient(serwer)
    _ustaw_sesje(klient, wygasla)
    csrf = _start(klient)
    _haslo(klient, csrf)
    kod = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": kod}, headers=NAGLOWKI)
    assert odp.status_code == 303
    # Formularz z wygasłej sesji nadal przechodzi: nowe logowanie przejęło jej token CSRF
    odp = klient.post("/sesja/aktywna", data={"csrf": CSRF})
    assert odp.status_code == 204


def test_formularz_wyslany_dwa_razy_po_zalogowaniu_w_nowej_karcie_zapisuje_raz(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Prawdziwe logowanie, prawdziwy rejestr firm i prawdziwa trasa operacji. Zapis idzie do bazy firmy A.
    sekret = totp.nowy_sekret()
    konto_id = _konto_z_totp(tmp_path, sekret)
    _firma_nowa(tmp_path, NIP_FIRMY)
    config = (tmp_path / NIP_FIRMY / "config.toml").resolve()
    zapisy: list[str] = []
    op = _operacja_zapisu(zapisy)
    modul = types.ModuleType("bank_zapis_dwa")
    modul.OPERACJE = (op,)
    serwer = _zbuduj_serwer(tmp_path, monkeypatch, (modul,))
    sr = _srodowisko(tmp_path, (modul,))
    przyg = przygotuj(
        sr, config, Wykonawca(osoba=LOGIN, wejscie=Wejscie.STRONA), op, _DodajRachunek(nazwa="Jan", iban="PL00")
    )
    dane = {
        "csrf": CSRF,
        "id_polecenia": ID_POLECENIA,
        "dane": json.dumps({"nazwa": "Jan", "iban": "PL00"}),
        "skrot_podgladu": przyg.skrot,
    }
    klient = _klient(serwer)
    # Karta z formularzem: sesja bez aktywności od 31 min, więc wygasła. Jej formularz jeszcze nie jest wysłany.
    _ustaw_sesje(
        klient,
        _sesja(
            tmp_path, konto_id, ostatnia=T0 - timedelta(minutes=31), wygasa=T0 + timedelta(hours=12), firma=NIP_FIRMY
        ),
    )
    # Druga karta: logowanie hasłem i drugim składnikiem. Nowe logowanie przejmuje token CSRF i firmę wygasłego formularza.
    csrf = _start(klient)
    _haslo(klient, csrf)
    kod = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": kod}, headers=NAGLOWKI)
    assert odp.status_code == 303
    odp = klient.post(f"/firmy/{NIP_FIRMY}/otworz", data={"csrf": CSRF}, headers=NAGLOWKI)
    assert odp.status_code == 303
    # Ten sam formularz, ten sam id_polecenia, dwa wysłania po zalogowaniu
    pierwsze = klient.post(ADRES_OPERACJI, data=dane, headers=NAGLOWKI)
    drugie = klient.post(ADRES_OPERACJI, data=dane, headers=NAGLOWKI)
    assert pierwsze.status_code == 303 and drugie.status_code == 303
    assert pierwsze.headers["location"] == f"/wykonania/{ID_POLECENIA}"
    assert zapisy == ["Jan"]
    conn = sqlite3.connect(tmp_path / NIP_FIRMY / NAZWA_NOWEJ_BAZY)
    try:
        wiersze = conn.execute("SELECT id_polecenia, stan FROM wykonanie_operacji").fetchall()
    finally:
        conn.close()
    assert wiersze == [(ID_POLECENIA, "wykonane")]


def _serwer_z_zapisem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[FastAPI, list[str], dict[str, str]]:
    """Serwer z operacją zapisu i formularz tej operacji dla firmy NIP_FIRMY. Firmę trzeba założyć wcześniej."""
    zapisy: list[str] = []
    op = _operacja_zapisu(zapisy)
    modul = types.ModuleType("bank_zapis_dwa")
    modul.OPERACJE = (op,)
    serwer = _zbuduj_serwer(tmp_path, monkeypatch, (modul,))
    sr = _srodowisko(tmp_path, (modul,))
    config = (tmp_path / NIP_FIRMY / "config.toml").resolve()
    przyg = przygotuj(
        sr, config, Wykonawca(osoba=LOGIN, wejscie=Wejscie.STRONA), op, _DodajRachunek(nazwa="Jan", iban="PL00")
    )
    dane = {
        "csrf": CSRF,
        "id_polecenia": ID_POLECENIA,
        "dane": json.dumps({"nazwa": "Jan", "iban": "PL00"}),
        "skrot_podgladu": przyg.skrot,
    }
    return serwer, zapisy, dane


def _sesja_w_przegladarce(tmp_path: Path, klient: TestClient) -> konta.Sesja | None:
    """Wiersz sesji z ciasteczka, które przeglądarka ma po ostatniej odpowiedzi."""
    wartosci = [c.value for c in klient.cookies.jar if c.name == sesje.CIASTKO_SESJI]
    assert wartosci, "brak ciasteczka sesji"
    conn = konta.otworz(_baza(tmp_path))
    try:
        return konta.sesja_po_skrocie(conn, sesje.skrot_tokenu(KLUCZ_SESJI, wartosci[-1]))
    finally:
        conn.close()


def _wiersze_wykonan(tmp_path: Path, nip: str) -> list[tuple[str, str]]:
    conn = sqlite3.connect(tmp_path / nip / NAZWA_NOWEJ_BAZY)
    try:
        return conn.execute("SELECT id_polecenia, stan FROM wykonanie_operacji").fetchall()
    finally:
        conn.close()


def test_po_zalogowaniu_ta_sama_firma_nie_zmienia_tokenu_a_inna_go_zmienia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nowa sesja przejmuje firmę wygałej sesji: wybór tej samej firmy zostawia token, wybór innej go zmienia
    nip_b = "1234563218"
    sekret = totp.nowy_sekret()
    konto_id = _konto_z_totp(tmp_path, sekret)
    _firma_nowa(tmp_path, NIP_FIRMY)
    _firma_nowa(tmp_path, nip_b)
    serwer, zapisy, dane = _serwer_z_zapisem(tmp_path, monkeypatch)
    klient = _klient(serwer)
    wygasla = _sesja(
        tmp_path, konto_id, ostatnia=T0 - timedelta(minutes=31), wygasa=T0 + timedelta(hours=12), firma=NIP_FIRMY
    )
    _ustaw_sesje(klient, wygasla)
    csrf = _start(klient)
    _haslo(klient, csrf)
    kod = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": kod}, headers=NAGLOWKI)
    assert odp.status_code == 303
    przejeta = _sesja_w_przegladarce(tmp_path, klient)
    assert przejeta is not None
    assert przejeta.entity_id == NIP_FIRMY
    assert przejeta.csrf == CSRF

    # Ta sama firma: token bez zmian, więc formularz sprzed wygaśnięcia zapisuje się raz
    assert klient.post(f"/firmy/{NIP_FIRMY}/otworz", data={"csrf": CSRF}, headers=NAGLOWKI).status_code == 303
    assert klient.post(ADRES_OPERACJI, data=dane, headers=NAGLOWKI).status_code == 303
    assert zapisy == ["Jan"]
    assert _wiersze_wykonan(tmp_path, NIP_FIRMY) == [(ID_POLECENIA, "wykonane")]

    # Inna firma: nowy token, a formularz z firmy A dostaje 403 i nic nie zapisuje
    assert klient.post(f"/firmy/{nip_b}/otworz", data={"csrf": CSRF}, headers=NAGLOWKI).status_code == 303
    assert klient.post(ADRES_OPERACJI, data=dane, headers=NAGLOWKI).status_code == 403
    assert zapisy == ["Jan"]
    assert _wiersze_wykonan(tmp_path, nip_b) == []
    nowy = _token_firmy(klient)
    assert nowy != CSRF
    assert klient.post("/sesja/aktywna", data={"csrf": nowy}, headers=NAGLOWKI).status_code == 204


def test_inny_uzytkownik_w_tej_samej_przegladarce_nie_przejmuje_tokenu_ani_firmy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sekret_jana = totp.nowy_sekret()
    sekret_anny = totp.nowy_sekret()
    konto_jana = _konto_z_totp(tmp_path, sekret_jana)
    _konto_z_totp(tmp_path, sekret_anny, login=LOGIN_ANNY)
    _firma_nowa(tmp_path, NIP_FIRMY)
    serwer, zapisy, dane = _serwer_z_zapisem(tmp_path, monkeypatch)
    klient = _klient(serwer)
    _ustaw_sesje(
        klient,
        _sesja(
            tmp_path, konto_jana, ostatnia=T0 - timedelta(minutes=31), wygasa=T0 + timedelta(hours=12), firma=NIP_FIRMY
        ),
    )
    csrf = _start(klient)
    _haslo(klient, csrf, login=LOGIN_ANNY)
    kod = pyotp.TOTP(sekret_anny).at(int(T0.timestamp()))
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": kod}, headers=NAGLOWKI)
    assert odp.status_code == 303
    anna = _sesja_w_przegladarce(tmp_path, klient)
    assert anna is not None
    assert anna.entity_id == ""
    assert anna.csrf != CSRF

    # Formularz Jana z wygasłej sesji nie przechodzi i nic nie zapisuje
    assert klient.post(ADRES_OPERACJI, data=dane, headers=NAGLOWKI).status_code == 403
    assert zapisy == []
    assert _wiersze_wykonan(tmp_path, NIP_FIRMY) == []


def test_firma_z_wygaslej_sesji_spoza_rejestru_nie_jest_przejmowana(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sekret = totp.nowy_sekret()
    konto_id = _konto_z_totp(tmp_path, sekret)
    _firma_nowa(tmp_path, NIP_FIRMY)
    serwer, _zapisy, _dane = _serwer_z_zapisem(tmp_path, monkeypatch)
    klient = _klient(serwer)
    _ustaw_sesje(
        klient,
        _sesja(tmp_path, konto_id, ostatnia=T0 - timedelta(minutes=31), wygasa=T0 + timedelta(hours=12), firma="9999999999"),
    )
    csrf = _start(klient)
    _haslo(klient, csrf)
    kod = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": kod}, headers=NAGLOWKI)
    assert odp.status_code == 303
    przejeta = _sesja_w_przegladarce(tmp_path, klient)
    assert przejeta is not None
    assert przejeta.entity_id == ""
    assert przejeta.csrf == CSRF


def test_po_wylogowaniu_stary_csrf_daje_zly_csrf(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    klient = _klient(serwer)
    stara = _sesja(tmp_path, konto_id, ostatnia=T0, wygasa=T0 + timedelta(hours=12), firma="firma-1")
    _ustaw_sesje(klient, stara)
    odp = klient.post("/wyloguj", data={"csrf": CSRF})
    assert odp.status_code == 303
    # Zegar testu stoi, więc drugi kod TOTP byłby powtórką. Nowa sesja z innym tokenem CSRF zakładana wprost
    nowa = _sesja(
        tmp_path, konto_id, ostatnia=T0, wygasa=T0 + timedelta(hours=12), firma="firma-1", csrf="n" * 32
    )
    _ustaw_sesje(klient, nowa)
    odp = klient.post("/sesja/aktywna", data={"csrf": CSRF})
    assert odp.status_code == 403
    assert "Formularz jest z poprzedniej sesji. Nic nie zapisano." in odp.text
    odp = klient.post("/sesja/aktywna", data={"csrf": "n" * 32})
    assert odp.status_code == 204


def test_sesja_aktywna_bez_sesji_i_bez_csrf_na_serwerze(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    token = _sesja(tmp_path, konto_id, ostatnia=T0, wygasa=T0 + timedelta(hours=12), firma="firma-1")
    klient = _klient(serwer)
    odp = klient.post("/sesja/aktywna", data={"csrf": CSRF})
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie"
    _ustaw_sesje(klient, token)
    odp = klient.post("/sesja/aktywna", data={})
    assert odp.status_code == 403


def test_strona_ma_formularz_przedluzenia_sesji_przy_pisaniu(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    token = _sesja(tmp_path, konto_id, ostatnia=T0, wygasa=T0 + timedelta(hours=12), firma="firma-1")
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.get("/firmy")
    assert odp.status_code == 200
    # Przedłużenie wyzwala się przy pisaniu, najwyżej co 5 minut, a nie przy samym otwarciu strony
    assert 'hx-trigger="input from:body throttle:5m"' in odp.text
    assert 'action="/sesja/aktywna"' in odp.text


# Przedłużenie sesji wysyła POST przy pierwszym wpisanym znaku, więc na stronie bez sesji taki POST dostaje 401
FORMULARZ_SESJI = 'id="sesja-aktywna"'


def test_logowanie_bez_zalogowania_nie_ma_formularza_przedluzenia(serwer: FastAPI, tmp_path: Path) -> None:
    _konto_z_totp(tmp_path, totp.nowy_sekret())
    klient = _klient(serwer)
    odp = klient.get("/logowanie")
    assert odp.status_code == 200
    assert FORMULARZ_SESJI not in odp.text
    # Drugi składnik też jest bez zalogowania: stoi na tokenie etapu po haśle, sesji zalogowanej jeszcze nie ma
    _haslo(klient, klient.cookies["__Host-csrf"])
    odp = klient.get("/logowanie/drugi-skladnik")
    assert odp.status_code == 200
    assert FORMULARZ_SESJI not in odp.text


def test_rejestracja_bez_zalogowania_nie_ma_formularza_przedluzenia(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_bez_skladnika(tmp_path)
    klient = _klient(serwer)
    _ustaw_sesje(klient, _sesja_rejestracji(tmp_path, konto_id))
    odp = klient.get("/logowanie/rejestracja")
    assert odp.status_code == 200
    assert "Rejestracja drugiego składnika" in odp.text
    assert FORMULARZ_SESJI not in odp.text


def test_odmowa_bez_zalogowania_nie_ma_formularza_przedluzenia(serwer: FastAPI) -> None:
    # Żądanie HTMX bez sesji dostaje stronę odmowy z 401, a jej formularz przedłużenia wysłałby kolejne 401
    odp = _klient(serwer).get("/probe", headers={"HX-Request": "true"})
    assert odp.status_code == 401
    assert "Sesja wygasła. Nic nie zapisano." in odp.text
    assert FORMULARZ_SESJI not in odp.text


def test_po_zalogowaniu_strona_ma_formularz_a_logowanie_nie(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    token = _sesja(tmp_path, konto_id, ostatnia=T0, wygasa=T0 + timedelta(hours=12), firma="firma-1")
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.get("/firmy")
    assert odp.status_code == 200
    assert FORMULARZ_SESJI in odp.text
    # Logowanie z żywą sesją ma token formularza logowania, nie sesji, więc przedłużenia tam nie ma
    odp = klient.get("/logowanie")
    assert odp.status_code == 200
    assert FORMULARZ_SESJI not in odp.text


def test_zapisz_jako_plik_odsyla_kody_i_nic_nie_zapisuje_na_serwerze(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_bez_skladnika(tmp_path)
    token = _sesja_rejestracji(tmp_path, konto_id)
    klient = _klient(serwer)
    csrf = _start(klient)
    _ustaw_sesje(klient, token)
    nowe = kody.nowe_kody()
    odp = klient.post("/logowanie/rejestracja/kody/plik", data={"csrf": csrf, "kod": list(nowe)})
    assert odp.status_code == 200
    assert odp.headers["content-disposition"] == 'attachment; filename="kody-zapasowe.txt"'
    assert all(kod in odp.text for kod in nowe)
    conn = konta.otworz(_baza(tmp_path))
    try:
        assert konta.niezuzyte_kody_zapasowe(conn, konto_id) == ()
    finally:
        conn.close()


def test_drukuj_i_zapisz_jako_plik_pokazuja_kody_raz_i_nie_trafiaja_do_logu(
    serwer: FastAPI, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    konto_id = _konto_bez_skladnika(tmp_path)
    token = _sesja_rejestracji(tmp_path, konto_id)
    nowe = kody.nowe_kody()
    conn = konta.otworz(_baza(tmp_path))
    try:
        # Kody wracają z sesji tak jak zapisuje je `rejestruj_totp`, więc nie trzeba przechodzić pełnego TOTP
        konta.zmien_dane_sesji(conn, sesje.skrot_tokenu(KLUCZ_SESJI, token), {"kody": list(nowe)})
    finally:
        conn.close()
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.get("/logowanie/rejestracja")
    assert odp.status_code == 200
    assert all(kod in odp.text for kod in nowe)
    assert "Zapisz jako plik" in odp.text
    assert "data-drukuj" in odp.text
    assert "Drukuj" in odp.text
    # Kody pokazują się raz: kolejne wejście na ekran ich już nie ma
    ponownie = klient.get("/logowanie/rejestracja")
    assert all(kod not in ponownie.text for kod in nowe)
    # Kody zapasowe nie trafiają do logu strony
    assert all(kod not in caplog.text for kod in nowe)


def test_logowanie_bez_tokenu_csrf_jest_odrzucone(serwer: FastAPI, tmp_path: Path) -> None:
    _konto_z_totp(tmp_path, totp.nowy_sekret())
    klient = _klient(serwer)
    klient.get("/logowanie")
    odp = klient.post("/logowanie", data={"login": LOGIN, "haslo": HASLO}, headers=NAGLOWKI)
    assert odp.status_code == 403


def test_kod_zapasowy_dziala_tylko_raz(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_z_totp(tmp_path, totp.nowy_sekret())
    zapasowe = kody.nowe_kody()
    conn = konta.otworz(_baza(tmp_path))
    try:
        konta.zapisz_kody_zapasowe(conn, konto_id, kody.skroty(zapasowe))
    finally:
        conn.close()

    pierwszy = _klient(serwer)
    csrf = _start(pierwszy)
    _haslo(pierwszy, csrf)
    odp = pierwszy.post("/logowanie/kod-zapasowy", data={"csrf": csrf, "kod": zapasowe[0]}, headers=NAGLOWKI)
    assert odp.status_code == 303
    assert odp.headers["location"] == "/firmy"

    drugi = _klient(serwer)
    csrf = _start(drugi)
    _haslo(drugi, csrf)
    odp = drugi.post("/logowanie/kod-zapasowy", data={"csrf": csrf, "kod": zapasowe[0]}, headers=NAGLOWKI)
    assert odp.status_code == 401
    assert "Zły drugi składnik" in odp.text


def test_blokada_po_zlych_drugich_skladnikach_podaje_polecenie_odblokowania(serwer: FastAPI, tmp_path: Path) -> None:
    _konto_z_totp(tmp_path, totp.nowy_sekret())
    klient = _klient(serwer)
    csrf = _start(klient)
    _haslo(klient, csrf)
    odpowiedzi = [
        klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": "000000"}, headers=NAGLOWKI)
        for _ in range(5)
    ]
    assert [odp.status_code for odp in odpowiedzi] == [401, 401, 401, 401, 423]
    # Komunikat podaje polecenie, które program naprawdę przyjmuje (`eliczydlo strona konto-odblokuj LOGIN --config PLIK`)
    assert "eliczydlo strona konto-odblokuj LOGIN --config PLIK" in odpowiedzi[-1].text


def test_wygasly_link_rejestracji_nie_otwiera_formularza(serwer: FastAPI, tmp_path: Path) -> None:
    conn = konta.otworz(_baza(tmp_path))
    try:
        # Link ważny 15 min, założony 16 min przed chwilą odczytu: wygasł
        link = konto_logowania.zaloz(conn, LOGIN, HASLO, teraz=T0 - timedelta(minutes=16))
    finally:
        conn.close()
    odp = _klient(serwer).get(f"/logowanie/link/{link.token}")
    assert odp.status_code == 404
    assert "Link nieważny" in odp.text
    assert FORMULARZ_SESJI not in odp.text


def test_wazny_link_rejestracji_otwiera_formularz(serwer: FastAPI, tmp_path: Path) -> None:
    conn = konta.otworz(_baza(tmp_path))
    try:
        link = konto_logowania.zaloz(conn, LOGIN, HASLO, teraz=T0 - timedelta(minutes=5))
    finally:
        conn.close()
    odp = _klient(serwer).get(f"/logowanie/link/{link.token}")
    assert odp.status_code == 200
    assert "Rejestracja drugiego składnika" in odp.text
    assert FORMULARZ_SESJI not in odp.text


def test_konto_zalozone_starym_schematem_loguje_sie_bez_rejestracji(serwer: FastAPI, tmp_path: Path) -> None:
    sekret = totp.nowy_sekret()
    _konto_z_totp(tmp_path, sekret)
    klient = _klient(serwer)
    csrf = _start(klient)
    _haslo(klient, csrf)
    kod = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": kod}, headers=NAGLOWKI)
    assert odp.status_code == 303
    assert odp.headers["location"] == "/firmy"
    # Konto ma już drugi składnik, więc ekran rejestracji nie jest mu potrzebny
    odp = klient.get("/logowanie/rejestracja")
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie"


def test_kod_ze_spacja_loguje_konto_starego_schematu(serwer: FastAPI, tmp_path: Path) -> None:
    sekret = totp.nowy_sekret()
    _konto_z_totp(tmp_path, sekret)
    klient = _klient(serwer)
    csrf = _start(klient)
    _haslo(klient, csrf)
    kod = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    odp = klient.post(
        "/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": f"{kod[:3]} {kod[3:]}"}, headers=NAGLOWKI
    )
    assert odp.status_code == 303
    assert odp.headers["location"] == "/firmy"


def test_uszkodzony_wpis_totp_daje_odmowe_z_rada_zamiast_bledu_serwera(serwer: FastAPI, tmp_path: Path) -> None:
    conn = konta.otworz(_baza(tmp_path))
    try:
        konto_id = konta.zaloz_konto(conn, LOGIN, hasla.skrot(HASLO), teraz=T0)
        uszkodzone = {"nonce": "nie-base64!", "szyfrogram": "@@@", "ostatni_krok": 0}
        konta.dodaj_drugi_skladnik(conn, konto_id, "totp", uszkodzone, teraz=T0)
    finally:
        conn.close()
    klient = _klient(serwer)
    csrf = _start(klient)
    _haslo(klient, csrf)
    odp = klient.post("/logowanie/drugi-skladnik", data={"csrf": csrf, "kod": "123456"}, headers=NAGLOWKI)
    assert odp.status_code == 409
    assert "konto-resetuj-2fa LOGIN --config PLIK" in odp.text


# Formularz to adres i nazwy pól z jego wnętrza; ekrany logowania mają te same pary co przed przebudową wyglądu
_FORMULARZ = re.compile(r'<form [^>]*action="([^"]+)"[^>]*>(.*?)</form>', re.S)
_POLE_FORMULARZA = re.compile(r'<input [^>]*name="([^"]+)"')
# Główny przycisk to element z klasą przycisk-glowny albo przycisk-nieodwracalny, jak w straży wyglądu
_GLOWNY = re.compile(r'class="[^"]*\bprzycisk-(?:glowny|nieodwracalny)\b')


def _formularze(html: str) -> list[tuple[str, tuple[str, ...]]]:
    return [(adres, tuple(_POLE_FORMULARZA.findall(tresc))) for adres, tresc in _FORMULARZ.findall(html)]


def test_logowanie_haslem_ma_stare_pola_i_adres(serwer: FastAPI, tmp_path: Path) -> None:
    _konto_z_totp(tmp_path, totp.nowy_sekret())
    klient = _klient(serwer)
    csrf = _start(klient)
    odp = klient.get("/logowanie")
    assert odp.status_code == 200
    assert _formularze(odp.text) == [("/logowanie", ("csrf", "login", "haslo"))]
    _haslo(klient, csrf)
    odp = klient.get("/logowanie/drugi-skladnik")
    assert odp.status_code == 200
    # Kod z aplikacji i kod zapasowy to dwa osobne formularze POST, każdy z własnym polem kod
    assert _formularze(odp.text) == [
        ("/logowanie/drugi-skladnik", ("csrf", "kod")),
        ("/logowanie/kod-zapasowy", ("csrf", "kod")),
    ]


def test_rejestracja_skladnika_ma_stare_pola_i_adresy(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_bez_skladnika(tmp_path)
    klient = _klient(serwer)
    _ustaw_sesje(klient, _sesja_rejestracji(tmp_path, konto_id))
    odp = klient.get("/logowanie/rejestracja")
    assert odp.status_code == 200
    assert _formularze(odp.text) == [
        ("/logowanie/rejestracja/totp", ("csrf", "kod")),
        ("/logowanie/rejestracja/koniec", ("csrf",)),
    ]
    assert 'data-opcje="/logowanie/rejestracja/passkey/opcje"' in odp.text
    assert 'data-weryfikuj="/logowanie/rejestracja/passkey"' in odp.text


def test_kody_zapasowe_na_rejestracji_maja_stary_adres_zapisu(serwer: FastAPI, tmp_path: Path) -> None:
    konto_id = _konto_bez_skladnika(tmp_path)
    token = _sesja_rejestracji(tmp_path, konto_id)
    nowe = kody.nowe_kody()
    conn = konta.otworz(_baza(tmp_path))
    try:
        konta.zmien_dane_sesji(conn, sesje.skrot_tokenu(KLUCZ_SESJI, token), {"kody": list(nowe)})
    finally:
        conn.close()
    klient = _klient(serwer)
    _ustaw_sesje(klient, token)
    odp = klient.get("/logowanie/rejestracja")
    assert odp.status_code == 200
    formy = _formularze(odp.text)
    assert ("/logowanie/rejestracja/totp", ("csrf", "kod")) in formy
    assert ("/logowanie/rejestracja/koniec", ("csrf",)) in formy
    # Zapis kodów do pliku idzie zwykłym POST z csrf i kodami, bez zmiany adresu
    zapis = [pola for adres, pola in formy if adres == "/logowanie/rejestracja/kody/plik"]
    assert len(zapis) == 1
    assert "csrf" in zapis[0]
    assert "kod" in zapis[0]


def test_link_rejestracji_ma_stare_pola_i_adres(serwer: FastAPI, tmp_path: Path) -> None:
    conn = konta.otworz(_baza(tmp_path))
    try:
        link = konto_logowania.zaloz(conn, LOGIN, HASLO, teraz=T0 - timedelta(minutes=5))
    finally:
        conn.close()
    odp = _klient(serwer).get(f"/logowanie/link/{link.token}")
    assert odp.status_code == 200
    assert _formularze(odp.text) == [(f"/logowanie/link/{link.token}", ("csrf", "login", "haslo"))]


def test_logowanie_i_drugi_skladnik_maja_po_jednym_glownym_przycisku(serwer: FastAPI, tmp_path: Path) -> None:
    _konto_z_totp(tmp_path, totp.nowy_sekret())
    klient = _klient(serwer)
    csrf = _start(klient)
    assert len(_GLOWNY.findall(klient.get("/logowanie").text)) == 1
    _haslo(klient, csrf)
    assert len(_GLOWNY.findall(klient.get("/logowanie/drugi-skladnik").text)) == 1


def test_rejestracja_i_link_maja_po_jednym_glownym_przycisku_a_link_niewazny_zadnego(
    serwer: FastAPI, tmp_path: Path
) -> None:
    konto_id = _konto_bez_skladnika(tmp_path)
    klient = _klient(serwer)
    _ustaw_sesje(klient, _sesja_rejestracji(tmp_path, konto_id))
    assert len(_GLOWNY.findall(klient.get("/logowanie/rejestracja").text)) == 1

    conn = konta.otworz(_baza(tmp_path))
    try:
        wazny = konto_logowania.zaloz(conn, "piotr.zielinski", HASLO, teraz=T0 - timedelta(minutes=5))
        wygasly = konto_logowania.zaloz(conn, "ewa.kowal", HASLO, teraz=T0 - timedelta(minutes=16))
    finally:
        conn.close()
    assert len(_GLOWNY.findall(_klient(serwer).get(f"/logowanie/link/{wazny.token}").text)) == 1
    odp = _klient(serwer).get(f"/logowanie/link/{wygasly.token}")
    assert odp.status_code == 404
    assert _GLOWNY.findall(odp.text) == []


def test_kod_qr_rejestracji_ma_jasne_tlo_w_obu_motywach(serwer: FastAPI, tmp_path: Path) -> None:
    statyczne = Path(strona.__file__).parent / "statyczne"
    zmienne = (statyczne / "zmienne.css").read_text(encoding="utf-8")
    skladniki = (statyczne / "skladniki.css").read_text(encoding="utf-8")
    # Zmienna stoi tylko w `:root`, przed blokiem ciemnego motywu, więc ciemne bloki jej nie nadpisują i działa w obu
    assert zmienne.count("--kod-tlo:") == 1
    assert zmienne.index("--kod-tlo:") < zmienne.index("@media (prefers-color-scheme: dark)")
    jasny = re.search(r"--kod-tlo:\s*#([0-9A-Fa-f]{6});", zmienne)
    assert jasny is not None
    assert all(int(jasny.group(1)[i : i + 2], 16) >= 0xE0 for i in (0, 2, 4))
    assert re.search(r"\.qr \{[^}]*background: var\(--kod-tlo\)", skladniki)

    konto_id = _konto_bez_skladnika(tmp_path)
    klient = _klient(serwer)
    _ustaw_sesje(klient, _sesja_rejestracji(tmp_path, konto_id))
    assert '<div class="qr">' in klient.get("/logowanie/rejestracja").text
