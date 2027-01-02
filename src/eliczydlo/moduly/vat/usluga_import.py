"""Usługi importu towarów w deklaracji: sprawdzenie warunków i wymóg przy zapisie nabycia."""

from __future__ import annotations

from eliczydlo.moduly.vat.dane_import import DaneImportu33a
from eliczydlo.moduly.vat.reguly_import import WYBOR_IMPORT_W_DEKLARACJI, import_bez_warunkow
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def czy_w_deklaracji(obliczenie: Obliczenie) -> bool:
    wartosc = obliczenie.ustalenie("w_deklaracji").wartosc
    if not isinstance(wartosc, bool):
        raise ValueError("Ustalenie w_deklaracji ma wartość logiczną.")
    return wartosc


def sprawdz_import(k: Kontekst, d: DaneImportu33a) -> Obliczenie:
    return policz(
        WYBOR_IMPORT_W_DEKLARACJI,
        d,
        cechy=k.firma.na_dzien(d.dlug_celny),
        na_dzien=d.dlug_celny,
        przepisy=k.przepisy,
    )


def wymagaj_importu(k: Kontekst, d: DaneImportu33a) -> Obliczenie:
    # Zapis nabycia z importem bez spełnionych warunków nie może się udać, więc brak warunków to odmowa.
    obliczenie = sprawdz_import(k, d)
    if not czy_w_deklaracji(obliczenie):
        raise import_bez_warunkow()
    return obliczenie
