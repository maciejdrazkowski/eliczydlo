"""Lista przeniesień danych przy aktualizacji (`aktualizacja_sprawdz.py`, `aktualizacja_zasiej.py`).

Migracje, które usuwają kolumnę albo tabelę, nie są błędem same w sobie: dane mają nowe miejsce.
Usunięcie spoza tej listy jest czerwone. Wpis z listy jest dopuszczony tylko wtedy, gdy funkcja
sprawdzająca potwierdza, że stare wartości są w nowym miejscu (albo że migracja świadomie ich
nie przenosi, z uzasadnieniem z treści migracji). Wpis z listy bez zgodności danych też jest czerwony.

Każdy wpis ma: tabelę, usuniętą kolumnę (albo `None` przy usunięciu całej tabeli), numer migracji,
nazwę funkcji sprawdzającej i zapytanie SQL liczące wiersze źródłowe. Zapytanie działa na zasiewie
(stara wersja) i sprawdza, że zasiew nie zostawił tabeli pustej, zanim porównanie ruszy.

Funkcje sprawdzające dostają dane STAREJ bazy z `przed.json` (wiersze jako słowniki) i połączenie
z NOWĄ, zmigrowaną bazą. Zwracają listę błędów; pusta lista to zgodność.

Moduł jest tylko biblioteką standardową: działa na interpreterze obu wersji.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable

Wiersz = dict[str, Any]
Przed = dict[str, list[Wiersz]]


@dataclass(frozen=True)
class Przeniesienie:
    tabela: str
    #: Usunięta kolumna. `None` oznacza usunięcie całej tabeli.
    kolumna: str | None
    migracja: str
    #: Nazwa funkcji sprawdzającej z `FUNKCJE`. Wpisy o tej samej funkcji są sprawdzane raz.
    funkcja: str
    #: Liczba wierszy źródłowych na zasiewie (stara wersja). Zero albo mniej to błąd przygotowania.
    zrodlo_sql: str

    @property
    def nazwa(self) -> str:
        return self.tabela if self.kolumna is None else f"{self.tabela}.{self.kolumna}"


def _dekoduj(typowana: list[Any]) -> Any:
    typ, wartosc = typowana
    if typ == "n":
        return None
    if typ == "i":
        return int(wartosc)
    if typ == "f":
        return float(wartosc)
    if typ == "b":
        return bytes.fromhex(wartosc)
    return wartosc


def wiersze_przed(tabela: dict[str, Any]) -> list[Wiersz]:
    """Wiersze tabeli z `przed.json` jako słowniki z wartościami Pythona."""
    kolumny: list[str] = tabela["kolumny"]
    return [dict(zip(kolumny, (_dekoduj(v) for v in w))) for w in tabela["wiersze"]]


def _pokrywa(wiersz: Wiersz, ubezpieczony: int, miesiac: str) -> bool:
    return (
        wiersz["ubezpieczony_id"] == ubezpieczony
        and wiersz["miesiac_od"] <= miesiac
        and miesiac <= (wiersz["miesiac_do"] or "9999-12")
    )


def _bank(przed: Przed, po: sqlite3.Connection) -> list[str]:
    """0422: `wplata_id`, `wplata_utworzona`, `rodzaj_wplaty` z decyzji przechodzą do
    `bank_propozycja_wplata` (pozycja, wpłata, flaga utworzenia), a rodzaj niesie `wplata.rodzaj`."""
    bledy: list[str] = []
    oczekiwane: set[tuple[int, int, int]] = set()
    for r in przed["bank_propozycja_decyzja"]:
        if r["wplata_id"] is None:
            continue
        oczekiwane.add((r["pozycja_id"], r["wplata_id"], int(r["wplata_utworzona"])))
        rodzaj = po.execute("SELECT rodzaj FROM wplata WHERE id = ?", (r["wplata_id"],)).fetchone()
        if rodzaj is None:
            bledy.append(f"decyzja {r['id']}: wpłata {r['wplata_id']} nie istnieje po migracji")
        elif rodzaj[0] != r["rodzaj_wplaty"]:
            bledy.append(
                f"decyzja {r['id']}: rodzaj_wplaty był {r['rodzaj_wplaty']!r}, "
                f"po migracji wplata.rodzaj={rodzaj[0]!r}"
            )
    jest = {
        (int(p), int(w), int(u))
        for p, w, u in po.execute(
            "SELECT pozycja_id, wplata_id, wplata_utworzona FROM bank_propozycja_wplata"
        )
    }
    if jest != oczekiwane:
        bledy.append(
            f"bank_propozycja_wplata: oczekiwano {sorted(oczekiwane)}, jest {sorted(jest)}"
        )
    return bledy


def _ekwiwalent(przed: Przed, po: sqlite3.Connection) -> list[str]:
    """0267: `suma_wynagrodzen` świadomie NIE przechodzi do `podstawa_miesieczna`: ta kolumna ma być
    NULL, a kwota i współczynnik zostają (porównanie reszty kolumn robi porównanie tabeli). Dni przechodzą na godziny
    osobnym przeniesieniem, z własną migracją."""
    bledy: list[str] = []
    for r in przed["ekwiwalent_urlopu_listy"]:
        wiersz = po.execute(
            "SELECT podstawa_miesieczna FROM ekwiwalent_urlopu_listy WHERE id = ?", (r["id"],)
        ).fetchone()
        if wiersz is None:
            bledy.append(f"ekwiwalent {r['id']}: brak wiersza po migracji")
        elif wiersz[0] is not None:
            bledy.append(f"ekwiwalent {r['id']}: podstawa_miesieczna ma być NULL, jest {wiersz[0]}")
    return bledy


def _norma_dobowa_po(po: sqlite3.Connection, ubezpieczony: int, miesiac: str) -> int:
    """Norma z historii statusu obowiązującej od pierwszego dnia miesiąca, a bez historii z karty osoby.
    Historia bez wpisu obowiązującego w tym miesiącu to norma 8, tak jak w migracji 0523."""
    wiersz = po.execute(
        "SELECT stopien_niepelnosprawnosci FROM ubezpieczony_status_historia "
        "WHERE ubezpieczony_id = ? AND od_dnia <= ? ORDER BY od_dnia DESC LIMIT 1",
        (ubezpieczony, f"{miesiac}-01"),
    ).fetchone()
    if wiersz is None:
        ma_historie = po.execute(
            "SELECT 1 FROM ubezpieczony_status_historia WHERE ubezpieczony_id = ? LIMIT 1", (ubezpieczony,)
        ).fetchone()
        if ma_historie is not None:
            return 8
        wiersz = po.execute(
            "SELECT stopien_niepelnosprawnosci FROM ubezpieczony WHERE id = ?", (ubezpieczony,)
        ).fetchone()
    stopien = None if wiersz is None else wiersz[0]
    return 7 if stopien in ("2", "3") else 8


def _godziny_ekwiwalentu(przed: Przed, po: sqlite3.Connection) -> list[str]:
    """0523: `ekwiwalent_urlopu_listy.dni` przechodzi w `godziny` = dni × norma dobowa. Norma liczy się
    z tej samej historii statusu i karty, co w migracji. Kwota i współczynnik nie są tu sprawdzane."""
    bledy: list[str] = []
    for r in przed["ekwiwalent_urlopu_listy"]:
        wiersz = po.execute(
            "SELECT e.godziny, l.miesiac_naleznosci, u.ubezpieczony_id FROM ekwiwalent_urlopu_listy AS e "
            "JOIN lista_plac AS l ON l.id = e.lista_plac_id "
            "JOIN umowa_placowa AS u ON u.id = e.umowa_placowa_id WHERE e.id = ?",
            (r["id"],),
        ).fetchone()
        if wiersz is None:
            bledy.append(f"ekwiwalent {r['id']}: brak wiersza po migracji")
            continue
        godziny, miesiac, ubezpieczony = wiersz
        norma = _norma_dobowa_po(po, int(ubezpieczony), str(miesiac))
        if godziny != int(r["dni"]) * norma:
            bledy.append(f"ekwiwalent {r['id']}: godziny {godziny}, oczekiwano {r['dni']} × {norma}")
    return bledy


def _podstawa_etatu(przed: Przed, po: sqlite3.Connection) -> list[str]:
    """0227: `pozycja_listy_plac.podstawa_etatu` jako okno jednego miesiąca dla osoby i miesiąca listy.
    Miesiąc, który kartoteka już pokrywa, zostaje jak jest. Miesiąc z kilkoma różnymi kwotami dostaje
    zero okien (program nie zgaduje)."""
    bledy: list[str] = []
    umowy = {r["id"]: r["ubezpieczony_id"] for r in przed["umowa_placowa"]}
    listy = {r["id"]: r["miesiac_naleznosci"] for r in przed["lista_plac"]}
    kartoteka = przed.get("podstawa_etatu", [])
    dopisane: set[tuple[int, str]] = set()
    grupy: dict[tuple[int, str], set[Decimal]] = defaultdict(set)
    for p in przed["pozycja_listy_plac"]:
        if p["podstawa_etatu"] is None:
            continue
        klucz = (umowy[p["umowa_placowa_id"]], listy[p["lista_plac_id"]])
        grupy[klucz].add(Decimal(p["podstawa_etatu"]))
    for (ubezpieczony, miesiac), kwoty in sorted(grupy.items()):
        if any(_pokrywa(w, ubezpieczony, miesiac) for w in kartoteka):
            continue
        okna = po.execute(
            "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu "
            "WHERE ubezpieczony_id = ? AND ? >= miesiac_od AND ? <= COALESCE(miesiac_do, '9999-12')",
            (ubezpieczony, miesiac, miesiac),
        ).fetchall()
        if len(kwoty) == 1:
            kwota = next(iter(kwoty))
            dopisane.add((ubezpieczony, miesiac))
            if len(okna) != 1:
                bledy.append(f"osoba {ubezpieczony}, miesiąc {miesiac}: oczekiwano jednego okna, jest {len(okna)}")
                continue
            od, do, k = okna[0]
            if od != miesiac or do != miesiac:
                bledy.append(f"osoba {ubezpieczony}, miesiąc {miesiac}: okno {od}..{do}, ma być jednego miesiąca")
            if Decimal(k) != kwota:
                bledy.append(f"osoba {ubezpieczony}, miesiąc {miesiac}: kwota {k}, było {kwota}")
        elif okna:
            bledy.append(
                f"osoba {ubezpieczony}, miesiąc {miesiac}: {len(kwoty)} różnych kwot, "
                f"a migracja wpisała {len(okna)} okno/okna"
            )
    # Porównanie tabeli pomija nowe wiersze `podstawa_etatu`, więc komplet dopisanych okien sprawdza się tutaj.
    stare_id = {w["id"] for w in kartoteka}
    nowe = [
        (int(u), od)
        for i, u, od in po.execute("SELECT id, ubezpieczony_id, miesiac_od FROM podstawa_etatu ORDER BY id")
        if i not in stare_id
    ]
    if sorted(nowe) != sorted(dopisane):
        bledy.append(f"podstawa_etatu: dopisane okna {sorted(nowe)}, oczekiwano {sorted(dopisane)}")
    return bledy


def _estonski(przed: Przed, po: sqlite3.Connection) -> list[str]:
    """0254: stawka roku tylko wtedy, gdy wszystkie zawiadomienia z tego roku mają ten sam status.
    Rok z dwoma różnymi statusami nie dostaje wiersza, a program pyta o status roku."""
    bledy: list[str] = []
    statusy: dict[int, set[str]] = defaultdict(set)
    for r in przed["estonski_zawiadomienie"]:
        statusy[int(r["okres_od"][:4])].add(r["status_stawki"])
    oczekiwane = {rok: next(iter(s)) for rok, s in statusy.items() if len(s) == 1}
    jest = dict(po.execute("SELECT rok, status_stawki FROM estonski_status_roku").fetchall())
    for rok, status in sorted(oczekiwane.items()):
        if jest.get(rok) != status:
            bledy.append(f"estoński rok {rok}: oczekiwano status {status!r}, jest {jest.get(rok)!r}")
    for rok in sorted(set(jest) - set(oczekiwane)):
        bledy.append(f"estoński rok {rok}: wiersz statusu bez zgodnych zawiadomień (statusy różne albo brak)")
    return bledy


def _okres_wspolnika(przed: Przed, po: sqlite3.Connection) -> list[str]:
    """0360: tytuł składek przechodzi z okresu do `wspolnik_tytul_skladek` jako wpis od pierwszego dnia
    miesiąca rozpoczęcia okresu. Okresy bez tytułu nie dostają wpisu."""
    bledy: list[str] = []
    oczekiwane = {
        (r["id"], r["obowiazuje_od"][:7] + "-01"): r["tytul_skladek"]
        for r in przed["okres_wspolnika"]
        if r["tytul_skladek"] is not None
    }
    jest = {
        (int(o), od): t
        for o, od, t in po.execute(
            "SELECT okres_id, od_miesiaca, tytul_skladek FROM wspolnik_tytul_skladek"
        )
    }
    for klucz, tytul in sorted(oczekiwane.items()):
        if jest.get(klucz) != tytul:
            bledy.append(f"okres {klucz[0]} od {klucz[1]}: tytuł {tytul!r}, po migracji {jest.get(klucz)!r}")
    for klucz in sorted(set(jest) - set(oczekiwane)):
        bledy.append(f"wpis tytułu {klucz} bez tytułu w okresie przed migracją")
    return bledy


def _stawka(przed: Przed, po: sqlite3.Connection) -> list[str]:
    """0285: stawka krajowa z faktury przechodzi na każdą pozycję wywozu (`0 WDT`, `0 EX`) tej faktury.
    Flaga `do_potwierdzenia` = 1 na każdej: 0285 stawia ją przy kilku pozycjach wywozu, a 0341 na wszystkich
    starych wierszach, bo stawka powstała bez pytania o cenę netto albo brutto. Pozycje innych stawek nie
    dostają wpisu."""
    bledy: list[str] = []
    pozycje = przed["pozycja_faktury_sprzedazy"]
    oczekiwane: dict[int, tuple[str, int]] = {}
    for s in przed["stawka_krajowa_wywozu"]:
        wywozy = [p for p in pozycje if p["faktura_id"] == s["faktura_sprzedazy_id"]
                  and p["stawka_vat"] in ("0 WDT", "0 EX")]
        for p in wywozy:
            oczekiwane[p["id"]] = (s["stawka_vat"], 1)
    jest = {
        int(p): (s, int(d))
        for p, s, d in po.execute(
            "SELECT pozycja_faktury_id, stawka_vat, do_potwierdzenia FROM stawka_krajowa_pozycji"
        )
    }
    for numer, wartosc in sorted(oczekiwane.items()):
        if jest.get(numer) != wartosc:
            bledy.append(f"pozycja {numer}: oczekiwano stawka/flaga {wartosc}, jest {jest.get(numer)}")
    for numer in sorted(set(jest) - set(oczekiwane)):
        bledy.append(f"pozycja {numer} ma stawkę krajową, a nie była pozycją wywozu")
    return bledy


def _pit36(przed: Przed, po: sqlite3.Connection) -> list[str]:
    """0275: `malzonek_nip` staje się `malzonek_identyfikator`. Rodzaj wynika z długości numeru:
    10 cyfr to NIP, 11 to PESEL, inna długość zostaje bez rodzaju (program odmawia zamiast zgadywać)."""
    bledy: list[str] = []
    for r in przed["zeznanie_pit36_dane"]:
        stary = r["malzonek_nip"]
        oczekiwany = None if stary is None else {10: "nip", 11: "pesel"}.get(len(stary))
        wiersz = po.execute(
            "SELECT malzonek_identyfikator, malzonek_rodzaj_identyfikatora FROM zeznanie_pit36_dane WHERE rok = ?",
            (r["rok"],),
        ).fetchone()
        if wiersz is None:
            bledy.append(f"PIT-36 rok {r['rok']}: brak wiersza po migracji")
        elif wiersz[0] != stary or wiersz[1] != oczekiwany:
            bledy.append(
                f"PIT-36 rok {r['rok']}: identyfikator {stary!r} -> {wiersz[0]!r}, "
                f"rodzaj oczekiwany {oczekiwany!r}, jest {wiersz[1]!r}"
            )
    return bledy


FUNKCJE: dict[str, Callable[[Przed, sqlite3.Connection], list[str]]] = {
    "bank": _bank,
    "ekwiwalent": _ekwiwalent,
    "ekwiwalent_godziny": _godziny_ekwiwalentu,
    "podstawa_etatu": _podstawa_etatu,
    "estonski": _estonski,
    "okres": _okres_wspolnika,
    "stawka": _stawka,
    "pit36": _pit36,
}

#: Wpisy listy przeniesień. Każdy wpis to jedna usunięta kolumna albo tabela z jej migracją.
PRZENIESIENIA: tuple[Przeniesienie, ...] = (
    Przeniesienie(
        "bank_propozycja_decyzja", "wplata_id", "0422", "bank",
        "SELECT COUNT(*) FROM bank_propozycja_decyzja WHERE wplata_id IS NOT NULL",
    ),
    Przeniesienie(
        "bank_propozycja_decyzja", "wplata_utworzona", "0422", "bank",
        "SELECT COUNT(*) FROM bank_propozycja_decyzja WHERE wplata_id IS NOT NULL",
    ),
    Przeniesienie(
        "bank_propozycja_decyzja", "rodzaj_wplaty", "0422", "bank",
        "SELECT COUNT(*) FROM bank_propozycja_decyzja WHERE rodzaj_wplaty IS NOT NULL",
    ),
    Przeniesienie(
        "ekwiwalent_urlopu_listy", "suma_wynagrodzen", "0267", "ekwiwalent",
        "SELECT COUNT(*) FROM ekwiwalent_urlopu_listy",
    ),
    Przeniesienie(
        "ekwiwalent_urlopu_listy", "dni", "0523", "ekwiwalent_godziny",
        "SELECT COUNT(*) FROM ekwiwalent_urlopu_listy",
    ),
    Przeniesienie(
        "pozycja_listy_plac", "podstawa_etatu", "0227", "podstawa_etatu",
        "SELECT COUNT(*) FROM pozycja_listy_plac WHERE podstawa_etatu IS NOT NULL",
    ),
    Przeniesienie(
        "estonski_zawiadomienie", "status_stawki", "0254", "estonski",
        "SELECT COUNT(*) FROM estonski_zawiadomienie",
    ),
    Przeniesienie(
        "okres_wspolnika", "tytul_skladek", "0360", "okres",
        "SELECT COUNT(*) FROM okres_wspolnika WHERE tytul_skladek IS NOT NULL",
    ),
    Przeniesienie(
        "stawka_krajowa_wywozu", None, "0285", "stawka",
        "SELECT COUNT(*) FROM stawka_krajowa_wywozu",
    ),
    Przeniesienie(
        "zeznanie_pit36_dane", "malzonek_nip", "0275", "pit36",
        "SELECT COUNT(*) FROM zeznanie_pit36_dane WHERE malzonek_nip IS NOT NULL",
    ),
)


def usuniete_kolumny() -> set[tuple[str, str]]:
    """Pary (tabela, kolumna), których usunięcie jest na liście. Porównanie tabeli pomija je."""
    return {(p.tabela, p.kolumna) for p in PRZENIESIENIA if p.kolumna is not None}


def usuniete_tabele() -> set[str]:
    return {p.tabela for p in PRZENIESIENIA if p.kolumna is None}
