"""Pozycja informacji VAT-UE: czy dostawa, nabycie albo usługa trafia do informacji i z jaką wartością (art. 100 ustawy o VAT).

Termin liczy usługa stanu, bo jest związany z okresem informacji, a nie z pozycją kontrahenta.
"""

from __future__ import annotations

from typing import assert_never

from eliczydlo.moduly.vat.dane_stan_ue import DanePozycjiUe, GrupaUe
from eliczydlo.moduly.vat.podstawy import (
    ART_100_1,
    ART_100_1_PKT_1,
    ART_100_1_PKT_2,
    ART_100_1_PKT_4,
    ART_100_8_PKT_2,
    ART_100_9,
    ART_100_10,
    OD_D1,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "vat.ue_brak_rejestracji",
    "vat.numer_ue_niesprawdzony",
    "vat.ue_zly_numer",
)


def _brak_rejestracji() -> Odmowa:
    return Odmowa(
        kod="vat.ue_brak_rejestracji",
        komunikat="Firma nie jest zarejestrowana do VAT UE.",
        co_dalej="Złóż VAT-R i zapisz datę z potwierdzenia rejestracji.",
        pole="zarejestrowany_ue",
        przepisy=(ART_100_1,),
    )


def _numer_niesprawdzony() -> Odmowa:
    # Brak wyniku sprawdzenia nie jest nieważnym numerem, więc kontrahent dostaje osobny komunikat.
    return Odmowa(
        kod="vat.numer_ue_niesprawdzony",
        komunikat="Nie sprawdzono, czy kontrahent ma ważny numer VAT UE.",
        co_dalej="Sprawdź numer w VIES i zapisz wynik przy kontrahencie.",
        pole="numer_wazny",
        przepisy=(ART_100_8_PKT_2,),
    )


def _zly_numer() -> Odmowa:
    return Odmowa(
        kod="vat.ue_zly_numer",
        komunikat="Kontrahent nie ma ważnego numeru VAT UE.",
        co_dalej="Sprawdź numer w VIES i popraw kontrahenta.",
        pole="numer_wazny",
        przepisy=(ART_100_8_PKT_2,),
    )


def _wykazac(d: DanePozycjiUe) -> tuple[bool, str, tuple[Podstawa, ...]]:
    match d.grupa:
        case GrupaUe.WDT:
            if d.do_vat_ue:
                return True, "Dostawa ze stawką 0 % trafia do informacji.", (ART_100_1_PKT_1,)
            return False, "Dostawa bez stawki 0 % nie trafia do informacji.", (ART_100_1_PKT_1,)
        case GrupaUe.WNT:
            return True, "Nabycie wewnątrzwspólnotowe trafia do informacji zawsze.", (ART_100_1_PKT_2,)
        case GrupaUe.USLUGA:
            if d.zwolniona_lub_zero or not d.rozlicza_nabywca:
                return (
                    False,
                    "Usługa nie trafia do informacji: nabywca jej nie rozlicza albo jest zwolniony lub ma stawkę 0 %.",
                    (ART_100_1_PKT_4, ART_100_10),
                )
            return True, "Usługa rozliczona przez nabywcę trafia do informacji.", (ART_100_1_PKT_4, ART_100_10)
        case GrupaUe.CALL_OFF:
            raise ValueError("Grupa call-off nie należy do reguły pozycji VAT-UE.")
        case _:
            assert_never(d.grupa)


def _trojstronna(r: Rachunek, d: DanePozycjiUe) -> None:
    # Tak koduje to wzór informacji: 1 znaczy zwykłą pozycję, 2 pozycję transakcji trójstronnej.
    znacznik, opis = ("2", "Pozycja dotyczy transakcji trójstronnej.") if d.trojstronna else ("1", "Pozycja nie dotyczy transakcji trójstronnej.")
    r.ustal("trojstronna", "Oznaczenie transakcji trójstronnej", znacznik, opis, (ART_100_9,))


def _wartosc(r: Rachunek, d: DanePozycjiUe) -> Kwota:
    kwoty = tuple(
        r.dana(f"wpis_{numer}", f"Wpis okresu {numer + 1}", kwota, Jednostka.ZL)
        for numer, kwota in enumerate(d.kwoty)
    )
    suma = r.suma("suma", "Suma wpisów okresu dla kontrahenta", *kwoty)
    # Przepis o zaokrągleniu wartości w VAT-UE milczy, więc zaokrąglenie nie ma podstawy.
    # Wzór przyjmuje liczbę całkowitą, dlatego zaokrąglamy raz, po zsumowaniu.
    return r.zaokraglij("wartosc", "Wartość w VAT-UE", suma, Zaokraglenie.ZLOTY_OD_50_GR, ())


def ue_pozycja(r: Rachunek, d: DanePozycjiUe) -> Obliczenie:
    if not d.zarejestrowany_ue:
        raise _brak_rejestracji()
    if d.numer_wazny is None:
        raise _numer_niesprawdzony()
    if not d.numer_wazny:
        raise _zly_numer()
    wykazac, opis, podstawy = _wykazac(d)
    r.ustal("wykazac", "Wykazuje się w VAT-UE", wykazac, opis, podstawy)
    if not wykazac:
        return r.wynik()
    if d.grupa is not GrupaUe.USLUGA:
        _trojstronna(r, d)
    return r.wynik(_wartosc(r, d))


WYBOR_UE_POZYCJA = Wybor(
    klucz="vat.ue_pozycja",
    od=OD_D1,
    wiersze=(Wiersz(gdy=Gdy(), regula=ue_pozycja, okno=Okno(OD_D1, None)),),
)

WYBORY: tuple[Wybor[DanePozycjiUe], ...] = (WYBOR_UE_POZYCJA,)
