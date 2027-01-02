"""Ekran zmiany danych firmy: sekcja „Zmiany w firmie” z listą, wycofaniem ostatniej zmiany i odnotowaniem wniosku.

Dane firmy są fikcyjne i idą prawdziwą drogą `zmien_firme`. Atrapy dotykają tylko sesji, tożsamości i ramy, tak jak
w innych testach ekranów.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from datetime import date
from html import unescape
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.moduly.rdzen import baza, usluga_firma, usluga_zapisy, usluga_zmiany_firmy
from eliczydlo.moduly.rdzen.dane_firma import AdresFirmy, ZmienFirme
from eliczydlo.moduly.rdzen.dane_zmiany_firmy import PokazZmiany
from eliczydlo.moduly.rdzen.usluga_firma import zmien_firme
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.strona import operacje
from eliczydlo.strona.dzialy import adres_operacji
from eliczydlo.strona.ekrany.firma_dane import EKRAN_FIRMA_DANE
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
NIP = "1234567890"
ROZPOCZECIE = date(2024, 1, 10)
ADRES_EKRANU = "/firma/dane"
# Identyfikator formularza: `formularz-` i klucz operacji z kropkami zamienionymi na myślniki
IDENTYFIKATOR_FORMULARZA = "formularz-rdzen-firma_zmien"
WYCOFANIE = adres_operacji("rdzen.firma_zmiane_wycofaj")
ODNOTUJ = adres_operacji("rdzen.zlozenie_odnotuj")
POLECENIE_BRAK_ZMIAN = "Nie ma jeszcze zapisanych zmian."
TEKST_NASTEPNA = "Po tej zmianie zapisano już następną."

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ADRES = AdresFirmy(
    kraj="Polska",
    wojewodztwo=None,
    powiat=None,
    gmina=None,
    miejscowosc="Kraków",
    ulica="Długa",
    nr_domu="5",
    nr_lokalu=None,
    kod_pocztowy="31-000",
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _kontekst(tmp_path: Path, przepisy: ZbiorPrzepisow, pozostale: tuple[str, ...] = ()) -> Kontekst:
    conn = baza_testowa(tmp_path / "eliczydlo.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(ROZPOCZECIE, None), cechy=JDG),),
    )
    k = replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP, ROZPOCZECIE, k.zegar.teraz())
    usluga_zapisy.zmien_ustawienie(k, "firma.nazwa", "Firma testowa", ROZPOCZECIE)
    usluga_zapisy.zmien_ustawienie(k, "firma.adres", json.dumps(asdict(ADRES), sort_keys=True), ROZPOCZECIE)
    usluga_zapisy.zmien_ustawienie(
        k, "firma.pkd", json.dumps({"glowny": "62.10.B", "pozostale": list(pozostale)}), ROZPOCZECIE
    )
    return k


def _zmien_nazwe(k: Kontekst, od: date, nazwa: str) -> None:
    zmien_firme(
        k,
        ZmienFirme(
            od=od,
            nazwa=nazwa,
            regon=None,
            krs=None,
            email=None,
            telefon=None,
            pkd_glowny="62.10.B",
            pkd_pozostale=(),
            adres_kraj=ADRES.kraj,
            adres_wojewodztwo=ADRES.wojewodztwo,
            adres_powiat=ADRES.powiat,
            adres_gmina=ADRES.gmina,
            adres_miejscowosc=ADRES.miejscowosc,
            adres_ulica=ADRES.ulica,
            adres_nr_domu=ADRES.nr_domu,
            adres_nr_lokalu=ADRES.nr_lokalu,
            adres_kod_pocztowy=ADRES.kod_pocztowy,
        ),
    )


def _klient(k: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Sesja, tożsamość, firma i rama są podmienione, a formularz, lista i trasy idą prawdziwą drogą strony
    # Połączenie z bazą otwiera się w wątku obsługi żądania, jak w prawdziwej sesji, bo SQLite nie przechodzi między wątkami
    @contextmanager
    def sesja_falszywa(sr: object, cfg: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
        with closing(otworz(tmp_path / "eliczydlo.sqlite")) as polaczenie:
            yield replace(k, conn=polaczenie)

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(config=tmp_path / "config.toml", baza=tmp_path / "eliczydlo.sqlite", tylko_odczyt=False, powod=""),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)

    sr = Srodowisko(
        rejestr=REJESTR,
        zegar=k.zegar,
        porty=lambda cfg: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )
    ust = UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=k.zegar,
    )
    app = FastAPI()
    app.state.ustawienia = ust
    app.state.ekrany = (EKRAN_FIRMA_DANE,)
    app.state.rejestr = REJESTR
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app)


@pytest.fixture
def kontekst(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Kontekst:
    return _kontekst(tmp_path, przepisy)


def test_bez_zmian_pokazuje_pusty_stan_i_nie_ma_wycofania(
    kontekst: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    odpowiedz = _klient(kontekst, tmp_path, monkeypatch).get(ADRES_EKRANU)
    assert odpowiedz.status_code == 200
    html = odpowiedz.text
    assert "Zmiany w firmie" in html
    assert POLECENIE_BRAK_ZMIAN in html
    assert f"{WYCOFANIE}?zmiana_id=" not in html
    assert TEKST_NASTEPNA not in html


def test_pierwsze_wejscie_pokazuje_zapisane_kody_pkd(tmp_path: Path, przepisy: ZbiorPrzepisow, monkeypatch: pytest.MonkeyPatch) -> None:
    # Przypadek z recenzji r057: firma z dwoma dodatkowymi kodami PKD. Formularz ma je pokazać, a nie pustą tabelę
    k = _kontekst(tmp_path, przepisy, ("63.11.Z", "74.10.Z"))
    html = _klient(k, tmp_path, monkeypatch).get(ADRES_EKRANU).text
    assert 'value="63.11.Z"' in html
    assert 'value="74.10.Z"' in html


def _pola_formularza(html: str) -> dict[str, str]:
    # Pola bierze z wyrenderowanego formularza zmiany, tak jak przeglądarka: tekst z wartością, wybrany wybór.
    # Nazwy nie są zgadywane z kodu, więc rozjazd numerów wierszy PKD wychodzi w teście.
    start = html.index(f'id="{IDENTYFIKATOR_FORMULARZA}"')
    koniec = html.index("</form>", start)
    pola: dict[str, str] = {}
    for znacznik in re.findall(r"<input\b[^>]*>", html[start:koniec]):
        nazwa = re.search(r'name="([^"]*)"', znacznik)
        if nazwa is None:
            continue
        typ = re.search(r'type="([^"]*)"', znacznik)
        if typ is not None and typ.group(1) == "radio" and " checked" not in znacznik:
            continue
        wartosc = re.search(r'value="([^"]*)"', znacznik)
        pola[nazwa.group(1)] = unescape(wartosc.group(1)) if wartosc else ""
    return pola


def test_zmiana_samego_telefonu_zachowuje_kody_pkd(tmp_path: Path, przepisy: ZbiorPrzepisow, monkeypatch: pytest.MonkeyPatch) -> None:
    # Formularz odsyła zapisane kody pod nazwami z wyrenderowanego HTML, więc zapis nie kasuje PKD pozostałych.
    # Jeśli numeracja wierszy rozjedzie się z wejściem, zapis odmawia i test to wykryje.
    k = _kontekst(tmp_path, przepisy, ("63.11.Z", "74.10.Z"))
    klient = _klient(k, tmp_path, monkeypatch)
    html = klient.get(ADRES_EKRANU).text
    dane = _pola_formularza(html)
    assert dane["pkd_pozostale.0.kod"] == "63.11.Z"
    assert dane["pkd_pozostale.1.kod"] == "74.10.Z"
    dane["od"] = f"{k.zegar.dzis():%d.%m.%Y}"
    dane["telefon"] = "600700800"
    klient.post(adres_operacji("rdzen.firma_zmien"), data=dane, headers={"Origin": "http://127.0.0.1:43127"})
    formularz = usluga_firma.biezace_formularz(k)
    assert formularz.telefon == "600700800"
    assert [pozycja.kod for pozycja in formularz.pkd_pozostale] == ["63.11.Z", "74.10.Z"]


def test_odnotuj_wniosek_prowadzi_do_zlozenia(kontekst: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    html = _klient(kontekst, tmp_path, monkeypatch).get(ADRES_EKRANU).text
    assert "Odnotuj wniosek" in html
    assert f'href="{ODNOTUJ}"' in html


def test_jedna_zmiana_ma_wycofanie(kontekst: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _zmien_nazwe(kontekst, date(2026, 3, 10), "Nowa nazwa")
    (wiersz,) = usluga_zmiany_firmy.zmiany_firmy(kontekst, PokazZmiany()).wiersze
    html = _klient(kontekst, tmp_path, monkeypatch).get(ADRES_EKRANU).text
    assert "10.03.2026" in html
    assert f'href="{WYCOFANIE}?zmiana_id={wiersz.id}"' in html
    assert TEKST_NASTEPNA not in html


def test_dwie_zmiany_wycofanie_tylko_przy_ostatniej(
    kontekst: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _zmien_nazwe(kontekst, date(2026, 3, 10), "Pierwsza nazwa")
    _zmien_nazwe(kontekst, date(2026, 4, 1), "Druga nazwa")
    nowsza, starsza = usluga_zmiany_firmy.zmiany_firmy(kontekst, PokazZmiany()).wiersze
    assert nowsza.ostatnia is True
    assert starsza.ostatnia is False

    html = _klient(kontekst, tmp_path, monkeypatch).get(ADRES_EKRANU).text
    assert "10.03.2026" in html
    assert "01.04.2026" in html
    # Najnowsza zmiana ma odsyłacz wycofania, a starsza tylko powód, dlaczego go nie ma
    assert f'href="{WYCOFANIE}?zmiana_id={nowsza.id}"' in html
    assert f'href="{WYCOFANIE}?zmiana_id={starsza.id}"' not in html
    assert html.count(TEKST_NASTEPNA) == 1
    assert html.count(f"{WYCOFANIE}?zmiana_id=") == 1
