"""Ekran przekształcenia JDG w spółkę (PR-09 z N10-1-5): księgi spółki z listy firm, odsyłacz do założenia i pochodzenie.

Ekran idzie prawdziwą drogą: usługa zapisu, operacja, widok i szablon renderowany przez TestClient. Sesja, tożsamość,
lista firm i rama są podmienione, tak jak w innych testach ekranów. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.moduly.rdzen import baza
from eliczydlo.moduly.rdzen.dane_przeksztalcenie import Przeksztalc, ZapiszPochodzenie
from eliczydlo.moduly.rdzen.usluga import przeksztalc, zapisz_pochodzenie
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rejestr_firm import WpisFirmy
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSAW, Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.ekrany.przeksztalcenie import EKRAN
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ADRES_EKRANU = "/firma/przeksztalcenie"
NIP_JDG = "1234563218"
NIP_SPOLKI = "5260250274"
POCZATEK = date(2010, 1, 1)
DZIS = date(2026, 9, 3)
DZIEN_WPISU = date(2026, 9, 1)
ZALOZ = "Załóż księgi spółki"
OTWORZ = "Otwórz księgi spółki"
POPRAW_DATE = "Popraw datę w księgach działalności"

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.ZWOLNIONY
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


OD_FIRMY = date(2000, 1, 1)


def _kontekst(tmp_path: Path, przepisy: ZbiorPrzepisow, cechy: Cechy) -> Kontekst:
    conn = baza_testowa(tmp_path / "ekran.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(OD_FIRMY, None), cechy=cechy),),
    )
    zegar = Zegar(datetime(DZIS.year, DZIS.month, DZIS.day, 12, tzinfo=WARSAW))
    k = replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma, zegar=zegar)
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP_JDG, POCZATEK, k.zegar.teraz())
    return k


def _klient(k: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, firmy: tuple[WpisFirmy, ...]) -> TestClient:
    # Sesja, tożsamość, lista firm i rama są podmienione, a formularz, menu i trasy idą prawdziwą drogą strony
    @contextmanager
    def sesja_falszywa(sr: object, cfg: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
        yield k

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(
            config=tmp_path / "config.toml", baza=tmp_path / "ekran.sqlite", tylko_odczyt=False, powod=""
        ),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: firmy)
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
    app.state.ekrany = (EKRAN,)
    app.state.rejestr = REJESTR
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app)


def _strona(
    tmp_path: Path,
    przepisy: ZbiorPrzepisow,
    monkeypatch: pytest.MonkeyPatch,
    cechy: Cechy,
    *,
    nip_spolki: str | None = None,
    zapisz: bool = True,
    pochodzenie: str | None = None,
    firmy: tuple[WpisFirmy, ...] = (),
) -> str:
    k = _kontekst(tmp_path, przepisy, cechy)
    if zapisz:
        przeksztalc(k, Przeksztalc(DZIEN_WPISU, True, nip_spolki))
    if pochodzenie is not None:
        zapisz_pochodzenie(k, ZapiszPochodzenie(pochodzenie))
    return _klient(k, tmp_path, monkeypatch, firmy).get(ADRES_EKRANU).text


def test_pr09_nip_spolki_na_liscie_firm_daje_otwarcie_ksiag(
    tmp_path: Path, przepisy: ZbiorPrzepisow, monkeypatch: pytest.MonkeyPatch
) -> None:
    firmy = (WpisFirmy(NIP_SPOLKI, "Spółka testowa", tmp_path / "spolka.toml"),)
    html = _strona(tmp_path, przepisy, monkeypatch, JDG, nip_spolki=NIP_SPOLKI, firmy=firmy)
    assert f'action="/firmy/{NIP_SPOLKI}/otworz"' in html
    assert OTWORZ in html
    assert ZALOZ not in html
    assert "przekształcono w spółkę z dniem 01.09.2026" in html


@pytest.mark.parametrize("nip_spolki", [NIP_SPOLKI, None], ids=["nip_spoza_listy", "bez_nip"])
def test_pr09_bez_firmy_na_liscie_daje_zaloz_z_dniem_wpisu(
    tmp_path: Path, przepisy: ZbiorPrzepisow, monkeypatch: pytest.MonkeyPatch, nip_spolki: str | None
) -> None:
    html = _strona(tmp_path, przepisy, monkeypatch, JDG, nip_spolki=nip_spolki, firmy=())
    assert ZALOZ in html
    assert 'href="/op/rdzen/firma_zaloz?data_rozpoczecia=2026-09-01"' in html
    assert OTWORZ not in html


def test_pr09_zoo_z_pochodzeniem_pokazuje_zdanie_i_odsylacz(
    tmp_path: Path, przepisy: ZbiorPrzepisow, monkeypatch: pytest.MonkeyPatch
) -> None:
    firmy = (WpisFirmy(NIP_JDG, "Działalność testowa", tmp_path / "jdg.toml"),)
    html = _strona(
        tmp_path, przepisy, monkeypatch, SPOLKA_ZOO, zapisz=False, pochodzenie=NIP_JDG, firmy=firmy
    )
    assert f"Spółka powstała z działalności Działalność testowa, NIP {NIP_JDG}." in html
    assert f'action="/firmy/{NIP_JDG}/otworz"' in html
    assert POPRAW_DATE in html
    assert 'name="nip_jdg"' not in html


def test_pr09_zoo_bez_pochodzenia_pokazuje_pole_nip(
    tmp_path: Path, przepisy: ZbiorPrzepisow, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = _strona(tmp_path, przepisy, monkeypatch, SPOLKA_ZOO, zapisz=False)
    assert 'name="nip_jdg"' in html
    assert POPRAW_DATE not in html


def test_pr09_spolka_cywilna_pokazuje_zdanie_odmowy_bez_formularza(
    tmp_path: Path, przepisy: ZbiorPrzepisow, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = _strona(tmp_path, przepisy, monkeypatch, SPOLKA_CYWILNA, zapisz=False)
    assert "Program zapisuje tylko przekształcenie jednoosobowej działalności." in html
    assert 'name="dzien_wpisu"' not in html
