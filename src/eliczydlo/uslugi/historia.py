"""Historia: ODCZYTOWY widok dziennika zdarzeń.

Ta warstwa CZYTA i nic więcej. `dziennik_zdarzen` jest dziennikiem
audytowym typu append-only (`core.dziennik`) — widok, który przy okazji
coś w nim zmienia, unieważnia jedyny ślad, po którym da się odtworzyć,
co program zrobił. Żadna funkcja tego modułu nie wykonuje INSERT,
UPDATE ani DELETE, a `test_uslugi_historia.py` sprawdza to porównaniem
`conn.total_changes` przed i po, nie deklaracją w docstringu.

## Pusta historia jest normalnym stanem, nie błędem

Świeża baza po migracjach ma dziennik pusty i to nie jest awaria —
`strona` zwraca wtedy pustą listę z `liczba_wszystkich=0`, nigdy
wyjątku. Odmowa z instrukcją należy się tam, gdzie program ma odmówić
OPERACJI (zamknięcie miesiąca bez rozstrzygniętych prób, wysyłka bez
kompletu danych) — nie tam, gdzie po prostu nie ma jeszcze czego
pokazać. `StronaHistorii.pusta_z_filtru` rozróżnia dwa różne zera:
„dziennik jest pusty" od „filtr wyciął wszystko" — bez tego ekran
pokazałby świeżej instalacji zdanie o źle dobranym filtrze, a
właścicielowi szukającemu jednej operacji zdanie o pustej bazie.

## Czego tu ŚWIADOMIE nie ma

Ekran Historia ma cztery filtry: `Okres`, `Typ`, `Status`, `Źródło`.
Każdy ma odpowiednik w kolumnach `dziennik_zdarzen`
(`ts`, `encja`/`operacja`, sufiks `.nieudana`, `source`). Filtra
`Wersja: Pierwotna i korekty` nie ma: dziennik nie wersjonuje
wpisów i nie wiąże korekty z korygowanym wpisem (korekta jest osobnym
zdarzeniem, D-90). Filtr, który udawałby, że taka oś
istnieje, byłby zmyśleniem — dlatego go tu nie ma.

Nie ma też filtru po PODMIOCIE. Każdy podmiot ma własną bazę (migracja
0016, znacznik pochodzenia `entity_id`), więc w obrębie jednego
połączenia wszystkie wpisy należą do tego samego podmiotu i filtr
zwracałby zawsze wszystko albo nic. Podmiot jest w makiecie w panelu
szczegółów, nie w filtrach, i tam należy — pochodzi z
`uslugi.podmiot.zapewnij_podmiot`, nie z tego modułu.

Panel z plikami wysyłek (UPO, XML) też nie powstaje tutaj:
pliki wysyłek żyją w `jpk`/`ksef` i mają własne bramy. Ten moduł
odpowiada wyłącznie na pytanie „co się działo i kiedy"."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Literal

__all__ = [
    "Status",
    "FiltrHistorii",
    "WpisHistorii",
    "StronaHistorii",
    "ROZMIAR_STRONY",
    "strona",
    "wpis",
    "dostepne_okresy",
    "dostepne_encje",
    "dostepne_operacje",
    "dostepne_zrodla",
]

#: Ile wpisów na stronę, gdy wołający nie powie inaczej. Dwadzieścia
#: pięć mieści
#: się w jednym ekranie listy i nie wymusza przewijania paginatora przy
#: kilkuset zdarzeniach miesiąca.
ROZMIAR_STRONY = 25

#: Filtr „Status" ekranu Historia. Rozstrzygnięcie po SUFIKSIE operacji,
#: nie po osobnej kolumnie: `core.dziennik.zapisz_probe` dokleja
#: `.nieudana` do nazwy operacji i to jest jedyny zapisany w bazie ślad
#: rozróżnienia „co się stało" od „czego spróbowano i nie wyszło".
Status = Literal["wszystkie", "udane", "nieudane"]


@dataclass(frozen=True)
class FiltrHistorii:
    """Pięć osi zawężania listy. Pusty napis znaczy „nie zawężaj" — nie
    „szukaj pustego napisu". Domyślny `FiltrHistorii` przepuszcza
    wszystko, więc `strona(conn)` bez argumentów daje całą historię."""

    #: 'RRRR-MM'. Porównanie idzie po prefiksie `ts`, bo `dziennik_zdarzen`
    #: nie ma kolumny okresu — moment zapisu jest jedyną datą, jaką wpis
    #: niesie. To ŚWIADOMIE nie jest to samo co okres rozliczeniowy
    #: dokumentu: zaksięgowanie lipca zrobione w sierpniu wpada do
    #: sierpnia, bo w sierpniu się zdarzyło.
    okres: str = ""
    #: Nazwa tabeli/encji (`kpir_wpis`, `faktura_sprzedazy`, …) — filtr
    #: „Typ" w wariancie grubszym.
    encja: str = ""
    #: Dokładna nazwa operacji, RAZEM z ewentualnym sufiksem `.nieudana`
    #: — filtr „Typ" w wariancie dokładnym.
    operacja: str = ""
    #: `Kontekst.source` z koperty (`core.kontekst`): 'gui', 'cli', …
    #: Wpisy sprzed migracji 0016 i odczyty spoza warstwy usług mają tu
    #: NULL; filtr po źródle ich NIE pokaże i tak ma być — „nie wiadomo,
    #: skąd" nie jest tym samym co „stąd".
    zrodlo: str = ""
    status: Status = "wszystkie"


@dataclass(frozen=True)
class WpisHistorii:
    """Jeden wiersz listy i zarazem komplet panelu szczegółów. Wszystko
    napisami albo `int` — `gui/**` dostaje gotowy tekst, niczego nie
    formatuje samo."""

    id: int
    #: Surowy znacznik z bazy, 'RRRR-MM-DDTGG:MM:SS.sssZ' — do sortowania
    #: i do wiązania z innymi śladami. Ekran pokazuje `data_tekst`.
    ts: str
    #: 'DD.MM.RRRR GG:MM' — postać na ekranie („22.03.2026 10:42").
    #: Pusty, gdy `ts` ma nierozpoznany kształt: lepiej pokazać surowy
    #: `ts` obok pustego pola niż zmyśloną datę.
    data_tekst: str
    #: 'RRRR-MM' wyliczone z `ts` — po tym samym prefiksie filtruje
    #: `FiltrHistorii.okres`, żeby lista i filtr nie mogły się rozjechać.
    okres: str
    operacja: str
    encja: str
    encja_id: int | None
    #: `False` dla operacji z sufiksem `.nieudana` i dla zakończenia zlecenia
    #: zdalnego z wynikiem `blad` (patrz `_udana`).
    udana: bool
    zrodlo: str
    #: `Kontekst.reason` — po co operację zrobiono. Pusty, gdy nie podano.
    powod: str
    command_id: str
    #: Surowy JSON z bazy albo pusty napis. Rozpakowanie należy do
    #: ekranu: ten moduł nie wie, które pola wolno pokazać, a które są
    #: danymi wrażliwymi konkretnej encji.
    dane_przed: str
    dane_po: str


@dataclass(frozen=True)
class StronaHistorii:
    wpisy: tuple[WpisHistorii, ...]
    strona: int
    rozmiar_strony: int
    #: Liczba wpisów pasujących do FILTRU, nie liczba wpisów w bazie.
    liczba_wszystkich: int
    liczba_stron: int
    #: „1–5 z 57" — gotowy napis paginatora. Pusty, gdy nie ma czego
    #: numerować.
    zakres_tekst: str
    #: `True` znaczy: filtr wyciął wszystko, ale dziennik NIE jest pusty.
    #: `False` przy pustej liście znaczy: dziennik jest pusty naprawdę.
    #: Dwa różne zdania dla właściciela, dwa różne fakty — patrz docstring
    #: modułu.
    pusta_z_filtru: bool = field(default=False)


def _warunki(filtr: FiltrHistorii) -> tuple[str, list[object]]:
    """Buduje fragment WHERE i listę parametrów. Zawsze parametryzowane —
    `encja`, `operacja` i `zrodlo` przychodzą z rozwijanych list ekranu,
    ale rozwijana lista nie jest gwarancją, tylko wygodą wołającego."""
    czesci: list[str] = []
    parametry: list[object] = []

    if filtr.okres:
        czesci.append("substr(ts, 1, 7) = ?")
        parametry.append(filtr.okres)
    if filtr.encja:
        czesci.append("encja = ?")
        parametry.append(filtr.encja)
    if filtr.operacja:
        czesci.append("operacja = ?")
        parametry.append(filtr.operacja)
    if filtr.zrodlo:
        czesci.append("source = ?")
        parametry.append(filtr.zrodlo)
    if filtr.status == "nieudane":
        czesci.append(_NIEUDANA_SQL)
    elif filtr.status == "udane":
        czesci.append(f"NOT {_NIEUDANA_SQL}")

    if not czesci:
        return "", parametry
    return " WHERE " + " AND ".join(czesci), parametry


def _tekst(wartosc: object) -> str:
    return "" if wartosc is None else str(wartosc)


#: Zakończenie zlecenia z okna zdalnego zapisuje wykonawca
#: (`klienci/wykonawca_zdalny._zakoncz`) także po odmowie adaptera, pod tą
#: samą nazwą operacji, z `dane_po.wynik` równym `blad`. Sufiks `.nieudana`
#: go nie niesie, więc o nieudaności decyduje ten wynik. Tak zapisane wpisy
#: są już w dzienniku, a dziennik nie jest przepisywany, więc odczyt liczy
#: status z tego wyniku.
_ZAKONCZENIE_ZDALNE = "zdalne.zakonczenie"
_NIEUDANA_SQL = (
    f"(operacja LIKE '%.nieudana' OR (operacja = '{_ZAKONCZENIE_ZDALNE}' "
    "AND COALESCE(json_extract(dane_po, '$.wynik'), '') = 'blad'))"
)


def _udana(operacja: str, dane_po: str) -> bool:
    """Ta sama reguła co `_NIEUDANA_SQL`, liczona po stronie Pythona."""
    if operacja.endswith(".nieudana"):
        return False
    if operacja != _ZAKONCZENIE_ZDALNE or not dane_po:
        return True
    try:
        dane = json.loads(dane_po)
    except json.JSONDecodeError:
        return True
    return not (isinstance(dane, dict) and dane.get("wynik") == "blad")


def _data_tekst(ts: str) -> str:
    """'2026-03-22T10:42:13.418Z' -> '22.03.2026 10:42'. Pusty napis przy
    kształcie, którego ta funkcja nie rozpoznaje — zgadywanie daty w
    dzienniku audytowym jest gorsze niż jej brak."""
    if len(ts) < 16 or ts[4] != "-" or ts[7] != "-" or ts[10] != "T" or ts[13] != ":":
        return ""
    rok, miesiac, dzien = ts[0:4], ts[5:7], ts[8:10]
    godzina, minuta = ts[11:13], ts[14:16]
    if not (rok + miesiac + dzien + godzina + minuta).isdigit():
        return ""
    return f"{dzien}.{miesiac}.{rok} {godzina}:{minuta}"


def _z_wiersza(wiersz: sqlite3.Row) -> WpisHistorii:
    ts = _tekst(wiersz["ts"])
    operacja = _tekst(wiersz["operacja"])
    encja_id = wiersz["encja_id"]
    dane_po = _tekst(wiersz["dane_po"])
    return WpisHistorii(
        id=int(wiersz["id"]),
        ts=ts,
        data_tekst=_data_tekst(ts),
        okres=ts[:7] if len(ts) >= 7 else "",
        operacja=operacja,
        encja=_tekst(wiersz["encja"]),
        encja_id=None if encja_id is None else int(encja_id),
        udana=_udana(operacja, dane_po),
        zrodlo=_tekst(wiersz["source"]),
        powod=_tekst(wiersz["reason"]),
        command_id=_tekst(wiersz["command_id"]),
        dane_przed=_tekst(wiersz["dane_przed"]),
        dane_po=dane_po,
    )


def strona(
    conn: sqlite3.Connection,
    *,
    filtr: FiltrHistorii | None = None,
    numer: int = 1,
    rozmiar: int = ROZMIAR_STRONY,
) -> StronaHistorii:
    """Jedna strona historii, od najnowszego wpisu. Nic nie mutuje.

    Kolejność jest malejąca po `id`, nie po `ts`: `id` jest kluczem
    rosnącym monotonicznie w obrębie bazy, a `ts` ma rozdzielczość
    milisekundy i dwa wpisy tej samej transakcji potrafią mieć znacznik
    identyczny. Sortowanie po `ts` postawiłoby je w kolejności zależnej
    od planu zapytania — czyli losowej między wywołaniami. Determinizm
    dwóch identycznych wywołań jest tu kontraktem dziennika audytowego,
    stąd `id`.

    `numer` większy niż `liczba_stron` daje pustą stronę, nie wyjątek:
    tak kończy się każde zawężenie filtru zrobione na dalszej stronie i
    ekran ma to obsłużyć cofnięciem na stronę pierwszą, nie komunikatem
    o błędzie."""
    if numer < 1:
        raise ValueError(f"Numer strony musi być dodatni, dostano {numer}.")
    if rozmiar < 1:
        raise ValueError(f"Rozmiar strony musi być dodatni, dostano {rozmiar}.")

    filtr = filtr or FiltrHistorii()
    conn.row_factory = sqlite3.Row
    where, parametry = _warunki(filtr)

    liczba_wszystkich = int(
        conn.execute(
            f"SELECT count(*) FROM dziennik_zdarzen{where}",  # noqa: S608 — `where` z `_warunki`, parametry osobno
            parametry,
        ).fetchone()[0]
    )
    wiersze = conn.execute(
        f"SELECT * FROM dziennik_zdarzen{where} ORDER BY id DESC LIMIT ? OFFSET ?",  # noqa: S608
        [*parametry, rozmiar, (numer - 1) * rozmiar],
    ).fetchall()

    liczba_stron = (liczba_wszystkich + rozmiar - 1) // rozmiar
    if wiersze:
        od = (numer - 1) * rozmiar + 1
        zakres_tekst = f"{od}–{od + len(wiersze) - 1} z {liczba_wszystkich}"
    else:
        zakres_tekst = ""

    pusta_z_filtru = False
    if not wiersze:
        wszystkie = int(
            conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]
        )
        pusta_z_filtru = wszystkie > 0

    return StronaHistorii(
        wpisy=tuple(_z_wiersza(w) for w in wiersze),
        strona=numer,
        rozmiar_strony=rozmiar,
        liczba_wszystkich=liczba_wszystkich,
        liczba_stron=liczba_stron,
        zakres_tekst=zakres_tekst,
        pusta_z_filtru=pusta_z_filtru,
    )


def wpis(conn: sqlite3.Connection, wpis_id: int) -> WpisHistorii | None:
    """Jeden wpis po identyfikatorze — panel „Szczegóły zdarzenia"
    ekranu Historia. `None`, gdy wpisu nie ma: ekran otwarty na starym
    zaznaczeniu po zmianie filtru pyta o wpis, którego nie widać, i to
    nie jest awaria."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE id = ?", (wpis_id,)
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def _kolumna(conn: sqlite3.Connection, sql: str) -> tuple[str, ...]:
    return tuple(str(w[0]) for w in conn.execute(sql).fetchall())


def dostepne_okresy(conn: sqlite3.Connection) -> tuple[str, ...]:
    """'RRRR-MM' każdego miesiąca, w którym cokolwiek się zdarzyło —
    od najnowszego. Zawartość rozwijanej listy „Okres" bierze się ze
    STANU dziennika, nie z kalendarza: miesiąc bez zdarzeń nie ma czego
    pokazać i nie ma po co być do wyboru."""
    return _kolumna(
        conn,
        "SELECT DISTINCT substr(ts, 1, 7) AS okres FROM dziennik_zdarzen "
        "WHERE length(ts) >= 7 ORDER BY okres DESC",
    )


def dostepne_encje(conn: sqlite3.Connection) -> tuple[str, ...]:
    return _kolumna(
        conn, "SELECT DISTINCT encja FROM dziennik_zdarzen ORDER BY encja"
    )


def dostepne_operacje(conn: sqlite3.Connection) -> tuple[str, ...]:
    return _kolumna(
        conn, "SELECT DISTINCT operacja FROM dziennik_zdarzen ORDER BY operacja"
    )


def dostepne_zrodla(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Źródła z koperty kontekstu. Wpisy z `source IS NULL` (odczyty i
    kod spoza warstwy usług — `core.dziennik._wpisz`) do listy NIE
    wchodzą: pusta pozycja w rozwijanej liście nie zawęża niczego, o
    czym właściciel wiedziałby, co wybiera."""
    return _kolumna(
        conn,
        "SELECT DISTINCT source FROM dziennik_zdarzen "
        "WHERE source IS NOT NULL AND source <> '' ORDER BY source",
    )
