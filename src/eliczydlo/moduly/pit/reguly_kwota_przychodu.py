"""Kwota przychodu ze sprzedaży PIT: należność po zmniejszeniach bez VAT należnego i bez podatku innego państwa."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_kwota_przychodu import DaneKwotyPrzychodu
from eliczydlo.moduly.pit.podstawy import PIT_14_1
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu DU/2025/163, od którego działa art. 14 ust. 1.
OD = date(2025, 1, 9)

# Kod `pit.kwota_ujemna` jest już w regule przychodu z art. 14 ust. 2, więc tu się go nie powtarza.
KODY_ODMOW: tuple[str, ...] = (
    "pit.przychod_vat_zwolniony",
    "pit.przychod_ujemny",
    "pit.podatek_obcy_ponad_przychod",
)


def _sprawdz_nieujemne(d: DaneKwotyPrzychodu) -> None:
    pola: tuple[tuple[str, Decimal], ...] = (
        ("naleznosc", d.naleznosc),
        ("zwroty", d.zwroty),
        ("bonifikaty", d.bonifikaty),
        ("skonta", d.skonta),
        ("vat_nalezny", d.vat_nalezny),
        ("podatek_innego_panstwa", d.podatek_innego_panstwa),
    )
    for pole, wartosc in pola:
        if wartosc < 0:
            raise Odmowa(
                "pit.kwota_ujemna",
                "Kwota nie może być ujemna.",
                "Wpisz kwotę bez minusa.",
                pole=pole,
                przepisy=(PIT_14_1,),
            )


def _sprawdz_vat(r: Rachunek, d: DaneKwotyPrzychodu) -> None:
    # Firma zwolniona z VAT nie wystawia faktury z podatkiem, więc VAT w dokumencie oznacza błąd danych.
    if r.cechy.vat is StatusVat.ZWOLNIONY and d.vat_nalezny != 0:
        raise Odmowa(
            "pit.przychod_vat_zwolniony",
            "Firma zwolniona z VAT nie ma podatku należnego od sprzedaży.",
            "Popraw dokument albo status VAT firmy.",
            pole="vat_nalezny",
            przepisy=(PIT_14_1,),
        )


def kwota_przychodu(r: Rachunek, d: DaneKwotyPrzychodu) -> Obliczenie:
    _sprawdz_nieujemne(d)
    _sprawdz_vat(r, d)
    naleznosc = r.dana("naleznosc", "Należność z VAT", d.naleznosc, Jednostka.ZL)
    zwroty = r.dana("zwroty", "Zwroty towaru", d.zwroty, Jednostka.ZL)
    bonifikaty = r.dana("bonifikaty", "Bonifikaty", d.bonifikaty, Jednostka.ZL)
    skonta = r.dana("skonta", "Skonta", d.skonta, Jednostka.ZL)
    vat = r.dana("vat_nalezny", "VAT należny", d.vat_nalezny, Jednostka.ZL)
    podatek = r.dana("podatek_innego_panstwa", "Podatek innego państwa", d.podatek_innego_panstwa, Jednostka.ZL)
    po_zmniejszeniach = r.roznica(
        "naleznosc_po_zmniejszeniach",
        "Należność po zmniejszeniach",
        naleznosc,
        zwroty,
        bonifikaty,
        skonta,
        przepisy=(PIT_14_1,),
    )
    przychod = r.roznica("przychod", "Przychód", po_zmniejszeniach, vat, przepisy=(PIT_14_1,))
    # Zmniejszenia większe od należności wychodzą poniżej zera, a ujemnego przychodu program nie ujmuje.
    if przychod.wartosc < 0:
        raise Odmowa(
            "pit.przychod_ujemny",
            "Zmniejszenia są większe niż sprzedaż.",
            "Ujmij różnicę jako korektę przychodu.",
            pole="naleznosc",
            przepisy=(PIT_14_1,),
        )
    if podatek.wartosc == 0:
        return r.wynik(przychod)
    # Podatek innego państwa w przychodzie nie może być większy od przychodu, bo wtedy nie ma z czego go odjąć.
    if podatek.wartosc > przychod.wartosc:
        raise Odmowa(
            "pit.podatek_obcy_ponad_przychod",
            "Podatek innego państwa jest większy niż przychód.",
            "Popraw dokument.",
            pole="podatek_innego_panstwa",
            przepisy=(PIT_14_1,),
        )
    # Drugi odczyt przepisu pomniejsza przychód o podatek innego państwa. Kwota idzie do śladu obok przychodu,
    # żeby wywołujący pokazał obie wartości, a wynikiem zostaje przychód z pierwszego odczytu.
    r.roznica(
        "przychod_bez_podatku_innego_panstwa",
        "Przychód przy odliczeniu podatku innego państwa",
        przychod,
        podatek,
        przepisy=(PIT_14_1,),
    )
    return r.wynik(przychod)


KWOTA_PRZYCHODU = Wybor[DaneKwotyPrzychodu](
    klucz="pit.kwota_przychodu",
    od=OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), kwota_przychodu, Okno(OD, None)),
        brak_nie_osoba(OD),
    ),
)

WYBORY: tuple[Wybor[DaneKwotyPrzychodu], ...] = (KWOTA_PRZYCHODU,)
