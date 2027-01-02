"""Adapter modułu zus po stronie nowego silnika: składki społeczne miesiąca liczy usługa
`eliczydlo.moduly.zus.usluga_spoleczne.skladki_spoleczne`, a sumę bierze z wyniku reguły `razem`.

Kontekst bierze z `porownanie.nowe`, a połączenie zamyka po każdej funkcji, bo porównanie nie ma bloku `with`.
Odmowę usługi (`Odmowa`), w tym kwotę wpisaną ręcznie, porównanie zgłasza jako odmowę z kodem, a nie jako zero.
"""

from __future__ import annotations

import re

from eliczydlo.moduly.zus.usluga_spoleczne import skladki_spoleczne
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie
from porownanie.nowe import kontekst

PYTANIE_SKLADEK = "zus.skladki_spoleczne"
POLE_RAZEM = "razem"
_MIESIAC = re.compile(r"([0-9]{4})-([0-9]{2})")


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    # Moduł zus nie ma jeszcze zdarzeń w porównaniu, więc każde zdarzenie to błąd danych, a nie pominięta operacja.
    raise ValueError(f"zus: nowy silnik nie zna operacji {z.operacja}")


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co == PYTANIE_SKLADEK:
        return _skladki(s, q)
    return tuple(Obserwacja(pole, Rodzaj.BRAK_FUNKCJI, "") for pole in q.pola)


def _skladki(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.pola != (POLE_RAZEM,):
        raise ValueError(f"zus: {PYTANIE_SKLADEK} ma pole {POLE_RAZEM}, podano {q.pola}")
    d = _slownik(q.dane, wymagane=frozenset({"miesiac", "osoba_id"}), opcjonalne=frozenset())
    rok, miesiac = _miesiac(d["miesiac"])
    k = kontekst(s)
    try:
        wynik = skladki_spoleczne(k, int(d["osoba_id"]), Okres.miesiac(rok, miesiac))
    except Odmowa as blad:
        return (Obserwacja("*", Rodzaj.ODMOWA, blad.kod),)
    finally:
        k.conn.close()
    return (Obserwacja(POLE_RAZEM, Rodzaj.KWOTA, str(wynik.kwota(POLE_RAZEM).wartosc)),)


def _miesiac(tekst: str) -> tuple[int, int]:
    dopasowanie = _MIESIAC.fullmatch(tekst)
    if dopasowanie is None:
        raise ValueError(f"zus: miesiąc {tekst!r} nie ma postaci RRRR-MM")
    return int(dopasowanie.group(1)), int(dopasowanie.group(2))


def _slownik(
    pary: tuple[tuple[str, str], ...], *, wymagane: frozenset[str], opcjonalne: frozenset[str]
) -> dict[str, str]:
    dane = dict(pary)
    if len(dane) != len(pary):
        raise ValueError("zus: klucz danych występuje dwa razy")
    brak = wymagane - dane.keys()
    if brak:
        raise ValueError(f"zus: brak pól {', '.join(sorted(brak))}")
    nieznane = dane.keys() - wymagane - opcjonalne
    if nieznane:
        raise ValueError(f"zus: nieznane pola {', '.join(sorted(nieznane))}")
    return dane
