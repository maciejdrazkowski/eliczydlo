"""Kompozycja „sprawdź na białej liście -> zapisz do cache".

Jedyne miejsce łączące `kontrahenci.bialalista` (sieć) z
`kontrahenci.cache` (zapis) — CLI i kreator faktur GUI (zakres
zadania punkt 3: "wynik trafia do cache, tak jak przy `kontrahenci
sprawdz`") wołają WYŁĄCZNIE tę funkcję, żeby nie mieć dwóch niezależnych
implementacji tej samej sklejki."""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING

import httpx
from lxml import etree

from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core import dziennik, sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kontrahenci import bialalista, gus, vies
from eliczydlo.kontrahenci.gus import WynikGus
from eliczydlo.kontrahenci.vies import WynikVies
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.bank.dopasowanie import waluta_wyciagu
from eliczydlo.bank.przelew_mpp import kwoty_pln_zakupu
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.bank.przelew_zbiorczy import TytulZbiorczy
from eliczydlo.kontrahenci.cache import KontrahentCache
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.vat_kasowy import zaplaty_zakupu
from eliczydlo.kontrahenci.bialalista import (
    KomunikatKosztu,
    Platnosc,
    WynikRachunku,
    WynikWeryfikacji,
    komunikat_kosztu,
    koniec_terminu_zaw,
)
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    from eliczydlo.bank.dopasowanie import Obowiazek108g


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
    sprzedawca_nip: str
    sprzedawca_nazwa: str
    brutto: Decimal
    #: Waluta faktury: kwoty w tekstach idą w tej walucie, nie w złotych.
    waluta: str
    data_wystawienia: str
    #: Numer KSeF faktury albo None dla faktury spoza KSeF (np. import
    #: usług). Tytuł przelewu z art. 108g ustawy o VAT składa się tylko
    #: dla faktur z numerem; składanie jest w JEDNYM miejscu
    #: (`bank.dopasowanie.tytul_przelewu_za_fakture_zakupu`), tu tylko
    #: dane jadą do klientów.
    nr_ksef: str | None = None


def _znormalizuj(rachunek: str) -> str:
    return "".join(z for z in rachunek if z.isdigit())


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
    if faktura_zakupu_id is not None:
        # Potwierdzenie rachunku zdejmuje fakturę z listy do sprawdzenia, więc musi dotyczyć jej sprzedawcy.
        # Odmowa przed zapytaniem do wykazu: nie ma czego zapisywać ani czego sprawdzać.
        wiersz = conn.execute(
            "SELECT sprzedawca_nip FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma faktury zakupu o id={faktura_zakupu_id}.", kod="kontrahenci.brak_faktury"
            )
        sprzedawca_nip = wiersz[0] or ""
        if _znormalizuj(nip) != _znormalizuj(sprzedawca_nip):
            raise NieprawidloweDaneError(
                f"NIP {nip} nie jest sprzedawcą faktury id={faktura_zakupu_id} (sprzedawca NIP "
                f"{sprzedawca_nip or 'brak'}). Rachunek sprawdza się na NIP z tej faktury.",
                kod="kontrahenci.nip_nie_z_faktury",
            )

    with operacja(conn, kontekst):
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


# Faktury zakupu, których rachunek podlega sprawdzeniu w białej liście VAT: polski NIP z dziesięcioma cyframi,
# nie VAT RR i nie wycofane (art. 17). Lista do sprawdzenia i liczniki kafla biorą ten sam zbiór, więc warunek stoi w jednym miejscu.
# Zagraniczny dostawca bez polskiego NIP nie ma czego sprawdzić, a naprawa z `--nip None` nie dałaby się wykonać.
# Faktura VAT RR idzie do rolnika ryczałtowego, który nie jest podatnikiem VAT czynnym: art. 117ba § 1 ordynacji
# podatkowej odpowiada tylko za dostawcę VAT czynnego, a jej tytuł przelewu jest w vat_rr.
_ZBIOR_DO_BIALEJ_LISTY_SQL = """
    f.sprzedawca_nip IS NOT NULL
    AND f.anulowany_powod IS NULL
    AND length(f.sprzedawca_nip) = 10
    AND f.sprzedawca_nip NOT GLOB '*[^0-9]*'
    AND NOT EXISTS (
          SELECT 1 FROM faktura_rr AS r
           WHERE r.faktura_zakupu_wystawienia_id = f.id
    )
"""


def _przekracza_prog(conn: sqlite3.Connection, faktura_zakupu_id: int, waluta: str, prog: Decimal) -> bool:
    """Czy faktura zakupu przekracza próg w złotych. Brutto po korektach RR (`brutto_nalezne_zakupu`). Waluta obca
    idzie po kursie VAT (`kwoty_pln_zakupu`), a bez kursu wynik nie jest znany, więc faktura zostaje na liście: program
    nie zgaduje, że jest poniżej progu."""
    if waluta == "PLN":
        return rv_model.brutto_nalezne_zakupu(conn, faktura_zakupu_id) > prog
    try:
        _, brutto_pln = kwoty_pln_zakupu(conn, faktura_zakupu_id)
    except BankError as blad:
        if blad.kod != "bank.mpp_brak_kursu":
            raise
        return True
    return brutto_pln > prog


def faktury_wymagajace_sprawdzenia(
    conn: sqlite3.Connection,
    *,
    prog: Decimal | None = None,
) -> list[FakturaDoSprawdzenia]:
    """Faktury zakupu o wartości PRZEKRACZAJĄCEJ próg (ustawa mówi
    „przekraczającej 15 000 zł", więc dokładnie 15 000 zł listy nie
    trafia), dla których nie ma jeszcze
    POZYTYWNEGO sprawdzenia rachunku.

    Odpowiedź odmowna i nieudane zapytanie NIE zdejmują faktury z tej
    listy — sprawdzenie zakończone „nie ma go w wykazie" jest powodem,
    żeby o niej pamiętać, a nie żeby ją odhaczyć.

    Lista jest liczona z bazy, bez żadnego znacznika „sprawdzone" na
    fakturze: znacznik trzeba by utrzymywać, a wynik i tak da się
    policzyć z zapisanych dowodów.

    Próg liczy się w złotych (`_przekracza_prog`): faktura w walucie obcej bez kursu
    zostaje na liście, bo nie wiadomo, czy próg przekracza."""
    if prog is None:
        prog = rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date.today())
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            f"""
            SELECT f.id, f.numer_faktury, f.sprzedawca_nip, f.sprzedawca_nazwa,
                   f.brutto, f.waluta, f.data_wystawienia,
                   CASE WHEN f.zrodlo = 'ksef' THEN f.nr_ksef END AS nr_ksef
            FROM faktura_zakupu AS f
            WHERE {_ZBIOR_DO_BIALEJ_LISTY_SQL}
              AND NOT EXISTS (
                    SELECT 1 FROM weryfikacja_rachunku AS w
                     WHERE w.faktura_zakupu_id = f.id AND w.przypisany = 1
                       AND w.nip = f.sprzedawca_nip
              )
            ORDER BY f.data_wystawienia, f.id
            """
        ).fetchall()
    finally:
        conn.row_factory = poprzednie

    return [
        FakturaDoSprawdzenia(
            faktura_zakupu_id=w["id"],
            numer_faktury=w["numer_faktury"],
            sprzedawca_nip=w["sprzedawca_nip"],
            sprzedawca_nazwa=w["sprzedawca_nazwa"] or "",
            brutto=Decimal(w["brutto"]),
            waluta=w["waluta"],
            data_wystawienia=w["data_wystawienia"],
            nr_ksef=w["nr_ksef"],
        )
        for w in wiersze
        if _przekracza_prog(conn, w["id"], w["waluta"], prog)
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
            f"""
            SELECT
                f.id, f.waluta,
                EXISTS (
                    SELECT 1 FROM weryfikacja_rachunku AS w
                     WHERE w.faktura_zakupu_id = f.id AND w.przypisany = 1
                       AND w.nip = f.sprzedawca_nip
                ) AS ma_pozytywne,
                EXISTS (
                    SELECT 1 FROM weryfikacja_rachunku AS w
                     WHERE w.faktura_zakupu_id = f.id AND w.przypisany = 0
                ) AS ma_negatywne
            FROM faktura_zakupu AS f
            WHERE substr(f.data_wystawienia, 1, 7) = ? AND {_ZBIOR_DO_BIALEJ_LISTY_SQL}
            """,
            (okres,),
        ).fetchall()
    finally:
        conn.row_factory = poprzednie

    # Próg w złotych, tak jak w `faktury_wymagajace_sprawdzenia` (waluta obca po kursie VAT).
    wiersze = [
        w for w in wiersze if _przekracza_prog(conn, w["id"], w["waluta"], prog)
    ]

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
    świadomie NIE tworzy tu nowego wiersza kontrahenta — ekran, pod
    który ta funkcja podkłada podłogę, dziś pokazuje właśnie kartotekę
    `cache`, nie każdy NIP, jaki kiedykolwiek przewinął się przez
    `weryfikacja_rachunku`. Rozszerzenie tego zbioru to osobna decyzja,
    nienależąca do zakresu.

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

    return tuple(
        WierszKontrahenta(
            nip=k.nip,
            nazwa=k.nazwa,
            adres=k.adres,
            status_vat=k.status_vat,
            rachunki=tuple(rachunki_wg_nip.get(k.nip, [])),
        )
        for k in kontrahenci
    )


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
        # (z którego JPK_PKPiR bierze K_5A i K_5B) wyłącznie dla produkcji. Działalność
        # zakończona nie nadpisuje cache po cichu: nazwa i adres z rejestru są już historyczne.
        if (
            srodowisko == gus.SRODOWISKO_PROD
            and wynik.znaleziony
            and wynik.adres
            and wynik.zakonczona_dnia is None
        ):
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
    się od rachunku, na który ostatnio zapłacono temu samemu sprzedawcy.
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
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz: sqlite3.Row | None = conn.execute(
            "SELECT przypisany FROM weryfikacja_rachunku "
            "WHERE nip = ? AND rachunek_znormalizowany = ? "
            "ORDER BY data_sprawdzenia DESC, id DESC LIMIT 1",
            (nip, rachunek),
        ).fetchone()
        return wiersz
    finally:
        conn.row_factory = poprzednie


def _rachunki_poprzedniej_platnosci(
    conn: sqlite3.Connection, nip: str
) -> frozenset[str]:
    """Zestaw rachunków z dokumentów OSTATNIEJ OPŁACONEJ faktury tego
    sprzedawcy: opłacona = ma pozycję wyciągu przypiętą przez dopasowanie
    (`wyciag_pozycja.faktura_zakupu_id`), najnowsza po dacie waluty
    pozycji. Dostawca z kilkoma rachunkami (np. zwykłym i VAT) ma wszystkie
    w zestawie, więc nowy rachunek jest „inny" tylko wtedy, gdy nie należy
    do żadnego ze starych. Faktury bez dokumentu XML nie wchodzą do zestawu;
    pusty zestaw znaczy brak wiedzy, nie zgadywanie."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT f.id FROM faktura_zakupu AS f "
            "JOIN wyciag_pozycja AS w ON w.faktura_zakupu_id = f.id "
            "WHERE f.sprzedawca_nip = ? "
            "ORDER BY w.data_waluty DESC, w.id DESC LIMIT 1",
            (nip,),
        ).fetchone()
    finally:
        conn.row_factory = poprzednie
    if wiersz is None:
        return frozenset()
    return frozenset(rachunki_faktury_zakupu(conn, wiersz["id"]))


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
    rachunku ostatniej płatności temu samemu sprzedawcy. Zapłata jest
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
            "SELECT f.id, f.numer_faktury, f.sprzedawca_nip, f.sprzedawca_nazwa, f.waluta "
            "FROM faktura_zakupu AS f "
            "WHERE f.data_wystawienia >= ? "
            "  AND f.anulowany_powod IS NULL "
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
                        brutto=rv_model.brutto_nalezne_zakupu(conn, f["id"]),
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
                        brutto=rv_model.brutto_nalezne_zakupu(conn, f["id"]),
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
    if len(nip) != 10 or not nip.isdigit():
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
) -> Decimal:
    """Zapisuje zapłatę faktury zakupu bez rachunku płatniczego (gotówka).

    Taka zapłata nie przechodzi przez wyciąg, więc bez tego zapisu program
    liczyłby fakturę jako nieopłaconą. Kwota przychodzi jako napis, bo okno
    i strona nie importują `decimal`; zwraca zapisaną wartość, żeby wołający
    pokazał ją bez ponownego parsowania.

    Faktury VAT RR nie przyjmują tu gotówki: jej zapis należy do zapłaty RR
    (`rr zaplac --forma gotowka`), która rozstrzyga też odliczenie i zwrot.
    Wpis z tej drogi zablokowałby potem tę zapłatę nadpłatą."""
    rr = _id_faktury_rr(conn, faktura_zakupu_id)
    if rr is not None:
        rr_id, rodzaj = rr
        if rodzaj == "korekta":
            # Wiersz VATRRK to rozliczenie zwrotu albo dopłaty korekty, a nie zapłata faktury: gotówkę zapisuje
            # `rr rozlicz-korekte`, który ustala odliczenie i kwotę w KPiR.
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} to rozliczenie korekty VAT RR (rr id={rr_id}). Gotówkę za nią "
                f"zapisuje `rr rozlicz-korekte --id {rr_id} --data RRRR-MM-DD`.",
                kod="zaplata.rozliczenie_rr",
            )
        raise NieprawidloweDaneError(
            f"Faktura zakupu id={faktura_zakupu_id} to faktura VAT RR (rr id={rr_id}). Gotówkę za nią zapisuje "
            f"`rr zaplac --id {rr_id} --data RRRR-MM-DD --forma gotowka`.",
            kod="zaplata.faktura_rr",
        )
    # Wycofana dostawa nie ma czego opłacić: odmowa przed zapisem, a nie wpis przy fakturze, która już nie wchodzi do ewidencji.
    wycofana = conn.execute(
        "SELECT anulowany_powod FROM faktura_zakupu WHERE id = ? AND anulowany_powod IS NOT NULL",
        (faktura_zakupu_id,),
    ).fetchone()
    if wycofana is not None:
        raise NieprawidloweDaneError(
            f"Faktura zakupu id={faktura_zakupu_id} jest wycofana ({wycofana[0]}), więc nie ma czego opłacić. "
            "Nic nie zapisano.",
            kod="bank.faktura_wycofana",
        )
    return _zapisz_zaplate_bez_rachunku(
        conn, faktura_zakupu_id=faktura_zakupu_id, data=data, kwota_tekst=kwota_tekst, kontekst=kontekst
    )


def zapisz_gotowke_rr(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    data: date,
    kwota_tekst: str,
    kontekst: Kontekst,
) -> Decimal:
    """Gotówka za fakturę VAT RR, zapisywana przez `uslugi.vat_rr.zaplac_fakture` w jej transakcji.

    To ta sama zapłata co `zapisz_zaplate_bez_rachunku`, tylko bez odmowy dla faktur RR: tu jest właściwy zapis."""
    return _zapisz_zaplate_bez_rachunku(
        conn, faktura_zakupu_id=faktura_zakupu_id, data=data, kwota_tekst=kwota_tekst, kontekst=kontekst
    )


def _id_faktury_rr(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[int, str] | None:
    """Id wiersza VAT RR (faktura albo korekta), do którego należy faktura zakupu, i jego rodzaj. Dotyczy wystawienia,
    zapłaty faktury oraz wiersza VATRRK, czyli rozliczenia zwrotu albo dopłaty korekty (`rozliczenie_zakup_id`).
    `None` dla zwykłej faktury zakupu."""
    wiersz = conn.execute(
        "SELECT id, rodzaj FROM faktura_rr WHERE faktura_zakupu_wystawienia_id = ? OR faktura_zakupu_id = ? "
        "OR rozliczenie_zakup_id = ? LIMIT 1",
        (faktura_zakupu_id, faktura_zakupu_id, faktura_zakupu_id),
    ).fetchone()
    return None if wiersz is None else (int(wiersz[0]), str(wiersz[1]))


def _zapisz_zaplate_bez_rachunku(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    data: date,
    kwota_tekst: str,
    kontekst: Kontekst,
) -> Decimal:
    """Wspólny zapis gotówki: sprawdza fakturę i nadpłatę, wpisuje wiersz i ślad w dzienniku."""
    kwota = _kwota_zaplaty(kwota_tekst)
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = conn.execute("SELECT waluta FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)).fetchone()
            if wiersz is None:
                raise NieprawidloweDaneError(
                    f"Nie ma faktury zakupu o id={faktura_zakupu_id}.",
                    kod="zaplata.brak_faktury",
                )
            waluta = str(wiersz[0])
            # Ta sama zapłata wpisana już ręcznie na metodzie kasowej nabywcy liczy się w `zaplaty_zakupu` drugi raz,
            # więc odmowa stoi przed wierszem. Własną tabelę sprawdza odmowa niżej, a tę sprawdza tu.
            reczna = _reczna_zaplata_ta_sama(conn, faktura_zakupu_id, data, kwota)
            if reczna is not None:
                raise NieprawidloweDaneError(
                    f"Zapłata {kwota} zł z {data.isoformat()} za fakturę id={faktura_zakupu_id} jest już zapisana jako "
                    f"ręczna zapłata na metodzie kasowej nabywcy, wpis nr {reczna}. Liczy się raz, więc nic nie zapisano. "
                    f"Jeśli wpis nr {reczna} jest błędny, usuń go: `podatki vat-kasowy cofnij --rodzaj zakup --id {reczna}`. "
                    f"Jeśli to naprawdę druga taka sama rata, cofnij wpis nr {reczna} tym samym poleceniem i wpisz obie "
                    "jedną kwotą łączną.",
                    kod="zaplata.juz_zapisana_reczna",
                )
            # Gotówka wpisana drugi raz nie może zrobić z zakupu nadpłaty: metoda kasowa jej nie wylicza,
            # więc taki wpis zablokowałby JPK bez drogi wyjścia. Brutto liczy się w złotych jak przy progu MPP.
            try:
                _, brutto_pln = kwoty_pln_zakupu(conn, faktura_zakupu_id)
            except BankError as blad:
                raise NieprawidloweDaneError(str(blad), kod=blad.kod) from blad
            zaplacone = sum((kwota_z for _, kwota_z in zaplaty_zakupu(conn, faktura_zakupu_id)), Decimal("0"))
            # Faktura w walucie: brutto w złotych idzie po kursie VAT (art. 31a ustawy o VAT), a zapłata w złotych po
            # kursie dnia zapłaty, którego program nie zna. Suma może więc rozjechać się z brutto przed pełnym
            # pokryciem, więc odmowa dopiero, gdy faktura już jest opłacona. W złotych odmowa od przekroczenia brutto.
            if waluta == "PLN":
                nadplata = zaplacone + kwota > brutto_pln
                opis_brutta = f"przekroczyłaby brutto {brutto_pln} zł"
            else:
                nadplata = zaplacone >= brutto_pln
                opis_brutta = f"dopłaca do faktury już opłaconej (brutto po kursie VAT {brutto_pln} zł)"
                # Ten sam wpis drugi raz przed pokryciem po kursie VAT to pomyłka, a nie dopłata: podwoiłby wyłączenie
                # kosztu z art. 22p ustawy o PIT.
                ta_sama = conn.execute(
                    "SELECT 1 FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ? AND data = ? AND kwota = ?",
                    (faktura_zakupu_id, data.isoformat(), str(kwota)),
                ).fetchone()
                if ta_sama is not None:
                    raise NieprawidloweDaneError(
                        f"Zapłata {kwota} zł z {data.isoformat()} za fakturę id={faktura_zakupu_id} jest już zapisana. "
                        "Jeśli tego dnia były dwie takie wpłaty, cofnij zapisaną i wpisz ich sumę jedną kwotą.",
                        kod="zaplata.juz_zapisana",
                    )
            if nadplata:
                raise NieprawidloweDaneError(
                    f"Zapłaty za fakturę id={faktura_zakupu_id} wynoszą już {zaplacone} zł, a ta kwota {kwota} zł "
                    f"{opis_brutta}. Program nie wpisuje nadpłaty; sprawdź wpisane zapłaty.",
                    kod="zaplata.nadplata",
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


def _reczna_zaplata_ta_sama(conn: sqlite3.Connection, faktura_zakupu_id: int, data: date, kwota: Decimal) -> int | None:
    """Id wpisu `vat_kasowy_zaplata_zakup` z tą samą fakturą, dniem i kwotą, albo `None`. Kwota jest zapisana napisem,
    który bywa w różnej postaci (`1150` i `1150.00`), więc porównanie idzie liczbowo. Ręczny zwrot z kwotą ujemną
    nie jest powtórką dodatniej zapłaty, bo znak też wchodzi do porównania."""
    for zapis_id, kwota_reczna in conn.execute(
        "SELECT id, kwota_brutto FROM vat_kasowy_zaplata_zakup WHERE faktura_zakupu_id = ? AND data_zaplaty = ? "
        "ORDER BY id",
        (faktura_zakupu_id, data.isoformat()),
    ).fetchall():
        if Decimal(str(kwota_reczna)) == kwota:
            return int(zapis_id)
    return None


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


def _kurs_faktury(faktura: sqlite3.Row) -> Decimal | None:
    """Kurs NBP faktury zakupu w walucie obcej; `None` dla PLN. Brak kursu albo kurs
    nie-liczbowy to odmowa: kwoty wyłączeń liczą się w złotych, a program nie zgaduje kursu."""
    waluta = faktura["waluta"]
    if waluta == "PLN":
        return None
    # Kurs w bazie bywa zapisany z przecinkiem (`4,3100`).
    tekst = (faktura["kurs_nbp"] or "").strip().replace(",", ".")
    odmowa = (
        f"Faktura zakupu w walucie {waluta} nie ma kursu NBP, więc nie da się ocenić progu 15 000 zł "
        "ani kwot kosztów w złotych. CO ZROBIĆ: uzupełnij kurs NBP faktury (średni kurs z ostatniego "
        "dnia roboczego przed wystawieniem)."
    )
    if not tekst:
        raise NieprawidloweDaneError(odmowa, kod="zaplata.brak_kursu_nbp")
    try:
        kurs = Decimal(tekst)
    except InvalidOperation as blad:
        raise NieprawidloweDaneError(odmowa, kod="zaplata.brak_kursu_nbp") from blad
    if not kurs.is_finite() or kurs <= 0:
        raise NieprawidloweDaneError(odmowa, kod="zaplata.brak_kursu_nbp")
    return kurs


def _na_zlote(kwota: Decimal, kurs: Decimal | None) -> Decimal:
    """Kwota w złotych: bez kursu (PLN) zostaje, z kursem zaokrąglona do grosza."""
    if kurs is None:
        return kwota
    return (kwota * kurs).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _kwota_zaplaty_pln(
    conn: sqlite3.Connection,
    *,
    waluta_faktury: str,
    kurs: Decimal | None,
    faktura_zakupu_id: int,
    pozycja_id: int,
    kwota: Decimal,
    rachunek_wlasny: str,
) -> Decimal:
    """Kwota zapłaty z wyciągu w złotych, z której liczy się koszt. `kwota` to wartość bezwzględna pozycji.

    Faktura w złotych (`kurs` None): kwota z wyciągu, bo rachunek w złotych. Faktura w walucie obcej płacona
    z rachunku w tej samej walucie: kwota z wyciągu razy kurs NBP faktury. Faktura w walucie obcej płacona
    z rachunku w złotych: wyciąg podaje złotówki po kursie banku, więc koszt idzie z części faktury w jej
    walucie (`roznica_kursowa.kwota_waluty` tej pozycji) razy kurs NBP. Bez takiego wiersza nie wiadomo, jaką
    częścią faktury była zapłata, i program nie mnoży ani kwoty z wyciągu, ani kwoty z zgadniętego kursu.
    Waluta rachunku nieznana albo inna niż faktury i złotówki: odmowa z komunikatem."""
    if kurs is None:
        return kwota
    waluta_rachunku = waluta_wyciagu(conn, rachunek_wlasny)
    if waluta_rachunku is None:
        raise NieprawidloweDaneError(
            "Rachunek własny pozycji wyciągu nie ma waluty w kartotece, więc nie wiadomo, w jakiej walucie "
            "była zapłata. CO ZROBIĆ: ustaw walutę rachunku poleceniem `bank rachunek ustaw-walute`.",
            kod="zaplata.nie_ustalono_waluty",
        )
    if waluta_rachunku == waluta_faktury:
        return _na_zlote(kwota, kurs)
    if waluta_rachunku != "PLN":
        raise NieprawidloweDaneError(
            f"Rachunek w walucie {waluta_rachunku}, a faktura w {waluta_faktury}: program nie przelicza zapłaty "
            "między dwiema walutami obcymi.",
            kod="zaplata.nie_ustalono_waluty",
        )
    wiersz = conn.execute(
        "SELECT kwota_waluty FROM roznica_kursowa WHERE pozycja_id = ? AND faktura_zakupu_id = ?",
        (pozycja_id, faktura_zakupu_id),
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        raise NieprawidloweDaneError(
            "Zapłata z rachunku w złotych za fakturę w walucie obcej nie ma wiersza różnicy kursowej, więc nie "
            "wiadomo, jaką częścią faktury była. W KPiR przypisz ją poleceniem `bank rozstrzygnij` z `--kwota-waluty` "
            "(kwota w walucie faktury). W księgach różnicę kursową liczy domknięcie rozrachunków i przypisanie nie "
            "przyjmuje kwoty w walucie, więc tej zapłaty program nie ocenia.",
            kod="zaplata.nie_ustalono_waluty",
        )
    return _na_zlote(Decimal(wiersz[0]), kurs)


def _objety_zawiadomieniem_pierwszym(
    conn: sqlite3.Connection, nip: str, rachunek: str, zlecenie: date | None
) -> bool:
    """Czy ZAW-NR złożony w terminie przy PIERWSZEJ zapłacie na `rachunek` obejmuje zapłatę
    o zleceniu `zlecenie` (art. 117ba § 3 pkt 2 OP). Pierwsza zapłata to zapłata o najwcześniejszym zleceniu
    przelewu z wyciągu na ten rachunek za faktury tego sprzedawcy. Zapłaty bez daty zlecenia nie są tu brane pod
    uwagę, bo bez niej nie wiadomo, która była pierwsza. Zapłaty nie przypięte do faktury nie mają NIP-u,
    więc też nie są tu widoczne. Wtedy pierwsza zapłata bywa późniejsza niż prawdziwa i ocena może
    wypaść łagodniej. To ograniczenie, które idzie do raportu, a nie zgadywanie.
    Wymaga, żeby wiersz wyciągu znał rachunek i jego NIP przez fakturę (`row_factory` = `sqlite3.Row`)."""
    if not rachunek or zlecenie is None:
        return False
    pierwsze = [
        date.fromisoformat(w["data_zlecenia"])
        for w in conn.execute(
            "SELECT w.data_zlecenia, w.kwota, w.kontrahent_rachunek FROM wyciag_pozycja w "
            "JOIN faktura_zakupu f ON f.id = w.faktura_zakupu_id WHERE f.sprzedawca_nip = ? "
            "AND w.data_zlecenia IS NOT NULL",
            (nip,),
        ).fetchall()
        if Decimal(w["kwota"]) < 0 and _znormalizuj(w["kontrahent_rachunek"] or "") == rachunek
    ]
    if not pierwsze:
        return False
    pierwsza = min(pierwsze)
    if zlecenie < pierwsza:
        return False
    return (
        conn.execute(
            "SELECT 1 FROM zawiadomienie_zaw_nr WHERE nip = ? AND rachunek_znormalizowany = ? "
            "AND data_zlozenia BETWEEN ? AND ? LIMIT 1",
            (nip, rachunek, pierwsza.isoformat(), koniec_terminu_zaw(pierwsza).isoformat()),
        ).fetchone()
        is not None
    )


def komunikat_kosztu_faktury(
    conn: sqlite3.Connection, faktura_zakupu_id: int, *, rodzaj_ksiegi: str
) -> KomunikatKosztu:
    """Komunikat kosztu dla jednej faktury zakupu: ocena zapłat i ostrzeżenie o zapłacie bez rachunku za fakturę
    w walucie obcej (C038#9). Ostrzeżenie idzie w `tekst`, bo CLI, okno i strona pokazują po zapisie właśnie ten tekst."""
    koszt = _ocena_zaplat(conn, faktura_zakupu_id)
    ostrzezenie = _ostrzezenie_zaplaty_bez_rachunku(conn, faktura_zakupu_id, rodzaj_ksiegi)
    if ostrzezenie is None:
        return koszt
    return replace(
        koszt,
        ostrzezenia=(*koszt.ostrzezenia, ostrzezenie),
        tekst="\n".join((koszt.tekst, ostrzezenie)),
    )


#: Przepis o dniu zapłaty zobowiązania w walucie obcej zależy od ksiąg: KPiR liczy wg PIT, księgi handlowe wg CIT.
_PODSTAWA_ZAPLATY_BEZ_RACHUNKU = {
    "kpir": "art. 24c ust. 7 ustawy o PIT",
    "ksiegi_handlowe": "art. 15a ust. 7 ustawy o CIT",
}


def _ostrzezenie_zaplaty_bez_rachunku(
    conn: sqlite3.Connection, faktura_zakupu_id: int, rodzaj_ksiegi: str
) -> str | None:
    """Zapłata bez rachunku za fakturę w walucie obcej: program nie liczy od niej różnicy kursowej, bo nie idzie
    przez rachunek ani wyciąg, więc komunikat kosztu musi to powiedzieć. Dla faktury w złotych `None`."""
    wiersz = conn.execute(
        "SELECT waluta, EXISTS (SELECT 1 FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = faktura_zakupu.id) "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] == "PLN" or not wiersz[1]:
        return None
    podstawa = _PODSTAWA_ZAPLATY_BEZ_RACHUNKU[rodzaj_ksiegi]
    return (
        f"Zapłata bez rachunku za fakturę w walucie {wiersz[0]}: program nie liczy różnicy kursowej od tej zapłaty, "
        "bo nie przechodzi przez rachunek ani wyciąg. Tę różnicę rozlicz poza programem: dzień zapłaty to dzień uregulowania zobowiązania w jakiejkolwiek formie "
        f"({podstawa})."
    )


def _ocena_zaplat(conn: sqlite3.Connection, faktura_zakupu_id: int) -> KomunikatKosztu:
    """Ocena zapłat jednej faktury zakupu.

    Zapłaty to pozycje wyciągu przypięte przez dopasowanie
    (`wyciag_pozycja.faktura_zakupu_id`, kwota ujemna) oraz zapisy
    `zaplata_bez_rachunku`. Pozycja wyciągu liczy się jako zapłata na
    rachunek z wykazu tylko wtedy, gdy wykaz potwierdził ten rachunek
    na dzień zlecenia przelewu (`wyciag_pozycja.data_zlecenia`, dowód z `weryfikacja_rachunku`). Bez daty zlecenia
    zapłata nie jest oceniana: wpada do `bez_daty`, bo program nie zgaduje daty z waluty (art. 22p ust. 1 pkt 2 i ust. 4 pkt 1 PIT).
    Zawiadomienie ZAW-NR wiąże się z zapłatą przez najwcześniejszą datę
    złożenia po dacie zlecenia przelewu; `komunikat_kosztu` sprawdza termin 7 dni od zlecenia, przesunięty na
    dzień roboczy. Rachunek spoza wykazu ma skutek tylko przy czynnym podatniku VAT, więc status dostawcy bierze się z odpowiedzi wykazu na dzień zlecenia przelewu.

    Faktura w walucie obcej: próg liczy się po kursie VAT (`kwoty_pln_zakupu`), a koszt po kursie NBP faktury
    (`kurs_nbp`); program nie zapisuje kursu z dnia zapłaty. Zapłata z rachunku w złotych liczy się z części
    faktury z wiersza `roznica_kursowa` (patrz `_kwota_zaplaty_pln`), nie z kwoty z wyciągu."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        faktura = conn.execute(
            "SELECT sprzedawca_nip, brutto, waluta, kurs_nbp, data_wystawienia, kraj_dostawcy, art17_dostawa "
            "FROM faktura_zakupu WHERE id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        if faktura is None:
            raise NieprawidloweDaneError(
                f"Nie ma faktury zakupu o id={faktura_zakupu_id}.",
                kod="zaplata.brak_faktury",
            )
        nip = faktura["sprzedawca_nip"]
        # Próg 15 000 zł jest w złotych, więc brutto idzie po kursie VAT (`kwoty_pln_zakupu`), a kwoty zapłat po
        # kursie PIT faktury (`kurs_nbp`), którym zaksięgowano koszt. Bez kursu nie wiadomo, czy próg przekroczono:
        # komunikat to brak, nie zgadnięta odpowiedź.
        try:
            _, brutto_pln = kwoty_pln_zakupu(conn, faktura_zakupu_id)
            kurs = _kurs_faktury(faktura)
        except (BankError, NieprawidloweDaneError) as blad:
            if blad.kod not in ("bank.mpp_brak_kursu", "zaplata.brak_kursu_nbp"):
                raise
            return KomunikatKosztu(
                wylaczenia=(),
                nieustalone=(),
                ostrzezenia=(),
                tekst=(
                    "Nie ustalono kosztu: faktura jest w walucie obcej bez kursu, więc nie wiadomo, "
                    f"czy transakcja przekracza 15 000 zł. {blad}"
                ),
            )
        # Import usług, WNT i dostawa rozliczana przez nabywcę: sprzedawca nie jest tu czynnym podatnikiem VAT.
        rozlicza_nabywca = bool(faktura["art17_dostawa"]) or (faktura["kraj_dostawcy"] or "PL") != "PL"
        platnosci: list[Platnosc] = []
        for w in conn.execute(
            "SELECT id, data_waluty, data_zlecenia, kwota, kontrahent_rachunek, rachunek_wlasny, zaplata_mpp "
            "FROM wyciag_pozycja WHERE faktura_zakupu_id = ? ORDER BY data_waluty, id",
            (faktura_zakupu_id,),
        ).fetchall():
            kwota = Decimal(w["kwota"])
            if kwota >= 0:
                continue
            try:
                kwota_pln = _kwota_zaplaty_pln(
                    conn,
                    waluta_faktury=faktura["waluta"],
                    kurs=kurs,
                    faktura_zakupu_id=faktura_zakupu_id,
                    pozycja_id=w["id"],
                    kwota=-kwota,
                    rachunek_wlasny=w["rachunek_wlasny"],
                )
            except NieprawidloweDaneError as blad:
                # Kwoty tej jednej zapłaty program nie zna. Pozostałe zapłaty faktury oceniają się dalej.
                platnosci.append(
                    Platnosc(
                        data=date.fromisoformat(w["data_waluty"]),
                        kwota=None,
                        powod_nieustalenia=str(blad),
                    )
                )
                continue
            rachunek = _znormalizuj(w["kontrahent_rachunek"] or "")
            data_zlecenia = date.fromisoformat(w["data_zlecenia"]) if w["data_zlecenia"] is not None else None
            w_wykazie = False
            zaw_nr = None
            if rachunek and data_zlecenia is not None:
                w_wykazie = (
                    conn.execute(
                        "SELECT 1 FROM weryfikacja_rachunku "
                        "WHERE nip = ? AND rachunek_znormalizowany = ? "
                        "AND przypisany = 1 AND data_sprawdzenia = ? LIMIT 1",
                        (nip, rachunek, w["data_zlecenia"]),
                    ).fetchone()
                    is not None
                )
            if rachunek and data_zlecenia is not None:
                najwczesniejsze = conn.execute(
                    "SELECT MIN(data_zlozenia) AS d FROM zawiadomienie_zaw_nr "
                    "WHERE nip = ? AND rachunek_znormalizowany = ? "
                    "AND data_zlozenia >= ?",
                    (nip, rachunek, w["data_zlecenia"]),
                ).fetchone()["d"]
                if najwczesniejsze is not None:
                    zaw_nr = date.fromisoformat(najwczesniejsze)
            platnosci.append(
                Platnosc(
                    data=date.fromisoformat(w["data_waluty"]),
                    kwota=kwota_pln,
                    w_wykazie=w_wykazie,
                    zaplata_mpp=bool(w["zaplata_mpp"]),
                    zaw_nr=zaw_nr,
                    objety_zawiadomieniem_pierwszej_zaplaty=_objety_zawiadomieniem_pierwszym(
                        conn, nip, rachunek, data_zlecenia
                    ),
                    dostawca_czynny=(
                        False
                        if rozlicza_nabywca
                        else None if data_zlecenia is None else _dostawca_czynny(conn, nip, data_zlecenia)
                    ),
                    zlecenie=data_zlecenia,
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

    return komunikat_kosztu(
        brutto=brutto_pln,
        data_wystawienia=date.fromisoformat(faktura["data_wystawienia"]),
        platnosci=platnosci,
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
    #: Powód, dla którego nie wiadomo, ile z faktury zapłacono (zapłata bez kwoty w walucie faktury). `None`,
    #: gdy wiadomo. Wtedy tytuł przelewu i komunikat MPP się nie podaje, bo można by zapłacić całość drugi raz.
    nieustalona: str | None = None

    @property
    def tekst_tytulu(self) -> str:
        """Kolumna „Tytuł przelewu” w oknie, na stronie i w CLI: tytuł, a bez niego powód, dlaczego go nie ma.
        Zapłata nieustalona nie jest brakiem numeru KSeF, więc dostaje własny powód."""
        if self.tytul_przelewu is not None:
            return self.tytul_przelewu
        if self.zaplacona:
            return "zapłacona"
        if self.nieustalona is not None:
            return "nie ustalono zapłaty: tytuł przelewu nie jest podany"
        return "brak numeru KSeF: tytuł bez numeru KSeF"


_KODY_ZAPLATY_BEZ_KWOTY = ("kontrahent.zaplata_bez_kwoty_w_walucie", "kontrahent.zaplata_gotowkowa_w_walucie")


def _zaplacono(conn: sqlite3.Connection, faktura_zakupu_id: int) -> Decimal:
    """Suma zapłat faktury zakupu w walucie faktury, tak jak jej brutto. Zapłata z wyciągu wchodzi, gdy rachunek ma
    walutę faktury, albo gdy przy tej pozycji jest wiersz różnicy kursowej z kwotą w walucie faktury. Zapłata
    gotówkowa jest w złotych, więc wchodzi tylko przy fakturze w PLN. Reszta to `BankError`: program nie przelicza
    kwot kursem na oko, więc nie wie, ile z faktury zapłacono, i nie oznacza jej jako zapłaconej."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    waluta_faktury = conn.execute(
        "SELECT waluta FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()[0]
    suma = Decimal(0)
    for pozycja_id, kwota, rachunek, kwota_waluty in conn.execute(
        "SELECT p.id, p.kwota, p.rachunek_wlasny, r.kwota_waluty FROM wyciag_pozycja AS p "
        "LEFT JOIN roznica_kursowa AS r ON r.pozycja_id = p.id WHERE p.faktura_zakupu_id = ? ORDER BY p.id",
        (faktura_zakupu_id,),
    ).fetchall():
        if kwota_waluty is not None:
            suma += Decimal(kwota_waluty)
            continue
        waluta_rachunku = bank_dopasowanie.waluta_wyciagu(conn, rachunek or "")
        if waluta_rachunku != waluta_faktury:
            raise BankError(
                f"Zapłata z pozycji wyciągu {pozycja_id} jest z rachunku w walucie "
                f"{waluta_rachunku or 'nieznanej'}, a faktura w {waluta_faktury}, i nie ma wiersza różnicy "
                "kursowej z kwotą w walucie faktury.",
                kod="kontrahent.zaplata_bez_kwoty_w_walucie",
            )
        suma += -Decimal(kwota)
    for (kwota,) in conn.execute(
        "SELECT kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchall():
        if waluta_faktury != "PLN":
            raise BankError(
                f"Zapłata gotówkowa jest w złotych, a faktura w {waluta_faktury}: kwota w walucie faktury nieznana.",
                kod="kontrahent.zaplata_gotowkowa_w_walucie",
            )
        suma += Decimal(kwota)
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
    for faktura in faktury_wymagajace_sprawdzenia(conn):
        if faktura.faktura_zakupu_id in pominiete:
            continue
        try:
            zaplacona = _zaplacono(conn, faktura.faktura_zakupu_id) >= faktura.brutto
            nieustalona: str | None = None
        except BankError as blad:
            if blad.kod not in _KODY_ZAPLATY_BEZ_KWOTY:
                raise
            zaplacona = False
            nieustalona = str(blad)
        tytul = (
            None
            if faktura.nr_ksef is None or zaplacona or nieustalona is not None
            else bank_dopasowanie.tytul_przelewu_za_fakture_zakupu(faktura.nr_ksef, faktura.numer_faktury)
        )
        obowiazek = bank_dopasowanie.obowiazek_108g(
            conn,
            nip=faktura.sprzedawca_nip,
            nr_ksef=faktura.nr_ksef,
            data_platnosci=data_platnosci,
        )
        mpp: str | None
        if nieustalona is not None:
            mpp = (
                f"Nie ustalono, czy faktura jest zapłacona: {nieustalona}. "
                "Tytułu przelewu i komunikatu MPP nie podaje się, dopóki to nie jest jasne."
            )
        elif zaplacona:
            mpp = "Faktura jest już zapłacona: nie rób drugiego przelewu."
        else:
            try:
                mpp = bank_przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura.faktura_zakupu_id, data_platnosci)
            except BankError as blad:
                mpp = f"komunikat MPP nie powstaje: {blad}"
        pozycje.append(
            PlatnoscDoZaplaty(
                faktura=faktura, tytul_przelewu=tytul, komunikat_mpp=mpp, obowiazek_108g=obowiazek,
                zaplacona=zaplacona, nieustalona=nieustalona,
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
        if f.nr_ksef is not None and not pozycja.zaplacona and pozycja.nieustalona is None:
            numery_po_dostawcy.setdefault(f.sprzedawca_nip, []).append(f.nr_ksef)
    zbiorcze = {
        nip: bank_przelew_zbiorczy.tytul_za_faktury(conn, numery)
        for nip, numery in numery_po_dostawcy.items()
        if len(set(numery)) >= 2
    }
    return [
        replace(
            pozycja,
            przelew_zbiorczy=(
                None
                if pozycja.zaplacona or pozycja.nieustalona is not None
                else zbiorcze.get(pozycja.faktura.sprzedawca_nip)
            ),
        )
        for pozycja in pozycje
    ]
