"""Wybory reguł KPiR, składane z części tematycznych. Funkcje publiczne są w `usluga_<temat>`."""

from __future__ import annotations

from eliczydlo.moduly.kpir import reguly_srodki_kst, reguly_srodki_stawka, reguly_srodki_wspolne, reguly_wycena
from eliczydlo.moduly.kpir.dane_obowiazek import DaneBledow, DaneObowiazkuJpk
from eliczydlo.moduly.kpir.dane_srodki import DaneStawkiWykazu
from eliczydlo.moduly.kpir.dane_srodki_odpis import DaneSymbolu
from eliczydlo.moduly.kpir.dane_wycena import DaneWartosciSpisu, DaneWskaznika, DaneWycenyPozycji
from eliczydlo.moduly.kpir.reguly_obowiazek import WYBOR_BLEDOW, WYBOR_OBOWIAZEK
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[
    Wybor[DaneObowiazkuJpk] | Wybor[DaneBledow] | Wybor[DaneWycenyPozycji] | Wybor[DaneWskaznika]
    | Wybor[DaneWartosciSpisu] | Wybor[DaneSymbolu] | Wybor[DaneStawkiWykazu], ...,
] = (
    WYBOR_OBOWIAZEK,
    WYBOR_BLEDOW,
    reguly_wycena.WYBOR_WYCENY_POZYCJI,
    reguly_wycena.WYBOR_WSKAZNIKA_UBOCZNYCH,
    reguly_wycena.WYBOR_WARTOSCI_SPISU,
    reguly_srodki_kst.WYBOR_SYMBOL_KST,
    reguly_srodki_stawka.WYBOR_STAWKI_WYKAZU,
)
KODY_ODMOW: tuple[str, ...] = (
    reguly_wycena.KODY_ODMOW + reguly_srodki_kst.KODY_ODMOW + reguly_srodki_wspolne.KODY_ODMOW
    + reguly_srodki_stawka.KODY_ODMOW
)
