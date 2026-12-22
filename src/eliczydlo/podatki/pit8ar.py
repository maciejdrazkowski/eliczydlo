"""PIT-8AR(14): roczna deklaracja płatnika o zryczałtowanym podatku dochodowym (art. 45b ustawy o PIT).

Moduł liczy podatek wiersza i składa XML z liczb, które policzyła i zapisała usługa
(`uslugi.place`). Nie czyta bazy. Stawkę bierze wołający z rejestru reguł, bo to ona niesie
podstawę prawną. Podatek wiersza 14–16 (art. 30a ust. 1 pkt 1–3 ustawy o PIT) zaokrąglany jest
w górę do grosza (art. 63 § 1a Ordynacji podatkowej), a pozostałe wiersze do pełnych złotych
(art. 63 § 1). Plik przechodzi walidację XSD wzoru PRZED zwróceniem.

Program wypełnia tylko wiersze 6 i 14–17 wzoru. Wiersz 6 to ryczałt 12 % od należności z umów
zlecenia i o dzieło do progu (art. 30 ust. 1 pkt 5a ustawy o PIT), a wiersze 14–17 to art. 30a
ust. 1 pkt 1–4 (odsetki od pożyczek, odsetki i dyskonto od papierów wartościowych, odsetki od
środków na rachunku, dywidendy). Wiersze 14 i 17 biorą kwotę z zapisanych odsetek i dywidend
(`uslugi.dywidenda`), a nie z ręcznego wpisu. Pozostałe wiersze wzoru mają własne stawki i podstawy;
dopóki ich nie ma w rejestrze reguł, wpis takiego wiersza jest odmową, a nie pustym polem.

Pola formularza numerowane jak w XSD (`P_n`). Wiersz k ma 12 pól od `P_(10 + 12·(k-1))`, po
jednym na miesiąc wypłaty:
- wiersze 14–16: podatek wiersza za miesiąc, dziesiętny (XSD `TKwota2Nieujemna`),
- wiersze 6 i 17: podatek wiersza za miesiąc, całkowity (XSD `TKwotaCNieujemna`),
- wiersz 36: suma podatku wierszy 1–35 za miesiąc, dziesiętny,
- wiersz 37: wynagrodzenie płatnika z art. 28 Ordynacji podatkowej, całkowite,
- wiersz 38: podatek do przekazania (wiersz 36 minus wiersz 37), dziesiętny, wymagany przez schemat,
- P_466: pomniejszenie z art. 26eb ustawy o PIT, wartość 2 (nie); program tej ulgi nie stosuje,
- E (P_479–P_490): podatek do wpłaty, równy wierszowi 38, dziesiętny.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import NoReturn

from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki.pit4r import Platnik, PlatnikFizyczny, PlatnikNiefizyczny

PLIK_XSD = "PIT-8AR(14)_v1-0E_schemat.xsd"
PRZESTRZEN_NAZW = "http://crd.gov.pl/wzor/2024/10/10/13525/"
#: Typy wspólne (`TIdentyfikatorOsobyFizycznej2`): dzieci `OsobaFizyczna` idą w tej przestrzeni.
PRZESTRZEN_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"
#: Wzór 14 (wyróżnik CRD 13525) stosuje się do dochodów od 1 stycznia 2024 r.; schemat nie przyjmie starszego roku.
ROK_PIERWSZY = 2024
MIESIECY = 12
#: Wiersz 1 wzoru: należności osób bez miejsca zamieszkania w RP z art. 29 ustawy (ryczałt 20 %, pola P_10–P_21,
#: sekcja 1 XSD). Kwotę daje zatwierdzona lista płac z zaliczką ryczałtu, a nie ręczny wpis.
WIERSZ_NIEREZYDENTA = 1
#: Wiersz ryczałtu 12 % od należności z umów zlecenia i o dzieło (art. 30 ust. 1 pkt 5a ustawy o PIT).
#: Jego kwota idzie z zatwierdzonych list płac, a nie z ręcznego wpisu.
WIERSZ_ZLECEN = 6
#: Obsługiwane wiersze wzoru: 1 (art. 29), 6 (art. 30 ust. 1 pkt 5a) i 14–17 (art. 30a ust. 1 pkt 1–4 ustawy o PIT).
WIERSZE = (1, 6, 14, 15, 16, 17)
#: Wiersze z odsetek i dyskonta (art. 30a ust. 1 pkt 1–3): podatek w groszach. Pozostałe wiersze w złotych.
WIERSZE_GROSZOWE = (14, 15, 16)
#: Wiersz odsetek od pożyczek wspólnika (pkt 1) i wiersz dywidend oraz zaliczek (pkt 4). Kwoty biorą się
#: z zapisów `uslugi.dywidenda`, nie z ręcznego wpisu.
WIERSZ_ODSETEK = 14
WIERSZ_DYWIDEND = 17
WIERSZ_SUMY = 36
WIERSZ_WYNAGRODZENIA = 37
WIERSZ_DO_PRZEKAZANIA = 38
POLE_POMNIEJSZENIA = 466
POLE_WPLATY_PIERWSZE = 479

ZLOTO = Decimal("1")
GROSZ = Decimal("0.01")

_NAZWY_MIESIECY = (
    "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII",
)


@dataclass(frozen=True)
class WierszPit8ar:
    """Przychód i zryczałtowany podatek za jeden wiersz PIT-8AR."""

    przychod: Decimal
    stawka: Decimal
    podatek: Decimal


def _sprawdz_wiersz(przychod: Decimal, stawka: Decimal) -> None:
    if przychod < 0:
        raise NieprawidloweDaneError(
            "Przychód w wierszu PIT-8AR jest ujemny.", kod="pit8ar.przychod"
        )
    if not Decimal(0) <= stawka <= Decimal(1):
        raise NieprawidloweDaneError(
            "Stawka zryczałtowanego podatku w PIT-8AR musi być z przedziału 0-1.", kod="pit8ar.stawka"
        )


def wiersz_pit8ar(przychod: Decimal, stawka: Decimal) -> WierszPit8ar:
    """Wiersz PIT-8AR w pełnych złotych: podstawa zaokrąglona do złotych, potem podatek = podstawa × stawka,
    zaokrąglony do złotych (art. 63 § 1 OP). Dotyczy wierszy 1, 6 i 17; odsetki (14–16) idą przez
    `wiersz_pit8ar_grosze`.

    Przychód i stawka nieujemne; stawka większa niż 1 to błąd wpisu. Przykłady:
    przychód 126,32 zł, stawka 19 %: podstawa 126 zł, 126 × 0,19 = 23,94, czyli 24 zł;
    dywidenda 1 002,50 zł, stawka 19 %: podstawa 1 003 zł, 1 003 × 0,19 = 190,57, czyli 191 zł.
    """
    _sprawdz_wiersz(przychod, stawka)
    podstawa = przychod.quantize(ZLOTO, rounding=ROUND_HALF_UP)
    podatek = (podstawa * stawka).quantize(ZLOTO, rounding=ROUND_HALF_UP)
    return WierszPit8ar(przychod=przychod, stawka=stawka, podatek=podatek)


def wiersz_pit8ar_grosze(przychod: Decimal, stawka: Decimal) -> WierszPit8ar:
    """Wiersz z art. 30a ust. 1 pkt 1–3: podatek zaokrąglony w górę do grosza (art. 63 § 1a OP).

    Przykład: odsetki 1 234,56 zł, stawka 19 %: 1 234,56 × 0,19 = 234,5664, czyli 234,57 zł.
    """
    _sprawdz_wiersz(przychod, stawka)
    podatek = (przychod * stawka).quantize(GROSZ, rounding=ROUND_CEILING)
    return WierszPit8ar(przychod=przychod, stawka=stawka, podatek=podatek)


def podatek_wiersza_grosze(wiersz: int, przychod: Decimal, stawka: Decimal) -> int:
    """Podatek wiersza w groszach, zaokrąglony wg przepisu tego wiersza (`WIERSZE_GROSZOWE`)."""
    wynik = wiersz_pit8ar_grosze(przychod, stawka) if wiersz in WIERSZE_GROSZOWE else wiersz_pit8ar(przychod, stawka)
    return int(wynik.podatek * 100)


def odmowa_wystawienia(rodzaj: str, rok: int) -> NoReturn:
    """Odmowa wystawienia PIT-8C: program nie ma jego wzoru na ten rok.

    Składanie tej deklaracji wymaga wzoru wydanego przez organ. Gdy go w programie nie ma,
    program nie zgaduje struktury pliku, tylko mówi, gdzie złożyć: w e-Deklaracjach,
    w formularzu interaktywnym."""
    raise NieprawidloweDaneError(
        f"{rodzaj} za {rok} r. nie powstaje w programie: nie ma tu wzoru tej deklaracji na ten rok "
        "i program nie zgaduje jego struktury. Złóż "
        f"{rodzaj} w e-Deklaracjach, w formularzu interaktywnym (podatki.gov.pl, zakładka e-Deklaracje).",
        kod="pit8.odmowa",
    )


def pole_wiersza(wiersz: int, miesiac: int) -> int:
    """Numer pola `P_n` dla wiersza i miesiąca (1–12): 12 pól na wiersz, od `P_10`."""
    return 10 + 12 * (wiersz - 1) + miesiac - 1


def _sprawdz(podatki: Mapping[int, Sequence[int]], wynagrodzenia: Sequence[int]) -> None:
    if set(podatki) != set(WIERSZE):
        raise PodatkiError(
            f"PIT-8AR wymaga podatków dla wierszy {', '.join(map(str, WIERSZE))}, "
            f"podano {', '.join(map(str, sorted(podatki)))}.",
            kod="podatki.pit8ar_wiersze",
        )
    if len(wynagrodzenia) != MIESIECY or any(len(podatki[w]) != MIESIECY for w in WIERSZE):
        raise PodatkiError(
            "PIT-8AR wymaga 12 miesięcy w każdym wierszu.", kod="podatki.pit8ar_miesiace"
        )
    for w in WIERSZE:
        if any(kwota < 0 for kwota in podatki[w]):
            raise PodatkiError(f"Wiersz {w}: podatek nie może być ujemny.", kod="podatki.pit8ar_kwota")


def _kwota_gr(grosze: int) -> str:
    """Kwota z dwoma miejscami po przecinku, jak w polu dziesiętnym XSD (`TKwota2Nieujemna`)."""
    return f"{grosze // 100}.{grosze % 100:02d}"


def _pole_zl(grosze: int, nazwa: str) -> str:
    """Pole całkowite XSD (`TKwotaCNieujemna`). Grosze w nim to błąd zaokrąglenia, więc odmowa."""
    if grosze % 100:
        raise PodatkiError(
            f"{nazwa}: kwota {_kwota_gr(grosze)} zł nie jest w całych złotych, a pole wymaga całych złotych.",
            kod="podatki.pit8ar_kwota",
        )
    return str(grosze // 100)


def wiersze_formularza(podatki: Mapping[int, Sequence[int]], wynagrodzenia: Sequence[int]) -> dict[int, str]:
    """Pola `P_n` z wartościami tekstowymi dla 12 miesięcy.

    `podatki[wiersz][m]`: podatek wiersza za miesiąc m w groszach. `wynagrodzenia[m]`: wynagrodzenie
    płatnika za miesiąc w pełnych złotych. Wiersz 36 to suma wierszy 1, 6 i 14–17, wiersz 38 to wiersz 36
    minus wynagrodzenie, a część E (podatek do wpłaty) równa się wierszowi 38."""
    _sprawdz(podatki, wynagrodzenia)
    pola: dict[int, str] = {}
    for m in range(1, MIESIECY + 1):
        suma = sum(podatki[w][m - 1] for w in WIERSZE)
        wynagrodzenie = wynagrodzenia[m - 1]
        if not 0 <= wynagrodzenie * 100 <= suma:
            raise PodatkiError(
                f"Miesiąc {_NAZWY_MIESIECY[m - 1]}: wynagrodzenie płatnika musi mieścić się "
                "między zerem a pobranym podatkiem tego miesiąca.",
                kod="podatki.pit8ar_kwota",
            )
        do_przekazania = suma - wynagrodzenie * 100
        for w in WIERSZE:
            kwota = podatki[w][m - 1]
            pola[pole_wiersza(w, m)] = (
                _kwota_gr(kwota) if w in WIERSZE_GROSZOWE else _pole_zl(kwota, f"wiersz {w}, miesiąc {m}")
            )
        pola[pole_wiersza(WIERSZ_SUMY, m)] = _kwota_gr(suma)
        pola[pole_wiersza(WIERSZ_WYNAGRODZENIA, m)] = str(wynagrodzenie)
        pola[pole_wiersza(WIERSZ_DO_PRZEKAZANIA, m)] = _kwota_gr(do_przekazania)
        pola[POLE_WPLATY_PIERWSZE + m - 1] = _kwota_gr(do_przekazania)
    pola[POLE_POMNIEJSZENIA] = "2"
    return pola


def buduj_xml(
    *,
    rok: int,
    platnik: Platnik,
    kod_urzedu: str,
    podatki: Mapping[int, Sequence[int]],
    wynagrodzenia: Sequence[int],
    katalog_xsd: Path,
) -> bytes:
    """XML deklaracji PIT-8AR za `rok`, zwalidowany XSD PRZED zwróceniem.

    `podatki` w groszach, `wynagrodzenia` w pełnych złotych (patrz `wiersze_formularza`).
    Deterministyczny: brak daty wytworzenia w schemacie, kolejność elementów stała. Cel
    złożenia 1 (złożenie); korekta (CelZlozenia 2) jest poza zakresem programu."""
    if rok < ROK_PIERWSZY:
        raise PodatkiError(
            f"PIT-8AR za {rok} r. nie ma wzoru w programie: wzór 14 stosuje się od dochodów 2024 r.",
            kod="podatki.pit8ar_rok",
        )
    pola = wiersze_formularza(podatki, wynagrodzenia)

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
        "PIT-8AR",
        kodSystemowy="PT-8AR (14)",
        kodPodatku="PPR",
        rodzajZobowiazania="P",
        wersjaSchemy="1-0E",
    )
    el(naglowek, "WariantFormularza", "14")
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
    # która składa plik; wydruk kontrolny mówi to wprost.
    el(root, "Pouczenia", "1")

    xml = etree.tostring(root, encoding="UTF-8")
    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + xml
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise PodatkiError(
            f"XML PIT-8AR za {rok} nie przechodzi schematu {PLIK_XSD}, plik nie powstał:\n  "
            + "\n  ".join(wynik.bledy[:10]),
            kod="podatki.zeznanie_niezgodne_z_schematem",
        )
    return tresc


def wydruk_kontrolny(rok: int, podatki: Mapping[int, Sequence[int]], wynagrodzenia: Sequence[int]) -> str:
    """Tabela do sprawdzenia przed złożeniem: kwoty w tej samej postaci, co w XML."""
    _sprawdz(podatki, wynagrodzenia)
    linie = [f"PIT-8AR za {rok} r.: zryczałtowany podatek według miesięcy wypłaty (zł)"]
    linie.append(
        "miesiąc    " + "".join(f"wiersz {w}  " for w in WIERSZE) + "suma  wynagrodzenie  do przekazania"
    )
    razem_podatek = 0
    razem_wynagrodzenie = 0
    for m in range(MIESIECY):
        wiersze = [podatki[w][m] for w in WIERSZE]
        suma = sum(wiersze)
        wynagrodzenie = wynagrodzenia[m]
        linie.append(
            f"{_NAZWY_MIESIECY[m]:<10}"
            + "".join(f"{_kwota_gr(kwota):>8}  " for kwota in wiersze)
            + f"{_kwota_gr(suma):>8}  {wynagrodzenie:>12}  {_kwota_gr(suma - wynagrodzenie * 100):>12}"
        )
        razem_podatek += suma
        razem_wynagrodzenie += wynagrodzenie
    linie.append(
        f"razem: podatek {_kwota_gr(razem_podatek)} zł, wynagrodzenie płatnika {razem_wynagrodzenie} zł, "
        f"do przekazania {_kwota_gr(razem_podatek - razem_wynagrodzenie * 100)} zł"
    )
    linie.append(
        "Wynagrodzenie płatnika przysługuje tylko przy wpłacie w terminie (art. 28 § 1 Ordynacji "
        "podatkowej); przed złożeniem sprawdź, czy każda wpłata poszła w terminie."
    )
    linie.append("Pouczenie: deklaracja wymaga akceptacji pouczeń przez osobę składającą.")
    return "\n".join(linie)


__all__ = [
    "PLIK_XSD",
    "WIERSZ_ODSETEK",
    "WIERSZ_DYWIDEND",
    "WIERSZ_NIEREZYDENTA",
    "WIERSZ_ZLECEN",
    "WIERSZE",
    "WIERSZE_GROSZOWE",
    "WierszPit8ar",
    "buduj_xml",
    "odmowa_wystawienia",
    "pole_wiersza",
    "podatek_wiersza_grosze",
    "wiersz_pit8ar",
    "wiersz_pit8ar_grosze",
    "wiersze_formularza",
    "wydruk_kontrolny",
]
