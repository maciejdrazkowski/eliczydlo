"""Kontrole końca miesiąca: deterministyczne reguły z podstawą prawną.

Każda funkcja tutaj to CZYSTY ODCZYT stanu bazy (i kalendarza), który
zwraca fakty: dane wejściowe, wynik i to, czego program nie wie. Kształt
pozycji skrzynki pracy układa wyłącznie `uslugi.skrzynka` — CLI, okno i
strona wołają tę samą `skrzynka_pracy`, więc tu nie ma ani jednego
napisu, który gdzieś indziej musiałby być pisany drugi raz.

Trzy granice, wszystkie trzy z listy wymagań kontrolek:

1. **Program podpowiada i liczy, decyduje człowiek.** Ulga dłużnika i
   ulga wierzyciela po 90 dniach mają wyjątki (podmioty powiązane,
   decyzje doradcy), których program nie rozstrzyga — pokazuje sam fakt
   niezapłacenia i przepis, nie „zrób to".
2. **Program nie zgaduje.** Prognoza miesiąca przekroczenia progu
   wymagałaby założenia o przyszłych dochodach — program jej NIE liczy i
   pisze to wprost. Próg 120 000 zł i stawki bierze z rejestru reguł
   (`podatki.rejestr_regul`), nigdy z literału.
3. **Czego program nie wie, wypisuje wprost.** Zmiany prawa od
   1.01.2027 (kary KSeF, numer KSeF w tytule przelewu, limit faktur
   poza KSeF) są w punktach, których numerów program nie zweryfikował w
   tekście jednolitym — pozycje mówią to wprost i każą sprawdzić
   Dz.U., zamiast brzmieć jak pewnik.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import rejestr_regul

__all__ = [
    "DNI_90",
    "FakturyOffline24",
    "ProgSkali",
    "StanProguSkali",
    "UDZIAL_PILNY",
    "UDZIAL_OSTRZEZENIE",
    "stan_prawny_kar_ksef",
    "faktury_offline24",
    "rozrachunki_po_terminie",
    "stan_progu_skali",
    "prog_skali",
    "termin_wyboru_formy_opodatkowania",
    "profil_cit_pokrywa_rok",
]


#: 90 dni po terminie — wspólna miara trzech ulg: dłużnik zwiększa dochód
#: (art. 26i ust. 1 pkt 1 ustawy o PIT, art. 18f ust. 1 ustawy o CIT) i
#: koryguje odliczony VAT (art. 89b ust. 1 ustawy o VAT), a wierzyciel
#: może obniżyć podatek (art. 89a ustawy o VAT) albo zaliczyć
#: wierzytelność w koszty (art. 26i ust. 1 pkt 2 ustawy o PIT, art. 18f
#: ust. 1 ustawy o CIT). Każdy przepis liczy termin swój (od wymagalności
#: obowiązku podatkowego, od terminu płatności), więc 90 to MIARA
#: WSPÓLNA i przybliżona: pozycja mówi „90 dni po terminie", nie „ulga
#: przysługuje od dziś".
DNI_90 = 90


# --- kontrola 5: koniec wyjątku „faktury poza KSeF" --------------------------


@dataclass(frozen=True)
class FakturyOffline24:
    """Fakty o fakturach wystawionych w trybie offline24 w danym roku.

    „Poza KSeF w chwili wystawienia" to JEDYNA liczba, jaką program ma:
    tryb offline24 zawsze trafia potem do KSeF przy dosyłce, więc nie
    jest to pełna liczba faktur poza KSeF (faktur wystawionych poza
    programem program nie widzi i o tym mówi pozycja skrzynki)."""

    rok: int
    #: Wszystkie wystawione w trybie offline24 (dosłane i nie).
    wystawiono: int
    #: Z nich wciąż bez dosyłki (status `offline`).
    niedoslane: int


def faktury_offline24(conn: sqlite3.Connection, *, rok: int) -> FakturyOffline24:
    """Liczby faktur offline24 za `rok` — czysty odczyt
    `faktura_sprzedazy`. Korekty w trybie offline24 nie istnieją
    (`uslugi.faktury` wystawia korekty wyłącznie online), więc tabeli
    korekt tu nie ma."""
    wystawiono, niedoslane = conn.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE tryb_wystawienia = 'offline'),
            COUNT(*) FILTER (WHERE tryb_wystawienia = 'offline'
                              AND status = 'offline')
          FROM faktura_sprzedazy
         WHERE substr(data_wystawienia, 1, 4) = ?
        """,
        (str(rok),),
    ).fetchone()
    return FakturyOffline24(rok=rok, wystawiono=int(wystawiono), niedoslane=int(niedoslane))


# --- kontrola 6: kary KSeF od 1.01.2027 --------------------------------------


@dataclass(frozen=True)
class StanPrawnyKSeF:
    """Datowana odpowiedź na pytanie „czy od 1.01.2027 grożą kary".

    Program NIE śledzi nowelizacji: to zdanie opisuje stan z dnia
    odczytu źródeł i wprost każe sprawdzić Dz.U. przed datą wejścia w
    życie. Data i treść są tu, w kodzie, żeby czytelnik widział je razem
    z pozycją, a nie tylko w opisie zmiany."""

    #: Termin, od którego kary mają obowiązywać wg ostatniej wiedzy
    #: programu (art. 106ni ustawy o VAT; data do potwierdzenia w Dz.U.).
    termin: date
    #: Dzień odczytu źródeł, z którego pochodzi `zdanie`.
    sprawdzono: date
    zdanie: str


def stan_prawny_kar_ksef(*, sprawdzono: date) -> StanPrawnyKSeF:
    """Stan prawny kar za faktury poza KSeF wg wiedzy programu.

    Weryfikacje z dnia odczytu (06.12.2026): art. 106ni o karach jest w
    tekście jednolitym ustawy o VAT (Dz.U. 2026 poz. 1263); w Dz.U. 2026
    (przejrzane pozycje do 1596 z 02.12.2026) nie było ogłoszonej ustawy
    odraczającej kary. Termin 1.01.2027 pochodzi z tej samej lektury i
    NIE został potwierdzony w akcie o wejściu w życie — dlatego `zdanie`
    wprost każe sprawdzić Dz.U. zamiast ufać programowi."""
    termin = date(sprawdzono.year + 1, 1, 1)
    return StanPrawnyKSeF(
        termin=termin,
        sprawdzono=sprawdzono,
        zdanie=(
            "Kary za faktury poza KSeF (art. 106ni ustawy o VAT) mają "
            f"obowiązywać od {termin.strftime('%d.%m.%Y')}, chyba że "
            "wcześniej wejdzie w życie ustawa je odraczająca. Stan "
            f"sprawdzony {sprawdzono.strftime('%d.%m.%Y')}: takiej ustawy "
            "nie było jeszcze ogłoszonej w Dz.U. Program nie śledzi "
            "nowelizacji — przed tą datą sprawdź Dz.U. i nie opieraj się "
            "na tym zdaniu."
        ),
    )


# --- kontrole 12 i 13: rozrachunki 90 dni po terminie ------------------------


def rozrachunki_po_terminie(
    conn: sqlite3.Connection, na_dzien: date, *, dni: int = DNI_90
) -> list[ksiegi_rozrachunki.Rozrachunek]:
    """Otwarte rozrachunki niezapłacone co najmniej `dni` po terminie.

    Odczyt idzie przez `uslugi.ksiegi.rozrachunki` (tylko otwarte, dekrety
    w księgach), więc kwota, kontrahent i termin pochodzą z JEDNEGO źródła
    z ekranem rozrachunków. Tor KPiR tu NIE ma danych: faktury nie mają
    pola terminu płatności, a pozycję „90 dni po terminie" policzyłby
    program tylko z domysłu — dlatego dla ksiąg przychodów i rozchodów
    lista jest pusta i pozycji nie ma (nic milczeniem nie obiecuje).

    `>` (ściśle), nie `>=`: dzień 90. po terminie to jeszcze dzień, w
    który ulga nie przysługuje z samego upływu czasu — przepis liczy
    „niezapłacona w terminie 90 dni", a test graniczny na dniu 90.
    pilnuje tej granicy."""
    return [
        r
        for r in ksiegi_rozrachunki.rozrachunki(conn, tylko_otwarte=True)
        if r.dni_po_terminie(na_dzien) > dni
    ]


# --- kontrola 14: próg skali podatkowej ---------------------------------------


@dataclass(frozen=True)
class ProgSkali:
    """Fakty o skali podatkowej na dziś.

    `miesiac_przekroczenia` jest `None`, dopóki dochód narastająco nie
    przekroczy progu; program NIE prognozuje miesiąca przekroczenia
    (prognoza wymagałaby założenia o przyszłych dochodach, a to jest
    decyzja właściciela, nie wyliczenie przepisu)."""

    miesiac: str
    dochod_narastajaco: Decimal
    #: Próg z rejestru reguł (`PIT_SKALA_PROG`) na `na_dzien` — nigdy
    #: literał.
    prog: Decimal
    #: Pierwszy miesiąc ('RRRR-MM'), w którym dochód narastająco
    #: przekroczył próg, albo `None`.
    miesiac_przekroczenia: str | None

    @property
    def pozostalo(self) -> Decimal:
        """Ile zostało do progu; zero po przekroczeniu."""
        return max(self.prog - self.dochod_narastajaco, Decimal("0.00"))


#: Progi udziału dochodu w limicie są DECYZJĄ PROGRAMU (jak progi wiekowania
#: rozrachunków), nie przepisem: art. 27 ust. 1 ustawy o PIT zna tylko 100
#: procent. 80 procent daje czas na decyzję z doradcą, 95 procent mówi „to
#: już miesiąc, nie rok". Gdy ktoś kiedyś przyłączymy tu drugi próg
#: ustawowy, literały niżej zostają jedynym miejscem zmiany.
UDZIAL_OSTRZEZENIE = Decimal("0.80")
UDZIAL_PILNY = Decimal("0.95")

StanProguSkali = Literal["brak", "ostrzezenie", "pilne", "przekroczony"]


def stan_progu_skali(dochod_narastajaco: Decimal, prog: Decimal) -> StanProguSkali:
    """Klasyfikacja dochodu wobec progu — granice testuje się na grosz
    przed, na równo i grosz po (80/95/100 procent). Próg jest
    „włącznie": przy dochodzie równym progowi stawka wyższa jeszcze nie
    obowiązuje (art. 27 ust. 1 liczy nadwyżkę ponad próg)."""
    if prog <= 0 or dochod_narastajaco <= 0:
        return "brak"
    if dochod_narastajaco > prog:
        return "przekroczony"
    udzial = dochod_narastajaco / prog
    if udzial >= UDZIAL_PILNY:
        return "pilne"
    if udzial >= UDZIAL_OSTRZEZENIE:
        return "ostrzezenie"
    return "brak"


def _zakres_miesiecy(od: str, do: str) -> list[str]:
    """Miesiące ('RRRR-MM') od `od` do `do` włącznie. Własna, bo w
    `podatki.deklaracja` ta sama arytmetyka jest prywatna, a pozycja
    progów skali musi znać miesiące, żeby znaleźć miesiąc przekroczenia."""
    wynik: list[str] = []
    rok, miesiac = int(od[:4]), int(od[5:7])
    while True:
        wynik.append(f"{rok:04d}-{miesiac:02d}")
        if f"{rok:04d}-{miesiac:02d}" == do:
            return wynik
        if miesiac == 12:
            rok, miesiac = rok + 1, 1
        else:
            miesiac += 1


def prog_skali(
    conn: sqlite3.Connection,
    *,
    dzisiaj: date,
    miesiac_startowy: str,
    miesiac_docelowy: str | None = None,
) -> ProgSkali | None:
    """Fakty o progu skali albo `None`, gdy kontroli dziś nie ma.

    Kontrola dotyczy WYŁĄCZNIE skali: inna forma (i zmiana formy w
    środku roku, której silnik nie liczy) to `None`, a nie pozycja —
    brak pozycji przy liniowym jest prawdą (próg skali go nie dotyczy),
    nie milczeniem o czymś, co istnieje.

    Miesiąc przekroczenia liczy się przeglądem miesięcy od
    `miesiac_startowy` do docelowego silnikiem `podatki.deklaracja` —
    ta sama funkcja liczy zaliczkę na ekranie, więc pozycja nie może się
    z nią rozjechać."""
    if miesiac_docelowy is None:
        miesiac_docelowy = f"{dzisiaj.year:04d}-{dzisiaj.month:02d}"
    pierwszy_dzien = date(int(miesiac_docelowy[:4]), int(miesiac_docelowy[5:7]), 1)
    if podatki_deklaracja.forma_na_dzien(conn, pierwszy_dzien) != "skala":
        return None
    try:
        wynik = podatki_deklaracja.wylicz_narastajaco(
            conn, miesiac_startowy, miesiac_docelowy, rok=dzisiaj.year
        )
    except podatki_deklaracja.FormaOpodatkowaniaNieobslugiwanaError:
        # Zmiana formy w środku roku: silnik liczy narastająco jedną,
        # niezmienną formą, więc progu skali nie da się policzyć bez
        # zgadywania — pozycji nie ma.
        return None
    prog = rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_PROG, dzisiaj)
    miesiac_przekroczenia: str | None = None
    if wynik.dochod_narastajaco > prog:
        for m in _zakres_miesiecy(miesiac_startowy, miesiac_docelowy):
            czesciowy = podatki_deklaracja.wylicz_narastajaco(
                conn, miesiac_startowy, m, rok=dzisiaj.year
            )
            if czesciowy.dochod_narastajaco > prog:
                miesiac_przekroczenia = m
                break
    return ProgSkali(
        miesiac=miesiac_docelowy,
        dochod_narastajaco=wynik.dochod_narastajaco,
        prog=prog,
        miesiac_przekroczenia=miesiac_przekroczenia,
    )


# --- kontrola 17: forma opodatkowania na rok następny -------------------------


def termin_wyboru_formy_opodatkowania(dzisiaj: date) -> date | None:
    """Najbliższy termin oświadczenia o formie opodatkowania albo `None`.

    Art. 9a ust. 2 ustawy o PIT: oświadczenie składa się do 20. dnia
    miesiąca poprzedzającego miesiąc, od którego forma ma obowiązywać.
    Grudzień jest więc ostatnim momentem na skutek od stycznia
    (20.12.R), a styczeń — na skutek od lutego (20.01.R+1). Poza tymi
    dwoma miesiącami kontroli nie ma: w lutym o zmianie od marca decyduje
    się w roku podatkowym, którego skrzynka nie przewiduje.

    Data zwracana jest USTAWOWA (20. dzień); przesunięcie na dzień
    roboczy robi wołający (`terminarz.przesun_na_dzien_roboczy`), tak jak
    dla innych terminów podatkowych (art. 12 § 5 Ordynacji)."""
    if dzisiaj.month == 12:
        return date(dzisiaj.year, 12, 20)
    if dzisiaj.month == 1:
        return date(dzisiaj.year, 1, 20)
    return None


# --- kontrola 23: kartoteka CIT na rok następny -------------------------------


def profil_cit_pokrywa_rok(
    conn: sqlite3.Connection, *, rok: int
) -> tuple[bool, str | None]:
    """`(pokrywa, powod)` — czy kartoteka podatkowa spółki obejmuje cały
    `rok` (od 1 stycznia do 31 grudnia).

    Status małego podatnika program PRZYJMUJE od człowieka (`cit profil
    ustal`) i nie przelicza go z przychodu: próg z art. 4a pkt 10 ustawy
    o CIT jest w euro i przeliczany kursem z października roku
    poprzedniego, a przychodu za rok poprzedni ta baza nie musi znać
    (księgi mogły być prowadzone gdzie indziej). Kontrola pyta więc tylko
    o kompletność kartoteki, nie o prawdziwość statusu. `powod` wraca BEZ
    kropki — zdanie skrzynki dokłada ją samo."""
    if podatki_cit.profil_lub_brak(conn, date(rok, 1, 1)) is None:
        return False, f"brak kartoteki obowiązującej od 1 stycznia {rok}"
    if podatki_cit.profil_lub_brak(conn, date(rok, 12, 31)) is None:
        return False, (
            f"brak kartoteki obowiązującej 31 grudnia {rok} — obecna kończy "
            "się w ciągu roku"
        )
    return True, None
