"""Opis losu kolumn starej bazy: wczytanie `opisy/<modul>.toml` i kontrola, że każda stara kolumna ma los.

Opis mówi, gdzie trafia każda stara kolumna i jak ją odtworzyć z nowych tabel. Odtworzenie zwraca
wiersze w kształcie starej tabeli, więc dowód porównuje je z wierszami z kopii komórka po komórce.
"""

from __future__ import annotations

import base64
import re
import sqlite3
import tomllib
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from eliczydlo.przeniesienie import gotowosc
from eliczydlo.przeniesienie.kwoty import na_gr
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA


class TypKolumny(StrEnum):
    KWOTA = "KWOTA"
    KWOTA_GR = "KWOTA_GR"
    KWOTA_WAL = "KWOTA_WAL"
    LICZBA = "LICZBA"
    CHWILA = "CHWILA"
    CALKOWITA = "CALKOWITA"
    DATA = "DATA"
    TEKST = "TEKST"
    BLOB = "BLOB"
    TEKST_PUSTY_TO_NULL = "TEKST_PUSTY_TO_NULL"
    KLUCZ_NIEGOTOWY = "KLUCZ_NIEGOTOWY"
    ENTITY_ID = "ENTITY_ID"


# Każda kwota stoi w co najmniej jednej kontroli, bo bez niej zmiana o grosz przeszłaby niezauważona.
_KWOTOWE = frozenset((TypKolumny.KWOTA, TypKolumny.KWOTA_GR, TypKolumny.KWOTA_WAL))

# Przeniesienie tabeli o kilku źródłach musi wiązać wiersze przez mapę id, inaczej odtworzenie zgadnie, czyje są wiersze.
_MAPA_ID = "przeniesienie_id"

_POLA_PLIKU = frozenset(("tabela", "kontrola", "blokada_cofniecia"))
_POLA_TABELI = frozenset(("stara", "nowe", "klucz", "odtworzenie", "kolumny", "chwile", "nieodtworzone"))
_POLA_KONTROLI = frozenset(("nazwa", "kolumny", "stary", "nowy"))
_POLA_BLOKADY = frozenset(("tabela", "warunek", "opis"))

# Nazwa tabeli blokady trafia do SQL wprost, więc przyjmujemy tylko zwykły identyfikator. Wzorzec leży tu, bo
# `blokady` importuje ten moduł, a nie odwrotnie.
NAZWA_TABELI_BLOKADY = re.compile(r"[a-z][a-z0-9_]*")


@dataclass(frozen=True, slots=True)
class OpisTabeli:
    stara: str
    nowe: tuple[str, ...]
    klucz: tuple[str, ...]
    odtworzenie: str
    kolumny: Mapping[str, TypKolumny]
    # Kod migracji, która zapisała czas UTC bez strefy; bez wpisu czas bez strefy jest odmową.
    chwile: Mapping[str, str]
    # Kolumny, których odtworzenie nie zwraca, z powodem przy każdej. Brak takiego wpisu przy kolumnie to błąd dowodu.
    nieodtworzone: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Kontrola:
    nazwa: str
    kolumny: tuple[str, ...]
    stary: str
    nowy: str


@dataclass(frozen=True, slots=True)
class BlokadaCofniecia:
    tabela: str
    warunek: str
    opis: str


@dataclass(frozen=True, slots=True)
class OpisModulu:
    tabele: tuple[OpisTabeli, ...]
    kontrole: tuple[Kontrola, ...]
    blokady_cofniecia: tuple[BlokadaCofniecia, ...]


def wczytaj(plik: Path) -> OpisModulu:
    """Czyta opis z pliku TOML. Błąd w pliku to błąd programu, więc zgłasza wyjątek, a nie odmowę dla użytkownika."""
    with plik.open("rb") as wejscie:
        dane: dict[str, object] = tomllib.load(wejscie)
    nazwa = plik.name
    _bez_nadmiaru(dane, _POLA_PLIKU, nazwa)
    return OpisModulu(
        tabele=tuple(
            _tabela(pozycja, f"{nazwa}, tabela {i}")
            for i, pozycja in enumerate(_tablice(dane, "tabela", nazwa))
        ),
        kontrole=tuple(
            _kontrola(pozycja, f"{nazwa}, kontrola {i}")
            for i, pozycja in enumerate(_tablice(dane, "kontrola", nazwa))
        ),
        blokady_cofniecia=tuple(
            _blokada(pozycja, f"{nazwa}, blokada {i}")
            for i, pozycja in enumerate(_tablice(dane, "blokada_cofniecia", nazwa))
        ),
    )


def wczytaj_gotowe(katalog: Path, moduly: tuple[str, ...]) -> tuple[OpisModulu, ...]:
    """Opisy gotowych modułów z `katalog`. Moduł ze starą historią bez opisu daje odmowę, a nie wyjątek systemu plików.

    Moduł bez tabel w starym programie nie ma czego opisywać, więc jego brak opisu jest w porządku.
    """
    opisy: list[OpisModulu] = []
    for modul in moduly:
        plik = katalog / f"{modul}.toml"
        if plik.is_file():
            opisy.append(wczytaj(plik))
        elif gotowosc.ma_stara_historie(modul):
            raise Odmowa(
                kod="przeniesienie.opis_brak",
                komunikat=f"Moduł {modul} jest gotowy, ma tabele w starym programie, a nie ma opisu przeniesienia.",
                co_dalej="Dopisz opis modułu w przeniesienie/opisy, zanim przeniesiesz firmę.",
            )
    return tuple(opisy)


def sprawdz_kompletnosc(
    opisy: tuple[OpisModulu, ...],
    schemat: Mapping[str, Mapping[str, str]],
    los_tabel: Mapping[str, tuple[str, ...]],
) -> tuple[str, ...]:
    """Zwraca jeden napis na każdy brak. Pusty wynik znaczy, że każda stara kolumna ma los.

    `schemat` to stara tabela i jej kolumny z typami, `los_tabel` to stara tabela i nowe tabele z pliku losów.
    """
    braki: list[str] = []
    tabele: dict[str, OpisTabeli] = {}
    kontrolowane: set[str] = set()
    for modul in opisy:
        for tabela in modul.tabele:
            if tabela.stara in tabele:
                braki.append(_brak("niezgodne", f"tabela {tabela.stara} jest opisana w dwóch miejscach"))
            else:
                tabele[tabela.stara] = tabela
        for kontrola in modul.kontrole:
            kontrolowane.update(kontrola.kolumny)
    # Liczba starych tabel wpadających do nowej tabeli, bo tylko wtedy odtworzenie musi wiązać przez mapę id.
    zrodla = Counter(nowa for nowe in los_tabel.values() for nowa in nowe)

    for stara, kolumny_starej in schemat.items():
        if _pomijana(stara):
            continue
        if stara not in los_tabel:
            braki.append(_brak("kolumna_bez_losu", f"tabela {stara} nie ma wiersza w los_tabel.tsv"))
            continue
        opis = tabele.get(stara)
        if opis is None:
            braki.extend(_brak("kolumna_bez_losu", f"{stara}.{kolumna}") for kolumna in kolumny_starej)
            continue
        braki.extend(
            _brak("kolumna_bez_losu", f"{stara}.{kolumna}") for kolumna in kolumny_starej if kolumna not in opis.kolumny
        )

    for stara, tabela in tabele.items():
        kolumny_pliku = schemat.get(stara)
        if kolumny_pliku is None:
            braki.append(_brak("stary_schemat", f"tabela {stara} nie ma w starym pliku"))
            continue
        braki.extend(
            _brak("stary_schemat", f"{stara}.{kolumna} nie ma w starym pliku")
            for kolumna in tabela.kolumny
            if kolumna not in kolumny_pliku
        )
        # Brak wiersza w los_tabel.tsv zgłasza pętla po schemacie, więc tu go nie powtarzam.
        if stara not in los_tabel:
            continue
        if frozenset(tabela.nowe) != frozenset(los_tabel[stara]):
            braki.append(
                _brak(
                    "niezgodne",
                    f"{stara}: opis mówi {', '.join(tabela.nowe)}, a los_tabel.tsv {', '.join(los_tabel[stara])}",
                )
            )
        for kolumna, typ in tabela.kolumny.items():
            if typ in _KWOTOWE and f"{stara}.{kolumna}" not in kontrolowane:
                braki.append(_brak("kolumna_bez_losu", f"{stara}.{kolumna} ({typ}) nie stoi w żadnej kontroli"))
        if any(zrodla[nowa] > 1 for nowa in tabela.nowe) and _MAPA_ID not in tabela.odtworzenie:
            braki.append(_brak("niezgodne", f"{stara}: odtworzenie z kilku źródeł bez {_MAPA_ID}"))
    return tuple(braki)


def zarejestruj(conn: sqlite3.Connection) -> None:
    """Rejestruje `grosze`, `kwota_tekst`, `chwila_stara` i `skrot_base64` na połączeniu. Wołający robi to na obu bazach przed odtworzeniem."""
    conn.create_function("grosze", 1, _grosze_sql, deterministic=True)
    conn.create_function("kwota_tekst", 1, _kwota_tekst_sql, deterministic=True)
    conn.create_function("chwila_stara", 1, _chwila_stara_sql, deterministic=True)
    conn.create_function("skrot_base64", 1, _skrot_base64_sql, deterministic=True)


def _grosze_sql(kwota: str | int | float | None) -> int | None:
    # Stara baza trzyma kwoty jako napisy z kropką. Liczba z SQL idzie przez ten sam zapis, co przy ładowaniu.
    if kwota is None:
        return None
    return na_gr(str(kwota))


def _kwota_tekst_sql(grosze: int | None) -> str | None:
    # Zawsze dwa miejsca po kropce, żeby odtworzona kwota porównała się z wartością starej bazy bez zaokrągleń.
    if grosze is None:
        return None
    return format(z_groszy(grosze), "f")


def _chwila_stara_sql(chwila: str | None) -> str | None:
    # Nowa baza trzyma chwilę w UTC z `Z`, a stara zapisuje czas warszawski bez strefy. Odtworzenie wraca do zapisu starej bazy.
    if chwila is None:
        return None
    czas = datetime.fromisoformat(chwila)
    if czas.utcoffset() is None:
        raise ValueError("Chwila w nowej bazie bez strefy to błąd programu.")
    return czas.astimezone(WARSZAWA).strftime("%Y-%m-%d %H:%M:%S")


def _skrot_base64_sql(skrot_hex: str | None) -> str | None:
    # Nowa baza trzyma sumę w zapisie szesnastkowym, a stara trzymała base64. Odtworzenie wraca do zapisu starej bazy,
    # więc dowód porównuje napisy jeden do jednego. Zły zapis zgłasza błąd, bo cicha zmiana skrótu zamaskowałaby różnicę.
    if skrot_hex is None:
        return None
    return base64.b64encode(bytes.fromhex(skrot_hex)).decode("ascii")


def _brak(kod: str, opis: str) -> str:
    return f"przeniesienie.{kod}: {opis}"


def _pomijana(nazwa: str) -> bool:
    # Tabele techniczne migracji i SQLite nie mają losu, są wpisane z nazwy.
    return nazwa == "schema_migrations" or nazwa.startswith("sqlite_")


def _bez_nadmiaru(dane: Mapping[str, object], dozwolone: frozenset[str], miejsce: str) -> None:
    # Literówka w kluczu zgubiłaby kolumnę po cichu, więc nieznany klucz to błąd.
    nadmiar = sorted(set(dane) - dozwolone)
    if nadmiar:
        raise ValueError(f"{miejsce}: nieznane pola {', '.join(nadmiar)}")


def _tablice(dane: Mapping[str, object], pole: str, miejsce: str) -> list[Mapping[str, object]]:
    wartosc = dane.get(pole, [])
    if not isinstance(wartosc, list):
        raise ValueError(f"{miejsce}: {pole} musi być listą tabel")
    wynik: list[Mapping[str, object]] = []
    for pozycja in wartosc:
        if not isinstance(pozycja, dict):
            raise ValueError(f"{miejsce}: {pole} musi być tabelą TOML")
        wynik.append(pozycja)
    return wynik


def _tabela(dane: Mapping[str, object], miejsce: str) -> OpisTabeli:
    _bez_nadmiaru(dane, _POLA_TABELI, miejsce)
    kolumny_tekst = _slownik_tekstow(dane.get("kolumny"), miejsce, "kolumny")
    kolumny: dict[str, TypKolumny] = {}
    for kolumna, typ in kolumny_tekst.items():
        try:
            kolumny[kolumna] = TypKolumny(typ)
        except ValueError:
            raise ValueError(f"{miejsce}: nieznany typ {typ} kolumny {kolumna}") from None
    nieodtworzone = _slownik_tekstow(dane.get("nieodtworzone", {}), miejsce, "nieodtworzone")
    for kolumna, powod in nieodtworzone.items():
        # Literówka w nazwie kolumny zostawiłaby kolumnę bez powodu i bez kontroli, więc to błąd opisu.
        if kolumna not in kolumny:
            raise ValueError(f"{miejsce}: nieodtworzone podaje kolumnę {kolumna}, której nie ma w kolumny")
        if not powod.strip():
            raise ValueError(f"{miejsce}: kolumna {kolumna} w nieodtworzone nie ma powodu")
    return OpisTabeli(
        stara=_tekst(dane.get("stara"), miejsce, "stara"),
        nowe=_teksty(dane.get("nowe"), miejsce, "nowe"),
        klucz=_teksty(dane.get("klucz"), miejsce, "klucz"),
        odtworzenie=_tekst(dane.get("odtworzenie"), miejsce, "odtworzenie"),
        kolumny=kolumny,
        chwile=_slownik_tekstow(dane.get("chwile", {}), miejsce, "chwile"),
        nieodtworzone=nieodtworzone,
    )


def _kontrola(dane: Mapping[str, object], miejsce: str) -> Kontrola:
    _bez_nadmiaru(dane, _POLA_KONTROLI, miejsce)
    return Kontrola(
        nazwa=_tekst(dane.get("nazwa"), miejsce, "nazwa"),
        kolumny=_teksty(dane.get("kolumny"), miejsce, "kolumny"),
        stary=_tekst(dane.get("stary"), miejsce, "stary"),
        nowy=_tekst(dane.get("nowy"), miejsce, "nowy"),
    )


def _blokada(dane: Mapping[str, object], miejsce: str) -> BlokadaCofniecia:
    _bez_nadmiaru(dane, _POLA_BLOKADY, miejsce)
    tabela = _tekst(dane.get("tabela"), miejsce, "tabela")
    # Zła nazwa wyszłaby dopiero przy cofnięciu, więc błąd opisu zgłasza się już przy wczytaniu.
    if not NAZWA_TABELI_BLOKADY.fullmatch(tabela):
        raise ValueError(f"{miejsce}: nieprawidłowa nazwa tabeli blokady {tabela!r}")
    return BlokadaCofniecia(
        tabela=tabela,
        warunek=_tekst(dane.get("warunek"), miejsce, "warunek"),
        opis=_tekst(dane.get("opis"), miejsce, "opis"),
    )


def _tekst(wartosc: object, miejsce: str, pole: str) -> str:
    if not isinstance(wartosc, str):
        raise ValueError(f"{miejsce}: pole {pole} musi być tekstem")
    return wartosc


def _teksty(wartosc: object, miejsce: str, pole: str) -> tuple[str, ...]:
    if not isinstance(wartosc, list):
        raise ValueError(f"{miejsce}: pole {pole} musi być listą tekstów")
    slowa: list[str] = []
    for pozycja in wartosc:
        if not isinstance(pozycja, str):
            raise ValueError(f"{miejsce}: pole {pole} musi być listą tekstów")
        slowa.append(pozycja)
    return tuple(slowa)


def _slownik_tekstow(wartosc: object, miejsce: str, pole: str) -> dict[str, str]:
    if not isinstance(wartosc, dict):
        raise ValueError(f"{miejsce}: pole {pole} musi być tabelą TOML")
    wynik: dict[str, str] = {}
    for klucz, tekst in wartosc.items():
        if not isinstance(tekst, str):
            raise ValueError(f"{miejsce}: wartość {klucz} w {pole} musi być tekstem")
        wynik[klucz] = tekst
    return wynik
