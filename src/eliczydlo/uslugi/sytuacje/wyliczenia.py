"""Liczenia kart sytuacji: kwoty, odsetki, sumy, liczniki i terminy.

Każde liczydło zwraca `Wynik`. Brak danych daje wynik „nieznany” z powodem, nigdy zero. Odsetki są gotowe
z `uslugi.zaleglosci`, a funkcje z mnożnikiem idą przez ten sam rachunek co zaległości.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import BladProgramuError
from eliczydlo.core.kwoty import formatuj_kwote_z_odstepem, parsuj_kwote
from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.podatki import odsetki as podatki_odsetki
from eliczydlo.podatki import ordynacja_terminy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.sytuacje.stan import Stan
from eliczydlo.uslugi.sytuacje.wykrywacze import Trafienie


@dataclass(frozen=True)
class Wynik:
    kwota: Decimal | None
    dzien: date | None
    liczba: int | None
    powod: str
    dopisek: str = ""


def _nieznane(powod: str) -> Wynik:
    return Wynik(None, None, None, powod)


def _data(tekst: str) -> date | None:
    """Data z odpowiedzi człowieka w formacie RRRR-MM-DD albo None, gdy to nie data."""
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError:
        return None


def kwota_sprawy(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    return Wynik(trafienie.kwota, None, None, "")


def odsetki(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    dzisiaj = stan.dzisiaj
    mnoznik = Decimal("1")
    if "mnoznik" in parametry:
        mnoznik = rejestr_regul.wartosc(parametry["mnoznik"], dzisiaj)
    if trafienie.powod_odsetek:
        return Wynik(None, None, None, trafienie.powod_odsetek, dopisek=NIE_WIADOMO)
    zaleglosc = trafienie.zaleglosc
    if zaleglosc is not None:
        if zaleglosc.odsetki_odmowa:
            return _nieznane(zaleglosc.odsetki_odmowa)
        if "mnoznik" in parametry:
            return Wynik(uslugi_zaleglosci.odsetki_z_mnoznikiem(zaleglosc, dzisiaj, mnoznik), None, None, "")
        if zaleglosc.odsetki is None:
            return _nieznane("Program nie zna kwoty, od której liczą się odsetki.")
        return Wynik(zaleglosc.odsetki, None, None, "")
    if "kwota_z" in parametry and "termin_z" in parametry:
        kwota_tekst = odpowiedzi.get(parametry["kwota_z"], "")
        termin_tekst = odpowiedzi.get(parametry["termin_z"], "")
        if not kwota_tekst or not termin_tekst:
            return _nieznane("Podaj kwotę i termin, wtedy policzymy odsetki.")
        termin = _data(termin_tekst)
        if termin is None:
            return _nieznane(f"Termin „{termin_tekst}” nie jest datą w formacie RRRR-MM-DD.")
        try:
            kwota = parsuj_kwote(kwota_tekst)
        except BladProgramuError as blad:
            return _nieznane(str(blad))
        return Wynik(podatki_odsetki.odsetki_od_kwoty(kwota, termin, dzisiaj, mnoznik=mnoznik), None, None, "")
    if trafienie.kwota == Decimal("0"):
        return Wynik(Decimal("0"), None, None, "")
    return _nieznane(trafienie.powod_kwoty or "Program nie zna kwoty, od której liczą się odsetki.")


def suma(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    razem = Decimal("0")
    for nazwa in parametry["skladniki"].split(","):
        skladnik = wczesniej[nazwa]
        if skladnik.kwota is None:
            return Wynik(None, None, None, skladnik.powod, dopisek=skladnik.dopisek)
        razem += skladnik.kwota
    return Wynik(razem, None, None, "")


def licznik_jpk(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Liczba kolejnych okresów bez złożenia JPK, w których leży trafienie. Liczy `uslugi.zaleglosci`: miesiące dla V7M,
    kwartały z deklaracją dla V7K. Gdy przylegający okres jest nieznany, liczba to „co najmniej”."""
    if trafienie.okres is None:
        return _nieznane("Brak okresu, za który liczyć okresy bez złożenia.")
    obowiazek = trafienie.klucz.split(":")[0]
    liczba, niepewna = uslugi_zaleglosci.kolejne_okresy_bez_jpk(stan.zaleglosci, obowiazek, trafienie.okres)
    if liczba == 0:
        return Wynik(None, None, 0, "Ten okres ma złożenie, więc nie liczy się do okresów bez JPK.")
    return Wynik(None, None, liczba, f"Kolejne okresy bez złożenia: {liczba}.", "co najmniej" if niepewna else "")


def termin(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Termin z dnia podanego przez człowieka (parametr `od`) albo termin trafienia."""
    if "od" in parametry:
        tekst = odpowiedzi.get(parametry["od"], "")
        if not tekst:
            return _nieznane("Podaj datę, od której liczymy termin.")
        od = _data(tekst)
        if od is None:
            return _nieznane(f"Data „{tekst}” nie jest datą w formacie RRRR-MM-DD.")
        dzien = ordynacja_terminy.termin_od(
            od,
            dni=int(parametry.get("dni", "0")),
            miesiace=int(parametry.get("miesiace", "0")),
            lata=int(parametry.get("lata", "0")),
            koniec_roku=parametry.get("koniec_roku") == "tak",
            roboczy=parametry.get("roboczy", "tak") == "tak",
        )
        return Wynik(None, dzien, None, "")
    if trafienie.termin is None:
        return _nieznane("Program nie zna terminu tej sytuacji.")
    return Wynik(None, trafienie.termin, None, "")


def wzor(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    return _nieznane(f"Program tej kwoty jeszcze nie liczy. Wzór: {parametry['wzor']}. Potrzebne dane: {parametry['dane']}.")


LICZYDLA: Mapping[
    str,
    Callable[[Stan, Trafienie, Mapping[str, str], Mapping[str, str], Mapping[str, Wynik]], Wynik],
] = {
    "kwota_sprawy": kwota_sprawy,
    "odsetki": odsetki,
    "suma": suma,
    "licznik_jpk": licznik_jpk,
    "termin": termin,
    "wzor": wzor,
}


def policz(
    karta: ks.Karta,
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
) -> dict[str, Wynik]:
    """Wyniki wszystkich liczeń karty w jej kolejności. Odmowa programu staje się wynikiem nieznanym, także przy
    odmowie parsowania odpowiedzi (`NieprawidloweDaneError` to podklasa `BladProgramuError`)."""
    wyniki: dict[str, Wynik] = {}
    for liczenie in karta.liczenia:
        parametry = {**dict(liczenie.parametry), "wzor": liczenie.wzor, "dane": liczenie.dane}
        try:
            wyniki[liczenie.nazwa] = LICZYDLA[liczenie.rodzaj](stan, trafienie, odpowiedzi, parametry, wyniki)
        except BladProgramuError as blad:
            wyniki[liczenie.nazwa] = _nieznane(str(blad))
    return wyniki


def napis(wynik: Wynik, *, z_powodem: bool = False) -> str:
    """Wynik jako napis dla człowieka: kwota z „zł”, dzień dd.mm.rrrr, liczba. Nieznane to „kwoty program nie zna”,
    z powodem, gdy `z_powodem`."""
    if wynik.kwota is not None:
        return f"{formatuj_kwote_z_odstepem(wynik.kwota)} zł"
    if wynik.dzien is not None:
        return wynik.dzien.strftime("%d.%m.%Y")
    if wynik.liczba is not None:
        return f"{wynik.dopisek} {wynik.liczba}".strip()
    if wynik.dopisek:
        return wynik.dopisek
    if z_powodem and wynik.powod:
        return f"kwoty program nie zna. {wynik.powod}"
    return "kwoty program nie zna"


NIE_WIADOMO = "nie wiadomo"

_SYMBOL = re.compile(r"\{(\w+)\}")


def wstaw(tekst: str, wyniki: Mapping[str, Wynik], stale: Mapping[str, str]) -> str:
    """Podstawia w tekście karty `{nazwę}`: najpierw wartości stałe (`okres`, `termin`, `dzis`), potem wyniki liczeń."""

    def podmien(dopasowanie: re.Match[str]) -> str:
        nazwa = dopasowanie.group(1)
        if nazwa in stale:
            return stale[nazwa]
        if nazwa in wyniki:
            return napis(wyniki[nazwa])
        return dopasowanie.group(0)

    return _SYMBOL.sub(podmien, tekst)
