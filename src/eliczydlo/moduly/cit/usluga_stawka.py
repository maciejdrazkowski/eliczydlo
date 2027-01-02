"""Usługa małego podatnika i stawki CIT: kurs z października, zgodność statusu z przychodem i zapis odpowiedzi o stawce."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit.dane import StatusCit
from eliczydlo.moduly.cit.dane_stawka import DaneMalyPodatnik, OpiszStawke, TEMAT_STAWKA, OdpowiedziStawka, WynikStawki
from eliczydlo.moduly.cit.odpowiedzi import odpowiedzi, zapisz_odpowiedzi
from eliczydlo.moduly.cit.podstawy import CIT_4A_10
from eliczydlo.moduly.cit.reguly_stawka import WYBOR_MALY_PODATNIK
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.przepisy.kalendarz import nastepny_roboczy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = ("cit.status_niezgodny",)


def sprawdz_malego(k: Kontekst, rok: Okres) -> Obliczenie:
    """Wynik małego podatnika z przychodu VAT poprzedniego roku. Status MALY przy przekroczonym limicie to odmowa."""
    odp = odpowiedzi(k, TEMAT_STAWKA, rok)
    przychod = _przychod(odp)
    obliczenie = policz(
        WYBOR_MALY_PODATNIK,
        DaneMalyPodatnik(przychod_z_vat_poprzedni_rok=przychod, kurs_euro=_kurs_malego(k, rok)),
        cechy=k.firma.na_dzien(rok.do),
        na_dzien=rok.do,
        przepisy=k.przepisy,
    )
    maly = obliczenie.ustalenie("maly_podatnik").wartosc
    if usluga_rok.profil(k, rok.do).status is StatusCit.MALY and not maly:
        raise Odmowa(
            kod="cit.status_niezgodny",
            komunikat="Zapisany status małego podatnika nie zgadza się z przychodem poprzedniego roku.",
            co_dalej="Popraw status albo kwotę przychodu z VAT.",
            pole="status",
            przepisy=(CIT_4A_10,),
        )
    return obliczenie


def opisz_stawke(k: Kontekst, p: OpiszStawke) -> WynikStawki:
    okres = usluga_rok.rok_podatkowy(k, p.rok)
    odpowiedzi_stawki = OdpowiedziStawka(
        przychod_z_vat_poprzedni_rok=p.przychod_z_vat_poprzedni_rok,
        przychody_art_21_22=p.przychody_art_21_22,
        utworzenie=p.utworzenie,
        wklad_otrzymany=p.wklad_otrzymany,
        wklad_do_innego=p.wklad_do_innego,
        wklad_wniesiony=p.wklad_wniesiony,
    )
    zapisz_odpowiedzi(k, TEMAT_STAWKA, okres, odpowiedzi_stawki)
    return WynikStawki(zdanie=f"Zapisano odpowiedzi o stawce za rok od {okres.od:%d.%m.%Y} do {okres.do:%d.%m.%Y}.")


def _przychod(odp: OdpowiedziStawka) -> Decimal:
    # Przychodu z VAT program nie zgaduje: brak odpowiedzi to odmowa z nazwą pola.
    if odp.przychod_z_vat_poprzedni_rok is None:
        raise Odmowa(
            kod="cit.brak_odpowiedzi",
            komunikat="Brakuje odpowiedzi potrzebnej do tego formularza.",
            co_dalej="Uzupełnij odpowiedzi za ten rok podatkowy.",
            pole="przychod_z_vat_poprzedni_rok",
            przepisy=(CIT_4A_10,),
        )
    return odp.przychod_z_vat_poprzedni_rok


def _kurs_malego(k: Kontekst, rok: Okres) -> Decimal:
    # Kurs z pierwszego dnia roboczego października poprzedniego roku podatkowego, art. 4a pkt 10.
    dzien = nastepny_roboczy(_pazdziernik_poprzedniego(rok))
    return rdzen_usluga.kurs_nbp_dnia(k, "EUR", dzien).kurs


def _pazdziernik_poprzedniego(rok: Okres) -> date:
    # Ostatni październik, który leży przed początkiem roku, także gdy rok zaczyna się w innym miesiącu.
    koniec_poprzedniego = rok.od - timedelta(days=1)
    rok_pazdziernika = koniec_poprzedniego.year if koniec_poprzedniego.month >= 10 else koniec_poprzedniego.year - 1
    return date(rok_pazdziernika, 10, 1)
