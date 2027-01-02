"""Osoba, przy której zapisuje się dane roczne PIT: właściciel JDG albo wspólnik spółki cywilnej."""

from __future__ import annotations

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres


def osoba_podatnika(k: Kontekst, rok: int, wspolnik_id: str | None) -> int | None:
    """Numer osoby, przy której zapisuje się dane roczne za `rok`. `None` oznacza właściciela JDG."""
    # Formę bierze się z roku, którego dotyczą dane: firma mogła zmienić formę po jego końcu.
    okresy = k.firma.podziel(Okres.rok(rok))
    # Spółka z o.o. płaci CIT, więc dane roczne PIT nie mają przy niej osoby, gdy w roku nie ma żadnego okresu z PIT.
    if okresy and all(o.cechy.forma is Forma.SPOLKA_ZOO for o in okresy):
        raise Odmowa(
            "pit.podatnik_nie_osoba",
            "Spółka z o.o. płaci CIT, a nie PIT.",
            "Otwórz rozliczenie CIT.",
        )
    if wspolnik_id is None:
        # Spółka cywilna nie płaci PIT sama, więc dane roczne należą do wspólnika, a nie do spółki.
        if any(o.cechy.forma is Forma.SPOLKA_CYWILNA for o in okresy):
            raise Odmowa(
                "pit.licz_dla_wspolnika",
                "Spółka cywilna nie płaci podatku dochodowego. Płacą go wspólnicy.",
                "Wybierz wspólnika.",
                pole="wspolnik_id",
            )
        return None
    return usluga_osoby.osoba_wspolnika(k, wspolnik_id)
