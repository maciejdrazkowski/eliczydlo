"""Pola ukryte w operacjach: prosty typ idzie w formularzu jako ukryte pole, typ złożony zostaje poza nim.

Reguła: `ukryte=True` znaczy, że użytkownik pola nie widzi i nie wypełnia. Typ prosty (int, str, date, bool, Enum)
formularz przenosi jako `<input type="hidden">`. Typ złożony (np. `KursDekretu`) nie jest rysowany ani czytany z żądania,
a usługa dostaje jego wartość domyślną. Taki typ bez wartości domyślnej to błąd deklaracji przy starcie.
"""

from __future__ import annotations

import types
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.moduly.ksiegi import operacje as ksiegi_operacje
from eliczydlo.moduly.ksiegi.dane_dekret import KursDekretu
from eliczydlo.moduly.ryczalt.operacje_poprawki import OPERACJA_POPRAWY
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wejscie_danych import z_tekstow
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.ekrany.ksiegi_dekret import EKRAN
from eliczydlo.strona.operacje import podlacz_operacje
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.porty import atrapy_portow

ZEGAR = datetime(2027, 3, 10, 12, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class _Sonda:
    wpis_id: int
    powod: str
    kurs: KursDekretu | None = None


@dataclass(frozen=True, slots=True)
class _BezDomyslnej:
    kurs: KursDekretu | None
    powod: str


POLA_SONDY = (
    PoleWejscia(nazwa="wpis_id", etykieta="Wpis", ukryte=True),
    PoleWejscia(nazwa="powod", etykieta="Powód"),
    PoleWejscia(nazwa="kurs", etykieta="Kurs", ukryte=True, nieobowiazkowe=True),
)


def _nie_wykonuj(k: object, polecenie: object) -> None:
    return None


def _operacja(polecenie: type, pola: tuple[PoleWejscia, ...]) -> Operacja[object, object, object, object]:
    return Operacja(
        klucz="sonda.zapisz",
        nazwa="Sonda",
        opis="Sonda pól ukrytych",
        skutek=Skutek.ZAPIS,
        polecenie=polecenie,
        wykonaj=_nie_wykonuj,
        pola=pola,
        wynik=WynikKarta(zdanie=lambda w: ""),
    )


def test_prosty_typ_ukryty_bez_wartosci_domyslnej_jest_dozwolony() -> None:
    # `wpis_id` jest typu int i nie ma wartości domyślnej, ale formularz go przenosi, więc to nie błąd deklaracji.
    assert _operacja(_Sonda, POLA_SONDY).klucz == "sonda.zapisz"


def test_zlozony_typ_ukryty_bez_wartosci_domyslnej_jest_bledem_deklaracji() -> None:
    pola = (PoleWejscia(nazwa="kurs", etykieta="Kurs", ukryte=True), PoleWejscia(nazwa="powod", etykieta="Powód"))
    with pytest.raises(ValueError, match="typ, którego formularz nie przenosi"):
        _operacja(_BezDomyslnej, pola)


def test_zlozony_typ_ukryty_z_zadania_nie_zmienia_wartosci_domyslnej() -> None:
    # Tekst `kurs` w żądaniu byłby błędem parsera, gdyby doszedł do niego. Pole ukryte złożone go ignoruje.
    wynik = z_tekstow(_operacja(_Sonda, POLA_SONDY), {"wpis_id": "7", "powod": "x", "kurs": "zle"}, {})
    assert wynik == _Sonda(wpis_id=7, powod="x", kurs=None)


def _ustawienia() -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://testserver",
        stan=None,
        zegar=Zegar(staly=ZEGAR),
    )


def _klient(monkeypatch: pytest.MonkeyPatch, operacje_modulu: tuple[object, ...], ekrany: tuple[object, ...] = ()) -> TestClient:
    # Sesja i firma są podmienione tak jak w testach menu, a formularz i trasy idą prawdziwą drogą strony.
    k = cast("Kontekst", SimpleNamespace(zegar=Zegar(staly=ZEGAR)))

    @contextmanager
    def sesja_falszywa(
        sr: object, config: object, wykonawca: object, *, tylko_odczyt: bool, **_: object
    ) -> Iterator[Kontekst]:
        yield k

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", csrf="token"))
    monkeypatch.setattr(operacje, "dostep", lambda request: SimpleNamespace(config=Path("config.toml"), tylko_odczyt=False))
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)

    modul = types.ModuleType("probny_pola")
    modul.OPERACJE = operacje_modulu
    srodowisko = Srodowisko(
        rejestr=Rejestr(moduly=(modul,)),
        zegar=Zegar(staly=ZEGAR),
        porty=lambda config: atrapy_portow(),
        nowe_id=lambda: "0" * 32,
        katalog_danych=Path("."),
        baza=baza_firmy,
    )
    app = FastAPI()
    app.state.ekrany = ekrany
    podlacz_operacje(app, _ustawienia(), srodowisko)
    return TestClient(app)


def test_prosty_pole_ukryte_jest_ukrytym_polem_w_html_z_wartoscia_z_adresu(monkeypatch: pytest.MonkeyPatch) -> None:
    klient = _klient(monkeypatch, (_operacja(_Sonda, POLA_SONDY),))
    odpowiedz = klient.get("/op/sonda/zapisz?wpis_id=7&kurs=KURS-ZLE")
    assert odpowiedz.status_code == 200
    assert '<input type="hidden" name="wpis_id" value="7">' in odpowiedz.text
    assert 'name="powod"' in odpowiedz.text
    assert 'name="kurs"' not in odpowiedz.text
    assert "KURS-ZLE" not in odpowiedz.text


def test_prawdziwy_wpis_id_ryczaltu_jest_ukrytym_polem(monkeypatch: pytest.MonkeyPatch) -> None:
    # Poprawka przychodu ryczałtu czyta `wpis_id` z formularza jako ukryte pole. Reguła tego nie zmienia.
    klient = _klient(monkeypatch, (OPERACJA_POPRAWY,))
    odpowiedz = klient.get("/op/ryczalt/przychod_popraw?wpis_id=42")
    assert odpowiedz.status_code == 200
    assert '<input type="hidden" name="wpis_id" value="42">' in odpowiedz.text


def test_ekran_dekretu_rysuje_sie_bez_pola_kursu(monkeypatch: pytest.MonkeyPatch) -> None:
    klient = _klient(monkeypatch, ksiegi_operacje.OPERACJE, (EKRAN,))
    bez = klient.get(EKRAN.adres)
    z_kursem = klient.get(f"{EKRAN.adres}?kurs=KURS-ZLE")
    for odpowiedz in (bez, z_kursem):
        assert odpowiedz.status_code == 200
        assert 'name="data_ujecia"' in odpowiedz.text
        assert 'name="kurs"' not in odpowiedz.text
    # Podanie kursu w żądaniu nic nie zmienia: formularz wygląda tak samo, a wartość nie trafia na stronę.
    assert "KURS-ZLE" not in z_kursem.text
