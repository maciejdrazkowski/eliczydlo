"""Reguły kapitału zakładowego i wypłat wspólnikom spółki z o.o.: struktura udziałów i wypłata nienaruszająca kapitału."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_kapital import DaneKapitalu, DaneWyplaty, PakietUdzialow, TytulWyplatyZUdzialu
from eliczydlo.moduly.rdzen.podstawy import (
    BRAK_ZOO,
    KSH_153,
    KSH_154_1,
    KSH_154_2,
    KSH_154_3,
    KSH_174_3,
    KSH_174_4,
    KSH_189_1,
    KSH_189_2,
    KSH_190,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu KSH: DU/2000/1037 t.j. 2024 poz. 18, od 5.12.2023.
OD = date(2023, 12, 5)

_TYLKO_ZOO = Gdy(forma=(Forma.SPOLKA_ZOO,))

_BRAK_ZOO = Brak(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    stan=Stan.NIE_DOTYCZY,
    kod=BRAK_ZOO[0],
    komunikat=BRAK_ZOO[1],
    co_dalej=BRAK_ZOO[2],
    okno=Okno(OD, None),
)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.kapital_za_maly",
    "rdzen.udzial_za_maly",
    "rdzen.udzialy_nierowne",
    "rdzen.udzial_ponizej_nominalu",
    "rdzen.za_duzo_glosow",
    "rdzen.glosy_rozna_wartosc",
    "rdzen.kapital_niezgodny",
    "rdzen.zakaz_zwrotu_wkladu",
    "rdzen.zakaz_odsetek_od_udzialu",
    "rdzen.wyplata_z_kapitalu",
)


def struktura_kapitalu(r: Rachunek, d: DaneKapitalu) -> Obliczenie:
    kapital = r.dana("kapital", "Kapitał zakładowy", d.kapital, Jednostka.ZL)
    minimum = r.przepis("rdzen.kapital_zakladowy_minimum")
    if not r.porownaj(
        "kapital_minimum", "Kapitał nie mniejszy niż minimum", kapital, Relacja.NIE_MNIEJSZE, minimum, (KSH_154_1,)
    ):
        raise Odmowa(
            "rdzen.kapital_za_maly",
            "Kapitał zakładowy jest za mały.",
            "Podnieś kapitał do minimum.",
            pole="kapital",
            przepisy=(KSH_154_1,),
        )
    nominaly = tuple(
        r.dana(f"pakiet{n}.nominal", f"Wartość nominalna, pakiet {n + 1}", p.wartosc_nominalna, Jednostka.ZL)
        for n, p in enumerate(d.pakiety)
    )
    liczby = tuple(
        r.dana(f"pakiet{n}.liczba", f"Liczba udziałów, pakiet {n + 1}", Decimal(p.liczba), Jednostka.SZTUKI)
        for n, p in enumerate(d.pakiety)
    )
    udzial_minimum = r.przepis("rdzen.udzial_wartosc_minimum")
    for n, nominal in enumerate(nominaly):
        if not r.porownaj(
            f"pakiet{n}.nominal_minimum",
            f"Wartość udziału nie mniejsza niż minimum, pakiet {n + 1}",
            nominal,
            Relacja.NIE_MNIEJSZE,
            udzial_minimum,
            (KSH_154_2,),
        ):
            raise Odmowa(
                "rdzen.udzial_za_maly",
                "Udział ma za małą wartość.",
                "Podnieś wartość udziału.",
                pole=f"pakiety.{n}.wartosc_nominalna",
                przepisy=(KSH_154_2,),
            )
    if not d.jeden_udzial_na_wspolnika and len({p.wartosc_nominalna for p in d.pakiety}) > 1:
        raise Odmowa(
            "rdzen.udzialy_nierowne",
            "Gdy wspólnik może mieć kilka udziałów, wszystkie muszą być równe.",
            "Wyrównaj wartość udziałów.",
            pole=f"pakiety.{_pierwszy_inny(d.pakiety)}.wartosc_nominalna",
            przepisy=(KSH_153,),
        )
    agio: list[Kwota] = []
    for n, p in enumerate(d.pakiety):
        cena = r.dana(f"pakiet{n}.cena", f"Cena objęcia, pakiet {n + 1}", p.cena_objecia, Jednostka.ZL)
        if not r.porownaj(
            f"pakiet{n}.cena_nie_nizsza",
            f"Cena nie niższa niż nominał, pakiet {n + 1}",
            cena,
            Relacja.NIE_MNIEJSZE,
            nominaly[n],
            (KSH_154_3,),
        ):
            raise Odmowa(
                "rdzen.udzial_ponizej_nominalu",
                "Udziału nie można objąć poniżej jego wartości.",
                "Podnieś cenę.",
                pole=f"pakiety.{n}.cena_objecia",
                przepisy=(KSH_154_3,),
            )
        za_udzial = r.roznica(f"pakiet{n}.agio_za_udzial", "Nadwyżka ceny nad nominałem za udział", cena, nominaly[n])
        agio.append(
            r.iloczyn(
                f"pakiet{n}.agio", "Nadwyżka do kapitału zapasowego", za_udzial, liczby[n], przepisy=(KSH_154_3,)
            )
        )
    glosy_maks = r.przepis("rdzen.glosow_na_udzial_maks")
    for n, p in enumerate(d.pakiety):
        glosy = r.dana(
            f"pakiet{n}.glosy", f"Głosy na udział, pakiet {n + 1}", Decimal(p.glosow_na_udzial), Jednostka.SZTUKI
        )
        if not r.porownaj(
            f"pakiet{n}.glosy_najwyzej",
            f"Głosów nie więcej niż maksimum, pakiet {n + 1}",
            glosy,
            Relacja.NIE_WIEKSZE,
            glosy_maks,
            (KSH_174_4,),
        ):
            raise Odmowa(
                "rdzen.za_duzo_glosow",
                "Udział może mieć najwyżej trzy głosy.",
                "Zmniejsz liczbę głosów.",
                pole=f"pakiety.{n}.glosow_na_udzial",
                przepisy=(KSH_174_4,),
            )
    if len({p.wartosc_nominalna for p in d.pakiety}) > 1:
        for n, p in enumerate(d.pakiety):
            if p.glosow_na_udzial > 1:
                raise Odmowa(
                    "rdzen.glosy_rozna_wartosc",
                    "Więcej głosów mogą mieć tylko udziały o równej wartości.",
                    "Wyrównaj wartość udziałów.",
                    pole=f"pakiety.{n}.glosow_na_udzial",
                    przepisy=(KSH_174_3,),
                )
    wartosci = [
        r.iloczyn(f"pakiet{n}.wartosc", "Wartość pakietu udziałów", nominaly[n], liczby[n])
        for n in range(len(d.pakiety))
    ]
    suma = r.suma("suma_udzialow", "Suma wartości udziałów", *wartosci)
    umorzone = r.dana(
        "umorzone_z_zysku", "Nominał udziałów umorzonych z czystego zysku", d.umorzone_z_zysku, Jednostka.ZL
    )
    razem = r.suma("razem", "Udziały razem z umorzonymi", suma, umorzone)
    if not r.porownaj("kapital_zgodny", "Udziały razem równają się kapitałowi", razem, Relacja.ROWNE, kapital):
        raise Odmowa(
            "rdzen.kapital_niezgodny",
            "Suma udziałów nie równa się kapitałowi.",
            "Popraw liczbę albo wartość udziałów.",
            pole="kapital",
        )
    do_zapasowego = r.suma("do_zapasowego", "Nadwyżka do kapitału zapasowego", *agio, przepisy=(KSH_154_3,))
    return r.wynik(suma, do_zapasowego)


def wyplata_wspolnikowi(r: Rachunek, d: DaneWyplaty) -> Obliczenie:
    if d.tytul is TytulWyplatyZUdzialu.ZWROT_WKLADU:
        raise Odmowa(
            "rdzen.zakaz_zwrotu_wkladu",
            "W czasie trwania spółki nie wolno zwracać wkładów.",
            "Wybierz inny sposób wypłaty.",
            pole="tytul",
            przepisy=(KSH_189_1,),
        )
    if d.tytul in (TytulWyplatyZUdzialu.ODSETKI_OD_WKLADU, TytulWyplatyZUdzialu.ODSETKI_OD_UDZIALU):
        raise Odmowa(
            "rdzen.zakaz_odsetek_od_udzialu",
            "Wspólnik nie może brać odsetek od wkładu ani udziału.",
            "Wypłać dywidendę po uchwale.",
            pole="tytul",
            przepisy=(KSH_190,),
        )
    kwota = r.dana("kwota", "Kwota wypłaty", d.kwota, Jednostka.ZL)
    aktywa = r.dana("aktywa_netto", "Aktywa netto spółki", d.aktywa_netto, Jednostka.ZL)
    kapital = r.dana("kapital", "Kapitał zakładowy", d.kapital_zakladowy, Jednostka.ZL)
    po_wyplacie = r.roznica("po_wyplacie", "Aktywa netto po wypłacie", aktywa, kwota)
    if not r.porownaj(
        "po_wyplacie_kapital",
        "Po wypłacie majątek pokrywa kapitał zakładowy",
        po_wyplacie,
        Relacja.NIE_MNIEJSZE,
        kapital,
        (KSH_189_2,),
    ):
        raise Odmowa(
            "rdzen.wyplata_z_kapitalu",
            "Po wypłacie majątek nie pokryje kapitału zakładowego.",
            "Zmniejsz wypłatę.",
            pole="kwota",
            przepisy=(KSH_189_2,),
        )
    return r.wynik(po_wyplacie)


def _pierwszy_inny(pakiety: tuple[PakietUdzialow, ...]) -> int:
    # Wołane tylko, gdy nominały są różne, więc pakiet różny od pierwszego istnieje.
    pierwszy = pakiety[0].wartosc_nominalna
    for n, pakiet in enumerate(pakiety):
        if pakiet.wartosc_nominalna != pierwszy:
            return n
    raise ValueError("Nominały pakietów są różne, a żaden pakiet się nie różni, to błąd programu.")


W_STRUKTURA_KAPITALU: Wybor[DaneKapitalu] = Wybor(
    klucz="rdzen.struktura_kapitalu",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=struktura_kapitalu, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

W_WYPLATA_WSPOLNIKOWI: Wybor[DaneWyplaty] = Wybor(
    klucz="rdzen.wyplata_wspolnikowi",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=wyplata_wspolnikowi, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)
