"""Informacja PIT-11(29) wystawiana przez płatnika: budowa i walidacja XML.

Moduł nie czyta bazy i nie liczy składek: dostaje gotowe sumy z listy płac
(`uslugi.place`) i składa z nich wzór 29 w schemacie 4-0E. Plik przechodzi
XSD, zanim wyjdzie z modułu (reguła twarda 8 w AGENTS.md).

Mapowanie wierszy części E wg komentarzy w schemacie `PIT_11(29)_Z_v4-0E.xsd`:
- wiersz 1 (stosunek pracy, art. 12): umowa o pracę;
- wiersz 5 (działalność wykonywana osobiście, art. 13 pkt 2, 4-9): członek
  zarządu z wynagrodzeniem (art. 13 pkt 7);
- wiersz 6 (umowa zlecenia i umowa o dzieło, art. 13 pkt 8): zlecenie i dzieło;
- wiersz 12 (zasiłki macierzyńskie, art. 20 ust. 1 i 2 w zw. z art. 31 ustawy zasiłkowej):
  zasiłek 311, 319 i 327 wypłacany przez płatnika;
- wiersz 15 (inne źródła): zasiłek chorobowy 313, opiekuńczy 312 i wypadkowy 314.
Dochód w wierszu to przychód pomniejszony o koszty uzyskania przychodu; zasiłki
nie mają KUP. Zaliczka pobrana od wynagrodzenia i od zasiłku idzie jedną kwotą
w wierszu wynagrodzenia (XSD, uwaga przy wierszu 1: łączną kwotę zaliczek wykazuje
się tylko raz), więc wiersze zasiłków mają zaliczkę 0.
Składki społeczne są w osobnym polu P_95 („podlegające odliczeniu od dochodu”),
bo art. 26 ust. 1 pkt 2 lit. b ustawy o PIT odlicza je od dochodu już po
jego ustaleniu; zdrowotna idzie do P_122.
Płatnik to spółka (`Podmiot1/OsobaNiefizyczna`) albo JDG (`Podmiot1/OsobaFizyczna`
z NIP i danymi osoby prowadzącej działalność).

Podatnik jest rezydentem (P_11 = 1): kartoteka płac nie ma pola rezydencji,
więc program nie wystawia informacji o nierezydencie, tylko o rezydencie
z adresem w Polsce.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.xsd import WalidatorXSD

PLIK_XSD = "PIT_11(29)_Z_v4-0E.xsd"
NAZWA_SCHEMATU = "PIT-11(29) wersja 4-0E"
#: Wyliczenie `TKodUS1` (kod `KodUrzedu`) pochodzi z tego pliku, nie z wykazu
#: `KodyUrzedowSkarbowych`: wykaz ma więcej kodów, niż schemat PIT-11 przyjmuje.
PLIK_KODOW_US = "KodyUrzedowSkarbowychExWUS_v8-0E.xsd"
_XSD_NS = {"xsd": "http://www.w3.org/2001/XMLSchema"}

#: `targetNamespace` wzoru 29 (elementy lokalne są kwalifikowane tą przestrzenią).
NS = "http://crd.gov.pl/wzor/2024/10/15/13535/"
#: Typy wspólne (`etd:`): dzieci `OsobaFizyczna` płatnika-JDG są w tej przestrzeni (`TIdentyfikatorOsobyFizycznej1`).
NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2024/07/08/eD/DefinicjeTypy/"

#: Pierwszy rok, który wzór przyjmuje (`Rok` ma `minInclusive` 2024 w schemacie).
NAJSTARSZY_ROK = 2024
NAJPOZNIEJSZY_ROK = 2050

GROSZ = Decimal("0.01")

#: Wiersz stosunku pracy. Tylko tu XSD ma P_34 (przychód z praw autorskich) i P_35 (KUP z nich).
NUMER_WIERSZA_PRACY = 1

#: Numer wiersza części E dla rodzaju umowy (zob. docstring modułu).
WIERSZ_ZA_RODZAJEM: dict[str, int] = {
    "umowa_o_prace": 1,
    "powolanie": 5,
    "umowa_zlecenia": 6,
    "umowa_o_dzielo": 6,
}

#: Kod zasiłku RSA (`place.zasilki`) -> numer wiersza części E. Zasiłki macierzyńskie idą
#: do wiersza 12. Wiersze 13 i 14 to macierzyńskie zasiłki przy zwolnieniu z art. 21 ust. 1
#: pkt 148 i 154 (rezygnacja albo przekroczenie limitu); kartoteka tych oświadczeń nie
#: prowadzi, więc program wpisuje wszystkie macierzyńskie do wiersza 12.
WIERSZ_ZA_ZASILKIEM: dict[str, int] = {
    "311": 12,
    "319": 12,
    "327": 12,
    "312": 15,
    "313": 15,
    "314": 15,
}

#: Numer wiersza części E -> pola wzoru: przychód, KUP (None, gdy wiersz go nie ma),
#: dochód i zaliczka. Kolejność słownika to kolejność wierszy we wzorze.
POLA_WIERSZA: dict[int, tuple[str, str | None, str, str]] = {
    1: ("P_29", "P_30", "P_31", "P_33"),
    5: ("P_54", "P_55", "P_56", "P_57"),
    6: ("P_58", "P_59", "P_60", "P_61"),
    12: ("P_81", None, "P_82", "P_83"),
    15: ("P_90", None, "P_92", "P_94"),
}


@dataclass(frozen=True)
class Wiersz:
    """Suma jednego wiersza części E za rok: przychód, KUP i pobrana zaliczka."""

    przychod: Decimal
    kup: Decimal
    zaliczka: int
    #: Brutto z praw autorskich (P_34) i KUP 50% z nich (P_35), tylko w wierszu 1; 0 bez udziału.
    przychod_autorski: Decimal = Decimal("0")
    kup_autorski: Decimal = Decimal("0")

    @property
    def dochod(self) -> Decimal:
        return self.przychod - self.kup


@dataclass(frozen=True)
class Adres:
    """Adres zamieszkania podatnika w Polsce (pola wzoru P_19A-P_27)."""

    miejscowosc: str
    kod_pocztowy: str
    wojewodztwo: str | None
    powiat: str | None
    gmina: str | None
    ulica: str | None
    nr_domu: str | None
    nr_lokalu: str | None


@dataclass(frozen=True)
class OsobaFizyczna:
    imie: str
    nazwisko: str
    data_urodzenia: date
    #: Podatnik: PESEL. Płatnik będący JDG: NIP (wzór dopuszcza jedno z dwóch).
    identyfikator: str


@dataclass(frozen=True)
class PlatnikNiefizyczny:
    """Spółka: w `Podmiot1` idzie `OsobaNiefizyczna` (NIP i pełna nazwa)."""

    nip: str
    pelna_nazwa: str


@dataclass(frozen=True)
class PlatnikFizyczny:
    """JDG: w `Podmiot1` idzie `OsobaFizyczna` (NIP i dane osoby prowadzącej działalność)."""

    nip: str
    imie: str
    nazwisko: str
    data_urodzenia: date


Platnik = PlatnikNiefizyczny | PlatnikFizyczny


@dataclass(frozen=True)
class ZwolnieniePit11:
    """Przychód zwolniony z art. 21 ust. 1 pkt 148 (ulga dla młodych): wzór P_109 to suma,
    P_110 i P_111 to jej części ze stosunku pracy i z umowy zlecenia. Pkt 152–154 mają własną
    pozycję P_114 (suma) z P_115 i P_116 (części), a ta sama kwota limitu z ust. 44 obejmuje obie."""

    razem: Decimal
    stosunek_pracy: Decimal
    zlecenie: Decimal
    razem_152_154: Decimal = Decimal("0")
    stosunek_pracy_152_154: Decimal = Decimal("0")
    zlecenie_152_154: Decimal = Decimal("0")
    #: Punkty z oświadczeń, z których idzie P_114: `powrot_152` (P_118), `rodzina_153` (P_119),
    #: `emeryt_154` (P_120). Pusty zbiór, gdy P_114 nie ma.
    podstawy_152_154: frozenset[str] = frozenset()
    #: Część `razem` z zasiłku macierzyńskiego (P_113, art. 21 ust. 1 pkt 148); reszta `razem` to wynagrodzenie.
    zasilek_148: Decimal = Decimal("0")
    #: Część `razem_152_154` z zasiłku macierzyńskiego (P_117, art. 21 ust. 1 pkt 152–154).
    zasilek_152_154: Decimal = Decimal("0")


@dataclass(frozen=True)
class InformacjaPit11:
    rok: int
    #: Kod urzędu według miejsca zamieszkania podatnika (art. 39 ust. 1 ustawy).
    kod_urzedu: str
    platnik: Platnik
    podatnik: OsobaFizyczna
    adres: Adres
    #: Numer wiersza części E -> suma. Co najmniej jeden wiersz; wiersze 12 i 15 to
    #: zasiłki płatnika (KUP 0, zaliczka 0: zaliczka idzie w wierszu wynagrodzenia).
    wiersze: dict[int, Wiersz]
    #: P_95: składki społeczne podlegające odliczeniu od dochodu (suma wszystkich wierszy).
    skladki_spoleczne: Decimal
    #: P_122: składka zdrowotna pobrana przez płatnika (do 9% podstawy).
    zdrowotna: Decimal
    #: P_109-P_111 i P_113: przychód zwolniony z art. 21 ust. 1 pkt 148 (P_113 to zasiłek macierzyński); P_114-P_117: z pkt 152–154
    #: (P_117 to zasiłek macierzyński).
    #: `None` albo same zera, gdy go nie ma.
    zwolnione: ZwolnieniePit11 | None = None
    #: Cel złożenia (P_7): `False` to informacja, `True` to korekta informacji już wystawionej.
    korekta: bool = False


@functools.lru_cache(maxsize=4)
def kody_urzedow(katalog_xsd: Path) -> frozenset[str]:
    """Kody urzędów, które schemat PIT-11 przyjmuje w `KodUrzedu`."""
    drzewo = etree.parse(str(katalog_xsd / PLIK_KODOW_US))
    wartosci = drzewo.xpath(
        "//xsd:simpleType[@name='TKodUS1']//xsd:enumeration/@value", namespaces=_XSD_NS
    )
    return frozenset(wartosci)


def sprawdz_kod_urzedu(kod: str, katalog_xsd: Path) -> None:
    """Odmowa, gdy kod nie jest w wyliczeniu schematu PIT-11 (urząd spoza wzoru)."""
    if kod not in kody_urzedow(katalog_xsd):
        raise NieprawidloweDaneError(
            f"Kod urzędu {kod} nie jest w wyliczeniu schematu PIT-11 (`KodUrzedu`): "
            "wpisz kod urzędu, który ten wzór przyjmuje.",
            kod="pit11.urzad",
        )


def _grosze(kwota: Decimal, pole: str) -> str:
    if kwota < 0:
        raise NieprawidloweDaneError(f"Kwota {pole} jest ujemna.", kod="pit11.kwota")
    return format(kwota.quantize(GROSZ), "f")


def _sprawdz(info: InformacjaPit11) -> None:
    if not NAJSTARSZY_ROK <= info.rok <= NAJPOZNIEJSZY_ROK:
        raise NieprawidloweDaneError(
            f"Rok {info.rok} jest poza zakresem wzoru PIT-11 ({NAJSTARSZY_ROK}-{NAJPOZNIEJSZY_ROK}).",
            kod="pit11.rok",
        )
    if not info.wiersze:
        raise NieprawidloweDaneError("Informacja PIT-11 nie ma żadnego wiersza przychodu.", kod="pit11.wiersze")
    if set(info.wiersze) - set(POLA_WIERSZA):
        raise NieprawidloweDaneError(
            "Program wystawia PIT-11 tylko w wierszach 1, 5, 6, 12 i 15 (stosunek pracy, zarząd, "
            "zlecenie, zasiłki płatnika).",
            kod="pit11.wiersz",
        )
    for numer, wiersz in info.wiersze.items():
        if wiersz.dochod < 0:
            raise NieprawidloweDaneError(
                f"Dochód w wierszu {numer} wychodzi ujemny: KUP większy niż przychód.",
                kod="pit11.dochod",
            )


def _el(rodzic: etree._Element, nazwa: str, tekst: str | None = None, **atrybuty: str) -> etree._Element:
    element = etree.SubElement(rodzic, f"{{{NS}}}{nazwa}", **atrybuty)
    if tekst is not None:
        element.text = tekst
    return element


def _etd(rodzic: etree._Element, nazwa: str, tekst: str) -> etree._Element:
    element = etree.SubElement(rodzic, f"{{{NS_ETD}}}{nazwa}")
    element.text = tekst
    return element


def _osoba_fizyczna(rodzic: etree._Element, osoba: OsobaFizyczna, *, identyfikator_tag: str) -> None:
    _el(rodzic, identyfikator_tag, osoba.identyfikator)
    _el(rodzic, "ImiePierwsze", osoba.imie)
    _el(rodzic, "Nazwisko", osoba.nazwisko)
    _el(rodzic, "DataUrodzenia", osoba.data_urodzenia.isoformat())


def buduj_xml(info: InformacjaPit11, *, katalog_xsd: Path) -> bytes:
    """XML PIT-11(29) zwalidowany XSD. Odmowa, gdy dane nie składają się w
    wzór albo plik nie przechodzi schematu: wtedy żaden plik nie powstaje."""
    _sprawdz(info)
    sprawdz_kod_urzedu(info.kod_urzedu, katalog_xsd)

    root = etree.Element(f"{{{NS}}}Deklaracja", nsmap={None: NS, "etd": NS_ETD})

    naglowek = _el(root, "Naglowek")
    _el(naglowek, "KodFormularza", "PIT-11", kodSystemowy="PIT-11 (29)", kodPodatku="PIT",
        rodzajZobowiazania="Z", wersjaSchemy="4-0E")
    _el(naglowek, "WariantFormularza", "29")
    _el(naglowek, "CelZlozenia", "2" if info.korekta else "1", poz="P_7")
    _el(naglowek, "Rok", str(info.rok))
    _el(naglowek, "KodUrzedu", info.kod_urzedu)

    platnik = _el(root, "Podmiot1", rola="Płatnik/Składający")
    if isinstance(info.platnik, PlatnikFizyczny):
        osoba = _el(platnik, "OsobaFizyczna")
        _etd(osoba, "NIP", info.platnik.nip)
        _etd(osoba, "ImiePierwsze", info.platnik.imie)
        _etd(osoba, "Nazwisko", info.platnik.nazwisko)
        _etd(osoba, "DataUrodzenia", info.platnik.data_urodzenia.isoformat())
    else:
        spolka = _el(platnik, "OsobaNiefizyczna")
        _el(spolka, "NIP", info.platnik.nip)
        _el(spolka, "PelnaNazwa", info.platnik.pelna_nazwa)

    podatnik = _el(root, "Podmiot2", rola="Podatnik")
    _osoba_fizyczna(_el(podatnik, "OsobaFizyczna"), info.podatnik, identyfikator_tag="PESEL")
    adres = info.adres
    adres_el = _el(podatnik, "AdresZamieszkania", rodzajAdresu="RAD")
    _el(adres_el, "KodKraju", "PL", poz="P_19A")
    if adres.wojewodztwo:
        _el(adres_el, "Wojewodztwo", adres.wojewodztwo)
    if adres.powiat:
        _el(adres_el, "Powiat", adres.powiat)
    if adres.gmina:
        _el(adres_el, "Gmina", adres.gmina)
    if adres.ulica:
        _el(adres_el, "Ulica", adres.ulica, poz="P_23")
    if adres.nr_domu:
        _el(adres_el, "NrDomu", adres.nr_domu, poz="P_24")
    if adres.nr_lokalu:
        _el(adres_el, "NrLokalu", adres.nr_lokalu, poz="P_25")
    _el(adres_el, "Miejscowosc", adres.miejscowosc, poz="P_26")
    _el(adres_el, "KodPocztowy", adres.kod_pocztowy, poz="P_27")

    pozycje = _el(root, "PozycjeSzczegolowe")
    _el(pozycje, "P_11", "1")
    # Kolejność wierszy jak we wzorze: 1, 5, 6, 12, 15.
    for numer, (przychod, kup, dochod, zaliczka) in POLA_WIERSZA.items():
        wiersz = info.wiersze.get(numer)
        if wiersz is None:
            continue
        _el(pozycje, przychod, _grosze(wiersz.przychod, przychod))
        if kup is not None:
            _el(pozycje, kup, _grosze(wiersz.kup, kup))
        _el(pozycje, dochod, _grosze(wiersz.dochod, dochod))
        if wiersz.zaliczka < 0:
            raise NieprawidloweDaneError(f"Zaliczka w polu {zaliczka} jest ujemna.", kod="pit11.kwota")
        _el(pozycje, zaliczka, str(wiersz.zaliczka))
        if wiersz.przychod_autorski or wiersz.kup_autorski:
            if numer != NUMER_WIERSZA_PRACY:
                raise NieprawidloweDaneError(
                    f"Udział z praw autorskich w wierszu {numer} nie ma pól w schemacie: P_34 i P_35 są tylko "
                    "w wierszu 1. Program nie przenosi tej kwoty do innego wiersza.",
                    kod="pit11.autorskie",
                )
            _el(pozycje, "P_34", _grosze(wiersz.przychod_autorski, "P_34"))
            _el(pozycje, "P_35", _grosze(wiersz.kup_autorski, "P_35"))
    if info.skladki_spoleczne > 0:
        _el(pozycje, "P_95", _grosze(info.skladki_spoleczne, "P_95"))
    zwolnione = info.zwolnione
    if zwolnione is not None and zwolnione.razem > 0:
        # Przychód zwolniony nie jest w P_29 ani w P_58 (wzór: kwota przychodów bez przychodów wolnych
        # od podatku), więc idzie osobną pozycją P_109; podział na pracę i zlecenie w P_110 i P_111.
        _el(pozycje, "P_109", _grosze(zwolnione.razem, "P_109"))
        if zwolnione.stosunek_pracy > 0:
            _el(pozycje, "P_110", _grosze(zwolnione.stosunek_pracy, "P_110"))
        if zwolnione.zlecenie > 0:
            _el(pozycje, "P_111", _grosze(zwolnione.zlecenie, "P_111"))
        if zwolnione.zasilek_148 > 0:
            _el(pozycje, "P_113", _grosze(zwolnione.zasilek_148, "P_113"))
    if zwolnione is not None and zwolnione.razem_152_154 > 0:
        _el(pozycje, "P_114", _grosze(zwolnione.razem_152_154, "P_114"))
        if zwolnione.stosunek_pracy_152_154 > 0:
            _el(pozycje, "P_115", _grosze(zwolnione.stosunek_pracy_152_154, "P_115"))
        if zwolnione.zlecenie_152_154 > 0:
            _el(pozycje, "P_116", _grosze(zwolnione.zlecenie_152_154, "P_116"))
        if zwolnione.zasilek_152_154 > 0:
            _el(pozycje, "P_117", _grosze(zwolnione.zasilek_152_154, "P_117"))
        # Wskaźnik podstawy zwolnienia: „1” przy punkcie, z którego idzie przychód w P_114 (wzór P_118–P_120).
        for pole, punkt in (("P_118", "powrot_152"), ("P_119", "rodzina_153"), ("P_120", "emeryt_154")):
            if punkt in zwolnione.podstawy_152_154:
                _el(pozycje, pole, "1")
    _el(pozycje, "P_121", "2")
    _el(pozycje, "P_122", _grosze(info.zdrowotna, "P_122"))

    _el(root, "Pouczenie", "1")

    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(root, encoding="UTF-8")
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise NieprawidloweDaneError(
            f"Informacja PIT-11 za {info.rok} nie przechodzi schematu {NAZWA_SCHEMATU} — "
            "plik nie powstał:\n  " + "\n  ".join(wynik.bledy[:10]),
            kod="pit11.niezgodne_z_schematem",
        )
    return tresc

