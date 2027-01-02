"""Usługa odsetek handlowych i rekompensaty za transakcje między firmami. Niczego nie zapisuje."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_handlowe import (
    DaneOdsetekHandlowych,
    DaneRekompensaty,
    DlugHandlowy,
    PoliczDlugHandlowy,
)
from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import OdcinekDlugu
from eliczydlo.moduly.ordynacja.reguly_handlowe import (
    KLUCZ_TERMINU_KURSU,
    KODY_ODMOW as KODY_ODMOW_ODSETEK,
    ODSETKI_HANDLOWE,
    REKOMPENSATA_HANDLOWA,
)
from eliczydlo.moduly.rdzen.usluga_kurs import kurs_nbp_dnia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po

KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_ODSETEK,
    "ordynacja.zaplata_przed_opoznieniem",
    "ordynacja.wplaty_ponad_dlug",
)


def dlug_handlowy(k: Kontekst, p: PoliczDlugHandlowy) -> DlugHandlowy:
    """Odsetki handlowe od dnia wymagalności do dnia zapłaty, potem rekompensata w euro z kursem NBP."""
    przed = sum((w.kwota for w in p.wplaty if w.dzien < p.wymagalne_od), Decimal(0))
    # Wpłaty sprzed opóźnienia, które pokryły cały dług, oznaczają, że zapłata nie była spóźniona.
    if p.zaplacono < p.wymagalne_od or przed == p.swiadczenie:
        raise Odmowa(
            "ordynacja.zaplata_przed_opoznieniem",
            "Zapłata nie była spóźniona.",
            "Sprawdź termin i dzień zapłaty.",
            pole="zaplacono",
        )
    policzone = sum((w.kwota for w in p.wplaty if w.dzien <= p.zaplacono), Decimal(0))
    if policzone > p.swiadczenie:
        raise Odmowa(
            "ordynacja.wplaty_ponad_dlug", "Wpłaty przekraczają kwotę długu.", "Popraw kwoty wpłat.", pole="wplaty"
        )

    cechy = k.firma.na_dzien(p.wymagalne_od)
    odsetki = policz(
        ODSETKI_HANDLOWE,
        DaneOdsetekHandlowych(
            dluznik=p.dluznik,
            odcinki=_odcinki(p, przed),
            spelniono_swiadczenie=p.spelniono_swiadczenie,
            obie_strony_objete=p.obie_strony_objete,
            upadlosc_lub_restrukturyzacja=p.upadlosc_lub_restrukturyzacja,
            wyzsza_stopa_umowna=p.wyzsza_stopa_umowna,
        ),
        cechy=cechy,
        na_dzien=p.wymagalne_od,
        przepisy=k.przepisy,
    )
    # Rekompensata przysługuje od nabycia prawa do odsetek, więc liczy się dopiero po udanych odsetkach.
    dzien_kursu = k.przepisy.termin(KLUCZ_TERMINU_KURSU, p.wymagalne_od).dzien
    kurs = kurs_nbp_dnia(k, "EUR", dzien_kursu)
    rekompensata = policz(
        REKOMPENSATA_HANDLOWA,
        DaneRekompensaty(swiadczenie=p.swiadczenie, wymagalne_od=p.wymagalne_od, kurs_euro=kurs.kurs),
        cechy=cechy,
        na_dzien=p.wymagalne_od,
        przepisy=k.przepisy,
    )
    return DlugHandlowy(odsetki=odsetki, rekompensata=rekompensata, dzien_kursu=dzien_kursu)


def _odcinki(p: PoliczDlugHandlowy, przed: Decimal) -> tuple[OdcinekDlugu, ...]:
    # Wpłaty sprzed pierwszego dnia opóźnienia zmniejszają pierwszy odcinek i nie tworzą własnego.
    dlug = p.swiadczenie - przed
    odcinki: list[OdcinekDlugu] = []
    poczatek = p.wymagalne_od
    # Dzień wpłaty należy jeszcze do odcinka sprzed wpłaty, więc dług zmniejsza się dopiero od następnego dnia.
    for dzien in sorted({w.dzien for w in p.wplaty if p.wymagalne_od <= w.dzien <= p.zaplacono}):
        odcinki.append(OdcinekDlugu(Okres(poczatek, dzien), dlug))
        dlug -= sum((w.kwota for w in p.wplaty if w.dzien == dzien), Decimal(0))
        poczatek = dzien_po(dzien)
    if poczatek <= p.zaplacono:
        odcinki.append(OdcinekDlugu(Okres(poczatek, p.zaplacono), dlug))
    # Odcinek bez długu nie ma odsetek, więc się go pomija.
    return tuple(odcinek for odcinek in odcinki if odcinek.kwota > 0)
