"""Odczyty umów dla list płac i zasiłków: dzień ustania umowy i liczba osób z chorobowym na dzień.

Odczyt nie zapisuje niczego. Okna jednej umowy nie nachodzą na siebie, więc na dzień jest jedno okno na umowę.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.place import baza_umowa as baza
from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

# Te osoby dolicza zus z własnej kartoteki, więc w liczbie z umów się ich nie powtarza.
_ROLE_Z_ZUS = (Rola.WLASCICIEL, Rola.OSOBA_WSPOLPRACUJACA)


def dzien_ustania(k: Kontekst, umowa_id: int) -> date | None:
    """Koniec ostatniego okna. Zmiana warunków zamyka poprzednie okno, ale nie kończy umowy."""
    okna = baza.okna(k.conn, umowa_id)
    if not okna:
        raise Odmowa(
            "place.brak_umowy",
            f"Nie ma umowy o numerze {umowa_id}.",
            "Wybierz umowę z listy umów.",
            pole="umowa_id",
        )
    ostatnie = okna[-1]
    if ostatnie.do is None:
        return None
    return date.fromisoformat(ostatnie.do)


def osoby_z_chorobowym(k: Kontekst, dzien: date) -> int:
    """Liczba różnych osób z umową, której okno na ten dzień ma chorobowe. Osoby z rolą z zus się pomija."""
    osoby: set[int] = set()
    for okno in baza.okna_w_okresie(k.conn, Okres(dzien, dzien)):
        if Skladka.CHOROBOWE not in baza.zakres_okna(k.conn, okno.id):
            continue
        if rdzen_osoby.osoba(k, okno.osoba_id).rola in _ROLE_Z_ZUS:
            continue
        osoby.add(okno.osoba_id)
    return len(osoby)
