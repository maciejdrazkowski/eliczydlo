"""Usługi zryczałtowanego podatku od wypłat dla osób z zagranicy: liczą wynik dla osoby z kartoteki, nic nie zapisują."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit.dane_zrodlo import RezydencjaOsoby
from eliczydlo.moduly.cit.usluga import rezydencja_osoby
from eliczydlo.moduly.place.dane_nierezydent import DaneDywidendyNierezydenta, DaneRyczaltuNierezydenta
from eliczydlo.moduly.place.reguly_nierezydent import WYBOR_DYWIDENDY_NIEREZYDENTA, WYBOR_RYCZALTU_NIEREZYDENTA
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie


def ryczalt_nierezydenta_za(
    k: Kontekst, osoba_id: int, wyplata: date, przychod: Decimal, *, stawka_umowy: Decimal | None = None,
) -> Obliczenie:
    rezydencja = _nierezydent(k, osoba_id, wyplata)
    dane = DaneRyczaltuNierezydenta(
        przychod=przychod,
        stawka_umowy=stawka_umowy,
        certyfikat_uwzgledniany=rezydencja.certyfikat_uwzgledniany,
    )
    return policz(WYBOR_RYCZALTU_NIEREZYDENTA, dane, cechy=k.firma.na_dzien(wyplata), na_dzien=wyplata, przepisy=k.przepisy)


def dywidenda_nierezydenta_za(
    k: Kontekst,
    osoba_id: int,
    wyplata: date,
    przychod: Decimal,
    *,
    stawka_umowy: Decimal | None = None,
    powiazany: bool | None = None,
    wyplacono_wczesniej: Decimal,
    opinia_lub_oswiadczenie: bool = False,
) -> Obliczenie:
    rezydencja = _nierezydent(k, osoba_id, wyplata)
    dane = DaneDywidendyNierezydenta(
        przychod=przychod,
        stawka_umowy=stawka_umowy,
        certyfikat_uwzgledniany=rezydencja.certyfikat_uwzgledniany,
        powiazany=powiazany,
        wyplacono_wczesniej=wyplacono_wczesniej,
        opinia_lub_oswiadczenie=opinia_lub_oswiadczenie,
    )
    return policz(WYBOR_DYWIDENDY_NIEREZYDENTA, dane, cechy=k.firma.na_dzien(wyplata), na_dzien=wyplata, przepisy=k.przepisy)


def _nierezydent(k: Kontekst, osoba_id: int, wyplata: date) -> RezydencjaOsoby:
    # Brak rezydencji (None) oznacza rezydenta Polski, którego podatek liczy zwykła droga, więc ta usługa odmawia.
    rezydencja = rezydencja_osoby(k, osoba_id, wyplata)
    if rezydencja is None:
        raise Odmowa(
            "place.rezydent",
            "Ta osoba jest rezydentem Polski, podatek dla osób z zagranicy jej nie dotyczy.",
            "Policz podatek jak dla mieszkającego w Polsce.",
            pole="osoba_id",
        )
    return rezydencja
