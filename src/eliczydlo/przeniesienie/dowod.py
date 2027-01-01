"""Dowód przeniesienia: odtworzenie komórka po komórce, sumy kontrolne i pochodzenie wierszy.

Stara i nowa baza są tylko czytane. Każda tabela z opisu daje jeden `DowodTabeli`. Jedną przyczynę
zgłasza jedna warstwa: zgubiony wiersz z wpisem w `przeniesienie_id` zgłasza odtworzenie, a wiersz
bez wpisu zgłasza pochodzenie, więc to samo zdarzenie nie liczy się dwa razy.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from eliczydlo.przeniesienie.cel import PrzyjetaRoznica
from eliczydlo.przeniesienie.chwila import na_utc
from eliczydlo.przeniesienie.opis import Kontrola, OpisModulu, OpisTabeli, TypKolumny, zarejestruj
from eliczydlo.silnik import baza

# Kwoty i liczby porównuje się jako `Decimal`, więc `500` jest równe `500.00`.
_LICZBOWE = frozenset({TypKolumny.KWOTA, TypKolumny.KWOTA_GR, TypKolumny.KWOTA_WAL, TypKolumny.LICZBA})
# Kwota musi być zgodna co do grosza, więc wybór użytkownika nie może jej przyjąć jako różnicy.
_KWOTOWE = frozenset({TypKolumny.KWOTA, TypKolumny.KWOTA_GR, TypKolumny.KWOTA_WAL})


@dataclass(frozen=True, slots=True)
class RoznicaKomorki:
    """Jedna niezgodność. `kolumna` to `*`, gdy niezgodny jest cały wiersz."""

    tabela: str
    klucz: str
    kolumna: str
    przed: str
    po: str


@dataclass(frozen=True, slots=True)
class Suma:
    """Wynik kontroli sumy po obu stronach, jako kwota z dwoma miejscami po przecinku."""

    nazwa: str
    przed: str
    po: str

    @property
    def zgodna(self) -> bool:
        return self.przed == self.po


@dataclass(frozen=True, slots=True)
class DowodTabeli:
    tabela: str
    wierszy_przed: int
    wierszy_po: int
    sumy: tuple[Suma, ...]
    roznice: tuple[RoznicaKomorki, ...]

    @property
    def zgodna(self) -> bool:
        return not self.roznice and all(s.zgodna for s in self.sumy)


def skrot_tabeli(conn: sqlite3.Connection, tabela: str) -> str:
    """SHA-256 zawartości tabeli. Wiersze są sortowane, więc kolejność odczytu skrótu nie zmienia."""
    wiersze = sorted(_json_wiersza(w) for w in conn.execute(f"SELECT * FROM {_nazwa(tabela)}"))
    skrot = hashlib.sha256()
    for wiersz in wiersze:
        skrot.update(wiersz.encode("utf-8"))
        skrot.update(b"\n")
    return skrot.hexdigest()


def dowod(
    kopia: Path,
    nowa: Path,
    opisy: tuple[OpisModulu, ...],
    *,
    przyjete: tuple[PrzyjetaRoznica, ...] = (),
) -> tuple[DowodTabeli, ...]:
    """Dowód dla każdej tabeli każdego opisu. `kopia` to stara baza, `nowa` to nowa baza.

    `przyjete` to różnice przyjęte przez `przyjmij_roznice`. Usuwają tylko własną komórkę,
    a podwojony wiersz i inne niezgodności zostają.
    """
    znane = {t.stara for opis in opisy for t in opis.tabele}
    for p in przyjete:
        if p.z.stara_tabela not in znane:
            raise ValueError(f"Przyjęta różnica w tabeli {p.z.stara_tabela}, której nie ma w opisach.")
    widziane: set[str] = set()
    wyniki: list[DowodTabeli] = []
    with closing(_polacz(kopia)) as stara, closing(_polacz(nowa)) as po:
        for opis in opisy:
            for tabela in opis.tabele:
                kontrole = tuple(k for k in opis.kontrole if tabela.stara in _tabele_kontroli(k))
                wyniki.append(
                    _dowod_tabeli(tabela, kontrole, stara, po, widziane, _przyjete_dla(tabela, przyjete))
                )
    return tuple(wyniki)


def _dowod_tabeli(
    t: OpisTabeli,
    kontrole: tuple[Kontrola, ...],
    stara: sqlite3.Connection,
    nowa: sqlite3.Connection,
    widziane: set[str],
    przyjete: frozenset[tuple[str, str]],
) -> DowodTabeli:
    if not t.klucz:
        raise ValueError(f"tabela {t.stara} nie ma klucza, a przeniesienie_id wiąże wiersze po kluczu")
    kolumny_stare = tuple(dict.fromkeys((*t.klucz, *t.kolumny)))
    _, wiersze_stare = _wiersze(stara, f"SELECT {_lista(kolumny_stare)} FROM {_nazwa(t.stara)}")
    nazwy_nowe, wiersze_nowe = _wiersze(nowa, t.odtworzenie)
    brak = [k for k in t.klucz if k not in nazwy_nowe]
    if brak:
        raise ValueError(f"odtworzenie {t.stara} nie zwraca kolumny klucza {brak[0]}")
    # Kolumna opisu bez wyniku w odtworzeniu to błąd, chyba że opis podaje jej powód. ENTITY_ID pilnuje budowa.
    bez_powodu = [
        k
        for k, typ in t.kolumny.items()
        if typ is not TypKolumny.ENTITY_ID and k not in nazwy_nowe and k not in t.nieodtworzone
    ]
    if bez_powodu:
        raise ValueError(
            f"odtworzenie {t.stara} nie zwraca kolumn {', '.join(bez_powodu)}, a opis nie podaje powodu"
        )

    mapowane = _mapowane(nowa, t.stara)
    roznice: list[RoznicaKomorki] = []
    mapa_stara = _mapa(t.stara, wiersze_stare, t.klucz, roznice)
    mapa_nowa = _mapa(t.stara, wiersze_nowe, t.klucz, roznice)

    # Kolumny z powodem w opisie, a także ENTITY_ID, gdy odtworzenie ich nie zwraca, nie są tu porównywane.
    porownywane = [k for k in t.kolumny if k in nazwy_nowe]
    for klucz, stary in mapa_stara.items():
        sid = _stare_id(klucz)
        nowy = mapa_nowa.get(klucz)
        if nowy is None:
            if sid in mapowane:
                roznice.append(RoznicaKomorki(t.stara, sid, "*", "wiersz", "brak w odtworzeniu"))
            continue
        for kolumna in porownywane:
            if (sid, kolumna) not in przyjete and _rozne(t, kolumna, stary[kolumna], nowy[kolumna]):
                roznice.append(
                    RoznicaKomorki(t.stara, sid, kolumna, _tekst(stary[kolumna]), _tekst(nowy[kolumna]))
                )

    for klucz in mapa_stara:
        sid = _stare_id(klucz)
        if sid not in mapowane:
            roznice.append(RoznicaKomorki(t.stara, sid, "*", "wiersz", "brak wpisu w przeniesienie_id"))

    # Dwa nowe wiersze z jednego starego to podwojenie, nawet gdy odtworzenie ich nie rozróżnia.
    podwojone = _podwojone(nowa, t.stara, t.nowe)
    for sid, nowa_tabela in podwojone:
        roznice.append(RoznicaKomorki(t.stara, sid, "*", "wiersz", f"podwojony w {nowa_tabela}"))

    # Każdy wpis przeniesienie_id dla tej tabeli musi wskazywać wiersz kopii. Klucze odtworzenia bywają danymi nowego
    # wiersza, więc o istnieniu starego numeru decyduje wpis, a nie klucz. Podwojony numer ma już swoją niezgodność.
    podwojone_sid = {sid for sid, _ in podwojone}
    stare_sid = {_stare_id(k) for k in mapa_stara} | _wycofane_w_dzienniku(stara, t.stara)
    sidy_odtworzenia = {_stare_id(k) for k in mapa_nowa}
    for sid in sorted(mapowane - stare_sid - podwojone_sid):
        po = "wiersz w odtworzeniu" if sid in sidy_odtworzenia else "wpis w przeniesienie_id"
        roznice.append(RoznicaKomorki(t.stara, sid, "*", "brak w starej tabeli", po))

    for nazwa in t.nowe:
        if nazwa in widziane:
            continue
        widziane.add(nazwa)
        for nowe_id in _bez_wpisu(nowa, nazwa):
            roznice.append(RoznicaKomorki(t.stara, str(nowe_id), "*", "brak przed migracją", f"wiersz w {nazwa}"))

    sumy = tuple(
        Suma(k.nazwa, _suma_tekst(_jedna(stara, k.stary)), _suma_tekst(_jedna(nowa, k.nowy))) for k in kontrole
    )
    return DowodTabeli(t.stara, len(wiersze_stare), len(wiersze_nowe), sumy, tuple(roznice))


def _przyjete_dla(t: OpisTabeli, przyjete: tuple[PrzyjetaRoznica, ...]) -> frozenset[tuple[str, str]]:
    """Komórki tej tabeli przyjęte przez użytkownika jako pary (stare id, kolumna)."""
    wynik: set[tuple[str, str]] = set()
    for p in przyjete:
        if p.z.stara_tabela != t.stara:
            continue
        typ = t.kolumny.get(p.kolumna)
        if typ is None:
            raise ValueError(f"Przyjęta różnica w nieznanej kolumnie {t.stara}.{p.kolumna}.")
        if typ in _KWOTOWE:
            raise ValueError(f"Kolumna kwotowa {t.stara}.{p.kolumna} nie może mieć przyjętej różnicy.")
        wynik.add((p.z.stare_id, p.kolumna))
    return frozenset(wynik)


def _podwojone(nowa: sqlite3.Connection, stara: str, nowe: tuple[str, ...]) -> list[tuple[str, str]]:
    """Pary (stare id, nowa tabela), z których powstało co najmniej dwa nowe wiersze tej tabeli.

    Zmiana statusu VAT dzieli okno profilu na dwa wiersze profilu VAT. Drugi z nich ma pochodzenie
    `zmiana_ustawienia`, więc nie liczy się jako podwojenie profilu.
    """
    if not nowe:
        return []
    znaki = ", ".join("?" for _ in nowe)
    sql = (
        "SELECT p.stare_id, p.nowa_tabela FROM przeniesienie_id p "
        f"WHERE p.stara_tabela = ? AND p.nowa_tabela IN ({znaki}) "
        "AND NOT EXISTS (SELECT 1 FROM przeniesienie_id z "
        "WHERE z.stara_tabela = 'zmiana_ustawienia' AND z.nowa_tabela = p.nowa_tabela AND z.nowe_id = p.nowe_id) "
        "GROUP BY p.stare_id, p.nowa_tabela HAVING COUNT(DISTINCT p.nowe_id) > 1 "
        "ORDER BY p.stare_id, p.nowa_tabela"
    )
    return [(str(r[0]), str(r[1])) for r in nowa.execute(sql, (stara, *nowe))]


def _polacz(plik: Path) -> sqlite3.Connection:
    """Otwiera bazę tylko do odczytu i rejestruje funkcje SQL, których używają odtworzenie i kontrole."""
    conn = baza.otworz(plik, tylko_odczyt=True)
    zarejestruj(conn)
    return conn


def _wiersze(conn: sqlite3.Connection, sql: str) -> tuple[tuple[str, ...], list[dict[str, object]]]:
    kursor = conn.execute(sql)
    nazwy = tuple(opis[0] for opis in kursor.description)
    return nazwy, [dict(zip(nazwy, wiersz)) for wiersz in kursor]


def _mapa(
    tabela: str,
    wiersze: Iterable[dict[str, object]],
    klucz: tuple[str, ...],
    roznice: list[RoznicaKomorki],
) -> dict[tuple[object, ...], dict[str, object]]:
    mapa: dict[tuple[object, ...], dict[str, object]] = {}
    for wiersz in wiersze:
        k = tuple(wiersz[c] for c in klucz)
        if k in mapa:
            roznice.append(RoznicaKomorki(tabela, _stare_id(k), "*", "klucz główny", "nie jest unikalny"))
        mapa[k] = wiersz
    return mapa


def _rozne(t: OpisTabeli, kolumna: str, przed: object, po: object) -> bool:
    typ = t.kolumny[kolumna]
    # Chwila ze starej bazy ma strefę dopiero po zamianie na UTC, a odtworzenie zwraca już UTC.
    if typ is TypKolumny.CHWILA and kolumna in t.chwile and przed is not None:
        przed = na_utc(str(przed), t.chwile[kolumna])
    return _do_porownania(typ, przed) != _do_porownania(typ, po)


def _do_porownania(typ: TypKolumny, wartosc: object) -> object:
    if wartosc is None or (typ is TypKolumny.TEKST_PUSTY_TO_NULL and wartosc == ""):
        return None
    if typ in _LICZBOWE:
        return Decimal(str(wartosc))
    return wartosc


def _mapowane(nowa: sqlite3.Connection, stara: str) -> set[str]:
    return {str(r[0]) for r in nowa.execute("SELECT stare_id FROM przeniesienie_id WHERE stara_tabela = ?", (stara,))}


def _wycofane_w_dzienniku(stara: sqlite3.Connection, tabela: str) -> set[str]:
    """Numery wierszy `tabela` wycofanych przez DELETE, których treść zostaje w dzienniku.

    Wpis `<tabela>.wycofaj` niesie numer wycofanego wiersza w `encja_id`. Loader przenosi takie wiersze z wpisem
    przeniesienie_id, więc ich numer ma wpis, choć wiersza nie ma w kopii tabeli.
    """
    if stara.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dziennik_zdarzen'").fetchone() is None:
        return set()
    sql = "SELECT encja_id FROM dziennik_zdarzen WHERE operacja = ? AND encja_id IS NOT NULL"
    return {str(r[0]) for r in stara.execute(sql, (f"{tabela}.wycofaj",))}


def _bez_wpisu(nowa: sqlite3.Connection, tabela: str) -> list[int]:
    # Tabela, której nowa baza nie ma (moduł jeszcze nie zbudowany), nie ma wierszy, więc nic nie zostaje bez wpisu.
    if nowa.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (tabela,)).fetchone() is None:
        return []
    sql = (
        f"SELECT id FROM {_nazwa(tabela)} "
        "WHERE id NOT IN (SELECT nowe_id FROM przeniesienie_id WHERE nowa_tabela = ?)"
    )
    return [int(r[0]) for r in nowa.execute(sql, (tabela,))]


def _jedna(conn: sqlite3.Connection, sql: str) -> object:
    wiersz = conn.execute(sql).fetchone()
    return None if wiersz is None else wiersz[0]


def _suma_tekst(wartosc: object) -> str:
    """Suma w groszach jako kwota, np. 3600000 to 36000.00. Inny wynik zostaje tekstem."""
    if isinstance(wartosc, int):
        return format(Decimal(wartosc).scaleb(-2).quantize(Decimal("0.01")), "f")
    return _tekst(wartosc)


def _tabele_kontroli(k: Kontrola) -> frozenset[str]:
    return frozenset(c.split(".", 1)[0] for c in k.kolumny)


def _stare_id(klucz: tuple[object, ...]) -> str:
    """Tekst klucza tak, jak trafia do `przeniesienie_id.stare_id`: jedna kolumna jako tekst, wiele jako lista JSON."""
    if len(klucz) == 1:
        return _tekst(klucz[0])
    return json.dumps([_tekst(v) for v in klucz], ensure_ascii=False)


def _tekst(wartosc: object) -> str:
    if wartosc is None:
        return "NULL"
    if isinstance(wartosc, bytes):
        return wartosc.hex()
    return str(wartosc)


def _json_wiersza(wiersz: Iterable[object]) -> str:
    return json.dumps([{"blob": v.hex()} if isinstance(v, bytes) else v for v in wiersz], ensure_ascii=False)


def _nazwa(nazwa: str) -> str:
    if not nazwa.isidentifier():
        raise ValueError(f"nieprawidłowa nazwa w SQL: {nazwa}")
    return f'"{nazwa}"'


def _lista(kolumny: tuple[str, ...]) -> str:
    return ", ".join(_nazwa(k) for k in kolumny)
