"""Przeniesienie otwartej likwidacji spółki z modułu rdzen.

Stara tabela `likwidacja` (migracje 0197 i 0202) ma datę otwarcia i datę ogłoszenia jako kolumny. Nowa baza trzyma
obie daty jako zdarzenia w `zdarzenie_podmiotu`, a likwidacja wskazuje zdarzenie otwarcia przez `otwarcie_id`.
Okresy obrotowe starej tabeli nie mają odpowiednika, więc ładowanie tylko sprawdza, że okres przed otwarciem kończy
się dzień wcześniej, a okres likwidacji zaczyna się w dniu otwarcia.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date, timedelta

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.chwila import na_utc
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo

TABELA = "likwidacja"
ZDARZENIE = "zdarzenie_podmiotu"
TABELA_OKRESOW = "okres_obrotowy"
# Migracja 0197 zakłada `utworzono_ts`, czyli czas zapisu w UTC. Zdarzenia dostają ten sam czas.
MIGRACJA_UTWORZONO = "0197"
CO_DALEJ_OKRES = "Popraw okresy w starym programie i powtórz przeniesienie."
Wartosc = Mapping[str, int | float | str | bytes | None]


def likwidacja(z: Zrodlo, c: Cel) -> None:
    okresy = {odczyt.calkowita("id", o["id"]): o for o in z.wiersze(TABELA_OKRESOW)}
    for w in sorted(z.wiersze(TABELA), key=lambda r: odczyt.calkowita("id", r["id"])):
        nr = odczyt.calkowita("id", w["id"])
        zrodla = (Pochodzenie(TABELA, str(nr)),)
        dane: tuple[date, date | None, str, str] | None = None
        # Zła wartość jednej likwidacji nie zatrzymuje przeniesienia pozostałych, a odmowa wskazuje jej numer.
        with wiersz_starej(c, TABELA, w["id"]):
            dane = _dane(c, zrodla, w, okresy)
        if dane is not None:
            otwarcie, ogloszenie, podstawa, czas = dane
            _zapisz(c, nr, otwarcie, ogloszenie, podstawa, czas)


def _dane(
    c: Cel,
    zrodla: tuple[Pochodzenie, ...],
    w: Wartosc,
    okresy: Mapping[int, Wartosc],
) -> tuple[date, date | None, str, str] | None:
    otwarcie = odczyt.data("data_otwarcia", w["data_otwarcia"])
    ogloszenie = None if w["data_ogloszenia"] is None else odczyt.data("data_ogloszenia", w["data_ogloszenia"])
    podstawa = odczyt.tekst(w["podstawa"])
    if podstawa is None or podstawa.strip() == "":
        raise odczyt.ZlaWartosc("podstawa", w["podstawa"], "numer uchwały albo wpis do KRS")
    utworzono = odczyt.tekst(w["utworzono_ts"])
    if utworzono is None:
        raise odczyt.ZlaWartosc("utworzono_ts", None, "czas zapisu w UTC")
    przed = okresy.get(odczyt.calkowita("okres_przed_id", w["okres_przed_id"]))
    okres = okresy.get(odczyt.calkowita("okres_id", w["okres_id"]))
    if przed is None or okres is None:
        _odmowa_okresu(c, zrodla)
        return None
    if odczyt.data("data_do", przed["data_do"]) != otwarcie - timedelta(days=1):
        _odmowa_okresu(c, zrodla)
        return None
    if odczyt.data("data_od", okres["data_od"]) != otwarcie:
        _odmowa_okresu(c, zrodla)
        return None
    return otwarcie, ogloszenie, podstawa, na_utc(utworzono, MIGRACJA_UTWORZONO)


def _odmowa_okresu(c: Cel, zrodla: tuple[Pochodzenie, ...]) -> None:
    c.odmowa(
        "przeniesienie.wiszace_wskazanie",
        zrodla,
        "Rok obrotowy likwidacji nie zgadza się z dniem otwarcia.",
        CO_DALEJ_OKRES,
    )


def _zapisz(c: Cel, nr: int, otwarcie: date, ogloszenie: date | None, podstawa: str, czas: str) -> None:
    # Kolejność zapisu: zdarzenie otwarcia, potem ogłoszenia, na końcu likwidacja, która wskazuje zdarzenie otwarcia.
    id_otwarcia = c.wstaw(
        ZDARZENIE,
        {"rodzaj": "otwarcie_likwidacji", "data": otwarcie.isoformat(), "utworzono": czas},
        zrodla=(Pochodzenie(TABELA, json.dumps([nr, "otwarcie"])),),
    )
    if ogloszenie is not None:
        c.wstaw(
            ZDARZENIE,
            {"rodzaj": "ogloszenie_likwidacji", "data": ogloszenie.isoformat(), "utworzono": czas},
            zrodla=(Pochodzenie(TABELA, json.dumps([nr, "ogloszenie"])),),
        )
    c.wstaw(
        TABELA,
        {"otwarcie_id": id_otwarcia, "podstawa": podstawa, "utworzono": czas},
        zrodla=(Pochodzenie(TABELA, str(nr)),),
        id=nr,
    )


LADOWANIE: tuple[Ladowanie, ...] = (Ladowanie(faza=Faza.DECYZJE_I_OBLICZENIA, funkcja=likwidacja),)
