"""Zamiana typów silnika na typy widoku. Kwoty, stawki i daty wchodzą tu już jako napisy z przepisów."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import date

from eliczydlo.silnik.kwoty import wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.podstawa import Podstawa, Przepisy
from eliczydlo.silnik.slad import Kwota, Ustalenie
from eliczydlo.silnik.warianty import WynikWariantu
from eliczydlo.strona.widok import (
    Brak,
    Czynnosc,
    Formularz,
    Komunikat,
    Para,
    Pole,
    PrzepisWidoku,
    Sekcja,
    SladWidoku,
    TabelaPol,
    Ton,
    UstalenieWidoku,
    WariantWidoku,
    WymaganaZgoda,
)

# Data w tekście ma format polski, taki sam jak w zastrzeżeniu pod wynikiem
_FORMAT_DATY = "%d.%m.%Y"
# Kod odmowy, gdy jednostka aktu nie ma treści na dany dzień; to nie błąd, a pusta treść
_BRAK_BRZMIENIA = "przepisy.brak_brzmienia"


def komunikat_z_odmowy(o: OpisOdmowy, czynnosc: Czynnosc | None = None) -> Komunikat:
    return Komunikat(
        ton=Ton.BLAD,
        co_sie_stalo=o.komunikat,
        co_dalej=o.co_dalej,
        czynnosc=czynnosc,
        kod=o.kod,
        przepisy=tuple(przepis_widoku(p) for p in o.przepisy),
    )


def formularz_z_odmowa(
    f: Formularz, odmowy: tuple[OpisOdmowy, ...], zgody: tuple[WymaganaZgoda, ...] = ()
) -> tuple[Formularz, Komunikat]:
    if not odmowy:
        raise ValueError("Formularz z odmową wymaga co najmniej jednej odmowy.")
    etykiety = _etykiety_pol(f)
    dostepne_zgody = {zgoda.klucz: zgoda for zgoda in zgody}
    bledy: dict[str, str] = {}
    odmowy_zgod: dict[str, OpisOdmowy] = {}
    for odmowa in odmowy:
        pole = odmowa.pole
        if pole is None:
            continue
        if pole in etykiety:
            bledy.setdefault(pole, odmowa.komunikat)
        elif pole in dostepne_zgody:
            odmowy_zgod.setdefault(pole, odmowa)
    czesci = tuple(_z_bledami(czesc, bledy) for czesc in f.czesci)
    zgody_formularza = {zgoda.klucz: zgoda for zgoda in f.zgody}
    for klucz, odmowa in odmowy_zgod.items():
        zgody_formularza[klucz] = replace(
            dostepne_zgody[klucz],
            ostrzezenie=odmowa.komunikat,
            przepisy=tuple(przepis_widoku(p) for p in odmowa.przepisy),
        )
    # Górny komunikat niesie całą treść odmów, także tych przypisanych do pól, żeby żadna nie zginęła
    komunikat = Komunikat(
        ton=Ton.BLAD,
        co_sie_stalo=_polacz(o.komunikat for o in odmowy),
        co_dalej=_polacz(o.co_dalej for o in odmowy),
        kod=_polacz((o.kod for o in odmowy), ", "),
        przepisy=tuple(dict.fromkeys(przepis_widoku(p) for o in odmowy for p in o.przepisy)),
        pola=tuple(Brak(etykieta=etykiety[klucz], klucz=klucz) for klucz in bledy),
    )
    return replace(f, czesci=czesci, zgody=tuple(zgody_formularza.values())), komunikat


def slad_widoku(k: Kwota, dzien: date, przepisy: Przepisy, ustalenia: tuple[Ustalenie, ...] = ()) -> SladWidoku:
    return SladWidoku(
        klucz=k.klucz,
        nazwa=k.nazwa,
        wartosc=wartosc_tekst(k.wartosc, k.jednostka),
        wzor=k.wzor,
        skladniki=tuple(slad_widoku(s, dzien, przepisy) for s in k.skladniki),
        przepisy=tuple(przepis_widoku(p, dzien, przepisy) for p in k.przepisy),
        ustalenia=tuple(_ustalenie_widoku(u, dzien, przepisy) for u in ustalenia),
    )


def wariant_widoku(w: WynikWariantu, klucze: tuple[str, ...]) -> WariantWidoku:
    if w.odmowa is not None:
        return WariantWidoku(kod=w.wariant.kod, nazwa=w.wariant.nazwa, skutki=(), odmowa=w.odmowa.komunikat)
    if w.obliczenie is None:
        raise ValueError(f"Wariant {w.wariant.kod} nie ma ani obliczenia, ani odmowy.")
    skutki = tuple(_para(w.obliczenie.kwota(klucz)) for klucz in klucze)
    return WariantWidoku(kod=w.wariant.kod, nazwa=w.wariant.nazwa, skutki=skutki)


def przepis_widoku(p: Podstawa, dzien: date | None = None, przepisy: Przepisy | None = None) -> PrzepisWidoku:
    nazwa = f"{p.jednostka}, {p.eli}"
    if przepisy is None:
        return PrzepisWidoku(nazwa=nazwa)
    if dzien is None:
        raise ValueError(f"Treść przepisu {nazwa} czyta się na dany dzień, a dnia nie podano.")
    try:
        brzmienie = przepisy.brzmienie(p, dzien)
    except Odmowa as odmowa:
        if odmowa.kod != _BRAK_BRZMIENIA:
            raise
        return PrzepisWidoku(nazwa=nazwa)
    return PrzepisWidoku(
        nazwa=nazwa,
        tresc=brzmienie.tresc,
        stan_prawny=brzmienie.stan_prawny.strftime(_FORMAT_DATY),
    )


def _ustalenie_widoku(u: Ustalenie, dzien: date, przepisy: Przepisy) -> UstalenieWidoku:
    return UstalenieWidoku(
        nazwa=u.nazwa,
        wartosc=_tekst_ustalenia(u.wartosc),
        opis=u.opis,
        przepisy=tuple(przepis_widoku(p, dzien, przepisy) for p in u.przepisy),
    )


def _tekst_ustalenia(wartosc: date | bool | str) -> str:
    if isinstance(wartosc, bool):
        return "tak" if wartosc else "nie"
    if isinstance(wartosc, date):
        return wartosc.strftime(_FORMAT_DATY)
    return wartosc


def _para(k: Kwota) -> Para:
    return Para(etykieta=k.nazwa, wartosc=wartosc_tekst(k.wartosc, k.jednostka))


def _polacz(teksty: Iterable[str], rozdzielnik: str = " ") -> str:
    # Ten sam tekst z kilku odmów wpisuje się raz
    return rozdzielnik.join(dict.fromkeys(tekst for tekst in teksty if tekst))


def _etykiety_pol(f: Formularz) -> dict[str, str]:
    etykiety: dict[str, str] = {}
    for czesc in f.czesci:
        if isinstance(czesc, Sekcja):
            pola: tuple[Pole, ...] = czesc.pola
        else:
            pola = tuple(p for w in czesc.wiersze for p in (*w.pola, *w.druga_linia))
        for pole in pola:
            etykiety[pole.klucz] = pole.etykieta
    return etykiety


def _z_bledami(czesc: Sekcja | TabelaPol, bledy: dict[str, str]) -> Sekcja | TabelaPol:
    if isinstance(czesc, Sekcja):
        if not any(pole.klucz in bledy for pole in czesc.pola):
            return czesc
        # Błąd przy polu w zwiniętej sekcji musi być widoczny, więc sekcja się rozwija
        return replace(czesc, pola=tuple(_pole_z_bledem(p, bledy) for p in czesc.pola), zwinieta=False)
    wiersze = tuple(
        replace(
            wiersz,
            pola=tuple(_pole_z_bledem(p, bledy) for p in wiersz.pola),
            druga_linia=tuple(_pole_z_bledem(p, bledy) for p in wiersz.druga_linia),
        )
        for wiersz in czesc.wiersze
    )
    return replace(czesc, wiersze=wiersze)


def _pole_z_bledem(pole: Pole, bledy: dict[str, str]) -> Pole:
    if pole.klucz not in bledy:
        return pole
    return replace(pole, blad=bledy[pole.klucz])
