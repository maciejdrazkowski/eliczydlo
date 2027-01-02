"""Wybory modułu bank: oznaczenie płatności numerem KSeF i kody odmów. Czytniki wyciągów to usługi, a nie reguły."""

from __future__ import annotations

from eliczydlo.moduly.bank.dane_oznaczenie import DaneOznaczenia
from eliczydlo.moduly.bank.reguly_oznaczenie import OZNACZENIE_PLATNOSCI
from eliczydlo.silnik.wybor import Wybor

KODY_ODMOW: tuple[str, ...] = (
    "bank.brak_statusu_odbiorcy",
    "bank.brak_numeru_ksef",
    "bank.rozni_sprzedawcy",
)

WYBORY: tuple[Wybor[DaneOznaczenia], ...] = (OZNACZENIE_PLATNOSCI,)
