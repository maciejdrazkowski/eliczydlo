"""Adapter modułu rdzen po stronie nowego silnika: wpłaty zapisuje i sumuje usługa `rdzen`.

Kontekst bierze z `porownanie.nowe`, a połączenie zamyka po każdej funkcji, bo porównanie nie ma bloku `with`.
"""

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import baza_zapisy, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty, RodzajZapisu
from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie
from porownanie.nowe import kontekst

OPERACJA_ZAPISU = "rdzen.wplata_zapisz"
PYTANIE_SUMY = "rdzen.wplaty_suma"
_GROSZE = Decimal("0.01")


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    if z.operacja != OPERACJA_ZAPISU:
        raise ValueError(f"rdzen: nowy silnik nie zna operacji {z.operacja}")
    dane = _dane_wplaty(z)
    wplata = NowaWplata(
        rodzaj=_rodzaj_nowy(dane["rodzaj"]),
        data=date.fromisoformat(dane["data"]),
        okres=dane["okres"],
        kwota=Decimal(dane["kwota"]),
        zwrot=_bool(dane["zwrot"]),
    )
    k = kontekst(s)
    try:
        usluga_zapisy.zapisz_wplate(k, wplata)
    finally:
        k.conn.close()


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co != PYTANIE_SUMY:
        # Operacja, której nowy silnik nie ma, to stan `BRAK_FUNKCJI`, a nie błąd.
        return tuple(Obserwacja(pole=pole, rodzaj=Rodzaj.BRAK_FUNKCJI, wartosc="") for pole in q.pola)
    if q.pola != ("suma",):
        raise ValueError(f"rdzen: {PYTANIE_SUMY} ma tylko pole suma, podano {q.pola}")
    k = kontekst(s)
    try:
        wiersze = baza_zapisy.wplaty_wiersze(k.conn)
    finally:
        k.conn.close()
    # Storno znosi wpis, który koryguje, tak samo jak `wplata()` w usłudze. Wpis zniesiony nie wchodzi do sumy.
    stornowane = {w.koryguje_id for w in wiersze if w.rodzaj_zapisu is RodzajZapisu.STORNO}
    suma = sum(
        (
            w.kwota
            for w in wiersze
            if w.rodzaj_zapisu is not RodzajZapisu.STORNO and w.id not in stornowane
        ),
        Decimal("0"),
    )
    return (Obserwacja(pole="suma", rodzaj=Rodzaj.KWOTA, wartosc=str(suma.quantize(_GROSZE))),)


def _rodzaj_nowy(nazwa: str) -> str:
    if nazwa not in RodzajWplaty.__members__:
        raise ValueError(f"rdzen: nowy silnik nie zna rodzaju wpłaty {nazwa}")
    return RodzajWplaty[nazwa].value


def _bool(tekst: str) -> bool:
    if tekst not in ("true", "false"):
        raise ValueError(f"rdzen: wartość logiczna {tekst!r} spoza true i false")
    return tekst == "true"


def _dane_wplaty(z: Zdarzenie) -> dict[str, str]:
    dane = dict(z.dane)
    if set(dane) != {"rodzaj", "okres", "data", "kwota", "zwrot"}:
        raise ValueError(f"rdzen: wpłata ma pola {sorted(dane)}, potrzeba rodzaj, okres, data, kwota, zwrot")
    return dane
