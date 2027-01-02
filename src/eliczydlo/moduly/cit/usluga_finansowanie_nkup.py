"""Usługa odsetek, długu na kapitał i odpisu należności CIT: ujęcie kosztów niepodatkowych jako różnic.

Polecenia są płaskie, bo silnik operacji zagnieżdża tylko `tuple[X, ...]`. Składanie danych reguł z poleceń jest w
`_dane_*`, w jednym miejscu. Ujęcie liczy regułę i zapisuje różnice przez `dodaj_roznice` w jednej transakcji.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit import baza_roznice
from eliczydlo.moduly.cit.dane_finansowanie_nkup import (
    CelDlugu,
    DaneDluguNaKapital,
    DaneOdpisuNaleznosci,
    DaneOdsetek,
    PrzeslankaNiesciagalnosci,
    UjmijDlugNaKapital,
    UjmijOdpisNaleznosci,
    UjmijOdsetki,
    ZaplacOdsetki,
)
from eliczydlo.moduly.cit.dane_roznice import (
    CharakterRoznicy,
    DodajRoznice,
    KategoriaNkup,
    RodzajRoznicy,
    ZapisanaRoznica,
    ZrodloPrzychodow,
)
from eliczydlo.moduly.cit.reguly_finansowanie_nkup import (
    WYBOR_DLUGU_NA_KAPITAL,
    WYBOR_ODPISU_NALEZNOSCI,
    WYBOR_ODSETEK,
)
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy
from eliczydlo.moduly.cit.usluga_roznice import dodaj_roznice
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.odsetki_trwale",)

# Przepis o kolejnym finansowaniu przed 2027 rokiem jest niejasny, więc użytkownik ma to zobaczyć przy zapisie.
_UWAGA_NIEJASNE = (
    "Przepis o kolejnym finansowaniu przed 2027 rokiem jest niejasny. "
    "Program liczy go tak jak po zmianie. Sprawdź to z księgowym."
)


def _dane_odsetek(p: UjmijOdsetki) -> DaneOdsetek:
    return DaneOdsetek(
        naliczone=p.naliczone,
        zaplacone=p.zaplacone,
        umorzone=p.umorzone,
        od_wlasnego_kapitalu=p.od_wlasnego_kapitalu,
    )


def _dane_dlugu(poczatek_roku: date, p: UjmijDlugNaKapital) -> DaneDluguNaKapital:
    return DaneDluguNaKapital(
        poczatek_roku=poczatek_roku,
        koszty=p.koszty,
        cel=p.cel,
        kapital_calkowity=p.kapital_calkowity,
        kapital_na_cel=p.kapital_na_cel,
        od_powiazanego=p.od_powiazanego,
        od_banku_ue=p.od_banku_ue,
        nabycie_niepowiazanego=p.nabycie_niepowiazanego,
        kontynuacja_dzialalnosci=p.kontynuacja_dzialalnosci,
        kolejne_finansowanie=p.kolejne_finansowanie,
        niesplacony_pierwotny=p.niesplacony_pierwotny,
    )


def _dane_odpisu(p: UjmijOdpisNaleznosci) -> DaneOdpisuNaleznosci:
    return DaneOdpisuNaleznosci(
        odpis=p.odpis,
        naleznosc=p.naleznosc,
        w_przychodach_naleznych=p.w_przychodach_naleznych,
        przeslanka=p.przeslanka,
        uzasadnienie=p.uzasadnienie,
    )


def _policz[D](k: Kontekst, wybor: Wybor[D], dane: D, dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _ujmij(
    k: Kontekst,
    *,
    kategoria: KategoriaNkup,
    charakter: CharakterRoznicy,
    kwota: Decimal,
    zrodlo: ZrodloPrzychodow,
    dzien: date,
    opis: str,
    dekret_id: int | None,
) -> ZapisanaRoznica:
    return dodaj_roznice(
        k,
        DodajRoznice(
            rodzaj=RodzajRoznicy.NKUP,
            zrodlo=zrodlo,
            kategoria=kategoria,
            charakter=charakter,
            data_ujecia=dzien,
            kwota=kwota,
            opis=opis,
            dekret_id=dekret_id,
        ),
    )


def ujmij_odsetki(k: Kontekst, p: UjmijOdsetki) -> tuple[ZapisanaRoznica, ...]:
    """Odsetki niezapłacone: do uznania przy zapłacie i trwałe. Od własnego kapitału jest tylko część trwała."""
    wynik = _policz(k, WYBOR_ODSETEK, _dane_odsetek(p), p.dzien)
    do_uznania = wynik.kwota("do_uznania").wartosc
    trwale = wynik.kwota("trwale").wartosc
    kategoria_trwale = KategoriaNkup.KAPITAL_WLASNY if p.od_wlasnego_kapitalu else KategoriaNkup.ODSETKI_NIEZAPLACONE
    zapisane: list[ZapisanaRoznica] = []
    with transakcja(k.conn):
        if do_uznania > 0:
            zapisane.append(
                _ujmij(
                    k,
                    kategoria=KategoriaNkup.ODSETKI_NIEZAPLACONE,
                    charakter=CharakterRoznicy.PRZEJSCIOWY,
                    kwota=do_uznania,
                    zrodlo=p.zrodlo,
                    dzien=p.dzien,
                    opis=p.opis,
                    dekret_id=p.dekret_id,
                )
            )
        if trwale > 0:
            zapisane.append(
                _ujmij(
                    k,
                    kategoria=kategoria_trwale,
                    charakter=CharakterRoznicy.TRWALY,
                    kwota=trwale,
                    zrodlo=p.zrodlo,
                    dzien=p.dzien,
                    opis=p.opis,
                    dekret_id=p.dekret_id,
                )
            )
    return tuple(zapisane)


def zaplac_odsetki(k: Kontekst, p: ZaplacOdsetki) -> tuple[ZapisanaRoznica, ...]:
    """Zapłata odsetek do uznania: koszt podatkowy spoza ksiąg w dniu zapłaty, także w późniejszym roku."""
    pierwotna = baza_roznice.wczytaj(k.conn, p.roznica_id)
    if pierwotna is None or pierwotna.cofnieta:
        raise Odmowa(
            kod="cit.roznica_nieznana",
            komunikat="Nie ma czynnej różnicy o tym numerze.",
            co_dalej="Wybierz różnicę z listy.",
            pole="roznica_id",
        )
    if pierwotna.rodzaj is not RodzajRoznicy.NKUP or pierwotna.kategoria is not KategoriaNkup.ODSETKI_NIEZAPLACONE:
        raise Odmowa(
            kod="cit.roznica_kategoria",
            komunikat="To nie jest różnica z odsetkami naliczonymi i niezapłaconymi.",
            co_dalej="Wybierz różnicę z odsetkami z listy.",
            pole="roznica_id",
        )
    if pierwotna.charakter is CharakterRoznicy.TRWALY:
        raise Odmowa(
            kod="cit.odsetki_trwale",
            komunikat="Umorzone odsetki i odsetki od własnego kapitału nie stają się kosztem.",
            co_dalej="Wybierz odsetki naliczone i niezapłacone.",
            pole="roznica_id",
        )
    if p.kwota == 0:
        return ()
    with transakcja(k.conn):
        zapis = dodaj_roznice(
            k,
            DodajRoznice(
                rodzaj=RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG,
                zrodlo=pierwotna.zrodlo,
                kategoria=pierwotna.kategoria,
                data_ujecia=p.dzien,
                kwota=p.kwota,
                opis=f"Zapłata odsetek: {pierwotna.opis}",
                dotyczy_id=p.roznica_id,
            ),
        )
    return (zapis,)


def ujmij_dlug_na_kapital(k: Kontekst, p: UjmijDlugNaKapital) -> tuple[ZapisanaRoznica, ...]:
    """Koszt długu na nabycie spółki albo na transakcję kapitałową, w udziale kapitału na cel."""
    poczatek_roku = rok_podatkowy(k, p.dzien).od
    wynik = _policz(k, WYBOR_DLUGU_NA_KAPITAL, _dane_dlugu(poczatek_roku, p), p.dzien)
    nkup = wynik.kwota("nkup").wartosc
    if nkup <= 0:
        return ()
    kategoria = (
        KategoriaNkup.DLUG_NA_NABYCIE_SPOLKI if p.cel is CelDlugu.NABYCIE_SPOLKI else KategoriaNkup.DLUG_NA_KAPITAL
    )
    with transakcja(k.conn):
        zapis = _ujmij(
            k,
            kategoria=kategoria,
            charakter=CharakterRoznicy.TRWALY,
            kwota=nkup,
            zrodlo=p.zrodlo,
            dzien=p.dzien,
            opis=p.opis,
            dekret_id=p.dekret_id,
        )
    if wynik.ustalenie("niejasne").wartosc is True:
        zapis = replace(zapis, uwagi=(*zapis.uwagi, _UWAGA_NIEJASNE))
    return (zapis,)


def ujmij_odpis_naleznosci(k: Kontekst, p: UjmijOdpisNaleznosci) -> tuple[ZapisanaRoznica, ...]:
    """Odpis należności: bez uprawdopodobnienia przejściowy, z uprawdopodobnieniem trwały w części ponad przychód."""
    wynik = _policz(k, WYBOR_ODPISU_NALEZNOSCI, _dane_odpisu(p), p.dzien)
    nkup = wynik.kwota("nkup").wartosc
    if nkup <= 0:
        return ()
    charakter = (
        CharakterRoznicy.PRZEJSCIOWY if p.przeslanka is PrzeslankaNiesciagalnosci.BRAK else CharakterRoznicy.TRWALY
    )
    with transakcja(k.conn):
        zapis = _ujmij(
            k,
            kategoria=KategoriaNkup.ODPIS_NALEZNOSCI,
            charakter=charakter,
            kwota=nkup,
            zrodlo=p.zrodlo,
            dzien=p.dzien,
            opis=p.opis,
            dekret_id=p.dekret_id,
        )
    return (zapis,)
