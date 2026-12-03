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

import functools
import hashlib
import json
import sqlite3
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from eliczydlo import __version__
from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui.watek_zdalny import Potwierdzone, WatekZdalny
from eliczydlo.klienci import polecenia, sesja, zdalne
from eliczydlo.klienci import zdalne_kodek as kodek
from eliczydlo.klienci.polecenia import PodmiotRejestru
from eliczydlo.klienci.wykonawca_zdalny import (
    KOD_BRAK_POTWIERDZENIA,
    KOD_KOPIA_NIEAKTUALNA,
    znacznik_swiezosci,
)
from eliczydlo.klienci.zdalny_klient import OdmowaSerweraError, PolaczenieZdalneError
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
        self.wywolania: list[tuple[str, str, tuple[Any, ...], dict[str, Any], bool]] = []
        self.pobrania_kopii = 0
        self.przed_zapisem: Callable[[], None] | None = None
        self._lista_z_rejestru = lista_z_rejestru
        self._podmioty = podmioty or (PodmiotRejestru(cfg.firma_nip, str(cfg.dane_surowe.get("firma", {}).get("nazwa", ""))),)

    def _wymagaj_sieci(self) -> None:
        if self.rozlaczone:
            raise PolaczenieZdalneError("Nie połączono z serwerem: udawane łącze jest rozłączone.")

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
            raise zdalne.AdapterPozaListamiError(f"Adapter „{nazwa}” okno liczy lokalnie.")
        self._wymagaj_sieci()
        argumenty = tuple(argumenty)
        nazwane = dict(nazwane or {})
        self.wywolania.append((podmiot, nazwa, argumenty, nazwane, potwierdzenie))
        conn = self._otworz_serwer()
        try:
            if rodzaj == "zapis":
                if self.przed_zapisem is not None:
                    self.przed_zapisem()
                if wersja_kopii != znacznik_swiezosci(conn):
                    raise OdmowaSerweraError(KOD_KOPIA_NIEAKTUALNA, "Kopia nieaktualna: odśwież kopię.")
                if nazwa in zdalne.WYMAGAJA_POTWIERDZENIA and not potwierdzenie:
                    raise OdmowaSerweraError(KOD_BRAK_POTWIERDZENIA, "Zapis wymaga potwierdzenia.")
            kontekst = Kontekst(
                entity_id=self.cfg.firma_nip,
                command_id=command_id or str(uuid.uuid4()),
                source="gui",
                reason=powod,
            )
            try:
                wynik = getattr(polecenia, nazwa)(self.cfg, conn, *argumenty, kontekst=kontekst, **nazwane)
            except Exception as blad:
                raise kodek.odkoduj_wyjatek(kodek.zakoduj_wyjatek(blad)) from None
        finally:
            conn.close()
        return kodek.z_json(kodek.do_json({"wynik": wynik}))["wynik"]

    def pobierz_kopie(self, podmiot: str, *, check_same_thread: bool = True) -> sesja.KopiaDoOdczytu:
        self._wymagaj_sieci()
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


#: Istniejące testy ekranów, których zapis okno zdalne na razie odmawia
#: komunikatem „nic nie zostało wysłane”: argument plikowy z laptopa,
#: zapis z `WYMAGAJA_POTWIERDZENIA` bez owinięcia `potwierdzone(...)` przez ekran
#: albo `wystaw_fakture` z argumentem `Callable`. Test jest oczekiwanym
#: niepowodzeniem (xfail, strict): gdy ekran dostanie obsługę i test przejdzie,
#: strict zgłosi błąd i wpis trzeba usunąć.
TESTY_CZEKAJACE_NA_ZAPISY_ZDALNE: dict[str, str] = {
    "test_gui_edeklaracje.py::test_dokument_w_toku_wlacza_sprawdzenie_statusu_ktore_odbiera_upo": "zdalnie: plik z laptopa",
    "test_gui_edeklaracje.py::test_odrzucenie_pokazuje_kod_i_opis": "zdalnie: plik z laptopa",
    "test_gui_edeklaracje.py::test_plik_zmieniony_po_wygenerowaniu_blokuje_wysylke_z_przycisku_przy_pliku_xml": "zdalnie: plik z laptopa",
    "test_gui_edeklaracje.py::test_przycisk_przy_pliku_xml_otwiera_ten_sam_dialog_z_plikiem_i_wysyla_tak_samo": "zdalnie: plik z laptopa",
    "test_gui_edeklaracje.py::test_wysylka_z_okna_pokazuje_upo_testowe_i_nie_jest_zlozeniem": "zdalnie: plik z laptopa",
    "test_gui_rozliczenie_roczne.py::test_dodanie_zalacznika_mutuje_baze_i_odswieza_ekran": "zdalnie: plik z laptopa",
    "test_gui_rozliczenie_roczne.py::test_duplikat_zalacznika_jest_komunikatem_a_nie_awaria": "zdalnie: plik z laptopa",
    "test_gui_ksef_rozstrzyganie.py::test_zapisz_recznie_zapisuje_stan_i_odswieza_liste": "zdalnie: potwierdzenie",
    "test_gui_rozliczenie_roczne.py::test_potwierdzone_zamkniecie_roku_mutuje_i_odswieza": "zdalnie: potwierdzenie",
    "test_gui_vat_jpk.py::test_generowanie_jpk_v7m_i_wysylka_z_potwierdzeniem": "zdalnie: potwierdzenie",
    "test_gui_vat_jpk.py::test_wysylka_bez_odpowiedzi_bramki_pokazuje_stan_nierozstrzygniety_i_blokuje_ponowna_probe": "zdalnie: potwierdzenie",
    "test_gui_wysylki_miesiaca.py::test_blad_domenowy_przy_wysylce_pokazuje_dialog_i_odswieza": "zdalnie: potwierdzenie",
    "test_gui_wysylki_miesiaca.py::test_blad_polaczenia_przy_wysylce_pokazuje_zdanie_nie_dialog": "zdalnie: potwierdzenie",
    "test_gui_wysylki_miesiaca.py::test_wyslij_woloa_adapter_z_poprawnymi_argumentami": "zdalnie: potwierdzenie",
    "test_gui_zamkniecia.py::test_remanent_koncowy_spis_pusty_z_ekranu_daje_poprawny_dochod_roczny_po_zamknieciu": "zdalnie: potwierdzenie",
    "test_gui_zamkniecia.py::test_remanent_koncowy_z_pozycji_ekranu_daje_poprawny_dochod_roczny_po_zamknieciu": "zdalnie: potwierdzenie",
    "test_gui_zamkniecia.py::test_zamkniecie_miesiaca_mutuje_i_odswieza": "zdalnie: potwierdzenie",
    "test_gui_zamkniecia.py::test_zamkniecie_roku_mutuje": "zdalnie: potwierdzenie",
    "test_gui_faktury_sprzedaz.py::test_pelne_wystawienie_z_mockiem_ksef_przez_kreator": "zdalnie: faktura",
    "test_gui_faktury_sprzedaz.py::test_stop_9a_pokazuje_modal_i_ponowienie_z_potwierdzeniem_zapisuje_dziennik[watek_gotowy0]": "zdalnie: faktura",
    "test_gui_faktury_sprzedaz.py::test_wystawienie_z_kontrahentem_na_biala_liscie_bez_ostrzezenia": "zdalnie: faktura",
    "test_gui_faktury_sprzedaz.py::test_wystawienie_z_kontrahentem_poza_biala_lista_pokazuje_ostrzezenie_a_faktura_powstaje": "zdalnie: faktura",
    "test_gui_faktury_sprzedaz.py::test_wysylka_bez_lacza_nie_twierdzi_ze_faktura_nie_poszla": "zdalnie: faktura",
    "test_gui_faktury_sprzedaz.py::test_wysylka_bez_lacza_zostawia_probe_otwarta_w_bazie": "zdalnie: faktura",
}


def oznacz_testy_czekajace_na_zapisy_zdalne(items: list[Any]) -> None:
    """Nadaje `xfail(strict)` testom z `TESTY_CZEKAJACE_NA_ZAPISY_ZDALNE`, imiennie."""
    import pytest

    for item in items:
        powod = TESTY_CZEKAJACE_NA_ZAPISY_ZDALNE.get(f"{item.path.name}::{item.name}")
        if powod is not None:
            item.add_marker(pytest.mark.xfail(reason=powod, strict=True))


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
