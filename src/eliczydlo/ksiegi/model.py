"""Typy wspólne ksiąg, przeliczanie kwot na grosze i okres obrotowy.

## Dlaczego kwota zapisu jest liczbą groszy, a nie napisem

W całym pozostałym programie kwoty leżą w bazie jako `TEXT` i wracają
przez `Decimal(str)`. Tabela `zapis` jest jedynym wyjątkiem, bo jest
jedynym miejscem, w którym kwotę musi zsumować SAM SQLITE: równość
Wn = Ma pilnuje także wyzwalacz, żeby ręczny SQL i kod dopisany za rok
też się o nią odbiły. Na `TEXT` tej sumy nie da się policzyć dokładnie
(`SUM(CAST(... AS REAL))` liczy zmiennoprzecinkowo), więc kolumna jest
`INTEGER` w groszach — pełne uzasadnienie w nagłówku migracji 0033.

`na_grosze` ODMAWIA zamiast zaokrąglać. To jest różnica wobec
`core.kwoty.formatuj_kwote`, która zaokrągla `ROUND_HALF_UP`, i różnica
zamierzona: zaokrąglenie kwoty pojedynczego zapisu potrafi rozbić
równość Wn = Ma, gdy jedna strona dekretu ma trzy miejsca po przecinku,
a druga dwa — a wtedy program musiałby albo odmówić zatwierdzenia
dekretu, który człowiek uważa za poprawny, albo dopisać grosz z
niewiadomego źródła. Miejsce na zaokrąglenie jest tam, gdzie kwota
POWSTAJE (podział faktury na pozycje dekretu), i wołający ma je zrobić
świadomie — nie tutaj, po cichu, tuż przed zapisem do księgi.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja

#: Strona zapisu. Nie ma trzeciej — konto o saldzie dwustronnym jest
#: własnością KONTA, nie zapisu.
Strona = Literal["Wn", "Ma"]

RodzajKonta = Literal["bilansowe", "wynikowe", "pozabilansowe"]
TypSalda = Literal["Wn", "Ma", "dwustronne"]
StatusDekretu = Literal["roboczy", "zatwierdzony", "stornowany"]
StatusOkresu = Literal["otwarty", "zamkniety"]

#: Rodzaj dekretu (migracja 0035). Nie jest to „typ dokumentu" ani
#: kategoria operacji — jedyne, co ta wartość rozstrzyga, to po której
#: stronie granicy okresu stoi kwota w zestawieniu obrotów i sald.
#:
#: `bilans_otwarcia` jest dekretem, który wnosi salda startowe do
#: PIERWSZEGO okresu spółki. Datowany jest pierwszym dniem okresu, więc
#: bez tego oznaczenia wpadłby do OBROTÓW — a kapitał zakładowy nie jest
#: obrotem konta 800, tylko jego bilansem otwarcia. Dla drugiego i
#: każdego następnego okresu takiego dekretu nie ma i nie ma być: bilans
#: otwarcia przenosi się wtedy sam, jako netto ruchów sprzed granicy.
RodzajDekretu = Literal["zwykly", "bilans_otwarcia"]

#: Statusy dekretu, którego zapisy SĄ w księgach. Jedna definicja dla
#: wszystkich odczytów (`ksiega_glowna`, `obroty_salda`), bo rozjazd
#: między nimi znaczyłby, że księga główna i zestawienie obrotów i sald
#: pokazują dwa różne stany tej samej księgi — a wtedy kontrola
#: Wn = Ma przestaje cokolwiek dowodzić.
#:
#: `roboczy` jest POZA księgami świadomie: dekret roboczy wolno mieć
#: niezbilansowany, więc doliczenie go rozbiłoby równość obrotów bez
#: żadnego błędu w księgach. `stornowany` jest W księgach, i to jest
# sedno storna czerwonego: zapisy dekretu pierwotnego
#: zostają, a storno dokłada do nich kwoty ujemne po tych samych
#: stronach — obroty SPADAJĄ do zera zamiast urosnąć dwukrotnie.
#: Pominięcie dekretów stornowanych dałoby ten sam wynik salda, ale
#: obroty zaniżone o kwotę storna i księgę główną bez śladu po korekcie.
STATUSY_W_KSIEGACH: tuple[str, ...] = ("zatwierdzony", "stornowany")

_STO = Decimal("100")


class KwotaPozaGroszemError(ValueError):
    """Kwota ma dokładność drobniejszą niż grosz.

    Księga rachunkowa nie zna ułamka grosza, a zaokrąglenie w tym
    miejscu byłoby wartością zastępczą wstawioną za człowieka — patrz
    docstring modułu."""


class OkresNieznanyError(RuntimeError):
    """Dla wskazanej daty nie ma otwartego okresu obrotowego.

    Program NIE zakłada okresu domyślnie i nie zgaduje, że chodzi o rok
    kalendarzowy tej daty: pierwszy okres obrotowy spółki wolno połączyć
    z rokiem następnym, więc granice okresu są odpowiedzią właściciela,
    a nie funkcją daty."""


class OkresZamknietyError(RuntimeError):
    """Okres obrotowy jest zamknięty — nowy dekret w nim nie powstanie."""


def na_grosze(kwota: Decimal) -> int:
    """Zamienia kwotę na liczbę groszy ze znakiem.

    ODMAWIA, gdy kwota ma dokładność drobniejszą niż grosz — nie
    zaokrągla. Znak zostaje: kwota ujemna to storno czerwone
    a nie błąd.
    """
    if not isinstance(kwota, Decimal):
        raise KwotaPozaGroszemError(
            f"Kwota zapisu musi być typu Decimal, otrzymano {type(kwota).__name__}."
        )
    pomnozona = kwota * _STO
    if pomnozona != pomnozona.to_integral_value():
        raise KwotaPozaGroszemError(
            f"Kwota {kwota} jest drobniejsza niż grosz. Księga rachunkowa "
            "nie zna ułamka grosza, a zaokrąglenie w tym miejscu potrafi "
            "rozbić równość Wn = Ma. Zaokrąglij kwotę tam, gdzie powstaje "
            "(przy podziale dokumentu na pozycje dekretu), i podaj tu "
            "wartość z dokładnością do grosza."
        )
    return int(pomnozona)


def z_groszy(grosze: int) -> Decimal:
    """Odwrotność `na_grosze`. Dokładna w obie strony — dzielenie
    `Decimal` przez 100 nie traci cyfr."""
    return Decimal(grosze) / _STO


def konto_syntetyczne(numer: str) -> str:
    """Numer konta syntetycznego, do którego należy ten numer.

    Cięcie na PIERWSZEJ kropce, nie na ostatniej: analityka bywa
    wielopoziomowa (`200.1122003017.2`), a należy do `200`, nie do
    `200.1122003017`.

    Funkcja stoi tutaj, a nie w module, który jej pierwszy potrzebował,
    bo potrzebują jej DWA odczyty — zestawienie obrotów i sald
    (zwijanie analityki) oraz sprawozdanie (mapowanie konta na pozycję)
    — a dwie kopie tej samej reguły cięcia rozjechałyby zestawienie ze
    sprawozdaniem po pierwszej analityce dwupoziomowej."""
    return numer.split(".", 1)[0]


@dataclass(frozen=True)
class OkresObrotowy:
    id: int
    nazwa: str
    data_od: date
    data_do: date
    status: StatusOkresu


def _ustaw_row_factory(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row


def _z_wiersza(wiersz: sqlite3.Row) -> OkresObrotowy:
    status: StatusOkresu = "zamkniety" if wiersz["status"] == "zamkniety" else "otwarty"
    return OkresObrotowy(
        id=int(wiersz["id"]),
        nazwa=str(wiersz["nazwa"]),
        data_od=date.fromisoformat(str(wiersz["data_od"])),
        data_do=date.fromisoformat(str(wiersz["data_do"])),
        status=status,
    )


def otworz_okres(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    data_od: date,
    data_do: date,
) -> int:
    """Zakłada okres obrotowy jako PARĘ DAT.

    Nic tu nie zakłada dwunastu miesięcy — pierwszy okres spółki
    rozpoczętej w drugiej połowie roku kalendarzowego wolno połączyć z
    rokiem następnym i taki okres ma przejść bez oporu. Nachodzenie na
    istniejący okres odrzuca wyzwalacz `trg_okres_obrotowy_nakladanie_
    insert` (migracja 0033).
    """
    if data_do < data_od:
        raise ValueError(
            f"Okres obrotowy „{nazwa}” kończy się ({data_do}) przed swoim "
            f"początkiem ({data_od})."
        )
    with transakcja(conn):
        cur = conn.execute(
            """
            INSERT INTO okres_obrotowy (nazwa, data_od, data_do, status)
            VALUES (?, ?, ?, 'otwarty')
            """,
            (nazwa, data_od.isoformat(), data_do.isoformat()),
        )
        okres_id = db.wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="otwarcie_okresu_obrotowego",
            encja="okres_obrotowy",
            encja_id=okres_id,
            dane_po={
                "nazwa": nazwa,
                "data_od": data_od.isoformat(),
                "data_do": data_do.isoformat(),
                "dni": (data_do - data_od).days + 1,
            },
        )
    return okres_id


def okresy(conn: sqlite3.Connection) -> list[OkresObrotowy]:
    _ustaw_row_factory(conn)
    return [
        _z_wiersza(w)
        for w in conn.execute(
            "SELECT * FROM okres_obrotowy ORDER BY data_od"
        ).fetchall()
    ]


class OkresNieistniejeError(RuntimeError):
    """Nie ma okresu obrotowego o tym identyfikatorze."""


def okres_po_id(conn: sqlite3.Connection, okres_id: int) -> OkresObrotowy:
    """Okres wskazany identyfikatorem — albo odmowa.

    Odmowa, a nie `None`: odczyty ksiąg (księga główna, zestawienie
    obrotów i sald) potrzebują GRANIC okresu, żeby oddzielić bilans
    otwarcia od obrotów. Bez okresu nie ma czego policzyć, więc każdy
    wołający i tak musiałby odmówić — a wtedy `None` jest tylko
    odroczeniem tej samej odmowy do miejsca, w którym gorzej widać, o
    który okres chodziło."""
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        "SELECT * FROM okres_obrotowy WHERE id = ?", (okres_id,)
    ).fetchone()
    if wiersz is None:
        raise OkresNieistniejeError(
            f"Nie ma okresu obrotowego o identyfikatorze {okres_id}. Otwarte "
            "okresy pokazuje `ksiegi okres lista`."
        )
    return _z_wiersza(wiersz)


def okres_dla_daty(conn: sqlite3.Connection, dzien: date) -> OkresObrotowy | None:
    """Okres, do którego należy dzień — albo `None`.

    `None` jest odpowiedzią PRAWDZIWĄ (nie ma takiego okresu), więc
    zwracana jest wprost. Odmowa należy do `wymagaj_okres_otwarty`, bo
    tylko wołający wie, czy brak okresu jest w jego sytuacji błędem."""
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        "SELECT * FROM okres_obrotowy WHERE data_od <= ? AND data_do >= ?",
        (dzien.isoformat(), dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def wymagaj_okres_otwarty(conn: sqlite3.Connection, dzien: date) -> OkresObrotowy:
    """Okres obejmujący dzień, pod warunkiem że jest otwarty. Inaczej
    odmowa — bez wartości zastępczej i bez zakładania okresu w locie."""
    okres = okres_dla_daty(conn, dzien)
    if okres is None:
        raise OkresNieznanyError(
            f"Dzień {dzien.isoformat()} nie należy do żadnego okresu "
            "obrotowego. Program nie zakłada okresu za właściciela — "
            "granice pierwszego roku obrotowego (który wolno połączyć z "
            "następnym) są jego decyzją. Otwórz okres obejmujący tę datę."
        )
    if okres.status == "zamkniety":
        raise OkresZamknietyError(
            f"Okres obrotowy „{okres.nazwa}” "
            f"({okres.data_od.isoformat()}–{okres.data_do.isoformat()}) jest "
            "zamknięty — nie da się w nim zaksięgować nowego dekretu. "
            "Dokument dotyczący zamkniętego okresu księguje się w okresie "
            "bieżącym."
        )
    return okres
