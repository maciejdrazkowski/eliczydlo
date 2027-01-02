"""Usługa kosztu rat: plan rat, odsetki do wniosku i bez decyzji, opłata prolongacyjna, dzień bez odsetek.

Niczego nie zapisuje.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_decyzja import NowaRata
from eliczydlo.moduly.ordynacja.dane_koszt_rat import (
    DaneDziennegoKosztu,
    DzienBezOdsetek,
    KosztRat,
    PlanRat,
    WynikDnia,
)
from eliczydlo.moduly.ordynacja.dane_ulgi import DaneProlongacyjnej, RodzajUlgi
from eliczydlo.moduly.ordynacja.reguly_koszt_rat import DZIENNY_KOSZT, PLAN_RAT
from eliczydlo.moduly.ordynacja.usluga_odsetki import odsetki_za_zwloke
from eliczydlo.moduly.ordynacja.usluga_ulgi import oplata_prolongacyjna
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres, dzien_po, dzien_przed
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = ("ordynacja.brak_dnia_odsetek",)

# Dzień bez odsetek szuka się w ciągu 10 lat od terminu; poza tym zakresem odpowiedź nie ma sensu.
_HORYZONT_DNI = 3650


def plan_rat(k: Kontekst, p: PlanRat) -> Obliczenie:
    return policz_regule(PLAN_RAT, p, cechy=k.firma.na_dzien(p.wniosek), na_dzien=p.wniosek, przepisy=k.przepisy)


def koszt_rat(k: Kontekst, p: PlanRat) -> KosztRat:
    """Raty z planu, odsetki do wniosku, opłaty prolongacyjne z każdej raty i odsetki bez decyzji."""
    plan = plan_rat(k, p)
    raty = tuple(_rata(plan, nr) for nr in range(1, p.liczba_rat + 1))
    # Wniosek w terminie dotyczy podatku, a późniejszy zaległości, i od tego zależy pierwszy dzień opłaty.
    rodzaj = RodzajUlgi.PODATEK if p.wniosek <= p.termin else RodzajUlgi.ZALEGLOSC
    oplata = sum((_oplata_raty(k, p, rodzaj, rata) for rata in raty), Decimal(0))
    return KosztRat(
        raty=raty,
        odsetki_do_wniosku=odsetki_za_zwloke(k, p.kwota, dzien_po(p.termin), p.wniosek),
        oplata=oplata,
        bez_decyzji=_bez_decyzji(k, p, raty),
    )


def dzien_bez_odsetek(k: Kontekst, kwota: Decimal, termin: date) -> date:
    """Ostatni dzień zwłoki, w którym odsetki nie przekraczają progu.

    Gdy próg przekracza już pierwszy dzień, oddaje termin.
    """
    start = dzien_po(termin)
    koniec = start + timedelta(days=_HORYZONT_DNI - 1)
    for okno in _okna_oplaty(k, Okres(start, koniec)):
        od = max(okno.od, start)
        do = koniec if okno.do is None else min(okno.do, koniec)
        if od > do or _w_progu(k, kwota, termin, do):
            continue
        # W jednym oknie próg jest stały, a odsetki rosną, więc pierwszy dzień ponad progiem znajduje połowienie.
        lo, hi = od.toordinal(), do.toordinal()
        while lo < hi:
            srodek = (lo + hi) // 2
            if _w_progu(k, kwota, termin, date.fromordinal(srodek)):
                lo = srodek + 1
            else:
                hi = srodek
        return dzien_przed(date.fromordinal(lo))
    raise Odmowa(
        "ordynacja.brak_dnia_odsetek",
        "Przy tej kwocie odsetki nie przekroczą progu przez 10 lat.",
        "Zapłać zaległość bez odsetek.",
        pole="kwota",
    )


def dzienny_koszt(k: Kontekst, kwota: Decimal, dzien: date) -> Obliczenie:
    dane = DaneDziennegoKosztu(kwota=kwota, dzien=dzien)
    return policz_regule(DZIENNY_KOSZT, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def wynik_dnia(k: Kontekst, p: DzienBezOdsetek) -> WynikDnia:
    return WynikDnia(dzien=dzien_bez_odsetek(k, p.kwota, p.termin))


def wynik_dziennego(k: Kontekst, p: DaneDziennegoKosztu) -> Obliczenie:
    return dzienny_koszt(k, p.kwota, p.dzien)


def _rata(plan: Obliczenie, nr: int) -> NowaRata:
    termin = plan.termin(f"rata.{nr}")
    if termin is None:
        raise ValueError(f"Plan rat nie ma terminu raty {nr}.")
    return NowaRata(nr=nr, termin_podany=termin.dzien, kwota=plan.kwota(f"rata.{nr}").wartosc)


def _oplata_raty(k: Kontekst, p: PlanRat, rodzaj: RodzajUlgi, rata: NowaRata) -> Decimal:
    # Stawkę czyta się z dnia wniosku, bo dnia decyzji jeszcze nie znamy.
    d = DaneProlongacyjnej(
        kwota=rata.kwota,
        rodzaj=rodzaj,
        termin_pierwotny=p.termin,
        podanie=p.wniosek,
        termin_raty=rata.termin_podany,
        decyzja=p.wniosek,
        kleska_albo_wypadek_losowy=False,
        podatek_panstwowy=True,
    )
    return oplata_prolongacyjna(k, d).kwota("oplata").wartosc


def _bez_decyzji(k: Kontekst, p: PlanRat, raty: tuple[NowaRata, ...]) -> Obliczenie:
    pozostalo = p.kwota
    poczatek = dzien_po(p.termin)
    surowe = Decimal(0)
    wynik: Obliczenie | None = None
    for rata in raty:
        # Każda wpłata zmniejsza należność główną. Surowe odsetki niosą się do następnej raty, więc próg
        # i zaokrąglenie działają tylko przy ostatniej racie.
        wynik = odsetki_za_zwloke(k, pozostalo, poczatek, rata.termin_podany, surowe_wczesniej=surowe)
        surowe = wynik.kwota("odsetki_surowe").wartosc
        pozostalo -= rata.kwota
        poczatek = dzien_po(rata.termin_podany)
    if wynik is None:
        raise ValueError("Bez rat nie ma odsetek bez decyzji.")
    return wynik


def _w_progu(k: Kontekst, kwota: Decimal, termin: date, dzien: date) -> bool:
    # Próg ocenia sama reguła odsetek, żeby jedna definicja progu obowiązywała wszędzie.
    o = odsetki_za_zwloke(k, kwota, dzien_po(termin), dzien)
    return o.ustalenie("w_progu").wartosc is True


def _okna_oplaty(k: Kontekst, okres: Okres) -> tuple[Okno, ...]:
    wartosci = k.przepisy.wartosci("ordynacja.oplata_za_polecenie", okres)
    return tuple(sorted((w.okno for w in wartosci), key=lambda okno: okno.od))
