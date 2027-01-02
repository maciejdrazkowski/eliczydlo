"""Usługa obowiązku przesłania księgi i granicy błędów: odczyt, bez zapisu.

Ten plik woła VAT, a VAT woła `kpir.usluga`, więc nie jest składany w `kpir.usluga`. Wołający importują go wprost.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.kpir import usluga_spis
from eliczydlo.moduly.kpir.dane_obowiazek import (
    DaneBledow,
    DaneObowiazkuJpk,
    SprawdzBledy,
    SprawdzObowiazek,
    WynikBledow,
    WynikObowiazku,
)
from eliczydlo.moduly.kpir.reguly_obowiazek import WYBOR_BLEDOW, WYBOR_OBOWIAZEK
from eliczydlo.moduly.vat import usluga as vat_usluga
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Dostepnosc, Stan
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = ("kpir.kwota_ujemna", "kpir.brak_ksiegi")

KLUCZ_TERMINU_JPK = "kpir.termin_jpk_rocznego"
KLUCZ_TERMINU_ZAPISU = "kpir.termin_zapisu_przychodu"
KLUCZ_ZAPISU_PRZYCHODU = "kpir.zapis_przychodu"
UWAGA_JPK_V7M = "Sprawdź, czy w tym roku był JPK_V7M."

# Przesyłanie księgi zaczyna się od 2026 r., więc wcześniejszy rok nie ma obowiązku i reguły nie trzeba pytać.
_PIERWSZY_ROK = 2026


def _brak_ksiegi(pole: str | None) -> Odmowa:
    return Odmowa(
        "kpir.brak_ksiegi",
        "W tym czasie firma nie prowadziła KPiR.",
        "Sprawdź datę albo formę opodatkowania w ustawieniach firmy.",
        pole=pole,
    )


def _nieujemna(pole: str, kwota: Decimal) -> None:
    if kwota < 0:
        raise Odmowa(
            "kpir.kwota_ujemna",
            "Kwota nie może być ujemna.",
            "Wpisz kwotę równą zero albo większą.",
            pole=pole,
        )


def ostatni_dzien_kpir(k: Kontekst, rok: int) -> date:
    # Firma, która skończyła KPiR w ciągu roku, liczy rok od ostatniego dnia, w którym ją prowadziła.
    czesci = tuple(czesc for czesc in k.firma.podziel(Okres.rok(rok)) if czesc.cechy.ksiega is Ksiega.KPIR)
    if not czesci:
        raise _brak_ksiegi("rok")
    koniec = max(czesci, key=lambda czesc: czesc.okno.od).okno.do
    if koniec is None:
        raise ValueError("Podział firmy zwrócił część bez końca, to błąd programu.")
    return koniec


def dostepnosc_ksiegi(k: Kontekst, dzien: date) -> Dostepnosc:
    if k.firma.na_dzien(dzien).ksiega is Ksiega.KPIR:
        return Dostepnosc(Stan.LICZY, None)
    return Dostepnosc(Stan.NIE_DOTYCZY, _brak_ksiegi(None).opis())


def _wynik_reguly(o: Obliczenie) -> WynikObowiazku:
    if o.ustalenie("obowiazek").wartosc is not True:
        return WynikObowiazku(obowiazek=False, termin=None, uwaga=None)
    termin = o.termin(KLUCZ_TERMINU_JPK)
    if termin is None:
        raise ValueError("Reguła obowiązku JPK_PKPiR ustaliła obowiązek bez terminu, to błąd reguły.")
    return WynikObowiazku(obowiazek=True, termin=termin.dzien, uwaga=None)


def obowiazek_jpk(k: Kontekst, p: SprawdzObowiazek) -> WynikObowiazku:
    if p.rok < _PIERWSZY_ROK:
        return WynikObowiazku(obowiazek=False, termin=None, uwaga=None)
    cechy = k.firma.na_dzien(ostatni_dzien_kpir(k, p.rok))
    na_dzien = date(p.rok, 12, 31)
    poczatek = date(p.rok, 1, 1)
    try:
        jpk_v7m = vat_usluga.jpk_v7m_w_roku(k, p.rok)
    except Odmowa:
        # Bez pewności co do JPK_V7M liczy się bez niego. Obowiązek od 2027 r. nie zależy od tego, więc go nie zgłasza.
        o = policz(
            WYBOR_OBOWIAZEK, DaneObowiazkuJpk(poczatek_roku=poczatek, jpk_v7m=False),
            cechy=cechy, na_dzien=na_dzien, przepisy=k.przepisy,
        )
        wynik = _wynik_reguly(o)
        if wynik.obowiazek is True:
            return wynik
        termin = k.przepisy.termin(KLUCZ_TERMINU_JPK, na_dzien)
        return WynikObowiazku(obowiazek=None, termin=termin.dzien, uwaga=UWAGA_JPK_V7M)
    o = policz(
        WYBOR_OBOWIAZEK, DaneObowiazkuJpk(poczatek_roku=poczatek, jpk_v7m=jpk_v7m),
        cechy=cechy, na_dzien=na_dzien, przepisy=k.przepisy,
    )
    return _wynik_reguly(o)


def bledy_przychodu(k: Kontekst, p: SprawdzBledy) -> WynikBledow:
    _nieujemna("przychod_ksiegi", p.przychod_ksiegi)
    _nieujemna("bledy", p.bledy)
    cechy = k.firma.na_dzien(ostatni_dzien_kpir(k, p.rok))
    o = policz(
        WYBOR_BLEDOW,
        DaneBledow(przychod_ksiegi=p.przychod_ksiegi, bledy=p.bledy),
        cechy=cechy, na_dzien=date(p.rok, 12, 31), przepisy=k.przepisy,
    )
    return WynikBledow(granica=o.kwota("granica").wartosc, w_granicy=o.ustalenie("w_granicy").wartosc is True)


def _poprzedni_miesiac(dzien: date) -> date:
    if dzien.month == 1:
        return date(dzien.year - 1, 12, 1)
    return date(dzien.year, dzien.month - 1, 1)


def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Termin zapisu wypada w miesiącu następnym po miesiącu przychodu, więc wchodzi też miesiąc przed okresem.
    wynik: list[Zobowiazanie] = []
    for miesiac in Okres(_poprzedni_miesiac(okres.od), okres.do).miesiace():
        try:
            termin = k.przepisy.termin(KLUCZ_TERMINU_ZAPISU, miesiac.do)
        except Odmowa as odmowa:
            # Przed 2026 r. w programie nie ma tekstu z tym terminem, więc zapisu nie da się datować. Brak pozycji zamiast zgadniętego dnia.
            if odmowa.kod == "przepisy.brak_wartosci":
                continue
            raise
        if not okres.od <= termin.dzien <= okres.do:
            continue
        if not any(czesc.cechy.ksiega is Ksiega.KPIR for czesc in k.firma.podziel(miesiac)):
            continue
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZAPISU_PRZYCHODU,
                nazwa=f"Zapis przychodów z {miesiac.od:%m.%Y} w KPiR",
                kwota=None,
                termin=termin,
                encja="kpir_miesiac",
                encja_id=f"{miesiac.od:%Y-%m}",
            )
        )
    # Wycena spisu z natury jest częścią zobowiązań KPiR, więc agregator ją dokleja.
    return (*wynik, *usluga_spis.zobowiazania(k, okres))
