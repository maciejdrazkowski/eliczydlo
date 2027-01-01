"""Przepisy odsetek do testów: wartości z przykładów N11-1-1, dane fikcyjne poza liczbami z przepisów.

Stawki i daty są z obwieszczeń, których treść przepisano do przykładów. Brak wartości w zakresie to odmowa, jak w prawdziwym odczycie.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc

_JEDEN_DZIEN = timedelta(days=1)
_OP_56C = (Podstawa("DU/1997/926", "art. 56c"),)
_ODS_PODSTAWA = (Podstawa("DU/2005/1373", "§ 2 ust. 1"),)
_OP_54 = (Podstawa("DU/1997/926", "art. 54 § 1 pkt 5"),)

_STAWKA_PODSTAWOWA: tuple[tuple[date, date | None, str], ...] = (
    (date(2023, 10, 5), date(2025, 5, 7), "0.145"),
    (date(2025, 5, 8), date(2025, 7, 2), "0.135"),
    (date(2025, 7, 3), date(2025, 9, 3), "0.13"),
    (date(2025, 9, 4), date(2025, 10, 8), "0.125"),
    (date(2025, 10, 9), date(2025, 11, 5), "0.12"),
    (date(2025, 11, 6), date(2025, 12, 3), "0.115"),
    (date(2025, 12, 4), date(2026, 3, 4), "0.11"),
    (date(2026, 3, 5), None, "0.105"),
)

_WARTOSCI: dict[str, tuple[Wartosc, ...]] = {
    "rdzen.stawka_odsetek_zwloki": tuple(
        Wartosc(
            "rdzen.stawka_odsetek_zwloki",
            "Stawka odsetek za zwłokę od zaległości podatkowych",
            Decimal(wartosc),
            Jednostka.ULAMEK,
            Okno(od, do),
            _OP_56C,
        )
        for od, do, wartosc in _STAWKA_PODSTAWOWA
    ),
    "rdzen.dni_roku_odsetek": (
        Wartosc(
            "rdzen.dni_roku_odsetek", "Dni w roku", Decimal(365), Jednostka.DNI,
            Okno(date(2021, 4, 15), None), _ODS_PODSTAWA,
        ),
    ),
    "ordynacja.oplata_za_polecenie": (
        Wartosc(
            "ordynacja.oplata_za_polecenie", "Opłata za polecenie", Decimal("2.90"), Jednostka.ZL,
            Okno(date(2025, 1, 1), None), _OP_54,
        ),
    ),
    "ordynacja.odsetki_krotnosc_oplaty": (
        Wartosc(
            "ordynacja.odsetki_krotnosc_oplaty", "Krotność opłaty w progu", Decimal(3), Jednostka.SZTUKI,
            Okno(date(2024, 12, 17), None), _OP_54,
        ),
    ),
    "ordynacja.stawka_obnizona_udzial": (
        Wartosc(
            "ordynacja.stawka_obnizona_udzial", "Udział stawki obniżonej", Decimal("0.5"), Jednostka.ULAMEK,
            Okno(date(2024, 12, 17), None), (Podstawa("DU/1997/926", "art. 56a § 1"),),
        ),
    ),
    "ordynacja.stawka_podwyzszona_udzial": (
        Wartosc(
            "ordynacja.stawka_podwyzszona_udzial", "Udział stawki podwyższonej", Decimal("1.5"), Jednostka.ULAMEK,
            Okno(date(2024, 12, 17), None), (Podstawa("DU/1997/926", "art. 56b"),),
        ),
    ),
}


class PrzepisyOdsetek:
    """Protokół `Przepisy` tylko dla kluczy odsetek. Inny klucz to błąd testu."""

    stan_prawny = date(2026, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for wartosc in _WARTOSCI[klucz]:
            if wartosc.okno.zawiera(dzien):
                return wartosc
        raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        # Okna wchodzą w kolejności, a luka między nimi albo przed okresem to odmowa, nie zero.
        czesci = sorted(
            (w for w in _WARTOSCI[klucz] if okres.przytnij(w.okno) is not None),
            key=lambda w: w.okno.od,
        )
        odmowa = Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} w okresie.", "Sprawdź stan prawny.")
        if not czesci or czesci[0].okno.od > okres.od:
            raise odmowa
        for poprzednia, nastepna in zip(czesci, czesci[1:], strict=False):
            if poprzednia.okno.do is None or nastepna.okno.od != poprzednia.okno.do + _JEDEN_DZIEN:
                raise odmowa
        ostatnia = czesci[-1]
        if ostatnia.okno.do is not None and ostatnia.okno.do < okres.do:
            raise odmowa
        return tuple(czesci)

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez reguły odsetek.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez reguły odsetek.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Stosowanie nie jest używane przez reguły odsetek.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez reguły odsetek.")
