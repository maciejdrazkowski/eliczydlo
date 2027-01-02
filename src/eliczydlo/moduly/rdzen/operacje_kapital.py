"""Operacje kapitału zakładowego i kontroli wypłat wspólnikom: kapitał początkowy, jego cofnięcie i sprawdzenie wypłaty.

Żadnych reguł i SQL. Operacje tylko wołają usługę.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_kapital as usluga
from eliczydlo.moduly.rdzen.dane_kapital import (
    PodgladKapitalu,
    SprawdzWyplate,
    TytulWyplatyZUdzialu,
    WycofajKapitalPoczatkowy,
    ZapisanyKapital,
    ZapiszKapitalPoczatkowy,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
)
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_TYTULU: tuple[tuple[TytulWyplatyZUdzialu, str], ...] = (
    (TytulWyplatyZUdzialu.DYWIDENDA, "Dywidenda"),
    (TytulWyplatyZUdzialu.ZALICZKA, "Zaliczka na dywidendę"),
    (TytulWyplatyZUdzialu.ZWROT_DOPLAT, "Zwrot dopłat"),
    (TytulWyplatyZUdzialu.ZA_UMORZENIE, "Wypłata za umorzenie udziałów"),
    (TytulWyplatyZUdzialu.ZWROT_WKLADU, "Zwrot wkładu"),
    (TytulWyplatyZUdzialu.ODSETKI_OD_WKLADU, "Odsetki od wkładu"),
    (TytulWyplatyZUdzialu.ODSETKI_OD_UDZIALU, "Odsetki od udziału"),
    (TytulWyplatyZUdzialu.INNY_Z_UDZIALU, "Inny tytuł związany z udziałem"),
)


def _zdanie_zapisu(w: ZapisanyKapital) -> str:
    return f"Kapitał zakładowy od {w.dzien:%d.%m.%Y} wynosi {kwota_tekst(w.kapital)} zł."


def _zdanie_wycofania(_w: None) -> str:
    return "Wpis kapitału wycofano."


def _zdanie_wyplaty(w: Obliczenie) -> str:
    po_wyplacie = w.kwota("po_wyplacie").wartosc
    return f"Wypłatę można wykonać. Po wypłacie w spółce zostanie {kwota_tekst(po_wyplacie)} zł."


def _pytanie(p: PodgladKapitalu) -> str:
    return " ".join(p.skutki)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaKapitalu = (
    Operacja[ZapiszKapitalPoczatkowy, ZapisanyKapital, Never, PodgladKapitalu]
    | Operacja[WycofajKapitalPoczatkowy, None, Never, PodgladKapitalu]
    | Operacja[SprawdzWyplate, Obliczenie, Never, Never]
)

OPERACJE_KAPITALU: tuple[OperacjaKapitalu, ...] = (
    Operacja(
        klucz="rdzen.kapital_poczatkowy_zapisz",
        nazwa="Kapitał zakładowy na dzień",
        opis="Kapitał spółki z o.o. z KRS albo z umowy, od podanego dnia. Nowy wpis zastępuje go w liczeniu, a wycofany zostaje w historii.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszKapitalPoczatkowy,
        wykonaj=usluga.zapisz_kapital_poczatkowy,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień stanu"),
            PoleWejscia(nazwa="kapital", etykieta="Kapitał zakładowy w złotych z groszami"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wycofaj wpis kapitału.",
        cofa_operacja=CofaOperacja(
            operacja="rdzen.kapital_poczatkowy_wycofaj",
            pole_polecenia="id",
            pole_wyniku="id",
        ),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_zapisz_kapital_poczatkowy,
            pytanie=_pytanie,
            dane=(),
            przycisk="Zapisz kapitał",
        ),
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.kapital_poczatkowy_wycofaj",
        nazwa="Wycofaj kapitał na dzień",
        opis="Wpis kapitału przestaje się liczyć. Wpis zostaje w historii z powodem.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajKapitalPoczatkowy,
        wykonaj=usluga.wycofaj_kapital_poczatkowy,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer wpisu kapitału"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
        cofniecie="Zapisz kapitał ponownie.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_wycofaj_kapital_poczatkowy,
            pytanie=_pytanie,
            dane=(),
            przycisk="Wycofaj wpis",
        ),
    ),
    Operacja(
        klucz="rdzen.wyplata_sprawdz",
        nazwa="Sprawdź wypłatę wspólnikowi",
        opis="Czy wypłata z kapitału albo z udziału jest dozwolona. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzWyplate,
        wykonaj=usluga.sprawdz_wyplate,
        pola=(
            PoleWejscia(nazwa="tytul", etykieta="Tytuł wypłaty", nazwy=_NAZWY_TYTULU),
            PoleWejscia(nazwa="dzien", etykieta="Dzień wypłaty"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota wypłaty w złotych z groszami"),
            PoleWejscia(nazwa="aktywa_netto", etykieta="Aktywa netto spółki w złotych z groszami"),
            PoleWejscia(
                nazwa="zobowiazania_splacone",
                etykieta="Zobowiązania spółki spłacone, przy podziale majątku",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wyplaty),
        menu=Menu("Firma", 75),
        dzien=lambda p: p.dzien,
    ),
)
