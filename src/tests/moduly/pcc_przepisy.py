"""Przepisy PCC do testów: wartości z DU/2000/959 (t.j. 2026 poz. 191) i DU/2026/1354 art. 3 oraz termin z art. 10 ust. 1.

Wartości i terminy są z tekstu aktu, a nie z kodu programu. Obcy klucz terminu daje KeyError, bo test nie ma innych przepisów.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc

_ZWOLNIENIE_PODSTAWA = (
    Podstawa("DU/2000/959", "art. 9 pkt 6"),
    Podstawa("DU/2026/1354", "art. 3"),
)
_STAWKA_PODSTAWA = (Podstawa("DU/2000/959", "art. 7 ust. 1 pkt 1 lit. a"),)
_TERMIN_PODSTAWA = (Podstawa("DU/2000/959", "art. 10 ust. 1"),)
_ZBIORCZA_PODSTAWA = (Podstawa("DU/2000/959", "art. 10 ust. 1a"),)

# Od 3.11.2026 próg wynosi 3000 zł, a dzień 2.11.2026 jest ostatnim z progiem 1000 zł.
_WARTOSCI: dict[str, tuple[Wartosc, ...]] = {
    "pcc.ruchomosci_zwolnienie": (
        Wartosc(
            "pcc.ruchomosci_zwolnienie",
            "Próg zwolnienia sprzedaży rzeczy ruchomych",
            Decimal("1000"),
            Jednostka.ZL,
            Okno(date(2026, 2, 16), date(2026, 11, 2)),
            _ZWOLNIENIE_PODSTAWA,
        ),
        Wartosc(
            "pcc.ruchomosci_zwolnienie",
            "Próg zwolnienia sprzedaży rzeczy ruchomych",
            Decimal("3000"),
            Jednostka.ZL,
            Okno(date(2026, 11, 3), None),
            _ZWOLNIENIE_PODSTAWA,
        ),
    ),
    "pcc.zbiorcza_min": (
        Wartosc(
            "pcc.zbiorcza_min",
            "Najmniej czynności w zbiorczej deklaracji",
            Decimal("3"),
            Jednostka.SZTUKI,
            Okno(date(2026, 2, 16), None),
            _ZBIORCZA_PODSTAWA,
        ),
    ),
    "pcc.ruchomosci_stawka": (
        Wartosc(
            "pcc.ruchomosci_stawka",
            "Stawka PCC od sprzedaży rzeczy ruchomych",
            Decimal("0.02"),
            Jednostka.ULAMEK,
            Okno(date(2026, 2, 16), None),
            _STAWKA_PODSTAWA,
        ),
    ),
}

# Dni wolne od pracy z art. 1 ustawy o dniach wolnych od pracy, potrzebne tylko do przesunięcia terminu w teście.
_DNI_WOLNE = frozenset({date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 26)})


def _przesun_na_roboczy(dzien: date) -> date:
    while dzien.weekday() >= 5 or dzien in _DNI_WOLNE:
        dzien += timedelta(days=1)
    return dzien


class PrzepisyPcc:
    """Protokół `Przepisy` tylko dla kluczy PCC używanych przez reguły zakupu ruchomości."""

    stan_prawny = date(2026, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for wartosc in _WARTOSCI.get(klucz, ()):
            if wartosc.okno.zawiera(dzien):
                return wartosc
        raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        if klucz == "pcc.termin_zbiorczy":
            # Zbiorcza deklaracja składa się 7. dnia miesiąca następującego po miesiącu zdarzenia.
            if zdarzenie.month == 12:
                ustawowy = date(zdarzenie.year + 1, 1, 7)
            else:
                ustawowy = date(zdarzenie.year, zdarzenie.month + 1, 7)
            return Termin(
                klucz, "Termin zbiorczej deklaracji PCC", None, ustawowy, _przesun_na_roboczy(ustawowy), _ZBIORCZA_PODSTAWA
            )
        if klucz == "pcc.zbiorcza_okno":
            # Koniec okna to 14 dni od pierwszej czynności zbiorczej deklaracji (art. 10 ust. 1a).
            ustawowy = zdarzenie + timedelta(days=14)
            return Termin(klucz, "Koniec okna zbiorczej deklaracji PCC", None, ustawowy, ustawowy, _ZBIORCZA_PODSTAWA)
        if klucz != "pcc.termin_zaplaty":
            raise KeyError(klucz)
        ustawowy = zdarzenie + timedelta(days=14)
        return Termin(klucz, "Termin zapłaty PCC", None, ustawowy, _przesun_na_roboczy(ustawowy), _TERMIN_PODSTAWA)

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez reguły PCC w tym teście.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez reguły PCC w tym teście.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Stosowanie nie jest używane przez reguły PCC w tym teście.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez reguły PCC w tym teście.")
