"""Reguły należności: odsetki ustawowe za opóźnienie, odsetki stałe i koszty egzekucji."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_naleznosci import DaneEgzekucji, DaneOdsetekStalych, DaneOdsetekUstawowych
from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import OdcinekDlugu
from eliczydlo.moduly.ordynacja.podstawy_naleznosci import (
    EGZ_64_4,
    EGZ_64_5,
    EGZ_64_5A,
    EGZ_64_10,
    EGZ_64B_1,
    KC_481_1,
    KC_481_2,
)
from eliczydlo.moduly.ordynacja.reguly_odsetki_roczne import odsetki_surowe
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie, Odcinek
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny najstarszej wersji stopy z ELI: obwieszczenie MP/2023/1123 weszło w życie 5.10.2023.
OD_ODSETEK = date(2023, 10, 5)
# Najstarszy przeczytany tekst ustawy egzekucyjnej (DU/2026/1311): API podaje stan prawny 31.08.2026.
# Obwieszczenie podaje stan na 30.08.2026; przyjęto 31.08.
OD_EGZEKUCJI = date(2026, 8, 31)

_STAWKA_USTAWOWA = "ordynacja.odsetki_ustawowe_opoznienie"
_UWAGA_STOPA = "Nie sprawdzono, czy stopa mieści się w odsetkach maksymalnych."
_UWAGA_WYDATKI = "Nie doliczono wydatków egzekucyjnych ani opłat za protokoły."
_UWAGA_CZESCIOWA = (
    "Gdy część wyegzekwowano, a część zapłacono, limit liczy się według art. 64 § 5a, czego tu nie policzono."
)


def odsetki_ustawowe_regula(r: Rachunek, d: DaneOdsetekUstawowych) -> Obliczenie:
    surowe = odsetki_surowe(
        r, d.odcinki, lambda czesc, jako: r.odcinki(_STAWKA_USTAWOWA, czesc, jako=jako), (KC_481_2,)
    )
    odsetki = r.zaokraglij("odsetki", "Odsetki ustawowe", surowe, Zaokraglenie.GROSZ_OD_POLOWY, ())
    return r.wynik(odsetki)


def odsetki_stale_regula(r: Rachunek, d: DaneOdsetekStalych) -> Obliczenie:
    stopa = r.dana("stopa", "Stopa odsetek", d.stopa, Jednostka.ULAMEK)
    surowe = odsetki_surowe(
        r,
        (OdcinekDlugu(d.okres, d.kwota),),
        lambda czesc, _jako: (Odcinek(czesc, stopa),),
        (KC_481_1,),
    )
    odsetki = r.zaokraglij("odsetki", "Odsetki stałe", surowe, Zaokraglenie.GROSZ_OD_POLOWY, ())
    r.ustal("uwaga.stopa", "Odsetki maksymalne", _UWAGA_STOPA, _UWAGA_STOPA, ())
    return r.wynik(odsetki)


def koszty_egzekucji_regula(r: Rachunek, d: DaneEgzekucji) -> Obliczenie:
    naleznosc = r.dana("naleznosc", "Należność główna", d.naleznosc, Jednostka.ZL)
    odsetki = r.dana("odsetki", "Odsetki na dzień wyegzekwowania albo zapłaty", d.odsetki, Jednostka.ZL)
    upomnienie = r.dana("upomnienie", "Koszty upomnienia", d.upomnienie, Jednostka.ZL)
    podstawa = r.suma("podstawa", "Podstawa opłaty", naleznosc, odsetki, upomnienie)
    if d.dobrowolnie:
        stawka = r.przepis("ordynacja.egzekucja_stawka_dobrowolna")
        limit = r.przepis("ordynacja.egzekucja_limit_dobrowolny")
        przepisy_stawki = (EGZ_64_5,)
    else:
        stawka = r.przepis("ordynacja.egzekucja_stawka")
        limit = r.przepis("ordynacja.egzekucja_limit")
        przepisy_stawki = (EGZ_64_4,)
    surowa = r.iloczyn("oplata_surowa", "Opłata przed limitem", podstawa, stawka, przepisy=przepisy_stawki)
    przed_limitem = r.mniejsza("oplata_przed_limitem", "Opłata według limitu", surowa, limit)
    # Ustawa o postępowaniu egzekucyjnym nie podaje zasad zaokrąglania tej opłaty, a przepis Ordynacji o zaokrąglaniu jej nie wymienia,
    # więc kwota zostaje dokładna, także gdy ma ułamek grosza.
    oplata_egzekucyjna = r.suma("oplata_egzekucyjna", "Opłata egzekucyjna", przed_limitem)
    oplata_manipulacyjna = r.przepis("ordynacja.egzekucja_manipulacyjna", jako="oplata_manipulacyjna")
    razem = r.suma("razem", "Razem z opłatą manipulacyjną", oplata_manipulacyjna, oplata_egzekucyjna)
    r.ustal("uwaga.wydatki", "Wydatki egzekucyjne", _UWAGA_WYDATKI, _UWAGA_WYDATKI, (EGZ_64B_1, EGZ_64_10), (razem,))
    r.ustal("uwaga.czesciowa", "Egzekucja częściowa", _UWAGA_CZESCIOWA, _UWAGA_CZESCIOWA, (EGZ_64_5A,), (przed_limitem,))
    return r.wynik(oplata_manipulacyjna, oplata_egzekucyjna, razem)


ODSETKI_USTAWOWE = Wybor(
    klucz="ordynacja.odsetki_ustawowe",
    od=OD_ODSETEK,
    wiersze=(Wiersz(gdy=Gdy(), regula=odsetki_ustawowe_regula, okno=Okno(OD_ODSETEK, None)),),
)

ODSETKI_STALE = Wybor(
    klucz="ordynacja.odsetki_stale",
    od=OD_ODSETEK,
    wiersze=(Wiersz(gdy=Gdy(), regula=odsetki_stale_regula, okno=Okno(OD_ODSETEK, None)),),
)

KOSZTY_EGZEKUCJI = Wybor(
    klucz="ordynacja.koszty_egzekucji",
    od=OD_EGZEKUCJI,
    wiersze=(Wiersz(gdy=Gdy(), regula=koszty_egzekucji_regula, okno=Okno(OD_EGZEKUCJI, None)),),
)
