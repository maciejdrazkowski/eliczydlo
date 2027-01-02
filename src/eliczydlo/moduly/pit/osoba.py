"""Osoba, przy której zapisuje się dane roczne PIT: właściciel JDG albo wspólnik spółki cywilnej."""

from __future__ import annotations

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa


def osoba_podatnika(k: Kontekst, wspolnik_id: str | None) -> int | None:
    """Numer osoby, przy której zapisuje się dane roczne. `None` oznacza właściciela JDG."""
    forma = k.firma.na_dzien(k.zegar.dzis()).forma
    # Spółka z o.o. płaci CIT, więc dane roczne PIT nie mają przy niej osoby.
    if forma is Forma.SPOLKA_ZOO:
        raise Odmowa(
            "pit.podatnik_nie_osoba",
            "Spółka z o.o. płaci CIT, a nie PIT.",
            "Otwórz rozliczenie CIT.",
        )
    if wspolnik_id is None:
        # Spółka cywilna nie płaci PIT sama, więc dane roczne należą do wspólnika, a nie do spółki.
        if forma is Forma.SPOLKA_CYWILNA:
            raise Odmowa(
                "pit.licz_dla_wspolnika",
                "Spółka cywilna nie płaci podatku dochodowego. Płacą go wspólnicy.",
                "Wybierz wspólnika.",
                pole="wspolnik_id",
            )
        return None
    return usluga_osoby.osoba_wspolnika(k, wspolnik_id)
