"""Wykonawca: odmowy grup i dokumentów, błąd zapisu po skutku, wyścig wysyłek, pola w pozycjach i przepisanie.

Testy idą przez prawdziwą bazę w katalogu tymczasowym. Firmę i spis źródeł podstawiam, bo ich moduły powstają
w innych krokach. Blokada, sesja, transakcja i potwierdzenie są prawdziwe.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly import spis
from eliczydlo.operacje import blokada, srodowisko
from eliczydlo.operacje import wykonanie as wykonanie_modul
from eliczydlo.operacje.deklaracja import (
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WieleDokumentow,
    WynikKarta,
    Zakres,
)
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import (
    Zlecenie,
    ZlecenieGrupy,
    odczytaj,
    przygotuj,
    przygotuj_wiele,
    wykonaj,
    wykonaj_wiele,
    zlec,
    zlec_wiele,
)
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.baza import wykonanie as tabela
from eliczydlo.silnik.dziennik import wpisy_polecenia, zapisz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.porty import atrapy_portow

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
ID = "d" * 32
ID_DRUGI = "e" * 32
ID_GRUPY = "g" * 32
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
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


@dataclass(frozen=True, slots=True)
class Faktura:
    numer: int


@dataclass(frozen=True, slots=True)
class Podglad:
    numer: int
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


@dataclass(frozen=True, slots=True)
class Dane:
    zdarzenie: str


@dataclass(frozen=True, slots=True)
class Pozycja:
    kwota: str
    tajne: str | None


@dataclass(frozen=True, slots=True)
class DokumentPozycji:
    numer: int
    pozycje: tuple[Pozycja, ...]


@dataclass(frozen=True, slots=True)
class PozycjaPliku:
    plik: Plik | None


@dataclass(frozen=True, slots=True)
class DokumentPliku:
    numer: int
    pozycje: tuple[PozycjaPliku, ...]


@dataclass(frozen=True, slots=True)
class PozycjaGdy:
    kwota: Decimal | None


@dataclass(frozen=True, slots=True)
class DokumentGdy:
    data: date
    pozycje: tuple[PozycjaGdy, ...]


# Stan atrapy bramki i operacji, czyszczony przed każdym testem
ZRODLO: dict[int, Decimal] = {}
WYSLANE: list[int] = []
ODPOWIEDZI: dict[str, str] = {}
ZAPISY: list[str] = []
POZYCJE_WIDZIANE: list[str | None] = []
PROGRAMY: list[int] = []


@pytest.fixture(autouse=True)
def stan_atrapy() -> Iterator[None]:
    _wyczysc_atrapy()
    yield
    _wyczysc_atrapy()


def _wyczysc_atrapy() -> None:
    ZRODLO.clear()
    WYSLANE.clear()
    ODPOWIEDZI.clear()
    ZAPISY.clear()
    POZYCJE_WIDZIANE.clear()
    PROGRAMY.clear()


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda conn: FIRMA)
    monkeypatch.setattr(srodowisko.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: (), raising=False)
    conn = otworz(baza_firmy(plik))
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    return plik


@pytest.fixture
def sr(tmp_path: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def _podglad(k: Kontekst, dane: Faktura) -> Podglad:
    return Podglad(numer=dane.numer, kwota=ZRODLO[dane.numer])


def _podglad_programu(k: KontekstProgramu, dane: Faktura) -> Podglad:
    return Podglad(numer=dane.numer, kwota=ZRODLO[dane.numer])


def _wyslij(k: Kontekst, dane: Faktura) -> Wynik:
    assert k.id_polecenia is not None
    WYSLANE.append(dane.numer)
    ODPOWIEDZI[k.id_polecenia] = "przyjeta"
    return Wynik(tekst="przyjeta")


def _stan_wyniku(wynik: Wynik) -> StanWykonania:
    return StanWykonania.WYKONANE


def _odczytaj_wynik(k: Kontekst, id_polecenia: str) -> Wynik | None:
    odpowiedz = ODPOWIEDZI.get(id_polecenia)
    return None if odpowiedz is None else Wynik(tekst=odpowiedz)


def _przepisz(podglad: Podglad) -> str:
    return f"PRZEPISZ-{podglad.numer}"


def _wysylka(
    wiele: WieleDokumentow[Podglad] | None = None, przepisz: Callable[[Podglad], str] | None = None
) -> Operacja[Faktura, Wynik, object, Podglad]:
    return Operacja(
        klucz="test.wyslij",
        nazwa="Wysyłka testowa",
        opis="Wysyła fakturę do atrapy bramki.",
        skutek=Skutek.SIEC,
        polecenie=Faktura,
        wykonaj=_wyslij,
        pola=(PoleWejscia("numer", "Numer"),),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=_podglad,
            pytanie=lambda p: f"Wysłać fakturę {p.numer}?",
            dane=(),
            przycisk="Wyślij",
            przepisz=przepisz,
            wiele=wiele,
        ),
        stan_wyniku=_stan_wyniku,
        odczytaj_wynik=_odczytaj_wynik,
    )


def _wysylka_grupy() -> Operacja[Faktura, Wynik, object, Podglad]:
    wiele: WieleDokumentow[Podglad] = WieleDokumentow(
        pytanie=lambda n: f"Wysłać {n} faktur?",
        przycisk=lambda n: "Wyślij wszystkie",
        wiersz=lambda p: ("Numer", str(p.numer)),
    )
    return _wysylka(wiele)


def _program(k: KontekstProgramu, dane: Faktura) -> Wynik:
    PROGRAMY.append(dane.numer)
    return Wynik(tekst="ok")


def _operacja_programu(przepisz: Callable[[Podglad], str] | None) -> Operacja[Faktura, Wynik, object, Podglad]:
    return Operacja(
        klucz="test.program",
        nazwa="Operacja programu",
        opis="Działa bez firmy i ma podgląd z przepisaniem.",
        skutek=Skutek.ZAPIS,
        polecenie=Faktura,
        wykonaj=_program,
        pola=(PoleWejscia("numer", "Numer"),),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
        zakres=Zakres.PROGRAM,
        potwierdzenie=KrokPotwierdzenia(
            podglad=_podglad_programu,
            pytanie=lambda p: "Zapisać?",
            dane=(),
            przycisk="Zapisz",
            przepisz=przepisz,
        ),
    )


def _zapis_z_wpisem(k: Kontekst, dane: Dane) -> Wynik:
    # Usługa zapisuje dziennik w tej samej transakcji co skutek, więc wpis zostaje, gdy wynik się nie zapisze
    assert k.id_polecenia is not None
    ZAPISY.append(dane.zdarzenie)
    with transakcja(k.conn):
        zapisz(k, "test.wpis", "probna", 1, None, dane)
    return Wynik(tekst="ok")


def _operacja_zapisu() -> Operacja[Dane, Wynik, object, object]:
    return Operacja(
        klucz="test.zapis",
        nazwa="Zapis testowy",
        opis="Zapisuje wpis w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=Dane,
        wykonaj=_zapis_z_wpisem,
        pola=(PoleWejscia("zdarzenie", "Zdarzenie"),),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
    )


def _zapis_pozycji(k: Kontekst, dane: DokumentPozycji) -> Wynik:
    POZYCJE_WIDZIANE.append(dane.pozycje[0].tajne)
    return Wynik(tekst="ok")


def _operacja_pozycji() -> Operacja[DokumentPozycji, Wynik, object, object]:
    return Operacja(
        klucz="test.pozycje",
        nazwa="Zapis z polem poufnym w pozycji",
        opis="Pole poufne siedzi w pozycji dokumentu.",
        skutek=Skutek.ZAPIS,
        polecenie=DokumentPozycji,
        wykonaj=_zapis_pozycji,
        pola=(
            PoleWejscia("numer", "Numer"),
            PoleWejscia(
                "pozycje",
                "Pozycje",
                pozycje=(PoleWejscia("kwota", "Kwota"), PoleWejscia("tajne", "Tajne", poufne=True)),
            ),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
    )


def _operacja_plik_w_pozycji() -> Operacja[DokumentPliku, Wynik, object, object]:
    return Operacja(
        klucz="test.plik_w_pozycji",
        nazwa="Zapis z plikiem w pozycji",
        opis="Plik siedzi w pozycji dokumentu.",
        skutek=Skutek.ZAPIS,
        polecenie=DokumentPliku,
        wykonaj=lambda k, dane: Wynik(tekst="ok"),
        pola=(
            PoleWejscia("numer", "Numer"),
            PoleWejscia("pozycje", "Pozycje", pozycje=(PoleWejscia("plik", "Plik", limit_bajtow=1024),)),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
    )


def _odczyt_gdy(k: Kontekst, dane: DokumentGdy) -> Wynik:
    return Wynik(tekst="ok")


def _operacja_gdy(gdy: Gdy) -> Operacja[DokumentGdy, Wynik, object, object]:
    return Operacja(
        klucz="test.gdy_w_pozycji",
        nazwa="Odczyt z regułą gdy w pozycji",
        opis="Reguła gdy siedzi tylko w pozycji dokumentu.",
        skutek=Skutek.ODCZYT,
        polecenie=DokumentGdy,
        wykonaj=_odczyt_gdy,
        pola=(
            PoleWejscia("data", "Data"),
            PoleWejscia("pozycje", "Pozycje", pozycje=(PoleWejscia("kwota", "Kwota", gdy=gdy),)),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="",
        dzien=lambda dane: dane.data,
    )


def _zlecenie(
    op: Operacja[Faktura, Wynik, object, Podglad],
    dane: Faktura,
    config: Path,
    *,
    skrot: str | None,
    przepisane: str | None = None,
    id_polecenia: str = ID,
) -> Zlecenie[Faktura, Wynik, object, Podglad]:
    return Zlecenie(
        config=config,
        wykonawca=WYKONAWCA,
        op=op,
        dane=dane,
        id_polecenia=id_polecenia,
        skrot=skrot,
        przepisane=przepisane,
    )


def _zlecenie_grupy(
    op: Operacja[Faktura, Wynik, object, Podglad],
    dokumenty: tuple[Faktura, ...],
    config: Path,
    skrot: str,
    przepisane: str,
) -> ZlecenieGrupy[Faktura, Wynik, object, Podglad]:
    return ZlecenieGrupy(
        config=config,
        wykonawca=WYKONAWCA,
        op=op,
        dane=dokumenty,
        id_polecenia=ID,
        id_grupy=ID_GRUPY,
        skrot=skrot,
        przepisane=przepisane,
    )


def _zapytaj(config: Path, zapytanie: str) -> list[tuple[object, ...]]:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        return conn.execute(zapytanie).fetchall()
    finally:
        conn.close()


def _liczba_wierszy(config: Path) -> int:
    (liczba,) = _zapytaj(config, "SELECT COUNT(*) FROM wykonanie_operacji")[0]
    assert isinstance(liczba, int)
    return liczba


def _stan_wiersza(config: Path, id_polecenia: str) -> str | None:
    wiersze = _zapytaj(config, f"SELECT stan FROM wykonanie_operacji WHERE id_polecenia = '{id_polecenia}'")
    return None if not wiersze else str(wiersze[0][0])


def _wpisy(config: Path, id_polecenia: str) -> int:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        return len(wpisy_polecenia(conn, id_polecenia))
    finally:
        conn.close()


def _zajmij_wstawianie(monkeypatch: pytest.MonkeyPatch, blad: sqlite3.OperationalError) -> None:
    # Każdy zapis wiersza wykonania pada na zajętej bazie
    def wstaw(*args: Any, **kwargs: Any) -> None:
        raise blad

    monkeypatch.setattr(tabela, "wstaw", wstaw)


def _zajeta_baza_error(katalog: Path) -> sqlite3.OperationalError:
    # Prawdziwy błąd SQLite: druga transakcja zapisu na tym samym pliku przy zerowym czasie oczekiwania dostaje zajętość
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / "zajeta.sqlite"
    trzyma = sqlite3.connect(plik, isolation_level=None)
    proba = sqlite3.connect(plik, timeout=0, isolation_level=None)
    try:
        trzyma.execute("BEGIN IMMEDIATE")
        try:
            proba.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as blad:
            return blad
    finally:
        proba.close()
        trzyma.execute("ROLLBACK")
        trzyma.close()
    raise AssertionError("Druga transakcja zapisu nie dostała zajętości bazy.")


@pytest.fixture
def awaria_zapisu_koncowego(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[dict[str, bool]]:
    # Zapis stanu końcowego pada na zajętej bazie, dopóki test nie zdejmie awarii
    stan = {"aktywna": True}
    prawdziwy = tabela.zapisz_koniec
    blad = _zajeta_baza_error(tmp_path / "awaria")

    def zapisz_koniec(*args: Any, **kwargs: Any) -> None:
        if stan["aktywna"]:
            raise blad
        prawdziwy(*args, **kwargs)

    monkeypatch.setattr(tabela, "zapisz_koniec", zapisz_koniec)
    yield stan


def _odmow_sesjom_zapisu(monkeypatch: pytest.MonkeyPatch, *, numery: frozenset[int], z_id: bool) -> None:
    # Odmawia zapisowym sesjom o podanych numerach. Liczy tylko sesje zapisu z id (z_id=True) albo bez niego (z_id=False).
    prawdziwa = wykonanie_modul.sesja
    liczba = [0]

    @contextmanager
    def sesja_z_odmowa(
        sr_: Srodowisko,
        config_: Path,
        wykonawca_: Wykonawca,
        *,
        tylko_odczyt: bool,
        id_polecenia: str | None = None,
        potwierdzony_podglad: str | None = None,
    ) -> Iterator[Kontekst]:
        if not tylko_odczyt and (id_polecenia is not None) == z_id:
            liczba[0] += 1
            if liczba[0] in numery:
                raise Odmowa(
                    kod="baza.zajeta",
                    komunikat="Baza firmy jest w użyciu przez inny proces. Nic nie wykonano.",
                    co_dalej="Zamknij pozostałe połączenia i ponów polecenie.",
                )
        with prawdziwa(
            sr_,
            config_,
            wykonawca_,
            tylko_odczyt=tylko_odczyt,
            id_polecenia=id_polecenia,
            potwierdzony_podglad=potwierdzony_podglad,
        ) as k:
            yield k

    monkeypatch.setattr(wykonanie_modul, "sesja", sesja_z_odmowa)


def test_blad_zapisu_wyniku_po_skutku_zostaje_w_toku(sr: Srodowisko, config: Path, awaria_zapisu_koncowego: dict[str, bool]) -> None:
    # Usługa zapisała skutek, a stan końcowy się nie zapisał: wynik to W_TOKU z uwagą, nie odmowa bez skutku
    op = _operacja_zapisu()
    wynik = wykonaj(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=Dane(zdarzenie="wynik"), id_polecenia=ID))
    assert wynik.stan is StanWykonania.W_TOKU
    assert wynik.odmowa is None
    assert len(wynik.uwagi) == 1
    assert "Nic nie zapisano" not in wynik.uwagi[0]
    assert "tym samym identyfikatorem" in wynik.uwagi[0]
    assert ZAPISY == ["wynik"]
    assert _wpisy(config, ID) == 1

    awaria_zapisu_koncowego["aktywna"] = False
    ponowienie = wykonaj(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=Dane(zdarzenie="wynik"), id_polecenia=ID))
    assert ponowienie.stan is StanWykonania.WYKONANE
    assert ponowienie.powtorka is True
    assert ZAPISY == ["wynik"]


def test_blad_zapisu_koncowego_przy_ponowieniu_zostaje_w_toku(
    sr: Srodowisko, config: Path, awaria_zapisu_koncowego: dict[str, bool]
) -> None:
    # Zniknięcie po skutku, a potem znów błąd zapisu stanu: nadal W_TOKU, bez odmowy i bez drugiego skutku
    op = _operacja_zapisu()
    zlecenie = Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=Dane(zdarzenie="wynik"), id_polecenia=ID)
    pierwsze = wykonaj(sr, zlecenie)
    assert pierwsze.stan is StanWykonania.W_TOKU

    drugie = wykonaj(sr, zlecenie)
    assert drugie.stan is StanWykonania.W_TOKU
    assert drugie.odmowa is None
    assert len(drugie.uwagi) == 1
    assert "Nic nie zapisano" not in drugie.uwagi[0]
    assert ZAPISY == ["wynik"]


def test_zlec_przy_zajetej_bazie_daje_odmowe_bez_wiersza(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    op = _wysylka()
    ZRODLO[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    _zajmij_wstawianie(monkeypatch, _zajeta_baza_error(tmp_path / "zajeta"))

    wynik = zlec(sr, _zlecenie(op, Faktura(numer=1), config, skrot=p.skrot))

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None and wynik.odmowa.kod == "operacje.baza_zajeta"
    assert _liczba_wierszy(config) == 0


def test_zlec_wiele_przy_zajetej_bazie_daje_odmowe_bez_wierszy(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    op = _wysylka_grupy()
    dokumenty = (Faktura(numer=1), Faktura(numer=2))
    ZRODLO.update({1: Decimal("100.00"), 2: Decimal("200.00")})
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    _zajmij_wstawianie(monkeypatch, _zajeta_baza_error(tmp_path / "zajeta"))

    wyniki = zlec_wiele(sr, _zlecenie_grupy(op, dokumenty, config, grupa.skrot, grupa.przepisz))

    assert [w.stan for w in wyniki] == [StanWykonania.ODMOWA] * 2
    assert all(w.odmowa is not None and w.odmowa.kod == "operacje.baza_zajeta" for w in wyniki)
    assert _liczba_wierszy(config) == 0


def test_zlec_wiele_odmowa_drugiej_sesji_nie_zmienia_stanu_zapisanych_wierszy(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Wiersze powstały w sesji zapisu. Druga sesja zapisu, która by odmówiła, nie może zamienić ich w odmowę.
    op = _wysylka_grupy()
    dokumenty = (Faktura(numer=1), Faktura(numer=2), Faktura(numer=3))
    ZRODLO.update({1: Decimal("100.00"), 2: Decimal("200.00"), 3: Decimal("300.00")})
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    _odmow_sesjom_zapisu(monkeypatch, numery=frozenset({2}), z_id=False)

    wyniki = zlec_wiele(sr, _zlecenie_grupy(op, dokumenty, config, grupa.skrot, grupa.przepisz))

    assert [w.stan for w in wyniki] == [StanWykonania.ZLECONE] * 3
    assert all(w.odmowa is None for w in wyniki)
    assert _liczba_wierszy(config) == 3


def test_zlec_wiele_ponowienie_oddaje_stan_bez_sesji_zapisu(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    op = _wysylka_grupy()
    dokumenty = (Faktura(numer=1), Faktura(numer=2), Faktura(numer=3))
    ZRODLO.update({1: Decimal("100.00"), 2: Decimal("200.00"), 3: Decimal("300.00")})
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    zlecenie = _zlecenie_grupy(op, dokumenty, config, grupa.skrot, grupa.przepisz)
    assert all(w.stan is StanWykonania.ZLECONE for w in zlec_wiele(sr, zlecenie))

    # Ponowienie tej samej grupy nie otwiera już sesji zapisu, więc odmowa zapisu nie może jej dotknąć
    _odmow_sesjom_zapisu(monkeypatch, numery=frozenset(range(1, 50)), z_id=False)
    wyniki = zlec_wiele(sr, zlecenie)

    assert [w.stan for w in wyniki] == [StanWykonania.ZLECONE] * 3
    assert all(w.powtorka is True and w.odmowa is None for w in wyniki)
    assert _liczba_wierszy(config) == 3


def test_wykonaj_wiele_odmowa_jednego_dokumentu_zachowuje_pozostale(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Sesja odmawia przy drugim dokumencie: pierwszy zostaje wysłany, trzeci idzie dalej, a odmowa dotyczy tylko drugiego
    op = _wysylka_grupy()
    dokumenty = (Faktura(numer=1), Faktura(numer=2), Faktura(numer=3))
    ZRODLO.update({1: Decimal("100.00"), 2: Decimal("200.00"), 3: Decimal("300.00")})
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    _odmow_sesjom_zapisu(monkeypatch, numery=frozenset({2}), z_id=True)

    wyniki = wykonaj_wiele(sr, _zlecenie_grupy(op, dokumenty, config, grupa.skrot, grupa.przepisz))

    assert [w.stan for w in wyniki] == [StanWykonania.WYKONANE, StanWykonania.ODMOWA, StanWykonania.WYKONANE]
    assert wyniki[1].odmowa is not None and wyniki[1].odmowa.kod == "baza.zajeta"
    assert WYSLANE == [1, 3]


def test_druga_wysylka_tych_samych_danych_czeka_na_trwajaca(sr: Srodowisko, config: Path) -> None:
    # Wiersz innego id z tymi samymi danymi trzyma blokadę, więc nowe id nie wysyła drugi raz
    op = _wysylka()
    ZRODLO[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    zlecone = zlec(sr, _zlecenie(op, Faktura(numer=1), config, skrot=p.skrot, id_polecenia=ID_DRUGI))
    assert zlecone.stan is StanWykonania.ZLECONE

    uchwyt = blokada.zajmij(baza_firmy(config), ID_DRUGI)
    assert uchwyt is not None
    try:
        wynik = wykonaj(sr, _zlecenie(op, Faktura(numer=1), config, skrot=p.skrot))
    finally:
        blokada.zwolnij(uchwyt)

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None and wynik.odmowa.kod == "operacje.w_toku"
    assert WYSLANE == []
    assert _stan_wiersza(config, ID) is None


def test_wysylka_nie_wchodzi_obok_wiersza_wstawionego_po_podgladzie(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Drugi proces zapisuje swój wiersz z tymi samymi danymi w oknie między podglądem a wstawieniem naszego wiersza.
    # Sprawdzenie innych wysyłek musi być w tej samej transakcji co wstawienie, więc zobaczy ten wiersz.
    op = _wysylka()
    ZRODLO[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    uchwyty: list[Any] = []
    prawdziwy = wykonanie_modul._potwierdzony_podglad

    def z_konkurentem(sr_: Srodowisko, proba: Any) -> Any:
        if not uchwyty:
            zlec(sr_, _zlecenie(op, Faktura(numer=1), config, skrot=p.skrot, id_polecenia=ID_DRUGI))
            uchwyt = blokada.zajmij(baza_firmy(config), ID_DRUGI)
            assert uchwyt is not None
            uchwyty.append(uchwyt)
        return prawdziwy(sr_, proba)

    monkeypatch.setattr(wykonanie_modul, "_potwierdzony_podglad", z_konkurentem)
    try:
        wynik = wykonaj(sr, _zlecenie(op, Faktura(numer=1), config, skrot=p.skrot))
    finally:
        for uchwyt in uchwyty:
            blokada.zwolnij(uchwyt)

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None and wynik.odmowa.kod == "operacje.w_toku"
    assert WYSLANE == []


def test_zlec_z_zlym_przepisaniem_odmawia_bez_wiersza(sr: Srodowisko, config: Path) -> None:
    op = _wysylka(przepisz=_przepisz)
    ZRODLO[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    assert p.przepisz == "PRZEPISZ-1"

    zle = zlec(sr, _zlecenie(op, Faktura(numer=1), config, skrot=p.skrot, przepisane="zle"))
    assert zle.odmowa is not None and zle.odmowa.kod == "potwierdzenie.przepisz_niezgodne"
    assert _liczba_wierszy(config) == 0

    dobre = zlec(sr, _zlecenie(op, Faktura(numer=1), config, skrot=p.skrot, przepisane=p.przepisz))
    assert dobre.stan is StanWykonania.ZLECONE


def test_wykonaj_z_zlym_przepisaniem_odmawia_przed_wysylka(sr: Srodowisko, config: Path) -> None:
    op = _wysylka(przepisz=_przepisz)
    ZRODLO[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))

    wynik = wykonaj(sr, _zlecenie(op, Faktura(numer=1), config, skrot=p.skrot, przepisane="zle"))

    assert wynik.odmowa is not None and wynik.odmowa.kod == "potwierdzenie.przepisz_niezgodne"
    assert WYSLANE == []
    assert _liczba_wierszy(config) == 0


def test_program_z_zlym_przepisaniem_odmawia_przed_wykonaniem(sr: Srodowisko, config: Path) -> None:
    op = _operacja_programu(_przepisz)
    ZRODLO[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))

    zle = wykonaj(
        sr,
        Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=Faktura(numer=1), id_polecenia=ID, skrot=p.skrot, przepisane="zle"),
    )
    assert zle.odmowa is not None and zle.odmowa.kod == "potwierdzenie.przepisz_niezgodne"
    assert PROGRAMY == []

    dobre = wykonaj(
        sr,
        Zlecenie(
            config=config, wykonawca=WYKONAWCA, op=op, dane=Faktura(numer=1), id_polecenia=ID, skrot=p.skrot, przepisane=p.przepisz
        ),
    )
    assert dobre.stan is StanWykonania.WYKONANE
    assert PROGRAMY == [1]


def test_pole_poufne_w_pozycji_nie_wchodzi_do_wiersza(sr: Srodowisko, config: Path) -> None:
    op = _operacja_pozycji()
    dane = DokumentPozycji(numer=1, pozycje=(Pozycja(kwota="100", tajne="tajne-123"),))

    wynik = wykonaj(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=dane, id_polecenia=ID))

    assert wynik.stan is StanWykonania.WYKONANE
    assert POZYCJE_WIDZIANE == ["tajne-123"]
    (zapisany,) = _zapytaj(config, "SELECT dane_json FROM wykonanie_operacji")[0]
    assert isinstance(zapisany, str)
    assert "tajne-123" not in zapisany


def test_plik_w_pozycji_nie_idzie_do_kolejki(sr: Srodowisko, config: Path) -> None:
    op = _operacja_plik_w_pozycji()
    dane = DokumentPliku(numer=1, pozycje=(PozycjaPliku(plik=Plik(nazwa="faktura.pdf", typ_mime="application/pdf", tresc=b"A")),))

    with pytest.raises(ValueError, match="z plikiem"):
        zlec(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=dane, id_polecenia=ID))
    assert _liczba_wierszy(config) == 0


@pytest.mark.parametrize(
    ("gdy", "kwota", "kod"),
    [
        (Gdy(forma=(Forma.JDG,)), None, "operacje.pole_wymagane"),
        (Gdy(forma=(Forma.SPOLKA_ZOO,)), Decimal("5"), "operacje.pole_nie_dotyczy"),
    ],
)
def test_gdy_w_pozycji_daje_odmowe_produkcyjna(sr: Srodowisko, config: Path, gdy: Gdy, kwota: Decimal | None, kod: str) -> None:
    op = _operacja_gdy(gdy)
    dane = DokumentGdy(data=date(2026, 11, 1), pozycje=(PozycjaGdy(kwota=kwota),))

    with pytest.raises(Odmowa) as blad:
        odczytaj(sr, config, WYKONAWCA, op, dane)

    assert blad.value.kod == kod
    assert blad.value.pole == "kwota"


def test_gdy_w_pozycji_niedotyczacej_pustej_nie_blokuje(sr: Srodowisko, config: Path) -> None:
    op = _operacja_gdy(Gdy(forma=(Forma.SPOLKA_ZOO,)))
    dane = DokumentGdy(data=date(2026, 11, 1), pozycje=(PozycjaGdy(kwota=None),))

    assert odczytaj(sr, config, WYKONAWCA, op, dane) == Wynik(tekst="ok")
