"""Reguła wystąpienia wspólnika ze spółki cywilnej: część wyłączona z przychodu i dochód z wypłaty."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_wystapienie import DaneWystapienia
from eliczydlo.moduly.rdzen.podstawy_wystapienie import PIT_14_1I, PIT_14_2_16, PIT_14_3_11, PIT_24_3C
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu PIT: DU/1991/350 od 6.02.2024 (DU/2024/226).
OD_WYSTAPIENIA = date(2024, 2, 6)


def _kwota_ujemna(pole: str) -> Odmowa:
    return Odmowa(
        kod="rdzen.kwota_ujemna",
        komunikat="Ta kwota nie może być ujemna.",
        co_dalej="Popraw kwotę.",
        pole=pole,
        przepisy=(),
    )


def wystapienie_wspolnika(r: Rachunek, d: DaneWystapienia) -> Obliczenie:
    # Kwoty wypłat i wydatków nie mogą być ujemne. Nadwyżka może, bo przy stracie jest ujemna.
    for pole, kwota in (
        ("srodki", d.srodki),
        ("wyplaty", d.wyplaty),
        ("wydatki_niekosztowe", d.wydatki_niekosztowe),
        ("wydatki_na_udzial", d.wydatki_na_udzial),
    ):
        if kwota < 0:
            raise _kwota_ujemna(pole)
    srodki = r.dana("srodki", "Środki otrzymane za wystąpienie", d.srodki, Jednostka.ZL)
    nadwyzka = r.dana("nadwyzka", "Udział w nadwyżce przychodów nad kosztami", d.nadwyzka, Jednostka.ZL)
    wyplaty = r.dana("wyplaty", "Pobrane wypłaty zysku", d.wyplaty, Jednostka.ZL)
    niekosztowe = r.dana(
        "wydatki_niekosztowe", "Wydatki niebędące kosztem uzyskania przychodów", d.wydatki_niekosztowe, Jednostka.ZL
    )
    na_udzial = r.dana("wydatki_na_udzial", "Wydatki na udział nieujęte w kosztach", d.wydatki_na_udzial, Jednostka.ZL)
    reszta = r.roznica(
        "reszta_nadwyzki", "Nadwyżka bez wypłat i wydatków niekosztowych", nadwyzka, wyplaty, niekosztowe,
        przepisy=(PIT_14_3_11,),
    )
    zero = r.zero("zero_wylaczenia", "Zero wyłączenia", "Wyłączenie nie może być ujemne.", (PIT_14_3_11,))
    dodatnia = r.wieksza("dodatnia_nadwyzka", "Dodatnia część nadwyżki", reszta, zero, przepisy=(PIT_14_3_11,))
    wylaczone = r.mniejsza("wylaczone", "Część niebędąca przychodem", srodki, dodatnia, przepisy=(PIT_14_3_11,))
    przychod = r.roznica("przychod", "Przychód z wystąpienia", srodki, wylaczone, przepisy=(PIT_14_1I, PIT_14_2_16))
    dochod = r.roznica("dochod", "Dochód z wystąpienia", przychod, na_udzial, przepisy=(PIT_24_3C,))
    return r.wynik(przychod, dochod)


_SKALA_LINIOWY = Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY))
_RYCZALT = Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,))

WYSTAPIENIE_WSPOLNIKA = Wybor(
    klucz="rdzen.wystapienie_wspolnika",
    od=OD_WYSTAPIENIA,
    dotyczy=(Podmiot.WSPOLNIK,),
    wiersze=(
        Wiersz(gdy=_SKALA_LINIOWY, regula=wystapienie_wspolnika, okno=Okno(OD_WYSTAPIENIA, None)),
        Brak(
            gdy=_RYCZALT,
            stan=Stan.NIEOBSLUGIWANE,
            kod="rdzen.wystapienie_ryczalt",
            komunikat="Program nie liczy wystąpienia wspólnika na ryczałcie.",
            co_dalej="Policz przychód z księgowym.",
            okno=Okno(OD_WYSTAPIENIA, None),
            przepisy=(PIT_14_2_16,),
        ),
    ),
)

WYBORY = (WYSTAPIENIE_WSPOLNIKA,)
