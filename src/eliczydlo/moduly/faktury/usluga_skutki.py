"""Usługa kary za fakturę poza KSeF i dodatkowego zobowiązania nabywcy: bierze cechy firmy i liczy reguły. Niczego nie zapisuje."""

from __future__ import annotations

from eliczydlo.moduly.faktury.dane_skutki import DaneKary, DaneSankcji, PoliczKare, PoliczSankcje
from eliczydlo.moduly.faktury.reguly_skutki import KARA_KSEF, SANKCJA_NABYCA
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def kara_oblicz(k: Kontekst, p: PoliczKare) -> Obliczenie:
    cechy = k.firma.na_dzien(p.dzien)
    dane = DaneKary(p.naruszenie, p.sposob, p.podatek, p.naleznosc, p.doreczono_decyzje)
    return policz(KARA_KSEF, dane, cechy=cechy, na_dzien=p.dzien, przepisy=k.przepisy)


def sankcja_oblicz(k: Kontekst, p: PoliczSankcje) -> Obliczenie:
    cechy = k.firma.na_dzien(p.dzien)
    dane = DaneSankcji(p.naruszenie, p.podatek, p.odpowiada_karnie)
    return policz(SANKCJA_NABYCA, dane, cechy=cechy, na_dzien=p.dzien, przepisy=k.przepisy)
