"""Model wpisu KPIR: remanent jako pozycja 1, wpis per faktura (zakup z
`faktura_zakupu`, przychód generyczny), reguły kolumn, blokada edycji
zamkniętego miesiąca.

Kierunek zależności: `kpir` konsumuje dane z `ksef` i
`faktury`, nigdy odwrotnie. `podatki` czyta KPIR (osobny moduł, kierunek
podatki -> kpir), więc `kpir` celowo NIE importuje niczego z `podatki`.
Stop art. 9a ust. 3 (`core.stop_9a`) mieszka w `core` właśnie z tego
powodu — jest warunkiem koniecznym KSIĘGOWANIA przychodu, więc muszą go
móc wywołać zarówno `kpir` (tu), jak i przyszłe `faktury` (którym
z kolei nie wolno zależeć od `kpir`) — `core` jest jedynym wspólnym
węzłem grafu zależności dla obu.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from collections.abc import Callable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from eliczydlo.bledy import KpirError, KsiegiError

from eliczydlo.core import db, dziennik, stop_9a
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import kolumny
from eliczydlo.kursy.nbp import przelicz_na_zlote
#: Kolumny kosztu pochodzą z `kolumny.KOLUMNY_KOSZTU` (jedno źródło
#: prawdy razem z `kpir.reguly`, które tymi samymi czterema wartościami
#: zapisuje reguły księgowania zakupu).
_KOLUMNY_KOSZTU = set(kolumny.KOLUMNY_KOSZTU)

#: `RodzajFaktury` faktur korygujących w FA(3) (`faktury.fa3._RODZAJ_KOREKTY`).
#: Korekta zakupu ma koszt w miesiącu otrzymania, a nie zakupu (art. 22 ust. 7c).
RODZAJE_KOREKTY_ZAKUPU = frozenset({"KOR", "KOR_ZAL", "KOR_ROZ"})

#: Przyczyna korekty zakupu z KSeF, którą wybiera człowiek (art. 22 ust. 7c ustawy o PIT).
#: `blad_rachunkowy`: błąd rachunkowy albo oczywista omyłka, koszt wraca do miesiąca, w którym
#: poniesiono koszt pierwotny. `pozostale`: korekta wchodzi w miesiącu otrzymania. Program nie
#: wybiera żadnej z nich sam.
PRZYCZYNY_KOREKTY_ZAKUPU = ("blad_rachunkowy", "pozostale")

#: Sprzedawca syntetycznej faktury testowej trwale obecnej na
# api-test.ksef.mf.gov.pl (AGENTS.md: "Nie może
#: trafić do KPIR — odfiltruj ją jawnie i przetestuj, że jest
#: odfiltrowana").
NAZWA_SPRZEDAWCY_TESTOWEGO = "Seed Test Sprzedawca"


#: Próg art. 22d ust. 1 ustawy o PIT. Składnik o wartości początkowej (art. 22g,
#: z VAT nieodliczonym) powyżej tej kwoty nie jest kosztem w miesiącu zakupu:
#: jego koszt idzie wyłącznie odpisami amortyzacyjnymi (art. 22 ust. 8), więc
#: netto takiego zakupu nie wchodzi do kolumn kosztów KPiR.
PROG_SRODKA_TRWALEGO = Decimal("10000")

#: Rodzaj samochodu wpisu KPiR bez limitu z art. 23 ust. 1 pkt 46, 46a, 47 (zakup, którego limit nie dotyczy). Jedno
#: źródło dla warstwy usług i tego modelu (`srodki_trwale` importuje ten moduł, nie odwrotnie).
SAMOCHOD_BEZ_LIMITU = "bez_limitu"

#: Stawki VAT, jakie może mieć towar w spisie z dnia zakończenia działalności, jako
#: napisy zgodne z kolumną `pozycja_remanentu.stawka_vat` (`zw` to zwolnienie).
STAWKI_VAT_SPISU = ("23", "8", "5", "0", "zw")

#: Zbiory pozycji spisu z natury (`pozycja_remanentu.zbior`): `remanent` to składnik remanentu KPiR
#: (§ 20 rozporządzenia DU/2025/1299), `spis_vat` to składnik spisu VAT (art. 14 ust. 5 ustawy o VAT),
#: który nie jest towarem remanentu (np. wyposażenie), a `oba` to składnik obu zbiorów.
ZBIORY_SPISU = ("remanent", "spis_vat", "oba")

#: Długość pól K_5A i K_6 w JPK_PKPiR(3) (`TZnakowyJPK`, maxLength 256). Opis
#: wpisu idzie do obu, więc skracana jest nazwa kontrahenta, a nie opis.
MAKS_OPIS_KPIR = 256

#: Dopisek do opisu wpisu KPiR, gdy środek jest powyżej progu. To fakt bez
#: polecenia: polecenie dla użytkownika idzie w wyniku operacji
#: (`uslugi.kpir.opis_kosztu_zakupu`), nie do pliku JPK.
_OPIS_SRODKA_POWYZEJ_PROGU = " — środek trwały powyżej progu: koszt odpisami"


def _dec(wartosc: Any) -> Decimal:
    if isinstance(wartosc, Decimal):
        return wartosc
    return Decimal(str(wartosc))


def _fmt(wartosc: Decimal) -> str:
    return str(wartosc)


def _ustaw_row_factory(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row


def czy_remanent_istnieje(
    conn: sqlite3.Connection, rok: int, typ: str = "poczatkowy"
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM remanent WHERE rok = ? AND typ = ?", (rok, typ)
    ).fetchone()
    return row is not None


def wartosc_remanentu(
    conn: sqlite3.Connection, rok: int, typ: str = "poczatkowy"
) -> Decimal | None:
    """Wartość remanentu (`rok`, `typ`) albo `None`, gdy jeszcze nie
    zapisany. Jedyne miejsce, które czyta kolumnę `remanent.wartosc` —
    `kpir.zamkniecie_roku.wartosc_remanentu` deleguje tutaj, żeby
    nie mieć dwóch niezależnych odczytów tej samej kolumny."""
    if typ not in ("poczatkowy", "koncowy"):
        raise ValueError(f"Nieprawidłowy typ remanentu: {typ!r}")
    row = conn.execute(
        "SELECT wartosc FROM remanent WHERE rok = ? AND typ = ?", (rok, typ)
    ).fetchone()
    return Decimal(row[0]) if row is not None else None


StanCiaglosciRemanentow = Literal["pierwszy_rok", "brak_danych", "zgodne", "niezgodne"]


@dataclass(frozen=True)
class CiaglaoscRemanentow:
    """Wynik porównania `remanent(rok, 'poczatkowy')` z `remanent(rok-1,
    'koncowy')`. Remanent początkowy roku JEST remanentem końcowym
    roku poprzedniego: to nie jest zbieżność, tylko tożsamość (spis z
    natury na 31.12 roku N-1 i spis na 1.01/pierwszy dzień roku N to ten
    sam fizyczny stan magazynu, opisany dwa razy). Cztery stany:

    * `'pierwszy_rok'` — `rok` jest (albo jest wcześniejszy niż)
      pierwszym rokiem działalności (`cfg.data_rozpoczecia.year`); nie ma
      poprzednika, więc nie ma czego porównywać. NIGDY niezgodność.
    * `'brak_danych'` — `rok` ma poprzednika księgowo, ale brakuje
      wartości po którejś stronie (`rok`.poczatkowy albo `rok-1`.koncowy
      jeszcze nie zapisany) — program NIE WIE, nie stwierdza błędu.
    * `'zgodne'` — obie wartości zapisane i równe.
    * `'niezgodne'` — obie wartości zapisane i RÓŻNE. `roznica` niesie
      `remanent_poczatkowy - remanent_koncowy_poprzedni` (dodatnia, gdy
      początkowy jest wyższy)."""

    stan: StanCiaglosciRemanentow
    rok: int
    rok_poprzedni: int
    remanent_poczatkowy: Decimal | None
    remanent_koncowy_poprzedni: Decimal | None
    roznica: Decimal | None


def tekst_niezgodnosci_ciaglosci(ciaglosc: CiaglaoscRemanentow) -> str:
    """Zdanie o remanencie początkowym, który nie zgadza się z końcowym roku poprzedniego. Ten sam tekst
    czyta wiersz poleceń i okno, żeby oba pokazywały obie kwoty i różnicę, a nie tylko stan."""
    return (
        f"remanent początkowy {ciaglosc.rok} ({ciaglosc.remanent_poczatkowy} zł) NIE zgadza się z remanentem "
        f"końcowym {ciaglosc.rok_poprzedni} ({ciaglosc.remanent_koncowy_poprzedni} zł) — różnica "
        f"{ciaglosc.roznica} zł."
    )


def sprawdz_ciaglosc_remanentow(
    conn: sqlite3.Connection, rok: int, *, pierwszy_rok_dzialalnosci: int
) -> CiaglaoscRemanentow:
    """Porównuje `remanent(rok, 'poczatkowy')` z `remanent(rok-1,
    'koncowy')` — patrz `CiaglaoscRemanentow`. Czysty odczyt: nie mutuje
    nic, nie zapisuje śladu nawet przy niezgodności (do tego służy
    `sprawdz_i_odnotuj_ciaglosc_remanentow` niżej) — bezpieczna do
    wołania wielokrotnie, np. przy każdym odświeżeniu ekranu."""
    rok_poprzedni = rok - 1
    remanent_poczatkowy = wartosc_remanentu(conn, rok, "poczatkowy")

    if rok <= pierwszy_rok_dzialalnosci:
        return CiaglaoscRemanentow(
            stan="pierwszy_rok",
            rok=rok,
            rok_poprzedni=rok_poprzedni,
            remanent_poczatkowy=remanent_poczatkowy,
            remanent_koncowy_poprzedni=None,
            roznica=None,
        )

    remanent_koncowy_poprzedni = wartosc_remanentu(conn, rok_poprzedni, "koncowy")
    if remanent_poczatkowy is None or remanent_koncowy_poprzedni is None:
        return CiaglaoscRemanentow(
            stan="brak_danych",
            rok=rok,
            rok_poprzedni=rok_poprzedni,
            remanent_poczatkowy=remanent_poczatkowy,
            remanent_koncowy_poprzedni=remanent_koncowy_poprzedni,
            roznica=None,
        )

    roznica = remanent_poczatkowy - remanent_koncowy_poprzedni
    return CiaglaoscRemanentow(
        stan="zgodne" if roznica == 0 else "niezgodne",
        rok=rok,
        rok_poprzedni=rok_poprzedni,
        remanent_poczatkowy=remanent_poczatkowy,
        remanent_koncowy_poprzedni=remanent_koncowy_poprzedni,
        roznica=roznica,
    )


def sprawdz_i_odnotuj_ciaglosc_remanentow(
    conn: sqlite3.Connection, rok: int, *, pierwszy_rok_dzialalnosci: int
) -> CiaglaoscRemanentow:
    """`sprawdz_ciaglosc_remanentow` + wpis w dzienniku zdarzeń WYŁĄCZNIE
    gdy `stan == 'niezgodne'` (decyzja: ostrzeżenie zostawiające
    ślad, NIE odmowa — właściciel może mieć prawdziwy powód, np. korektę
    poprzedniego roku po fakcie, a odmowa zablokowałaby zapis remanentu
    bez wyjścia). Wołana z `zapisz_remanent_poczatkowy` (ten moduł) i
    `kpir.zamkniecie_roku.zapisz_remanent_koncowy` — jedyne dwa miejsca,
    które w ogóle PISZĄ remanent, więc jedyne dwa miejsca, w których
    niezgodność może właśnie powstać. Osobna `operacja` w dzienniku od
    `remanent_poczatkowy`/`remanent_koncowy`, żeby dało się ją znaleźć
    bez przeglądania każdego wpisu remanentu z osobna."""
    wynik = sprawdz_ciaglosc_remanentow(
        conn, rok, pierwszy_rok_dzialalnosci=pierwszy_rok_dzialalnosci
    )
    if wynik.stan == "niezgodne":
        dziennik.zapisz(
            conn,
            operacja="remanent_niezgodnosc_ciaglosci",
            encja="remanent",
            dane_po={
                "rok": wynik.rok,
                "rok_poprzedni": wynik.rok_poprzedni,
                "remanent_poczatkowy": str(wynik.remanent_poczatkowy),
                "remanent_koncowy_poprzedni": str(wynik.remanent_koncowy_poprzedni),
                "roznica": str(wynik.roznica),
            },
        )
    return wynik


def wymagaj_remanent(conn: sqlite3.Connection, rok: int) -> None:
    if not czy_remanent_istnieje(conn, rok, "poczatkowy"):
        raise KpirError(
            f"Brak remanentu początkowego dla roku {rok}. Zapisz go najpierw "
            "przez zapisz_remanent_poczatkowy() — musi być pozycją nr 1 "
            "księgi (docs, sekcja 5).", kod="kpir.remanent_wymagany")


def czy_miesiac_zamkniety(conn: sqlite3.Connection, miesiac: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM zamkniecie_miesiaca WHERE okres = ?", (miesiac,)
    ).fetchone()
    return row is not None


#: Miesiąc wpisu KPiR to RRRR-MM z dwucyfrowym numerem 01-12. Zapytania czytające
#: KPiR porównują miesiąc jako napis, więc `2026-3` albo `2026-13` nie może wejść do bazy.
_MIESIAC_KPIR = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


def wymagaj_format_miesiaca(miesiac: str) -> None:
    if not _MIESIAC_KPIR.fullmatch(miesiac):
        raise KpirError(
            f"Miesiąc {miesiac!r} nie ma postaci RRRR-MM (np. 2026-03, miesiąc 01-12).",
            kod="kpir.miesiac_format",
        )


def wymagaj_miesiac_otwarty(conn: sqlite3.Connection, miesiac: str) -> None:
    wymagaj_format_miesiaca(miesiac)
    if czy_miesiac_zamkniety(conn, miesiac):
        raise KpirError(
            f"Miesiąc {miesiac} jest zamknięty — nie można dopisać nowego "
            "wpisu KPIR. Jedyny dozwolony wyjątek to uzupełnienie kolumny 3 "
            "(nr KSeF) na już istniejącym wpisie — kpir.zamkniecie.", kod="kpir.miesiac_zamkniety")


def _nastepny_lp(conn: sqlite3.Connection, rok: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchone()
    return row[0] + 1


_DWA_MIEJSCA = Decimal("0.01")


def _zaokraglij(kwota: Decimal) -> Decimal:
    return kwota.quantize(_DWA_MIEJSCA, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class PozycjaRemanentu:
    """Jedna pozycja spisu z natury — nazwa towaru, ilość,
    jednostka miary, cena jednostkowa (wg cen zakupu/nabycia — § 22 ust. 1
    rozporządzenia DU/2025/1299). `wartosc` NIE jest polem konstruktora — jest
    `@property` liczoną tu, wzorem `faktury.model.PozycjaFaktury.
    wartosc_netto` (`_zaokr(self.ilosc * self.cena_netto)`, ten sam
    kształt). Powód tej zmiany (druga tura): `gui/screens/
    zamkniecia.py` musi umieć zbudować `PozycjaRemanentu` z tekstu
    wpisanego w tabeli, a `gui/**` nie wolno importować `decimal`
    (test architektury, reguła 3) — więc nie mogło samo zaokrąglić
    `ilość × cena` do grosza przy konstrukcji. Skoro wartość i tak
    ZAWSZE ma być tym iloczynem (inaczej pozycja by nie przeszła
    walidacji niżej), właściwość eliminuje całą klasę pomyłki: nie da
    się już skonstruować pozycji, której `wartosc` NIE zgadza się z
    `ilość × cena` — walidacja niżej sprawdza już tylko SUMĘ pozycji
    przeciw `oczekiwana_wartosc`, nie każdy wiersz z osobna."""

    nazwa: str
    ilosc: Decimal
    jm: str
    cena_jednostkowa: Decimal
    #: Zbiór pozycji (`ZBIORY_SPISU`). Podaje się go zawsze: program nie zgaduje, do której księgi
    #: składnik należy.
    zbior: str
    #: Stawka VAT towaru (`STAWKI_VAT_SPISU`). Jest wtedy i tylko wtedy, gdy zbiór to `spis_vat` albo
    #: `oba` (pilnuje `__post_init__`). W spisie na 31.12 i przy składniku tylko remanentu zostaje pusta.
    stawka_vat: str | None = None

    def __post_init__(self) -> None:
        if self.zbior not in ZBIORY_SPISU:
            raise ValueError(
                f"Pozycja {self.nazwa!r}: zbiór {self.zbior!r} nie jest jednym z {', '.join(ZBIORY_SPISU)}."
            )
        if self.zbior == "remanent" and self.stawka_vat is not None:
            raise ValueError(
                f"Pozycja {self.nazwa!r} należy tylko do remanentu, więc nie niesie stawki VAT. Stawkę podaje "
                "się przy składniku spisu VAT (zbiór spis_vat albo oba)."
            )
        if self.zbior != "remanent" and self.stawka_vat is None:
            raise ValueError(
                f"Pozycja {self.nazwa!r} należy do spisu VAT, więc musi mieć stawkę VAT (art. 14 ust. 5 "
                "ustawy o VAT): 23, 8, 5, 0 albo zw."
            )

    @property
    def wartosc(self) -> Decimal:
        return _zaokraglij(self.ilosc * self.cena_jednostkowa)

    @property
    def w_remanencie(self) -> bool:
        """Czy składnik wchodzi do wartości remanentu KPiR. Spis VAT bez remanentu (wyposażenie) nie wchodzi."""
        return self.zbior in ("remanent", "oba")

    @property
    def podatek_vat(self) -> Decimal:
        """Podatek należny od pozycji spisu (art. 14 ust. 5 ustawy o VAT): podstawa
        to cena nabycia, czyli `wartosc`, a stawka z `stawka_vat`. Pozycja bez
        stawki albo zwolniona (`zw`) nie niesie podatku."""
        if self.stawka_vat is None or self.stawka_vat == "zw":
            return Decimal("0")
        return _zaokraglij(self.wartosc * Decimal(self.stawka_vat) / Decimal("100"))


def wartosc_spisu(pozycje: list[PozycjaRemanentu]) -> Decimal:
    """Suma `PozycjaRemanentu.wartosc` spisu z natury. Okno ekranu zamknięcia
    i adapter `klienci.formularze_remanentu` biorą wartość spisu stąd, zamiast
    liczyć ją sami."""
    suma = Decimal("0")
    for pozycja in pozycje:
        suma += pozycja.wartosc
    return suma


def zapisz_pozycje_remanentu(
    conn: sqlite3.Connection,
    remanent_id: int,
    pozycje: list[PozycjaRemanentu] | None,
    *,
    oczekiwana_wartosc: Decimal,
) -> None:
    """Zapisuje pozycje spisu — wołane PO wstawieniu wiersza `remanent`
    (potrzebuje jego `id`), w tej samej transakcji. Pilnuje dokładnie
    tego, co miało pilnować: pozycje DODAJĄ SIĘ do
    `remanent.wartosc`, nie zastępują jej — suma `wartosc` składników
    w remanencie (zbiór `remanent` albo `oba`) musi się zgadzać z
    `oczekiwana_wartosc` (ta sama liczba,
    którą wołający już zapisał do `remanent.wartosc` w tej transakcji).
    Niezgodność jest `ValueError`, wycofującym całą transakcję razem z
    już wstawionym wierszem `remanent`.

    Trzy stany `pozycje`, celowo różne, NIE dwa:

    * `None` — „pozycji nie zapisano przy tym wywołaniu", nie „spis był
      pusty". Funkcja wtedy nic nie sprawdza i nic nie wstawia. Wymóg
      „remanent musi być pozycyjny" jest zasadą o TYM, JAK właściciel
      wpisuje spis (ekran, CLI) — nie o tym, co baza umie przedstawić.
      W bazie może istnieć remanent skalarny
      (`kpir_wpis` bez pozycji, np. zerowy remanent początkowy), który
      program musi dalej czytać i zapisywać w tym samym kształcie;
      twardy wymóg na tym poziomie uczyniłby te dane nieprzedstawialnymi. Egzekwowanie
      przenosi się WYŻEJ — do ekranu i CLI, które mają odmówić zapisu
      bez wyboru MIĘDZY pozycjami a jawnym „spis pusty" — dokładnie ten
      sam układ warstw co reszta programu: blokady na poziomie schematu
      pod sprawdzeniami domenowymi pod odmowami punktu wejścia.
    * `[]` (pusta lista, jawnie podana) — TWIERDZENIE, że spis został
      zrobiony i faktycznie nic nie zawierał. Prawdziwy, częsty
      przypadek: usługodawca bez towaru na stanie — dokładnie zerowy
      remanent skalarny wyżej. Walidowana TAK
      SAMO jak niepusta lista, tą samą pętlą i tym samym testem sumy
      niżej: suma zera pozycji jest zerem, więc przechodzi WYŁĄCZNIE,
      gdy `oczekiwana_wartosc` też jest zerem — spis zgłoszony jako
      pusty przy niezerowej wpisanej wartości to sprzeczność, którą
      łapie ten sam test sumy co przy prawdziwych pozycjach, bez
      osobnej gałęzi kodu.
    * niepusta lista — każdy wiersz sprawdzony na sens (nazwa, ilość
      dodatnia, cena nieujemna), suma `wartosc` (teraz `@property` —
      patrz `PozycjaRemanentu`, nie da się jej już rozjechać z ilość ×
      cena) równa `oczekiwana_wartosc`."""
    if pozycje is None:
        return
    suma = Decimal("0")
    for i, pozycja in enumerate(pozycje, start=1):
        if not pozycja.nazwa.strip():
            raise ValueError(f"Pozycja {i} spisu nie ma nazwy.")
        if pozycja.ilosc <= 0:
            raise ValueError(f"Pozycja {i} ({pozycja.nazwa}): ilość musi być dodatnia.")
        if pozycja.cena_jednostkowa < 0:
            raise ValueError(f"Pozycja {i} ({pozycja.nazwa}): cena nie może być ujemna.")
        if pozycja.stawka_vat is not None and pozycja.stawka_vat not in STAWKI_VAT_SPISU:
            raise ValueError(
                f"Pozycja {i} ({pozycja.nazwa}): stawka VAT {pozycja.stawka_vat!r} "
                f"nie jest jedną z {', '.join(STAWKI_VAT_SPISU)}."
            )
        if pozycja.w_remanencie:
            suma += pozycja.wartosc
        conn.execute(
            """
            INSERT INTO pozycja_remanentu
                (remanent_id, lp, nazwa, ilosc, jm, cena_jednostkowa, wartosc, stawka_vat, zbior)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                remanent_id,
                i,
                pozycja.nazwa.strip(),
                _fmt(pozycja.ilosc),
                pozycja.jm,
                _fmt(pozycja.cena_jednostkowa),
                _fmt(pozycja.wartosc),
                pozycja.stawka_vat,
                pozycja.zbior,
            ),
        )
    if _zaokraglij(suma) != _zaokraglij(oczekiwana_wartosc):
        raise ValueError(
            f"Suma pozycji spisu ({_fmt(_zaokraglij(suma))} zł) nie zgadza się z "
            f"wpisaną wartością remanentu ({_fmt(_zaokraglij(oczekiwana_wartosc))} zł)."
        )


def zapisz_remanent_poczatkowy(
    conn: sqlite3.Connection,
    rok: int,
    data_spisu: date,
    wartosc: Decimal,
    sciezka_dokumentu: str | None = None,
    *,
    pierwszy_rok_dzialalnosci: int | None = None,
    pozycje: list[PozycjaRemanentu] | None = None,
) -> int:
    """Remanent zerowy jest dopuszczalny, ale musi
    istnieć jako pozycja 1. Zwraca id wpisu kpir_wpis.

    `pierwszy_rok_dzialalnosci` (opcjonalny — `None` pomija
    sprawdzenie, wstecznie zgodne dla wołających, którzy nie znają roku
    startu działalności): gdy podany, po zapisie sprawdza zgodność z
    `remanent(rok-1, 'koncowy')` (`sprawdz_i_odnotuj_ciaglosc_
    remanentow`) i zostawia ślad w dzienniku WYŁĄCZNIE przy niezgodności
    — nigdy nie blokuje zapisu. `uslugi.kpir.zapisz_remanent_i_eksportuj`
    (jedyna produkcyjna droga z CLI/GUI) podaje ten argument zawsze.

    `pozycje` (wymagane — `None` rzuca `ValueError` w `_zapisz_
    pozycje_remanentu`): pozycje spisu z natury, muszą sumować się do
    `wartosc`. `remanent.wartosc` samo zostaje jedynym źródłem czytanym
    dalej (`wartosc_remanentu`, dochód roczny, JPK_PKPiR, ciągłość)
    — pozycje są szczegółem POD tą liczbą, nie nowym źródłem prawdy."""
    # Sprawdzenie duplikatu i obliczenie Lp. czytają stan bazy, więc muszą
    # być w tej samej transakcji co zapis — poza nią dwaj równolegli pisarze
    # przeszliby oba i policzyli to samo Lp. = 1.
    with transakcja(conn):
        _ustaw_row_factory(conn)
        if czy_remanent_istnieje(conn, rok, "poczatkowy"):
            raise ValueError(f"Remanent początkowy dla roku {rok} już istnieje.")
        if wartosc < 0:
            raise ValueError("Wartość remanentu nie może być ujemna.")
        # Kwota idzie do JPK_PKPiR, którego schemat dopuszcza tylko pełne grosze.
        if wartosc != wartosc.quantize(Decimal("0.01")):
            raise ValueError(f"Kwota remanentu {wartosc} ma więcej niż dwa miejsca po przecinku.")
        # Spis z natury na 31.12 roku poprzedniego jest spisem początkowym roku (§ 20 ust. 2
        # rozporządzenia o KPiR, Dz.U. 2025 poz. 1299). Poza tą datą spis spoza roku wpadłby
        # do cudzego roku KPiR, więc takie daty są odmawiane.
        if data_spisu.year != rok and data_spisu != date(rok - 1, 12, 31):
            raise ValueError(
                f"Spis początkowy datowany {data_spisu.isoformat()} nie leży w roku {rok}, "
                f"za który jest zapisywany. Podaj datę w roku {rok} albo 31.12.{rok - 1}, "
                "czyli spis na koniec roku poprzedniego."
            )

        lp = _nastepny_lp(conn, rok)
        if lp != 1:
            raise RuntimeError(
                f"Remanent początkowy musi być pozycją nr 1 księgi roku {rok}, "
                f"a kolejny wolny Lp. to {lp} — istnieją wcześniejsze wpisy "
                "sprzed remanentu. To błąd kolejności operacji, nie dane "
                "wejściowe."
            )

        # Wpis idzie do miesiąca 1 roku, bo tam jest pozycja nr 1 księgi. Spis z 31.12 roku
        # poprzedniego zachowuje prawdziwą datę (remanent.data, data_zdarzenia).
        miesiac = f"{rok:04d}-01" if data_spisu.year != rok else data_spisu.strftime("%Y-%m")
        wymagaj_miesiac_otwarty(conn, miesiac)
        zero = _fmt(Decimal("0"))
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow,
                kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                kol19_uwagi, zrodlo_typ
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'remanent_poczatkowy')
            """,
            (
                rok,
                lp,
                miesiac,
                data_spisu.isoformat(),
                f"Remanent początkowy na dzień {data_spisu.isoformat()}",
                zero,
                zero,
                zero,
                zero,
                zero,
                zero,
                zero,
                zero,
                zero,
                f"Wartość spisu z natury: {_fmt(wartosc)} zł",
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        cur_remanent = conn.execute(
            """
            INSERT INTO remanent (rok, typ, data, wartosc, sciezka_dokumentu, kpir_wpis_id)
            VALUES (?, 'poczatkowy', ?, ?, ?, ?)
            """,
            (rok, data_spisu.isoformat(), _fmt(wartosc), sciezka_dokumentu, wpis_id),
        )
        remanent_id = db.wymagany_lastrowid(cur_remanent)
        zapisz_pozycje_remanentu(
            conn, remanent_id, pozycje, oczekiwana_wartosc=wartosc
        )
        dziennik.zapisz(
            conn,
            operacja="remanent_poczatkowy",
            encja="remanent",
            dane_po={
                "rok": rok,
                "data": data_spisu.isoformat(),
                "wartosc": _fmt(wartosc),
                "kpir_wpis_id": wpis_id,
            },
        )
        if pierwszy_rok_dzialalnosci is not None:
            sprawdz_i_odnotuj_ciaglosc_remanentow(
                conn, rok, pierwszy_rok_dzialalnosci=pierwszy_rok_dzialalnosci
            )
    return wpis_id


@dataclass(frozen=True)
class WynikKsiegowaniaFaktury:
    """Co zapisano w KPiR dla jednej faktury zakupu."""

    wpis_id: int
    #: Faktura zakupu, z której powstał wpis. Zdanie o środku trwałym podaje ją w poleceniu przyjęcia,
    #: bo tylko powiązanie z fakturą zamyka pozycję skrzynki.
    faktura_zakupu_id: int
    #: Kwota w kolumnach kosztów (kol. 12–15). Zero dla środka powyżej progu.
    koszt_w_kpir: Decimal
    #: Netto plus VAT nieodliczony, czyli wartość początkowa środka. `None`,
    #: gdy zakup nie jest oznaczony jako środek trwały.
    wartosc_poczatkowa: Decimal | None
    #: Czy wartość przekracza `PROG_SRODKA_TRWALEGO`. Bez oznaczenia środka
    #: liczone jest samo netto, bo VAT nieodliczony wtedy nie jest znany.
    wartosc_powyzej_progu: bool
    #: Przychód z nadwyżki korekty kosztu ponad koszty miesiąca (art. 22 ust. 7d
    #: ustawy o PIT). Zero poza korektą zmniejszającą koszt.
    przychod_w_kpir: Decimal = Decimal("0")
    #: Miesiąc kosztu pierwotnego (zamknięty) i kwota zmiany kosztu, której program w nim nie zapisał. `None`, gdy
    #: korekta nie dotyczy zamkniętego miesiąca. Kwota ujemna to zmniejszenie kosztu.
    poprawa_pierwotnego: tuple[str, Decimal] | None = None


def _nazwa_sprzedawcy(row: sqlite3.Row) -> str:
    return row["sprzedawca_nazwa"] or row["sprzedawca_nip"] or "nieznany"


def _opis_zakupu(prefiks: str, nazwa: str, ogon: str) -> str:
    """Opis wpisu KPiR mieści się w `MAKS_OPIS_KPIR` znakach: skracana jest
    tylko nazwa kontrahenta. Prefiks i ogon (dopisek o progu, przeliczenie
    kursu) zostają w całości, więc gdy one same nie mieszczą się w limicie,
    odmowa przed zapisem zamiast opisu za długiego dla pliku JPK."""
    if len(prefiks) + len(ogon) > MAKS_OPIS_KPIR:
        raise KpirError(
            f"Opis wpisu KPiR bez nazwy sprzedawcy ma {len(prefiks) + len(ogon)} znaków, a limit pola to "
            f"{MAKS_OPIS_KPIR}. Dopiski (kurs, VAT, próg, reprezentacja, korekta) program zostawia w całości, "
            "więc wpis nie zostaje zaksięgowany.",
            kod="kpir.opis_za_dlugi",
        )
    wolne = MAKS_OPIS_KPIR - len(prefiks) - len(ogon)
    if len(nazwa) > wolne:
        # Przy `wolne <= 0` nawet samo „…” nie mieści się w limicie: nazwa znika w całości.
        nazwa = nazwa[: wolne - 1] + "…" if wolne >= 1 else ""
    return prefiks + nazwa + ogon


def _kurs_oryginalu_korekty(conn: sqlite3.Connection, oryginal_id: int) -> tuple[str, str]:
    """Kurs NBP i tabela faktury pierwotnej, po których liczy się koszt jej korekty w walucie obcej.

    Brak kursu u oryginału to odmowa z numerem i id: program nie zgaduje kursu korekty."""
    numer, kurs, tabela = conn.execute(
        "SELECT numer_faktury, kurs_nbp, tabela_nbp FROM faktura_zakupu WHERE id = ?", (oryginal_id,)
    ).fetchone()
    if kurs is None:
        raise KpirError(
            f"Faktura pierwotna {numer} (id {oryginal_id}) nie ma kursu NBP, a korekta w walucie przelicza się po jej "
            f"kursie (art. 31b ust. 1 ustawy o VAT). Uzupełnij kurs poleceniem `kurs uzupelnij --faktura {oryginal_id} "
            f"--z-nbp` albo `kurs uzupelnij --faktura {oryginal_id} --kurs KURS --tabela TABELA`.",
            kod="kpir.brak_kursu_nbp",
        )
    return str(kurs), str(tabela)


def zaksieguj_fakture_zakupu(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    miesiac: str,
    kolumna_kosztu: str = "15",
    srodek_trwaly: bool = False,
    vat_nieodliczony: Decimal = Decimal("0"),
    ograniczenie_kosztu: Callable[[Decimal], Decimal] | None = None,
    opis_poza_ksef: str = "Import usług — ",
    korekta_bledu: bool = False,
    miesiac_pierwotny_zamkniety: str | None = None,
    samochod_rodzaj: str = "bez_limitu",
    samochod_wartosc_ubezpieczenia: Decimal | None = None,
) -> WynikKsiegowaniaFaktury | None:
    """Księguje jedną fakturę zakupu jako
    wpis KPIR — wpis per faktura, bez zestawień zbiorczych.

    `ograniczenie_kosztu`: ograniczenie kosztu z przepisu, np. limit opłat leasingu samochodu
    (art. 23 ust. 1 pkt 47a). Dostaje koszt po VAT nieodliczonym i zwraca koszt po ograniczeniu.
    Liczy je warstwa usług, bo to ona zna dane samochodu; ta funkcja nie zna przepisów.
    Korekta dostaje ograniczenie z faktury pierwotnej (ten sam ułamek, także dla kwoty ujemnej).

    `samochod_rodzaj` i `samochod_wartosc_ubezpieczenia` idą do wpisu KPiR, żeby kolejna korekta wzięła ten sam
    limit z faktury pierwotnej. Zakup bez samochodu to `bez_limitu`, a leasing to `leasing`.
    `ograniczenie_kosztu` wołane jest tylko wtedy, gdy koszt wchodzi do KPiR. Środek trwały powyżej progu ma koszt zero
    (odpisy z ewidencji), więc limit kosztu nie ma tu czego ograniczać: rodzaj podany wprost przy takim środku odmawia,
    a sam środek dostaje `bez_limitu`.

    `opis_poza_ksef`: prefiks opisu wpisu spoza KSeF. Import usług zostaje domyślny; faktura VAT RR
    (rolnik ryczałtowy, nie import) podaje swój, bo opis z importem usług to nieprawda w księdze.

    `srodek_trwaly` i `vat_nieodliczony`: gdy faktura dotyczy środka trwałego,
    którego wartość początkowa (netto + `vat_nieodliczony`, art. 22g ust. 3
    ustawy o PIT) przekracza `PROG_SRODKA_TRWALEGO`, wpis zostaje z zerowymi
    kolumnami kosztów, a koszt liczą odpisy z ewidencji środków trwałych. Do
    progu włącznie koszt wchodzi jak dotąd.

    Korekta zakupu (`RODZAJE_KOREKTY_ZAKUPU`) wchodzi do KPIR w miesiącu, który
    podaje wołający: ten sam miesiąc, w którym otrzymano korektę (art. 22 ust. 7c
    ustawy o PIT). Miesiąc otrzymania liczy warstwa usług, bo to podatkowy moment
    z daty przyjęcia w KSeF. Zmniejszenie kosztu ponad koszty tego miesiąca nie daje
    ujemnego kosztu: nadwyżka zwiększa przychód (art. 22 ust. 7d).

    `korekta_bledu`: korekta z błędu rachunkowego albo oczywistej omyłki wchodzi w miesiącu,
    w którym poniesiono koszt pierwotny, a nie w miesiącu otrzymania (art. 22 ust. 7c ustawy o PIT
    tej korekty nie obejmuje). Wołający podaje ten miesiąc i sprawdza go wobec faktury pierwotnej.
    Opis wpisu mówi, że to korekta błędu. Przy zwykłej fakturze flaga odmawia.

    `miesiac_pierwotny_zamkniety`: miesiąc kosztu pierwotnego, gdy jest zamknięty. Wtedy wpis idzie w `miesiac`
    (miesiąc otrzymania) z kosztem zero, a zmiana kosztu wraca w `poprawa_pierwotnego`, bo program nie zmienia
    zamkniętego miesiąca. Bez `korekta_bledu` flaga odmawia.

    Zwykła faktura (KSeF albo spoza KSeF) wchodzi do KPiR w roku wystawienia i nie
    wcześniej niż w miesiącu wystawienia: koszt potrąca się w roku poniesienia (art. 22 ust. 4
    ustawy o PIT), a dzień poniesienia to dzień wystawienia (art. 22 ust. 6b). Program obsługuje tylko
    metodę uproszczoną (art. 22 ust. 6 PIT dopuszcza też memoriałową, której tu nie ma), więc wpis
    w późniejszym miesiącu tego roku przechodzi: przesuwa koszt miesięczny,
    nie roczny.

    Zwraca `None` (i NIE księguje nic), jeśli sprzedawcą jest
    `NAZWA_SPRZEDAWCY_TESTOWEGO` — syntetyczna faktura testowa trwale
    obecna na api-test, która nie może trafić do księgi.

    `kolumna_kosztu`: '12' (towary/materiały), '13' (koszty uboczne
    zakupu), '14' (wynagrodzenia) lub '15' (pozostałe wydatki, domyślne
    dla zwykłych kosztów/usług). Wybór kolumny to decyzja księgowa
, przekazywana
    jawnie przez wywołującego.

    Po udanym księgowaniu ustawia `faktura_zakupu.status_ksiegowania =
    'zaksiegowana'` — kolumna istniała w schemacie od migracji 0002
    ale żadna funkcja jej dotąd nie ustawiała (luka wykryta i
    zamknięta podczas ekran Faktury zakupu, który tej kolumny
    potrzebuje, żeby wiedzieć, które faktury pokazać jako gotowe do
    zaksięgowania). Powtórne wywołanie dla już zaksięgowanej faktury
    rzuca `KpirError` (kod `kpir.faktura_zakupu_juz_zaksiegowana`) zamiast tworzyć duplikat
    wpisu w księdze.
    """
    if kolumna_kosztu not in _KOLUMNY_KOSZTU:
        raise ValueError(f"Nieprawidłowa kolumna kosztu: {kolumna_kosztu!r}")
    # Ujemny VAT nieodliczony jest legalny przy korekcie zakupu bez środka (koszt maleje
    # razem z netto), ale środek z korektą nie ma wartości początkowej do policzenia.
    if srodek_trwaly and vat_nieodliczony < 0:
        raise ValueError(f"VAT nieodliczony nie może być ujemny: {vat_nieodliczony}")
    if miesiac_pierwotny_zamkniety is not None and not korekta_bledu:
        raise ValueError("miesiac_pierwotny_zamkniety dotyczy tylko korekty z błędu rachunkowego")

    # Odczyt faktury, kontrola `status_ksiegowania`, remanent i otwartość
    # miesiąca czytają stan bazy — poza transakcją dwa równoległe wywołania
    # dla tej samej faktury przeszłyby kontrolę duplikatu jednocześnie.
    with transakcja(conn):
        _ustaw_row_factory(conn)
        row = conn.execute(
            "SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Brak faktury zakupu id={faktura_zakupu_id}")

        if row["status_ksiegowania"] == "zaksiegowana":
            raise KpirError(
                f"Faktura zakupu id={faktura_zakupu_id} jest już zaksięgowana — "
                "ponowne zaksięgowanie utworzyłoby duplikat wpisu w księdze.", kod="kpir.faktura_zakupu_juz_zaksiegowana")

        pominiecie = conn.execute(
            "SELECT powod FROM pominiecie_faktury_zakupu WHERE faktura_zakupu_id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        if pominiecie is not None:
            raise KpirError(
                f"Faktura zakupu id={faktura_zakupu_id} jest pominięta "
                f"(powód: {pominiecie['powod']}). Jedno pojęcie, jedna droga: "
                "żeby ją zaksięgować, najpierw cofnij decyzję poleceniem "
                f"`ksef cofnij-pominiecie --faktura-id {faktura_zakupu_id}`.", kod="kpir.faktura_zakupu_pominieta")

        if row["sprzedawca_nazwa"] == NAZWA_SPRZEDAWCY_TESTOWEGO:
            return None

        korekta = row["zrodlo"] == "ksef" and row["rodzaj_faktury"] in RODZAJE_KOREKTY_ZAKUPU
        if korekta_bledu and not korekta:
            raise ValueError("korekta_bledu dotyczy tylko korekty zakupu z KSeF (KOR, KOR_ZAL, KOR_ROZ)")
        # Korekta ma wpis w roku miesiąca otrzymania, nie w roku wystawienia korekty.
        wymagaj_format_miesiaca(miesiac)
        rok = int(miesiac[:4]) if korekta else int(row["data_wystawienia"][:4])
        wymagaj_remanent(conn, rok)
        wymagaj_miesiac_otwarty(conn, miesiac)
        # Zwykła faktura: koszt potrąca się w roku, w którym go poniesiono (art. 22 ust. 4 ustawy
        # o PIT), a nie przed wystawieniem faktury. Korekta ma swój miesiąc (ust. 7c).
        if not korekta:
            wystawiona = row["data_wystawienia"]
            if miesiac[:4] != wystawiona[:4]:
                raise KpirError(
                    f"Faktura {row['numer_faktury']} z {wystawiona} jest kosztem roku {wystawiona[:4]}, "
                    f"a podano miesiąc {miesiac}. Program prowadzi KPiR tylko metodą uproszczoną, w której koszt "
                    f"potrąca się w roku poniesienia "
                    f"(art. 22 ust. 4 ustawy o PIT): wpis idzie w roku {wystawiona[:4]}, "
                    f"od miesiąca {wystawiona[:7]} do grudnia.",
                    kod="kpir.rok_inny_niz_wystawienia",
                )
            if int(miesiac[5:7]) < int(wystawiona[5:7]):
                raise KpirError(
                    f"Faktura {row['numer_faktury']} z {wystawiona} nie może wejść do KPiR przed "
                    f"wystawieniem: podano miesiąc {miesiac}, a najwcześniej jest {wystawiona[:7]}.",
                    kod="kpir.miesiac_przed_wystawieniem",
                )

        poza_ksef = row["zrodlo"] == "poza_ksef"
        # Korekta w walucie obcej z fakturą pierwotną w programie liczy koszt po kursie tej faktury (art. 31b ust. 1
        # ustawy o VAT), a nie po własnym kursie. Import w ciele: `rejestr_vat.model` importuje księgi, więc na górze
        # zamknąłby się cykl.
        kurs_oryginalu: tuple[str, str] | None = None
        oryginal_kursu_id: int | None = None
        if not poza_ksef and korekta and row["waluta"] != "PLN":
            from eliczydlo.rejestr_vat import model as rv_model

            try:
                oryginal = rv_model.oryginal_korekty_waluty(conn, faktura_zakupu_id)
            except KsiegiError as blad:
                # Oryginał spoza programu: koszt idzie po kursie PIT, który wpisał człowiek (`kurs oryginal-korekty`).
                wpisany = rv_model.wpisany_kurs_oryginalu_lub_odmowa(conn, faktura_zakupu_id, blad)
                kurs_oryginalu = (wpisany.kurs_pit, wpisany.tabela_pit)
            else:
                if oryginal is not None:
                    kurs_oryginalu = _kurs_oryginalu_korekty(conn, oryginal)
                    oryginal_kursu_id = oryginal
        # Nieodliczony VAT spoza KSeF to VAT importu usług (art. 23 ust. 1 pkt 43 lit. a ustawy
        # o PIT), więc wymaga importu na fakturze. Polski VAT sprzedawcy idzie wyłącznie przez
        # `vat_obcy_do_kosztow`, nie tym argumentem.
        # Dostawa z art. 17 ust. 1 pkt 5 ma VAT z odwrotnego obciążenia: ten, którego nie wolno odliczyć,
        # wchodzi do kosztu razem z netto, tak jak VAT nieodliczony z KSeF.
        art17 = row["art17_dostawa"] == 1
        if poza_ksef and vat_nieodliczony != 0 and row["podatek_import_pln"] is None and not art17:
            raise KpirError(
                "Faktura spoza KSeF nie ma importu VAT, więc nie ma nieodliczonego VAT do kosztu.",
                kod="kpir.brak_importu_vat",
            )
        if poza_ksef:
            # Faktura spoza KSeF (import usług, migracja 0050): koszt liczy się
            # w złotych po kursie NBP z dnia przed wystawieniem, zapisanym przy
            # dodawaniu faktury. Polski VAT sprzedawcy wchodzi do kosztu tylko, gdy
            # użytkownik wprost tak wybrał przy dodawaniu faktury.
            kwota_netto = _dec(row["netto_pln"])
            if row["vat_obcy_do_kosztow"]:
                kwota_netto += _dec(row["vat_obcy_pln"])
        else:
            if row["waluta"] == "PLN":
                kwota_netto = _dec(row["netto"])
            elif kurs_oryginalu is not None:
                kwota_netto = przelicz_na_zlote(_dec(row["netto"]), Decimal(kurs_oryginalu[0].replace(",", ".")))
            else:
                if row["netto_pln"] is None or row["kurs_nbp"] is None:
                    raise KpirError(
                        f"Faktura KSeF {row['numer_faktury']} w walucie {row['waluta']} nie ma kursu NBP "
                        "z dnia przed wystawieniem (art. 11a ust. 2 ustawy o PIT), więc koszt w złotych "
                        "nie jest znany, a program nie zgaduje kursu. Uzupełnij kurs poleceniem "
                        f"`kurs uzupelnij --faktura {row['id']} --z-nbp` albo `kurs uzupelnij --faktura {row['id']} "
                        "--kurs KURS --tabela TABELA`.",
                        kod="kpir.brak_kursu_nbp",
                    )
                kwota_netto = _dec(row["netto_pln"])
        zero = Decimal("0")
        wartosc_do_progu = kwota_netto + (vat_nieodliczony if srodek_trwaly else zero)
        wartosc_powyzej_progu = wartosc_do_progu > PROG_SRODKA_TRWALEGO
        koszt_w_kpir = not (srodek_trwaly and wartosc_powyzej_progu)
        # VAT nieodliczony idzie do kosztu razem z netto (art. 23 ust. 1 pkt 43
        # lit. a tiret drugie ustawy o PIT). Przy środku powyżej progu koszt jest
        # zerem: ten VAT wchodzi wtedy do wartości początkowej (art. 22g ust. 3).
        # Reprezentacja (art. 23 ust. 1 pkt 23 ustawy o PIT) nie jest kosztem uzyskania
        # przychodów, więc cały zakup, także jego VAT nieodliczony, zostaje poza kosztem.
        reprezentacja = bool(row["reprezentacja"])
        kwota_kosztu = kwota_netto + vat_nieodliczony if koszt_w_kpir and not reprezentacja else zero
        if not koszt_w_kpir and samochod_rodzaj != SAMOCHOD_BEZ_LIMITU:
            raise KpirError(
                "Środek trwały powyżej progu nie ma kosztu w KPiR (koszt idzie odpisami z ewidencji), więc limit "
                f"kosztu samochodu ({samochod_rodzaj}) nie ma tu zastosowania. Podaj rodzaj `bez_limitu` albo nie "
                "podawaj rodzaju.",
                kod="kpir.samochod_srodek_powyzej_progu",
            )
        if ograniczenie_kosztu is not None and koszt_w_kpir:
            kwota_kosztu = ograniczenie_kosztu(kwota_kosztu)
        # Korekta błędu przy zamkniętym miesiącu kosztu pierwotnego: program tego miesiąca nie zmienia, więc wpis
        # w miesiącu otrzymania ma koszt zero, a zmiana kosztu wraca w wyniku (`poprawa_pierwotnego`).
        poprawa_pierwotnego: tuple[str, Decimal] | None = None
        if miesiac_pierwotny_zamkniety is not None:
            poprawa_pierwotnego = (miesiac_pierwotny_zamkniety, kwota_kosztu)
            kwota_kosztu = zero
        przychod_z_korekty = zero
        # Przychód z ust. 7d dotyczy korekty z ust. 7c. Błąd rachunkowy wraca do miesiąca pierwotnego i zostaje
        # w pełnej kwocie, bez przychodu.
        if korekta and not korekta_bledu and kwota_kosztu < zero:
            # Koszt miesiąca nie schodzi poniżej zera: to, czego nie da się odjąć od kosztów,
            # idzie do przychodu (art. 22 ust. 7d ustawy o PIT).
            koszty_miesiaca = max(suma_kosztow_do_dochodu(conn, miesiac), zero)
            redukcja = min(-kwota_kosztu, koszty_miesiaca)
            przychod_z_korekty = -kwota_kosztu - redukcja
            kwota_kosztu = -redukcja
        kol12 = kwota_kosztu if kolumna_kosztu == "12" else zero
        kol13 = kwota_kosztu if kolumna_kosztu == "13" else zero
        kol14 = kwota_kosztu if kolumna_kosztu == "14" else zero
        kol15 = kwota_kosztu if kolumna_kosztu == "15" else zero
        kol16 = kol14 + kol15
        kolumny.waliduj_razem_wydatki(kol14, kol15, kol16)
        kolumny.waliduj_razem_przychod(zero, przychod_z_korekty, przychod_z_korekty)

        ogon_progu = "" if koszt_w_kpir else _OPIS_SRODKA_POWYZEJ_PROGU
        if reprezentacja:
            ogon_progu += ", reprezentacja, nie jest kosztem (art. 23 ust. 1 pkt 23 ustawy o PIT)"
        # Koszt KPiR z VAT nieodliczonym: opis wpisu podaje tę kwotę, bo kolumna
        # kosztu jest wyższa od netto faktury.
        # Przy reprezentacji koszt wynosi zero, więc VAT nieodliczony nie jest kosztem i opis go nie podaje.
        ogon_vat = (
            f", w tym VAT nieodliczony {formatuj_kwote(vat_nieodliczony)} zł"
            if koszt_w_kpir and not reprezentacja and vat_nieodliczony != 0
            else ""
        )
        ogon_korekty = ""
        if korekta and poprawa_pierwotnego is not None and poprawa_pierwotnego[1] != zero:
            # Wpis stoi w miesiącu otrzymania, więc opis nie mówi, że korekta jest w miesiącu kosztu pierwotnego.
            # Zostaje jeden krótki ogon: miesiąc i kwota do poprawy w PIT. Pełne zdanie idzie w wyniku dla użytkownika.
            ogon_korekty = (
                f", korekta błędu, zmiana kosztu {formatuj_kwote(poprawa_pierwotnego[1])} zł "
                f"do poprawy w PIT za {poprawa_pierwotnego[0]}"
            )
        elif korekta and korekta_bledu:
            ogon_korekty = ", korekta błędu rachunkowego"
        elif korekta:
            ogon_korekty = ", korekta kosztu (art. 22 ust. 7c ustawy o PIT)"
            if przychod_z_korekty:
                ogon_korekty += f", przychód {formatuj_kwote(przychod_z_korekty)} zł (art. 22 ust. 7d)"
        # Kol. 5 bywa pusta, gdy brak NIP-u (tak jak przy zwrocie RR): walidator i INSERT ją przyjmują.
        kol5: str | None
        if poza_ksef:
            kol3 = None
            # Numer dostawcy spoza Polski bez własnego prefiksu (same cyfry) dostaje kod kraju dostawcy,
            # bo JPK czyta kod z dwóch pierwszych znaków. Numer z prefiksem (IE1234567FA) zostaje jak był.
            kraj = row["kraj_dostawcy"]
            nr = row["dostawca_nr_vat"]
            if kraj and kraj != "PL" and nr:
                # Import leniwy: `rejestr_vat` czyta `kpir`, więc import na poziomie modułu tworzyłby cykl.
                from eliczydlo.rejestr_vat.import_uslug import BEZ_NUMERU, klasyfikuj_dostawce, kol5_bez_numeru

                if nr == BEZ_NUMERU:
                    # Ta sama reguła co w JPK_PKPiR (`jpk/pkpir.py`): usługodawca bez numeru to sam kod kraju.
                    kol5 = kol5_bez_numeru(kraj)
                else:
                    # Numer z przedrostkiem VAT UE (EL dla Grecji) zostaje w postaci z faktury. JPK_PKPiR
                    # zamienia go na kod ISO (GR) przy wysyłce, bo K_4A przyjmuje tylko kody kraju.
                    dostawca = klasyfikuj_dostawce(kraj, nr)
                    kol5 = (dostawca.kod_kraju_tin or dostawca.kraj) + dostawca.nr_bez_kodu
            else:
                kol5 = nr
            if row["waluta"] == "PLN":
                opis_przeliczenia = f"{_fmt(_dec(row['netto']))} PLN"
            else:
                opis_przeliczenia = (
                    f"{_fmt(_dec(row['netto']))} {row['waluta']} × {row['kurs_nbp']} "
                    f"(tabela {row['tabela_nbp']})"
                )
            opis_zdarzenia = _opis_zakupu(
                "Zakup towaru, art. 17 ust. 1 pkt 5 VAT: " if art17 else opis_poza_ksef,
                _nazwa_sprzedawcy(row),
                f", faktura {row['numer_faktury']}: {opis_przeliczenia}{ogon_progu}",
            )
        else:
            kol3 = row["nr_ksef"]
            kol5 = f"PL{row['sprzedawca_nip']}" if row["sprzedawca_nip"] else None
            # Opis podaje kurs, z którego wyszła kwota w złotych, tak jak przy zakupie spoza KSeF.
            kurs_pokaz, tabela_pokaz = kurs_oryginalu if kurs_oryginalu is not None else (row["kurs_nbp"], row["tabela_nbp"])
            ogon_kurs = (
                ""
                if row["waluta"] == "PLN"
                else f", {_fmt(_dec(row['netto']))} {row['waluta']} × {kurs_pokaz} (tabela {tabela_pokaz})"
            )
            opis_zdarzenia = _opis_zakupu(
                "Zakup — ", _nazwa_sprzedawcy(row), ogon_kurs + ogon_vat + ogon_progu + ogon_korekty
            )
        kolumny.waliduj_regule_5_do_7(kol5, None, None)

        # Korekta w walucie z fakturą pierwotną w programie: koszt idzie po kursie tej faktury, więc wiersz korekty niesie
        # ten sam kurs (netto w złotych, kurs i tabela NBP) i kursy oryginału do VAT i różnic kursowych. Wartości sprzed
        # zapisu idą do dziennika, żeby cofnięcie księgowania je przywróciło.
        przed_ksiegowaniem: dict[str, str | None] | None = None
        if kurs_oryginalu is not None and oryginal_kursu_id is not None:
            przed_ksiegowaniem = {
                "netto_pln": row["netto_pln"], "kurs_nbp": row["kurs_nbp"], "tabela_nbp": row["tabela_nbp"],
            }
            przed_ksiegowaniem.update(
                rv_model.utrwal_kurs_oryginalu_korekty(conn, faktura_zakupu_id, oryginal_kursu_id)
            )
            conn.execute(
                "UPDATE faktura_zakupu SET netto_pln = ?, kurs_nbp = ?, tabela_nbp = ? WHERE id = ?",
                (_fmt(kwota_netto), kurs_oryginalu[0], kurs_oryginalu[1], faktura_zakupu_id),
            )

        lp = _nastepny_lp(conn, rok)
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia,
                kol3_nr_ksef, kol4_nr_dowodu, kol5_id_podatkowy_kraj,
                kol6_nazwa, kol7_adres, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow,
                kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                zrodlo_typ, zrodlo_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'faktura_zakupu', ?)
            """,
            (
                rok,
                lp,
                miesiac,
                row["data_wystawienia"],
                kol3,
                row["numer_faktury"],
                kol5,
                opis_zdarzenia,
                _fmt(zero),
                _fmt(przychod_z_korekty),
                _fmt(przychod_z_korekty),
                _fmt(kol12),
                _fmt(kol13),
                _fmt(kol14),
                _fmt(kol15),
                _fmt(kol16),
                _fmt(zero),
                faktura_zakupu_id,
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        conn.execute(
            "UPDATE kpir_wpis SET samochod_rodzaj = ?, samochod_wartosc_ubezpieczenia = ? WHERE id = ?",
            (
                samochod_rodzaj,
                None if samochod_wartosc_ubezpieczenia is None else _fmt(samochod_wartosc_ubezpieczenia),
                wpis_id,
            ),
        )
        # Zmiana kosztu zamkniętego miesiąca idzie do własnej tabeli, bo wpis tego miesiąca program nie zmienia.
        # Zerowa zmiana (np. reprezentacja) nie ma czego zapisywać.
        if poprawa_pierwotnego is not None and poprawa_pierwotnego[1] != zero:
            conn.execute(
                "INSERT INTO poprawa_kosztu_zakupu (kpir_wpis_id, faktura_zakupu_id, miesiac_pierwotny, kwota) "
                "VALUES (?, ?, ?, ?)",
                (wpis_id, faktura_zakupu_id, poprawa_pierwotnego[0], _fmt(poprawa_pierwotnego[1])),
            )
        conn.execute(
            "UPDATE faktura_zakupu SET status_ksiegowania = 'zaksiegowana' WHERE id = ?",
            (faktura_zakupu_id,),
        )
        dziennik.zapisz(
            conn,
            operacja="ksiegowanie_faktury_zakupu",
            encja="kpir_wpis",
            encja_id=wpis_id,
            dane_przed=przed_ksiegowaniem,
            dane_po={
                "kpir_wpis_id": wpis_id,
                "faktura_zakupu_id": faktura_zakupu_id,
                "kolumna_kosztu": kolumna_kosztu,
                "kwota": _fmt(kwota_netto),
                "koszt_w_kpir": _fmt(kwota_kosztu),
                "przychod_z_korekty": _fmt(przychod_z_korekty),
                "srodek_trwaly": srodek_trwaly,
                "vat_nieodliczony": _fmt(vat_nieodliczony),
            },
        )
    return WynikKsiegowaniaFaktury(
        wpis_id=wpis_id,
        faktura_zakupu_id=faktura_zakupu_id,
        koszt_w_kpir=kwota_kosztu,
        wartosc_poczatkowa=wartosc_do_progu if srodek_trwaly else None,
        wartosc_powyzej_progu=wartosc_powyzej_progu,
        przychod_w_kpir=przychod_z_korekty,
        poprawa_pierwotnego=poprawa_pierwotnego,
    )


def zaksieguj_zwrot_rr_w_koszcie(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    numer: str,
    nazwa_rolnika: str,
    nip_rolnika: str | None,
    kwota: Decimal,
) -> int:
    """Zwrot zryczałtowany z faktury VAT RR, którego nabywca nie odlicza, idzie w koszt (art. 23 ust. 1
    pkt 43 lit. a ustawy o PIT). Dzień poniesienia kosztu to dzień wystawienia faktury (art. 22 ust. 6b),
    więc wpis idzie w miesiącu i roku wystawienia, tak jak koszt netto, nawet gdy zapłata była później.

    Wpis powstaje dopiero przy zapłacie, gdy wiadomo, że odliczenia nie będzie. Zwrot nie wchodzi do
    zakupu, który już jest w KPiR z netto, bo ta funkcja dopisuje osobny wpis, a nie zmienia tamtego."""
    if kwota <= Decimal("0"):
        raise ValueError(f"Zwrot w koszcie musi być dodatni: {kwota}")
    zero = Decimal("0")
    # Ten sam identyfikator co w wpisie netto z tej faktury (kol. 5 z NIP rolnika), bez NIP-u kol. 5 pusta.
    kol5 = f"PL{nip_rolnika}" if nip_rolnika else None
    kolumny.waliduj_regule_5_do_7(kol5, None, None)
    opis = _opis_zakupu(
        "Zwrot zryczałtowany: ", nazwa_rolnika, f", faktura VAT RR {numer} (art. 23 ust. 1 pkt 43 lit. a PIT)"
    )
    with transakcja(conn):
        wymagaj_remanent(conn, rok)
        wymagaj_miesiac_otwarty(conn, miesiac)
        lp = _nastepny_lp(conn, rok)
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol5_id_podatkowy_kraj, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow,
                kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                zrodlo_typ, zrodlo_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'faktura_zakupu', ?)
            """,
            (
                rok,
                lp,
                miesiac,
                data_zdarzenia.isoformat(),
                numer,
                kol5,
                opis,
                _fmt(zero),
                _fmt(zero),
                _fmt(zero),
                _fmt(kwota),
                _fmt(zero),
                _fmt(zero),
                _fmt(zero),
                _fmt(zero),
                _fmt(zero),
                faktura_zakupu_id,
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="zwrot_rr_w_koszcie",
            encja="kpir_wpis",
            encja_id=wpis_id,
            dane_po={
                "faktura_zakupu_id": faktura_zakupu_id,
                "miesiac": miesiac,
                "kwota": _fmt(kwota),
            },
        )
    return wpis_id


def zaksieguj_korekte_kosztu_rr(
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    numer: str,
    nazwa_rolnika: str,
    nip_rolnika: str | None,
    kwota: Decimal,
    prefiks: str,
    ogon: str,
) -> int:
    """Zmiana kosztu faktury VAT RR wpisana ze znakiem: dodatnia kwota zwiększa koszt, ujemna go zmniejsza.

    Używa jej korekta faktury RR (art. 22 ust. 7c ustawy o PIT: miesiąc otrzymania korekty, a przy oczywistej
    omyłce miesiąc pierwotnego kosztu) i cofnięcie zapłaty (storno zwrotu w koszcie, błąd wpisu). Ujemna kwota
    nie schodzi poniżej kosztów miesiąca: nadwyżka idzie do przychodu (art. 22 ust. 7d). Numer dowodu to numer
    faktury RR, której dotyczy zmiana, bo KPiR nie ma osobnego numeru dla wpisu korygującego."""
    if kwota == Decimal("0"):
        raise ValueError("Zmiana kosztu RR nie może być zerowa.")
    zero = Decimal("0")
    kol5 = f"PL{nip_rolnika}" if nip_rolnika else None
    kolumny.waliduj_regule_5_do_7(kol5, None, None)
    opis = _opis_zakupu(prefiks, nazwa_rolnika, ogon)
    with transakcja(conn):
        wymagaj_remanent(conn, rok)
        wymagaj_miesiac_otwarty(conn, miesiac)
        kwota_kosztu = kwota
        przychod = zero
        if kwota < zero:
            koszty_miesiaca = max(suma_kosztow_do_dochodu(conn, miesiac), zero)
            redukcja = min(-kwota, koszty_miesiaca)
            przychod = -kwota - redukcja
            kwota_kosztu = zero - redukcja
        kolumny.waliduj_razem_przychod(zero, przychod, przychod)
        lp = _nastepny_lp(conn, rok)
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol5_id_podatkowy_kraj, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow,
                kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                zrodlo_typ, zrodlo_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'faktura_zakupu', ?)
            """,
            (
                rok,
                lp,
                miesiac,
                data_zdarzenia.isoformat(),
                numer,
                kol5,
                opis,
                _fmt(zero),
                _fmt(przychod),
                _fmt(przychod),
                _fmt(kwota_kosztu),
                _fmt(zero),
                _fmt(zero),
                _fmt(zero),
                _fmt(zero),
                _fmt(zero),
                faktura_zakupu_id,
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="korekta_kosztu_rr_w_kpir",
            encja="kpir_wpis",
            encja_id=wpis_id,
            dane_po={
                "faktura_zakupu_id": faktura_zakupu_id,
                "miesiac": miesiac,
                "kwota": _fmt(kwota),
                "koszt_w_kpir": _fmt(kwota_kosztu),
                "przychod_z_korekty": _fmt(przychod),
            },
        )
    return wpis_id


@dataclass(frozen=True)
class WynikKorektyKosztuVat:
    wpis_id: int
    #: O tyle zmniejszono koszty miesiąca (kol. 15, wpis ujemny).
    redukcja: Decimal
    #: Nadwyżka ponad koszty miesiąca, idzie do przychodu w kol. 10.
    przychod: Decimal


def zaksieguj_korekte_kosztu_vat(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    kwota_vat: Decimal,
    opis: str,
    faktura_zakupu_id: int | None = None,
) -> WynikKorektyKosztuVat:
    """Korekta kosztu o VAT (objaśnienie 15 do rozporządzenia o KPiR). Dodatnia `kwota_vat`
    zmniejsza koszty miesiąca, ale nie poniżej zera: to, czego koszty miesiąca nie pokrywają, idzie
    do przychodu w kol. 10, tak jak przy korekcie kosztu (art. 22 ust. 7d ustawy o PIT). Ujemna
    `kwota_vat` zwiększa koszt o jej wartość bezwzględną, np. gdy VAT przestał być odliczony
    i wchodzi do kosztu (art. 23 ust. 1 pkt 43 lit. a ustawy o PIT). Ujemny koszt w KPiR jest
    tylko tą korektą, nie zakupem.

    `faktura_zakupu_id` wpisuje się w dzienniku: po nim czyta się, ile VAT z danej faktury jest
    w koszcie po kolejnych zmianach prawa do odliczenia."""
    if kwota_vat == Decimal("0"):
        raise ValueError("Korekta kosztu o VAT nie może mieć zerowej kwoty.")
    zero = Decimal("0")
    with transakcja(conn):
        _ustaw_row_factory(conn)
        wymagaj_remanent(conn, rok)
        wymagaj_miesiac_otwarty(conn, miesiac)
        if kwota_vat > zero:
            koszty = max(suma_kosztow_do_dochodu(conn, miesiac), zero)
            redukcja = min(kwota_vat, koszty)
            przychod = kwota_vat - redukcja
            kol15 = zero - redukcja
        else:
            redukcja = zero
            przychod = zero
            kol15 = -kwota_vat
        kolumny.waliduj_razem_wydatki(zero, kol15, kol15)
        kolumny.waliduj_razem_przychod(zero, przychod, przychod)
        lp = _nastepny_lp(conn, rok)
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
                kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki,
                kol18_koszty_br, zrodlo_typ
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dowod_wewnetrzny')
            """,
            (
                rok,
                lp,
                miesiac,
                data_zdarzenia.isoformat(),
                opis,
                _fmt(zero),
                _fmt(przychod),
                _fmt(przychod),
                _fmt(zero),
                _fmt(zero),
                _fmt(zero),
                _fmt(kol15),
                _fmt(kol15),
                _fmt(zero),
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="korekta_kosztu_vat_po_utracie",
            encja="kpir_wpis",
            encja_id=wpis_id,
            dane_po={
                "miesiac": miesiac,
                "kwota_vat": _fmt(kwota_vat),
                "redukcja": _fmt(redukcja),
                "przychod": _fmt(przychod),
                "faktura_zakupu_id": faktura_zakupu_id,
            },
        )
    return WynikKorektyKosztuVat(wpis_id=wpis_id, redukcja=redukcja, przychod=przychod)


def zaksieguj_storno_zakupu(conn: sqlite3.Connection, *, faktura_zakupu_id: int, data_zdarzenia: date) -> int:
    """Storno kosztu wycofanego zakupu (np. dostawa z art. 17). Wpis idzie w miesiącu `data_zdarzenia`,
    a pierwotny wpis zostaje w księdze. Wpis storna ma `zrodlo_typ = 'dowod_wewnetrzny'` i wskazuje fakturę
    zakupu w `storno_faktury_zakupu_id`, więc nie wygląda na księgowanie zakupu.

    Kwota storna to koszt pierwotnego wpisu. Zmniejsza koszty miesiąca `data_zdarzenia` najwyżej do ich
    wysokości; nadwyżka idzie do przychodu w kol. 10 (art. 22 ust. 7c i 7d ustawy o PIT). Przykład: zakup
    10 000 zł w marcu i storno w maju bez kosztów w maju daje kol. 10 = 10 000 zł. Kol. 4 i 5 biorą się
    z pierwotnego wpisu. Zwraca id wpisu storna.

    Odmowy: `KpirError` (brak wpisu zakupu, zamknięty miesiąc, brak remanentu, koszt w kilku kolumnach,
    drugie storno tej samej faktury)."""
    miesiac = data_zdarzenia.strftime("%Y-%m")
    with transakcja(conn):
        _ustaw_row_factory(conn)
        pierwotny = conn.execute(
            "SELECT * FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if pierwotny is None:
            raise KpirError(
                f"Faktura zakupu id={faktura_zakupu_id} nie ma wpisu w KPiR, więc nie ma czego stornować.",
                kod="kpir.brak_wpisu_zakupu",
            )
        rok = data_zdarzenia.year
        wymagaj_remanent(conn, rok)
        wymagaj_miesiac_otwarty(conn, miesiac)
        zero = Decimal("0")
        # Koszt zakupu leży w jednej kolumnie kosztu, tak jak zapisał go `zaksieguj_fakture_zakupu`.
        kolumny_kosztu = (
            "kol12_zakup_towarow", "kol13_koszty_uboczne_zakupu", "kol14_wynagrodzenia", "kol15_pozostale_wydatki",
        )
        niezerowe = [k for k in kolumny_kosztu if _dec(pierwotny[k]) != zero]
        if len(niezerowe) > 1:
            raise KpirError(
                f"Wpis zakupu id={pierwotny['id']} ma koszt w kilku kolumnach KPiR, a storno rozdziela kwotę "
                "tylko w jednej. Program tego nie zgaduje.",
                kod="kpir.storno_wiele_kolumn",
            )
        juz_stornowany = conn.execute(
            "SELECT id FROM kpir_wpis WHERE storno_faktury_zakupu_id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if juz_stornowany is not None:
            raise KpirError(
                f"Koszt faktury zakupu id={faktura_zakupu_id} jest już stornowany w KPiR (wpis id={juz_stornowany[0]}).",
                kod="kpir.storno_juz_zaksiegowane",
            )
        koszt = sum((_dec(pierwotny[k]) for k in kolumny_kosztu), zero)
        # Art. 22 ust. 7c i 7d: storno zmniejsza koszty miesiąca najwyżej do ich wysokości, nadwyżka to przychód.
        koszty_miesiaca = max(suma_kosztow_do_dochodu(conn, miesiac), zero)
        redukcja = min(koszt, koszty_miesiaca)
        przychod = koszt - redukcja
        kol12 = zero - redukcja if "kol12_zakup_towarow" in niezerowe else zero
        kol13 = zero - redukcja if "kol13_koszty_uboczne_zakupu" in niezerowe else zero
        kol14 = zero - redukcja if "kol14_wynagrodzenia" in niezerowe else zero
        kol15 = zero - redukcja if "kol15_pozostale_wydatki" in niezerowe else zero
        kol16 = kol14 + kol15
        kolumny.waliduj_razem_wydatki(kol14, kol15, kol16)
        kolumny.waliduj_razem_przychod(zero, przychod, przychod)
        lp = _nastepny_lp(conn, rok)
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol5_id_podatkowy_kraj, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow,
                kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                zrodlo_typ, zrodlo_id, storno_faktury_zakupu_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dowod_wewnetrzny', NULL, ?)
            """,
            (
                rok,
                lp,
                miesiac,
                data_zdarzenia.isoformat(),
                pierwotny["kol4_nr_dowodu"],
                pierwotny["kol5_id_podatkowy_kraj"],
                f"Storno wpisu {pierwotny['id']}: dostawa wycofana",
                _fmt(zero),
                _fmt(przychod),
                _fmt(przychod),
                _fmt(kol12),
                _fmt(kol13),
                _fmt(kol14),
                _fmt(kol15),
                _fmt(kol16),
                _fmt(zero),
                faktura_zakupu_id,
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        _przywroc_przed_ksiegowaniem(conn, faktura_zakupu_id, int(pierwotny["id"]))
        dziennik.zapisz(
            conn,
            operacja="storno_zakupu_kpir",
            encja="kpir_wpis",
            encja_id=wpis_id,
            dane_po={
                "storno_wpisu_id": pierwotny["id"],
                "faktura_zakupu_id": faktura_zakupu_id,
                "redukcja_kosztu": _fmt(redukcja),
                "przychod_z_storna": _fmt(przychod),
            },
        )
    return wpis_id


def _przywroc_przed_ksiegowaniem(conn: sqlite3.Connection, faktura_zakupu_id: int, wpis_id: int) -> None:
    """Cofnięcie księgowania korekty w walucie przywraca wiersz faktury sprzed księgowania: netto w złotych, kurs
    i tabelę NBP oraz kolumny kursu oryginału (migracja 0501). Wartości są w dzienniku przy księgowaniu wpisu `wpis_id`.
    Zakup bez takiego wpisu, czyli bez korekty w walucie, zostaje bez zmian."""
    wiersz = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'ksiegowanie_faktury_zakupu' "
        "AND encja = 'kpir_wpis' AND encja_id = ?",
        (wpis_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return
    przed: dict[str, str | None] = json.loads(wiersz[0])
    kolumny = tuple(przed)
    obecne = conn.execute(
        f"SELECT {', '.join(kolumny)} FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()
    conn.execute(
        f"UPDATE faktura_zakupu SET {', '.join(f'{k} = ?' for k in kolumny)} WHERE id = ?",
        (*(przed[k] for k in kolumny), faktura_zakupu_id),
    )
    dziennik.zapisz(
        conn,
        operacja="przywrocenie_kursu_korekty",
        encja="faktura_zakupu",
        encja_id=faktura_zakupu_id,
        dane_przed=dict(zip(kolumny, obecne)),
        dane_po=przed,
    )


def _nr_dowodu_sprzedazy(conn: sqlite3.Connection, zrodlo_id: int | None, nr_dowodu: str | None) -> str | None:
    """Kol. 4 przychodu z faktury sprzedaży: podany numer, a bez niego numer tej faktury (K_3A). Numer
    wewnętrzny KPiR dostaje tylko wpis bez dokumentu, bo faktura bez numeru KSeF nie może mieć numeru KPiR."""
    if nr_dowodu or zrodlo_id is None:
        return nr_dowodu
    rekord = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zrodlo_id,)).fetchone()
    if rekord is None:
        raise KpirError(f"Nie ma faktury sprzedaży o id {zrodlo_id}.", kod="kpir.brak_faktury_sprzedazy")
    return str(rekord[0])


def _nip_kontrahenta_pl(nip: str) -> str:
    """NIP polskiego kontrahenta jako dziesięć cyfr, tak jak wymaga kol. 5 (`PL` + NIP) i klucz
    kartoteki kontrahentów w JPK_PKPiR. Spacje i myślniki się zdejmuje; inny zapis to odmowa, bo
    NIP z kreskami nie znajdzie nazwy i adresu kontrahenta przy generowaniu pliku za cały rok."""
    cyfry = nip.replace(" ", "").replace("-", "")
    if not re.fullmatch(r"[0-9]{10}", cyfry):
        raise KpirError(
            f"NIP kontrahenta ma mieć dziesięć cyfr (spacje i myślniki wolno), a podano: {nip!r}.",
            kod="kpir.nip_kontrahenta_zly",
        )
    return cyfry


def zaksieguj_przychod(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    kraj_kontrahenta: str,
    nip_kontrahenta: str,
    nazwa_kontrahenta: str,
    opis: str,
    kwota_netto: Decimal,
    nip_pracodawcow: list[str],
    nr_ksef: str | None = None,
    kol10_pozostale_przychody: Decimal = Decimal("0"),
    potwierdzono_9a: bool = False,
    zrodlo_id: int | None = None,
    nr_dowodu: str | None = None,
) -> int:
    """Księguje przychód (kol. 9 + 10 -> kol. 11) na kontrahenta B2B/B2G.

    Twardy stop art. 9a ust. 3 (
    `core.stop_9a`): jeśli `nip_kontrahenta` jest na liście
    `nip_pracodawcow`, a `potwierdzono_9a=False`, KSIĘGOWANIE JEST
    ZABLOKOWANE (wyjątek, żaden wiersz nie powstaje). Potwierdzenie jest
    odnotowywane w dzienniku zdarzeń.
    """
    wymagaj_format_miesiaca(miesiac)
    if int(miesiac[:4]) != rok:
        raise KpirError(
            f"Przychód z roku {rok} nie może wejść w miesiąc {miesiac}: rok i miesiąc muszą się zgadzać.",
            kod="kpir.miesiac_inny_rok",
        )
    if kraj_kontrahenta == "PL" and nip_kontrahenta.strip():
        nip_kontrahenta = _nip_kontrahenta_pl(nip_kontrahenta)
    # Art. 9a dotyczy kontrahentów krajowych (NIP). Numer VAT UE albo inny identyfikator
    # zagranicznego kontrahenta nie jest NIP-em, więc nie wolno go porównywać z NIP-ami.
    if kraj_kontrahenta == "PL" and nip_kontrahenta:
        stop_9a.sprawdz(nip_kontrahenta, nip_pracodawcow, potwierdzono=potwierdzono_9a)

    # Remanent, otwartość miesiąca i kolejne Lp. czytają stan bazy — muszą
    # dzielić transakcję z zapisem, inaczej równoległy pisarz zamknie miesiąc
    # albo zajmie to samo Lp. między sprawdzeniem a INSERT-em.
    with transakcja(conn):
        _ustaw_row_factory(conn)
        wymagaj_remanent(conn, rok)
        wymagaj_miesiac_otwarty(conn, miesiac)

        kol9 = kwota_netto
        kol10 = kol10_pozostale_przychody
        kol11 = kol9 + kol10
        kolumny.waliduj_razem_przychod(kol9, kol10, kol11)

        # Kol. 5: kod kraju ISO i identyfikator bez prefiksu (dla PL: "PL" + NIP). JPK_PKPiR
        # rozbija te dwa znaki na K_4A (kod kraju) i K_4B (numer).
        # Nabywca bez identyfikatora (BrakID) z faktury niesie sam kod kraju, bez numeru; nazwę i adres
        # JPK bierze z faktury (`jpk.pkpir._kontrahent_z_faktury`). Przychód bez faktury i bez NIP (raport
        # kasy) zostaje z pustą kol. 5, a kol. 6-7 też.
        if nip_kontrahenta:
            kol5 = f"{kraj_kontrahenta}{nip_kontrahenta}"
        elif zrodlo_id is not None:
            kol5 = kraj_kontrahenta
        else:
            kol5 = None
        kolumny.waliduj_regule_5_do_7(kol5, None, None)

        lp = _nastepny_lp(conn, rok)
        zero = _fmt(Decimal("0"))
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia,
                kol3_nr_ksef, kol4_nr_dowodu, kol5_id_podatkowy_kraj, kol6_nazwa, kol7_adres, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
                kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki,
                kol18_koszty_br, zrodlo_typ, zrodlo_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'faktura_sprzedazy', ?)
            """,
            (
                rok,
                lp,
                miesiac,
                data_zdarzenia.isoformat(),
                nr_ksef,
                _nr_dowodu_sprzedazy(conn, zrodlo_id, nr_dowodu),
                kol5,
                opis,
                _fmt(kol9),
                _fmt(kol10),
                _fmt(kol11),
                zero,
                zero,
                zero,
                zero,
                zero,
                zero,
                zrodlo_id,
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="ksiegowanie_przychodu",
            encja="kpir_wpis",
            dane_po={
                "kpir_wpis_id": wpis_id,
                "nip_kontrahenta": nip_kontrahenta,
                "kwota": _fmt(kol11),
                "potwierdzono_9a": potwierdzono_9a,
                "byl_na_liscie_pracodawcow": stop_9a.czy_pracodawca(
                    nip_kontrahenta, nip_pracodawcow
                ),
            },
        )
    return wpis_id


def ustaw_wynagrodzenie_natura(conn: sqlite3.Connection, wpis_id: int, kwota: Decimal) -> None:
    """Zapisuje kwotę wynagrodzenia w naturze, której koszt jest też w innej kolumnie tego
    wpisu (objaśnienie 22 pkt 2 lit. b DU/2025/1299). Kwota pochodzi z kolumny 14 wpisu,
    więc musi być dodatnia i nie większa od niej. Zamknięty miesiąc to odmowa: kwota zmienia
    koszty tego miesiąca, a rok zamknięty ma wszystkie miesiące zamknięte."""
    with transakcja(conn):
        wpis = conn.execute(
            "SELECT miesiac, kol14_wynagrodzenia FROM kpir_wpis WHERE id = ?", (wpis_id,)
        ).fetchone()
        if wpis is None:
            raise KpirError(f"Brak wpisu KPiR id={wpis_id}.", kod="kpir.brak_wpisu")
        miesiac, kol14_tekst = wpis[0], wpis[1]
        if czy_miesiac_zamkniety(conn, miesiac):
            raise KpirError(
                f"Miesiąc {miesiac} jest zamknięty: wynagrodzenie w naturze zmienia koszty tego "
                "miesiąca, więc nie da się go ustawić.",
                kod="kpir.miesiac_zamkniety",
            )
        kol14 = Decimal(kol14_tekst)
        if kol14 <= 0:
            raise KpirError(
                f"Wpis id={wpis_id} nie ma wynagrodzenia w kolumnie 14, więc nie ma czego pomniejszyć.",
                kod="kpir.natura_bez_wynagrodzenia",
            )
        kwota_grosze = kwota.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if kwota_grosze < 0:
            raise KpirError(
                "Kwota wynagrodzenia w naturze nie może być ujemna (0 usuwa wpis).",
                kod="kpir.natura_kwota",
            )
        if kwota_grosze > kol14:
            raise KpirError(
                f"Wynagrodzenie w naturze {kwota_grosze} zł jest większe niż kolumna 14 wpisu "
                f"({kol14} zł).",
                kod="kpir.natura_ponad_wynagrodzenie",
            )
        przed = conn.execute(
            "SELECT kwota FROM wynagrodzenie_natura WHERE kpir_wpis_id = ?", (wpis_id,)
        ).fetchone()
        # Zero zdejmuje wpis: CHECK tabeli wymaga kwoty dodatniej, a pomyłkowe ustawienie musi dać się cofnąć.
        if kwota_grosze == 0:
            conn.execute("DELETE FROM wynagrodzenie_natura WHERE kpir_wpis_id = ?", (wpis_id,))
            po: str | None = None
        else:
            conn.execute(
                "INSERT INTO wynagrodzenie_natura (kpir_wpis_id, kwota) VALUES (?, ?) "
                "ON CONFLICT (kpir_wpis_id) DO UPDATE SET kwota = excluded.kwota",
                (wpis_id, str(kwota_grosze)),
            )
            po = str(kwota_grosze)
        dziennik.zapisz(
            conn,
            operacja="ustawienie_wynagrodzenia_natury",
            encja="kpir_wpis",
            dane_przed={"id": wpis_id, "wynagrodzenie_natura": przed[0] if przed else None},
            dane_po={"id": wpis_id, "wynagrodzenie_natura": po},
        )


def zaksieguj_wynagrodzenia_listy(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    numer_dowodu: str,
    opis: str,
    kol14: Decimal,
    zrodlo_id: int,
) -> int:
    """Jeden wpis KPiR kol. 14 (wynagrodzenia) za listę płac, zrodlo_typ
    'dowod_wewnetrzny' (CHECK 0003). Miesiąc wpisu wyznacza wołający (miesiąc należności),
    nie data wypłaty.
    """
    return _zapisz_wpis_listy(
        conn,
        rok=rok,
        miesiac=miesiac,
        data_zdarzenia=data_zdarzenia,
        numer_dowodu=numer_dowodu,
        opis=opis,
        kol14=kol14,
        kol15=Decimal("0"),
        zrodlo_id=zrodlo_id,
    )


def zaksieguj_skladki_platnika_listy(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    numer_dowodu: str,
    opis: str,
    kol15: Decimal,
    zrodlo_id: int,
) -> int:
    """Jeden wpis KPiR kol. 15 ze składkami płatnika (E_p, R_p, W, FP+FS, FGŚP) za
    listy DRA. Miesiąc wpisu wyznacza wołający: miesiąc należności, gdy składki opłacono
    w terminie (art. 22 ust. 6bb zdanie pierwsze ustawy o PIT), albo miesiąc wpłaty, gdy
    opłacono je po terminie (art. 22 ust. 6bb zdanie drugie w zw. z art. 23 ust. 1 pkt 55a).
    Kol. 14 zostaje zerem.
    """
    return _zapisz_wpis_listy(
        conn,
        rok=rok,
        miesiac=miesiac,
        data_zdarzenia=data_zdarzenia,
        numer_dowodu=numer_dowodu,
        opis=opis,
        kol14=Decimal("0"),
        kol15=kol15,
        zrodlo_id=zrodlo_id,
    )


def zaksieguj_wynagrodzenie_platnika(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    numer_dowodu: str,
    opis: str,
    kwota: Decimal,
) -> int:
    """Jeden wpis KPiR kol. 10 „Pozostałe przychody” za wynagrodzenie płatnika od zasiłków (DRA
    V.02). Art. 14 ust. 2 pkt 10 lit. c ustawy o PIT wymienia je wprost wśród przychodów
    z działalności gospodarczej, poza ust. 1, więc idzie do kol. 10, nie do kol. 9 (sprzedaż).
    Miesiąc wpisu wyznacza wołający: miesiąc złożenia DRA (dzień otrzymania zapłaty, art. 14
    ust. 1i). Źródłem jest DRA: wiąże ją wiersz `wynagrodzenie_platnika_dra`, więc
    `zrodlo_id` zostaje pusty.
    """
    return _zapisz_wpis(
        conn,
        rok=rok,
        miesiac=miesiac,
        data_zdarzenia=data_zdarzenia,
        numer_dowodu=numer_dowodu,
        opis=opis,
        kol9=Decimal("0"),
        kol10=kwota,
        kol14=Decimal("0"),
        kol15=Decimal("0"),
        zrodlo_id=None,
        operacja="ksiegowanie_wynagrodzenia_platnika_kpir",
        dane_dziennika={"kol10": _fmt(kwota)},
    )


def zaksieguj_roznice_kursowa(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    numer_dowodu: str,
    opis: str,
    kol10: Decimal,
    kol15: Decimal,
) -> int:
    """Jeden wpis KPiR za różnicę kursową z art. 24c ustawy o PIT. Dodatnia różnica
    przychodu idzie do kol. 10 („pozostałe przychody”), ujemna, czyli koszt, do kol. 15.
    Miesiąc wpisu to miesiąc zapłaty albo wpływu, a przy zakupie zapłaconym przed fakturą miesiąc faktury
    (`kpir.roznice_kursowe._data_wpisu`), bo wtedy powstaje koszt. Źródłem jest
    para faktura i pozycja wyciągu; wiąże ją wiersz `roznica_kursowa`, więc `zrodlo_id`
    zostaje pusty.
    """
    return _zapisz_wpis(
        conn,
        rok=rok,
        miesiac=miesiac,
        data_zdarzenia=data_zdarzenia,
        numer_dowodu=numer_dowodu,
        opis=opis,
        kol9=Decimal("0"),
        kol10=kol10,
        kol14=Decimal("0"),
        kol15=kol15,
        zrodlo_id=None,
        operacja="ksiegowanie_roznicy_kursowej_kpir",
        dane_dziennika={"kol10": _fmt(kol10), "kol15": _fmt(kol15)},
    )


def zaksieguj_storno_roznicy_kursowej(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    numer_dowodu: str,
    opis: str,
    kol10: Decimal,
    koszt: Decimal,
) -> int:
    """Storno różnicy kursowej wycofanej dostawy. `kol10` (ze znakiem) stornuje przychód wpisu jak dotąd. `koszt` to
    dodatnia kosztowa część różnicy, którą storno zdejmuje z kol. 15. Zmniejszenie kosztów miesiąca liczy się razem
    z późniejszym stornem zakupu i nie schodzi poniżej zera: najwyżej do wysokości kosztów miesiąca, a nadwyżka idzie
    do kol. 10 (art. 22 ust. 7c i 7d ustawy o PIT). Przykład: koszty miesiąca 0, storno różnicy 15 zł: kol. 15 = 0,
    kol. 10 = 15 zł. Zwraca id wpisu storna."""
    zero = Decimal("0")
    redukcja = min(koszt, max(suma_kosztow_do_dochodu(conn, miesiac), zero))
    return zaksieguj_roznice_kursowa(
        conn,
        rok=rok,
        miesiac=miesiac,
        data_zdarzenia=data_zdarzenia,
        numer_dowodu=numer_dowodu,
        opis=opis,
        kol10=kol10 + (koszt - redukcja),
        kol15=zero - redukcja,
    )


def _zapisz_wpis_listy(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    numer_dowodu: str,
    opis: str,
    kol14: Decimal,
    kol15: Decimal,
    zrodlo_id: int,
) -> int:
    return _zapisz_wpis(
        conn,
        rok=rok,
        miesiac=miesiac,
        data_zdarzenia=data_zdarzenia,
        numer_dowodu=numer_dowodu,
        opis=opis,
        kol9=Decimal("0"),
        kol10=Decimal("0"),
        kol14=kol14,
        kol15=kol15,
        zrodlo_id=zrodlo_id,
        operacja="ksiegowanie_listy_plac_kpir",
        dane_dziennika={"lista_plac_id": zrodlo_id, "kol14": _fmt(kol14), "kol15": _fmt(kol15)},
    )


def _zapisz_wpis(
    conn: sqlite3.Connection,
    *,
    rok: int,
    miesiac: str,
    data_zdarzenia: date,
    numer_dowodu: str,
    opis: str,
    kol9: Decimal,
    kol10: Decimal,
    kol14: Decimal,
    kol15: Decimal,
    zrodlo_id: int | None,
    operacja: str,
    dane_dziennika: dict[str, str | int | None],
) -> int:
    with transakcja(conn):
        _ustaw_row_factory(conn)
        wymagaj_remanent(conn, rok)
        wymagaj_miesiac_otwarty(conn, miesiac)

        kol11 = kol9 + kol10
        kolumny.waliduj_razem_przychod(kol9, kol10, kol11)
        kol16 = kol14 + kol15
        kolumny.waliduj_razem_wydatki(kol14, kol15, kol16)

        lp = _nastepny_lp(conn, rok)
        zero = _fmt(Decimal("0"))
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow,
                kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                zrodlo_typ, zrodlo_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dowod_wewnetrzny', ?)
            """,
            (
                rok,
                lp,
                miesiac,
                data_zdarzenia.isoformat(),
                numer_dowodu,
                opis,
                _fmt(kol9),
                _fmt(kol10),
                _fmt(kol11),
                zero,
                zero,
                _fmt(kol14),
                _fmt(kol15),
                _fmt(kol16),
                zero,
                zrodlo_id,
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja=operacja,
            encja="kpir_wpis",
            dane_po={"kpir_wpis_id": wpis_id, **dane_dziennika},
        )
    return wpis_id


def suma_przychodu(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    _ustaw_row_factory(conn)
    rows = conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE miesiac = ?", (miesiac,)
    ).fetchall()
    return sum((Decimal(r["kol11_razem_przychod"]) for r in rows), Decimal("0"))


def suma_kosztow_do_dochodu(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    _ustaw_row_factory(conn)
    rows = conn.execute(
        "SELECT k.kol12_zakup_towarow, k.kol13_koszty_uboczne_zakupu, k.kol16_razem_wydatki, "
        "COALESCE(n.kwota, '0') AS natura "
        "FROM kpir_wpis k LEFT JOIN wynagrodzenie_natura n ON n.kpir_wpis_id = k.id "
        "WHERE k.miesiac = ?",
        (miesiac,),
    ).fetchall()
    koszty = sum(
        (
            kolumny.koszty_do_dochodu(
                Decimal(r["kol12_zakup_towarow"]),
                Decimal(r["kol13_koszty_uboczne_zakupu"]),
                Decimal(r["kol16_razem_wydatki"]),
                Decimal(r["natura"]),
            )
            for r in rows
        ),
        Decimal("0"),
    )
    return koszty + suma_poprawy_kosztu(conn, miesiac, miesiac)


def suma_poprawy_kosztu(conn: sqlite3.Connection, od: str, do: str) -> Decimal:
    """Suma zmian kosztu z korekt błędu rachunkowego, których miesiąc kosztu pierwotnego (zamknięty) leży w
    `od`..`do` w formacie YYYY-MM. Ujemna suma to zmniejszenie kosztu. Ta kwota nie jest w wierszu KPiR miesiąca
    pierwotnego, więc dochodzi do kosztów miesiąca i roku osobno, dokładnie raz."""
    rows = conn.execute(
        "SELECT kwota FROM poprawa_kosztu_zakupu WHERE miesiac_pierwotny >= ? AND miesiac_pierwotny <= ?",
        (od, do),
    ).fetchall()
    return sum((Decimal(r[0]) for r in rows), Decimal("0"))
