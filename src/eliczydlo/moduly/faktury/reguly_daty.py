"""Reguła dat faktury: data wystawienia z dnia przesłania albo z dnia na fakturze i data otrzymania przez nabywcę."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.faktury.dane import SposobWystawienia
from eliczydlo.moduly.faktury.dane_daty import DaneDatFaktury
from eliczydlo.moduly.faktury.podstawy import (
    VAT_106E_1_1,
    VAT_106NA_1,
    VAT_106NA_3,
    VAT_106NA_4,
    VAT_106NDA_10,
    VAT_106NDA_11_1,
    VAT_106NDA_11_2,
    VAT_106NDA_16,
    VAT_106NF_9,
    VAT_106NF_10,
    VAT_106NG,
    VAT_106NH_4,
    VAT_106NHA_1,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie

DATA_WYSTAWIENIA_NAZWA = "Data wystawienia"
OTRZYMANA_NAZWA = "Nabywca otrzymał fakturę"
DATA_OTRZYMANIA_NAZWA = "Data otrzymania"


def daty_faktury(r: Rachunek, d: DaneDatFaktury) -> Obliczenie:
    _data_wystawienia(r, d)
    _data_otrzymania(r, d)
    return r.wynik()


def _data_wystawienia(r: Rachunek, d: DaneDatFaktury) -> None:
    if d.sposob is SposobWystawienia.KSEF:
        _data_wystawienia_ksef(r, d)
        return
    r.ustal("data_wystawienia", DATA_WYSTAWIENIA_NAZWA, r.dzien, "Dzień na fakturze.", _podstawa_wystawienia(d.sposob))


def _data_wystawienia_ksef(r: Rachunek, d: DaneDatFaktury) -> None:
    if d.przeslano is None:
        raise Odmowa(
            "faktury.nie_przeslano",
            "Faktury jeszcze nie przesłano do KSeF, więc nie jest wystawiona.",
            "Wyślij fakturę do KSeF.",
            pole="przeslano",
            przepisy=(VAT_106NA_1,),
        )
    po_dacie = r.porownaj_dni(
        "przeslano_po_dacie",
        "Przesłano później niż data na fakturze",
        d.przeslano,
        Relacja.WIEKSZE,
        r.dzien,
        (VAT_106NA_1, VAT_106NDA_16),
    )
    # Faktura przesłana po dniu z faktury liczy się jak offline, więc datą jest dzień z faktury.
    if po_dacie:
        r.ustal("data_wystawienia", DATA_WYSTAWIENIA_NAZWA, r.dzien, "Dzień na fakturze.", (VAT_106NDA_16,))
    else:
        r.ustal("data_wystawienia", DATA_WYSTAWIENIA_NAZWA, d.przeslano, "Dzień przesłania do KSeF.", (VAT_106NA_1,))


def _podstawa_wystawienia(sposob: SposobWystawienia) -> tuple[Podstawa, ...]:
    match sposob:
        case SposobWystawienia.OFFLINE24:
            return (VAT_106NDA_10,)
        case SposobWystawienia.NIEDOSTEPNOSC:
            return (VAT_106NH_4,)
        case SposobWystawienia.AWARIA:
            return (VAT_106NF_9,)
        case SposobWystawienia.AWARIA_CALKOWITA:
            return (VAT_106NG,)
        case SposobWystawienia.POZA_KSEF:
            return (VAT_106E_1_1,)
        case SposobWystawienia.KSEF:
            raise ValueError("Sposób KSeF ma własną datę wystawienia.")
        case _:
            assert_never(sposob)


def _data_otrzymania(r: Rachunek, d: DaneDatFaktury) -> None:
    if d.sposob is SposobWystawienia.AWARIA_CALKOWITA:
        _ustal_otrzymanie(r, d.otrzymano_poza_ksef, (VAT_106NG,))
    elif d.sposob is SposobWystawienia.POZA_KSEF:
        _ustal_otrzymanie(r, d.otrzymano_poza_ksef, ())
    elif d.nabywca_ust4:
        # Nabywca z uzgodnionym innym sposobem udostępnienia: liczy się faktyczne otrzymanie, nie numer.
        _ustal_otrzymanie(r, d.otrzymano_poza_ksef, _podstawa_nabywcy_ust4(d.sposob))
    elif d.sposob is SposobWystawienia.AWARIA:
        _ustal_z_numerem(r, d, (VAT_106NF_10,))
    elif d.sposob is SposobWystawienia.OFFLINE24 and d.awaria_po_wystawieniu:
        _ustal_z_numerem(r, d, (VAT_106NHA_1, VAT_106NF_10))
    else:
        _ustal_otrzymanie(r, d.numer_nadano, _podstawa_numeru(d.sposob))


def _ustal_z_numerem(r: Rachunek, d: DaneDatFaktury, podstawy: tuple[Podstawa, ...]) -> None:
    odbior = d.otrzymano_poza_ksef
    numer = d.numer_nadano
    if odbior is None:
        _ustal_otrzymanie(r, numer, podstawy)
        return
    if numer is None:
        _ustal_otrzymanie(r, odbior, podstawy)
        return
    # Faktura z numerem KSeF jest otrzymana najpóźniej w dniu nadania numeru, więc późniejszy odbiór tego nie zmienia.
    po_numerze = r.porownaj_dni(
        "otrzymano_po_numerze", "Otrzymano później niż nadano numer", odbior, Relacja.WIEKSZE, numer, podstawy
    )
    _ustal_otrzymanie(r, numer if po_numerze else odbior, podstawy)


def _ustal_otrzymanie(r: Rachunek, data: date | None, podstawy: tuple[Podstawa, ...]) -> None:
    if data is None:
        # Brak daty nie znaczy, że nabywca dostał fakturę, więc program nie zgaduje.
        r.ustal("otrzymana", OTRZYMANA_NAZWA, False, "Brak daty otrzymania.", podstawy)
        return
    r.ustal("otrzymana", OTRZYMANA_NAZWA, True, "Nabywca otrzymał fakturę.", podstawy)
    r.ustal("data_otrzymania", DATA_OTRZYMANIA_NAZWA, data, "Dzień otrzymania faktury.", podstawy)


def _podstawa_nabywcy_ust4(sposob: SposobWystawienia) -> tuple[Podstawa, ...]:
    match sposob:
        case SposobWystawienia.KSEF:
            return (VAT_106NA_4,)
        case SposobWystawienia.OFFLINE24:
            return (VAT_106NDA_11_2,)
        case SposobWystawienia.NIEDOSTEPNOSC:
            return (VAT_106NH_4,)
        case SposobWystawienia.AWARIA:
            return (VAT_106NF_10,)
        case SposobWystawienia.AWARIA_CALKOWITA | SposobWystawienia.POZA_KSEF:
            raise ValueError("Ten sposób ma własną datę otrzymania, bez nabywcy z ust. 4.")
        case _:
            assert_never(sposob)


def _podstawa_numeru(sposob: SposobWystawienia) -> tuple[Podstawa, ...]:
    match sposob:
        case SposobWystawienia.KSEF:
            return (VAT_106NA_3,)
        case SposobWystawienia.OFFLINE24:
            return (VAT_106NDA_11_1,)
        case SposobWystawienia.NIEDOSTEPNOSC:
            return (VAT_106NH_4,)
        case SposobWystawienia.AWARIA | SposobWystawienia.AWARIA_CALKOWITA | SposobWystawienia.POZA_KSEF:
            raise ValueError("Ten sposób ma własną datę otrzymania, bez numeru KSeF.")
        case _:
            assert_never(sposob)
