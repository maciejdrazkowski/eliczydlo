"""Ekran czynności PCC na stronie: pola dla rodzaju, przeliczenie, odmowa zapisu i zła data. Dane fikcyjne.

Rejestr jest prawdziwy, usługa PCC liczy na bazie testowej z migracjami. Atrapy są tylko tam, gdzie strona
dotyka sesji, tożsamości i ramy, bo testy nie mają firmy w katalogu programu.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.ekrany import pcc_czynnosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Formularz, Pole, Rama
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import atrapy_portow
from tests.moduly.pcc_przepisy import PrzepisyPcc

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ZEGAR = Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=WARSZAWA))
ADRES_EKRANU = "/pcc/czynnosc"
ADRES_ZAPISU = "/op/pcc/czynnosc_zapisz"
ADRES_PRZELICZ = ADRES_ZAPISU + "/formularz"

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)

# Pola każdej czynności: rodzaj, dzień i wartość pytane zawsze
BAZA = frozenset({"rodzaj", "dzien", "wartosc"})
OSOBA_Z_ART_4A = frozenset(
    {"wczesniej_od_tej_osoby", "akt_notarialny", "osoba_z_art_4a", "pieniadze_na_rachunek", "deklaracja"}
)


def _jeden_okres(cechy: Cechy) -> tuple[OkresCech, ...]:
    return (OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),)


def _kontekst(katalog: Path, okresy: tuple[OkresCech, ...]) -> Kontekst:
    conn = baza_testowa(katalog / "pcc.sqlite")
    firma = Firma(id="firma-pcc", nazwa="Firma PCC", okresy=okresy)
    return dataclasses.replace(kontekst_testowy(conn), firma=firma, przepisy=PrzepisyPcc(), zegar=ZEGAR)


def _odmowa(request: Request, wyjatek: Exception) -> HTMLResponse:
    assert isinstance(wyjatek, Odmowa)
    return HTMLResponse(wyjatek.komunikat, status_code=400)


@dataclasses.dataclass
class Strona:
    klient: TestClient
    widoki: list[tuple[object, int]]
    wykonane: list[object]


@pytest.fixture
def strona(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[tuple[OkresCech, ...]], Strona]:
    # Każdy test podaje okresy cech firmy; zapis idzie przez prawdziwą usługę, odmowa wraca jak z wykonania
    def zbuduj(okresy: tuple[OkresCech, ...]) -> Strona:
        k = _kontekst(tmp_path, okresy)
        widoki: list[tuple[object, int]] = []
        wykonane: list[object] = []
        oryginal = operacje._odpowiedz

        @contextmanager
        def sesja_falszywa(sr: Srodowisko, config: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
            yield k

        def wykonaj_usluga(sr: Srodowisko, z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
            wykonane.append(z.dane)
            try:
                wynik = z.op.wykonaj(k, z.dane)
            except Odmowa as odmowa:
                return Wykonanie(z.id_polecenia, z.op.klucz, StanWykonania.ODMOWA, None, odmowa.opis(), powtorka=False)
            return Wykonanie(z.id_polecenia, z.op.klucz, StanWykonania.WYKONANE, wynik, None, powtorka=False)

        def nagraj(s: object, request: Request, widok: object, k_: object, status: int = 200) -> HTMLResponse:
            widoki.append((widok, status))
            return oryginal(s, request, widok, k_, status)  # type: ignore[arg-type]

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
        monkeypatch.setattr(operacje, "wykonaj", wykonaj_usluga)
        monkeypatch.setattr(operacje, "_odpowiedz", nagraj)

        sr = Srodowisko(
            rejestr=REJESTR,
            zegar=ZEGAR,
            porty=lambda config: atrapy_portow(),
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
            zegar=ZEGAR,
        )
        app = FastAPI()
        app.add_exception_handler(Odmowa, _odmowa)
        app.state.ustawienia = ust
        app.state.ekrany = (pcc_czynnosc.EKRAN,)
        operacje.podlacz_operacje(app, ust, sr)
        return Strona(TestClient(app), widoki, wykonane)

    return zbuduj


def _klucze(formularz: Formularz) -> frozenset[str]:
    return frozenset(pole.klucz for czesc in formularz.czesci for pole in getattr(czesc, "pola", ()))


def _pole(formularz: Formularz, klucz: str) -> Pole:
    for czesc in formularz.czesci:
        for pole in getattr(czesc, "pola", ()):
            if pole.klucz == klucz:
                return pole
    raise AssertionError(f"Formularz nie ma pola {klucz}")


def _dane(**pola: str) -> dict[str, str]:
    return {"csrf": CSRF, "id_polecenia": ID, **pola}


@pytest.mark.parametrize(
    ("cechy", "wybor", "oczekiwane"),
    [
        (JDG, {"rodzaj": "ZAKUP_OD_OSOBY_PRYWATNEJ"}, BAZA),
        (JDG, {"rodzaj": "POZYCZKA_UDZIELONA"}, BAZA | {"oprocentowana"}),
        (JDG, {"rodzaj": "POZYCZKA_ZACIAGNIETA"}, BAZA | {"pozyczkodawca", "oprocentowana"} | OSOBA_Z_ART_4A),
        (SPOLKA_CYWILNA, {"rodzaj": "UMOWA_SPOLKI"}, BAZA | {"forma_umowy"}),
        (SPOLKA_CYWILNA, {"rodzaj": "UMOWA_SPOLKI", "forma_umowy": "AKT_NOTARIALNY"}, BAZA | {"forma_umowy", "oplaty"}),
        (
            SPOLKA_CYWILNA,
            {"rodzaj": "ZMIANA_UMOWY_SPOLKI", "rodzaj_zmiany": "UZYWANIE_NIEODPLATNE"},
            BAZA | {"forma_umowy", "rodzaj_zmiany", "czas_uzywania"},
        ),
        (SPOLKA_ZOO, {"rodzaj": "UMOWA_SPOLKI"}, BAZA | {"forma_umowy", "oplaty"}),
        (
            SPOLKA_ZOO,
            {"rodzaj": "ZMIANA_UMOWY_SPOLKI", "rodzaj_zmiany": "WKLAD"},
            BAZA | {"forma_umowy", "rodzaj_zmiany", "oplaty"},
        ),
        (
            SPOLKA_ZOO,
            {"rodzaj": "ZMIANA_UMOWY_SPOLKI", "rodzaj_zmiany": "PODWYZSZENIE_KAPITALU", "forma_umowy": "PISEMNA"},
            BAZA | {"forma_umowy", "rodzaj_zmiany", "oplaty", "czesc_zwolniona", "przewidziane_w_umowie"},
        ),
    ],
)
def test_ekran_pokazuje_pola_wybranego_rodzaju_dla_formy(
    strona: Callable[[tuple[OkresCech, ...]], Strona], cechy: Cechy, wybor: dict[str, str], oczekiwane: frozenset[str]
) -> None:
    s = strona(_jeden_okres(cechy))
    odpowiedz = s.klient.get(f"{ADRES_EKRANU}?{urlencode(wybor)}")
    assert odpowiedz.status_code == 200
    widok, status = s.widoki[-1]
    assert status == 200
    assert _klucze(widok.dane.formularz) == oczekiwane
    assert _pole(widok.dane.formularz, "rodzaj").wybrane == wybor["rodzaj"]


def test_przeliczenie_pokazuje_pola_nowego_rodzaju_i_nic_nie_zapisuje(strona: Callable[[tuple[OkresCech, ...]], Strona]) -> None:
    s = strona(_jeden_okres(JDG))
    odpowiedz = s.klient.post(ADRES_PRZELICZ, data=_dane(rodzaj="POZYCZKA_UDZIELONA", dzien="01.01.2027", wartosc="5000.00"))
    assert odpowiedz.status_code == 200
    widok, _status = s.widoki[-1]
    assert _klucze(widok.dane.formularz) == BAZA | {"oprocentowana"}
    assert _pole(widok.dane.formularz, "rodzaj").wybrane == "POZYCZKA_UDZIELONA"
    assert _pole(widok.dane.formularz, "wartosc").wartosc == "5000.00"
    # Przeliczenie układa formularz od nowa, więc usługa zapisu nie dostaje żadnego polecenia
    assert s.wykonane == []


@pytest.mark.parametrize(
    ("cechy", "wybor", "oczekiwane"),
    [
        (JDG, {"rodzaj": "POZYCZKA_UDZIELONA"}, BAZA | {"oprocentowana"}),
        (SPOLKA_CYWILNA, {"rodzaj": "UMOWA_SPOLKI", "forma_umowy": "PISEMNA"}, BAZA | {"forma_umowy"}),
        (SPOLKA_ZOO, {"rodzaj": "UMOWA_SPOLKI", "forma_umowy": "PISEMNA"}, BAZA | {"forma_umowy", "oplaty"}),
    ],
)
def test_odmowa_zapisu_zachowuje_wartosci_i_zestaw_pol(
    strona: Callable[[tuple[OkresCech, ...]], Strona], cechy: Cechy, wybor: dict[str, str], oczekiwane: frozenset[str]
) -> None:
    s = strona(_jeden_okres(cechy))
    # Zero nie przechodzi walidacji wartości, więc usługa odmawia, a formularz ma zostać taki, jak go wypełniono
    odpowiedz = s.klient.post(ADRES_ZAPISU, data=_dane(**wybor, dzien="01.01.2027", wartosc="0.00"))
    widok, status = s.widoki[-1]
    assert odpowiedz.status_code == status != 200
    assert len(s.wykonane) == 1, "odmowa powinna dojść do usługi zapisu"
    formularz = widok.dane.formularz
    assert _klucze(formularz) == oczekiwane
    assert _pole(formularz, "rodzaj").wybrane == wybor["rodzaj"]
    assert _pole(formularz, "dzien").wartosc == "01.01.2027"
    assert _pole(formularz, "wartosc").wartosc == "0.00"
    assert _pole(formularz, "wartosc").blad != ""


@pytest.mark.parametrize(
    ("dzien", "wykonane"),
    [
        # Luty nie ma 31 dni, więc pole odmawia przed usługą
        ("31.02.2026", 0),
        # Dzień z przyszłości odmawia usługa, więc dochodzi do niej jedno polecenie
        ("02.01.2027", 1),
    ],
)
def test_zla_data_daje_formularz_z_bledem_przy_polu(
    strona: Callable[[tuple[OkresCech, ...]], Strona], dzien: str, wykonane: int
) -> None:
    s = strona(_jeden_okres(JDG))
    odpowiedz = s.klient.post(ADRES_ZAPISU, data=_dane(rodzaj="POZYCZKA_UDZIELONA", dzien=dzien, wartosc="5000.00"))
    widok, status = s.widoki[-1]
    assert odpowiedz.status_code == status != 200
    assert len(s.wykonane) == wykonane
    pole = _pole(widok.dane.formularz, "dzien")
    assert pole.blad != ""
    assert pole.wartosc == dzien
    assert _pole(widok.dane.formularz, "rodzaj").wybrane == "POZYCZKA_UDZIELONA"


# Spółka cywilna do końca 2026, od 2027 spółka z o.o. Dzisiaj (1.01.2027) firma jest już spółką z o.o.
DWIE_FORMY = (
    OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 12, 31)), cechy=SPOLKA_CYWILNA),
    OkresCech(okno=Okno(od=date(2027, 1, 1), do=None), cechy=SPOLKA_ZOO),
)


@pytest.mark.parametrize(
    ("dzien", "oczekiwane"),
    [
        # Pola idą za formą z dnia czynności (cywilna), a nie za dzisiejszą formą (z o.o.)
        ("10.12.2026", BAZA | {"forma_umowy"}),
        ("2026-12-10", BAZA | {"forma_umowy"}),
        ("31.12.2026", BAZA | {"forma_umowy"}),
        ("01.01.2027", BAZA | {"forma_umowy", "oplaty"}),
        # Brak daty to dziś, a zła data wraca błędem przy polu i też liczy się na dziś
        ("", BAZA | {"forma_umowy", "oplaty"}),
        ("31.02.2027", BAZA | {"forma_umowy", "oplaty"}),
    ],
)
def test_pola_czynnosci_ida_za_forma_z_dnia_czynnosci_nie_z_dzisiaj(
    strona: Callable[[tuple[OkresCech, ...]], Strona], dzien: str, oczekiwane: frozenset[str]
) -> None:
    s = strona(DWIE_FORMY)
    zapytanie = urlencode({"rodzaj": "UMOWA_SPOLKI", "dzien": dzien})
    odpowiedz = s.klient.get(f"{ADRES_EKRANU}?{zapytanie}")
    assert odpowiedz.status_code == 200
    widok, status = s.widoki[-1]
    assert status == 200
    assert _klucze(widok.dane.formularz) == oczekiwane
