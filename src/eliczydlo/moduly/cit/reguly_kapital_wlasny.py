"""Reguły kosztu dopłat i zatrzymanego zysku CIT: koszt roku i przychód ze zwrotu.

Reguły zwracają tylko kwoty i ustalenia. Zapis różnic robi usługa.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from eliczydlo.moduly.cit.dane_kapital_wlasny import DaneKosztuKapitalu, DaneZwrotuDoplaty, RodzajKapitalu
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_15CB_1,
    CIT_15CB_2,
    CIT_15CB_3,
    CIT_15CB_4,
    CIT_15CB_5,
    CIT_15CB_7,
    CIT_15CB_8,
    CIT_15CB_10,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.kapital_zwrot_ponad_kwote",)

# Przepisy o kapitale własnym brzmią tak od 17.01.2025 (DU/2025/278); od tej daty są wszystkie dane reguł.
OD = date(2025, 1, 17)
_OKNO = Okno(OD, None)
_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,))
# Odmowy form w podstawach zaczynają się od 18.03.2026, a ten wybór musi pokryć cały okres od 17.01.2025.
_BRAK_RYCZALT = replace(BRAK_RYCZALT, okno=_OKNO)
_BRAK_FORMA = replace(BRAK_FORMA, okno=_OKNO)

_PRZEPISY_KOSZTU: tuple[Podstawa, ...] = (CIT_15CB_1, CIT_15CB_2, CIT_15CB_4, CIT_15CB_10)
_OPIS_NIEJASNE_ZYSK = (
    "Przepis mówi o zwrocie dopłaty. Wypłatę zysku zatrzymanego liczy się tak samo, ostrożnie."
)
_OPIS_JASNE = "Zwrot dopłaty: przepis mówi wprost o tym przychodzie."


def _grosze(r: Rachunek, klucz: str, nazwa: str, kwota: Kwota) -> Kwota:
    # Wynik zaokrąglamy do groszy. To założenie techniczne, nie treść przepisu.
    return r.zaokraglij(klucz, nazwa, kwota, Zaokraglenie.GROSZ_OD_POLOWY, ())


def koszt_kapitalu(r: Rachunek, d: DaneKosztuKapitalu) -> Obliczenie:
    """Koszt roku: suma wkładów z numerem 1 do 3, bez pokrycia straty i bez uzasadnienia, razy stopa, najwyżej limit."""
    objete = tuple(w for numer, w in zip(d.numer_roku, d.wklady, strict=True) if 1 <= numer <= 3 and w.objety_kosztem())
    kwoty = tuple(r.dana(f"wklad.{w.id}", f"Wkład {w.id}", w.kwota, Jednostka.ZL) for w in objete)
    suma = r.suma("suma_wkladow", "Suma wkładów objętych kosztem", *kwoty, przepisy=_PRZEPISY_KOSZTU)
    stopa_referencyjna = r.dana(
        "stopa_referencyjna", "Stopa referencyjna NBP", d.stopa_referencyjna, Jednostka.ULAMEK
    )
    dodatek = r.przepis("cit.kapital_wlasny_dodatek", jako="dodatek")
    stopa = r.suma("stopa", "Stopa referencyjna z dodatkiem", stopa_referencyjna, dodatek, przepisy=(CIT_15CB_1,))
    iloczyn = r.iloczyn("iloczyn", "Suma wkładów razy stopa", suma, stopa, przepisy=(CIT_15CB_1,))
    limit = r.przepis("cit.kapital_wlasny_limit", jako="limit")
    ograniczony = r.mniejsza("koszt_bez_zaokraglenia", "Koszt nie większy niż limit", iloczyn, limit, przepisy=(CIT_15CB_3,))
    return r.wynik(_grosze(r, "koszt", "Koszt roku", ograniczony))


def zwrot_doplaty(r: Rachunek, d: DaneZwrotuDoplaty) -> Obliczenie:
    """Przychód ze zwrotu: odliczony koszt razy zwrócona część wkładu, gdy zwrot jest wcześniej niż po 3 latach."""
    kwota = r.dana("kwota", "Wniesiona kwota", d.kwota, Jednostka.ZL)
    zwrocono = r.dana("zwrocono", "Zwrócona kwota", d.zwrocono, Jednostka.ZL)
    odliczone = r.dana("odliczone_koszty", "Koszty odliczone od wkładu", d.odliczone_koszty, Jednostka.ZL)
    if r.porownaj("ponad_kwote", "Zwrot większy niż wkład", zwrocono, Relacja.WIEKSZE, kwota, (CIT_15CB_7,)):
        raise Odmowa(
            kod="cit.kapital_zwrot_ponad_kwote",
            komunikat="Zwrot jest większy niż wniesiona kwota.",
            co_dalej="Popraw kwotę zwrotu.",
            pole="zwrocono",
            przepisy=(CIT_15CB_7,),
        )
    lata = r.przepis("cit.kapital_wlasny_lata", jako="lata")
    granica = r.przesun("granica", "Koniec roku wniesienia plus 3 lata", d.koniec_roku_wniesienia, lata, (CIT_15CB_5,))
    wczesniej = r.porownaj_dni(
        "zwrot_przed_granica", "Zwrot nie później niż granica", d.dzien_zwrotu, Relacja.NIE_WIEKSZE, granica, (CIT_15CB_5,)
    )
    if wczesniej:
        surowy = r.proporcja(
            "przychod_surowy", "Przychód ze zwrotu", odliczone, zwrocono, kwota, (CIT_15CB_7, CIT_15CB_8)
        )
    else:
        surowy = r.zero(
            "przychod_surowy", "Przychód ze zwrotu", "Zwrot po upływie 3 lat nie daje przychodu.", (CIT_15CB_5,)
        )
    przychod = _grosze(r, "przychod", "Przychód ze zwrotu", surowy)
    if d.rodzaj is RodzajKapitalu.ZYSK_ZATRZYMANY:
        r.ustal("niejasne", "Przepis niejasny", True, _OPIS_NIEJASNE_ZYSK, (CIT_15CB_5,))
    else:
        r.ustal("niejasne", "Przepis niejasny", False, _OPIS_JASNE, (CIT_15CB_7,))
    return r.wynik(przychod)


WYBOR_KOSZTU: Wybor[DaneKosztuKapitalu] = Wybor(
    klucz="cit.koszt_kapitalu",
    od=OD,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=koszt_kapitalu, okno=_OKNO),
        _BRAK_RYCZALT,
        _BRAK_FORMA,
    ),
)

WYBOR_ZWROTU: Wybor[DaneZwrotuDoplaty] = Wybor(
    klucz="cit.zwrot_doplaty",
    od=OD,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=zwrot_doplaty, okno=_OKNO),
        _BRAK_RYCZALT,
        _BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneKosztuKapitalu] | Wybor[DaneZwrotuDoplaty], ...] = (WYBOR_KOSZTU, WYBOR_ZWROTU)
