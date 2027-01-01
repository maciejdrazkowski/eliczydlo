"""Odbiór FG, krok 8a i 5a po stronie strony: zapis ostatniej firmy, lista po zniknięciu jej configu, nagłówek.

Dane są fikcyjne. Pliki leżą w katalogu tymczasowym. Testy zapisu ostatniej firmy i zdania o brakującej
firmie czerwienią się, dopóki kod ich nie spełni. Nie zmieniają wartości oczekiwanych.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import cast

from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.okno.wybor import wybierz
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.firmy import WpisFirmy, dopisz_firme
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.srodowisko import srodowisko_bez_operacji

FIRMA_A = "1122004005"
FIRMA_B = "1234563218"
KLUCZ_SESJI = "klucz-sesji-odbior"
CSRF = "csrf-odbior"
ADRES = "http://127.0.0.1:43127"


def _ustawienia(tmp_path: Path) -> UstawieniaStrony:
    # Katalog danych to `appdata/eliczydlo`, tak jak szuka go okno, więc zapis i odczyt `okno.toml` się spotykają
    katalog = tmp_path / "appdata" / "eliczydlo"
    katalog.mkdir(parents=True, exist_ok=True)
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=tmp_path / "stan",
        zegar=Zegar(staly=datetime(2027, 1, 1, 12, 0, tzinfo=WARSZAWA)),
    )


def _firma(ust: UstawieniaStrony, tmp_path: Path, nip: str) -> Path:
    # Stara baza jako pusty plik, tak jak w testach listy firm: wystarcza do otwarcia firmy w sesji
    dom = tmp_path / "firmy" / nip
    dom.mkdir(parents=True)
    config = dom / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    (dom / "eliczydlo.db").write_bytes(b"")
    dopisz_firme(ust.rejestr, WpisFirmy(id=nip, nazwa=f"Firma {nip}", config=config.resolve()))
    return config.resolve()


def _zalogowany(ust: UstawieniaStrony, firma_id: str) -> TestClient:
    # Sesja w magazynie aplikacji, tak jak ją zakłada logowanie; klient ma ciasteczko i adres programu
    app: FastAPI = utworz(ust, srodowisko_bez_operacji(ust.rejestr.parent))
    sesje = cast("dict[str, Tozsamosc]", app.state.sesje)
    sesje[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF)
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


# Punkt 8a: otwarcie firmy zapisuje jej NIP w `okno.toml` jako ostatnią firmę.
def test_otwarcie_firmy_zapisuje_jej_nip_w_oknie_toml(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path, FIRMA_A)
    _firma(ust, tmp_path, FIRMA_B)
    klient = _zalogowany(ust, FIRMA_A)

    odpowiedz = klient.post(f"/firmy/{FIRMA_B}/otworz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 303
    okno = (ust.rejestr.parent / "okno.toml").read_text(encoding="utf-8")
    assert f'ostatnia = "{FIRMA_B}"' in okno


# Punkt 8a: po przejściu z A na B i ponownym starcie otwiera się B.
# Cała droga: zapis przez stronę, potem odczyt przez wybór programu w oknie.
def test_po_przejsciu_na_b_restart_otwiera_b(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path, FIRMA_A)
    config_b = _firma(ust, tmp_path, FIRMA_B)
    klient = _zalogowany(ust, FIRMA_A)
    assert klient.post(f"/firmy/{FIRMA_B}/otworz", data={"csrf": CSRF}).status_code == 303

    wybrany = wybierz((), {"APPDATA": str(tmp_path / "appdata")}, tmp_path / "stan")

    assert wybrany.config == config_b


# Punkt 8a: po usunięciu configu ostatniej firmy `/firmy` pokazuje listę z jej nazwą i zdaniem,
# że firmy nie znaleziono. Lista nie otwiera bazy.
def test_zniknal_config_ostatniej_firmy_pokazuje_liste_ze_zdaniem(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    config_a = _firma(ust, tmp_path, FIRMA_A)
    (ust.rejestr.parent / "okno.toml").write_text(
        f'[okno]\ntryb = "lokalny"\nwidok = "okno"\nostatnia = "{FIRMA_A}"\n', encoding="utf-8"
    )
    config_a.unlink()
    klient = _zalogowany(ust, FIRMA_A)

    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 200
    assert f"Firma {FIRMA_A}" in odpowiedz.text
    # Opis kroku podaje tylko sens zdania („której nie znaleziono”), więc test sprawdza ten fragment
    assert "nie znaleziono" in odpowiedz.text


# Punkt 5a: nagłówek strony programu ma przycisk „Zakończ program”.
def test_naglowek_strony_ma_zakoncz_program(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    klient = _zalogowany(ust, FIRMA_A)

    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 200
    assert "Zakończ program" in odpowiedz.text
