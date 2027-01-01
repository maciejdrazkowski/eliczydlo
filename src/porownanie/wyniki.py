"""Porównanie odpowiedzi starej i nowej strony dla jednego modułu, z rozstrzygnięciami.

Różnice zapisuje `roznice.json` w formacie, który czyta `porownanie.zamkniecie` (Z2).
"""

import dataclasses
from pathlib import Path

from porownanie import czekanie, rozstrzygniecia
from porownanie.model import Odpowiedz, Roznica
from porownanie.porownaj import porownaj
from porownanie.strony import PLIK_ODPOWIEDZI_NOWEGO, PLIK_ODPOWIEDZI_STAREGO, BladPrzygotowania
from porownanie.zapis import wczytaj, zapisz
from przyklady.format import BladPrzykladu, wczytaj_modul

PLIK_ROZNIC = "roznice.json"


def porownaj_modul(modul: str, katalog: Path) -> tuple[str, ...]:
    """Zapisuje różnice i zwraca braki: różnice bez rozstrzygnięcia i nieaktualne rozstrzygnięcia.

    Pusta krotka znaczy zgodne albo rozstrzygnięte.
    """
    try:
        return _porownaj(modul, katalog)
    except (rozstrzygniecia.BladRozstrzygniecia, BladPrzykladu) as blad:
        raise BladPrzygotowania(str(blad)) from blad


def _porownaj(modul: str, katalog: Path) -> tuple[str, ...]:
    stare = _odpowiedzi(katalog / PLIK_ODPOWIEDZI_STAREGO, modul)
    nowe = _odpowiedzi(katalog / PLIK_ODPOWIEDZI_NOWEGO, modul)
    if not stare:
        raise BladPrzygotowania(f"brak odpowiedzi modułu {modul} w {PLIK_ODPOWIEDZI_STAREGO}")
    bez_pary = sorted(set(stare) ^ set(nowe))
    if bez_pary:
        raise BladPrzygotowania(f"odpowiedzi bez pary w drugiej stronie: {', '.join(bez_pary)}")

    roznice: list[Roznica] = []
    for przypadek, o_stary in stare.items():
        if czekanie.czeka(przypadek) is not None:
            # Odpowiedź nowej strony czeka na inny moduł, więc nie jest ani zgodnością, ani różnicą.
            continue
        o_nowy = nowe[przypadek]
        if o_stary.pola != o_nowy.pola:
            raise BladPrzygotowania(f"{przypadek}: pola różnią się między stronami")
        roznice.extend(
            dataclasses.replace(roznica, przypadek=przypadek)
            for roznica in porownaj(o_stary.pola, o_stary.obserwacje, o_nowy.obserwacje)
        )
    zapisz(katalog / PLIK_ROZNIC, tuple(roznice))

    wpisy = rozstrzygniecia.wczytaj(modul)
    braki = [
        f"różnica {roznica.przypadek} {roznica.pole} bez rozstrzygnięcia"
        for roznica in roznice
        if not _rozstrzygnieta(roznica, wpisy)
    ]
    braki.extend(
        rozstrzygniecia.zastosuj(tuple(roznice), wpisy, wczytaj_modul(modul), frozenset(stare))
    )
    return tuple(braki)


def czekajace(modul: str, katalog: Path) -> tuple[str, ...]:
    """Przypadki, na które nowa strona czeka na inny moduł. Wypisuje je porownanie osobno, nie jako wynik."""
    nowe = _odpowiedzi(katalog / PLIK_ODPOWIEDZI_NOWEGO, modul)
    wyniki = (czekanie.czeka(przypadek) for przypadek in nowe)
    return tuple(
        f"CZEKA NA MODUŁ {wpis.czeka_na}: {wpis.przypadek}: {wpis.powod}" for wpis in wyniki if wpis is not None
    )


def _rozstrzygnieta(roznica: Roznica, wpisy: tuple[rozstrzygniecia.Rozstrzygniecie, ...]) -> bool:
    return any(
        miejsce.przypadek == roznica.przypadek and miejsce.pole == roznica.pole
        for wpis in wpisy
        for miejsce in wpis.miejsca
    )


def _odpowiedzi(plik: Path, modul: str) -> dict[str, Odpowiedz]:
    if not plik.is_file():
        raise BladPrzygotowania(f"brak {plik.name} w katalogu wykonania")
    wynik: dict[str, Odpowiedz] = {}
    for odpowiedz in wczytaj(plik, Odpowiedz):
        if _modul_odpowiedzi(odpowiedz.przypadek) != modul:
            continue
        if odpowiedz.przypadek in wynik:
            raise BladPrzygotowania(f"{odpowiedz.przypadek} zapisana dwa razy w {plik.name}")
        wynik[odpowiedz.przypadek] = odpowiedz
    return wynik


def _modul_odpowiedzi(przypadek: str) -> str:
    czesci = przypadek.split("/")
    if len(czesci) != 3:
        raise BladPrzygotowania(f"zły identyfikator odpowiedzi: {przypadek}")
    return czesci[1]
