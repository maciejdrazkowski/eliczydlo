"""Reguły walut: kurs operacji w złotych i wycena pozycji walutowej na dzień bilansowy (krok N08-2-4)."""

from __future__ import annotations

from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ksiegi.dane_waluty import (
    DaneKursuOperacji,
    DaneWyceny,
    RodzajOperacjiWalutowej,
    StronaBilansu,
)
from eliczydlo.moduly.ksiegi.podstawy import OD, UOR_30_1_1, UOR_30_2_1, UOR_30_2_2, UOR_30_4
from eliczydlo.moduly.ksiegi.reguly_wspolne import brak_ksiag
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.brak_kursu_zastosowanego",
    "ksiegi.kurs_nie_z_dnia_poprzedzajacego",
    "ksiegi.kurs_po_dniu_wyceny",
)

_ZASTOSOWANY = "ZASTOSOWANY"
_SREDNI = "SREDNI"


def sprawdz_kurs_operacji(r: Rachunek, d: DaneKursuOperacji) -> Obliczenie:
    kurs, rodzaj, podstawa = _kurs(r, d)
    kwota = r.dana("kwota_waluty", "Kwota w walucie", d.kwota_waluty, Jednostka.WALUTA)
    kurs_kwota = r.dana("kurs", "Kurs użyty do operacji", kurs, Jednostka.ZL_ZA_WALUTE)
    surowa = r.przelicz("wartosc_surowa", "Wartość przed zaokrągleniem", kwota, kurs_kwota, (podstawa,))
    wartosc = r.zaokraglij("wartosc", "Wartość w złotych", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (podstawa,))
    r.ustal("kurs_rodzaj", "Rodzaj kursu", rodzaj, _opis_rodzaju(rodzaj), (podstawa,))
    return r.wynik(wartosc)


def _kurs(r: Rachunek, d: DaneKursuOperacji) -> tuple[Decimal, str, Podstawa]:
    match d.rodzaj:
        case RodzajOperacjiWalutowej.KUPNO_SPRZEDAZ_WALUT:
            # Kupno i sprzedaż walut idą po kursie z transakcji, więc bez niego nie ma czego księgować.
            if d.kurs_zastosowany is None:
                raise Odmowa(
                    kod="ksiegi.brak_kursu_zastosowanego",
                    komunikat="Kupno i sprzedaż walut księguje się po kursie z transakcji.",
                    co_dalej="Przepisz kurs z potwierdzenia banku.",
                    pole="kurs_zastosowany",
                    przepisy=(UOR_30_2_1,),
                )
            return d.kurs_zastosowany, _ZASTOSOWANY, UOR_30_2_1
        case RodzajOperacjiWalutowej.ZAPLATA:
            # Zapłata bierze kurs zastosowany, gdy go podano, a inaczej średni kurs z dnia poprzedzającego.
            if d.kurs_zastosowany is not None:
                return d.kurs_zastosowany, _ZASTOSOWANY, UOR_30_2_1
            kurs, podstawa = _sredni(r, d)
            return kurs, _SREDNI, podstawa
        case RodzajOperacjiWalutowej.POZOSTALA:
            kurs, podstawa = _sredni(r, d)
            return kurs, _SREDNI, podstawa
        case _:
            assert_never(d.rodzaj)


def _sredni(r: Rachunek, d: DaneKursuOperacji) -> tuple[Decimal, Podstawa]:
    if d.kurs_sredni is None or d.data_kursu is None:
        raise _nie_z_dnia_poprzedzajacego()
    przed = r.porownaj_dni(
        "kurs_sprzed_operacji",
        "Kurs z dnia przed operacją",
        d.data_kursu,
        Relacja.MNIEJSZE,
        d.dzien_operacji,
        (UOR_30_2_2,),
    )
    if not przed:
        raise _nie_z_dnia_poprzedzajacego()
    return d.kurs_sredni, UOR_30_2_2


def _opis_rodzaju(rodzaj: str) -> str:
    if rodzaj == _ZASTOSOWANY:
        return "Liczy się po kursie zastosowanym w transakcji."
    return "Liczy się po średnim kursie NBP z dnia poprzedzającego operację."


def sprawdz_wycene_walutowej(r: Rachunek, d: DaneWyceny) -> Obliczenie:
    # Kurs musi być z dnia bilansowego albo wcześniejszy, bo wycena nie może korzystać z późniejszych danych.
    aktualny = r.porownaj_dni(
        "kurs_na_dzien",
        "Kurs z dnia bilansowego albo wcześniejszy",
        d.data_kursu,
        Relacja.NIE_WIEKSZE,
        r.dzien,
        (UOR_30_1_1,),
    )
    if not aktualny:
        raise Odmowa(
            kod="ksiegi.kurs_po_dniu_wyceny",
            komunikat="Kurs jest z dnia po dniu bilansowym.",
            co_dalej="Pobierz kurs na dzień bilansowy.",
            pole="data_kursu",
            przepisy=(UOR_30_1_1,),
        )
    kwota = r.dana("kwota_waluty", "Kwota w walucie", d.kwota_waluty, Jednostka.WALUTA)
    kurs = r.dana("kurs", "Średni kurs NBP na dzień bilansowy", d.kurs_sredni, Jednostka.ZL_ZA_WALUTE)
    surowa = r.przelicz("bilansowa_surowa", "Wartość bilansowa przed zaokrągleniem", kwota, kurs, (UOR_30_1_1,))
    bilansowa = r.zaokraglij(
        "wartosc_bilansowa", "Wartość bilansowa", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UOR_30_1_1,)
    )
    ksiegowa = r.dana("wartosc_ksiegowa", "Wartość księgowa", d.wartosc_ksiegowa, Jednostka.ZL)
    zero = r.dana("zero", "Zero", Decimal("0"), Jednostka.ZL)
    # Skutek jest dodatni, gdy wycena zwiększa wartość aktywów albo zmniejsza zobowiązanie, więc zawsze oznacza zysk.
    match d.strona:
        case StronaBilansu.AKTYWO:
            skutek = r.roznica("skutek", "Skutek wyceny", bilansowa, ksiegowa, przepisy=(UOR_30_4,))
        case StronaBilansu.PASYWO:
            skutek = r.roznica("skutek", "Skutek wyceny", ksiegowa, bilansowa, przepisy=(UOR_30_4,))
        case _:
            assert_never(d.strona)
    r.porownaj("zysk", "Wycena daje zysk", skutek, Relacja.WIEKSZE, zero, (UOR_30_4,))
    przychod = r.wieksza("przychod_finansowy", "Przychód finansowy z wyceny", skutek, zero, przepisy=(UOR_30_4,))
    strata = r.roznica("strata", "Strata z wyceny", zero, skutek, przepisy=(UOR_30_4,))
    koszt = r.wieksza("koszt_finansowy", "Koszt finansowy z wyceny", strata, zero, przepisy=(UOR_30_4,))
    return r.wynik(bilansowa, przychod, koszt)


def _nie_z_dnia_poprzedzajacego() -> Odmowa:
    return Odmowa(
        kod="ksiegi.kurs_nie_z_dnia_poprzedzajacego",
        komunikat="Kurs nie pochodzi sprzed dnia operacji.",
        co_dalej="Pobierz kurs z ostatniego dnia roboczego przed operacją.",
        pole="kurs_sredni",
        przepisy=(UOR_30_2_2,),
    )


WYBOR_KURS_OPERACJI = Wybor[DaneKursuOperacji](
    klucz="ksiegi.kurs_operacji",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=sprawdz_kurs_operacji, okno=Okno(OD, None)),
        brak_ksiag(OD),
    ),
)

WYBOR_WYCENY = Wybor[DaneWyceny](
    klucz="ksiegi.wycena_walutowa",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=sprawdz_wycene_walutowej, okno=Okno(OD, None)),
        brak_ksiag(OD),
    ),
)

WYBORY: tuple[Wybor[DaneKursuOperacji] | Wybor[DaneWyceny], ...] = (WYBOR_KURS_OPERACJI, WYBOR_WYCENY)
