"""Reguły polityki rachunkowości: początek roku obrotowego i rezygnacja z zasady ostrożności (UoR art. 7 i 8)."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ksiegi.dane_polityka import DaneOstroznosci, DaneZmianyPolityki, KategoriaJednostki
from eliczydlo.moduly.ksiegi.podstawy import UOR_7_2B, UOR_7_2C_2, UOR_8_2
from eliczydlo.moduly.ksiegi.reguly_wspolne import brak_ksiag
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Polityka i ostrożność zaczynają się od stanu prawnego 2.11.2022 (DU/2023/120), bo od tej daty program zna tekst ustawy.
OD = date(2022, 11, 2)

KODY_ODMOW: tuple[str, ...] = ("ksiegi.polityka_od", "ksiegi.ostroznosc_wymagana")


def poczatek_polityki(r: Rachunek, d: DaneZmianyPolityki) -> Obliczenie:
    # Zmiana wchodzi tylko od pierwszego dnia roku, ale uchwała może zapaść później: art. 8 ust. 2 tego nie zabrania.
    poczatek = d.rok.od
    if d.od != poczatek:
        raise Odmowa(
            "ksiegi.polityka_od",
            f"Zmiana polityki działa od pierwszego dnia roku obrotowego, czyli od {poczatek:%d.%m.%Y}.",
            "Podaj ten dzień; data uchwały może być późniejsza.",
            pole="od",
            przepisy=(UOR_8_2,),
        )
    r.ustal(
        "od_poczatku_roku", "Zmiana działa od początku roku obrotowego", True,
        "Dzień zmiany to pierwszy dzień roku obrotowego.", (UOR_8_2,),
    )
    r.ustal(
        "decyzja_po_poczatku", "Uchwała zapadła po początku roku", d.uchwala_data > d.od,
        "Uchwała późniejsza niż początek roku nie przesuwa zmiany: działa od pierwszego dnia roku.", (UOR_8_2,),
    )
    return r.wynik()


def ostroznosc_zoo(r: Rachunek, d: DaneOstroznosci) -> Obliczenie:
    # Spółka kapitałowa nie może zrezygnować z zasady ostrożności, bez względu na wielkość.
    if d.rezygnuje:
        raise Odmowa(
            "ksiegi.ostroznosc_wymagana",
            "Ta jednostka nie może zrezygnować z zasady ostrożności.",
            "Odznacz rezygnację.",
            pole="rezygnuje",
            przepisy=(UOR_7_2C_2,),
        )
    r.ustal(
        "warunkowo", "Rezygnacja warunkowa", False,
        "Spółka kapitałowa nie rezygnuje z zasady ostrożności.", (UOR_7_2C_2,),
    )
    return r.wynik()


def ostroznosc_osoby(r: Rachunek, d: DaneOstroznosci) -> Obliczenie:
    # Bez kategorii nie wiadomo jeszcze, czy jednostka jest mikro albo mała, więc rezygnacja zostaje warunkowa.
    # Kategorię sprawdza dopiero zamknięcie roku.
    if not d.rezygnuje:
        warunkowo = False
    elif d.kategoria is None:
        warunkowo = True
    elif d.kategoria in (KategoriaJednostki.MIKRO, KategoriaJednostki.MALA):
        warunkowo = False
    else:
        raise Odmowa(
            "ksiegi.ostroznosc_wymagana",
            "Ta jednostka nie może zrezygnować z zasady ostrożności.",
            "Odznacz rezygnację.",
            pole="rezygnuje",
            przepisy=(UOR_7_2B,),
        )
    r.ustal(
        "warunkowo", "Rezygnacja warunkowa", warunkowo,
        "Rezygnacja zależy od kategorii jednostki, którą podaje się przy zamknięciu roku.", (UOR_7_2B,),
    )
    return r.wynik()


WYBOR_ZMIANA_POLITYKI = Wybor[DaneZmianyPolityki](
    klucz="ksiegi.zmiana_polityki",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=poczatek_polityki, okno=Okno(OD, None)),
        brak_ksiag(OD),
    ),
)

WYBOR_OSTROZNOSC = Wybor[DaneOstroznosci](
    klucz="ksiegi.ostroznosc",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=ostroznosc_zoo, okno=Okno(OD, None)),
        Wiersz(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)),
            regula=ostroznosc_osoby,
            okno=Okno(OD, None),
        ),
        brak_ksiag(OD),
    ),
)

WYBORY: tuple[Wybor[DaneZmianyPolityki] | Wybor[DaneOstroznosci], ...] = (WYBOR_ZMIANA_POLITYKI, WYBOR_OSTROZNOSC)
