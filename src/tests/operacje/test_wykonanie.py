"""Przyjęcia: odczyt, zapis i jedno wykonanie bez potwierdzenia.

Testy idą przez prawdziwą bazę w katalogu tymczasowym. Firmę i spis źródeł podstawiam,
bo ich moduły powstają w innych krokach. Sesja, blokada i wykonawca są prawdziwe.
"""

from __future__ import annotations

import errno
import logging
import multiprocessing
import os
import sqlite3
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import BinaryIO
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly import spis
from eliczydlo.operacje import blokada, srodowisko, wykonanie
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, StanWykonania, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import KOD_BRAK_BAZY, Srodowisko, baza_firmy, otworz_sprawdzona, sesja
from eliczydlo.operacje.wykonanie import Zlecenie, odczytaj, stan, wykonaj, zlec
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.dziennik import WpisDziennika, wpisy_polecenia, zapisz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca, ZrodloZobowiazan
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
ID = "a" * 32
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
UWAGA_PLIK = "Zapisano, ale plik nie powstał. Ponów zapis poleceniem rdzen.pliki_ponow."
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

# Sygnał dla procesu potomnego: plik powstaje tuż przed zabiciem. Test ustawia go przed rozwidleniem.
_SYGNAL: Path | None = None


@dataclass(frozen=True, slots=True)
class Dane:
    zdarzenie: str  # wynik, odmowa, blad albo czekaj
    z_wpisem: bool


@dataclass(frozen=True, slots=True)
class DaneLokalne:
    zdarzenie: str
    z_wpisem: bool
    haslo: str | None


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


def _zostaw_wpis(k: Kontekst, dane: Dane) -> None:
    # Usługa zapisuje dziennik w transakcji skutku, więc wpis zostaje także przed odmową.
    with transakcja(k.conn):
        zapisz(k, "test.wpis", "probna", 1, None, dane)


def _wykonaj(k: Kontekst, dane: Dane) -> Wynik:
    if dane.z_wpisem:
        _zostaw_wpis(k, dane)
    if dane.zdarzenie == "czekaj" and _SYGNAL is not None:
        _SYGNAL.touch()
        time.sleep(60)
    if dane.zdarzenie == "odmowa":
        raise Odmowa(kod="test.odmowa", komunikat="Odmowa testowa.", co_dalej="Nic nie rób.")
    if dane.zdarzenie == "blad":
        raise RuntimeError("Błąd testowy.")
    return Wynik(tekst="ok")


def _pisz_w_odczycie(k: Kontekst, dane: Dane) -> Wynik:
    k.conn.execute("DELETE FROM wykonanie_operacji")
    return Wynik(tekst="ok")


def _wykonaj_lokalna(k: Kontekst, dane: DaneLokalne) -> Wynik:
    if dane.z_wpisem:
        _zostaw_wpis(k, Dane(zdarzenie=dane.zdarzenie, z_wpisem=dane.z_wpisem))
    return Wynik(tekst="ok")


def _operacja(
    klucz: str,
    skutek: Skutek,
    *,
    wykonaj_fn: Callable[[Kontekst, Dane], Wynik] = _wykonaj,
    stan_wyniku: Callable[[Wynik], StanWykonania] | None = None,
) -> Operacja[Dane, Wynik, object, object]:
    return Operacja(
        klucz=klucz,
        nazwa="Operacja testowa",
        opis="Zapisuje wpis albo oddaje wynik, odmowę lub błąd.",
        skutek=skutek,
        polecenie=Dane,
        wykonaj=wykonaj_fn,
        pola=(PoleWejscia("zdarzenie", "Zdarzenie"), PoleWejscia("z_wpisem", "Z wpisem")),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="" if skutek is Skutek.ODCZYT else "Cofnięcie testowe.",
        stan_wyniku=stan_wyniku,
    )


def _operacja_lokalna() -> Operacja[DaneLokalne, Wynik, object, object]:
    return Operacja(
        klucz="test.lokalna",
        nazwa="Operacja lokalna",
        opis="Wykonuje się tylko na tym komputerze i ma pole poufne.",
        skutek=Skutek.SIEC,
        polecenie=DaneLokalne,
        wykonaj=_wykonaj_lokalna,
        pola=(
            PoleWejscia("zdarzenie", "Zdarzenie"),
            PoleWejscia("z_wpisem", "Z wpisem"),
            PoleWejscia("haslo", "Hasło", poufne=True),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
        tylko_lokalnie=True,
    )


def _zlec[D, W, R, P](op: Operacja[D, W, R, P], dane: D, config: Path) -> Zlecenie[D, W, R, P]:
    return Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=dane, id_polecenia=ID)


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


def _wpisy(config: Path) -> tuple[WpisDziennika, ...]:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        return wpisy_polecenia(conn, ID)
    finally:
        conn.close()


def _bajty_bazy(config: Path) -> bytes:
    baza = baza_firmy(config)
    kawalki = [plik.read_bytes() for plik in (baza, baza.with_name(baza.name + "-wal")) if plik.exists()]
    return b"".join(kawalki)


def _zabij_w_trakcie(sr: Srodowisko, config: Path, op: Operacja[Dane, Wynik, object, object], z_wpisem: bool) -> None:
    global _SYGNAL
    dojscie = config.parent / "dojscie"
    _SYGNAL = dojscie
    proces = multiprocessing.get_context("fork").Process(
        target=_wykonaj_i_czekaj, args=(sr, config, op, z_wpisem)
    )
    proces.start()
    try:
        for _ in range(400):
            if dojscie.exists():
                break
            time.sleep(0.05)
        else:
            pytest.fail("Proces potomny nie doszedł do miejsca zabicia.")
    finally:
        proces.kill()
        proces.join()
        _SYGNAL = None


def _wykonaj_i_czekaj(
    sr: Srodowisko, config: Path, op: Operacja[Dane, Wynik, object, object], z_wpisem: bool
) -> None:
    wykonaj(sr, _zlec(op, Dane(zdarzenie="czekaj", z_wpisem=z_wpisem), config))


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


def test_odczyt_zwraca_wynik_operacji(sr: Srodowisko, config: Path) -> None:
    op = _operacja("test.odczyt", Skutek.ODCZYT)
    assert odczytaj(sr, config, WYKONAWCA, op, Dane(zdarzenie="wynik", z_wpisem=False)) == Wynik(tekst="ok")


def test_odczyt_probujacy_pisac_konczy_sie_bledem_bazy(sr: Srodowisko, config: Path) -> None:
    op = _operacja("test.odczyt", Skutek.ODCZYT, wykonaj_fn=_pisz_w_odczycie)
    with pytest.raises(sqlite3.OperationalError):
        odczytaj(sr, config, WYKONAWCA, op, Dane(zdarzenie="wynik", z_wpisem=False))


@pytest.mark.parametrize(
    ("skutek", "zdarzenie", "z_wpisem", "oczekiwany"),
    [
        (Skutek.ZAPIS, "wynik", False, StanWykonania.WYKONANE),
        (Skutek.ZAPIS, "wynik", True, StanWykonania.WYKONANE),
        (Skutek.ZAPIS, "odmowa", False, StanWykonania.ODMOWA),
        (Skutek.ZAPIS, "odmowa", True, StanWykonania.WYKONANE),
        (Skutek.ZAPIS, "blad", False, StanWykonania.BLAD),
        (Skutek.ZAPIS, "blad", True, StanWykonania.WYKONANE),
        (Skutek.SIEC, "wynik", False, StanWykonania.WYKONANE),
        (Skutek.SIEC, "wynik", True, StanWykonania.WYKONANE),
        (Skutek.SIEC, "odmowa", False, StanWykonania.ODMOWA),
        (Skutek.SIEC, "odmowa", True, StanWykonania.ODMOWA),
        (Skutek.SIEC, "blad", False, StanWykonania.BLAD),
        (Skutek.SIEC, "blad", True, StanWykonania.BLAD),
    ],
)
def test_tabela_stanu_koncowego_bez_potwierdzenia(
    sr: Srodowisko,
    config: Path,
    skutek: Skutek,
    zdarzenie: str,
    z_wpisem: bool,
    oczekiwany: StanWykonania,
) -> None:
    op = _operacja(f"test.{skutek.name.lower()}", skutek)
    wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie=zdarzenie, z_wpisem=z_wpisem), config))
    assert wynik.stan is oczekiwany
    assert wynik.powtorka is False
    assert len(_wpisy(config)) == (1 if z_wpisem else 0)
    if zdarzenie == "wynik":
        assert wynik.wynik == Wynik(tekst="ok")
    else:
        assert wynik.wynik is None
    if zdarzenie == "odmowa" and oczekiwany is StanWykonania.ODMOWA:
        assert wynik.odmowa is not None and wynik.odmowa.kod == "test.odmowa"
    else:
        assert wynik.odmowa is None


@pytest.mark.parametrize("z_wpisem", [False, True])
@pytest.mark.parametrize("stan_wynik", [StanWykonania.WYKONANE, StanWykonania.NIEPEWNE])
def test_siec_bierze_stan_z_funkcji_wykonania(
    sr: Srodowisko, config: Path, z_wpisem: bool, stan_wynik: StanWykonania
) -> None:
    op = _operacja("test.siec", Skutek.SIEC, stan_wyniku=lambda w: stan_wynik)
    wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=z_wpisem), config))
    assert wynik.stan is stan_wynik


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
@pytest.mark.parametrize(("skutek", "oczekiwany"), [(Skutek.ZAPIS, StanWykonania.WYKONANE), (Skutek.SIEC, StanWykonania.BLAD)])
def test_zabity_proces_po_wpisie_daje_stan_koncowy(
    sr: Srodowisko, config: Path, skutek: Skutek, oczekiwany: StanWykonania
) -> None:
    op = _operacja(f"test.{skutek.name.lower()}", skutek)
    _zabij_w_trakcie(sr, config, op, z_wpisem=True)
    wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="czekaj", z_wpisem=True), config))
    assert wynik.stan is oczekiwany
    assert wynik.wynik is None
    assert wynik.powtorka is True


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
@pytest.mark.parametrize("skutek", [Skutek.ZAPIS, Skutek.SIEC])
def test_zabity_proces_bez_wpisu_wolno_ponowic(sr: Srodowisko, config: Path, skutek: Skutek) -> None:
    op = _operacja(f"test.{skutek.name.lower()}", skutek)
    _zabij_w_trakcie(sr, config, op, z_wpisem=False)
    wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="czekaj", z_wpisem=False), config))
    assert wynik.stan is StanWykonania.WYKONANE
    assert wynik.wynik == Wynik(tekst="ok")
    assert wynik.powtorka is False
    assert _liczba_wierszy(config) == 1


def test_rownolegle_wykonanie_z_tym_samym_id_daje_jeden_wpis(sr: Srodowisko, config: Path) -> None:
    op = _operacja("test.zapis", Skutek.ZAPIS)
    uchwyt = blokada.zajmij(baza_firmy(config), ID)
    assert uchwyt is not None
    try:
        drugie = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=True), config))
    finally:
        blokada.zwolnij(uchwyt)
    assert drugie.stan is StanWykonania.W_TOKU
    assert _liczba_wierszy(config) == 0

    pierwsze = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=True), config))
    assert pierwsze.stan is StanWykonania.WYKONANE
    powtorne = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=True), config))
    assert powtorne.stan is StanWykonania.WYKONANE
    assert powtorne.powtorka is True
    assert powtorne.wynik == Wynik(tekst="ok")
    assert _liczba_wierszy(config) == 1
    assert len(_wpisy(config)) == 1


def test_pole_poufne_drugie_wykonanie_daje_juz_wykonane(sr: Srodowisko, config: Path) -> None:
    op = _operacja_lokalna()
    dane = DaneLokalne(zdarzenie="wynik", z_wpisem=True, haslo="tajne-123")
    pierwsze = wykonaj(sr, _zlec(op, dane, config))
    assert pierwsze.stan is StanWykonania.WYKONANE

    drugie = wykonaj(sr, _zlec(op, dane, config))
    assert drugie.stan is StanWykonania.ODMOWA
    assert drugie.odmowa is not None and drugie.odmowa.kod == "operacje.juz_wykonane"
    assert _liczba_wierszy(config) == 1
    assert b"tajne-123" not in _bajty_bazy(config)


def test_pole_poufne_zajeta_blokada_daje_juz_wykonane(sr: Srodowisko, config: Path) -> None:
    op = _operacja_lokalna()
    uchwyt = blokada.zajmij(baza_firmy(config), ID)
    assert uchwyt is not None
    try:
        wynik = wykonaj(sr, _zlec(op, DaneLokalne(zdarzenie="wynik", z_wpisem=True, haslo="tajne-123"), config))
    finally:
        blokada.zwolnij(uchwyt)
    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None and wynik.odmowa.kod == "operacje.juz_wykonane"
    assert _liczba_wierszy(config) == 0
    assert b"tajne-123" not in _bajty_bazy(config)


def test_blad_dysku_po_zatwierdzeniu_daje_wykonane_z_uwaga(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    op = _operacja("test.zapis", Skutek.ZAPIS)
    monkeypatch.setattr(wykonanie, "pliki_oczekujace", lambda conn, id_polecenia: ("dane/plik.pdf",))
    wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=True), config))
    assert wynik.stan is StanWykonania.WYKONANE
    assert wynik.uwagi == (UWAGA_PLIK,)
    with sesja(sr, config, WYKONAWCA, tylko_odczyt=True) as k:
        pokazany = stan(k, op, ID)
        assert pokazany is not None
        assert pokazany.uwagi == (UWAGA_PLIK,)
    monkeypatch.setattr(wykonanie, "pliki_oczekujace", lambda conn, id_polecenia: ())
    with sesja(sr, config, WYKONAWCA, tylko_odczyt=True) as k:
        po_wpisaniu = stan(k, op, ID)
        assert po_wpisaniu is not None
        assert po_wpisaniu.uwagi == ()


def test_zlec_zapisuje_zlecone_bez_wykonania(sr: Srodowisko, config: Path) -> None:
    op = _operacja("test.siec", Skutek.SIEC)
    zlecone = zlec(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=False), config))
    assert zlecone.stan is StanWykonania.ZLECONE
    assert _zapytaj(config, "SELECT stan FROM wykonanie_operacji") == [("zlecone",)]
    assert _wpisy(config) == ()


def test_sesja_podaje_config_katalog_i_zrodla_w_kolejnosci_spisu(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pierwsze = ZrodloZobowiazan(modul="pit", zobowiazania=lambda k, okres: ())
    drugie = ZrodloZobowiazan(modul="vat", zobowiazania=lambda k, okres: ())
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (pierwsze, drugie), raising=False)
    with sesja(sr, config, WYKONAWCA, tylko_odczyt=True) as k:
        assert k.config == config
        assert k.katalog_plikow == config.parent / "zalaczniki"
        assert k.zrodla_zobowiazan == (pierwsze, drugie)


@pytest.mark.parametrize("zdarzenie", ["odmowa", "blad"])
def test_zapis_z_wpisem_bez_wyniku_pisze_blad_do_logu(
    sr: Srodowisko, config: Path, caplog: pytest.LogCaptureFixture, zdarzenie: str
) -> None:
    # Tabela stanu końcowego: ZAPIS z wpisami przy odmowie albo innym wyjątku daje wykonane bez wyniku i błąd w logu
    op = _operacja("test.zapis", Skutek.ZAPIS)
    with caplog.at_level(logging.ERROR, logger="eliczydlo.operacje.wykonanie"):
        wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie=zdarzenie, z_wpisem=True), config))
    assert wynik.stan is StanWykonania.WYKONANE
    assert wynik.wynik is None
    assert any("zapisała skutek, ale nie oddała wyniku" in r.getMessage() for r in caplog.records)


def test_zajeta_baza_przed_skutkiem_daje_odmowe_bez_zapisu(sr: Srodowisko, config: Path) -> None:
    # Drugi proces trzyma pisarza dłużej niż limit: użytkownik dostaje jedno zdanie, a nic nie zostaje zapisane
    op = _operacja("test.zapis", Skutek.ZAPIS)
    trzymajacy = sqlite3.connect(baza_firmy(config), isolation_level=None)
    trzymajacy.execute("BEGIN IMMEDIATE")
    try:
        wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=True), config))
    finally:
        trzymajacy.execute("ROLLBACK")
        trzymajacy.close()
    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.baza_zajeta"
    assert _liczba_wierszy(config) == 0
    assert _wpisy(config) == ()


@pytest.mark.parametrize(
    ("blad", "kod"),
    [
        (OSError(errno.ENOSPC, "Brak miejsca na dysku"), "operacje.pelny_dysk"),
        (OSError(errno.EROFS, "System plików tylko do odczytu"), "operacje.tylko_do_odczytu"),
    ],
)
def test_katalog_bez_miejsca_lub_tylko_do_odczytu_daje_odmowe_przed_skutkiem(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch, blad: OSError, kod: str
) -> None:
    op = _operacja("test.zapis", Skutek.ZAPIS)

    def zajmij(baza: Path, id_polecenia: str) -> None:
        raise blad

    monkeypatch.setattr(blokada, "zajmij", zajmij)
    wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=True), config))
    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == kod
    assert _liczba_wierszy(config) == 0
    assert _wpisy(config) == ()


def test_zlecenie_z_innymi_danymi_nie_wykonuje_sie_drugi_raz(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Odczyt przed blokadą nie widzi zlecenia, które weszło chwilę później: wykonanie z innymi danymi ma dać odmowę
    op = _operacja("test.zapis", Skutek.ZAPIS)
    zlecone = zlec(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=False), config))
    assert zlecone.stan is StanWykonania.ZLECONE
    oryginalne = wykonanie.tabela.czytaj
    pierwszy = [True]

    def czytaj(conn: sqlite3.Connection, id_polecenia: str) -> object:
        if pierwszy[0]:
            pierwszy[0] = False
            return None
        return oryginalne(conn, id_polecenia)

    monkeypatch.setattr(wykonanie.tabela, "czytaj", czytaj)
    wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="odmowa", z_wpisem=True), config))
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.inne_dane"
    assert _wpisy(config) == ()
    assert _liczba_wierszy(config) == 1


def test_drugie_zlecenie_z_tym_samym_id_nie_tworzy_drugiego_wiersza(sr: Srodowisko, config: Path) -> None:
    op = _operacja("test.zapis", Skutek.ZAPIS)
    pierwsze = zlec(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=False), config))
    powtorne = zlec(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=False), config))
    inne = zlec(sr, _zlec(op, Dane(zdarzenie="odmowa", z_wpisem=True), config))
    assert pierwsze.stan is StanWykonania.ZLECONE
    assert pierwsze.powtorka is False
    assert powtorne.stan is StanWykonania.ZLECONE
    assert powtorne.powtorka is True
    assert inne.odmowa is not None
    assert inne.odmowa.kod == "operacje.inne_dane"
    assert _liczba_wierszy(config) == 1


def test_inna_operacja_pod_tym_samym_id_daje_inne_dane(sr: Srodowisko, config: Path) -> None:
    # Ten sam id i te same dane, ale wiersz należy do innej operacji: powtórka nie może go oddać jako swojego wyniku
    op = _operacja("test.zapis", Skutek.ZAPIS)
    zlecone = zlec(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=False), config))
    assert zlecone.stan is StanWykonania.ZLECONE
    polaczenie = sqlite3.connect(baza_firmy(config), isolation_level=None)
    try:
        polaczenie.execute("UPDATE wykonanie_operacji SET operacja = 'test.inna' WHERE id_polecenia = ?", (ID,))
    finally:
        polaczenie.close()

    wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=False), config))

    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.inne_dane"
    assert _zapytaj(config, "SELECT operacja, stan FROM wykonanie_operacji") == [("test.inna", "zlecone")]


def test_zlec_z_inna_operacja_pod_tym_id_daje_inne_dane(sr: Srodowisko, config: Path) -> None:
    # Ten sam id i te same dane, a wiersz należy do innej operacji: zlecenie nie oddaje cudzego wiersza jako swojego
    op = _operacja("test.zapis", Skutek.ZAPIS)
    inna = _operacja("test.inna", Skutek.ZAPIS)
    zlecone = zlec(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=False), config))
    assert zlecone.stan is StanWykonania.ZLECONE

    wynik = zlec(sr, _zlec(inna, Dane(zdarzenie="wynik", z_wpisem=False), config))

    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.inne_dane"
    assert _zapytaj(config, "SELECT operacja, stan FROM wykonanie_operacji") == [("test.zapis", "zlecone")]


def test_inna_operacja_zapisana_przed_blokada_daje_inne_dane(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Wiersz innej operacji zapisany po odczycie, a przed blokadą: warunek pod blokadą odmawia
    op = _operacja("test.zapis", Skutek.ZAPIS)
    inna = _operacja("test.inna", Skutek.ZAPIS)
    zajmij_oryginalnie = blokada.zajmij

    def zajmij(baza: Path, id_polecenia: str) -> BinaryIO | None:
        zlec(sr, _zlec(inna, Dane(zdarzenie="wynik", z_wpisem=False), config))
        return zajmij_oryginalnie(baza, id_polecenia)

    monkeypatch.setattr(blokada, "zajmij", zajmij)
    wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=False), config))

    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.inne_dane"
    assert _zapytaj(config, "SELECT operacja, stan FROM wykonanie_operacji") == [("test.inna", "zlecone")]


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="Prawa katalogu nie blokują zapisu na Windows ani u roota",
)
def test_katalog_bez_prawa_zapisu_daje_odmowe_przed_skutkiem(sr: Srodowisko, config: Path) -> None:
    # Plik bazy jest zapisywalny, a katalog nie: dziennik nie powstaje, więc SQLite zgłasza SQLITE_READONLY_DIRECTORY
    op = _operacja("test.zapis", Skutek.ZAPIS)
    katalog = config.parent
    (katalog / "blokady").mkdir()
    (katalog / "blokady" / ID).touch()
    katalog.chmod(0o555)
    try:
        wynik = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=False), config))
    finally:
        katalog.chmod(0o755)

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.tylko_do_odczytu"
    assert _liczba_wierszy(config) == 0


def test_uszkodzona_baza_daje_odmowe_zamiast_bledu_sqlite(sr: Srodowisko, config: Path) -> None:
    baza_firmy(config).write_bytes(b"to nie jest baza SQLite" * 100)
    with pytest.raises(Odmowa) as blad:
        with sesja(sr, config, WYKONAWCA, tylko_odczyt=True):
            pass
    assert blad.value.opis().kod == "baza.uszkodzona"
    assert str(baza_firmy(config)) in blad.value.opis().komunikat


def test_nowsza_baza_daje_odmowe_przed_odczytem(sr: Srodowisko, config: Path) -> None:
    # Baza z nowszą migracją niż program nie jest otwierana do odczytu ani zapisu, tak samo w konsoli, na stronie i w kolejce
    polaczenie = sqlite3.connect(baza_firmy(config), isolation_level=None)
    polaczenie.execute(
        "INSERT INTO schemat_migracja (numer, nazwa, sha256, zastosowano) "
        "VALUES (9999, '9999_przyszla.sql', 'x', '2027-01-01T00:00:00Z')"
    )
    polaczenie.close()
    for tylko_odczyt in (True, False):
        with pytest.raises(Odmowa) as blad:
            with sesja(sr, config, WYKONAWCA, tylko_odczyt=tylko_odczyt):
                pass
        assert blad.value.opis().kod == "baza.nowsza_niz_program"


def test_nowsza_baza_daje_odmowe_zlecenia_i_wykonania(sr: Srodowisko, config: Path) -> None:
    # Wejścia bez odmowy rzuconej na zewnątrz: kolejka i wykonanie oddają odmowę jak każda inna
    polaczenie = sqlite3.connect(baza_firmy(config), isolation_level=None)
    polaczenie.execute(
        "INSERT INTO schemat_migracja (numer, nazwa, sha256, zastosowano) "
        "VALUES (9999, '9999_przyszla.sql', 'x', '2027-01-01T00:00:00Z')"
    )
    polaczenie.close()
    op = _operacja("test.zapis", Skutek.ZAPIS)
    zlecone = zlec(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=True), config))
    wykonane = wykonaj(sr, _zlec(op, Dane(zdarzenie="wynik", z_wpisem=True), config))
    assert zlecone.odmowa is not None and zlecone.odmowa.kod == "baza.nowsza_niz_program"
    assert wykonane.odmowa is not None and wykonane.odmowa.kod == "baza.nowsza_niz_program"
    assert wykonane.stan is StanWykonania.ODMOWA


def test_config_bez_sciezki_do_bazy_daje_odmowe(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text("[sciezki]\n", encoding="utf-8")
    with pytest.raises(Odmowa) as blad:
        baza_firmy(config)
    assert blad.value.opis().kod == "config.brak_bazy"


def _config_bez_ksiag(tmp_path: Path) -> Path:
    # Config wskazuje bazę, której nie ma: ani starej, ani nowych ksiąg.
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return config


@pytest.mark.parametrize("tylko_odczyt", [True, False])
def test_sesja_bez_pliku_ksiag_odmawia_i_nie_zaklada_bazy(
    sr: Srodowisko, tmp_path: Path, tylko_odczyt: bool
) -> None:
    config = _config_bez_ksiag(tmp_path)
    with pytest.raises(Odmowa) as blad:
        with sesja(sr, config, WYKONAWCA, tylko_odczyt=tylko_odczyt):
            pass
    opis = blad.value.opis()
    assert opis.kod == KOD_BRAK_BAZY
    assert str(baza_firmy(config)) in opis.komunikat
    assert "baza_danych" in opis.co_dalej
    assert not baza_firmy(config).exists()


@pytest.mark.parametrize("tylko_odczyt", [True, False])
def test_otworz_sprawdzona_bez_pliku_ksiag_odmawia_i_nie_zaklada_bazy(
    sr: Srodowisko, tmp_path: Path, tylko_odczyt: bool
) -> None:
    config = _config_bez_ksiag(tmp_path)
    with pytest.raises(Odmowa) as blad:
        otworz_sprawdzona(sr, config, tylko_odczyt=tylko_odczyt)
    assert blad.value.opis().kod == KOD_BRAK_BAZY
    assert not baza_firmy(config).exists()


def test_zapis_i_odczyt_bez_pliku_ksiag_oddaja_odmowe_i_nie_zakladaja_bazy(
    sr: Srodowisko, tmp_path: Path
) -> None:
    config = _config_bez_ksiag(tmp_path)
    zapis = _operacja("test.zapis", Skutek.ZAPIS)
    odczyt = _operacja("test.odczyt", Skutek.ODCZYT)

    wynik = wykonaj(sr, _zlec(zapis, Dane(zdarzenie="wynik", z_wpisem=False), config))
    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None and wynik.odmowa.kod == KOD_BRAK_BAZY

    with pytest.raises(Odmowa) as blad:
        odczytaj(sr, config, WYKONAWCA, odczyt, Dane(zdarzenie="wynik", z_wpisem=False))
    assert blad.value.opis().kod == KOD_BRAK_BAZY
    assert not baza_firmy(config).exists()
