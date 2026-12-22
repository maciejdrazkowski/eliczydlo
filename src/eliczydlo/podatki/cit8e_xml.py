"""Deklaracja CIT-8E (ryczałt od dochodów spółek): XML zwalidowany schematem MF przed zwróceniem.

Wzór: crd.gov.pl, wzór 2026/10/22/14411 (CIT-8E(5), wersja schematu 1-0E). Schemat leży w
`core/schematy_xsd` z importami bajt w bajt, więc walidacja działa offline.

Pola kwotowe schematu są dwojakie: `TKwotaC` to pełne złote (liczba całkowita), `TKwota2` to kwota
z groszami. Wartości z ewidencji w groszach zamienia się tu, nie w usłudze. Pola z zaokrąglaniem
do złotych (`TKwotaC`) dostają wartość już zaokrągloną, a nie przycinaną.

Pola, których program nie wypełnia, są pominięte (opcjonalne w schemacie). Pól wymaganych nie
wypełnia się wartością domyślną: brak danych, który schemat wymaga, to odmowa w usłudze.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk.kr_pd import Podmiot

PRZESTRZEN_NAZW = "http://crd.gov.pl/wzor/2026/10/22/14411/"
PRZESTRZEN_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"
PLIK_XSD = "CIT-8E(5)_v1-0E_schemat.xsd"
KOD_FORMULARZA = "CIT-8E"
KOD_SYSTEMOWY = "CIT-8E (5)"
#: Pierwsze pole wybranego miesiąca w bloku D.2: miesiąc I zaczyna się od P_40, każdy blok ma pięć pól.
PIERWSZE_POLE_MIESIACA = 40
POLA_W_BLOKU_MIESIACA = 5


@dataclass(frozen=True)
class MiesiacCit8E:
    """Ryczałt za jeden miesiąc osiągnięcia dochodu z ukrytych zysków i wydatków (D.2), w groszach.

    `numer` to numer miesiąca roku podatkowego: 1 to miesiąc, od którego zaczyna się okres (`okres_od`),
    a nie miesiąc kalendarzowy. Ryczałt od 1.07 ma lipiec jako I miesiąc, czyli P_40 do P_44 (XSD)."""

    numer: int
    dochod_grosze: int
    ryczalt_grosze: int
    zaplacono_grosze: int


@dataclass(frozen=True)
class DaneCit8E:
    rok: int
    status_stawki: str
    podmiot: Podmiot
    kod_urzedu: str
    imie: str
    nazwisko: str
    #: Data wypełnienia deklaracji (P_226). Wartość przychodzi od wołającego, nie z zegara tutaj.
    data_wypelnienia: date
    #: D.1: suma podziału zysku i pokrycia straty z uchwał tego roku, w groszach.
    podzial_grosze: int
    #: D.1: należny ryczałt od podziału, w groszach: stawka do dochodu podziału, zaokrąglona do złotych.
    podzial_ryczalt_grosze: int
    #: D.1: zapłacony ryczałt od podziału, w groszach.
    podzial_zaplacono_grosze: int
    #: D.2: miesiące z ukrytymi zyskami i wydatkami; pusta krotka, gdy takich nie było.
    miesiace: tuple[MiesiacCit8E, ...]


def _zlote(grosze: int) -> str:
    """Pełne złote dla pól `TKwotaC`. Wartość jest już zaokrąglona przez usługę."""
    if grosze % 100 != 0:
        raise PodatkiError(
            f"Kwota {grosze / 100:.2f} zł w polu CIT-8E w pełnych złotych nie jest całkowita.",
            kod="podatki.cit8e_grosze",
        )
    return str(grosze // 100)


def _kwota2(grosze: int) -> str:
    """Kwota z groszami dla pól `TKwota2`."""
    return f"{Decimal(grosze) / 100:.2f}"


def zaokraglenie_zl(grosze: int) -> int:
    """Grosze zaokrąglone do pełnych złotych (połówki w górę), zwrócone w groszach."""
    return int((Decimal(grosze) / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) * 100


def buduj_xml(dane: DaneCit8E, *, data_od: date, data_do: date, katalog_xsd: Path) -> bytes:
    """XML deklaracji CIT-8E za rok, zwalidowany XSD PRZED zwróceniem.

    Cel złożenia 1 (złożenie). Korekta i załączniki CIT/EZ są poza zakresem: spółka nie ma
    udziałów w innych podmiotach (warunek art. 28j ust. 1 pkt 5), więc P_26 jest 2 (nie)."""
    if dane.status_stawki not in ("maly", "rozpoczynajacy", "pozostaly"):
        raise PodatkiError(f"Nieznany status stawki {dane.status_stawki!r}.", kod="podatki.cit8e_status")

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{PRZESTRZEN_NAZW}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    def el_etd(parent: etree._Element, nazwa: str, tekst: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{PRZESTRZEN_ETD}}}{nazwa}")
        e.text = tekst
        return e

    root = etree.Element(f"{{{PRZESTRZEN_NAZW}}}Deklaracja", nsmap={None: PRZESTRZEN_NAZW, "etd": PRZESTRZEN_ETD})

    naglowek = el(root, "Naglowek")
    el(
        naglowek,
        "KodFormularza",
        KOD_FORMULARZA,
        kodSystemowy=KOD_SYSTEMOWY,
        kodPodatku="CIT",
        rodzajZobowiazania="Z",
        wersjaSchemy="1-0E",
    )
    el(naglowek, "WariantFormularza", "5")
    el(naglowek, "CelZlozenia", "1", poz="P_7")
    el(naglowek, "OkresOd", data_od.isoformat(), poz="P_4")
    el(naglowek, "OkresDo", data_do.isoformat(), poz="P_5")
    el(naglowek, "KodUrzedu", dane.kod_urzedu)

    podmiot = dane.podmiot
    podmiot1 = el(root, "Podmiot1", rola="Podatnik")
    osoba = el(podmiot1, "OsobaNiefizyczna")
    el_etd(osoba, "NIP", podmiot.nip)
    el_etd(osoba, "PelnaNazwa", podmiot.nazwa)
    adres = el(podmiot1, "AdresSiedziby", rodzajAdresu="RAD")
    pol = el(adres, "AdresPol")
    el(pol, "KodKraju", "PL")
    el(pol, "Wojewodztwo", podmiot.siedziba.wojewodztwo)
    el(pol, "Powiat", podmiot.siedziba.powiat)
    el(pol, "Gmina", podmiot.siedziba.gmina)
    if podmiot.siedziba.ulica:
        el(pol, "Ulica", podmiot.siedziba.ulica)
    el(pol, "NrDomu", podmiot.siedziba.nr_domu)
    if podmiot.siedziba.nr_lokalu:
        el(pol, "NrLokalu", podmiot.siedziba.nr_lokalu)
    el(pol, "Miejscowosc", podmiot.siedziba.miejscowosc)
    el(pol, "KodPocztowy", podmiot.siedziba.kod_pocztowy)

    szczegoly = el(root, "PozycjeSzczegolowe")
    el(szczegoly, "P_22", "1" if dane.status_stawki == "maly" else "2")
    el(szczegoly, "P_23", "1" if dane.status_stawki == "rozpoczynajacy" else "2")
    el(szczegoly, "P_26", "2")

    podzial_zl = zaokraglenie_zl(dane.podzial_grosze)
    ryczalt_zl = dane.podzial_ryczalt_grosze
    zaplacono_zl = dane.podzial_zaplacono_grosze
    el(szczegoly, "P_27", _kwota2(dane.podzial_grosze))
    el(szczegoly, "P_30", _zlote(podzial_zl))
    el(szczegoly, "P_31", _zlote(ryczalt_zl))
    el(szczegoly, "P_33", _zlote(ryczalt_zl))
    el(szczegoly, "P_34", _zlote(ryczalt_zl))
    el(szczegoly, "P_35", "0.00")
    el(szczegoly, "P_37", _zlote(zaplacono_zl))
    do_zaplaty = max(ryczalt_zl - zaplacono_zl, 0)
    nadplata = max(zaplacono_zl - ryczalt_zl, 0)
    if do_zaplaty > 0:
        el(szczegoly, "P_38", _zlote(do_zaplaty))
    else:
        el(szczegoly, "P_39", _zlote(nadplata))

    for miesiac in dane.miesiace:
        if not 1 <= miesiac.numer <= 12:
            raise PodatkiError(f"Miesiąc {miesiac.numer} nie istnieje.", kod="podatki.cit8e_miesiac")
        baza = PIERWSZE_POLE_MIESIACA + POLA_W_BLOKU_MIESIACA * (miesiac.numer - 1)
        nalezny_zl = miesiac.ryczalt_grosze
        zaplacony_zl = miesiac.zaplacono_grosze
        el(szczegoly, f"P_{baza}", _kwota2(miesiac.dochod_grosze))
        el(szczegoly, f"P_{baza + 1}", _zlote(nalezny_zl))
        el(szczegoly, f"P_{baza + 2}", _zlote(zaplacony_zl))
        el(szczegoly, f"P_{baza + 3}", _zlote(max(nalezny_zl - zaplacony_zl, 0)))
        el(szczegoly, f"P_{baza + 4}", _zlote(max(zaplacony_zl - nalezny_zl, 0)))

    el(szczegoly, "P_224", dane.imie)
    el(szczegoly, "P_225", dane.nazwisko)
    el(szczegoly, "P_226", dane.data_wypelnienia.isoformat())

    el(root, "Pouczenia", "1")

    xml = etree.tostring(root, encoding="UTF-8")
    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + xml
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise PodatkiError(
            f"XML CIT-8E za {dane.rok} nie przechodzi schematu {PLIK_XSD} — plik nie powstał:\n  "
            + "\n  ".join(wynik.bledy[:10]),
            kod="podatki.cit8e_niezgodne_z_schematem",
        )
    return tresc
