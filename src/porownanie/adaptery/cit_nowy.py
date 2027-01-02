"""Adapter modułu cit po stronie nowego silnika: liczbę i kwotę pożyczek czyta usługa `eliczydlo.moduly.cit.usluga_pozyczki`.

Kontekst bierze z `porownanie.nowe`, a połączenie zamyka po każdej funkcji, bo porównanie nie ma bloku `with`.
Usługa zwraca pożyczki niewycofane na dzień, więc tu tylko filtruje kierunek i sumuje kwoty.
"""

from decimal import Decimal

from eliczydlo.moduly.cit import usluga_pozyczki
from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie
from porownanie.nowe import kontekst

PYTANIE_POZYCZKI = "cit.pozyczki"
POLA_POZYCZKI = frozenset({"liczba", "kwota"})
KIERUNKI = frozenset({"od_wspolnika", "dla_wspolnika"})
_GROSZE = Decimal("0.01")


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    # Nowy silnik w tym porównaniu nie ma zapisu pożyczek, więc nieznana operacja to błąd danych.
    raise ValueError(f"cit: nowy silnik w porównaniu nie zna operacji {z.operacja}")


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co != PYTANIE_POZYCZKI:
        # Pytanie, którego nowy silnik nie ma, to stan `BRAK_FUNKCJI`, a nie błąd.
        return tuple(Obserwacja(pole=pole, rodzaj=Rodzaj.BRAK_FUNKCJI, wartosc="") for pole in q.pola)
    if not set(q.pola) <= POLA_POZYCZKI:
        raise ValueError(f"cit: {PYTANIE_POZYCZKI} ma pola liczba i kwota, podano {q.pola}")
    kierunek = _kierunek(q.dane)
    k = kontekst(s)
    try:
        pozyczki = usluga_pozyczki.pozyczki_wspolnika(k, q.na_dzien)
    finally:
        k.conn.close()
    wybrane = [p for p in pozyczki if p.kierunek.value == kierunek]
    suma = sum((p.kwota for p in wybrane), Decimal("0"))
    wartosci = {
        "liczba": Obserwacja(pole="liczba", rodzaj=Rodzaj.LICZBA, wartosc=str(len(wybrane))),
        "kwota": Obserwacja(pole="kwota", rodzaj=Rodzaj.KWOTA, wartosc=str(suma.quantize(_GROSZE))),
    }
    return tuple(wartosci[pole] for pole in q.pola)


def _kierunek(pary: tuple[tuple[str, str], ...]) -> str:
    dane = dict(pary)
    if set(dane) != {"kierunek"} or dane["kierunek"] not in KIERUNKI:
        raise ValueError(f"cit: {PYTANIE_POZYCZKI} potrzebuje kierunku od_wspolnika albo dla_wspolnika, podano {dane}")
    return dane["kierunek"]
