"""Opis wpisu dziennika po polsku: zmiany pól, wartości i zdanie o wpisie.

Funkcje są czyste, bez bazy. Czytają `przed_json` i `po_json` w postaci, w jakiej zapisuje je `silnik.dziennik`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import cast

from eliczydlo.moduly.rdzen.nazwy_historii import nazwa_pola
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst, z_groszy

# Brak wartości i wartość pusta pokazują się tak samo, bo oba znaczą, że nie ma czego pokazać.
BRAK = "—"
# Kwota w groszach ma tę końcówkę w nazwie klucza, także wtedy, gdy stoi w zagnieżdżonym obiekcie.
KONCOWKA_GROSZY = "_gr"
# Pole, w którym idzie cały zapis, gdy nie jest obiektem JSON. Dzięki temu nic nie znika.
POLE_SUROWE = "dane"
# Kolejność decyduje, które pole wygrywa, gdy kilka jest wypełnionych.
KLUCZE_NUMERU = ("numer", "numer_dowodu", "numer_dokumentu", "nr_ksef")
KLUCZE_NAZWY = ("nabywca_nazwa", "sprzedawca_nazwa", "kontrahent", "nazwa_kontrahenta", "dostawca", "nazwa")
# Data w dzienniku zawsze ma postać RRRR-MM-DD, więc inny napis zostaje tekstem.
_DATA_JSON = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@dataclass(frozen=True, slots=True)
class ZmianaPola:
    """Jedna zmiana pola: nazwa po polsku oraz wartość przed i po, już jako tekst."""

    pole: str
    nazwa: str
    bylo: str
    jest: str


def zmiany_pol(operacja: str, przed_json: str | None, po_json: str | None) -> tuple[ZmianaPola, ...]:
    """Zmiany pól między stanem przed a po. Pola o równych wartościach są pomijane.

    Zapis, który nie jest obiektem JSON, daje jedną zmianę z polem `dane` i surowym tekstem.
    """
    przed = _obiekt(przed_json)
    po = _obiekt(po_json)
    if przed is None or po is None:
        return (
            ZmianaPola(
                pole=POLE_SUROWE,
                nazwa=nazwa_pola(operacja, POLE_SUROWE),
                bylo=_surowy(przed_json),
                jest=_surowy(po_json),
            ),
        )
    plaskie_przed = _splaszcz(przed)
    plaskie_po = _splaszcz(po)
    klucze = [*plaskie_przed, *(klucz for klucz in plaskie_po if klucz not in plaskie_przed)]
    zmiany: list[ZmianaPola] = []
    for klucz in klucze:
        bylo = plaskie_przed.get(klucz)
        jest = plaskie_po.get(klucz)
        if _kanon(bylo) == _kanon(jest):
            continue
        zmiany.append(
            ZmianaPola(
                pole=klucz,
                nazwa=nazwa_pola(operacja, klucz),
                bylo=_tekst(klucz, bylo),
                jest=_tekst(klucz, jest),
            )
        )
    return tuple(zmiany)


def opis_zmian(zmiany: tuple[ZmianaPola, ...]) -> str:
    """Jedna linia na pole w postaci „nazwa: przed → po”."""
    return "\n".join(f"{zmiana.nazwa}: {zmiana.bylo} → {zmiana.jest}" for zmiana in zmiany)


def zdanie_wpisu(
    nazwa: str,
    encja: str,
    wiersz_id: int | None,
    przed_json: str | None,
    po_json: str | None,
) -> str:
    """Jedno zdanie o wpisie. Numer i nazwa idą z `po`, a gdy ich tam nie ma, z `przed`."""
    zrodla = (_obiekt(po_json) or {}, _obiekt(przed_json) or {})
    numer = _pierwszy_tekst(zrodla, KLUCZE_NUMERU)
    nazwa_podmiotu = _pierwszy_tekst(zrodla, KLUCZE_NAZWY)
    tresc = ", ".join(czesc for czesc in (numer, nazwa_podmiotu) if czesc)
    if tresc:
        return _z_kropka(f"{nazwa}: {tresc}")
    if wiersz_id is not None:
        return _z_kropka(f"{nazwa}: {encja} nr {wiersz_id}")
    return _z_kropka(nazwa)


def _obiekt(surowy: str | None) -> dict[str, object] | None:
    """Zapis jako obiekt JSON. Brak zapisu to pusty obiekt, a zapis, który nie jest obiektem, to `None`."""
    if not surowy:
        return {}
    try:
        dane: object = json.loads(surowy)
    except json.JSONDecodeError:
        return None
    if not isinstance(dane, dict):
        return None
    return cast("dict[str, object]", dane)


def _surowy(surowy: str | None) -> str:
    return surowy if surowy else BRAK


def _splaszcz(obiekt: dict[str, object], przedrostek: str = "") -> dict[str, object]:
    """Pola zagnieżdżonych obiektów jako klucze z kropką. Pusty obiekt zostaje wartością, żeby nie zniknął."""
    plaskie: dict[str, object] = {}
    for klucz, wartosc in obiekt.items():
        pelny = f"{przedrostek}{klucz}"
        if isinstance(wartosc, dict) and wartosc:
            plaskie.update(_splaszcz(cast("dict[str, object]", wartosc), f"{pelny}."))
        else:
            plaskie[pelny] = wartosc
    return plaskie


def _kanon(wartosc: object) -> str:
    """Postać do porównania. Python uważa `1` i `true` za równe, a w dzienniku to różne wartości."""
    return json.dumps(wartosc, ensure_ascii=False, sort_keys=True)


def _tekst(klucz: str, wartosc: object) -> str:
    """Wartość pola po polsku: tak i nie, kwota w złotych przy `_gr`, data DD.MM.RRRR, reszta jako tekst."""
    if wartosc is None:
        return BRAK
    if isinstance(wartosc, bool):
        return "tak" if wartosc else "nie"
    if isinstance(wartosc, int) and klucz.endswith(KONCOWKA_GROSZY):
        return wartosc_tekst(z_groszy(wartosc), Jednostka.ZL)
    if isinstance(wartosc, str):
        if wartosc == "":
            return BRAK
        return _data(wartosc) or wartosc
    return json.dumps(wartosc, ensure_ascii=False, sort_keys=True)


def _data(tekst: str) -> str | None:
    if _DATA_JSON.fullmatch(tekst) is None:
        return None
    try:
        dzien = date.fromisoformat(tekst)
    except ValueError:
        return None
    return dzien.strftime("%d.%m.%Y")


def _pierwszy_tekst(zrodla: tuple[dict[str, object], ...], klucze: tuple[str, ...]) -> str | None:
    """Pierwsza niepusta wartość w kolejności źródeł, a w każdym źródle w kolejności kluczy."""
    for zrodlo in zrodla:
        for klucz in klucze:
            wartosc = zrodlo.get(klucz)
            if isinstance(wartosc, str) and wartosc.strip():
                return wartosc.strip()
            if isinstance(wartosc, int) and not isinstance(wartosc, bool):
                return str(wartosc)
    return None


def _z_kropka(tekst: str) -> str:
    """Zdanie kończy się kropką, ale nie dostaje drugiej, gdy treść już ją ma."""
    return tekst if tekst.endswith(".") else f"{tekst}."
