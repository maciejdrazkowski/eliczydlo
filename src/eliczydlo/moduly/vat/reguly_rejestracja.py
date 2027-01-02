"""Reguły zgłoszenia VAT-R i zmiany danych w zgłoszeniu (art. 96 ust. 3, 3c, 5 i 12 ustawy o VAT, art. 113 ust. 4)."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.vat.dane import DaneVatR, DaneZmiany, ZdarzenieVatR
from eliczydlo.moduly.vat.podstawy import (
    OD,
    OD_2027,
    VAT_96_3,
    VAT_96_3C,
    VAT_96_5,
    VAT_96_12,
    VAT_113_4,
)
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KLUCZ_OBOWIAZEK = "obowiazek"
KLUCZ_RODZAJ = "rodzaj_zgloszenia"
NAZWA_OBOWIAZEK = "Trzeba złożyć zgłoszenie"
NAZWA_RODZAJ = "Co złożyć"

# Klucz terminu dla zdarzeń, które tworzą obowiązek VAT-R z terminem. Zdarzenia bez terminu tu nie wchodzą.
KLUCZE_TERMINOW_VAT_R: dict[ZdarzenieVatR, str] = {
    ZdarzenieVatR.PIERWSZA_SPRZEDAZ_OPODATKOWANA: "vat.vat_r_pierwsza_sprzedaz",
    ZdarzenieVatR.UTRATA_ZWOLNIENIA: "vat.vat_r_utrata_zwolnienia",
    ZdarzenieVatR.REZYGNACJA: "vat.rezygnacja_ze_zwolnienia",
    ZdarzenieVatR.REZYGNACJA_OD_PIERWSZEJ: "vat.rezygnacja_od_pierwszej_czynnosci",
}
KLUCZ_TERMINU_ZMIANY = "vat.vat_r_zmiana_danych"

KODY_ODMOW: tuple[str, ...] = ("vat.brak_odpowiedzi_o_zmianie", "vat.brak_odpowiedzi_o_urzedzie")


def vat_r(r: Rachunek, d: DaneVatR) -> Obliczenie:
    zdarzenie = d.zdarzenie
    match zdarzenie:
        case ZdarzenieVatR.DOBROWOLNIE_ZWOLNIONY:
            # Zwolniony może złożyć zgłoszenie, ale przepis nie nakazuje tego.
            r.ustal(
                KLUCZ_OBOWIAZEK, NAZWA_OBOWIAZEK, False,
                "Podmiot zwolniony może złożyć zgłoszenie rejestracyjne, nie musi.", (VAT_96_3,),
            )
            return r.wynik()
        case ZdarzenieVatR.ZAMIAR_SME:
            # Zgłoszenie przed powiadomieniem SME dotyczy tylko podmiotu, który nie jest jeszcze zarejestrowany.
            if d.zarejestrowany:
                r.ustal(
                    KLUCZ_OBOWIAZEK, NAZWA_OBOWIAZEK, False,
                    "Podmiot jest już zarejestrowany jako zwolniony, więc zgłoszenie nie jest potrzebne.", (VAT_96_3C,),
                )
                return r.wynik()
            r.ustal(
                KLUCZ_OBOWIAZEK, NAZWA_OBOWIAZEK, True,
                "Przed powiadomieniem o zwolnieniu SME trzeba złożyć zgłoszenie rejestracyjne.", (VAT_96_3C,),
            )
            r.ustal(
                KLUCZ_RODZAJ, NAZWA_RODZAJ, "zgłoszenie VAT-R przed powiadomieniem SME",
                "Termin nie jest określony przez przepis.", (VAT_96_3C,),
            )
            return r.wynik()
        case (
            ZdarzenieVatR.PIERWSZA_SPRZEDAZ_OPODATKOWANA
            | ZdarzenieVatR.UTRATA_ZWOLNIENIA
            | ZdarzenieVatR.REZYGNACJA
            | ZdarzenieVatR.REZYGNACJA_OD_PIERWSZEJ
        ):
            podstawy = (VAT_96_5, VAT_113_4) if zdarzenie in (
                ZdarzenieVatR.REZYGNACJA, ZdarzenieVatR.REZYGNACJA_OD_PIERWSZEJ,
            ) else (VAT_96_5,)
            r.ustal(
                KLUCZ_OBOWIAZEK, NAZWA_OBOWIAZEK, True,
                "Zdarzenie wymaga zgłoszenia VAT-R albo jego aktualizacji.", podstawy,
            )
            # Zarejestrowany składa aktualizację, a niezarejestrowany zgłoszenie rejestracyjne.
            rodzaj = "aktualizacja VAT-R" if d.zarejestrowany else "zgłoszenie VAT-R"
            r.ustal(KLUCZ_RODZAJ, NAZWA_RODZAJ, rodzaj, "Rodzaj zależy od tego, czy firma jest już zarejestrowana.", (VAT_96_5,))
            r.termin(KLUCZE_TERMINOW_VAT_R[zdarzenie], r.dzien)
            return r.wynik()
        case _:
            assert_never(zdarzenie)


def _zmiana(r: Rachunek, d: DaneZmiany, zmiana_urzedu_liczy_sie: bool) -> Obliczenie:
    if not d.zarejestrowany:
        # Przepis mówi o danych zawartych w zgłoszeniu rejestracyjnym, a niezarejestrowany takiego zgłoszenia nie ma.
        r.ustal(
            KLUCZ_OBOWIAZEK, NAZWA_OBOWIAZEK, False,
            "Niezarejestrowany podatnik nie ma zgłoszenia rejestracyjnego do zmiany.", (VAT_96_12,),
        )
        return r.wynik()
    if d.tylko_dane_z_nip is None:
        raise Odmowa(
            kod="vat.brak_odpowiedzi_o_zmianie",
            komunikat="Nie wiadomo, jakie dane się zmieniły.",
            co_dalej="Zaznacz, czy zmiana dotyczy tylko danych z NIP.",
            pole="tylko_dane_z_nip",
            przepisy=(VAT_96_12,),
        )
    if not d.tylko_dane_z_nip:
        obowiazek = True
    elif zmiana_urzedu_liczy_sie:
        # Zmiana urzędu właściwego obowiązuje nawet wtedy, gdy zmieniły się tylko dane z NIP.
        if d.zmiana_urzedu is None:
            raise Odmowa(
                kod="vat.brak_odpowiedzi_o_urzedzie",
                komunikat="Nie wiadomo, czy zmienia się urząd skarbowy.",
                co_dalej="Zaznacz, czy firma przechodzi do innego urzędu.",
                pole="zmiana_urzedu",
                przepisy=(VAT_96_12,),
            )
        obowiazek = d.zmiana_urzedu
    else:
        obowiazek = False
    r.ustal(
        KLUCZ_OBOWIAZEK, NAZWA_OBOWIAZEK, obowiazek,
        "Zmiana danych w zgłoszeniu wymaga zgłoszenia, gdy zmieniły się dane inne niż z NIP.", (VAT_96_12,),
    )
    if obowiazek:
        r.termin(KLUCZ_TERMINU_ZMIANY, r.dzien)
    return r.wynik()


def zmiana_danych_2026(r: Rachunek, d: DaneZmiany) -> Obliczenie:
    return _zmiana(r, d, zmiana_urzedu_liczy_sie=True)


def zmiana_danych(r: Rachunek, d: DaneZmiany) -> Obliczenie:
    # Od 1.01.2027 zdanie o zmianie urzędu zostaje skreślone, więc ta zmiana już nie wchodzi w obowiązek.
    return _zmiana(r, d, zmiana_urzedu_liczy_sie=False)


WYBOR_VAT_R: Wybor[DaneVatR] = Wybor(
    klucz="vat.vat_r",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)), regula=vat_r, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(vat=(StatusVat.CZYNNY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.juz_czynny",
            komunikat="Firma jest już czynnym podatnikiem VAT.",
            co_dalej="Zmianę danych zgłoś jako zmianę danych VAT-R.",
            okno=Okno(OD, None),
            przepisy=(VAT_96_3,),
        ),
    ),
)

WYBOR_ZMIANA_DANYCH: Wybor[DaneZmiany] = Wybor(
    klucz="vat.zmiana_danych",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(), regula=zmiana_danych_2026, okno=Okno(OD, date(2026, 12, 31))),
        Wiersz(gdy=Gdy(), regula=zmiana_danych, okno=Okno(OD_2027, None)),
    ),
)

WYBORY: tuple[Wybor[DaneVatR] | Wybor[DaneZmiany], ...] = (WYBOR_VAT_R, WYBOR_ZMIANA_DANYCH)
