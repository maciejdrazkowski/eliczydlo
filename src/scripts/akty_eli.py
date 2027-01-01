"""Trwałe miejsce tekstów aktów: przyjęcie źródeł, kontrola i przepisanie ścieżek ZBIOR.

Katalog tekstów aktów podaje zmienna środowiskowa `ELICZYDLO_AKTY_ELI`. Ma układ:

    akty/<AKT>/<TEKST>-<T|U>/tekst.txt, meta.json   (ukośniki zamienione na kreski)
    wycinki/<nazwa>.txt, wycinki/SHA256SUMS
    zbior-sciezki.tsv

Pozostałe źródła dają argumenty poleceń: `przyjmij` katalog research oraz `--indeks`, `--zbior`
i `--oryginaly`; `przepisz_sciezki` plik ZBIOR. Bez zmiennej (poza `zmiany`) skrypt kończy się kodem 2.

Linie `GG:MM:SS eli: proxy` to postęp pobierania, nie treść aktu. Usuwa się je
z tekstu, więc numer linii w kopii jest mniejszy o liczbę usuniętych linii przed nim.

`brzmienia` zapisuje brzmienia jednostek do `src/eliczydlo/przepisy/jednostki/`. Skrypt importuje
`_jednostki`, a ten pakiet `eliczydlo`, więc uruchamia się go z `PYTHONPATH=src`.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
import tomllib
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path

from _jednostki import (
    data_zmiany_z_artykulu,
    jednostka_nieobecna,
    podstawy_danych,
    podstawy_regul,
    popraw_magazyn,
    rozdziel_brzmienia,
    wytnij_jednostke,
    zepsute_kodowanie,
)

#: Zmienna z katalogiem tekstów aktów. Brak wartości kończy polecenia, które czytają lub piszą teksty.
ZMIENNA_KATALOGU = "ELICZYDLO_AKTY_ELI"
#: Pakiet `eliczydlo`: `moduly/` z podstawami, `przepisy/dane/`, wykaz `przepisy/akty.toml` i `przepisy/jednostki/`.
PAKIET = Path(__file__).resolve().parents[1] / "eliczydlo"
ZRODLA = ("research58", "research59")

PROXY = re.compile(rb"^\d\d:\d\d:\d\d eli: proxy")
PROXY_TEKSTU = re.compile(r"^\d\d:\d\d:\d\d eli: proxy")
NAGLOWEK = re.compile(r"^# (DU|MP) (\d{4}) poz\. (\d+) \S+ tekst")
PREFIKS = re.compile(r"^(DU|MP)-(\d{4})-(\d+)")
TJ = re.compile(r"\.tj-(\d{4})-(\d+)\.txt$")
ADRES = re.compile(r"^ELI_TEXT_SOURCE_PDF=(\S+)")
STAN = re.compile(r"stan prawny na (\d{4})-(\d{2})-(\d{2})")
PODSTAWA = re.compile(r"Opracowano na podstawie: t\.j\. (.*?)\. To t\.j\.", re.DOTALL)
POZYCJA = re.compile(r"(?:z (\d{4}) r\. poz\. )?(\d+)")
ZMIANA = re.compile(r"^\s*- Dz\. ?U\. (\d{4}) poz\. (\d+)")
ZNACZNIK_ZMIAN = "odnotowano zmiany"

#: Pola `meta.json` w stałej kolejności. `null` wolno tylko w trzech z nich.
POLA_META = (
    "eli",
    "eli_tekstu",
    "rodzaj",
    "stan_prawny",
    "pobrano",
    "adres",
    "sha256_txt",
    "sha256_pdf",
    "uwzglednione",
    "nieuwzglednione",
)
POLA_NULLOWALNE = frozenset({"stan_prawny", "pobrano", "sha256_pdf"})
KOLUMNY_SCIEZEK = ("id", "stary_plik", "stara_linia", "nowy_plik", "nowa_linia")
#: Akt bazowy tekstów, których ZBIOR nie określa jednoznacznie albo nie określa wcale.
#: Wpisy ustalono z tytułu aktu w API ELI (`title`). Obwieszczenie tekstu jednolitego
#: bez ustalonego aktu bazowego tu nie trafia, bo wtedy akt bazowy trzeba znaleźć w treści.
#: Samodzielna ustawa albo rozporządzenie to własny akt. DU/2026/1240 to obwieszczenie
#: tekstu jednolitego ustawy z 2003 r. (DU/2003/2255), a wiersze ZBIOR W1-123 i W1-124
#: podają DU/2003/1255, czyli rozporządzenie o organach celnych.
AKTY_RECZNE: dict[str, str] = {
    "DU/2026/1240": "DU/2003/2255",
    "DU/2025/111": "DU/1997/926",
    "DU/2026/1510": "DU/2026/1510",
    "DU/2015/2009": "DU/2015/2009",
    "DU/2015/2154": "DU/2015/2154",
    "DU/2024/1902": "DU/2024/1902",
    "DU/2023/1059": "DU/2023/1059",
    "DU/2024/852": "DU/2024/852",
    "DU/2024/1078": "DU/2024/1078",
    "DU/2024/1362": "DU/2024/1362",
    "DU/2024/1915": "DU/2024/1915",
    "DU/2025/769": "DU/2025/769",
    "DU/2026/176": "DU/2026/176",
    "DU/2026/203": "DU/2026/203",
    "DU/2026/25": "DU/2026/25",
    "DU/2026/473": "DU/2026/473",
    "DU/2026/644": "DU/2026/644",
    "DU/2026/846": "DU/2026/846",
    "DU/2026/875": "DU/2026/875",
    "DU/2026/1098": "DU/2026/1098",
    "DU/2026/1440": "DU/2026/1440",
    "DU/2026/1509": "DU/2026/1509",
    "DU/2026/1542": "DU/2026/1542",
    "DU/2026/1745": "DU/2026/1745",
    "DU/2025/1691": "DU/1960/168",
    "DU/2026/468": "DU/1964/296",
    "DU/2026/478": "DU/1983/207",
    "DU/2026/795": "DU/1964/93",
    "DU/2026/913": "DU/2003/535",
    "DU/2026/91": "DU/2004/1205",
    "DU/2026/1311": "DU/1966/151",
    "DU/2022/1771": "DU/2017/1831",
}
ADRES_API = "https://api.sejm.gov.pl/eli/acts/{pub}/{rok}/{poz}"


@dataclass(frozen=True, slots=True)
class Raport:
    """Wynik `przyjmij` albo `sprawdz`. Pusta lista `roznice` oznacza zgodność."""

    wejscia: int
    przyjete: tuple[str, ...]
    pominiete: tuple[tuple[str, str], ...]
    wycinki: tuple[str, ...]
    wycinki_w_tekstach: tuple[str, ...]
    roznice: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Naglowek:
    """Dane z nagłówka tekstu. `typ_adresu` to litera z adresu PDF: U, T, O albo None."""

    eli: str
    typ_adresu: str | None
    adres: str | None
    html: bool
    rodzaj: str | None
    stan_prawny: date | None
    uwzglednione: tuple[str, ...]
    nieuwzglednione: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WpisIndeksu:
    """Wiersz `AKTY-INDEKS.tsv`: akt bazowy, tekst jednolity i jego stan prawny."""

    akt: str
    tekst: str
    stan_prawny: date | None


@dataclass(frozen=True, slots=True)
class Zrodlo:
    """Plik źródłowy z jednej grupy `research58` albo `research59`."""

    nazwa: str
    grupa: str
    dane: bytes


@dataclass(frozen=True, slots=True)
class Plan:
    """Tekst gotowy do zapisu: akt bazowy, nagłówek po uzupełnieniu, treść bez linii postępu."""

    akt: str
    naglowek: Naglowek
    dane: bytes
    pobrano: date | None


@dataclass(frozen=True, slots=True)
class Tekst:
    """Przyjęty tekst: ELI tekstu, suma `tekst.txt` i katalog względem korzenia."""

    eli: str
    sha: str
    wzgledna: str
    dane: bytes


def usun_postep(dane: bytes) -> bytes:
    """Zwraca dane bez linii postępu proxy. Końce linii pozostałych linii zostają bez zmian."""
    return b"".join(linia for linia in dane.splitlines(keepends=True) if PROXY.match(linia) is None)


def nowy_numer(dane: bytes, numer: int) -> int | None:
    """Numer linii po usunięciu linii postępu albo `None`, gdy linii nie ma lub jest linią postępu."""
    linie = dane.splitlines(keepends=True)
    if not 1 <= numer <= len(linie) or PROXY.match(linie[numer - 1]) is not None:
        return None
    return sum(1 for linia in linie[:numer] if PROXY.match(linia) is None)


def sha256(dane: bytes) -> str:
    return hashlib.sha256(dane).hexdigest()


def _kreska(eli: str) -> str:
    return eli.replace("/", "-")


def _rozbij_linie(wartosc: str) -> tuple[str, int] | None:
    """Rozbija `plik:numer` z ZBIOR albo zwraca `None`, gdy wartość jest pusta lub zła."""
    plik, sep, numer = wartosc.rpartition(":")
    if not sep or not plik or not numer.isdigit():
        return None
    return plik, int(numer)


def _to_wycinek(nazwa: str) -> bool:
    return ".fragment-" in nazwa or ".zalacznik" in nazwa


def _powod_pominiecia(nazwa: str) -> str | None:
    """Powód odrzucenia po samej nazwie albo `None`, gdy plik może być tekstem lub wycinkiem."""
    if nazwa.endswith((".BLAD", ".err")):
        return "błąd pobrania"
    if not nazwa.endswith(".txt"):
        return "nie plik tekstu (txt)"
    if nazwa.endswith((".meta.txt", ".odniesienia.txt")):
        return "metadane lub odniesienia aktu, nie tekst"
    return None


def _eli_z_nazwy(nazwa: str) -> str | None:
    """ELI tekstu wynikający z nazwy: z części `.tj-R-N` albo z prefiksu `DU-R-N`."""
    prefiks = PREFIKS.match(nazwa)
    if prefiks is None:
        return None
    tj = TJ.search(nazwa)
    if tj is not None:
        return f"{prefiks.group(1)}/{tj.group(1)}/{tj.group(2)}"
    return f"{prefiks.group(1)}/{prefiks.group(2)}/{prefiks.group(3)}"


def czytaj_naglowek(tekst: str) -> Naglowek | None:
    """Odczytuje nagłówek tekstu albo zwraca `None`, gdy pierwsza treść nie jest nagłówkiem tekstu.

    Linie postępu proxy i puste linie przed nagłówkiem są pomijane, bo pobieranie
    dopisuje je na początku pliku.
    """
    linie = [l for l in tekst.splitlines() if PROXY_TEKSTU.match(l) is None]
    while linie and not linie[0].strip():
        linie.pop(0)
    if not linie:
        return None
    m = NAGLOWEK.match(linie[0])
    if m is None:
        return None
    eli = f"{m.group(1)}/{m.group(2)}/{m.group(3)}"
    czolo = linie[:12]
    adres: str | None = None
    for linia in czolo:
        a = ADRES.match(linia)
        if a is not None:
            adres = a.group(1)
            break
    typ: str | None = None
    if adres is not None:
        if "/text/U/" in adres:
            typ = "U"
        elif "/text/T/" in adres:
            typ = "T"
        elif "/text/O/" in adres:
            typ = "O"
    stan: date | None = None
    s = STAN.search("\n".join(czolo))
    if s is not None:
        stan = date(int(s.group(1)), int(s.group(2)), int(s.group(3)))
    uwzglednione: tuple[str, ...] = ()
    p = PODSTAWA.search("\n".join(linie[:60]))
    if p is not None:
        uwzglednione = _rozwin_pozycje(p.group(1), eli, m.group(1))
    nieuwzglednione: list[str] = []
    w_zmianach = False
    for linia in linie[:120]:
        if ZNACZNIK_ZMIAN in linia:
            w_zmianach = True
            continue
        if not w_zmianach:
            continue
        z = ZMIANA.match(linia)
        if z is not None:
            nowy = f"{m.group(1)}/{z.group(1)}/{z.group(2)}"
            if nowy not in nieuwzglednione:
                nieuwzglednione.append(nowy)
        elif nieuwzglednione:
            break
    return Naglowek(
        eli=eli,
        typ_adresu=typ,
        adres=adres,
        html="(z text.html" in linie[0],
        rodzaj=None,
        stan_prawny=stan,
        uwzglednione=uwzglednione,
        nieuwzglednione=tuple(x for x in nieuwzglednione if x not in uwzglednione and x != eli),
    )


def _rozwin_pozycje(tekst: str, eli: str, pub: str) -> tuple[str, ...]:
    """Lista „z 2026 r. poz. 592, 779, z 2025 r. poz. 5” jako ELI bez samego tekstu."""
    wynik: list[str] = []
    rok = ""
    for rok_tekstu, numer in POZYCJA.findall(tekst):
        if rok_tekstu:
            rok = rok_tekstu
        if not rok:
            continue
        kandydat = f"{pub}/{rok}/{numer}"
        if kandydat != eli and kandydat not in wynik:
            wynik.append(kandydat)
    return tuple(wynik)


def czytaj_indeks(sciezka: Path) -> dict[str, WpisIndeksu]:
    """Indeks po nazwie pliku. Kolumny: `plik`, `akt_bazowy`, `tekst_jednolity`, `stan_prawny_tj`."""
    wynik: dict[str, WpisIndeksu] = {}
    with sciezka.open(encoding="utf-8", newline="") as f:
        for wiersz in csv.DictReader(f, delimiter="\t"):
            stan_tekst = wiersz["stan_prawny_tj"].strip()
            wynik[wiersz["plik"]] = WpisIndeksu(
                akt=wiersz["akt_bazowy"].strip(),
                tekst=wiersz["tekst_jednolity"].strip(),
                stan_prawny=date.fromisoformat(stan_tekst) if stan_tekst else None,
            )
    return wynik


def czytaj_zbior(sciezka: Path) -> list[dict[str, str]]:
    """Wiersze ZBIOR bez zmian. Tylko odczyt."""
    with sciezka.open(encoding="utf-8", newline="") as f:
        return [dict(w) for w in csv.DictReader(f, delimiter="\t")]


def _akty_po_pliku(wiersze: list[dict[str, str]]) -> dict[str, Counter[str]]:
    """Dla nazwy pliku zlicza `akt_eli` wierszy ZBIOR, które wskazują ten plik."""
    wynik: dict[str, Counter[str]] = {}
    for w in wiersze:
        rozbicie = _rozbij_linie(w["eli_plik_linia"])
        if rozbicie is None:
            continue
        nazwa = rozbicie[0].rsplit("/", 1)[-1]
        wynik.setdefault(nazwa, Counter())[w["akt_eli"].strip()] += 1
    return wynik


def _linie_po_pliku(wiersze: list[dict[str, str]]) -> dict[str, list[int]]:
    """Numery linii z ZBIOR dla każdej nazwy pliku."""
    wynik: dict[str, list[int]] = {}
    for w in wiersze:
        rozbicie = _rozbij_linie(w["eli_plik_linia"])
        if rozbicie is None:
            continue
        wynik.setdefault(rozbicie[0].rsplit("/", 1)[-1], []).append(rozbicie[1])
    return wynik


def _pobrano(nazwa: str, oryginaly: tuple[Path, ...]) -> date | None:
    """Data modyfikacji oryginału z proxy. Bez oryginału `None`."""
    for katalog in oryginaly:
        p = katalog / nazwa
        if p.is_file():
            return datetime.fromtimestamp(p.stat().st_mtime).date()
    return None


def _ogloszenie_z_api(eli: str) -> date | None:
    """Dzień ogłoszenia aktu z API ELI (pole `promulgation`) albo `None`, gdy API go nie podaje."""
    pub, rok, poz = eli.split("/")
    with urllib.request.urlopen(ADRES_API.format(pub=pub, rok=rok, poz=poz), timeout=60) as odp:
        dane = json.loads(odp.read().decode("utf-8"))
    if not isinstance(dane, dict):
        return None
    wartosc = dane.get("promulgation")
    if not isinstance(wartosc, str) or not wartosc:
        return None
    return date.fromisoformat(wartosc)


def _plan(
    z: Zrodlo,
    wpisy: dict[str, WpisIndeksu],
    akty_pliku: dict[str, Counter[str]],
    oryginaly: tuple[Path, ...],
    ogloszenie: Callable[[str], date | None],
) -> Plan | str:
    """Plan zapisu tekstu albo powód pominięcia."""
    try:
        tekst = z.dane.decode("utf-8")
    except UnicodeDecodeError:
        return "tekst nie jest w UTF-8"
    naglowek = czytaj_naglowek(tekst)
    if naglowek is None:
        return "brak nagłówka tekstu"
    if _eli_z_nazwy(z.nazwa) != naglowek.eli:
        return "nazwa pliku nie zgadza się z nagłówkiem"
    if naglowek.typ_adresu == "U":
        rodzaj = "U"
    elif naglowek.typ_adresu in ("T", "O"):
        rodzaj = "T"
    elif naglowek.html and TJ.search(z.nazwa) is not None:
        # Tekst HTML z nazwą `.tj-` to tekst jednolity, czyli rodzaj U.
        rodzaj = "U"
    elif naglowek.eli in AKTY_RECZNE:
        # Tekst HTML bez tj to samodzielny akt, bo tytuł w API nie jest obwieszczeniem.
        rodzaj = "T"
    else:
        return "rodzaj nieustalony: brak adresu PDF i nazwa bez tj"
    adres = naglowek.adres
    if adres is None:
        pub, rok, poz = naglowek.eli.split("/")
        adres = f"https://api.sejm.gov.pl/eli/acts/{pub}/{rok}/{poz}/text.html"

    wpis = wpisy.get(z.nazwa)
    if wpis is not None:
        if wpis.tekst != naglowek.eli:
            return "indeks podaje inny tekst niż nagłówek"
        akt = wpis.akt
    elif naglowek.eli in AKTY_RECZNE:
        akt = AKTY_RECZNE[naglowek.eli]
    else:
        akty = akty_pliku.get(z.nazwa, Counter())
        if len(akty) > 1:
            return "sprzeczny akt bazowy w ZBIOR: " + ", ".join(sorted(akty))
        if len(akty) == 1:
            akt = next(iter(akty))
        elif naglowek.typ_adresu == "O":
            # Akt bez tekstu jednolitego: jego ELI jest aktem bazowym.
            akt = naglowek.eli
        else:
            return "akt bazowy nieustalony: brak w indeksie, tabeli AKTY_RECZNE i ZBIOR"

    stan = naglowek.stan_prawny
    if stan is None and wpis is not None:
        stan = wpis.stan_prawny
    if stan is None and naglowek.typ_adresu == "O":
        # Tekst ogłoszony bez tekstu jednolitego: stan prawny to dzień ogłoszenia.
        stan = ogloszenie(naglowek.eli)
    return Plan(
        akt=akt,
        naglowek=replace(naglowek, rodzaj=rodzaj, adres=adres, stan_prawny=stan),
        dane=usun_postep(z.dane),
        pobrano=_pobrano(z.nazwa, oryginaly),
    )


def _czytaj_meta(sciezka: Path) -> dict[str, object]:
    dane = json.loads(sciezka.read_text(encoding="utf-8"))
    if not isinstance(dane, dict):
        raise ValueError("meta.json nie jest obiektem")
    return {str(k): v for k, v in dane.items()}


def _zapisz_tekst(korzen: Path, plan: Plan) -> tuple[Tekst, bool] | str:
    """Zapisuje tekst. Zwraca `(tekst, nowy)` albo powód pominięcia. Nic nie nadpisuje."""
    n = plan.naglowek
    sha = sha256(plan.dane)
    baza = korzen / "akty" / _kreska(plan.akt) / f"{_kreska(n.eli)}-{n.rodzaj}"
    cel = baza
    if baza.exists():
        if str(_czytaj_meta(baza / "meta.json")["sha256_txt"]) == sha:
            return Tekst(n.eli, sha, baza.relative_to(korzen).as_posix(), plan.dane), False
        if plan.pobrano is None:
            return "inna suma tego samego tekstu i brak daty pobrania"
        cel = baza.with_name(f"{baza.name}-{plan.pobrano.isoformat()}")
        if cel.exists():
            if str(_czytaj_meta(cel / "meta.json")["sha256_txt"]) == sha:
                return Tekst(n.eli, sha, cel.relative_to(korzen).as_posix(), plan.dane), False
            return "kolizja katalogu tekstu"
    cel.mkdir(parents=True)
    (cel / "tekst.txt").write_bytes(plan.dane)
    meta: dict[str, object] = {
        "eli": plan.akt,
        "eli_tekstu": n.eli,
        "rodzaj": n.rodzaj,
        "stan_prawny": n.stan_prawny.isoformat() if n.stan_prawny else None,
        "pobrano": plan.pobrano.isoformat() if plan.pobrano else None,
        "adres": n.adres,
        "sha256_txt": sha,
        "sha256_pdf": None,
        "uwzglednione": list(n.uwzglednione),
        "nieuwzglednione": list(n.nieuwzglednione),
    }
    (cel / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return Tekst(n.eli, sha, cel.relative_to(korzen).as_posix(), plan.dane), True


def _miejsce(
    nazwa: str,
    orig: bytes,
    numer: int,
    teksty: tuple[Tekst, ...],
    wycinki: frozenset[str],
) -> tuple[str, int] | None:
    """Nowe miejsce linii: (plik względem korzenia, numer linii) albo `None`.

    Pełny tekst rozpoznaje się po sumie. Wycinek dostaje linię pełnego tekstu, gdy
    dokładnie jedna linia tego tekstu ma tę samą treść. W przeciwnym razie zostaje
    w `wycinki/`, o ile tam jest.
    """
    nowy = nowy_numer(orig, numer)
    if nowy is None:
        return None
    if not _to_wycinek(nazwa):
        sha = sha256(usun_postep(orig))
        for t in teksty:
            if t.sha == sha:
                return f"{t.wzgledna}/tekst.txt", nowy
        return None
    linia = orig.splitlines(keepends=True)[numer - 1]
    prefiks = PREFIKS.match(nazwa)
    if prefiks is not None:
        eli = f"{prefiks.group(1)}/{prefiks.group(2)}/{prefiks.group(3)}"
        trafienia = [
            (t, i)
            for t in teksty
            if t.eli == eli
            for i, l in enumerate(t.dane.splitlines(keepends=True))
            if l == linia
        ]
        if len(trafienia) == 1:
            t, i = trafienia[0]
            return f"{t.wzgledna}/tekst.txt", i + 1
    if nazwa in wycinki:
        return f"wycinki/{nazwa}", nowy
    return None


def _zapisz_wycinki(korzen: Path, do_kopii: list[tuple[str, bytes]]) -> None:
    """Zapisuje wycinki i przelicza `SHA256SUMS` z tego, co jest w katalogu."""
    katalog = korzen / "wycinki"
    katalog.mkdir(parents=True, exist_ok=True)
    for nazwa, dane in do_kopii:
        (katalog / nazwa).write_bytes(dane)
    sumy = [f"{sha256((katalog / p.name).read_bytes())}  {p.name}\n" for p in sorted(katalog.iterdir()) if p.name != "SHA256SUMS"]
    (katalog / "SHA256SUMS").write_text("".join(sumy), encoding="utf-8")


def przyjmij(
    katalog: Path,
    *,
    korzen: Path,
    indeks: Path,
    zbior: Path,
    oryginaly: tuple[Path, ...],
    ogloszenie: Callable[[str], date | None] = _ogloszenie_z_api,
) -> Raport:
    """Przyjmuje teksty z `katalog/research58` i `katalog/research59` do `korzen`.

    Pliki bez tekstu, bez nagłówka albo bez aktu bazowego trafiają na listę pominiętych
    z powodem. Duplikat tekstu i wycinek zawarty w tekście też są na tej liście albo
    w `wycinki_w_tekstach`. Pliki zapisanych tekstów nie są nadpisywane.
    """
    wpisy = czytaj_indeks(indeks)
    wiersze = czytaj_zbior(zbior)
    akty_pliku = _akty_po_pliku(wiersze)
    linie_pliku = _linie_po_pliku(wiersze)
    pominiete: list[tuple[str, str]] = []
    teksty_zrodla: list[Zrodlo] = []
    wycinki_zrodla: dict[str, Zrodlo] = {}
    wejscia = 0
    for grupa in ZRODLA:
        for wpis in sorted((katalog / grupa).iterdir()):
            etykieta = f"{grupa}/{wpis.name}"
            if wpis.is_dir():
                pominiete.append((f"{grupa}/{wpis.name}/", "katalog roboczy, nie tekst aktu"))
                continue
            wejscia += 1
            z = Zrodlo(nazwa=wpis.name, grupa=grupa, dane=wpis.read_bytes())
            powod = _powod_pominiecia(z.nazwa)
            if powod is not None:
                pominiete.append((etykieta, powod))
            elif _to_wycinek(z.nazwa):
                if z.nazwa in wycinki_zrodla and wycinki_zrodla[z.nazwa].dane != z.dane:
                    pominiete.append((etykieta, "wycinek o tej nazwie, ale innej treści"))
                wycinki_zrodla.setdefault(z.nazwa, z)
            else:
                teksty_zrodla.append(z)

    teksty: dict[str, Tekst] = {}
    przyjete: list[str] = []
    for z in teksty_zrodla:
        etykieta = f"{z.grupa}/{z.nazwa}"
        plan = _plan(z, wpisy, akty_pliku, oryginaly, ogloszenie)
        if isinstance(plan, str):
            pominiete.append((etykieta, plan))
            continue
        wynik = _zapisz_tekst(korzen, plan)
        if isinstance(wynik, str):
            pominiete.append((etykieta, wynik))
            continue
        tekst, nowy = wynik
        teksty.setdefault(tekst.wzgledna, tekst)
        if nowy:
            przyjete.append(tekst.wzgledna)
        else:
            pominiete.append((etykieta, "duplikat: ten sam tekst już przyjęty"))

    tekstu = tuple(teksty.values())
    do_kopii: list[tuple[str, bytes]] = []
    w_tekstach: list[str] = []
    for nazwa in sorted(wycinki_zrodla):
        z = wycinki_zrodla[nazwa]
        numery = linie_pliku.get(nazwa, [])
        potrzebny = not numery or any(
            _miejsce(nazwa, z.dane, n, tekstu, frozenset()) is None for n in numery
        )
        if potrzebny:
            do_kopii.append((nazwa, usun_postep(z.dane)))
        else:
            w_tekstach.append(nazwa)
    _zapisz_wycinki(korzen, do_kopii)
    return Raport(
        wejscia=wejscia,
        przyjete=tuple(przyjete),
        pominiete=tuple(pominiete),
        wycinki=tuple(n for n, _ in do_kopii),
        wycinki_w_tekstach=tuple(w_tekstach),
    )


def _teksty_z_repo(korzen: Path) -> tuple[Tekst, ...]:
    """Wszystkie przyjęte teksty odczytane z `meta.json` i `tekst.txt`."""
    wynik: list[Tekst] = []
    for meta_plik in sorted(korzen.glob("akty/*/*/meta.json")):
        meta = _czytaj_meta(meta_plik)
        katalog = meta_plik.parent
        wynik.append(
            Tekst(
                eli=str(meta["eli_tekstu"]),
                sha=str(meta["sha256_txt"]),
                wzgledna=katalog.relative_to(korzen).as_posix(),
                dane=(katalog / "tekst.txt").read_bytes(),
            )
        )
    return tuple(wynik)


def przepisz_sciezki(zbior: Path, *, korzen: Path) -> Path:
    """Zapisuje `korzen/zbior-sciezki.tsv`: dla każdego wiersza ZBIOR nowy plik i nowy numer linii.

    Stary plik to ścieżka z ZBIOR. Wiersz bez przyjętego miejsca ma puste nowe pola.
    ZBIOR nie jest zmieniany.
    """
    teksty = _teksty_z_repo(korzen)
    katalog_wycinkow = korzen / "wycinki"
    wycinki = (
        frozenset(p.name for p in katalog_wycinkow.glob("*.txt"))
        if katalog_wycinkow.is_dir()
        else frozenset()
    )
    wynik = korzen / "zbior-sciezki.tsv"
    wiersze = czytaj_zbior(zbior)
    with wynik.open("w", encoding="utf-8", newline="") as f:
        pisarz = csv.writer(f, delimiter="\t", lineterminator="\n")
        pisarz.writerow(KOLUMNY_SCIEZEK)
        for w in wiersze:
            rozbicie = _rozbij_linie(w["eli_plik_linia"])
            if rozbicie is None:
                pisarz.writerow((w["id"], "", "", "", ""))
                continue
            plik, numer = rozbicie
            miejsce: tuple[str, int] | None = None
            stary = Path(plik)
            if stary.is_file():
                miejsce = _miejsce(stary.name, stary.read_bytes(), numer, teksty, wycinki)
            if miejsce is None:
                pisarz.writerow((w["id"], plik, numer, "", ""))
            else:
                pisarz.writerow((w["id"], plik, numer, miejsce[0], miejsce[1]))
    return wynik


def _kontroluj_tekst(korzen: Path, meta_plik: Path, roznice: list[str]) -> None:
    katalog = meta_plik.parent
    rel = katalog.relative_to(korzen).as_posix()
    try:
        meta = _czytaj_meta(meta_plik)
    except (OSError, ValueError) as e:
        roznice.append(f"{rel}: meta.json nieczytelny: {e}")
        return
    if tuple(meta.keys()) != POLA_META:
        roznice.append(f"{rel}: pola meta.json inne niż w układzie magazynu (kolejność albo brak pola)")
        return
    for pole in POLA_META:
        if meta[pole] is None and pole not in POLA_NULLOWALNE:
            roznice.append(f"{rel}: pole {pole} bez wartości")
    eli = str(meta["eli"])
    eli_tekstu = str(meta["eli_tekstu"])
    rodzaj = str(meta["rodzaj"])
    if rodzaj not in ("U", "T"):
        roznice.append(f"{rel}: rodzaj {rodzaj!r} spoza U i T")
    if katalog.parent.name != _kreska(eli):
        roznice.append(f"{rel}: katalog aktu nie zgadza się z polem eli")
    base = f"{_kreska(eli_tekstu)}-{rodzaj}"
    if re.fullmatch(re.escape(base) + r"(-\d{4}-\d{2}-\d{2})?", katalog.name) is None:
        roznice.append(f"{rel}: nazwa katalogu nie zgadza się z eli_tekstu i rodzajem")
    if meta["adres"] is None:
        roznice.append(f"{rel}: brak adresu")
    tekst = katalog / "tekst.txt"
    if not tekst.is_file():
        roznice.append(f"{rel}: brak tekst.txt")
        return
    dane = tekst.read_bytes()
    if sha256(dane) != meta["sha256_txt"]:
        roznice.append(f"{rel}: suma tekst.txt nie zgadza się z meta.json")
    if any(PROXY.match(linia) for linia in dane.splitlines(keepends=True)):
        roznice.append(f"{rel}: tekst.txt zawiera linie postępu proxy")
    pdf = katalog / "akt.pdf"
    if pdf.is_file():
        if meta["sha256_pdf"] is None or sha256(pdf.read_bytes()) != meta["sha256_pdf"]:
            roznice.append(f"{rel}: akt.pdf nie zgadza się z meta.json")
    elif meta["sha256_pdf"] is not None:
        roznice.append(f"{rel}: sha256_pdf bez akt.pdf")


def _kontroluj_wycinki(korzen: Path, roznice: list[str]) -> None:
    katalog = korzen / "wycinki"
    if not katalog.is_dir():
        return
    sumy_plik = katalog / "SHA256SUMS"
    if not sumy_plik.is_file():
        roznice.append("wycinki/SHA256SUMS: brak pliku")
        return
    wpisy: dict[str, str] = {}
    for linia in sumy_plik.read_text(encoding="utf-8").splitlines():
        s, _, nazwa = linia.partition("  ")
        wpisy[nazwa] = s
    for p in sorted(katalog.iterdir()):
        if p.name == "SHA256SUMS":
            continue
        if p.name not in wpisy:
            roznice.append(f"wycinki/{p.name}: brak sumy w SHA256SUMS")
        elif sha256(p.read_bytes()) != wpisy[p.name]:
            roznice.append(f"wycinki/{p.name}: suma nie zgadza się z SHA256SUMS")
    for nazwa in wpisy:
        if not (katalog / nazwa).is_file():
            roznice.append(f"wycinki/{nazwa}: w SHA256SUMS, brak pliku")


def _kontroluj_sciezki(korzen: Path, roznice: list[str]) -> int:
    """Sprawdza każdy wiersz `zbior-sciezki.tsv`. Zwraca liczbę wierszy z nowym miejscem."""
    plik = korzen / "zbior-sciezki.tsv"
    if not plik.is_file():
        roznice.append("zbior-sciezki.tsv: brak pliku")
        return 0
    zajete = 0
    with plik.open(encoding="utf-8", newline="") as f:
        czytnik = csv.reader(f, delimiter="\t")
        naglowek = next(czytnik, None)
        if naglowek is None or tuple(naglowek) != KOLUMNY_SCIEZEK:
            roznice.append("zbior-sciezki.tsv: zły nagłówek")
            return 0
        for nr, wiersz in enumerate(czytnik, start=2):
            if len(wiersz) != len(KOLUMNY_SCIEZEK):
                roznice.append(f"zbior-sciezki.tsv:{nr}: zła liczba kolumn")
                continue
            _, stary_p, stara, nowy_p, nowa = wiersz
            if not nowy_p:
                if nowa:
                    roznice.append(f"zbior-sciezki.tsv:{nr}: numer linii bez pliku")
                continue
            zajete += 1
            nowy = Path(nowy_p)
            if nowy.is_absolute() or ".." in nowy.parts or not (korzen / nowy).is_file():
                roznice.append(f"zbior-sciezki.tsv:{nr}: nowy plik {nowy_p} poza repozytorium albo brak")
                continue
            stary = Path(stary_p)
            if not stary.is_file() or not stara.isdigit() or not nowa.isdigit():
                roznice.append(f"zbior-sciezki.tsv:{nr}: brak źródła albo numeru linii")
                continue
            linie_stare = stary.read_bytes().splitlines(keepends=True)
            linie_nowe = (korzen / nowy).read_bytes().splitlines(keepends=True)
            i_stara, i_nowa = int(stara), int(nowa)
            if not 1 <= i_stara <= len(linie_stare) or not 1 <= i_nowa <= len(linie_nowe):
                roznice.append(f"zbior-sciezki.tsv:{nr}: numer linii poza plikiem")
            elif PROXY.match(linie_stare[i_stara - 1]) or PROXY.match(linie_nowe[i_nowa - 1]):
                roznice.append(f"zbior-sciezki.tsv:{nr}: linia postępu proxy")
            elif linie_stare[i_stara - 1] != linie_nowe[i_nowa - 1]:
                roznice.append(f"zbior-sciezki.tsv:{nr}: treść linii nie zgadza się ze źródłem")
    return zajete


def sprawdz(korzen: Path) -> Raport:
    """Kontrola repozytorium: sumy, `meta.json`, wycinki i zgodność `zbior-sciezki.tsv` z treścią.

    Różnice trafiają do `roznice`, żeby jeden bieg pokazał wszystkie.
    """
    roznice: list[str] = []
    if not (korzen / "akty").is_dir():
        roznice.append("brak katalogu akty/")
    przyjete: list[str] = []
    for meta_plik in sorted(korzen.glob("akty/*/*/meta.json")):
        przyjete.append(meta_plik.parent.relative_to(korzen).as_posix())
        _kontroluj_tekst(korzen, meta_plik, roznice)
    _kontroluj_wycinki(korzen, roznice)
    _kontroluj_sciezki(korzen, roznice)
    return Raport(
        wejscia=0,
        przyjete=tuple(przyjete),
        pominiete=(),
        wycinki=(),
        wycinki_w_tekstach=(),
        roznice=tuple(roznice),
    )


@dataclass(frozen=True, slots=True)
class TekstWykazu:
    """Tekst aktu z `akty.toml`: ELI tekstu, jego stan prawny i plik względem katalogu tekstów.

    `nowelizacja` oznacza ustawę zmieniającą jeszcze nieujednoliconą: z jej tekstu czyta się tylko uchylenia jednostek.
    """

    eli_tekstu: str
    stan_prawny: date
    plik: str
    nowelizacja: bool = False


@dataclass(frozen=True, slots=True)
class _Odcinek:
    """Treść jednostki z jednego tekstu od dnia `od`. Pusta treść kończy poprzednią wersję."""

    od: date
    stan_prawny: date
    eli_tekstu: str
    # None to pusta treść po dacie, która kończy poprzednią wersję (patrz `rozdziel_brzmienia`)
    tresc: str | None


@dataclass(frozen=True, slots=True)
class Wersja:
    """Wersja brzmienia jednostki: `od` i `do` włącznie, tekst, z którego ją odczytano, i treść."""

    od: date
    do: date | None
    stan_prawny: date
    eli_tekstu: str
    tresc: str


@dataclass(frozen=True, slots=True)
class RaportBrzmien:
    """Wynik `brzmienia`. Każda podstawa jest albo z brzmieniem, albo na liście `sprawy`."""

    podstawy: int
    z_brzmieniem: int
    sprawy: tuple[str, ...]
    zapisane: tuple[str, ...]
    do_przyjecia: tuple[str, ...]


_NAGLOWEK_JEDNOSTEK = (
    "# Brzmienia jednostek podstaw przepisów. Plik zapisuje `akty_eli.py brzmienia`, nie ręcznie.\n"
    "# Suma sha256 jest z treści w UTF-8. Zmieniona treść zapisanej wersji wchodzi tylko z kluczem.\n"
)


def brzmienia(
    pakiet: Path = PAKIET,
    *,
    korzen: Path,
    zgody: frozenset[str] = frozenset(),
) -> RaportBrzmien:
    """Zapisuje brzmienia jednostek wszystkich podstaw z `pakiet` i zwraca, co się zmieniło.

    Nowa jednostka i nowa wersja zapisują się od razu. Zmieniona treść już zapisanej wersji zapisuje
    się tylko dla klucza `ELI#jednostka` z `zgody`; bez niego jednostka zostaje w pliku bez zmian.
    Klucz z `zgody`, którego nie ma wśród podstaw, to `ValueError` przed jakimkolwiekzapisem.
    """
    podstawy = sorted({(p.eli, p.jednostka) for _, p in (*podstawy_regul(pakiet), *podstawy_danych(pakiet))})
    # Zgodę dostaje też rodzic litery albo tiretu, bo to jego zapis wymaga przyjęcia zmiany.
    znane = {f"{eli}#{jednostka}" for eli, jednostka in podstawy} | {
        f"{eli}#{rodzic}" for eli, jednostka in podstawy if (rodzic := _rodzic_jednostki(jednostka)) is not None
    }
    nieznane = sorted(klucz for klucz in zgody if klucz not in znane)
    if nieznane:
        raise ValueError(f"klucz z --przyjmij nie jest podstawą przepisów: {', '.join(nieznane)}")
    wykaz = _wykaz_tekstow(pakiet / "przepisy" / "akty.toml")
    sprawy: list[str] = []
    nowe: dict[str, dict[str, tuple[Wersja, ...]]] = {}
    for eli, jednostka in podstawy:
        klucz = f"{eli}#{jednostka}"
        wersje = _wersje_podstawy(eli, jednostka, wykaz, korzen)
        if isinstance(wersje, str):
            # Literę i tiret czyta się z rodzica, więc zapis rodzica wystarcza, gdy wycięcie litery się nie udaje.
            rodzic = _rodzic_jednostki(jednostka)
            wersje_rodzica = None if rodzic is None else _wersje_podstawy(eli, rodzic, wykaz, korzen)
            if rodzic is None or not isinstance(wersje_rodzica, tuple):
                sprawy.append(f"{klucz}: {wersje}")
                continue
            nowe.setdefault(eli, {})[rodzic] = wersje_rodzica
            continue
        nowe.setdefault(eli, {})[jednostka] = wersje
    zapisane: list[str] = []
    do_przyjecia: list[str] = []
    for eli, wersje_jednostek in sorted(nowe.items(), key=lambda para: para[0]):
        sciezka = pakiet / "przepisy" / "jednostki" / f"{eli.replace('/', '-')}.toml"
        zapis = _czytaj_zapis(sciezka)
        for jednostka, wersje in sorted(wersje_jednostek.items(), key=lambda para: para[0]):
            klucz = f"{eli}#{jednostka}"
            stare = zapis.get(jednostka)
            if stare is None:
                zapis[jednostka] = wersje
                zapisane.append(klucz)
            elif _zmieniona_tresc(stare, wersje):
                if klucz in zgody:
                    zapis[jednostka] = wersje
                    zapisane.append(klucz)
                else:
                    do_przyjecia.append(klucz)
            elif not _ta_sama_wersja(stare, wersje):
                zapis[jednostka] = wersje
                zapisane.append(klucz)
        tekst = _zapis_jednostek(zapis).encode("utf-8")
        if not sciezka.is_file() or sciezka.read_bytes() != tekst:
            sciezka.parent.mkdir(parents=True, exist_ok=True)
            sciezka.write_bytes(tekst)
    return RaportBrzmien(
        podstawy=len(podstawy),
        z_brzmieniem=len(podstawy) - len(sprawy),
        sprawy=tuple(sorted(sprawy)),
        zapisane=tuple(zapisane),
        do_przyjecia=tuple(do_przyjecia),
    )


def _wykaz_tekstow(akty: Path) -> dict[str, tuple[TekstWykazu, ...]]:
    with akty.open("rb") as plik:
        dane = tomllib.load(plik)
    wynik: dict[str, tuple[TekstWykazu, ...]] = {}
    for akt in _tabele(dane, "akt"):
        eli = _napis_pola(akt, "eli")
        if eli in wynik:
            raise ValueError(f"akt {eli} jest w akty.toml dwa razy")
        wynik[eli] = tuple(
            TekstWykazu(
                eli_tekstu=_napis_pola(tekst, "eli_tekstu"),
                stan_prawny=_data_pola(tekst, "stan_prawny"),
                plik=_napis_pola(tekst, "plik"),
                nowelizacja=_logiczne_pole(tekst, "nowelizacja"),
            )
            for tekst in _tabele(akt, "tekst")
        )
    return wynik


_OGON_LITERY = re.compile(r" (?:lit\. [a-z]+|tiret [0-9]+)$")


def _rodzic_jednostki(jednostka: str) -> str | None:
    """Jednostka bez ostatniego członu `lit.` albo `tiret`, czyli ta, z której czyta się literę, albo `None`."""
    ogon = _OGON_LITERY.search(jednostka)
    return None if ogon is None else jednostka[: ogon.start()]


_MIESIACE = {
    "stycznia": 1, "lutego": 2, "marca": 3, "kwietnia": 4, "maja": 5, "czerwca": 6,
    "lipca": 7, "sierpnia": 8, "września": 9, "października": 10, "listopada": 11, "grudnia": 12,
}
_ARTYKUL_1 = re.compile(r"^\s*Art\. 1\. ", re.MULTILINE)
_ARTYKUL_2 = re.compile(r"^\s*Art\. 2\. ", re.MULTILINE)
_ARTYKUL_14 = re.compile(r"^\s*Art\. 14\. ", re.MULTILINE)
# Punkt zmiany: `10) w art. 60 uchyla się ust. 2 i 3;`. Grupy: numer punktu, artykuł, lista ustępów.
_UCHYLENIE = re.compile(r"(\d+)\) w art\. (\d+[a-z]*) uchyla się (ust\. \d+[a-z]*(?:(?:, | i )\d+[a-z]*)*);")
_ZAKRES_PKT = re.compile(r"(\d+)(?:–(\d+))?")
_DATA_WEJSCIA = re.compile(r"które wchodzą w życie z dniem (\d{1,2}) (\S+) (\d{4}) r\.")


def _blok(tekst: str, poczatek: re.Pattern[str], koniec: re.Pattern[str] | None) -> str:
    start = poczatek.search(tekst)
    if start is None:
        return ""
    kon = koniec.search(tekst, start.end()) if koniec is not None else None
    return tekst[start.start() : len(tekst) if kon is None else kon.start()]


def _dzien_wejscia_punktu(art_14: str, numer: str) -> date:
    """Dzień wejścia w życie punktu `numer` artykułu 1 z punktu artykułu 14 nowelizacji.

    Punkt artykułu 14 ma postać `2) art. 1 pkt 9–13, 15–20 …, które wchodzą w życie z dniem 1 października 2027 r.`.
    Zakres pkt bierze się do pierwszego `w zakresie`, bo dalsze pkt odnoszą się już do innych artykułów.
    """
    for punkt in re.split(r"(?<=[;.:]) (?=\d+\) )", art_14):
        if "art. 1 pkt " not in punkt or "które wchodzą w życie" not in punkt:
            continue
        zakres = re.search(r"art\. 1 pkt (.+?)(?= w zakresie | które wchodzą)", punkt)
        data = _DATA_WEJSCIA.search(punkt)
        if zakres is None or data is None:
            continue
        n = int(numer)
        for lo, hi in _ZAKRES_PKT.findall(zakres.group(1)):
            if int(lo) <= n <= int(hi or lo):
                miesiac = _MIESIACE.get(data.group(2))
                if miesiac is None:
                    raise ValueError(f"nieznany miesiąc w dacie wejścia w życie: {data.group(2)}")
                return date(int(data.group(3)), miesiac, int(data.group(1)))
    raise ValueError(f"brak daty wejścia w życie pkt {numer} art. 1 w art. 14")


def dzien_uchylenia_z_nowelizacji(tekst: str, jednostka: str) -> date | None:
    """Dzień wejścia w życie uchylenia `jednostka` z tekstu nowelizacji; `None`, gdy go nie uchyla.

    Uchylenie to punkt artykułu 1 (`10) w art. 60 uchyla się ust. 2 i 3;`), a dzień bierze się z artykułu 14.
    Uchylenie bez daty to `ValueError`: bez daty nie ma podstawy zapisu.
    """
    art_1 = " ".join(_blok(tekst, _ARTYKUL_1, _ARTYKUL_2).split())
    if not art_1:
        raise ValueError("brak art. 1 w nowelizacji")
    art_14 = " ".join(_blok(tekst, _ARTYKUL_14, None).split())
    for uchylenie in _UCHYLENIE.finditer(art_1):
        klucze = {f"art. {uchylenie.group(2)} ust. {ust}" for ust in re.findall(r"\d+[a-z]*", uchylenie.group(3))}
        if jednostka in klucze:
            return _dzien_wejscia_punktu(art_14, uchylenie.group(1))
    return None


def _wersje_podstawy(
    eli: str, jednostka: str, wykaz: dict[str, tuple[TekstWykazu, ...]], korzen: Path
) -> tuple[Wersja, ...] | str:
    teksty = wykaz.get(eli, ())
    if not teksty:
        return "akt bez tekstu w akty.toml"
    return _wersje_jednostki(jednostka, teksty, korzen)


_NAGLOWEK_PARAGRAFU = re.compile(r"^\s*§ \d+[a-z]*\.\s+")


def _tresc_bez_bialych(tresc: str | None) -> str | None:
    """Treść do porównania: nagłówek `§ N.` i łamanie wiersza z PDF nie są zmianą brzmienia.

    Zapis części wersji trzyma nagłówek `§ N.`, części nie, a wycinanie z PDF daje nowe linie w zdaniu.
    """
    if tresc is None:
        return None
    return " ".join(_NAGLOWEK_PARAGRAFU.sub("", tresc, count=1).split())


def _wersje_jednostki(
    jednostka: str, teksty: tuple[TekstWykazu, ...], korzen: Path
) -> tuple[Wersja, ...] | str:
    """Wersje jednostki z tekstów aktu albo powód sprawy, gdy któryś tekst nie daje jednoznacznej treści."""
    odcinki: list[_Odcinek] = []
    widziana = False
    for tekst in sorted(teksty, key=lambda t: (t.stan_prawny, t.eli_tekstu)):
        sciezka = korzen / tekst.plik
        if not sciezka.is_file():
            return f"brak pliku tekstu {tekst.plik}"
        if tekst.nowelizacja:
            # Nowelizacja nieujednolicona nie jest tekstem jednolitym: z niej czyta się tylko uchylenie tej jednostki.
            try:
                dzien_uchylenia = dzien_uchylenia_z_nowelizacji(sciezka.read_text(encoding="utf-8"), jednostka)
            except ValueError as blad:
                return f"{blad}: {tekst.eli_tekstu}"
            if dzien_uchylenia is not None:
                odcinki.append(_Odcinek(dzien_uchylenia, tekst.stan_prawny, tekst.eli_tekstu, None))
            continue
        surowy = popraw_magazyn(tekst.eli_tekstu, sciezka.read_bytes().decode("utf-8"))
        wycieta = wytnij_jednostke(surowy, jednostka)
        if wycieta is None:
            # Starsze wydanie sprzed dodania jednostki: jej wtedy nie było. Jednostka, która zniknęła, to sprawa.
            if not widziana and jednostka_nieobecna(surowy, jednostka):
                continue
            return f"jednostki nie wycięto jednoznacznie z {tekst.eli_tekstu}"
        widziana = True
        # Błędnie odczytana czcionka PDF daje znaki, których nie ma w przepisie. Taki tekst nie trafia do zapisu.
        zly_znak = zepsute_kodowanie(wycieta)
        if zly_znak is not None:
            return f"brzmienie z {tekst.eli_tekstu} ma znak {zly_znak} z błędnego kodowania PDF, poprawia się je ręcznie"
        try:
            przed, po, dzien = rozdziel_brzmienia(wycieta, data_z_artykulu=data_zmiany_z_artykulu(surowy, jednostka))
        except ValueError as blad:
            return f"{blad}: {tekst.eli_tekstu}"
        if dzien is None:
            odcinki.append(_Odcinek(tekst.stan_prawny, tekst.stan_prawny, tekst.eli_tekstu, przed))
            continue
        # Pusta część przed datą znaczy, że jednostki wcześniej nie było.
        if przed:
            odcinki.append(_Odcinek(tekst.stan_prawny, tekst.stan_prawny, tekst.eli_tekstu, przed))
        odcinki.append(_Odcinek(dzien, tekst.stan_prawny, tekst.eli_tekstu, po))
    wersje = _sklej(odcinki)
    if isinstance(wersje, str):
        return wersje
    if not wersje:
        return "brak treści jednostki w tekstach aktu"
    return tuple(wersje)


def _sklej(odcinki: list[_Odcinek]) -> list[Wersja] | str:
    """Wersje z odcinków: kolejne dni tej samej treści tworzą jedną wersję, a pusta treść ją kończy."""
    wynik: list[Wersja] = []
    for odcinek in sorted(odcinki, key=lambda o: (o.od, o.stan_prawny)):
        ostatnia = wynik[-1] if wynik else None
        if ostatnia is not None and odcinek.od <= ostatnia.od:
            if _tresc_bez_bialych(odcinek.tresc) == _tresc_bez_bialych(ostatnia.tresc):
                continue
            return f"sprzeczne brzmienia od {odcinek.od.isoformat()}"
        if ostatnia is not None and ostatnia.do is None:
            if _tresc_bez_bialych(odcinek.tresc) == _tresc_bez_bialych(ostatnia.tresc):
                continue
            wynik[-1] = replace(ostatnia, do=odcinek.od - timedelta(days=1))
        if odcinek.tresc:
            wynik.append(
                Wersja(
                    od=odcinek.od,
                    do=None,
                    stan_prawny=odcinek.stan_prawny,
                    eli_tekstu=odcinek.eli_tekstu,
                    tresc=odcinek.tresc,
                )
            )
    return wynik


def _ta_sama_wersja(stare: tuple[Wersja, ...], nowe: tuple[Wersja, ...]) -> bool:
    """Czy zapisane wersje i odczytane są te same: daty, ELI i treść bez białych znaków i nagłówka `§`."""
    return len(stare) == len(nowe) and all(
        a.od == b.od
        and a.do == b.do
        and a.stan_prawny == b.stan_prawny
        and a.eli_tekstu == b.eli_tekstu
        and _tresc_bez_bialych(a.tresc) == _tresc_bez_bialych(b.tresc)
        for a, b in zip(stare, nowe)
    )


def _zmieniona_tresc(stare: tuple[Wersja, ...], nowe: tuple[Wersja, ...]) -> bool:
    """Czy treść zapisanej wersji zniknęła z brzmienia odczytanego z tekstów.

    Samo przesunięcie `do` albo nowa wersja tej treści nie zmienia, więc nie wymaga zgody.
    """
    obecne = {_tresc_bez_bialych(w.tresc) for w in nowe}
    return any(_tresc_bez_bialych(w.tresc) not in obecne for w in stare)


def _czytaj_zapis(sciezka: Path) -> dict[str, tuple[Wersja, ...]]:
    if not sciezka.is_file():
        return {}
    with sciezka.open("rb") as plik:
        dane = tomllib.load(plik)
    wynik: dict[str, tuple[Wersja, ...]] = {}
    for wpis in _tabele(dane, "jednostka"):
        wynik[_napis_pola(wpis, "jednostka")] = tuple(
            Wersja(
                od=_data_pola(wersja, "od"),
                do=_data_opcjonalna(wersja, "do"),
                stan_prawny=_data_pola(wersja, "stan_prawny"),
                eli_tekstu=_napis_pola(wersja, "eli_tekstu"),
                tresc=_napis_pola(wersja, "tresc"),
            )
            for wersja in _tabele(wpis, "wersja")
        )
    return wynik


def _zapis_jednostek(jednostki: dict[str, tuple[Wersja, ...]]) -> str:
    czesci = [_NAGLOWEK_JEDNOSTEK]
    for jednostka in sorted(jednostki):
        czesci.append(f"\n[[jednostka]]\njednostka = {_napis_toml(jednostka)}\n")
        for w in jednostki[jednostka]:
            czesci.append("\n[[jednostka.wersja]]\n")
            czesci.append(f"od = {w.od.isoformat()}\n")
            if w.do is not None:
                czesci.append(f"do = {w.do.isoformat()}\n")
            czesci.append(f"eli_tekstu = {_napis_toml(w.eli_tekstu)}\n")
            czesci.append(f"stan_prawny = {w.stan_prawny.isoformat()}\n")
            czesci.append(f"sha256 = {_napis_toml(sha256(w.tresc.encode('utf-8')))}\n")
            czesci.append(f"tresc = {_napis_toml(w.tresc)}\n")
    return "".join(czesci)


def _napis_toml(tekst: str) -> str:
    """Napis w cudzysłowie. JSON koduje znaki sterujące tak jak TOML, a DEL trzeba dopisać osobno."""
    return json.dumps(tekst, ensure_ascii=False).replace("\x7f", "\\u007f")


def _tabele(dane: Mapping[str, object], pole: str) -> list[Mapping[str, object]]:
    surowe = dane.get(pole, [])
    if not isinstance(surowe, list):
        raise ValueError(f"pole {pole} nie jest listą tabel")
    wynik: list[Mapping[str, object]] = []
    for wpis in surowe:
        if not isinstance(wpis, dict):
            raise ValueError(f"pole {pole} zawiera wpis, który nie jest tabelą")
        wynik.append(wpis)
    return wynik


def _logiczne_pole(dane: Mapping[str, object], pole: str) -> bool:
    wartosc = dane.get(pole, False)
    if not isinstance(wartosc, bool):
        raise ValueError(f"pole {pole} nie jest wartocią logiczną")
    return wartosc


def _napis_pola(dane: Mapping[str, object], pole: str) -> str:
    wartosc = dane.get(pole)
    if not isinstance(wartosc, str):
        raise ValueError(f"pole {pole} nie jest napisem")
    return wartosc


def _data_pola(dane: Mapping[str, object], pole: str) -> date:
    wartosc = dane.get(pole)
    if not isinstance(wartosc, date):
        raise ValueError(f"pole {pole} nie jest datą")
    return wartosc


def _data_opcjonalna(dane: Mapping[str, object], pole: str) -> date | None:
    return None if pole not in dane else _data_pola(dane, pole)


# --- Zmiany od dnia ogłoszenia ---

ADRES_API_ELI = "https://api.sejm.gov.pl/eli/acts"
#: Odstęp przed każdym zapytaniem do API ELI. Źródło nie ma limitu do odczytu, a szybkie serie zapytań
#: są tu zbędne, bo bieg sprawdza kilkadziesiąt aktów.
PRZERWA_ZAPYTAN_S = 2.0
DZIENNIKI = ("DU", "MP")
#: Akty z punktów startowych czujki, sprawdzane także bez odnośnika w akty.toml.
PUNKTY_STARTOWE = ("DU/2026/1695", "DU/2026/1697", "DU/2026/1706", "DU/2026/1713")
AKTY_TOML = PAKIET / "przepisy" / "akty.toml"


@dataclass(frozen=True, slots=True)
class Pozycja:
    """Akt z API ELI: ELI, tytuł i dzień ogłoszenia (`promulgation`)."""

    eli: str
    tytul: str
    ogloszono: date | None


@dataclass(frozen=True, slots=True)
class Zmieniajacy:
    """Akt zmieniający z odnośnika „Akty zmieniające”. `od_wg_api` to pole `date` odnośnika.

    To podpowiedź API, nie dzień stosowania: ten ustala przepis o wejściu w życie w tekście zmieniającym.
    """

    akt: Pozycja
    od_wg_api: date | None


@dataclass(frozen=True, slots=True)
class WynikAktu:
    """Wynik sprawdzenia jednego aktu z akty.toml.

    `wynik` to „bez zmian”, „zmieniony” albo „nie odczytano”. Ostatni znaczy, że API nie odpowiedziało
    i wynik nie jest znany, więc nigdy nie jest „bez zmian”. `powod` niesie treść błędu.
    """

    eli: str
    mianownik: str
    ogloszono: date | None
    wynik: str
    zmieniajace: tuple[Zmieniajacy, ...]
    powod: str = ""


@dataclass(frozen=True, slots=True)
class RaportZmian:
    od: date
    dzisiaj: date
    akty: tuple[WynikAktu, ...]
    obwieszczenia: tuple[Pozycja, ...]
    startowe: tuple[Pozycja, ...]


def _pobierz_json(adres: str) -> object:
    """Odpowiedź JSON z API ELI. Błąd sieci albo HTTP idzie wyżej, bez ponawiania."""
    with urllib.request.urlopen(adres, timeout=60) as odp:
        return json.loads(odp.read().decode("utf-8"))


def _slownik(dane: object, adres: str) -> dict[str, object]:
    if not isinstance(dane, dict):
        raise ValueError(f"odpowiedź ELI nie jest obiektem: {adres}")
    return {str(k): v for k, v in dane.items()}


def _dzien(wartosc: object) -> date | None:
    """Dzień z pola ELI w formacie RRRR-MM-DD albo `None`, gdy pola nie ma."""
    if not isinstance(wartosc, str) or not wartosc:
        return None
    return date.fromisoformat(wartosc)


def _pozycja(dane: dict[str, object]) -> Pozycja:
    eli = f"{dane['publisher']}/{dane['year']}/{dane['pos']}"
    return Pozycja(eli=eli, tytul=str(dane.get("title", "")), ogloszono=_dzien(dane.get("promulgation")))


def _zmieniajace(odnosniki: dict[str, object], od: date) -> tuple[Zmieniajacy, ...]:
    """Akty zmieniające ogłoszone od dnia `od`. Brak klucza znaczy brak zmieniających."""
    lista = odnosniki.get("Akty zmieniające", [])
    if not isinstance(lista, list):
        raise ValueError("odnośnik „Akty zmieniające” nie jest listą")
    wynik: list[Zmieniajacy] = []
    for wpis in lista:
        if not isinstance(wpis, dict) or not isinstance(wpis.get("act"), dict):
            raise ValueError("wpis „Akty zmieniające” nie ma aktu")
        akt = _pozycja(_slownik(wpis["act"], "references"))
        if akt.ogloszono is not None and akt.ogloszono >= od:
            wynik.append(Zmieniajacy(akt=akt, od_wg_api=_dzien(wpis.get("date"))))
    return tuple(wynik)


def _eli_aktow(akty: Path) -> tuple[str, ...]:
    with akty.open("rb") as plik:
        dane = tomllib.load(plik)
    return tuple(_napis_pola(akt, "eli") for akt in _tabele(dane, "akt"))


def zmiany(
    od: date,
    *,
    akty: Path = AKTY_TOML,
    frazy: Sequence[str] = (),
    dzisiaj: date | None = None,
    pobierz: Callable[[str], object] = _pobierz_json,
    pauza: Callable[[float], None] = time.sleep,
) -> RaportZmian:
    """Sprawdza akty z `akty.toml` i dziennik DU i MP od dnia `od` do `dzisiaj`.

    Każdy akt daje metadane i odnośniki „Akty zmieniające”. Dziennik to listy roczne
    filtrowane po dniu ogłoszenia. Obwieszczenie to nowość z tytułem zawierającym którąś z `frazy`.
    Zapytania idą po `PRZERWA_ZAPYTAN_S`, a lista roczna bez pełnego zbioru daje `ValueError`.
    """
    dzien = date.today() if dzisiaj is None else dzisiaj

    def pytaj(adres: str) -> dict[str, object]:
        pauza(PRZERWA_ZAPYTAN_S)
        return _slownik(pobierz(adres), adres)

    wyniki: list[WynikAktu] = []
    for eli in _eli_aktow(akty):
        pub, rok, poz = eli.split("/")
        baza = f"{ADRES_API_ELI}/{pub}/{rok}/{poz}"
        try:
            meta = _pozycja(pytaj(baza))
            zmieniajace = _zmieniajace(pytaj(f"{baza}/references"), od)
        except (OSError, ValueError) as blad:
            # Brak odpowiedzi API nie znaczy „bez zmian”; akt dostaje wynik „nie odczytano”.
            wyniki.append(
                WynikAktu(eli=eli, mianownik="", ogloszono=None, wynik="nie odczytano", zmieniajace=(), powod=str(blad))
            )
            continue
        nowy = meta.ogloszono is not None and meta.ogloszono >= od
        wyniki.append(
            WynikAktu(
                eli=eli,
                mianownik=meta.tytul,
                ogloszono=meta.ogloszono,
                wynik="zmieniony" if nowy or zmieniajace else "bez zmian",
                zmieniajace=zmieniajace,
            )
        )

    nowosci: list[Pozycja] = []
    for pub in DZIENNIKI:
        for rocznik in range(od.year, dzien.year + 1):
            dane = pytaj(f"{ADRES_API_ELI}/{pub}/{rocznik}")
            pozycje = dane.get("items")
            liczba = dane.get("count")
            if not isinstance(pozycje, list) or not isinstance(liczba, int) or len(pozycje) != liczba:
                raise ValueError(f"lista {pub}/{rocznik} nie jest pełna")
            for pozycja in pozycje:
                p = _pozycja(_slownik(pozycja, f"{pub}/{rocznik}"))
                if p.ogloszono is not None and od <= p.ogloszono <= dzien:
                    nowosci.append(p)

    obwieszczenia = tuple(p for p in nowosci if any(f.lower() in p.tytul.lower() for f in frazy))
    startowe: list[Pozycja] = []
    for eli in PUNKTY_STARTOWE:
        pub, rok, poz = eli.split("/")
        startowe.append(_pozycja(pytaj(f"{ADRES_API_ELI}/{pub}/{rok}/{poz}")))
    return RaportZmian(od=od, dzisiaj=dzien, akty=tuple(wyniki), obwieszczenia=obwieszczenia, startowe=tuple(startowe))


def wiersze_zmian(raport: RaportZmian) -> list[tuple[str, ...]]:
    """Wiersze TSV: rodzaj, ELI, nazwa, wynik, ELI zmieniającego, dzień ogłoszenia, dzień wg API, tytuł."""
    wiersze: list[tuple[str, ...]] = []
    for a in raport.akty:
        ogl = a.ogloszono.isoformat() if a.ogloszono else ""
        wiersze.append(("akt", a.eli, a.mianownik, a.wynik, "", ogl, "", a.mianownik))
        for z in a.zmieniajace:
            wiersze.append(
                (
                    "zmiana",
                    a.eli,
                    a.mianownik,
                    a.wynik,
                    z.akt.eli,
                    z.akt.ogloszono.isoformat() if z.akt.ogloszono else "",
                    z.od_wg_api.isoformat() if z.od_wg_api else "",
                    z.akt.tytul,
                )
            )
    for p in raport.obwieszczenia:
        wiersze.append(("obwieszczenie", p.eli, p.tytul, "zmieniony", "", p.ogloszono.isoformat() if p.ogloszono else "", "", p.tytul))
    for p in raport.startowe:
        wiersze.append(("start", p.eli, p.tytul, "zmieniony", "", p.ogloszono.isoformat() if p.ogloszono else "", "", p.tytul))
    return wiersze


def _czytaj_argumenty(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Trwałe miejsce tekstów aktów.")
    podpolecenia = parser.add_subparsers(dest="polecenie", required=True)
    p_przyjmij = podpolecenia.add_parser("przyjmij", help="przyjmij teksty z katalogu research (research58, research59)")
    p_przyjmij.add_argument("katalog", type=Path, help="katalog z podkatalogami research58 i research59")
    p_przyjmij.add_argument("--indeks", required=True, type=Path, help="AKTY-INDEKS.tsv")
    p_przyjmij.add_argument("--zbior", required=True, type=Path, help="ZBIOR.tsv")
    p_przyjmij.add_argument(
        "--oryginaly",
        action="append",
        default=[],
        type=Path,
        help="katalog oryginałów pobranych przez proxy; data modyfikacji pliku to data pobrania; można podać wiele razy",
    )
    podpolecenia.add_parser("sprawdz", help="kontrola repozytorium")
    p_zbior = podpolecenia.add_parser("przepisz_sciezki", help="zapisz zbior-sciezki.tsv")
    p_zbior.add_argument("zbior", type=Path)
    p_zmiany = podpolecenia.add_parser("zmiany", help="zmiany aktów z akty.toml i nowości DU/MP od dnia")
    p_zmiany.add_argument("--od", required=True, type=date.fromisoformat, help="dzień ogłoszenia, od którego sprawdzamy, RRRR-MM-DD")
    p_brzmienia = podpolecenia.add_parser("brzmienia", help="zapisz brzmienia jednostek podstaw przepisów")
    p_brzmienia.add_argument(
        "--przyjmij",
        action="append",
        default=[],
        metavar="ELI#JEDNOSTKA",
        help="przyjmij zmienioną treść zapisanej wersji tej jednostki",
    )
    return parser.parse_args(argv)


def _katalog_aktow() -> Path | None:
    """Katalog tekstów aktów z `ELICZYDLO_AKTY_ELI`. Brak albo pusta wartość to `None`."""
    wartosc = os.environ.get(ZMIENNA_KATALOGU, "").strip()
    return Path(wartosc) if wartosc else None


def kod_wyjscia(raport: RaportZmian) -> int:
    """1, gdy któregoś aktu nie udało się odczytać; wtedy wynik nie jest pewny."""
    return 1 if any(a.wynik == "nie odczytano" for a in raport.akty) else 0


_ELI_W_LINII = re.compile(r'eli = "([^"]+)"')


def podnies_sprawdzono(akty: Path, eli: Sequence[str], dzien: date) -> tuple[str, ...]:
    """Podnosi `sprawdzono` aktów z `eli` do `dzien` w akty.toml. Nigdy nie obniża i nie rusza `stan_prawny`.

    Zmienia tylko pole na poziomie `[[akt]]`; reszta pliku zostaje bajt w bajt. Zwraca `eli` zmienionych aktów.
    """
    wybrane = set(eli)
    linie = akty.read_text(encoding="utf-8").splitlines(keepends=True)
    zmienione: list[str] = []
    for poczatek, naglowek in enumerate(linie):
        if naglowek.strip() != "[[akt]]":
            continue
        # Pola na poziomie aktu to linie od nagłówka do pierwszego `[[...]]` (np. `[[akt.tekst]]`).
        koniec = next((i for i in range(poczatek + 1, len(linie)) if linie[i].lstrip().startswith("[[")), len(linie))
        pola = range(poczatek + 1, koniec)
        # Dopasowanie zostaje z przebiegu, który wybiera wiersz, więc wiersz nie jest dopasowywany drugi raz.
        trafienie = next(
            (
                (i, m)
                for i in pola
                if (m := _ELI_W_LINII.fullmatch(linie[i].strip())) is not None and m.group(1) in wybrane
            ),
            None,
        )
        if trafienie is None:
            continue
        eli_linia, dopasowanie = trafienie
        wpis = next((i for i in pola if linie[i].lstrip().startswith("sprawdzono")), None)
        if wpis is None:
            linie.insert(eli_linia + 1, f"sprawdzono = {dzien.isoformat()}\n")
        elif date.fromisoformat(linie[wpis].split("=", 1)[1].strip()) < dzien:
            linie[wpis] = f"sprawdzono = {dzien.isoformat()}\n"
        else:
            continue
        zmienione.append(dopasowanie.group(1))
    if zmienione:
        akty.write_text("".join(linie), encoding="utf-8")
    return tuple(zmienione)


def _zmiany(od: date, *, akty: Path = AKTY_TOML, dzisiaj: date | None = None, pobierz: Callable[[str], object] = _pobierz_json) -> int:
    # Frazy czujki leżą w sprawdz_przepisy, więc import jest tu, a nie na poziomie modułu.
    from sprawdz_przepisy import FRAZY_TYTULOW  # noqa: PLC0415

    raport = zmiany(od, akty=akty, frazy=[f.fraza for f in FRAZY_TYTULOW], dzisiaj=dzisiaj, pobierz=pobierz)
    for wiersz in wiersze_zmian(raport):
        print("\t".join(wiersz))
    for a in raport.akty:
        if a.wynik == "nie odczytano":
            print(f"nie odczytano {a.eli}: {a.powod}", file=sys.stderr)
    # Akt bez zmian dostaje dzień sprawdzenia. „zmieniony” i „nie odczytano” zostają bez zmian.
    podnies_sprawdzono(akty, [a.eli for a in raport.akty if a.wynik == "bez zmian"], raport.dzisiaj)
    return kod_wyjscia(raport)


def main(argv: list[str] | None = None) -> int:
    args = _czytaj_argumenty(argv)
    if args.polecenie == "zmiany":
        return _zmiany(args.od)
    korzen = _katalog_aktow()
    if korzen is None:
        print(f"brak {ZMIENNA_KATALOGU}: ustaw katalog tekstów aktów", file=sys.stderr)
        return 2
    if args.polecenie == "przyjmij":
        raport = przyjmij(
            args.katalog,
            korzen=korzen,
            indeks=args.indeks,
            zbior=args.zbior,
            oryginaly=tuple(args.oryginaly),
        )
        print(
            f"wejscia={raport.wejscia} przyjete={len(raport.przyjete)} "
            f"pominiete={len(raport.pominiete)} wycinki={len(raport.wycinki)} "
            f"wycinki_w_tekstach={len(raport.wycinki_w_tekstach)}"
        )
        return 0
    if args.polecenie == "sprawdz":
        raport = sprawdz(korzen)
        for roznica in raport.roznice:
            print(roznica)
        print(f"roznic={len(raport.roznice)}")
        return 1 if raport.roznice else 0
    if args.polecenie == "brzmienia":
        try:
            brzmienia_raport = brzmienia(korzen=korzen, zgody=frozenset(args.przyjmij))
        except ValueError as blad:
            print(blad, file=sys.stderr)
            return 2
        for klucz in brzmienia_raport.zapisane:
            print(f"zapisano {klucz}")
        for klucz in brzmienia_raport.do_przyjecia:
            print(f"zmieniona treść, nie zapisano bez --przyjmij {klucz}")
        for sprawa in brzmienia_raport.sprawy:
            print(f"sprawa: {sprawa}")
        print(
            f"podstaw={brzmienia_raport.podstawy} z_brzmieniem={brzmienia_raport.z_brzmieniem}/{brzmienia_raport.podstawy} "
            f"sprawy={len(brzmienia_raport.sprawy)}/{brzmienia_raport.podstawy}"
        )
        return 1 if brzmienia_raport.do_przyjecia else 0
    print(przepisz_sciezki(args.zbior, korzen=korzen))
    return 0


if __name__ == "__main__":
    sys.exit(main())
