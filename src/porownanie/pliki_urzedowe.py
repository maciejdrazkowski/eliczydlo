"""Pliki do urzędów modułu: które dokumenty moduł składa i czy każdy przechodzi XSD.

Opis `pliki_urzedowe/<modul>/opis.toml` ma dokładnie jedno z dwojga: `brak_plikow` z powodem
albo listę `[[dokument]]`. Przykłady XML leżą obok opisu i są zbudowane z fikcyjnych danych.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

from porownanie import stare_operacje, xsd

KLUCZE_OPISU = frozenset(("brak_plikow", "dokument"))
KLUCZE_DOKUMENTU = frozenset(("rodzaj", "schemat", "przyklady", "dowod", "pytanie"))
TEKSTOWE_DOKUMENTU = ("rodzaj", "schemat", "dowod", "pytanie")


@dataclass(frozen=True, slots=True)
class Dokument:
    rodzaj: str
    schemat: str
    przyklady: tuple[str, ...]
    dowod: str
    pytanie: str


@dataclass(frozen=True, slots=True)
class OpisPlikow:
    brak_plikow: str
    dokumenty: tuple[Dokument, ...]


def wczytaj(plik: Path) -> OpisPlikow:
    dane = tomllib.loads(plik.read_text(encoding="utf-8"))
    nieznane = sorted(set(dane) - KLUCZE_OPISU)
    if nieznane:
        raise ValueError(f"{plik}: nieznany klucz {nieznane[0]}")
    ma_brak = "brak_plikow" in dane
    pozycje = dane.get("dokument", [])
    if ma_brak and "dokument" in dane:
        raise ValueError(f"{plik}: opis ma oba warianty, brak_plikow i dokument")
    if ma_brak:
        tekst = dane["brak_plikow"]
        if not isinstance(tekst, str) or not tekst.strip():
            raise ValueError(f"{plik}: puste pole brak_plikow")
        return OpisPlikow(brak_plikow=tekst, dokumenty=())
    if not pozycje:
        raise ValueError(f"{plik}: opis nie ma ani brak_plikow, ani dokument")
    if not isinstance(pozycje, list) or not all(isinstance(p, dict) for p in pozycje):
        raise ValueError(f"{plik}: dokument nie jest tabelą [[dokument]]")
    return OpisPlikow(brak_plikow="", dokumenty=tuple(_dokument(plik, pozycja) for pozycja in pozycje))


def _dokument(plik: Path, pozycja: dict[str, object]) -> Dokument:
    nieznane = sorted(set(pozycja) - KLUCZE_DOKUMENTU)
    if nieznane:
        raise ValueError(f"{plik}: nieznany klucz {nieznane[0]} w dokumencie")
    for klucz in TEKSTOWE_DOKUMENTU:
        wartosc = pozycja.get(klucz)
        if not isinstance(wartosc, str) or not wartosc.strip():
            raise ValueError(f"{plik}: pole {klucz} puste albo nie jest tekstem")
    przyklady = pozycja.get("przyklady")
    if not isinstance(przyklady, list) or not przyklady or not all(isinstance(p, str) and p.strip() for p in przyklady):
        raise ValueError(f"{plik}: pole przyklady puste albo nie jest listą tekstów")
    return Dokument(
        rodzaj=str(pozycja["rodzaj"]),
        schemat=str(pozycja["schemat"]),
        przyklady=tuple(przyklady),
        dowod=str(pozycja["dowod"]),
        pytanie=str(pozycja["pytanie"]),
    )


def braki(
    opis: OpisPlikow,
    przyklady: Path,
    schematy: Path,
    wspolne: Path,
    pytania: frozenset[str],
    repo: Path,
) -> tuple[str, ...]:
    """Opisy braków modułu: `przyklady` to katalog opisu, `schematy` to schematy modułu, `wspolne` to wspólne."""
    xml_modulu = sorted(p.name for p in przyklady.glob("*.xml"))
    xsd_dokumentowe = [
        nazwa for nazwa in sorted(p.name for p in schematy.glob("*.xsd")) if _ma_element(schematy / nazwa)
    ]
    if opis.brak_plikow:
        # Element na najwyższym poziomie to dokument, więc opis bez plików nie może mieć takiego schematu.
        return (
            *(f"opis mówi o braku plików, a {nazwa} jest schematem dokumentu" for nazwa in xsd_dokumentowe),
            *(f"przykład {nazwa} nie należy do żadnego dokumentu" for nazwa in xml_modulu),
        )

    wynik: list[str] = []
    uzyte_xsd: set[str] = set()
    uzyte_xml: set[str] = set()
    for dokument in opis.dokumenty:
        wynik.extend(
            _braki_dokumentu(dokument, przyklady, schematy, wspolne, pytania, repo, uzyte_xsd, uzyte_xml)
        )
    wynik.extend(
        f"schemat {nazwa} nie należy do żadnego dokumentu" for nazwa in xsd_dokumentowe if nazwa not in uzyte_xsd
    )
    wynik.extend(f"przykład {nazwa} nie należy do żadnego dokumentu" for nazwa in xml_modulu if nazwa not in uzyte_xml)
    return tuple(wynik)


def _braki_dokumentu(
    dokument: Dokument,
    przyklady: Path,
    schematy: Path,
    wspolne: Path,
    pytania: frozenset[str],
    repo: Path,
    uzyte_xsd: set[str],
    uzyte_xml: set[str],
) -> list[str]:
    wynik: list[str] = []
    katalogi = (schematy, wspolne)
    plik_schematu = schematy / dokument.schemat
    # Walidacja idzie tylko po zależnościach, które są na miejscu, żeby nie sięgać po sieć.
    zaleznosci_ok = False
    if not plik_schematu.is_file():
        wynik.append(f"{dokument.rodzaj}: brak schematu {dokument.schemat}")
    else:
        uzyte, zalezne_braki = xsd.zaleznosci(plik_schematu, katalogi)
        uzyte_xsd.update(uzyte)
        wynik.extend(f"schemat {dokument.schemat} potrzebuje {brak}, którego nie ma" for brak in zalezne_braki)
        zaleznosci_ok = not zalezne_braki
    for przyklad in dokument.przyklady:
        uzyte_xml.add(przyklad)
        plik = przyklady / przyklad
        if not plik.is_file():
            wynik.append(f"{dokument.rodzaj}: brak przykładu {przyklad}")
        elif zaleznosci_ok:
            wynik.extend(f"{przyklad}: {blad}" for blad in xsd.bledy_xsd(plik_schematu, katalogi, plik))
    if dokument.pytanie not in pytania:
        wynik.append(f"{dokument.rodzaj}: żadna fikcyjna firma nie pyta o {dokument.pytanie}")
    if not stare_operacje.test_istnieje(dokument.dowod, repo):
        wynik.append(f"{dokument.rodzaj}: nie ma testu {dokument.dowod}")
    return wynik


def _ma_element(schemat: Path) -> bool:
    try:
        korzen = ElementTree.parse(schemat).getroot()
    except ElementTree.ParseError as blad:
        raise ValueError(f"{schemat.name}: {blad}") from blad
    return any(dziecko.tag == f"{xsd.XS}element" for dziecko in korzen)
