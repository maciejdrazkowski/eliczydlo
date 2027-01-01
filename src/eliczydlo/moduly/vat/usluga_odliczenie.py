"""Usługa okresu korekty VAT zakupu: liczy dzień, od którego korekta obniża albo podwyższa odliczenie."""

from __future__ import annotations

from eliczydlo.moduly.vat.dane import DaneKorektyZakupu
from eliczydlo.moduly.vat.reguly_odliczenie import WYBOR_OKRES_KOREKTY_ZAKUPU
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def okres_korekty_zakupu(k: Kontekst, d: DaneKorektyZakupu) -> Obliczenie:
    # Wariant przepisu wybiera dzień wystawienia korekty, a cechy firmy bierze z dnia jej otrzymania.
    return policz(
        WYBOR_OKRES_KOREKTY_ZAKUPU,
        d,
        cechy=k.firma.na_dzien(d.otrzymano),
        na_dzien=d.wystawiono,
        przepisy=k.przepisy,
    )
