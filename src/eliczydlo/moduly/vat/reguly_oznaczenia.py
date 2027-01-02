"""Oznaczenia wpisu VAT: znacznik faktury, typ dokumentu, import, metoda kasowa, GTU i powiązanie.

Do 31.01.2026 znacznika KSeF jeszcze nie ma, więc reguła liczy bez niego.
Od 1.02.2026 dochodzi znacznik i reguła ma dwa okna.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.vat.dane_oznaczenia import (
    BFK,
    BRAK,
    DI,
    FP,
    NUMER_KSEF,
    OFF,
    RO,
    VAT_RR,
    WEW,
    DaneOznaczen,
    Dowod,
    Strona,
)
from eliczydlo.moduly.vat.podstawy import (
    JPK_10_3,
    JPK_10_4B,
    JPK_10_4_3,
    JPK_10_5,
    JPK_11_2_1,
    JPK_11_8,
    VAT_109_3,
)
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

OD = date(2025, 1, 1)
# Od 1.02.2026 faktura ma w ewidencji numer KSeF albo oznaczenie, więc przed tą datą znacznika nie ma.
OD_KSEF = date(2026, 2, 1)

KODY_ODMOW: tuple[str, ...] = (
    "vat.brak_znacznika_ksef",
    "vat.powiazanie_nieznane",
    "vat.oznaczenie_nieznane",
)

# Zwolniony nie ma oznaczeń wpisu, bo ewidencja VAT dotyczy tylko czynnego podatnika.
BRAK_ZWOLNIONY = Brak(
    gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
    stan=Stan.NIE_DOTYCZY,
    kod="vat.tylko_czynny",
    komunikat="Ta czynność dotyczy tylko czynnego podatnika VAT.",
    co_dalej="Sprawdź status VAT firmy na ten dzień.",
    okno=Okno(OD, None),
    przepisy=(VAT_109_3,),
)

# Dla raportu kasy i dowodu wewnętrznego § 10 ust. 3a wyłącza GTU, więc tylko faktury je niosą.
_DOWODY_Z_GTU = (Dowod.FAKTURA, Dowod.FAKTURA_DO_PARAGONU)


def _podstawy(strona: Strona, sprzedaz: Podstawa, zakup: Podstawa) -> tuple[Podstawa, ...]:
    return (sprzedaz,) if strona is Strona.SPRZEDAZ else (zakup,)


def _znacznik_faktury(d: DaneOznaczen) -> str:
    if d.nr_ksef is not None:
        return NUMER_KSEF
    if d.offline:
        return OFF
    # Oznaczenie offline_inny dotyczy faktur wystawianych przez firmę, więc przy zakupie nie daje DI.
    if d.offline_inny and d.strona is Strona.SPRZEDAZ:
        return DI
    if d.poza_ksef or d.faktura_z_kasy:
        return BFK
    raise Odmowa(
        kod="vat.brak_znacznika_ksef",
        komunikat="Faktura nie ma numeru KSeF ani oznaczenia OFF, BFK lub DI.",
        co_dalej="Podaj numer KSeF albo zaznacz, jak wystawiono fakturę.",
        pole="nr_ksef",
    )


def _ustal_znacznik(r: Rachunek, d: DaneOznaczen) -> None:
    match d.dowod:
        case Dowod.FAKTURA | Dowod.FAKTURA_DO_PARAGONU:
            znacznik = _znacznik_faktury(d)
        case Dowod.ZBIORCZY_KASA | Dowod.WEWNETRZNY | Dowod.INNY | Dowod.IMPORT:
            znacznik = DI
        case Dowod.FAKTURA_RR:
            znacznik = NUMER_KSEF if d.nr_ksef is not None else DI
        case _:
            assert_never(d.dowod)
    r.ustal(
        "znacznik", "Znacznik faktury", znacznik,
        "Jeden znacznik: numer KSeF, OFF, BFK albo DI.",
        _podstawy(d.strona, JPK_10_5, JPK_11_8),
    )


def _typ_dokumentu(r: Rachunek, d: DaneOznaczen) -> str:
    if d.strona is Strona.ZAKUP:
        if d.dowod is Dowod.FAKTURA_RR:
            return VAT_RR
        if d.dowod is Dowod.WEWNETRZNY:
            return WEW
        return BRAK
    match d.dowod:
        case Dowod.ZBIORCZY_KASA:
            return RO
        case Dowod.WEWNETRZNY:
            return WEW
        case Dowod.FAKTURA_DO_PARAGONU:
            return FP
        # Faktura z kasy jest fakturą do paragonu tylko w oknie przepisu, więc to okno sprawdza się dopiero tutaj.
        case Dowod.FAKTURA if d.faktura_z_kasy and r.obowiazuje("vat.fp_z_kasy"):
            return FP
        case _:
            return BRAK


def _ustal_typ(r: Rachunek, d: DaneOznaczen) -> None:
    r.ustal(
        "typ", "Typ dokumentu", _typ_dokumentu(r, d),
        "Typ dokumentu z rodzaju dowodu i z kasy.",
        _podstawy(d.strona, JPK_10_5, JPK_11_8),
    )


def _ustal_imp_mk(r: Rachunek, d: DaneOznaczen) -> None:
    zakup = d.strona is Strona.ZAKUP
    r.ustal(
        "imp", "Import towarów", zakup and d.dowod is Dowod.IMPORT,
        "Zakup z importu towarów.", (JPK_11_2_1,),
    )
    r.ustal(
        "mk", "Metoda kasowa sprzedawcy", zakup and d.metoda_kasowa_sprzedawcy,
        "Sprzedawca rozlicza VAT metodą kasową.", (JPK_11_8,),
    )


def _ustal_gtu(r: Rachunek, d: DaneOznaczen) -> None:
    if d.strona is not Strona.SPRZEDAZ or d.dowod not in _DOWODY_Z_GTU or d.grupa_gtu is None:
        return
    kody = tuple(kod.strip() for kod in d.grupa_gtu.split(","))
    znane = {wiersz.kod for wiersz in r.tabela("vat.gtu").wiersze}
    for kod in kody:
        if kod not in znane:
            raise Odmowa(
                kod="vat.oznaczenie_nieznane",
                komunikat=f"Oznaczenie {kod} nie obowiązuje na dzień {r.dzien:%d.%m.%Y}.",
                co_dalej="Usuń je albo wybierz inne.",
                pole="grupa_gtu",
            )
    r.ustal(
        "gtu", "Grupa towarów", ",".join(kody),
        "Kody GTU z tabeli vat.gtu, po przecinku.", (JPK_10_3,),
    )


def _ustal_tp(r: Rachunek, d: DaneOznaczen) -> None:
    tp = False
    # Raport kasy nie wchodzi do powiązań (§ 10 ust. 4a), więc tam nie pyta się o nie.
    if d.strona is Strona.SPRZEDAZ and d.dowod is not Dowod.ZBIORCZY_KASA:
        if d.powiazanie is None:
            raise Odmowa(
                kod="vat.powiazanie_nieznane",
                komunikat="Nie wiadomo, czy nabywca jest powiązany z firmą.",
                co_dalej="Zaznacz tak albo nie.",
                pole="powiazanie",
            )
        tp = d.powiazanie and not d.tylko_skarb_panstwa
    r.ustal(
        "tp", "Powiązanie z nabywcą", tp,
        "Powiązanie, z wyłączeniem powiązania tylko przez Skarb Państwa.", (JPK_10_4_3, JPK_10_4B),
    )


def oznaczenia_przed_ksef(r: Rachunek, d: DaneOznaczen) -> Obliczenie:
    # Bez znacznika, bo przed 1.02.2026 ewidencja go nie ma.
    _ustal_typ(r, d)
    _ustal_imp_mk(r, d)
    _ustal_gtu(r, d)
    _ustal_tp(r, d)
    return r.wynik()


def oznaczenia(r: Rachunek, d: DaneOznaczen) -> Obliczenie:
    _ustal_znacznik(r, d)
    _ustal_typ(r, d)
    _ustal_imp_mk(r, d)
    _ustal_gtu(r, d)
    _ustal_tp(r, d)
    return r.wynik()


WYBOR_OZNACZENIA: Wybor[DaneOznaczen] = Wybor(
    klucz="vat.oznaczenia",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=oznaczenia_przed_ksef, okno=Okno(OD, date(2026, 1, 31))),
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=oznaczenia, okno=Okno(OD_KSEF, None)),
        BRAK_ZWOLNIONY,
    ),
)

WYBORY: tuple[Wybor[DaneOznaczen], ...] = (WYBOR_OZNACZENIA,)
