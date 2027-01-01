"""Trasa `/wiele` na stronie: podgląd grupy, zlecenie z jej skrótem i odmowy przez żądania HTTP.

Firma, baza i sesja są prawdziwe, w katalogu tymczasowym. Zlecenie idzie do kolejki, a wykonawca zadań
w tym samym procesie wysyła dokumenty dopiero wtedy, gdy test wywoła jego przejścia. Bramka jest atrapą,
która zapisuje wysłane numery. Operacje wiele dokumentów i zapisu z plikiem deklaruje ten plik, bo rejestr
programu ich nie ma.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from starlette.responses import Response

from eliczydlo.moduly import spis
from eliczydlo.operacje import srodowisko as srodowisko_modul
from eliczydlo.operacje.deklaracja import (
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WieleDokumentow,
    WynikKarta,
)
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import przygotuj_wiele
from eliczydlo.operacje.zadania import wykonuj_zadania
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.potwierdzenie import sprawdz
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.odmowy import status_odmowy
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.porty import atrapy_portow

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
CSRF = "token-wiele"
ID = "b" * 32
ZLE_SKROT = "0" * 16
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.STRONA)
ADRES = "/op/faktury/wyslij_grupe"
ADRES_WGRANIA = "/op/bank/wgraj_plik"
FIRMA = Firma(
    id="1",
    nazwa="Firma testowa",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.SKALA,
                vat=StatusVat.ZWOLNIONY,
            ),
        ),
    ),
)
# Numery wysłane przez atrapę bramki i jej odpowiedzi pod id_polecenia, czyszczone przed każdym testem
WYSLANE: list[int] = []
ODPOWIEDZI: dict[str, str] = {}


@dataclass(frozen=True, slots=True)
class Faktura:
    numer: int


@dataclass(frozen=True, slots=True)
class Podglad:
    numer: int
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


@dataclass(frozen=True, slots=True)
class Wgranie:
    plik: Plik


def _podglad(k: Kontekst, dane: Faktura) -> Podglad:
    return Podglad(numer=dane.numer, skutki=(f"Wysyłka FV-{dane.numer} jest nieodwracalna.",))


def _wyslij(k: Kontekst, dane: Faktura) -> Wynik:
    # Usługa wysyła tylko to, co człowiek potwierdził, i zapisuje odpowiedź pod id_polecenia, skąd program ją czyta
    sprawdz(k, _podglad(k, dane))
    assert k.id_polecenia is not None
    WYSLANE.append(dane.numer)
    ODPOWIEDZI[k.id_polecenia] = "przyjeta"
    return Wynik(tekst="przyjeta")


def _odczytaj_wynik(k: Kontekst, id_polecenia: str) -> Wynik | None:
    odpowiedz = ODPOWIEDZI.get(id_polecenia)
    return None if odpowiedz is None else Wynik(tekst=odpowiedz)


WIELE = Operacja(
    klucz="faktury.wyslij_grupe",
    nazwa="Wyślij faktury",
    skutek=Skutek.SIEC,
    opis="Wysyła zaznaczone faktury do atrapy bramki.",
    polecenie=Faktura,
    wykonaj=_wyslij,
    pola=(PoleWejscia("numer", "Numer"),),
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad,
        pytanie=lambda p: f"Wysłać fakturę FV-{p.numer}?",
        dane=(),
        przycisk="Wyślij",
        wiele=WieleDokumentow(
            pytanie=lambda n: f"Wysłać {n} faktury?",
            przycisk=lambda n: f"Wyślij {n} faktury",
            wiersz=lambda p: ("Numer", f"FV-{p.numer}"),
        ),
    ),
    stan_wyniku=lambda w: StanWykonania.WYKONANE,
    odczytaj_wynik=_odczytaj_wynik,
    wynik=WynikKarta(zdanie=lambda w: w.tekst),
    cofniecie="",
)


def _podglad_wgrania(k: Kontekst, dane: Wgranie) -> Podglad:
    return Podglad(numer=0, skutki=("Plik trafi do zapisu.",))


def _wgraj(k: Kontekst, dane: Wgranie) -> Wynik:
    return Wynik(tekst=dane.plik.nazwa)


# Operacja z plikiem i potwierdzeniem: strona jej jeszcze nie przyjmuje i odsyła do wiersza poleceń
WGRANIE = Operacja(
    klucz="bank.wgraj_plik",
    nazwa="Wgraj plik",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje wgrany plik po potwierdzeniu.",
    polecenie=Wgranie,
    wykonaj=_wgraj,
    pola=(PoleWejscia("plik", "Plik", limit_bajtow=1024, rozszerzenia=(".csv",)),),
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_wgrania,
        pytanie=lambda p: "Zapisać plik?",
        dane=(),
        przycisk="Zapisz",
    ),
    wynik=WynikKarta(zdanie=lambda w: w.tekst),
    cofniecie="Plik usuniesz z listy.",
)
MODUL = SimpleNamespace(OPERACJE=(WIELE, WGRANIE))


@dataclass(frozen=True, slots=True)
class Scena:
    klient: TestClient
    sr: Srodowisko
    config: Path
    baza: Path


def _odmowa(request: Request, wyjatek: Exception) -> HTMLResponse:
    assert isinstance(wyjatek, Odmowa)
    return HTMLResponse(wyjatek.komunikat, status_code=status_odmowy(wyjatek.opis()))


def _zbuduj_scena(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Scena:
    # Prawdziwa baza i sesja w katalogu tymczasowym; podmienione są tylko tożsamość, dostęp i rama strony
    WYSLANE.clear()
    ODPOWIEDZI.clear()
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    baza = baza_firmy(config)
    conn = otworz(baza)
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    monkeypatch.setattr(srodowisko_modul, "wczytaj_firme", lambda conn: FIRMA)
    monkeypatch.setattr(srodowisko_modul.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: ())
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: ())
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: ())
    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(config=config, baza=baza, tylko_odczyt=False, powod=""),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k: Rama())
    zegar = Zegar(staly=CHWILA)
    sr = Srodowisko(
        rejestr=Rejestr(moduly=(MODUL,)),
        zegar=zegar,
        porty=lambda _config: atrapy_portow(),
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
        zegar=zegar,
    )
    app = FastAPI()
    app.add_exception_handler(Odmowa, _odmowa)
    app.state.ustawienia = ust
    app.state.ekrany = ()
    operacje.podlacz_operacje(app, ust, sr)
    return Scena(klient=TestClient(app, follow_redirects=False), sr=sr, config=config, baza=baza)


@pytest.fixture
def scena(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Scena:
    return _zbuduj_scena(tmp_path, monkeypatch)


def _skrot_w_html(html: str) -> str:
    dopasowanie = re.search(r'name="skrot_podgladu" value="([^"]+)"', html)
    assert dopasowanie is not None
    return dopasowanie.group(1)


def _wiersze(baza: Path) -> list[tuple[str, str | None, str]]:
    # Stan, grupa i operacja każdego wiersza wykonania w tej firmie
    conn = sqlite3.connect(baza)
    try:
        return conn.execute("SELECT stan, id_grupy, operacja FROM wykonanie_operacji ORDER BY stan").fetchall()
    finally:
        conn.close()


def _podglad_grupy(scena: Scena, wybrane: list[str]) -> Response:
    return scena.klient.post(ADRES + "/wiele", data={"csrf": CSRF, "id_polecenia": ID, "wybrane": wybrane})


def _zlec_grupe(scena: Scena, wybrane: list[str], skrot: str, przepisz: str = "2") -> Response:
    return scena.klient.post(
        ADRES + "/wykonaj",
        data={
            "csrf": CSRF,
            "id_polecenia": ID,
            "wybrane": wybrane,
            "skrot_podgladu": skrot,
            "przepisz": przepisz,
        },
    )


def _przetworz_kolejke(scena: Scena, zadania: int) -> None:
    # Jedno przejście wykonawcy bierze jedno zadanie, więc po `zadania` przejściach kolejka jest pusta
    stop = threading.Event()
    przejscia = 0

    def configi() -> tuple[Path, ...]:
        nonlocal przejscia
        przejscia += 1
        if przejscia > zadania:
            stop.set()
        return (scena.config,)

    wykonuj_zadania(configi, stop, scena.sr)


def test_podglad_pokazuje_kazdy_wybrany_dokument_i_jego_skutki(scena: Scena) -> None:
    odpowiedz = _podglad_grupy(scena, ["1", "2"])
    assert odpowiedz.status_code == 200
    assert "FV-1" in odpowiedz.text
    assert "FV-2" in odpowiedz.text
    assert "Wysyłka FV-1 jest nieodwracalna." in odpowiedz.text
    assert "Wysyłka FV-2 jest nieodwracalna." in odpowiedz.text
    assert _wiersze(scena.baza) == []


def test_formularz_podgladu_niesie_wybrane_i_skrot_podgladu(scena: Scena) -> None:
    odpowiedz = _podglad_grupy(scena, ["1", "2"])
    oczekiwany = przygotuj_wiele(scena.sr, scena.config, WYKONAWCA, WIELE, (Faktura(numer=1), Faktura(numer=2))).skrot
    assert odpowiedz.status_code == 200
    assert 'name="wybrane" value="1"' in odpowiedz.text
    assert 'name="wybrane" value="2"' in odpowiedz.text
    assert _skrot_w_html(odpowiedz.text) == oczekiwany
    assert _wiersze(scena.baza) == []


def test_zlecenie_z_wlasciwym_skrotem_przechodzi_na_liste_grupy(scena: Scena) -> None:
    skrot = _skrot_w_html(_podglad_grupy(scena, ["1", "2"]).text)
    odpowiedz = _zlec_grupe(scena, ["1", "2"], skrot)
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/wykonania?grupa={ID}"
    assert _wiersze(scena.baza) == [("zlecone", ID, WIELE.klucz), ("zlecone", ID, WIELE.klucz)]
    assert WYSLANE == []


def test_zlecenie_z_nieaktualnym_skrotem_jest_odrzucone(scena: Scena) -> None:
    odpowiedz = _zlec_grupe(scena, ["1", "2"], ZLE_SKROT)
    assert odpowiedz.status_code == 409
    assert "Dane zmieniły się po podglądzie." in odpowiedz.text
    assert _wiersze(scena.baza) == []
    assert WYSLANE == []


def test_zlecenie_bez_zaznaczenia_daje_odmowe(scena: Scena) -> None:
    skrot = _skrot_w_html(_podglad_grupy(scena, ["1", "2"]).text)
    odpowiedz = _zlec_grupe(scena, [], skrot)
    assert odpowiedz.status_code == 409
    assert "Nie wybrano żadnego dokumentu." in odpowiedz.text
    assert _wiersze(scena.baza) == []
    assert WYSLANE == []


def test_podglad_bez_zaznaczenia_daje_odmowe(scena: Scena) -> None:
    odpowiedz = _podglad_grupy(scena, [])
    assert odpowiedz.status_code == 409
    assert "Nie wybrano żadnego dokumentu." in odpowiedz.text
    assert _wiersze(scena.baza) == []


def test_podglad_ze_zlym_wyborem_daje_odmowe(scena: Scena) -> None:
    odpowiedz = _podglad_grupy(scena, ["1", "x"])
    assert odpowiedz.status_code == 409
    assert "Jeden z wybranych dokumentów nie ma numeru." in odpowiedz.text
    assert _wiersze(scena.baza) == []


def test_podglad_z_powtorzonym_dokumentem_daje_odmowe(scena: Scena) -> None:
    odpowiedz = _podglad_grupy(scena, ["1", "1"])
    assert odpowiedz.status_code == 409
    assert "Ten dokument jest na liście więcej niż raz." in odpowiedz.text
    assert _wiersze(scena.baza) == []


def test_zapis_pojedynczy_dla_wielu_dokumentow_daje_odmowe_wiele_dokumentow(scena: Scena) -> None:
    odpowiedz = scena.klient.post(ADRES, data={"csrf": CSRF, "id_polecenia": ID, "numer": "1"})
    assert odpowiedz.status_code == 409
    assert "Dokumenty wysyła się razem, a nie z jednego formularza." in odpowiedz.text
    assert _wiersze(scena.baza) == []


def test_formularz_z_zlymi_danymi_potwierdzenia_daje_odmowe_zle_dane(scena: Scena) -> None:
    odpowiedz = scena.klient.post(ADRES + "/formularz", data={"csrf": CSRF, "id_polecenia": ID, "dane": "{nie-json"})
    assert odpowiedz.status_code == 409
    assert "Dane potwierdzenia nie dotarły w całości." in odpowiedz.text
    assert _wiersze(scena.baza) == []


def test_wykonanie_operacji_z_plikiem_daje_odmowe_plik_w_konsoli(scena: Scena) -> None:
    odpowiedz = scena.klient.post(
        ADRES_WGRANIA + "/wykonaj",
        data={"csrf": CSRF, "id_polecenia": ID, "dane": "{}", "skrot_podgladu": ZLE_SKROT},
    )
    assert odpowiedz.status_code == 409
    assert "Ta operacja pracuje z plikiem, a strona go jeszcze nie przyjmuje." in odpowiedz.text
    assert _wiersze(scena.baza) == []


def test_powtorzone_zlecenie_nie_wysyla_dokumentow_drugi_raz(scena: Scena) -> None:
    skrot = _skrot_w_html(_podglad_grupy(scena, ["1", "2"]).text)
    pierwsze = _zlec_grupe(scena, ["1", "2"], skrot)
    drugie = _zlec_grupe(scena, ["1", "2"], skrot)
    assert pierwsze.status_code == 303
    assert drugie.status_code == 303
    assert drugie.headers["location"] == f"/wykonania?grupa={ID}"
    assert _wiersze(scena.baza) == [("zlecone", ID, WIELE.klucz), ("zlecone", ID, WIELE.klucz)]
    _przetworz_kolejke(scena, zadania=2)
    # Każdy dokument wyszedł raz, mimo dwóch zleceń tego samego podglądu
    assert sorted(WYSLANE) == [1, 2]
    assert _wiersze(scena.baza) == [("wykonane", ID, WIELE.klucz), ("wykonane", ID, WIELE.klucz)]
