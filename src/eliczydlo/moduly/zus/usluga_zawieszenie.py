"""Zawieszenie na opiekę nad dzieckiem i skutki zawieszenia dla składek właściciela."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen import usluga_dzialalnosc, usluga_firma, usluga_osoby
from eliczydlo.moduly.zus.dane_przerwy import DaneOpieki, DaneSkutkow, SprawdzOpieke, WynikOpieki
from eliczydlo.moduly.zus.reguly_przerwy import KOD_OPIEKA_CZESC_BEZ_KONCA, WYBOR_OPIEKA, WYBOR_SKUTKI
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def skutki_zawieszenia(k: Kontekst, dane: DaneSkutkow, miesiac: Okres) -> Obliczenie:
    # Skutki liczy się na ostatni dzień miesiąca, bo tak przepis ustala składki za ten miesiąc.
    na_dzien = miesiac.do
    return policz(WYBOR_SKUTKI, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


def zawieszenie_opieka_sprawdz(k: Kontekst, p: SprawdzOpieke) -> WynikOpieki:
    usluga_osoby.osoba(k, p.osoba_id)
    dane = DaneOpieki(
        czesci=_czesci(k, p),
        urodzenie_dziecka=p.urodzenie_dziecka,
        orzeczenie=p.orzeczenie,
        dzialalnosc_od=usluga_firma.poczatek_dzialalnosci(k),
        skladki_nieprzerwane=p.skladki_nieprzerwane,
    )
    obliczenie = policz(WYBOR_OPIEKA, dane, cechy=k.firma.na_dzien(p.od), na_dzien=p.od, przepisy=k.przepisy)
    return WynikOpieki(najpozniejszy_koniec=_data(obliczenie, "najpozniejszy_koniec"))


def _czesci(k: Kontekst, p: SprawdzOpieke) -> tuple[Okres, ...]:
    # Okno o tym samym początku to sprawdzana część już zapisana, więc nie liczy się drugi raz.
    wczesniejsze: list[Okres] = []
    for okno in usluga_dzialalnosc.okresy_opieki(k):
        if okno.od == p.od:
            continue
        if okno.do is None:
            raise Odmowa(
                KOD_OPIEKA_CZESC_BEZ_KONCA,
                "Wcześniejsza część zawieszenia nie ma dnia wznowienia.",
                "Wpisz dzień wznowienia w danych firmy.",
                pole="od",
            )
        wczesniejsze.append(Okres(okno.od, okno.do))
    wczesniejsze.append(Okres(p.od, p.do))
    return tuple(sorted(wczesniejsze, key=lambda czesc: czesc.od))


def _data(obliczenie: Obliczenie, klucz: str) -> date:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą to błąd programu.")
    return wartosc
