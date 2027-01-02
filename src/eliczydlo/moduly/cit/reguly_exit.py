"""Podatek od dochodów z niezrealizowanych zysków, art. 24f i 24g ustawy o CIT: składnik, dochód, odliczenie i termin.

Składnik przechodzi przez `rodzaj_skladnika`, a zdarzenie dzieli się na grupy według terminu. Reguła liczy jedną grupę.
Odliczenie z art. 24f ust. 11 idzie od podatku od łącznej sumy dochodów, bo dochód z obcego państwa łączy się z krajowym.
"""

from __future__ import annotations

import calendar
from dataclasses import replace
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.cit.dane_exit import CelCzasowy, DaneExit, SkladnikExit, ZdarzenieExit
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_24F_1,
    CIT_24F_5,
    CIT_24F_10,
    CIT_24F_11,
    CIT_24G_1,
    OD_ROKU_PODATKOWEGO,
    OP_63_1,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.exit_brak_okresu",)

KLUCZ_STAWKA = "cit.exit_stawka"
KLUCZ_CZAS = "cit.exit_czasowe_miesiace"
KLUCZ_TERMIN = "cit.exit_termin"
KLUCZ_TERMIN_USTANIA = "cit.exit_ustanie_termin"


class RodzajSkladnika(Enum):
    # Zwolniony z art. 24h albo zostający w zakładzie przy zmianie rezydencji.
    POMINIETY = "pominiety"
    # Przeniesiony na czas z celem z art. 24g, krócej niż 12 miesięcy, i bez ustania bytu przed upływem tego czasu.
    TYMCZASOWY = "tymczasowy"
    ZWYKLY = "zwykly"
    # Przeniesiony tymczasowo, ale przed upływem 12 miesięcy przestał istnieć podatnik, więc jest opodatkowany.
    USTANIE = "ustanie"


def _koniec_dwunastego_miesiaca(przeniesienie: date) -> date:
    # Dwanaście miesięcy zaczyna się od miesiąca po miesiącu przeniesienia, więc kończy się w tym samym miesiącu roku następnego.
    rok = przeniesienie.year + 1
    return date(rok, przeniesienie.month, calendar.monthrange(rok, przeniesienie.month)[1])


def rodzaj_skladnika(d: DaneExit, numer: int, s: SkladnikExit, limit: Decimal) -> RodzajSkladnika:
    """Jak składnik wchodzi do podatku. `limit` to liczba miesięcy z art. 24g ust. 1, a `numer` wskazuje pole w odmowie."""
    if s.zwolniony_art_24h:
        return RodzajSkladnika.POMINIETY
    if d.zdarzenie is ZdarzenieExit.ZMIANA_REZYDENCJI and s.zostaje_w_polskim_zakladzie:
        return RodzajSkladnika.POMINIETY
    if s.cel_czasowy is CelCzasowy.BRAK:
        return RodzajSkladnika.ZWYKLY
    if s.miesiace_przeniesienia is None:
        raise Odmowa(
            kod="cit.exit_brak_okresu",
            komunikat="Brakuje czasu, na jaki przeniesiono składnik.",
            co_dalej="Wpisz liczbę miesięcy.",
            pole=f"skladniki.{numer}.miesiace_przeniesienia",
            przepisy=(CIT_24G_1,),
        )
    if Decimal(s.miesiace_przeniesienia) > limit:
        return RodzajSkladnika.ZWYKLY
    # Ostatni dzień dwunastego miesiąca jeszcze się liczy, więc ustanie w tym dniu daje opodatkowanie.
    if d.dzien_ustania_bytu is not None and d.dzien_ustania_bytu <= _koniec_dwunastego_miesiaca(d.dzien):
        return RodzajSkladnika.USTANIE
    return RodzajSkladnika.TYMCZASOWY


def grupy_do_liczenia(d: DaneExit, limit: Decimal) -> tuple[DaneExit, ...]:
    """Zdarzenie rozbite na grupy, z których każda ma jeden termin: zwykła od dnia zdarzenia i ustania od dnia ustania."""
    zwykle: list[SkladnikExit] = []
    ustanie: list[SkladnikExit] = []
    for numer, s in enumerate(d.skladniki):
        rodzaj = rodzaj_skladnika(d, numer, s, limit)
        if rodzaj is RodzajSkladnika.ZWYKLY:
            zwykle.append(s)
        elif rodzaj is RodzajSkladnika.USTANIE:
            ustanie.append(s)
    return tuple(replace(d, skladniki=tuple(grupa)) for grupa in (zwykle, ustanie) if grupa)


def _grupa(r: Rachunek, d: DaneExit) -> RodzajSkladnika:
    limit = r.przepis(KLUCZ_CZAS).wartosc
    rodzaje = {rodzaj_skladnika(d, numer, s, limit) for numer, s in enumerate(d.skladniki)}
    if rodzaje == {RodzajSkladnika.ZWYKLY}:
        return RodzajSkladnika.ZWYKLY
    if rodzaje == {RodzajSkladnika.USTANIE}:
        return RodzajSkladnika.USTANIE
    raise ValueError("Grupa łączy składniki, których nie liczy się w jednym terminie. To błąd programu.")


def exit_podatek(r: Rachunek, d: DaneExit) -> Obliczenie:
    """Podatek od niezrealizowanych zysków za grupę składników jednego zdarzenia, art. 24f ust. 1, 5, 10, 11 i 12."""
    grupa = _grupa(r, d)
    if grupa is RodzajSkladnika.USTANIE:
        if d.dzien_ustania_bytu is None:
            raise ValueError("Składnik ustania bez dnia ustania bytu. To błąd programu.")
        # Termin z art. 24g ust. 4 liczy się od dnia ustania bytu, nie od dnia przeniesienia.
        r.termin(KLUCZ_TERMIN_USTANIA, d.dzien_ustania_bytu, wersja_na=r.dzien)
    else:
        r.termin(KLUCZ_TERMIN, d.dzien, wersja_na=r.dzien)

    zero = r.zero("zero_dochodu", "Zero", "Dochód składnika nie może być ujemny.", (CIT_24F_5,))
    dochody: list[Kwota] = []
    for numer, s in enumerate(d.skladniki):
        rynkowa = r.dana(
            f"skladnik.{numer}.wartosc_rynkowa", f"Wartość rynkowa, {s.nazwa}", s.wartosc_rynkowa, Jednostka.ZL,
        )
        podatkowa = r.dana(
            f"skladnik.{numer}.wartosc_podatkowa", f"Wartość podatkowa, {s.nazwa}", s.wartosc_podatkowa, Jednostka.ZL,
        )
        nadwyzka = r.roznica(
            f"skladnik.{numer}.nadwyzka", f"Nadwyżka wartości rynkowej, {s.nazwa}", rynkowa, podatkowa,
            przepisy=(CIT_24F_5,),
        )
        dochody.append(
            r.wieksza(
                f"skladnik.{numer}.dochod", f"Dochód z niezrealizowanych zysków, {s.nazwa}", nadwyzka, zero,
                przepisy=(CIT_24F_5,),
            )
        )
    suma = r.suma("dochody_skladnikow", "Dochody składników", *dochody, przepisy=(CIT_24F_10,))
    podstawa = r.zaokraglij(
        "podstawa", "Dochód z niezrealizowanych zysków", suma, Zaokraglenie.ZLOTY_OD_50_GR,
        (CIT_24F_10, OP_63_1),
    )

    stawka = r.przepis(KLUCZ_STAWKA)
    zagraniczny = r.dana(
        "dochod_zagraniczny", "Dochód uzyskany w obcym państwie", d.dochod_zagraniczny, Jednostka.ZL,
    )
    podatek_zagr = r.dana(
        "podatek_zagraniczny", "Podatek zapłacony w obcym państwie", d.podatek_zagraniczny, Jednostka.ZL,
    )
    # Dochód z obcego państwa łączy się z krajowym, więc podatek liczy się od sumy, art. 24f ust. 11.
    laczny = r.suma(
        "dochod_laczny", "Dochód krajowy i z obcego państwa", podstawa, zagraniczny, przepisy=(CIT_24F_11,),
    )
    podatek_przed = r.iloczyn(
        "podatek_przed_odliczeniem", "Podatek od łącznego dochodu", laczny, stawka, przepisy=(CIT_24F_1, CIT_24F_11),
    )
    if d.dochod_zagraniczny > 0:
        # Odliczenie nie przekracza części podatku łącznego przypadającej na dochód z obcego państwa.
        przypada = r.proporcja(
            "podatek_przypadajacy_zagranicy", "Część podatku przypadająca na dochód z obcego państwa",
            podatek_przed, zagraniczny, laczny, (CIT_24F_11,),
        )
        odliczenie = r.mniejsza(
            "odliczenie_zagraniczne", "Odliczony podatek zagraniczny", podatek_zagr, przypada, przepisy=(CIT_24F_11,),
        )
    else:
        odliczenie = r.zero(
            "odliczenie_zagraniczne", "Odliczony podatek zagraniczny",
            "Nie ma dochodu z obcego państwa, więc nie ma czego odliczyć.", (CIT_24F_11,),
        )
    po_odliczeniu = r.roznica(
        "podatek_po_odliczeniu", "Podatek po odliczeniu", podatek_przed, odliczenie, przepisy=(CIT_24F_11,),
    )
    podatek = r.zaokraglij(
        "podatek", "Podatek od niezrealizowanych zysków", po_odliczeniu, Zaokraglenie.ZLOTY_OD_50_GR,
        (CIT_24F_1, CIT_24F_11, OP_63_1),
    )
    return r.wynik(podstawa, odliczenie, podatek)


WYBOR_EXIT: Wybor[DaneExit] = Wybor(
    klucz="cit.exit",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(
            gdy=Gdy(
                forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI),
            ),
            regula=exit_podatek,
            okno=Okno(OD_ROKU_PODATKOWEGO, None),
        ),
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneExit], ...] = (WYBOR_EXIT,)
