"""Ślad liczenia: kwoty z działaniami, ustalenia i wynik reguły. Każdy wynik prowadzi do przepisu."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from eliczydlo.silnik import kodek
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Podstawa, Termin


@dataclass(frozen=True, slots=True)
class Kwota:
    klucz: str
    nazwa: str
    wartosc: Decimal
    jednostka: Jednostka
    wzor: str
    skladniki: tuple[Kwota, ...]
    przepisy: tuple[Podstawa, ...]
    zaokraglenie: Zaokraglenie | None


@dataclass(frozen=True, slots=True)
class Ustalenie:
    klucz: str
    nazwa: str
    wartosc: date | bool | str
    opis: str
    przepisy: tuple[Podstawa, ...]
    skladniki: tuple[Kwota, ...] = ()
    dni: tuple[date, ...] = ()


@dataclass(frozen=True, slots=True)
class Odcinek:
    okres: Okres
    wartosc: Kwota


@dataclass(frozen=True, slots=True)
class WierszSladu:
    kod: str
    nazwa: str
    kwoty: tuple[Kwota, ...]

    def kwota(self, kolumna: str) -> Kwota:
        # Klucze wiersza tabeli kończą się nazwą kolumny, więc porównujemy ostatni człon klucza.
        for kwota in self.kwoty:
            if kwota.klucz.rpartition("/")[2] == kolumna:
                return kwota
        raise KeyError(f"Wiersz {self.kod} nie ma kolumny {kolumna}.")


@dataclass(frozen=True, slots=True)
class Obliczenie:
    regula: str
    dzien: date
    kwoty: tuple[Kwota, ...]
    ustalenia: tuple[Ustalenie, ...]
    wyniki: tuple[str, ...]

    def kwota(self, klucz: str) -> Kwota:
        for kwota in self.kwoty:
            if kwota.klucz == klucz:
                return kwota
        raise KeyError(f"Obliczenie {self.regula} nie ma kwoty {klucz}.")

    def ustalenie(self, klucz: str) -> Ustalenie:
        ustalenie = self._ustalenie(klucz)
        if ustalenie is None:
            raise KeyError(f"Obliczenie {self.regula} nie ma ustalenia {klucz}.")
        return ustalenie

    def termin(self, klucz: str) -> Termin | None:
        """Termin z pary ustaleń, którą zapisuje `r.termin`. Brak pary to None, bo reguła może go nie mieć."""
        po_przesunieciu = self._ustalenie(klucz)
        if po_przesunieciu is None:
            return None
        ustawowy = self.ustalenie(f"{klucz}.ustawowy")
        if not isinstance(po_przesunieciu.wartosc, date) or not isinstance(ustawowy.wartosc, date):
            raise ValueError(f"Ustalenia terminu {klucz} nie mają dat.")
        # Ustalenie nie ma pola na najwcześniejszy dzień, więc `r.termin` zapisuje go w `dni`.
        return Termin(
            klucz=klucz,
            nazwa=po_przesunieciu.nazwa,
            najwczesniej=po_przesunieciu.dni[0] if po_przesunieciu.dni else None,
            dzien_ustawowy=ustawowy.wartosc,
            dzien=po_przesunieciu.wartosc,
            podstawy=po_przesunieciu.przepisy,
        )

    def _ustalenie(self, klucz: str) -> Ustalenie | None:
        return next((ustalenie for ustalenie in self.ustalenia if ustalenie.klucz == klucz), None)


WERSJA_SLADU = 1


def do_json(o: Obliczenie) -> str:
    return json.dumps(do_slownika(o), ensure_ascii=False)


def do_slownika(o: Obliczenie) -> dict[str, object]:
    """Ślad jako słownik, jeszcze bez zamiany na tekst. Kodek tak zapisuje Obliczenie zagnieżdżone w wyniku.

    Węzły kwot idą jedną listą, a składniki są indeksami w tej liście.
    Węzeł z tymi samymi polami i składnikami zapisuje się raz, więc wspólny składnik nie rośnie lawinowo.
    """
    wezly: list[dict[str, object]] = []
    indeksy: dict[str, int] = {}

    def wezel(kwota: Kwota) -> int:
        # Składniki idą przed węzłem, więc każdy indeks wskazuje węzeł wcześniejszy w liście.
        pola = kodek.do_slownika(replace(kwota, skladniki=()))
        pola["skladniki"] = [wezel(skladnik) for skladnik in kwota.skladniki]
        tekst = json.dumps(pola, ensure_ascii=False)
        if tekst not in indeksy:
            indeksy[tekst] = len(wezly)
            wezly.append(pola)
        return indeksy[tekst]

    def ustalenie_pola(ustalenie: Ustalenie) -> dict[str, object]:
        pola = kodek.do_slownika(replace(ustalenie, skladniki=()))
        pola["skladniki"] = [wezel(skladnik) for skladnik in ustalenie.skladniki]
        return pola

    kwoty = [wezel(kwota) for kwota in o.kwoty]
    ustalenia = [ustalenie_pola(ustalenie) for ustalenie in o.ustalenia]
    pola = kodek.do_slownika(replace(o, kwoty=(), ustalenia=()))
    pola["kwoty"] = kwoty
    pola["ustalenia"] = ustalenia
    return {"wersja": WERSJA_SLADU, "wezly": wezly, **pola}


def z_json(tekst: str) -> Obliczenie:
    return z_slownika(json.loads(tekst))


def z_slownika(dane: object) -> Obliczenie:
    slownik = _slownik(dane, "Ślad")
    wersja = _pole(slownik, "wersja")
    # `True == 1` w Pythonie, więc wersję sprawdza się też po typie.
    if type(wersja) is not int or wersja != WERSJA_SLADU:
        raise ValueError(f"Ślad: nieznana wersja {wersja!r}, oczekiwano {WERSJA_SLADU}.")
    wezly: list[Kwota] = []
    for wezel_dane in _lista(_pole(slownik, "wezly"), "wezly"):
        pola = _slownik(wezel_dane, "węzeł śladu")
        refy = _pole(pola, "skladniki")
        kwota = kodek.z_slownika(Kwota, {**pola, "skladniki": []})
        wezly.append(replace(kwota, skladniki=_skladniki(refy, wezly)))
    ustalenia: list[Ustalenie] = []
    for ustalenie_dane in _lista(_pole(slownik, "ustalenia"), "ustalenia"):
        pola = _slownik(ustalenie_dane, "ustalenie śladu")
        refy = _pole(pola, "skladniki")
        ustalenie = kodek.z_slownika(Ustalenie, {**pola, "skladniki": []})
        ustalenia.append(replace(ustalenie, skladniki=_skladniki(refy, wezly)))
    pola_obliczenia = {klucz: wartosc for klucz, wartosc in slownik.items() if klucz not in ("wersja", "wezly")}
    pola_obliczenia["kwoty"] = []
    pola_obliczenia["ustalenia"] = []
    obliczenie = kodek.z_slownika(Obliczenie, pola_obliczenia)
    return replace(
        obliczenie,
        kwoty=_skladniki(_pole(slownik, "kwoty"), wezly),
        ustalenia=tuple(ustalenia),
    )


def _skladniki(refy: object, wezly: list[Kwota]) -> tuple[Kwota, ...]:
    if not isinstance(refy, list):
        raise ValueError("Ślad: składniki to lista indeksów węzłów.")
    wynik: list[Kwota] = []
    for ref in refy:
        # Indeks musi wskazywać węzeł już odczytany, bo zapis idzie od składników.
        if type(ref) is not int or not 0 <= ref < len(wezly):
            raise ValueError(f"Ślad: indeks węzła {ref!r} jest spoza zakresu.")
        wynik.append(wezly[ref])
    return tuple(wynik)


def _slownik(dane: object, gdzie: str) -> dict[str, object]:
    if not isinstance(dane, dict):
        raise ValueError(f"Ślad: {gdzie} musi być obiektem JSON.")
    return dane


def _lista(dane: object, gdzie: str) -> list[object]:
    if not isinstance(dane, list):
        raise ValueError(f"Ślad: pole {gdzie} musi być listą.")
    return dane


def _pole(pola: dict[str, object], klucz: str) -> object:
    if klucz not in pola:
        raise ValueError(f"Ślad: brak pola {klucz!r}.")
    return pola[klucz]
