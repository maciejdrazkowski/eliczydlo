"""Ekran awaryjny bazy: zdanie, rada i przyciski dla każdej przyczyny z tabeli kontraktu FG.

Dane są fikcyjne. Firma ma config w katalogu tymczasowym. Przyczynę podmienia się tam, gdzie test chce konkretny kod
odmowy, bo pliki bazy w teście nie mają wywołać dokładnie tego błędu SQLite. Ekran, szablon i sesja są prawdziwe.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from eliczydlo.silnik.odmowa import OpisOdmowy, Odmowa
from eliczydlo.strona import awaria
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.awaria import podlacz_odtworzenie
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.srodowisko import srodowisko_bez_operacji
from tests.strona.test_nowe_ksiegi import ADRES, CSRF, KLUCZ_SESJI, NAGLOWEK_ZRODLA, NIP, _firma, _ustawienia

ADRES_AWARII = f"/firmy/{NIP}/awaria"
ADRES_OTWORZ = f"/firmy/{NIP}/otworz"
ADRES_AKTUALIZUJ = f"/firmy/{NIP}/nowe-ksiegi/aktualizuj"
NAZWA_ZLECENIA = "zlecenie-ksiag.json"


def _klient(ust: UstawieniaStrony, *, odtwarzanie: bool = False) -> TestClient:
    app = utworz(ust, srodowisko_bez_operacji(ust.rejestr.parent), ekrany=())
    if odtwarzanie:
        podlacz_odtworzenie(app, ust, lambda kod: None)
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=NIP, csrf=CSRF
    )
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


def _przyczyna(kod: str, komunikat: str, co_dalej: str) -> OpisOdmowy:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej).opis()


# Przyczyny z tabeli: kod odmowy, zdanie i rada z kontraktu FG, czy jest odtworzenie, dokąd wiedzie „Spróbuj ponownie”
PRZYCZYNY = [
    pytest.param(
        _przyczyna("rdzen.migracja_nieudana", "Migracja padła.", "Cokolwiek."),
        "Aktualizacja bazy się nie udała.",
        "Spróbuj ponownie. Przed aktualizacją powstała kopia.",
        False,
        ADRES_AKTUALIZUJ,
        id="nieudana-aktualizacja",
    ),
    pytest.param(
        _przyczyna("baza.zajeta", "Baza zajęta.", "Cokolwiek."),
        "Bazę trzyma inny program. Dane są całe.",
        "Zamknij drugie okno programu.",
        False,
        ADRES_OTWORZ,
        id="baza-zajeta",
    ),
    pytest.param(
        _przyczyna(
            "baza.nowsza_niz_program",
            "Baza nowsza.",
            "Zainstaluj wersję programu z migracją 0062 albo nowszą.",
        ),
        "Baza pochodzi z nowszej wersji programu. Dane są całe.",
        "Zainstaluj wersję programu z migracją 0062 albo nowszą.",
        False,
        ADRES_OTWORZ,
        id="baza-nowsza",
    ),
    pytest.param(
        _przyczyna("baza.uszkodzona", "Baza uszkodzona.", "Cokolwiek."),
        "Plik bazy jest uszkodzony.",
        "Odtwórz kopię.",
        True,
        ADRES_OTWORZ,
        id="baza-uszkodzona",
    ),
    pytest.param(
        _przyczyna("firma.brak_pliku", "Brak pliku.", "Cokolwiek."),
        "Nie ma pliku bazy.",
        "Odtwórz kopię.",
        True,
        ADRES_OTWORZ,
        id="brak-bazy",
    ),
    pytest.param(
        _przyczyna("przeniesienie.zagubiona", "Plik zniknął.", "Cokolwiek."),
        "Nie ma pliku bazy.",
        "Odtwórz kopię.",
        True,
        ADRES_OTWORZ,
        id="zagubiona",
    ),
]


@pytest.mark.parametrize("opis, zdanie, rada, odtwarza, ponow", PRZYCZYNY)
def test_przyczyna_pokazuje_zdanie_rade_i_przycisk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    opis: OpisOdmowy,
    zdanie: str,
    rada: str,
    odtwarza: bool,
    ponow: str,
) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path, stara=False)
    monkeypatch.setattr(awaria, "_powod_zatrzymania", lambda wpis: opis)

    odpowiedz = _klient(ust).get(ADRES_AWARII)

    assert odpowiedz.status_code == 200
    tekst = odpowiedz.text
    assert zdanie in tekst
    assert rada in tekst
    assert f'action="{ponow}"' in tekst
    assert "Spróbuj ponownie" in tekst
    assert ("<h3>Odtwórz kopię</h3>" in tekst) is odtwarza


def test_odtworzenie_bez_kopii_mowi_gdzie_jej_szukano(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path, stara=False)
    monkeypatch.setattr(awaria, "_powod_zatrzymania", lambda wpis: _przyczyna("firma.brak_pliku", "x", "y"))

    tekst = _klient(ust).get(ADRES_AWARII).text

    assert "nie ma kopii" in tekst
    assert "/awaria/odtworz/" not in tekst


def test_zajeta_baza_nie_pokazuje_odtworzenia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path, stara=False)
    monkeypatch.setattr(awaria, "_powod_zatrzymania", lambda wpis: _przyczyna("baza.zajeta", "x", "y"))

    tekst = _klient(ust).get(ADRES_AWARII).text

    assert "<h3>Odtwórz kopię</h3>" not in tekst
    assert "/awaria/odtworz/" not in tekst


def test_firma_bez_przyczyny_wraca_na_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path, stara=False)
    monkeypatch.setattr(awaria, "_powod_zatrzymania", lambda wpis: None)

    odpowiedz = _klient(ust).get(ADRES_AWARII)

    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/"


def test_zapis_odtworzenia_bez_zgodnego_podgladu_nic_nie_zapisuje(tmp_path: Path) -> None:
    # Bez zgodnego skrótu podglądu zlecenie nie powstaje: ramka nie ma czego uruchomić
    ust = _ustawienia(tmp_path)
    ust.stan.mkdir(parents=True)
    _firma(ust, tmp_path, stara=False)

    odpowiedz = _klient(ust, odtwarzanie=True).post(
        f"{ADRES_AWARII}/odtworz/brak-kopii.sqlite/zapisz",
        data={"csrf": CSRF, "skrot_podgladu": "zly-skrot", "id_polecenia": "a" * 32},
        headers=NAGLOWEK_ZRODLA,
    )

    assert not (ust.stan / NAZWA_ZLECENIA).exists()


def test_podglad_nieznanej_kopii_pokazuje_odmowe_bez_zlecenia(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    ust.stan.mkdir(parents=True)
    _firma(ust, tmp_path, stara=False)

    odpowiedz = _klient(ust, odtwarzanie=True).post(
        f"{ADRES_AWARII}/odtworz/brak-kopii.sqlite",
        data={"csrf": CSRF},
        headers=NAGLOWEK_ZRODLA,
    )

    assert odpowiedz.status_code == 200
    assert "Wróć do ekranu awaryjnego" in odpowiedz.text
    assert not (ust.stan / NAZWA_ZLECENIA).exists()


def test_trasy_odtworzenia_nie_powstaja_na_serwerze(tmp_path: Path) -> None:
    # Na serwerze odtworzenie robi administrator poleceniem, więc POST nie ma trasy
    ust = UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=None,
        zegar=_ustawienia(tmp_path).zegar,
    )
    app = utworz(ust, srodowisko_bez_operacji(tmp_path), ekrany=())
    podlacz_odtworzenie(app, ust, lambda kod: None)

    sciezki = {getattr(trasa, "path", "") for trasa in app.routes}

    assert "/firmy/{id}/awaria/odtworz/{kopia}" not in sciezki
