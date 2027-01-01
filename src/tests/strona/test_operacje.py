"""Trasy operacji na stronie na małym rejestrze z kilkoma operacjami próbnymi.

Odczyt, zapis i wykonanie są atrapami w module `strona.operacje`, więc testy sprawdzają to,
co robi strona: adresy, formularz, listę, odmowy i kody. Zapis w bazie sprawdza bieg całej grupy.
"""

from __future__ import annotations

import inspect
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

from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    Gdy,
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WynikKarta,
    WynikLista,
    WynikPlik,
)
from eliczydlo.operacje.rejestr import REJESTR, Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.silnik.rejestr_firm import WpisFirmy
from eliczydlo.strona.operacje import EkranOperacji, komunikat_wykonania
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.rama import miesiac_adresu
from eliczydlo.strona.widok import Komunikat, Rama, Ton

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 23, 32, tzinfo=WARSZAWA))
CECHY_CZYNNY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
CECHY_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)


@dataclass(frozen=True, slots=True)
class Rachunek:
    id: int
    nazwa: str


@dataclass(frozen=True, slots=True)
class WynikRachunkow:
    wiersze: tuple[Rachunek, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PokazRachunki:
    okres: Okres
    bank: str


@dataclass(frozen=True, slots=True)
class DodajRachunek:
    nazwa: str
    iban: str


@dataclass(frozen=True, slots=True)
class Pozycja:
    stawka: Decimal


@dataclass(frozen=True, slots=True)
class ZakupProbny:
    nip: str
    pozycje: tuple[Pozycja, ...]
    odliczenie: bool | None


@dataclass(frozen=True, slots=True)
class Wplata:
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class WynikWplaty:
    id: int
    tabela: str


@dataclass(frozen=True, slots=True)
class CofnijWplate:
    wpis_id: int
    tabela: str


def pokaz_rachunki(k: Kontekst, d: PokazRachunki) -> WynikRachunkow:
    return WynikRachunkow(wiersze=(), uwagi=())


def wplac(k: Kontekst, d: Wplata) -> WynikWplaty:
    return WynikWplaty(id=7, tabela="wplata")


def cofnij_wplate(k: Kontekst, d: CofnijWplate) -> WynikWplaty:
    return WynikWplaty(id=d.wpis_id, tabela=d.tabela)


RACHUNKI = Operacja(
    klucz="bank.rachunki",
    nazwa="Rachunki bankowe",
    skutek=Skutek.ODCZYT,
    opis="Rachunki za wybrany miesiąc.",
    polecenie=PokazRachunki,
    wykonaj=pokaz_rachunki,
    pola=(PoleWejscia("okres", "Miesiąc"), PoleWejscia("bank", "Bank")),
    wynik=WynikLista(
        kolumny=(KolumnaWyniku("nazwa", "Nazwa"),),
        pusto="Nie ma jeszcze rachunków.",
        dodaj="bank.rachunek_dodaj",
    ),
)
RACHUNEK_DODAJ = Operacja(
    klucz="bank.rachunek_dodaj",
    nazwa="Dodaj rachunek",
    skutek=Skutek.ZAPIS,
    opis="Dopisuje rachunek.",
    polecenie=DodajRachunek,
    wykonaj=lambda k, d: Rachunek(id=1, nazwa=d.nazwa),
    pola=(PoleWejscia("nazwa", "Nazwa właściciela"), PoleWejscia("iban", "IBAN")),
    wynik=WynikKarta(lambda w: f"Dodano rachunek {w.nazwa}."),
    cofniecie="Rachunek poprawisz na liście.",
)
ZAKUP = Operacja(
    klucz="vat.zakup_dodaj",
    nazwa="Zakup",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje zakup z pozycjami.",
    polecenie=ZakupProbny,
    wykonaj=lambda k, d: Rachunek(id=2, nazwa=d.nip),
    pola=(
        PoleWejscia("nip", "NIP"),
        PoleWejscia("pozycje", "Pozycje", pozycje=(PoleWejscia("stawka", "Stawka"),)),
        PoleWejscia("odliczenie", "Odliczenie VAT", gdy=Gdy(vat=(StatusVat.CZYNNY,))),
    ),
    wynik=WynikKarta(lambda w: "Zapisano zakup."),
    cofniecie="Zapisany zakup poprawisz stornem.",
    dzien=lambda d: date(2026, 11, 30),
)
WPLATA = Operacja(
    klucz="bank.wplata_dodaj",
    nazwa="Wpłata",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje wpłatę.",
    polecenie=Wplata,
    wykonaj=wplac,
    pola=(PoleWejscia("kwota", "Kwota"),),
    wynik=WynikKarta(lambda w: "Zapisano wpłatę."),
    cofniecie="",
    cofa_operacja=CofaOperacja("bank.wplata_cofnij", "wpis_id", "id", (("tabela", "tabela"),)),
)
WPLATA_COFNIJ = Operacja(
    klucz="bank.wplata_cofnij",
    nazwa="Cofnij wpłatę",
    skutek=Skutek.ZAPIS,
    opis="Cofa wpłatę.",
    polecenie=CofnijWplate,
    wykonaj=cofnij_wplate,
    pola=(PoleWejscia("wpis_id", "Numer wpisu"), PoleWejscia("tabela", "Tabela")),
    wynik=WynikKarta(lambda w: "Cofnięto wpłatę."),
    cofniecie="",
)
MODUL = SimpleNamespace(OPERACJE=(RACHUNKI, RACHUNEK_DODAJ, ZAKUP, WPLATA, WPLATA_COFNIJ))


class Fasada:
    """Atrapy usług, które strona woła; testy ustawiają im wynik i czytają, o co je zapytano."""

    def __init__(self) -> None:
        self.cechy = CECHY_CZYNNY
        self.tylko_odczyt = False
        self.wynik_odczytu: object = WynikRachunkow(wiersze=(), uwagi=())
        self.odczyty: list[PokazRachunki] = []
        self.wykonane: list[object] = []
        self.wynik_wykonaj: Wykonanie[object] | None = None
        self.wykonanie_po_id: Wykonanie[object] | None = None
        self.firmy: tuple[WpisFirmy, ...] = ()


@pytest.fixture
def fasada(monkeypatch: pytest.MonkeyPatch) -> Fasada:
    f = Fasada()
    k = cast(
        Kontekst,
        SimpleNamespace(zegar=ZEGAR, firma=SimpleNamespace(na_dzien=lambda dzien: f.cechy)),
    )

    @contextmanager
    def sesja_falszywa(sr: Srodowisko, config: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
        yield k

    def odczytaj(sr: Srodowisko, config: Path, wykonawca: object, op: object, dane: PokazRachunki) -> object:
        f.odczyty.append(dane)
        return f.wynik_odczytu

    def wykonaj(sr: Srodowisko, z: Zlecenie[object, object, object, object]) -> Wykonanie[object]:
        f.wykonane.append(z.dane)
        assert f.wynik_wykonaj is not None
        return f.wynik_wykonaj

    def stan(k_: object, op: object, id_polecenia: str) -> Wykonanie[object] | None:
        return f.wykonanie_po_id if getattr(op, "klucz", "") == "bank.wplata_dodaj" else None

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(config=Path("config.toml"), baza=Path("baza.sqlite"), tylko_odczyt=f.tylko_odczyt, powod=""),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: f.firmy)
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)
    monkeypatch.setattr(operacje, "odczytaj", odczytaj)
    monkeypatch.setattr(operacje, "wykonaj", wykonaj)
    monkeypatch.setattr(operacje, "stan", stan)
    return f


def _srodowisko() -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=(MODUL,)),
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
    return HTMLResponse(wyjatek.komunikat, status_code=409 if wyjatek.kod == "strona.tylko_odczyt" else 400)


def _klient(ekrany: tuple[object, ...] = ()) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(Odmowa, _odmowa)
    ust = _ustawienia()
    app.state.ustawienia = ust
    app.state.ekrany = ekrany
    operacje.podlacz_operacje(app, ust, _srodowisko())
    return TestClient(app)


def _post_dane(**pola: str) -> dict[str, str]:
    return {"csrf": CSRF, "id_polecenia": ID, **pola}


def test_kazda_operacja_ma_trasy_i_zadna_trasa_spoza_rejestru(fasada: Fasada) -> None:
    app = FastAPI()
    app.state.ekrany = ()
    operacje.podlacz_operacje(app, _ustawienia(), _srodowisko())
    trasy = {
        (metoda, trasa.path)
        for trasa in app.routes
        for metoda in getattr(trasa, "methods", set())
        if trasa.path.startswith("/op/") and metoda in ("GET", "POST")
    }
    assert trasy == {
        ("GET", "/op/bank/rachunki"),
        ("POST", "/op/bank/rachunki"),
        ("POST", "/op/bank/rachunki/formularz"),
        ("GET", "/op/bank/rachunek_dodaj"),
        ("POST", "/op/bank/rachunek_dodaj"),
        ("POST", "/op/bank/rachunek_dodaj/formularz"),
        ("GET", "/op/vat/zakup_dodaj"),
        ("POST", "/op/vat/zakup_dodaj"),
        ("POST", "/op/vat/zakup_dodaj/formularz"),
        ("GET", "/op/bank/wplata_dodaj"),
        ("POST", "/op/bank/wplata_dodaj"),
        ("POST", "/op/bank/wplata_dodaj/formularz"),
        ("GET", "/op/bank/wplata_cofnij"),
        ("POST", "/op/bank/wplata_cofnij"),
        ("POST", "/op/bank/wplata_cofnij/formularz"),
    }


def test_brak_pola_odczytu_daje_formularz_bez_bledow(fasada: Fasada) -> None:
    html = _klient().get("/op/bank/rachunki").text
    assert fasada.odczyty == []
    assert "jest wymagane" not in html


def test_lista_za_miesiac_z_adresu_i_pole_miesiaca_z_ramy(fasada: Fasada) -> None:
    odpowiedz = _klient().get("/op/bank/rachunki?miesiac=2026-11&bank=PKO")
    assert odpowiedz.status_code == 200
    assert fasada.odczyty == [PokazRachunki(okres=Okres.miesiac(2026, 11), bank="PKO")]


def test_bez_miesiaca_pokazuje_poprzedni_miesiac() -> None:
    assert miesiac_adresu((), date(2026, 12, 31)) == Okres.miesiac(2026, 11)
    assert miesiac_adresu((), date(2026, 1, 15)) == Okres.miesiac(2025, 12)


def test_zly_miesiac_w_adresie_to_odmowa(fasada: Fasada) -> None:
    assert _klient().get("/op/bank/rachunki?miesiac=2026-13&bank=PKO").status_code == 400


def test_pusta_lista_ma_jeden_dodaj_rachunek(fasada: Fasada) -> None:
    # Jedyny przycisk dodawania jest w nagłówku ekranu; pusty stan listy zostawia samo zdanie
    html = _klient().get("/op/bank/rachunki?bank=PKO").text
    assert html.count("Dodaj rachunek") == 1
    assert "/op/bank/rachunek_dodaj" in html


def test_lista_ze_stu_wierszy_daje_sto_i_odsylacz(fasada: Fasada) -> None:
    fasada.wynik_odczytu = WynikRachunkow(
        wiersze=tuple(Rachunek(id=n, nazwa=f"Rachunek-{n:03d}") for n in range(1, 151)),
        uwagi=(),
    )
    html = _klient().get("/op/bank/rachunki?bank=PKO").text
    assert "Rachunek-100" in html
    assert "Rachunek-101" not in html
    assert "strona=2" in html


def test_nazwa_ze_znacznikiem_script_wychodzi_jako_encje(fasada: Fasada) -> None:
    fasada.wynik_odczytu = WynikRachunkow(wiersze=(Rachunek(id=1, nazwa="<script>x</script>"),), uwagi=())
    html = _klient().get("/op/bank/rachunki?bank=PKO").text
    assert "&lt;script&gt;x&lt;/script&gt;" in html
    assert "<script>x</script>" not in html


def test_powrot_zewnetrzny_to_odmowa(fasada: Fasada) -> None:
    odpowiedz = _klient().get("/op/bank/rachunki?bank=PKO&powrot=https://zly.example")
    assert odpowiedz.status_code == 400


def test_zakup_z_zlym_nip_daje_422_z_obiema_pozycjami(fasada: Fasada) -> None:
    fasada.wynik_wykonaj = Wykonanie(
        id_polecenia=ID,
        operacja=ZAKUP.klucz,
        stan=StanWykonania.ODMOWA,
        wynik=None,
        odmowa=OpisOdmowy(kod="vat.nip", komunikat="Zły NIP.", co_dalej="Popraw NIP.", pole="nip", przepisy=()),
        powtorka=False,
    )
    dane = _post_dane(nip="123", **{"pozycje.0.stawka": "607,00", "pozycje.1.stawka": "100,00"})
    odpowiedz = _klient().post("/op/vat/zakup_dodaj", data=dane)
    assert odpowiedz.status_code == 422
    assert "Zły NIP." in odpowiedz.text
    assert "607,00" in odpowiedz.text
    assert "100,00" in odpowiedz.text


def test_usun_pierwsza_pozycje_zostawia_druga_jako_pierwsza_i_nic_nie_zapisuje(fasada: Fasada) -> None:
    dane = _post_dane(
        czynnosc="usun:pozycje.0",
        nip="1234563218",
        **{"pozycje.0.stawka": "607,00", "pozycje.1.stawka": "100,00"},
    )
    odpowiedz = _klient().post("/op/vat/zakup_dodaj/formularz", data=dane)
    assert odpowiedz.status_code == 200
    assert "100,00" in odpowiedz.text
    assert "607,00" not in odpowiedz.text
    assert fasada.wykonane == []


def test_czynny_widzi_pole_odliczenie_zwolniony_nie(fasada: Fasada) -> None:
    klient = _klient()
    assert "Odliczenie VAT" in klient.get("/op/vat/zakup_dodaj").text
    fasada.cechy = CECHY_ZWOLNIONY
    assert "Odliczenie VAT" not in klient.get("/op/vat/zakup_dodaj").text


def test_formularz_zapisu_ma_metode_post_bez_javascriptu(fasada: Fasada) -> None:
    html = _klient().get("/op/vat/zakup_dodaj").text
    assert 'method="post"' in html


def test_kopia_kazdy_post_daje_409(fasada: Fasada) -> None:
    fasada.tylko_odczyt = True
    odpowiedz = _klient().post("/op/bank/rachunek_dodaj", data=_post_dane(nazwa="Jan", iban="PL0000"))
    assert odpowiedz.status_code == 409
    assert fasada.wykonane == []


def test_kopia_odczyt_przez_post_przechodzi(fasada: Fasada) -> None:
    # Odczyt idzie POST-em i w kopii przechodzi, bo nic nie zapisuje
    fasada.tylko_odczyt = True
    odpowiedz = _klient().post("/op/bank/rachunki?miesiac=2026-11", data=_post_dane(bank="PKO"))
    assert odpowiedz.status_code == 200
    assert fasada.odczyty == [PokazRachunki(okres=Okres.miesiac(2026, 11), bank="PKO")]


@dataclass(frozen=True, slots=True)
class PobierzPlik:
    pass


def pobierz_plik(k: Kontekst, d: PobierzPlik) -> Plik:
    # Atrapa: wynik podaje `fasada.wynik_odczytu`, więc ta funkcja nie jest wołana
    return Plik(nazwa="pusty.bin", typ_mime="application/octet-stream", tresc=b"")


PLIK_ODCZYTU = Operacja(
    klucz="bank.pobierz_plik",
    nazwa="Pobierz plik",
    skutek=Skutek.ODCZYT,
    opis="Oddaje plik z wynikiem odczytu.",
    polecenie=PobierzPlik,
    wykonaj=pobierz_plik,
    pola=(),
    wynik=WynikPlik(limit_bajtow=1024),
)


def _klient_z_operacja(op: Operacja) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(Odmowa, _odmowa)
    ust = _ustawienia()
    app.state.ustawienia = ust
    app.state.ekrany = ()
    sr = replace(_srodowisko(), rejestr=Rejestr(moduly=(SimpleNamespace(OPERACJE=(op,)),)))
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app)


def test_wynik_plikowy_odczytu_idzie_pobraniem_po_post(fasada: Fasada) -> None:
    fasada.wynik_odczytu = Plik(
        nazwa="eliczydlo-kopia-1122004005.sqlite", typ_mime="application/vnd.sqlite3", tresc=b"SQLite format 3\x00"
    )
    odpowiedz = _klient_z_operacja(PLIK_ODCZYTU).post("/op/bank/pobierz_plik", data=_post_dane())
    assert odpowiedz.status_code == 200
    assert odpowiedz.content == b"SQLite format 3\x00"
    assert odpowiedz.headers["content-type"] == "application/octet-stream"
    assert odpowiedz.headers["content-disposition"].startswith(
        "attachment; filename*=UTF-8''eliczydlo-kopia-1122004005"
    )
    assert odpowiedz.headers["x-content-type-options"] == "nosniff"


def test_wynik_plikowy_przez_get_nie_uruchamia_operacji(fasada: Fasada) -> None:
    # GET tylko rysuje formularz: operacja, która zapisuje kopię, nie rusza się bez tokenu CSRF z POST-u
    odpowiedz = _klient_z_operacja(PLIK_ODCZYTU).get("/op/bank/pobierz_plik")
    assert odpowiedz.status_code == 200
    assert "attachment" not in odpowiedz.headers.get("content-disposition", "")
    assert fasada.odczyty == []


def test_wynik_plikowy_ponad_limit_operacji_to_odmowa(fasada: Fasada) -> None:
    fasada.wynik_odczytu = Plik(nazwa="duzy.sqlite", typ_mime="application/vnd.sqlite3", tresc=b"x" * 2048)
    odpowiedz = _klient_z_operacja(PLIK_ODCZYTU).post("/op/bank/pobierz_plik", data=_post_dane())
    assert odpowiedz.status_code == 400
    assert "Wynik ma 2048 bajtów, a limit tej operacji to 1024." in odpowiedz.text


def test_firma_i_skroty_programu_nie_dzialaja_na_serwerze() -> None:
    # Zakładanie firmy i skróty dotyczą komputera z programem, więc serwer ich nie prowadzi
    zalozenie = REJESTR.operacja("rdzen.firma_zaloz")
    with pytest.raises(Odmowa) as blad:
        operacje._sprawdz_trybu(Tryb.SERWER, zalozenie)
    assert blad.value.kod == "strona.operacja_programu"
    operacje._sprawdz_trybu(Tryb.LOKALNY, zalozenie)
    operacje._sprawdz_trybu(Tryb.SERWER, REJESTR.operacja("rdzen.baza_aktualizuj"))


def test_kopia_zapis_i_wysylka_daja_odmowe_bramki() -> None:
    # Wysyłka ma skutek SIEC, nie ODCZYT, więc w kopii dostaje tę samą bramkę co zapis
    wysylka = replace(RACHUNKI, skutek=Skutek.SIEC)
    for op in (RACHUNEK_DODAJ, wysylka):
        with pytest.raises(Odmowa) as blad:
            operacje._sprawdz_zapisu(op, tylko_odczyt=True)
        assert blad.value.kod == "strona.tylko_odczyt"
    operacje._sprawdz_zapisu(RACHUNKI, tylko_odczyt=True)
    operacje._sprawdz_zapisu(RACHUNEK_DODAJ, tylko_odczyt=False)


def test_cofnij_prowadzi_do_cofniecia_tej_jednej_wplaty(fasada: Fasada) -> None:
    fasada.wykonanie_po_id = Wykonanie(
        id_polecenia=ID,
        operacja=WPLATA.klucz,
        stan=StanWykonania.WYKONANE,
        wynik=WynikWplaty(id=7, tabela="wplata"),
        odmowa=None,
        powtorka=False,
    )
    k = cast(Kontekst, object())
    komunikat = komunikat_wykonania(k, Rejestr(moduly=(MODUL,)), ID)
    assert komunikat.czynnosc is not None
    assert komunikat.czynnosc.adres == "/op/bank/wplata_cofnij?wpis_id=7&tabela=wplata"


def test_ekran_dostaje_dwie_firmy_z_rejestru(fasada: Fasada) -> None:
    fasada.firmy = (
        WpisFirmy(id="1122003017", nazwa="Firma A", config=Path("/a/config.toml")),
        WpisFirmy(id="5252525252", nazwa="Firma B", config=Path("/b/config.toml")),
    )

    def widok(k: Kontekst, stan: object) -> WidokEkranu:
        liczba = len(cast("tuple[object, ...]", getattr(stan, "firmy")))
        return WidokEkranu("odmowa.html", EkranOperacji(komunikat=Komunikat(ton=Ton.ZWYKLY, co_sie_stalo=f"firm: {liczba}")))

    ekran = Ekran(adres="/ekran/rachunki", nazwa="rachunki", operacje=("bank.rachunki",), widok=widok)
    html = _klient(ekrany=(ekran,)).get("/ekran/rachunki").text
    assert "firm: 2" in html


def test_podlacz_operacje_nie_przyjmuje_ekranow_bo_leza_w_app_state() -> None:
    # Ekrany leżą w app.state i są jednym źródłem dla tras, ramy i menu, więc nie są parametrem
    assert list(inspect.signature(operacje.podlacz_operacje).parameters) == ["app", "ust", "sr"]


def test_tabela_operacji_ma_argument_rejestr() -> None:
    # `rejestr` daje napis przycisku „Dodaj”, bo sama lista nie zna nazwy operacji dodania
    assert list(inspect.signature(operacje.tabela_operacji).parameters) == ["k", "op", "wynik", "parametry", "rejestr"]
