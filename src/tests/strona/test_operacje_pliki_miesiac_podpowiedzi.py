"""Strona operacji: „Pobierz wszystkie”, miesiąc po zapisie, podpowiedzi i plik przy odczycie.

Usługi są atrapami, a dane są fikcyjne. Atrapy przechwytują to, o co strona pyta, więc test
widzi tylko wejście i odpowiedź strony.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WynikKarta,
    WynikLista,
)
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.odmowy import status_odmowy
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 23, 32, tzinfo=WARSZAWA))
LIMIT_PLIKU = 10
ORGANY = ("Urząd Skarbowy w Krakowie", "Urząd Skarbowy w Warszawie", "Zakład ZUS w Krakowie")


@dataclass(frozen=True, slots=True)
class Podatek:
    organ: str
    dzien: date


@dataclass(frozen=True, slots=True)
class Zapisany:
    id: int
    organ: str


@dataclass(frozen=True, slots=True)
class Rok:
    rok: int


@dataclass(frozen=True, slots=True)
class Pliki:
    plik_a: str
    plik_b: str


@dataclass(frozen=True, slots=True)
class OdczytPliku:
    plik: Plik


@dataclass(frozen=True, slots=True)
class Przeczytany:
    nazwa: str
    bajty: int


@dataclass(frozen=True, slots=True)
class WierszPlikow:
    id: int
    plik_a: str
    plik_b: str


@dataclass(frozen=True, slots=True)
class ListaPlikow:
    wiersze: tuple[WierszPlikow, ...]
    uwagi: tuple[str, ...] = ()


def _organy(k: Kontekst) -> tuple[str, ...]:
    return ORGANY


def _lista_plikow(k: Kontekst, d: Rok) -> ListaPlikow:
    # Lista wymaga adnotacji zwrotu, z której kolumny biorą typ; lambda jej nie ma
    return ListaPlikow(wiersze=())


def _zapisz_podatek(k: Kontekst, d: Podatek) -> Zapisany:
    return Zapisany(id=7, organ=d.organ)


def _przeczytaj(k: Kontekst, d: OdczytPliku) -> Przeczytany:
    return Przeczytany(nazwa=d.plik.nazwa, bajty=len(d.plik.tresc))


def _pliki_adres_a(w: Pliki) -> str:
    return f"/pliki/{w.plik_a}"


def _pliki_adres_b(w: Pliki) -> str:
    return f"/pliki/{w.plik_b}"


PODATEK = Operacja(
    klucz="bank.podatek_zapisz",
    nazwa="Zapisz podatek",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje podatek.",
    polecenie=Podatek,
    wykonaj=_zapisz_podatek,
    pola=(PoleWejscia("organ", "Organ", podpowiedzi=_organy), PoleWejscia("dzien", "Dzień")),
    wynik=WynikKarta(lambda w: f"Zapisano podatek dla: {w.organ}."),
    cofniecie="Podatek poprawisz w zestawieniu.",
    dzien=lambda d: d.dzien,
)
PODGLAD = Operacja(
    klucz="bank.pliki_podglad",
    nazwa="Pliki rozliczenia",
    skutek=Skutek.ODCZYT,
    opis="Pokazuje pliki rozliczenia.",
    polecenie=Rok,
    wykonaj=lambda k, d: Pliki(plik_a="plik-a", plik_b="plik-b"),
    pola=(PoleWejscia("rok", "Rok"),),
    wynik=WynikKarta(
        lambda w: "Pliki rozliczenia.",
        pola=(
            KolumnaWyniku("plik_a", "Pierwszy", adres=_pliki_adres_a),
            KolumnaWyniku("plik_b", "Drugi", adres=_pliki_adres_b),
        ),
    ),
)
ODCZYT_PLIKU = Operacja(
    klucz="bank.plik_odczyt",
    nazwa="Odczyt pliku",
    skutek=Skutek.ODCZYT,
    opis="Czyta wgrany plik.",
    polecenie=OdczytPliku,
    wykonaj=_przeczytaj,
    pola=(PoleWejscia("plik", "Plik", limit_bajtow=LIMIT_PLIKU),),
    wynik=WynikKarta(lambda w: f"Przeczytano {w.nazwa}."),
)
LISTA_ZAPISU = Operacja(
    klucz="bank.lista_zapisu",
    nazwa="Lista zapisów",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje i pokazuje listę.",
    polecenie=Rok,
    wykonaj=_lista_plikow,
    pola=(PoleWejscia("rok", "Rok"),),
    wynik=WynikLista(
        kolumny=(
            KolumnaWyniku("plik_a", "Pierwszy", adres=lambda w: f"/pliki/{cast(WierszPlikow, w).plik_a}"),
            KolumnaWyniku("plik_b", "Drugi", adres=lambda w: f"/pliki/{cast(WierszPlikow, w).plik_b}"),
        ),
        pusto="Brak.",
    ),
    cofniecie="Zapis poprawisz w liście.",
)
LISTA_ODCZYTU = Operacja(
    klucz="bank.lista_odczytu",
    nazwa="Lista odczytu",
    skutek=Skutek.ODCZYT,
    opis="Pokazuje listę.",
    polecenie=Rok,
    wykonaj=_lista_plikow,
    pola=(PoleWejscia("rok", "Rok"),),
    wynik=WynikLista(
        kolumny=(
            KolumnaWyniku("plik_a", "Pierwszy", adres=lambda w: f"/pliki/{cast(WierszPlikow, w).plik_a}"),
            KolumnaWyniku("plik_b", "Drugi", adres=lambda w: f"/pliki/{cast(WierszPlikow, w).plik_b}"),
        ),
        pusto="Brak.",
    ),
)
MODUL = SimpleNamespace(OPERACJE=(PODATEK, PODGLAD, ODCZYT_PLIKU, LISTA_ZAPISU, LISTA_ODCZYTU))


class Fasada:
    """Atrapy usług, które strona woła; testy ustawiają im wynik i czytają, o co je zapytano."""

    def __init__(self) -> None:
        self.tylko_odczyt = False
        self.wynik_odczytu: object = Pliki(plik_a="plik-a", plik_b="plik-b")
        self.odczyty: list[object] = []
        self.wykonane: list[object] = []
        self.wynik_wykonaj: Wykonanie[object] = Wykonanie(
            id_polecenia=ID,
            operacja=PODATEK.klucz,
            stan=StanWykonania.WYKONANE,
            wynik=Zapisany(id=7, organ=""),
            odmowa=None,
            powtorka=False,
        )


@pytest.fixture
def fasada(monkeypatch: pytest.MonkeyPatch) -> Fasada:
    f = Fasada()
    k = cast(
        Kontekst,
        SimpleNamespace(zegar=ZEGAR, firma=SimpleNamespace(na_dzien=lambda dzien: None)),
    )

    @contextmanager
    def sesja_falszywa(
        sr: Srodowisko, config: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object
    ) -> Iterator[Kontekst]:
        yield k

    def odczytaj(sr: Srodowisko, config: Path, wykonawca: object, op: object, dane: object) -> object:
        f.odczyty.append(dane)
        return f.wynik_odczytu

    def wykonaj(sr: Srodowisko, z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
        f.wykonane.append(z.dane)
        return f.wynik_wykonaj

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(
            config=Path("config.toml"), baza=Path("baza.sqlite"), tylko_odczyt=f.tylko_odczyt, powod=""
        ),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)
    monkeypatch.setattr(operacje, "odczytaj", odczytaj)
    monkeypatch.setattr(operacje, "wykonaj", wykonaj)
    return f


def _ustawienia(tryb: Tryb = Tryb.LOKALNY) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=ZEGAR,
    )


def _odmowa(request: Request, wyjatek: Exception) -> HTMLResponse:
    assert isinstance(wyjatek, Odmowa)
    return HTMLResponse(wyjatek.komunikat, status_code=status_odmowy(wyjatek.opis()))


def _klient(tmp: Path, tryb: Tryb = Tryb.LOKALNY, *, przekierowania: bool = True) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(Odmowa, _odmowa)
    ust = _ustawienia(tryb)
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
    return TestClient(app, follow_redirects=przekierowania)


def _dane(**pola: str) -> dict[str, str]:
    return {"csrf": CSRF, "id_polecenia": ID, **pola}


def test_wynik_z_dwoma_plikami_na_serwerze_ma_pobierz_wszystkie(fasada: Fasada, tmp_path: Path) -> None:
    html = _klient(tmp_path, Tryb.SERWER).get("/op/bank/pliki_podglad?rok=2026").text
    assert "Pobierz wszystkie" in html
    assert 'href="/pliki/wszystkie?klucz=plik-a&amp;klucz=plik-b"' in html


def test_wynik_z_jednym_plikiem_nie_ma_pobierz_wszystkie(fasada: Fasada, tmp_path: Path) -> None:
    fasada.wynik_odczytu = Pliki(plik_a="plik-a", plik_b="")
    html = _klient(tmp_path, Tryb.SERWER).get("/op/bank/pliki_podglad?rok=2026").text
    assert "Pobierz wszystkie" not in html
    assert "/pliki/wszystkie" not in html


def test_lokalnie_pobierz_wszystkie_idzie_na_pokaz_pierwszego_pliku(fasada: Fasada, tmp_path: Path) -> None:
    html = _klient(tmp_path, Tryb.LOKALNY).get("/op/bank/pliki_podglad?rok=2026").text
    assert 'action="/pliki/plik-a/pokaz"' in html
    assert "/pliki/wszystkie" not in html


def _wynik_listy_plikow() -> ListaPlikow:
    return ListaPlikow(wiersze=(WierszPlikow(id=1, plik_a="plik-a", plik_b="plik-b"),))


def test_zapisany_wynik_listy_pokazuje_pobierz_wszystkie_na_wykonaniu(
    fasada: Fasada, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Zapis listy idzie na `/wykonania/{id}`, a tam wynik jest tym samym widokiem co po odczycie
    wykonanie = Wykonanie(
        id_polecenia=ID,
        operacja=LISTA_ZAPISU.klucz,
        stan=StanWykonania.WYKONANE,
        wynik=_wynik_listy_plikow(),
        odmowa=None,
        powtorka=False,
    )
    monkeypatch.setattr(operacje, "stan", lambda k, op, id_: wykonanie if op.klucz == LISTA_ZAPISU.klucz else None)
    html = _klient(tmp_path, Tryb.SERWER).get(f"/wykonania/{ID}").text
    assert "Pobierz wszystkie" in html
    assert 'href="/pliki/wszystkie?klucz=plik-a&amp;klucz=plik-b"' in html


def test_zapisany_wynik_listy_lokalnie_otwiera_pierwszy_plik(
    fasada: Fasada, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wykonanie = Wykonanie(
        id_polecenia=ID,
        operacja=LISTA_ZAPISU.klucz,
        stan=StanWykonania.WYKONANE,
        wynik=_wynik_listy_plikow(),
        odmowa=None,
        powtorka=False,
    )
    monkeypatch.setattr(operacje, "stan", lambda k, op, id_: wykonanie if op.klucz == LISTA_ZAPISU.klucz else None)
    html = _klient(tmp_path, Tryb.LOKALNY).get(f"/wykonania/{ID}").text
    assert 'action="/pliki/plik-a/pokaz"' in html
    assert "/pliki/wszystkie" not in html


def test_zapisany_wynik_z_jednym_plikiem_nie_ma_pobierz_wszystkie(
    fasada: Fasada, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wynik = ListaPlikow(wiersze=(WierszPlikow(id=1, plik_a="plik-a", plik_b=""),))
    wykonanie = Wykonanie(
        id_polecenia=ID,
        operacja=LISTA_ZAPISU.klucz,
        stan=StanWykonania.WYKONANE,
        wynik=wynik,
        odmowa=None,
        powtorka=False,
    )
    monkeypatch.setattr(operacje, "stan", lambda k, op, id_: wykonanie if op.klucz == LISTA_ZAPISU.klucz else None)
    html = _klient(tmp_path, Tryb.SERWER).get(f"/wykonania/{ID}").text
    assert "Pobierz wszystkie" not in html


def test_lista_odczytu_nie_ma_pobierz_wszystkie(fasada: Fasada, tmp_path: Path) -> None:
    fasada.wynik_odczytu = _wynik_listy_plikow()
    html = _klient(tmp_path, Tryb.SERWER).get("/op/bank/lista_odczytu?rok=2026").text
    assert "/pliki/plik-a" in html
    assert "Pobierz wszystkie" not in html


def test_zapis_z_dniem_konczy_sie_na_miesiacu_zapisu_z_ramy_nie(fasada: Fasada, tmp_path: Path) -> None:
    odpowiedz = _klient(tmp_path, przekierowania=False).post(
        "/op/bank/podatek_zapisz?miesiac=2026-11",
        data=_dane(organ="Urząd Skarbowy w Krakowie", dzien="2026-10-15"),
    )
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/wykonania/{ID}?miesiac=2026-10"


def test_organ_spoza_listy_zapisuje_sie_bez_zmian(fasada: Fasada, tmp_path: Path) -> None:
    _klient(tmp_path, przekierowania=False).post(
        "/op/bank/podatek_zapisz",
        data=_dane(organ="Urząd Gminy Nowa Wieś", dzien="2026-10-15"),
    )
    assert fasada.wykonane == [Podatek(organ="Urząd Gminy Nowa Wieś", dzien=date(2026, 10, 15))]


def test_wybrany_z_listy_zastepuje_fragment_wpisany_w_polu(fasada: Fasada, tmp_path: Path) -> None:
    _klient(tmp_path, przekierowania=False).post(
        "/op/bank/podatek_zapisz",
        data={
            "csrf": CSRF,
            "id_polecenia": ID,
            "organ": "Urząd",
            "dzien": "2026-10-15",
            "podpowiedz.organ": "Urząd Skarbowy w Krakowie",
        },
    )
    assert fasada.wykonane == [Podatek(organ="Urząd Skarbowy w Krakowie", dzien=date(2026, 10, 15))]


def test_podpowiedzi_to_nazwy_z_wpisanym_tekstem_bez_wzgledu_na_wielkosc_liter(fasada: Fasada, tmp_path: Path) -> None:
    html = _klient(tmp_path).get("/op/bank/podatek_zapisz?organ=KRAK").text
    assert 'name="podpowiedz.organ" value="Urząd Skarbowy w Krakowie"' in html
    assert 'name="podpowiedz.organ" value="Zakład ZUS w Krakowie"' in html
    assert "Warszawie" not in html


def test_plik_przy_odczycie_daje_wynik_i_nie_zmienia_tabel_ani_katalogu(fasada: Fasada, tmp_path: Path) -> None:
    przed = sorted(p.name for p in tmp_path.iterdir())
    # Tyle zwraca `_przeczytaj` dla wgranego pliku, a atrapa oddaje wynik za operację
    fasada.wynik_odczytu = Przeczytany(nazwa="dane.csv", bajty=5)
    odpowiedz = _klient(tmp_path).post(
        "/op/bank/plik_odczyt",
        data=_dane(),
        files={"plik": ("dane.csv", b"12345")},
    )
    assert odpowiedz.status_code == 200
    assert "Przeczytano dane.csv." in odpowiedz.text
    assert fasada.wykonane == []
    assert len(fasada.odczyty) == 1
    odczytany = cast(OdczytPliku, fasada.odczyty[0])
    assert odczytany.plik.nazwa == "dane.csv"
    assert odczytany.plik.tresc == b"12345"
    assert sorted(p.name for p in tmp_path.iterdir()) == przed


def test_plik_przy_odczycie_w_kopii_daje_409(fasada: Fasada, tmp_path: Path) -> None:
    fasada.tylko_odczyt = True
    odpowiedz = _klient(tmp_path).post("/op/bank/plik_odczyt", data=_dane(), files={"plik": ("dane.csv", b"12345")})
    assert odpowiedz.status_code == 409
    assert fasada.odczyty == []


def test_plik_wiekszy_od_limitu_o_jeden_bajt_daje_413(fasada: Fasada, tmp_path: Path) -> None:
    odpowiedz = _klient(tmp_path).post(
        "/op/bank/plik_odczyt",
        data=_dane(),
        files={"plik": ("dane.csv", b"x" * (LIMIT_PLIKU + 1))},
    )
    assert odpowiedz.status_code == 413
    assert fasada.odczyty == []


def test_plik_dokladnie_w_limicie_przechodzi(fasada: Fasada, tmp_path: Path) -> None:
    fasada.wynik_odczytu = Przeczytany(nazwa="dane.csv", bajty=LIMIT_PLIKU)
    odpowiedz = _klient(tmp_path).post(
        "/op/bank/plik_odczyt",
        data=_dane(),
        files={"plik": ("dane.csv", b"x" * LIMIT_PLIKU)},
    )
    assert odpowiedz.status_code == 200
