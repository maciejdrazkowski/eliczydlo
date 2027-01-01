"""Zła data w formularzu operacji: formularz wraca z wpisanym tekstem i błędem przy polu daty, a zapis jej nie przyjmuje. Dane fikcyjne."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, StanWykonania, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 23, 32, tzinfo=WARSZAWA))
ZLA_DATA = "31.02.2026"


@dataclass(frozen=True, slots=True)
class Podatek:
    organ: str
    dzien: date


@dataclass(frozen=True, slots=True)
class Zapisany:
    id: int
    organ: str


def _zapisz_podatek(k: Kontekst, d: Podatek) -> Zapisany:
    return Zapisany(id=7, organ=d.organ)


PODATEK = Operacja(
    klucz="bank.podatek_zapisz",
    nazwa="Zapisz podatek",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje podatek.",
    polecenie=Podatek,
    wykonaj=_zapisz_podatek,
    pola=(PoleWejscia("organ", "Organ"), PoleWejscia("dzien", "Dzień")),
    wynik=WynikKarta(lambda w: f"Zapisano podatek dla: {w.organ}."),
    cofniecie="Podatek poprawisz w zestawieniu.",
    dzien=lambda d: d.dzien,
)
MODUL = SimpleNamespace(OPERACJE=(PODATEK,))


class Fasada:
    def __init__(self) -> None:
        self.wykonane: list[object] = []


@pytest.fixture
def fasada(monkeypatch: pytest.MonkeyPatch) -> Fasada:
    f = Fasada()
    k = cast(Kontekst, SimpleNamespace(zegar=ZEGAR, firma=SimpleNamespace(na_dzien=lambda dzien: None)))

    @contextmanager
    def sesja_falszywa(
        sr: Srodowisko, config: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object
    ) -> Iterator[Kontekst]:
        yield k

    def wykonaj(sr: Srodowisko, z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
        f.wykonane.append(z.dane)
        return Wykonanie(
            id_polecenia=ID,
            operacja=PODATEK.klucz,
            stan=StanWykonania.WYKONANE,
            wynik=Zapisany(id=7, organ=""),
            odmowa=None,
            powtorka=False,
        )

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(
            config=Path("config.toml"), baza=Path("baza.sqlite"), tylko_odczyt=False, powod=""
        ),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)
    monkeypatch.setattr(operacje, "wykonaj", wykonaj)
    return f


def _klient(tmp: Path) -> TestClient:
    app = FastAPI()
    ust = UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=ZEGAR,
    )
    app.state.ustawienia = ust
    sr = Srodowisko(
        rejestr=Rejestr(moduly=(MODUL,)),
        zegar=ZEGAR,
        porty=lambda config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp,
        baza=baza_firmy,
    )
    app.state.ekrany = ()
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app, follow_redirects=False)


def _dane(**pola: str) -> dict[str, str]:
    return {"csrf": CSRF, "id_polecenia": ID, **pola}


def test_przeliczenie_ze_zla_data_oddaje_formularz_z_bledem_przy_polu(fasada: Fasada, tmp_path: Path) -> None:
    odpowiedz = _klient(tmp_path).post(
        "/op/bank/podatek_zapisz/formularz", data=_dane(organ="Urząd", dzien=ZLA_DATA)
    )
    assert odpowiedz.status_code == 422
    assert 'value="31.02.2026"' in odpowiedz.text
    assert 'value="Urząd"' in odpowiedz.text
    assert "nie jest datą" in odpowiedz.text
    assert fasada.wykonane == []


def test_przeliczenie_z_dobra_data_nie_pokazuje_bledu(fasada: Fasada, tmp_path: Path) -> None:
    odpowiedz = _klient(tmp_path).post(
        "/op/bank/podatek_zapisz/formularz", data=_dane(organ="Urząd", dzien="15.10.2026")
    )
    assert odpowiedz.status_code == 200
    assert "nie jest datą" not in odpowiedz.text


def test_zapis_ze_zla_data_nie_zapisuje_i_oddaje_formularz_z_bledem(fasada: Fasada, tmp_path: Path) -> None:
    odpowiedz = _klient(tmp_path).post("/op/bank/podatek_zapisz", data=_dane(organ="Urząd", dzien=ZLA_DATA))
    assert odpowiedz.status_code == 422
    assert 'value="31.02.2026"' in odpowiedz.text
    assert "nie jest datą" in odpowiedz.text
    assert fasada.wykonane == []


def test_formularz_otwarty_ze_zla_data_w_adresie_pokazuje_blad_bez_odmowy_strony(
    fasada: Fasada, tmp_path: Path
) -> None:
    odpowiedz = _klient(tmp_path).get(f"/op/bank/podatek_zapisz?organ=Urz%C4%85d&dzien={ZLA_DATA}")
    assert odpowiedz.status_code == 200
    assert 'value="31.02.2026"' in odpowiedz.text
    assert "nie jest datą" in odpowiedz.text
