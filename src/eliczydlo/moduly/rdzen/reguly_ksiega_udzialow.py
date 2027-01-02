"""Reguła zbycia udziału w spółce z o.o.: forma umowy, liczba udziałów i skuteczność wobec spółki."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_ksiega_udzialow import DaneZbycia, FormaZbycia
from eliczydlo.moduly.rdzen.podstawy import (
    BRAK_ZOO,
    KSH_180_1,
    KSH_180_2,
    KSH_186_1,
    KSH_186_2,
    KSH_187_1,
    KSH_188_3,
)
from eliczydlo.moduly.rdzen.reguly_kapital import OD
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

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
    "rdzen.zbycie_zla_forma",
    "rdzen.wzorzec_niedostepny",
    "rdzen.za_malo_udzialow",
)


def zbycie_udzialu(r: Rachunek, d: DaneZbycia) -> Obliczenie:
    # Forma przed liczbą: bez podpisów notarialnych nie ma sensu liczyć udziałów.
    if d.forma is FormaZbycia.ZWYKLA_PISEMNA:
        raise Odmowa(
            "rdzen.zbycie_zla_forma",
            "Zbycie udziału wymaga podpisów poświadczonych przez notariusza.",
            "Podpiszcie umowę u notariusza.",
            pole="forma",
            przepisy=(KSH_180_1,),
        )
    if d.forma is FormaZbycia.WZORZEC_S24 and not d.umowa_z_wzorca:
        raise Odmowa(
            "rdzen.wzorzec_niedostepny",
            "Z wzorca S24 korzysta tylko spółka założona na wzorcu.",
            "Idź do notariusza.",
            pole="forma",
            przepisy=(KSH_180_2,),
        )
    r.ustal(
        "forma_zgodna",
        "Forma umowy zbycia zgodna z przepisem",
        True,
        "Umowa ma podpisy poświadczone albo jest na wzorcu w spółce założonej na wzorcu.",
        (KSH_180_1, KSH_180_2),
    )
    liczba = r.dana("liczba", "Liczba zbywanych udziałów", Decimal(d.liczba), Jednostka.SZTUKI)
    posiadane = r.dana("posiadane", "Udziały zbywcy", Decimal(d.posiadane), Jednostka.SZTUKI)
    if not r.porownaj(
        "liczba_nie_wieksza",
        "Liczba nie większa niż posiadane udziały",
        liczba,
        Relacja.NIE_WIEKSZE,
        posiadane,
    ):
        raise Odmowa(
            "rdzen.za_malo_udzialow",
            "Zbywca nie ma tylu udziałów.",
            "Popraw liczbę.",
            pole="liczba",
        )
    r.ustal(
        "nabywca_solidarnie",
        "Nabywca odpowiada solidarnie ze zbywcą",
        True,
        "Nabywca odpowiada solidarnie ze zbywcą za świadczenia należne spółce.",
        (KSH_186_1,),
    )
    r.ustal(
        "lista_udzialowcow",
        "Zarząd składa sądowi nową listę wspólników",
        True,
        "Zarząd składa sądowi listę podpisaną przez wszystkich członków po wpisaniu zmiany.",
        (KSH_188_3,),
    )
    if d.dzien_zawiadomienia is None or not d.dowod:
        r.ustal(
            "skuteczne_wobec_spolki",
            "Zbycie skuteczne wobec spółki",
            False,
            "Spółka nie dostała zawiadomienia z dowodem zbycia, więc zbycie jej nie wiąże.",
            (KSH_187_1,),
        )
        return r.wynik()
    r.ustal(
        "skuteczne_wobec_spolki",
        "Zbycie skuteczne wobec spółki",
        True,
        "Spółka dostała zawiadomienie z dowodem zbycia.",
        (KSH_187_1,),
    )
    skuteczne_od: date = d.dzien_zawiadomienia
    r.ustal(
        "skuteczne_od",
        "Zbycie skuteczne od dnia zawiadomienia",
        skuteczne_od,
        "Zbycie działa wobec spółki od chwili, gdy dostała zawiadomienie z dowodem.",
        (KSH_187_1,),
    )
    przedawnienie_lata = r.przepis("rdzen.zbycie_przedawnienie_lata")
    r.przesun(
        "przedawnienie",
        "Przedawnienie roszczeń spółki do zbywcy",
        skuteczne_od,
        przedawnienie_lata,
        (KSH_186_2,),
    )
    return r.wynik()


W_ZBYCIE: Wybor[DaneZbycia] = Wybor(
    klucz="rdzen.zbycie_udzialu",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=zbycie_udzialu, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)
