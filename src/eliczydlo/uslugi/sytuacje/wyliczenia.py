"""Liczenia kart sytuacji: kwoty, odsetki, sumy, liczniki i terminy.

Każde liczydło zwraca `Wynik`. Brak danych daje wynik „nieznany” z powodem, nigdy zero. Odsetki są gotowe
z `uslugi.zaleglosci`, a funkcje z mnożnikiem idą przez ten sam rachunek co zaległości.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.bledy import BladProgramuError
from eliczydlo.core.kwoty import formatuj_kwote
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
        try:
            kwota = Decimal(kwota_tekst.replace(",", "."))
        except InvalidOperation:
            return _nieznane(f"Kwota „{kwota_tekst}” nie jest liczbą.")
        wynik = podatki_odsetki.odsetki_od_kwoty(kwota, date.fromisoformat(termin_tekst), dzisiaj, mnoznik=mnoznik)
        return Wynik(wynik, None, None, "")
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
            return _nieznane(skladnik.powod)
        razem += skladnik.kwota
    return Wynik(razem, None, None, "")


def _indeks_okresu(okres: str, kwartalny: bool) -> int:
    """Numer kolejny miesiąca (V7M) albo kwartału (V7K) w `RRRR-MM`: przylegające okresy różnią się o 1."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    if kwartalny:
        return rok * 4 + (miesiac - 1) // 3
    return rok * 12 + miesiac - 1


def licznik_jpk(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Liczba kolejnych okresów bez złożenia, w których leży trafienie. JPK_V7M liczy miesiące, a JPK_V7K kwartały.

    Okres przylega do sąsiedniego, gdy jest następny miesiąc (albo kwartał) bez złożenia tego samego JPK. Wynik to
    długość całego ciągu, a nie liczba okresów wstecz, więc wiersz z najstarszym okresem podaje cały ciąg."""
    if trafienie.okres is None:
        return _nieznane("Brak okresu, za który liczyć okresy bez złożenia.")
    obowiazek = trafienie.klucz.split(":")[0]
    kwartalny = obowiazek == "JPK_V7K"
    brak = {
        _indeks_okresu(pozycja.okres, kwartalny)
        for pozycja in stan.zaleglosci.pozycje
        if pozycja.obowiazek == obowiazek and pozycja.czego_brak == "złożenie"
    }
    srodek = _indeks_okresu(trafienie.okres, kwartalny)
    if srodek not in brak:
        return Wynik(None, None, 0, "Ten okres ma złożenie, więc nie liczy się do okresów bez JPK.")
    dol = srodek
    while dol - 1 in brak:
        dol -= 1
    gora = srodek
    while gora + 1 in brak:
        gora += 1
    liczba = gora - dol + 1
    return Wynik(None, None, liczba, f"Kolejne okresy bez złożenia: {liczba}.")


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
        dzien = ordynacja_terminy.termin_od(
            date.fromisoformat(tekst),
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
    """Wyniki wszystkich liczeń karty w jej kolejności. Odmowa programu staje się wynikiem nieznanym."""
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
        return f"{formatuj_kwote(wynik.kwota)} zł"
    if wynik.dzien is not None:
        return wynik.dzien.strftime("%d.%m.%Y")
    if wynik.liczba is not None:
        return str(wynik.liczba)
    if z_powodem and wynik.powod:
        return f"kwoty program nie zna. {wynik.powod}"
    return "kwoty program nie zna"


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
