"""Księga główna: zapisy konta chronologicznie, z saldem narastającym.

## Widok nad dziennikiem, nie druga kopia zapisów

Ten moduł nie ma ani jednego `INSERT`-a i nie ma żadnej własnej tabeli —
każda liczba tutaj jest policzona z `dekret` i `zapis` w chwili pytania.
To jest decyzja projektowa, a nie oszczędność: księga główna, w której
zapisy są zmaterializowane obok dziennika, ma dwa źródła prawdy i
rozjeżdża się przy pierwszym stornie, bo korekta musi wtedy trafić w
dwa miejsca i wystarczy, że raz nie trafi. Cena rozwiązania przyjętego
tu jest widoczna i przyjęta: każde zestawienie kosztuje przeliczenie.

## Które dekrety są w księgach

`model.STATUSY_W_KSIEGACH` — `zatwierdzony` i `stornowany`, nigdy
`roboczy`. Uzasadnienie każdego z trzech przy tej stałej; tutaj jedno
zdanie, które musi być widoczne z tego pliku: dekret STORNOWANY zostaje
w księgach razem ze swoimi zapisami, a storno dokłada obok kwoty ujemne
po tych samych stronach — dlatego korekta ZDEJMUJE obroty, zamiast je
podbijać.

## Znak salda

Saldo jest liczbą ZE ZNAKIEM: dodatnie znaczy saldo Wn, ujemne — saldo
Ma. Rozbicie na dwie nieujemne kolumny („saldo Wn” i „saldo Ma”) należy
do zestawienia obrotów i sald, bo dopiero tam jest potrzebne; tutaj
byłoby stratą informacji, na której stoi kotwica całego toru — saldo
narastające ostatniego wiersza księgi konta MA SIĘ RÓWNAĆ saldu tego
konta w zestawieniu, a dwie nieujemne kolumny trzeba by najpierw
odjąć od siebie, żeby to porównanie w ogóle wykonać.

## Analityka

`z_analityka=True` dolicza konta podrzędne (`200` plus `200.1122003017`
i głębiej). Domyślnie jest WYŁĄCZONA i to nie jest przeoczenie: pytanie
„co się działo na koncie 200” ma dwie różne prawdziwe odpowiedzi —
o sam poziom syntetyczny i o cały pion — a program, który wybiera jedną
za człowieka, myli go dokładnie wtedy, gdy analityka istnieje i nie
zgadza mu się suma.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.ksiegi import plan_kont
from eliczydlo.ksiegi.model import (
    STATUSY_W_KSIEGACH,
    OkresObrotowy,
    Strona,
    nr_w_dzienniku_join,
    z_groszy,
)
from eliczydlo.ksiegi.plan_kont import Konto

#: Rozwinięte raz, żeby nie budować listy znaków zapytania w każdej
#: funkcji osobno. `IN` z parametrami, nie z wklejonym napisem — nawet
#: dla stałej, bo wklejanie napisu do SQL-a jest nawykiem, a nie
#: pojedynczą decyzją.
_STATUSY_SQL = ", ".join("?" for _ in STATUSY_W_KSIEGACH)


@dataclass(frozen=True)
class WierszKsiegi:
    """Jeden zapis konta w porządku chronologicznym.

    `kwota` ujemna znaczy storno czerwone i jest wartością prawdziwą, nie
    błędem odczytu. `saldo_narastajaco` jest saldem konta PO tym wierszu,
    ze znakiem (Wn dodatnie, Ma ujemne)."""

    dekret_id: int
    #: Ciągły numer w dzienniku okresu; `None` dla bilansu otwarcia.
    numer_dekretu: int | None
    data_operacji: date
    data_zaksiegowania: date
    opis_dekretu: str
    opis_zapisu: str | None
    konto_numer: str
    strona: Strona
    kwota: Decimal
    saldo_narastajaco: Decimal
    #: Wiersz pochodzi z dekretu BĘDĄCEGO stornem (a nie z dekretu
    #: stornowanego). Kolumna istnieje po to, żeby czytający księgę
    #: widział, że ujemna kwota jest korektą, a nie pomyłką wpisu.
    storno: bool
    #: Numer i data dowodu jak na wydruku dziennika: z kartoteki albo wpisane przy księgowaniu.
    #: Pusty numer znaczy, że dowodu nie podano, a nie że go nie ma.
    numer_dowodu: str | None = None
    data_dowodu: str | None = None
    wykaz_dowodow: str | None = None


@dataclass(frozen=True)
class KsiegaKonta:
    """Księga jednego konta za odcinek czasu.

    `saldo_poczatkowe` jest saldem sprzed `od` — czyli bilansem otwarcia
    tego konta dla tego odcinka. Bez niego saldo narastające ostatniego
    wiersza nie byłoby saldem konta, tylko sumą ruchów okresu, i kotwica
    „ostatni wiersz księgi = saldo w zestawieniu” przestałaby trzymać dla
    każdego okresu poza pierwszym.

    DEKRET OTWARCIA (migracja 0035) jest tu WIERSZEM KSIĘGI, a w
    zestawieniu obrotów i sald stoi w kolumnie bilansu otwarcia. To nie
    jest rozjazd, tylko dwa różne pytania: księga konta jest zapisem
    chronologicznym i pierwszą pozycją księgi spółki JEST jej bilans
    otwarcia — wycięcie go zostawiłoby saldo, którego nie da się
    wyprowadzić z widocznych wierszy. Kotwica salda trzyma w obie
    strony, bo saldo liczy się z tych samych kwot; różnią się wyłącznie
    `obroty_wn`/`obroty_ma` niżej, i to jest różnica zamierzona."""

    konto: Konto
    od: date
    do: date
    saldo_poczatkowe: Decimal
    wiersze: tuple[WierszKsiegi, ...]
    #: Czy zapisy idą z kontami podrzędnymi (`200.<NIP>`). Plik z analityką ma inną nazwę
    #: i nagłówek niż plik bez niej, więc oba muszą to wiedzieć z samej księgi.
    z_analityka: bool = False

    @property
    def saldo_koncowe(self) -> Decimal:
        """Saldo konta na `do`. Dla konta bez ruchu w tym odcinku równe
        saldu początkowemu — konto bez obrotów nie znaczy konto bez
        salda."""
        if not self.wiersze:
            return self.saldo_poczatkowe
        return self.wiersze[-1].saldo_narastajaco

    @property
    def obroty_wn(self) -> Decimal:
        return sum(
            (w.kwota for w in self.wiersze if w.strona == "Wn"), start=Decimal("0")
        )

    @property
    def obroty_ma(self) -> Decimal:
        return sum(
            (w.kwota for w in self.wiersze if w.strona == "Ma"), start=Decimal("0")
        )


def _ustaw_row_factory(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row


def _warunek_konta(konto_numer: str, z_analityka: bool) -> tuple[str, list[str]]:
    """Fragment `WHERE` obejmujący konto — samo albo z całym pionem
    analityki pod nim.

    `LIKE` z prefiksem jest tu bezpieczny, bo numer konta składa się z
    cyfr i kropek: nie ma w nim znaku `_` ani `%`, które `LIKE` czyta
    jako wieloznaczniki. Gdyby numery kiedyś dopuściły inne znaki, ten
    warunek trzeba przepisać na porównanie prefiksu — dlatego stoi w
    jednym miejscu, a nie w każdym zapytaniu osobno."""
    if z_analityka:
        return "(z.konto_numer = ? OR z.konto_numer LIKE ?)", [
            konto_numer,
            f"{konto_numer}.%",
        ]
    return "z.konto_numer = ?", [konto_numer]


def saldo_konta(
    conn: sqlite3.Connection,
    *,
    konto_numer: str,
    na_dzien: date,
    z_analityka: bool = False,
) -> Decimal:
    """Saldo konta na dzień, ZE ZNAKIEM: dodatnie = Wn, ujemne = Ma.

    Liczone po DACIE OPERACJI, nie po dacie zaksięgowania — operacja
    gospodarcza należy do dnia, w którym zaszła, i tak samo ma być ujęta
    w saldzie. To ta sama reguła, którą `dziennik.utworz_dekret_roboczy`
    wybiera okres obrotowy; rozejście tych dwóch dałoby dekret w jednym
    okresie, a jego kwotę w saldzie innego."""
    _ustaw_row_factory(conn)
    warunek, parametry = _warunek_konta(konto_numer, z_analityka)
    wiersz = conn.execute(
        f"""
        SELECT COALESCE(SUM(
            CASE z.strona WHEN 'Wn' THEN z.kwota_grosze ELSE -z.kwota_grosze END
        ), 0) AS saldo_g
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
         WHERE d.status IN ({_STATUSY_SQL})
           AND d.data_operacji <= ?
           AND {warunek}
        """,
        (*STATUSY_W_KSIEGACH, na_dzien.isoformat(), *parametry),
    ).fetchone()
    return z_groszy(int(wiersz["saldo_g"]))


def obroty_konta(
    conn: sqlite3.Connection,
    *,
    konto_numer: str,
    od: date,
    do: date,
    z_analityka: bool = False,
) -> tuple[Decimal, Decimal]:
    """Obroty konta za odcinek `od`–`do` włącznie, jako para (Wn, Ma).

    Kwoty są sumowane ZE ZNAKIEM, więc dekret w pełni stornowany
    zostawia po sobie obroty ZEROWE, a nie podwójne. Na tym stoi cała
    wartość dowodowa zestawienia obrotów i sald."""
    _ustaw_row_factory(conn)
    warunek, parametry = _warunek_konta(konto_numer, z_analityka)
    wiersz = conn.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE z.strona WHEN 'Wn' THEN z.kwota_grosze ELSE 0 END), 0) AS wn_g,
            COALESCE(SUM(CASE z.strona WHEN 'Ma' THEN z.kwota_grosze ELSE 0 END), 0) AS ma_g
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
         WHERE d.status IN ({_STATUSY_SQL})
           AND d.data_operacji >= ?
           AND d.data_operacji <= ?
           AND {warunek}
        """,
        (*STATUSY_W_KSIEGACH, od.isoformat(), do.isoformat(), *parametry),
    ).fetchone()
    return z_groszy(int(wiersz["wn_g"])), z_groszy(int(wiersz["ma_g"]))


def ksiega_konta(
    conn: sqlite3.Connection,
    *,
    konto_numer: str,
    okres: OkresObrotowy,
    na_dzien: date | None = None,
    z_analityka: bool = False,
) -> KsiegaKonta:
    """Zapisy konta w okresie, chronologicznie, z saldem narastającym.

    Porządek jest jawny i pełny — data operacji, numer dekretu, `lp`
    zapisu — bo bez trzeciego członu dwa zapisy tego samego dekretu
    wracałyby w kolejności zależnej od planu zapytania, a saldo
    narastające jest ciągiem, nie zbiorem: przestawienie dwóch wierszy
    zmienia liczby w kolumnie salda, choć suma zostaje ta sama.

    `na_dzien` przycina odcinek od góry i domyślnie jest końcem okresu.
    Data spoza okresu jest odmawiana, a nie cicho przycinana: pytanie o
    księgę konta „w okresie 2027, na dzień 2028-03-01” nie ma jednej
    poprawnej odpowiedzi, więc program nie ma jej wybierać."""
    koniec = okres.data_do if na_dzien is None else na_dzien
    if koniec < okres.data_od or koniec > okres.data_do:
        raise NieprawidloweDaneError(
            f"Dzień {koniec.isoformat()} leży poza okresem obrotowym "
            f"„{okres.nazwa}” ({okres.data_od.isoformat()}–"
            f"{okres.data_do.isoformat()}). Wskaż dzień z tego okresu albo "
            "okres obejmujący ten dzień — księga konta liczona jest zawsze "
            "wewnątrz jednego okresu.",
            kod="ksiegi.data_poza_okresem",
        )

    konto = plan_kont.konto(conn, konto_numer)
    if konto is None:
        raise KsiegiError(
            f"W planie kont nie ma konta „{konto_numer}” — nie ma czego "
            "wypisać z księgi głównej.", kod="ksiegi.konto_nieznane"
        )

    dzien_przed = date.fromordinal(okres.data_od.toordinal() - 1)
    saldo = saldo_konta(
        conn, konto_numer=konto_numer, na_dzien=dzien_przed, z_analityka=z_analityka
    )

    _ustaw_row_factory(conn)
    warunek, parametry = _warunek_konta(konto_numer, z_analityka)
    surowe = conn.execute(
        f"""
        SELECT
            d.id                     AS dekret_id,
            nr_d.nr                  AS numer_dekretu,
            d.data_operacji          AS data_operacji,
            d.data_zaksiegowania     AS data_zaksiegowania,
            d.opis                   AS opis_dekretu,
            d.storno_do_dekretu_id   AS storno_do,
            COALESCE(dk.numer_dokumentu, dd.numer_dowodu) AS numer_dowodu,
            COALESCE(dk.data_dokumentu, dd.data_dowodu)   AS data_dowodu,
            d.wykaz_dowodow          AS wykaz_dowodow,
            z.konto_numer            AS konto_numer,
            z.strona                 AS strona,
            z.kwota_grosze           AS kwota_grosze,
            z.opis                   AS opis_zapisu
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
          {nr_w_dzienniku_join('d')}
          JOIN dekret_dowod AS dd ON dd.dekret_id = d.id
          LEFT JOIN dokument AS dk ON dk.id = d.dokument_id
         WHERE d.status IN ({_STATUSY_SQL})
           AND d.data_operacji >= ?
           AND d.data_operacji <= ?
           AND {warunek}
         ORDER BY d.data_operacji, d.numer, z.lp
        """,
        (
            *STATUSY_W_KSIEGACH,
            okres.data_od.isoformat(),
            koniec.isoformat(),
            *parametry,
        ),
    ).fetchall()

    wiersze: list[WierszKsiegi] = []
    narastajaco = saldo
    for w in surowe:
        grosze = int(w["kwota_grosze"])
        strona: Strona = "Wn" if w["strona"] == "Wn" else "Ma"
        narastajaco = narastajaco + z_groszy(grosze if strona == "Wn" else -grosze)
        wiersze.append(
            WierszKsiegi(
                dekret_id=int(w["dekret_id"]),
                numer_dekretu=None if w["numer_dekretu"] is None else int(w["numer_dekretu"]),
                data_operacji=date.fromisoformat(str(w["data_operacji"])),
                data_zaksiegowania=date.fromisoformat(str(w["data_zaksiegowania"])),
                opis_dekretu=str(w["opis_dekretu"]),
                opis_zapisu=None if w["opis_zapisu"] is None else str(w["opis_zapisu"]),
                konto_numer=str(w["konto_numer"]),
                strona=strona,
                kwota=z_groszy(grosze),
                saldo_narastajaco=narastajaco,
                storno=w["storno_do"] is not None,
                numer_dowodu=None if w["numer_dowodu"] is None else str(w["numer_dowodu"]),
                data_dowodu=None if w["data_dowodu"] is None else str(w["data_dowodu"]),
                wykaz_dowodow=None if w["wykaz_dowodow"] is None else str(w["wykaz_dowodow"]),
            )
        )

    return KsiegaKonta(
        konto=konto,
        od=okres.data_od,
        do=koniec,
        saldo_poczatkowe=saldo,
        wiersze=tuple(wiersze),
        z_analityka=z_analityka,
    )
