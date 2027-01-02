"""Ekran „Zgłoszenie do ZUS”: podgląd z wartości formularza, odmowa przy podglądzie i formularz odnotowania.

Dane są fikcyjne i idą prawdziwą drogą usług. Atrapy dotykają tylko sesji, tożsamości i ramy, tak jak w innych
testach ekranów.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.moduly.place.dane_kedu_zgloszenia import RodzajZgloszenia
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen import baza
from eliczydlo.moduly.rdzen.dane_osoba import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_osoby import AdresZus, UzupelnijOsobe
from eliczydlo.moduly.rdzen.usluga_firma import KLUCZ_NAZWY
from eliczydlo.moduly.rdzen.usluga_osoby import uzupelnij_osobe, zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zapisy import zmien_ustawienie
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.strona import operacje
from eliczydlo.strona.ekrany.place_zgloszenie import EKRAN, NAZWA, _ZDANIE_BEZ_PODGLADU
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ADRES_EKRANU = "/place/zgloszenie"
NIP = "1234567890"
ROZPOCZECIE = date(2024, 1, 1)
# Suma kontrolna i data urodzenia zgadzają się: 80 01 02 to 2 stycznia 1980.
PESEL = "80010200007"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)
ODMOWA_OBYWATELSTWA = "W karcie osoby brakuje: obywatelstwo."


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _kontekst(tmp_path: Path, przepisy: ZbiorPrzepisow, obywatelstwo: str | None) -> tuple[Kontekst, int]:
    conn = baza_testowa(tmp_path / "eliczydlo.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(ROZPOCZECIE, None), cechy=JDG),),
    )
    k = replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP, ROZPOCZECIE, k.zegar.teraz())
    zmien_ustawienie(k, KLUCZ_NAZWY, "Firma testowa", ROZPOCZECIE)
    osoba = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowy",
            pesel=PESEL,
            data_urodzenia=date(1980, 1, 2),
            kobieta=False,
            nip=None,
            rola=Rola.PRACOWNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )
    with transakcja(k.conn):
        uzupelnij_osobe(
            k,
            UzupelnijOsobe(
                osoba_id=osoba,
                kod_zawodu="251201",
                kod_oddzialu_nfz="103",
                obywatelstwo=obywatelstwo,
                zameldowanie=AdresZus(
                    kod="00001",
                    miejscowosc="Testowo",
                    gmina=None,
                    ulica="Fikcyjna",
                    dom="1",
                    lokal=None,
                    telefon=None,
                ),
                korespondencja=None,
                nazwisko_rodowe="Testowy",
            ),
        )
    umowa = dodaj_umowe(
        k,
        DodajUmowe(
            osoba_id=osoba,
            rodzaj=RodzajUmowy.UMOWA_O_PRACE,
            kontrakt_menedzerski=False,
            od=date(2027, 6, 1),
            do=None,
            wynagradzany=True,
            kup=Kup.PODSTAWOWE,
            pit2=False,
            pit2_platnikow=None,
            wniosek_31c=False,
            inny_tytul=None,
            inny_tytul_data=None,
            zarzad_inny_platnik=None,
            wymiar_licznik=1,
            wymiar_mianownik=1,
            norma_dobowa=Decimal(8),
            dzielo_na_rzecz_pracodawcy=None,
            zwolnienie_fp=None,
            zwolnienie_fp_data=None,
            naleznosc_umowy=None,
            naleznosc_nieokreslona=False,
            dzialalnosc_oswiadczenie_data=None,
            skladki=WSZYSTKIE_SKLADKI,
        ),
    ).umowa_id
    return k, umowa


def _klient(k: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Sesja, tożsamość, firma i rama są podmienione, a formularze i podgląd idą prawdziwą drogą strony
    @contextmanager
    def sesja_falszywa(sr: object, cfg: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
        yield k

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
    app.state.ekrany = (EKRAN,)
    app.state.rejestr = REJESTR
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app)


def test_bez_parametrow_formularze_bez_podgladu(przepisy: ZbiorPrzepisow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    k, _ = _kontekst(tmp_path, przepisy, obywatelstwo="polskie")
    odpowiedz = _klient(k, tmp_path, monkeypatch).get(ADRES_EKRANU)

    assert odpowiedz.status_code == 200
    html = odpowiedz.text
    assert NAZWA in html
    assert "Podgląd zgłoszenia" in html
    assert "Odnotowanie złożenia" in html
    assert _ZDANIE_BEZ_PODGLADU in html
    assert 'action="/op/place/zgloszenie_pokaz"' in html
    assert 'action="/op/place/zgloszenie_odnotuj"' in html


def test_podglad_z_wartosci_formularza(przepisy: ZbiorPrzepisow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    k, umowa = _kontekst(tmp_path, przepisy, obywatelstwo="polskie")
    adres = f"{ADRES_EKRANU}?umowa_id={umowa}&rodzaj={RodzajZgloszenia.ZUA.name}"

    html = _klient(k, tmp_path, monkeypatch).get(adres).text

    # Tekst zgłoszenia stoi pod formularzem podglądu, a pola mają polskie nazwy
    assert "NIP płatnika" in html
    assert NIP in html
    assert "Obywatelstwo" in html
    assert _ZDANIE_BEZ_PODGLADU not in html


def test_podglad_bez_obywatelstwa_pokazuje_odmowe(przepisy: ZbiorPrzepisow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    k, umowa = _kontekst(tmp_path, przepisy, obywatelstwo=None)
    adres = f"{ADRES_EKRANU}?umowa_id={umowa}&rodzaj={RodzajZgloszenia.ZUA.name}"

    html = _klient(k, tmp_path, monkeypatch).get(adres).text

    assert ODMOWA_OBYWATELSTWA in html
    assert "NIP płatnika" not in html
