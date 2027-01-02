"""Ekran Nowe księgi: brak starej bazy, raport z różnicami i raport bez różnic.

Dane są fikcyjne. Odpowiedź operacji sprawdzenia podmienia się tam, gdzie test chce konkretny raport,
a sam ekran, jego straż sesji i jego szablon działają prawdziwe.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from eliczydlo.przeniesienie.dowod import DowodTabeli, RoznicaKomorki, Suma
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import nowe_ksiegi
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.srodowisko import srodowisko_bez_operacji

# Poprawna suma kontrolna NIP-u, bo rejestr firm przyjmuje tylko takie numery
NIP = "1122004005"
ADRES = "http://127.0.0.1:43127"
KLUCZ_SESJI = "klucz-sesji-nowe-ksiegi"
CSRF = "csrf-nowe-ksiegi"
NAGLOWEK_ZRODLA = {"Origin": ADRES}
ADRES_SPRAWDZ = f"/firmy/{NIP}/nowe-ksiegi/sprawdz"


def _ustawienia(katalog: Path) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=katalog / "stan",
        zegar=Zegar(),
    )


def _firma(ust: UstawieniaStrony, katalog: Path) -> None:
    config = (katalog / "firma" / "config.toml").resolve()
    config.parent.mkdir(parents=True)
    config.write_text(f'[firma]\nnip = "{NIP}"\nnazwa = "Firma Testowa"\n', encoding="utf-8")
    dopisz_firme(ust.rejestr, WpisFirmy(id=NIP, nazwa="Firma Testowa", config=config))


def _klient(ust: UstawieniaStrony) -> TestClient:
    app = utworz(ust, srodowisko_bez_operacji(ust.rejestr.parent), ekrany=())
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=NIP, csrf=CSRF
    )
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


def _sprawdz(klient: TestClient) -> str:
    odpowiedz = klient.post(ADRES_SPRAWDZ, data={"csrf": CSRF}, headers=NAGLOWEK_ZRODLA)
    assert odpowiedz.status_code == 200
    return odpowiedz.text


def _raport(zgodny: bool, kontrole: tuple[Suma, ...], roznice: tuple[RoznicaKomorki, ...]) -> Raport:
    tabele = (DowodTabeli(tabela="faktura", wierszy_przed=3, wierszy_po=3, sumy=(), roznice=roznice),)
    return Raport(
        skrot="skrot-fikcyjny",
        zgodny=zgodny,
        pelny=True,
        brakujace_moduly=(),
        tabele=tabele,
        kontrole=kontrole,
        sprawy=(),
        przyjete=(),
        pominiete=(),
        zmiany=(),
        ostrzezenia=(),
        odmowy=(),
        niesprawdzone=(),
    )


def test_brak_starej_bazy_pokazuje_odmowe_i_dotychczasowy_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust)

    def brak_starej(*_args: object, **_kwargs: object) -> Raport:
        raise Odmowa(
            kod="przeniesienie.nie_przelaczona",
            komunikat="Firma nie ma starego pliku bazy, więc nie ma czego przełączyć.",
            co_dalej="Otwórz dotychczasowy program i sprawdź, czy firma ma plik bazy.",
        )

    monkeypatch.setattr(nowe_ksiegi, "odczytaj", brak_starej)
    tekst = _sprawdz(klient)
    assert "Firma nie ma starego pliku bazy" in tekst
    assert "Otwórz dotychczasowy program" in tekst
    assert f'action="{ADRES_SPRAWDZ}"' not in tekst


def test_raport_z_roznicami_pokazuje_sumy_i_roznice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust)
    raport = _raport(
        zgodny=False,
        kontrole=(Suma(nazwa="przychod", przed="1500.00", po="1500.00"), Suma(nazwa="vat", przed="345.00", po="300.00")),
        roznice=(RoznicaKomorki(tabela="faktura", klucz="2", kolumna="vat", przed="345.00", po="300.00"),),
    )
    monkeypatch.setattr(nowe_ksiegi, "odczytaj", lambda *_a, **_k: raport)
    tekst = _sprawdz(klient)
    assert "Sumy po przeniesieniu nie zgadzają się" in tekst
    assert "faktura, 2, vat" in tekst
    assert "345.00" in tekst
    assert "300.00" in tekst
    assert "Otwórz dotychczasowy program" in tekst
    assert "Raport zgodny" not in tekst


def test_raport_bez_roznic_pokazuje_zgodnosc_bez_dotychczasowego_programu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust)
    raport = _raport(
        zgodny=True,
        kontrole=(Suma(nazwa="przychod", przed="1500.00", po="1500.00"), Suma(nazwa="vat", przed="345.00", po="345.00")),
        roznice=(),
    )
    monkeypatch.setattr(nowe_ksiegi, "odczytaj", lambda *_a, **_k: raport)
    tekst = _sprawdz(klient)
    assert "Raport zgodny: sumy przed i po są takie same." in tekst
    assert "1500.00" in tekst
    assert "345.00" in tekst
    assert "Otwórz dotychczasowy program" not in tekst
    assert "Sumy po przeniesieniu nie zgadzają się" not in tekst
