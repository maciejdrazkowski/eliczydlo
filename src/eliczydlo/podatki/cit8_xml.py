"""Zeznanie CIT-8 jako XML wzoru CIT-8(35) z CRD (`podatki.wzory_cit8`).

Generator nie liczy kwot. Dostaje gotowe pozycje, które policzyła usługa
`uslugi.cit8` (z ksiąg, z rejestru reguł i z odpowiedzi człowieka), i składa je
w kolejności elementów, którą podaje sam schemat. Kolejność bierze się więc ze
schematu, a nie z listy przepisanej do kodu: zmiana wzoru nie wymaga ruszania
generatora. Plik przechodzi `WalidatorXSD` PRZED zwróceniem (reguła twarda 8).

Pozycje w sekcji PozycjeSzczegolowe są opcjonalne tam, gdzie schemat tak mówi.
Brak pozycji wymaganej przez schemat wychodzi jako błąd walidacji, nie jako
wpisane zero: program nie wypełnia pola za człowieka."""

from __future__ import annotations

import functools
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki import cit8o_xml
from eliczydlo.podatki.wzory_cit8 import WzorCit8

_XS = "{http://www.w3.org/2001/XMLSchema}"
#: Przestrzeń wspólnych typów danych (`etd`), z której pochodzi TIdentyfikatorOsobyNiefizycznej1.
ETD_NS = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"
_GROSZ = Decimal("0.01")
_ZERO = Decimal(0)

#: Wartości pozycji: kwota (Decimal), rok (int) albo napis wyboru ('1', '2', '3').
Wartosc = Decimal | int | str


@dataclass(frozen=True)
class PodmiotCit8:
    """Podatnik w `Podmiot1/OsobaNiefizyczna`. `siedziba` to `Konfiguracja.firma_siedziba`:
    klucze `wojewodztwo`, `powiat`, `gmina`, `miejscowosc`, `kod_pocztowy`, `nr_domu`, `ulica`,
    `nr_lokalu` (ostatnie dwa mogą być `None`). Kraj to stałe PL w schemacie."""

    nip: str
    pelna_nazwa: str
    siedziba: Mapping[str, str | None]
    kod_urzedu: str


@dataclass(frozen=True)
class DaneCit8:
    wzor: WzorCit8
    podmiot: PodmiotCit8
    okres_od: date
    okres_do: date
    #: Kod celu złożenia (`etd:TCelZlozenia`): "1" zeznanie pierwotne, "2" korekta.
    cel_zlozenia: str
    #: Pozycje sekcji PozycjeSzczegolowe, klucz `P_…` (także `P_142_1`).
    pozycje: Mapping[str, Wartosc]
    #: Rzędy załącznika CIT-8/O; `None`, gdy załącznika nie ma.
    cit8o: tuple[cit8o_xml.RzadStraty, ...] | None = None


@functools.lru_cache(maxsize=8)
def kolejnosc_pozycji(sciezka_xsd: Path) -> tuple[tuple[str, str], ...]:
    """(nazwa, typ) pozycji `PozycjeSzczegolowe` w kolejności schematu głównego."""
    root = etree.parse(str(sciezka_xsd)).getroot()
    deklaracja = next(e for e in root.iter(_XS + "element") if e.get("name") == "Deklaracja" and e.getparent() is root)
    szczegoly = next(e for e in deklaracja.iter(_XS + "element") if e.get("name") == "PozycjeSzczegolowe")
    wynik: list[tuple[str, str]] = []
    for element in szczegoly.iter(_XS + "element"):
        nazwa = element.get("name")
        if nazwa and nazwa.startswith("P_"):
            typ = element.get("type")
            if typ is None:
                baza = element.find(f"{_XS}simpleType/{_XS}restriction")
                typ = baza.get("base", "") if baza is not None else ""
            wynik.append((nazwa, typ))
    return tuple(wynik)


def _tekst(nazwa: str, typ: str, wartosc: Wartosc) -> str:
    if isinstance(wartosc, str):
        return wartosc
    if isinstance(wartosc, int):
        return str(wartosc)
    if wartosc < _ZERO:
        raise PodatkiError(f"Pozycja {nazwa}: kwota ujemna ({wartosc}).", kod="podatki.cit8_kwota_ujemna")
    if typ.endswith("KwotaCNieujemna"):
        if wartosc != wartosc.to_integral_value():
            raise PodatkiError(
                f"Pozycja {nazwa} przyjmuje pełne złote, a program ma {wartosc} zł.",
                kod="podatki.cit8_pelne_zlote",
            )
        return str(int(wartosc))
    if wartosc != wartosc.quantize(_GROSZ):
        raise PodatkiError(f"Pozycja {nazwa}: kwota {wartosc} nie jest w groszach.", kod="podatki.cit8_grosze")
    return format(wartosc.quantize(_GROSZ), "f")


def buduj_xml(dane: DaneCit8, *, katalog_xsd: Path) -> bytes:
    """XML zeznania CIT-8 zwalidowany schematem wzoru PRZED zwróceniem.

    Deterministyczny: brak daty wytworzenia, stała kolejność z schematu, więc te same
    dane dają te same bajty. Odmowa (`podatki.zeznanie_niezgodne_z_schematem`) niesie
    pierwsze błędy walidacji."""
    wzor = dane.wzor
    ns = wzor.przestrzen_nazw
    podmiot = dane.podmiot
    siedziba_cfg = podmiot.siedziba

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, *, przestrzen: str = ns, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{przestrzen}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    root = etree.Element(f"{{{ns}}}Deklaracja", nsmap={None: ns, "cz8o": wzor.przestrzen_nazw_cit8o})
    naglowek = el(root, "Naglowek")
    el(
        naglowek,
        "KodFormularza",
        "CIT-8",
        kodSystemowy=wzor.kod_systemowy,
        kodPodatku="CIT",
        rodzajZobowiazania="Z",
        wersjaSchemy="1-0E",
    )
    el(naglowek, "WariantFormularza", wzor.wariant)
    el(naglowek, "CelZlozenia", dane.cel_zlozenia, poz="P_7")
    el(naglowek, "OkresOd", dane.okres_od.isoformat(), poz="P_4")
    el(naglowek, "OkresDo", dane.okres_do.isoformat(), poz="P_5")
    el(naglowek, "KodUrzedu", podmiot.kod_urzedu)

    podmiot_el = el(root, "Podmiot1", rola="Podatnik")
    # Dane identyfikacyjne osoby niefizycznej to typ z modułu wspólnych (`etd`), a jego
    # elementy są w przestrzeni tego modułu, nie w przestrzeni wzoru.
    osoba = el(podmiot_el, "OsobaNiefizyczna")
    el(osoba, "NIP", podmiot.nip, przestrzen=ETD_NS)
    el(osoba, "PelnaNazwa", podmiot.pelna_nazwa, przestrzen=ETD_NS)
    siedziba = el(podmiot_el, "AdresSiedziby", rodzajAdresu="RAD")
    pol = el(siedziba, "AdresPol")
    el(pol, "KodKraju", "PL")
    el(pol, "Wojewodztwo", siedziba_cfg["wojewodztwo"])
    el(pol, "Powiat", siedziba_cfg["powiat"])
    el(pol, "Gmina", siedziba_cfg["gmina"])
    if siedziba_cfg["ulica"]:
        el(pol, "Ulica", siedziba_cfg["ulica"])
    el(pol, "NrDomu", siedziba_cfg["nr_domu"])
    if siedziba_cfg["nr_lokalu"]:
        el(pol, "NrLokalu", siedziba_cfg["nr_lokalu"])
    el(pol, "Miejscowosc", siedziba_cfg["miejscowosc"])
    el(pol, "KodPocztowy", siedziba_cfg["kod_pocztowy"])

    kolejnosc = kolejnosc_pozycji(katalog_xsd / wzor.plik_xsd)
    znane = {nazwa for nazwa, _ in kolejnosc}
    nieznane = sorted(set(dane.pozycje) - znane)
    if nieznane:
        raise PodatkiError(
            f"Pozycje {', '.join(nieznane)} nie ma w schemacie {wzor.plik_xsd}.",
            kod="podatki.cit8_pozycja_spoza_schematu",
        )
    szczegoly = el(root, "PozycjeSzczegolowe")
    for nazwa, typ in kolejnosc:
        if nazwa in dane.pozycje:
            el(szczegoly, nazwa, _tekst(nazwa, typ, dane.pozycje[nazwa]))

    el(root, "Pouczenia", "1")
    if dane.cit8o is not None:
        zalaczniki = el(root, "Zalaczniki")
        zalaczniki.append(
            cit8o_xml.buduj_zalacznik(
                wzor, okres_od=dane.okres_od, okres_do=dane.okres_do, rzedy=dane.cit8o
            )
        )

    xml = etree.tostring(root, encoding="UTF-8")
    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + xml
    wynik = WalidatorXSD(katalog_xsd / wzor.plik_xsd).waliduj(tresc)
    if not wynik.ok:
        raise PodatkiError(
            f"XML zeznania CIT-8 za {wzor.rok} nie przechodzi schematu {wzor.plik_xsd} — plik nie powstał:\n  "
            + "\n  ".join(wynik.bledy[:10]),
            kod="podatki.zeznanie_niezgodne_z_schematem",
        )
    return tresc
