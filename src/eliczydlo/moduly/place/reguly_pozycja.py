"""Pozycja listy płac i minima: kwota do wypłaty, należność od osoby, koszt pracodawcy oraz brakująca część minimum."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_pozycja import DaneGodzinowe, DaneMiesieczne, DanePozycji
from eliczydlo.moduly.place.podstawy import MW_8_1, MW_8A_1, MW_8A_2, MW_8D
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny od początku 2026 roku, tak jak w pozostałych wyborach płac.
OD = date(2026, 1, 1)
OKNO = Okno(OD, None)


def pozycja_listy(r: Rachunek, d: DanePozycji) -> Obliczenie:
    wynagrodzenie = r.dana("wynagrodzenie", "Wynagrodzenie brutto z chorobowym i ekwiwalentem", d.wynagrodzenie, Jednostka.ZL)
    zasilki = r.dana("zasilki", "Zasiłki wypłacone z listy", d.zasilki, Jednostka.ZL)
    skladki_ub = r.dana("skladki_ubezpieczonego", "Składki ubezpieczonego", d.skladki_ubezpieczonego, Jednostka.ZL)
    zdrowotna = r.dana("zdrowotna", "Składka zdrowotna potrącona", d.zdrowotna, Jednostka.ZL)
    podatek = r.dana("podatek", "Zaliczka na podatek", d.podatek, Jednostka.ZL)
    ppk_uczestnika = r.dana("ppk_uczestnika", "Wpłata PPK uczestnika", d.ppk_uczestnika, Jednostka.ZL)
    skladki_platnika = r.dana("skladki_platnika", "Składki płatnika", d.skladki_platnika, Jednostka.ZL)
    fp_fs = r.dana("fp_fs", "Fundusz Pracy i FS", d.fp_fs, Jednostka.ZL)
    fgsp = r.dana("fgsp", "Fundusz Gwarantowanych Świadczeń Pracowniczych", d.fgsp, Jednostka.ZL)
    ppk_pracodawcy = r.dana("ppk_pracodawcy", "Wpłata PPK pracodawcy", d.ppk_pracodawcy, Jednostka.ZL)
    zero = r.dana("zero", "Zero", Decimal(0), Jednostka.ZL)

    brutto_z_zasilkami = r.suma("wynagrodzenie_z_zasilkami", "Wynagrodzenie i zasiłki", wynagrodzenie, zasilki)
    surowe = r.roznica(
        "do_wyplaty_surowe", "Kwota do wypłaty przed korektą niedoboru",
        brutto_z_zasilkami, skladki_ub, zdrowotna, podatek, ppk_uczestnika,
    )
    # Ujemna kwota to niedobór: wypłaty nie ma, a płatnik wykłada własne środki, więc osoba ma należność.
    if r.porownaj("niedobor", "Kwota do wypłaty poniżej zera", surowe, Relacja.MNIEJSZE, zero):
        netto = r.zero("netto", "Do wypłaty", "Niedobór: wypłaty nie ma.", ())
        naleznosc = r.roznica("naleznosc_od_osoby", "Należność od osoby", zero, surowe)
    else:
        netto = r.suma("netto", "Do wypłaty", surowe)
        naleznosc = r.zero("naleznosc_od_osoby", "Należność od osoby", "Niedoboru nie ma, osoba nic nie dopłaca.", ())

    # Zasiłki finansuje ZUS, więc do kosztu pracodawcy nie wchodzą.
    koszt = r.suma(
        "koszt_pracodawcy", "Koszt pracodawcy", wynagrodzenie, skladki_platnika, fp_fs, fgsp, ppk_pracodawcy,
    )
    return r.wynik(netto, naleznosc, koszt)


def minimum_godzinowe(r: Rachunek, d: DaneGodzinowe) -> Obliczenie:
    if d.wylaczone:
        # Wyłączenie z art. 8d zwalnia z porównania, więc stawki nie czyta się wcale.
        brakuje = r.zero(
            "brakuje", "Brakuje do minimalnej stawki", "Wyłączenie z art. 8d: stawki nie porównuje się.", (MW_8D,),
        )
        return r.wynik(brakuje)
    # Art. 8a działa, bo wyłączenia z art. 8d nie ma. Sprawdzenie wyłączenia to podstawa tego ustalenia.
    r.ustal(
        "zastosowanie", "Art. 8a stosuje się, bo wyłączenia z art. 8d nie ma", True,
        "Wyłączenia z art. 8d nie ma, więc minimalna stawka za godziny obowiązuje.", (MW_8D,),
    )
    wynagrodzenie = r.dana("wynagrodzenie", "Wynagrodzenie za zlecenie", d.wynagrodzenie, Jednostka.ZL)
    godziny = r.dana("godziny", "Godziny wykonania zlecenia", d.godziny, Jednostka.GODZINY)
    stawka = r.przepis("place.minimalna_stawka_godzinowa")
    naleznosc = r.iloczyn(
        "naleznosc", "Minimalne wynagrodzenie za godziny", stawka, godziny, przepisy=(MW_8A_1,),
    )
    r.porownaj(
        "stawka_zachowana", "Wynagrodzenie nie niższe niż minimalna stawka za godziny",
        wynagrodzenie, Relacja.NIE_MNIEJSZE, naleznosc, (MW_8A_1, MW_8A_2),
    )
    brakuje = _brakuje(r, wynagrodzenie, naleznosc, (MW_8A_2,))
    return r.wynik(brakuje)


def minimum_miesieczne(r: Rachunek, d: DaneMiesieczne) -> Obliczenie:
    wynagrodzenie = r.dana("wynagrodzenie", "Wynagrodzenie za miesiąc", d.wynagrodzenie, Jednostka.ZL)
    minimalne = r.przepis("rdzen.minimalne_wynagrodzenie")
    licznik = r.dana("wymiar_licznik", "Licznik wymiaru etatu", Decimal(d.wymiar_licznik), Jednostka.ULAMEK)
    mianownik = r.dana("wymiar_mianownik", "Mianownik wymiaru etatu", Decimal(d.wymiar_mianownik), Jednostka.ULAMEK)
    # Minimum w niepełnym wymiarze to część płacy minimalnej, bez zaokrąglania: przepis tego nie wymaga.
    naleznosc = r.proporcja(
        "naleznosc", "Minimalne wynagrodzenie w wymiarze etatu", minimalne, licznik, mianownik, przepisy=(MW_8_1,),
    )
    brakuje = _brakuje(r, wynagrodzenie, naleznosc, ())
    return r.wynik(brakuje)


def _brakuje(r: Rachunek, wynagrodzenie: Kwota, naleznosc: Kwota, przepisy: tuple[Podstawa, ...]) -> Kwota:
    zero = r.dana("zero_brakuje", "Zero", Decimal(0), Jednostka.ZL)
    surowy = r.roznica("brakuje_surowy", "Minimum minus wynagrodzenie", naleznosc, wynagrodzenie, przepisy=przepisy)
    return r.wieksza("brakuje", "Brakuje do minimum, nie mniej niż zero", surowy, zero, przepisy=przepisy)


WYBOR_POZYCJI: Wybor[DanePozycji] = Wybor(
    klucz="place.pozycja_listy",
    od=OD,
    wiersze=(Wiersz(Gdy(), pozycja_listy, OKNO),),
)

WYBOR_MINIMUM_GODZINOWE: Wybor[DaneGodzinowe] = Wybor(
    klucz="place.minimum_godzinowe",
    od=OD,
    wiersze=(Wiersz(Gdy(), minimum_godzinowe, OKNO),),
)

WYBOR_MINIMUM_MIESIECZNE: Wybor[DaneMiesieczne] = Wybor(
    klucz="place.minimum_miesieczne",
    od=OD,
    wiersze=(Wiersz(Gdy(), minimum_miesieczne, OKNO),),
)
