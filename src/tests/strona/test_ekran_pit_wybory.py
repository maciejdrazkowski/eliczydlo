"""Ekran wyborów do zeznania PIT: zapisane wybory wchodzą do formularza z rozwiniętym prawem, abolicją i rachunkiem.

Pola wyrenderowanego formularza odsyła się na trasę operacji bez zmian, a wynik musi mówić o zapisie. Dane są fikcyjne,
a sesja, tożsamość i rama są podmienione tak jak w innych testach ekranów.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.moduly.pit.dane_termin import Rezydencja
from eliczydlo.moduly.pit.dane_wspolne import DanePrawa, Dziecko, RodzajDziecka, Sposob
from eliczydlo.moduly.pit.dane_zagranica_opp import OdpowiedziAbolicji
from eliczydlo.moduly.pit.dane_zeznanie_skala import Rozliczenie
from eliczydlo.moduly.pit.dane_zeznanie_wybory import RachunekZwrotu, WyboryZeznania
from eliczydlo.moduly.pit.usluga_zeznanie_wybory import wybory_zeznania, zapisz_wybory
from eliczydlo.moduly.rdzen import baza
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.ekrany import EKRANY
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ADRES = "/pit/wybory"
ADRES_ZAPISU = "/op/pit/zeznanie_wybory_zapisz"
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
IBAN = "PL61109010140000071219812874"
NIP = "1234567890"
ROZPOCZECIE = date(2024, 1, 10)

PRAWO = DanePrawa(
    sposob=Sposob.MALZONKOWIE,
    rok=2026,
    slub=date(2010, 6, 1),
    wspolnosc=True,
    zgon=None,
    zeznanie=None,
    stan_samotny=False,
    wychowuje_z_drugim_rodzicem=False,
    dzieci=(Dziecko(rodzaj=RodzajDziecka.MALOLETNIE, urodzone=date(2015, 4, 1), dochody=Decimal("0.00")),),
    liniowy_lub_ryczalt=False,
    tonazowy_lub_okretowy=False,
    nierezydent=None,
)

WYBORY = WyboryZeznania(
    rok=2026,
    wspolnik_id=None,
    rozliczenie=Rozliczenie.Z_MALZONKIEM,
    prawo=PRAWO,
    abolicja=OdpowiedziAbolicji(zrodlo_objete=True, kraj_wylaczony=None, praca_poza_ladem=False),
    opp_krs=None,
    opp_kwota=None,
    rachunek=RachunekZwrotu(iban=IBAN, prywatny=True, kraj=None, swift=None, waluta=None),
    rezydencja=Rezydencja.POLSKA,
    urzad_zagraniczny=None,
    dzien_zeznania=date(2027, 3, 10),
)


class _Formularz(HTMLParser):
    """Pola formularza z HTML: wejścia z nazwą i wartością oraz wybrana opcja listy."""

    def __init__(self) -> None:
        super().__init__()
        self.pola: dict[str, str] = {}
        self._lista: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        atrybuty = dict(attrs)
        nazwa = atrybuty.get("name")
        if tag == "input" and nazwa and atrybuty.get("type") not in ("submit", "button", "checkbox", "radio"):
            self.pola[nazwa] = atrybuty.get("value") or ""
        elif tag == "select" and nazwa:
            self._lista = nazwa
            self.pola.setdefault(nazwa, "")
        elif tag == "option" and self._lista is not None and "selected" in atrybuty:
            self.pola[self._lista] = atrybuty.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "select":
            self._lista = None


def _kontekst(tmp_path: Path) -> Kontekst:
    conn = baza_testowa(tmp_path / "wybory_ekran.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    k = replace(kontekst_testowy(conn), firma=firma, zegar=Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=UTC)))
    # Zapis oświadczenia wymaga podmiotu, jak w testach wyborów
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP, ROZPOCZECIE, k.zegar.teraz())
    return k


def _klient(k: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Sesja, tożsamość, lista firm i rama są podmienione, a formularz i zapis idą prawdziwą drogą strony
    @contextmanager
    def sesja_falszywa(sr: object, cfg: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
        yield k

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(
            config=tmp_path / "config.toml", baza=tmp_path / "wybory_ekran.sqlite", tylko_odczyt=False, powod=""
        ),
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
    app.state.ekrany = EKRANY
    app.state.rejestr = REJESTR
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app)


def _pola(html: str) -> dict[str, str]:
    formularz = _Formularz()
    formularz.feed(html)
    return formularz.pola


def test_pusty_formularz_ma_rozwiniete_prawo_abolicje_i_rachunek(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(tmp_path)
    pola = _pola(_klient(k, tmp_path, monkeypatch).get(ADRES).text)
    # Każde podpole to osobne pole formularza, a nie jedno pole zbiorcze
    for nazwa in ("prawo.sposob", "prawo.dzieci.0.rodzaj", "abolicja.zrodlo_objete", "rachunek.iban"):
        assert nazwa in pola


def test_zapisane_wybory_odsylaja_sie_z_formularza_bez_zmian(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(tmp_path)
    zapisz_wybory(k, WYBORY)
    klient = _klient(k, tmp_path, monkeypatch)
    pola = _pola(klient.get(f"{ADRES}?rok=2026").text)
    assert pola["prawo.sposob"] == Sposob.MALZONKOWIE.name
    assert pola["rachunek.iban"] == IBAN
    assert pola["abolicja.zrodlo_objete"] == "tak"

    odpowiedz = klient.post(ADRES_ZAPISU, data=pola)

    # Wynik mówi o zapisie, a nie o odmowie, więc to nie jest zgadnięty sukces po starym wpisie
    assert odpowiedz.status_code == 200
    assert "Zapisano wybory do zeznania za 2026" in odpowiedz.text
    assert wybory_zeznania(k, 2026, None) == WYBORY
