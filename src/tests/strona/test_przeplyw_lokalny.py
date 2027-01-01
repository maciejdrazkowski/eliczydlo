"""Przepływ strony lokalnej: „Nowa firma” z listy firm, rezygnacja i odnośniki budowane tą samą drogą co program.

Aplikację składa `zbuduj_lokalna`, tak jak `uruchom_lokalna`, a nie ręczne `podlacz_*`. Dzięki temu test widzi
trasę `/pierwsze-uruchomienie` dokładnie wtedy, gdy program ją montuje. Dane są fikcyjne, katalog tymczasowy.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from eliczydlo.okno import wybor
from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import start
from eliczydlo.strona.ekrany import EKRANY, Ekran
from eliczydlo.strona.firmy import firmy
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.lokalna import Bilety, Koniec, zbuduj_lokalna
from eliczydlo.strona.menu import adres_operacji
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.srodowisko import srodowisko_bez_operacji

ORIGIN = "http://127.0.0.1:43127"
KLUCZ = "klucz-przeplyw"
CSRF = "csrf-przeplyw"
NIP_A = "1122004005"
NIP_B = "1234563218"
# Odnośniki i formularze w HTML: `href`, `action` i `hx-post` z adresem programu
_HREF = re.compile(r'href="(/[^"#?]*)')
_ACTION = re.compile(r'(?:action|hx-post)="(/[^"#?]*)')


def _ustawienia(katalog: Path, tryb: Tryb) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ORIGIN,
        stan=katalog / "stan",
        zegar=Zegar(staly=datetime(2027, 1, 1, 12, 0, tzinfo=WARSZAWA)),
    )


def _program(
    ust: UstawieniaStrony, firma_id: str, rejestr: object | None = None, ekrany: tuple[Ekran, ...] = ()
) -> tuple[object, TestClient]:
    # Składa aplikację tą samą funkcją co `uruchom_lokalna`; `rejestr` podmienia tylko środowisko testu.
    # Pusty rejestr nie ma modułu pcc, więc bez własnych ekranów; prawdziwy rejestr bierze `EKRANY`.
    sr = srodowisko_bez_operacji(ust.rejestr.parent)
    if rejestr is not None:
        sr = dataclasses.replace(sr, rejestr=rejestr)  # type: ignore[arg-type]
    app = zbuduj_lokalna(ust, sr, Bilety(), KLUCZ, Koniec(), ekrany=ekrany)
    magazyn = cast("dict[str, Tozsamosc]", app.state.sesje)  # type: ignore[attr-defined]
    magazyn[KLUCZ] = Tozsamosc(osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF)
    klient = TestClient(app, base_url=ORIGIN, follow_redirects=False)  # type: ignore[arg-type]
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ, domain="127.0.0.1")
    return app, klient


def _firma(katalog: Path, ust: UstawieniaStrony, nip: str, nazwa: str) -> Path:
    dom = katalog / nip
    dom.mkdir(parents=True)
    config = dom / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    dopisz_firme(ust.rejestr, WpisFirmy(id=nip, nazwa=nazwa, config=config.resolve()))
    return config


def _sha(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


def _dane(katalog: Path, nip: str, nazwa: str) -> dict[str, str]:
    return {
        "droga": "nowa",
        "csrf": CSRF,
        "nip": nip,
        "nazwa": nazwa,
        "forma": "JDG",
        "opodatkowanie": "SKALA",
        # JDG na skali ma dwie księgi, więc bez wyboru program odmawia przy polu Księga
        "ksiega": "KPIR",
        "vat": "ZWOLNIONY",
        "data_rozpoczecia": "2027-01-01",
        "katalog": str(katalog),
    }


def _ma_trase(app: object, metoda: str, sciezka: str) -> bool:
    # Trasa pasuje, gdy jej wzorzec pasuje do adresu i obsługuje metodę. Montaż plików nie ma listy metod.
    for trasa in app.routes:  # type: ignore[attr-defined]
        wzorzec = getattr(trasa, "path_regex", None)
        if wzorzec is None or wzorzec.fullmatch(sciezka) is None:
            continue
        metody = getattr(trasa, "methods", None)
        if metody is None or metoda in metody:
            return True
    return False


def _odnosniki(html: str) -> tuple[tuple[str, str], ...]:
    # Odnośnik to GET, a formularz i `hx-post` to POST, więc każdy adres sprawdza się z właściwą metodą
    pary = [("GET", adres) for adres in _HREF.findall(html)] + [("POST", adres) for adres in _ACTION.findall(html)]
    return tuple(dict.fromkeys(pary))


@pytest.fixture
def gotowe(monkeypatch: pytest.MonkeyPatch) -> None:
    # Lista gotowości jest pusta w produkcji, więc założenie firmy w teście wymaga gotowych modułów
    podmien_gotowe(monkeypatch)


def test_nowa_firma_z_listy_wraca_z_firma_b_a_nienaruszona(tmp_path: Path, gotowe: None) -> None:
    ust = _ustawienia(tmp_path, Tryb.LOKALNY)
    config_a = _firma(tmp_path, ust, NIP_A, "Firma A")
    przed = _sha(config_a)
    app, klient = _program(ust, NIP_A)

    lista = klient.get("/firmy")
    assert lista.status_code == 200
    assert "Firma A" in lista.text
    assert 'href="/pierwsze-uruchomienie#droga-nowa"' in lista.text

    assert klient.get("/pierwsze-uruchomienie").status_code == 200
    katalog_b = tmp_path / "firma-b"
    odpowiedz = klient.post(
        "/pierwsze-uruchomienie", data=_dane(katalog_b, NIP_B, "Firma B"), headers={"Origin": ORIGIN}
    )
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/"

    magazyn = cast("dict[str, Tozsamosc]", app.state.sesje)  # type: ignore[attr-defined]
    assert magazyn[KLUCZ].firma_id == NIP_B
    po = klient.get("/firmy")
    assert "Firma A" in po.text and "Firma B" in po.text
    assert {wpis.id for wpis in firmy(ust)} == {NIP_A, NIP_B}
    assert _sha(config_a) == przed


def test_rezygnacja_w_polowie_zostawia_firme_a(tmp_path: Path, gotowe: None) -> None:
    ust = _ustawienia(tmp_path, Tryb.LOKALNY)
    _firma(tmp_path, ust, NIP_A, "Firma A")
    app, klient = _program(ust, NIP_A)

    formularz = klient.get("/pierwsze-uruchomienie")
    assert formularz.status_code == 200
    # Link powrotu musi być na ekranie, inaczej rezygnacja nie ma wyjścia
    assert 'href="/firmy"' in formularz.text

    # Połowa formularza: bez formy, opodatkowania i VAT, więc zapis odmawia i nic nie powstaje
    niepelny = klient.post(
        "/pierwsze-uruchomienie",
        data={"droga": "nowa", "csrf": CSRF, "nip": NIP_B, "nazwa": "Firma B", "katalog": str(tmp_path / "firma-b")},
        headers={"Origin": ORIGIN},
    )
    assert niepelny.status_code == 422
    assert not (tmp_path / "firma-b").exists()

    assert klient.get("/firmy").status_code == 200
    magazyn = cast("dict[str, Tozsamosc]", app.state.sesje)  # type: ignore[attr-defined]
    assert magazyn[KLUCZ].firma_id == NIP_A
    assert {wpis.id for wpis in firmy(ust)} == {NIP_A}


def test_kody_strony_sa_obslugiwane_przez_okno() -> None:
    # Strona wysyła 21 po zapisie ustawień i 22 po wyborze dotychczasowego programu; okno obsługuje oba
    assert start.KOD_PO_ZAPISIE == wybor.KOD_USTAWIEN == 21
    assert start.KOD_DOTYCHCZASOWEGO == wybor.KOD_DALEJ == 22
    assert wybor.KOD_ZLECENIA == 20


def test_koniec_niesie_kod_wyjscia() -> None:
    koniec = Koniec()
    koniec.zakoncz(21)
    assert koniec.czekaj() == 21
    zwykly = Koniec()
    zwykly.zakoncz()
    assert zwykly.czekaj() == 0


@pytest.mark.parametrize("tryb", [Tryb.LOKALNY, Tryb.KOPIA])
def test_odnosniki_z_listy_firm_maja_trase_w_trybie(tmp_path: Path, tryb: Tryb) -> None:
    ust = _ustawienia(tmp_path, tryb)
    _firma(tmp_path, ust, NIP_A, "Firma A")
    app, klient = _program(ust, NIP_A)
    for metoda, adres in _odnosniki(klient.get("/firmy").text):
        assert _ma_trase(app, metoda, adres), f"{tryb.name}: brak trasy {metoda} {adres}"


def test_nowa_firma_nie_ma_odnosnika_poza_lokalnym(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, Tryb.KOPIA)
    _firma(tmp_path, ust, NIP_A, "Firma A")
    app, klient = _program(ust, NIP_A)
    assert "/pierwsze-uruchomienie" not in klient.get("/firmy").text
    assert not _ma_trase(app, "GET", "/pierwsze-uruchomienie")


def test_kazda_pozycja_menu_dodaj_i_czynnosc_ma_trase_w_programie(tmp_path: Path) -> None:
    # Cały rejestr programu, nie przykładowy: każdy adres z menu, przycisku „Dodaj”, czynności wiersza i ekranu
    ust = _ustawienia(tmp_path, Tryb.LOKALNY)
    _firma(tmp_path, ust, NIP_A, "Firma A")
    app, _ = _program(ust, NIP_A, rejestr=REJESTR, ekrany=EKRANY)
    adresy: set[str] = set()
    for op in REJESTR.wszystkie():
        if op.menu is not None:
            adresy.add(adres_operacji(op.klucz))
        if isinstance(op.wynik, WynikLista):
            if op.wynik.dodaj:
                adresy.add(_adres_dodaj(op.wynik.dodaj))
            adresy.update(adres_operacji(czynnosc.operacja) for czynnosc in op.wynik.czynnosci)
    adresy.update(ekran.adres for ekran in EKRANY)
    for adres in sorted(adresy):
        assert _ma_trase(app, "GET", adres), f"brak trasy GET {adres}"


def _adres_dodaj(klucz: str) -> str:
    # „Dodaj” prowadzi przez ekran, jeśli operacja go ma, inaczej na trasę operacji
    op = REJESTR.operacja(klucz)
    return op.ekran or adres_operacji(klucz)
