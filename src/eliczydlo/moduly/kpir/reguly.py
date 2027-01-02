"""Wybory reguł KPiR, składane z części tematycznych. Funkcje publiczne są w `usluga_<temat>`."""

from __future__ import annotations

from eliczydlo.moduly.kpir import (
    reguly_likwidacja,
    reguly_pojazd,
    reguly_srodki_kst,
    reguly_srodki_kwalifikacja,
    reguly_srodki_odpis,
    reguly_srodki_stawka,
    reguly_srodki_wnip,
    reguly_srodki_wspolne,
    reguly_wycena,
)
from eliczydlo.moduly.kpir.dane_dochod import DaneDochoduRocznego
from eliczydlo.moduly.kpir.dane_obowiazek import DaneBledow, DaneObowiazkuJpk
from eliczydlo.moduly.kpir.dane_pojazd import DaneKilometrowki, DanePrzebiegu, PojazdSpecjalny
from eliczydlo.moduly.kpir.dane_srodki import (
    DaneKwalifikacji,
    DaneOdpisu,
    DaneOdpisuDoProgu,
    DaneRaty,
    DaneSprzedazy,
    DaneStawkiIndywidualnej,
    DaneStawkiWykazu,
)
from eliczydlo.moduly.kpir.dane_srodki_odpis import DaneSymbolu
from eliczydlo.moduly.kpir.dane_srodki_wnip import DaneWartosciFirmy, DaneWnip
from eliczydlo.moduly.kpir.dane_wycena import DaneWartosciSpisu, DaneWskaznika, DaneWycenyPozycji
from eliczydlo.moduly.kpir.reguly_dochod import WYBOR_DOCHODU_ROCZNEGO
from eliczydlo.moduly.kpir.reguly_obowiazek import WYBOR_BLEDOW, WYBOR_OBOWIAZEK
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[
    Wybor[DaneObowiazkuJpk] | Wybor[DaneBledow] | Wybor[DaneWycenyPozycji] | Wybor[DaneWskaznika]
    | Wybor[DaneWartosciSpisu] | Wybor[DaneSymbolu] | Wybor[DaneStawkiWykazu] | Wybor[DaneWnip]
    | Wybor[DaneWartosciFirmy] | Wybor[DanePrzebiegu] | Wybor[PojazdSpecjalny] | Wybor[DaneKilometrowki]
    | Wybor[DaneKwalifikacji] | Wybor[DaneSprzedazy] | Wybor[DaneDochoduRocznego]
    | Wybor[DaneStawkiIndywidualnej] | Wybor[DaneOdpisu] | Wybor[DaneOdpisuDoProgu] | Wybor[DaneRaty], ...,
] = (
    WYBOR_OBOWIAZEK,
    WYBOR_BLEDOW,
    reguly_wycena.WYBOR_WYCENY_POZYCJI,
    reguly_wycena.WYBOR_WSKAZNIKA_UBOCZNYCH,
    reguly_wycena.WYBOR_WARTOSCI_SPISU,
    reguly_srodki_kst.WYBOR_SYMBOL_KST,
    reguly_srodki_stawka.WYBOR_STAWKI_WYKAZU,
    reguly_srodki_stawka.WYBOR_STAWKI_INDYWIDUALNEJ,
    reguly_srodki_odpis.WYBOR_ODPISU_LINIOWEGO,
    reguly_srodki_odpis.WYBOR_ODPISU_DO_PROGU,
    reguly_srodki_odpis.WYBOR_ODPISU_RATY,
    reguly_srodki_wnip.WYBOR_STAWKI_WNIP,
    reguly_srodki_wnip.WYBOR_WARTOSCI_FIRMY,
    reguly_srodki_kwalifikacja.WYBOR_KWALIFIKACJI,
    reguly_likwidacja.WYBOR_SPRZEDAZY_PO_LIKWIDACJI,
    reguly_pojazd.WYBOR_EWIDENCJA_PRZEBIEGU,
    reguly_pojazd.WYBOR_POJAZD_SPECJALNY,
    reguly_pojazd.WYBOR_EWIDENCJA_KILOMETROWKI,
    WYBOR_DOCHODU_ROCZNEGO,
)
KODY_ODMOW: tuple[str, ...] = (
    reguly_wycena.KODY_ODMOW + reguly_srodki_kst.KODY_ODMOW + reguly_srodki_wspolne.KODY_ODMOW
    + reguly_srodki_stawka.KODY_ODMOW + reguly_srodki_wnip.KODY_ODMOW + reguly_pojazd.KODY_ODMOW
    + reguly_srodki_kwalifikacja.KODY_ODMOW + reguly_likwidacja.KODY_ODMOW + reguly_srodki_odpis.KODY_ODMOW
)
