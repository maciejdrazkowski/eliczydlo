"""Udawane łącze okna z serwerem (w procesie testu) i wątek okna na nim.

Rolę serwera gra baza testowa wskazana ścieżką i configiem testu. Łącze ma
interfejs `KlientZdalny` i trzyma się tych samych reguł co wykonawca na
serwerze: listy `klienci.zdalne` (adapter spoza list to odmowa), znacznik
świeżości kopii przy zapisie, potwierdzenie dla `WYMAGAJA_POTWIERDZENIA`, wynik
i wyjątek przechodzą przez kodek w obie strony, a kopia to `VACUUM INTO` z
nagłówkiem jak z `eliczydlo zdalnie`, otwierana prawdziwym
`sesja.otworz_kopie_do_odczytu`. Różnica: nie ma procesu ani `ssh`.

`WatekZdalnyTestowy` ma sygnaturę `WatekBazy(cfg, sciezka_bazy)`, więc
podstawia się za `WatekBazy` w istniejących testach okna (zmienna środowiska
`ELICZYDLO_TEST_WATEK=zdalny`, patrz `tests/conftest.py`).
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import sqlite3
import shutil
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

# Pomocnik testów okna: ładuje się tylko z nich, a bez PySide6 ma je pominąć.
pytest.importorskip("PySide6", reason="pomocnik testów GUI wymaga PySide6 (extras `gui`)")

from eliczydlo.bledy import OknoError, WynikNierozstrzygniety
from eliczydlo import __version__
from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui.watek_bazy import _Zadanie
from eliczydlo.gui.watek_zdalny import Potwierdzone, WatekZdalny, _Wywolanie
from eliczydlo.klienci import polecenia, sesja, zdalne
from eliczydlo.klienci import zdalne_kodek as kodek
from eliczydlo.klienci.polecenia import PodmiotRejestru
from eliczydlo.klienci.korzenie_plikow import dozwolone_korzenie
from eliczydlo.klienci.wykonawca_zdalny import (
    KOD_BRAK_POTWIERDZENIA,
    KOD_COMMAND_ID_ZREALIZOWANY,
    KOD_KOPIA_NIEAKTUALNA,
    KOD_PODMIOT,
    OdmowaWykonawcyError,
    _wewnatrz_korzeni,
    _wyjatek_dla_okna,
    _zakoncz,
    _zapis_niepewny,
    _zarezerwuj,
    _zwiaz_argumenty,
    stan_polecenia,
    znacznik_swiezosci,
)
from eliczydlo.klienci.zdalny_klient import OdmowaSerweraError
from eliczydlo.uslugi import rejestr_podmiotow as uslugi_rejestr_podmiotow


def _klucz_toml(klucz: str) -> str:
    return klucz if klucz.replace("_", "").replace("-", "").isalnum() else json.dumps(klucz)


def _wartosc_toml(wartosc: Any) -> str:
    if isinstance(wartosc, bool):
        return "true" if wartosc else "false"
    if isinstance(wartosc, (int, float)):
        return repr(wartosc)
    if isinstance(wartosc, (date, datetime)):
        return wartosc.isoformat()
    if isinstance(wartosc, (list, tuple)):
        return "[" + ", ".join(_wartosc_toml(element) for element in wartosc) + "]"
    return json.dumps(str(wartosc), ensure_ascii=False)


def dane_do_toml(dane: Mapping[str, Any], sciezka: tuple[str, ...] = ()) -> str:
    """Słownik configu jako TOML (skalary, daty, listy, zagnieżdżone tabele)."""
    linie = [
        f"{_klucz_toml(klucz)} = {_wartosc_toml(wartosc)}"
        for klucz, wartosc in dane.items()
        if not isinstance(wartosc, Mapping)
    ]
    tekst = ""
    if sciezka:
        tekst += "[" + ".".join(_klucz_toml(czlon) for czlon in sciezka) + "]\n"
    tekst += "".join(linia + "\n" for linia in linie)
    for klucz, wartosc in dane.items():
        if isinstance(wartosc, Mapping):
            tekst += "\n" + dane_do_toml(wartosc, (*sciezka, klucz))
    return tekst


def config_laptopa(cfg: Konfiguracja, katalog_kopii: Path) -> Konfiguracja:
    """Config laptopa: config testu z sekcją `[zdalny]` (tryb zdalny okna)."""
    zdalny = {
        "ssh": "udawane-ssh",
        "host": "serwer-testowy",
        "polecenie": "eliczydlo zdalnie",
        "katalog_kopii": str(katalog_kopii),
    }
    return replace(cfg, dane_surowe={**cfg.dane_surowe, "zdalny": zdalny})


class UdawaneLacze:
    """Serwer w procesie testu; `cfg` i `sciezka_bazy` to jego baza."""

    def __init__(
        self,
        cfg: Konfiguracja,
        sciezka_bazy: Path,
        cfg_laptopa: Konfiguracja,
        *,
        podmioty: tuple[PodmiotRejestru, ...] | None = None,
        lista_z_rejestru: bool = False,
    ) -> None:
        self.cfg = cfg
        self._cfg_laptopa = cfg_laptopa
        self.sciezka_bazy = sciezka_bazy
        self.rozlaczone = False
        self.wywolania: list[tuple[str, str, tuple[Any, ...], Mapping[str, Any], bool]] = []
        #: `powod` każdego wywołania, w tej samej kolejności co `wywolania` (ślad w `Kontekst.reason`).
        self.powody: list[str] = []
        self.pobrania_kopii = 0
        #: Klient HTTP testu (atrapa KSeF, bramki, białej listy), którego serwer
        #: testowy używa za klienta z poświadczeniami serwera; ustawiany przez
        #: `WatekZdalnyTestowy` na czas jednego wywołania.
        self.klient_http: Any = None
        #: Ścieżki serwera pobrane operacją `plik`, w kolejności.
        self.pobrania_plikow: list[str] = []
        #: `"wykonane"` albo `"niewykonane"`: kolejny zapis kończy się jak zerwane łącze po wysłaniu
        #: (`WynikNierozstrzygniety`), a serwer zapis wykonał albo nie. Zużywa się po jednym zapisie.
        self.nierozstrzygnij: str | None = None
        self.zapytania_o_stan: list[str] = []
        #: Gdy ustawione, `stan` odpowiada tym (np. `"w_toku"`) zamiast stanem z dziennika.
        self.stan_wymuszony: str | None = None
        self.przed_zapisem: Callable[[], None] | None = None
        self._lista_z_rejestru = lista_z_rejestru
        self._podmioty = podmioty or (PodmiotRejestru(cfg.firma_nip, str(cfg.dane_surowe.get("firma", {}).get("nazwa", ""))),)

    def _wymagaj_sieci(self) -> None:
        if self.rozlaczone:
            # Jak `KlientZdalny` przy braku połączenia: kod `okno.brak_polaczenia` to to, po czym ekran
            # rozpoznaje stan „wymaga połączenia” (banner), a nie okno błędu.
            raise OknoError(
                "Nie połączono z serwerem: udawane łącze jest rozłączone. Nic nie zostało wykonane.",
                wyslano=False,
                kod="okno.brak_polaczenia",
            )

    def _wymagaj_podmiotu(self, podmiot: str) -> None:
        """Udawany serwer ma jedną bazę, czyli jeden podmiot. Inny podmiot odmawia, jak `_cfg_podmiotu`
        na serwerze, zamiast po cichu trafić w bazę tego podmiotu."""
        if podmiot != self.cfg.firma_nip:
            raise OdmowaSerweraError(
                KOD_PODMIOT,
                f"Udawany serwer ma jedną bazę (podmiot {self.cfg.firma_nip}), a zlecenie dotyczy podmiotu {podmiot}.",
            )

    def _otworz_serwer(self) -> sqlite3.Connection:
        return sesja.otworz_baze(
            self.cfg,
            zrodlo="gui",
            tryb_migracji="wedlug_configu",
            sciezka_bazy=self.sciezka_bazy,
            check_same_thread=False,
        )

    def znacznik_serwera(self) -> str:
        conn = self._otworz_serwer()
        try:
            return znacznik_swiezosci(conn)
        finally:
            conn.close()

    def podmioty(self) -> tuple[PodmiotRejestru, ...]:
        self._wymagaj_sieci()
        if self._lista_z_rejestru:
            # Lista jak na serwerze: podmiot configu i wpisy rejestru.
            return polecenia.pobierz_podmioty_rejestru(self.cfg)
        return self._podmioty

    def wykonaj(
        self,
        podmiot: str,
        nazwa: str,
        argumenty: tuple[Any, ...] | list[Any] = (),
        nazwane: Mapping[str, Any] | None = None,
        *,
        powod: str,
        wersja_kopii: str | None = None,
        potwierdzenie: bool = False,
        command_id: str | None = None,
    ) -> Any:
        rodzaj = zdalne.rodzaj_wywolania(nazwa)
        if rodzaj == "odczyt_lokalny":
            raise OknoError(f"Adapter „{nazwa}” okno liczy lokalnie.")
        self._wymagaj_sieci()
        self._wymagaj_podmiotu(podmiot)
        # Argumenty przechodzą przez kodek jak przez prawdziwe łącze: coś, czego
        # kodek nie przeniesie (np. plik z laptopa), kończy się błędem tu.
        argumenty, nazwane = (
            kodek.z_json(kodek.do_json({"argumenty": list(argumenty), "nazwane": dict(nazwane or {})}))[klucz]
            for klucz in ("argumenty", "nazwane")
        )
        argumenty = tuple(argumenty)
        self.wywolania.append((podmiot, nazwa, argumenty, nazwane, potwierdzenie))
        self.powody.append(powod)
        command_id = command_id or str(uuid.uuid4())
        nierozstrzygnij = self.nierozstrzygnij if rodzaj == "zapis" else None
        self.nierozstrzygnij = None if rodzaj == "zapis" else self.nierozstrzygnij
        if nierozstrzygnij == "niewykonane":
            raise WynikNierozstrzygniety("Zerwane łącze po wysłaniu zapisu.", command_id=command_id, podmiot=podmiot, nazwa=nazwa)
        conn = self._otworz_serwer()
        try:
            if rodzaj == "zapis":
                if self.przed_zapisem is not None:
                    self.przed_zapisem()
                # Serwer sprawdza zrealizowane polecenie przed znacznikiem kopii (`_sprawdz_swiezosc`).
                zrealizowane = conn.execute(
                    "SELECT 1 FROM dziennik_zdarzen WHERE command_id = ? LIMIT 1", (command_id,)
                ).fetchone()
                if zrealizowane is not None:
                    raise OdmowaSerweraError(
                        KOD_COMMAND_ID_ZREALIZOWANY,
                        "Operacja już wykonana, w toku albo częściowo wykonana, odśwież kopię.",
                    )
                if wersja_kopii != znacznik_swiezosci(conn):
                    raise OdmowaSerweraError(KOD_KOPIA_NIEAKTUALNA, "Kopia nieaktualna: odśwież kopię.")
                if nazwa in zdalne.WYMAGAJA_POTWIERDZENIA and not potwierdzenie:
                    raise OdmowaSerweraError(KOD_BRAK_POTWIERDZENIA, "Zapis wymaga potwierdzenia.")
            kontekst = Kontekst(
                entity_id=self.cfg.firma_nip,
                command_id=command_id,
                source="gui",
                reason=powod,
            )
            adapter = getattr(polecenia, nazwa)
            try:
                # Te same reguły argumentów co wykonawca na serwerze: ścieżka z
                # laptopa w argumencie to odmowa, plik serwera musi leżeć w
                # katalogach danych podmiotu.
                with contextlib.ExitStack() as zasoby:
                    try:
                        sygnatura, wiazanie = _zwiaz_argumenty(
                            nazwa, adapter, zdalne.ZAPISY.get(nazwa), self.cfg, list(argumenty), nazwane, zasoby
                        )
                    except OdmowaWykonawcyError as odmowa:
                        raise OdmowaSerweraError(odmowa.kod, str(odmowa)) from None
                    if "conn" in sygnatura.parameters:
                        wiazanie.arguments["conn"] = conn
                    wywolanie = dict(wiazanie.kwargs)
                    if "kontekst" in sygnatura.parameters:
                        wywolanie["kontekst"] = kontekst
                    opis_zapisu = zdalne.ZAPISY.get(nazwa)
                    for parametr in opis_zapisu.dokladane_na_serwerze if opis_zapisu is not None else ():
                        if parametr in sygnatura.parameters:
                            wywolanie[parametr] = self.klient_http
                    # Wykonawca rezerwuje command_id przed adapterem i zamyka po nim, też po błędzie
                    # (`klienci/wykonawca_zdalny.py`), więc dziennik serwera rośnie nawet przy odmowie.
                    if rodzaj == "zapis":
                        _zarezerwuj(conn, kontekst, nazwa)
                    try:
                        wynik = adapter(*wiazanie.args, **wywolanie)
                    except BaseException as blad_adaptera:
                        if rodzaj == "zapis":
                            _zakoncz(conn, kontekst, nazwa, blad_adaptera)
                            _zapis_niepewny(blad_adaptera)
                        raise
                    if rodzaj == "zapis":
                        _zakoncz(conn, kontekst, nazwa, None)
            except OdmowaSerweraError:
                raise
            except OdmowaWykonawcyError as odmowa:
                # Odmowa wykonawcy dochodzi do okna jak na serwerze: `OdmowaSerweraError` z kodem.
                raise OdmowaSerweraError(odmowa.kod, str(odmowa)) from None
            except Exception as blad:
                if nierozstrzygnij == "wykonane":
                    # Serwer skończył polecenie odmową domenową (np. KSeF odrzucił fakturę),
                    # a odpowiedź zginęła po drodze.
                    raise WynikNierozstrzygniety(
                        "Zerwane łącze po wysłaniu zapisu.", command_id=command_id, podmiot=podmiot, nazwa=nazwa
                    ) from None
                # Ten sam filtr co `_naglowek_odmowy` na serwerze: błąd systemu idzie na laptop jako ogólna odmowa.
                raise kodek.odkoduj_wyjatek(kodek.zakoduj_wyjatek(_wyjatek_dla_okna(blad))) from None
        finally:
            conn.close()
        if nierozstrzygnij == "wykonane":
            raise WynikNierozstrzygniety("Zerwane łącze po wysłaniu zapisu.", command_id=command_id, podmiot=podmiot, nazwa=nazwa)
        return kodek.z_json(kodek.do_json({"wynik": wynik}))["wynik"]

    def stan(self, podmiot: str, command_id: str) -> dict[str, Any]:
        """Stan polecenia jak `KlientZdalny.stan`: z dziennika, tą samą regułą co serwer."""
        self._wymagaj_sieci()
        self._wymagaj_podmiotu(podmiot)
        self.zapytania_o_stan.append(command_id)
        conn = self._otworz_serwer()
        try:
            # Te same kolumny co operacja `stan` wykonawcy: identyfikatory wpisów, bez danych.
            wpisy = [
                dict(zip(("id", "ts", "operacja", "encja", "encja_id", "source", "reason"), tuple(w), strict=True))
                for w in conn.execute(
                    "SELECT id, ts, operacja, encja, encja_id, source, reason FROM dziennik_zdarzen "
                    "WHERE command_id = ? ORDER BY id",
                    (command_id,),
                ).fetchall()
            ]
        finally:
            conn.close()
        if self.stan_wymuszony is not None:
            return {"stan": self.stan_wymuszony, "wpisy": wpisy}
        return {"stan": stan_polecenia(wpisy), "wpisy": wpisy}

    def pobierz_plik(self, podmiot: str, sciezka_serwera: str, katalog: Path) -> Path:
        """Operacja `plik`: bajty pliku z katalogów danych podmiotu do `katalog`."""
        self._wymagaj_sieci()
        self._wymagaj_podmiotu(podmiot)
        try:
            plik = _wewnatrz_korzeni(Path(sciezka_serwera), dozwolone_korzenie(self.cfg))
        except OdmowaWykonawcyError as odmowa:
            raise OdmowaSerweraError(odmowa.kod, str(odmowa)) from None
        self.pobrania_plikow.append(sciezka_serwera)
        katalog.mkdir(parents=True, exist_ok=True)
        cel = katalog / plik.name
        shutil.copyfile(plik, cel)
        return cel

    def pobierz_kopie(self, podmiot: str, *, check_same_thread: bool = True) -> sesja.KopiaDoOdczytu:
        self._wymagaj_sieci()
        self._wymagaj_podmiotu(podmiot)
        self.pobrania_kopii += 1
        conn = self._otworz_serwer()
        with tempfile.TemporaryDirectory(prefix="udawana-kopia-") as katalog:
            plik = Path(katalog) / "kopia.db"
            try:
                conn.execute("VACUUM INTO ?", (str(plik),))
            finally:
                conn.close()
            kopia = sqlite3.connect(f"{plik.as_uri()}?mode=ro", uri=True)
            try:
                migracje = sorted(w[0] for w in kopia.execute("SELECT wersja FROM schema_migrations"))
                znacznik = znacznik_swiezosci(kopia)
            finally:
                kopia.close()
            dane = plik.read_bytes()
            config_toml = (
                self.cfg.plik_config.read_text(encoding="utf-8")
                if self.cfg.plik_config.is_file()
                else dane_do_toml(self.cfg.dane_surowe)
            )
            naglowek = {
                "ok": True,
                "op": "kopia",
                "wersja_programu": __version__,
                "migracje": migracje,
                "znacznik": znacznik,
                "config_toml": config_toml,
                "sha256": hashlib.sha256(dane).hexdigest(),
                "rozmiar": len(dane),
            }
            return sesja.otworz_kopie_do_odczytu(
                self._cfg_laptopa,
                entity_id=podmiot,
                plik_kopii=plik,
                naglowek=naglowek,
                check_same_thread=check_same_thread,
            )


def _nazwij_atrape_adaptera(polecenie: Any) -> bool:
    """Testy ekranów podmieniają adapter w `polecenia` atrapą (`monkeypatch`,
    lambda), czyli funkcją o cudzej nazwie. Okno zdalne słusznie odmawia
    funkcji, która nie jest adapterem o swojej nazwie; atrapa stojąca pod
    nazwą adaptera dostaje tu jego nazwę, więc przechodzi tą samą drogą
    (odczyt na kopii, zapis przez serwer testowy, który woła `polecenia.<nazwa>`
    i trafia na tę samą atrapę)."""
    while True:
        if isinstance(polecenie, Potwierdzone):
            polecenie = polecenie.polecenie
        elif isinstance(polecenie, functools.partial):
            polecenie = polecenie.func
        else:
            break
    if getattr(polecenia, getattr(polecenie, "__name__", ""), None) is polecenie:
        return True
    for nazwa, funkcja in vars(polecenia).items():
        if funkcja is polecenie and callable(funkcja):
            polecenie.__name__ = nazwa
            return True
    return False


def _polecenie_testu(polecenie: Any) -> bool:
    """Funkcja zdefiniowana w module testu, nie adapter i nie atrapa adaptera:
    test sprawdza mechanizm wątku (koperta, podmiot zlecenia), a nie ekran."""
    while True:
        if isinstance(polecenie, Potwierdzone):
            polecenie = polecenie.polecenie
        elif isinstance(polecenie, functools.partial):
            polecenie = polecenie.func
        else:
            break
    return not str(getattr(polecenie, "__module__", "eliczydlo")).startswith("eliczydlo")


class WatekZdalnyTestowy(WatekZdalny):
    """`WatekZdalny` o sygnaturze `WatekBazy(cfg, sciezka_bazy)`: kopia ląduje
    obok bazy testu, a serwerem jest baza testu."""

    _conn_serwera: sqlite3.Connection | None = None
    _obserwator: sqlite3.Connection | None = None
    _wersja_kopii: int = -1

    def __init__(self, cfg: Konfiguracja, sciezka_bazy: Path, parent: Any = None) -> None:
        sciezka_bazy = Path(sciezka_bazy)
        katalog_kopii = sciezka_bazy.parent / f"kopie-zdalne-{sciezka_bazy.stem}"
        cfg_laptopa = config_laptopa(cfg, katalog_kopii)
        lacze = UdawaneLacze(cfg, sciezka_bazy, cfg_laptopa, lista_z_rejestru=True)
        super().__init__(cfg_laptopa, cfg.firma_nip, fabryka_lacza=lambda _cfg: lacze, parent=parent)
        self.lacze = lacze

    @property
    def cfg_okna(self) -> Konfiguracja:
        """Config serwera z kopii, ale z plikiem configu serwera testowego:
        istniejące testy porównują `cfg.plik_config` z plikiem podmiotu, a w
        teście serwer i laptop stoją na jednym dysku."""
        return replace(super().cfg_okna, sciezka_config=self.lacze.cfg.plik_config)

    @property
    def conn(self) -> sqlite3.Connection | None:
        """Istniejące testy ekranów dopisują do bazy przez `watek.conn`; w
        oknie zdalnym ten zapis idzie do serwera testowego (jego połączenie),
        a nie do kopii tylko do odczytu, którą okno trzyma pod swoim `conn`."""
        return self._conn_serwera

    @conn.setter
    def conn(self, _kopia: sqlite3.Connection | None) -> None:
        # Okno ustawia tu połączenie z kopią; test dostaje połączenie serwera.
        pass

    def _wersja_serwera(self) -> int:
        """Licznik zmian bazy serwera testowego od innych połączeń niż
        obserwator (zapis testu, zapis przez łącze); tańszy niż znacznik."""
        assert self._obserwator is not None
        return int(self._obserwator.execute("PRAGMA data_version").fetchone()[0])

    def _przeladuj_kopie(self) -> None:
        wersja = self._wersja_serwera()
        super()._przeladuj_kopie()
        self._wersja_kopii = wersja

    def _otworz(self) -> None:
        super()._otworz()
        self._conn_serwera = self.lacze._otworz_serwer()
        self._obserwator = sqlite3.connect(self.lacze.sciezka_bazy, check_same_thread=False)
        self._wersja_kopii = self._wersja_serwera()

    def _zamknij(self) -> None:
        super()._zamknij()
        if self._conn_serwera is not None:
            self._conn_serwera.close()
            self._conn_serwera = None
        if self._obserwator is not None:
            self._obserwator.close()
            self._obserwator = None

    def _wykonaj_na_serwerze(
        self, wywolanie: _Wywolanie, zadanie: _Zadanie, *, wersja_kopii: str | None, command_id: str | None
    ) -> Any:
        """Klient HTTP, który test wstrzyknął ekranowi, jest klientem serwera
        testowego (prawdziwy serwer ma własnego); okno go nie wysyła."""
        opis = zdalne.ZAPISY.get(wywolanie.nazwa)
        nazwane = dict(wywolanie.kwargs)
        klient = None
        for parametr in opis.dokladane_na_serwerze if opis is not None else ():
            wartosc = nazwane.pop(parametr, None)
            klient = klient if wartosc is None else wartosc
        self.lacze.klient_http = klient
        try:
            return super()._wykonaj_na_serwerze(
                replace(wywolanie, kwargs=nazwane), zadanie, wersja_kopii=wersja_kopii, command_id=command_id
            )
        finally:
            self.lacze.klient_http = None

    def _wykonaj_zadanie(self, zadanie: Any, kontekst: Kontekst) -> Any:
        """Zapis testu prosto do bazy (z pominięciem wątku, jak robią istniejące
        testy ekranów) trafia do serwera testowego; kopia nadąża za nim przed
        każdym zleceniem, bo tego zapisu okno nie robiło samo. Kopię po zapisie
        przez okno i odmowę „kopia nieaktualna” pokrywają testy wątku zdalnego,
        które tej klasy nie używają."""
        if not _nazwij_atrape_adaptera(zadanie.polecenie) and _polecenie_testu(zadanie.polecenie):
            return super(WatekZdalny, self)._wykonaj_zadanie(zadanie, kontekst)
        if self._kopia is not None and not self.lacze.rozlaczone and self._wersja_serwera() != self._wersja_kopii:
            self._przeladuj_kopie()
        return super()._wykonaj_zadanie(zadanie, kontekst)


def utworz_watek_testowy(cfg: Konfiguracja, entity_id: str | None = None) -> WatekZdalnyTestowy:
    """Zamiast `utworz_watek` przy przełączaniu podmiotów w testach ekranów
    (tryb zdalny): serwerem nowego wątku jest baza podmiotu z rejestru testu,
    a nie baza z `cfg`, który okno trzyma jako config startowy."""
    serwer = cfg
    if entity_id is not None and entity_id != cfg.firma_nip:
        wpis = next(w for w in uslugi_rejestr_podmiotow.wczytaj() if w.entity_id == entity_id)
        serwer = core_config.wczytaj(sciezka_config=wpis.plik_config)
    return WatekZdalnyTestowy(serwer, serwer.sciezka("baza_danych"))
