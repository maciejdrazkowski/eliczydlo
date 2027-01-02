"""Operacje stawek podatków lokalnych: podatek za rok z pozycji, obowiązek, kategoria pojazdu i opłata targowa.

Wszystkie operacje tylko odczytują. Wynik pokazuje kwotę, termin albo kategorię i to, co program dopisał jako uwagę.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_stawki_lokalne
from eliczydlo.moduly.rdzen.dane_podatek_lokalny import PodatekLokalny
from eliczydlo.moduly.rdzen.dane_stawki_lokalne import (
    Kategoria,
    PoliczLokalny,
    PoliczOplateTargowa,
    Sklada,
    SprawdzMase,
    SprawdzObowiazek,
    WynikStawkiLokalnej,
    ZdarzenieLokalne,
)
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.slad import Obliczenie

_EKRAN_LICZENIA = "/podatki/lokalne/licz"

_NAZWY_PODATKU: Nazwy = (
    (PodatekLokalny.NIERUCHOMOSCI, "Nieruchomości"),
    (PodatekLokalny.SRODKI_TRANSPORTOWE, "Środki transportowe"),
)
_NAZWY_ZDARZENIA: Nazwy = (
    (ZdarzenieLokalne.POWSTANIE, "Powstanie obowiązku"),
    (ZdarzenieLokalne.ZAKONCZENIE_BUDOWY, "Zakończenie budowy albo użytkowanie przed wykończeniem"),
    (ZdarzenieLokalne.ZMIANA, "Zmiana"),
    (ZdarzenieLokalne.USTANIE, "Ustanie obowiązku"),
)
_NAZWY_SKLADY: Nazwy = (
    (Sklada.INFORMACJE, "Informacja (IN-1)"),
    (Sklada.DEKLARACJE, "Deklaracja (DN-1 albo DT-1)"),
)
_NAZWY_KATEGORII: Nazwy = (
    (Kategoria.GRUNTY_DZIALALNOSC, "Grunty związane z działalnością gospodarczą"),
    (Kategoria.GRUNTY_POD_WODAMI, "Grunty pod wodami (hektary)"),
    (Kategoria.GRUNTY_POZOSTALE, "Pozostałe grunty"),
    (Kategoria.GRUNTY_REWITALIZACJA, "Grunty niezabudowane w obszarze rewitalizacji"),
    (Kategoria.BUDYNKI_MIESZKALNE, "Budynki mieszkalne"),
    (Kategoria.BUDYNKI_DZIALALNOSC, "Budynki związane z działalnością gospodarczą"),
    (Kategoria.BUDYNKI_MATERIAL_SIEWNY, "Budynki do obrotu kwalifikowanym materiałem siewnym"),
    (Kategoria.BUDYNKI_ZDROWIE, "Budynki zajęte na świadczenia zdrowotne"),
    (Kategoria.BUDYNKI_POZOSTALE, "Pozostałe budynki"),
    (Kategoria.BUDOWLE_DZIALALNOSC, "Budowle (wartość w złotych)"),
    (Kategoria.CIEZAROWY_DO_5_5, "Ciężarowy powyżej 3,5 t do 5,5 t"),
    (Kategoria.CIEZAROWY_DO_9, "Ciężarowy powyżej 5,5 t do 9 t"),
    (Kategoria.CIEZAROWY_PONIZEJ_12, "Ciężarowy powyżej 9 t do 12 t"),
    (Kategoria.CIEZAROWY_OD_12, "Ciężarowy 12 t i więcej"),
    (Kategoria.CIAGNIK_PONIZEJ_12, "Ciągnik poniżej 12 t"),
    (Kategoria.CIAGNIK_DO_36, "Ciągnik do 36 t włącznie"),
    (Kategoria.CIAGNIK_PONAD_36, "Ciągnik powyżej 36 t"),
    (Kategoria.PRZYCZEPA_PONIZEJ_12, "Przyczepa lub naczepa poniżej 12 t"),
    (Kategoria.PRZYCZEPA_DO_36, "Przyczepa lub naczepa do 36 t włącznie"),
    (Kategoria.PRZYCZEPA_PONAD_36, "Przyczepa lub naczepa powyżej 36 t"),
    (Kategoria.AUTOBUS_PONIZEJ_22, "Autobus poniżej 22 miejsc"),
    (Kategoria.AUTOBUS_OD_22, "Autobus 22 miejsca i więcej"),
)
_NAZWY_KATEGORII_MASY: dict[str, str] = {
    "bez_podatku": "do 3,5 t włącznie, bez podatku",
    "ciezarowy_do_5_5": "powyżej 3,5 t do 5,5 t włącznie",
    "ciezarowy_do_9": "powyżej 5,5 t do 9 t włącznie",
    "ciezarowy_ponizej_12": "powyżej 9 t do 12 t",
    "ciezarowy_od_12": "12 t i więcej",
}

_POLA_PRZEDMIOTU = (
    PoleWejscia("nazwa", "Nazwa pozycji"),
    PoleWejscia("kategoria", "Kategoria", nazwy=_NAZWY_KATEGORII),
    PoleWejscia("podstawa", "Powierzchnia, wartość albo liczba pojazdów"),
    PoleWejscia("stawka", "Stawka z uchwały gminy"),
    PoleWejscia("od", "Pierwszy dzień obowiązku", "Puste: od początku roku.", nieobowiazkowe=True),
    PoleWejscia("do", "Ostatni dzień obowiązku", "Puste: do końca roku.", nieobowiazkowe=True),
)


def _wartosc(obliczenie: Obliczenie, klucz: str) -> date | bool | str | None:
    for ustalenie in obliczenie.ustalenia:
        if ustalenie.klucz == klucz:
            return ustalenie.wartosc
    return None


def _zdanie_podatku(w: WynikStawkiLokalnej) -> str:
    kwota = "Podatek nie ma kwoty." if w.kwota is None else f"Podatek za rok wynosi {wartosc_tekst(w.kwota, Jednostka.ZL)}."
    return " ".join((kwota, *w.uwagi))


def _zdanie_obowiazku(w: WynikStawkiLokalnej) -> str:
    zloz_do = _wartosc(w.obliczenie, "zloz_do")
    if not isinstance(zloz_do, date):
        return "Nie ma terminu składania."
    return f"Złożyć do {zloz_do:%d.%m.%Y}."


def _zdanie_masy(w: WynikStawkiLokalnej) -> str:
    kategoria = _wartosc(w.obliczenie, "kategoria")
    opis = _NAZWY_KATEGORII_MASY.get(kategoria, "") if isinstance(kategoria, str) else ""
    if _wartosc(w.obliczenie, "opodatkowany") is False:
        return f"Pojazd {opis}: nie podlega podatkowi."
    return f"Pojazd: {opis}."


def _zdanie_oplaty(w: WynikStawkiLokalnej) -> str:
    kwota = "Opłata nie ma kwoty." if w.kwota is None else f"Opłata targowa wynosi {wartosc_tekst(w.kwota, Jednostka.ZL)}."
    return " ".join((kwota, *w.uwagi))


type OperacjaStawek = (
    Operacja[PoliczLokalny, WynikStawkiLokalnej, Never, Never]
    | Operacja[SprawdzObowiazek, WynikStawkiLokalnej, Never, Never]
    | Operacja[SprawdzMase, WynikStawkiLokalnej, Never, Never]
    | Operacja[PoliczOplateTargowa, WynikStawkiLokalnej, Never, Never]
)

OPERACJE_STAWEK_LOKALNYCH: tuple[OperacjaStawek, ...] = (
    Operacja(
        klucz="rdzen.podatek_lokalny_policz",
        nazwa="Policz podatek lokalny",
        opis="Liczy podatek za rok z pozycji: powierzchnia, wartość albo liczba pojazdów, stawka i miesiące. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PoliczLokalny,
        wykonaj=usluga_stawki_lokalne.policz_podatek_lokalny,
        ekran=_EKRAN_LICZENIA,
        pola=(
            PoleWejscia("podatek", "Podatek", nazwy=_NAZWY_PODATKU),
            PoleWejscia("rok", "Rok podatku"),
            PoleWejscia("przedmioty", "Pozycje", pozycje=_POLA_PRZEDMIOTU),
        ),
        wynik=WynikKarta(_zdanie_podatku),
    ),
    Operacja(
        klucz="rdzen.obowiazek_lokalny_sprawdz",
        nazwa="Sprawdź obowiązek podatku lokalnego",
        opis="Podaje, jaki dokument składa się i do kiedy, dla zdarzenia w danym dniu. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzObowiazek,
        wykonaj=usluga_stawki_lokalne.sprawdz_obowiazek,
        pola=(
            PoleWejscia("podatek", "Podatek", nazwy=_NAZWY_PODATKU),
            PoleWejscia("zdarzenie", "Zdarzenie", nazwy=_NAZWY_ZDARZENIA),
            PoleWejscia("dzien", "Dzień zdarzenia"),
            PoleWejscia("sklada", "Dokument", "Puste: program dobiera dokument po formie firmy.",
                        nazwy=_NAZWY_SKLADY, nieobowiazkowe=True),
        ),
        wynik=WynikKarta(_zdanie_obowiazku),
    ),
    Operacja(
        klucz="rdzen.masa_pojazdu_sprawdz",
        nazwa="Sprawdź kategorię pojazdu ciężarowego",
        opis="Przypisuje samochód ciężarowy do kategorii według dopuszczalnej masy całkowitej. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzMase,
        wykonaj=usluga_stawki_lokalne.sprawdz_mase,
        pola=(
            PoleWejscia("rok", "Rok podatku"),
            PoleWejscia("masa", "Dopuszczalna masa całkowita w tonach"),
        ),
        wynik=WynikKarta(_zdanie_masy),
    ),
    Operacja(
        klucz="rdzen.oplata_targowa_policz",
        nazwa="Policz opłatę targową",
        opis="Liczy opłatę targową za dni handlu ze stawki dziennej. Nie zaokrągla, bo opłat lokalnych nie zaokrągla się.",
        skutek=Skutek.ODCZYT,
        polecenie=PoliczOplateTargowa,
        wykonaj=usluga_stawki_lokalne.policz_oplate_targowa,
        pola=(
            PoleWejscia("dzien", "Dzień handlu"),
            PoleWejscia("stawka", "Stawka dzienna z uchwały gminy"),
            PoleWejscia("dni", "Liczba dni handlu"),
        ),
        wynik=WynikKarta(_zdanie_oplaty),
    ),
)
