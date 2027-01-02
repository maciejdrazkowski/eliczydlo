"""Przeniesienie pożyczek ze wspólnikiem z modułu cit.

Stara tabela `pozyczka_wspolnika` (migracja 0162) ma kolumny `wspolnik` i `kwota_grosze`. Nowa tabela
`pozyczka_wspolnika` nazywa je `wspolnik_nazwa` i `kwota_gr`. Stary program nie zapisywał oprocentowania
ani wycofania, więc te kolumny zostają puste, a użytkownik ich nie zgaduje.
"""

from __future__ import annotations

from collections.abc import Mapping

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.chwila import na_utc
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc

TABELA = "pozyczka_wspolnika"
NOWA_TABELA = "pozyczka_wspolnika"
# Migracja, która wpisuje `utworzono_ts` w UTC. Bez niej czas zapisu nie wiadomo, w jakiej strefie.
MIGRACJA_UTWORZONO = "0162"


def pozyczki(z: Zrodlo, c: Cel) -> None:
    for w in sorted(z.wiersze(TABELA), key=lambda r: _nr(r["id"])):
        nr = _nr(w["id"])
        zrodla = (Pochodzenie(TABELA, str(nr)),)
        wiersz: dict[str, SqlWartosc] | None = None
        # Zła wartość jednego wiersza kończy tylko jego przeniesienie, reszta idzie dalej.
        with wiersz_starej(c, TABELA, w["id"]):
            wiersz = _wiersz(w)
        if wiersz is not None:
            c.wstaw(NOWA_TABELA, wiersz, zrodla=zrodla, id=nr)


def _wiersz(w: Mapping[str, int | float | str | bytes | None]) -> dict[str, SqlWartosc]:
    utworzono = odczyt.tekst(w["utworzono_ts"])
    if utworzono is None:
        raise odczyt.ZlaWartosc("utworzono_ts", None, "czas zapisu w UTC")
    return {
        "kierunek": _napis("kierunek", w["kierunek"]),
        "wspolnik_nazwa": _napis("wspolnik", w["wspolnik"]),
        "data": odczyt.data("data", w["data"]).isoformat(),
        "kwota_gr": odczyt.calkowita("kwota_grosze", w["kwota_grosze"]),
        "utworzono": na_utc(utworzono, MIGRACJA_UTWORZONO),
    }


def _napis(pole: str, wartosc: object) -> str:
    napis = odczyt.tekst(wartosc)
    if napis is None:
        raise odczyt.ZlaWartosc(pole, wartosc, "tekst")
    return napis


def _nr(wartosc: object) -> int:
    if isinstance(wartosc, bool) or not isinstance(wartosc, int):
        raise ValueError(f"Numer {wartosc!r} powinien być liczbą całkowitą.")
    return wartosc


LADOWANIE: tuple[Ladowanie, ...] = (Ladowanie(faza=Faza.KARTOTEKI, funkcja=pozyczki),)
