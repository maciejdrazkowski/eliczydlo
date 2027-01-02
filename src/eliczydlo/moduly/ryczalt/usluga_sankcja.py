"""Usługa sankcji z art. 17 ryczałtu: podgląd ryczałtu przy przychodzie spoza ewidencji i zapis decyzji organu.

Podgląd niczego nie zapisuje. Zapis pisze dwa wpisy rdzenia w jednej transakcji.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_sankcja import (
    DaneSankcji,
    PokazSankcje,
    WynikDecyzji,
    WynikSankcji,
    ZapiszDecyzje,
)
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.reguly_sankcja import SANKCJA
from eliczydlo.moduly.ryczalt.reguly_stawki import STAWKA_PRZYCHODU
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = ("ryczalt.sankcja_kwota",)

# Decyzja zapisuje się jako dwa wpisy jednego rodzaju: przychód i ryczałt, z tym samym okresem i osobą.
RODZAJ_DECYZJI = "ryczalt.decyzja_17"
KOD_PRZYCHODU = "przychod"
KOD_RYCZALTU = "ryczalt"
# Źródło pokazuje na liście wpisów, że kwota pochodzi z decyzji, a nie z ewidencji.
ZRODLO_DECYZJI = "decyzja organu"


def pokaz_sankcje(k: Kontekst, p: PokazSankcje) -> WynikSankcji:
    _sprawdz_przychod(p.przychod)
    cechy = k.firma.na_dzien(p.dzien)
    # Tabela sankcji odmawia firmie spoza ryczałtu przed regułą stawki, bo stawka dla tych firm ma inny powód odmowy.
    _sprawdz_forme(cechy, p.dzien)
    # Przy sprzedaży rolnej stawka jest zawsze z punktu 8, więc wybrany punkt jej nie zmienia.
    punkt = Punkt.P8 if p.sprzedaz_rolna else p.punkt
    # Stawka przychodu idzie tą samą regułą co przy ewidencjonowaniu. Punkt 4 wymaga sumy z roku,
    # której podgląd nie zna, więc ta reguła odmawia zamiast zgadywać.
    stawka = policz(
        STAWKA_PRZYCHODU,
        DaneStawki(
            punkt=punkt,
            zrodlo=ZrodloPrzychodu.DZIALALNOSC,
            przychod=p.przychod,
            wczesniej_punkt4=None,
            powiazany=None,
            limit_malzonkow=False,
        ),
        cechy=cechy,
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    ).kwota("stawka").wartosc
    ob = policz(
        SANKCJA,
        DaneSankcji(dzien=p.dzien, przychod=p.przychod, stawka=stawka, sprzedaz_rolna=p.sprzedaz_rolna),
        cechy=cechy,
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    return WynikSankcji(podstawa=ob.kwota("podstawa").wartosc, ryczalt=ob.kwota("ryczalt").wartosc)


def zapisz_decyzje(k: Kontekst, p: ZapiszDecyzje) -> WynikDecyzji:
    _sprawdz_przychod(p.przychod)
    _sprawdz_ryczalt(p.ryczalt)
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    okres = Okres.rok(p.rok)
    # Oba wpisy idą w jednej transakcji, żeby decyzja nigdy nie zostawiła samego przychodu albo samego ryczałtu.
    with transakcja(k.conn):
        rdzen_zapisy.wpisz_kwote(k, RODZAJ_DECYZJI, KOD_PRZYCHODU, okres, p.przychod, ZRODLO_DECYZJI, osoba_id)
        rdzen_zapisy.wpisz_kwote(k, RODZAJ_DECYZJI, KOD_RYCZALTU, okres, p.ryczalt, ZRODLO_DECYZJI, osoba_id)
    return WynikDecyzji(
        zdanie=(
            f"Zapisano decyzję organu za {p.rok} rok: przychód {kwota_tekst(p.przychod)} zł, "
            f"ryczałt {kwota_tekst(p.ryczalt)} zł."
        )
    )


def _sprawdz_forme(cechy: Cechy, dzien: date) -> None:
    odmowa = SANKCJA.dostepnosc(cechy, dzien).odmowa
    if odmowa is not None:
        raise Odmowa(odmowa.kod, odmowa.komunikat, odmowa.co_dalej, pole=odmowa.pole, przepisy=odmowa.przepisy)


def _sprawdz_przychod(przychod: Decimal) -> None:
    # Zero i ujemny przychód nie mają podstawy do sankcji, a zapis takiej kwoty byłby pomyłką.
    if przychod <= 0:
        raise Odmowa(
            "ryczalt.sankcja_kwota",
            "Przychód musi być większy od zera.",
            "Popraw kwotę.",
            pole="przychod",
        )


def _sprawdz_ryczalt(ryczalt: Decimal) -> None:
    # Ryczałt z decyzji to podatek do zapłaty, więc ujemna kwota nie może zostać zapisana jako wpis.
    if ryczalt < 0:
        raise Odmowa(
            "ryczalt.sankcja_kwota",
            "Ryczałt nie może być ujemny.",
            "Popraw kwotę.",
            pole="ryczalt",
        )
