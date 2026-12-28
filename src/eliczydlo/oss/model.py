"""Procedura OSS: reguły bez bazy (art. 22a, 28k, 130a-130c ustawy o VAT).

Tu są wyłącznie rachunki i decyzje na wartościach, bez połączenia z bazą. Dane z bazy
czyta `eliczydlo.oss.sprzedaz`, a usługi zapisu leżą w `eliczydlo.uslugi.oss`.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz.swieta import wielkanoc

RODZAJ_WSTO = "wsto"
RODZAJ_TBE = "tbe"
RODZAJ_POZA_OSS = "poza_oss"
#: Procedura importu IOSS (art. 138a-138h ustawy o VAT). `ioss_akcyza` to wyrób akcyzowy: procedury
#: nie obejmuje (art. 138a pkt 2), więc pozycja istnieje tylko po to, żeby odmowa była jawna.
RODZAJ_IOSS = "ioss"
RODZAJ_IOSS_AKCYZA = "ioss_akcyza"
RODZAJE_IOSS: tuple[str, ...] = (RODZAJ_IOSS, RODZAJ_IOSS_AKCYZA)
RODZAJE_OSS: tuple[str, ...] = (RODZAJ_WSTO, RODZAJ_TBE, RODZAJ_POZA_OSS, *RODZAJE_IOSS)
#: Próg przesyłki w procedurze importu: 150 euro (art. 138a pkt 2). W tym roku przepis bez zmian.
PROG_IOSS_EUR = Decimal("150")
_WZOR_NUMERU_IM = re.compile(r"IM[0-9]{9}[0-9A-Z]")
#: Rodzaje liczone do progu i do deklaracji (art. 22a ust. 1 pkt 3, art. 28k ust. 2 pkt 3).
RODZAJE_PROGOWE: tuple[str, ...] = (RODZAJ_WSTO, RODZAJ_TBE)

#: Kody stawki VAT pozycji dla sprzedaży, której podatek należy się w kraju konsumenta.
#: Program nie ma kodu FA(3) dla stawki zagranicznej; pozycja niesie więc `np I`
#: (niepodlegające opodatkowaniu w kraju), a stawka państwa siedzi w `oss_stawka_panstwa`.
STAWKA_VAT_POZA_KRAJEM = "np I"

_GROSZ = Decimal("0.01")


@dataclass(frozen=True)
class OssPozycja:
    """Oznaczenie pozycji faktury w procedurze OSS. `stawka_panstwa` i `zrodlo` są
    wymagane dla `wsto`/`tbe`, gdy sprzedaż idzie w kraju konsumenta, i muszą być
    puste dla pozostałych (wybór w programie jest jawny, nie domyślny)."""

    rodzaj: str
    stawka_panstwa: Decimal | None = None
    zrodlo: str | None = None

    def __post_init__(self) -> None:
        if self.rodzaj not in RODZAJE_OSS:
            raise ValueError(f"Nieznany rodzaj sprzedaży OSS {self.rodzaj!r}: {RODZAJE_OSS}.")
        if self.stawka_panstwa is not None and not (
            Decimal("0") < self.stawka_panstwa <= Decimal("100")
        ):
            raise ValueError("Stawka państwa nabywcy to procent większy od zera i nie większy od 100.")
        if self.zrodlo is not None and not self.zrodlo.strip():
            raise ValueError("Źródło stawki państwa nie może być puste.")


def zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def czy_konsument_z_ue(kod_kraju: str, rodzaj_id: str, kraje_ue: frozenset[str]) -> bool:
    """Nabywca z państwa UE innego niż Polska bez numeru VAT UE: konsument, na rzecz którego działa
    art. 22a i 28k. Numer VAT UE ma podatnik, a konsument ma brak identyfikatora (`brak_id`) albo
    identyfikator podatkowy spoza UE (`nr_id`), który też nie jest numerem VAT UE."""
    return rodzaj_id in ("brak_id", "nr_id") and kod_kraju != "PL" and kod_kraju in kraje_ue


def cel_zagraniczny(
    *,
    prog_pln: Decimal,
    suma_poprzedni_rok: Decimal,
    suma_biezacy_do_dostawy: Decimal,
    rejestracja: date | None,
    data_sprzedazy: date,
) -> bool:
    """Czy sprzedaż z `data_sprzedazy` podlega opodatkowaniu w kraju konsumenta.

    Art. 22a ust. 1 pkt 3 ustawy o VAT: próg 10 000 euro (dla podatnika z siedzibą w kraju:
    42 000 zł) liczy się osobno dla roku podatkowego i dla poprzedniego roku („w trakcie roku
    podatkowego ani w poprzednim roku podatkowym”), a nie jako suma obu lat. Przekroczenie
    w poprzednim roku czyni zagraniczne wszystkie dostawy roku bieżącego; w roku bieżącym
    dopiero dostawa, w której próg przekroczono (art. 22a ust. 2). Zgłoszenie do procedury
    unijnej (art. 130b ust. 1) sprawia, że procedura ma zastosowanie do wszystkich dostaw
    od dnia zgłoszenia."""
    if rejestracja is not None and rejestracja <= data_sprzedazy:
        return True
    return suma_poprzedni_rok > prog_pln or suma_biezacy_do_dostawy > prog_pln


def prog_pln_na_dzien(na_dzien: date) -> Decimal:
    """Próg w złotych z rejestru reguł (42 000 zł dla podatnika z siedzibą w kraju)."""
    return rejestr_regul.wartosc(rejestr_regul.OSS_PROG_SPRZEDAZY_PLN, na_dzien)


def w_euro(kwota: Decimal, waluta: str, kurs_ebc_pln: Decimal | None) -> Decimal:
    """Kwota w euro: euro bez zmian, złote po kursie EBC z ostatniego dnia kwartału
    (art. 130c ust. 7 ustawy o VAT). Inna waluta to odmowa, nie przeliczenie domyślne."""
    if waluta == "EUR":
        return kwota
    if waluta != "PLN":
        raise ValueError(f"Deklaracja VIU-DO przelicza tylko PLN i EUR, nie {waluta!r}.")
    if kurs_ebc_pln is None:
        raise ValueError("Brak kursu EBC do przeliczenia złotych na euro.")
    return kwota / kurs_ebc_pln


def koniec_kwartalu(rok: int, kwartal: int) -> date:
    if kwartal not in (1, 2, 3, 4):
        raise ValueError(f"Kwartał to 1-4, nie {kwartal}.")
    miesiac = kwartal * 3
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])


def dzien_publikacji_ebc(dzien: date) -> bool:
    """Czy EBC publikuje kurs wymiany tego dnia: dni robocze TARGET. Soboty, niedziele i dni wolne TARGET
    (1 stycznia, Wielki Piątek, Poniedziałek Wielkanocny, 1 maja, 25 i 26 grudnia) kursu nie mają."""
    if dzien.weekday() >= 5:
        return False
    niedziela = wielkanoc(dzien.year)
    wolne = (
        date(dzien.year, 1, 1),
        niedziela - timedelta(days=2),
        niedziela + timedelta(days=1),
        date(dzien.year, 5, 1),
        date(dzien.year, 12, 25),
        date(dzien.year, 12, 26),
    )
    return dzien not in wolne


def pierwszy_dzien_publikacji_ebc_po(dzien: date) -> date:
    """Pierwszy dzień publikacji kursu EBC po `dzien`, pomijając weekendy i dni wolne TARGET. Zapas
    dla art. 138g ust. 7 i art. 130c ust. 7 ustawy o VAT: kurs z dnia nieopublikowanego zastępuje kurs
    opublikowany następnego dnia publikacji (w dyrektywie: "on the next day of publication")."""
    kandydat = dzien + timedelta(days=1)
    while not dzien_publikacji_ebc(kandydat):
        kandydat += timedelta(days=1)
    return kandydat


def wartosc_pln(netto: Decimal, waluta: str, kurs_nbp: Decimal | None) -> Decimal:
    """Netto pozycji w złotych do progu: złote bez zmian, euro po kursie NBP z faktury."""
    if waluta == "PLN":
        return zaokr(netto)
    if waluta != "EUR":
        raise ValueError(f"Sprzedaż OSS liczy próg w PLN albo EUR, nie w {waluta!r}.")
    if kurs_nbp is None:
        raise ValueError("Faktura w euro bez kursu NBP nie ma wartości w złotych.")
    return zaokr(netto * kurs_nbp)


def czy_numer_im(napis: str) -> bool:
    """Numer IM procedury importu: IM, trzy cyfry, sześć cyfr i znak kontrolny (12 znaków).
    Sumy kontrolnej program nie zna, sprawdza tylko kształt."""
    return _WZOR_NUMERU_IM.fullmatch(napis) is not None


def prog_ioss_pln(kurs_ebc_pierwszego_pazdziernika: Decimal) -> Decimal:
    """Równowartość 150 euro w złotych do progu przesyłki IOSS (art. 138a pkt 2 i art. 31a ust. 5
    ustawy o VAT). Kurs EBC z pierwszego dnia roboczego października roku poprzedzającego sprzedaż.
    Wynik zaokrąglany do pełnych złotych: końcówki poniżej 50 groszy pomija się, 50 groszy i więcej
    podwyższa do pełnego złotego."""
    if kurs_ebc_pierwszego_pazdziernika <= 0:
        raise ValueError("Kurs EBC do progu IOSS musi być dodatni.")
    return (PROG_IOSS_EUR * kurs_ebc_pierwszego_pazdziernika).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )


def koniec_miesiaca(rok: int, miesiac: int) -> date:
    if not 1 <= miesiac <= 12:
        raise ValueError(f"Miesiąc to 1-12, nie {miesiac}.")
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])


def miesiac_po_zakonczeniu(rok: int, miesiac: int, data_zakonczenia: date) -> bool:
    """Czy `rok`-`miesiac` jest miesiącem PO miesiącu, w którym identyfikacja IOSS się kończy. Porownanie po
    miesiącach: koniec w środku miesiąca zostawia ten miesiąc (identyfikacja w nim trwa), a odpada dopiero następny."""
    return (rok, miesiac) > (data_zakonczenia.year, data_zakonczenia.month)
