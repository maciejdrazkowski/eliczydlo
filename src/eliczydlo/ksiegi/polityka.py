"""Polityka rachunkowości jako wersjonowany wiersz.

Zakres stosowanych uproszczeń:

    Rekomendacja: pakiet uproszczeń jednostki małej, zapisany JAWNIE w
    jednym miejscu jako wersjonowana „polityka rachunkowości" z datą
    obowiązywania — nie rozsiany po kodzie jako domyślne zachowania.

## Dlaczego to jest tabela, a nie stała w kodzie

Każde uproszczenie jednostki małej jest ŚWIADOMĄ REZYGNACJĄ Z
INFORMACJI. Rezygnacja zapisana jako domyślne zachowanie funkcji
przestaje być widoczna: program liczy bez odroczonego podatku i nigdzie
nie mówi, że go pomija — więc po roku nikt nie umie odpowiedzieć na
pytanie, czy to była decyzja, czy przeoczenie. Wiersz z datą
obowiązywania odpowiada na oba pytania naraz: co pominięto i od kiedy.

## Dlaczego uchwała jest kolumną

`[WIEDZA]` Stosowanie uproszczeń dla jednostki mikro albo małej wymaga
uchwały organu zatwierdzającego — to jest dokument spółki, nie
ustawienie w pliku konfiguracyjnym. Program ma tę uchwałę
odnotować i ODMÓWIĆ sprawozdania w wariancie, którego uchwały nie ma,
zamiast wybierać wariant domyślnie. Dlatego `ustal` wymaga daty i
oznaczenia uchwały, a `obowiazujaca` odmawia, gdy dla dnia nie ma
żadnego wiersza — zamiast zwrócić politykę „domyślną".

## Czego ten moduł nie robi

Nie egzekwuje uproszczeń. Polityka mówi, co jednostka postanowiła; to,
czy `ksiegi.amortyzacja` wpisze stawkę bilansową równą podatkowej,
zostaje decyzją człowieka przy składniku — bo `amortyzacja_bilansowa =
'rowna_podatkowej'` jest zdaniem o zamiarze, a nie o konkretnym środku
trwałym (patrz nagłówek migracji 0035, sekcja A). Modułem, który z tej
tabeli naprawdę CZYTA, jest `ksiegi.sprawozdanie` — wariant RZiS i
numer załącznika biorą się stamtąd, nie z argumentu wywołania.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal, TypeVar

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont

ZalacznikSprawozdania = Literal["1", "4", "5"]
WariantRzis = Literal["porownawczy", "kalkulacyjny"]
OdroczonyPodatek = Literal["ustalany", "pominiety"]
AmortyzacjaBilansowa = Literal["rowna_podatkowej", "wlasna"]
Leasing = Literal["podatkowy", "bilansowy"]
RachunekPrzeplywow = Literal["sporzadzany", "pominiety"]

_KONIEC_SWIATA = "9999-12-31"


@dataclass(frozen=True)
class PolitykaRachunkowosci:
    """Jeden wiersz polityki — pakiet uproszczeń z datą obowiązywania.

    `obowiazuje_do is None` znaczy „obowiązuje nadal", nie „okres się
    nie zaczął". To jest ta sama pułapka, przed którą ostrzega komentarz
    przy `profil_podatkowy.obowiazuje_do` (migracja 0026), i tu ma tę
    samą wagę: polityka otwarta należy do każdego dnia od
    `obowiazuje_od` w przód."""

    id: int
    obowiazuje_od: date
    obowiazuje_do: date | None
    uchwala_data: date
    uchwala_oznaczenie: str
    zalacznik_sprawozdania: ZalacznikSprawozdania
    wariant_rzis: WariantRzis
    odroczony_podatek: OdroczonyPodatek
    amortyzacja_bilansowa: AmortyzacjaBilansowa
    prog_istotnosci_rmk: Decimal
    leasing: Leasing
    rachunek_przeplywow: RachunekPrzeplywow
    #: Analityka konta 405 z częścią emerytalną (B.V „w tym: emerytalne”).
    #: `None` znaczy, że nie wskazano; sprawozdanie odmawia wtedy tylko przy
    #: kwocie na koncie 405.
    konto_emerytalne: str | None
    #: Opis metod wyceny z polityki (UoR art. 10 ust. 1). `None` znaczy, że
    #: wpisu jeszcze nie ma; wtedy dokumentacja to mówi, a nie zgaduje metodę.
    metoda_wyceny: str | None = None

    @property
    def uproszczenia(self) -> tuple[str, ...]:
        """Uproszczenia zastosowane przez jednostkę, zdaniami dla
        człowieka. Lista jest KRÓTKA, gdy jednostka z niczego nie
        rezygnuje — i to jest jej cała treść: pokazuje, z czego
        zrezygnowano, a nie co ustawiono."""
        zdania: list[str] = []
        if self.odroczony_podatek == "pominiety":
            zdania.append(
                "nie ustala się aktywów ani rezerw z tytułu odroczonego "
                "podatku dochodowego"
            )
        if self.amortyzacja_bilansowa == "rowna_podatkowej":
            zdania.append("amortyzacja bilansowa równa podatkowej")
        if self.leasing == "podatkowy":
            zdania.append("leasing klasyfikowany według przepisów podatkowych")
        if self.rachunek_przeplywow == "pominiety":
            zdania.append(
                "nie sporządza się rachunku przepływów pieniężnych ani "
                "zestawienia zmian w kapitale"
            )
        zdania.append(
            "rozliczeń międzyokresowych nie tworzy się poniżej "
            f"{self.prog_istotnosci_rmk} zł"
        )
        return tuple(zdania)


#: Zbiory dopuszczalnych wartości — te same, co `CHECK` w migracji 0036.
#: Wypisane także tutaj, bo CLI potrzebuje ich jako `choices`, a odczyt
#: jako zawężenia napisu z bazy do typu. Rozjazd między tą listą a
#: schematem odbije się o `CHECK` przy zapisie i o `_dozwolona` przy
#: odczycie — czyli natychmiast, a nie przy pierwszym sprawozdaniu.
ZALACZNIKI: tuple[ZalacznikSprawozdania, ...] = ("1", "4", "5")
WARIANTY_RZIS: tuple[WariantRzis, ...] = ("porownawczy", "kalkulacyjny")
ODROCZONY_PODATEK: tuple[OdroczonyPodatek, ...] = ("ustalany", "pominiety")
AMORTYZACJA_BILANSOWA: tuple[AmortyzacjaBilansowa, ...] = (
    "rowna_podatkowej",
    "wlasna",
)
LEASING: tuple[Leasing, ...] = ("podatkowy", "bilansowy")
RACHUNEK_PRZEPLYWOW: tuple[RachunekPrzeplywow, ...] = ("sporzadzany", "pominiety")

_T = TypeVar("_T", bound=str)


def _dozwolona(wartosc: str, dozwolone: tuple[_T, ...], kolumna: str) -> _T:
    """Zawęża napis z bazy do typu, odmawiając na wartości spoza zbioru.

    To nie jest sprawdzenie „na wszelki wypadek" — pilnuje tego `CHECK`
    w migracji 0036 i wartość spoza zbioru nie ma jak trafić do tabeli.
    Jest przepisaniem tej wiedzy na typ, żeby mypy widział to samo, co
    widzi schemat, i żeby ROZJAZD między schematem a kodem (dołożona
    wartość w `CHECK`, zapomniana tutaj) padł z nazwą kolumny zamiast
    przejść niezauważony."""
    for kandydat in dozwolone:
        if wartosc == kandydat:
            return kandydat
    raise ValueError(
        f"Kolumna `{kolumna}` polityki rachunkowości ma wartość {wartosc!r}, "
        f"spoza zbioru {dozwolone}. Schemat na to nie pozwala, więc albo wiersz "
        "powstał z pominięciem więzów, albo zbiór dopuszczalnych wartości "
        "rozjechał się między migracją a kodem."
    )


def _z_wiersza(w: sqlite3.Row) -> PolitykaRachunkowosci:
    do = w["obowiazuje_do"]
    return PolitykaRachunkowosci(
        id=int(w["id"]),
        obowiazuje_od=date.fromisoformat(str(w["obowiazuje_od"])),
        obowiazuje_do=None if do is None else date.fromisoformat(str(do)),
        uchwala_data=date.fromisoformat(str(w["uchwala_data"])),
        uchwala_oznaczenie=str(w["uchwala_oznaczenie"]),
        zalacznik_sprawozdania=_dozwolona(
            str(w["zalacznik_sprawozdania"]), ZALACZNIKI, "zalacznik_sprawozdania"
        ),
        wariant_rzis=_dozwolona(
            str(w["wariant_rzis"]), WARIANTY_RZIS, "wariant_rzis"
        ),
        odroczony_podatek=_dozwolona(
            str(w["odroczony_podatek"]), ODROCZONY_PODATEK, "odroczony_podatek"
        ),
        amortyzacja_bilansowa=_dozwolona(
            str(w["amortyzacja_bilansowa"]),
            AMORTYZACJA_BILANSOWA,
            "amortyzacja_bilansowa",
        ),
        prog_istotnosci_rmk=Decimal(str(w["prog_istotnosci_rmk"])),
        leasing=_dozwolona(str(w["leasing"]), LEASING, "leasing"),
        rachunek_przeplywow=_dozwolona(
            str(w["rachunek_przeplywow"]), RACHUNEK_PRZEPLYWOW, "rachunek_przeplywow"
        ),
        konto_emerytalne=None if w["konto_emerytalne"] is None else str(w["konto_emerytalne"]),
        metoda_wyceny=None if w["metoda_wyceny"] is None else str(w["metoda_wyceny"]),
    )


def obowiazujaca_lub_brak(
    conn: sqlite3.Connection, na_dzien: date
) -> PolitykaRachunkowosci | None:
    """Polityka obowiązująca danego dnia albo `None`.

    `None` jest odpowiedzią PRAWDZIWĄ (nie ma takiej polityki), więc
    zwracana jest wprost — odmowa należy do `obowiazujaca`, bo tylko
    wołający wie, czy brak polityki jest w jego sytuacji błędem. Ekran
    ma prawo zapytać „czy jest?" bez łapania wyjątku."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        """
        SELECT * FROM polityka_rachunkowosci
         WHERE obowiazuje_od <= ?
           AND COALESCE(obowiazuje_do, ?) >= ?
        """,
        (na_dzien.isoformat(), _KONIEC_SWIATA, na_dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def obowiazujaca(conn: sqlite3.Connection, na_dzien: date) -> PolitykaRachunkowosci:
    """Polityka obowiązująca danego dnia — albo odmowa."""
    polityka = obowiazujaca_lub_brak(conn, na_dzien)
    if polityka is None:
        raise KsiegiError(
            f"Na dzień {na_dzien.isoformat()} nie ma ustalonej polityki "
            "rachunkowości. Program nie wybiera wariantu sprawozdania ani "
            "zakresu uproszczeń za jednostkę: uproszczenia jednostki małej "
            "stosuje się na podstawie uchwały organu zatwierdzającego, więc "
            "wariant przyjęty domyślnie byłby uproszczeniem, którego nikt nie "
            "uchwalił. Zapisz politykę poleceniem `ksiegi polityka ustal`.", kod="ksiegi.polityka_nieustalona"
        )
    return polityka


def historia(conn: sqlite3.Connection) -> list[PolitykaRachunkowosci]:
    """Wszystkie polityki, od najstarszej. Historia jest treścią, nie
    śmieciem: sprawozdanie za rok zamknięty ma być czytelne regułami,
    które wtedy obowiązywały."""
    conn.row_factory = sqlite3.Row
    return [
        _z_wiersza(w)
        for w in conn.execute(
            "SELECT * FROM polityka_rachunkowosci ORDER BY obowiazuje_od"
        ).fetchall()
    ]


def ustal(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    uchwala_data: date,
    uchwala_oznaczenie: str,
    zalacznik_sprawozdania: ZalacznikSprawozdania,
    wariant_rzis: WariantRzis,
    odroczony_podatek: OdroczonyPodatek,
    amortyzacja_bilansowa: AmortyzacjaBilansowa,
    prog_istotnosci_rmk: Decimal,
    leasing: Leasing,
    rachunek_przeplywow: RachunekPrzeplywow,
    konto_emerytalne: str | None = None,
    metoda_wyceny: str | None = None,
) -> int:
    """Zapisuje politykę rachunkowości obowiązującą od wskazanego dnia.

    Zmiana działa od pierwszego dnia roku obrotowego, bez względu na datę
    uchwały (UoR art. 8 ust. 2), więc uchwała może zapaść po tym dniu. Dzień
    musi być pierwszym dniem okresu obrotowego, bo tylko okres mówi, gdzie
    zaczyna się rok obrotowy.

    Poprzednia polityka, jeżeli obowiązuje w dniu `obowiazuje_od`, zostaje
    DOMKNIĘTA dniem poprzedzającym — nie nadpisana. Okresy już zamknięte mają
    zostać policzone regułami, które wtedy obowiązywały, a nadpisanie wiersza
    odbierałoby im to bez śladu (akapit „koszt cofnięcia").

    Polityka, która zaczyna się dokładnie w `obowiazuje_od` (okres jeszcze
    niezamknięty), jest ZASTĘPOWANA: poprawka pomyłkowego załącznika albo
    konta emerytalnego nie wymaga nowego dnia. Wersja sprzed zmiany trafia do
    dziennika jako `dane_przed`.

    Nowa polityka, która zaczyna się przed już istniejącymi, dostaje koniec
    dniem poprzedzającym następną.

    Odmowa, gdy jakikolwiek okres zamknięty obejmuje dzień `obowiazuje_od` lub
    późniejszy: pieczęć zamkniętego okresu wskazuje politykę po id, więc każda
    zmiana tych dni zmieniałaby zapieczętowane sprawozdanie.

    Domknięcie jest tu, a nie po stronie wołającego, bo warunek „najwyżej
    jedna polityka otwarta" pilnuje indeks `uq_polityka_rachunkowosci_
    otwarta` — wołający, który by o tym zapomniał, dostałby komunikat o
    unikalności zamiast działającego zapisu.
    """
    if not uchwala_oznaczenie.strip():
        raise NieprawidloweDaneError(
            "Polityka rachunkowości wymaga oznaczenia uchwały organu "
            "zatwierdzającego. Uproszczenia jednostki małej stosuje się na "
            "podstawie uchwały — polityka bez niej jest polityką wymyśloną "
            "przez program."
        )
    if konto_emerytalne is not None and (
        not konto_emerytalne.startswith("405.") or len(konto_emerytalne) <= 4
    ):
        raise NieprawidloweDaneError(
            f"Konto emerytalne „{konto_emerytalne}” nie jest analityką konta 405 "
            "(np. 405.EMER). Część emerytalna składki wykazuje się w analityce, "
            "bo samo konto 405 to wszystkie ubezpieczenia społeczne."
        )
    if konto_emerytalne is not None and ksiegi_plan_kont.konto(conn, konto_emerytalne) is None:
        raise NieprawidloweDaneError(
            f"Konta „{konto_emerytalne}” nie ma w planie kont. Literówka w analityce "
            "dałaby zero w wierszu „w tym: emerytalne”, a kwota składki zniknęłaby "
            "ze sprawozdania. Popraw numer albo dodaj konto poleceniem "
            "`ksiegi konto dodaj`."
        )
    if metoda_wyceny is not None and not metoda_wyceny.strip():
        raise NieprawidloweDaneError(
            "Metoda wyceny jest opisem z polityki (UoR art. 10 ust. 1). Pusty opis "
            "to brak wpisu: pomiń opcję, zamiast zapisywać pustą metodę."
        )
    if amortyzacja_bilansowa == "rowna_podatkowej":
        raise NieprawidloweDaneError(
            "Amortyzacja bilansowa równa podatkowej jest niedozwolona dla spółki "
            "kapitałowej (UoR art. 32 ust. 7 i 8 pkt 2). Zapisz wartość „wlasna”."
        )
    okres = ksiegi_model.okres_dla_daty(conn, obowiazuje_od)
    if okres is None:
        raise NieprawidloweDaneError(
            f"Na dzień {obowiazuje_od.isoformat()} nie ma okresu obrotowego, więc "
            "nie wiadomo, czy to pierwszy dzień roku obrotowego. Najpierw otwórz "
            "okres poleceniem `ksiegi okres otworz`."
        )
    if okres.data_od != obowiazuje_od:
        raise NieprawidloweDaneError(
            "Zmiana polityki obowiązuje od pierwszego dnia roku obrotowego "
            f"(UoR art. 8 ust. 2), a {obowiazuje_od.isoformat()} nie jest nim: "
            f"okres „{okres.nazwa}” zaczyna się {okres.data_od.isoformat()}. "
            "Uchwała może zapaść później, ale zmiana wchodzi od początku roku."
        )
    _wymagaj_okres_niezamkniety_od(conn, obowiazuje_od)
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        tu = conn.execute(
            "SELECT * FROM polityka_rachunkowosci WHERE obowiazuje_od = ?",
            (obowiazuje_od.isoformat(),),
        ).fetchone()
        dane_przed: dict[str, Any] | None
        if tu is not None:
            przed = _z_wiersza(tu)
            conn.execute(
                """
                UPDATE polityka_rachunkowosci
                   SET uchwala_data = ?, uchwala_oznaczenie = ?,
                       zalacznik_sprawozdania = ?, wariant_rzis = ?,
                       odroczony_podatek = ?, amortyzacja_bilansowa = ?,
                       prog_istotnosci_rmk = ?, leasing = ?,
                       rachunek_przeplywow = ?, konto_emerytalne = ?,
                       metoda_wyceny = ?
                 WHERE id = ?
                """,
                (
                    uchwala_data.isoformat(),
                    uchwala_oznaczenie.strip(),
                    zalacznik_sprawozdania,
                    wariant_rzis,
                    odroczony_podatek,
                    amortyzacja_bilansowa,
                    str(prog_istotnosci_rmk),
                    leasing,
                    rachunek_przeplywow,
                    konto_emerytalne,
                    None if metoda_wyceny is None else metoda_wyceny.strip(),
                    przed.id,
                ),
            )
            polityka_id = przed.id
            operacja = "zastapienie_polityki_rachunkowosci"
            dane_przed = _slad(przed)
        else:
            dane_przed = None
            poprzednia = conn.execute(
                "SELECT * FROM polityka_rachunkowosci "
                "WHERE obowiazuje_od < ? AND COALESCE(obowiazuje_do, ?) >= ?",
                (obowiazuje_od.isoformat(), _KONIEC_SWIATA, obowiazuje_od.isoformat()),
            ).fetchone()
            if poprzednia is not None:
                przed = _z_wiersza(poprzednia)
                koniec = date.fromordinal(obowiazuje_od.toordinal() - 1)
                conn.execute(
                    "UPDATE polityka_rachunkowosci SET obowiazuje_do = ? WHERE id = ?",
                    (koniec.isoformat(), przed.id),
                )
                dane_przed = _slad(przed)
            nastepna = conn.execute(
                "SELECT MIN(obowiazuje_od) AS od FROM polityka_rachunkowosci "
                "WHERE obowiazuje_od > ?",
                (obowiazuje_od.isoformat(),),
            ).fetchone()
            obowiazuje_do: date | None = None
            if nastepna["od"] is not None:
                obowiazuje_do = date.fromordinal(
                    date.fromisoformat(str(nastepna["od"])).toordinal() - 1
                )
            cur = conn.execute(
                """
                INSERT INTO polityka_rachunkowosci (
                    obowiazuje_od, obowiazuje_do, uchwala_data, uchwala_oznaczenie,
                    zalacznik_sprawozdania, wariant_rzis, odroczony_podatek,
                    amortyzacja_bilansowa, prog_istotnosci_rmk, leasing,
                    rachunek_przeplywow, konto_emerytalne, metoda_wyceny
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obowiazuje_od.isoformat(),
                    None if obowiazuje_do is None else obowiazuje_do.isoformat(),
                    uchwala_data.isoformat(),
                    uchwala_oznaczenie.strip(),
                    zalacznik_sprawozdania,
                    wariant_rzis,
                    odroczony_podatek,
                    amortyzacja_bilansowa,
                    str(prog_istotnosci_rmk),
                    leasing,
                    rachunek_przeplywow,
                    konto_emerytalne,
                    None if metoda_wyceny is None else metoda_wyceny.strip(),
                ),
            )
            polityka_id = db.wymagany_lastrowid(cur)
            operacja = "ustalenie_polityki_rachunkowosci"
        core_dziennik.zapisz(
            conn,
            operacja=operacja,
            encja="polityka_rachunkowosci",
            encja_id=polityka_id,
            dane_przed=dane_przed,
            dane_po=_slad(_wczytaj(conn, polityka_id)),
        )
    return polityka_id


def _wymagaj_okres_niezamkniety_od(conn: sqlite3.Connection, od: date) -> None:
    """Odmowa, gdy okres zamknięty obejmuje dzień `od` albo późniejszy.

    Zamknięcie okresu wpisuje do pieczęci `polityka_id` obowiązującej w jego
    ostatnim dniu. Polityka zmieniona wstecz od `od` zmieniłaby więc regułę,
    którą zapieczętowano, a wpis w dzienniku by tego nie pokazał.
    """
    conn.row_factory = sqlite3.Row
    zamkniety = conn.execute(
        """
        SELECT o.nazwa, o.data_do FROM okres_obrotowy AS o
         WHERE o.data_do >= ?
           AND (o.status = 'zamkniety'
                OR EXISTS (SELECT 1 FROM zamkniecie_okresu AS z WHERE z.okres_id = o.id))
         ORDER BY o.data_do
         LIMIT 1
        """,
        (od.isoformat(),),
    ).fetchone()
    if zamkniety is not None:
        raise NieprawidloweDaneError(
            f"Okres „{zamkniety['nazwa']}” jest zamknięty, a polityka od "
            f"{od.isoformat()} obejmowałaby jego dni. Sprawozdanie zamkniętego okresu "
            "liczy się regułami z pieczęci, więc zmiana wstecz zmieniłaby je bez śladu. "
            "Polityka może zacząć się dopiero od pierwszego dnia okresu, który nie jest zamknięty."
        )


def _slad(p: PolitykaRachunkowosci) -> dict[str, Any]:
    """Pełna treść wiersza polityki, do dziennika (`dane_przed` i `dane_po`)."""
    return {
        "obowiazuje_od": p.obowiazuje_od.isoformat(),
        "obowiazuje_do": None if p.obowiazuje_do is None else p.obowiazuje_do.isoformat(),
        "uchwala_data": p.uchwala_data.isoformat(),
        "uchwala_oznaczenie": p.uchwala_oznaczenie,
        "zalacznik_sprawozdania": p.zalacznik_sprawozdania,
        "wariant_rzis": p.wariant_rzis,
        "odroczony_podatek": p.odroczony_podatek,
        "amortyzacja_bilansowa": p.amortyzacja_bilansowa,
        "prog_istotnosci_rmk": str(p.prog_istotnosci_rmk),
        "leasing": p.leasing,
        "rachunek_przeplywow": p.rachunek_przeplywow,
        "konto_emerytalne": p.konto_emerytalne,
        "metoda_wyceny": p.metoda_wyceny,
    }


def _wczytaj(conn: sqlite3.Connection, polityka_id: int) -> PolitykaRachunkowosci:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM polityka_rachunkowosci WHERE id = ?", (polityka_id,)
    ).fetchone()
    return _z_wiersza(wiersz)
