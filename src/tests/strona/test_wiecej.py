"""Strona Więcej: grupy z ramy, wersja, motyw, zamknięcie programu i droga przez logowanie.

Dane są fikcyjne. Firma powstaje prawdziwym zakładaniem w katalogu tymczasowym, a rejestr operacji to prawdziwy rejestr.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from eliczydlo import __version__
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, ZalozFirme
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import wiecej
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.menu import adres_operacji
from eliczydlo.strona.operacje import podlacz_operacje
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kopia_okna import zapisz_kopie
from tests.atrapy.srodowisko import srodowisko_bez_operacji
from tests.silnik.przepisy_testowe import PrzepisyTestowe

# Poprawna suma kontrolna NIP-u, bo firma wchodzi do rejestru z tym numerem
NIP = "1122004005"
ADRES = "http://127.0.0.1:43127"
KLUCZ_SESJI = "klucz-sesji-wiecej"
CSRF = "csrf-wiecej"
MOTYW = "rdzen.motyw_ustaw"
# Serwer z konfiguracją i kluczami jak w testach logowania, żeby jego straż sesji działała bez skrótów
HOST = "eliczydlo.example"
ORIGIN_SERWERA = f"https://{HOST}"
KLUCZ_TOTP = bytes(range(32))
KLUCZ_SESJI_SERWERA = bytes(range(32, 64))


def _ustawienia(katalog: Path, tryb: Tryb = Tryb.LOKALNY) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=None,
        zegar=Zegar(),
    )


def _zapytanie(ust: UstawieniaStrony, firma_id: str) -> Request:
    aplikacja = FastAPI()
    aplikacja.state.ustawienia = ust
    stan: dict[str, object] = {"tozsamosc": Tozsamosc(osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF)}
    return Request({"type": "http", "app": aplikacja, "state": stan, "session": {}})


def _zaloz_firme(ust: UstawieniaStrony, katalog: Path, monkeypatch: pytest.MonkeyPatch) -> WpisFirmy:
    # Produkcyjna lista gotowych modułów jest pusta, więc zakładanie firmy w teście wymaga kompletu
    dom = katalog / NIP
    zalozenie = ZalozFirme(
        nip=NIP,
        nazwa=f"Firma {NIP}",
        forma=Forma.JDG,
        opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
        vat=StatusVat.ZWOLNIONY,
        data_rozpoczecia=date(2027, 1, 1),
        katalog=str(dom),
        status_cit=None,
        zaliczki_cit=None,
    )
    program = KontekstProgramu(
        katalog_danych=katalog,
        config=None,
        zegar=Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=UTC)),
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia=None,
    )
    podmien_gotowe(monkeypatch)
    usluga.firma_zaloz(program, zalozenie)
    wpis = WpisFirmy(id=NIP, nazwa=f"Firma {NIP}", config=(dom / "config.toml").resolve())
    dopisz_firme(ust.rejestr, wpis)
    return wpis


def _klient(ust: UstawieniaStrony, firma_id: str) -> TestClient:
    # Prawdziwy rejestr, bo pozycje Więcej i motyw to operacje programu, a nie atrapy tras
    sr = replace(srodowisko_bez_operacji(ust.rejestr.parent), rejestr=REJESTR)
    app = utworz(ust, sr)
    podlacz_operacje(app, ust, sr)
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF
    )
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


def _tresc_strony(html: str) -> str:
    # Sama treść ekranu, bo to ona ma działać bez skryptu i bez atrybutów hx
    return html[html.index('<main id="tresc"') : html.index("</main>")]


def _migawka(katalog: Path) -> dict[Path, bytes]:
    # Bajty każdego pliku: jakikolwiek zapis zmienia migawkę
    return {plik: plik.read_bytes() for plik in sorted(katalog.rglob("*")) if plik.is_file()}


def _serwer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    poswiadczenia = tmp_path / "poswiadczenia"
    poswiadczenia.mkdir()
    (poswiadczenia / "totp_klucz").write_text(KLUCZ_TOTP.hex(), encoding="ascii")
    (poswiadczenia / "sesja_klucz").write_text(KLUCZ_SESJI_SERWERA.hex(), encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(poswiadczenia))
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f'[strona]\nbaza_kont = "web.db"\norigin = "{ORIGIN_SERWERA}"\nrp_id = "{HOST}"\n',
        encoding="utf-8",
    )
    ust = UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=tmp_path / "podmioty.toml",
        config=cfg,
        origin=ORIGIN_SERWERA,
        stan=None,
        zegar=Zegar(),
    )
    return utworz(ust, srodowisko_bez_operacji(tmp_path), ekrany=())


def test_wiecej_bez_firmy_ma_wersje_motyw_i_zakoncz(tmp_path: Path) -> None:
    klient = _klient(_ustawienia(tmp_path), "")

    odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 200
    assert f"Wersja {__version__}" in odpowiedz.text
    assert f'href="{adres_operacji(MOTYW)}"' in odpowiedz.text
    assert "Zakończ program" in odpowiedz.text


def test_na_serwerze_wiecej_nie_ma_motywu_ani_zakonczenia(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, Tryb.SERWER)

    tekst = wiecej._wiecej(_zapytanie(ust, "")).body.decode(encoding="utf-8")

    assert f"Wersja {__version__}" in tekst
    assert adres_operacji(MOTYW) not in tekst
    assert "Zmień motyw" not in tekst
    assert "Zakończ program" not in tekst


def test_w_kopii_wiecej_nie_ma_motywu_i_nic_nie_zapisuje(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    zapisz_kopie(tmp_path)
    przed = _migawka(tmp_path)

    odpowiedz = wiecej._wiecej(_zapytanie(ust, ""))

    assert adres_operacji(MOTYW) not in odpowiedz.body.decode(encoding="utf-8")
    assert _migawka(tmp_path) == przed


def test_kazda_pozycja_wiecej_ma_dzialajacy_adres(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _zaloz_firme(ust, tmp_path, monkeypatch)
    ramy: list[Rama] = []
    zbuduj = wiecej.zbuduj_rame

    def zapamietaj(request: Request, ustawienia: UstawieniaStrony, k: Kontekst | None) -> Rama:
        rama = zbuduj(request, ustawienia, k)
        ramy.append(rama)
        return rama

    monkeypatch.setattr(wiecej, "zbuduj_rame", zapamietaj)
    klient = _klient(ust, NIP)

    odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 200
    pozycje = [pozycja for grupa in ramy[-1].wiecej for pozycja in grupa.pozycje]
    assert pozycje, "Więcej bez pozycji nie sprawdza nic"
    for pozycja in pozycje:
        if pozycja.powod:
            # Zablokowana pozycja nie jest odnośnikiem, tylko tekstem z powodem
            assert f'href="{pozycja.adres}"' not in odpowiedz.text
            continue
        assert klient.get(pozycja.adres).status_code == 200, pozycja.adres
    assert klient.get(adres_operacji(MOTYW)).status_code == 200


def test_wiecej_z_firma_dziala_bez_javascriptu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _zaloz_firme(ust, tmp_path, monkeypatch)
    klient = _klient(ust, NIP)

    tresc = _tresc_strony(klient.get("/wiecej").text)

    assert "hx-" not in tresc and "<script" not in tresc
    assert f'href="{adres_operacji(MOTYW)}"' in tresc
    # Odnośnik motywu wskazuje zwykłą stronę operacji, którą przeglądarka otworzy bez skryptu
    assert klient.get(adres_operacji(MOTYW)).status_code == 200


def test_bez_sesji_wiecej_idzie_na_logowanie(tmp_path: Path) -> None:
    app = utworz(_ustawienia(tmp_path), srodowisko_bez_operacji(tmp_path), ekrany=())

    with TestClient(app, base_url=ADRES, follow_redirects=False) as klient:
        odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/logowanie"


def test_bez_sesji_na_serwerze_wiecej_idzie_na_logowanie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _serwer(tmp_path, monkeypatch)

    with TestClient(app, base_url=ORIGIN_SERWERA, follow_redirects=False) as klient:
        odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/logowanie"
