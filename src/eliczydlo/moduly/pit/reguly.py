"""Reguły podatku rocznego PIT: wybór skali albo liniowego, a dla pozostałych form odmowa z powodem."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit import reguly_br
from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.dane_br import KosztyBr
from eliczydlo.moduly.pit.reguly_podatek import podatek_liniowy, podatek_skala
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_ryczalt, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Stan prawny, od którego działają jednostki tej reguły; rok 2025 i wcześniej zostaje bez reguły.
OD = date(2026, 1, 1)

KODY_ODMOW: tuple[str, ...] = ("pit.liniowy_nie_laczy", *reguly_br.KODY_ODMOW)

PODATEK_ROCZNY = Wybor[DanePodatku](
    klucz="pit.podatek_roczny",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), podatek_skala, Okno(OD, None)),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), podatek_liniowy, Okno(OD, None)),
        brak_ryczalt(OD),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DanePodatku] | Wybor[KosztyBr], ...] = (PODATEK_ROCZNY, *reguly_br.WYBORY)
