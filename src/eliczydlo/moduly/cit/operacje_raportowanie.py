"""Operacje informacji o grupie podmiotów (CbCR) i schematu podatkowego (MDR): odczyt obowiązku i terminu, bez zapisu.

Żadnych reguł i SQL: operacje wołają usługę i pokazują jej wynik.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_raportowanie as usluga
from eliczydlo.moduly.cit.dane_raportowanie import (
    DaneCbcr,
    DaneMdr,
    InformacjaPromotora,
    RolaMdr,
    WalutaSprawozdania,
)
from eliczydlo.moduly.cit.reguly_raportowanie import KLUCZ_OBOWIAZKU, KLUCZ_TERMINU_CBCR, KLUCZ_TERMINU_MDR
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_WALUTY = (
    (WalutaSprawozdania.ZLOTY, "Złotówki"),
    (WalutaSprawozdania.INNA, "Inna waluta"),
)
_NAZWY_ROLI = (
    (RolaMdr.PROMOTOR, "Promotor"),
    (RolaMdr.KORZYSTAJACY, "Korzystający"),
)
_NAZWY_INFORMACJI = (
    (InformacjaPromotora.BRAK, "Brak informacji"),
    (InformacjaPromotora.NSP_ALBO_DOWOD_ZGLOSZENIA, "Numer schematu albo dowód zgłoszenia"),
    (InformacjaPromotora.O_OBOWIAZKU, "Poinformowano o obowiązku"),
)


def _data(dzien: date) -> str:
    return f"{dzien:%d.%m.%Y}"


def _zdanie_cbcr(w: Obliczenie) -> str:
    if w.ustalenie(KLUCZ_OBOWIAZKU).wartosc is not True:
        return "Informacji o grupie podmiotów nie ma."
    termin = w.termin(KLUCZ_TERMINU_CBCR)
    if termin is None:
        raise ValueError("Obowiązek informacji o grupie bez terminu to błąd programu.")
    return f"Informacja o grupie podmiotów jest obowiązkowa. Termin: {_data(termin.dzien)}."


def _zdanie_mdr(w: Obliczenie) -> str:
    if w.ustalenie(KLUCZ_OBOWIAZKU).wartosc is not True:
        return "Informacji o schemacie podatkowym nie ma."
    termin = w.termin(KLUCZ_TERMINU_MDR)
    if termin is None:
        raise ValueError("Obowiązek informacji o schemacie bez terminu to błąd programu.")
    return f"Informacja o schemacie podatkowym jest obowiązkowa. Termin: {_data(termin.dzien)}."


type OperacjaRaportowania = (
    Operacja[DaneCbcr, Obliczenie, Never, Never]
    | Operacja[DaneMdr, Obliczenie, Never, Never]
)

OPERACJE_RAPORTOWANIA: tuple[OperacjaRaportowania, ...] = (
    Operacja(
        klucz="cit.cbcr_sprawdz",
        nazwa="Informacja o grupie podmiotów",
        opis="Czy grupa kapitałowa przekazuje informację o grupie podmiotów i do kiedy. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneCbcr,
        wykonaj=usluga.informacja_o_grupie,
        pola=(
            PoleWejscia(
                nazwa="jednostka_dominujaca_w_polsce",
                etykieta="Czy jednostka dominująca ma siedzibę albo zarząd w Polsce",
            ),
            PoleWejscia(
                nazwa="jednostki_w_roznych_panstwach",
                etykieta="Czy jednostki grupy mają siedzibę albo zarząd w różnych państwach",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="waluta", etykieta="Waluta sprawozdania skonsolidowanego", nazwy=_NAZWY_WALUTY),
            PoleWejscia(
                nazwa="przychody_zl",
                etykieta="Skonsolidowane przychody grupy w poprzednim roku obrotowym, zł",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="przychody_euro",
                etykieta="Skonsolidowane przychody grupy w poprzednim roku obrotowym, euro",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="rozpoczete_miesiace", etykieta="Liczba rozpoczętych miesięcy roku obrotowego"),
            PoleWejscia(nazwa="koniec_roku_sprawozdawczego", etykieta="Koniec roku sprawozdawczego"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cbcr),
    ),
    Operacja(
        klucz="cit.mdr_termin",
        nazwa="Informacja o schemacie podatkowym",
        opis="Czy przekazać informację o schemacie podatkowym i do kiedy. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneMdr,
        wykonaj=usluga.schemat_podatkowy,
        pola=(
            PoleWejscia(nazwa="rola", etykieta="Rola w schemacie", nazwy=_NAZWY_ROLI),
            PoleWejscia(
                nazwa="informacja_promotora",
                etykieta="Informacja od promotora",
                nazwy=_NAZWY_INFORMACJI,
            ),
            PoleWejscia(
                nazwa="dzien_informacji",
                etykieta="Dzień informacji od promotora",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="udostepniono",
                etykieta="Dzień udostępnienia schematu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="przygotowano",
                etykieta="Dzień przygotowania schematu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="pierwsza_czynnosc",
                etykieta="Dzień pierwszej czynności w schemacie",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_mdr),
    ),
)
