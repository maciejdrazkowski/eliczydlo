"""Adapter modułu zus po stronie starego programu: składki społeczne miesiąca liczy
`eliczydlo.podatki.skladki_spoleczne.tryb_skladek_w_miesiacu`, a sumę bierze z pola `suma`.

Funkcje tego pliku nie znają nowego silnika. Importy pakietów starego programu są w funkcjach, bo strona nowa
nie może ich ładować. Stary program nie liczy składek wspólnika tą funkcją, więc pytanie dotyczy właściciela.
Połączenie zamyka się po każdej funkcji, bo porównanie nie ma bloku `with`.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie

PYTANIE_SKLADEK = "zus.skladki_spoleczne"
POLE_RAZEM = "razem"
_GROSZE = Decimal("0.01")


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    # Moduł zus nie ma jeszcze zdarzeń w porównaniu, więc każde zdarzenie to błąd danych, a nie pominięta operacja.
    raise ValueError(f"zus: stary program nie zna operacji {z.operacja}")


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co == PYTANIE_SKLADEK:
        return _skladki(s, q)
    # Pytanie, którego stary program nie ma, to stan `BRAK_FUNKCJI`, a nie cicha odpowiedź.
    return tuple(Obserwacja(pole, Rodzaj.BRAK_FUNKCJI, "") for pole in q.pola)


def _skladki(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    from eliczydlo.bledy import PodatkiError
    from eliczydlo.core.db import polacz
    from eliczydlo.podatki.skladki_spoleczne import tryb_skladek_w_miesiacu

    if q.pola != (POLE_RAZEM,):
        raise ValueError(f"zus: {PYTANIE_SKLADEK} ma pole {POLE_RAZEM}, podano {q.pola}")
    # Numer osoby czyta nowy silnik, a stary program liczy właściciela z bazy, więc klucz tu tylko przechodzi.
    d = _slownik(q.dane, wymagane=frozenset({"miesiac", "osoba_id"}), opcjonalne=frozenset())
    conn = polacz(s.baza)
    try:
        wynik = tryb_skladek_w_miesiacu(conn, d["miesiac"])
    except PodatkiError as blad:
        return (Obserwacja("*", Rodzaj.ODMOWA, blad.kod),)
    finally:
        conn.close()
    return (Obserwacja(POLE_RAZEM, Rodzaj.KWOTA, str(wynik.suma.quantize(_GROSZE, rounding=ROUND_HALF_UP))),)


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
