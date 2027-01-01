"""Pole miesiąca na stronie: żądania z nazw odczytanych z HTML, składanie roku i miesiąca, odmowa przy polu.

Usługi są atrapami, jak w sąsiednich plikach, a dane są fikcyjne. Nazwy pól bierze się z wyrysowanego
formularza, nie z pamięci, bo to właśnie rozjazd między szablonem a programem zepsuł zapis w przeglądarce.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from eliczydlo.moduly.rdzen.operacje_zapisy import OPERACJE_ZAPISY
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, StanWykonania, WynikKarta, WynikLista
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Formularz, Pole, Rama, RodzajPola

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 23, 32, tzinfo=WARSZAWA))


@dataclass(frozen=True, slots=True)
class WierszWyciagu:
    nazwa: str


@dataclass(frozen=True, slots=True)
class Wynik:
    wiersze: tuple[WierszWyciagu, ...] = ()
    uwagi: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Wyciag:
    okres: Okres
    bank: str


@dataclass(frozen=True, slots=True)
class Rozlicz:
    okres: Okres
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class PozycjaOkresu:
    okres: Okres


@dataclass(frozen=True, slots=True)
class Okresy:
    pozycje: tuple[PozycjaOkresu, ...]


def _wyciagi(k: Kontekst, d: Wyciag) -> Wynik:
    # Lista wymaga adnotacji zwrotu, z której kolumny biorą typ wiersza; lambda jej nie ma
    return Wynik()


WYCIAG = Operacja(
    klucz="bank.wyciag",
    nazwa="Wyciąg",
    skutek=Skutek.ODCZYT,
    opis="Wyciąg za miesiąc.",
    polecenie=Wyciag,
    wykonaj=_wyciagi,
    pola=(PoleWejscia("okres", "Miesiąc"), PoleWejscia("bank", "Bank")),
    wynik=WynikLista(kolumny=(KolumnaWyniku("nazwa", "Nazwa"),), pusto="Nie ma wyciągów."),
)
ROZLICZ = Operacja(
    klucz="vat.rozlicz",
    nazwa="Rozlicz",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje rozliczenie.",
    polecenie=Rozlicz,
    wykonaj=lambda k, d: d.okres,
    pola=(PoleWejscia("okres", "Miesiąc"), PoleWejscia("kwota", "Kwota")),
    wynik=WynikKarta(lambda w: "Rozliczono."),
    cofniecie="",
)
OKRESY = Operacja(
    klucz="vat.okresy",
    nazwa="Okresy",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje okresy.",
    polecenie=Okresy,
    wykonaj=lambda k, d: d.pozycje[0].okres,
    pola=(PoleWejscia("pozycje", "Okresy", pozycje=(PoleWejscia("okres", "Miesiąc"),)),),
    wynik=WynikKarta(lambda w: "Zapisano."),
    cofniecie="",
)
MODUL = SimpleNamespace(OPERACJE=OPERACJE_ZAPISY + (WYCIAG, ROZLICZ, OKRESY))
# Odczyty z polem miesiąca na najwyższym poziomie; zapisy idą osobnym testem, bo wykonują się przez usługę, a nie przez odczyt
OPERACJE_ODCZYTU_Z_MIESIACEM = tuple(
    op.klucz for op in MODUL.OPERACJE if op.skutek is Skutek.ODCZYT and any(pole.nazwa == "okres" for pole in op.pola)
)


class Fasada:
    """Atrapy usług i zapis tego, co strona wyrysowała, żeby test czytał pola wyniku."""

    def __init__(self) -> None:
        self.odczyty: list[object] = []
        self.wykonane: list[object] = []
        self.widoki: list[tuple[object, int]] = []


@pytest.fixture
def fasada(monkeypatch: pytest.MonkeyPatch) -> Fasada:
    f = Fasada()
    k = cast(Kontekst, SimpleNamespace(zegar=ZEGAR, firma=SimpleNamespace(na_dzien=lambda dzien: CECHY)))

    @contextmanager
    def sesja_falszywa(sr: Srodowisko, config: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
        yield k

    def odczytaj(sr: Srodowisko, config: Path, wykonawca: object, op: object, dane: object) -> object:
        f.odczyty.append(dane)
        return Wynik()

    def wykonaj(sr: Srodowisko, z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
        f.wykonane.append(z.dane)
        raise AssertionError("Odmowa na formularzu nie może dojść do wykonania.")

    oryginal = operacje._odpowiedz

    def nagraj(s: object, request: Request, widok: object, k_: object, status: int = 200) -> HTMLResponse:
        f.widoki.append((widok, status))
        return oryginal(s, request, widok, k_, status)  # type: ignore[arg-type]

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(config=Path("config.toml"), baza=Path("baza.sqlite"), tylko_odczyt=False, powod=""),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)
    monkeypatch.setattr(operacje, "odczytaj", odczytaj)
    monkeypatch.setattr(operacje, "wykonaj", wykonaj)
    monkeypatch.setattr(operacje, "stan", lambda k_, op, id_polecenia: None)
    monkeypatch.setattr(operacje, "_odpowiedz", nagraj)
    return f


CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


def _srodowisko() -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=(MODUL,)),
        zegar=ZEGAR,
        porty=lambda config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=Path("."),
        baza=baza_firmy,
    )


def _ustawienia() -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=ZEGAR,
    )


def _odmowa(request: Request, wyjatek: Exception) -> HTMLResponse:
    assert isinstance(wyjatek, Odmowa)
    return HTMLResponse(wyjatek.komunikat, status_code=400)


def _klient() -> TestClient:
    app = FastAPI()
    app.add_exception_handler(Odmowa, _odmowa)
    ust = _ustawienia()
    app.state.ustawienia = ust
    app.state.ekrany = ()
    operacje.podlacz_operacje(app, ust, _srodowisko())
    return TestClient(app)


class _Nazwy(HTMLParser):
    """Zbiera wartości pól tak, jak przeglądarka wysłałaby je po kliknięciu zapisu.

    Radio i lista biorą wybraną opcję albo pierwszą, tekst bierze atrybut value. Przyciski nie wchodzą,
    bo każdy wysyła się osobno.
    """

    def __init__(self) -> None:
        super().__init__()
        self.pola: dict[str, str] = {}
        self._lista: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {klucz: wartosc or "" for klucz, wartosc in attrs}
        nazwa = a.get("name", "")
        if tag == "input" and nazwa:
            typ = a.get("type", "text")
            if typ in ("submit", "button", "checkbox", "file"):
                return
            if typ == "radio":
                if nazwa not in self.pola or "checked" in a:
                    self.pola[nazwa] = a.get("value", "")
                return
            self.pola[nazwa] = a.get("value", "")
        elif tag == "select" and nazwa:
            self._lista = nazwa
            self.pola.setdefault(nazwa, "")
        elif tag == "option" and self._lista is not None:
            if "selected" in a or self.pola[self._lista] == "":
                self.pola[self._lista] = a.get("value", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "select":
            self._lista = None


def _nazwy_z_html(html: str) -> dict[str, str]:
    parser = _Nazwy()
    parser.feed(html)
    return parser.pola


def _cialo(klient: TestClient, adres: str, nadpisz: dict[str, str]) -> dict[str, str]:
    # Żądanie składa się z nazw pól z formularza, który strona wyrysowała dla tego adresu
    nazwy = _nazwy_z_html(klient.get(adres).text)
    cialo = {nazwa: wartosc or "Testowy" for nazwa, wartosc in nazwy.items()}
    cialo.update(nadpisz)
    return cialo


def _pole(formularz: Formularz, klucz: str) -> Pole:
    for czesc in formularz.czesci:
        for pole in getattr(czesc, "pola", ()):
            if pole.klucz == klucz:
                return pole
    raise AssertionError(f"Formularz nie ma pola {klucz}")


@pytest.mark.parametrize("klucz", OPERACJE_ODCZYTU_Z_MIESIACEM)
def test_formularz_z_nazwami_z_html_przyjmuje_miesiac(fasada: Fasada, klucz: str) -> None:
    klient = _klient()
    adres = operacje.adres_operacji(klucz)
    nazwy = _nazwy_z_html(klient.get(adres).text)
    # Sprawdzamy, że strona rysuje pole miesiąca jako miesiąc i rok, a nie jako jedno pole
    assert "okres.miesiac" in nazwy and "okres.rok" in nazwy
    cialo = _cialo(klient, adres, {"okres.miesiac": "11", "okres.rok": "2026"})
    fasada.odczyty.clear()
    odpowiedz = klient.post(adres, data=cialo)
    assert odpowiedz.status_code == 200
    assert "Nie ma pola" not in odpowiedz.text
    assert fasada.odczyty, "odczyt nie doszedł do usługi"
    assert getattr(fasada.odczyty[-1], "okres") == Okres.miesiac(2026, 11)


def test_zapis_rozlicz_dostaje_miesiac_z_dwoch_pol_i_kwote(fasada: Fasada, monkeypatch: pytest.MonkeyPatch) -> None:
    # Zapis bez potwierdzenia idzie od razu do usługi, więc atrapa zwraca wykonanie, a `stan` podaje je dla komunikatu
    zlecenia: list[Zlecenie[object, object, object, object]] = []
    wykonanie: Wykonanie[object] = Wykonanie(ID, ROZLICZ.klucz, StanWykonania.WYKONANE, None, None, powtorka=False)

    def wykonaj_zapis(sr: Srodowisko, z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
        zlecenia.append(z)
        return wykonanie

    def stan_zapisu(k: object, op: object, id_polecenia: str) -> Wykonanie[object] | None:
        return wykonanie if getattr(op, "klucz", None) == ROZLICZ.klucz else None

    monkeypatch.setattr(operacje, "wykonaj", wykonaj_zapis)
    monkeypatch.setattr(operacje, "stan", stan_zapisu)
    klient = _klient()
    adres = operacje.adres_operacji(ROZLICZ.klucz)
    cialo = _cialo(klient, adres, {"okres.miesiac": "11", "okres.rok": "2026", "kwota": "1926.76"})
    odpowiedz = klient.post(adres, data=cialo)
    assert odpowiedz.status_code == 200
    assert len(zlecenia) == 1
    # Okres składa się z pary rok i miesiąc, a kwota idzie jako Decimal, zgodnie z typem pola w `Rozlicz`
    assert zlecenia[0].dane == Rozlicz(okres=Okres.miesiac(2026, 11), kwota=Decimal("1926.76"))


def test_zly_rok_wraca_do_pola_miesiaca_z_tym_co_wpisano(fasada: Fasada) -> None:
    klient = _klient()
    adres = operacje.adres_operacji(ROZLICZ.klucz)
    cialo = _cialo(klient, adres, {"okres.miesiac": "11", "okres.rok": "abc", "kwota": "1926.76"})
    odpowiedz = klient.post(adres, data=cialo)
    widok, status = fasada.widoki[-1]
    assert odpowiedz.status_code == 422
    assert status == 422
    assert fasada.wykonane == []
    dane = widok.dane
    # Błąd niesie pole miesiąca, a nie nieznane pole `okres.miesiac`
    assert dane.komunikat.kod == "operacje.zla_wartosc"
    pole = _pole(dane.formularz, "okres")
    assert pole.blad != ""
    assert pole.rok == "abc"
    assert pole.miesiac == "11"


def test_pusty_rok_to_brak_pola_przy_miesiacu(fasada: Fasada) -> None:
    klient = _klient()
    adres = operacje.adres_operacji(ROZLICZ.klucz)
    cialo = _cialo(klient, adres, {"okres.miesiac": "11", "okres.rok": "", "kwota": "1926.76"})
    odpowiedz = klient.post(adres, data=cialo)
    widok, status = fasada.widoki[-1]
    assert odpowiedz.status_code == 422
    assert status == 422
    assert widok.dane.komunikat.kod == "operacje.brak_pola"
    pole = _pole(widok.dane.formularz, "okres")
    assert "jest wymagane" in pole.blad
    assert pole.rok == ""


def test_przelicz_wiersza_pozycji_z_miesiacem_z_html(fasada: Fasada) -> None:
    klient = _klient()
    adres = operacje.adres_operacji(OKRESY.klucz)
    nazwy = _nazwy_z_html(klient.get(adres).text)
    assert "pozycje.0.okres.miesiac" in nazwy and "pozycje.0.okres.rok" in nazwy
    cialo = _cialo(
        klient,
        adres,
        {"pozycje.0.okres.miesiac": "11", "pozycje.0.okres.rok": "2026", "czynnosc": "dodaj:pozycje"},
    )
    klient.post(adres + "/formularz", data=cialo)
    widok, _ = fasada.widoki[-1]
    tabela = widok.dane.formularz.czesci[0]
    # Wiersz z wpisanym miesiącem zostaje, a nowy wiersz ma pusty miesiąc
    assert [(w.pola[0].klucz, w.pola[0].rok, w.pola[0].miesiac) for w in tabela.wiersze] == [
        ("pozycje.0.okres", "2026", "11"),
        ("pozycje.1.okres", "", ""),
    ]


def test_po_odmowie_zly_rok_zostaje_w_polu_roku_a_miesiac_wybrany(fasada: Fasada) -> None:
    klient = _klient()
    adres = operacje.adres_operacji(ROZLICZ.klucz)
    cialo = _cialo(klient, adres, {"okres.miesiac": "11", "okres.rok": "abc", "kwota": "1926.76"})
    odpowiedz = klient.post(adres, data=cialo)
    assert odpowiedz.status_code == 422
    assert fasada.wykonane == []
    assert 'name="okres.rok" value="abc"' in odpowiedz.text
    assert '<option value="11" selected>listopad</option>' in odpowiedz.text


def test_poprawny_miesiac_pokazuje_rok_2026_i_listopad(fasada: Fasada) -> None:
    klient = _klient()
    adres = operacje.adres_operacji(ROZLICZ.klucz)
    cialo = _cialo(klient, adres, {"okres.miesiac": "11", "okres.rok": "2026", "kwota": "1926.76"})
    odpowiedz = klient.post(adres + "/formularz", data=cialo)
    assert odpowiedz.status_code == 200
    assert 'name="okres.rok" value="2026"' in odpowiedz.text
    assert '<option value="11" selected>listopad</option>' in odpowiedz.text


def test_pole_miesiaca_z_wartosci_rozbija_sie_na_rok_i_miesiac() -> None:
    assert Pole("okres", "Miesiąc", RodzajPola.MIESIAC, wartosc="2026-11").rok == "2026"
    assert Pole("okres", "Miesiąc", RodzajPola.MIESIAC, wartosc="2026-11").miesiac == "11"
    assert Pole("okres", "Miesiąc", RodzajPola.MIESIAC, wartosc="abc-11").rok == "abc"
    assert Pole("okres", "Miesiąc", RodzajPola.MIESIAC).rok == ""
