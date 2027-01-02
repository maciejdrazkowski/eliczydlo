"""Firma w sesji strony: rejestr, zamiana sesji na config i bazę, straż przed bazą.

Dane są fikcyjne. Rejestr i configi powstają w katalogu tymczasowym, bo rejestr to
prawdziwy spis firm właściciela, którego testy nie mogą dotykać.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shlex
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.responses import Response

from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, ZalozFirme
from eliczydlo.okno_plik import PLIK_OKNA
from eliczydlo.operacje.cli import zbuduj_parser
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.przeniesienie import blokada
from eliczydlo.silnik import baza as pakiet_baza
from eliczydlo.silnik.baza import migruj, otworz, stan_pliku
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY, NAZWA_ZNACZNIKA
from eliczydlo.strona import firmy
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.firmy import (
    config_zadania,
    configi_do_zadan,
    Dostep,
    dostep,
    firmy as lista_firm,
    przekierowanie_firmy,
    srodowisko_strony,
)
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.operacje import podlacz_operacje
from tests.atrapy.kopia_okna import zapisz_kopie
from tests.atrapy.srodowisko import srodowisko_bez_operacji
from eliczydlo.strona.lokalna import SesjeLokalne
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.gotowosc import podmien_gotowe
from tests.silnik.przepisy_testowe import PrzepisyTestowe

# Poprawna suma kontrolna NIP-u, bo rejestr trzyma NIP jako klucz firmy.
NIP_A = "1122004005"
NIP_B = "1234563218"
NIP_SPOZA_REJESTRU = "1122004011"
KLUCZ_SESJI = "klucz-sesji-firm"
CSRF = "csrf-firm"
ADRES = "http://127.0.0.1:43127"


def _ustawienia(katalog: Path, tryb: Tryb = Tryb.LOKALNY) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=Zegar(),
    )


def _zapytanie(ust: UstawieniaStrony, firma_id: str | None) -> Request:
    aplikacja = FastAPI()
    aplikacja.state.ustawienia = ust
    stan: dict[str, object] = {}
    if firma_id is not None:
        stan["tozsamosc"] = Tozsamosc(osoba="jan", firma_id=firma_id, csrf="token")
    # Starlette czyta `query_string` przy każdym `query_params`, a przeglądarka zawsze go podaje
    return Request({"type": "http", "app": aplikacja, "state": stan, "session": {}, "query_string": b""})


def _migrowana_baza(sciezka: Path) -> None:
    conn = otworz(sciezka)
    try:
        migruj(conn, teraz=datetime(2026, 12, 31, 12, tzinfo=UTC))
    finally:
        conn.close()


def _dodaj_firme(ust: UstawieniaStrony, katalog: Path, nip: str, stan: str) -> WpisFirmy:
    """Zakłada firmę w katalogu o podanym stanie i dopisuje ją do rejestru."""
    dom = katalog / nip
    dom.mkdir(parents=True)
    config = dom / "config.toml"
    config.write_text(f'[firma]\nnip = "{nip}"\n[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    stara = dom / "eliczydlo.db"
    nowa = dom / NAZWA_NOWEJ_BAZY
    if stan == "STARA":
        stara.write_bytes(b"")
    elif stan == "NOWA_AKTUALNA":
        _migrowana_baza(nowa)
    elif stan == "NOWA_BEZ_MIGRACJI":
        sqlite3.connect(nowa).close()
    elif stan == "USZKODZONA":
        nowa.write_bytes(b"to nie jest baza sqlite" * 100)
    elif stan == "ZAGUBIONA":
        (dom / NAZWA_ZNACZNIKA).write_text('{"stan": "przelaczono"}', encoding="utf-8")
    elif stan == "BRAK":
        pass
    else:
        raise ValueError(stan)
    wpis = WpisFirmy(id=nip, nazwa=f"Firma {nip}", config=config.resolve())
    dopisz_firme(ust.rejestr, wpis)
    return wpis


def test_brak_rejestru_to_pusta_lista(tmp_path: Path) -> None:
    assert lista_firm(_ustawienia(tmp_path)) == ()


def test_uszkodzony_rejestr_to_odmowa_z_nazwa_pliku(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    ust.rejestr.write_text("[[podmiot\n", encoding="utf-8")
    with pytest.raises(Odmowa) as blad:
        lista_firm(ust)
    assert blad.value.kod == "strona.rejestr_nieczytelny"
    assert str(ust.rejestr) in blad.value.komunikat


def test_zdublowany_nip_w_rejestrze_to_odmowa(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    wpis = """[[podmiot]]
entity_id = "1122004005"
nazwa = "Firma"
config = "/fikcyjne/config.toml"
"""
    ust.rejestr.write_text(wpis * 2, encoding="utf-8")
    with pytest.raises(Odmowa) as blad:
        lista_firm(ust)
    assert blad.value.kod == "strona.rejestr_nieczytelny"


def test_dopisanie_tego_samego_nip_daje_odmowe(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "STARA")
    with pytest.raises(Odmowa) as blad:
        dopisz_firme(
            ust.rejestr,
            WpisFirmy(id=NIP_A, nazwa="Inna", config=(tmp_path / "inna.toml").resolve()),
        )
    assert blad.value.kod == "strona.firma_juz_w_rejestrze"


def test_zapis_rejestru_zachowuje_nazwe_z_cudzyslowem_i_ukosnikiem(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    nazwa = 'Firma "Próbna" \\ dane'
    config = (tmp_path / "konfig" / "config.toml").resolve()
    dopisz_firme(ust.rejestr, WpisFirmy(id=NIP_A, nazwa=nazwa, config=config))
    wpisy = lista_firm(ust)
    assert wpisy == (WpisFirmy(id=NIP_A, nazwa=nazwa, config=config),)


def test_config_bez_bazy_daje_odmowe_a_nie_wyjatek(tmp_path: Path) -> None:
    # Config bez `baza_danych` nie ma skąd wziąć bazy, więc straż odsyła odmową, a nie wyjątkiem (500)
    config = tmp_path / "config.toml"
    config.write_text("[sciezki]\n", encoding="utf-8")
    wpis = WpisFirmy(id=NIP_A, nazwa="Bez bazy", config=config.resolve())

    with pytest.raises(Odmowa) as blad:
        firmy.przekierowanie_firmy(wpis)

    assert blad.value.kod == "config.brak_bazy"


def test_id_firmy_to_nip_z_rejestru_a_nie_podmiot_id(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    wpis = _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    assert [w.id for w in lista_firm(ust)] == [NIP_A]
    assert config_zadania(_zapytanie(ust, NIP_A)) == wpis.config


def test_zapis_po_przejsciu_trafia_do_bazy_b(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "NOWA_AKTUALNA")
    katalog = tmp_path.resolve()
    dostep_a = dostep(_zapytanie(ust, NIP_A))
    dostep_b = dostep(_zapytanie(ust, NIP_B))
    assert dostep_a.baza == katalog / NIP_A / NAZWA_NOWEJ_BAZY
    assert dostep_b.baza == katalog / NIP_B / NAZWA_NOWEJ_BAZY
    assert dostep_b.baza != dostep_a.baza


def test_zadanie_zlecone_dla_a_konczy_sie_w_a(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    wpis_a = _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "NOWA_AKTUALNA")
    zlecone = config_zadania(_zapytanie(ust, NIP_A))
    # Sesja przeszła na B, a zadanie zlecone dla A nadal wskazuje config A.
    assert config_zadania(_zapytanie(ust, NIP_B)) != zlecone
    assert zlecone == wpis_a.config


def test_firma_spoza_rejestru_daje_odmowe_w_konfigu(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    with pytest.raises(Odmowa) as blad:
        config_zadania(_zapytanie(ust, NIP_SPOZA_REJESTRU))
    assert blad.value.kod == "strona.firma_spoza_rejestru"


def test_firma_spoza_rejestru_daje_409_przy_wyborze(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    zapisane: list[tuple[str, int]] = []

    def falszywa_odmowa(request: Request, opis: OpisOdmowy, status: int) -> Response:
        zapisane.append((opis.kod, status))
        return Response(status_code=status)

    monkeypatch.setattr(firmy, "strona_odmowy", falszywa_odmowa)
    odpowiedz = asyncio.run(firmy.wybierz_firme(_zapytanie(ust, None), id=NIP_SPOZA_REJESTRU))
    assert odpowiedz.status_code == 409
    assert zapisane == [("strona.firma_spoza_rejestru", 409)]


def test_sesja_bez_firmy_mowi_ze_zadna_nie_jest_otwarta(tmp_path: Path) -> None:
    # Sesja bez firmy to nie jest firma spoza rejestru: komunikat wskazuje otwarcie firmy z listy
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    with pytest.raises(Odmowa) as blad:
        firmy._wpis_z_sesji(_zapytanie(ust, ""))
    assert blad.value.kod == "strona.firma_nieotwarta"
    assert "nie jest otwarta" in blad.value.komunikat
    assert "Otwórz firmę" in blad.value.co_dalej


def test_firma_spoza_rejestru_ma_komunikat_o_braku_w_rejestrze(tmp_path: Path) -> None:
    # Numer, którego nie ma w rejestrze, nie jest tym samym co firma nieotwarta
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    with pytest.raises(Odmowa) as blad:
        firmy._wpis_z_sesji(_zapytanie(ust, NIP_SPOZA_REJESTRU))
    assert blad.value.kod == "strona.firma_spoza_rejestru"
    assert "nie jest w rejestrze firm" in blad.value.komunikat


def _zalogowany(ust: UstawieniaStrony, firma_id: str) -> tuple[TestClient, FastAPI]:
    # Sesja w magazynie aplikacji, tak jak ją zakłada logowanie; klient ma ciasteczko i adres programu
    app = utworz(ust, srodowisko_bez_operacji(ust.rejestr.parent), ekrany=())
    sesje = cast("dict[str, Tozsamosc]", app.state.sesje)
    sesje[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF)
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), KLUCZ_SESJI, domain="127.0.0.1")
    return klient, app


def _sesja(app: FastAPI) -> Tozsamosc:
    return cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI]


def test_wybor_firmy_wiaze_sesje_i_zmienia_token(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "STARA")
    klient, app = _zalogowany(ust, NIP_A)

    odpowiedz = klient.post(f"/firmy/{NIP_B}/otworz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/firmy/{NIP_B}/nowe-ksiegi"
    assert _sesja(app).firma_id == NIP_B
    # Token jest związany z firmą, więc nowa firma dostaje nowy
    assert _sesja(app).csrf != CSRF


def test_formularz_firmy_a_po_przejsciu_na_b_daje_403(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "NOWA_AKTUALNA")
    klient, app = _zalogowany(ust, NIP_A)
    assert klient.post(f"/firmy/{NIP_B}/otworz", data={"csrf": CSRF}).status_code == 303

    # Formularz wysłany z tokenem firmy A, już po przejściu na B
    odpowiedz = klient.post(f"/firmy/{NIP_A}/otworz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 403
    assert "Formularz jest z poprzedniej sesji. Nic nie zapisano." in odpowiedz.text
    assert _sesja(app).firma_id == NIP_B


def test_obcy_origin_przy_wyborze_firmy_daje_403(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "NOWA_AKTUALNA")
    klient, app = _zalogowany(ust, NIP_A)

    obcy = klient.post(
        f"/firmy/{NIP_B}/otworz", data={"csrf": CSRF}, headers={"Origin": "http://obcy.example"}
    )
    assert obcy.status_code == 403
    assert _sesja(app).firma_id == NIP_A

    wlasny = klient.post(f"/firmy/{NIP_B}/otworz", data={"csrf": CSRF}, headers={"Origin": ADRES})
    assert wlasny.status_code == 303


def test_id_spoza_rejestru_przez_trase_daje_409(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    klient, app = _zalogowany(ust, NIP_A)

    odpowiedz = klient.post(f"/firmy/{NIP_SPOZA_REJESTRU}/otworz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 409
    assert _sesja(app).firma_id == NIP_A


def test_lista_firm_pokazuje_stan_i_nie_otwiera_bazy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "STARA")
    klient, _app = _zalogowany(ust, NIP_A)

    def zakaz(*_args: object, **_kwargs: object) -> sqlite3.Connection:
        raise AssertionError("lista firm nie może otwierać bazy")

    monkeypatch.setattr(stan_pliku, "otworz", zakaz)
    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 200
    assert f"Firma {NIP_A}" in odpowiedz.text
    assert f"Firma {NIP_B}" in odpowiedz.text
    assert "Księgi w nowym programie." in odpowiedz.text
    assert "Księgi w starym programie." in odpowiedz.text


def test_lista_firm_bez_configu_pokazuje_firme_i_nie_pada(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    (tmp_path / NIP_A / "config.toml").unlink()
    klient, _app = _zalogowany(ust, NIP_A)

    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 200
    assert f"Firma {NIP_A}" in odpowiedz.text
    assert "Ta firma jest w rejestrze, ale jej configu nie znaleziono." in odpowiedz.text


def test_uszkodzony_rejestr_na_liscie_to_odmowa(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    ust.rejestr.write_text("[[podmiot\n", encoding="utf-8")
    klient, _app = _zalogowany(ust, NIP_A)

    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 409
    assert "Nie udało się odczytać rejestru firm" in odpowiedz.text


def test_pusty_rejestr_pokazuje_pusta_liste(tmp_path: Path) -> None:
    klient, _app = _zalogowany(_ustawienia(tmp_path), NIP_A)

    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 200
    assert "Brak firm w rejestrze." in odpowiedz.text


def test_firma_dopisana_w_trakcie_pracy_pojawia_sie_w_zadaniach(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    assert configi_do_zadan(ust) == ()
    wpis = _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    assert configi_do_zadan(ust) == (wpis.config,)


def test_firma_stara_nie_trafia_do_configi_do_zadan(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "STARA")
    assert configi_do_zadan(ust) == ()
    # Config firmy STARA nadal jest dostępny dla sesji, bo straż kieruje ją gdzie indziej.
    assert config_zadania(_zapytanie(ust, NIP_A)).name == "config.toml"


def test_lista_firm_nie_otwiera_bazy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")

    def zakaz(*_args: object, **_kwargs: object) -> sqlite3.Connection:
        raise AssertionError("lista firm nie może otwierać bazy")

    monkeypatch.setattr(stan_pliku, "otworz", zakaz)
    assert len(lista_firm(ust)) == 1
    assert len(configi_do_zadan(ust)) == 1


@pytest.mark.parametrize(
    ("stan", "oczekiwane"),
    [
        ("NOWA_AKTUALNA", None),
        ("STARA", f"/firmy/{NIP_A}/nowe-ksiegi"),
        ("NOWA_BEZ_MIGRACJI", f"/firmy/{NIP_A}/nowe-ksiegi"),
        ("ZAGUBIONA", f"/firmy/{NIP_A}/awaria"),
        ("BRAK", f"/firmy/{NIP_A}/awaria"),
        ("USZKODZONA", f"/firmy/{NIP_A}/awaria"),
    ],
)
def test_straz_firmy_odsyla_zgodnie_ze_stanem(
    tmp_path: Path, stan: str, oczekiwane: str | None
) -> None:
    ust = _ustawienia(tmp_path)
    wpis = _dodaj_firme(ust, tmp_path, NIP_A, stan)
    assert przekierowanie_firmy(wpis) == oczekiwane


def test_straz_firmy_odsyla_na_awarie_przy_bazie_nowszej_niz_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    wpis = _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")

    def nowsza(_conn: sqlite3.Connection) -> tuple[str, ...]:
        raise Odmowa(
            kod="baza.nowsza_niz_program",
            komunikat="Baza jest nowsza niż program.",
            co_dalej="Zainstaluj nowszy program.",
        )

    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", nowsza)
    assert przekierowanie_firmy(wpis) == f"/firmy/{NIP_A}/awaria"


def test_dostep_w_kopii_jest_tylko_do_odczytu(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    kopia = zapisz_kopie(tmp_path)
    wynik = dostep(_zapytanie(ust, NIP_A))
    assert wynik.tylko_odczyt is True
    assert wynik.powod != ""
    # Baza firmy z configu nie istnieje, a dostęp wskazuje plik kopii
    assert wynik.baza == kopia


def test_dostep_w_kopii_bez_kopii_to_odmowa(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    with pytest.raises(Odmowa) as blad:
        dostep(_zapytanie(ust, NIP_A))
    assert blad.value.kod == "strona.brak_kopii"


def test_dostep_firmy_stara_wskazuje_plik_nowych_ksiag(tmp_path: Path) -> None:
    # Sesja otwiera przez `sr.baza` plik nowych ksiąg w każdym stanie, więc `dostep` musi wskazywać ten sam plik.
    # Wcześniej test oczekiwał starego pliku, czyli pliku, którego operacja nie otwiera.
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "STARA")
    wynik = dostep(_zapytanie(ust, NIP_A))
    katalog = tmp_path.resolve()
    assert wynik == Dostep(
        config=katalog / NIP_A / "config.toml",
        baza=katalog / NIP_A / NAZWA_NOWEJ_BAZY,
        tylko_odczyt=False,
        powod="",
    )


def _zapis(request: Request) -> JSONResponse:
    # Trasa operacji w teście: oddaje bazę, którą sesja otwiera przez środowisko strony (`sr.baza`)
    sr = request.app.state.srodowisko
    return JSONResponse({"baza": str(sr.baza(dostep(request).config))})


def _ok(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


def _klient_lokalny(ust: UstawieniaStrony) -> TestClient:
    # Zalogowanie to założenie sesji z biletu tym samym kodem, którego używa strona lokalna
    app = utworz(ust, srodowisko_bez_operacji(ust.rejestr.parent), ekrany=())
    app.add_api_route("/op/test/zapis", _zapis, methods=["POST"])
    app.add_api_route("/op/przeniesienie/test", _ok, methods=["POST"])
    app.add_api_route("/op/rdzen/kopia_sprawdz_plik", _ok, methods=["POST"])
    klucz = SesjeLokalne(cast("dict[str, Tozsamosc]", app.state.sesje)).otworz("Anna Testowa", "")
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), klucz, domain="127.0.0.1")
    return klient


def _token_strony(klient: TestClient) -> str:
    # Token bierze się z formularza na stronie, tak jak robi to przeglądarka
    odpowiedz = klient.get("/firmy")
    assert odpowiedz.status_code == 200
    dopasowanie = re.search(r'name="csrf" value="([^"]+)"', odpowiedz.text)
    assert dopasowanie is not None
    return dopasowanie.group(1)


def test_droga_lokalna_zapis_w_a_przejscie_na_b_i_stary_formularz_odpada(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "NOWA_AKTUALNA")
    katalog = tmp_path.resolve()
    klient = _klient_lokalny(ust)

    # Sesja bez firmy: formularz wyboru firmy przechodzi
    odpowiedz = klient.post(f"/firmy/{NIP_A}/otworz", data={"csrf": _token_strony(klient)})
    assert odpowiedz.status_code == 303

    # Zapis w firmie A trafia do bazy A
    token_a = _token_strony(klient)
    odpowiedz = klient.post("/op/test/zapis", data={"csrf": token_a})
    assert odpowiedz.status_code == 200
    assert odpowiedz.json() == {"baza": str(katalog / NIP_A / NAZWA_NOWEJ_BAZY)}

    # Przejście na B daje nowy token, a formularz z firmy A przestaje przechodzić
    assert klient.post(f"/firmy/{NIP_B}/otworz", data={"csrf": token_a}).status_code == 303
    odpowiedz = klient.post("/op/test/zapis", data={"csrf": token_a})
    assert odpowiedz.status_code == 403
    assert "Formularz jest z poprzedniej sesji. Nic nie zapisano." in odpowiedz.text
    assert klient.post(f"/firmy/{NIP_A}/otworz", data={"csrf": token_a}).status_code == 403

    # Zapis z formularza firmy B trafia do bazy B
    odpowiedz = klient.post("/op/test/zapis", data={"csrf": _token_strony(klient)})
    assert odpowiedz.status_code == 200
    assert odpowiedz.json() == {"baza": str(katalog / NIP_B / NAZWA_NOWEJ_BAZY)}


def test_operacja_bez_firmy_idzie_na_wybor_firmy(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    klient = _klient_lokalny(ust)

    odpowiedz = klient.post("/op/test/zapis", data={"csrf": _token_strony(klient)})

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/firmy"


def test_przeniesienie_nie_wymaga_firmy_w_sesji(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    klient = _klient_lokalny(ust)

    odpowiedz = klient.post("/op/przeniesienie/test", data={"csrf": _token_strony(klient)})

    assert odpowiedz.status_code == 200


def test_firma_zagubiona_odsyla_operacje_na_awarie_a_kopia_sprawdz_przechodzi(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "ZAGUBIONA")
    klient = _klient_lokalny(ust)
    assert klient.post(f"/firmy/{NIP_A}/otworz", data={"csrf": _token_strony(klient)}).status_code == 303

    odpowiedz = klient.post("/op/test/zapis", data={"csrf": _token_strony(klient)})
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/firmy/{NIP_A}/awaria"

    odpowiedz = klient.post("/op/rdzen/kopia_sprawdz_plik", data={"csrf": _token_strony(klient)})
    assert odpowiedz.status_code == 200


BAZA_AKTUALIZUJ = "/op/rdzen/baza_aktualizuj"
ID_POLECENIA = "0123456789abcdef0123456789abcdef"
# Polecenie z porady: moduł i operacja, potem `--config` w cudzysłowie, tak jak je wypisuje program
PORADA_Z_CONFIGIEM = r'eliczydlo (przeniesienie \w+ --config "[^"]+")'


def _dodaj_firme_do_migracji(
    ust: UstawieniaStrony, katalog: Path, nip: str, monkeypatch: pytest.MonkeyPatch
) -> WpisFirmy:
    """Firma założona programem, której baza czeka na jedną dodatkową migrację.

    Migracja idzie tą samą drogą co prawdziwe, więc aktualizacja stosuje ją na bazie firmy.
    """
    dom = katalog / nip
    zalozenie = ZalozFirme(
        nip=nip,
        nazwa=f"Firma {nip}",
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
    # Produkcyjna lista gotowych modułów jest pusta, więc zakładanie firmy w teście wymaga kompletu
    podmien_gotowe(monkeypatch)
    usluga.firma_zaloz(program, zalozenie)
    wpis = WpisFirmy(id=nip, nazwa=f"Firma {nip}", config=(dom / "config.toml").resolve())
    dopisz_firme(ust.rejestr, wpis)
    tresc = "CREATE TABLE probna_aktualizacji (id INTEGER PRIMARY KEY);\n"
    probna = pakiet_baza._Migracja(
        numer=9999,
        nazwa="9999_probna_aktualizacji.sql",
        sha256=hashlib.sha256(tresc.encode("utf-8")).hexdigest(),
        tresc=tresc,
    )
    wszystkie = pakiet_baza._pliki_migracji()
    monkeypatch.setattr(pakiet_baza, "_pliki_migracji", lambda: (*wszystkie, probna))
    return wpis


def _klient_z_operacjami(ust: UstawieniaStrony, firma_id: str) -> TestClient:
    # Prawdziwy rejestr, bo aktualizacja bazy to operacja programu, a nie atrapa trasy
    sr = replace(srodowisko_bez_operacji(ust.rejestr.parent), rejestr=REJESTR)
    if ust.tryb is Tryb.KOPIA:
        sr = srodowisko_strony(ust, sr)
    app = utworz(ust, sr)
    podlacz_operacje(app, ust, sr)
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF
    )
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


@pytest.mark.parametrize(
    ("stan", "oczekiwane"),
    [
        ("STARA", f"/firmy/{NIP_A}/nowe-ksiegi"),
        ("BRAK", f"/firmy/{NIP_A}/awaria"),
        ("ZAGUBIONA", f"/firmy/{NIP_A}/awaria"),
        ("USZKODZONA", f"/firmy/{NIP_A}/awaria"),
    ],
)
def test_aktualizacja_bazy_przekierowuje_pozostale_stany_firmy(
    tmp_path: Path, stan: str, oczekiwane: str
) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, stan)
    klient = _klient_z_operacjami(ust, NIP_A)

    odpowiedz = klient.post(BAZA_AKTUALIZUJ, data={"csrf": CSRF, "id_polecenia": ID_POLECENIA})

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == oczekiwane


def test_aktualizacja_bazy_otwiera_sie_i_wykonuje_przy_bazie_do_aktualizacji(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    wpis = _dodaj_firme_do_migracji(ust, tmp_path, NIP_A, monkeypatch)
    klient = _klient_z_operacjami(ust, NIP_A)
    assert przekierowanie_firmy(wpis) == f"/firmy/{NIP_A}/nowe-ksiegi"

    assert klient.get(BAZA_AKTUALIZUJ).status_code == 200

    odpowiedz = klient.post(BAZA_AKTUALIZUJ, data={"csrf": CSRF, "id_polecenia": ID_POLECENIA})

    assert odpowiedz.status_code == 200
    assert "Zastosowano migracje" in odpowiedz.text
    assert przekierowanie_firmy(wpis) is None


def test_inna_operacja_przy_bazie_do_aktualizacji_dalej_przekierowuje(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme_do_migracji(ust, tmp_path, NIP_A, monkeypatch)
    klient = _klient_z_operacjami(ust, NIP_A)

    odpowiedz = klient.post("/op/rdzen/kopia_zrob", data={"csrf": CSRF, "id_polecenia": ID_POLECENIA})

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/firmy/{NIP_A}/nowe-ksiegi"


def test_aktualizacja_bazy_w_kopii_dalej_dostaje_409(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    _dodaj_firme_do_migracji(ust, tmp_path, NIP_A, monkeypatch)
    zapisz_kopie(tmp_path)
    klient = _klient_z_operacjami(ust, NIP_A)

    odpowiedz = klient.post(BAZA_AKTUALIZUJ, data={"csrf": CSRF, "id_polecenia": ID_POLECENIA})

    assert odpowiedz.status_code == 409
    assert "Ta firma jest tylko do odczytu" in odpowiedz.text


def test_porada_przelaczenia_podaje_polecenia_ktore_cli_przyjmuje(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    wpis = _dodaj_firme(ust, tmp_path, NIP_A, "STARA")
    opis = firmy._powod_zatrzymania(wpis)
    assert opis is not None

    polecenia = re.findall(PORADA_Z_CONFIGIEM, opis.co_dalej)

    # Zgoda jest krokiem między sprawdzeniem a przełączeniem, bez niego przełączenie odmawia
    assert [shlex.split(polecenie)[1] for polecenie in polecenia] == ["sprawdz", "zatwierdz", "wykonaj"]
    for polecenie in polecenia:
        ns = zbuduj_parser(REJESTR).parse_args(shlex.split(polecenie))
        assert ns.config == wpis.config


def _otworz_firme(ust: UstawieniaStrony, firma_id: str, monkeypatch: pytest.MonkeyPatch) -> Response:
    # Zmiana firmy w sesji ma własne testy, a tu sprawdzamy tylko to, co dzieje się przy otwarciu firmy
    monkeypatch.setattr(firmy, "zmien_firme", lambda _request, _firma_id: None)
    return asyncio.run(firmy.wybierz_firme(_zapytanie(ust, None), id=firma_id))


def test_otwarcie_firmy_w_nowych_ksiegach_dopisuje_brakujacy_znacznik(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    znacznik = tmp_path / NIP_A / NAZWA_ZNACZNIKA
    assert not znacznik.exists()

    odpowiedz = _otworz_firme(ust, NIP_A, monkeypatch)

    assert odpowiedz.status_code == 303
    assert json.loads(znacznik.read_text(encoding="utf-8"))["stan"] == "przelaczono"


def test_otwarcie_firmy_nie_przepisuje_znacznika_przelaczono(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    znacznik = tmp_path / NIP_A / NAZWA_ZNACZNIKA
    # Zapis w innym formacie niż ten, który program pisze, zdradziłby przepisanie pliku.
    znacznik.write_text('{"stan": "przelaczono"}', encoding="utf-8")
    przed = znacznik.read_bytes()

    _otworz_firme(ust, NIP_A, monkeypatch)

    assert znacznik.read_bytes() == przed


def test_otwarcie_firmy_w_trybie_kopia_nie_zapisuje_znacznika(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Kopia jest tylko do odczytu, a config w niej może wskazywać cudzy dysk
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")

    odpowiedz = _otworz_firme(ust, NIP_A, monkeypatch)

    assert odpowiedz.status_code == 303
    assert not (tmp_path / NIP_A / NAZWA_ZNACZNIKA).exists()


def test_blad_zapisu_znacznika_nie_przerywa_otwarcia_firmy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")

    def zepsuty(_stara: Path) -> None:
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr(blokada, "uzupelnij_znacznik", zepsuty)

    with caplog.at_level(logging.WARNING):
        odpowiedz = _otworz_firme(ust, NIP_A, monkeypatch)

    assert odpowiedz.status_code == 303
    assert "brak miejsca na dysku" in caplog.text


# Lista firm: szukanie od sześciu firm, znak otwartej firmy, tryb kopii i obsługa bez skryptu

WAGI_NIP = (6, 5, 7, 2, 3, 4, 5, 6, 7)


def _nip_fikcyjny(numer: int) -> str:
    # Suma kontrolna musi się zgadzać, bo rejestr przyjmuje tylko takie NIP-y. Reszta 10 znaczy, że numer NIP-u nie ma.
    while True:
        cyfry = f"{numer:09d}"
        kontrola = sum(waga * int(cyfra) for waga, cyfra in zip(WAGI_NIP, cyfry, strict=True)) % 11
        if kontrola != 10:
            return f"{cyfry}{kontrola}"
        numer += 1


def _szesc_nipow() -> list[str]:
    # Odstęp 100 między numerami: poprawka sumy kontrolnej nie może zderzyć dwóch firm
    nipy = [_nip_fikcyjny(112200000 + 100 * indeks) for indeks in range(6)]
    assert len(set(nipy)) == 6
    return nipy


def _tresc_strony(html: str) -> str:
    # Sama treść ekranu, bez ramy i bloku skryptów w nagłówku
    return html[html.index('<main id="tresc"') : html.index("</main>")]


def _migawka(katalog: Path) -> dict[Path, bytes]:
    # Bajty każdego pliku: jakikolwiek zapis zmienia migawę
    return {plik: plik.read_bytes() for plik in sorted(katalog.rglob("*")) if plik.is_file()}


def test_lista_firm_bez_otwierania_baz_bez_formy_i_liczby_spraw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "STARA")
    klient, _app = _zalogowany(ust, NIP_A)

    def zakaz(*_args: object, **_kwargs: object) -> sqlite3.Connection:
        raise AssertionError("lista firm nie może otwierać bazy")

    monkeypatch.setattr(sqlite3, "connect", zakaz)
    monkeypatch.setattr(stan_pliku, "otworz", zakaz)
    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 200
    # Forma i liczba spraw wymagają otwarcia bazy, więc lista ich nie pokazuje
    for slowo in ("JDG", "spółka", "ryczałt", "KPiR", "spraw", "czeka"):
        assert slowo not in odpowiedz.text, slowo
    # Znak otwartej firmy stoi tylko przy firmie z sesji
    assert re.search(r'<li aria-current="true">(?:(?!</li>).)*NIP ' + NIP_A + r"\.", odpowiedz.text, re.S)
    assert odpowiedz.text.count('class="otwarta"') == 1


def test_pole_szukania_stoi_od_szesciu_firm(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    nipy = _szesc_nipow()
    for nip in nipy[:5]:
        _dodaj_firme(ust, tmp_path, nip, "NOWA_AKTUALNA")
    klient, _app = _zalogowany(ust, nipy[0])

    assert 'name="szukaj"' not in klient.get("/firmy").text

    _dodaj_firme(ust, tmp_path, nipy[5], "NOWA_AKTUALNA")
    assert 'name="szukaj"' in klient.get("/firmy").text


def test_szukanie_po_nazwie_i_nip_z_myslnikami_filtruje_liste(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    nipy = _szesc_nipow()
    for nip in nipy:
        _dodaj_firme(ust, tmp_path, nip, "NOWA_AKTUALNA")
    klient, _app = _zalogowany(ust, nipy[0])

    po_nip = klient.get("/firmy", params={"szukaj": nipy[2]}).text
    assert f"NIP {nipy[2]}." in po_nip
    assert f"NIP {nipy[1]}." not in po_nip

    po_nazwie = klient.get("/firmy", params={"szukaj": f"FIRMA {nipy[4]}"}).text
    assert f"NIP {nipy[4]}." in po_nazwie
    assert f"NIP {nipy[3]}." not in po_nazwie

    z_myslnikami = f"{nipy[2][:3]}-{nipy[2][3:7]}-{nipy[2][7:9]}-{nipy[2][9:]}"
    assert f"NIP {nipy[2]}." in klient.get("/firmy", params={"szukaj": z_myslnikami}).text

    brak = klient.get("/firmy", params={"szukaj": "zzz"}).text
    assert "nie pasuje" in brak
    assert 'href="/firmy"' in brak


def test_formularz_szukania_wysyla_na_liste_firm(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    nipy = _szesc_nipow()
    for nip in nipy:
        _dodaj_firme(ust, tmp_path, nip, "NOWA_AKTUALNA")
    klient, _app = _zalogowany(ust, nipy[0])

    tekst = klient.get("/firmy").text

    # Bez action przeglądarka wysłałaby GET na stronę, z której formularz otwarto, a nie na listę firm
    assert 'action="/firmy" role="search"' in tekst


def test_nip_dopasowuje_sie_tylko_przy_samych_cyfrach_spacjach_i_myslnikach(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    nipy = _szesc_nipow()
    for nip in nipy:
        _dodaj_firme(ust, tmp_path, nip, "NOWA_AKTUALNA")
    klient, _app = _zalogowany(ust, nipy[0])

    # Litery razem z cyframi to tekst szukany w nazwie, a nie NIP, więc cyfry z niego nie wskazują firmy
    z_litera = klient.get("/firmy", params={"szukaj": f"abc {nipy[2][:6]}"}).text
    assert "nie pasuje" in z_litera
    assert f"NIP {nipy[2]}." not in z_litera
    # Same cyfry ze spacją to NIP, który dopasowuje się po cyfrach
    ze_spacja = klient.get("/firmy", params={"szukaj": f"{nipy[2][:3]} {nipy[2][3:]}"}).text
    assert f"NIP {nipy[2]}." in ze_spacja


def test_wybor_firmy_z_listy_dziala_bez_javascriptu(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "STARA")
    klient, _app = _zalogowany(ust, NIP_A)

    tresc = _tresc_strony(klient.get("/firmy").text)

    assert "hx-" not in tresc and "<script" not in tresc
    adres = f"/firmy/{NIP_B}/otworz"
    assert f'action="{adres}"' in tresc
    odpowiedz = klient.post(adres, data={"csrf": _token_strony(klient)})
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/firmy/{NIP_B}/nowe-ksiegi"


def test_lista_na_serwerze_bez_nowej_firmy_zakonczenia_i_motywu(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, Tryb.SERWER)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")

    tekst = firmy._lista_firm(_zapytanie(ust, "")).body.decode(encoding="utf-8")

    assert f"NIP {NIP_A}." in tekst
    assert "Nowa firma" not in tekst
    assert "Zakończ program" not in tekst
    assert "Zmień motyw" not in tekst


def test_tryb_kopii_lista_nic_nie_zapisuje(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    zapisz_kopie(tmp_path)
    klient = _klient_z_operacjami(ust, NIP_A)
    przed = _migawka(tmp_path)

    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 200
    assert "Nowa firma" not in odpowiedz.text
    assert _migawka(tmp_path) == przed


def test_wybor_firmy_w_kopii_nie_zmienia_okna(tmp_path: Path) -> None:
    # Kopia jest tylko do odczytu, a okno.toml leży obok danych tego komputera
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "NOWA_AKTUALNA")
    zapisz_kopie(tmp_path)
    klient = _klient_z_operacjami(ust, NIP_A)
    okno = tmp_path / PLIK_OKNA
    przed = okno.read_bytes()

    odpowiedz = klient.post(f"/firmy/{NIP_B}/otworz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/"
    assert okno.read_bytes() == przed


def test_wybor_firmy_lokalnie_zapisuje_ostatnia_firme(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, NIP_A, "NOWA_AKTUALNA")
    _dodaj_firme(ust, tmp_path, NIP_B, "NOWA_AKTUALNA")
    klient, _app = _zalogowany(ust, NIP_A)

    odpowiedz = klient.post(f"/firmy/{NIP_B}/otworz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 303
    assert NIP_B in (tmp_path / PLIK_OKNA).read_text(encoding="utf-8")
