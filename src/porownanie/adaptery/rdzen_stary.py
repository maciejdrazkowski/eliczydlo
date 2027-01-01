"""Adapter modułu rdzen po stronie starego programu: wpłaty zapisuje i sumuje kod `eliczydlo.podatki.wplaty`.

Funkcje tego pliku nie znają nowego silnika. Stary program działa z własnego drzewa, więc importy
ograniczają się do jego pakietów, a porównanie dostaje tylko wartości obserwacji.
"""

from datetime import date
from decimal import Decimal

from eliczydlo.core.db import polacz
from eliczydlo.podatki import wplaty
from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie

OPERACJA_ZAPISU = "rdzen.wplata_zapisz"
PYTANIE_SUMY = "rdzen.wplaty_suma"
# Nazwy rodzajów z planu na rodzaje starej bazy. Brak wpisu to błąd danych, nie zgadywanie.
RODZAJE_STARE: dict[str, str] = {
    "PIT_ZALICZKA": "zaliczka_pit",
    "RYCZALT": "zaliczka_ryczaltu",
    "CIT_ZALICZKA": "zaliczka_cit",
    "VAT": "vat",
    "ZUS_ZDROWOTNA": "skladka_zdrowotna",
    "ZUS_SPOLECZNE": "skladki_spoleczne_wlasciciela",
    "ZUS_PLATNIKA": "skladki_zus_platnika",
}
_GROSZE = Decimal("0.01")


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    if z.operacja != OPERACJA_ZAPISU:
        raise ValueError(f"rdzen: stary program nie zna operacji {z.operacja}")
    dane = _dane_wplaty(z)
    if dane["zwrot"] != "false":
        raise ValueError("rdzen: stary program w porównaniu nie zapisuje zwrotów")
    conn = polacz(s.baza)
    try:
        wplaty.zapisz(
            conn,
            rodzaj=_rodzaj_stary(dane["rodzaj"]),
            data_wplaty=date.fromisoformat(dane["data"]),
            okres=dane["okres"],
            kwota=Decimal(dane["kwota"]),
            uwagi=None,
        )
    finally:
        conn.close()


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co != PYTANIE_SUMY:
        # Operacja, której stary program nie ma, to stan `BRAK_FUNKCJI`, a nie błąd.
        return tuple(Obserwacja(pole=pole, rodzaj=Rodzaj.BRAK_FUNKCJI, wartosc="") for pole in q.pola)
    if q.pola != ("suma",):
        raise ValueError(f"rdzen: {PYTANIE_SUMY} ma tylko pole suma, podano {q.pola}")
    conn = polacz(s.baza)
    try:
        suma = sum((w.kwota for w in wplaty.lista(conn)), Decimal("0"))
    finally:
        conn.close()
    return (Obserwacja(pole="suma", rodzaj=Rodzaj.KWOTA, wartosc=str(suma.quantize(_GROSZE))),)


def _rodzaj_stary(rodzaj: str) -> str:
    if rodzaj not in RODZAJE_STARE:
        raise ValueError(f"rdzen: stary program nie zna rodzaju wpłaty {rodzaj}")
    return RODZAJE_STARE[rodzaj]


def _dane_wplaty(z: Zdarzenie) -> dict[str, str]:
    dane = dict(z.dane)
    if set(dane) != {"rodzaj", "okres", "data", "kwota", "zwrot"}:
        raise ValueError(f"rdzen: wpłata ma pola {sorted(dane)}, potrzeba rodzaj, okres, data, kwota, zwrot")
    return dane
