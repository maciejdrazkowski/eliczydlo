"""Reguła numeru REGON: długość, znaki i zgodność jednostki lokalnej z numerem firmy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.rdzen.dane_regon import DaneNumeruRegon, RodzajRegon
from eliczydlo.moduly.rdzen.podstawy_regon import REGON_12_3, REGON_12_8
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Przepisy o numerze REGON obowiązują od utworzenia rejestru.
OD = date(2015, 12, 1)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.regon_znaki",
    "rdzen.regon_dlugosc",
    "rdzen.regon_inny_podmiot",
)


def numer_regon(r: Rachunek, d: DaneNumeruRegon) -> Obliczenie:
    if not d.numer.isascii() or not d.numer.isdigit():
        raise Odmowa(
            "rdzen.regon_znaki",
            "Numer REGON składa się z samych cyfr.",
            "Usuń inne znaki.",
            pole="numer",
            przepisy=(REGON_12_3,) if d.rodzaj is RodzajRegon.PODMIOT else (REGON_12_8,),
        )
    dlugosc = r.dana("dlugosc", "Liczba cyfr", Decimal(len(d.numer)), Jednostka.SZTUKI)
    match d.rodzaj:
        case RodzajRegon.PODMIOT:
            wymagana = r.przepis("rdzen.regon_cyfry_podmiotu")
            przepisy = (REGON_12_3,)
        case RodzajRegon.JEDNOSTKA_LOKALNA:
            wymagana = r.przepis("rdzen.regon_cyfry_jednostki")
            przepisy = (REGON_12_8,)
        case _ as nieznany:
            assert_never(nieznany)
    # Oba porównania liczy się zawsze, żeby ślad miał komplet ustaleń, także gdy pierwsze nie przejdzie.
    nie_mniej = r.porownaj(
        "nie_mniej", "Liczba cyfr nie mniejsza niż wymagana", dlugosc, Relacja.NIE_MNIEJSZE, wymagana, przepisy
    )
    nie_wiecej = r.porownaj(
        "nie_wiecej", "Liczba cyfr nie większa niż wymagana", dlugosc, Relacja.NIE_WIEKSZE, wymagana, przepisy
    )
    if not (nie_mniej and nie_wiecej):
        raise Odmowa(
            "rdzen.regon_dlugosc",
            f"Numer REGON ma {len(d.numer)} cyfr.",
            "Sprawdź numer w wyszukiwarce REGON.",
            pole="numer",
            przepisy=przepisy,
        )
    # Numer jednostki lokalnej zaczyna się od numeru podmiotu, który ją prowadzi.
    if d.rodzaj is RodzajRegon.JEDNOSTKA_LOKALNA and d.regon_podmiotu is not None:
        if d.numer[:9] != d.regon_podmiotu:
            raise Odmowa(
                "rdzen.regon_inny_podmiot",
                "Numer jednostki lokalnej zaczyna się od numeru firmy.",
                "Sprawdź, czy to jednostka tej firmy.",
                pole="numer",
                przepisy=(REGON_12_8,),
            )
    # Przepisy nie podają wzoru cyfry kontrolnej, więc program jej nie liczy i mówi to w wyniku.
    r.ustal(
        "cyfra_kontrolna",
        "Cyfra kontrolna",
        "nie sprawdzono",
        "Przeczytane przepisy nie podają wzoru cyfry kontrolnej, więc program jej nie liczy.",
        (),
    )
    return r.wynik()


NUMER_REGON = Wybor(
    klucz="rdzen.numer_regon",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=numer_regon, okno=Okno(OD, None)),),
)

WYBORY: tuple[Wybor[DaneNumeruRegon], ...] = (NUMER_REGON,)
