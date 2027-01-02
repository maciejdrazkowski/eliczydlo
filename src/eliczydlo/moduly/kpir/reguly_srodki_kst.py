"""Reguła symbolu KŚT: szczebel klasyfikacji i grupa z tabeli `kpir.kst_grupy`.

Reguła nie potwierdza, że rodzaj istnieje w załączniku. Tabela zna tylko grupy, więc o rodzaju mówi komunikat operacji.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.kpir.dane_srodki_odpis import DaneSymbolu
from eliczydlo.moduly.kpir.podstawy import KST_ZAL_1
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

OD_KST = date(2017, 1, 1)

KODY_ODMOW: tuple[str, ...] = ("kpir.symbol_kst_zly",)

_CYFRY = frozenset("0123456789")


def symbol_kst(r: Rachunek, d: DaneSymbolu) -> Obliczenie:
    # Symbol ma od jednej do trzech cyfr. Litera albo czwarta cyfra nie mają miejsca w strukturze KŚT.
    if not 1 <= len(d.symbol) <= 3 or not _CYFRY.issuperset(d.symbol):
        raise Odmowa(
            "kpir.symbol_kst_zly",
            "Symbol KŚT ma od jednej do trzech cyfr.",
            "Wpisz symbol rodzaju, np. 487.",
            pole="symbol",
        )
    if len(d.symbol) == 1:
        szczebel = "grupa"
    elif len(d.symbol) == 2:
        szczebel = "podgrupa"
    else:
        szczebel = "rodzaj"
    r.ustal("szczebel", "Szczebel klasyfikacji", szczebel, "Liczba cyfr symbolu", (KST_ZAL_1,))
    r.wiersz_tabeli("kpir.kst_grupy", kod=d.symbol[0])
    r.ustal("grupa", "Grupa KŚT", d.symbol[0], "Pierwsza cyfra symbolu", (KST_ZAL_1,))
    return r.wynik()


# Klasyfikacja dotyczy każdej ewidencji, więc wiersz nie ma cech.
WYBOR_SYMBOL_KST = Wybor[DaneSymbolu](
    klucz="kpir.symbol_kst",
    od=OD_KST,
    wiersze=(Wiersz(gdy=Gdy(), regula=symbol_kst, okno=Okno(OD_KST, None)),),
)
