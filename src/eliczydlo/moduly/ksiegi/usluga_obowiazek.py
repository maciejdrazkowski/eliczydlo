"""Usługa obowiązku prowadzenia ksiąg. Czyta dzień i kurs euro z przepisów i rdzenia, niczego nie zapisuje."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi.dane_obowiazek import DaneObowiazku, SprawdzObowiazekKsiag
from eliczydlo.moduly.ksiegi.reguly_obowiazek import KLUCZ_DNIA_KURSU, WYBOR_OBOWIAZEK
from eliczydlo.moduly.rdzen.usluga import kurs_nbp_dnia
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def obowiazek_ksiag(k: Kontekst, p: SprawdzObowiazekKsiag) -> Obliczenie:
    cechy = k.firma.na_dzien(p.rok_od)
    kurs_euro: Decimal | None = None
    kurs_dzien: date | None = None
    # Spółka z o.o. nie ma progu, więc kursu nie pobiera się wcale.
    if cechy.forma is not Forma.SPOLKA_ZOO:
        dzien_kursu = k.przepisy.termin(KLUCZ_DNIA_KURSU, p.rok_od).dzien
        # Brak kursu to odmowa rdzenia, która odsyła do pobrania kursu.
        kurs_euro = kurs_nbp_dnia(k, "EUR", dzien_kursu).kurs
        kurs_dzien = dzien_kursu
    dane = DaneObowiazku(
        rok_od=p.rok_od,
        przychody_ze_sprzedazy=p.przychody_ze_sprzedazy,
        przychody_podatkowe=p.przychody_podatkowe,
        kurs_euro=kurs_euro,
        kurs_dzien=kurs_dzien,
        chce_dobrowolnie=p.chce_dobrowolnie,
    )
    return policz(WYBOR_OBOWIAZEK, dane, cechy=cechy, na_dzien=p.rok_od, przepisy=k.przepisy)
