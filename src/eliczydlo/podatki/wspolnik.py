"""Wspólnik jednoosobowej spółki z o.o.: okres podlegania w kartotece osoby i składka
zdrowotna za miesiąc (SUS art. 8 ust. 6 pkt 4, art. 13 pkt 4a; art. 81 ust. 2za ustawy o świadczeniach).

## Dlaczego osobna tabela

Osoba jest ta sama co w kartotece ubezpieczonych (`ubezpieczony`, rola `wlasciciel`), ale jej
tytuł wspólnika trwa równolegle z działalnością. `okres_ubezpieczenia` nie dopuszcza dwóch
nakładających się okresów tej osoby, więc okres wspólnika ma własną tabelę `okres_wspolnika`
(migracja 0190). Zdrowotna wspólnika jest odrębną składką od zdrowotnej JDG (art. 82 ust. 3 do 5).

## Zakres

* Okres: od dnia wpisu do KRS do dnia wykreślenia, włącznie z tym dniem. Wpis i wykreślenie
  podaje człowiek; program nie czyta ich z rejestru.
* Odmowa, gdy właściciel nie ma kartoteki JDG (kod `05 xx xx` w `okres_ubezpieczenia`): program
  prowadzi kartotekę osoby przez działalność, a wspólnik bez działalności nie ma tu miejsca.
* Składka zdrowotna za miesiąc: 9 % podstawy, a podstawą jest 100 % przeciętnego wynagrodzenia
  z IV kwartału roku poprzedniego (`podatki.ryczalt.przecietne_wynagrodzenie_iv_kw`). Składka jest
  miesięczna i niepodzielna (art. 79 ust. 2), więc okres nachodzący na miesiąc choćby jednym dniem
  daje pełną kwotę. Wspólnika nie wyłącza z tej zasady art. 81 ust. 2 ani 2e (podlega ust. 2za).
  Składki społeczne wspólnika za niepełny miesiąc to nadal odmowa, bo program nie ma dla nich reguły proporcji.
* Składki społeczne wspólnika i zbieg z JDG nie są tu liczone: należą do DRA, która czyta
  ten okres, a nie do tej składki.

Kwoty i stawki pochodzą z `podatki.rejestr_regul`; brak kwoty na rok to odmowa, nie wartość domyślna.
"""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.podatki import ryczalt
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie

#: 05 43 00: wspólnik jednoosobowej spółki z o.o. (wykaz kodów tytułu, DU/2026/518 załącznik nr 24 pkt I).
KOD_TYTULU = "054300"

KOD_WLASCICIEL = "podatki.wspolnik_wlasciciel"
KOD_BRAK_JDG = "podatki.wspolnik_bez_jdg"
KOD_NAKLADANIE = "podatki.nakladanie_okresow_wspolnika"
KOD_BRAK_OTWARTEGO = "podatki.wspolnik_brak_otwartego"
KOD_BRAK_OKRESU = "podatki.wspolnik_brak_okresu"
KOD_MIESIAC_NIEPELNY = "podatki.wspolnik_miesiac_niepelny"
KOD_TYTUL_NIEUSTALONY = "podatki.wspolnik_tytul_nieustalony"
KOD_TYTUL_WARTOSC = "podatki.wspolnik_tytul_wartosc"
KOD_CHOROBOWA_NIEUSTALONA = "podatki.wspolnik_chorobowa_nieustalona"
KOD_CHOROBOWA_WARTOSC = "podatki.wspolnik_chorobowa_wartosc"
KOD_CHOROBOWA_OD = "podatki.wspolnik_chorobowa_od"
KOD_CHOROBOWA_DATA_PRZESZLA = "podatki.wspolnik_chorobowa_data_przeszla"

#: Tytuł składek właściciela w okresie wspólnika (art. 9 ust. 3 u.s.u.s.): składki z JDG albo składki wspólnika.
TYTUL_JDG = "jdg"
TYTUL_WSPOLNIK = "wspolnik"
TYTULY_SKLADEK = (TYTUL_JDG, TYTUL_WSPOLNIK)

_GROSZ = Decimal("0.01")
#: Fragment komunikatu wyzwalacza `trg_okres_wspolnika_nakladanie_*` (migracja 0190).
_PODPIS_NAKLADANIE = "Okres wspólnika nachodzi"


@dataclass(frozen=True)
class OkresWspolnika:
    id: int
    ubezpieczony_id: int
    #: Dzień wpisu spółki do KRS (pierwszy dzień tytułu).
    obowiazuje_od: date
    #: Dzień wykreślenia z KRS, włącznie. `None` = okres trwa.
    obowiazuje_do: date | None
    #: Tytuł składek przy zbiegu z JDG: 'jdg', 'wspolnik' albo `None` (nie wybrano).
    tytul_skladek: str | None = None
    #: Dobrowolna chorobowa zgłoszona przez właściciela (art. 11 ust. 2 u.s.u.s.): `True`, `False`, albo `None`
    #: (brak odpowiedzi). Przy `None` składki okresu odmawiają, bo program nie zgaduje. To odpowiedź od początku
    #: okresu; zmiany w trakcie okresu czyta `chorobowa_w_miesiacu` z tabeli `okres_wspolnika_chorobowa`.
    chorobowa: bool | None = None


@dataclass(frozen=True)
class SkladkaWspolnika:
    """Składka zdrowotna wspólnika za jeden miesiąc. `miesiac` w postaci RRRR-MM."""

    miesiac: str
    podstawa: Decimal
    skladka: Decimal


def wlasciciel_id(conn: sqlite3.Connection) -> int:
    """Id aktywnej osoby w roli właściciela. Brak albo więcej niż jedna to odmowa: wspólnik
    jest zawsze właścicielem JDG, a program nie wybiera między osobami."""
    wlasciciele = [
        u
        for u in podatki_ubezpieczenie.lista_ubezpieczonych(conn, tylko_aktywni=True)
        if u.rola == "wlasciciel"
    ]
    if not wlasciciele:
        raise NieprawidloweDaneError(
            "Kartoteka ubezpieczonych nie ma aktywnej osoby w roli 'wlasciciel'. Dodaj ją w profilu "
            "ubezpieczeniowym.",
            kod=KOD_WLASCICIEL,
        )
    if len(wlasciciele) > 1:
        raise NieprawidloweDaneError(
            "Kartoteka ubezpieczonych ma więcej niż jedną aktywną osobę w roli 'wlasciciel'. "
            "Program nie wie, czyj okres wspólnika zapisać.",
            kod=KOD_WLASCICIEL,
        )
    return wlasciciele[0].id


def _ma_jdg(conn: sqlite3.Connection, ubezpieczony_id: int) -> bool:
    """Osoba ma w kartotece okres działalności, czyli kod z grupy 05 (JDG)."""
    wiersz = conn.execute(
        "SELECT 1 FROM okres_ubezpieczenia WHERE ubezpieczony_id = ? "
        "AND substr(kod_tytulu, 1, 2) = '05' LIMIT 1",
        (ubezpieczony_id,),
    ).fetchone()
    return wiersz is not None


def _sprawdz_tytul(tytul_skladek: str | None) -> None:
    if tytul_skladek is not None and tytul_skladek not in TYTULY_SKLADEK:
        raise NieprawidloweDaneError(
            f"Tytuł składek {tytul_skladek!r} nie istnieje. Wybierz 'jdg' (składki z działalności) "
            "albo 'wspolnik' (składki wspólnika, kod 05 43 00).",
            kod=KOD_TYTUL_WARTOSC,
        )


def okresy_osoby(conn: sqlite3.Connection, ubezpieczony_id: int) -> tuple[OkresWspolnika, ...]:
    wiersze = conn.execute(
        "SELECT id, ubezpieczony_id, obowiazuje_od, obowiazuje_do, tytul_skladek, chorobowa FROM okres_wspolnika "
        "WHERE ubezpieczony_id = ? ORDER BY obowiazuje_od DESC",
        (ubezpieczony_id,),
    ).fetchall()
    return tuple(
        OkresWspolnika(
            id=int(w[0]),
            ubezpieczony_id=int(w[1]),
            obowiazuje_od=date.fromisoformat(w[2]),
            obowiazuje_do=date.fromisoformat(w[3]) if w[3] is not None else None,
            tytul_skladek=w[4],
            chorobowa=None if w[5] is None else bool(w[5]),
        )
        for w in wiersze
    )


def okresy(conn: sqlite3.Connection) -> tuple[OkresWspolnika, ...]:
    """Okresy wspólnika właściciela, najnowszy pierwszy. Brak właściciela daje pusty wynik."""
    wlasciciele = [
        u.id
        for u in podatki_ubezpieczenie.lista_ubezpieczonych(conn, tylko_aktywni=True)
        if u.rola == "wlasciciel"
    ]
    if len(wlasciciele) != 1:
        return ()
    return okresy_osoby(conn, wlasciciele[0])


def zapisz_okres(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    obowiazuje_do: date | None,
    tytul_skladek: str | None = None,
) -> int:
    """Zapisuje okres wspólnika właściciela i zwraca jego id. Odmawia bez JDG w kartotece,
    przy dacie końca przed początkiem, przy nieznanym tytule i przy nakładaniu na inny okres wspólnika."""
    _sprawdz_tytul(tytul_skladek)
    ubezpieczony_id = wlasciciel_id(conn)
    if obowiazuje_do is not None and obowiazuje_do < obowiazuje_od:
        raise NieprawidloweDaneError(
            f"Data wykreślenia {obowiazuje_do.isoformat()} jest wcześniejsza niż wpis do KRS "
            f"{obowiazuje_od.isoformat()}.",
            kod="podatki.wspolnik_daty",
        )
    if not _ma_jdg(conn, ubezpieczony_id):
        raise PodatkiError(
            "Wspólnik jednoosobowej spółki z o.o. jest zapisywany w kartotece osoby przez jej "
            "działalność (JDG). Kartoteka nie ma okresu działalności (kod 05 xx xx), więc program "
            "nie prowadzi tej osoby jako wspólnika. Dodaj najpierw okres działalności w profilu "
            "ubezpieczeniowym (`podatki okres-ubezpieczenia`).",
            kod=KOD_BRAK_JDG,
        )
    with transakcja(conn):
        try:
            kursor = conn.execute(
                "INSERT INTO okres_wspolnika (ubezpieczony_id, obowiazuje_od, obowiazuje_do, tytul_skladek) "
                "VALUES (?, ?, ?, ?)",
                (
                    ubezpieczony_id,
                    obowiazuje_od.isoformat(),
                    obowiazuje_do.isoformat() if obowiazuje_do is not None else None,
                    tytul_skladek,
                ),
            )
        except sqlite3.IntegrityError as kolizja:
            if _PODPIS_NAKLADANIE not in str(kolizja):
                raise
            raise PodatkiError(str(kolizja), kod=KOD_NAKLADANIE) from kolizja
        return wymagany_lastrowid(kursor)


def ustaw_tytul_skladek(conn: sqlite3.Connection, *, tytul_skladek: str) -> int:
    """Zapisuje tytuł składek w najnowszym okresie wspólnika i zwraca jego id. Brak wyboru (NULL) przy zbiegu
    z JDG blokuje DRA i składki miesiąca, więc wybór jest jedynym sposobem, żeby ten zbieg ruszył."""
    _sprawdz_tytul(tytul_skladek)
    najnowszy = okres_do_zgloszenia(conn)
    with transakcja(conn):
        conn.execute(
            "UPDATE okres_wspolnika SET tytul_skladek = ? WHERE id = ?",
            (tytul_skladek, najnowszy.id),
        )
    return najnowszy.id


def ustaw_chorobowa(conn: sqlite3.Connection, *, chorobowa: bool) -> int:
    """Zapisuje odpowiedź o dobrowolną chorobową od początku najnowszego okresu wspólnika i zwraca jego id.
    Odpowiedź zmienia podstawę i składkę 2,45% za każdy miesiąc tego okresu, więc przed nią program nie liczy
    składek. Zmiana, która już działa, idzie przez `zapisz_zmiane_chorobowej`, bo ta nadpisuje cały okres."""
    najnowszy = okres_do_zgloszenia(conn)
    with transakcja(conn):
        conn.execute(
            "UPDATE okres_wspolnika SET chorobowa = ? WHERE id = ?",
            (int(chorobowa), najnowszy.id),
        )
    return najnowszy.id


def zapisz_zmiane_chorobowej(conn: sqlite3.Connection, *, okres_id: int, od: date, chorobowa: bool) -> None:
    """Zapisuje odpowiedź obowiązującą od pierwszego dnia miesiąca `od`. Miesiące wcześniejsze zostają przy
    odpowiedzi, która była w mocy (`chorobowa_po_zmianach`). Zapis z tym samym dniem zastępuje poprzedni."""
    conn.execute(
        "INSERT INTO okres_wspolnika_chorobowa (okres_wspolnika_id, od, chorobowa) VALUES (?, ?, ?) "
        "ON CONFLICT (okres_wspolnika_id, od) DO UPDATE SET chorobowa = excluded.chorobowa",
        (okres_id, od.isoformat(), int(chorobowa)),
    )


def zmiany_chorobowej(conn: sqlite3.Connection, okres_id: int) -> tuple[tuple[date, bool], ...]:
    """Zmiany odpowiedzi o chorobową w okresie: pary (pierwszy dzień miesiąca, odpowiedź), od najwcześniejszej."""
    wiersze = conn.execute(
        "SELECT od, chorobowa FROM okres_wspolnika_chorobowa WHERE okres_wspolnika_id = ? ORDER BY od",
        (okres_id,),
    ).fetchall()
    return tuple((date.fromisoformat(w[0]), bool(w[1])) for w in wiersze)


def chorobowa_po_zmianach(
    odpowiedz_poczatkowa: bool | None, zmiany: tuple[tuple[date, bool], ...], miesiac: date
) -> bool | None:
    """Odpowiedź obowiązująca za `miesiac` (dowolny dzień miesiąca): ostatnia zmiana, której pierwszy dzień
    przypada na ten miesiąc albo wcześniej, a przed nimi odpowiedź z początku okresu. `zmiany` muszą być
    posortowane rosnąco po dniu."""
    pierwszy = miesiac.replace(day=1)
    wartosc = odpowiedz_poczatkowa
    for od, odpowiedz in zmiany:
        if od <= pierwszy:
            wartosc = odpowiedz
    return wartosc


def chorobowa_w_miesiacu(conn: sqlite3.Connection, okres: OkresWspolnika, miesiac: date) -> bool | None:
    """Odpowiedź o chorobową, którą liczy składka `miesiac` w okresie `okres`. `None` = brak odpowiedzi."""
    return chorobowa_po_zmianach(okres.chorobowa, zmiany_chorobowej(conn, okres.id), miesiac)


def zamknij_okres(conn: sqlite3.Connection, *, obowiazuje_do: date) -> int:
    """Wpisuje wykreślenie z KRS w otwartym okresie wspólnika i zwraca jego id."""
    ubezpieczony_id = wlasciciel_id(conn)
    otwarte = [o for o in okresy_osoby(conn, ubezpieczony_id) if o.obowiazuje_do is None]
    if not otwarte:
        raise PodatkiError(
            "Nie ma otwartego okresu wspólnika do zamknięcia: wykreślenie wpisuje się w okresie, "
            "który trwa.",
            kod=KOD_BRAK_OTWARTEGO,
        )
    okres = otwarte[0]
    if obowiazuje_do < okres.obowiazuje_od:
        raise NieprawidloweDaneError(
            f"Data wykreślenia {obowiazuje_do.isoformat()} jest wcześniejsza niż wpis do KRS "
            f"{okres.obowiazuje_od.isoformat()}.",
            kod="podatki.wspolnik_daty",
        )
    with transakcja(conn):
        conn.execute(
            "UPDATE okres_wspolnika SET obowiazuje_do = ? WHERE id = ?",
            (obowiazuje_do.isoformat(), okres.id),
        )
    return okres.id


def okres_do_zgloszenia(conn: sqlite3.Connection) -> OkresWspolnika:
    """Najnowszy okres wspólnika właściciela, z którego idzie ZUA (wpis) albo ZWUA (wykreślenie).
    Brak okresu to odmowa z kodem."""
    najnowszy = okresy(conn)
    if not najnowszy:
        raise NieprawidloweDaneError(
            "Program nie ma okresu wspólnika jednoosobowej spółki z o.o. Wpisz wpis do KRS "
            "(`podatki wspolnik-okres --od`), a potem zgłoś ZUA.",
            kod=KOD_BRAK_OKRESU,
        )
    return najnowszy[0]


def okres_nachodzacy_na_miesiac(conn: sqlite3.Connection, miesiac: date) -> OkresWspolnika | None:
    """Okres wspólnika nachodzący na miesiąc choćby jednym dniem, bez odmowy za niepełny miesiąc.
    Wspólnik bez jedynego właściciela nie ma okresu, więc brak daje `None`. Odmowę za niepełny miesiąc
    wydaje `okres_obejmujacy_miesiac` w miejscu, gdzie jest potrzebna."""
    pierwszy = miesiac.replace(day=1)
    ostatni = pierwszy.replace(day=calendar.monthrange(pierwszy.year, pierwszy.month)[1])
    for okres in okresy(conn):
        if okres.obowiazuje_od <= ostatni and (okres.obowiazuje_do is None or okres.obowiazuje_do >= pierwszy):
            return okres
    return None


def okres_obejmujacy_miesiac(conn: sqlite3.Connection, miesiac: date) -> OkresWspolnika | None:
    """Okres wspólnika obejmujący cały miesiąc `miesiac` (dowolny dzień miesiąca). `None`, gdy
    w tym miesiącu wspólnik nie podlega. Okres tylko częściowo obejmujący miesiąc to odmowa."""
    pierwszy = miesiac.replace(day=1)
    ostatni = pierwszy.replace(day=calendar.monthrange(pierwszy.year, pierwszy.month)[1])
    ubezpieczony_id = wlasciciel_id(conn)
    nachodzace = [
        o
        for o in okresy_osoby(conn, ubezpieczony_id)
        if o.obowiazuje_od <= ostatni and (o.obowiazuje_do is None or o.obowiazuje_do >= pierwszy)
    ]
    if not nachodzace:
        return None
    for okres in nachodzace:
        if okres.obowiazuje_od <= pierwszy and (okres.obowiazuje_do is None or okres.obowiazuje_do >= ostatni):
            return okres
    raise PodatkiError(
        f"Okres wspólnika zaczyna się albo kończy w trakcie miesiąca {pierwszy.strftime('%Y-%m')}. "
        "Składki społeczne wspólnika liczy się za pełny miesiąc, a program nie ma reguły proporcji dla nich "
        "w tym miesiącu. Składki społeczne za ten miesiąc nie powstają.",
        kod=KOD_MIESIAC_NIEPELNY,
    )


def skladka_zdrowotna_za_miesiac(conn: sqlite3.Connection, miesiac: date) -> SkladkaWspolnika | None:
    """Składka zdrowotna wspólnika za miesiąc (art. 81 ust. 2za): 9 % z 100 % przeciętnego
    wynagrodzenia z IV kwartału roku poprzedniego, zaokrąglone do grosza. Składka jest odrębna
    od zdrowotnej JDG. Brak okresu w miesiącu to `None`; brak kwoty na rok to odmowa
    `podatki.brak_reguly` z kluczem rejestru. Składka jest miesięczna i niepodzielna (art. 79 ust. 2 ustawy
    o świadczeniach), więc okres nachodzący na miesiąc choćby jednym dniem daje pełną kwotę, bez proporcji."""
    if okres_nachodzacy_na_miesiac(conn, miesiac) is None:
        return None
    pierwszy = miesiac.replace(day=1)
    przecietne = ryczalt.przecietne_wynagrodzenie_iv_kw(pierwszy.year)
    procent = rr.wartosc(rr.ZDROWOTNA_WSPOLNIKA_PROCENT_PRZECIETNEGO, pierwszy)
    podstawa = (przecietne * procent).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    stawka = rr.wartosc(rr.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, pierwszy)
    skladka = (podstawa * stawka).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return SkladkaWspolnika(miesiac=pierwszy.strftime("%Y-%m"), podstawa=podstawa, skladka=skladka)
