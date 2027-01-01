"""Potwierdzenie, wykonanie i wysyłka na stronie na małym rejestrze z atrapami usług.

Usługi (podgląd, wykonanie, zlecenie i stan wykonania) są podmienione, więc testy sprawdzają to, co
robi strona: adresy, kody odmów, przekierowania, stany wysyłki i to, co wraca w HTML. Jeden test,
przy końcu pliku, idzie przez prawdziwą sesję, wykonanie i bazę w katalogu tymczasowym.
"""

from __future__ import annotations

import json
import re
import sqlite3
import types
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, StanWykonania, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.moduly import spis
from eliczydlo.operacje import srodowisko as srodowisko_modul
from eliczydlo.operacje.wykonanie import Przygotowane, Wykonanie, przygotuj
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import dodatki_potwierdzenia, operacje
from eliczydlo.strona.dodatki_potwierdzenia import Dodatek, DodatekPotwierdzenia
from eliczydlo.strona.odmowy import status_odmowy
from eliczydlo.strona.operacje import PrzekladWysylki
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Odbiorca, Rama, StanWysylki

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
SKROT = "a1b2c3d4e5f60718"
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 23, 32, tzinfo=WARSZAWA))
ZLE_SKROT = "0000000000000000"


@dataclass(frozen=True, slots=True)
class Podglad:
    skutki: tuple[str, ...]
    pokaz: str


@dataclass(frozen=True, slots=True)
class DodajRachunek:
    nazwa: str
    iban: str


@dataclass(frozen=True, slots=True)
class WyslijJpk:
    okres: str


@dataclass(frozen=True, slots=True)
class SprawdzJpk:
    okres: str


@dataclass(frozen=True, slots=True)
class DodajZHaslem:
    nazwa: str
    haslo: str | None = None


RACHUNEK = Operacja(
    klucz="bank.rachunek_dodaj",
    nazwa="Dodaj rachunek",
    skutek=Skutek.ZAPIS,
    opis="Dopisuje rachunek.",
    polecenie=DodajRachunek,
    wykonaj=lambda k, d: d.nazwa,
    pola=(PoleWejscia("nazwa", "Nazwa właściciela"), PoleWejscia("iban", "IBAN")),
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: Podglad(skutki=("Rachunek trafi na faktury.",), pokaz=d.iban),
        pytanie=lambda p: f"Dodać rachunek {p.pokaz}?",
        dane=(KolumnaWyniku("pokaz", "IBAN"),),
        przycisk="Dodaj rachunek",
    ),
    wynik=WynikKarta(lambda w: f"Dodano rachunek {w}."),
    cofniecie="Rachunek wyłączysz na liście.",
)
WYSLIJ = Operacja(
    klucz="vat.jpk_wyslij",
    nazwa="Wyślij JPK_V7M",
    skutek=Skutek.SIEC,
    opis="Wysyła plik JPK_V7M.",
    polecenie=WyslijJpk,
    wykonaj=lambda k, d: d.okres,
    pola=(PoleWejscia("okres", "Miesiąc"),),
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: Podglad(skutki=("Wysyłki nie da się cofnąć.",), pokaz=d.okres),
        pytanie=lambda p: f"Wysłać JPK za {p.pokaz}?",
        dane=(KolumnaWyniku("pokaz", "Miesiąc"),),
        przycisk="Wyślij JPK_V7M",
    ),
    stan_wyniku=lambda w: StanWykonania.WYKONANE,
    odczytaj_wynik=lambda k, id_polecenia: None,
    po_niepewnym=("vat.jpk_sprawdz_stan",),
    wynik=WynikKarta(lambda w: "Wysłano."),
    cofniecie="",
)
SPRAWDZ = Operacja(
    klucz="vat.jpk_sprawdz_stan",
    nazwa="Sprawdź stan JPK",
    skutek=Skutek.SIEC,
    opis="Pyta urząd o stan wysyłki.",
    polecenie=SprawdzJpk,
    wykonaj=lambda k, d: d.okres,
    pola=(PoleWejscia("okres", "Miesiąc"),),
    stan_wyniku=lambda w: StanWykonania.NIEPEWNE,
    wynik=WynikKarta(lambda w: "Sprawdzono."),
    cofniecie="",
)
Z_HASLEM = Operacja(
    klucz="bank.z_haslem",
    nazwa="Dodaj z hasłem",
    skutek=Skutek.ZAPIS,
    opis="Zapis z polem poufnym.",
    polecenie=DodajZHaslem,
    wykonaj=lambda k, d: d.nazwa,
    pola=(PoleWejscia("nazwa", "Nazwa"), PoleWejscia("haslo", "Hasło", poufne=True)),
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: Podglad(skutki=("Zapis bez hasła w podglądzie.",), pokaz=d.nazwa),
        pytanie=lambda p: "Zapisać?",
        dane=(KolumnaWyniku("pokaz", "Nazwa"),),
        przycisk="Zapisz",
    ),
    wynik=WynikKarta(lambda w: "Zapisano."),
    cofniecie="",
)
MODUL = SimpleNamespace(OPERACJE=(RACHUNEK, WYSLIJ, SPRAWDZ, Z_HASLEM))
PRZEKLADY = {WYSLIJ.klucz: PrzekladWysylki(odbiorca=Odbiorca.URZAD, co="JPK_V7M")}


class Fasada:
    """Atrapy usług, które strona woła; testy ustawiają wyniki i czytają, o co je pytano."""

    def __init__(self) -> None:
        self.tylko_odczyt = False
        self.skrot = SKROT
        self.wykonane: list[object] = []
        self.zlecone: list[object] = []
        self.wynik_wykonaj: Wykonanie[object] = _wykonanie(StanWykonania.WYKONANE, klucz=RACHUNEK.klucz)
        self.wynik_zlec: Wykonanie[object] = _wykonanie(StanWykonania.ZLECONE, klucz=WYSLIJ.klucz)
        self.klucz_stanu = ""
        self.stan_po_id: Wykonanie[object] | None = None


def _wykonanie(
    stan: StanWykonania,
    *,
    klucz: str = WYSLIJ.klucz,
    odmowa: OpisOdmowy | None = None,
    wynik: object = None,
) -> Wykonanie[object]:
    return Wykonanie(id_polecenia=ID, operacja=klucz, stan=stan, wynik=wynik, odmowa=odmowa, powtorka=False)


_ODMOWA_KSEF = OpisOdmowy(
    kod="faktura.nip_nabywcy",
    komunikat="Faktura nie ma NIP nabywcy.",
    co_dalej="Uzupełnij NIP nabywcy.",
    pole=None,
    przepisy=(),
)


@pytest.fixture
def fasada(monkeypatch: pytest.MonkeyPatch) -> Fasada:
    f = Fasada()
    k = cast(Kontekst, SimpleNamespace(zegar=ZEGAR))

    @contextmanager
    def sesja_falszywa(sr: Srodowisko, config: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
        yield k

    def przygotuj(sr: object, config: object, wykonawca: object, op: object, dane: object) -> Przygotowane[object]:
        return Przygotowane(podglad=Podglad(skutki=("Podgląd.",), pokaz="podgląd"), skrot=f.skrot, przepisz="")

    def wykonaj(sr: object, z: object) -> Wykonanie[object]:
        f.wykonane.append(z)
        return f.wynik_wykonaj

    def zlec(sr: object, z: object) -> Wykonanie[object]:
        f.zlecone.append(z)
        return f.wynik_zlec

    def stan(k_: object, op: object, id_polecenia: str) -> Wykonanie[object] | None:
        return f.stan_po_id if getattr(op, "klucz", "") == f.klucz_stanu else None

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", csrf=CSRF))
    monkeypatch.setattr(operacje, "dostep", lambda request: SimpleNamespace(config=Path("config.toml"), tylko_odczyt=f.tylko_odczyt))
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)
    monkeypatch.setattr(operacje, "przygotuj", przygotuj)
    monkeypatch.setattr(operacje, "wykonaj", wykonaj)
    monkeypatch.setattr(operacje, "zlec", zlec)
    monkeypatch.setattr(operacje, "stan", stan)
    monkeypatch.setattr(operacje, "PRZEKLADY_WYSYLEK", PRZEKLADY)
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
    return HTMLResponse(wyjatek.komunikat, status_code=status_odmowy(wyjatek.opis()))


def _klient() -> TestClient:
    app = FastAPI()
    app.add_exception_handler(Odmowa, _odmowa)
    app.state.ekrany = ()
    operacje.podlacz_operacje(app, _ustawienia(), _srodowisko())
    return TestClient(app)


def _dane(**pola: str) -> dict[str, str]:
    return {"csrf": CSRF, "id_polecenia": ID, **pola}


def _skrot_w_html(html: str) -> str:
    dopasowanie = re.search(r'name="skrot_podgladu" value="([^"]+)"', html)
    assert dopasowanie is not None
    return dopasowanie.group(1)


def test_zapis_z_potwierdzeniem_pokazuje_podglad_i_nic_nie_wykonuje(fasada: Fasada) -> None:
    odpowiedz = _klient().post("/op/bank/rachunek_dodaj", data=_dane(nazwa="Jan Kowalski", iban="PL00"))
    assert odpowiedz.status_code == 200
    assert "Dodać rachunek podgląd?" in odpowiedz.text
    assert f'<input type="hidden" name="skrot_podgladu" value="{SKROT}">' in odpowiedz.text
    assert fasada.wykonane == []
    assert fasada.zlecone == []


def test_zmien_przywraca_wszystkie_wartosci(fasada: Fasada) -> None:
    dane = json.dumps({"nazwa": "Jan Kowalski", "iban": "PL61109010140000071219812874"})
    html = _klient().post("/op/bank/rachunek_dodaj/formularz", data=_dane(dane=dane)).text
    assert "Jan Kowalski" in html
    assert "PL61109010140000071219812874" in html
    assert fasada.wykonane == []


def test_podglad_ma_zmien_i_wroc_na_formularz_z_danymi(fasada: Fasada) -> None:
    html = _klient().post("/op/bank/rachunek_dodaj", data=_dane(nazwa="Jan", iban="PL00")).text
    assert html.count('hx-post="/op/bank/rachunek_dodaj/formularz"') == 2
    assert 'name="dane"' in html


def test_nieaktualny_skrot_daje_409_i_nic_nie_zapisuje(fasada: Fasada) -> None:
    dane = json.dumps({"nazwa": "Jan", "iban": "PL00"})
    odpowiedz = _klient().post("/op/bank/rachunek_dodaj/wykonaj", data=_dane(dane=dane, skrot_podgladu=ZLE_SKROT))
    assert odpowiedz.status_code == 409
    assert fasada.wykonane == []


@pytest.mark.parametrize(
    "opis",
    [
        OpisOdmowy(kod="operacje.wynik_nieznany", komunikat="Poprzednia wysyłka nie ma wyniku.", co_dalej="Sprawdź wynik.", pole=None, przepisy=()),
        # Odmowa z polem zwykle daje 422, ale tu wpisane pola już nie wiążą się z zapisem, więc zostaje 409
        OpisOdmowy(kod="rachunek.iban", komunikat="IBAN ma złą sumę.", co_dalej="Popraw IBAN.", pole="iban", przepisy=()),
    ],
)
def test_nieznany_wynik_i_odmowa_na_wykonaj_daja_409(fasada: Fasada, opis: OpisOdmowy) -> None:
    fasada.wynik_wykonaj = _wykonanie(StanWykonania.ODMOWA, klucz=RACHUNEK.klucz, odmowa=opis)
    dane = json.dumps({"nazwa": "Jan", "iban": "PL00"})
    odpowiedz = _klient().post("/op/bank/rachunek_dodaj/wykonaj", data=_dane(dane=dane, skrot_podgladu=SKROT))
    assert odpowiedz.status_code == 409
    assert opis.komunikat in odpowiedz.text


def test_wykonanie_w_toku_daje_409(fasada: Fasada) -> None:
    fasada.wynik_wykonaj = _wykonanie(StanWykonania.W_TOKU, klucz=RACHUNEK.klucz)
    dane = json.dumps({"nazwa": "Jan", "iban": "PL00"})
    odpowiedz = _klient().post("/op/bank/rachunek_dodaj/wykonaj", data=_dane(dane=dane, skrot_podgladu=SKROT))
    assert odpowiedz.status_code == 409


def test_wysylka_idzie_w_tle_i_przekierowuje_na_wykonanie(fasada: Fasada) -> None:
    dane = json.dumps({"okres": "2026-11"})
    odpowiedz = _klient().post(
        "/op/vat/jpk_wyslij/wykonaj", data=_dane(dane=dane, skrot_podgladu=SKROT), follow_redirects=False
    )
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/wykonania/{ID}"
    assert len(fasada.zlecone) == 1
    assert fasada.wykonane == []


def test_w_toku_odpytuje_co_dwie_sekundy_adresem_wykonania(fasada: Fasada) -> None:
    fasada.klucz_stanu = WYSLIJ.klucz
    fasada.stan_po_id = _wykonanie(StanWykonania.ZLECONE)
    html = _klient().get(f"/wykonania/{ID}").text
    assert 'hx-trigger="every 2s"' in html
    assert f'hx-get="/wykonania/{ID}"' in html
    assert "Wysyłam JPK_V7M. Możesz zamknąć tę stronę." in html


def test_odswiezenie_strony_wyniku_niczego_nie_wykonuje(fasada: Fasada) -> None:
    fasada.klucz_stanu = WYSLIJ.klucz
    fasada.stan_po_id = _wykonanie(StanWykonania.WYKONANE)
    klient = _klient()
    for _ in range(2):
        assert klient.get(f"/wykonania/{ID}").status_code == 200
    assert fasada.zlecone == []
    assert fasada.wykonane == []


def test_odpytywanie_wykonania_nie_przedluza_sesji(fasada: Fasada, monkeypatch: pytest.MonkeyPatch) -> None:
    # Odpytywanie co 2 s to czytanie wyniku, więc nie wywołuje przedłużenia bezczynności sesji
    from eliczydlo.strona.logowanie import sesje

    przedluzenia: list[object] = []
    monkeypatch.setattr(sesje, "przedluz", lambda *args, **kwargs: przedluzenia.append(args))
    fasada.klucz_stanu = WYSLIJ.klucz
    fasada.stan_po_id = _wykonanie(StanWykonania.ZLECONE)
    klient = _klient()
    for _ in range(2):
        assert 'hx-trigger="every 2s"' in klient.get(f"/wykonania/{ID}").text
    assert przedluzenia == []
    assert fasada.zlecone == []
    assert fasada.wykonane == []


def test_przyjete_nie_odpytuje_i_nie_ma_ponownej_wysylki(fasada: Fasada) -> None:
    fasada.klucz_stanu = WYSLIJ.klucz
    fasada.stan_po_id = _wykonanie(StanWykonania.WYKONANE)
    html = _klient().get(f"/wykonania/{ID}").text
    assert "Urząd skarbowy przyjął JPK_V7M." in html
    assert 'hx-trigger="every 2s"' not in html


def test_niepewne_bez_ponownej_wysylki_odsyla_do_sprawdzenia(fasada: Fasada) -> None:
    fasada.klucz_stanu = WYSLIJ.klucz
    fasada.stan_po_id = _wykonanie(StanWykonania.NIEPEWNE)
    html = _klient().get(f"/wykonania/{ID}").text
    assert "nie wiadomo, czy przyjął JPK_V7M" in html
    assert 'name="id_polecenia"' not in html
    assert "/op/vat/jpk_sprawdz_stan" in html


@pytest.mark.parametrize(
    ("wykonanie", "oczekiwany"),
    [
        (_wykonanie(StanWykonania.ZLECONE), StanWysylki.W_TOKU),
        (_wykonanie(StanWykonania.W_TOKU), StanWysylki.W_TOKU),
        (_wykonanie(StanWykonania.WYKONANE), StanWysylki.PRZYJETE),
        (_wykonanie(StanWykonania.NIEPEWNE), StanWysylki.NIEZNANE),
        (_wykonanie(StanWykonania.ODMOWA, odmowa=_ODMOWA_KSEF, wynik="odrzucona"), StanWysylki.ODRZUCONE),
        (_wykonanie(StanWykonania.ODMOWA, odmowa=_ODMOWA_KSEF), StanWysylki.NIEWYSLANE),
        (_wykonanie(StanWykonania.BLAD), StanWysylki.NIEWYSLANE),
    ],
)
def test_kazdy_stan_wykonania_daje_swoj_stan_wysylki(
    fasada: Fasada, wykonanie: Wykonanie[object], oczekiwany: StanWysylki
) -> None:
    wynik = operacje.wynik_wysylki(cast(Kontekst, None), WYSLIJ, wykonanie)
    assert wynik.stan is oczekiwany
    assert wynik.odbiorca is Odbiorca.URZAD


def test_dodatek_pokazuje_zdanie_a_skrot_zostaje_ten_sam(fasada: Fasada, monkeypatch: pytest.MonkeyPatch) -> None:
    dane = _dane(nazwa="Jan", iban="PL00")
    bez_dodatku = _klient().post("/op/bank/rachunek_dodaj", data=dane).text
    dodatek = DodatekPotwierdzenia(
        operacja=RACHUNEK.klucz,
        tresc=lambda k, d: Dodatek(zdania=("Dwa zakupy bez zapisu nie wejdą do wysyłki.",)),
    )
    monkeypatch.setattr(dodatki_potwierdzenia, "DODATKI", (dodatek,))
    z_dodatkiem = _klient().post("/op/bank/rachunek_dodaj", data=dane).text
    assert "Dwa zakupy bez zapisu nie wejdą do wysyłki." in z_dodatkiem
    assert "Dwa zakupy" not in bez_dodatku
    assert _skrot_w_html(z_dodatkiem) == _skrot_w_html(bez_dodatku)


def test_odmowa_dodatku_staje_sie_zdaniem_i_nie_blokuje(fasada: Fasada, monkeypatch: pytest.MonkeyPatch) -> None:
    def zle(k: Kontekst, polecenie: object) -> Dodatek:
        raise Odmowa(kod="dodatek.brak", komunikat="Tej listy nie udało się sprawdzić.", co_dalej="Spróbuj później.")

    monkeypatch.setattr(dodatki_potwierdzenia, "DODATKI", (DodatekPotwierdzenia(operacja=RACHUNEK.klucz, tresc=zle),))
    odpowiedz = _klient().post("/op/bank/rachunek_dodaj", data=_dane(nazwa="Jan", iban="PL00"))
    assert odpowiedz.status_code == 200
    assert "Tej listy nie udało się sprawdzić." in odpowiedz.text
    assert f'name="skrot_podgladu" value="{SKROT}"' in odpowiedz.text


def test_wartosc_poufnego_pola_nie_wraca_w_odpowiedzi(fasada: Fasada) -> None:
    dane = json.dumps({"nazwa": "Jan"})
    odpowiedz = _klient().post(
        "/op/bank/z_haslem/wykonaj",
        data=_dane(dane=dane, skrot_podgladu=SKROT, haslo="SEKRET-123"),
        follow_redirects=False,
    )
    assert odpowiedz.status_code == 303
    assert "SEKRET-123" not in odpowiedz.text
    assert len(fasada.wykonane) == 1
    zlecenie = fasada.wykonane[0]
    assert getattr(zlecenie, "dane") == DodajZHaslem(nazwa="Jan", haslo="SEKRET-123")


ZAPISY_DWA: list[str] = []
ZEGAR_DWA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
FIRMA_DWA = Firma(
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


@dataclass(frozen=True, slots=True)
class DodanyRachunek:
    nazwa: str


def _zapisz_dwa(k: Kontekst, dane: DodajRachunek) -> DodanyRachunek:
    # Każde wywołanie tej funkcji to jeden skutek, więc liczymy wywołania, a nie odpowiedzi strony
    ZAPISY_DWA.append(dane.nazwa)
    return DodanyRachunek(nazwa=dane.nazwa)


def _podglad_zapisu_dwa(k: Kontekst, dane: DodajRachunek) -> Podglad:
    return Podglad(skutki=("Dopisanie rachunku",), pokaz=dane.nazwa)


ZAPIS_DWA = Operacja(
    klucz="bank.zapis_dwa",
    nazwa="Dodaj rachunek testowo",
    skutek=Skutek.ZAPIS,
    opis="Zapis z potwierdzeniem do testu dwóch kliknięć.",
    polecenie=DodajRachunek,
    wykonaj=_zapisz_dwa,
    pola=(PoleWejscia("nazwa", "Nazwa"), PoleWejscia("iban", "IBAN")),
    wynik=WynikKarta(zdanie=lambda w: f"Dodano {w.nazwa}."),
    cofniecie="Cofnięcie testowe.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_zapisu_dwa, pytanie=lambda p: "Zapisać?", dane=(), przycisk="Zapisz"
    ),
)


def test_dwa_klikniecia_przez_trase_daja_jeden_wiersz_i_jeden_skutek(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Prawdziwa trasa POST, prawdziwa sesja i baza w katalogu tymczasowym; podmieniona jest tylko
    # tożsamość z formularza i dostęp do firmy, bo logowanie ma własne testy.
    ZAPISY_DWA.clear()
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.setattr(srodowisko_modul, "wczytaj_firme", lambda conn: FIRMA_DWA)
    monkeypatch.setattr(srodowisko_modul.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: ())
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: ())
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: ())
    baza = baza_firmy(config)
    conn = otworz(baza)
    try:
        migruj(conn, teraz=ZEGAR_DWA)
    finally:
        conn.close()

    modul = types.ModuleType("bank_zapis_dwa")
    modul.OPERACJE = (ZAPIS_DWA,)
    sr = Srodowisko(
        rejestr=Rejestr(moduly=(modul,)),
        zegar=Zegar(staly=ZEGAR_DWA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )
    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(config=config, baza=baza, tylko_odczyt=False, powod=""),
    )
    ust = UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=Zegar(staly=ZEGAR_DWA),
    )
    app = FastAPI()
    app.add_exception_handler(Odmowa, _odmowa)
    app.state.ustawienia = ust
    app.state.ekrany = ()
    operacje.podlacz_operacje(app, ust, sr)
    klient = TestClient(app, follow_redirects=False)

    przyg = przygotuj(
        sr, config, Wykonawca(osoba="Test", wejscie=Wejscie.STRONA), ZAPIS_DWA, DodajRachunek(nazwa="Jan", iban="PL00")
    )
    dane = {
        "csrf": CSRF,
        "id_polecenia": ID,
        "dane": json.dumps({"nazwa": "Jan", "iban": "PL00"}),
        "skrot_podgladu": przyg.skrot,
    }
    pierwsze = klient.post("/op/bank/zapis_dwa/wykonaj", data=dane)
    drugie = klient.post("/op/bank/zapis_dwa/wykonaj", data=dane)

    assert pierwsze.status_code == 303 and drugie.status_code == 303
    assert pierwsze.headers["location"] == f"/wykonania/{ID}"
    assert ZAPISY_DWA == ["Jan"]
    conn = sqlite3.connect(baza)
    try:
        wiersze = conn.execute("SELECT id_polecenia, stan FROM wykonanie_operacji").fetchall()
    finally:
        conn.close()
    assert wiersze == [(ID, "wykonane")]
