"""Lista operacji odczytu na stronie: filtry, szukanie, suma, strony, rodzaje kolumn i okresy.

Lista z filtrami, szukaniem i sumą jest zadeklarowana w tym module, żeby testy nie zależały od pozycji rejestru
programu. Każdy test sprawdza jedno zachowanie na danych fikcyjnych. Odczyt jest atrapą w `strona.operacje`,
więc testy sprawdzają to, co liczy i pokazuje strona, a nie bazę firmy.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from eliczydlo.operacje.deklaracja import CzynnoscWiersza, FiltrListy, KolumnaWyniku, Operacja, Skutek, WynikLista
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.operacje import podlacz_operacje, tabela_operacji
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama, RodzajKolumny, Tabela
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 23, 32, tzinfo=WARSZAWA))
DZIEN = date(2026, 2, 14)
MIESIAC = Okres.miesiac(2026, 2)


@dataclass(frozen=True, slots=True)
class Pozycja:
    id: int
    nazwa: str
    kod: str
    kwota: Decimal
    data: date
    liczba: int
    okres: Okres
    oplacona: bool


@dataclass(frozen=True, slots=True)
class WynikListy:
    wiersze: tuple[Pozycja, ...]
    uwagi: tuple[str, ...] = ()
    razem: Decimal = Decimal("0")


@dataclass(frozen=True, slots=True)
class PokazListe:
    pass


def pokaz_liste(k: Kontekst, d: PokazListe) -> WynikListy:
    # Atrapa: w testach wynik podaje `fasada.wynik`, więc ta funkcja nie jest wołana
    return WynikListy(wiersze=())


def _oplacona(w: Pozycja) -> bool:
    return w.oplacona


def _duze(w: Pozycja) -> bool:
    return w.kwota > Decimal("100")


FILTR_OPLACONE = FiltrListy("oplacone", "Opłacone", _oplacona)
FILTR_DUZE = FiltrListy("duze", "Powyżej 100 zł", _duze)
KOLUMNY_NAZWA_KWOTA = (KolumnaWyniku("nazwa", "Nazwa"), KolumnaWyniku("kwota", "Kwota"))

LISTA = Operacja(
    klucz="ksiegi.lista",
    nazwa="Lista pozycji",
    opis="Pozycje księgi.",
    skutek=Skutek.ODCZYT,
    polecenie=PokazListe,
    wykonaj=pokaz_liste,
    pola=(),
    wynik=WynikLista(
        kolumny=KOLUMNY_NAZWA_KWOTA,
        pusto="Nie ma pozycji.",
        filtry=(FILTR_OPLACONE, FILTR_DUZE),
        szukaj=("nazwa",),
        suma=(("kwota", "razem"),),
    ),
)
MODUL = SimpleNamespace(OPERACJE=(LISTA,))
REJESTR_PROBNY = Rejestr(moduly=(MODUL,))


def _bez_blokady(w: Pozycja) -> str:
    return ""


CZYNNOSC_OKRES = CzynnoscWiersza(operacja="ksiegi.okres_zmien", z_wiersza=(("okres", "okres"),), blokada=_bez_blokady)
CZTERY = (
    Pozycja(1, "Pozycja 001", "KOD", Decimal("50"), DZIEN, 1, MIESIAC, True),
    Pozycja(2, "Pozycja 002", "KOD", Decimal("200"), DZIEN, 2, MIESIAC, True),
    Pozycja(3, "Pozycja 003", "KOD", Decimal("300"), DZIEN, 3, MIESIAC, False),
    Pozycja(4, "Pozycja 004", "KOD", Decimal("10"), DZIEN, 4, MIESIAC, False),
)


def _poz(
    nr: int,
    *,
    kwota: str = "50",
    oplacona: bool = False,
    nazwa: str = "",
    kod: str = "KOD",
    okres: Okres = MIESIAC,
) -> Pozycja:
    return Pozycja(
        id=nr,
        nazwa=nazwa or f"Pozycja {nr:03d}",
        kod=kod,
        kwota=Decimal(kwota),
        data=DZIEN,
        liczba=nr,
        okres=okres,
        oplacona=oplacona,
    )


def _wynik(*wiersze: Pozycja, razem: Decimal = Decimal("0")) -> WynikListy:
    return WynikListy(wiersze=wiersze, razem=razem)


def _lista(**zmiany: object) -> Operacja:
    # Kopia operacji z innymi polami listy; każdy test zmienia tylko to, czego dotyczy
    return replace(LISTA, wynik=replace(LISTA.wynik, **zmiany))


def _wiersze(t: Tabela) -> tuple[str, ...]:
    return tuple(wiersz.id for wiersz in t.wiersze)


def test_liczniki_obu_filtrow_ida_z_calej_listy_gdy_pierwszy_jest_aktywny() -> None:
    # Drugi filtr liczy pozycje z całej listy, a nie z wierszy już zawężonych przez pierwszy aktywny filtr
    t = tabela_operacji(LISTA, _wynik(*CZTERY), (("filtr", "oplacone"),), REJESTR_PROBNY)
    assert [(filtr.liczba, filtr.aktywny) for filtr in t.filtry] == [(2, True), (2, False)]


def test_aktywny_filtr_zaweza_wiersze_do_pasujacych() -> None:
    oplacone = tabela_operacji(LISTA, _wynik(*CZTERY), (("filtr", "oplacone"),), REJESTR_PROBNY)
    duze = tabela_operacji(LISTA, _wynik(*CZTERY), (("filtr", "duze"),), REJESTR_PROBNY)
    assert _wiersze(oplacone) == ("1", "2")
    assert _wiersze(duze) == ("2", "3")


def test_szukanie_nie_rozroznia_wielkosci_liter() -> None:
    wynik = _wynik(_poz(1, nazwa="Bank Alfa"), _poz(2, nazwa="Inny bank"))
    t = tabela_operacji(LISTA, wynik, (("szukaj", "bANK aLF"),), REJESTR_PROBNY)
    assert _wiersze(t) == ("1",)
    assert t.szukanie is not None
    assert t.szukanie.wartosc == "bANK aLF"


def test_szukanie_nie_wchodzi_w_kolumny_spoza_szukaj() -> None:
    # Kolumna `kod` jest w tabeli, ale nie ma jej w `szukaj`, więc jej tekst nie trafia do wyniku
    op = _lista(kolumny=(KolumnaWyniku("nazwa", "Nazwa"), KolumnaWyniku("kod", "Kod")))
    wynik = _wynik(_poz(1, nazwa="Bank Alfa", kod="KOD1"), _poz(2, nazwa="Inny", kod="ALFA"))
    assert _wiersze(tabela_operacji(op, wynik, (("szukaj", "alfa"),), REJESTR_PROBNY)) == ("1",)


def test_suma_to_pole_z_wyniku_programu_a_nie_suma_wierszy() -> None:
    op = _lista(kolumny=KOLUMNY_NAZWA_KWOTA, suma=(("kwota", "razem"),))
    wynik = _wynik(_poz(1, kwota="10"), _poz(2, kwota="20"), razem=Decimal("999.00"))
    t = tabela_operacji(op, wynik, (), REJESTR_PROBNY)
    assert [komorka.tekst for komorka in t.suma] == ["", "999.00"]


def test_bez_sumy_w_deklaracji_tabela_nie_ma_wiersza_sumy() -> None:
    t = tabela_operacji(_lista(suma=()), _wynik(_poz(1)), (), REJESTR_PROBNY)
    assert t.suma == ()


def test_pierwsza_strona_ma_sto_wierszy_i_odsylacz_do_drugiej() -> None:
    wynik = _wynik(*(_poz(nr) for nr in range(1, 151)))
    t = tabela_operacji(LISTA, wynik, (), REJESTR_PROBNY)
    assert _wiersze(t) == tuple(str(nr) for nr in range(1, 101))
    assert t.nastepne == "/op/ksiegi/lista?strona=2"


def test_druga_strona_ma_reszte_bez_odsylacza() -> None:
    wynik = _wynik(*(_poz(nr) for nr in range(1, 151)))
    t = tabela_operacji(LISTA, wynik, (("strona", "2"),), REJESTR_PROBNY)
    assert _wiersze(t) == tuple(str(nr) for nr in range(101, 151))
    assert t.nastepne == ""


def test_zla_strona_to_odmowa_z_kodem_zla_strona() -> None:
    for tekst in ("0", "-1", "abc"):
        with pytest.raises(Odmowa) as blad:
            tabela_operacji(LISTA, _wynik(_poz(1)), (("strona", tekst),), REJESTR_PROBNY)
        assert blad.value.kod == "strona.zla_strona"


def test_rodzaj_kolumny_bierze_typ_z_pola_wiersza() -> None:
    op = _lista(
        kolumny=(
            KolumnaWyniku("data", "Data"),
            KolumnaWyniku("kwota", "Kwota"),
            KolumnaWyniku("liczba", "Liczba"),
            KolumnaWyniku("nazwa", "Nazwa"),
        ),
        suma=(),
    )
    t = tabela_operacji(op, _wynik(_poz(1)), (), REJESTR_PROBNY)
    assert [kolumna.rodzaj for kolumna in t.kolumny] == [
        RodzajKolumny.DATA,
        RodzajKolumny.KWOTA,
        RodzajKolumny.LICZBA,
        RodzajKolumny.TEKST,
    ]


def test_kolumna_bez_pola_w_wierszu_to_blad_deklaracji() -> None:
    op = _lista(kolumny=(KolumnaWyniku("brak", "Brak"),), suma=())
    with pytest.raises(ValueError, match="nie jest polem ani właściwością wiersza"):
        tabela_operacji(op, _wynik(), (), REJESTR_PROBNY)


def test_okres_kwartalny_i_roczny_w_komorce_pokazuje_zakres() -> None:
    op = _lista(kolumny=(KolumnaWyniku("okres", "Okres"),), suma=())
    wynik = _wynik(_poz(1, okres=Okres.kwartal(2026, 1)), _poz(2, okres=Okres.rok(2026)))
    t = tabela_operacji(op, wynik, (), REJESTR_PROBNY)
    assert [wiersz.komorki[0].tekst for wiersz in t.wiersze] == [
        "01.01.2026 do 31.03.2026",
        "01.01.2026 do 31.12.2026",
    ]


def test_pelny_miesiac_w_komorce_zostaje_miesieczny() -> None:
    op = _lista(kolumny=(KolumnaWyniku("okres", "Okres"),), suma=())
    t = tabela_operacji(op, _wynik(_poz(1, okres=Okres.miesiac(2026, 11))), (), REJESTR_PROBNY)
    assert t.wiersze[0].komorki[0].tekst == "11.2026"


def test_okres_kwartalny_w_adresie_wiersza_nie_jest_ucinany_do_miesiaca() -> None:
    # Adres czynności bierze pole wiersza; okres poza miesiącem nie ma zapisu w polu miesiąca, więc to błąd
    op = _lista(kolumny=(KolumnaWyniku("okres", "Okres"),), suma=(), czynnosci=(CZYNNOSC_OKRES,))
    with pytest.raises(ValueError, match="nie jest miesiącem"):
        tabela_operacji(op, _wynik(_poz(1, okres=Okres.kwartal(2026, 1))), (), REJESTR_PROBNY)


def test_okres_miesieczny_w_adresie_wiersza_to_rrrr_mm() -> None:
    op = _lista(kolumny=(KolumnaWyniku("okres", "Okres"),), suma=(), czynnosci=(CZYNNOSC_OKRES,))
    t = tabela_operacji(op, _wynik(_poz(1, okres=Okres.miesiac(2026, 11))), (), REJESTR_PROBNY)
    assert t.wiersze[0].adres == "/op/ksiegi/okres_zmien?okres=2026-11"


class Fasada:
    """Atrapy usług, które strona woła; test ustawia wynik odczytu listy."""

    def __init__(self) -> None:
        self.wynik = WynikListy(wiersze=())


@pytest.fixture
def fasada(monkeypatch: pytest.MonkeyPatch) -> Fasada:
    f = Fasada()
    k = cast(Kontekst, SimpleNamespace(zegar=ZEGAR))

    @contextmanager
    def sesja_falszywa(sr: Srodowisko, config: Path, wykonawca: object, *, tylko_odczyt: bool) -> Iterator[Kontekst]:
        yield k

    def odczytaj(sr: Srodowisko, config: Path | None, wykonawca: object, op: object, dane: object) -> WynikListy:
        return f.wynik

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(operacje, "dostep", lambda request: SimpleNamespace(config=Path("config.toml"), tylko_odczyt=False))
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)
    monkeypatch.setattr(operacje, "odczytaj", odczytaj)
    return f


def _srodowisko() -> Srodowisko:
    return Srodowisko(
        rejestr=REJESTR_PROBNY,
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
    podlacz_operacje(app, ust, _srodowisko())
    return TestClient(app)


def test_zla_strona_na_trasie_listy_daje_400(fasada: Fasada) -> None:
    fasada.wynik = _wynik(_poz(1))
    odpowiedz = _klient().get("/op/ksiegi/lista?strona=0")
    assert odpowiedz.status_code == 400
    assert "Numer strony musi być liczbą od 1." in odpowiedz.text


def test_druga_strona_na_trasie_pokazuje_reszte_bez_odsylacza(fasada: Fasada) -> None:
    fasada.wynik = _wynik(*(_poz(nr) for nr in range(1, 151)))
    html = _klient().get("/op/ksiegi/lista?strona=2").text
    assert "Pozycja 150" in html
    assert "Pozycja 100" not in html
    assert "Pokaż następne wiersze" not in html


def test_filtr_na_trasie_pokazuje_tylko_pasujace_wiersze(fasada: Fasada) -> None:
    fasada.wynik = _wynik(*(_poz(nr, oplacona=nr % 2 == 0) for nr in range(1, 21)))
    html = _klient().get("/op/ksiegi/lista?filtr=oplacone").text
    assert "Pozycja 002" in html
    assert "Pozycja 001" not in html
