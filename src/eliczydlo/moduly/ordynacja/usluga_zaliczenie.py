"""Usługa zaliczenia wpłaty, stanu długu i formy zapłaty. Niczego nie zapisuje."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_odsetki import OkresBezOdsetek, RodzajStawki
from eliczydlo.moduly.ordynacja.dane_zaliczenie import (
    DaneFormyZaplaty,
    DaneZaliczenia,
    Dlug,
    PodatekWplaty,
    StanDlugu,
    WplataNaDlug,
    WynikZaliczenia,
    ZaliczonyDlug,
)
from eliczydlo.moduly.ordynacja.reguly_zaliczenie import FORMA_ZAPLATY, ZALICZENIE_WPLATY
from eliczydlo.moduly.ordynacja.usluga_odsetki import odsetki_za_zwloke
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = ("ordynacja.okres_bez_odsetek_poza",)

# Dług w `stan_dlugu` nie ma podatku, bo jest jeden i nie ma wskazania, więc kolejność go nie rusza.
_ID_DLUGU_STANU = "zaleglosc"


def zalicz_wplate(k: Kontekst, d: DaneZaliczenia) -> WynikZaliczenia:
    obliczenie = policz_regule(
        ZALICZENIE_WPLATY, d, cechy=k.firma.na_dzien(d.dzien), na_dzien=d.dzien, przepisy=k.przepisy
    )
    return WynikZaliczenia(
        obliczenie=obliczenie,
        dlugi=tuple(
            ZaliczonyDlug(
                id=dlug.id,
                na_naleznosc=obliczenie.kwota(f"na_naleznosc@{dlug.id}").wartosc,
                na_odsetki=obliczenie.kwota(f"na_odsetki@{dlug.id}").wartosc,
            )
            for dlug in d.dlugi
        ),
        na_koszty=obliczenie.kwota("na_koszty").wartosc,
        nadwyzka=obliczenie.kwota("nadwyzka").wartosc,
    )


def stan_dlugu(
    k: Kontekst,
    kwota: Decimal,
    termin: date,
    wplaty: tuple[WplataNaDlug, ...],
    na: date,
    rodzaj: RodzajStawki = RodzajStawki.PODSTAWOWA,
    bez_odsetek: tuple[OkresBezOdsetek, ...] = (),
) -> StanDlugu:
    """Stan długu na dzień `na`. Wpłaty idą po kolei, a odsetki liczy się od dnia po terminie do dnia wpłaty."""
    poczatek = dzien_po(termin)
    _sprawdz_bez_odsetek(bez_odsetek, poczatek, na)
    dlug = kwota
    surowe = Decimal(0)
    odsetki_wczesniej = Decimal(0)
    naliczone = Decimal(0)
    obliczenia: list[Obliczenie] = []
    for dzien, suma in _sumy_dni(wplaty, na):
        odsetki_do_zaplaty = Decimal(0)
        if dzien > termin:
            odcinek = odsetki_za_zwloke(
                k,
                dlug,
                poczatek,
                dzien,
                rodzaj,
                _bez_odcinka(bez_odsetek, poczatek, dzien),
                surowe,
                odsetki_wczesniej,
            )
            obliczenia.append(odcinek)
            surowe = odcinek.kwota("odsetki_surowe").wartosc
            naliczone = odcinek.kwota("odsetki_naliczone").wartosc
            odsetki_do_zaplaty = odcinek.kwota("odsetki").wartosc
            poczatek = dzien_po(dzien)
        zaliczenie = zalicz_wplate(
            k,
            DaneZaliczenia(
                wplata=suma,
                dzien=dzien,
                wskazany_podatek=None,
                koszty_upomnienia=Decimal(0),
                dlugi=(
                    Dlug(
                        id=_ID_DLUGU_STANU,
                        # Podatek nie wpływa na wynik bez wskazania, więc bierze się wartość neutralną.
                        podatek=PodatekWplaty.INNY,
                        termin=termin,
                        kwota=dlug,
                        odsetki=odsetki_do_zaplaty,
                    ),
                ),
            ),
        )
        obliczenia.append(zaliczenie.obliczenie)
        zaliczony = zaliczenie.dlugi[0]
        dlug -= zaliczony.na_naleznosc
        odsetki_wczesniej += zaliczony.na_odsetki

    if dlug == 0:
        odsetki = Decimal(0)
    elif poczatek <= na:
        odcinek = odsetki_za_zwloke(
            k,
            dlug,
            poczatek,
            na,
            rodzaj,
            _bez_odcinka(bez_odsetek, poczatek, na),
            surowe,
            odsetki_wczesniej,
        )
        obliczenia.append(odcinek)
        odsetki = odcinek.kwota("odsetki").wartosc
    else:
        # Ostatnia wpłata wypadła na dzień `na`, więc naliczone odsetki są już w ostatnim odcinku.
        odsetki = max(Decimal(0), naliczone - odsetki_wczesniej)
    return StanDlugu(
        pozostalo=dlug,
        odsetki=odsetki,
        zaplacono_odsetek=odsetki_wczesniej,
        obliczenia=tuple(obliczenia),
    )


def forma_zaplaty(k: Kontekst, d: DaneFormyZaplaty, dzien: date) -> Obliczenie:
    return policz_regule(FORMA_ZAPLATY, d, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _sumy_dni(wplaty: tuple[WplataNaDlug, ...], na: date) -> tuple[tuple[date, Decimal], ...]:
    # Wpłaty po `na` nie są jeszcze w stanie na ten dzień. Dzień z sumą zero to jak bez wpłaty, więc go pomijamy.
    sumy: dict[date, Decimal] = {}
    for wplata in wplaty:
        if wplata.dzien <= na:
            sumy[wplata.dzien] = sumy.get(wplata.dzien, Decimal(0)) + wplata.kwota
    return tuple((dzien, suma) for dzien, suma in sorted(sumy.items()) if suma != 0)


def _sprawdz_bez_odsetek(bez_odsetek: tuple[OkresBezOdsetek, ...], od: date, do: date) -> None:
    for numer, bez in enumerate(bez_odsetek):
        if bez.okres.od < od or bez.okres.do > do:
            raise Odmowa(
                "ordynacja.okres_bez_odsetek_poza",
                "Ten okres nie mieści się w czasie zwłoki.",
                "Popraw daty okresu.",
                pole=f"bez_odsetek.{numer}.okres",
            )


def _bez_odcinka(bez_odsetek: tuple[OkresBezOdsetek, ...], od: date, do: date) -> tuple[OkresBezOdsetek, ...]:
    # Odsetki liczy się tylko w odcinku, więc do odcinka idzie część wspólna okresu z odcinkiem.
    czesci: list[OkresBezOdsetek] = []
    for bez in bez_odsetek:
        poczatek = max(bez.okres.od, od)
        koniec = min(bez.okres.do, do)
        if poczatek <= koniec:
            czesci.append(OkresBezOdsetek(Okres(poczatek, koniec), bez.powod))
    return tuple(czesci)
