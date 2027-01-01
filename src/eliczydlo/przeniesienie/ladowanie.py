"""Ładowanie starej kopii do nowej bazy w fazach, potem złożenia z wysyłek i kontrola numerów.

Moduły dają `LADOWANIE` z funkcjami, które zapisują przez `Cel`. Ten plik zna tylko kolejność faz,
składanie złożeń z wysyłek i zasadę, że zarezerwowany numer musi mieć wiersz. Tabel modułów nie zna.
"""

from __future__ import annotations

import importlib
import re
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Protocol, cast

from eliczydlo.przeniesienie.cel import (
    Cel,
    OdmowaPrzeniesienia,
    OstrzezeniePrzeniesienia,
    Pochodzenie,
    PrzyjetaRoznica,
    SprawaPrzeniesienia,
    WyborSprawy,
    id_sprawy,
)
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.zegar import Zegar

# Okres wysyłki w starej bazie, np. `2026-09`. Inny kształt oznacza, że mapowanie wskazuje zły wiersz.
_OKRES = re.compile(r"[0-9]{4}-[0-9]{2}")


class Faza(Enum):
    KARTOTEKI = "KARTOTEKI"
    ZAPISY = "ZAPISY"
    DECYZJE_I_OBLICZENIA = "DECYZJE_I_OBLICZENIA"
    STANY = "STANY"
    ZAMKNIECIA = "ZAMKNIECIA"
    # Dokumenty wskazują wiersze wszystkich modułów, więc idą po nich. Wpisy dziennika wskazują dokumenty, więc idą po dokumentach.
    DOKUMENTY = "DOKUMENTY"
    ROZSTRZYGNIECIA = "ROZSTRZYGNIECIA"
    DZIENNIK = "DZIENNIK"
    # Plik oczekujący wskazuje wpis dziennika, więc idzie po nim.
    PLIKI_OCZEKUJACE = "PLIKI_OCZEKUJACE"


@dataclass(frozen=True, slots=True)
class Ladowanie:
    faza: Faza
    funkcja: Callable[[Zrodlo, Cel], None]


class _Modul(Protocol):
    LADOWANIE: tuple[Ladowanie, ...]


@dataclass(frozen=True, slots=True)
class WynikLadowania:
    sprawy: tuple[SprawaPrzeniesienia, ...]
    odmowy: tuple[OdmowaPrzeniesienia, ...]
    przyjete: tuple[PrzyjetaRoznica, ...]
    ostrzezenia: tuple[OstrzezeniePrzeniesienia, ...]
    # Odpowiedzi z `firma.toml`, o które nikt w tym ładowaniu nie zapytał
    nieuzyte_wybory: tuple[str, ...]


# Stara baza nie zapisała powodu korekty, więc nowy wiersz dostaje tekst zamiast pustego powodu.
_BRAK_POWODU = "przeniesione, powodu nie zapisano"
# Status `stornowany` bez storna. Jedyny wybór zostawia zapis tak, jak był w starej bazie.
_STORNO_BRAK = "storno_brak"
_PRZENIES_JAK_JEST = "przenies_jak_jest"
_OPIS_STORNO_BRAK = "Zapis jest stornowany w starej bazie, a jego storno nie ma wiersza w przenoszonej kopii."


class RodzajKorekty(Enum):
    STORNO = "storno"
    POPRAWKA = "poprawka"


@dataclass(frozen=True, slots=True)
class ZapisStary:
    """Wiersz starej tabeli zapisu. `wiersz` niesie kolumny nowego wiersza bez kwoty, rodzaju i korekty."""

    z: Pochodzenie
    kwota_gr: int
    wiersz: Mapping[str, SqlWartosc]
    # Powód korekty z kopii; `None`, gdy stara baza go nie zapisała.
    powod: str | None = None


def rozpoznaj_korekte(pierwotna_gr: int, korekta_gr: int) -> RodzajKorekty:
    """Storno znosi zapis do zera. Każda inna kwota to poprawka, a jej różnica trafia do wpisu."""
    if korekta_gr == -pierwotna_gr:
        return RodzajKorekty.STORNO
    return RodzajKorekty.POPRAWKA


def przenies_zapis(
    cel: Cel,
    tabela: str,
    zapis: ZapisStary,
    korekta: ZapisStary | None = None,
    *,
    stornowany: bool = False,
) -> int | None:
    """Przenosi zapis razem z jego storno albo poprawką i zwraca numer nowego zapisu.

    Jedyne miejsce, które rozpoznaje zapis, storno i poprawkę. `stornowany` to stary status bez storna:
    wtedy zapis idzie tylko po wyborze `przenies_jak_jest`, a bez wyboru zwraca `None` i nic nie zapisuje."""
    if korekta is None and stornowany:
        sprawa = cel.sprawa(_STORNO_BRAK, (zapis.z,), _OPIS_STORNO_BRAK, (_PRZENIES_JAK_JEST,))
        if sprawa is None:
            return None
        # Stara baza ma status bez storna, więc różnicę w statusie przyjmuje się świadomie, a nie po cichu.
        cel.przyjmij_roznice(zapis.z, "status", id_sprawy(_STORNO_BRAK, (zapis.z,)))
    nowe_id = cel.wstaw(
        tabela,
        {**zapis.wiersz, "kwota_gr": zapis.kwota_gr, "rodzaj_zapisu": "pierwotny"},
        zrodla=(zapis.z,),
    )
    if korekta is None:
        return nowe_id
    if rozpoznaj_korekte(zapis.kwota_gr, korekta.kwota_gr) is RodzajKorekty.STORNO:
        rodzaj, powod = "storno", korekta.powod or _BRAK_POWODU
    else:
        # Powód z kopii zostaje, a tekst o różnicy dostaje tylko poprawka bez powodu.
        rodzaj = "poprawka"
        powod = korekta.powod or f"różnica {zapis.kwota_gr + korekta.kwota_gr} gr"
    cel.wstaw(
        tabela,
        {
            **korekta.wiersz,
            "kwota_gr": korekta.kwota_gr,
            "rodzaj_zapisu": rodzaj,
            "koryguje_id": nowe_id,
            "powod_korekty": powod,
        },
        zrodla=(korekta.z,),
    )
    return nowe_id


def zaladuj(
    z: Zrodlo,
    conn: sqlite3.Connection,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
) -> WynikLadowania:
    """Przenosi moduły fazami, potem składa złożenia z wysyłek i sprawdza rezerwacje.

    Transakcji nie otwiera: robi to wywołujący, żeby cała kopia była jednym zapisem."""
    cel = Cel(conn, wybory, zegar)
    ladowania = tuple(lad for nazwa in moduly for lad in _modul(nazwa).LADOWANIE)
    for faza in Faza:
        for lad in ladowania:
            if lad.faza is faza:
                lad.funkcja(z, cel)
    _zlozenia_z_wysylek(z, conn, cel)
    _wiszace_klucze(conn, cel)
    cel.sprawdz_rezerwacje()
    _ostrzezenie_zus(conn, cel)
    return WynikLadowania(
        sprawy=cel.sprawy,
        odmowy=cel.odmowy,
        przyjete=cel.przyjete,
        ostrzezenia=cel.ostrzezenia,
        nieuzyte_wybory=cel.nieuzyte_wybory,
    )


_KOD_ZUS_BEZ_PODZIALU = "przeniesienie.zus_bez_podzialu"


def _ostrzezenie_zus(conn: sqlite3.Connection, cel: Cel) -> None:
    # Wpłaty ZUS bez podziału na rodzaje są w nowej bazie, więc liczymy je po załadowaniu, a nie z wierszy starej bazy.
    liczba, suma_gr = conn.execute(
        "SELECT COUNT(*), SUM(kwota_gr) FROM wplata WHERE rodzaj = 'zus_bez_podzialu'"
    ).fetchone()
    if liczba == 0:
        return
    kwota = Decimal(suma_gr).scaleb(-2)
    cel.ostrzezenie(
        kod=_KOD_ZUS_BEZ_PODZIALU,
        tabela="wplata",
        liczba=liczba,
        suma_gr=suma_gr,
        opis=f"Wpłaty ZUS bez podziału na rodzaje: {liczba}, suma {kwota:.2f} zł.",
    )


def _wiszace_klucze(conn: sqlite3.Connection, cel: Cel) -> None:
    # Klucze obce są wyłączone na czas ładowania, bo dokument ładuje się po wierszach, które na niego wskazują.
    # Naruszenie po załadowaniu to odmowa wiersza, a nie wyjątek bazy, żeby raport pokazał wszystkie naraz.
    for tabela, rowid, _rodzic, fkid in conn.execute("PRAGMA foreign_key_check").fetchall():
        kolumna, rodzic = _klucz_obcy(conn, tabela, fkid)
        wartosc = conn.execute(f'SELECT "{kolumna}" FROM "{tabela}" WHERE rowid = ?', (rowid,)).fetchone()[0]
        zrodla = _pochodzenia_wiersza(conn, tabela, rowid)
        wiersze = ", ".join(f"{z.stara_tabela} nr {z.stare_id}" for z in zrodla)
        cel.odmowa(
            "przeniesienie.wiszace_wskazanie",
            zrodla,
            f"Wiersz {wiersze} wskazuje na {rodzic} nr {wartosc}, którego nie ma w nowej bazie.",
            "Sprawdź, czy wskazany wiersz został przeniesiony. Bez niego przeniesienie się nie ukończy.",
        )


def _klucz_obcy(conn: sqlite3.Connection, tabela: str, fkid: int) -> tuple[str, str]:
    for wiersz in conn.execute(f'PRAGMA foreign_key_list("{tabela}")').fetchall():
        if wiersz[0] == fkid:
            return str(wiersz[3]), str(wiersz[2])
    raise ValueError(f"tabela {tabela} nie ma klucza obcego {fkid}")


def _pochodzenia_wiersza(conn: sqlite3.Connection, tabela: str, rowid: int) -> tuple[Pochodzenie, ...]:
    wiersze = conn.execute(
        "SELECT stara_tabela, stare_id FROM przeniesienie_id WHERE nowa_tabela = ? AND nowe_id = ? "
        "ORDER BY stara_tabela, stare_id",
        (tabela, rowid),
    ).fetchall()
    if not wiersze:
        return (Pochodzenie(stara_tabela=tabela, stare_id=str(rowid)),)
    return tuple(Pochodzenie(stara_tabela=str(s), stare_id=str(i)) for s, i in wiersze)


def _modul(nazwa: str) -> _Modul:
    return cast(_Modul, importlib.import_module(f"eliczydlo.przeniesienie.moduly.{nazwa}"))


def _zlozenia_z_wysylek(z: Zrodlo, conn: sqlite3.Connection, cel: Cel) -> None:
    # Złożenie to skutek przyjętej wysyłki JPK w środowisku produkcyjnym. Test i odrzucone próby go nie dają.
    wysylki = conn.execute(
        "SELECT id, deklaracja_id, numer_referencyjny, zakonczono FROM wysylka "
        "WHERE kanal = 'JPK' AND srodowisko = 'prod' AND wynik = 'przyjete' "
        "AND id IN (SELECT nowe_id FROM przeniesienie_id WHERE nowa_tabela = 'wysylka') ORDER BY id"
    ).fetchall()
    tabele = [
        r[0] for r in conn.execute("SELECT DISTINCT stara_tabela FROM przeniesienie_id WHERE nowa_tabela = 'wysylka'")
    ]
    # Okresy czytamy ze starych wierszy, bo nowa wysyłka nie ma okresu.
    okresy: dict[str, dict[str, object]] = {
        tabela: {str(wiersz["id"]): wiersz["okres"] for wiersz in z.wiersze(tabela)} for tabela in tabele
    }
    for wysylka_id, deklaracja_id, numer, zakonczono in wysylki:
        if numer and conn.execute("SELECT 1 FROM zlozenie WHERE identyfikator = ?", (numer,)).fetchone():
            # Stare złożenie z tym samym numerem już jest, więc drugi wiersz byłby duplikatem.
            continue
        zrodla = _zrodla_wysylki(conn, wysylka_id)
        rodzaje = {rodzaj_jpk(zrodlo.stara_tabela) for zrodlo in zrodla}
        if len(rodzaje) != 1:
            raise ValueError(f"Wysyłka {wysylka_id} ma próby różnych rodzajów JPK: {sorted(rodzaje)}.")
        okres = _okres(okresy, zrodla)
        cel.wstaw(
            "zlozenie",
            {
                "kanal": "urzad",
                "rodzaj": rodzaje.pop(),
                "okres": okres,
                "identyfikator": numer,
                "zlozono": zakonczono,
                "status": "przyjete",
                "zrodlo": "program",
                "deklaracja_id": deklaracja_id,
            },
            zrodla=zrodla,
        )


# Tabele, z których wysyłka JPK może powstać, i rodzaj JPK, który każda niesie. Nowa tabela spoza tej mapy to błąd.
_RODZAJE_JPK: dict[str, str] = {
    "jpk_v7k_wysylka": "JPK_V7K",
    "proba_wysylki_jpk_v7k": "JPK_V7K",
    "jpk_v7m_wysylka": "JPK_V7M",
    "proba_wysylki_jpk": "JPK_V7M",
}


def rodzaj_jpk(stara_tabela: str) -> str:
    """Rodzaj JPK wysyłki, która przyszła z tej starej tabeli. Tabela bez wpisu to błąd, a nie domyślny rodzaj."""
    rodzaj = _RODZAJE_JPK.get(stara_tabela)
    if rodzaj is None:
        raise ValueError(f"Tabela {stara_tabela} nie ma rodzaju JPK, a wysyłka JPK z niej powstała.")
    return rodzaj


def _zrodla_wysylki(conn: sqlite3.Connection, wysylka_id: int) -> tuple[Pochodzenie, ...]:
    wiersze = conn.execute(
        "SELECT stara_tabela, stare_id FROM przeniesienie_id "
        "WHERE nowa_tabela = 'wysylka' AND nowe_id = ? ORDER BY stara_tabela, stare_id",
        (wysylka_id,),
    ).fetchall()
    return tuple(Pochodzenie(stara_tabela=str(s), stare_id=str(i)) for s, i in wiersze)


def _okres(okresy: dict[str, dict[str, object]], zrodla: tuple[Pochodzenie, ...]) -> str:
    wartosci = {okresy[z.stara_tabela][z.stare_id] for z in zrodla}
    if len(wartosci) != 1:
        raise ValueError(f"Próby wysyłki mają różne okresy: {sorted(map(str, wartosci))}.")
    (okres,) = wartosci
    if not isinstance(okres, str) or not _OKRES.fullmatch(okres):
        raise ValueError(f"Okres wysyłki {okres!r} nie ma kształtu RRRR-MM.")
    return okres
