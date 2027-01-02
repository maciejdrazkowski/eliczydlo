"""Usługa oznaczenia płatności: składa dane z faktur zakupu i wykazu VAT dla reguły art. 108g."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.bank import usluga_odczyt
from eliczydlo.moduly.bank.dane_oznaczenie import DaneOznaczenia, DokumentPlacony, FakturaPlacona, SposobPlatnosci
from eliczydlo.moduly.bank.podstawy import PODSTAWA_108G_1
from eliczydlo.moduly.bank.reguly_oznaczenie import OZNACZENIE_PLATNOSCI
from eliczydlo.moduly.faktury import usluga_odczyt as faktury_odczyt
from eliczydlo.moduly.faktury.dane import SposobWystawienia
from eliczydlo.moduly.faktury.usluga_odczyt import FakturaDoZaplaty
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class PoliczOznaczenie:
    dzien: date
    sposob: SposobPlatnosci
    # Identyfikatory faktur zakupu, w kolejności, w jakiej trafiają do tytułu.
    faktury: tuple[int, ...]
    cudzy_nabywca_czynny: bool | None
    # Identyfikatory faktur, które użytkownik oznaczył jako wstrzymane komunikatem.
    wstrzymane: tuple[int, ...]
    identyfikator_zbiorczy: str | None


def oznaczenie(k: Kontekst, p: PoliczOznaczenie) -> Obliczenie:
    if not set(p.wstrzymane) <= set(p.faktury):
        raise ValueError("Wstrzymana faktura nie jest na liście płatności: błąd programu.")
    faktury = faktury_odczyt.do_oznaczenia(k, p.faktury)
    _sprawdz_sprzedawcow(faktury)
    wstrzymane = frozenset(p.wstrzymane)
    dane = DaneOznaczenia(
        sposob=p.sposob,
        faktury=tuple(FakturaPlacona(_dokument(f), f.nr_ksef, f.id in wstrzymane) for f in faktury),
        odbiorca_czynny=_odbiorca_czynny(k, faktury, p.dzien),
        cudzy_nabywca_czynny=p.cudzy_nabywca_czynny,
        identyfikator_zbiorczy=p.identyfikator_zbiorczy,
    )
    return policz(
        OZNACZENIE_PLATNOSCI,
        dane,
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def _sprawdz_sprzedawcow(faktury: tuple[FakturaDoZaplaty, ...]) -> None:
    # Jeden przelew idzie do jednego odbiorcy, więc faktury muszą mieć jednego sprzedawcę.
    if len({f.sprzedawca_nip for f in faktury}) > 1:
        raise Odmowa(
            "bank.rozni_sprzedawcy",
            "Te faktury wystawili różni sprzedawcy.",
            "Zapłać każdemu osobnym przelewem.",
            pole="faktury",
            przepisy=(PODSTAWA_108G_1,),
        )


def _odbiorca_czynny(k: Kontekst, faktury: tuple[FakturaDoZaplaty, ...], dzien: date) -> bool | None:
    # Bez faktur nie ma sprzedawcy, więc nikogo nie sprawdza się w wykazie i wynik zostaje nieznany.
    if not faktury:
        return None
    nip = faktury[0].sprzedawca_nip
    # Wykaz podatników VAT zna tylko polskie NIP, więc zagranicznego sprzedawcy nie da się w nim sprawdzić.
    if nip is None:
        return False
    return usluga_odczyt.status_vat_na_dzien(k, nip, dzien)


def _dokument(faktura: FakturaDoZaplaty) -> DokumentPlacony:
    # Metadane znają tylko tryb Online i Offline. Brak trybu przy znanym numerze liczy się jak ustrukturyzowana.
    match faktura.dokument:
        case SposobWystawienia.OFFLINE24:
            return DokumentPlacony.OFFLINE24
        case SposobWystawienia.KSEF:
            return DokumentPlacony.USTRUKTURYZOWANA
        case None:
            return DokumentPlacony.USTRUKTURYZOWANA if faktura.nr_ksef is not None else DokumentPlacony.POZA_KSEF
        case _:
            raise ValueError(f"Faktura zakupu {faktura.id} ma tryb spoza Online i Offline: błąd programu.")
