"""Czytnik starego pliku bazy i jego `config.toml`.

Stary plik zostaje bajt w bajt, więc otwieramy go tylko do odczytu, a jego schemat
sprawdzamy przed pierwszym odczytem. Moduł nie importuje starego kodu: wzorzec
schematu leży obok w `stary_schemat.tsv`, a `schemat` czyta tylko połączenie.
"""

import sqlite3
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from eliczydlo.silnik import baza
from eliczydlo.silnik.odmowa import Odmowa

STARY_SCHEMAT = Path(__file__).with_name("stary_schemat.tsv")
# Wiersz wzorca z tym znacznikiem w pierwszej kolumnie to migracja, a nie kolumna.
ZNACZNIK_MIGRACJI = "migracja"
# Tabela, której wiersze wpisuje tylko migrator starego programu, nie ma losu w kolumnach.
_TABELA_MIGRACJI = "schema_migrations"


@dataclass(frozen=True, slots=True)
class Kolumna:
    tabela: str
    nazwa: str
    typ: str


@dataclass(frozen=True, slots=True)
class Schemat:
    kolumny: tuple[Kolumna, ...]
    migracje: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Zrodlo:
    """Stara baza otwarta tylko do odczytu razem z jej `config.toml`.

    `polaczenie` jest w trybie `ro`, więc zapis kończy się błędem SQLite, a nie cichym
    zmienieniem starego pliku."""

    polaczenie: sqlite3.Connection
    konfiguracja: Mapping[str, object]

    def wiersze(self, tabela: str) -> Iterator[Mapping[str, int | float | str | bytes | None]]:
        kursor = self.polaczenie.execute(f"SELECT * FROM {_cytuj(tabela)}")
        nazwy = [opis[0] for opis in kursor.description]
        for wiersz in kursor:
            yield dict(zip(nazwy, wiersz, strict=True))

    def ustawienie(self, klucz: str) -> str | None:
        """Wartość z configu po kluczu z kropkami, np. `firma.forma_prawna`.

        Tabela pod kluczem nie jest wartością, więc daje `None`, tak samo jak brak klucza."""
        wartosc: object = self.konfiguracja
        for czesc in klucz.split("."):
            if not isinstance(wartosc, Mapping) or czesc not in wartosc:
                return None
            wartosc = wartosc[czesc]
        # Wartość logiczna wraca tak, jak zapisano ją w pliku, czyli małymi literami.
        if isinstance(wartosc, bool):
            return "true" if wartosc else "false"
        if isinstance(wartosc, str | int | float):
            return str(wartosc)
        return None

    def zamknij(self) -> None:
        # Windows nie kasuje pliku, dopóki ma otwarty uchwyt, więc zamknięcie jest jawne.
        self.polaczenie.close()


def otworz_kopie(plik: Path, config: Path) -> Zrodlo:
    """Otwiera stary plik tylko do odczytu i sprawdza jego schemat wobec wzorca.

    Odmowa zamyka połączenie i zostawia plik nietknięty."""
    konfiguracja = tomllib.loads(config.read_bytes().decode("utf-8"))
    polaczenie = baza.otworz(plik, tylko_odczyt=True)
    try:
        _sprawdz(schemat(polaczenie), _wczytaj_wzorzec())
    except Exception:
        polaczenie.close()
        raise
    return Zrodlo(polaczenie=polaczenie, konfiguracja=konfiguracja)


def schemat(conn: sqlite3.Connection) -> Schemat:
    """Kolumny wszystkich tabel i migracje zapisane w bazie.

    Tabele `sqlite_*` i `schema_migrations` nie wchodzą do kolumn: pierwsze są
    wewnętrzne SQLite, drugiej nie ma losu, bo to tylko lista zastosowanych migracji."""
    nazwy = [
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            f"AND name NOT GLOB 'sqlite_*' AND name <> '{_TABELA_MIGRACJI}' ORDER BY name"
        ).fetchall()
    ]
    kolumny = tuple(
        Kolumna(tabela=tabela, nazwa=kolumna[1], typ=kolumna[2])
        for tabela in nazwy
        for kolumna in conn.execute(f"PRAGMA table_info({_cytuj(tabela)})").fetchall()
    )
    ma_migracje = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (_TABELA_MIGRACJI,)
    ).fetchone()
    migracje: tuple[str, ...] = ()
    if ma_migracje is not None:
        migracje = tuple(
            sorted(wiersz[0] for wiersz in conn.execute(f"SELECT wersja FROM {_TABELA_MIGRACJI}"))
        )
    return Schemat(kolumny=kolumny, migracje=migracje)


def _cytuj(nazwa: str) -> str:
    return '"' + nazwa.replace('"', '""') + '"'


def _wczytaj_wzorzec() -> Schemat:
    kolumny: list[Kolumna] = []
    migracje: list[str] = []
    # Pierwsza linia to nagłówek `tabela|kolumna|typ`.
    for linia in STARY_SCHEMAT.read_bytes().decode("utf-8").splitlines()[1:]:
        tabela, nazwa, typ = linia.split("|")
        if tabela == ZNACZNIK_MIGRACJI:
            migracje.append(nazwa)
        else:
            kolumny.append(Kolumna(tabela=tabela, nazwa=nazwa, typ=typ))
    return Schemat(kolumny=tuple(kolumny), migracje=tuple(migracje))


def _sprawdz(stara: Schemat, wzorzec: Schemat) -> None:
    znane = {(k.tabela, k.nazwa): k.typ for k in wzorzec.kolumny}
    obecne = {(k.tabela, k.nazwa): k.typ for k in stara.kolumny}
    # Kolumna spoza wzorca nie ma losu, nawet gdy jest pusta, więc sprawdzamy ją pierwszą.
    obce = sorted(set(obecne) - set(znane))
    if obce:
        nazwy = ", ".join(f"{tabela}.{nazwa}" for tabela, nazwa in obce)
        raise Odmowa(
            kod="przeniesienie.kolumna_bez_losu",
            komunikat=f"Stara baza ma kolumny bez losu w przeniesieniu: {nazwy}.",
            co_dalej="Dopisz los tych kolumn w opisie przeniesienia, zanim przeniesiesz firmę.",
        )
    if znane != obecne or sorted(stara.migracje) != sorted(wzorzec.migracje):
        raise Odmowa(
            kod="przeniesienie.stary_schemat",
            komunikat="Stara baza nie ma schematu ani migracji tego wydania.",
            co_dalej="Otwórz starą bazę starym programem z tego samego wydania, żeby dokończył migracje.",
        )
