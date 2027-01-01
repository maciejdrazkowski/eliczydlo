"""Usługa należności: odsetki ustawowe, odsetki stałe i koszty egzekucji. Niczego nie zapisuje."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_naleznosci import DaneEgzekucji, DaneOdsetekStalych, DaneOdsetekUstawowych
from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import OdcinekDlugu, WplataDluznika
from eliczydlo.moduly.ordynacja.reguly_naleznosci import KOSZTY_EGZEKUCJI, ODSETKI_STALE, ODSETKI_USTAWOWE
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.naleznosc_ujemna",
    "ordynacja.stopa_ujemna",
    "ordynacja.okres_odwrotny",
    "ordynacja.zaplata_przed_opoznieniem",
    "ordynacja.wplaty_ponad_dlug",
)


def odsetki_ustawowe(
    k: Kontekst, kwota: Decimal, od: date, do: date, wplaty: tuple[WplataDluznika, ...] = ()
) -> Obliczenie:
    # `od` to pierwszy dzień opóźnienia, a `do` ostatni dzień, oba włącznie.
    _sprawdz_kwote(kwota, "kwota")
    _sprawdz_okres(od, do)
    odcinki = _odcinki_z_wplat(kwota, od, do, wplaty)
    return policz_regule(
        ODSETKI_USTAWOWE, DaneOdsetekUstawowych(odcinki), cechy=k.firma.na_dzien(od), na_dzien=od, przepisy=k.przepisy
    )


def odsetki_stale(k: Kontekst, kwota: Decimal, stopa: Decimal, okres: Okres) -> Obliczenie:
    _sprawdz_kwote(kwota, "kwota")
    _sprawdz_stope(stopa)
    return policz_regule(
        ODSETKI_STALE,
        DaneOdsetekStalych(kwota, stopa, okres),
        cechy=k.firma.na_dzien(okres.od),
        na_dzien=okres.od,
        przepisy=k.przepisy,
    )


def koszty_egzekucji(k: Kontekst, p: DaneEgzekucji) -> Obliczenie:
    _sprawdz_kwote(p.naleznosc, "naleznosc")
    _sprawdz_kwote(p.odsetki, "odsetki")
    _sprawdz_kwote(p.upomnienie, "upomnienie")
    return policz_regule(
        KOSZTY_EGZEKUCJI, p, cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy
    )


def _sprawdz_kwote(kwota: Decimal, pole: str) -> None:
    if kwota < 0:
        raise Odmowa(
            "ordynacja.naleznosc_ujemna", "Kwota nie może być ujemna.", "Wpisz 0 albo więcej.", pole=pole
        )


def _sprawdz_stope(stopa: Decimal) -> None:
    if stopa < 0:
        raise Odmowa(
            "ordynacja.stopa_ujemna", "Stopa odsetek nie może być ujemna.", "Przepisz stopę z umowy.", pole="stopa"
        )


def _sprawdz_okres(od: date, do: date) -> None:
    if do < od:
        raise Odmowa("ordynacja.okres_odwrotny", "Koniec okresu jest przed początkiem.", "Popraw daty.", pole="do")


def _odcinki_z_wplat(
    kwota: Decimal, od: date, do: date, wplaty: tuple[WplataDluznika, ...]
) -> tuple[OdcinekDlugu, ...]:
    if sum((w.kwota for w in wplaty), Decimal(0)) > kwota:
        raise Odmowa(
            "ordynacja.wplaty_ponad_dlug", "Wpłaty przekraczają kwotę długu.", "Popraw kwoty wpłat.", pole="wplaty"
        )
    # Wpłaty sprzed pierwszego dnia opóźnienia zmniejszają pierwszy odcinek, bez własnego odcinka.
    przed = sum((w.kwota for w in wplaty if w.dzien < od), Decimal(0))
    if przed > 0 and przed == kwota:
        raise Odmowa(
            "ordynacja.zaplata_przed_opoznieniem",
            "Zapłata nie była spóźniona.",
            "Sprawdź termin i dzień zapłaty.",
            pole="wplaty",
        )
    dlug = kwota - przed
    odcinki: list[OdcinekDlugu] = []
    poczatek = od
    # Wpłaty po `do` nie wchodzą do odcinków, a z dnia wpłaty dług zmniejsza się dopiero od następnego dnia.
    for dzien in sorted({w.dzien for w in wplaty if od <= w.dzien <= do}):
        odcinki.append(OdcinekDlugu(Okres(poczatek, dzien), dlug))
        dlug -= sum((w.kwota for w in wplaty if w.dzien == dzien), Decimal(0))
        poczatek = dzien_po(dzien)
    if poczatek <= do:
        odcinki.append(OdcinekDlugu(Okres(poczatek, do), dlug))
    return tuple(odcinek for odcinek in odcinki if odcinek.kwota > 0)
