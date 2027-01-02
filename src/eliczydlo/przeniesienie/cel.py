"""Zapis przenoszonych wierszy do nowej bazy.

Numer wiersza rezerwuje faza, która wskazuje ten wiersz, a wstawia faza, która go zapisuje.
Sprawy, które wymagają odpowiedzi użytkownika, i odmowy zbiera `Cel`, a raport pokazuje je razem.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.zegar import Zegar

_NAZWA = re.compile(r"[a-z][a-z0-9_]*")
_DATA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# Kropka jako separator, najwyżej dwa miejsca po niej. Znak minus i przecinek są odrzucane.
_KWOTA = re.compile(r"[0-9]+(\.[0-9]{1,2})?")


class RodzajOdpowiedzi(Enum):
    WYBOR = "WYBOR"
    DATA = "DATA"
    KWOTA = "KWOTA"


@dataclass(frozen=True, slots=True)
class Pochodzenie:
    stara_tabela: str
    stare_id: str


@dataclass(frozen=True, slots=True)
class WyborSprawy:
    sprawa: str
    wybor: str
    powod: str


@dataclass(frozen=True, slots=True)
class SprawaPrzeniesienia:
    sprawa: str
    kod: str
    opis: str
    rodzaj: RodzajOdpowiedzi
    wybory: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OdmowaPrzeniesienia:
    kod: str
    zrodla: tuple[Pochodzenie, ...]
    opis: str
    co_dalej: str


@dataclass(frozen=True, slots=True)
class OstrzezeniePrzeniesienia:
    """Zdarzenie, które nie zatrzymuje przeniesienia, ale użytkownik ma je zobaczyć w raporcie."""

    kod: str
    tabela: str
    liczba: int
    suma_gr: int | None
    opis: str


@dataclass(frozen=True, slots=True)
class PrzyjetaRoznica:
    z: Pochodzenie
    kolumna: str
    sprawa: str


class Cel:
    """Zapis do nowej bazy jednego ładowania. Transakcji nie otwiera ani nie zatwierdza: robi to wywołujący."""

    def __init__(self, conn: sqlite3.Connection, wybory: tuple[WyborSprawy, ...], zegar: Zegar) -> None:
        self._conn = conn
        self._zegar = zegar
        self._wybory: dict[str, str] = {}
        for wybor in wybory:
            # Dwa wybory tej samej sprawy nie mówią, która odpowiedź obowiązuje, więc to błąd programu.
            if wybor.sprawa in self._wybory:
                raise ValueError(f"Powtórzony wybór sprawy {wybor.sprawa}.")
            self._wybory[wybor.sprawa] = wybor.wybor
        # Klucz to (stara tabela, stare id, nowa tabela).
        self._rezerwacje: dict[tuple[str, str, str], int] = {}
        self._wstawione: dict[tuple[str, str, str], int] = {}
        # Kolumny tabel z pierwszego wstawienia, bo `wstaw` pyta o `utworzono` przy każdym wierszu.
        self._kolumny: dict[str, frozenset[str]] = {}
        # Pochodzenia, które po podziale na okna mają więcej niż jeden wiersz. `nowe_id` o nie odmawia.
        self._wiele_wierszy: set[tuple[str, str, str]] = set()
        # Zestawy pochodzeń wstawionych wierszy. Ten sam zestaw drugi raz to zdublowany wiersz.
        self._zestawy: set[frozenset[tuple[str, str, str]]] = set()
        self._otwarte: dict[str, SprawaPrzeniesienia] = {}
        self._odpowiedziane: set[str] = set()
        # Każda sprawa, o którą zapytał moduł, z odpowiedzią albo bez niej
        self._zapytane: set[str] = set()
        self._odmowy: list[OdmowaPrzeniesienia] = []
        self._ostrzezenia: list[OstrzezeniePrzeniesienia] = []
        self._przyjete: list[PrzyjetaRoznica] = []

    @property
    def sprawy(self) -> tuple[SprawaPrzeniesienia, ...]:
        """Sprawy bez odpowiedzi, w kolejności pierwszego zapytania."""
        return tuple(self._otwarte.values())

    @property
    def odmowy(self) -> tuple[OdmowaPrzeniesienia, ...]:
        return tuple(self._odmowy)

    @property
    def nieuzyte_wybory(self) -> tuple[str, ...]:
        """Sprawy z odpowiedzią, o które żaden moduł nie zapytał. Odpowiedź na nią nie wpływa na wynik."""
        return tuple(sprawa for sprawa in self._wybory if sprawa not in self._zapytane)

    @property
    def ostrzezenia(self) -> tuple[OstrzezeniePrzeniesienia, ...]:
        return tuple(self._ostrzezenia)

    @property
    def przyjete(self) -> tuple[PrzyjetaRoznica, ...]:
        return tuple(self._przyjete)

    def rezerwuj(self, z: Pochodzenie, nowa_tabela: str) -> int:
        """Numer wiersza, który wstawi `wstaw` z tym samym pochodzeniem. Drugie wywołanie oddaje ten sam numer."""
        _nazwa(nowa_tabela)
        klucz = _klucz(z, nowa_tabela)
        if klucz in self._wstawione:
            raise ValueError(f"Rezerwacja po wstawieniu wiersza {nowa_tabela}.")
        if klucz in self._rezerwacje:
            return self._rezerwacje[klucz]
        nowe = self._nastepne_id(nowa_tabela)
        self._rezerwacje[klucz] = nowe
        return nowe

    def wstaw(
        self,
        tabela: str,
        # BLOB, np. `plik_oczekujacy.bajty`, zapisuje się jako bajty, więc zwykły SqlWartosc go nie obejmuje.
        wiersz: Mapping[str, SqlWartosc | bytes],
        *,
        zrodla: tuple[Pochodzenie, ...],
        id: int | None = None,
        zatwierdzono: str | None = None,
    ) -> int:
        _nazwa(tabela)
        if not zrodla:
            raise ValueError(f"Wiersz {tabela} bez pochodzenia.")
        if "zatwierdzono" in wiersz:
            raise ValueError("Zatwierdzenie podaje się argumentem `zatwierdzono`, nie w wierszu.")
        klucze = [_klucz(z, tabela) for z in zrodla]
        zestaw = frozenset(klucze)
        if zestaw in self._zestawy:
            # Ten sam zestaw pochodzeń drugi raz to zdublowany wiersz. Podział okna dokłada zmianę, więc zestaw inny.
            raise ValueError(f"Kilka nowych wierszy tabeli {tabela} z tego samego pochodzenia.")
        zarezerwowane = {self._rezerwacje[klucz] for klucz in klucze if klucz in self._rezerwacje}
        if len(zarezerwowane) > 1:
            raise ValueError(f"Pochodzenia wiersza {tabela} mają różne rezerwacje.")
        if zarezerwowane:
            nowe = zarezerwowane.pop()
            if id is not None and id != nowe:
                raise ValueError(f"Numer {id} w {tabela} różni się od rezerwacji {nowe}.")
        elif id is not None:
            if any(nr == id for (_, _, t), nr in self._rezerwacje.items() if t == tabela):
                raise ValueError(f"Numer {id} w {tabela} jest zarezerwowany dla innego wiersza.")
            nowe = id
        else:
            nowe = self._nastepne_id(tabela)

        kolumny = list(wiersz.keys())
        wartosci: list[SqlWartosc | bytes] = [wiersz[kolumna] for kolumna in kolumny]
        for kolumna in kolumny:
            _nazwa(kolumna)
        kolumny.append("id")
        wartosci.append(nowe)
        if "utworzono" not in wiersz and "utworzono" in self._kolumny_tabeli(tabela):
            # Wiersz bez czasu z starej bazy dostaje chwilę przeniesienia, żeby kolumna NOT NULL była wypełniona.
            # Tabela bez kolumny `utworzono` nie dostaje jej, bo INSERT by się nie udał.
            kolumny.append("utworzono")
            wartosci.append(chwila_utc(self._zegar.teraz()))
        if zatwierdzono is not None:
            kolumny.append("zatwierdzono")
            wartosci.append(zatwierdzono)
        znaki = ", ".join("?" for _ in kolumny)
        self._conn.execute(f"INSERT INTO {tabela} ({', '.join(kolumny)}) VALUES ({znaki})", wartosci)
        self._zestawy.add(zestaw)
        for z in zrodla:
            self._conn.execute(
                "INSERT INTO przeniesienie_id (stara_tabela, stare_id, nowa_tabela, nowe_id) VALUES (?, ?, ?, ?)",
                (z.stara_tabela, z.stare_id, tabela, nowe),
            )
            klucz = _klucz(z, tabela)
            if klucz in self._wstawione:
                self._wiele_wierszy.add(klucz)
            else:
                self._wstawione[klucz] = nowe
        return nowe

    def nowe_id(self, z: Pochodzenie, nowa_tabela: str) -> int | None:
        """Numer nowego wiersza tego pochodzenia albo `None`, gdy wiersz pominięto."""
        _nazwa(nowa_tabela)
        klucz = _klucz(z, nowa_tabela)
        if klucz in self._wiele_wierszy:
            # Wskazanie ma jeden wiersz. Kilka wierszy po podziale to błąd programu, a nie brak wiersza.
            raise ValueError(f"Pochodzenie {z.stara_tabela}:{z.stare_id} ma kilka nowych wierszy tabeli {nowa_tabela}.")
        if klucz in self._wstawione:
            return self._wstawione[klucz]
        if klucz in self._rezerwacje:
            # Numer zarezerwowano, ale wiersza nie ma: wskazanie wisi w powietrzu.
            self._odmowy.append(
                OdmowaPrzeniesienia(
                    kod="przeniesienie.wiszace_wskazanie",
                    zrodla=(z,),
                    opis=f"Wskazanie na wiersz tabeli {nowa_tabela} nie ma wiersza w nowej bazie.",
                    co_dalej="Sprawdź, czy przenoszenie tej tabeli dodało wiersz, na który wskazuje pole.",
                )
            )
        return None

    def sprawa(self, kod: str, zrodla: tuple[Pochodzenie, ...], opis: str, wybory: tuple[str, ...]) -> str | None:
        sprawa = id_sprawy(kod, zrodla)
        wybor = self._wybory.get(sprawa)
        if wybor is not None and wybor in wybory:
            self._zamknij(sprawa)
            return wybor
        self._otworz(SprawaPrzeniesienia(sprawa, kod, opis, RodzajOdpowiedzi.WYBOR, wybory))
        return None

    def data(self, kod: str, zrodla: tuple[Pochodzenie, ...], opis: str) -> date | None:
        sprawa = id_sprawy(kod, zrodla)
        wybor = self._wybory.get(sprawa)
        if wybor is not None and _DATA.fullmatch(wybor):
            dzien: date | None
            try:
                dzien = date.fromisoformat(wybor)
            except ValueError:
                dzien = None
            if dzien is not None:
                self._zamknij(sprawa)
                return dzien
        self._otworz(SprawaPrzeniesienia(sprawa, kod, opis, RodzajOdpowiedzi.DATA, ()))
        return None

    def kwota(self, kod: str, zrodla: tuple[Pochodzenie, ...], opis: str) -> Decimal | None:
        sprawa = id_sprawy(kod, zrodla)
        wybor = self._wybory.get(sprawa)
        if wybor is not None and _KWOTA.fullmatch(wybor):
            self._zamknij(sprawa)
            return Decimal(wybor)
        self._otworz(SprawaPrzeniesienia(sprawa, kod, opis, RodzajOdpowiedzi.KWOTA, ()))
        return None

    def przyjmij_roznice(self, z: Pochodzenie, kolumna: str, sprawa: str) -> None:
        # Inną wartość przyjmuje się tylko na wybór użytkownika, a nie na własną decyzję programu.
        if sprawa not in self._odpowiedziane:
            raise ValueError(f"Przyjęcie różnicy w {kolumna} bez wyboru użytkownika.")
        self._przyjete.append(PrzyjetaRoznica(z, kolumna, sprawa))

    def odmowa(self, kod: str, zrodla: tuple[Pochodzenie, ...], opis: str, co_dalej: str) -> None:
        self._odmowy.append(OdmowaPrzeniesienia(kod, zrodla, opis, co_dalej))

    def osoby_o_nazwie(self, nazwa: str) -> tuple[int, ...]:
        """Numery osób w nowej bazie o imieniu i nazwisku `nazwa`. Wspólnik starej bazy wiąże się przez nie z osobą."""
        wiersze = self._conn.execute(
            "SELECT id FROM osoba WHERE imie || ' ' || nazwisko = ? ORDER BY id", (nazwa,)
        ).fetchall()
        return tuple(int(wiersz[0]) for wiersz in wiersze)

    def liczba_odmow(self) -> int:
        # Moduł, który chce wiedzieć, czy jego wiersz już odmówił, porównuje liczbę przed i po.
        return len(self._odmowy)

    def wiersz_po_wartosci(self, tabela: str, kolumna: str, wartosc: SqlWartosc) -> int | None:
        """Numer wiersza z tą wartością w kolumnie albo `None`. Dwa wiersze to błąd: kolumna ma być klucz unikalny.

        UNIQUE odrzuciłby duplikat dopiero przy wstawianiu, więc loader sprawdza go tu i daje odmowę."""
        _nazwa(tabela)
        _nazwa(kolumna)
        wiersze = self._conn.execute(f"SELECT id FROM {tabela} WHERE {kolumna} = ? LIMIT 2", (wartosc,)).fetchall()
        if len(wiersze) > 1:
            raise ValueError(f"Kolumna {tabela}.{kolumna} ma dwa wiersze o tej samej wartości.")
        return None if not wiersze else int(wiersze[0][0])

    def ostrzezenie(self, kod: str, tabela: str, liczba: int, opis: str, suma_gr: int | None = None) -> None:
        self._ostrzezenia.append(OstrzezeniePrzeniesienia(kod, tabela, liczba, suma_gr, opis))

    def wskazanie_dziennika(self, dziennik_id: int, stara_tabela: str, stare_id: str) -> None:
        """Zapisuje pierwotne wskazanie wpisu dziennika, którego nowa tabela nie niesie.

        Wpis zapisany z `tabela` = `stara:<encja>` nie ma wiersza, więc tylko tu zostaje, na co wskazywał."""
        self._conn.execute(
            "INSERT INTO przeniesienie_dziennik (dziennik_id, stara_tabela, stare_id) VALUES (?, ?, ?)",
            (dziennik_id, stara_tabela, stare_id),
        )

    def sprawdz_rezerwacje(self) -> None:
        """Każdy zarezerwowany numer musi mieć wiersz, bo inaczej wskazanie wisi w powietrzu."""
        bez_wiersza = [klucz for klucz in self._rezerwacje if klucz not in self._wstawione]
        if bez_wiersza:
            opis = ", ".join(f"{tabela}/{stara}:{stare_id}" for stara, stare_id, tabela in bez_wiersza)
            raise ValueError(f"Rezerwacja bez wiersza: {opis}.")

    def _otworz(self, sprawa: SprawaPrzeniesienia) -> None:
        # Ta sama sprawa może pytać wielokrotnie w jednym ładowaniu, a raport pokazuje ją raz.
        self._zapytane.add(sprawa.sprawa)
        self._otwarte.setdefault(sprawa.sprawa, sprawa)

    def _zamknij(self, sprawa: str) -> None:
        self._zapytane.add(sprawa)
        self._otwarte.pop(sprawa, None)
        self._odpowiedziane.add(sprawa)

    def _kolumny_tabeli(self, tabela: str) -> frozenset[str]:
        if tabela not in self._kolumny:
            self._kolumny[tabela] = frozenset(r[1] for r in self._conn.execute(f"PRAGMA table_info({tabela})"))
        return self._kolumny[tabela]

    def _nastepne_id(self, tabela: str) -> int:
        # Licznik AUTOINCREMENT nie cofa się po skasowaniu, a zarezerwowany numer nie jest jeszcze w tabeli.
        wiersz = self._conn.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (tabela,)).fetchone()
        licznik = int(wiersz[0]) if wiersz is not None else 0
        najwyzszy = int(self._conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {tabela}").fetchone()[0])
        zarezerwowane = [nr for (_, _, t), nr in self._rezerwacje.items() if t == tabela]
        return max([licznik, najwyzszy, *zarezerwowane]) + 1


def _klucz(z: Pochodzenie, tabela: str) -> tuple[str, str, str]:
    return (z.stara_tabela, z.stare_id, tabela)


def _nazwa(nazwa: str) -> None:
    # Nazwy tabel i kolumn trafiają do SQL wprost, więc przyjmujemy tylko zwykłe identyfikatory.
    if not _NAZWA.fullmatch(nazwa):
        raise ValueError(f"Niedozwolona nazwa w SQL: {nazwa!r}.")


def id_sprawy(kod: str, zrodla: tuple[Pochodzenie, ...]) -> str:
    # Skrót liczy się z pochodzenia wierszy, więc zmiana zestawu wierszy unieważnia dawny wybór.
    wiersze = sorted((z.stara_tabela, z.stare_id) for z in zrodla)
    tekst = json.dumps(wiersze, ensure_ascii=False, separators=(",", ":"))
    return f"{kod}:{hashlib.sha256(tekst.encode('utf-8')).hexdigest()[:16]}"
