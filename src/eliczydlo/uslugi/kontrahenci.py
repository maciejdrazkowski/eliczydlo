"""Kompozycja „sprawdź na białej liście -> zapisz do cache".

Jedyne miejsce łączące `kontrahenci.bialalista` (sieć) z
`kontrahenci.cache` (zapis) — CLI i kreator faktur GUI (zakres
zadania punkt 3: "wynik trafia do cache, tak jak przy `kontrahenci
sprawdz`") wołają WYŁĄCZNIE tę funkcję, żeby nie mieć dwóch niezależnych
implementacji tej samej sklejki."""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

import httpx
from lxml import etree

from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core import dziennik, sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kontrahenci import bialalista, gus, vies
from eliczydlo.kontrahenci.gus import WynikGus
from eliczydlo.kontrahenci.vies import WynikVies
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.bank.przelew_zbiorczy import TytulZbiorczy
from eliczydlo.kontrahenci.cache import KontrahentCache
from eliczydlo.kursy.nbp import przelicz_na_zlote
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.kontrahenci.bialalista import (
    KomunikatKosztu,
    Platnosc,
    WynikRachunku,
    WynikWeryfikacji,
    komunikat_kosztu,
)
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    from eliczydlo.bank.dopasowanie import Obowiazek108g


def _dzis() -> date:
    """Dzisiejszy dzień dla odmowy daty z przyszłości. Osobny punkt, żeby testy mogły ustawić zegar."""
    return date.today()


def sprawdz_i_zapisz_cache(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nip: str,
    na_dzien: date | None = None,
    *,
    kontekst: Kontekst,
    client: httpx.Client | None = None,
) -> WynikWeryfikacji:
    """Sprawdza `nip` na białej liście VAT na `na_dzien` (domyślnie
    dziś) i, gdy kontrahent jest znaleziony z adresem, zapisuje go do
    `kontrahenci_cache` — DOKŁADNIE ten sam warunek co dotychczasowe CLI
    (`wynik.znaleziony and wynik.adres`). Ta sama odpowiedź z wykazu, jeśli ma
    status, zostaje zapisana na ten dzień w `status_vat_dostawcy_na_dzien`: to
    z niej art. 108g ustawy o VAT czyta status dostawcy na dzień płatności.
    Nigdy nie blokuje: błąd sieci
    albo kontrahent niezweryfikowany trafiają do `wynik.ostrzezenia`,
    nie do wyjątku."""
    with operacja(conn, kontekst):
        dzien = na_dzien or date.today()
        wynik = bialalista.sprawdz(nip, dzien, client=client)

        if wynik.znaleziony and wynik.status_vat is not None:
            kontrahenci_cache.zapisz_status_na_dzien(
                conn,
                nip=nip,
                dzien=dzien,
                status_vat=wynik.status_vat,
                request_id=wynik.request_id,
            )

        if wynik.znaleziony and wynik.adres:
            kontrahenci_cache.zapisz(
                conn,
                nip=nip,
                nazwa=wynik.nazwa,
                adres=wynik.adres,
                na_dzien=dzien,
                status_vat=wynik.status_vat,
            )

        return wynik


@dataclass(frozen=True)
class FakturaDoSprawdzenia:
    """Faktura zakupu, której nie wolno zapłacić bez sprawdzenia
    rachunku."""

    faktura_zakupu_id: int
    numer_faktury: str
    #: NIP sprzedawcy. Faktura bez NIP (import usług, WNT) ma tu pustą wartość `None` i nie ma rachunku do sprawdzenia.
    sprzedawca_nip: str
    sprzedawca_nazwa: str
    #: Brutto w walucie faktury (`waluta`).
    brutto: Decimal
    data_wystawienia: str
    #: Kod ISO waluty faktury (`PLN` dla faktury w złotych): kwoty w tekstach idą w tej walucie.
    waluta: str
    #: Brutto w złotych wg kursu NBP zapisanego na fakturze (dla PLN równe `brutto`). `None`, gdy faktura w
    #: walucie obcej nie ma kursu: program nie wie wtedy, czy transakcja przekracza 15 000 zł, i nie podaje kwoty.
    brutto_pln: Decimal | None
    #: Numer KSeF faktury albo None dla faktury spoza KSeF (np. import
    #: usług). Tytuł przelewu z art. 108g ustawy o VAT składa się tylko
    #: dla faktur z numerem; składanie jest w JEDNYM miejscu
    #: (`bank.dopasowanie.tytul_przelewu_za_fakture_zakupu`), tu tylko
    #: dane jadą do klientów.
    nr_ksef: str | None = None

    @property
    def opis_brutto(self) -> str:
        """Brutto dla człowieka: w złotych, a dla waluty obcej z walutą faktury i złotymi wg kursu
        z faktury, albo z dopiskiem, że kursu brak i kwoty w złotych nie ma."""
        if self.waluta == "PLN":
            return f"{formatuj_kwote(self.brutto)} zł"
        if self.brutto_pln is None:
            return f"{formatuj_kwote(self.brutto)} {self.waluta} (brak kursu NBP, kwoty w złotych nie ma)"
        return (
            f"{formatuj_kwote(self.brutto)} {self.waluta} "
            f"({formatuj_kwote(self.brutto_pln)} zł wg kursu NBP z faktury)"
        )


def _znormalizuj(rachunek: str) -> str:
    return "".join(z for z in rachunek if z.isdigit())


def _sprawdz_nip_sprzedawcy(conn: sqlite3.Connection, nip: str, faktura_zakupu_id: int) -> None:
    """Rachunek sprawdza się u sprzedawcy faktury. Dowód z cudzym NIP-em zapisałby się przy fakturze, której
    rachunku nie dotyczy, i zdjąłby ją z listy sprawdzeń (`faktury_wymagajace_sprawdzenia`). Odmowa idzie przed
    zapytaniem do wykazu, więc przy złym NIP-ie nie ma ani zapytania, ani wiersza `weryfikacja_rachunku`."""
    wiersz = conn.execute(
        "SELECT sprzedawca_nip FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Nie ma faktury zakupu o id={faktura_zakupu_id}.", kod="rachunek.brak_faktury"
        )
    if not wiersz[0]:
        raise NieprawidloweDaneError(
            f"Faktura id={faktura_zakupu_id} nie ma NIP sprzedawcy (import usług albo WNT), więc rachunku nie "
            "sprawdza się w wykazie MF.",
            kod="rachunek.brak_nip",
        )
    if _znormalizuj(wiersz[0]) != _znormalizuj(nip):
        raise NieprawidloweDaneError(
            f"NIP {nip} nie jest sprzedawcą faktury id={faktura_zakupu_id} "
            f"(sprzedawca: NIP {wiersz[0]}). Sprawdź rachunek dostawcy tej faktury i podaj jego NIP.",
            kod="rachunek.nip_nie_sprzedawcy",
        )


def sprawdz_rachunek_i_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nip: str,
    rachunek: str,
    *,
    kontekst: Kontekst,
    na_dzien: date | None = None,
    faktura_zakupu_id: int | None = None,
    kwota: Decimal | None = None,
    client: httpx.Client | None = None,
) -> WynikRachunku:
    """Sprawdza rachunek w wykazie MF i ZAPISUJE dowód sprawdzenia
.

    Zapis nie jest tu dodatkiem do sprawdzenia — jest jego istotą. Wykaz
    jest stanem na dany dzień i zmienia się w czasie, więc za rok jedynym
    dowodem należytej staranności będzie `request_id` zwrócony przez API
    Ministerstwa Finansów. Sprawdzenie bez zapisu formalnie się nie
    odbyło.

    Zapisywana jest także odpowiedź ODMOWNA i nieudane zapytanie —
    historia sprawdzeń ma pokazywać, co program naprawdę wiedział w dniu
    przelewu, a nie tylko przypadki wygodne."""
    with operacja(conn, kontekst):
        if faktura_zakupu_id is not None:
            _sprawdz_nip_sprzedawcy(conn, nip, faktura_zakupu_id)
        dzien = na_dzien or date.today()
        wynik = bialalista.sprawdz_rachunek(nip, rachunek, dzien, client=client)

        with transakcja(conn):
            conn.execute(
                """
                INSERT INTO weryfikacja_rachunku
                    (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia,
                     przypisany, request_id, request_datetime, blad,
                     faktura_zakupu_id, kwota_transakcji)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    nip,
                    rachunek,
                    _znormalizuj(rachunek),
                    dzien.isoformat(),
                    None if wynik.przypisany is None else int(wynik.przypisany),
                    wynik.request_id,
                    wynik.request_datetime,
                    wynik.blad,
                    faktura_zakupu_id,
                    str(kwota) if kwota is not None else None,
                ),
            )
            dziennik.zapisz(
                conn,
                operacja="weryfikacja_rachunku",
                encja="weryfikacja_rachunku",
                dane_po={
                    "nip": nip,
                    "rachunek": _znormalizuj(rachunek),
                    "przypisany": wynik.przypisany,
                    "request_id": wynik.request_id,
                    "faktura_zakupu_id": faktura_zakupu_id,
                },
            )

        return wynik


def faktury_wymagajace_sprawdzenia(
    conn: sqlite3.Connection,
    *,
    prog: Decimal | None = None,
) -> list[FakturaDoSprawdzenia]:
    """Faktury zakupu o wartości PRZEKRACZAJĄCEJ próg (ustawa mówi
    „przekraczającej 15 000 zł", więc dokładnie 15 000 zł listy
    nie trafia), dla których nie ma jeszcze
    POZYTYWNEGO sprawdzenia rachunku. Faktura w walucie bez kursu NBP trafia na listę: nie wiadomo, czy
    przekracza próg, a sprawdzenie rachunku jest wtedy bezpieczniejsze.

    Odpowiedź odmowna i nieudane zapytanie NIE zdejmują faktury z tej
    listy — sprawdzenie zakończone „nie ma go w wykazie" jest powodem,
    żeby o niej pamiętać, a nie żeby ją odhaczyć.

    Lista jest liczona z bazy, bez żadnego znacznika „sprawdzone" na
    fakturze: znacznik trzeba by utrzymywać, a wynik i tak da się
    policzyć z zapisanych dowodów.

    Próg liczy się w złotych (`_brutto_pln`): faktura w walucie obcej bez kursu
    zostaje na liście, bo nie wiadomo, czy próg przekracza."""
    if prog is None:
        prog = rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date.today())
    bez_sprawdzenia = _faktury_zakupu(
        conn,
        """
        WHERE f.sprzedawca_nip IS NOT NULL
          -- Lista dotyczy polskiego rachunku w wykazie MF: zagraniczny dostawca bez NIP nie ma czego
          -- sprawdzić, a naprawa z `--nip None` nie dałaby się wykonać.
          AND length(f.sprzedawca_nip) = 10
          AND f.sprzedawca_nip NOT GLOB '*[^0-9]*'
          AND NOT EXISTS (
                SELECT 1 FROM weryfikacja_rachunku AS w
                 WHERE w.faktura_zakupu_id = f.id AND w.przypisany = 1
          )
          -- Faktura VAT RR idzie do rolnika ryczałtowego, który nie jest podatnikiem VAT czynnym.
          -- Art. 117ba § 1 ordynacji podatkowej odpowiada tylko za dostawcę VAT czynnego, więc
          -- sprawdzenie rachunku białej listy jej nie dotyczy (jej tytuł przelewu jest w vat_rr).
          AND NOT EXISTS (
                SELECT 1 FROM faktura_rr AS r
                 WHERE r.faktura_zakupu_wystawienia_id = f.id
          )
        """,
        (),
    )
    return [f for f in bez_sprawdzenia if f.brutto_pln is None or f.brutto_pln > prog]


def _brutto_pln(brutto: Decimal, waluta: str, kurs_nbp: str | None) -> Decimal | None:
    """Brutto w złotych. PLN bez przeliczenia; walutę obcą kursem zapisanym na fakturze, czyli tym samym, który
    daje netto w KPiR (art. 11a ust. 2 PIT), do grosza. Bez kursu `None`: program nie zgaduje progu ani kwoty."""
    if waluta == "PLN":
        return brutto
    if not kurs_nbp:
        return None
    return przelicz_na_zlote(brutto, Decimal(kurs_nbp.replace(",", ".")))


def _faktury_zakupu(
    conn: sqlite3.Connection, warunek_sql: str, parametry: tuple[object, ...]
) -> list[FakturaDoSprawdzenia]:
    """Faktury zakupu spełniające `warunek_sql` (fragment `WHERE`, albo pusty), od najstarszej."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            "SELECT f.id, f.numer_faktury, f.sprzedawca_nip, f.sprzedawca_nazwa, "
            "f.brutto, f.waluta, f.kurs_nbp, f.data_wystawienia, "
            "CASE WHEN f.zrodlo = 'ksef' THEN f.nr_ksef END AS nr_ksef "
            "FROM faktura_zakupu AS f " + warunek_sql + " ORDER BY f.data_wystawienia, f.id",
            parametry,
        ).fetchall()
    finally:
        conn.row_factory = poprzednie

    return [
        FakturaDoSprawdzenia(
            faktura_zakupu_id=w["id"],
            numer_faktury=w["numer_faktury"],
            sprzedawca_nip=w["sprzedawca_nip"],
            sprzedawca_nazwa=w["sprzedawca_nazwa"] or "",
            brutto=Decimal(str(w["brutto"])),
            data_wystawienia=w["data_wystawienia"],
            waluta=w["waluta"],
            brutto_pln=_brutto_pln(Decimal(str(w["brutto"])), w["waluta"], w["kurs_nbp"]),
            nr_ksef=w["nr_ksef"],
        )
        for w in wiersze
    ]


def faktury_do_zaplaty(conn: sqlite3.Connection) -> list[FakturaDoSprawdzenia]:
    """Wszystkie faktury zakupu, bez progu kwotowego i bez warunku sprawdzenia rachunku. Art. 108g ustawy
    o VAT nie ma progu, a pozytywne sprawdzenie z innego dnia nie zmienia tego, czy płatność jest zlecona.
    `do_zaplaty` odsiewa zapłacone, dla których skutek kosztowy już nie wchodzi w grę; próg, sprawdzenie i
    zapłacenie są oznaczeniami przy fakturze (`PlatnoscDoZaplaty`)."""
    # Faktura VAT RR ma własny tor (tytuł przelewu w `vat_rr`), więc na tę listę nie wchodzi.
    return _faktury_zakupu(
        conn,
        """
        WHERE NOT EXISTS (
            SELECT 1 FROM faktura_rr AS r
             WHERE r.faktura_zakupu_id = f.id OR r.faktura_zakupu_wystawienia_id = f.id
        )
        """,
        (),
    )


def faktury_do_sprawdzenia_rachunku(
    conn: sqlite3.Connection, *, prog: Decimal | None = None
) -> list[FakturaDoSprawdzenia]:
    """Faktury, których wartość przekracza próg, czyli takie, przy których sprawdzenie
    rachunku jest obowiązkowe. Faktura z pozytywnym sprawdzeniem z innego dnia tu zostaje:
    rachunek można sprawdzić ponownie w dniu zlecenia przelewu."""
    if prog is None:
        prog = rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date.today())
    # Faktura bez NIP sprzedawcy nie ma rachunku do sprawdzenia w wykazie MF, więc obowiązku sprawdzenia nie ma.
    return [
        f
        for f in faktury_do_zaplaty(conn)
        if f.sprzedawca_nip is not None and (f.brutto_pln is None or f.brutto_pln > prog)
    ]


@dataclass(frozen=True)
class WpisWeryfikacji:
    """Jedno sprawdzenie z `weryfikacja_rachunku` — panel „Historia
    weryfikacji na białej liście VAT" i pole „Ostatnie sprawdzenie"
    ekranu „Kartoteki > Rachunki bankowe".

    `przypisany` ma te same trzy stany co kolumna bazy (patrz migracja
    0018): `True` — rachunek w wykazie, `False` — rachunku nie ma w
    wykazie, `None` — nie udało się zapytać (awaria sieci/API), nigdy
    mylone z odmową."""

    data_sprawdzenia: str
    przypisany: bool | None
    request_id: str | None
    blad: str | None


def historia_weryfikacji_rachunku(
    conn: sqlite3.Connection, *, nip: str, rachunek: str
) -> tuple[WpisWeryfikacji, ...]:
    """Historia sprawdzeń pary (nip, rachunek) w wykazie MF, najnowsze
    pierwsze — czysty odczyt z `weryfikacja_rachunku` (tabela i indeks
    `idx_weryfikacja_rachunku_nip` z migracji 0018 już istnieją; brakowało
    wyłącznie odczytu,, „Brakujące funkcje warstwy
    usług"). Nic nie mutuje, nie woła żadnej usługi zewnętrznej.

    `rachunek` jest normalizowany tak samo jak przy zapisie
    (`sprawdz_rachunek_i_zapisz`), żeby wyszukanie trafiało niezależnie
    od tego, czy ktoś wpisał numer ze spacjami czy z prefiksem `PL`."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            """
            SELECT data_sprawdzenia, przypisany, request_id, blad
              FROM weryfikacja_rachunku
             WHERE nip = ? AND rachunek_znormalizowany = ?
             ORDER BY data_sprawdzenia DESC, id DESC
            """,
            (nip, _znormalizuj(rachunek)),
        ).fetchall()
    finally:
        conn.row_factory = poprzednie

    return tuple(
        WpisWeryfikacji(
            data_sprawdzenia=w["data_sprawdzenia"],
            przypisany=None if w["przypisany"] is None else bool(w["przypisany"]),
            request_id=w["request_id"],
            blad=w["blad"],
        )
        for w in wiersze
    )


def liczniki_bialej_listy(
    conn: sqlite3.Connection, *, okres: str
) -> tuple[int, int, int]:
    """Trzy liczniki kafla „Biała lista VAT" ekranu VAT/JPK. Zwraca
    `(sprawdzone, ostrzeżenie,
    niesprawdzone)` — faktury zakupu powyżej progu `PROG_WERYFIKACJI_
    RACHUNKU`, wystawione w miesiącu `okres` ('RRRR-MM').

    Ten sam próg i ten sam zbiór faktur co `faktury_wymagajace_
    sprawdzenia` (tylko ograniczony do jednego miesiąca) — ta funkcja
    dzieli jego DOPEŁNIENIE („brak pozytywnego sprawdzenia") na dwa,
    zamiast traktować je jak jedną kategorię:

    - **sprawdzone** — jest sprawdzenie z `przypisany = 1` (rachunek w
      wykazie);
    - **ostrzeżenie** — nie ma pozytywnego, ale jest choć jedno z
      `przypisany = 0` (rachunku NIE MA w wykazie — realny wynik
      negatywny, nie brak wiedzy);
    - **niesprawdzone** — ani jednego, ani drugiego: żadnej próby, albo
      wyłącznie próby nieudane (`przypisany IS NULL`, awaria sieci/API).
      Awaria NIE ląduje w „ostrzeżenie" — to ten sam trzeci stan i to
      samo rozróżnienie co `uslugi.bank.wiersze_rachunkow`
      brak wiedzy nigdy nie jest
      mylony z odmową.

    `faktura_zakupu.data_wystawienia` jest `NOT NULL` (migracja 0009),
    więc — inaczej niż przy `ksef.proba.otwarte_proby` —
    nie ma tu przypadku „brak daty" do rozstrzygania: filtr okresu jest
    prosty."""
    prog = rejestr_regul.wartosc(
        rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI,
        date(int(okres[:4]), int(okres[5:7]), 1),
    )
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            """
            SELECT
                f.brutto, f.waluta, f.kurs_nbp,
                EXISTS (
                    SELECT 1 FROM weryfikacja_rachunku AS w
                     WHERE w.faktura_zakupu_id = f.id AND w.przypisany = 1
                ) AS ma_pozytywne,
                EXISTS (
                    SELECT 1 FROM weryfikacja_rachunku AS w
                     WHERE w.faktura_zakupu_id = f.id AND w.przypisany = 0
                ) AS ma_negatywne
            FROM faktura_zakupu AS f
            WHERE substr(f.data_wystawienia, 1, 7) = ?
            """,
            (okres,),
        ).fetchall()
    finally:
        conn.row_factory = poprzednie

    # Próg w złotych, tak jak w `faktury_wymagajace_sprawdzenia`: bez kursu faktura liczy się jak ponad próg.
    brutto_pln = [_brutto_pln(Decimal(str(w["brutto"])), w["waluta"], w["kurs_nbp"]) for w in wiersze]
    wiersze = [w for w, kwota in zip(wiersze, brutto_pln) if kwota is None or kwota > prog]

    sprawdzone = sum(1 for w in wiersze if w["ma_pozytywne"])
    ostrzezenie = sum(
        1 for w in wiersze if not w["ma_pozytywne"] and w["ma_negatywne"]
    )
    niesprawdzone = len(wiersze) - sprawdzone - ostrzezenie
    return (sprawdzone, ostrzezenie, niesprawdzone)


@dataclass(frozen=True)
class RachunekKontrahenta:
    """Jeden rachunek kontrahenta, jaki program KIEDYKOLWIEK sprawdził
    na białej liście VAT — NAJŚWIEŻSZY wynik dla tej pary (nip,
    rachunek). Pełną historię tej samej pary daje osobno
    `historia_weryfikacji_rachunku` (panel szczegółów jednego
    kontrahenta); ta klasa jest wierszem przeglądu WSZYSTKICH
    kontrahentów naraz.

    `stan` używa DOKŁADNIE tego samego słownika co `uslugi.bank.
    WierszRachunku.biala_lista_status` (ta sama tabela
    `weryfikacja_rachunku`) — świadomie powtórzonego tu, nie
    zaimportowanego, bo `uslugi.kontrahenci` i `uslugi.bank` opisują
    dwie różne kartoteki (kontrahentów i rachunków własnych/firmy) i
    nie mają być od siebie zależne: `'zweryfikowany'` — rachunek w
    wykazie; `'poza_weryfikacja'` — rachunku NIE MA w wykazie (dowód,
    nie brak wiedzy); `'niesprawdzony'` — zapytanie się nie udało
    (`przypisany IS NULL`, awaria sieci/API), NIGDY mylone z odmową.

    `data_sprawdzenia` jest ustawiona zawsze, gdy jakakolwiek próba się
    odbyła — także nieudana. Rachunek w ogóle nieobecny w tej klasie
    (brak wiersza w `RachunekKontrahenta` dla niego) to jedyny sposób
    wyrażenia „nigdy nie próbowano"; pusta krotka `rachunki` na
    `WierszKontrahenta` jest odpowiednikiem dla całego kontrahenta."""

    rachunek: str
    stan: str
    data_sprawdzenia: str


@dataclass(frozen=True)
class WierszKontrahenta:
    """Jeden wiersz zbiorczego przeglądu kontrahentów — ekran
    Kontrahenci: wszyscy kontrahenci z ich rachunkami i stanem
    weryfikacji na białej liście VAT.

    `rachunki` bywa PUSTA. To NIE znaczy „rachunki poza wykazem" ani
    „zero rachunków" — znaczy „program nigdy nie sprawdził ŻADNEGO
    rachunku tego kontrahenta na białej liście", czyli BRAK WIEDZY, nie
    negatywny wynik. Ta sama zasada co przy `WierszRachunku.
    wlasciciel_nip`/`waluta` i `_faktura_nalezy_do_
    okresu`: nieznane ma zostać nazwane wprost, nigdy
    podstawione zerem albo zgadniętą wartością."""

    nip: str
    nazwa: str | None
    adres: str
    status_vat: str | None
    rachunki: tuple[RachunekKontrahenta, ...]


def wiersze_kontrahentow(conn: sqlite3.Connection) -> tuple[WierszKontrahenta, ...]:
    """Zbiorczy przegląd kontrahentów z ich rachunkami i stanem
    weryfikacji na białej liście VAT (`historia_weryfikacji_rachunku` daje historię
    JEDNEJ pary nip+rachunek; ta funkcja daje wszystkich kontrahentów
    naraz, z najświeższym stanem KAŻDEGO ich rachunku).

    Kontrahenci pochodzą z `kontrahenci.cache.wszyscy` — dokładnie ten
    sam zbiór, który dziś zasila ekran Kontrahenci (`cache.wszyscy`,
    docstring: „ekran Kontrahenci GUI"). Rachunek sprawdzony dla NIP-u,
    który nigdy nie trafił do `kontrahenci_cache` (np. sprawdzenie
    wywołane wprost z faktury, bez uprzedniego `kontrahenci sprawdz`),
    dopisuje wiersz także dla NIP-u spoza kartoteki `cache`, jeśli miał sprawdzony rachunek
    (`weryfikacja_rachunku`), z pustą nazwą i adresem.

    BEZ paginacji (`limit`/`offset`) — świadoma decyzja, nie
    przeoczenie. Kartoteka kontrahentów jednoosobowej działalności to
    dziesiątki wierszy, nie tysiące, a sąsiednia funkcja tego samego
    ekranu (`kontrahenci.cache.wszyscy`) też jej nie ma — dokładanie
    limit/offset na zapas byłoby złożonością bez pokrycia w realnej
    skali danych. Gdy skala kiedyś się zmieni, dołożenie paginacji do
    jednej funkcji odczytu jest tanie; jej przedwczesna obecność
    wszędzie nie jest.

    Czysty odczyt: nic nie mutuje, nie woła żadnej usługi zewnętrznej."""
    kontrahenci = kontrahenci_cache.wszyscy(conn)

    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            """
            SELECT w.nip, w.rachunek, w.rachunek_znormalizowany,
                   w.data_sprawdzenia, w.przypisany
              FROM weryfikacja_rachunku AS w
             WHERE w.id = (
                       SELECT w2.id
                         FROM weryfikacja_rachunku AS w2
                        WHERE w2.nip = w.nip
                          AND w2.rachunek_znormalizowany = w.rachunek_znormalizowany
                        ORDER BY w2.data_sprawdzenia DESC, w2.id DESC
                        LIMIT 1
                   )
             ORDER BY w.nip, w.rachunek_znormalizowany
            """
        ).fetchall()
    finally:
        conn.row_factory = poprzednie

    rachunki_wg_nip: dict[str, list[RachunekKontrahenta]] = {}
    for w in wiersze:
        if w["przypisany"] is None:
            stan = "niesprawdzony"
        elif w["przypisany"]:
            stan = "zweryfikowany"
        else:
            stan = "poza_weryfikacja"
        rachunki_wg_nip.setdefault(w["nip"], []).append(
            RachunekKontrahenta(
                rachunek=w["rachunek"],
                stan=stan,
                data_sprawdzenia=w["data_sprawdzenia"],
            )
        )

    wiersze_kartoteki = tuple(
        WierszKontrahenta(
            nip=k.nip,
            nazwa=k.nazwa,
            adres=k.adres,
            status_vat=k.status_vat,
            rachunki=tuple(rachunki_wg_nip.get(k.nip, [])),
        )
        for k in kontrahenci
    )
    # Rachunek sprawdzony przy fakturze, której NIP nie ma w kartotece, też jest wiersz: bez tego potwierdzony
    # rachunek znika z ekranu, a historia nie ma po czym wejść. Taki wiersz nie ma nazwy ani adresu.
    znane = {k.nip for k in kontrahenci}
    spoza_kartoteki = tuple(
        WierszKontrahenta(nip=nip, nazwa=None, adres="", status_vat=None, rachunki=tuple(rachunki_wg_nip[nip]))
        for nip in sorted(rachunki_wg_nip)
        if nip not in znane
    )
    return wiersze_kartoteki + spoza_kartoteki


def sprawdz_gus_i_zapisz_cache(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    nip: str,
    *,
    srodowisko: str = gus.SRODOWISKO_TEST,
    kontekst: Kontekst,
    client: httpx.Client | None = None,
) -> WynikGus:
    """Sprawdza kontrahenta w REGON (BIR1) i, gdy podmiot jest znaleziony
    z adresem, zapisuje go do `kontrahenci_cache` — tę samą sklejkę, co
    biała lista (`sprawdz_i_zapisz_cache`), więc cache ma jedno źródło
    prawdy o tym, skąd wzięły się nazwa i adres.

    Zapis dotyczy wyłącznie środowiska `prod`. Wynik ze środowiska testowego
    jest tylko zwracany do wyświetlenia i nigdy nie nadpisuje danych kontrahenta.

    Status VAT w cache należy do białej listy, GUS go nie zna: przy
    nadpisaniu wpisu przechodzi dotychczasowy status, żeby sprawdzenie
    w REGONIE nie wymazało wiedzy z białej listy.

    Klucz produkcyjny czytany z sekretów PRZED zapytaniem — brak klucza
    to odmowa (`SekretyError` z `kontrahenci.gus`), nigdy puste wyniki.
    Sprawdzenie z usługi testowej GUS nie potrzebuje sekretu (klucz
    publiczny dokumentacji). Błąd sieci nie przerywa: wynik niesie
    `blad`, sprawdzenie kontrahenta ostrzega, nie blokuje."""
    czysty = gus.znormalizuj_nip(nip)
    if not czysty:
        raise NieprawidloweDaneError(
            "Podaj NIP przed sprawdzeniem w GUS.", kod="kontrahenci.gus_brak_nip"
        )
    # Klucz użytkownika czytany z sekretów WYŁĄCZNIE dla środowiska
    # produkcyjnego: sprawdzenie testowe ma działać kluczem publicznym
    # dokumentacji na każdej maszynie, także bez `[sekrety] zrodlo` w
    # configu (odczyt sekretu bez wskazanego źródła to odmowa
    # `KonfiguracjaError`, co odebrałoby domyślne środowisko — decyzja
    # właściciela: domyślnie test, prod na żądanie). Produkcyjny klucz
    # nigdy nie pochodzi z configu.
    if srodowisko == gus.SRODOWISKO_PROD:
        klucz = sekrety.wczytaj_klucz_gus(cfg)
    else:
        klucz = None
    with operacja(conn, kontekst):
        wynik = gus.sprawdz(czysty, srodowisko=srodowisko, klucz=klucz, client=client)

        # Dane z rejestru testowego nie są prawdą o kontrahencie: zapis do cache
        # (z którego JPK_PKPiR bierze K_5A i K_5B) wyłącznie dla produkcji.
        if srodowisko == gus.SRODOWISKO_PROD and wynik.znaleziony and wynik.adres:
            poprzedni = kontrahenci_cache.pobierz(conn, czysty)
            kontrahenci_cache.zapisz(
                conn,
                nip=czysty,
                nazwa=wynik.nazwa,
                adres=wynik.adres,
                status_vat=poprzedni.status_vat if poprzedni else None,
            )

        dziennik.zapisz(
            conn,
            operacja="sprawdzenie_gus",
            encja="kontrahenci_cache",
            encja_id=None,
            dane_przed=None,
            dane_po={
                "nip": czysty,
                "srodowisko": srodowisko,
                "znaleziony": wynik.znaleziony,
                "regon": wynik.regon,
                "blad": wynik.blad,
            },
        )
        return wynik


def sprawdz_vies(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kod_vat: str,
    *,
    kontekst: Kontekst,
    client: httpx.Client | None = None,
) -> WynikVies:
    """Sprawdza numer VAT UE w VIES i zapisuje dowód sprawdzenia w
    dzienniku zdarzeń. Stawka 0 % z art. 42 ust. 1 pkt 1 ustawy o VAT
    wymaga potwierdzenia rejestracji nabywcy; bez zapisanego wyniku z
    datą sprawdzenie formalnie się nie odbyło, więc zapisywana jest
    także odpowiedź odmowna i nieudane zapytanie."""
    with operacja(conn, kontekst):
        wynik = vies.sprawdz(kod_vat, nip_pytajacego=cfg.firma_nip, client=client)
        dziennik.zapisz(
            conn,
            operacja="sprawdzenie_vies",
            encja="kontrahenci",
            encja_id=None,
            dane_przed=None,
            dane_po={
                "kod_vat": wynik.kod_vat,
                "wazny": wynik.wazny,
                "numer_referencyjny": wynik.numer_referencyjny,
                "data_sprawdzenia": wynik.data_sprawdzenia,
                "nazwa": wynik.nazwa,
                "blad": wynik.blad,
            },
        )
        return wynik

@dataclass(frozen=True)
class OstrzezenieZaplaty:
    """Jedno ostrzeżenie PRZED zapłatą nieopłaconej faktury zakupu:
    `spoza_wykazu` — najświeższe sprawdzenie rachunku w wykazie MF dało
    wynik odmowny; `inny_rachunek` — rachunek z dokumentu faktury różni
    się od rachunków, na które płacono temu samemu sprzedawcy wcześniej.
    Ostrzeżenie, nie blokada: sprzedawca może mieć nowy rachunek albo
    kilka rachunków, rozstrzyga człowiek."""

    rodzaj: str
    faktura_zakupu_id: int
    numer_faktury: str
    sprzedawca_nip: str
    sprzedawca_nazwa: str
    brutto: Decimal
    waluta: str
    rachunek: str
    #: Tylko dla `inny_rachunek`: rachunek poprzedniej płatności.
    rachunek_poprzedni: str | None = None


#: Zakres skrzynki zakupów: faktury zakupu wystawione w tym oknie. Starsza
#: nieopłacona faktura to zwykle zaległość albo zapłata poza wyciągiem
#: (gotówka, karta), której program nie widzi; ostrzeżenie przed przelewem
#: dotyczy faktur, które dopiero mają zostać zapłacone.
OKNO_ZAKUPOW_MIESIACE = 12

_GROSZ = Decimal("0.01")

def rachunki_faktury_zakupu(
    conn: sqlite3.Connection, faktura_zakupu_id: int
) -> tuple[str, ...]:
    """Rachunki sprzedawcy prosto z DOKUMENTU faktury zakupu (elementy
    FA `Platnosc/RachunekBankowy/NrRB`), znormalizowane do samych cyfr
    tak samo jak przy zapisie sprawdzenia (`weryfikacja_rachunku`
    .rachunek_znormalizowany). Schemat FA dopuszcza do stu rachunków,
    a wersje schematu różnią się przestrzenią nazw, więc czytanie po
    nazwach lokalnych. Faktura bez pliku XML albo bez elementu
    `Platnosc` daje pustą krotkę: brak wiedzy, nigdy zgadywanie."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT sciezka_xml FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None or not wiersz["sciezka_xml"]:
        return ()
    # Dokument dostawcy z zewnątrz: bez rozwiązywania encji i bez sieci
    # (ten sam parser co `jpk/podglad.py`).
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        drzewo = etree.parse(str(wiersz["sciezka_xml"]), parser)
    except (OSError, etree.XMLSyntaxError):
        return ()
    rachunki = []
    for element in drzewo.findall(
        ".//{*}Platnosc/{*}RachunekBankowy/{*}NrRB"
    ):
        numer = "".join(
            znak for znak in (element.text or "") if znak.isdigit()
        )
        if numer:
            rachunki.append(numer)
    return tuple(rachunki)


def _najnowsze_sprawdzenie(
    conn: sqlite3.Connection, nip: str, rachunek: str
) -> sqlite3.Row | None:
    """Najnowsze sprawdzenie z odpowiedzią wykazu. Wpis z awarii (`przypisany` NULL) nie mówi nic o rachunku,
    więc nie przesłania wcześniejszej odmowy ani zgody."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz: sqlite3.Row | None = conn.execute(
            "SELECT przypisany FROM weryfikacja_rachunku "
            "WHERE nip = ? AND rachunek_znormalizowany = ? AND przypisany IS NOT NULL "
            "ORDER BY data_sprawdzenia DESC, id DESC LIMIT 1",
            (nip, rachunek),
        ).fetchone()
        return wiersz
    finally:
        conn.row_factory = poprzednie


def _rachunki_poprzedniej_platnosci(
    conn: sqlite3.Connection, nip: str
) -> frozenset[str]:
    """Zestaw rachunków, na które program WIE, że płacono temu sprzedawcy: rachunek z każdej pozycji wyciągu
    z ujemną kwotą przypiętej do jego faktury (przelew wyszedł tam, gdzie wskazuje wyciąg) oraz rachunki z
    dokumentów wszystkich jego opłaconych faktur (`wyciag_pozycja.faktura_zakupu_id`). Dostawca z kilkoma
    rachunkami (np. zwykłym i VAT) ma wszystkie w zestawie, więc nowy rachunek jest „inny" tylko wtedy, gdy nie należy
    do żadnego ze starych. Faktura bez dokumentu XML wnosi tylko rachunek z wyciągu;
    pusty zestaw znaczy brak wiedzy, nie zgadywanie."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        pozycje = conn.execute(
            "SELECT w.faktura_zakupu_id, w.kwota, w.kontrahent_rachunek FROM wyciag_pozycja AS w "
            "JOIN faktura_zakupu AS f ON f.id = w.faktura_zakupu_id "
            "WHERE f.sprzedawca_nip = ?",
            (nip,),
        ).fetchall()
    finally:
        conn.row_factory = poprzednie
    znane: set[str] = set()
    faktury: set[int] = set()
    for w in pozycje:
        faktury.add(int(w["faktura_zakupu_id"]))
        if Decimal(w["kwota"]) < 0:
            znane.add(_znormalizuj(w["kontrahent_rachunek"] or ""))
    znane.discard("")
    for faktura_id in sorted(faktury):
        znane.update(rachunki_faktury_zakupu(conn, faktura_id))
    return frozenset(znane)


def _od_miesiecy_wstecz(dzisiaj: date, miesiace: int) -> date:
    """Dzień sprzed `miesiace` pełnych miesięcy kalendarzowych. Dzień obcinany
    do długości miesiąca docelowego (29 lutego w roku bez tego dnia → 28),
    więc okno to dokładnie 12 miesięcy, a nie 12 razy 31 dni."""
    rok, miesiac = divmod(dzisiaj.year * 12 + dzisiaj.month - 1 - miesiace, 12)
    miesiac += 1
    ostatni = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, min(dzisiaj.day, ostatni))


def ostrzezenia_przed_zaplata_zakupow(
    conn: sqlite3.Connection, dzisiaj: date | None = None
) -> tuple[OstrzezenieZaplaty, ...]:
    """Faktury zakupu NIEOPLACONE (bez pozycji wyciągu), których rachunek
    z dokumentu ma odmowne sprawdzenie w wykazie MF albo różni się od
    rachunków, na które płacono temu sprzedawcy. Zapłata jest
    krokiem nieodwracalnym, więc ostrzeżenie ma przyjść PRZED przelewem,
    niezależnie od progu 15 000 zł: fałszywy rachunek kosztuje pieniądze
    także poniżej progu kosztu z art. 22p."""
    if dzisiaj is None:
        dzisiaj = date.today()
    od = _od_miesiecy_wstecz(dzisiaj, OKNO_ZAKUPOW_MIESIACE).isoformat()
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        # Ten sam predykat „nieopłacona" co `prognoza_gotowki._zakupy_prognozy`:
        # bez pozycji wyciągu i bez pominięcia.
        nieoplacone = conn.execute(
            "SELECT f.id, f.numer_faktury, f.sprzedawca_nip, f.sprzedawca_nazwa, f.brutto, f.waluta "
            "FROM faktura_zakupu AS f "
            "WHERE f.data_wystawienia >= ? "
            "  AND NOT EXISTS (SELECT 1 FROM wyciag_pozycja AS w "
            "                   WHERE w.faktura_zakupu_id = f.id) "
            "  AND NOT EXISTS (SELECT 1 FROM pominiecie_faktury_zakupu AS p "
            "                   WHERE p.faktura_zakupu_id = f.id) "
            "ORDER BY f.data_wystawienia, f.id",
            (od,),
        ).fetchall()
    finally:
        conn.row_factory = poprzednie
    ostrzezenia: list[OstrzezenieZaplaty] = []
    # Zestaw rachunków poprzedniej płatności liczony raz na sprzedawcę:
    # bez tego każda faktura z tym samym NIP czytałaby pliki od nowa.
    poprzednie_rachunki: dict[str, frozenset[str]] = {}
    for f in nieoplacone:
        for rachunek in rachunki_faktury_zakupu(conn, f["id"]):
            sprawdzenie = _najnowsze_sprawdzenie(conn, f["sprzedawca_nip"], rachunek)
            if sprawdzenie is not None and sprawdzenie["przypisany"] == 0:
                ostrzezenia.append(
                    OstrzezenieZaplaty(
                        rodzaj="spoza_wykazu",
                        faktura_zakupu_id=f["id"],
                        numer_faktury=f["numer_faktury"],
                        sprzedawca_nip=f["sprzedawca_nip"],
                        sprzedawca_nazwa=f["sprzedawca_nazwa"] or "",
                        brutto=Decimal(str(f["brutto"])),
                        waluta=f["waluta"],
                        rachunek=rachunek,
                    )
                )
                continue
            nip = f["sprzedawca_nip"]
            if nip not in poprzednie_rachunki:
                poprzednie_rachunki[nip] = _rachunki_poprzedniej_platnosci(conn, nip)
            znane = poprzednie_rachunki[nip]
            if znane and rachunek not in znane:
                ostrzezenia.append(
                    OstrzezenieZaplaty(
                        rodzaj="inny_rachunek",
                        faktura_zakupu_id=f["id"],
                        numer_faktury=f["numer_faktury"],
                        sprzedawca_nip=nip,
                        sprzedawca_nazwa=f["sprzedawca_nazwa"] or "",
                        brutto=Decimal(str(f["brutto"])),
                        waluta=f["waluta"],
                        rachunek=rachunek,
                        rachunek_poprzedni=", ".join(sorted(znane)),
                    )
                )
    return tuple(ostrzezenia)

def zapisz_zawiadomienie_zaw_nr(
    conn: sqlite3.Connection,
    *,
    nip: str,
    rachunek: str,
    data_zlozenia: date,
    kontekst: Kontekst,
) -> None:
    """Zapisuje fakt złożenia zawiadomienia ZAW-NR dla pary (NIP, rachunek).

    Bez zapisu program nie wie o złożonym zawiadomieniu i wykluczałby koszt
    z zapłat, które zostały przywrócone. Zawiadomienie wiąże się z zapłatą
    przez datę zlecenia przelewu (`komunikat_kosztu_faktury`)."""
    numer = _znormalizuj(rachunek)
    if not nip or len(nip) != 10 or not nip.isdigit():
        raise NieprawidloweDaneError(
            f"NIP {nip!r} nie ma 10 cyfr.", kod="kontrahent.zle_dane"
        )
    if len(numer) != 26:
        raise NieprawidloweDaneError(
            f"Rachunek {rachunek!r} nie jest numerem NRB z 26 cyframi.",
            kod="kontrahent.zle_dane",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "INSERT INTO zawiadomienie_zaw_nr "
                "(nip, rachunek_znormalizowany, data_zlozenia) VALUES (?, ?, ?)",
                (nip, numer, data_zlozenia.isoformat()),
            )
            dziennik.zapisz(
                conn,
                operacja="zawiadomienie_zaw_nr",
                encja="zawiadomienie_zaw_nr",
                dane_po={
                    "nip": nip,
                    "rachunek": numer,
                    "data_zlozenia": data_zlozenia.isoformat(),
                },
            )


def zapisz_zaplate_bez_rachunku(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    data: date,
    kwota_tekst: str,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> Decimal:
    """Zapisuje zapłatę faktury zakupu bez rachunku płatniczego (gotówka).

    Taka zapłata nie przechodzi przez wyciąg, więc bez tego zapisu program
    liczyłby fakturę jako nieopłaconą. Kwota przychodzi jako napis, bo okno
    i strona nie importują `decimal`; zwraca zapisaną wartość, żeby wołający
    pokazał ją bez ponownego parsowania.

    Odmawia, gdy suma zapłat tej faktury przekroczyłaby brutto w złotych albo gdy dzień zapłaty
    jest późniejszy niż `dzisiaj` (domyślnie dziś). Brutto w walucie bez kursu NBP program nie zna."""
    kwota = _kwota_zaplaty(kwota_tekst)
    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura = conn.execute(
                "SELECT brutto, waluta, kurs_nbp FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
            ).fetchone()
            if faktura is None:
                raise NieprawidloweDaneError(
                    f"Nie ma faktury zakupu o id={faktura_zakupu_id}.",
                    kod="zaplata.brak_faktury",
                )
            if data > (_dzis() if dzisiaj is None else dzisiaj):
                raise NieprawidloweDaneError(
                    f"Zapłata z dnia {data.isoformat()} jest z przyszłości. Wpisz dzień, w którym zapłacono.",
                    kod="zaplata.data_z_przyszlosci",
                )
            brutto = _brutto_pln(Decimal(str(faktura[0])), faktura[1], faktura[2])
            if brutto is None:
                raise NieprawidloweDaneError(
                    "Faktura w walucie obcej bez kursu NBP: program nie wie, czy zapłata nie przekracza brutto.",
                    kod="zaplata.brak_kursu",
                )
            zaplacono = _zaplacono_pln(conn, faktura_zakupu_id)
            if zaplacono is None:
                raise NieprawidloweDaneError(
                    "Zapłata z rachunku w walucie, której program nie przelicza na złote: nie wiadomo, ile zostało "
                    "do zapłaty.",
                    kod="zaplata.brak_kursu",
                )
            if zaplacono + kwota > brutto:
                raise NieprawidloweDaneError(
                    f"Zapłaty tej faktury wyniosłyby {formatuj_kwote(zaplacono + kwota)} zł, a brutto to "
                    f"{formatuj_kwote(brutto)} zł. Wcześniej zapisano {formatuj_kwote(zaplacono)} zł; "
                    "popraw albo cofnij błędny wpis (`kontrahenci zaplata-bez-rachunku-cofnij`).",
                    kod="zaplata.ponad_brutto",
                )
            cursor = conn.execute(
                "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) "
                "VALUES (?, ?, ?)",
                (faktura_zakupu_id, data.isoformat(), str(kwota)),
            )
            dziennik.zapisz(
                conn,
                operacja="zaplata_bez_rachunku",
                encja="zaplata_bez_rachunku",
                encja_id=cursor.lastrowid,
                dane_po={
                    "faktura_zakupu_id": faktura_zakupu_id,
                    "data": data.isoformat(),
                    "kwota": str(kwota),
                },
            )
    return kwota


def cofnij_zaplate_bez_rachunku(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    powod: str,
    kontekst: Kontekst,
) -> Decimal:
    """Cofa OSTATNIO wpisaną zapłatę gotówką tej faktury zakupu. Wpis znika z `zaplata_bez_rachunku`, a w
    dzienniku zostaje jego dawny stan (data, kwota) i powód, więc korekta zostawia ślad, a nie ciche usunięcie.
    Powód jest obowiązkowy. Zwraca cofniętą kwotę."""
    powod = powod.strip()
    if not powod:
        raise NieprawidloweDaneError(
            "Podaj powód cofnięcia zapłaty; zostaje w dzienniku.",
            kod="zaplata.brak_powodu",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = conn.execute(
                "SELECT id, data, kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ? "
                "ORDER BY id DESC LIMIT 1",
                (faktura_zakupu_id,),
            ).fetchone()
            if wiersz is None:
                raise NieprawidloweDaneError(
                    f"Faktura zakupu o id={faktura_zakupu_id} nie ma zapłaty bez rachunku do cofnięcia.",
                    kod="zaplata.brak_zapisu",
                )
            conn.execute("DELETE FROM zaplata_bez_rachunku WHERE id = ?", (wiersz[0],))
            dziennik.zapisz(
                conn,
                operacja="zaplata_bez_rachunku_cofnieta",
                encja="zaplata_bez_rachunku",
                encja_id=wiersz[0],
                dane_przed={"faktura_zakupu_id": faktura_zakupu_id, "data": wiersz[1], "kwota": wiersz[2]},
                dane_po={"powod": powod},
            )
    return Decimal(wiersz[2])


@dataclass(frozen=True)
class FakturaZZaplataBezRachunku:
    """Faktura zakupu z zapisem `zaplata_bez_rachunku`, do cofnięcia. Lista jest niezależna od „Do zapłaty”:
    zapłacona faktura z tej listy wypada, a pomyłkowa zapłata na pełną kwotę ma zostać dostępna do cofnięcia."""

    faktura_zakupu_id: int
    numer_faktury: str
    sprzedawca_nazwa: str
    #: Dzień i kwota ostatniej zapłaty bez rachunku tej faktury: to ją cofa `cofnij_zaplate_bez_rachunku`.
    data_ostatniej: date
    kwota_ostatniej: Decimal


def faktury_z_zaplata_bez_rachunku(conn: sqlite3.Connection) -> tuple[FakturaZZaplataBezRachunku, ...]:
    """Faktury zakupu z co najmniej jednym zapisem `zaplata_bez_rachunku`, w kolejności pierwszego takiego zapisu.
    Wiersz niesie ostatni zapis tej faktury (najwyższe id), czyli ten, który cofa `cofnij_zaplate_bez_rachunku`."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            "SELECT f.id, f.numer_faktury, f.sprzedawca_nazwa, z.data, z.kwota "
            "FROM zaplata_bez_rachunku AS z JOIN faktura_zakupu AS f ON f.id = z.faktura_zakupu_id "
            "ORDER BY z.id"
        ).fetchall()
    finally:
        conn.row_factory = poprzednie
    ostatnie: dict[int, FakturaZZaplataBezRachunku] = {}
    for w in wiersze:
        ostatnie[int(w["id"])] = FakturaZZaplataBezRachunku(
            faktura_zakupu_id=int(w["id"]),
            numer_faktury=w["numer_faktury"],
            sprzedawca_nazwa=w["sprzedawca_nazwa"] or "",
            data_ostatniej=date.fromisoformat(w["data"]),
            kwota_ostatniej=Decimal(w["kwota"]),
        )
    return tuple(ostatnie.values())


def _kwota_zaplaty(tekst: str) -> Decimal:
    """Dodatnia kwota w złotych i groszach. Zapis z przecinkiem albo kropką
    rozstrzyga `parsuj_kwote`; ułamek grosza to odmowa, a nie zaokrąglenie,
    bo zapisana kwota wchodzi do wyliczenia kosztu."""
    kwota = parsuj_kwote(tekst)
    try:
        groszowa = kwota.quantize(_GROSZ)
    except InvalidOperation:
        # Kwota większa niż precyzja kontekstu `decimal` nie da się zaokrąglić, więc nie jest w groszach.
        groszowa = None
    if groszowa is None or kwota != groszowa or kwota <= 0:
        raise NieprawidloweDaneError(
            "Kwota zapłaty bez rachunku musi być dodatnia i podana w złotych i groszach.",
            kod="zaplata.zle_dane",
        )
    return kwota


def _dostawca_czynny(conn: sqlite3.Connection, nip: str, dzien: date) -> bool | None:
    """Czy wykaz podał dostawcę jako czynnego podatnika VAT na `dzien`; `None`, gdy nikt o ten dzień nie pytał."""
    status = kontrahenci_cache.status_na_dzien(conn, nip, dzien)
    return None if status is None else status.casefold() == "czynny"


def _pierwsza_zaplata_do_zaw_nr(conn: sqlite3.Connection, nip: str, rachunek: str) -> date | None:
    """Dzień zlecenia pierwszej zapłaty, od której biegnie termin ZAW-NR na ten rachunek (art. 22p ust. 4 pkt 1 PIT,
    art. 117ba § 3 pkt 2 OP). Liczy się tylko zapłata, która bez zawiadomienia wyłączyłaby koszt: przelew na rachunek,
    którego wykaz tego dnia nie potwierdził, za transakcję powyżej progu i nie w MPP. Zapłata w dniu pozytywnego
    sprawdzenia, w MPP albo za transakcję do progu nie zaczyna terminu. Zapłata bez dnia zlecenia tu nie wchodzi."""
    zaplaty = conn.execute(
        "SELECT w.data_zlecenia, w.kwota, w.kontrahent_rachunek, w.zaplata_mpp, "
        "f.data_wystawienia, f.brutto, f.waluta, f.kurs_nbp "
        "FROM wyciag_pozycja AS w JOIN faktura_zakupu AS f ON f.id = w.faktura_zakupu_id "
        "WHERE f.sprzedawca_nip = ? AND w.data_zlecenia IS NOT NULL",
        (nip,),
    ).fetchall()
    daty: list[date] = []
    for z in zaplaty:
        if Decimal(z["kwota"]) >= 0 or _znormalizuj(z["kontrahent_rachunek"] or "") != rachunek:
            continue
        if z["zaplata_mpp"]:
            continue
        brutto_pln = _brutto_pln(Decimal(str(z["brutto"])), z["waluta"], z["kurs_nbp"])
        prog = rejestr_regul.wartosc(
            rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date.fromisoformat(z["data_wystawienia"])
        )
        if brutto_pln is not None and brutto_pln <= prog:
            continue
        dzien = date.fromisoformat(z["data_zlecenia"])
        potwierdzony = conn.execute(
            "SELECT 1 FROM weryfikacja_rachunku WHERE nip = ? AND rachunek_znormalizowany = ? "
            "AND przypisany = 1 AND data_sprawdzenia = ? LIMIT 1",
            (nip, rachunek, dzien.isoformat()),
        ).fetchone()
        if potwierdzony is None:
            daty.append(dzien)
    return min(daty, default=None)


def _zaw_nr_dla_rachunku(conn: sqlite3.Connection, nip: str, rachunek: str) -> date | None:
    """ZAW-NR obowiązujący dla pary (NIP, rachunek). Składa się go przy PIERWSZEJ zapłacie na ten
    rachunek, w terminie od jej zlecenia (art. 22p ust. 4 pkt 1 PIT, art. 117ba § 3 pkt 2 OP), a
    zwalnia też późniejsze zapłaty na ten rachunek. Zwraca najwcześniejsze zawiadomienie po
    z pierwszej zapłaty; inaczej `None`. Pierwszą zapłatą jest ta, której dzień zlecenia wskazuje
    `_pierwsza_zaplata_do_zaw_nr`; zapłaty bez dnia tu nie wchodzą, a komunikat ich nie rozstrzyga."""
    pierwsza = _pierwsza_zaplata_do_zaw_nr(conn, nip, rachunek)
    if pierwsza is None:
        return None
    najwczesniejsze = conn.execute(
        "SELECT MIN(data_zlozenia) AS d FROM zawiadomienie_zaw_nr "
        "WHERE nip = ? AND rachunek_znormalizowany = ? AND data_zlozenia >= ?",
        (nip, rachunek, pierwsza.isoformat()),
    ).fetchone()["d"]
    if najwczesniejsze is None:
        return None
    zlozone = date.fromisoformat(najwczesniejsze)
    dni = int(rejestr_regul.wartosc(rejestr_regul.BIALA_LISTA_DNI_ZAW_NR, pierwsza))
    return zlozone if (zlozone - pierwsza).days <= dni else None


def _koszt_w_kpir(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    netto: Decimal,
    vat: Decimal,
    waluta: str,
    kurs_nbp: str | None,
) -> Decimal | None:
    """Koszt faktury w jej walucie, który wchodzi do KPiR: netto plus VAT, którego program nie odlicza (ta sama
    reguła co rejestr VAT, `vat_nieodliczony`). Bez VAT na fakturze koszt to netto. Z VAT-em bez wpisu w rejestrze VAT
    z prawem do odliczenia `None`: program nie zgaduje, czy VAT wchodzi do kosztów. `None` też dla środka trwałego,
    bo jego koszt idzie przez odpisy, a kwotę odpisu program liczy osobno."""
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, srodek_trwaly FROM rejestr_vat_zakup "
        "WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is not None and wiersz["srodek_trwaly"]:
        return None
    # Zaksięgowana faktura ma w KPiR kwotę, którą wpisała księga: reprezentacja, limit kosztu samochodu i korekty
    # już w niej są. Liczenie od netto dałoby kwotę, której w KPiR nie ma, i fałszywe polecenie zmniejszenia kosztów.
    zaksiegowane = conn.execute(
        "SELECT kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, kol15_pozostale_wydatki "
        "FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (faktura_zakupu_id,),
    ).fetchall()
    if zaksiegowane:
        return sum(
            (sum((Decimal(k[i]) for i in range(4)), Decimal(0)) for k in zaksiegowane), Decimal(0)
        )
    if vat == 0:
        koszt = netto
    elif wiersz is None:
        return None
    else:
        proporcja = None if wiersz["proporcja_odliczenia"] is None else Decimal(wiersz["proporcja_odliczenia"])
        koszt = netto + rv_model.vat_nieodliczony(vat, wiersz["prawo_do_odliczenia"], proporcja)
    return _brutto_pln(koszt, waluta, kurs_nbp)


def komunikat_kosztu_faktury(
    conn: sqlite3.Connection, faktura_zakupu_id: int
) -> KomunikatKosztu:
    """Komunikat kosztu dla jednej faktury zakupu.

    Zapłaty to pozycje wyciągu przypięte przez dopasowanie
    (`wyciag_pozycja.faktura_zakupu_id`, kwota ujemna) oraz zapisy
    `zaplata_bez_rachunku`. Pozycja wyciągu liczy się jako zapłata na
    rachunek z wykazu tylko wtedy, gdy wykaz potwierdził ten rachunek
    tego samego dnia co data waluty (dowód z `weryfikacja_rachunku`).
    Zawiadomienie ZAW-NR wiąże się z zapłatą przez najwcześniejszą datę
    złożenia po dacie waluty; `komunikat_kosztu` sprawdza okno 7 dni. Rachunek spoza wykazu ma skutek tylko przy
    czynnym podatniku VAT, więc status dostawcy bierze się z odpowiedzi wykazu na dzień zapłaty."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    nieprzeliczona = False
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        faktura = conn.execute(
            "SELECT sprzedawca_nip, netto, vat, brutto, waluta, kurs_nbp, data_wystawienia, kraj_dostawcy, art17_dostawa "
            "FROM faktura_zakupu WHERE id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        if faktura is None:
            raise NieprawidloweDaneError(
                f"Nie ma faktury zakupu o id={faktura_zakupu_id}.",
                kod="zaplata.brak_faktury",
            )
        nip = faktura["sprzedawca_nip"]
        koszt_pln = _koszt_w_kpir(
            conn,
            faktura_zakupu_id,
            Decimal(str(faktura["netto"])),
            Decimal(str(faktura["vat"])),
            faktura["waluta"],
            faktura["kurs_nbp"],
        )
        srodek = conn.execute(
            "SELECT srodek_trwaly FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
        ).fetchone()
        srodek_trwaly = srodek is not None and bool(srodek["srodek_trwaly"])
        # Import usług, WNT i dostawa rozliczana przez nabywcę: sprzedawca nie jest tu czynnym podatnikiem VAT.
        rozlicza_nabywca = bool(faktura["art17_dostawa"]) or (faktura["kraj_dostawcy"] or "PL") != "PL"
        # Rachunek, na który choć jedna zapłata tego dostawcy nie ma dnia zlecenia, jest nierozstrzygalny: bez tego
        # dnia nie wiadomo, od kiedy biegnie termin ZAW-NR, więc program nie orzeka o żadnej zapłacie na ten rachunek.
        rachunki_bez_dnia = {
            _znormalizuj(r["kontrahent_rachunek"] or "")
            for r in conn.execute(
                "SELECT w.kwota, w.kontrahent_rachunek FROM wyciag_pozycja AS w "
                "JOIN faktura_zakupu AS f ON f.id = w.faktura_zakupu_id "
                "WHERE f.sprzedawca_nip = ? AND w.data_zlecenia IS NULL",
                (nip,),
            ).fetchall()
            if Decimal(r["kwota"]) < 0 and _znormalizuj(r["kontrahent_rachunek"] or "")
        }
        platnosci: list[Platnosc] = []
        for w in conn.execute(
            "SELECT data_waluty, data_zlecenia, kwota, kontrahent_rachunek, zaplata_mpp, rachunek_wlasny FROM wyciag_pozycja "
            "WHERE faktura_zakupu_id = ? ORDER BY data_waluty, id",
            (faktura_zakupu_id,),
        ).fetchall():
            kwota = Decimal(w["kwota"])
            if kwota >= 0:
                continue
            # Koszt i wykąz liczymy w złotych, więc zapłata w walucie rachunku idzie po kursie faktury.
            kwota_pln = _kwota_zaplaty_w_pln(
                -kwota,
                bank_dopasowanie.waluta_wyciagu(conn, w["rachunek_wlasny"]),
                faktura["waluta"],
                faktura["kurs_nbp"],
            )
            if kwota_pln is None:
                nieprzeliczona = True
                break
            rachunek = _znormalizuj(w["kontrahent_rachunek"] or "")
            # Dzień zlecenia decyduje o wykazie, o miesiącu i o ZAW-NR. Bez niego program nie orzeka, a data
            # waluty służy tylko jako placeholder pola `data`, który przy nieznanym dniu nie jest czytany.
            dzien_txt = w["data_zlecenia"]
            nieznany = dzien_txt is None or (rachunek != "" and rachunek in rachunki_bez_dnia)
            dzien = date.fromisoformat(dzien_txt if dzien_txt is not None else w["data_waluty"])
            w_wykazie = False
            zaw_nr = None
            if rachunek and not nieznany and nip is not None:
                w_wykazie = (
                    conn.execute(
                        "SELECT 1 FROM weryfikacja_rachunku "
                        "WHERE nip = ? AND rachunek_znormalizowany = ? "
                        "AND przypisany = 1 AND data_sprawdzenia = ? LIMIT 1",
                        (nip, rachunek, dzien.isoformat()),
                    ).fetchone()
                    is not None
                )
                zaw_nr = _zaw_nr_dla_rachunku(conn, nip, rachunek)
            platnosci.append(
                Platnosc(
                    data=dzien,
                    kwota=kwota_pln,
                    w_wykazie=w_wykazie,
                    zaplata_mpp=bool(w["zaplata_mpp"]),
                    zaw_nr=zaw_nr,
                    dostawca_czynny=(
                        False if rozlicza_nabywca else (None if nieznany or nip is None else _dostawca_czynny(conn, nip, dzien))
                    ),
                    dzien_nieznany=nieznany,
                )
            )
        for g in conn.execute(
            "SELECT data, kwota FROM zaplata_bez_rachunku "
            "WHERE faktura_zakupu_id = ? ORDER BY data, id",
            (faktura_zakupu_id,),
        ).fetchall():
            platnosci.append(
                Platnosc(
                    data=date.fromisoformat(g["data"]),
                    kwota=Decimal(g["kwota"]),
                    bez_rachunku=True,
                )
            )
    finally:
        conn.row_factory = poprzednie

    if nieprzeliczona:
        return KomunikatKosztu(
            wylaczenia=(),
            nieustalone=(),
            ostrzezenia=(),
            tekst=(
                "Zapłata z rachunku w walucie, której program nie przelicza na złote (brak kursu NBP w fakturze albo "
                "inna waluta rachunku). Kwoty kosztu nie podaję, dopóki zapłaty nie da się zestawić z brutto w złotych."
            ),
        )

    # Próg 15 000 zł jest w złotych, więc brutto idzie po tym samym kursie co `koszt_pln` (udział kosztu w
    # brutto). Bez kursu `None`: komunikat to brak, nie zgadnięta odpowiedź.
    return komunikat_kosztu(
        brutto=_brutto_pln(Decimal(str(faktura["brutto"])), faktura["waluta"], faktura["kurs_nbp"]),
        koszt=koszt_pln,
        data_wystawienia=date.fromisoformat(faktura["data_wystawienia"]),
        platnosci=platnosci,
        srodek_trwaly=srodek_trwaly,
    )


def zapisz_kontrahenta(
    conn: sqlite3.Connection,
    *,
    nip: str,
    nazwa: str,
    adres: str,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> KontrahentCache:
    """Zapis RĘCZNY karty kontrahenta (`kontrahenci dodaj`) — dla
    podmiotów, których biała lista nie zwraca z adresem albo których
    właściciel prowadzi poza wykazem. Dane trafiają do tego samego
    `kontrahenci_cache`, co wynik `kontrahenci sprawdz`, więc JPK_PKPiR
    (K_5B) i ekran Kontrahenci widzą je tak samo.

    Nadpisanie wpisu sprawdzonego na białej liście nie kasuje jego
    `status_vat`: ostatni znany status VAT nie zmienia się od tego, że
    użytkownik poprawił adres. Ostatni znany status zostaje, a nowy
    wynik `kontrahenci sprawdz` nadpisze go jak dotąd.

    Puste NIP, nazwa albo adres to odmowa: cache jest źródłem adresu
    dla JPK (K_5B), a program nie wstawia treści zastępczych.

    NIP wpisany z ręki zapisuje się tak samo jak ten z białej listy: kreski
    i spacje znikają, a zostaje dokładnie dziesięć cyfr. Litera albo inna
    liczba cyfr to odmowa — K_5B szuka adresu po tym kluczu i wpis z
    niepełnym NIP nigdy by się nie znalazł."""
    nip = nip.strip().replace("-", "").replace(" ", "")
    nazwa = nazwa.strip()
    adres = adres.strip()
    if not nip:
        raise NieprawidloweDaneError(
            "NIP kontrahenta jest wymagany.", kod="kontrahent.zle_dane"
        )
    if len(nip) != 10 or not nip.isdigit():
        raise NieprawidloweDaneError(
            f"NIP kontrahenta {nip!r} to nie dziesięć cyfr — popraw zapis "
            "(kreski i spacje program zdejmuje sam, litery nie są dozwolone).",
            kod="kontrahent.zle_dane",
        )
    if not nazwa:
        raise NieprawidloweDaneError(
            "Nazwa kontrahenta jest wymagana — trafia do K_5B JPK_PKPiR.",
            kod="kontrahent.zle_dane",
        )
    if not adres:
        raise NieprawidloweDaneError(
            "Adres kontrahenta jest wymagany — trafia do K_5B JPK_PKPiR.",
            kod="kontrahent.zle_dane",
        )
    with operacja(conn, kontekst), transakcja(conn):
        poprzedni = kontrahenci_cache.pobierz(conn, nip)
        kontrahenci_cache.zapisz(
            conn,
            nip=nip,
            nazwa=nazwa,
            adres=adres,
            na_dzien=dzisiaj or date.today(),
            status_vat=None if poprzedni is None else poprzedni.status_vat,
        )
        dziennik.zapisz(
            conn,
            operacja="kontrahent_zapisany_recznie",
            encja="kontrahenci_cache",
            dane_przed=None
            if poprzedni is None
            else {
                "nazwa": poprzedni.nazwa,
                "adres": poprzedni.adres,
                "status_vat": poprzedni.status_vat,
            },
            dane_po={"nazwa": nazwa, "adres": adres},
        )
    nowy = kontrahenci_cache.pobierz(conn, nip)
    if nowy is None:
        raise NieprawidloweDaneError(
            f"Zapis kontrahenta {nip} nie doszedł do bazy.", kod="kontrahent.zapis_bez_skutku"
        )
    return nowy


@dataclass(frozen=True)
class PlatnoscDoZaplaty:
    """Faktura z listy „Do zapłaty” z tym, co trzeba mieć przed przelewem."""

    faktura: FakturaDoSprawdzenia
    #: Tytuł przelewu z numerem KSeF (art. 108g ustawy o VAT). `None` dla faktury spoza KSeF.
    tytul_przelewu: str | None
    #: Komunikat MPP (art. 108a ust. 3 ustawy o VAT) dla faktury z P_18A = 1. Gdy nie da się
    #: go złożyć, zdanie z powodem. `None` dla P_18A = 2.
    komunikat_mpp: str | None
    #: Art. 108g ust. 1 na dzień płatności: czy numer KSeF w tytule jest obowiązkowy, z
    #: jednym zdaniem dla człowieka (przy `nie` zdanie, że obowiązku nie ma, i dlaczego).
    obowiazek_108g: Obowiazek108g
    #: Tytuł jednego przelewu za wszystkie faktury tego dostawcy z listy, gdy na liście są co
    #: najmniej dwie. `None` przy jednej fakturze albo bez numeru KSeF.
    przelew_zbiorczy: TytulZbiorczy | None = None
    #: Zapłaty z wyciągu i bez rachunku pokrywają brutto. Faktura zostaje na liście, bo po zapłacie wpisuje się
    #: ZAW-NR i czyta skutek w kosztach, ale tytułu przelewu już nie ma i do zbiorczego nie wchodzi.
    zaplacona: bool = False
    #: Brutto w złotych przekracza próg 15 000 zł albo nie wiadomo, bo faktura w walucie nie ma kursu NBP:
    #: wtedy sprawdzenie rachunku jest obowiązkowe.
    powyzej_progu: bool = False
    #: Data ostatniego pozytywnego sprawdzenia rachunku tej faktury w wykazie MF; `None`, gdy go nie było.
    sprawdzony_dnia: date | None = None

    @property
    def oznaczenie_sprawdzenia(self) -> str:
        """Jedno zdanie dla człowieka: próg 15 000 zł i stan sprawdzenia rachunku. Lista nie zdejmuje faktury
        ani ze sprawdzeniem, ani bez, więc to zdanie mówi, co trzeba zrobić. CLI, okno i strona czytają je stamtąd."""
        if self.faktura.sprzedawca_nip is None:
            return "Bez NIP sprzedawcy (import usług, WNT) sprawdzenie rachunku w wykazie MF nie dotyczy tej faktury."
        if self.faktura.brutto_pln is None:
            prog = "Bez kursu NBP nie wiadomo, czy faktura przekracza 15 000 zł"
        elif self.powyzej_progu:
            prog = "Powyżej 15 000 zł: sprawdzenie rachunku obowiązkowe"
        else:
            prog = "Do 15 000 zł: sprawdzenie rachunku nieobowiązkowe"
        if self.sprawdzony_dnia is None:
            stan = "brak pozytywnego sprawdzenia rachunku w wykazie"
        else:
            stan = f"ostatnie pozytywne sprawdzenie rachunku {self.sprawdzony_dnia.isoformat()}"
        return f"{prog}; {stan}."


def _ostatnie_pozytywne_sprawdzenie(conn: sqlite3.Connection, faktura_zakupu_id: int) -> date | None:
    wiersz = conn.execute(
        "SELECT MAX(data_sprawdzenia) AS d FROM weryfikacja_rachunku "
        "WHERE faktura_zakupu_id = ? AND przypisany = 1",
        (faktura_zakupu_id,),
    ).fetchone()
    return None if wiersz[0] is None else date.fromisoformat(wiersz[0])


def _kwota_zaplaty_w_pln(
    kwota: Decimal, waluta_rachunku: str | None, waluta: str, kurs_nbp: str | None
) -> Decimal | None:
    """Zapłata z rachunku w złotych, żeby dało się ją zestawić z brutto faktury w złotych. Waluta rachunku musi być znana
    (dopasowanie wiąże z fakturą tylko pozycje z znaną walutą), bo program nie zgaduje. Złotowa idzie wprost, a w walucie
    faktury przelicza się kursem z faktury, tym samym co brutto w złotych. Inna waluta albo brak kursu to `None`."""
    if waluta_rachunku is None:
        return None
    if waluta_rachunku == "PLN":
        return kwota
    if waluta_rachunku == waluta:
        return _brutto_pln(kwota, waluta, kurs_nbp)
    return None


def _zaplacono_pln(conn: sqlite3.Connection, faktura_zakupu_id: int) -> Decimal | None:
    """Suma zapłat faktury zakupu w złotych: obciążenia z wyciągu (tylko ujemne pozycje) i zapłaty bez rachunku.
    `None`, gdy któraś pozycja wyciągu nie daje się przeliczyć na złote."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    faktura = conn.execute("SELECT waluta, kurs_nbp FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
    suma = Decimal(0)
    for w in conn.execute(
        "SELECT kwota, rachunek_wlasny FROM wyciag_pozycja WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchall():
        kwota = Decimal(w[0])
        if kwota >= 0:
            continue
        w_pln = _kwota_zaplaty_w_pln(
            -kwota, bank_dopasowanie.waluta_wyciagu(conn, w[1]), faktura[0], faktura[1]
        )
        if w_pln is None:
            return None
        suma += w_pln
    for g in conn.execute(
        "SELECT kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchall():
        suma += Decimal(g[0])
    return suma


def do_zaplaty(conn: sqlite3.Connection, data_platnosci: date) -> tuple[PlatnoscDoZaplaty, ...]:
    """Lista „Do zapłaty” z tytułem przelewu, komunikatem MPP i stanem art. 108g na dzień
    płatności. CLI, okno i strona biorą ją stąd; żaden klient nie składa tytułu ani
    komunikatu sam. Faktura pominięta w księgach na listę nie wchodzi, a zapłacona nie dostaje tytułu."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie
    from eliczydlo.bank import przelew_mpp as bank_przelew_mpp

    pozycje: list[PlatnoscDoZaplaty] = []
    pominiete = {
        int(w[0]) for w in conn.execute("SELECT faktura_zakupu_id FROM pominiecie_faktury_zakupu").fetchall()
    }
    prog = rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, data_platnosci)
    for faktura in faktury_do_zaplaty(conn):
        if faktura.faktura_zakupu_id in pominiete:
            continue
        zaplacono = _zaplacono_pln(conn, faktura.faktura_zakupu_id)
        # Data zapłaty na fakturze jest znakiem zapłaty: faktura z nią jest zapłacona, bez względu na wyciąg.
        ma_date_zaplaty = conn.execute(
            "SELECT data_zaplaty FROM faktura_zakupu WHERE id = ?", (faktura.faktura_zakupu_id,)
        ).fetchone()[0] is not None
        zaplacona = ma_date_zaplaty or (
            zaplacono is not None and faktura.brutto_pln is not None and zaplacono >= faktura.brutto_pln
        )
        sprawdzony_dnia = _ostatnie_pozytywne_sprawdzenie(conn, faktura.faktura_zakupu_id)
        powyzej_progu = faktura.sprzedawca_nip is not None and (faktura.brutto_pln is None or faktura.brutto_pln > prog)
        # Zapłacona faktura wraca na listę tylko wtedy, gdy zapłata może mieć skutek w kosztach: powyżej progu
        # i bez pozytywnego sprawdzenia rachunku, czyli tam, gdzie liczy się ZAW-NR.
        if zaplacona and (not powyzej_progu or sprawdzony_dnia is not None):
            continue
        tytul = (
            None
            if faktura.nr_ksef is None or zaplacona
            else bank_dopasowanie.tytul_przelewu_za_fakture_zakupu(faktura.nr_ksef, faktura.numer_faktury)
        )
        obowiazek = bank_dopasowanie.obowiazek_108g(
            conn,
            nip=faktura.sprzedawca_nip,
            nr_ksef=faktura.nr_ksef,
            data_platnosci=data_platnosci,
        )
        try:
            mpp: str | None
            if zaplacona:
                mpp = "Faktura jest już zapłacona: nie rób drugiego przelewu."
            elif zaplacono is None:
                mpp = (
                    "Zapłata z rachunku w walucie, której program nie przelicza na złote: nie wiadomo, "
                    "ile zostało do zapłaty."
                )
            elif faktura.brutto_pln is not None and zaplacono > 0:
                # Komunikat MPP dotyczy całej faktury (VAT i brutto z faktury), więc przy częściowej zapłacie
                # przelew z niego by nadpłacił. Program pokazuje, ile zapłacono i ile zostało, i nie podaje kwoty MPP.
                mpp = (
                    f"Zapłacono {formatuj_kwote(zaplacono)} zł z {formatuj_kwote(faktura.brutto_pln)} zł: komunikat MPP "
                    "nie podaje części przelewu. Pozostało "
                    f"{formatuj_kwote(faktura.brutto_pln - zaplacono)} zł; rozbij przelew MPP według VAT z faktury."
                )
            else:
                mpp = bank_przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura.faktura_zakupu_id, data_platnosci)
        except BankError as blad:
            mpp = f"komunikat MPP nie powstaje: {blad}"
        pozycje.append(
            PlatnoscDoZaplaty(
                faktura=faktura, tytul_przelewu=tytul, komunikat_mpp=mpp, obowiazek_108g=obowiazek,
                zaplacona=zaplacona,
                powyzej_progu=powyzej_progu,
                sprawdzony_dnia=sprawdzony_dnia,
            )
        )
    return tuple(_z_przelewami_zbiorczymi(conn, pozycje))


def _z_przelewami_zbiorczymi(
    conn: sqlite3.Connection, pozycje: list[PlatnoscDoZaplaty]
) -> list[PlatnoscDoZaplaty]:
    """Dokleja tytuł przelewu zbiorczego do faktur tego samego dostawcy z listy. Dostawca
    z jedną fakturą na liście nie dostaje tytułu zbiorczego: nie ma co łączyć."""
    from dataclasses import replace

    from eliczydlo.bank import przelew_zbiorczy as bank_przelew_zbiorczy

    numery_po_dostawcy: dict[str, list[str]] = {}
    for pozycja in pozycje:
        f = pozycja.faktura
        if f.nr_ksef is not None and not pozycja.zaplacona:
            numery_po_dostawcy.setdefault(f.sprzedawca_nip, []).append(f.nr_ksef)
    zbiorcze = {
        nip: bank_przelew_zbiorczy.tytul_za_faktury(conn, numery)
        for nip, numery in numery_po_dostawcy.items()
        if len(set(numery)) >= 2
    }
    return [
        replace(
            pozycja,
            przelew_zbiorczy=None if pozycja.zaplacona else zbiorcze.get(pozycja.faktura.sprzedawca_nip),
        )
        for pozycja in pozycje
    ]
