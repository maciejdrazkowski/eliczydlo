"""Przeniesienie pożyczek ze wspólnikiem i profilu CIT z modułu cit.

Stara tabela `pozyczka_wspolnika` (migracja 0162) ma kolumny `wspolnik` i `kwota_grosze`. Nowa tabela
`pozyczka_wspolnika` nazywa je `wspolnik_nazwa` i `kwota_gr`. Stary program nie zapisywał oprocentowania
ani wycofania, więc te kolumny zostają puste, a użytkownik ich nie zgaduje.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc

TABELA = "pozyczka_wspolnika"
NOWA_TABELA = "pozyczka_wspolnika"
TABELA_PROFILU = "profil_cit"
NOWA_TABELA_PROFILU = "profil_cit"
KOLUMNA_38AE = "dzialalnosc_38ae"
# Migracja 0162 wpisuje `utworzono_ts` przez strftime w UTC z końcówką Z, więc czas idzie bez przeliczenia.
_CZAS_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")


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


def profile(z: Zrodlo, c: Cel) -> None:
    for w in sorted(z.wiersze(TABELA_PROFILU), key=lambda r: _nr(r["id"])):
        nr = _nr(w["id"])
        zrodla = (Pochodzenie(TABELA_PROFILU, str(nr)),)
        # Odpowiedź o art. 38ae nie ma miejsca w nowym układzie, więc jej obecność odmawia wiersza zamiast ją gubić.
        if w[KOLUMNA_38AE] is not None:
            c.odmowa(
                "przeniesienie.profil_cit_38ae",
                zrodla,
                f"Profil CIT {nr} ma odpowiedź o art. 38ae, której nowy układ jeszcze nie przenosi.",
                "Stary plik zostaje bez zmian.",
            )
            continue
        wiersz: dict[str, SqlWartosc] | None = None
        # Zła wartość jednego wiersza kończy tylko jego przeniesienie, reszta idzie dalej.
        with wiersz_starej(c, TABELA_PROFILU, w["id"]):
            wiersz = _wiersz_profilu(w)
        if wiersz is not None:
            c.wstaw(NOWA_TABELA_PROFILU, wiersz, zrodla=zrodla, id=nr)


def _wiersz_profilu(w: Mapping[str, int | float | str | bytes | None]) -> dict[str, SqlWartosc]:
    do = w["obowiazuje_do"]
    return {
        "status": _napis("status_podatnika", w["status_podatnika"]),
        "zaliczki": _napis("czestotliwosc_zaliczek", w["czestotliwosc_zaliczek"]),
        "podstawa": _napis("podstawa", w["podstawa"]),
        "od": odczyt.data("obowiazuje_od", w["obowiazuje_od"]).isoformat(),
        "do": None if do is None else odczyt.data("obowiazuje_do", do).isoformat(),
        # Migracja 0037 zapisuje czas już w UTC z końcówką Z, więc idzie bez przeliczenia.
        "utworzono": _napis("utworzono", w["utworzono"]),
    }


def _wiersz(w: Mapping[str, int | float | str | bytes | None]) -> dict[str, SqlWartosc]:
    utworzono = odczyt.tekst(w["utworzono_ts"])
    if utworzono is None or not _CZAS_UTC.fullmatch(utworzono):
        raise odczyt.ZlaWartosc("utworzono_ts", utworzono, "czas zapisu w UTC z milisekundami i Z")
    return {
        "kierunek": _napis("kierunek", w["kierunek"]),
        "wspolnik_nazwa": _napis("wspolnik", w["wspolnik"]),
        "data": odczyt.data("data", w["data"]).isoformat(),
        "kwota_gr": odczyt.calkowita("kwota_grosze", w["kwota_grosze"]),
        "utworzono": utworzono,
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


LADOWANIE: tuple[Ladowanie, ...] = (
    Ladowanie(faza=Faza.KARTOTEKI, funkcja=pozyczki),
    Ladowanie(faza=Faza.KARTOTEKI, funkcja=profile),
)
