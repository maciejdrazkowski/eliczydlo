"""Adapter modułu cit po stronie starego programu: liczbę i kwotę pożyczek czyta z tabeli `pozyczka_wspolnika`.

Funkcje tego pliku nie znają nowego silnika. Pytanie `cit.pozyczki` niesie kierunek w `dane` i zwraca pola `liczba`
i `kwota` dla pożyczek z tym kierunkiem, zapisanych do dnia pytania.
"""

from decimal import Decimal

from eliczydlo.core.db import polacz
from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie

PYTANIE_POZYCZKI = "cit.pozyczki"
POLA_POZYCZKI = frozenset({"liczba", "kwota"})
KIERUNKI = frozenset({"od_wspolnika", "dla_wspolnika"})
_GROSZE = Decimal("0.01")


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    # Stary program nie ma zapisu pożyczek w tym porównaniu, więc nieznana operacja to błąd danych.
    raise ValueError(f"cit: stary program w porównaniu nie zna operacji {z.operacja}")


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co != PYTANIE_POZYCZKI:
        # Pytanie, którego stary program nie zna, to stan `BRAK_FUNKCJI`, a nie błąd.
        return tuple(Obserwacja(pole=pole, rodzaj=Rodzaj.BRAK_FUNKCJI, wartosc="") for pole in q.pola)
    if not set(q.pola) <= POLA_POZYCZKI:
        raise ValueError(f"cit: {PYTANIE_POZYCZKI} ma pola liczba i kwota, podano {q.pola}")
    kierunek = _kierunek(q.dane)
    conn = polacz(s.baza)
    try:
        liczba, grosze = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(kwota_grosze), 0) FROM pozyczka_wspolnika WHERE kierunek = ? AND data <= ?",
            (kierunek, q.na_dzien.isoformat()),
        ).fetchone()
    finally:
        conn.close()
    wartosci = {
        "liczba": Obserwacja(pole="liczba", rodzaj=Rodzaj.LICZBA, wartosc=str(liczba)),
        "kwota": Obserwacja(pole="kwota", rodzaj=Rodzaj.KWOTA, wartosc=str((Decimal(grosze) / 100).quantize(_GROSZE))),
    }
    return tuple(wartosci[pole] for pole in q.pola)


def _kierunek(pary: tuple[tuple[str, str], ...]) -> str:
    dane = dict(pary)
    if set(dane) != {"kierunek"} or dane["kierunek"] not in KIERUNKI:
        raise ValueError(f"cit: {PYTANIE_POZYCZKI} potrzebuje kierunku od_wspolnika albo dla_wspolnika, podano {dane}")
    return dane["kierunek"]
