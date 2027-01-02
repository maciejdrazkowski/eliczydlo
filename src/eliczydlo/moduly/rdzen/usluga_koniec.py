"""Usługa końca działalności: zapis końca, lista czynności po końcu, przywrócenie i sprzedaż po likwidacji.

Zapis otwiera transakcję i zmienia wiersz podmiotu. W spółce z o.o. koniec to też zdarzenie wykreślenia,
które zapisuje usługa zdarzeń. Lista czynności nic nie zapisuje i nie liczy terminów. Rdzeń nie woła modułów
podatkowych: ich operacje są w liście tylko nazwami.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

from eliczydlo.moduly.rdzen import baza_koniec
from eliczydlo.moduly.rdzen.dane_koniec import (
    CzynnoscKoncowa,
    DaneZbyciaPoLikwidacji,
    PokazKoniec,
    PowodKonca,
    Przywroc,
    SprawdzZbycie,
    WierszKonca,
    Zakoncz,
    Zakonczenie,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import NoweZdarzenie, RodzajZdarzenia
from eliczydlo.moduly.rdzen.reguly_koniec import ZBYCIE_PO_LIKWIDACJI
from eliczydlo.moduly.rdzen.usluga_dzialalnosc import dzien_zaprzestania
from eliczydlo.moduly.rdzen.usluga_firma import poczatek_dzialalnosci
from eliczydlo.moduly.rdzen.usluga_zlozenia import cofnij_zdarzenie, zapisz_zdarzenie, zdarzenia
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.koniec_w_przyszlosci",
    "rdzen.koniec_przed_poczatkiem",
    "rdzen.firma_zakonczona",
    "rdzen.koniec_zly_powod",
    "rdzen.firma_dziala",
    "rdzen.najpierw_cofnij_przeksztalcenie",
    "rdzen.powod_pusty",
)

# Identyfikator podmiotu w bazie: w firmie jest jeden wiersz.
_PODMIOT_ID = 1

_POWOD_FORMY: dict[Forma, PowodKonca] = {
    Forma.JDG: PowodKonca.ZAPRZESTANIE,
    Forma.SPOLKA_CYWILNA: PowodKonca.ROZWIAZANIE_SPOLKI_CYWILNEJ,
    Forma.SPOLKA_ZOO: PowodKonca.WYKRESLENIE_Z_KRS,
}

_WNIOSEK_JDG = "Złóż wniosek o wykreślenie z CEIDG. Przepis nie podaje liczby dni."
_WNIOSEK_SPOLKA_CYWILNA = "Każdy wspólnik składa w CEIDG swój wniosek."
_ZUS_JDG = "Wyrejestruj siebie i zgłoszonych członków rodziny z ubezpieczenia zdrowotnego."
_ZUS_SPOLKA_CYWILNA = "Każdy wspólnik wyrejestrowuje siebie i zgłoszonych członków rodziny."
_WYKAZ = "Sporządź wykaz składników majątku."
_VAT = "Rozlicz VAT od towarów ze spisu i zgłoś koniec w urzędzie."
_MIEJSCE_KSIAG = "Urząd zawiadom najpóźniej w ostatnim dniu istnienia spółki, gdzie będą księgi."


def zakoncz(k: Kontekst, p: Zakoncz) -> Zakonczenie:
    with _zapis(k):
        _zakoncz(k, p, przeksztalcenie_dozwolone=False)
    return lista_konca(k, p.dzien)


def zakoncz_w_transakcji(k: Kontekst, p: Zakoncz) -> None:
    """Dla przekształcenia JDG: wołający ma otwartą transakcję i sam ją zatwierdza."""
    _zakoncz(k, p, przeksztalcenie_dozwolone=True)


def podglad_zakoncz(k: Kontekst, p: Zakoncz) -> Zakonczenie:
    _sprawdz_dzien_konca(k, p.dzien)
    _sprawdz_powod_formy(k, p, przeksztalcenie_dozwolone=False)
    return lista_konca(k, p.dzien)


def lista_konca(k: Kontekst, dzien: date) -> Zakonczenie:
    cechy = k.firma.na_dzien(dzien)
    wiersze = tuple(
        WierszKonca(numer, czynnosc, opis, operacja)
        for numer, (czynnosc, opis, operacja) in enumerate(_czynnosci(cechy, dzien), start=1)
    )
    return Zakonczenie(dzien=dzien, wiersze=wiersze, uwagi=())


def koniec_pokaz(k: Kontekst, _polecenie: PokazKoniec) -> Zakonczenie:
    dzien = dzien_zaprzestania(k)
    if dzien is None:
        return Zakonczenie(dzien=None, wiersze=(), uwagi=("Firma działa. Końca nie zapisano.",))
    return lista_konca(k, dzien)


def przywroc(k: Kontekst, p: Przywroc) -> None:
    _sprawdz_powod(p.powod)
    if dzien_zaprzestania(k) is None:
        raise Odmowa(
            "rdzen.firma_dziala",
            "Firma nie ma zapisanego końca działalności.",
            "Nic nie trzeba przywracać.",
        )
    if zdarzenia(k, RodzajZdarzenia.PRZEKSZTALCENIE):
        raise Odmowa(
            "rdzen.najpierw_cofnij_przeksztalcenie",
            "Firma została przekształcona.",
            "Cofnij zapis przekształcenia.",
        )
    with _zapis(k):
        przywroc_w_transakcji(k, p.powod)


def przywroc_w_transakcji(k: Kontekst, powod: str) -> None:
    """Kasuje koniec. Przekształcenia nie sprawdza, bo usługa przekształcenia cofa swoje zdarzenie sama."""
    wymagaj_aktywnej(k.conn, "rdzen.przywroc")
    przed = dzien_zaprzestania(k)
    baza_koniec.ustaw_zakonczenie(k.conn, None)
    for wykreslenie in zdarzenia(k, RodzajZdarzenia.WYKRESLENIE):
        cofnij_zdarzenie(k, wykreslenie.id, powod)
    dziennik.zapisz(k, "rdzen.przywroc", "podmiot", _PODMIOT_ID, przed, None, powod=powod)


def zbycie_po_likwidacji(k: Kontekst, dzien_likwidacji: date, dzien_zbycia: date, w_dzialalnosci: bool) -> bool:
    o = sprawdz_zbycie(k, SprawdzZbycie(dzien_likwidacji, dzien_zbycia, w_dzialalnosci))
    wartosc = o.ustalenie("przychod_z_dzialalnosci").wartosc
    if not isinstance(wartosc, bool):
        raise ValueError("Ustalenie przychod_z_dzialalnosci nie jest wartością logiczną, to błąd programu.")
    return wartosc


def sprawdz_zbycie(k: Kontekst, p: SprawdzZbycie) -> Obliczenie:
    return policz(
        ZBYCIE_PO_LIKWIDACJI,
        DaneZbyciaPoLikwidacji(p.dzien_likwidacji, p.w_dzialalnosci),
        cechy=k.firma.na_dzien(p.dzien_likwidacji),
        na_dzien=p.dzien_zbycia,
        przepisy=k.przepisy,
    )


def _zakoncz(k: Kontekst, p: Zakoncz, *, przeksztalcenie_dozwolone: bool) -> None:
    wymagaj_aktywnej(k.conn, "rdzen.zakoncz")
    _sprawdz_dzien_konca(k, p.dzien)
    forma = _sprawdz_powod_formy(k, p, przeksztalcenie_dozwolone=przeksztalcenie_dozwolone)
    przed = dzien_zaprzestania(k)
    baza_koniec.ustaw_zakonczenie(k.conn, p.dzien)
    if forma is Forma.SPOLKA_ZOO:
        zapisz_zdarzenie(k, NoweZdarzenie(RodzajZdarzenia.WYKRESLENIE, p.dzien))
    dziennik.zapisz(k, "rdzen.zakoncz", "podmiot", _PODMIOT_ID, przed, p)


def _sprawdz_dzien_konca(k: Kontekst, dzien: date) -> None:
    if dzien > k.zegar.dzis():
        raise Odmowa(
            "rdzen.koniec_w_przyszlosci",
            "Ten dzień jeszcze nie nadszedł.",
            "Zapisz koniec działalności po tym dniu.",
            pole="dzien",
        )
    if dzien < poczatek_dzialalnosci(k):
        raise Odmowa(
            "rdzen.koniec_przed_poczatkiem",
            "Koniec działalności jest przed jej początkiem.",
            "Popraw datę.",
            pole="dzien",
        )
    if dzien_zaprzestania(k) is not None:
        raise Odmowa(
            "rdzen.firma_zakonczona",
            "Koniec działalności jest już zapisany.",
            "Najpierw przywróć działalność.",
            pole="dzien",
        )


def _sprawdz_powod_formy(k: Kontekst, p: Zakoncz, *, przeksztalcenie_dozwolone: bool) -> Forma:
    """Zwraca formę firmy w dniu końca, bo od niej zależy zapis zdarzenia wykreślenia."""
    forma = k.firma.na_dzien(p.dzien).forma
    if p.powod is PowodKonca.PRZEKSZTALCENIE:
        dozwolone = przeksztalcenie_dozwolone and forma is Forma.JDG
    else:
        dozwolone = _POWOD_FORMY[forma] is p.powod
    if not dozwolone:
        raise Odmowa(
            "rdzen.koniec_zly_powod",
            "Ten powód nie pasuje do formy firmy.",
            "Wybierz powód z listy.",
            pole="powod",
        )
    return forma


def _sprawdz_powod(powod: str) -> None:
    if not powod.strip():
        raise Odmowa("rdzen.powod_pusty", "Wpisz powód przywrócenia.", "Uzupełnij pole.", pole="powod")


def _czynnosci(cechy: Cechy, dzien: date) -> tuple[tuple[CzynnoscKoncowa, str, str], ...]:
    """Kolejność czynności: najpierw spis i wykaz, potem VAT, bo VAT rozlicza towary ze spisu."""
    jdg = cechy.forma is Forma.JDG
    cywilna = cechy.forma is Forma.SPOLKA_CYWILNA
    wynik: list[tuple[CzynnoscKoncowa, str, str]] = []
    if jdg or cywilna:
        wynik.append(
            (
                CzynnoscKoncowa.WNIOSEK_CEIDG,
                _WNIOSEK_JDG if jdg else _WNIOSEK_SPOLKA_CYWILNA,
                "rdzen.zlozenie_odnotuj",
            )
        )
    if cechy.ksiega in (Ksiega.KPIR, Ksiega.EWIDENCJA_RYCZALTU):
        # Spis robi się w KPiR. W ewidencji ryczałtu nie ma operacji spisu, więc pole zostaje puste.
        operacja = "kpir.zapisz_spis" if cechy.ksiega is Ksiega.KPIR else ""
        wynik.append((CzynnoscKoncowa.SPIS_KPIR, f"Zrób spis z natury na dzień {dzien:%d.%m.%Y}.", operacja))
    if jdg or cywilna:
        wynik.append((CzynnoscKoncowa.WYKAZ_MAJATKU, _WYKAZ, "kpir.wykaz_majatku"))
    if cechy.vat is StatusVat.CZYNNY:
        wynik.append((CzynnoscKoncowa.VAT, _VAT, "vat.remanent_likwidacyjny_rozlicz"))
    if jdg or cywilna:
        wynik.append(
            (
                CzynnoscKoncowa.ZUS,
                _ZUS_JDG if jdg else _ZUS_SPOLKA_CYWILNA,
                "zus.termin_zgloszenia_pokaz",
            )
        )
    wynik.append((CzynnoscKoncowa.OSTATNIE_ROZLICZENIA, _OSTATNIE_ROZLICZENIA[cechy.forma], ""))
    if cywilna or cechy.forma is Forma.SPOLKA_ZOO:
        wynik.append((CzynnoscKoncowa.MIEJSCE_KSIAG, _MIEJSCE_KSIAG, "ordynacja.miejsce_ksiag"))
    return tuple(wynik)


_OSTATNIE_ROZLICZENIA: dict[Forma, str] = {
    Forma.JDG: "Zapłać ostatnią zaliczkę i złóż zeznanie roczne.",
    Forma.SPOLKA_CYWILNA: "PIT za rok zakończenia rozliczają wspólnicy w swoich zeznaniach.",
    Forma.SPOLKA_ZOO: "Rozlicz CIT i złóż ostatnie sprawozdanie.",
}


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
