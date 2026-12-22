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
3. **Czego program nie wie, wypisuje wprost.** Numery przepisów o
   zmianach prawa od 1.01.2027 (numer KSeF w tytule przelewu, limit
   faktur poza KSeF) są potwierdzone w Dz.U. 2026 poz. 1263 (art. 108g,
   145m). Kary KSeF (art. 106ni) przesuwa Dz.U. 2026 poz. 1745 na
   1.01.2028. Pozycje i tak każą sprawdzić Dz.U. przed tą datą: program
   nowelizacji nie śledzi.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from eliczydlo.bledy import PodatkiError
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
    "pierwszy_brak_profilu_cit",
    "KSEF_KARY_OD",
    "miesiac_pierwszego_przychodu",
    "MIESIAC_DOPELNIK",
]


#: 90 dni po terminie — wspólna miara trzech ulg: dłużnik zwiększa
#: przychód, a przez to dochód i podstawę opodatkowania (art. 26i ust. 1
#: ustawy o PIT, art. 18f ust. 1 ustawy o CIT) i koryguje odliczony VAT
#: (art. 89b ust. 1 ustawy o VAT), a wierzyciel może obniżyć przychód
#: albo podstawę opodatkowania (art. 26i ust. 1 ustawy o PIT, art. 18f
#: ust. 1 ustawy o CIT) i skorygować podatek należny (art. 89a ustawy o
#: VAT). Każdy przepis liczy termin swój (od wymagalności obowiązku
#: podatkowego, od terminu płatności), więc 90 to MIARA WSPÓLNA i
#: przybliżona: pozycja mówi „90 dni po terminie", nie „ulga
#: przysługuje od dziś".
DNI_90 = 90


# --- kontrola 5: koniec wyjątku „faktury poza KSeF" --------------------------


@dataclass(frozen=True)
class FakturyOffline24:
    """Fakty o fakturach wystawionych w trybie offline24 w danym roku.

    „Poza KSeF w chwili wystawienia" to JEDYNA liczba, jaką program ma:
    tryb offline24 zawsze trafia potem do KSeF przy dosyłce, więc nie
    jest to pełna liczba faktur poza KSeF (faktur wystawionych poza
    programem program nie widzi i o tym mówi pozycja skrzynki).

    Bez porównania z limitem 10 000 zł z art. 145m ustawy o VAT: przepis
    liczy łączną wartość sprzedaży wraz z kwotą podatku udokumentowaną
    TYMI fakturami (papierowymi lub elektronicznymi), które podatnik
    wystawił w danym miesiącu poza KSeF, a program wystawia wyłącznie
    faktury ustrukturyzowane (tryb „online" i offline24). Miesięczne
    sumy sprzedaży ze `faktura_sprzedazy` niczego o tym limicie nie
    mówią — porównanie z CAŁĄ sprzedażą twierdziłoby o przekroczeniu,
    którego faktury ustrukturyzowane wywołać nie mogą, a faktur poza
    programem program nie widzi."""

    rok: int
    #: Wszystkie wystawione w trybie offline24 (dosłane i nie).
    wystawiono: int
    #: Z nich wciąż bez dosyłki (status `offline`).
    niedoslane: int


def faktury_offline24(conn: sqlite3.Connection, *, rok: int) -> FakturyOffline24:
    """Liczby faktur offline24 za `rok` — czysty odczyt
    `faktura_sprzedazy`. Korekty w trybie offline24 nie istnieją
    (`uslugi.faktury` wystawia korekty wyłącznie online), więc tabeli
    korekt tu nie ma. Tryb offline z zadeklarowanym przypadkiem
    awaryjnym (art. 106ne do 106nha ustawy o VAT) ma własne reżimy
    dosyłki, więc do obu liczb nie wchodzi: offline24 to wyłącznie
    tryb offline bez przypadku (art. 106nda)."""
    wystawiono, niedoslane = conn.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE tryb_wystawienia = 'offline'
                              AND offline_przypadek IS NULL),
            COUNT(*) FILTER (WHERE tryb_wystawienia = 'offline'
                              AND offline_przypadek IS NULL
                              AND status = 'offline')
          FROM faktura_sprzedazy
         WHERE substr(data_wystawienia, 1, 4) = ?
        """,
        (str(rok),),
    ).fetchone()
    return FakturyOffline24(
        rok=rok,
        wystawiono=int(wystawiono),
        niedoslane=int(niedoslane),
    )




# --- kontrola 6: kary KSeF od 1.01.2028 --------------------------------------


#: Dzień wejścia w życie kar z art. 106ni ustawy o VAT — potwierdzony
#: w akcie: art. 2 pkt 2 lit. b ustawy z 6.11.2026 r. (Dz.U. 2026
#: poz. 1745) dodaje art. 23 pkt 5 ustawy z 16.06.2023 r. (Dz.U. 2023
#: poz. 1598), według którego art. 1 pkt 24 w zakresie art. 106ni ust.
#: 1–3 i 5–7 wchodzi w życie 1 stycznia 2028 r. Stała, nie pochodna
#: dnia odczytu: to fakt z aktu.
KSEF_KARY_OD = date(2028, 1, 1)

@dataclass(frozen=True)
class StanPrawnyKSeF:
    """Datowana odpowiedź na pytanie „czy od 1.01.2028 grożą kary".

    Program NIE śledzi nowelizacji: to zdanie opisuje stan z dnia
    odczytu źródeł i wprost każe sprawdzić Dz.U. przed datą wejścia w
    życie. Data i treść są tu, w kodzie, żeby czytelnik widział je razem
    z pozycją, a nie tylko w opisie zmiany."""

    #: Dzień wejścia w życie kar (`KSEF_KARY_OD`, art. 106ni ustawy o
    #: VAT).
    termin: date
    #: Dzień odczytu źródeł, z którego pochodzi `zdanie`.
    sprawdzono: date
    zdanie: str


def stan_prawny_kar_ksef(*, sprawdzono: date) -> StanPrawnyKSeF:
    """Stan prawny kar za faktury poza KSeF wg wiedzy programu.

    Data wejścia w życie kar JEST potwierdzona w akcie: art. 23 pkt 5
    ustawy z 16.06.2023 r. (Dz.U. 2023 poz. 1598) w brzmieniu z art. 2
    pkt 2 lit. b ustawy z 6.11.2026 r. (Dz.U. 2026 poz. 1745) daje
    1.01.2028 r. Art. 106ni grozi karą do 100% kwoty podatku
    wykazanego na fakturze wystawionej poza KSeF, a dla faktury bez
    wykazanego podatku do 18,7% kwoty należności ogółem. Program nie
    śledzi nowelizacji, więc `zdanie` i tak każe sprawdzić Dz.U.
    przed tą datą."""
    return StanPrawnyKSeF(
        termin=KSEF_KARY_OD,
        sprawdzono=sprawdzono,
        zdanie=(
            "Kary za faktury poza KSeF (art. 106ni ustawy o VAT) "
            f"obowiązują od {KSEF_KARY_OD.strftime('%d.%m.%Y')} r.: do "
            "100% kwoty podatku wykazanego na fakturze poza KSeF, a dla "
            "faktury bez podatku do 18,7% kwoty należności ogółem. "
            "Data wejścia w życie jest potwierdzona w akcie (art. 23 pkt 5 "
            "ustawy z 16.06.2023 r., Dz.U. 2023 poz. 1598, w brzmieniu z "
            "art. 2 pkt 2 lit. b ustawy z 6.11.2026 r., Dz.U. 2026 poz. 1745; "
            f"stan sprawdzony "
            f"{sprawdzono.strftime('%d.%m.%Y')}). "
            "Program nie śledzi nowelizacji — przed tą datą sprawdź Dz.U. "
            "i nie opieraj się na tym zdaniu."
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

    `>` (ściśle), nie `>=`: pozycja pokazuje fakt NIEZAPŁACENIA po
    upływie 90 dni od dnia upływu terminu płatności — dzień 90. to
    ostatni dzień okresu, więc „po upływie 90 dni" jest dopiero dzień
    91. Okres KOREKTY jest wcześniejszy niż dzień pokazania pozycji:
    u dłużnika zwiększenie i u wierzyciela korekta VAT trafiają do
    rozliczenia za miesiąc, w którym upłynął 90. dzień od terminu
    płatności (art. 26i ust. 1 ustawy o PIT), nie za miesiąc, w którym
    pozycja się pokazuje — naprawa w skrzynce mówi to wprost. Test
    graniczny na dniu 90. pilnuje tej granicy."""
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
    #: Dochód narastająco po odliczeniu straty z lat ubiegłych: to z niego liczy się próg skali (art. 27
    #: ust. 1 ustawy o PIT), a nie z dochodu sprzed straty.
    dochod_po_stracie_narastajaco: Decimal
    #: Próg z rejestru reguł (`PIT_SKALA_PROG`) na `na_dzien` — nigdy
    #: literał.
    prog: Decimal
    #: Pierwszy miesiąc ('RRRR-MM'), w którym dochód narastająco
    #: przekroczył próg, albo `None`.
    miesiac_przekroczenia: str | None

    @property
    def pozostalo(self) -> Decimal:
        """Ile zostało do progu; zero po przekroczeniu."""
        return max(self.prog - self.dochod_po_stracie_narastajaco, Decimal("0.00"))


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
    od_dzialalnosci: date | None = None,
    data_zakonczenia: date | None = None,
) -> ProgSkali | None:
    """Fakty o progu skali albo `None`, gdy kontroli dziś nie ma.

    Kontrola dotyczy WYŁĄCZNIE skali: inna forma (i zmiana formy w
    środku roku, której silnik nie liczy) to `None`, a nie pozycja —
    brak pozycji przy liniowym jest prawdą (próg skali go nie dotyczy),
    nie milczeniem o czymś, co istnieje. Brak profilu na dzień podnosi
    `podatki.brak_profilu`: skrzynka zamienia go w pozycję „Zablokowane”.

    Miesiąc przekroczenia liczy się przeglądem miesięcy od
    `miesiac_startowy` do docelowego silnikiem `podatki.deklaracja` —
    ta sama funkcja liczy zaliczkę na ekranie, więc pozycja nie może się
    z nią rozjechać."""
    if miesiac_docelowy is None:
        miesiac_docelowy = f"{dzisiaj.year:04d}-{dzisiaj.month:02d}"
    if podatki_deklaracja.forma_w_okresie(conn, miesiac_docelowy) != "skala":
        return None
    try:
        wynik = podatki_deklaracja.wylicz_narastajaco(
            conn,
            miesiac_startowy,
            miesiac_docelowy,
            rok=dzisiaj.year,
            od_dzialalnosci=od_dzialalnosci,
            data_zakonczenia=data_zakonczenia,
        )
    except PodatkiError as blad:
        if blad.kod != "podatki.forma_opodatkowania_nieobslugiwana":
            raise
        # Zmiana formy w środku roku: silnik liczy narastająco jedną,
        # niezmienną formą, więc progu skali nie da się policzyć bez
        # zgadywania — pozycji nie ma.
        return None
    prog = rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_PROG, dzisiaj)
    miesiac_przekroczenia: str | None = None
    if wynik.dochod_po_stracie_narastajaco > prog:
        # Próg jest roczny, więc przegląd zaczyna się od stycznia roku docelowego. Start z
        # rozpoczęcia działalności sprzed lat dawałby miesiące bez kartoteki z tamtego roku.
        start = podatki_deklaracja.start_w_roku_docelowym(miesiac_startowy, miesiac_docelowy)
        for m in _zakres_miesiecy(start, miesiac_docelowy):
            czesciowy = podatki_deklaracja.wylicz_narastajaco(
                conn,
                start,
                m,
                rok=dzisiaj.year,
                od_dzialalnosci=od_dzialalnosci,
                data_zakonczenia=data_zakonczenia,
            )
            if czesciowy.dochod_po_stracie_narastajaco > prog:
                miesiac_przekroczenia = m
                break
    return ProgSkali(
        miesiac=miesiac_docelowy,
        dochod_po_stracie_narastajaco=wynik.dochod_po_stracie_narastajaco,
        prog=prog,
        miesiac_przekroczenia=miesiac_przekroczenia,
    )


# --- kontrola 17: termin wyboru formy opodatkowania ---------------------------


def miesiac_pierwszego_przychodu(conn: sqlite3.Connection, *, rok: int) -> str | None:
    """Miesiąc ('RRRR-MM') pierwszego przychodu w torze KPiR w `rok`
    albo `None`, gdy księga nie ma w tym roku żadnego przychodu.

    Odczyt z tej samej tabeli (`kpir_wpis`, kolumna 11), z której liczy
    zaliczki `podatki.deklaracja` — kontrolka nie może znać miesiąca
    przychodu, którego silnik zaliczek nie widzi. BEZ przychodu w księgach
    terminu z art. 9a ust. 2 ustawy o PIT nie da się wyznaczyć (przepis
    liczy go od miesiąca pierwszego przychodu), więc zwracane jest
    `None` i kontrolka milczy: wpisany z domysłu miesiąc byłby
    wypełniaczem w polu podatkowym (reguła twarda 5)."""
    wiersz = conn.execute(
        """
        SELECT MIN(miesiac)
          FROM kpir_wpis
         WHERE substr(miesiac, 1, 4) = ?
           AND CAST(kol11_razem_przychod AS REAL) > 0
        """,
        (str(rok),),
    ).fetchone()
    return wiersz[0] if wiersz is not None and wiersz[0] is not None else None


def termin_wyboru_formy_opodatkowania(miesiac_pierwszego_przychodu: str) -> date:
    """Ustawowy termin oświadczenia o wyborze opodatkowania na zasadach
    art. 30c ustawy o PIT (formy liniowej) albo o rezygnacji z niego
    (art. 9a ust. 2a), dla roku podatkowego, w którym przypadał pierwszy
    przychód (`miesiac_pierwszego_przychodu`, 'RRRR-MM').

    Przepis (art. 9a ust. 2): oświadczenie składa się „do 20. dnia
    miesiąca następującego po miesiącu, w którym został osiągnięty
    pierwszy przychód z tego tytułu w roku podatkowym, albo do końca
    roku podatkowego, jeżeli pierwszy taki przychód został osiągnięty
    w grudniu tego roku podatkowego" (t.j. Dz.U. 2026 poz. 592).
    Pierwszy przychód w listopadzie daje więc 20.12, w grudniu — 31.12,
    a w styczniu — 20.02.

    Data zwracana jest USTAWOWA; przesunięcie na dzień roboczy robi
    wołający (`terminarz.przesun_na_dzien_roboczy`), tak jak dla innych
    terminów podatkowych (art. 12 § 5 Ordynacji)."""
    rok = int(miesiac_pierwszego_przychodu[:4])
    miesiac = int(miesiac_pierwszego_przychodu[5:7])
    if miesiac == 12:
        return date(rok, 12, 31)
    return date(rok, miesiac + 1, 20)


#: Miesiące roku w dopełniku — do powodu „brak kartoteki obowiązującej
#: od 1 lipca 2027". Wskaźnik od zera: MIESIAC_DOPELNIK[miesiac - 1].
MIESIAC_DOPELNIK = (
    "stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca",
    "lipca", "sierpnia", "września", "października", "listopada", "grudnia",
)


# --- kontrola 23: kartoteka CIT na rok następny -------------------------------


def pierwszy_brak_profilu_cit(
    conn: sqlite3.Connection, *, rok: int
) -> tuple[date, str] | None:
    """`(dzien, powod)` pierwszego sprawdzanego dnia roku `rok`, którego kartoteka podatkowa nie pokrywa,
    albo `None`, gdy pokrywa cały rok. `dzien` mówi, od którego dnia brakuje kartoteki: naprawa w skrzynce
    podaje od niego początek roku podatkowego."""
    for miesiac in range(1, 13):
        dzien = date(rok, miesiac, 1)
        karta = podatki_cit.profil_lub_brak(conn, dzien)
        if karta is None:
            return dzien, (
                f"brak kartoteki obowiązującej od {dzien.day} "
                f"{MIESIAC_DOPELNIK[dzien.month - 1]} {rok}"
            )
        if not _status_pokrywa_dzien(conn, karta, dzien):
            return dzien, _powod_statusu(karta, rok)
    dzien = date(rok, 12, 31)
    karta = podatki_cit.profil_lub_brak(conn, dzien)
    if karta is None:
        return dzien, (
            f"brak kartoteki obowiązującej 31 grudnia {rok} — obecna kończy "
            "się w ciągu roku"
        )
    if not _status_pokrywa_dzien(conn, karta, dzien):
        return dzien, _powod_statusu(karta, rok)
    return None


def profil_cit_pokrywa_rok(
    conn: sqlite3.Connection, *, rok: int
) -> tuple[bool, str | None]:
    """`(pokrywa, powod)` — czy kartoteka podatkowa spółki obejmuje cały
    `rok` (od 1 stycznia do 31 grudnia).

    Status małego podatnika program PRZYJMUJE od człowieka (`cit profil
    ustal`) i nie przelicza go z przychodu: próg z art. 4a pkt 10 ustawy
    o CIT (przychód ze sprzedaży wraz z VAT nieprzekraczający 2 mln euro,
    przeliczanych po średnim kursie NBP z pierwszego dnia roboczego
    października poprzedniego roku podatkowego, w zaokrągleniu do
    1000 zł) jest w euro, a przychodu za rok poprzedni ta baza nie musi
    znać (księgi mogły być prowadzone gdzie indziej). Kontrola więc nie
    sprawdza prawdziwości statusu. Pyta o dwie rzeczy: czy kartoteka jest
    kompletna i czy status małego podatnika albo rozpoczynającego jest
    potwierdzony w roku podatkowym, czyli w okresie obrotowym (albo przewidywanym roku) obejmującym dany
    dzień (`ProfilCit.status_potwierdzony_w_roku`, ta sama reguła co w stawce). Rok
    kalendarzowy nie jest miarą: okres od 1 września 2026 do 31 grudnia 2027 ma
    jedną kartotekę na cały swój rok. Kartoteka z okresu poprzedniego nie
    wystarcza. Dzień poza okresami należy do przewidywanego roku (`podatki_cit.rok_podatkowy_dla_dnia`).

    Sprawdzany jest każdy pierwszy dzień miesiąca ORAZ 31 grudnia. Luka
    w środku roku jest osiągalna ręczną edycją bazy (serwis `cit profil
    ustal` zamyka poprzedni profil, więc sam luk nie tworzy) — kontrola
    ma ją wyłapać, zamiast jej nie widzieć. `powod` wraca BEZ kropki —
    zdanie skrzynki dokłada ją samo."""
    brak = pierwszy_brak_profilu_cit(conn, rok=rok)
    if brak is None:
        return True, None
    return False, brak[1]


def _status_pokrywa_dzien(
    conn: sqlite3.Connection, karta: podatki_cit.ProfilCit, dzien: date
) -> bool:
    """Czy status z kartoteki wystarcza na rok podatkowy obejmujący `dzien`: okres z ksiąg albo przewidywany."""
    rok_podatkowy = podatki_cit.rok_podatkowy_dla_dnia(conn, dzien)
    if rok_podatkowy is None:
        return karta.status_potwierdzony_w(None)
    return karta.status_potwierdzony_w_roku(*rok_podatkowy)


def _powod_statusu(karta: podatki_cit.ProfilCit, rok: int) -> str:
    nazwa = podatki_cit.NAZWY_STATUSU_OBNIZONEJ_STAWKI[karta.status_podatnika]
    return (
        f"status „{nazwa}” z kartoteki od {karta.obowiazuje_od.isoformat()} "
        f"nie jest potwierdzony na rok {rok}"
    )
