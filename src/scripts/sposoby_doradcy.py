"""Zamiana JSON sposobów doradcy na pliki TOML z nakładką i sprawdzonymi cytatami.

Czyta `werdykty.json`, `triki-karty.json` i nakładkę `sposoby_nakladki/*.toml`, pisze `M/sposoby/<setka>.toml`.
Nakładka niesie decyzje autora. Sposób bez wpisu w nakładce nie powstaje, bo źródło tych decyzji nie ma.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TypeVar

from cytaty import przyszle_brzmienia, rozpoznaj_akt, sprawdz_cytat
from eliczydlo.moduly.doradca.sposoby import bledy_sposobu, wczytaj
from eliczydlo.przepisy import zbior
from eliczydlo.przepisy.zbior import ZbiorPrzepisow
from eliczydlo.silnik.odmowa import Odmowa, Podstawa

SRC = Path(__file__).resolve().parents[1]
TU = Path(__file__).resolve().parent
KATALOG_SPOSOBOW = SRC / "eliczydlo" / "moduly" / "doradca" / "sposoby"
KATALOG_KART = SRC / "eliczydlo" / "moduly" / "doradca" / "karty"
NAKLADKI = TU / "sposoby_nakladki"
AKTY_KART = TU / "karty_akty.toml"

# Sposoby z prawa obcego nie wchodzą do programu. Raport podaje powód, a pliki się nie zmieniają.
POMINIETE: dict[str, str] = {"G512": "tylko prawo Holandii", "G513": "tylko prawo Holandii"}

_T = TypeVar("_T")

# Proste pola, które nakładka zastępuje całą wartością ze źródła.
_ZASTEPOWALNE = ("dotyczy_opis", "zdanie", "ile_daje", "co_moze_pojsc_zle", "co_mowia_zle", "na_2027", "dlaczego")
# Listy łatane przez nakładkę, po numerze pozycji w źródle.
_LISTY = ("warunek", "krok", "orzeczenie", "za", "przeciw")
_POLA_NAKLADKI = frozenset(
    {
        *_ZASTEPOWALNE,
        *_LISTY,
        "sprawdzono",
        "obowiazuje_od",
        "obowiazuje_do",
        "koniec_wedlug",
        "po_koncu",
        "kroki_po_koncu",
        "przyklad",
        "zmiana_2027_sprawdzona",
        "dotyczy",
        "wartosc",
        "podstawa",
        "podstawa_dodatkowa",
        "brzmienie",
    }
)
_KOD = re.compile(r"G[0-9]{3}")
# Poczatek pozycji łatanej przez nakładkę to pierwsze tyle znaków tekstu ze źródła.
_DLUGOSC_POCZATKU = 40
_WSTRZYMANE = "Nie potwierdziliśmy przepisu."
_BEZ_ZMIAN = "bez zmian"
_DATA_W_TEKSCIE = re.compile(r"\d{1,2}\.\d{1,2}\.\d{4}")
# Kwota w tekście bez `{nazwa}` nie zmieni się razem z przepisem, więc raport ją wypisuje.
_KWOTA = re.compile(r"\d[\d\s\u00a0]*(?:[,.]\d+)?\s?(?:zł|%)")
# Przypisek w nawiasie w źródle nie jest częścią zapisu jednostki, więc wypada przed sprawdzeniem.
_NAWIAS = re.compile(r"\s*\([^()]*\)")
# „w zw. z” łączy dwie podstawy, a podstawa ma wskazywać jedną jednostkę.
_W_ZW_Z = " w zw. z "


@dataclass(frozen=True, slots=True)
class Ustawienia:
    zrodlo: Path
    teksty: Path
    nakladki: Path
    wyjscie: Path
    katalog_kart: Path
    akty: tuple[tuple[str, str], ...]
    przepisy: ZbiorPrzepisow


@dataclass(slots=True)
class Raport:
    bledy: list[str] = field(default_factory=list)
    wiersze: list[str] = field(default_factory=list)
    akty_brak: set[str] = field(default_factory=set)
    # Gotowe sposoby po kodzie, w postaci tabeli TOML.
    dane: dict[str, dict[str, object]] = field(default_factory=dict)
    # Kody sposobów, które czekają na klucz przepisów, którego program jeszcze nie zna.
    czeka: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _Kontekst:
    kod: str
    u: Ustawienia
    bledy: list[str]
    wiersze: list[str]
    akty_brak: set[str]

    def blad(self, pole: str, tekst: str, numer: int | None = None) -> None:
        miejsce = pole if numer is None else f"{pole} pozycja {numer}"
        self.bledy.append(f"{self.kod} {miejsce}: {tekst}")

    def wiersz(self, tekst: str) -> None:
        self.wiersze.append(tekst)


@dataclass(slots=True)
class _Pozycja:
    # Napis aktu ze źródła; None dla podstawy dopisanej w nakładce, która ma już eli.
    akt: str | None
    eli: str | None
    jednostka: str
    cytat: str
    stan_na: date | None = None


def uruchom(u: Ustawienia, kody: list[str] | None, zapisz: bool) -> Raport:
    """Przelicza sposoby z `kody` (albo wszystkie, gdy None). Przy jakimkolwiek błędzie nic nie zapisuje."""
    raport = Raport()
    werdykty, karty_triki = _wczytaj_zrodlo(u.zrodlo)
    nakladki = _wczytaj_nakladki(u.nakladki)
    try:
        znane = frozenset(u.przepisy.klucze())
    except ValueError as blad:
        # Wadliwy zbiór przepisów psuje każdy sposób tak samo, więc jeden komunikat wystarczy.
        raport.bledy.append(f"przepisy: {blad}")
        return raport

    do_zrobienia: list[str] = []
    if kody is None:
        do_zrobienia = list(werdykty)
    else:
        for kod in kody:
            if kod not in werdykty:
                raport.bledy.append(f"{kod}: nie ma go w werdykty.json")
            else:
                do_zrobienia.append(kod)

    uruchomione: list[str] = []
    for kod in do_zrobienia:
        if not _KOD.fullmatch(kod):
            raport.bledy.append(f"{kod}: kod sposobu ma postać G i trzech cyfr")
            continue
        if kod in POMINIETE:
            raport.wiersze.append(f"POMINIETY {kod}: {POMINIETE[kod]}.")
            continue
        uruchomione.append(kod)
        kx = _Kontekst(kod, u, raport.bledy, raport.wiersze, raport.akty_brak)
        try:
            dane, czeka = _sposob(kx, werdykty[kod], karty_triki.get(kod), nakladki.get(kod), znane)
        except (KeyError, TypeError, ValueError) as blad:
            # Zła struktura wpisu źródła dotyczy tylko tego sposobu, reszta biegu idzie dalej.
            kx.blad("zrodlo", str(blad))
            dane, czeka = None, []
        if czeka:
            raport.czeka.append(kod)
        for klucz in czeka:
            raport.wiersze.append(f"{kod} czeka na {klucz}")
        # Spób czekający na klucz nie wchodzi do pliku, dopóki program nie zna tego klucza
        if dane is not None and not czeka:
            raport.dane[kod] = dane

    for kod in raport.dane:
        for karta in karty_triki.get(kod, []):
            if not (u.katalog_kart / f"{karta}.toml").is_file():
                raport.wiersze.append(f"KARTA BRAK W KATALOGU {kod}: {karta}.")

    if raport.bledy or not zapisz:
        return raport
    _zapisz(u, raport.dane, uruchomione, pelny=kody is None)
    return raport


def _sposob(
    kx: _Kontekst,
    e: Mapping[str, object],
    karty: list[str] | None,
    n: Mapping[str, object] | None,
    znane: frozenset[str],
) -> tuple[dict[str, object] | None, list[str]]:
    kod = kx.kod
    if n is None:
        kx.blad("nakładka", "brak wpisu w nakładce")
        return None, []
    if karty is None:
        kx.blad("karty", "brak wpisu w triki-karty.json")
        return None, []
    start = len(kx.bledy)
    for klucz in n:
        if klucz not in _POLA_NAKLADKI:
            kx.blad(klucz, "nieznane pole w nakładce")
    sprawdzono = n.get("sprawdzono")
    if not isinstance(sprawdzono, date):
        kx.blad("sprawdzono", "brak dnia, na który sprawdzono przepisy, albo nie jest datą")
        return None, []

    werdykt = str(e["werdykt"])
    dotyczy = _nak(kx, n, "dotyczy", list, [])
    wartosc = _nak(kx, n, "wartosc", list, [])

    warunki = [p["tekst"] for p in _lacz(kx, "warunek", [{"tekst": t} for t in _lista(e, "warunki")], n, "tekst")]
    if werdykt == "NIELEGALNE":
        for numer, tekst in enumerate(_lista(e, "jak_zrobic"), start=1):
            kx.wiersz(f"POMINIETY KROK {kod} {numer}: {tekst} Powód: sposób nielegalny nie ma kroków.")
        if _wpisy(kx, n, "krok"):
            kx.blad("krok", "sposób nielegalny nie ma kroków, więc wpis nakładki nie ma czego zmienić")
        kroki: list[str] = []
    else:
        kroki = [p["tekst"] for p in _lacz(kx, "krok", [{"tekst": t} for t in _lista(e, "jak_zrobic")], n, "tekst")]
    za = _lacz(
        kx,
        "za",
        [{"zrodlo": str(a["zrodlo"]), "teza": str(a["teza"])} for a in _tabele(e, "za")],
        n,
        "teza",
    )
    przeciw = _lacz(
        kx,
        "przeciw",
        [{"zrodlo": str(a["zrodlo"]), "teza": str(a["teza"])} for a in _tabele(e, "przeciw")],
        n,
        "teza",
    )
    orzeczenia = _lacz(
        kx,
        "orzeczenie",
        [{"sygnatura": str(o["sygnatura"]), "teza": str(o["teza"])} for o in _tabele(e, "orzeczenia")],
        n,
        "teza",
    )

    podstawy, wszystkie_znalezione = _podstawy(kx, e, n, sprawdzono)
    wstrzymane = ""
    if not podstawy or not wszystkie_znalezione:
        wstrzymane = _WSTRZYMANE
        powod = "brak podstaw" if not podstawy else "cytat nie stoi w tekście aktu"
        kx.wiersz(f"WSTRZYMANE {kod}: {powod}.")

    tekst_na_2027 = _nak(kx, n, "na_2027", str, str(e["na_2027"]))
    potwierdzone = _nak(kx, n, "zmiana_2027_sprawdzona", bool, False)
    if not tekst_na_2027.lower().startswith(_BEZ_ZMIAN) and not _DATA_W_TEKSCIE.search(tekst_na_2027) and not potwierdzone:
        kx.blad("na_2027", "nie zaczyna się od „BEZ ZMIAN” i nie ma daty ani zmiana_2027_sprawdzona = true")

    dane: dict[str, object] = {
        "nazwa": str(e["nazwa"]),
        "werdykt": werdykt,
        "dotyczy": dotyczy,
        "dotyczy_opis": _nak(kx, n, "dotyczy_opis", str, str(e["dla_kogo"])),
        "zdanie": _nak(kx, n, "zdanie", str, str(e["jednym_zdaniem"])),
        "warunki": warunki,
        "kroki": kroki,
        "ile_daje": _nak(kx, n, "ile_daje", str, str(e["ile_daje_naprawde"])),
        "co_moze_pojsc_zle": _nak(kx, n, "co_moze_pojsc_zle", str, str(e["co_moze_pojsc_zle"])),
        "co_mowia_zle": _nak(kx, n, "co_mowia_zle", str, str(e["co_mowia_zle"])),
        "na_2027": tekst_na_2027,
        "dlaczego": _nak(kx, n, "dlaczego", str, str(e.get("dlaczego", ""))),
        "za": za,
        "przeciw": przeciw,
        "orzeczenia": orzeczenia,
        "karty": list(karty),
        "podstawa": podstawy,
        "wartosc": wartosc,
        "sprawdzono": sprawdzono,
        "koniec_wedlug": _nak(kx, n, "koniec_wedlug", str, "KALENDARZ"),
        "po_koncu": _nak(kx, n, "po_koncu", str, ""),
        "kroki_po_koncu": _nak(kx, n, "kroki_po_koncu", list, []),
        "wstrzymane": wstrzymane,
    }
    # Daty i przykład zapisuje się tak, jak podała nakładka: typ sprawdza wczytanie sposobu.
    for klucz in ("obowiazuje_od", "obowiazuje_do", "przyklad"):
        if klucz in n:
            dane[klucz] = n[klucz]

    for pole in ("zdanie", "warunki", "kroki"):
        surowe = dane[pole]
        wartosci: list[object] = surowe if isinstance(surowe, list) else [surowe]
        for tekst in wartosci:
            if isinstance(tekst, str) and _KWOTA.search(tekst) and "{" not in tekst:
                kx.wiersz(f"KWOTA {kod} {pole}: kwota w tekście bez {{nazwa}}, więc nie zmieni się z przepisem.")

    if len(kx.bledy) > start:
        return None, []

    tekst = _toml_tekst({kod: dane})
    try:
        (sposob,) = wczytaj(tekst, kod)
    except ValueError as blad:
        kx.blad("zapis", str(blad))
        return None, []

    czeka = sorted({k for k in _klucze_uzyte(dane) if k.split("/")[0] not in znane})
    for komunikat in bledy_sposobu(sposob, kx.u.przepisy):
        if any(f"klucz {k} nie daje" in komunikat for k in czeka):
            continue
        kx.bledy.append(f"{kod} {komunikat}")
    if len(kx.bledy) > start:
        return None, czeka
    return dane, czeka


def _podstawy(
    kx: _Kontekst,
    e: Mapping[str, object],
    n: Mapping[str, object],
    sprawdzono: date,
) -> tuple[list[dict[str, object]], bool]:
    """Podstawy sposobu: źródło po rozbiciu „w zw. z”, poprawione nakładką, z cytatem sprawdzonym na dzień."""
    u = kx.u
    pozycje: list[_Pozycja] = []
    for p in _tabele(e, "podstawy"):
        for jednostka in _jednostki_zrodla(str(p["jednostka"])):
            pozycje.append(_Pozycja(akt=str(p["akt"]), eli=None, jednostka=jednostka, cytat=str(p["cytat"])))

    # Numer podstawy z nakładki liczy się po rozbiciu „w zw. z”, więc poprawki idą po dopisaniu pozycji źródła.
    uzyte: set[int] = set()
    for wpis in _wpisy(kx, n, "podstawa"):
        _sprawdz_pola(kx, wpis, {"numer", "eli", "jednostka", "stan_na"}, "podstawa")
        numer = _numer(kx, wpis, "podstawa", len(pozycje), uzyte)
        if numer is None:
            continue
        if not any(k in wpis for k in ("eli", "jednostka", "stan_na")):
            kx.blad("podstawa", "wpis ma podać eli, jednostka albo stan_na", numer)
            continue
        poz = pozycje[numer - 1]
        if "eli" in wpis:
            poz.eli = str(wpis["eli"])
        if "jednostka" in wpis:
            poz.jednostka = str(wpis["jednostka"])
        if "stan_na" in wpis:
            poz.stan_na = _data_wpisu(kx, wpis, "stan_na", "podstawa", numer)

    for wpis in _wpisy(kx, n, "podstawa_dodatkowa"):
        _sprawdz_pola(kx, wpis, {"eli", "jednostka", "cytat", "stan_na"}, "podstawa_dodatkowa")
        brak = [k for k in ("eli", "jednostka", "cytat") if k not in wpis]
        if brak:
            kx.blad("podstawa_dodatkowa", f"brak pola {', '.join(brak)}", len(pozycje) + 1)
            continue
        stan_na = _data_wpisu(kx, wpis, "stan_na", "podstawa_dodatkowa", len(pozycje) + 1) if "stan_na" in wpis else None
        pozycje.append(
            _Pozycja(
                akt=None,
                eli=str(wpis["eli"]),
                jednostka=str(wpis["jednostka"]),
                cytat=str(wpis["cytat"]),
                stan_na=stan_na,
            )
        )

    brzmienia: dict[int, list[str]] = {}
    for wpis in _wpisy(kx, n, "brzmienie"):
        _sprawdz_pola(kx, wpis, {"numer", "sha256", "powod"}, "brzmienie")
        numer = _numer(kx, wpis, "brzmienie", len(pozycje), None)
        if numer is None:
            continue
        sha = wpis.get("sha256")
        powod = wpis.get("powod")
        if not isinstance(sha, str) or not sha or not isinstance(powod, str) or not powod:
            kx.blad("brzmienie", "sha256 i powod mają być niepustym tekstem", numer)
            continue
        brzmienia.setdefault(numer, []).append(sha)

    wynik: list[dict[str, object]] = []
    wszystkie_znalezione = True
    for numer, poz in enumerate(pozycje, start=1):
        if poz.eli is None:
            try:
                poz.eli = rozpoznaj_akt(str(poz.akt), u.akty)
            except ValueError as blad:
                kx.akty_brak.add(str(poz.akt))
                kx.blad(
                    "podstawa",
                    f"{blad} Dopisz nazwę do karty_akty.toml albo podaj eli w nakładce.",
                    numer,
                )
                continue
        dzien = poz.stan_na if poz.stan_na is not None else sprawdzono
        podstawa = Podstawa(eli=poz.eli, jednostka=poz.jednostka, cytat=poz.cytat)
        try:
            cytat = sprawdz_cytat(u.przepisy, u.teksty, podstawa, dzien)
        except (ValueError, KeyError, Odmowa) as blad:
            kx.blad("podstawa", str(blad), numer)
            continue
        if not cytat.znaleziony:
            wszystkie_znalezione = False
        sha = ([cytat.sha256] if cytat.sha256 else []) + brzmienia.get(numer, [])
        for data in przyszle_brzmienia(u.teksty, podstawa, dzien):
            kx.wiersz(
                f"PRZYSZLE {kx.kod} podstawa {numer}: cytat stoi już w tekście od {data:%d.%m.%Y}. "
                f"Sumę tego brzmienia dopisz w nakładce jako [[{kx.kod}.brzmienie]]."
            )
        if not sha:
            kx.wiersz(f"PUSTY SHA {kx.kod} podstawa {numer}: {poz.jednostka} bez sumy brzmienia.")
        wpis_podstawy: dict[str, object] = {
            "eli": poz.eli,
            "jednostka": poz.jednostka,
            "cytat": poz.cytat,
            "sha256": sha,
        }
        if poz.stan_na is not None:
            wpis_podstawy["stan_na"] = poz.stan_na
        wynik.append(wpis_podstawy)
    return wynik, wszystkie_znalezione


def _lacz(
    kx: _Kontekst,
    nazwa: str,
    pozycje: list[dict[str, str]],
    n: Mapping[str, object],
    klucz_tekstu: str,
) -> list[dict[str, str]]:
    """Łata listę ze źródła wpisami nakładki: poprawiony tekst albo usunięcie z powodem."""
    dopuszcza_zrodlo = nazwa in ("za", "przeciw")
    dozwolone = {"numer", "poczatek", "tekst", "usun"} | ({"zrodlo"} if dopuszcza_zrodlo else set())
    uzyte: set[int] = set()
    poprawki: dict[int, Mapping[str, object]] = {}
    for wpis in _wpisy(kx, n, nazwa):
        _sprawdz_pola(kx, wpis, dozwolone, nazwa)
        numer = _numer(kx, wpis, nazwa, len(pozycje), uzyte)
        if numer is None:
            continue
        poczatek = wpis.get("poczatek")
        tekst_zrodla = pozycje[numer - 1][klucz_tekstu]
        if poczatek != tekst_zrodla[:_DLUGOSC_POCZATKU]:
            kx.blad(nazwa, "poczatek nie zgadza się z tekstem pozycji", numer)
            continue
        ma_tekst = "tekst" in wpis
        ma_usun = "usun" in wpis
        if ma_tekst == ma_usun:
            kx.blad(nazwa, "wpis ma mieć dokładnie jedno z pól tekst albo usun", numer)
            continue
        if "zrodlo" in wpis and not ma_tekst:
            kx.blad(nazwa, "zrodlo idzie tylko z tekstem", numer)
            continue
        poprawki[numer] = wpis

    wynik: list[dict[str, str]] = []
    for numer, poz in enumerate(pozycje, start=1):
        poprawka = poprawki.get(numer)
        if poprawka is None:
            wynik.append(poz)
            continue
        if "usun" in poprawka:
            kx.wiersz(f"POMINIETY {kx.kod} {nazwa} {numer}: {poz[klucz_tekstu]} Powód: {poprawka['usun']}")
            continue
        nowa = dict(poz)
        nowa[klucz_tekstu] = str(poprawka["tekst"])
        if "zrodlo" in poprawka:
            nowa["zrodlo"] = str(poprawka["zrodlo"])
        wynik.append(nowa)
    return wynik


def _jednostki_zrodla(tekst: str) -> list[str]:
    """Zapis jednostki ze źródła na zapis FC: bez przypisków w nawiasie, „w zw. z” rozbite na osobne podstawy."""
    czysty = _NAWIAS.sub("", tekst).strip()
    return [czesc.strip() for czesc in czysty.split(_W_ZW_Z)]


def _numer(
    kx: _Kontekst,
    wpis: Mapping[str, object],
    pole: str,
    najwiecej: int,
    uzyte: set[int] | None,
) -> int | None:
    numer = wpis.get("numer")
    if not isinstance(numer, int) or isinstance(numer, bool) or not 1 <= numer <= najwiecej:
        kx.blad(pole, f"numer {numer!r} nie wskazuje pozycji")
        return None
    if uzyte is not None:
        if numer in uzyte:
            kx.blad(pole, "dwa wpisy dla tej samej pozycji", numer)
            return None
        uzyte.add(numer)
    return numer


def _wpisy(kx: _Kontekst, n: Mapping[str, object], klucz: str) -> list[Mapping[str, object]]:
    wartosc = n.get(klucz, [])
    if not isinstance(wartosc, list) or not all(isinstance(w, dict) for w in wartosc):
        kx.blad(klucz, "oczekiwano listy tabel")
        return []
    return list(wartosc)


def _sprawdz_pola(kx: _Kontekst, wpis: Mapping[str, object], dozwolone: set[str], pole: str) -> None:
    for klucz in wpis:
        if klucz not in dozwolone:
            kx.blad(pole, f"nieznane pole {klucz}")


def _data_wpisu(kx: _Kontekst, wpis: Mapping[str, object], klucz: str, pole: str, numer: int) -> date | None:
    wartosc = wpis.get(klucz)
    if not isinstance(wartosc, date):
        kx.blad(pole, f"{klucz} ma być datą", numer)
        return None
    return wartosc


def _nak(kx: _Kontekst, n: Mapping[str, object], klucz: str, typ: type[_T], domyslna: _T) -> _T:
    """Wartość z nakładki o oczekiwanym typie. Zły typ to błąd sposobu, a brak klucza daje wartość domyślną."""
    if klucz not in n:
        return domyslna
    wartosc = n[klucz]
    if not isinstance(wartosc, typ) or (typ is int and isinstance(wartosc, bool)):
        kx.blad(klucz, f"oczekiwano {typ.__name__}")
        return domyslna
    return wartosc


def _lista(t: Mapping[str, object], klucz: str) -> list[str]:
    wartosc = t[klucz]
    if not isinstance(wartosc, list):
        raise ValueError(f"{klucz} w źródle ma być listą")
    return [str(w) for w in wartosc]


def _tabele(t: Mapping[str, object], klucz: str) -> list[Mapping[str, object]]:
    wartosc = t.get(klucz, [])
    if not isinstance(wartosc, list):
        raise ValueError(f"{klucz} w źródle ma być listą")
    return [w for w in wartosc if isinstance(w, dict)]


def _klucze_uzyte(dane: Mapping[str, object]) -> list[str]:
    wynik: list[str] = []
    wartosci = dane.get("wartosc", [])
    if isinstance(wartosci, list):
        wynik.extend(str(w["klucz"]) for w in wartosci if isinstance(w, dict) and "klucz" in w)
    przyklad = dane.get("przyklad")
    if isinstance(przyklad, dict):
        klucze = przyklad.get("klucze", [])
        if isinstance(klucze, list):
            wynik.extend(str(k["klucz"]) for k in klucze if isinstance(k, dict) and "klucz" in k)
    return wynik


def _wczytaj_zrodlo(zrodlo: Path) -> tuple[dict[str, Mapping[str, object]], dict[str, list[str]]]:
    werdykty = json.loads((zrodlo / "werdykty.json").read_text(encoding="utf-8"))
    triki = json.loads((zrodlo / "triki-karty.json").read_text(encoding="utf-8"))
    if not isinstance(werdykty, list) or not isinstance(triki, list):
        raise ValueError("werdykty.json i triki-karty.json mają być listami")
    wynik_werdyktow = {str(e["kod"]): e for e in werdykty}
    wynik_kart = {str(t["kod"]): [str(k) for k in t["karty"]] for t in triki}
    return wynik_werdyktow, wynik_kart


def _wczytaj_nakladki(katalog: Path) -> dict[str, Mapping[str, object]]:
    wynik: dict[str, Mapping[str, object]] = {}
    if not katalog.is_dir():
        return wynik
    for plik in sorted(katalog.glob("*.toml")):
        for kod, tabela in tomllib.loads(plik.read_text(encoding="utf-8")).items():
            if kod in wynik:
                raise ValueError(f"{kod} stoi w dwóch plikach nakładki")
            if not isinstance(tabela, dict):
                raise ValueError(f"{plik.name}: {kod} ma być tabelą")
            wynik[kod] = tabela
    return wynik


def _wczytaj_akty(plik: Path) -> tuple[tuple[str, str], ...]:
    dane = tomllib.loads(plik.read_text(encoding="utf-8"))
    pary: list[tuple[str, str]] = []
    for napis, eli in dane.items():
        if not isinstance(eli, str):
            raise ValueError(f"{plik.name}: wartość dla „{napis}” musi być ELI.")
        pary.append((napis, eli))
    return tuple(pary)


def _nazwa_pliku(kod: str) -> str:
    # Setka numerem kodu: G001 do G099 w G0.toml, G100 do G199 w G1.toml.
    return f"G{int(kod[1:]) // 100}.toml"


def _zapisz(u: Ustawienia, dane: Mapping[str, Mapping[str, object]], kody: list[str], pelny: bool) -> None:
    grupy: dict[str, list[str]] = {}
    for kod in kody:
        grupy.setdefault(_nazwa_pliku(kod), []).append(kod)
    u.wyjscie.mkdir(parents=True, exist_ok=True)
    for nazwa, grupa in sorted(grupy.items()):
        plik = u.wyjscie / nazwa
        stan: dict[str, Mapping[str, object]] = {}
        # Bieg na podanych kodach zmienia tylko je, reszta pliku zostaje.
        if not pelny and plik.is_file():
            stan = dict(tomllib.loads(plik.read_text(encoding="utf-8")))
        for kod in grupa:
            stan.pop(kod, None)
            if kod in dane:
                stan[kod] = dane[kod]
        if stan:
            posortowany = {kod: stan[kod] for kod in sorted(stan)}
            tekst = _toml_tekst(posortowany)
            if tomllib.loads(tekst) != posortowany:
                raise ValueError(f"{nazwa}: zapis TOML nie wraca do tych samych danych")
            nowe = tekst.encode("utf-8")
            # Bajty zapisuje się tylko przy zmianie, żeby drugi bieg na tych samych danych nie ruszał pliku.
            if not plik.is_file() or plik.read_bytes() != nowe:
                plik.write_bytes(nowe)
        elif plik.is_file():
            plik.unlink()


def _toml_tekst(dane: Mapping[str, Mapping[str, object]]) -> str:
    linie: list[str] = []
    for kod, tabela in dane.items():
        _tabela(tabela, kod, linie, tablica=False)
    return "\n".join(linie).lstrip("\n") + "\n"


def _tabela(t: Mapping[str, object], nazwa: str, linie: list[str], tablica: bool) -> None:
    linie.extend(["", f"[[{nazwa}]]" if tablica else f"[{nazwa}]"])
    zagniezdzone: list[tuple[str, object]] = []
    for klucz, wartosc in t.items():
        if isinstance(wartosc, dict) or _tablica_tabel(wartosc):
            zagniezdzone.append((klucz, wartosc))
        else:
            linie.append(f"{klucz} = {_wartosc(wartosc)}")
    for klucz, wartosc in zagniezdzone:
        sciezka = f"{nazwa}.{klucz}"
        if isinstance(wartosc, dict):
            _tabela(wartosc, sciezka, linie, tablica=False)
        elif isinstance(wartosc, list):
            for element in wartosc:
                _tabela(element, sciezka, linie, tablica=True)


def _tablica_tabel(wartosc: object) -> bool:
    return isinstance(wartosc, list) and bool(wartosc) and all(isinstance(e, dict) for e in wartosc)


def _wartosc(wartosc: object) -> str:
    if isinstance(wartosc, bool):
        return "true" if wartosc else "false"
    if isinstance(wartosc, int):
        return str(wartosc)
    if isinstance(wartosc, str):
        return json.dumps(wartosc, ensure_ascii=False)
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    if isinstance(wartosc, list):
        return "[" + ", ".join(_wartosc(e) for e in wartosc) + "]"
    raise ValueError(f"typ {type(wartosc).__name__} nie ma zapisu w TOML")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zamienia JSON sposobów doradcy na pliki TOML z nakładką.")
    parser.add_argument("--zrodlo", required=True, type=Path, help="katalog z werdykty.json i triki-karty.json")
    parser.add_argument("--teksty", required=True, type=Path, help="katalog tekstów aktów, jak w akty.toml")
    parser.add_argument("--kody", help="sposoby po przecinku, np. G330,G177; bez opcji cały zbiór")
    parser.add_argument("--sprawdz", action="store_true", help="tylko sprawdza, niczego nie zapisuje")
    args = parser.parse_args(argv)
    kody = None if args.kody is None else [k.strip() for k in args.kody.split(",") if k.strip()]
    u = Ustawienia(
        zrodlo=args.zrodlo,
        teksty=args.teksty,
        nakladki=NAKLADKI,
        wyjscie=KATALOG_SPOSOBOW,
        katalog_kart=KATALOG_KART,
        akty=_wczytaj_akty(AKTY_KART),
        przepisy=zbior.wczytaj(),
    )
    raport = uruchom(u, kody, zapisz=not args.sprawdz)
    for wiersz in raport.wiersze:
        print(wiersz)
    for blad in raport.bledy:
        print(f"BŁĄD {blad}")
    if raport.akty_brak:
        print("BRAKUJĄCE AKTY: " + "; ".join(sorted(raport.akty_brak)))
    print(
        f"Sposoby: gotowe {len(raport.dane)}, czekają na klucz {len(raport.czeka)}, "
        f"błędy {len(raport.bledy)}."
    )
    return 1 if raport.bledy else 0


if __name__ == "__main__":
    sys.exit(main())
