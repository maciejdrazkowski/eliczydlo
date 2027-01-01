"""Reguły wyceny likwidacyjnej: spółka z o.o. wycenia majątek i przyjmuje wartość zbywczą, osoba z księgami wycenia bez niej."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_wycena import DaneWyceny
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Wycena likwidacyjna obowiązuje od 26.03.2026 (UoR), a wcześniej tabela odmawia, bo nie ma przepisu.
OD = date(2026, 3, 26)
OKNO = Okno(od=OD, do=None)

UOR_29_1 = Podstawa("DU/1994/591", "art. 29 ust. 1")
UOR_29_2 = Podstawa("DU/1994/591", "art. 29 ust. 2")
UOR_29_2A = Podstawa("DU/1994/591", "art. 29 ust. 2a")
KSH_281_3 = Podstawa("DU/2000/1037", "art. 281 § 3")

KODY_ODMOW: tuple[str, ...] = ("rdzen.wycena_odpisy_za_duze",)


def _liczenie(r: Rachunek, d: DaneWyceny) -> tuple[Kwota, Kwota, Kwota]:
    # Wartość księgowa to cena nabycia pomniejszona o umorzenie i odpisy. Dopiero z nią porównuje się cenę sprzedaży.
    nabycie = r.dana("cena_nabycia", "Cena nabycia", d.cena_nabycia, Jednostka.ZL)
    umorzenie = r.dana("umorzenie", "Umorzenie", d.umorzenie, Jednostka.ZL)
    odpisy = r.dana("odpisy_utraty", "Odpisy z tytułu utraty wartości", d.odpisy_utraty, Jednostka.ZL)
    sprzedaz = r.dana("cena_sprzedazy_netto", "Cena sprzedaży netto", d.cena_sprzedazy_netto, Jednostka.ZL)
    po_umorzeniu = r.roznica("po_umorzeniu", "Cena nabycia po umorzeniu", nabycie, umorzenie, przepisy=(UOR_29_1,))
    ksiegowa = r.roznica("wartosc_ksiegowa", "Wartość księgowa", po_umorzeniu, odpisy, przepisy=(UOR_29_1,))
    # Ujemna wartość księgowa znaczy, że odpisy są większe niż cena nabycia, więc nie ma czego wyceniać.
    if ksiegowa.wartosc < 0:
        raise Odmowa(
            kod="rdzen.wycena_odpisy_za_duze",
            komunikat="Odpisy są większe niż cena nabycia.",
            co_dalej="Sprawdź umorzenie i odpisy.",
            pole="umorzenie",
            przepisy=(UOR_29_1,),
        )
    # Wycena nie przekracza wartości księgowej, a różnica idzie na kapitał z aktualizacji wyceny.
    wycena = r.mniejsza("wycena", "Wycena", sprzedaz, ksiegowa, przepisy=(UOR_29_1, UOR_29_2))
    roznica = r.roznica("roznica", "Różnica wyceny i wartości księgowej", wycena, ksiegowa, przepisy=(UOR_29_2A,))
    return sprzedaz, wycena, roznica


def wycena_osoby(r: Rachunek, d: DaneWyceny) -> Obliczenie:
    _, wycena, roznica = _liczenie(r, d)
    return r.wynik(wycena, roznica)


def wycena_spolki(r: Rachunek, d: DaneWyceny) -> Obliczenie:
    sprzedaz, wycena, roznica = _liczenie(r, d)
    # Spółka z o.o. przyjmuje do bilansu likwidacyjnego wartość zbywczą, a w tym programie to cena sprzedaży netto.
    zbywcza = r.suma("wartosc_zbywcza", "Wartość zbywcza", sprzedaz, przepisy=(KSH_281_3,))
    return r.wynik(wycena, roznica, zbywcza)


WYBOR: Wybor[DaneWyceny] = Wybor(
    klucz="rdzen.wycena_likwidacyjna",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=wycena_spolki, okno=OKNO),
        Wiersz(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)),
            regula=wycena_osoby,
            okno=OKNO,
        ),
        Brak(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KPIR, Ksiega.EWIDENCJA_RYCZALTU)),
            stan=Stan.NIE_DOTYCZY,
            kod="rdzen.wycena_bez_ksiag",
            komunikat="Ta wycena dotyczy firm z księgami rachunkowymi.",
            co_dalej="Zrób wykaz majątku do podatku dochodowego.",
            okno=OKNO,
        ),
    ),
)

WYBORY: tuple[Wybor[DaneWyceny], ...] = (WYBOR,)
