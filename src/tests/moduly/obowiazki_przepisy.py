"""Przepisy obowiązków do testów: wartości i terminy z opisu kroku N10-2-2.

Wartości są przepisane z opisu kroku, a nie z kodu programu. Fakty `rdzen.*` nie są jeszcze w przepisach/dane,
więc testy używają tej atrapy. Obcy klucz daje KeyError, bo test nie ma innych przepisów.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc

_PROG_PODSTAWA = (Podstawa("DU/2001/627", "art. 289 ust. 1"),)
_PODWYZSZENIE_PODSTAWA = (Podstawa("DU/2001/627", "art. 289 ust. 2"),)
_TERMIN_PODSTAWA = (Podstawa("DU/2001/627", "art. 285 ust. 2"),)
_PKD_PODSTAWA = (Podstawa("DU/2024/1936", "§ 2 ust. 1"),)

_WARTOSCI: dict[str, Wartosc] = {
    "rdzen.srodowisko_prog_oplaty": Wartosc(
        "rdzen.srodowisko_prog_oplaty",
        "Próg opłaty za środowisko",
        Decimal("800"),
        Jednostka.ZL,
        Okno(date(2023, 12, 7), None),
        _PROG_PODSTAWA,
    ),
    "rdzen.srodowisko_prog_wykazu": Wartosc(
        "rdzen.srodowisko_prog_wykazu",
        "Próg wykazu opłaty za środowisko",
        Decimal("100"),
        Jednostka.ZL,
        Okno(date(2023, 12, 7), None),
        _PROG_PODSTAWA,
    ),
    "rdzen.srodowisko_podwyzszenie": Wartosc(
        "rdzen.srodowisko_podwyzszenie",
        "Podwyżka progu przez sejmik",
        Decimal("0.5"),
        Jednostka.ULAMEK,
        Okno(date(2023, 12, 7), None),
        _PODWYZSZENIE_PODSTAWA,
    ),
    "rdzen.gotowka_aml_prog": Wartosc(
        "rdzen.gotowka_aml_prog",
        "Próg płatności gotówkowej za towar",
        Decimal("10000"),
        Jednostka.EUR,
        Okno(date(2023, 4, 17), None),
        (Podstawa("DU/2018/723", "art. 2 ust. 1 pkt 23"),),
    ),
    "rdzen.oplata_pelnomocnictwo": Wartosc(
        "rdzen.oplata_pelnomocnictwo",
        "Opłata skarbowa za pełnomocnictwo",
        Decimal("17"),
        Jednostka.ZL,
        Okno(date(2023, 8, 30), None),
        (Podstawa("DU/2006/1635", "zał. 1 cz. IV"),),
    ),
}


class PrzepisyObowiazkow:
    """Protokół `Przepisy` dla kluczy obowiązków z N10-2-2."""

    stan_prawny = date(2027, 1, 1)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc = _WARTOSCI[klucz]
        if not wartosc.okno.zawiera(dzien):
            raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")
        return wartosc

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        if klucz != "rdzen.termin_oplaty_srodowiskowej":
            raise KeyError(klucz)
        # Opłatę za rok płaci się do 31 marca roku następnego, bez przesunięcia.
        dzien = date(zdarzenie.year + 1, 3, 31)
        return Termin(klucz, "Termin opłaty za środowisko", None, dzien, dzien, _TERMIN_PODSTAWA)

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        if klucz != "rdzen.pkd_2007_przejsciowo":
            raise KeyError(klucz)
        okno = Okno(date(2025, 1, 1), date(2026, 12, 31))
        return Stosowanie(klucz, "Przejściowe używanie kodów PKD 2007", okno.zawiera(dzien), okno, _PKD_PODSTAWA)

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez obowiązki w tym teście.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez obowiązki w tym teście.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez obowiązki w tym teście.")
