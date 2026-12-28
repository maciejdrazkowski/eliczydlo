"""Kompozycja „sprawdź na białej liście -> zapisz do cache".

Jedyne miejsce łączące `kontrahenci.bialalista` (sieć) z
`kontrahenci.cache` (zapis) — CLI i kreator faktur GUI (zakres
zadania punkt 3: "wynik trafia do cache, tak jak przy `kontrahenci
sprawdz`") wołają WYŁĄCZNIE tę funkcję, żeby nie mieć dwóch niezależnych
implementacji tej samej sklejki."""

from __future__ import annotations

import calendar
import sqlite3
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING

import httpx
from lxml import etree

from eliczydlo.bledy import BankError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik, sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.odtworz import ZakupXmlError
from eliczydlo.kontrahenci import bialalista, gus, vies
from eliczydlo.kontrahenci.gus import WynikGus
from eliczydlo.kontrahenci.vies import WynikVies
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.bank import rozrachunki as bank_rozrachunki
from eliczydlo.bank.dopasowanie import data_zlecenia_zmienia_ocene, waluta_wyciagu
from eliczydlo.bank.przelew_mpp import kwoty_pln_zakupu
from eliczydlo.bank import przelew_zbiorczy as bank_przelew_zbiorczy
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

        # Wykaz odpowiedział, że takiego podmiotu nie ma: to wiedza o dniu zapytania, nie brak odpowiedzi.
        if wynik.blad is None and wynik.request_id and not wynik.znaleziony:
            kontrahenci_cache.zapisz_status_na_dzien(
                conn,
                nip=nip,
                dzien=dzien,
                status_vat="Niezarejestrowany",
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
    if faktura_zakupu_id is not None:
        # Potwierdzenie rachunku zdejmuje fakturę z listy do sprawdzenia, więc musi dotyczyć jej sprzedawcy.
        # Odmowa przed zapytaniem do wykazu: nie ma czego zapisywać ani czego sprawdzać. Jedyne miejsce tej
        # reguły: `_sprawdz_nip_sprzedawcy` nadaje kod `rachunek.*`, a drugi strażnik by go przesłaniał.
        _sprawdz_nip_sprzedawcy(conn, nip, faktura_zakupu_id)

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
                    # Zapytanie, które padło, nie sprawdziło rachunku: wpis liczy się jako nieudany.
                    "wynik": "blad" if wynik.blad else "ok",
                    "faktura_zakupu_id": faktura_zakupu_id,
                },
            )

        return wynik


# Faktura VAT RR (z wystawienia i z zapłaty) idzie do rolnika ryczałtowego, który nie jest podatnikiem VAT
# czynnym: art. 117ba § 1 ordynacji podatkowej odpowiada tylko za dostawcę VAT czynnego, a jej tytuł przelewu
# i zapłata są w `vat_rr`.
_BEZ_VAT_RR_SQL = """
    NOT EXISTS (
        SELECT 1 FROM faktura_rr AS r
         WHERE r.faktura_zakupu_id = f.id OR r.faktura_zakupu_wystawienia_id = f.id
    )
"""

# Faktury zakupu, których rachunek podlega sprawdzeniu w białej liście VAT: polski NIP z dziesięcioma cyframi,
# nie VAT RR i nie wycofane (art. 17). Lista do sprawdzenia i liczniki kafla biorą ten sam zbiór, więc warunek stoi
# w jednym miejscu.
# Zagraniczny dostawca bez polskiego NIP nie ma czego sprawdzić, a naprawa z `--nip None` nie dałaby się wykonać.
_ZBIOR_DO_BIALEJ_LISTY_SQL = f"""
    f.sprzedawca_nip IS NOT NULL
    AND f.anulowany_powod IS NULL
    AND length(f.sprzedawca_nip) = 10
    AND f.sprzedawca_nip NOT GLOB '*[^0-9]*'
    AND {_BEZ_VAT_RR_SQL}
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

    Próg liczy się w złotych (`_przekracza_prog`): faktura w walucie obcej bez kursu
    zostaje na liście, bo nie wiadomo, czy próg przekracza."""
    if prog is None:
        prog = rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date.today())
    bez_sprawdzenia = _faktury_zakupu(
        conn,
        f"""
        WHERE {_ZBIOR_DO_BIALEJ_LISTY_SQL}
          AND NOT EXISTS (
                SELECT 1 FROM weryfikacja_rachunku AS w
                 WHERE w.faktura_zakupu_id = f.id AND w.przypisany = 1
                   AND w.nip = f.sprzedawca_nip
          )
        """,
        (),
    )
    return [f for f in bez_sprawdzenia if _przekracza_prog_faktury(conn, f, prog)]


def _polski_nip(nip: str | None) -> bool:
    """Ten sam warunek NIP co w `_ZBIOR_DO_BIALEJ_LISTY_SQL`, dla faktur już odczytanych."""
    return nip is not None and len(nip) == 10 and nip.isascii() and nip.isdigit()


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
    # Faktura VAT RR ma własny tor (tytuł przelewu w `vat_rr`), a wycofanej nie ma czego opłacać, więc na tę listę
    # nie wchodzą.
    return _faktury_zakupu(
        conn,
        """
        WHERE f.anulowany_powod IS NULL AND NOT EXISTS (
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
    # Faktura bez polskiego NIP sprzedawcy nie ma rachunku do sprawdzenia w wykazie MF, więc obowiązku nie ma.
    return [
        f
        for f in faktury_do_zaplaty(conn)
        if _polski_nip(f.sprzedawca_nip)
        and _przekracza_prog_faktury(conn, f, prog)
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
                        ORDER BY (w2.przypisany IS NULL), w2.data_sprawdzenia DESC, w2.id DESC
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


def _dzien_zapisu_kontrahenta(poprzedni: KontrahentCache | None, dzisiaj: date) -> date:
    """Dzień zapisu kontrahenta. Gdy przenoszony jest status VAT, to dzień jego sprawdzenia, bo `data_zapisu`
    opisuje status; bez statusu zapis dostaje `dzisiaj`."""
    if poprzedni is not None and poprzedni.status_vat is not None:
        return date.fromisoformat(poprzedni.data_zapisu)
    return dzisiaj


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
                na_dzien=_dzien_zapisu_kontrahenta(poprzedni, date.today()),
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
    się od rachunków, na które płacono temu samemu sprzedawcy wcześniej;
    `brak_xml` — plik XML faktury nie istnieje albo nie daje się odczytać, więc rachunku nie wiadomo (`rachunek` puste).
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
    #: Tylko dla `inny_rachunek`: rachunki wcześniejszych płatności, po przecinku.
    rachunek_poprzedni: str | None = None


#: Zakres skrzynki zakupów: faktury zakupu wystawione w tym oknie. Starsza
#: nieopłacona faktura to zwykle zaległość albo zapłata poza wyciągiem
#: (gotówka, karta), której program nie widzi; ostrzeżenie przed przelewem
#: dotyczy faktur, które dopiero mają zostać zapłacone.
OKNO_ZAKUPOW_MIESIACE = 12

_GROSZ = Decimal("0.01")

#: Kod odmowy, gdy ścieżka XML faktury zakupu jest w bazie, a pliku nie da się odczytać.
KOD_BRAK_XML_ZAKUPU = "zakup.brak_xml"


def rachunki_faktury_zakupu(
    conn: sqlite3.Connection, faktura_zakupu_id: int
) -> tuple[str, ...]:
    """Rachunki sprzedawcy prosto z DOKUMENTU faktury zakupu (elementy
    FA `Platnosc/RachunekBankowy/NrRB`), znormalizowane do samych cyfr
    tak samo jak przy zapisie sprawdzenia (`weryfikacja_rachunku`
    .rachunek_znormalizowany). Schemat FA dopuszcza do stu rachunków,
    a wersje schematu różnią się przestrzenią nazw, więc czytanie po
    nazwach lokalnych. Faktura bez pliku XML albo bez elementu
    `Platnosc` daje pustą krotkę. Ścieżka ustawiona w bazie, a pliku bez odczytu, rzuca `NieprawidloweDaneError`
    z kodem `KOD_BRAK_XML_ZAKUPU`: brak wiedzy, nigdy zgadywanie."""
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
    except (OSError, etree.XMLSyntaxError) as blad:
        # Ścieżka jest w bazie, więc brak pliku albo uszkodzony XML to brak dokumentu, a nie faktura bez rachunku.
        raise NieprawidloweDaneError(
            f"Nie da się odczytać pliku XML faktury zakupu id={faktura_zakupu_id}: {blad}",
            kod=KOD_BRAK_XML_ZAKUPU,
        ) from blad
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
    z ujemną kwotą przypiętej do jego faktury (`wyciag_pozycja.faktura_zakupu_id`) albo rozdzielonej na jego faktury
    (`wyciag_pozycja_przypisanie_zakup`), bo przelew wyszedł tam, gdzie wskazuje wyciąg, oraz rachunki z dokumentów
    tych jego tak opłaconych faktur, których pozycje wyciągu nie niosą rachunku kontrahenta. Dostawca z kilkoma
    rachunkami (np. zwykłym i VAT) ma wszystkie w zestawie, więc nowy rachunek jest „inny" tylko wtedy, gdy nie
    należy do żadnego ze starych. Faktura bez dokumentu XML wnosi tylko rachunek z wyciągu;
    pusty zestaw znaczy brak wiedzy, nie zgadywanie."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        pozycje = conn.execute(
            "SELECT w.faktura_zakupu_id, w.kwota, w.kontrahent_rachunek FROM wyciag_pozycja AS w "
            "JOIN faktura_zakupu AS f ON f.id = w.faktura_zakupu_id "
            "WHERE f.sprzedawca_nip = ? "
            "UNION ALL "
            "SELECT a.faktura_zakupu_id, w.kwota, w.kontrahent_rachunek "
            "FROM wyciag_pozycja_przypisanie_zakup AS a "
            "JOIN wyciag_pozycja AS w ON w.id = a.pozycja_id "
            "JOIN faktura_zakupu AS f ON f.id = a.faktura_zakupu_id "
            "WHERE f.sprzedawca_nip = ?",
            (nip, nip),
        ).fetchall()
    finally:
        conn.row_factory = poprzednie
    znane: set[str] = set()
    faktury: set[int] = set()
    # Faktura z rachunkiem kontrahenta w pozycjach wyciągu zna go z wyciągu, czyli z miejsca, gdzie poszły pieniądze.
    # Jej rachunek z XML bywa podstawiony, więc nie wolno go uczyć: zapłata na inny rachunek zdjęłaby ostrzeżenie.
    z_rachunkiem_z_wyciagu: set[int] = set()
    for w in pozycje:
        faktura_id = int(w["faktura_zakupu_id"])
        faktury.add(faktura_id)
        if _znormalizuj(w["kontrahent_rachunek"] or ""):
            z_rachunkiem_z_wyciagu.add(faktura_id)
        if Decimal(w["kwota"]) < 0:
            znane.add(_znormalizuj(w["kontrahent_rachunek"] or ""))
    znane.discard("")
    for faktura_id in sorted(faktury - z_rachunkiem_z_wyciagu):
        try:
            znane.update(rachunki_faktury_zakupu(conn, faktura_id))
        except NieprawidloweDaneError as blad:
            # Faktura bez czytelnego XML nie wnosi rachunku z dokumentu, pomijamy ją bez zgadywania.
            if blad.kod != KOD_BRAK_XML_ZAKUPU:
                raise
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
    """Faktury zakupu NIEOPLACONE (bez zapłaty albo z resztą do zapłaty), których rachunek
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
        # bez pominięcia; resztę do zapłaty liczy `reszta_zakupu_do_zaplaty` niżej.
        kandydaci = conn.execute(
            "SELECT f.id, f.numer_faktury, f.sprzedawca_nip, f.sprzedawca_nazwa, f.waluta "
            "FROM faktura_zakupu AS f "
            "WHERE f.data_wystawienia >= ? "
            "  AND f.anulowany_powod IS NULL "
            "  AND NOT EXISTS (SELECT 1 FROM pominiecie_faktury_zakupu AS p "
            "                   WHERE p.faktura_zakupu_id = f.id) "
            "ORDER BY f.data_wystawienia, f.id",
            (od,),
        ).fetchall()
    finally:
        conn.row_factory = poprzednie
    # Lokalnie: bank importuje kontrahentów przez przelew_mpp, więc import na poziomie modułu tworzy cykl.
    from eliczydlo.bank import rozrachunki as bank_rozrachunki

    nieoplacone = [
        f
        for f in kandydaci
        if bank_rozrachunki.reszta_zakupu_do_zaplaty(
            conn, f["id"], rv_model.kwota_wiersza_zakupu(conn, f["id"]), f["waluta"]
        )
        is not None
    ]
    ostrzezenia: list[OstrzezenieZaplaty] = []
    # Zestaw rachunków poprzedniej płatności liczony raz na sprzedawcę:
    # bez tego każda faktura z tym samym NIP czytałaby pliki od nowa.
    poprzednie_rachunki: dict[str, frozenset[str]] = {}
    for f in nieoplacone:
        try:
            rachunki = rachunki_faktury_zakupu(conn, f["id"])
        except NieprawidloweDaneError as blad:
            if blad.kod != KOD_BRAK_XML_ZAKUPU:
                raise
            ostrzezenia.append(
                OstrzezenieZaplaty(
                    rodzaj="brak_xml",
                    faktura_zakupu_id=f["id"],
                    numer_faktury=f["numer_faktury"],
                    sprzedawca_nip=f["sprzedawca_nip"],
                    sprzedawca_nazwa=f["sprzedawca_nazwa"] or "",
                    brutto=rv_model.brutto_nalezne_zakupu(conn, f["id"]),
                    waluta=f["waluta"],
                    rachunek="",
                )
            )
            continue
        for rachunek in rachunki:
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
            if sprawdzenie is not None and sprawdzenie["przypisany"] == 1:
                # Rachunek potwierdzony w wykazie: porównanie z poprzednimi płatnościami go nie dotyczy.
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

@dataclass(frozen=True)
class ZawiadomienieZawNr:
    """Zapisane zawiadomienie ZAW-NR: id wpisu, NIP kontrahenta, rachunek (same cyfry) i dzień złożenia."""

    id: int
    nip: str
    rachunek: str
    data_zlozenia: date


def zapisz_zawiadomienie_zaw_nr(
    conn: sqlite3.Connection,
    *,
    nip: str,
    rachunek: str,
    data_zlozenia: date,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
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
    # Zawiadomienie z przyszłości wpisane na zapas byłoby przed dniem, w którym go nie złożono, i zdejmowałoby
    # wyłączenie kosztu z zapłat, których jeszcze nie ma. Odmowa przed zapisem, bo wpisu nie da się potem tak oceniać.
    if data_zlozenia > (_dzis() if dzisiaj is None else dzisiaj):
        raise NieprawidloweDaneError(
            f"ZAW-NR z dnia {data_zlozenia.isoformat()} jest z przyszłości. Wpisz dzień, w którym zawiadomienie złożono.",
            kod="kontrahent.zaw_nr_data_z_przyszlosci",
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


def lista_zawiadomien_zaw_nr(conn: sqlite3.Connection) -> tuple[ZawiadomienieZawNr, ...]:
    """Wszystkie zapisane zawiadomienia ZAW-NR, od najwcześniejszego dnia złożenia. Czysty odczyt."""
    return tuple(
        ZawiadomienieZawNr(int(w[0]), str(w[1]), str(w[2]), date.fromisoformat(str(w[3])))
        for w in conn.execute(
            "SELECT id, nip, rachunek_znormalizowany, data_zlozenia FROM zawiadomienie_zaw_nr ORDER BY data_zlozenia, id"
        ).fetchall()
    )


def usun_zawiadomienie_zaw_nr(
    conn: sqlite3.Connection,
    *,
    zawiadomienie_id: int,
    powod: str,
    kontekst: Kontekst,
) -> None:
    """Usuwa błędnie wpisane zawiadomienie ZAW-NR. Koszt wraca do oceny bez niego. Powód jest obowiązkowy i zostaje
    w dzienniku razem z dawnym wpisem, żeby usunięcie zostawiło ślad, a nie ciche zniknięcie."""
    powod = powod.strip()
    if not powod:
        raise NieprawidloweDaneError(
            "Podaj powód usunięcia zawiadomienia ZAW-NR; zostaje w dzienniku.",
            kod="kontrahent.zaw_nr_brak_powodu",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = conn.execute(
                "SELECT nip, rachunek_znormalizowany, data_zlozenia FROM zawiadomienie_zaw_nr WHERE id = ?",
                (zawiadomienie_id,),
            ).fetchone()
            if wiersz is None:
                raise NieprawidloweDaneError(
                    f"Nie ma zawiadomienia ZAW-NR nr {zawiadomienie_id}. Numery pokazuje lista zawiadomień.",
                    kod="kontrahent.zaw_nr_brak_wpisu",
                )
            conn.execute("DELETE FROM zawiadomienie_zaw_nr WHERE id = ?", (zawiadomienie_id,))
            dziennik.zapisz(
                conn,
                operacja="zawiadomienie_zaw_nr_usuniete",
                encja="zawiadomienie_zaw_nr",
                encja_id=zawiadomienie_id,
                dane_przed={"nip": wiersz[0], "rachunek": wiersz[1], "data_zlozenia": wiersz[2]},
                dane_po={"powod": powod},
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

    Faktury VAT RR nie przyjmują tu gotówki: jej zapis należy do zapłaty RR
    (`rr zaplac --forma gotowka`), która rozstrzyga też odliczenie i zwrot.
    Wpis z tej drogi zablokowałby potem tę zapłatę nadpłatą.

    Odmawia też dnia zapłaty późniejszego niż `dzisiaj` (domyślnie dziś) i nadpłaty faktury."""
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
        conn,
        faktura_zakupu_id=faktura_zakupu_id,
        data=data,
        kwota_tekst=kwota_tekst,
        kontekst=kontekst,
        dzisiaj=dzisiaj,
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


def komunikat_cofniecia_zaplaty_rr(conn: sqlite3.Connection, faktura_zakupu_id: int) -> str | None:
    """Odmowa cofnięcia gotówki za fakturę VAT RR, a `None` dla zwykłej faktury zakupu. Zapłatę RR cofa wyłącznie
    `rr cofnij-zaplate`: on odwraca odliczenie, zwrot w KPiR i wiersz rejestru VAT, a samo zdjęcie wiersza gotówki
    zostawiłoby fakturę zapłaconą bez zapłaty. Tę odmowę dają obie drogi cofnięcia gotówki: ta i `vat-kasowy cofnij`.
    Korekty `rr cofnij-zaplate` nie obejmuje (odmawia dla niej), więc gotówki za jej rozliczenie program nie cofa."""
    rr = _id_faktury_rr(conn, faktura_zakupu_id)
    if rr is None:
        return None
    rr_id, rodzaj = rr
    if rodzaj == "korekta":
        return (
            f"Gotówka za fakturę zakupu id={faktura_zakupu_id} to rozliczenie korekty VAT RR (rr id={rr_id}). "
            "`rr cofnij-zaplate` nie obejmuje korekty, więc tej gotówki program nie cofa. Nic nie cofnięto."
        )
    return (
        f"Faktura zakupu id={faktura_zakupu_id} to faktura VAT RR (rr id={rr_id}). Jej gotówkę cofa "
        f"`rr cofnij-zaplate --id {rr_id}`, bo ten zapis rozstrzyga też odliczenie i zwrot. Nic nie cofnięto."
    )


def _wlaczone_korekty_naleznosci(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[int, ...]:
    """Korekty wchodzące do należności faktury zakupu: te, które grupowanie wiąże z tą fakturą, bez własnej zapłaty.
    Ta sama reguła co na liście „Do zapłaty”, żeby odmowa nadpłaty liczyła się od tej samej kwoty."""
    pominiete = {
        int(w[0]) for w in conn.execute("SELECT faktura_zakupu_id FROM pominiecie_faktury_zakupu").fetchall()
    }
    kandydaci = [f for f in faktury_do_zaplaty(conn) if f.faktura_zakupu_id not in pominiete]
    grupy = bank_rozrachunki.korekty_zakupu(
        conn,
        [bank_rozrachunki.KandydatZakupu(f.faktura_zakupu_id, f.nr_ksef, f.waluta) for f in kandydaci],
    )
    return tuple(k for k in grupy.get(faktura_zakupu_id, []) if not bank_rozrachunki.ma_zaplate_zakupu(conn, k))


def _naleznosc_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[Decimal, Decimal]:
    """Należność faktury zakupu po korektach bez własnej zapłaty: (brutto w walucie faktury, brutto w złotych).
    Brak kursu w złotych to `BankError` z `kwoty_pln_zakupu`."""
    korekty = _wlaczone_korekty_naleznosci(conn, faktura_zakupu_id)
    waluty = rv_model.brutto_nalezne_zakupu(conn, faktura_zakupu_id) + sum(
        (rv_model.brutto_nalezne_zakupu(conn, k) for k in korekty), Decimal(0)
    )
    pln = sum((kwoty_pln_zakupu(conn, i)[1] for i in (faktura_zakupu_id, *korekty)), Decimal(0))
    return waluty, pln


def _zapisz_zaplate_bez_rachunku(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    data: date,
    kwota_tekst: str,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> Decimal:
    """Wspólny zapis gotówki: sprawdza fakturę, dzień i nadpłatę, wpisuje wiersz i ślad w dzienniku."""
    kwota = _kwota_zaplaty(kwota_tekst)
    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura = conn.execute(
                "SELECT waluta, kurs_nbp FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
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
            waluta = str(faktura[0])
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
            # więc taki wpis zablokowałby JPK bez drogi wyjścia. Należność (z korektami bez własnej zapłaty) liczy się
            # tak samo jak na liście „Do zapłaty”, w złotych jak przy progu MPP.
            try:
                naleznosc_waluty, brutto_pln = _naleznosc_zakupu(conn, faktura_zakupu_id)
            except BankError as blad:
                raise NieprawidloweDaneError(str(blad), kod=_kod_braku_kwoty_pln(blad)) from blad
            try:
                zaplacone = _zaplacono_w_zlotych(conn, faktura_zakupu_id, waluta, faktura[1])
            except BankError as blad:
                # Zapłata z rachunku, której część w walucie faktury program nie zna, nie daje sumy: nadpłaty nie ocenia.
                raise NieprawidloweDaneError(str(blad), kod="zaplata.brak_kursu") from blad
            # Faktura w walucie: brutto w złotych idzie po kursie VAT (art. 31a ustawy o VAT), a zapłata w złotych po
            # kursie dnia zapłaty, którego program nie zna. Suma może więc rozjechać się z brutto przed pełnym
            # pokryciem, więc odmowa dopiero, gdy faktura już jest opłacona. W złotych odmowa od przekroczenia brutto.
            if waluta == "PLN":
                nadplata = zaplacone + kwota > brutto_pln
                opis_brutta = f"przekroczyłaby brutto {brutto_pln} zł"
            else:
                # Pokrycie liczy się w walucie faktury, tak jak jej brutto. Porównanie w złotych idzie dwoma kursami:
                # zapłaty po kursie NBP faktury, a brutto po kursie VAT. Gdy te kursy się różnią, suma w złotych może nie
                # dojść do brutto, choć wyciąg już pokrywa fakturę w walucie.
                pokryta = _zaplacono_z_wyciagu(conn, faktura_zakupu_id, waluta)
                brutto_waluty = naleznosc_waluty
                if pokryta >= brutto_waluty:
                    raise NieprawidloweDaneError(
                        f"Zapłaty z wyciągu za fakturę id={faktura_zakupu_id} wynoszą już {pokryta} {waluta}, a brutto "
                        f"to {brutto_waluty} {waluta}. Program nie wpisuje nadpłaty.",
                        kod="zaplata.nadplata",
                    )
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
                    f"{opis_brutta}. Program nie wpisuje nadpłaty; sprawdź wpisane zapłaty, a błędny wpis cofnij "
                    "(`kontrahenci zaplata-bez-rachunku-cofnij`).",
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


def cofnij_zaplate_bez_rachunku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    wpis_id: int,
    powod: str,
    kontekst: Kontekst,
) -> CofnietaZaplata:
    """Cofa zapłatę gotówką `wpis_id` tej faktury zakupu, jeśli jest jej OSTATNIM wpisem. `wpis_id` to id wpisu
    pokazanego użytkownikowi: gdy po jego wyświetleniu dopisano późniejszą zapłatę, cofnięcie odmawia, zanim
    cokolwiek zapisze, bo cofnąć trzeba byłoby inną zapłatę niż ta, którą użytkownik widział. Wpis znika z
    `zaplata_bez_rachunku`, a w dzienniku zostaje jego dawny stan (data, kwota) i powód, więc korekta zostawia ślad,
    a nie ciche usunięcie. Powód jest obowiązkowy. Gotówki za fakturę VAT RR ta funkcja nie cofa: odmawia przed zapisem,
    a cofa ją `rr cofnij-zaplate`. Zwraca cofniętą kwotę i uwagę o korekcie kosztu w KPiR (art. 22p ust. 2 PIT)."""
    powod = powod.strip()
    if not powod:
        raise NieprawidloweDaneError(
            "Podaj powód cofnięcia zapłaty; zostaje w dzienniku.",
            kod="zaplata.brak_powodu",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            odmowa_rr = komunikat_cofniecia_zaplaty_rr(conn, faktura_zakupu_id)
            if odmowa_rr is not None:
                raise NieprawidloweDaneError(odmowa_rr, kod="zaplata.rr_cofniecie")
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
            if wiersz[0] != wpis_id:
                raise NieprawidloweDaneError(
                    f"Zapłata id={wpis_id} nie jest już ostatnią zapłatą gotówką tej faktury (ostatnia to "
                    f"id={wiersz[0]} z {wiersz[1]}, {formatuj_kwote(Decimal(wiersz[2]))} zł). "
                    "Odśwież listę i cofnij tę, która na niej jest.",
                    kod="zaplata.nie_ostatnia",
                )
            # Te same bramki co cofnięcie zapłaty z `podatki vat-kasowy cofnij`: zamknięty miesiąc, RR i dekret.
            from eliczydlo.uslugi import vat_kasowy as uslugi_vat_kasowy

            numer = conn.execute(
                "SELECT numer_faktury FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
            ).fetchone()[0]
            uslugi_vat_kasowy._sprawdz_mozna_cofnac_zaplate_bez_rachunku(
                cfg, conn, faktura_zakupu_id, str(numer), str(wiersz[1])
            )
            uwaga = uslugi_vat_kasowy.uwaga_o_korekcie_kosztu(conn, faktura_zakupu_id, str(wiersz[1]))
            conn.execute("DELETE FROM zaplata_bez_rachunku WHERE id = ?", (wiersz[0],))
            dziennik.zapisz(
                conn,
                operacja="zaplata_bez_rachunku_cofnieta",
                encja="zaplata_bez_rachunku",
                encja_id=wiersz[0],
                dane_przed={"faktura_zakupu_id": faktura_zakupu_id, "data": wiersz[1], "kwota": wiersz[2]},
                dane_po={"powod": powod},
            )
    return CofnietaZaplata(kwota=Decimal(wiersz[2]), uwaga=uwaga)


@dataclass(frozen=True)
class CofnietaZaplata:
    """Wynik cofnięcia zapłaty gotówką: cofnięta kwota i uwaga o korekcie kosztu w KPiR, gdy zapłata ponad próg ma
    wpis w KPiR za ten zakup. Uwaga jest pusta, gdy nie dotyczy."""

    kwota: Decimal
    uwaga: str


@dataclass(frozen=True)
class FakturaZZaplataBezRachunku:
    """Faktura zakupu z zapisem `zaplata_bez_rachunku`, do cofnięcia. Lista jest niezależna od „Do zapłaty”:
    zapłacona faktura z tej listy wypada, a pomyłkowa zapłata na pełną kwotę ma zostać dostępna do cofnięcia."""

    faktura_zakupu_id: int
    numer_faktury: str
    sprzedawca_nazwa: str
    #: Id ostatniej zapłaty bez rachunku tej faktury: to go podaje wołający przy `cofnij_zaplate_bez_rachunku`.
    wpis_id: int
    #: Dzień i kwota ostatniej zapłaty bez rachunku tej faktury: to ją cofa `cofnij_zaplate_bez_rachunku`.
    data_ostatniej: date
    kwota_ostatniej: Decimal


def faktury_z_zaplata_bez_rachunku(conn: sqlite3.Connection) -> tuple[FakturaZZaplataBezRachunku, ...]:
    """Faktury zakupu z co najmniej jednym zapisem `zaplata_bez_rachunku`, od najnowszego zapisu. Pozycja niesie
    ostatni zapis tej faktury (najwyższe id), czyli ten, który cofa `cofnij_zaplate_bez_rachunku`, a jej `wpis_id`
    wraca do cofnięcia. Faktury VAT RR są pominięte: ich gotówkę cofa `rr cofnij-zaplate`, a ta lista oferowałaby
    cofnięcie, które odmawia."""
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            "SELECT f.id, f.numer_faktury, f.sprzedawca_nazwa, z.id AS wpis_id, z.data, z.kwota "
            "FROM zaplata_bez_rachunku AS z JOIN faktura_zakupu AS f ON f.id = z.faktura_zakupu_id "
            # Ten sam predykat co `_id_faktury_rr`: wystawienie, zapłata albo rozliczenie korekty.
            "WHERE NOT EXISTS (SELECT 1 FROM faktura_rr AS r WHERE r.faktura_zakupu_wystawienia_id = f.id "
            "OR r.faktura_zakupu_id = f.id OR r.rozliczenie_zakup_id = f.id) "
            "ORDER BY z.id DESC"
        ).fetchall()
    finally:
        conn.row_factory = poprzednie
    # Pierwsze wystąpienie faktury w malejącej kolejności id to jej najnowszy zapis.
    ostatnie: dict[int, FakturaZZaplataBezRachunku] = {}
    for w in wiersze:
        if int(w["id"]) in ostatnie:
            continue
        ostatnie[int(w["id"])] = FakturaZZaplataBezRachunku(
            faktura_zakupu_id=int(w["id"]),
            numer_faktury=w["numer_faktury"],
            sprzedawca_nazwa=w["sprzedawca_nazwa"] or "",
            wpis_id=int(w["wpis_id"]),
            data_ostatniej=date.fromisoformat(w["data"]),
            kwota_ostatniej=Decimal(w["kwota"]),
        )
    return tuple(ostatnie.values())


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


def _brak_xml_przy_kwocie_pln(blad: Exception) -> bool:
    """Czy brak kwoty faktury w złotych wynika z pliku XML, a nie z kursu. `kwoty_pln_zakupu` zachowuje przyczynę w
    `__cause__`, więc ten odczyt nie porusza kodów, na których polegają listy i dopasowanie wyciągu."""
    return isinstance(blad.__cause__, ZakupXmlError)


def _kod_braku_kwoty_pln(blad: BankError) -> str:
    """Kod odmowy zapisu, gdy faktury nie wyliczy się w złotych. Brak XML to `zaplata.brak_xml_zakupu`, nie brak
    kursu: kursu użytkownik uzupełnia poleceniem, a pliku XML przywraca z kopii, więc kod może to rozróżnić."""
    return "zaplata.brak_xml_zakupu" if _brak_xml_przy_kwocie_pln(blad) else blad.kod


def _kurs_faktury(waluta: str, kurs_nbp: str | None) -> Decimal | None:
    """Kurs NBP faktury zakupu w walucie obcej; `None` dla PLN. Brak kursu albo kurs
    nie-liczbowy to odmowa: kwoty wyłączeń liczą się w złotych, a program nie zgaduje kursu."""
    if waluta == "PLN":
        return None
    # Kurs w bazie bywa zapisany z przecinkiem (`4,3100`).
    tekst = (kurs_nbp or "").strip().replace(",", ".")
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


def _pierwsza_zaplata_do_zaw_nr(conn: sqlite3.Connection, nip: str, rachunek: str) -> tuple[date | None, bool]:
    """Dzień zlecenia pierwszej zapłaty na `rachunek`, od której biegnie termin ZAW-NR (art. 22p ust. 4 pkt 1 PIT,
    art. 117ba § 3 pkt 2 OP), i czy kolejność zapłat jest nieustalona. Pierwszą jest zapłata, która bez zawiadomienia
    miałaby skutek: przelew na rachunek niepotwierdzony w wykazie na dzień zlecenia, za transakcję powyżej progu,
    nie w MPP i nie rozliczaną przez nabywcę (`data_zlecenia_zmienia_ocene`, ten sam zbiór co lista zapłat bez daty
    zlecenia). Druga wartość to `True`, gdy taka zapłata nie ma daty zlecenia: mogła być pierwsza, więc program nie
    orzeka o terminie. Wymaga `row_factory` = `sqlite3.Row`."""
    zaplaty = conn.execute(
        "SELECT w.data_zlecenia, w.kwota, w.kontrahent_rachunek, w.zaplata_mpp, w.faktura_zakupu_id, "
        "f.data_wystawienia, f.art17_dostawa, f.kraj_dostawcy "
        "FROM wyciag_pozycja AS w JOIN faktura_zakupu AS f ON f.id = w.faktura_zakupu_id "
        "WHERE f.sprzedawca_nip = ? "
        "UNION ALL "
        "SELECT w.data_zlecenia, w.kwota, w.kontrahent_rachunek, a.zaplata_mpp, a.faktura_zakupu_id, "
        "f.data_wystawienia, f.art17_dostawa, f.kraj_dostawcy "
        "FROM wyciag_pozycja_przypisanie_zakup AS a "
        "JOIN wyciag_pozycja AS w ON w.id = a.pozycja_id "
        "JOIN faktura_zakupu AS f ON f.id = a.faktura_zakupu_id "
        "WHERE f.sprzedawca_nip = ?",
        (nip, nip),
    ).fetchall()
    daty: list[date] = []
    bez_daty = False
    for z in zaplaty:
        if _znormalizuj(z["kontrahent_rachunek"] or "") != rachunek or not data_zlecenia_zmienia_ocene(
            conn,
            kwota=Decimal(z["kwota"]),
            zaplata_mpp=z["zaplata_mpp"],
            faktura_zakupu_id=z["faktura_zakupu_id"],
            data_wystawienia=z["data_wystawienia"],
            art17_dostawa=z["art17_dostawa"],
            kraj_dostawcy=z["kraj_dostawcy"],
        ):
            continue
        if z["data_zlecenia"] is None:
            bez_daty = True
            continue
        # Zapłata dostawcy, który wtedy nie był czynnym podatnikiem VAT, nie ma skutku w kosztach,
        # więc nie zaczyna biegu ZAW-NR.
        if _dostawca_czynny(conn, nip, date.fromisoformat(z["data_zlecenia"])) is False:
            continue
        potwierdzony = conn.execute(
            "SELECT 1 FROM weryfikacja_rachunku WHERE nip = ? AND rachunek_znormalizowany = ? "
            "AND przypisany = 1 AND data_sprawdzenia = ? LIMIT 1",
            (nip, rachunek, z["data_zlecenia"]),
        ).fetchone()
        if potwierdzony is None:
            daty.append(date.fromisoformat(z["data_zlecenia"]))
    return min(daty, default=None), bez_daty


def _koszt_w_kpir(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    netto: Decimal,
    vat: Decimal,
    waluta: str,
    kurs_nbp: str | None,
) -> Decimal | None:
    """Koszt faktury w złotych, który wchodzi do KPiR: netto plus VAT, którego program nie odlicza (ta sama
    reguła co rejestr VAT, `vat_nieodliczony`). Bez VAT na fakturze koszt to netto. Z VAT-em bez wpisu w rejestrze VAT
    z prawem do odliczenia `None`: program nie zgaduje, czy VAT wchodzi do kosztów. `None` też dla środka trwałego,
    bo jego koszt idzie przez odpisy, a kwotę odpisu program liczy osobno."""
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, srodek_trwaly FROM rejestr_vat_zakup "
        "WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    # Środek bez wiersza rejestru VAT (nabywca bez prawa do odliczenia) też idzie przez odpisy, więc nie ma netto.
    from eliczydlo.uslugi import kpir as uslugi_kpir

    if uslugi_kpir.czy_zakup_srodkiem(conn, faktura_zakupu_id):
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
    Odpowiedź wykazu na dzień zlecenia ma trzy stany: wiersz z `przypisany` 1 to True, wiersz z 0 (odmowa) to False,
    brak wiersza z przypisaniem to None. None to nie zgoda i nie odmowa: taka zapłata idzie do `niesprawdzone` w
    `komunikat_kosztu`. Wpis z awarii (`przypisany` NULL) nie liczy się jako odpowiedź.
    Zawiadomienie ZAW-NR liczy się tylko przy PIERWSZEJ zapłacie na dany rachunek (`_pierwsza_zaplata_do_zaw_nr`):
    pierwsze złożenie od dnia jej zlecenia, a `komunikat_kosztu` sprawdza termin 7 dni od tego zlecenia, przesunięty
    na dzień roboczy, i obejmuje nim też późniejsze zapłaty na ten rachunek. Gdy inna zapłata, która mogła być
    pierwsza, nie ma daty zlecenia, a na rachunek złożono ZAW-NR, nie wiadomo, czy obejmuje on tę zapłatę, więc
    idzie do `bez_daty`. Rachunek spoza wykazu ma skutek tylko przy czynnym podatniku VAT, więc status dostawcy
    bierze się z odpowiedzi wykazu na dzień zlecenia przelewu.

    Faktura w walucie obcej: próg liczy się po kursie VAT (`kwoty_pln_zakupu`), a koszt po kursie NBP faktury
    (`kurs_nbp`); program nie zapisuje kursu z dnia zapłaty. Zapłata z rachunku w złotych liczy się z części
    faktury z wiersza `roznica_kursowa` (patrz `_kwota_zaplaty_pln`), nie z kwoty z wyciągu."""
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
        # Środek rozpoznaje `kpir.czy_zakup_srodkiem`, także bez wiersza rejestru VAT (nabywca bez prawa do odliczenia).
        from eliczydlo.uslugi import kpir as uslugi_kpir

        srodek_trwaly = uslugi_kpir.czy_zakup_srodkiem(conn, faktura_zakupu_id)
        # Próg 15 000 zł jest w złotych, więc brutto idzie po kursie VAT (`kwoty_pln_zakupu`), a kwoty zapłat po
        # kursie PIT faktury (`kurs_nbp`), którym zaksięgowano koszt. Bez kursu nie wiadomo, czy próg przekroczono:
        # komunikat to brak, nie zgadnięta odpowiedź.
        try:
            _, brutto_pln = kwoty_pln_zakupu(conn, faktura_zakupu_id)
            kurs = _kurs_faktury(faktura["waluta"], faktura["kurs_nbp"])
        except (BankError, NieprawidloweDaneError) as blad:
            if blad.kod not in ("bank.mpp_brak_kursu", "zaplata.brak_kursu_nbp"):
                raise
            # Brak pliku XML i brak kursu to dwie różne przyczyny: tekst nazywa tę, która zachodzi.
            if isinstance(blad.__cause__, KsiegiError):
                przyczyna = rv_model.opis_braku_oryginalu(blad.__cause__.kod)
                opis = f"Nie ustalono kosztu: {przyczyna}, więc nie wiadomo, czy transakcja przekracza 15 000 zł."
            else:
                przyczyna = "bez czytelnego pliku XML" if _brak_xml_przy_kwocie_pln(blad) else "bez kursu NBP"
                opis = (
                    f"Nie ustalono kosztu: faktura jest w walucie obcej {przyczyna}, więc nie wiadomo, "
                    "czy transakcja przekracza 15 000 zł."
                )
            return KomunikatKosztu(
                wylaczenia=(),
                nieustalone=(),
                ostrzezenia=(),
                tekst=f"{opis} {blad}",
            )
        # Import usług, WNT i dostawa rozliczana przez nabywcę: sprzedawca nie jest tu czynnym podatnikiem VAT.
        rozlicza_nabywca = bool(faktura["art17_dostawa"]) or (faktura["kraj_dostawcy"] or "PL") != "PL"
        platnosci: list[Platnosc] = []
        # Przydział rozdziału niesie własną kwotę (ujemną, jak wyciąg) i swój znacznik MPP, nie kwotę całego przelewu.
        for w in conn.execute(
            "SELECT id, data_waluty, data_zlecenia, kwota, kontrahent_rachunek, rachunek_wlasny, zaplata_mpp "
            "FROM wyciag_pozycja WHERE faktura_zakupu_id = ? "
            "UNION ALL "
            "SELECT w.id, w.data_waluty, w.data_zlecenia, "
            "'-' || (a.kwota_grosze / 100) || '.' || printf('%02d', a.kwota_grosze % 100), "
            "w.kontrahent_rachunek, w.rachunek_wlasny, a.zaplata_mpp "
            "FROM wyciag_pozycja_przypisanie_zakup AS a "
            "JOIN wyciag_pozycja AS w ON w.id = a.pozycja_id "
            "WHERE a.faktura_zakupu_id = ? "
            "ORDER BY data_waluty, id",
            (faktura_zakupu_id, faktura_zakupu_id),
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
            dostawca_czynny = (
                False
                if rozlicza_nabywca
                else None if data_zlecenia is None else _dostawca_czynny(conn, nip, data_zlecenia)
            )
            w_wykazie: bool | None = False
            zaw_nr = None
            pierwsza = None
            if rachunek and data_zlecenia is not None:
                wynik_wykazu = conn.execute(
                    "SELECT MAX(przypisany) FROM weryfikacja_rachunku "
                    "WHERE nip = ? AND rachunek_znormalizowany = ? "
                    "AND data_sprawdzenia = ? AND przypisany IS NOT NULL",
                    (nip, rachunek, w["data_zlecenia"]),
                ).fetchone()[0]
                w_wykazie = None if wynik_wykazu is None else bool(wynik_wykazu)
                pierwsza, bez_daty_wczesniej = _pierwsza_zaplata_do_zaw_nr(conn, nip, rachunek)
                zlozenia = [
                    date.fromisoformat(z["data_zlozenia"])
                    for z in conn.execute(
                        "SELECT data_zlozenia FROM zawiadomienie_zaw_nr WHERE nip = ? AND rachunek_znormalizowany = ?",
                        (nip, rachunek),
                    ).fetchall()
                ]
                if bez_daty_wczesniej and zlozenia:
                    # Zapłata bez daty mogła być pierwsza, więc nie wiadomo, czy zawiadomienie obejmuje tę zapłatę.
                    data_zlecenia = None
                elif pierwsza is not None:
                    zaw_nr = min((d for d in zlozenia if d >= pierwsza), default=None)
            platnosci.append(
                Platnosc(
                    data=date.fromisoformat(w["data_waluty"]),
                    kwota=kwota_pln,
                    nip=nip or "",
                    rachunek=rachunek,
                    w_wykazie=w_wykazie,
                    zaplata_mpp=bool(w["zaplata_mpp"]),
                    zaw_nr=zaw_nr,
                    zlecenie_pierwszej=pierwsza,
                    dostawca_czynny=dostawca_czynny,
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
        brutto_kosztu=_brutto_pln(Decimal(str(faktura["brutto"])), faktura["waluta"], faktura["kurs_nbp"]),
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
            na_dzien=_dzien_zapisu_kontrahenta(poprzedni, dzisiaj or date.today()),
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
    #: Powód, dla którego nie wiadomo, ile z faktury zapłacono (zapłata bez kwoty w walucie faktury). `None`,
    #: gdy wiadomo. Wtedy tytuł przelewu i komunikat MPP się nie podaje, bo można by zapłacić całość drugi raz.
    nieustalona: str | None = None
    #: Ostrzeżenia przy tej pozycji: korekty dostawcy, których program nie przypisał do faktury. Pusta krotka, gdy
    #: nie ma czego ostrzegać.
    ostrzezenia: tuple[str, ...] = ()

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


def _zaplacono_z_wyciagu(conn: sqlite3.Connection, faktura_zakupu_id: int, waluta_faktury: str) -> Decimal:
    """Suma obciążeń z wyciągu tej faktury w jej walucie, razem z przydziałami rozdzielonej zapłaty (tylko w złotych).
    Pozycja wchodzi wprost, gdy rachunek ma walutę
    faktury, albo z kwotą w walucie faktury z wiersza `roznica_kursowa`, gdy rachunek ma złotowki. Pozycja z rachunku
    w złotych bez takiego wiersza, albo z rachunku w innej walucie, to `BankError`: program nie przelicza kwot kursem
    na oko, więc nie wie, ile z faktury zapłacono. Dodatnie pozycje (wpływy) nie są zapłatami."""
    suma = Decimal(0)
    for pozycja_id, kwota, rachunek, kwota_waluty in conn.execute(
        "SELECT p.id, p.kwota, p.rachunek_wlasny, r.kwota_waluty FROM wyciag_pozycja AS p "
        "LEFT JOIN roznica_kursowa AS r ON r.pozycja_id = p.id WHERE p.faktura_zakupu_id = ? ORDER BY p.id",
        (faktura_zakupu_id,),
    ).fetchall():
        if Decimal(kwota) >= 0:
            continue
        if kwota_waluty is not None:
            suma += Decimal(kwota_waluty)
            continue
        waluta_rachunku = waluta_wyciagu(conn, rachunek or "")
        if waluta_rachunku != waluta_faktury:
            raise BankError(
                f"Zapłata z pozycji wyciągu {pozycja_id} jest z rachunku w walucie "
                f"{waluta_rachunku or 'nieznanej'}, a faktura w {waluta_faktury}, i nie ma wiersza różnicy "
                "kursowej z kwotą w walucie faktury.",
                kod="kontrahent.zaplata_bez_kwoty_w_walucie",
            )
        suma += -Decimal(kwota)
    # Rozdział zapłaty (`bank.dopasowanie.rozdziel_zaplate_zakupu`) przyjmuje tylko rachunek i fakturę w złotych.
    for (grosze,) in conn.execute(
        "SELECT kwota_grosze FROM wyciag_pozycja_przypisanie_zakup WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchall():
        suma += Decimal(grosze).scaleb(-2)
    # Rozliczenie rozrachunku z pozycji bez przypisania do tej faktury zapłaciło ją w księgach (tylko w złotych).
    if waluta_faktury == "PLN":
        suma += bank_rozrachunki.rozliczone_spoza_przydzialow_zbiorczo(
            conn, "faktura_zakupu", [faktura_zakupu_id]
        ).get(faktura_zakupu_id, Decimal(0))
    return suma


def _zaplacono_w_zlotych(
    conn: sqlite3.Connection, faktura_zakupu_id: int, waluta: str, kurs_nbp: str | None
) -> Decimal:
    """Suma zapłat faktury zakupu w złotych dla odmowy nadpłaty gotówką. Zapłaty z wyciągu sumują się w walucie
    faktury i przelicza się je raz kursem NBP faktury; gotówka i ręczne zapłaty VAT kasowego są w złotych i dodaje się
    je dopiero po przeliczeniu. Brak danych o części z wyciągu to `BankError`, bo program nie zgaduje."""
    kurs = _kurs_faktury(waluta, kurs_nbp)
    suma = _na_zlote(_zaplacono_z_wyciagu(conn, faktura_zakupu_id, waluta), kurs)
    for (kwota,) in conn.execute(
        "SELECT kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ? "
        "UNION ALL SELECT kwota_brutto FROM vat_kasowy_zaplata_zakup WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id, faktura_zakupu_id),
    ).fetchall():
        suma += Decimal(kwota)
    return suma


_KODY_ZAPLATY_BEZ_KWOTY = ("kontrahent.zaplata_bez_kwoty_w_walucie", "kontrahent.zaplata_gotowkowa_w_walucie")


def _zaplacono(conn: sqlite3.Connection, faktura_zakupu_id: int) -> Decimal:
    """Suma zapłat faktury zakupu w walucie faktury, tak jak jej brutto. Zapłata z wyciągu wchodzi, gdy rachunek ma
    walutę faktury, albo gdy przy tej pozycji jest wiersz różnicy kursowej z kwotą w walucie faktury. Zapłata
    gotówkowa i ręczna zapłata na metodzie kasowej (`vat_kasowy_zaplata_zakup`) są w złotych, więc wchodzą tylko
    przy fakturze w PLN, tak jak w `bank.rozrachunki.reszta_zakupu_do_zaplaty`. Reszta to `BankError`: program nie przelicza
    kwot kursem na oko, więc nie wie, ile z faktury zapłacono, i nie oznacza jej jako zapłaconej."""
    waluta_faktury = conn.execute(
        "SELECT waluta FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()[0]
    suma = _zaplacono_z_wyciagu(conn, faktura_zakupu_id, waluta_faktury)
    for (kwota,) in conn.execute(
        "SELECT kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ? "
        "UNION ALL SELECT kwota_brutto FROM vat_kasowy_zaplata_zakup WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id, faktura_zakupu_id),
    ).fetchall():
        if waluta_faktury != "PLN":
            raise BankError(
                f"Zapłata gotówkowa albo ręczna na metodzie kasowej jest w złotych, a faktura w {waluta_faktury}: "
                "kwota w walucie faktury nieznana.",
                kod="kontrahent.zaplata_gotowkowa_w_walucie",
            )
        suma += Decimal(kwota)
    return suma


def _zaplata_bez_potwierdzenia(conn: sqlite3.Connection, faktura_zakupu_id: int) -> bool:
    """Czy zapłata z wyciągu tej faktury ma skutek w kosztach, a jej rachunek nie był potwierdzony w wykazie
    na dzień zlecenia przelewu. Taka zapłata wymaga ZAW-NR, więc faktura zostaje na liście. Zapłata bez daty
    zlecenia też zostaje, bo nie wiadomo, czy wykaz ją obejmuje. Ta sama reguła co w
    `komunikat_kosztu_faktury`: MPP, rozliczenie przez nabywcę i dostawca nieczynny w dniu zlecenia skutku nie dają."""
    faktura = conn.execute(
        "SELECT sprzedawca_nip, art17_dostawa, kraj_dostawcy FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if faktura is None or faktura[0] is None or faktura[1] or (faktura[2] or "PL") != "PL":
        return False
    nip = str(faktura[0])
    for data_zlecenia, kwota, rachunek, zaplata_mpp in conn.execute(
        "SELECT data_zlecenia, kwota, kontrahent_rachunek, zaplata_mpp FROM wyciag_pozycja WHERE faktura_zakupu_id = ? "
        "UNION ALL SELECT w.data_zlecenia, w.kwota, w.kontrahent_rachunek, a.zaplata_mpp "
        "FROM wyciag_pozycja_przypisanie_zakup AS a JOIN wyciag_pozycja AS w ON w.id = a.pozycja_id "
        "WHERE a.faktura_zakupu_id = ?",
        (faktura_zakupu_id, faktura_zakupu_id),
    ).fetchall():
        if Decimal(kwota) >= 0 or zaplata_mpp:
            continue
        if data_zlecenia is None:
            return True
        zlecenie = date.fromisoformat(data_zlecenia)
        if _dostawca_czynny(conn, nip, zlecenie) is False:
            continue
        potwierdzony = conn.execute(
            "SELECT 1 FROM weryfikacja_rachunku WHERE nip = ? AND rachunek_znormalizowany = ? "
            "AND przypisany = 1 AND data_sprawdzenia = ? LIMIT 1",
            (nip, _znormalizuj(rachunek or ""), data_zlecenia),
        ).fetchone()
        if potwierdzony is None:
            return True
    return False


#: Ile identyfikatorów wchodzi do jednego `IN (...)`: SQLite ogranicza liczbę parametrów zapytania.
_ROZMIAR_PORCJI = 500


def _po_porcjach(wartosci: Sequence[int]) -> Iterator[list[int]]:
    for start in range(0, len(wartosci), _ROZMIAR_PORCJI):
        yield list(wartosci[start : start + _ROZMIAR_PORCJI])


def _zaplacono_pln_zbiorczo(conn: sqlite3.Connection, ids: Sequence[int]) -> dict[int, Decimal | BankError]:
    """Suma zapłat faktur zakupu w PLN, jak `_zaplacono`, ale dla wielu faktur naraz: wyciąg, gotówka i ręczna zapłata
    kasowa czytane są po porcji identyfikatorów, a nie po fakturze. Waluta rachunku z kartoteki czytana jest raz na rachunek.
    Błąd faktury (zapłata z rachunku w obcej walucie bez wiersza różnicy kursowej) zostaje jej wartością."""
    suma: dict[int, Decimal] = {i: Decimal(0) for i in ids}
    bledy: dict[int, BankError] = {}
    waluty: dict[str | None, str | None] = {}
    for porcja in _po_porcjach(ids):
        znaki = ", ".join("?" * len(porcja))
        for faktura_id, pozycja_id, kwota, rachunek, kwota_waluty in conn.execute(
            "SELECT p.faktura_zakupu_id, p.id, p.kwota, p.rachunek_wlasny, r.kwota_waluty FROM wyciag_pozycja AS p "
            "LEFT JOIN roznica_kursowa AS r ON r.pozycja_id = p.id "
            f"WHERE p.faktura_zakupu_id IN ({znaki}) ORDER BY p.id",
            porcja,
        ).fetchall():
            if faktura_id in bledy or Decimal(kwota) >= 0:
                continue
            if kwota_waluty is not None:
                suma[faktura_id] += Decimal(kwota_waluty)
                continue
            if rachunek not in waluty:
                waluty[rachunek] = waluta_wyciagu(conn, rachunek or "")
            if waluty[rachunek] != "PLN":
                bledy[faktura_id] = BankError(
                    f"Zapłata z pozycji wyciągu {pozycja_id} jest z rachunku w walucie "
                    f"{waluty[rachunek] or 'nieznanej'}, a faktura w PLN, i nie ma wiersza różnicy "
                    "kursowej z kwotą w walucie faktury.",
                    kod="kontrahent.zaplata_bez_kwoty_w_walucie",
                )
                continue
            suma[faktura_id] += -Decimal(kwota)
        # Rozdział zapłaty (`bank.dopasowanie.rozdziel_zaplate_zakupu`) przyjmuje tylko rachunek i fakturę w złotych.
        for faktura_id, grosze in conn.execute(
            f"SELECT faktura_zakupu_id, kwota_grosze FROM wyciag_pozycja_przypisanie_zakup "
            f"WHERE faktura_zakupu_id IN ({znaki})",
            porcja,
        ).fetchall():
            suma[faktura_id] += Decimal(grosze).scaleb(-2)
        for faktura_id, kwota in bank_rozrachunki.rozliczone_spoza_przydzialow_zbiorczo(
            conn, "faktura_zakupu", porcja
        ).items():
            suma[faktura_id] += kwota
        for faktura_id, kwota in conn.execute(
            f"SELECT faktura_zakupu_id, kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id IN ({znaki}) "
            f"UNION ALL SELECT faktura_zakupu_id, kwota_brutto FROM vat_kasowy_zaplata_zakup "
            f"WHERE faktura_zakupu_id IN ({znaki})",
            [*porcja, *porcja],
        ).fetchall():
            suma[faktura_id] += Decimal(kwota)
    return {i: bledy[i] if i in bledy else suma[i] for i in ids}


def _zaplacono_ze_stanu(conn: sqlite3.Connection, stan: _StanZaplat, faktura_zakupu_id: int) -> Decimal:
    """Suma zapłat faktury z odczytu zbiorczego, a dla walut obcych pojedynczo, jak `_zaplacono`. Rzuca `BankError`,
    gdy ta faktura nie ma znanej kwoty zapłaty."""
    wynik = stan.zaplacono_pln.get(faktura_zakupu_id)
    if wynik is None:
        return _zaplacono(conn, faktura_zakupu_id)
    if isinstance(wynik, BankError):
        raise wynik
    return wynik


@dataclass(frozen=True)
class _StanZaplat:
    """Odczyty zbiorcze dla listy „Do zapłaty”: po jednym zapytaniu na rodzaj danych, zamiast jednego na fakturę.
    Pozwala ocenić jedną fakturę (`faktura_do_zaplaty`) bez czytania reszty tylko po to, żeby znać jej korekty."""

    prog: Decimal
    #: Faktury zakupu bez pominięcia, od najstarszej.
    kandydaci: tuple[FakturaDoSprawdzenia, ...]
    po_id: dict[int, FakturaDoSprawdzenia]
    #: Dzień zapłaty z faktury; `None`, gdy go nie ma.
    dzien_zaplaty: dict[int, date | None]
    #: Faktury z jakąkolwiek zapłatą: wyciąg, przydział, gotówka albo ręczna zapłata na metodzie kasowej.
    z_zaplata: frozenset[int]
    #: Ostatnie pozytywne sprawdzenie rachunku.
    sprawdzone: dict[int, date]
    #: Korekty wchodzące do należności pierwotnej: id pierwotnej -> korekty bez własnej zapłaty.
    wlaczone_dla: dict[int, tuple[FakturaDoSprawdzenia, ...]]
    #: Id wszystkich korekt włączonych do należności; nie są osobnymi pozycjami.
    wlaczone_ids: frozenset[int]
    #: Zapłaty faktur w PLN (wyciąg, gotówka, ręczna zapłata kasowa) policzone zbiorczo. Błąd jednej faktury
    #: (zapłata bez kwoty w walucie faktury) zostaje jej wartością, żeby ocena tylko tej faktury go zgłosiła.
    zaplacono_pln: dict[int, Decimal | BankError]
    #: Korekty z kwotą ujemną, których program nie przypisał do faktury i które nie mają zapłaty, po NIP dostawcy.
    nieprzypisane_po_nip: dict[str, tuple[FakturaDoSprawdzenia, ...]]


def _stan_zaplat(conn: sqlite3.Connection, data_platnosci: date) -> _StanZaplat:
    """Czyta z bazy wszystko, czego lista potrzebuje dla wszystkich faktur, stałą liczbą zapytań. Grupowanie korekt
    czyta pliki XML kandydatów, ale bez zapytań do bazy na każdą fakturę."""
    pominiete = {
        int(w[0]) for w in conn.execute("SELECT faktura_zakupu_id FROM pominiecie_faktury_zakupu").fetchall()
    }
    prog = rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, data_platnosci)
    kandydaci = tuple(f for f in faktury_do_zaplaty(conn) if f.faktura_zakupu_id not in pominiete)
    # Data zapłaty na fakturze jest znakiem zapłaty tylko wtedy, gdy nie jest późniejsza niż dzień płatności, więc
    # tu tylko odczyt; porównanie z dniem płatności jest przy ocenie faktury.
    dzien_zaplaty = {
        int(w[0]): None if w[1] is None else date.fromisoformat(w[1])
        for w in conn.execute("SELECT id, data_zaplaty FROM faktura_zakupu").fetchall()
    }
    z_zaplata = frozenset(
        int(w[0])
        for w in conn.execute(
            "SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE faktura_zakupu_id IS NOT NULL "
            "UNION SELECT faktura_zakupu_id FROM wyciag_pozycja_przypisanie_zakup "
            "UNION SELECT faktura_zakupu_id FROM zaplata_bez_rachunku "
            "UNION SELECT faktura_zakupu_id FROM vat_kasowy_zaplata_zakup"
        ).fetchall()
    )
    # Rozliczenie rozrachunku z pozycji bez przypisania do tej faktury też jest zapłatą, w złotych.
    rozliczone: dict[int, Decimal] = {}
    for porcja in _po_porcjach([f.faktura_zakupu_id for f in kandydaci if f.waluta == "PLN"]):
        rozliczone.update(bank_rozrachunki.rozliczone_spoza_przydzialow_zbiorczo(conn, "faktura_zakupu", porcja))
    z_zaplata = z_zaplata | frozenset(i for i, kwota in rozliczone.items() if kwota != 0)
    sprawdzone = {
        int(w[0]): date.fromisoformat(w[1])
        for w in conn.execute(
            "SELECT faktura_zakupu_id, MAX(data_sprawdzenia) FROM weryfikacja_rachunku "
            "WHERE przypisany = 1 AND faktura_zakupu_id IS NOT NULL GROUP BY faktura_zakupu_id"
        ).fetchall()
    }
    po_id = {f.faktura_zakupu_id: f for f in kandydaci}
    grupy = bank_rozrachunki.korekty_zakupu(
        conn,
        [bank_rozrachunki.KandydatZakupu(f.faktura_zakupu_id, f.nr_ksef, f.waluta) for f in kandydaci],
    )
    wlaczone_dla: dict[int, tuple[FakturaDoSprawdzenia, ...]] = {}
    for pierwotna, korekty in grupy.items():
        zaplacona_data = dzien_zaplaty.get(pierwotna)
        zaplacona_przed_dniem = zaplacona_data is not None and zaplacona_data <= data_platnosci
        wlaczone = [po_id[k] for k in korekty if k not in z_zaplata]
        # Korekta na plus do faktury zapłaconej datą nie wchodzi do jej należności: zapłacona faktura nie ma czego
        # dopłacać, a korekta bez własnej zapłaty zostaje osobną pozycją, żeby nie zniknęła z listy.
        if zaplacona_przed_dniem:
            wlaczone = [k for k in wlaczone if k.brutto <= 0]
        if wlaczone:
            wlaczone_dla[pierwotna] = tuple(wlaczone)
    wlaczone_ids = frozenset(k.faktura_zakupu_id for ks in wlaczone_dla.values() for k in ks)
    # Korekta z kwotą ujemną, której nic nie przypisało i która nie ma zapłaty, zmniejsza należność, ale program jej
    # nie zna: lista pokazuje pełną kwotę pierwotnej, więc dostawca dostaje ostrzeżenie przy swoich pozycjach.
    nieprzypisane: dict[str, list[FakturaDoSprawdzenia]] = {}
    for f in kandydaci:
        if (
            f.brutto < 0
            and f.sprzedawca_nip
            and f.faktura_zakupu_id not in wlaczone_ids
            and f.faktura_zakupu_id not in z_zaplata
        ):
            nieprzypisane.setdefault(f.sprzedawca_nip, []).append(f)
    pln_z_zaplata = [f.faktura_zakupu_id for f in kandydaci if f.waluta == "PLN" and f.faktura_zakupu_id in z_zaplata]
    return _StanZaplat(
        prog=prog,
        kandydaci=kandydaci,
        po_id=po_id,
        dzien_zaplaty=dzien_zaplaty,
        z_zaplata=z_zaplata,
        sprawdzone=sprawdzone,
        wlaczone_dla=wlaczone_dla,
        wlaczone_ids=wlaczone_ids,
        zaplacono_pln=_zaplacono_pln_zbiorczo(conn, pln_z_zaplata),
        nieprzypisane_po_nip={nip: tuple(fs) for nip, fs in nieprzypisane.items()},
    )


@dataclass(frozen=True)
class _Ocena:
    """Stan jednej faktury na liście: ile z niej zostaje do zapłaty i czy wypada z listy. Tytuł przelewu i komunikat
    MPP liczy się dopiero dla faktur, które zostają (`_pozycja_platnosci`)."""

    #: Faktura pierwotna z listy faktur zakupu (brutto z faktury, nie z należności).
    faktura: FakturaDoSprawdzenia
    #: Brutto należności: pierwotna plus korekty włączone.
    naleznosc: Decimal
    #: Brutto należności w złotych; `None`, gdy któraś część nie ma kursu.
    brutto_pln: Decimal | None
    wlaczone: tuple[FakturaDoSprawdzenia, ...]
    zaplacono: Decimal
    zaplacona: bool
    nieustalona: str | None
    powyzej_progu: bool
    sprawdzony_dnia: date | None


def _przekracza_prog_faktury(conn: sqlite3.Connection, faktura: FakturaDoSprawdzenia, prog: Decimal) -> bool:
    """Czy faktura zakupu z listy przekracza próg w złotych. Faktura w PLN porównuje swoje brutto z listy, bez zapytania:
    lista nie ma faktur VAT RR, więc należne brutto to brutto faktury. Waluta obca idzie po kursie VAT."""
    if faktura.waluta == "PLN":
        return faktura.brutto > prog
    return _przekracza_prog(conn, faktura.faktura_zakupu_id, faktura.waluta, prog)


def _suma_brutto_pln(faktura: FakturaDoSprawdzenia, wlaczone: tuple[FakturaDoSprawdzenia, ...]) -> Decimal | None:
    """Brutto należności w złotych: suma brutto w złotych faktury i włączonych korekt. Brak kursu w którejkolwiek to `None`."""
    czesci = [faktura.brutto_pln, *(k.brutto_pln for k in wlaczone)]
    if any(c is None for c in czesci):
        return None
    return sum((c for c in czesci if c is not None), Decimal(0))


def _ocena(
    conn: sqlite3.Connection, stan: _StanZaplat, faktura: FakturaDoSprawdzenia, data_platnosci: date
) -> _Ocena | None:
    """Ocena jednej faktury z listy. `None`, gdy faktura na listę nie wchodzi: jest korektą włączoną do należności
    pierwotnej, zapłacona bez skutku w kosztach albo bez należności i bez zapłat."""
    id_ = faktura.faktura_zakupu_id
    if id_ in stan.wlaczone_ids:
        return None
    wlaczone = stan.wlaczone_dla.get(id_, ())
    nieustalona: str | None = None
    zaplacono = Decimal(0)
    # Data zapłaty z przyszłości (wpisana z góry) nie zapłaciła faktury na dzień płatności, więc lista ją pokazuje.
    dzien = stan.dzien_zaplaty.get(id_)
    zaplacona = dzien is not None and dzien <= data_platnosci
    if not zaplacona and id_ in stan.z_zaplata:
        try:
            zaplacono = _zaplacono_ze_stanu(conn, stan, id_)
        except BankError as blad:
            if blad.kod not in _KODY_ZAPLATY_BEZ_KWOTY:
                raise
            nieustalona = str(blad)
    naleznosc = faktura.brutto + sum((k.brutto for k in wlaczone), Decimal(0))
    if not zaplacona and nieustalona is None and id_ in stan.z_zaplata:
        zaplacona = zaplacono >= naleznosc
    if naleznosc <= 0 and not zaplacona and id_ not in stan.z_zaplata:
        return None
    powyzej_progu = _polski_nip(faktura.sprzedawca_nip) and _przekracza_prog_faktury(conn, faktura, stan.prog)
    sprawdzony_dnia = stan.sprawdzone.get(id_)
    # Zapłacona faktura schodzi z listy, gdy zapłata nie ma skutku w kosztach: poniżej progu, albo gdy rachunek,
    # na który poszła, był potwierdzony na dzień zlecenia. Samo pozytywne sprawdzenie rachunku faktury tego nie
    # załatwia, bo zapłata mogła pójść na inny rachunek i wtedy ZAW-NR zapisuje się przy tej fakturze.
    if zaplacona and (
        not powyzej_progu
        or (sprawdzony_dnia is not None and not _zaplata_bez_potwierdzenia(conn, id_))
    ):
        return None
    return _Ocena(
        faktura=faktura,
        naleznosc=naleznosc,
        brutto_pln=_suma_brutto_pln(faktura, wlaczone),
        wlaczone=wlaczone,
        zaplacono=zaplacono,
        zaplacona=zaplacona,
        nieustalona=nieustalona,
        powyzej_progu=powyzej_progu,
        sprawdzony_dnia=sprawdzony_dnia,
    )


def _komunikat_po_korektach(conn: sqlite3.Connection, ocena: _Ocena, data_platnosci: date, jednostka: str) -> str:
    """Komunikat dla faktury z włączonymi korektami. Kwota do zapłaty to należność po korektach minus zapłacono, więc
    zdanie podaje ją zawsze, także przy zapłacie częściowej. Zdanie o MPP z faktury pierwotnej mówi, w którą stronę by
    się pomyliło (korekta na minus: nadpłata, na plus: niedopłata) i pada tylko przy obowiązku MPP albo gdy nie wiadomo,
    czy go jest."""
    from eliczydlo.bank import przelew_mpp as bank_przelew_mpp

    faktura = ocena.faktura
    zmiana = sum((k.brutto for k in ocena.wlaczone), Decimal(0))
    zdania = [
        f"Do zapłaty {formatuj_kwote(ocena.naleznosc - ocena.zaplacono)} {jednostka} po korektach ({len(ocena.wlaczone)})."
    ]
    if ocena.zaplacono > 0:
        zdania.append(
            f"Zapłacono {formatuj_kwote(ocena.zaplacono)} z {formatuj_kwote(ocena.naleznosc)} {jednostka}."
        )
    zdanie_o_mpp = ""
    if zmiana != 0:
        kierunek = "nadpłacił" if zmiana < 0 else "niedopłacił"
        zdanie_o_mpp = (
            f"Komunikat MPP z faktury pierwotnej {formatuj_kwote(faktura.brutto)} {jednostka} by {kierunek}."
        )
    try:
        mpp = bank_przelew_mpp.obowiazek_mpp(conn, faktura.faktura_zakupu_id, data_platnosci)
    except BankError:
        mpp = None
    if mpp is False:
        return " ".join(zdania)
    if mpp is None:
        zdania += [zdanie_o_mpp, "Nie ustalono, czy faktura wymaga MPP."]
        return " ".join(z for z in zdania if z)
    try:
        vat = sum(
            (
                bank_przelew_mpp.kwoty_pln_zakupu(conn, i)[0]
                for i in (faktura.faktura_zakupu_id, *(k.faktura_zakupu_id for k in ocena.wlaczone))
            ),
            Decimal(0),
        )
    except BankError:
        zdania += [zdanie_o_mpp, "Nie ustalono VAT po korektach, więc kwoty MPP nie podaje się."]
        return " ".join(z for z in zdania if z)
    if ocena.zaplacono > 0:
        zdania.append(
            f"Zapłata mechanizmem podzielonej płatności: VAT po korektach {formatuj_kwote(vat)} zł dotyczy całej należności; "
            "przy częściowej zapłacie komunikat MPP nie podaje części przelewu."
        )
    else:
        zdania += [
            zdanie_o_mpp,
            f"Zapłać mechanizmem podzielonej płatności z VAT po korektach: {formatuj_kwote(vat)} zł.",
        ]
    return " ".join(z for z in zdania if z)


def _komunikat_mpp_pozycji(conn: sqlite3.Connection, ocena: _Ocena, data_platnosci: date) -> str | None:
    from eliczydlo.bank import przelew_mpp as bank_przelew_mpp

    faktura = ocena.faktura
    jednostka = "zł" if faktura.waluta == "PLN" else faktura.waluta
    if ocena.nieustalona is not None:
        return (
            f"Nie ustalono, czy faktura jest zapłacona: {ocena.nieustalona}. "
            "Tytułu przelewu i komunikatu MPP nie podaje się, dopóki to nie jest jasne."
        )
    if ocena.zaplacona:
        return "Faktura jest już zapłacona: nie rób drugiego przelewu."
    if ocena.wlaczone:
        return _komunikat_po_korektach(conn, ocena, data_platnosci, jednostka)
    if ocena.zaplacono > 0:
        # Komunikat MPP dotyczy całej należności (VAT i brutto z faktury), więc przy częściowej zapłacie przelew z niego
        # by nadpłacił. Program pokazuje, ile zapłacono i ile zostało, i nie podaje kwoty MPP.
        return (
            f"Zapłacono {formatuj_kwote(ocena.zaplacono)} {jednostka} z {formatuj_kwote(ocena.naleznosc)} {jednostka}: "
            "komunikat MPP nie podaje części przelewu. Pozostało "
            f"{formatuj_kwote(ocena.naleznosc - ocena.zaplacono)} {jednostka}; rozbij przelew MPP według VAT z faktury."
        )
    try:
        return bank_przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura.faktura_zakupu_id, data_platnosci)
    except BankError as blad:
        return f"komunikat MPP nie powstaje: {blad}"


def _numery_tytulu(ocena: _Ocena) -> list[str]:
    """Numery KSeF, które niesie tytuł pozycji: faktura pierwotna i korekty na plus, bo zapłata obejmuje także je.
    Korekta na minus nie wchodzi, bo zmniejsza zobowiązanie i nie jest płatnością. Faktura spoza KSeF nie ma numeru."""
    if ocena.faktura.nr_ksef is None:
        return []
    return [ocena.faktura.nr_ksef, *(k.nr_ksef for k in ocena.wlaczone if k.brutto > 0 and k.nr_ksef is not None)]


def _ostrzezenia_dostawcy(stan: _StanZaplat, nip: str | None) -> tuple[str, ...]:
    """Ostrzeżenia o korektach dostawcy, których program nie przypisał do żadnej faktury: kwota na liście może być za duża."""
    if nip is None:
        return ()
    return tuple(
        f"Od tego dostawcy jest korekta {k.numer_faktury} na {formatuj_kwote(-k.brutto)} "
        f"{'zł' if k.waluta == 'PLN' else k.waluta}, której program nie przypisał do faktury; kwota na liście może być "
        "za duża, sprawdź przed przelewem."
        for k in stan.nieprzypisane_po_nip.get(nip, ())
    )


def _pozycja_platnosci(
    conn: sqlite3.Connection, ocena: _Ocena, data_platnosci: date, ostrzezenia: tuple[str, ...]
) -> PlatnoscDoZaplaty:
    """Pozycja listy z tytułem przelewu, komunikatem MPP i stanem art. 108g. Wołana tylko dla faktur, które zostają."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    faktura = ocena.faktura
    dodatkowe = list(ostrzezenia)
    tytul: str | None = None
    if faktura.nr_ksef is not None and not ocena.zaplacona and ocena.nieustalona is None:
        numery = _numery_tytulu(ocena)
        if len(numery) == 1:
            tytul = bank_dopasowanie.tytul_przelewu_za_fakture_zakupu(faktura.nr_ksef, faktura.numer_faktury)
        elif len(numery) > 1:
            # Korekta na plus jest osobnym dokumentem z numerem KSeF: tytuł niesie oba numery, a gdy się nie mieszczą
            # albo nie są od jednego dostawcy, zdanie mówi, co zrobić.
            try:
                zbiorczy = bank_przelew_zbiorczy.tytul_za_faktury(conn, numery)
            except NieprawidloweDaneError as blad:
                dodatkowe.append(f"Tytułu przelewu nie podano: {blad}")
            else:
                if zbiorczy.tytul:
                    tytul = zbiorczy.tytul
                else:
                    dodatkowe.append(zbiorczy.zdanie)
    obowiazek = bank_dopasowanie.obowiazek_108g(
        conn,
        nip=faktura.sprzedawca_nip,
        nr_ksef=faktura.nr_ksef,
        data_platnosci=data_platnosci,
    )
    return PlatnoscDoZaplaty(
        faktura=replace(faktura, brutto=ocena.naleznosc, brutto_pln=ocena.brutto_pln),
        tytul_przelewu=tytul,
        komunikat_mpp=_komunikat_mpp_pozycji(conn, ocena, data_platnosci),
        obowiazek_108g=obowiazek,
        zaplacona=ocena.zaplacona,
        nieustalona=ocena.nieustalona,
        powyzej_progu=ocena.powyzej_progu,
        sprawdzony_dnia=ocena.sprawdzony_dnia,
        ostrzezenia=tuple(dodatkowe),
    )


def do_zaplaty(conn: sqlite3.Connection, data_platnosci: date) -> tuple[PlatnoscDoZaplaty, ...]:
    """Lista „Do zapłaty” z tytułem przelewu, komunikatem MPP i stanem art. 108g na dzień
    płatności. CLI, okno i strona biorą ją stąd; żaden klient nie składa tytułu ani
    komunikatu sam. Faktura pominięta w księgach na listę nie wchodzi, a zapłacona nie dostaje tytułu.
    Korekta bez własnej zapłaty wchodzi do należności faktury, którą koryguje, i nie jest osobną pozycją."""
    stan = _stan_zaplat(conn, data_platnosci)
    oceny = [o for o in (_ocena(conn, stan, f, data_platnosci) for f in stan.kandydaci) if o is not None]
    zbiorcze = _tytuly_zbiorcze(conn, oceny)
    return tuple(
        replace(
            _pozycja_platnosci(conn, o, data_platnosci, _ostrzezenia_dostawcy(stan, o.faktura.sprzedawca_nip)),
            przelew_zbiorczy=_przelew_zbiorczy_dla(o, zbiorcze),
        )
        for o in oceny
    )


def faktura_do_zaplaty(
    conn: sqlite3.Connection, faktura_zakupu_id: int, data_platnosci: date
) -> PlatnoscDoZaplaty | None:
    """Pozycja jednej faktury z listy „Do zapłaty”, z tym samym warunkiem przynależności co `do_zaplaty`. `None`, gdy
    faktury na liście nie ma. Należność w pozycji zawiera korekty tej faktury. Liczy tylko tę jedną pozycję: art. 108g
    i tytuł przelewu czyta się dla niej, a nie dla całej listy."""
    stan = _stan_zaplat(conn, data_platnosci)
    faktura = stan.po_id.get(faktura_zakupu_id)
    if faktura is None:
        return None
    ocena = _ocena(conn, stan, faktura, data_platnosci)
    if ocena is None:
        return None
    # Zbiorczy tytuł zależy od tego, które faktury tego samego dostawcy zostają, więc ocenia się je wszystkie od
    # tego dostawcy, bez komunikatów MPP i bez art. 108g.
    sasiedzi = [
        o
        for o in (
            _ocena(conn, stan, f, data_platnosci) for f in stan.kandydaci if f.sprzedawca_nip == faktura.sprzedawca_nip
        )
        if o is not None
    ]
    zbiorcze = _tytuly_zbiorcze(conn, sasiedzi)
    return replace(
        _pozycja_platnosci(conn, ocena, data_platnosci, _ostrzezenia_dostawcy(stan, faktura.sprzedawca_nip)),
        przelew_zbiorczy=_przelew_zbiorczy_dla(ocena, zbiorcze),
    )


def _tytuly_zbiorcze(conn: sqlite3.Connection, oceny: list[_Ocena]) -> dict[str, TytulZbiorczy]:
    """Tytuł przelewu zbiorczego dla każdego dostawcy, który ma na liście co najmniej dwie faktury z numerem KSeF do
    zapłaty. Dostawca z jedną fakturą nie dostaje tytułu zbiorczego: nie ma co łączyć."""
    otwarte = [o for o in oceny if not o.zaplacona and o.nieustalona is None]
    # Dostawca z jedną pozycją na liście nie dostaje tytułu zbiorczego, nawet gdy ma korektę na plus z numerem KSeF.
    liczba_pozycji = Counter(o.faktura.sprzedawca_nip for o in otwarte)
    numery_po_dostawcy: dict[str | None, list[str]] = {}
    for ocena in otwarte:
        if liczba_pozycji[ocena.faktura.sprzedawca_nip] >= 2:
            numery_po_dostawcy.setdefault(ocena.faktura.sprzedawca_nip, []).extend(_numery_tytulu(ocena))
    zbiorcze: dict[str, TytulZbiorczy] = {}
    for nip, numery in numery_po_dostawcy.items():
        if nip is None or len(set(numery)) < 2:
            continue
        try:
            zbiorcze[nip] = bank_przelew_zbiorczy.tytul_za_faktury(conn, numery)
        except NieprawidloweDaneError:
            # Numery od różnych dostawców albo spoza bazy: zbiorczego tytułu nie ma, a pozycje zostają z własnymi.
            continue
    return zbiorcze


def _przelew_zbiorczy_dla(ocena: _Ocena, zbiorcze: dict[str, TytulZbiorczy]) -> TytulZbiorczy | None:
    """Tytuł zbiorczy pozycji. Zapłacona i nieustalona faktura do przelewu zbiorczego nie wchodzi."""
    if ocena.zaplacona or ocena.nieustalona is not None:
        return None
    return zbiorcze.get(ocena.faktura.sprzedawca_nip)
