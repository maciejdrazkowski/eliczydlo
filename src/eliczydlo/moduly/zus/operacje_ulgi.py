"""Operacje ulg składek właściciela: ulga na start i składki preferencyjne, Mały ZUS Plus i rezygnacja z niego."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_mzp, usluga_ulgi
from eliczydlo.moduly.zus.dane_kartoteka import RodzajUlgi, SkutekZapisu, WynikZapisu
from eliczydlo.moduly.zus.dane_mzp import FormaPoprzedniegoRoku, UstalMzp, WynikMzp, ZrezygnujZMzp
from eliczydlo.moduly.zus.dane_ulgi import ZapiszUlge
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst

_ROLE_ULG = (Rola.WLASCICIEL, Rola.WSPOLNIK, Rola.OSOBA_WSPOLPRACUJACA)

_NAZWY_RODZAJU_ULGI = (
    (RodzajUlgi.ULGA_NA_START, "Ulga na start"),
    (RodzajUlgi.PREFERENCYJNE, "Składki preferencyjne"),
    (RodzajUlgi.MZP, "Mały ZUS Plus"),
)
_NAZWY_FORMY = (
    (FormaPoprzedniegoRoku.SKALA, "Skala"),
    (FormaPoprzedniegoRoku.LINIOWY, "Podatek liniowy"),
    (FormaPoprzedniegoRoku.RYCZALT, "Ryczałt"),
    (FormaPoprzedniegoRoku.KARTA, "Karta podatkowa"),
)

_DANE_POTWIERDZENIA = (
    KolumnaWyniku(nazwa="przed", naglowek="Było"),
    KolumnaWyniku(nazwa="po", naglowek="Będzie"),
    KolumnaWyniku(nazwa="do_korekty", naglowek="Do korekty"),
    KolumnaWyniku(nazwa="uwagi", naglowek="Uwagi"),
)


def _wybory_osob(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple((str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola in _ROLE_ULG)


def _zdanie_ulgi(w: WynikZapisu) -> str:
    return f"Zapisano ulgę (wpis {w.id})."


def _pytanie_ulgi(p: SkutekZapisu) -> str:
    return f"Zapisać ulgę? Było: {p.przed}. Będzie: {p.po}."


def _zdanie_mzp(w: WynikMzp) -> str:
    return f"Podstawa Małego ZUS Plus za rok: {kwota_tekst(w.podstawa)} zł."


def _pytanie_mzp(p: WynikMzp) -> str:
    return f"Zapisać podstawę Małego ZUS Plus {kwota_tekst(p.podstawa)} zł?"


type OperacjaUlgi = (
    Operacja[ZapiszUlge, WynikZapisu, Never, SkutekZapisu]
    | Operacja[UstalMzp, WynikMzp, Never, WynikMzp]
    | Operacja[ZrezygnujZMzp, WynikZapisu, Never, SkutekZapisu]
)

OPERACJE: tuple[OperacjaUlgi, ...] = (
    Operacja(
        klucz="zus.ulga_zapisz",
        nazwa="Ulga na start albo preferencje",
        opis="Zapisuje ulgę na start albo składki preferencyjne od początku działalności, z końcem liczonym przez reguły.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszUlge,
        wykonaj=usluga_ulgi.zapisz_ulge,
        pola=(
            PoleWejscia(
                nazwa="id", etykieta="Numer wpisu do poprawki", nieobowiazkowe=True,
                podpowiedz="Puste przy nowej ulgi, numer istniejącego wpisu przy poprawce.",
            ),
            PoleWejscia(nazwa="okres_id", etykieta="Numer okresu ubezpieczenia"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj ulgi", nazwy=_NAZWY_RODZAJU_ULGI),
            PoleWejscia(nazwa="od", etykieta="Od"),
            PoleWejscia(nazwa="do", etykieta="Do", nieobowiazkowe=True, podpowiedz="Puste, gdy ulga trwa do końca."),
            PoleWejscia(nazwa="poczatek_dzialalnosci", etykieta="Początek działalności"),
            PoleWejscia(nazwa="pierwsza_dzialalnosc", etykieta="Pierwsza działalność", nieobowiazkowe=True),
            PoleWejscia(nazwa="koniec_poprzedniej", etykieta="Koniec poprzedniej działalności", nieobowiazkowe=True),
            PoleWejscia(nazwa="byly_pracodawca", etykieta="Praca dla byłego pracodawcy", nieobowiazkowe=True),
            PoleWejscia(nazwa="rolnik_art_5a", etykieta="Ubezpieczenie rolnicze art. 5a", nieobowiazkowe=True),
            PoleWejscia(nazwa="podstawa_prawna", etykieta="Podstawa prawna", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_ulgi),
        cofniecie="Popraw wpis albo go wycofaj z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_ulgi.podglad_zapisz_ulge,
            pytanie=_pytanie_ulgi,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zapisz ulgę",
        ),
    ),
    Operacja(
        klucz="zus.mzp_ustal",
        nazwa="Mały ZUS Plus: podstawa za rok",
        opis="Ustala podstawę Małego ZUS Plus za rok z części roku poprzedniego i zapisuje okno ulgi.",
        skutek=Skutek.ZAPIS,
        polecenie=UstalMzp,
        wykonaj=usluga_mzp.ustal_mzp,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Właściciel", wybory=_wybory_osob),
            PoleWejscia(nazwa="od", etykieta="Pierwszy miesiąc", podpowiedz="Zwykle styczeń."),
            PoleWejscia(
                nazwa="czesci",
                etykieta="Części roku poprzedniego",
                pozycje=(
                    PoleWejscia(nazwa="forma", etykieta="Forma opodatkowania", nazwy=_NAZWY_FORMY),
                    PoleWejscia(nazwa="przychod", etykieta="Przychód"),
                    PoleWejscia(nazwa="dochod", etykieta="Dochód", nieobowiazkowe=True),
                    PoleWejscia(nazwa="skladki_w_kosztach", etykieta="Składki w kosztach", nieobowiazkowe=True),
                ),
            ),
            PoleWejscia(nazwa="karta_ze_zwolnieniem_vat", etykieta="Karta ze zwolnieniem z VAT"),
            PoleWejscia(nazwa="inna_dzialalnosc_w_poprzednim_roku", etykieta="Inna działalność w poprzednim roku"),
            PoleWejscia(nazwa="praca_dla_bylego_pracodawcy", etykieta="Praca dla byłego pracodawcy"),
            PoleWejscia(nazwa="pierwsza_dzialalnosc", etykieta="Pierwsza działalność", nieobowiazkowe=True),
            PoleWejscia(nazwa="koniec_poprzedniej", etykieta="Koniec poprzedniej działalności", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_mzp),
        cofniecie="Cofnij wpis na rok z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_mzp.podglad_ustal_mzp,
            pytanie=_pytanie_mzp,
            dane=(
                KolumnaWyniku(nazwa="podstawa", naglowek="Podstawa"),
                KolumnaWyniku(nazwa="do_korekty", naglowek="Do korekty"),
                KolumnaWyniku(nazwa="uwagi", naglowek="Uwagi"),
            ),
            przycisk="Zapisz podstawę",
        ),
    ),
    Operacja(
        klucz="zus.mzp_zrezygnuj",
        nazwa="Rezygnacja z Małego ZUS Plus",
        opis="Zamyka okno Małego ZUS Plus od miesiąca rezygnacji, a okno zaczynające się w tym miesiącu wycofuje.",
        skutek=Skutek.ZAPIS,
        polecenie=ZrezygnujZMzp,
        wykonaj=usluga_mzp.zrezygnuj_z_mzp,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Właściciel", wybory=_wybory_osob),
            PoleWejscia(nazwa="miesiac", etykieta="Od miesiąca", podpowiedz="Pierwszy miesiąc bez Małego ZUS Plus."),
        ),
        wynik=WynikKarta(zdanie=_zdanie_ulgi),
        cofniecie="Cofnij wpis na rok z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_mzp.podglad_zrezygnuj_z_mzp,
            pytanie=_pytanie_ulgi,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zrezygnuj z Małego ZUS Plus",
        ),
    ),
)

