"""Przepisy dla testów liczenia: `PrzepisyTestowe` i trzy fakty, których tam nie ma. Dane są fikcyjne."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Termin, Wartosc
from przepisy_testowe import PrzepisyTestowe

_PODSTAWA = Podstawa(eli="DU/2099/1", jednostka="art. 2", cytat="Przepis testowy.")
# Próg 1000 do 2.11.2026, 3000 od 3.11.2026. Stawka zaliczki 0,19 od 2027.
_DODATKOWE: dict[str, tuple[tuple[Okno, Decimal, Jednostka], ...]] = {
    "test.prog": (
        (Okno(date(2026, 1, 1), date(2026, 11, 2)), Decimal("1000"), Jednostka.ZL),
        (Okno(date(2026, 11, 3), None), Decimal("3000"), Jednostka.ZL),
    ),
    "test.stawka_zaliczki": ((Okno(date(2027, 1, 1), None), Decimal("0.19"), Jednostka.ULAMEK),),
}


class PrzepisyRachunku(PrzepisyTestowe):
    """Reszta odczytu idzie do `PrzepisyTestowe`. Termin `test.termin_zaliczki` ma dzień 20, z przesunięciem."""

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        if klucz not in _DODATKOWE:
            return super().wartosc(klucz, dzien)
        for okno, wartosc, jednostka in _DODATKOWE[klucz]:
            if okno.zawiera(dzien):
                return Wartosc(klucz, "Wartość testowa", wartosc, jednostka, okno, (_PODSTAWA,))
        raise Odmowa("przepisy.nie_obowiazuje", f"Przepis {klucz} nie obowiązywał {dzien}.", "Sprawdź datę.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        if klucz != "test.termin_zaliczki":
            return super().termin(klucz, zdarzenie, wersja_na)
        ustawowy = date(zdarzenie.year + (zdarzenie.month == 12), zdarzenie.month % 12 + 1, 20)
        dzien = ustawowy
        while dzien.weekday() >= 5:
            dzien += timedelta(days=1)
        return Termin(klucz, "Termin zaliczki testowy", None, ustawowy, dzien, (_PODSTAWA,))
