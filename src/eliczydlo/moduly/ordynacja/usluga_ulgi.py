"""Usługa ulg w ordynacji: liczy rodzaj stawki, opłatę prolongacyjną i milczące umorzenie. Niczego nie zapisuje."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_odsetki import RodzajStawki
from eliczydlo.moduly.ordynacja.dane_ulgi import (
    DaneProlongacyjnej,
    DaneRodzajuStawki,
    DaneUmorzenia,
    PoliczStawke,
    WynikProlongacyjnej,
    WynikStawki,
    WynikUmorzenia,
)
from eliczydlo.moduly.ordynacja.reguly_ulgi import (
    MILCZACE_UMORZENIE,
    OPLATA_PROLONGACYJNA,
    RODZAJ_STAWKI,
    pierwszy_dzien_oplaty,
)
from eliczydlo.moduly.ordynacja.usluga_odsetki import odsetki_za_zwloke
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.slad import Obliczenie


def rodzaj_stawki(k: Kontekst, d: DaneRodzajuStawki) -> Obliczenie:
    return policz_regule(RODZAJ_STAWKI, d, cechy=k.firma.na_dzien(d.zaplata), na_dzien=d.zaplata, przepisy=k.przepisy)


def oplata_prolongacyjna(k: Kontekst, d: DaneProlongacyjnej) -> Obliczenie:
    return policz_regule(
        OPLATA_PROLONGACYJNA, d, cechy=k.firma.na_dzien(d.decyzja), na_dzien=d.decyzja, przepisy=k.przepisy,
    )


def milczace_umorzenie(k: Kontekst, d: DaneUmorzenia) -> Obliczenie:
    return policz_regule(
        MILCZACE_UMORZENIE, d, cechy=k.firma.na_dzien(d.wniosek), na_dzien=d.wniosek, przepisy=k.przepisy,
    )


def _rodzaj_z_ustalenia(o: Obliczenie) -> RodzajStawki:
    wartosc = o.ustalenie("rodzaj").wartosc
    if not isinstance(wartosc, str):
        raise ValueError("Ustalenie rodzaju stawki nie jest nazwą rodzaju.")
    return RodzajStawki[wartosc]


def _milczaco(o: Obliczenie) -> bool:
    wartosc = o.ustalenie("milczaco").wartosc
    if not isinstance(wartosc, bool):
        raise ValueError("Ustalenie milczaco nie jest wartością logiczną.")
    return wartosc


def _data_albo_brak(o: Obliczenie, klucz: str) -> date | None:
    for ustalenie in o.ustalenia:
        if ustalenie.klucz == klucz:
            if not isinstance(ustalenie.wartosc, date):
                raise ValueError(f"Ustalenie {klucz} nie jest datą.")
            return ustalenie.wartosc
    return None


def wynik_stawki(k: Kontekst, polecenie: PoliczStawke) -> WynikStawki:
    """Rodzaj stawki i odsetki z N11-1-1 za dni po terminie do zapłaty tą stawką."""
    d = DaneRodzajuStawki(
        podatek_vat=polecenie.podatek_vat,
        ujawnienie=polecenie.ujawnienie,
        termin_deklaracji=polecenie.termin_deklaracji,
        korekta=polecenie.korekta,
        zaplata=polecenie.zaplata,
        zanizenie=polecenie.zanizenie,
        nalezna=polecenie.nalezna,
        dzien_po_terminie=polecenie.dzien_po_terminie,
        sankcja_vat=polecenie.sankcja_vat,
        podatek_akcyzowy=polecenie.podatek_akcyzowy,
        podzielona_platnosc=polecenie.podzielona_platnosc,
    )
    rodzaj = _rodzaj_z_ustalenia(rodzaj_stawki(k, d))
    odsetki = odsetki_za_zwloke(k, polecenie.kwota, d.dzien_po_terminie, d.zaplata, rodzaj)
    return WynikStawki(rodzaj=rodzaj, odsetki=odsetki.kwota("odsetki").wartosc)


def wynik_prolongacyjnej(k: Kontekst, d: DaneProlongacyjnej) -> WynikProlongacyjnej:
    """Opłata prolongacyjna i odsetki za ten sam okres, do porównania."""
    oplata = oplata_prolongacyjna(k, d).kwota("oplata").wartosc
    odsetki = odsetki_za_zwloke(k, d.kwota, pierwszy_dzien_oplaty(d), d.termin_raty)
    return WynikProlongacyjnej(oplata=oplata, odsetki=odsetki.kwota("odsetki").wartosc)


def wynik_umorzenia(k: Kontekst, d: DaneUmorzenia) -> WynikUmorzenia:
    o = milczace_umorzenie(k, d)
    return WynikUmorzenia(
        milczaco=_milczaco(o),
        koniec=_data_albo_brak(o, "koniec"),
        zalatwiono=_data_albo_brak(o, "zalatwiono"),
        ostateczne=_data_albo_brak(o, "ostateczne"),
    )
