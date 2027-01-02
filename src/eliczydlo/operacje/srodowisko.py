"""Środowisko wykonawcy: rejestr, zegar, porty i sesja na jedną firmę.

Sesja otwiera bazę firmy według jej configu i składa `Kontekst`. Wejścia nie
otwierają bazy ani nie składają portów, dostają gotowy kontekst.
"""

from __future__ import annotations

import os
import sqlite3
import tomllib
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx

from eliczydlo.moduly import spis
from eliczydlo.moduly.bank.port_vies import PortViesHttp
from eliczydlo.moduly.bank.port_wykaz import PortWykazVatHttp
from eliczydlo.moduly.pit.bramka_edeklaracje import LIMIT_HTTP_S, KlientBramkiEDeklaracji
from eliczydlo.moduly.rdzen.port_nbp import PortNbpHttp
from eliczydlo.moduly.rdzen.port_regon import PortRegonBir
from eliczydlo.moduly.rdzen.port_wydan import PortWydanGitHub
from eliczydlo.operacje.rejestr import REJESTR, Rejestr
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.baza import czy_uszkodzenie, otworz, oczekujace_migracje
from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy
from eliczydlo.silnik.baza.firma import wczytaj_firme
from eliczydlo.silnik.firma import Firma
from eliczydlo.silnik.kontekst import Kontekst, Wykonawca
from eliczydlo.silnik.kopia_rclone import KopiaRclone
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import PortKopiiZdalnej, Porty
from eliczydlo.silnik.transakcja import zajeta
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import sciezka_nowej, sciezka_starej


@dataclass(frozen=True, slots=True)
class Srodowisko:
    rejestr: Rejestr
    zegar: Zegar
    porty: Callable[[Path], Porty]
    nowe_id: Callable[[], str]
    katalog_danych: Path
    # Baza firmy z jej configu. Strona w trybie KOPIA podmienia ją na plik ostatniej kopii.
    baza: Callable[[Path], Path]


def srodowisko_programu() -> Srodowisko:
    return Srodowisko(
        rejestr=REJESTR,
        zegar=Zegar(),
        porty=porty_z_configu,
        nowe_id=lambda: uuid.uuid4().hex,
        katalog_danych=_katalog_danych_programu(),
        baza=baza_firmy,
    )


def porty_z_configu(config: Path) -> Porty:
    # Adapter kopii zdalnej dostaje tylko config z celami kopii. Bez celów kopia zostaje zabroniona,
    # więc każde jej użycie to błąd programu. Klient bramki nie zależy od configu, a adres wybiera moduł.
    kopia: PortKopiiZdalnej = KopiaRclone() if _ma_cele_kopii(config) else Porty.zabronione().kopia_zdalna
    # Kursy NBP i wersja programu nie zależą od configu firmy, więc ich porty działają także bez celów kopii.
    return Porty(
        kopia_zdalna=kopia,
        nbp=PortNbpHttp(),
        bramka_edeklaracje=KlientBramkiEDeklaracji(httpx.Client(timeout=LIMIT_HTTP_S)),
        wydania=PortWydanGitHub(),
        # Klucz REGON czyta się dopiero przy szukaniu, więc brak sekretów nie psuje sesji bez tego pobierania.
        regon=PortRegonBir(config),
        # Wykaz i VIES łączą się tylko przy sprawdzeniu kontrahenta, a ich odpowiedzi nie zależą od configu firmy.
        wykaz_vat=PortWykazVatHttp(),
        vies=PortViesHttp(),
    )


def _ma_cele_kopii(config: Path) -> bool:
    if not config.is_file():
        return False
    with config.open("rb") as plik:
        dane = tomllib.load(plik)
    backup = dane.get("backup", {})
    return isinstance(backup, dict) and bool(backup.get("cele"))


# Kod odmowy, gdy config firmy nie istnieje. Ten sam kod daje wiersz poleceń i strona.
KOD_BRAK_CONFIGU = "operacje.brak_configu"
# Kod odmowy, gdy config firmy jest, ale nie ma pliku jej bazy. Zapis, odczyt, zadania i zdalny dostęp mają ten sam kod.
KOD_BRAK_BAZY = "operacje.brak_bazy"


def stara_baza_firmy(config: Path) -> Path:
    """Plik bazy ze starego programu z configu. Brak configu, `baza_danych` albo TOML to odmowa, nie wyjątek."""
    # Brak configu to odmowa dla użytkownika, a nie wyjątek systemu plików. Tak samo odpowiadają strona i straż firmy.
    if not config.is_file():
        raise Odmowa(
            kod=KOD_BRAK_CONFIGU,
            komunikat=f"Nie ma configu firmy: {config}.",
            co_dalej="Wskaż config istniejącej firmy.",
        )
    try:
        return sciezka_starej(config)
    except ValueError as blad:
        # Stan firmy nie zgaduje bazy, więc bez wpisu w configu nie ma z czego pracować
        raise Odmowa(
            kod="config.brak_bazy",
            komunikat=f"Nie da się odczytać bazy firmy z configu {config}.",
            co_dalej='W config.toml sprawdź składnię i sekcję [sciezki] z baza_danych, np. baza_danych = "eliczydlo.db".',
        ) from blad


def baza_firmy(config: Path) -> Path:
    return sciezka_nowej(stara_baza_firmy(config))


def sprawdz_baze_firmy(sr: Srodowisko, config: Path) -> Path:
    """Plik bazy firmy, o ile istnieje. Brak pliku to odmowa, a nie zakładanie pustej bazy.

    `otworz` przy zapisie zakłada brakujący plik, więc bez tej kontroli literówka w `baza_danych` zrobiłaby
    z firmy nową, pustą firmę, a stan firmy przestałby wskazywać starą bazę. Zakładanie firmy i przeniesienie
    tworzą plik innymi drogami i tej funkcji nie wołają.
    """
    baza = sr.baza(config)
    if not baza.is_file():
        raise Odmowa(
            kod=KOD_BRAK_BAZY,
            komunikat=f"Firma nie ma jeszcze ksiąg, bo nie ma pliku bazy: {baza}.",
            co_dalej="Sprawdź baza_danych w config.toml, czy wskazuje bazę tej firmy, albo załóż firmę.",
        )
    return baza


@contextmanager
def sesja(
    sr: Srodowisko,
    config: Path,
    wykonawca: Wykonawca,
    *,
    tylko_odczyt: bool,
    id_polecenia: str | None = None,
    potwierdzony_podglad: str | None = None,
) -> Iterator[Kontekst]:
    baza = sprawdz_baze_firmy(sr, config)
    conn = otworz(baza, tylko_odczyt=tylko_odczyt)
    try:
        firma = _wczytaj_sprawdzona(conn, baza, config)
        k = Kontekst(
            conn=conn,
            zegar=sr.zegar,
            przepisy=zbior.wczytaj(),
            firma=firma,
            wykonawca=wykonawca,
            # Tylko odczyt nie dostaje portów: sieć nie ma prawa wyjść z podglądu ani z odczytu.
            porty=Porty.zabronione() if tylko_odczyt else sr.porty(config),
            config=config,
            katalog_plikow=baza.parent / "zalaczniki",
            zrodla_zobowiazan=spis.zrodla_zobowiazan(),
            zrodla_terminow=spis.zrodla_terminow(),
            zrodla_spraw=spis.zrodla_spraw(),
            id_polecenia=id_polecenia,
            potwierdzony_podglad=potwierdzony_podglad,
        )
        yield k
    finally:
        conn.close()


def otworz_sprawdzona(sr: Srodowisko, config: Path, *, tylko_odczyt: bool) -> sqlite3.Connection:
    """Połączenie z bazą firmy po tej samej kontroli co `sesja`. Nowsza albo uszkodzona baza to odmowa.

    Zadania w tle używają tego zamiast surowego `otworz`, żeby nie czytać bazy, której program nie rozumie.
    """
    baza = sprawdz_baze_firmy(sr, config)
    conn = otworz(baza, tylko_odczyt=tylko_odczyt)
    try:
        _wczytaj_sprawdzona(conn, baza, config)
    except BaseException:
        conn.close()
        raise
    return conn


def _wczytaj_sprawdzona(conn: sqlite3.Connection, baza: Path, config: Path) -> Firma:
    # Jedna kontrola dla konsoli, strony i kolejki: nowsza baza albo uszkodzony plik zatrzymuje sesję
    # przed odczytem i zapisem. Starsza baza przechodzi bez zmian, bo jej migracje idzą osobnym poleceniem.
    try:
        oczekujace_migracje(conn)
        return wczytaj_firme(conn)
    except sqlite3.DatabaseError as blad:
        # Zajęta baza to odmowa jak każda inna odmowa sesji, a nie surowy błąd SQLite. Nic nie zostaje zmienione.
        if zajeta(blad):
            raise Odmowa(
                kod="baza.zajeta",
                komunikat=f"Baza firmy jest w użyciu przez inny proces: {baza}. Nic nie wykonano.",
                co_dalej="Zamknij program i pozostałe połączenia do tej firmy, a potem ponów polecenie z tym samym identyfikatorem.",
            ) from blad
        # Odczyt bez prawa zapisu nie cofnie gorącego dziennika, więc SQLite zgłasza ten kod zamiast uszkodzenia.
        if blad.sqlite_errorcode == sqlite3.SQLITE_READONLY_ROLLBACK:
            raise Odmowa(
                kod="baza.goracy_dziennik",
                komunikat=f"Baza firmy ma niedokończony zapis: {baza}. Nic nie wykonano.",
                co_dalej="Otwórz firmę do zapisu, żeby SQLite cofnął niedokończony zapis, a potem ponów odczyt.",
            ) from blad
        if czy_uszkodzenie(blad):
            raise Odmowa(
                kod="baza.uszkodzona",
                komunikat=f"Baza firmy jest uszkodzona: {baza}. Nic nie wykonano.",
                co_dalej=(
                    "Przywróć bazę z najnowszej kopii z katalogu "
                    f"{katalog_kopii_firmy(config)}. Uszkodzony plik zostaw do wglądu."
                ),
            ) from blad
        raise

def _katalog_danych_programu() -> Path:
    # Ten sam wybór co przy spisie podmiotów: %APPDATA% na Windows, poza tym katalog domowy.
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "eliczydlo"
    return Path.home() / ".eliczydlo"
