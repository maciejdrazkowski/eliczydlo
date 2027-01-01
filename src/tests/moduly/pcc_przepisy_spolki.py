"""Przepisy PCC do testów umów spółek, używania i pożyczki ujawnionej: wartości z DU/2000/959 (t.j. 2026 poz. 191).

Wartości są z tekstu aktu i z przykładów M2a i M2b. Klucze spoza tego zbioru idą do `PrzepisyPcc`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.podstawa import Podstawa, Termin, Wartosc
from eliczydlo.silnik.okres import Okno
from tests.moduly.pcc_przepisy import PrzepisyPcc

_OD = date(2026, 2, 16)
_PODSTAWA_STAWKA_SPOLKI = (Podstawa("DU/2000/959", "art. 7 ust. 1 pkt 9"),)
_PODSTAWA_UZYWANIE = (Podstawa("DU/2000/959", "art. 6 ust. 1 pkt 8 lit. e"),)
_PODSTAWA_LATA = (Podstawa("DU/2000/959", "art. 6 ust. 6 pkt 1"),)
_PODSTAWA_ZWOLNIENIE = (Podstawa("DU/2000/959", "art. 9 pkt 10 lit. d"),)
_PODSTAWA_UJAWNIONA = (Podstawa("DU/2000/959", "art. 7 ust. 5 pkt 1"),)
_PODSTAWA_KONIEC = (Podstawa("DU/2000/959", "art. 3 ust. 1 pkt 4"),)

# Stan prawny od 16.02.2026. Dzień przed tą datą zwraca brak wartości, bo tekst nie jest przeczytany.
_WARTOSCI: dict[str, tuple[Wartosc, ...]] = {
    "pcc.umowa_spolki_stawka": (
        Wartosc(
            "pcc.umowa_spolki_stawka",
            "Stawka PCC od umowy spółki i jej zmiany",
            Decimal("0.005"),
            Jednostka.ULAMEK,
            Okno(_OD, None),
            _PODSTAWA_STAWKA_SPOLKI,
        ),
    ),
    "pcc.uzywanie_udzial": (
        Wartosc(
            "pcc.uzywanie_udzial",
            "Roczna wartość nieodpłatnego używania w części wartości rynkowej",
            Decimal("0.04"),
            Jednostka.ULAMEK,
            Okno(_OD, None),
            _PODSTAWA_UZYWANIE,
        ),
    ),
    "pcc.uzywanie_nieokreslone_lata": (
        Wartosc(
            "pcc.uzywanie_nieokreslone_lata",
            "Lata świadczeń przy używaniu na czas nieokreślony",
            Decimal("10"),
            Jednostka.LATA,
            Okno(_OD, None),
            _PODSTAWA_LATA,
        ),
    ),
    "pcc.pozyczka_zwolnienie": (
        Wartosc(
            "pcc.pozyczka_zwolnienie",
            "Kwota wolna od PCC dla pożyczki od innej osoby",
            Decimal("1000"),
            Jednostka.ZL,
            Okno(_OD, None),
            _PODSTAWA_ZWOLNIENIE,
        ),
    ),
    "pcc.pozyczka_ujawniona_stawka": (
        Wartosc(
            "pcc.pozyczka_ujawniona_stawka",
            "Stawka PCC od pożyczki ujawnionej przed organem",
            Decimal("0.20"),
            Jednostka.ULAMEK,
            Okno(_OD, None),
            _PODSTAWA_UJAWNIONA,
        ),
    ),
}


class PrzepisySpolek(PrzepisyPcc):
    """Protokół `Przepisy` z kluczami M2a i M2b. Reszta odczytu idzie do `PrzepisyPcc`."""

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for wartosc in _WARTOSCI.get(klucz, ()):
            if wartosc.okno.zawiera(dzien):
                return wartosc
        return super().wartosc(klucz, dzien)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        if klucz == "pcc.koniec_pieciu_lat":
            # Stała data: koniec roku zdarzenia powiększony o pięć lat, bez przesunięcia na dzień roboczy.
            koniec = date(zdarzenie.year + 5, 12, 31)
            return Termin(klucz, "Koniec pięciu lat od roku zdarzenia", None, koniec, koniec, _PODSTAWA_KONIEC)
        return super().termin(klucz, zdarzenie, wersja_na)
