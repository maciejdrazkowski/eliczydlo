"""PIT-4R(13): roczna deklaracja płatnika o zaliczkach na podatek dochodowy.

Podstawa: art. 38 ust. 1a i art. 42 ust. 1a ustawy o PIT (t.j. Dz.U. 2026 poz. 592): płatnicy z art. 32–35
(zakłady pracy, umowy o pracę) i z art. 41 (zlecenia, członkowie zarządu) przesyłają w terminie do końca
stycznia roku następującego po roku podatkowym roczną deklarację według ustalonego wzoru.

Moduł składa XML z liczb, które policzyła i zapisała usługa (`uslugi.place`) z zatwierdzonych
list płac. Nie czyta bazy i nie liczy zaliczek. Plik przechodzi walidację XSD wzoru PRZED
zwróceniem (AGENTS.md, reguła twarda 8).

Wiersze formularza, numerowane tak jak pola XSD (`P_n`):
- wiersz 1, art. 32 ust. 1 (umowa o pracę): liczba podatników P_10–P_15 (I–VI) i P_22–P_27
  (VII–XII), należne zaliczki P_16–P_21 (I–VI) i P_28–P_33 (VII–XII);
- wiersz 3, art. 41 ust. 1 (zlecenie i członek zarządu z wynagrodzeniem): P_46–P_57;
- wiersz 5, suma wierszy 1–4: P_70–P_81. Wiersze 2, 4, 6–9 są puste, bo program nie
  wypłaca zaliczek z tych tytułów;
- wiersz 10, pobrany podatek do przekazania (wiersze 6–9 zerowe): P_122–P_133;
- wiersz 11, wynagrodzenie płatnika z art. 28 Ordynacji podatkowej za każdy miesiąc:
  P_134–P_145. Liczy je `uslugi.place` ze stawki z rejestru reguł i podaje w polu
  `wynagrodzenie_platnika`;
- wiersz 12, podatek do przekazania: P_146–P_157 (wymagane przez schemat przy każdym
  miesiącu), równy wierszowi 10 minus wierszowi 11 (adnotacja schematu przy P_146); część E
  P_171–P_182 w groszach to ta sama kwota co wiersz 12, bez pomniejszeń z części D, której
  program nie wypełnia;
- P_158, pomniejszenie zaliczek z art. 26eb: wartość 2 (nie). Program tej ulgi nie stosuje.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.xsd import WalidatorXSD

PLIK_XSD = "PIT-4R(13)_v1-0E_schemat.xsd"
PRZESTRZEN_NAZW = "http://crd.gov.pl/wzor/2023/11/07/12978/"
#: Typy wspólne (`TIdentyfikatorOsobyFizycznej2`): dzieci `OsobaFizyczna` idą w tej przestrzeni.
PRZESTRZEN_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"
MIESIECY = 12

_NAZWY_MIESIECY = (
    "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII",
)


@dataclass(frozen=True)
class MiesiacPit4R:
    """Liczby jednego miesiąca roku podatkowego, według miesiąca wypłaty.

    Zaliczki w całych złotych: schemat przyjmuje tylko pełne złote w tych polach
    (`TKwotaCNieujemna`), a program zaokrągla zaliczkę do złotego już w `place.obliczenia`.
    """

    liczba_pracownikow: int
    zaliczka_pracownicy: int
    zaliczka_zlecenie_zarzad: int
    wynagrodzenie_platnika: int


@dataclass(frozen=True)
class PlatnikNiefizyczny:
    """Spółka: w `Podmiot1` idzie `OsobaNiefizyczna` (NIP i pełna nazwa)."""

    nip: str
    pelna_nazwa: str


@dataclass(frozen=True)
class PlatnikFizyczny:
    """JDG z pracownikami: w `Podmiot1` idzie `OsobaFizyczna` (dane z `[podatnik]`)."""

    nip: str
    imie: str
    nazwisko: str
    data_urodzenia: date


Platnik = PlatnikNiefizyczny | PlatnikFizyczny


def _pole_licznika(miesiac: int) -> int:
    return 10 + miesiac - 1 if miesiac <= 6 else 22 + miesiac - 7


def _pole_zaliczki_pracownikow(miesiac: int) -> int:
    return 16 + miesiac - 1 if miesiac <= 6 else 28 + miesiac - 7


def _pole_zaliczki_zlecenia(miesiac: int) -> int:
    return 46 + miesiac - 1


def _pole_sumy(miesiac: int) -> int:
    return 70 + miesiac - 1


def _pole_wiersza_10(miesiac: int) -> int:
    return 122 + miesiac - 1


def _pole_wynagrodzenia(miesiac: int) -> int:
    return 134 + miesiac - 1


def _pole_wiersza_12(miesiac: int) -> int:
    return 146 + miesiac - 1


def _pole_czesci_e(miesiac: int) -> int:
    return 171 + miesiac - 1


def wiersze_formularza(miesiace: Sequence[MiesiacPit4R]) -> dict[int, str]:
    """Pola `P_n` z wartościami tekstowymi, dla 12 miesięcy.

    Suma wierszy 1–4 to pracownicy plus zlecenia i zarząd. Wiersz 10 równa się sumie, bo
    wiersze 6–9 są zerowe. Wiersz 12 to wiersz 10 pomniejszony o wiersz 11 za ten sam miesiąc.
    Część E to wiersz 12 w groszach (`TKwota2`), bez części D, której program nie wypełnia."""
    if len(miesiace) != MIESIECY:
        raise PodatkiError(
            f"PIT-4R wymaga 12 miesięcy, podano {len(miesiace)}.", kod="podatki.pit4r_miesiace"
        )
    pola: dict[int, str] = {}
    for numer, miesiac in enumerate(miesiace, start=1):
        suma = miesiac.zaliczka_pracownicy + miesiac.zaliczka_zlecenie_zarzad
        pola[_pole_licznika(numer)] = str(miesiac.liczba_pracownikow)
        pola[_pole_zaliczki_pracownikow(numer)] = str(miesiac.zaliczka_pracownicy)
        pola[_pole_zaliczki_zlecenia(numer)] = str(miesiac.zaliczka_zlecenie_zarzad)
        pola[_pole_sumy(numer)] = str(suma)
        pola[_pole_wiersza_10(numer)] = str(suma)
        pola[_pole_wynagrodzenia(numer)] = str(miesiac.wynagrodzenie_platnika)
        pola[_pole_wiersza_12(numer)] = str(suma - miesiac.wynagrodzenie_platnika)
        pola[_pole_czesci_e(numer)] = f"{suma - miesiac.wynagrodzenie_platnika:.2f}"
    pola[158] = "2"
    return pola


def _sprawdz_nieujemne(miesiace: Sequence[MiesiacPit4R]) -> None:
    for numer, miesiac in enumerate(miesiace, start=1):
        if miesiac.liczba_pracownikow < 0 or miesiac.zaliczka_pracownicy < 0:
            raise PodatkiError(
                f"Miesiąc {_NAZWY_MIESIECY[numer - 1]}: liczba i zaliczki muszą być nieujemne.",
                kod="podatki.pit4r_kwota",
            )
        suma = miesiac.zaliczka_pracownicy + miesiac.zaliczka_zlecenie_zarzad
        if not 0 <= miesiac.wynagrodzenie_platnika <= suma:
            raise PodatkiError(
                f"Miesiąc {_NAZWY_MIESIECY[numer - 1]}: wynagrodzenie płatnika musi mieścić się "
                "między zerem a pobranym podatkiem tego miesiąca.",
                kod="podatki.pit4r_kwota",
            )


def buduj_xml(
    *,
    rok: int,
    platnik: Platnik,
    kod_urzedu: str,
    miesiace: Sequence[MiesiacPit4R],
    katalog_xsd: Path,
) -> bytes:
    """XML deklaracji PIT-4R za `rok`, zwalidowany XSD PRZED zwróceniem.

    Deterministyczny: brak daty wytworzenia w schemacie, kolejność elementów stała. Cel
    złożenia 1 (złożenie); korekta (CelZlozenia 2) jest poza zakresem programu."""
    _sprawdz_nieujemne(miesiace)
    pola = wiersze_formularza(miesiace)

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{PRZESTRZEN_NAZW}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    def el_etd(parent: etree._Element, nazwa: str, tekst: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{PRZESTRZEN_ETD}}}{nazwa}")
        e.text = tekst
        return e

    root = etree.Element(
        f"{{{PRZESTRZEN_NAZW}}}Deklaracja", nsmap={None: PRZESTRZEN_NAZW, "etd": PRZESTRZEN_ETD}
    )
    naglowek = el(root, "Naglowek")
    el(
        naglowek,
        "KodFormularza",
        "PIT-4R",
        kodSystemowy="PIT-4R (13)",
        kodPodatku="PIT",
        rodzajZobowiazania="P",
        wersjaSchemy="1-0E",
    )
    el(naglowek, "WariantFormularza", "13")
    el(naglowek, "CelZlozenia", "1", poz="P_6")
    el(naglowek, "Rok", str(rok))
    el(naglowek, "KodUrzedu", kod_urzedu)

    podmiot = el(root, "Podmiot1", rola="Płatnik")
    if isinstance(platnik, PlatnikFizyczny):
        osoba = el(podmiot, "OsobaFizyczna")
        el_etd(osoba, "NIP", platnik.nip)
        el_etd(osoba, "ImiePierwsze", platnik.imie)
        el_etd(osoba, "Nazwisko", platnik.nazwisko)
        el_etd(osoba, "DataUrodzenia", platnik.data_urodzenia.isoformat())
    else:
        osoba = el(podmiot, "OsobaNiefizyczna")
        el(osoba, "NIP", platnik.nip)
        el(osoba, "PelnaNazwa", platnik.pelna_nazwa)

    szczegoly = el(root, "PozycjeSzczegolowe")
    for numer in sorted(pola):
        el(szczegoly, f"P_{numer}", pola[numer])

    # Pouczenia: schemat dopuszcza wyłącznie 1 (akceptacja pouczeń). Akceptuje ją osoba,
    # która składa plik; wydruk kontrolny CLI mówi to wprost.
    el(root, "Pouczenia", "1")

    xml = etree.tostring(root, encoding="UTF-8")
    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + xml
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise PodatkiError(
            f"XML PIT-4R za {rok} nie przechodzi schematu {PLIK_XSD} — plik nie powstał:\n  "
            + "\n  ".join(wynik.bledy[:10]),
            kod="podatki.zeznanie_niezgodne_z_schematem",
        )
    return tresc


def wydruk_kontrolny(rok: int, miesiace: Sequence[MiesiacPit4R]) -> str:
    """Tabela do sprawdzenia przed złożeniem: kwoty w tej samej postaci, co w XML."""
    linie = [f"PIT-4R za {rok} r. — wykaz zaliczek według miesięcy wypłaty"]
    linie.append(
        "miesiąc  podatn.  zaliczki etat  zaliczki zlec./zarząd  suma  wynagrodzenie  do wpłaty"
    )
    for numer, miesiac in enumerate(miesiace, start=1):
        suma = miesiac.zaliczka_pracownicy + miesiac.zaliczka_zlecenie_zarzad
        linie.append(
            f"{_NAZWY_MIESIECY[numer - 1]:<8} {miesiac.liczba_pracownikow:>7}  "
            f"{miesiac.zaliczka_pracownicy:>15}  {miesiac.zaliczka_zlecenie_zarzad:>17}  "
            f"{suma:>5}  {miesiac.wynagrodzenie_platnika:>12}  {suma - miesiac.wynagrodzenie_platnika:>9}"
        )
    razem = sum(m.zaliczka_pracownicy + m.zaliczka_zlecenie_zarzad for m in miesiace)
    razem_wynagrodzenie = sum(m.wynagrodzenie_platnika for m in miesiace)
    linie.append(
        f"razem zaliczki za rok: {razem} zł, wynagrodzenie płatnika: {razem_wynagrodzenie} zł, "
        f"do wpłaty: {razem - razem_wynagrodzenie} zł"
    )
    linie.append(
        "Wynagrodzenie płatnika przysługuje tylko przy wpłacie w terminie (art. 28 § 1 Ordynacji "
        "podatkowej); przed złożeniem sprawdź, czy każda wpłata poszła w terminie."
    )
    linie.append(
        "Pouczenie: deklaracja wymaga akceptacji pouczeń przez osobę składającą."
    )
    return "\n".join(linie)


__all__ = [
    "MiesiacPit4R",
    "PlatnikFizyczny",
    "PlatnikNiefizyczny",
    "PLIK_XSD",
    "buduj_xml",
    "wiersze_formularza",
    "wydruk_kontrolny",
]
