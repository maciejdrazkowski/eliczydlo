"""Czujka zmian przepisów ważnych dla programu: nowelizacje aktów z `akty.toml`,
rozporządzenia i obwieszczenia z frazami z naszej listy, komunikaty GUS i ZUS,
wydania API KSeF oraz terminy wygasania wartości z danych przepisów.

    python3 scripts/sprawdz_przepisy.py [--zglos] [--od RRRR-MM-DDTHH:MM:SS]
    python3 scripts/sprawdz_przepisy.py --zapisz-odnosniki [ELI ...]

Źródła i filtry:

1. ELI Sejmu, zmiany deltowo: `changes/acts?since=...` od ostatnich dni (bieg
   dwa razy w tygodniu, więc okno `OKNO_DNI` nakrywa przerwę między biegami).
   Listę aktów daje `akty.toml`. Zgłoszenie dostaje nowy odnośnik do aktu z tej
   listy: akt, który go zmienia, ogłasza jego tekst jednolity albo jest na nim
   wydany (`Podstawa prawna`). Odnośnik zapamiętany w `przepisy_odnosniki.json`
   nie daje zgłoszenia; metadane samego aktu bez nowego odnośnika to wpis w logu.
   Parametr `since` wymaga pełnego znacznika czasu: sama data zwraca HTTP 400.
   Odpowiedź jest czytana strona po stronie (`limit` i `offset` aż do `totalCount`),
   bo jedna strona nie nakrywa tygodnia zmian; przerwana strona albo rejestr podający
   więcej zmian niż przeczytane to ostrzeżenie, bo bieg byłby niepełny. Powtórzone
   wpisy składają się w jedno zgłoszenie na akt zmieniający. Status poza
   `STATUSY_ZGLOSZENIA` (akty uchylone, objęte tekstem jednolitym, wygasłe) daje
   pominięcie w logu.
   Zgłoszenie niesie klucze danych i reguł z tym aktem (`podstawy`), a przy tekście
   jednolitym porównanie brzmienia jednostek z zapisanym w `jednostki/`. Nowelizacja
   nie daje tekstu do porównania, więc jej jednostki idą do ręcznego sprawdzenia.
2. ELI Sejmu, wyszukiwanie po tytułach: frazy z `FRAZY_TYTULOW` oraz frazy
   `koniec_zalezy_od` z danych przepisów. Wyszukiwarka zwraca pozycje od najnowszych,
   więc nowy akt wchodzi na pierwszą stronę; pozycja spoza listy `znane` frazy jest
   nowa. Frazy z danych pomijają akty ogłoszone przed oknem. Szczegóły nowego aktu
   (podstawa prawna z artykułem) dochodzą z końcówki `acts/{ELI}`; nieudane pobranie
   szczegółów daje ostrzeżenie i nie kasuje zgłoszenia.
3. Kanały RSS GUS i ZUS po frazach w tytułach (`SLOWA_GUS`, `SLOWA_ZUS`),
   tylko pozycje publikowane od początku okna; opisy pozycji bywają puste,
   więc filtr działa po tytule. Pozycja bez czytelnej daty zostaje, bo nie da się
   udowodnić, że jest stara.
4. Wydania repozytorium CIRFMF/ksef-api: wydanie opublikowane (`published_at`)
   od początku okna daje zgłoszenie; szkice i wersje wstępne są pomijane.
5. Dane przepisów (`eliczydlo/przepisy/dane/`): wersja z `nastepna_wartosc` bez następczyni,
   której koniec (`do`) kończy się w ciągu `DNI_NA_NASTEPNA_WARTOSC` dni albo już minął (luka w datach
   to brak następczyni), oraz fakt
   z `koniec_zalezy_od`, gdy minął 31 października roku, w którym kończy się wersja.
   Czujka tylko czyta dane; niczego w nich nie wpisuje ani nie przyjmuje zmienionego
   brzmienia.

Stary klucz z `tests/dane/przepisy/stare_klucze.tsv` dopisuje się do zgłoszenia,
dopóki zestawienie istnieje, czyli dopóki działa stary program.

Czego czujka nie robi: nie czyta stron HTML gov.pl, podatki.gov.pl i zus.pl
(to źródła komunikatów technicznych, nie przepisów), nie czyta EUR-Lex (zmiany
dyrektywy VAT i tak przychodzą przez ustawę o VAT w ELI) i nie zgaduje. Źródło,
którego nie da się odczytać, daje ostrzeżenie w logu, nigdy zgłoszenie, a kod
wyjścia 1: bieg z ostrzeżeniem jest czerwony, bo nie był pełnym sprawdzeniem.
Ustalenie wartości i decyzja zostają przy człowieku: czujka tylko przywołuje
akt, klucze i to, co zrobić.

Workflow nie instaluje pakietu programu: moduły `eliczydlo.przepisy.gramatyka`
i `eliczydlo.silnik.podstawa` czytane są z `src/` przez `sys.path`, a wycinanie
jednostek i listy podstaw bierze się z `_jednostki.py`.
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.parse
import xml.etree.ElementTree as drzewo_xml
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _czujka import BladZrodla, Pobieracz, Raport, Zmiana, pobierz, tekst, wypisz, zglos  # noqa: E402

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
from _jednostki import (  # noqa: E402
    data_zmiany_z_artykulu,
    podstawy_danych,
    podstawy_regul,
    rozdziel_brzmienia,
    wytnij_jednostke,
)

#: Katalog pakietu z `przepisy/` i `moduly/`, z którego czytają się dane, reguły i brzmienia.
KATALOG_ELICZYDLO = SRC / "eliczydlo"
#: Akty, których zmiany czujka pilnuje: wykaz z ELI i nazwy skrótów.
PLIK_AKTOW = KATALOG_ELICZYDLO / "przepisy" / "akty.toml"
#: Zestawienie „nowy klucz → stary klucz” z czasów starego programu; po jego usunięciu brak pliku nic nie psuje.
PLIK_STARYCH_KLUCZY = SRC / "tests" / "dane" / "przepisy" / "stare_klucze.tsv"

# --- Akty z akty.toml ---


def wczytaj_akty(plik: Path | None = None) -> dict[str, str]:
    """ELI każdego aktu z `akty.toml` na jego skrót, np. `ustawa o PIT`."""
    zrodlo = plik or PLIK_AKTOW
    with zrodlo.open("rb") as otwarty:
        dane = tomllib.load(otwarty)
    wpisy = dane.get("akt")
    if not isinstance(wpisy, list):
        raise ValueError(f"{zrodlo.name}: brak listy [[akt]]")
    akty: dict[str, str] = {}
    for wpis in wpisy:
        eli, skrot = wpis.get("eli"), wpis.get("skrot")
        if not isinstance(eli, str) or not isinstance(skrot, str):
            raise ValueError(f"{zrodlo.name}: wpis aktu bez eli albo skrotu: {wpis}")
        akty[eli] = skrot
    return akty


@dataclass(frozen=True)
class StanAktu:
    """Co czujka pamięta o akcie: daty z ELI i odnośniki, które już są znane."""

    z_dnia: str | None
    w_zyciu_od: str | None
    odnosniki: frozenset[str]


@dataclass(frozen=True)
class FrazaTytulow:
    """Fraza tytułu u źródła i akty z tej rodziny, które program już obejrzał."""

    fraza: str
    opis: str
    znane: frozenset[str]


#: Trafienia wyszukiwarki ELI liczone od pierwszej strony wyników (najnowsze
#: na górze), więc nowy akt zawsze na niej wyląduje; lista `znane` obejmuje
#: strony pierwsze próbek i starsze pozycje z tych stron.
FRAZY_TYTULOW: Sequence[FrazaTytulow] = (
    FrazaTytulow(
        "kwoty składki na ubezpieczenie zdrowotne",
        "obwieszczenie MF o wysokości kwoty składki zdrowotnej odliczanej od dochodu "
        "(klucz `skladka_zdrowotna_limit_odliczenia_roczny`)",
        frozenset({"MP/2022/1238", "MP/2023/1456", "MP/2024/1084", "MP/2025/1274", "MP/2026/1163"}),
    ),
    FrazaTytulow(
        "minimalnego wynagrodzenia",
        "rozporządzenie RM o minimalnym wynagrodzeniu i stawce godzinowej oraz nowelizacje "
        "ustawy ramowej (klucze `minimalne_wynagrodzenie`, `podstawa_minimalna_skladki_zdrowotnej`)",
        frozenset(
            {
                "DU/2017/1747",
                "DU/2018/1794",
                "DU/2019/1778",
                "DU/2020/1596",
                "DU/2021/1690",
                "DU/2022/1952",
                "DU/2023/1893",
                "DU/2024/1362",
                "DU/2025/1242",
                "DU/2026/1213",
            }
        ),
    ),
    FrazaTytulow(
        "odsetek za zwłokę",
        "rozporządzenie MF o naliczaniu odsetek za zwłokę, jego nowelizacje i teksty jednolite "
        "(stawka odsetek na wydruku zaliczki)",
        frozenset({"DU/2015/2233", "DU/2020/728", "DU/2020/916", "DU/2021/703", "DU/2026/1228", "DU/2026/1706"}),
    ),
    FrazaTytulow(
        "budżetowa na rok",
        "ustawa budżetowa na kolejny rok (klucze `fp_stawka`, `fs_stawka` i `fgsp_stawka`: składki "
        "na Fundusz Pracy, Fundusz Solidarnościowy i FGŚP wynikają z niej)",
        frozenset({"DU/2026/62", "DU/2025/63", "DU/2024/122", "DU/2023/256", "DU/2022/270"}),
    ),
    FrazaTytulow(
        "wpłat na indywidualne konto zabezpieczenia emerytalnego",
        "obwieszczenie MRPiPS o kwocie wpłat na IKZE w roku (klucz `pit_ikze_limit_jdg`)",
        frozenset({"MP/2026/1062", "MP/2025/1156", "MP/2024/1055", "MP/2023/1339", "MP/2022/1006"}),
    ),
    FrazaTytulow(
        "o prowizorium budżetowym",
        "ustawa o prowizorium budżetowym, gdy budżet nie wejdzie w życie na czas (te same składki "
        "FP, FS i FGŚP, klucze `fp_stawka`, `fs_stawka`, `fgsp_stawka`)",
        frozenset({"DU/1994/338", "DU/1992/77", "DU/1980/112", "DU/1958/400", "DU/1958/2"}),
    ),
    FrazaTytulow(
        "odsetek ustawowych za opóźnienie w transakcjach handlowych",
        "obwieszczenie MF o wysokości odsetek handlowych na półrocze (klucz `odsetki_handlowe_stopa`)",
        # Obwieszczenie na półrocze 2024, na które wskazuje rejestr reguł (odsetki za 1.01 do 30.06.2024).
        frozenset({"MP/2026/1231", "MP/2026/642", "MP/2025/1257", "MP/2025/602", "MP/2024/1106", "MP/2024/546", "MP/2023/1465"}),
    ),
    FrazaTytulow(
        "przeciętnego miesięcznego wynagrodzenia w sektorze przedsiębiorstw",
        "obwieszczenie GUS o przeciętnym wynagrodzeniu w sektorze przedsiębiorstw; to za IV kwartał "
        "liczy się składka zdrowotna ryczałtu (klucz `ryczalt_zdrowotna_przecietne_iv_kw`); fraza łapie "
        "też obwieszczenia za pozostałe kwartały",
        frozenset({"MP/2026/1032", "MP/2026/720", "MP/2026/406", "MP/2026/118", "MP/2026/117"}),
    ),
    FrazaTytulow(
        "kwoty ograniczenia rocznej podstawy wymiaru składek",
        "obwieszczenie MRiPS o kwocie ograniczenia rocznej podstawy wymiaru składek "
        "(klucz `zus_kwota_ograniczenia_rocznej`)",
        frozenset({"MP/2026/1098", "MP/2025/1206", "MP/2024/1051", "MP/2023/1342", "MP/2022/1014"}),
    ),
    FrazaTytulow(
        "stawek podatku od towarów i usług",
        "rozporządzenia o obniżonych stawkach VAT; obwieszczenie z art. 146ef ust. 2 o stawkach 23 % i 8 % "
        "trafi tu, tylko jeśli jego tytuł zawiera tę frazę (na 15.12.2026 w ELI nie znaleziono takiego "
        "obwieszczenia)",
        frozenset({"DU/2026/1288", "DU/2026/1095", "DU/2026/771", "DU/2026/699", "DU/2026/642"}),
    ),
    FrazaTytulow(
        "stawki odsetek za zwłokę od zaległości podatkowych",
        "obwieszczenie MF o stawce odsetek za zwłokę (M.P., art. 56d Ordynacji), "
        "stawka w `ODSETKI_ZA_ZWLOKE_STAWKA`; nowe obwieszczenie zmienia stawkę od dnia zmiany stopy lombardowej",
        frozenset({"MP/2025/950", "MP/2025/1105", "MP/2025/1208", "MP/2025/1252", "MP/2026/269"}),
    ),
    FrazaTytulow(
        "zwolnienia z obowiązku prowadzenia przy użyciu programów komputerowych",
        "rozporządzenia MFiG o zwolnieniu z przesyłania ksiąg i ewidencji środków trwałych (JPK_ST za lata "
        "2026–2028 w rejestrze: `jpk_st_pit_zwolnienie`, `ksiegi_st_cit_zwolnienie`; 1697 dla ryczałtu)",
        frozenset({"DU/2026/1695", "DU/2026/1697", "DU/2026/1444"}),
    ),
    FrazaTytulow(
        "w sprawie przeciętnego wynagrodzenia w",
        "komunikat Prezesa GUS o przeciętnym wynagrodzeniu w kwartale (klucz `przecietne_kwartalne_pfron`, "
        "art. 2 pkt 4 ustawy o rehabilitacji); fraza łapie też pozostałe komunikaty tej serii",
        frozenset({"MP/2026/1122", "MP/2026/779", "MP/2026/457", "MP/2026/194", "MP/2026/192"}),
    ),
    FrazaTytulow(
        "przeciętnego wynagrodzenia miesięcznego w gospodarce narodowej",
        "obwieszczenie GUS o przeciętnym wynagrodzeniu w gospodarce narodowej (klucze `zfss_przecietne_rok` "
        "i `zfss_przecietne_ii_polrocze`, art. 5 ust. 7 ustawy o ZFSŚ)",
        frozenset({"MP/2026/232", "MP/2025/148", "MP/2024/137", "MP/2023/218", "MP/2022/266"}),
    ),
)

ADRES_ZMIAN = "https://api.sejm.gov.pl/eli/changes/acts"
ADRES_SZUKANIA = "https://api.sejm.gov.pl/eli/acts/search"
ADRES_AKTU = "https://api.sejm.gov.pl/eli/acts"
#: Okno delty w dniach: biegi dwa razy w tygodniu, więc zapas na jeden opuszczony bieg.
OKNO_DNI = 9
#: Żądany rozmiar strony zmian ELI.
GRANICA_STRONY = 200
#: Granica stron zmian ELI w jednym biegu; przy tym rozmiarze strony to zapas
#: wielokrotnie większy od tygodnia wpisów, a przekroczenie to awaria źródła.
MAX_STRON_ZMIAN = 10
#: Wersja z `nastepna_wartosc` zgłasza się tyle dni przed końcem, żeby zostało czasu na nową wartość;
#: po końcu zgłasza się dalej, aż do następczyni.
DNI_NA_NASTEPNA_WARTOSC = 60
#: Dzień, do którego ogłasza się koniec wartości z `koniec_zalezy_od`: od następnego dnia czujka zgłasza brak.
DZIEN_OGLOSZENIA_KONCA = (10, 31)
#: Jednostki wymienione w zgłoszeniu bez porównania; reszta jest liczona jako „i jeszcze”.
LIMIT_WYMIENIONYCH_JEDNOSTEK = 20


def od_domyslny(dzisiaj: datetime | None = None) -> str:
    """Znacznik czasu `since` dla bieżącego biegu, w pełnym formacie wymaganym przez ELI."""
    moment = dzisiaj or datetime.now(timezone.utc)
    return (moment - timedelta(days=OKNO_DNI)).strftime("%Y-%m-%dT00:00:00")


def adres_zmian(od: str, limit: int = GRANICA_STRONY, offset: int = 0) -> str:
    """Adres strony zmian ELI; `offset` przesuwa po kolejnych stronach odpowiedzi."""
    return f"{ADRES_ZMIAN}?{urllib.parse.urlencode({'since': od, 'limit': str(limit), 'offset': str(offset)})}"


def adres_szukania(fraza: str) -> str:
    """Adres wyszukiwania ELI; fraza w cudzysłowie, bo bez niego wyszukiwarka traktuje ją luźno."""
    return f"{ADRES_SZUKANIA}?{urllib.parse.urlencode({'title': f'\"{fraza}\"', 'limit': '5'})}"


def adres_szczegolow(eli: str) -> str:
    return f"{ADRES_AKTU}/{eli}"


# --- RSS GUS i ZUS ---

ADRES_RSS_GUS = "https://stat.gov.pl/rss/pl/5463/11.xml"
ADRESY_RSS_ZUS: Sequence[tuple[str, str]] = (
    ("https://www.zus.pl/o-zus/aktualnosci/-/asset_publisher/aktualnosci/rss", "aktualności"),
    ("https://www.zus.pl/o-zus/komunikaty/komunikaty-techniczne/-/asset_publisher/komunikaty-techniczne/rss", "komunikaty techniczne"),
    ("https://www.zus.pl/baza-wiedzy/biezace-wyjasnienia-komorek-merytorycznych/-/asset_publisher/biezace-wyjasnienia-komorek-merytorycznych/rss", "bieżące wyjaśnienia"),
)
#: Frazy tytułów: przeciętne wynagrodzenie napędza sufit ryczałtu i podstawę
#: zdrowotnej przy linii; ZUS ogłasza podstawę wymiaru składki zdrowotnej.
SLOWA_GUS: Sequence[str] = ("wynagrodzenia w sektorze przedsiębiorstw", "przeciętnego wynagrodzenia w")
SLOWA_ZUS: Sequence[str] = ("podstawa wymiaru", "składka zdrowotna", "wskaźniki i kwoty")

# --- Wydania API KSeF ---

ADRES_RELEASEY_KSEF = "https://api.github.com/repos/CIRFMF/ksef-api/releases?per_page=30"
#: Maksymalna długość cytatu treści wydania.
GRANICA_TRESCI_WYDANIA = 4000


# --- Dane przepisów: wersje, klucze, stare klucze, brzmienia ---


def _wersje_danych(katalog: Path) -> list[tuple[str, list[dict]]]:
    """Klucz i jego wersje z `przepisy/dane/*.toml`, dla faktów, okresów, tabel i terminów."""
    wynik: list[tuple[str, list[dict]]] = []
    for plik in sorted((katalog / "przepisy" / "dane").glob("*.toml")):
        with plik.open("rb") as otwarty:
            zawartosc = tomllib.load(otwarty)
        for rodzaj in ("fakt", "okres", "tabela", "termin"):
            for wpis in zawartosc.get(rodzaj, []):
                wynik.append((str(wpis["klucz"]), list(wpis.get("wersja", []))))
    return wynik


def _podstawy_aktu(eli: str, katalog: Path) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Jednostki aktu z danych (klucz → jednostki) i z reguł (nazwa stałej → jednostki), w kolejności pliku."""
    dane: dict[str, list[str]] = {}
    for klucz, podstawa in podstawy_danych(katalog):
        if podstawa.eli == eli:
            zebrane = dane.setdefault(klucz, [])
            if podstawa.jednostka not in zebrane:
                zebrane.append(podstawa.jednostka)
    reguly: dict[str, list[str]] = {}
    for nazwa, podstawa in podstawy_regul(katalog):
        if podstawa.eli == eli:
            zebrane = reguly.setdefault(nazwa, [])
            if podstawa.jednostka not in zebrane:
                zebrane.append(podstawa.jednostka)
    return dane, reguly


def jednostki_aktu(eli: str, katalog: Path | None = None) -> list[str]:
    """Jednostki aktu z `podstawy` danych i reguł, bez powtórzeń, w kolejności znalezienia."""
    dane, reguly = _podstawy_aktu(eli, katalog or KATALOG_ELICZYDLO)
    return list(dict.fromkeys(jednostka for jednostki in (*dane.values(), *reguly.values()) for jednostka in jednostki))


def wczytaj_stare_klucze(plik: Path | None = None) -> dict[str, str]:
    """Nowy klucz na stary klucz z zestawienia. Brak pliku to brak starego programu, nie błąd."""
    plik = plik or PLIK_STARYCH_KLUCZY
    if not plik.exists():
        return {}
    wynik: dict[str, str] = {}
    for wiersz in plik.read_text(encoding="utf-8").splitlines():
        kolumny = wiersz.split("\t")
        if len(kolumny) >= 2 and kolumny[0] and kolumny[1]:
            wynik[kolumny[1]] = kolumny[0]
    return wynik


def klucze_aktu(eli: str, katalog: Path | None = None) -> str:
    """Klucze danych i reguł z miejscem w akcie, z kluczem starego programu, gdy zestawienie go zna.

    Lista idzie z `podstawy` danych i stałych reguł, więc klucz dopisany z tym aktem trafia do zgłoszenia
    bez zmiany czujki. API nie podaje, które jednostki nowelizacja zmieniła, więc lista obejmuje wszystkie
    jednostki aktu.
    """
    dane, reguly = _podstawy_aktu(eli, katalog or KATALOG_ELICZYDLO)
    if not dane and not reguly:
        return "klucze nieprzypisane, sprawdź `podatki gotowosc`"
    stare = wczytaj_stare_klucze()
    opisy_danych = [
        f"`{klucz}` ({'; '.join(jednostki)})" + (f", stary klucz `{stare[klucz]}`" if klucz in stare else "")
        for klucz, jednostki in dane.items()
    ]
    opisy_regul = [f"`{nazwa}` ({'; '.join(jednostki)})" for nazwa, jednostki in reguly.items()]
    czesci = []
    if opisy_danych:
        czesci.append("klucze danych: " + ", ".join(opisy_danych))
    if opisy_regul:
        czesci.append("reguły: " + ", ".join(opisy_regul))
    return "; ".join(czesci) + " (API nie podaje zmienionych jednostek, więc sprawdź wszystkie wymienione)"


@dataclass(frozen=True)
class ZapisaneBrzmienie:
    """Brzmienie jednostki zapisane w `przepisy/jednostki/`: tekst, suma i tekst jednolity, z którego pochodzi."""

    eli_tekstu: str
    tresc: str
    sha256: str


def _eli_z_nazwy_pliku(nazwa: str) -> str:
    """`DU-1991-350` to `DU/1991/350`; nazwa pliku brzmienia zapisuje ELI bez ukośników."""
    rodzaj, rok, pozycja = nazwa.split("-")
    return f"{rodzaj}/{rok}/{pozycja}"


def _wersja_obowiazuje(wersja: dict, dzien: date) -> bool:
    """Czy okno wersji zawiera `dzien`: od `od` włącznie, do `do` włącznie, a bez `do` bez końca."""
    if date.fromisoformat(str(wersja["od"])) > dzien:
        return False
    do = wersja.get("do")
    return do is None or dzien <= date.fromisoformat(str(do))


def wczytaj_brzmienia(katalog: Path | None = None, dzien: date | None = None) -> dict[str, dict[str, ZapisaneBrzmienie]]:
    """ELI aktu, jednostka i zapisane brzmienie wersji obowiązującej w `dzien`.

    Obowiązuje wersja, której okno zawiera `dzien`. Wersja przyszła i wygasła nie jest tekstem do porównania,
    więc jednostka bez takiej wersji nie trafia do wyniku i idzie do ręcznego sprawdzenia. Suma sha256 musi
    zgadzać się z treścią, bo tylko wtedy zapisany tekst jest tym, który sprawdzono w akcie.
    """
    dzien = dzien or datetime.now(timezone.utc).date()
    wynik: dict[str, dict[str, ZapisaneBrzmienie]] = {}
    for plik in sorted(((katalog or KATALOG_ELICZYDLO) / "przepisy" / "jednostki").glob("*.toml")):
        with plik.open("rb") as otwarty:
            zawartosc = tomllib.load(otwarty)
        jednostki: dict[str, ZapisaneBrzmienie] = {}
        for wpis in zawartosc.get("jednostka", []):
            obowiazujace = [wersja for wersja in wpis.get("wersja", []) if _wersja_obowiazuje(wersja, dzien)]
            if not obowiazujace:
                continue
            aktualna = max(obowiazujace, key=lambda wersja: wersja["od"])
            jednostka, tresc, sha256 = str(wpis["jednostka"]), str(aktualna["tresc"]), str(aktualna["sha256"])
            if sha256_tekstu(tresc) != sha256:
                raise ValueError(f"suma sha256 nie zgadza się z treścią {jednostka} w {plik.name}")
            jednostki[jednostka] = ZapisaneBrzmienie(str(aktualna["eli_tekstu"]), tresc, sha256)
        wynik[_eli_z_nazwy_pliku(plik.stem)] = jednostki
    return wynik


def sha256_tekstu(tekst_jednostki: str) -> str:
    return hashlib.sha256(tekst_jednostki.encode("utf-8")).hexdigest()


#: Numer przypisu doklejony do poprzedniego znaku, np. „1.29)” albo „podatku29)”. Numeracja przypisów
#: zmienia się między tekstami jednolitymi, więc zostawiona dawałaby fałszywe zmiany. Po spacji i po
#: znakach `<`, `[`, `„`, `(`, przecinku i myślniku numer zostaje, bo to znaczniki zmiany (`<3)`), cytat
#: (`„1)`) albo wyliczenie, a nie przypis.
PRZYPIS = re.compile(r"(?<=[^\s\d<\[„(,\-\u2013\u2014])\d{1,3}\)")


def _bez_przypisow(tekst_aktu: str) -> str:
    return PRZYPIS.sub("", tekst_aktu)


def _do_porownania(tekst_jednostki: str) -> str:
    """Tekst do porównania z zapisanym brzmieniem: bez przypisów i z jednym znakiem dla obu myślników.

    Myślnik `—` i `–` różnią się tylko składem między wydaniami tekstu, więc zmiana jednego na drugi nie jest zmianą przepisu.
    Białe znaki zostają zredukowane do pojedynczych spacji: łamanie wiersza w zdaniu robi PDF, a zapis trzyma tekst w jednej linii.
    """
    bez_przypisow = _bez_przypisow(tekst_jednostki).replace("\u2014", "\u2013")
    # Zapis części wersji trzyma nagłówek `§ N.`, części nie; porównanie go pomija, bo nie jest treścią zdania.
    bez_naglowka = re.sub(r"^§ \d+[a-z]*\.\s+", "", bez_przypisow.lstrip())
    return " ".join(bez_naglowka.split())


# --- Dane przepisów: zgłoszenia o końcu wartości ---


def _wersja_nastepna(wersje: Sequence[dict], koniec: date, z_do: bool) -> bool:
    """Czy po wersji kończącej się `koniec` jest następna.

    Gdy koniec podaje `do`, następna wersja musi zacząć się najpóźniej dzień po nim; późniejszy start to luka
    w datach, czyli brak następczyni. Bez `do` koniec to `od` wersji, więc każda późniejsza wersja jest następną.
    """
    for wersja in wersje:
        od = wersja.get("od")
        if not isinstance(od, date) or od <= koniec:
            continue
        if not z_do or od <= koniec + timedelta(days=1):
            return True
    return False


def zgloszenia_danych(dzisiaj: date, katalog: Path | None = None) -> list[Zmiana]:
    """Zgłoszenia o wartościach, których koniec się zbliża albo jest niepewny.

    `nastepna_wartosc` bez następczyni, której koniec (`do`) przypada w ciągu `DNI_NA_NASTEPNA_WARTOSC` dni albo
    już minął, to zgłoszenie, dopóki nie pojawi się następczyni. Fakt z `koniec_zalezy_od`, gdy minął 31 października
    roku, w którym wersja się kończy (bez `do` to rok dzisiejszy), też. Wersja z następczynią nie daje zgłoszenia,
    bo jej koniec jest już znany.
    """
    zgloszenia: list[Zmiana] = []
    for klucz, wersje in _wersje_danych(katalog or KATALOG_ELICZYDLO):
        for wersja in wersje:
            do = wersja.get("do")
            # Koniec znany z `do`, a bez niego z `od`: wersja z następczynią nie ma końca do zgłoszenia.
            koniec_znany = do if isinstance(do, date) else wersja.get("od")
            if not isinstance(koniec_znany, date) or _wersja_nastepna(wersje, koniec_znany, z_do=isinstance(do, date)):
                continue
            koniec = wersja.get("koniec")
            if koniec == "nastepna_wartosc" and isinstance(do, date) and (do - dzisiaj).days <= DNI_NA_NASTEPNA_WARTOSC:
                zgloszenia.append(
                    Zmiana(
                        zrodlo="Dane przepisów: koniec wartości",
                        tytul=f"Przepisy: {klucz} kończy się {do.isoformat()}, brak następnej wartości",
                        tresc=(
                            f"Wartość `{klucz}` kończy się {do.isoformat()}, a w danych nie ma wersji od następnego dnia. "
                            "Program po tym dniu odmawia wyliczenia, zamiast liczyć starą wartością.\n\n"
                            "Co zrobić: wpisać następną wartość z przepisu do `src/eliczydlo/przepisy/dane/` "
                            "z datą `od` i podstawą, a po przyjęciu zmiany zamknąć zgłoszenie."
                        ),
                    )
                )
            zalezy = wersja.get("koniec_zalezy_od")
            # Bez `do` rok bierze się z dnia dzisiejszego: zgłoszenie wypada raz w roku, a zeszłoroczne go nie blokuje.
            rok = do.year if isinstance(do, date) else dzisiaj.year
            etykieta = do.isoformat() if isinstance(do, date) else f"rok {rok}"
            if isinstance(zalezy, dict) and dzisiaj > date(rok, *DZIEN_OGLOSZENIA_KONCA):
                opis = str(zalezy.get("opis", ""))
                zgloszenia.append(
                    Zmiana(
                        zrodlo="Dane przepisów: koniec zależy od osobnego aktu",
                        tytul=f"Przepisy: koniec {klucz} ({etykieta}) nieogłoszony, minął 31 października",
                        tresc=(
                            f"Koniec wartości `{klucz}` ({etykieta}) zależy od aktu, który jeszcze nie wyszedł: {opis}. "
                            "Do 31 października nie ogłoszono go, więc wartość nadal wygląda na obowiązującą.\n\n"
                            "Co zrobić: sprawdzić, czy akt wyszedł, i uaktualnić wersję w `src/eliczydlo/przepisy/dane/`, "
                            "a po przeglądzie zamknąć zgłoszenie."
                        ),
                    )
                )
    return zgloszenia


def frazy_z_danych(katalog: Path | None = None) -> tuple[FrazaTytulow, ...]:
    """Frazy wyszukiwania z `koniec_zalezy_od` danych, bez powtórzeń; ich aktów program jeszcze nie zna."""
    frazy: dict[str, str] = {}
    for _klucz, wersje in _wersje_danych(katalog or KATALOG_ELICZYDLO):
        for wersja in wersje:
            zalezy = wersja.get("koniec_zalezy_od")
            if isinstance(zalezy, dict) and isinstance(zalezy.get("fraza"), str):
                frazy.setdefault(zalezy["fraza"], str(zalezy.get("opis", "")))
    return tuple(FrazaTytulow(fraza, opis, frozenset()) for fraza, opis in frazy.items())


def sprawdz_dane(raport: Raport, *, dzisiaj: date, katalog: Path | None = None) -> None:
    zgloszenia = zgloszenia_danych(dzisiaj, katalog)
    raport.zmiany.extend(zgloszenia)
    raport.sprawdzone.append(f"dane przepisów na {dzisiaj.isoformat()}: zgłoszenia o końcu wartości {len(zgloszenia)}")


# --- Zmiany ELI ---


#: Akt bazowy związany z aktem zmieniającym: ELI aktu bazowego, klucz odnośnika i data odnośnika.
Dotkniecie = tuple[str, str, str | None]
#: Odnośniki metadanych ELI aktu zmieniającego, tekstu jednolitego albo wykonawczego, które wiążą go z aktem bazowym.
#: Kolejność ustala rodzaj zgłoszenia: tekst jednolity przed zmianą i aktem wykonawczym.
KLUCZE_ODNOSNIKOW = ("Tekst jednolity dla aktu", "Akty zmienione", "Podstawa prawna")
#: Rodzaj nowego aktu według odnośnika, w kolejności `KLUCZE_ODNOSNIKOW`.
RODZAJE_ODNOSNIKOW = {
    "Tekst jednolity dla aktu": "nowy tekst jednolity",
    "Akty zmienione": "zmiana",
    "Podstawa prawna": "nowy akt wykonawczy",
}
#: Statusy w rejestrze ELI, przy których akt daje zgłoszenie; reszta (uchylony,
#: objęty tekstem jednolitym, wygasły) to pominięcie z dopiskiem w logu.
STATUSY_ZGLOSZENIA = frozenset({"obowiązujący", "akt jednorazowy", "bez statusu"})
#: Odnośniki aktu bazowego zapamiętywane w `przepisy_odnosniki.json`: akty zmieniające, teksty jednolite
#: i akty wykonawcze. Odnośnik spoza tej pamięci to nowy odnośnik i daje zgłoszenie.
KLUCZE_ZAPAMIETANE = ("Akty zmieniające", "Inf. o tekście jednolitym", "Akty wykonawcze")
#: Stan aktów bazowych: daty z ELI i zapamiętane odnośniki. Zapisuje go `--zapisz-odnosniki` po obejrzeniu
#: zgłoszeń przez człowieka; bieg czujki go nie nadpisuje.
PLIK_ODNOSNIKOW = Path(__file__).resolve().parent / "przepisy_odnosniki.json"
#: Co wiersz o akcie bazowym mówi o związku nowego aktu z tym aktem, według klucza odnośnika.
OPISY_ODNOSNIKOW = {
    "Tekst jednolity dla aktu": "ogłasza tekst jednolity",
    "Akty zmienione": "zmienia",
    "Podstawa prawna": "wydany na podstawie",
}
#: Jedyny odnośnik, z którego brzmienie wolno czytać: tekst jednolity ogłoszony przez zmianę.
TEKST_JEDNOLITY = "Tekst jednolity dla aktu"
#: Nowelizacje wydane po tekście jednolitym; gdy są, tekst jednolity nie jest już aktualny.
NOWELIZACJE_PO_TJ = "Nowelizacje po tekście jednolitym"


def dotkniete_akty(
    referencje: object,
    akty: Mapping[str, str],
    zapamietane: Mapping[str, StanAktu],
    eli_zmiany: str,
) -> list[Dotkniecie]:
    """Odnośniki metadanych ELI do aktów z `akty.toml`, których czujka jeszcze nie zapamiętała.

    O nowości rozstrzyga wyłącznie pamięć odnośników: data wejścia w życie zmiany
    nie decyduje. Nowelizacja z mocą wsteczną ma datę sprzed okna, a mimo to jest nowa,
    gdy jej odnośnika nie ma w pamięci. Akt bez zapamiętanego stanu jest pomijany,
    bo bez niego każdy odnośnik wyglądałby na nowy.
    """
    if not isinstance(referencje, dict):
        return []
    dotkniete: list[Dotkniecie] = []
    for klucz in KLUCZE_ODNOSNIKOW:
        grupa = referencje.get(klucz)
        if not isinstance(grupa, list):
            continue
        for odnosnik in grupa:
            if not isinstance(odnosnik, dict):
                continue
            eli = str(odnosnik.get("id", ""))
            if eli not in akty:
                continue
            data = odnosnik.get("date")
            stan = zapamietane.get(eli)
            if stan is None or eli_zmiany in stan.odnosniki:
                continue
            dotkniete.append((eli, klucz, data if isinstance(data, str) and data else None))
    return dotkniete


def rodzaj_nowego_aktu(dotkniete: Sequence[Dotkniecie]) -> str:
    """Rodzaj nowego aktu: tekst jednolity przed zmianą, zmianą przed aktem wykonawczym."""
    klucze = {klucz for _eli, klucz, _data in dotkniete}
    return next(RODZAJE_ODNOSNIKOW[klucz] for klucz in KLUCZE_ODNOSNIKOW if klucz in klucze)


def dotkniecia_aktu_bazowego(
    dotkniete: Sequence[Dotkniecie],
    akty: Mapping[str, str],
    zapamietane: Mapping[str, StanAktu],
) -> list[str]:
    """Wiersze o aktach, których dotyczy nowy akt.

    Data aktu bazowego jest podpisana jako data tego aktu i jego wejście w życie,
    żeby nikt nie brał jej za datę zmiany.
    """
    wiersze: list[str] = []
    for eli, klucz, data in dotkniete:
        stan = zapamietane[eli]
        z_dnia = stan.z_dnia or "brak danych"
        w_zyciu_od = stan.w_zyciu_od or "brak danych"
        kiedy = f", data odnośnika {data}" if data else ""
        wiersze.append(
            f"- {akty[eli]} (`{eli}`), akt z dnia {z_dnia}, w życiu od {w_zyciu_od}: "
            f"{OPISY_ODNOSNIKOW[klucz]}{kiedy}; klucze: {klucze_aktu(eli)}"
        )
    return wiersze


def tytul_zmiany(pozycja: dict, dotkniete: Sequence[Dotkniecie], akty: Mapping[str, str]) -> str:
    """Tytuł niesie nazwę ustawy i nowy akt; data wejścia w życie to data nowego aktu, nie aktu bazowego."""
    display = str(pozycja.get("displayAddress", pozycja.get("ELI", "?")))
    nazwy = list(dict.fromkeys(akty[eli] for eli, _klucz, _data in dotkniete))
    rodzaj = rodzaj_nowego_aktu(dotkniete)
    wejscie = pozycja.get("entryIntoForce")
    koniec = f", wejście w życie {wejscie}" if rodzaj != "nowy tekst jednolity" and isinstance(wejscie, str) and wejscie else ""
    return f"Przepisy: {', '.join(nazwy)}, {rodzaj} {display}{koniec}"


def _wiersz_bez_porownania(nazwa: str, powod: str, jednostki: Sequence[str]) -> str:
    """Jeden wiersz na akt dla jednostek, których nie da się porównać: lista z limitem, reszta jako liczba."""
    wymienione = jednostki[:LIMIT_WYMIENIONYCH_JEDNOSTEK]
    reszta = len(jednostki) - len(wymienione)
    lista = ", ".join(wymienione) + (f", i jeszcze {reszta}" if reszta else "")
    return f"- {len(jednostki)} jednostek w {nazwa}: do ręcznego sprawdzenia, {powod}. Jednostki: {lista}"


def _czesc_na_dzien(fragment: str, dzien: date, data_z_artykulu: date | None = None) -> tuple[str, str, date | None] | None:
    """Część brzmienia obowiązująca na `dzien`, część przed zmianą i data zmiany, tak jak dzieli je `akty_eli.py`.

    Zmiana z marginesu obowiązuje od swojego dnia włącznie, więc tego dnia jest już część po dacie. Tekst,
    którego znaczników nie da się rozdzielić, daje `None`: o treści rozstrzyga człowiek.
    """
    try:
        przed, po, zmiana = rozdziel_brzmienia(fragment, data_z_artykulu=data_z_artykulu)
    except ValueError:
        return None
    if zmiana is None:
        return przed, przed, None
    if po is None:
        # `rozdziel_brzmienia` podaje brzmienie po dacie razem z datą, więc brak go to błąd programu, nie tekst do sprawdzenia.
        raise ValueError(f"zmiana z {zmiana} bez brzmienia po dacie")
    return (po if dzien >= zmiana else przed), przed, zmiana


def jednostki_zmiany(
    pozycja: dict,
    dotkniete: Sequence[Dotkniecie],
    akty: Mapping[str, str],
    czytaj: Callable[[str], str],
    raport: Raport,
    brzmienia: Mapping[str, Mapping[str, ZapisaneBrzmienie]],
    dzisiaj: date,
) -> list[str]:
    """Wiersze o jednostkach dotkniętych aktów: porównanie brzmienia albo ręczne sprawdzenie.

    Porównanie idzie tylko dla tekstu jednolitego, który zmiana sama ogłasza i który nie ma
    nowelizacji po sobie. Wtedy brzmienie zapisane i nowe stoją w wierszu, który się zmienił.
    Nowelizacja i tekst z późniejszymi zmianami nie dają tekstu do porównania, więc wszystkie
    jednostki aktu idą jednym wierszem do ręcznego sprawdzenia.
    """
    eli = str(pozycja.get("ELI", ""))
    po_tekscie = _odnosniki(pozycja, NOWELIZACJE_PO_TJ)
    wiersze: list[str] = []
    for akt_eli, klucz, _data in dotkniete:
        jednostki = jednostki_aktu(akt_eli)
        if not jednostki:
            continue
        nazwa = akty[akt_eli]
        if klucz != TEKST_JEDNOLITY:
            wiersze.append(_wiersz_bez_porownania(nazwa, "odnośnik nie podaje tekstu jednolitego", jednostki))
            continue
        if po_tekscie:
            wiersze.append(
                _wiersz_bez_porownania(nazwa, f"tekst jednolity ma nowelizacje po sobie ({', '.join(po_tekscie)})", jednostki)
            )
            continue
        # Przypisy zostają w tekście: wycięcie jednostki je zdejmuje (`_jednostki`), a porównanie w `_do_porownania`.
        try:
            tekst_nowy = czytaj(eli)
        except BladZrodla as blad:
            raport.ostrzezenia.append(f"nie odczytano tekstu {eli}: {blad}")
            wiersze.append(_wiersz_bez_porownania(nazwa, f"nie odczytano tekstu {eli}", jednostki))
            continue
        bez_porownania: list[str] = []
        for jednostka in jednostki:
            zapisane = brzmienia.get(akt_eli, {}).get(jednostka)
            fragment = wytnij_jednostke(tekst_nowy, jednostka)
            if zapisane is None or fragment is None:
                bez_porownania.append(jednostka)
                continue
            czesc = _czesc_na_dzien(fragment, dzisiaj, data_zmiany_z_artykulu(tekst_nowy, jednostka))
            if czesc is None:
                bez_porownania.append(jednostka)
                continue
            obowiazujaca, przed, zmiana = czesc
            if not obowiazujaca and zmiana is not None:
                # Od dnia zmiany tekst nie ma treści tej jednostki. Zapisane brzmienie z okresu przed zmianą to sprawa człowieka.
                okres = "przed zmianą" if zapisane.tresc == przed else "inny niż przed zmianą"
                wiersze.append(
                    f"- {jednostka} w {nazwa} (`{akt_eli}`): od {zmiana.isoformat()} tekst {eli} nie ma treści tej jednostki; "
                    f"zapisane brzmienie z {zapisane.eli_tekstu} dotyczy okresu {okres}. Do ręcznego sprawdzenia."
                )
                continue
            # Zapis brzmień trzyma numery przypisów, które tu są wycinane, więc obie strony idą tą samą drogą.
            if sha256_tekstu(_do_porownania(obowiazujaca)) == sha256_tekstu(_do_porownania(zapisane.tresc)):
                raport.sprawdzone.append(f"{jednostka} w {akt_eli}: brzmienie bez zmiany względem {zapisane.eli_tekstu}")
                continue
            wiersze.append(
                f"- {jednostka} w {nazwa} (`{akt_eli}`): ZMIANA BRZMIENIA względem {zapisane.eli_tekstu}\n"
                f"  zapisane: {zapisane.tresc}\n"
                f"  nowe: {obowiazujaca}"
            )
        if bez_porownania:
            wiersze.append(
                _wiersz_bez_porownania(nazwa, "brak zapisanego brzmienia albo jednostki w tekście", bez_porownania)
            )
    return wiersze


def tresc_zmiany_eli(pozycja: dict, dotknie: list[str], jednostki: Sequence[str]) -> str:
    eli = str(pozycja.get("ELI", ""))
    linie = [
        f"Rejestr zmian ELI Sejmu przyniósł nowy akt związany z aktem programu: {pozycja.get('title', '(bez tytułu)')}",
        "",
        f"Adres: {pozycja.get('displayAddress', eli)} ({eli})",
        f"Status: {pozycja.get('status', 'nieznany')}. Typ: {pozycja.get('type', 'nieznany')}.",
        f"Ogłoszenie tego aktu: {pozycja.get('promulgation', '?')}. Wejście w życie tego aktu: {pozycja.get('entryIntoForce', 'brak danych')}.",
        "",
        "Akty, których dotyczy (data aktu to data tego aktu, nie zmiany):",
        *dotknie,
        "",
        "Jednostki z danych i reguł, których dotyczy zmiana (wiersze o porównaniu brzmienia albo do ręcznego sprawdzenia):",
        *jednostki,
        "",
        f"Dokument: {adres_szczegolow(eli)}/text.pdf, metadane: {adres_szczegolow(eli)}",
        "",
        "Co zrobić: porównać przepis z danymi w `src/eliczydlo/przepisy/dane/` i regułami wskazanymi przy kluczach, "
        "uaktualnić wartości, jeśli akt je zmienia. Po przyjęciu zmiany zamknąć zgłoszenie i uruchomić "
        f"`--zapisz-odnosniki {eli}`, żeby odnośnik trafił do pamięci. Polecenie zapisze tylko podane odnośniki "
        "i odmówi, gdy są inne nowe odnośniki bez podania. "
        f"Do tego czasu zamknięte zgłoszenie może wrócić w oknie delty ({OKNO_DNI} dni).",
    ]
    return "\n".join(linie)


def sprawdz_zmiany_eli(
    raport: Raport,
    pobierz: Pobieracz,
    *,
    od: str,
    akty: Mapping[str, str] | None = None,
    czytaj: Callable[[str], str] | None = None,
    zapamietane: Mapping[str, StanAktu] | None = None,
    brzmienia: Mapping[str, Mapping[str, ZapisaneBrzmienie]] | None = None,
    dzisiaj: date | None = None,
) -> None:
    """Zgłasza nowe odnośniki do aktów z `akty.toml`: akty, które je zmieniają, ogłaszają ich tekst
    jednolity albo są na nich wydane. Odnośnik zapamiętany w pliku odnośników nie daje zgłoszenia.

    Strony zmian czyta do końca wskazanego przez `totalCount`; przerwana strona, śmieciowy JSON
    albo rejestr podający więcej zmian niż przeczytane to ostrzeżenie, bo bieg nie był pełny.
    Powtórzone wpisy składają się w jedno zgłoszenie na akt zmieniający.
    """
    if akty is None:
        akty = wczytaj_akty()
    if dzisiaj is None:
        dzisiaj = datetime.now(timezone.utc).date()
    if brzmienia is None:
        brzmienia = wczytaj_brzmienia(dzien=dzisiaj)
    if czytaj is None:
        czytaj = partial(tekst_aktu, pobierz)
    if zapamietane is None:
        zapamietane = _odnosniki_z_pliku(raport)
    for eli in sorted(akty):
        if eli not in zapamietane:
            raport.ostrzezenia.append(f"brak zapamiętanych odnośników {eli} w {PLIK_ODNOSNIKOW.name} (`--zapisz-odnosniki`)")
    pozycje: list[dict] = []
    wstrzymanie: str | None = None
    offset = 0
    for _ in range(MAX_STRON_ZMIAN):
        try:
            odpowiedz = json.loads(tekst(pobierz(adres_zmian(od, offset=offset))))
        except BladZrodla as blad:
            wstrzymanie = f"nie udało się pobrać strony od {offset}. zmiany ({blad})"
            break
        except ValueError as blad:
            wstrzymanie = f"strona od {offset}. zmiany nie jest dokumentem JSON ({blad})"
            break
        pozycje_strony = odpowiedz.get("items") if isinstance(odpowiedz, dict) else None
        if not isinstance(pozycje_strony, list):
            wstrzymanie = f"strona od {offset}. zmiany nie ma listy `items` (układ odpowiedzi mógł się zmienić)"
            break
        pozycje.extend(pozycja for pozycja in pozycje_strony if isinstance(pozycja, dict))
        offset += len(pozycje_strony)
        calosc = odpowiedz.get("totalCount")
        if not isinstance(calosc, int):
            calosc = None
        if calosc is not None and offset >= calosc:
            break
        if not pozycje_strony:
            wstrzymanie = "rejestr podaje więcej zmian, ale strona jest pusta"
            break
        if calosc is None and len(pozycje_strony) < GRANICA_STRONY:
            break
    else:
        wstrzymanie = f"przerwano po {MAX_STRON_ZMIAN} stronach ({len(pozycje)} zmian), rejestr podaje więcej"
    if wstrzymanie is not None:
        if not pozycje:
            raport.ostrzezenia.append(f"pominięto zmiany ELI: {wstrzymanie}")
            return
        raport.ostrzezenia.append(f"zmiany ELI: wczytano {len(pozycje)} zmian, ale nie do końca ({wstrzymanie})")
    widziane: set[str] = set()
    powtorzone = 0
    zgloszone = 0
    for pozycja in pozycje:
        eli = str(pozycja.get("ELI", ""))
        display = str(pozycja.get("displayAddress", eli or "?"))
        if eli in widziane:
            powtorzone += 1
            continue
        widziane.add(eli)
        status = str(pozycja.get("status", ""))
        if eli in akty:
            # Metadane aktu zmieniają się także przy wpisie jego pochodnych, a nowy odnośnik zgłasza akt,
            # który go wnosi. Akt z listy może jednak sam zmieniać inne akty z listy, więc jego odnośniki
            # przechodzą dalej.
            raport.sprawdzone.append(
                f"metadane aktu {eli} w rejestrze zmian: bez zgłoszenia z tej pozycji, nowe odnośniki zgłasza pozycja ich aktu"
            )
        dotkniete = dotkniete_akty(pozycja.get("references"), akty, zapamietane, eli)
        if not dotkniete:
            continue
        if status not in STATUSY_ZGLOSZENIA:
            raport.sprawdzone.append(
                f"zmiany ELI: pominięto {display} (status {status!r}); dotyka aktów, ale sam już ich nie obowiązuje"
            )
            continue
        zgloszone += 1
        dotknie = dotkniecia_aktu_bazowego(dotkniete, akty, zapamietane)
        jednostki = jednostki_zmiany(pozycja, dotkniete, akty, czytaj, raport, brzmienia, dzisiaj)
        raport.zmiany.append(
            Zmiana(
                zrodlo="ELI Sejmu: zmiany aktów",
                tytul=tytul_zmiany(pozycja, dotkniete, akty),
                tresc=tresc_zmiany_eli(pozycja, dotknie, jednostki),
            )
        )
    if powtorzone:
        raport.sprawdzone.append(f"zmiany ELI: pominięto {powtorzone} powtórzonych wpisów (jedno zgłoszenie na akt zmieniający)")
    raport.sprawdzone.append(f"zmiany ELI od {od}: {len(pozycje)} zmian, {zgloszone} dotyka aktów z listy")


# --- Tekst aktu z PDF ---


def tekst_pdf(bajty: bytes) -> str:
    """Tekst PDF w układzie wierszy (`pdftotext -layout`); brak programu to błąd źródła, nie pusty tekst."""
    if shutil.which("pdftotext") is None:
        raise BladZrodla("brak programu pdftotext (pakiet poppler-utils)")
    with tempfile.TemporaryDirectory() as katalog:
        plik = Path(katalog) / "akt.pdf"
        plik.write_bytes(bajty)
        wynik = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(plik), "-"], capture_output=True, check=False)
    if wynik.returncode != 0:
        raise BladZrodla(f"pdftotext nie odczytał PDF: {wynik.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return wynik.stdout.decode("utf-8")


def tekst_aktu(pobierz: Pobieracz, eli: str) -> str:
    """Tekst aktu z jego PDF w ELI."""
    return tekst_pdf(pobierz(f"{adres_szczegolow(eli)}/text.pdf"))


def _metadane(pobierz: Pobieracz, eli: str) -> dict:
    metadane = json.loads(tekst(pobierz(adres_szczegolow(eli))))
    if not isinstance(metadane, dict):
        raise ValueError(f"metadane {eli} nie są słownikiem")
    return metadane


def _odnosniki(metadane: Mapping[str, object], klucz: str) -> list[str]:
    referencje = metadane.get("references")
    grupa = referencje.get(klucz) if isinstance(referencje, dict) else None
    if not isinstance(grupa, list):
        return []
    return [str(odnosnik["id"]) for odnosnik in grupa if isinstance(odnosnik, dict) and "id" in odnosnik]


# --- Pamięć odnośników ---


def wczytaj_odnosniki(sciezka: Path) -> dict[str, StanAktu]:
    """Stan aktów z pliku; brak pliku to brak stanu, a plik zepsuty to błąd źródła."""
    if not sciezka.exists():
        return {}
    try:
        zapisane = json.loads(sciezka.read_text(encoding="utf-8"))
    except (OSError, ValueError) as blad:
        raise BladZrodla(f"nie udało się wczytać {sciezka}: {blad}") from blad
    if not isinstance(zapisane, dict):
        raise BladZrodla(f"{sciezka} nie jest słownikiem stanu aktów")
    stan: dict[str, StanAktu] = {}
    for eli, pozycja in zapisane.items():
        if not (
            isinstance(pozycja, dict)
            and isinstance(pozycja.get("odnosniki"), list)
            and all(isinstance(odnosnik, str) for odnosnik in pozycja["odnosniki"])
            and all(pozycja.get(pole) is None or isinstance(pozycja.get(pole), str) for pole in ("z_dnia", "w_zyciu_od"))
        ):
            raise BladZrodla(f"{sciezka}: pozycja {eli} nie ma pól z_dnia, w_zyciu_od i odnosniki")
        stan[eli] = StanAktu(pozycja.get("z_dnia"), pozycja.get("w_zyciu_od"), frozenset(pozycja["odnosniki"]))
    return stan


def zapisz_odnosniki(stan: Mapping[str, StanAktu], sciezka: Path) -> None:
    do_zapisu = {
        eli: {"z_dnia": pozycja.z_dnia, "w_zyciu_od": pozycja.w_zyciu_od, "odnosniki": sorted(pozycja.odnosniki)}
        for eli, pozycja in sorted(stan.items())
    }
    sciezka.write_text(json.dumps(do_zapisu, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _odnosniki_z_pliku(raport: Raport) -> dict[str, StanAktu]:
    try:
        return wczytaj_odnosniki(PLIK_ODNOSNIKOW)
    except BladZrodla as blad:
        raport.ostrzezenia.append(str(blad))
        return {}


def _odnosniki_metadanych(metadane: Mapping[str, object]) -> frozenset[str]:
    """Wszystkie odnośniki aktu, które czujka zapamiętuje: zmieniające, tekst jednolity i wykonawcze."""
    return frozenset(odnosnik for klucz in KLUCZE_ZAPAMIETANE for odnosnik in _odnosniki(metadane, klucz))


def zapisz_odnosniki_aktow(
    raport: Raport, pobierz: Pobieracz, *, przyjete: frozenset[str] = frozenset(), akty: Mapping[str, str] | None = None
) -> None:
    """Zapisuje stan odnośników każdego aktu z `akty.toml`: daty z ELI i odnośniki z metadanych.

    Do pamięci trafiają tylko odnośniki `przyjete`, czyli te, które człowiek obejrzał w zgłoszeniu i podał
    w poleceniu. Nowy odnośnik, którego nie podano, nie trafia do pliku: zapisany wyciszyłby zgłoszenie na zawsze.
    Wtedy plik zostaje bez zmian, a raport wymienia nieprzyjęte odnośniki.

    Akt, którego metadanych nie da się odczytać, zostaje z dotychczasowym wpisem, żeby błąd źródła
    nie wyczyścił pamięci i nie wywołał fali zgłoszeń przy następnym biegu.

    Akt spoza poprawnie wczytanego pliku dostaje wpis z całym bieżącym stanem odnośników, bez podawania ich
    w poleceniu: bez wpisu każdy jego odnośnik byłby nowy i polecenie nie dałoby się wykonać. Brakujący albo
    zepsuty plik nie daje takiej inicjacji.
    """
    if akty is None:
        akty = wczytaj_akty()
    try:
        stan = dict(wczytaj_odnosniki(PLIK_ODNOSNIKOW))
        plik_wczytany = PLIK_ODNOSNIKOW.exists()
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"{blad}; odnośniki trzeba przyjąć od nowa")
        stan = {}
        plik_wczytany = False
    nowy = dict(stan)
    nieprzyjete: set[str] = set()
    zauwazone: set[str] = set()
    zainicjowane: list[tuple[str, int]] = []
    for eli in akty:
        zapamietany = stan.get(eli)
        try:
            metadane = _metadane(pobierz, eli)
        except (BladZrodla, ValueError) as blad:
            raport.ostrzezenia.append(f"{eli}: nie odczytano metadanych ({blad}), odnośniki bez zmian")
            continue
        teraz = _odnosniki_metadanych(metadane)
        zauwazone |= teraz
        if zapamietany is None and plik_wczytany:
            zapamietane = teraz
            zainicjowane.append((eli, len(teraz)))
        else:
            zapamietane = zapamietany.odnosniki if zapamietany is not None else frozenset()
        nieprzyjete |= teraz - zapamietane - przyjete
        nowy[eli] = StanAktu(
            z_dnia=metadane.get("announcementDate") if isinstance(metadane.get("announcementDate"), str) else None,
            w_zyciu_od=metadane.get("entryIntoForce") if isinstance(metadane.get("entryIntoForce"), str) else None,
            odnosniki=zapamietane | (teraz & przyjete),
        )
    nieznane = przyjete - zauwazone
    if nieznane:
        raport.ostrzezenia.append(f"w metadanych aktów nie ma podanych odnośników: {', '.join(sorted(nieznane))}")
    if nieprzyjete:
        raport.ostrzezenia.append(
            "nie zapisano odnośników: nowe, a nie podane w poleceniu: "
            f"{', '.join(sorted(nieprzyjete))}. Obejrzyj ich zgłoszenia i uruchom `--zapisz-odnosniki` "
            "z tymi, które przyjąłeś; plik zostaje bez zmian."
        )
    if nieznane or nieprzyjete:
        return
    zapisz_odnosniki(nowy, PLIK_ODNOSNIKOW)
    for eli, ile in zainicjowane:
        raport.sprawdzone.append(f"{eli}: zainicjowano wpis aktu w {PLIK_ODNOSNIKOW.name}, odnośników: {ile}")
    raport.sprawdzone.append(f"zapisano odnośniki {len(akty)} aktów do {PLIK_ODNOSNIKOW.name}")


# --- Tytuły ELI ---


def wiersze_podstawy(referencje: object) -> list[str]:
    """Wiersze „podstawa prawna” z odnośników metadanych, najpierw z artykułem."""
    if not isinstance(referencje, dict):
        return ["- brak odnośnika do podstawy prawnej w metadanych"]
    wiersze: list[str] = []
    z_art = referencje.get("Podstawa prawna z art.")
    if isinstance(z_art, list):
        wiersze.extend(
            f"- {odnosnik.get('art', '?')} (`{odnosnik.get('id', '?')}`)"
            for odnosnik in z_art
            if isinstance(odnosnik, dict)
        )
    sama = referencje.get("Podstawa prawna")
    if isinstance(sama, list):
        wiersze.extend(f"- `{odnosnik.get('id', '?')}`" for odnosnik in sama if isinstance(odnosnik, dict) and "art" not in odnosnik)
    if not wiersze:
        wiersze.append("- brak odnośnika do podstawy prawnej w metadanych")
    return wiersze


def tresc_tytulu(pozycja: dict, fraza: FrazaTytulow, podstawa: list[str]) -> str:
    eli = str(pozycja.get("ELI", ""))
    display = str(pozycja.get("displayAddress", eli))
    linie = [
        f"ELI Sejmu zwróciło akt, którego nie ma jeszcze na liście znanych frazy „{fraza.fraza}”:",
        "",
        str(pozycja.get("title", "(bez tytułu)")),
        "",
        f"Adres: {display} ({eli}); status: {pozycja.get('status', 'nieznany')}.",
        f"Ogłoszenie: {pozycja.get('promulgation', '?')}. Wejście w życie: {pozycja.get('entryIntoForce', 'brak danych')}.",
        "",
        f"Co pilnuje ta fraza: {fraza.opis}.",
        "",
        "Podstawa prawna z metadanych:",
        *podstawa,
        "",
        f"Dokument: {adres_szczegolow(eli)}/text.pdf",
        "",
        "Co zrobić: obejrzeć akt i uaktualnić program, jeśli zmienia wartości z opisu frazy; po obejrzeniu "
        "dopisać ELI do `znane` tej frazy w `src/scripts/sprawdz_przepisy.py` i zamknąć zgłoszenie "
        "(otwarte zgłoszenie blokuje duplikaty).",
    ]
    return "\n".join(linie)


def _po_oknie(pozycja: dict, od: str) -> bool:
    """Akt ogłoszony przed oknem delty nie jest nowy; bez daty ogłoszenia nie da się tego udowodnić."""
    ogloszenie = pozycja.get("promulgation")
    return not isinstance(ogloszenie, str) or ogloszenie[:10] >= od[:10]


def sprawdz_tytuly_eli(
    raport: Raport, pobierz: Pobieracz, *, frazy: Sequence[FrazaTytulow] = FRAZY_TYTULOW, od: str | None = None
) -> None:
    """Zgłasza akty z pierwszej strony wyników, których ELI nie ma na liście znanych frazy.

    Z `od` pomija akty ogłoszone przed oknem; tak sprawdza się frazy z danych, które nie mają listy `znane`.
    """
    for fraza in frazy:
        try:
            odpowiedz = json.loads(tekst(pobierz(adres_szukania(fraza.fraza))))
        except BladZrodla as blad:
            raport.ostrzezenia.append(f"pominięto tytuły „{fraza.fraza}”: {blad}")
            continue
        except ValueError as blad:
            raport.ostrzezenia.append(f"pominięto tytuły „{fraza.fraza}”: odpowiedź nie jest dokumentem JSON ({blad})")
            continue
        pozycje = odpowiedz.get("items") if isinstance(odpowiedz, dict) else None
        licznik = odpowiedz.get("count") if isinstance(odpowiedz, dict) else None
        if not isinstance(pozycje, list) or not isinstance(licznik, int):
            raport.ostrzezenia.append(
                f"pominięto tytuły „{fraza.fraza}”: odpowiedź bez pól items i count (układ odpowiedzi mógł się zmienić)"
            )
            continue
        if licznik != len(pozycje):
            raport.ostrzezenia.append(
                f"pominięto tytuły „{fraza.fraza}”: licznik {licznik} nie zgadza się z listą ({len(pozycje)} pozycji)"
            )
            continue
        if not pozycje:
            # Pusta odpowiedź przy znanych aktach frazy to zmiana wyszukiwarki, nie cisza: te akty powinny wrócić.
            # Fraza bez `znane` nie ma z czego wnioskować, więc pusta odpowiedź jest w porządku.
            if fraza.znane:
                raport.ostrzezenia.append(
                    f"pusta odpowiedź wyszukiwarki dla „{fraza.fraza}”, a znane akty tej frazy powinny się pojawić"
                )
            else:
                raport.sprawdzone.append(f"tytuły „{fraza.fraza}”: wyszukiwarka nie zwróciła pozycji")
            continue
        nowe = [pozycja for pozycja in pozycje if isinstance(pozycja, dict) and pozycja.get("ELI") not in fraza.znane]
        if od is not None:
            nowe = [pozycja for pozycja in nowe if _po_oknie(pozycja, od)]
        if not nowe:
            raport.sprawdzone.append(f"tytuły „{fraza.fraza}”: bez nowych aktów ({len(pozycje)} pozycji)")
            continue
        for pozycja in nowe:
            eli = str(pozycja.get("ELI", ""))
            try:
                szczegoly = json.loads(tekst(pobierz(adres_szczegolow(eli))))
            except (BladZrodla, ValueError) as blad:
                raport.ostrzezenia.append(f"szczegóły {eli} niedostępne ({blad}); podstawę prawną wzięto z wyniku wyszukiwania")
                szczegoly = pozycja
            if not isinstance(szczegoly, dict):
                szczegoly = pozycja
            raport.zmiany.append(
                Zmiana(
                    zrodlo="ELI Sejmu: wyszukiwanie po tytułach",
                    tytul=f"Przepisy: nowy akt dla frazy „{fraza.fraza}” — {pozycja.get('displayAddress', eli)} ({eli})",
                    tresc=tresc_tytulu(pozycja, fraza, wiersze_podstawy(szczegoly.get("references"))),
                )
            )


# --- Kanały RSS ---


def moment_okna(od: str) -> datetime:
    """Początek okna jako czas UTC; znaczniki `since` są bez strefy i liczone jak UTC."""
    moment = datetime.fromisoformat(od)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def pozycje_rss(bajty: bytes) -> list[tuple[str, str, datetime | None]]:
    """Trójki (tytuł, dzień, moment publikacji) z kanału RSS.

    Moment jest aware albo `None`, gdy data u źródła nie nadaje się do
    odczytu; dzień jest wtedy surowym napisem z kanału.
    """
    try:
        kanal = drzewo_xml.fromstring(bajty).find("channel")
    except drzewo_xml.ParseError as blad:
        raise BladZrodla(f"odpowiedź nie jest poprawnym XML kanału RSS ({blad})") from blad
    if kanal is None:
        raise BladZrodla("odpowiedź nie ma elementu `channel` (układ kanału mógł się zmienić)")
    wynik: list[tuple[str, str, datetime | None]] = []
    for pozycja in kanal.iter("item"):
        tytul = " ".join((pozycja.findtext("title") or "").split())
        surowa = pozycja.findtext("pubDate") or ""
        try:
            moment = email.utils.parsedate_to_datetime(surowa)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            wynik.append((tytul, moment.strftime("%Y-%m-%d"), moment))
        except (TypeError, ValueError):
            wynik.append((tytul, surowa, None))
    if not wynik:
        raise BladZrodla("kanał nie zawiera żadnej pozycji (układ kanału mógł się zmienić)")
    return wynik


def sprawdz_rss(raport: Raport, pobierz: Pobieracz, *, adres: str, nazwa: str, frazy: Sequence[str], od: str) -> None:
    """Zgłasza pozycje kanału RSS opublikowane od początku okna, których tytuł pasuje do fraz.

    Kanały trzymają wpisy tygodniami; bez okna zamknięte zgłoszenie wracałoby
    w kolejnym biegu jako powtórka. Pozycja bez czytelnej daty zostaje, bo nie
    da się udowodnić, że jest stara.
    """
    try:
        pozycje = pozycje_rss(pobierz(adres))
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"pominięto kanał {nazwa}: {blad}")
        return
    pasujace = [(tytul, dzien, moment) for tytul, dzien, moment in pozycje if any(fraza in tytul.lower() for fraza in frazy)]
    granica = moment_okna(od)
    aktualne = [(tytul, dzien, moment) for tytul, dzien, moment in pasujace if moment is None or moment >= granica]
    stare = len(pasujace) - len(aktualne)
    if stare:
        raport.sprawdzone.append(f"kanał {nazwa}: pominięto {stare} pozycje sprzed {od[:10]} (kanał trzyma starsze wpisy)")
    if not aktualne:
        if not stare:
            raport.sprawdzone.append(f"kanał {nazwa}: {len(pozycje)} pozycji, żadna nie pasuje do fraz ({', '.join(frazy)})")
        return
    for tytul, dzien, _ in aktualne:
        trafione = ", ".join(fraza for fraza in frazy if fraza in tytul.lower())
        raport.zmiany.append(
            Zmiana(
                zrodlo=f"RSS: {nazwa}",
                tytul=f"Przepisy ({nazwa}): {tytul}",
                tresc=(
                    f"Kanał {nazwa} ({adres}) przyniósł pozycję pasującą do fraz programu: {trafione}.\n\n"
                    f"Data pozycji: {dzien or 'nieznana'}. Tytuł: {tytul}\n\n"
                    "Co zrobić: obejrzeć komunikat u źródła i uaktualnić program, jeśli zmienia wartości, "
                    "którymi program liczy (podstawy wymiaru, wskaźniki, progi, kwoty składki zdrowotnej). "
                    "Zgłoszenie można zamknąć po przeglądzie; pozycja wychodzi z okna delty sama po "
                    f"{OKNO_DNI} dniach, więc zamknięte zgłoszenie nie wraca w kolejnych biegach."
                ),
            )
        )


# --- Wydania API KSeF ---


def tresc_wydania(body: object) -> str:
    if not isinstance(body, str) or not body.strip():
        return "Treść wydania nie zawiera opisu."
    opis = body.strip()
    if len(opis) > GRANICA_TRESCI_WYDANIA:
        opis = opis[:GRANICA_TRESCI_WYDANIA] + "… (obcięto; całość pod adresem wydania)"
    return "Treść wydania u źródła:\n\n" + opis


def sprawdz_releases_ksef(raport: Raport, pobierz: Pobieracz, *, od: str) -> None:
    """Zgłasza wydania API KSeF opublikowane od początku okna; szkice i wersje wstępne pomija.

    GitHub podaje `published_at` w UTC, a `od` jest znacznikiem bez strefy
    licznym jak UTC, więc porównanie po 19 znakach porównuje sam znacznik bez
    litery strefy. Wydanie bez daty zostaje, bo nie da się udowodnić, że jest
    stare; pusta odpowiedź to ostrzeżenie, bo listy wydań nigdy nie są puste.
    """
    naglowki = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        naglowki["Authorization"] = f"Bearer {token}"
    try:
        wydania = json.loads(tekst(pobierz(ADRES_RELEASEY_KSEF, naglowki)))
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"pominięto wydania KSeF: {blad}")
        return
    except ValueError as blad:
        raport.ostrzezenia.append(f"pominięto wydania KSeF: odpowiedź nie jest dokumentem JSON ({blad})")
        return
    if not isinstance(wydania, list):
        raport.ostrzezenia.append("pominięto wydania KSeF: odpowiedź nie jest listą wydań (układ odpowiedzi mógł się zmienić)")
        return
    if not wydania:
        raport.ostrzezenia.append("pominięto wydania KSeF: odpowiedź nie zawiera żadnego wydania (repozytorium albo układ odpowiedzi mógł się zmienić)")
        return
    opublikowane = [wydanie for wydanie in wydania if isinstance(wydanie, dict) and not wydanie.get("draft") and not wydanie.get("prerelease")]
    nowe: list[dict] = []
    starsze = 0
    for wydanie in opublikowane:
        moment = wydanie.get("published_at")
        if isinstance(moment, str) and moment[:19] < od[:19]:
            starsze += 1
        else:
            nowe.append(wydanie)
    if not nowe:
        raport.sprawdzone.append(f"wydania KSeF: bez wydań od {od[:10]} ({starsze} starszych opublikowanych)")
        return
    if starsze:
        raport.sprawdzone.append(f"wydania KSeF: pominięto {starsze} starszych wydań")
    for wydanie in nowe:
        tag = str(wydanie.get("tag_name", "?"))
        raport.zmiany.append(
            Zmiana(
                zrodlo="GitHub: CIRFMF/ksef-api (wydania)",
                tytul=f"Przepisy KSeF: nowe wydanie API {tag}",
                tresc=(
                    f"Repozytorium dokumentacji KSeF opublikowało wydanie API w oknie delty.\n\n"
                    f"Wydanie: {tag} ({wydanie.get('published_at', 'data nieznana')}).\n\n"
                    f"Adres: {wydanie.get('html_url', ADRES_RELEASEY_KSEF)}\n\n"
                    f"{tresc_wydania(wydanie.get('body'))}\n\n"
                    "Schematy XSD i kontrakt OpenAPI pilnują pozostałe czujki; to zgłoszenie chodzi o "
                    "komunikaty wdrożeniowe: terminy środowisk TEST/DEMO/PROD, ograniczenia certyfikatów, "
                    "wyłączenia funkcji. Co zrobić: przeczytać harmonogram w treści wydania i porównać "
                    "z `src/eliczydlo/ksef/`, a po obejrzeniu zamknąć zgłoszenie. Wydanie wychodzi z okna "
                    f"delty samo po {OKNO_DNI} dniach, więc zamknięte nie wraca."
                ),
            )
        )


# --- Certyfikat klucza publicznego MF (wysyłka JPK) ---

#: Certyfikat, którym program szyfruje klucz AES przed wysyłką JPK (`jpk/szyfrowanie.py`).
CERTYFIKAT_MF_PROD = SRC / "eliczydlo" / "jpk" / "certyfikaty" / "mf-prod.pem"
#: Zgłoszenie z tym wyprzedzeniem: nowy certyfikat przychodzi od MF pobieranego ze strony podatki.gov.pl,
#: a po wygaśnięciu bramka przestaje przyjmować wysyłkę.
DNI_ZAPASU_CERTYFIKATU_MF = 60


def koniec_waznosci_certyfikatu(plik: Path) -> date:
    """Dzień `notAfter` certyfikatu PEM. Stdlib nie czyta X.509, więc pyta `openssl x509`."""
    wynik = subprocess.run(
        ["openssl", "x509", "-in", str(plik), "-noout", "-enddate"],
        capture_output=True,
        text=True,
        check=True,
    )
    # Wyjście: `notAfter=Jul  7 10:34:11 2027 GMT`; podwójna spacja przed dniem jednoczyć.
    surowy = " ".join(wynik.stdout.strip().split("=", 1)[1].split())
    return datetime.strptime(surowy, "%b %d %H:%M:%S %Y %Z").date()


def sprawdz_certyfikat_mf(raport: Raport, *, dzisiaj: date, plik: Path = CERTYFIKAT_MF_PROD) -> None:
    """Certyfikat MF do szyfrowania JPK: zgłoszenie od `DNI_ZAPASU_CERTYFIKATU_MF` dni przed
    końcem ważności, a błąd odczytu to ostrzeżenie, nie zgłoszenie. Tytuł niesie datę
    końca, więc ten sam stan w kolejnych biegach ma jedno zgłoszenie."""
    try:
        koniec = koniec_waznosci_certyfikatu(plik)
    except (OSError, ValueError, subprocess.CalledProcessError) as blad:
        raport.ostrzezenia.append(f"nie odczytano certyfikatu MF {plik.name}: {blad}")
        return
    if dzisiaj < koniec - timedelta(days=DNI_ZAPASU_CERTYFIKATU_MF):
        raport.sprawdzone.append(f"certyfikat MF {plik.name}: ważny do {koniec.isoformat()}")
        return
    raport.zmiany.append(
        Zmiana(
            zrodlo="JPK: certyfikat MF",
            tytul=f"Przepisy: certyfikat MF {plik.name} wygasa {koniec.isoformat()}",
            tresc=(
                f"Certyfikat {plik.name}, którym program szyfruje klucz AES przed wysyłką JPK, "
                f"wygasa {koniec.isoformat()}. Od tego dnia bramka nie przyjmie wysyłki zaszyfrowanej tym certyfikatem.\n\n"
                "Co zrobić: pobrać nowy plik z Plików do pobrania na podatki.gov.pl (JPK_VAT, certyfikat MF), "
                f"podmienić `src/eliczydlo/jpk/certyfikaty/{plik.name}` i zamknąć zgłoszenie."
            ),
        )
    )
    raport.sprawdzone.append(f"certyfikat MF {plik.name}: zgłoszony, koniec {koniec.isoformat()}")


# --- Bieg i wyjście ---


def sprawdz(pobierz: Pobieracz = pobierz, *, od: str | None = None, dzisiaj: date | None = None) -> Raport:
    raport = Raport()
    moment = od or od_domyslny()
    dzien = dzisiaj or datetime.now(timezone.utc).date()
    sprawdz_zmiany_eli(raport, pobierz, od=moment, dzisiaj=dzien)
    sprawdz_tytuly_eli(raport, pobierz)
    sprawdz_tytuly_eli(raport, pobierz, frazy=frazy_z_danych(), od=moment)
    sprawdz_rss(raport, pobierz, adres=ADRES_RSS_GUS, nazwa="GUS komunikaty i obwieszczenia", frazy=SLOWA_GUS, od=moment)
    for adres, nazwa in ADRESY_RSS_ZUS:
        sprawdz_rss(raport, pobierz, adres=adres, nazwa=f"ZUS {nazwa}", frazy=SLOWA_ZUS, od=moment)
    sprawdz_releases_ksef(raport, pobierz, od=moment)
    sprawdz_dane(raport, dzisiaj=dzien)
    sprawdz_certyfikat_mf(raport, dzisiaj=dzien)
    return raport


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Czujka zmian przepisów: ELI Sejmu, RSS GUS i ZUS, wydania API KSeF, dane przepisów.")
    parser.add_argument("--zglos", action="store_true", help="tworzy zgłoszenia zmian bez otwartego zgłoszenia o tym tytule")
    parser.add_argument("--od", default=None, help="początek okna delty: zmiany ELI, pozycje RSS i wydania KSeF (domyślnie 9 dni wstecz)")
    parser.add_argument(
        "--zapisz-odnosniki", nargs="*", metavar="ODNOSNIK", default=None,
        help="zapisuje podane odnośniki aktów z akty.toml (ELI z obejrzanego zgłoszenia, np. DU/2026/1713), bez biegu czujki; "
        "bez podania odmawia, gdy są nowe odnośniki",
    )
    argumenty = parser.parse_args(argv)
    if argumenty.zapisz_odnosniki is not None:
        raport = Raport()
        zapisz_odnosniki_aktow(raport, pobierz, przyjete=frozenset(argumenty.zapisz_odnosniki))
        wypisz(raport)
        return 1 if raport.ostrzezenia else 0
    # `pobierz` czytany z modułu w chwili wywołania, żeby testy mogły go podstawiać.
    raport = sprawdz(pobierz, od=argumenty.od)
    if argumenty.zglos:
        zglos(raport, etykieta="przepisy")
    wypisz(raport)
    print(f"\nSprawdzone bez zmian: {len(raport.sprawdzone)}, ostrzeżenia: {len(raport.ostrzezenia)}, zmiany: {len(raport.zmiany)}.")
    # Ostrzeżenie znaczy, że część źródeł nie została sprawdzona, więc ślepy bieg nie może być zielony;
    # zgłoszenia pozostałych źródeł powstały wcześniej i zostają, a ostrzeżenie zostaje w logu.
    return 1 if raport.ostrzezenia else 0


if __name__ == "__main__":
    sys.exit(main())
