"""Przyjęcia FB-5: zadania w tle.

Testy idą przez prawdziwą bazę w katalogu tymczasowym. Firmę i spis źródeł podstawiam,
bo ich moduły powstają w innych krokach. Kolejka, blokady i wykonawca są prawdziwe.
Atrapa zapisuje każde wywołanie do pliku, bo część testów zabija proces potomny
i nie może przekazać licznika w pamięci.
"""

from __future__ import annotations

import multiprocessing
import sqlite3
import sys
import threading
import time
import types
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import eliczydlo.operacje.zadania as zadania_modul
from eliczydlo.moduly import spis
from eliczydlo.operacje import srodowisko, wykonanie
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, StanWykonania, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie, zlec
from eliczydlo.operacje.zadania import wykonuj_zadania
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.dziennik import wpisy_polecenia, zapisz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import OpisOdmowy
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Dostepnosc, Stan
from eliczydlo.silnik.zegar import Zegar

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
KLUCZ = "rdzen.zadanie_probne"
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
GRUPA = "9" * 32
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
class Dane:
    numer: str
    # wynik: zwykły przebieg; pauza: krótka zwłoka w trakcie wysyłki; czekaj: zabicie w trakcie wysyłki;
    # stop: ustawia sygnał zatrzymania w trakcie wysyłki
    zdarzenie: str
    z_zamiarem: bool  # zamiar wysyłki zapisany w dzienniku w tej samej transakcji


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


def _id(n: int) -> str:
    return f"{n:032x}"


def _zaloguj(plik: Path, tekst: str) -> None:
    with plik.open("a", encoding="utf-8") as wynik:
        wynik.write(tekst + "\n")


def _wywolania(katalog: Path) -> list[str]:
    plik = katalog / "wywolania.txt"
    if not plik.exists():
        return []
    return plik.read_text(encoding="utf-8").split()


def _atrapa(
    katalog: Path,
    stop: threading.Event,
    *,
    sonda: Callable[[Kontekst], None] | None = None,
    dostepnosc: Callable[[Kontekst, date], Dostepnosc] | None = None,
) -> Operacja[Dane, Wynik, object, object]:
    def wyslij(k: Kontekst, dane: Dane) -> Wynik:
        if sonda is not None:
            sonda(k)
        if dane.z_zamiarem:
            with transakcja(k.conn):
                zapisz(k, KLUCZ, "probna", 1, None, dane)
        _zaloguj(katalog / "wywolania.txt", dane.numer)
        if dane.zdarzenie == "pauza":
            time.sleep(0.3)
        if dane.zdarzenie == "czekaj" and not (katalog / "dojscie").exists():
            # Znacznik mówi testowi, że wysyłka doszła do miejsca zabicia.
            (katalog / "dojscie").touch()
            time.sleep(60)
        if dane.zdarzenie == "stop":
            stop.set()
        return Wynik(tekst=dane.numer)

    return Operacja(
        klucz=KLUCZ,
        nazwa="Zadanie próbne",
        opis="Atrapa wysyłki do zadania w tle.",
        skutek=Skutek.SIEC,
        polecenie=Dane,
        wykonaj=wyslij,
        pola=(
            PoleWejscia("numer", "Numer"),
            PoleWejscia("zdarzenie", "Zdarzenie"),
            PoleWejscia("z_zamiarem", "Z zamiarem"),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Wysłanego dokumentu nie da się cofnąć.",
        dzien=lambda _dane: date(2026, 12, 31),
        dostepnosc=dostepnosc,
    )


def _srodowisko(katalog: Path, *operacje: Operacja[Dane, Wynik, object, object]) -> Srodowisko:
    modul = types.ModuleType("rdzen_probny")
    # Słownik modułu zamiast przypisania atrybutu, bo `ModuleType` nie deklaruje pól.
    modul.__dict__["OPERACJE"] = operacje
    return Srodowisko(
        rejestr=Rejestr(moduly=(modul,)),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: _id(1),
        katalog_danych=katalog,
        baza=baza_firmy,
    )


def _firma(katalog: Path) -> Path:
    katalog.mkdir()
    config = katalog / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    conn = otworz(baza_firmy(config))
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    return config


def _zlec(sr: Srodowisko, config: Path, op: Operacja[Dane, Wynik, object, object], dane: Dane, n: int) -> None:
    zlec(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=dane, id_polecenia=_id(n)))


def _polacz(config: Path) -> sqlite3.Connection:
    return otworz(baza_firmy(config), tylko_odczyt=True)


def _stan(config: Path, n: int) -> str:
    conn = _polacz(config)
    try:
        wiersz = conn.execute("SELECT stan FROM wykonanie_operacji WHERE id_polecenia = ?", (_id(n),)).fetchone()
    finally:
        conn.close()
    assert wiersz is not None
    return str(wiersz[0])


def _liczba_wierszy(config: Path) -> int:
    conn = _polacz(config)
    try:
        (liczba,) = conn.execute("SELECT COUNT(*) FROM wykonanie_operacji").fetchone()
    finally:
        conn.close()
    return int(liczba)


def _ustaw_grupe(config: Path, id_grupy: str) -> None:
    conn = otworz(baza_firmy(config))
    try:
        conn.execute("UPDATE wykonanie_operacji SET id_grupy = ?", (id_grupy,))
        conn.commit()
    finally:
        conn.close()


def _przejscia(config: Path, stop: threading.Event, ile: int) -> Callable[[], tuple[Path, ...]]:
    # Każde wywołanie `configi` to nowe przejście kolejki. Po `ile` przejściach ustawia `stop`.
    licznik = 0

    def configi() -> tuple[Path, ...]:
        nonlocal licznik
        licznik += 1
        if licznik > ile:
            stop.set()
        return (config,)

    return configi


def _czekaj_na_koniec(config: Path) -> None:
    limit = time.monotonic() + 30
    while time.monotonic() < limit:
        conn = _polacz(config)
        try:
            (otwarte,) = conn.execute(
                "SELECT COUNT(*) FROM wykonanie_operacji WHERE stan IN ('zlecone', 'w_toku')"
            ).fetchone()
        finally:
            conn.close()
        if otwarte == 0:
            return
        time.sleep(0.05)
    pytest.fail("Kolejka nie opróżniła się w czasie.")


def _pracuj(config: Path, sr: Srodowisko) -> None:
    # Wykonawca bez zatrzymania: proces kończy test przez zabicie.
    wykonuj_zadania(lambda: (config,), threading.Event(), sr)


def _procesy_wykonawcow(config: Path, sr: Srodowisko, ile: int) -> list[multiprocessing.Process]:
    kontekst = multiprocessing.get_context("fork")
    procesy = [kontekst.Process(target=_pracuj, args=(config, sr)) for _ in range(ile)]
    for proces in procesy:
        proces.start()
    return procesy


def _zabij(procesy: list[multiprocessing.Process]) -> None:
    for proces in procesy:
        proces.kill()
    for proces in procesy:
        proces.join()


def _zabij_po_znaczniku(katalog: Path, config: Path, sr: Srodowisko) -> None:
    # Proces wykonawcy zabity w chwili, gdy atrapa doszła do znacznika, czyli w trakcie wysyłki.
    procesy = _procesy_wykonawcow(config, sr, 1)
    try:
        for _ in range(400):
            if (katalog / "dojscie").exists():
                break
            time.sleep(0.05)
        else:
            pytest.fail("Proces potomny nie doszedł do miejsca zabicia.")
    finally:
        _zabij(procesy)


@pytest.fixture(autouse=True)
def _podstaw_firme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda conn: FIRMA)
    monkeypatch.setattr(srodowisko.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: (), raising=False)


@pytest.fixture
def wyniki(monkeypatch: pytest.MonkeyPatch) -> list[Wykonanie[Wynik]]:
    # Zapisuje wynik każdego wykonania, które wykonawca zakończył, żeby test widział stan końcowy.
    zapisane: list[Wykonanie[Wynik]] = []

    def spion(sr: Srodowisko, z: Zlecenie[Dane, Wynik, object, object]) -> Wykonanie[Wynik]:
        wynik = wykonanie.wykonaj(sr, z)
        zapisane.append(wynik)
        return wynik

    monkeypatch.setattr(zadania_modul, "wykonaj", spion)
    return zapisane


def test_stop_w_trakcie_wysylki_konczy_zadanie_i_zostawia_nastepne(
    tmp_path: Path, wyniki: list[Wykonanie[Wynik]]
) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path, stop)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="stop", z_zamiarem=False), 1)
    _zlec(sr, config, op, Dane(numer="2", zdarzenie="wynik", z_zamiarem=False), 2)

    wykonuj_zadania(lambda: (config,), stop, sr)

    assert _wywolania(tmp_path) == ["1"]
    assert _stan(config, 1) == "wykonane"
    assert _stan(config, 2) == "zlecone"
    assert [wynik.stan for wynik in wyniki] == [StanWykonania.WYKONANE]


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
def test_zadanie_zabite_przed_zamiarem_rusza_ponownie(tmp_path: Path, wyniki: list[Wykonanie[Wynik]]) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path, stop)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="czekaj", z_zamiarem=False), 1)

    _zabij_po_znaczniku(tmp_path, config, sr)
    # Zabicie przed zamiarem nic w dzienniku nie zostawia, więc zadanie wolno wykonać drugi raz.
    wykonuj_zadania(_przejscia(config, stop, 1), stop, sr)

    assert _wywolania(tmp_path) == ["1", "1"]
    assert _stan(config, 1) == "wykonane"
    assert [wynik.stan for wynik in wyniki] == [StanWykonania.WYKONANE]


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
def test_zadanie_zabite_po_zamiarze_daje_blad_bez_drugiego_wywolania(
    tmp_path: Path, wyniki: list[Wykonanie[Wynik]]
) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path, stop)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="czekaj", z_zamiarem=True), 1)

    _zabij_po_znaczniku(tmp_path, config, sr)
    wykonuj_zadania(_przejscia(config, stop, 1), stop, sr)

    # Zamiar jest w dzienniku, więc atrapa już nie jest wołana. SIEC bez potwierdzenia po zniknięciu procesu
    # z wpisem kończy się `blad` według tabeli stanu końcowego, a nie `niepewne`.
    assert _wywolania(tmp_path) == ["1"]
    assert _stan(config, 1) == "blad"
    assert [wynik.stan for wynik in wyniki] == [StanWykonania.BLAD]


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
def test_dwa_procesy_nie_biora_tego_samego_zadania(tmp_path: Path) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path, stop)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="pauza", z_zamiarem=False), 1)

    procesy = _procesy_wykonawcow(config, sr, 2)
    try:
        _czekaj_na_koniec(config)
    finally:
        _zabij(procesy)

    assert _wywolania(tmp_path) == ["1"]
    assert _stan(config, 1) == "wykonane"


def test_dane_zmienione_miedzy_zleceniem_a_wykonaniem_daja_odmowe_bez_wysylki(
    tmp_path: Path, wyniki: list[Wykonanie[Wynik]]
) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    dostepna = [True]

    def dostepnosc(_k: Kontekst, _dzien: date) -> Dostepnosc:
        if dostepna[0]:
            return Dostepnosc(stan=Stan.LICZY, odmowa=None)
        return Dostepnosc(
            stan=Stan.NIEOBSLUGIWANE,
            odmowa=OpisOdmowy(
                kod="test.dane_zmienione",
                komunikat="Dane firmy zmieniły się po zleceniu.",
                co_dalej="Zleć operację ponownie.",
                pole=None,
                przepisy=(),
            ),
        )

    op = _atrapa(tmp_path, stop, dostepnosc=dostepnosc)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    dostepna[0] = False

    wykonuj_zadania(_przejscia(config, stop, 1), stop, sr)

    assert _wywolania(tmp_path) == []
    assert [wynik.stan for wynik in wyniki] == [StanWykonania.ODMOWA]
    odmowa = wyniki[0].odmowa
    assert odmowa is not None and odmowa.kod == "test.dane_zmienione"
    # Odmowa zapisuje się w wierszu, więc zadanie nie wraca do kolejki: kolejna próba jej nie bierze
    assert _stan(config, 1) == "odmowa"
    kolejny = threading.Event()
    wykonuj_zadania(_przejscia(config, kolejny, 1), kolejny, sr)
    assert _wywolania(tmp_path) == []
    assert [wynik.stan for wynik in wyniki] == [StanWykonania.ODMOWA]


def test_uszkodzona_baza_wstrzymuje_tylko_swoja_firme(
    tmp_path: Path, wyniki: list[Wykonanie[Wynik]], capsys: pytest.CaptureFixture[str]
) -> None:
    zepsuta = _firma(tmp_path / "zepsuta")
    dobra = _firma(tmp_path / "dobra")
    stop = threading.Event()
    op = _atrapa(tmp_path, stop)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, dobra, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    baza_firmy(zepsuta).write_bytes(b"to nie jest baza SQLite" * 100)
    przejscia = 0

    def configi() -> tuple[Path, ...]:
        nonlocal przejscia
        przejscia += 1
        if przejscia > 2:
            stop.set()
        return (zepsuta, dobra)

    wykonuj_zadania(configi, stop, sr)

    assert _wywolania(tmp_path) == ["1"]
    assert _stan(dobra, 1) == "wykonane"
    wyjscie = capsys.readouterr().err
    # Jedna linia o przyczynie, bez tracebacku i bez powtórek przy kolejnych przejściach
    assert "Traceback" not in wyjscie
    # Liczy się komunikat, nie słowo: ścieżki firmy w nazwie tmp_path też zawierają „uszkodzona”
    assert wyjscie.count("Baza firmy jest uszkodzona") == 1
    assert str(zepsuta) in wyjscie


def test_zadanie_firmy_a_zapisuje_w_bazie_a_po_przejsciu_na_b(
    tmp_path: Path, wyniki: list[Wykonanie[Wynik]]
) -> None:
    firma_a = _firma(tmp_path / "a")
    firma_b = _firma(tmp_path / "b")
    stop = threading.Event()
    op = _atrapa(tmp_path, stop)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, firma_a, op, Dane(numer="1", zdarzenie="stop", z_zamiarem=True), 1)

    # Lista konfiguracji zmienia się w trakcie przejścia: najpierw firma B, potem zadanie z A.
    wykonuj_zadania(lambda: (firma_b, firma_a), stop, sr)

    assert _wywolania(tmp_path) == ["1"]
    assert _stan(firma_a, 1) == "wykonane"
    assert len(wpisy_polecenia(_polacz(firma_a), _id(1))) == 1
    assert _liczba_wierszy(firma_b) == 0
    assert [wynik.stan for wynik in wyniki] == [StanWykonania.WYKONANE]


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
def test_grupa_trzech_dokumentow_najwyzej_jeden_w_toku(tmp_path: Path) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()

    def sonda(k: Kontekst) -> None:
        # Liczy dokumenty w toku w chwili, gdy atrapa jest wołana dla jednego z nich.
        (liczba,) = k.conn.execute("SELECT COUNT(*) FROM wykonanie_operacji WHERE stan = 'w_toku'").fetchone()
        _zaloguj(tmp_path / "sonda.txt", str(liczba))

    op = _atrapa(tmp_path, stop, sonda=sonda)
    sr = _srodowisko(tmp_path, op)
    for n in (1, 2, 3):
        _zlec(sr, config, op, Dane(numer=str(n), zdarzenie="pauza", z_zamiarem=False), n)
    _ustaw_grupe(config, GRUPA)

    procesy = _procesy_wykonawcow(config, sr, 2)
    try:
        _czekaj_na_koniec(config)
    finally:
        _zabij(procesy)

    widoczne = [int(liczba) for liczba in (tmp_path / "sonda.txt").read_text(encoding="utf-8").split()]
    assert len(widoczne) == 3
    assert max(widoczne) == 1
    assert sorted(_wywolania(tmp_path)) == ["1", "2", "3"]
    assert [_stan(config, n) for n in (1, 2, 3)] == ["wykonane", "wykonane", "wykonane"]
