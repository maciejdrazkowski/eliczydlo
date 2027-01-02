"""Pozycje sprawozdania: układy, strony, wykaz załącznika nr 1, przypisania wzorcowe i polecenia przypisania.

Wykaz to załącznik nr 1 do ustawy o rachunkowości. Kod pozycji to część i oznaczenia z aktu, np. AKT.B.II.3.a.1.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class Uklad(Enum):
    BILANS = auto()
    RZIS_POR = auto()
    RZIS_KALK = auto()


class StronaPrzypisania(Enum):
    WN = auto()
    MA = auto()
    # Jeden wiersz na obie strony. Wyklucza WN i MA tego samego układu.
    OBIE = auto()


class Czesc(Enum):
    AKTYWA = auto()
    PASYWA = auto()
    PRZYCHOD = auto()
    KOSZT = auto()
    # Pozycja wyliczana z innych. Konta jej się nie przypisuje.
    WYNIK = auto()


class ZrodloPrzypisania(Enum):
    WLASNE = auto()
    NADRZEDNE = auto()
    WZORCOWE = auto()
    POLITYKA = auto()
    BRAK = auto()


# Wartość `pozycja` dla rachunku zysków i strat, gdy konto nie wchodzi do tego rachunku (koszty według rodzaju i według miejsca).
POZA = "POZA"


@dataclass(frozen=True, slots=True)
class Pozycja:
    kod: str
    tytul: str
    nadrzedna: str | None
    czesc: Czesc
    # Techniczna pozycja `.9` („pozostałe”) sumuje się, ale nie jest drukowana.
    techniczna: bool


@dataclass(frozen=True, slots=True)
class Przypisanie:
    uklad: Uklad
    strona: StronaPrzypisania
    # Pozycja jest None tylko przy BRAK.
    pozycja: str | None
    pozycja_po_12: str | None
    powiazana: bool
    zrodlo: ZrodloPrzypisania


@dataclass(frozen=True, slots=True)
class KontoPozycje:
    id: int
    numer: str
    nazwa: str
    przypisania: tuple[Przypisanie, ...]


@dataclass(frozen=True, slots=True)
class WierszPozycjiKonta:
    """Jedna para konta i układu w liście. Lista nie zagnieżdża przypisań."""

    konto_id: int
    numer: str
    nazwa: str
    uklad: Uklad
    strona: StronaPrzypisania
    pozycja: str | None
    pozycja_po_12: str | None
    powiazana: bool
    zrodlo: ZrodloPrzypisania


@dataclass(frozen=True, slots=True)
class ListaPozycji:
    wiersze: tuple[WierszPozycjiKonta, ...]


@dataclass(frozen=True, slots=True)
class PokazPozycje:
    dzien: date
    tylko_bez_pozycji: bool


@dataclass(frozen=True, slots=True)
class PrzypiszKonto:
    konto_id: int
    uklad: Uklad
    strona: StronaPrzypisania
    pozycja: str
    pozycja_po_12: str | None
    powiazana: bool


@dataclass(frozen=True, slots=True)
class WycofajPrzypisanie:
    konto_id: int
    uklad: Uklad
    strona: StronaPrzypisania


_CZESC_POR = {
    "A": Czesc.PRZYCHOD,
    "B": Czesc.KOSZT,
    "C": Czesc.WYNIK,
    "D": Czesc.PRZYCHOD,
    "E": Czesc.KOSZT,
    "F": Czesc.WYNIK,
    "G": Czesc.PRZYCHOD,
    "H": Czesc.KOSZT,
    "I": Czesc.WYNIK,
    "J": Czesc.KOSZT,
    "K": Czesc.KOSZT,
    "L": Czesc.WYNIK,
}

_CZESC_KAL = {
    "A": Czesc.PRZYCHOD,
    "B": Czesc.KOSZT,
    "C": Czesc.WYNIK,
    "D": Czesc.KOSZT,
    "E": Czesc.KOSZT,
    "F": Czesc.WYNIK,
    "G": Czesc.PRZYCHOD,
    "H": Czesc.KOSZT,
    "I": Czesc.WYNIK,
    "J": Czesc.PRZYCHOD,
    "K": Czesc.KOSZT,
    "L": Czesc.WYNIK,
    "M": Czesc.KOSZT,
    "N": Czesc.KOSZT,
    "O": Czesc.WYNIK,
}

_ZAANGAZOWANIE = "W jednostkach, w których jednostka posiada zaangażowanie w kapitale"
_DLUGOTERMINOWE_AKTYWA = ("Udziały lub akcje", "Inne papiery wartościowe", "Udzielone pożyczki", "Inne długoterminowe aktywa finansowe")
_KROTKOTERMINOWE_AKTYWA = ("Udziały lub akcje", "Inne papiery wartościowe", "Udzielone pożyczki", "Inne krótkoterminowe aktywa finansowe")


def _tiretowe(prefiks: str, tytuly: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    return tuple((f"{prefiks}.{numer}", tytul) for numer, tytul in enumerate(tytuly, start=1))


def _dywidendy(prefiks: str) -> tuple[tuple[str, str], ...]:
    return (
        (f"{prefiks}.I", "Dywidendy i udziały w zyskach"),
        (f"{prefiks}.I.a", "Od jednostek powiązanych"),
        (f"{prefiks}.I.a.1", _ZAANGAZOWANIE),
        (f"{prefiks}.I.a.9", "Pozostałe"),
        (f"{prefiks}.I.b", "Od pozostałych jednostek"),
        (f"{prefiks}.I.b.1", _ZAANGAZOWANIE),
        (f"{prefiks}.I.b.9", "Pozostałe"),
    )


def _przychody_finansowe(prefiks: str) -> tuple[tuple[str, str], ...]:
    return (
        (f"{prefiks}", "Przychody finansowe"),
        *_dywidendy(prefiks),
        (f"{prefiks}.II", "Odsetki"),
        (f"{prefiks}.III", "Zysk z tytułu rozchodu aktywów finansowych"),
        (f"{prefiks}.IV", "Aktualizacja wartości aktywów finansowych"),
        (f"{prefiks}.V", "Inne"),
    )


def _pozostale_przychody(prefiks: str) -> tuple[tuple[str, str], ...]:
    return (
        (f"{prefiks}", "Pozostałe przychody operacyjne"),
        (f"{prefiks}.I", "Zysk z tytułu rozchodu niefinansowych aktywów trwałych"),
        (f"{prefiks}.II", "Dotacje"),
        (f"{prefiks}.III", "Aktualizacja wartości aktywów niefinansowych"),
        (f"{prefiks}.IV", "Inne przychody operacyjne"),
    )


def _pozostale_koszty(prefiks: str) -> tuple[tuple[str, str], ...]:
    return (
        (f"{prefiks}", "Pozostałe koszty operacyjne"),
        (f"{prefiks}.I", "Strata z tytułu rozchodu niefinansowych aktywów trwałych"),
        (f"{prefiks}.II", "Aktualizacja wartości aktywów niefinansowych"),
        (f"{prefiks}.III", "Inne koszty operacyjne"),
    )


def _koszty_finansowe(prefiks: str) -> tuple[tuple[str, str], ...]:
    return (
        (f"{prefiks}", "Koszty finansowe"),
        (f"{prefiks}.I", "Odsetki"),
        (f"{prefiks}.II", "Strata z tytułu rozchodu aktywów finansowych"),
        (f"{prefiks}.III", "Aktualizacja wartości aktywów finansowych"),
        (f"{prefiks}.IV", "Inne"),
    )


_AKTYWA: tuple[tuple[str, str], ...] = (
    ("AKT.A", "Aktywa trwałe"),
    ("AKT.A.I", "Wartości niematerialne i prawne"),
    ("AKT.A.I.1", "Koszty zakończonych prac rozwojowych"),
    ("AKT.A.I.2", "Wartość firmy"),
    ("AKT.A.I.3", "Inne wartości niematerialne i prawne"),
    ("AKT.A.I.4", "Zaliczki na wartości niematerialne i prawne"),
    ("AKT.A.II", "Rzeczowe aktywa trwałe"),
    ("AKT.A.II.1", "Środki trwałe"),
    ("AKT.A.II.1.a", "Grunty, w tym prawo użytkowania wieczystego gruntu"),
    ("AKT.A.II.1.b", "Budynki, lokale, prawa do lokali i obiekty inżynierii lądowej i wodnej"),
    ("AKT.A.II.1.c", "Urządzenia techniczne i maszyny"),
    ("AKT.A.II.1.d", "Środki transportu"),
    ("AKT.A.II.1.e", "Inne środki trwałe"),
    ("AKT.A.II.2", "Środki trwałe w budowie"),
    ("AKT.A.II.3", "Zaliczki na środki trwałe w budowie"),
    ("AKT.A.III", "Należności długoterminowe"),
    ("AKT.A.III.1", "Od jednostek powiązanych"),
    ("AKT.A.III.2", "Od pozostałych jednostek, w których jednostka posiada zaangażowanie w kapitale"),
    ("AKT.A.III.3", "Od pozostałych jednostek"),
    ("AKT.A.IV", "Inwestycje długoterminowe"),
    ("AKT.A.IV.1", "Nieruchomości"),
    ("AKT.A.IV.2", "Wartości niematerialne i prawne"),
    ("AKT.A.IV.3", "Długoterminowe aktywa finansowe"),
    ("AKT.A.IV.3.a", "W jednostkach powiązanych"),
    *_tiretowe("AKT.A.IV.3.a", _DLUGOTERMINOWE_AKTYWA),
    ("AKT.A.IV.3.b", "W pozostałych jednostkach, w których jednostka posiada zaangażowanie w kapitale"),
    *_tiretowe("AKT.A.IV.3.b", _DLUGOTERMINOWE_AKTYWA),
    ("AKT.A.IV.3.c", "W pozostałych jednostkach"),
    *_tiretowe("AKT.A.IV.3.c", _DLUGOTERMINOWE_AKTYWA),
    ("AKT.A.IV.4", "Inne inwestycje długoterminowe"),
    ("AKT.A.V", "Długoterminowe rozliczenia międzyokresowe"),
    ("AKT.A.V.1", "Aktywa z tytułu odroczonego podatku dochodowego"),
    ("AKT.A.V.2", "Inne rozliczenia międzyokresowe"),
    ("AKT.B", "Aktywa obrotowe"),
    ("AKT.B.I", "Zapasy"),
    ("AKT.B.I.1", "Materiały"),
    ("AKT.B.I.2", "Półprodukty i produkty w toku"),
    ("AKT.B.I.3", "Produkty gotowe"),
    ("AKT.B.I.4", "Towary"),
    ("AKT.B.I.5", "Zaliczki na dostawy i usługi"),
    ("AKT.B.II", "Należności krótkoterminowe"),
    ("AKT.B.II.1", "Od jednostek powiązanych"),
    ("AKT.B.II.1.a", "Z tytułu dostaw i usług"),
    ("AKT.B.II.1.a.1", "O okresie spłaty do 12 miesięcy"),
    ("AKT.B.II.1.a.2", "O okresie spłaty powyżej 12 miesięcy"),
    ("AKT.B.II.1.b", "Inne"),
    ("AKT.B.II.2", "Od pozostałych jednostek, w których jednostka posiada zaangażowanie w kapitale"),
    ("AKT.B.II.2.a", "Z tytułu dostaw i usług"),
    ("AKT.B.II.2.a.1", "O okresie spłaty do 12 miesięcy"),
    ("AKT.B.II.2.a.2", "O okresie spłaty powyżej 12 miesięcy"),
    ("AKT.B.II.2.b", "Inne"),
    ("AKT.B.II.3", "Od pozostałych jednostek"),
    ("AKT.B.II.3.a", "Z tytułu dostaw i usług"),
    ("AKT.B.II.3.a.1", "O okresie spłaty do 12 miesięcy"),
    ("AKT.B.II.3.a.2", "O okresie spłaty powyżej 12 miesięcy"),
    ("AKT.B.II.3.b", "Z tytułu podatków, dotacji, ceł, ubezpieczeń społecznych i zdrowotnych oraz innych tytułów publicznoprawnych"),
    ("AKT.B.II.3.c", "Inne"),
    ("AKT.B.II.3.d", "Dochodzone na drodze sądowej"),
    ("AKT.B.III", "Inwestycje krótkoterminowe"),
    ("AKT.B.III.1", "Krótkoterminowe aktywa finansowe"),
    ("AKT.B.III.1.a", "W jednostkach powiązanych"),
    *_tiretowe("AKT.B.III.1.a", _KROTKOTERMINOWE_AKTYWA),
    ("AKT.B.III.1.b", "W pozostałych jednostkach"),
    *_tiretowe("AKT.B.III.1.b", _KROTKOTERMINOWE_AKTYWA),
    ("AKT.B.III.1.c", "Środki pieniężne i inne aktywa pieniężne"),
    ("AKT.B.III.1.c.1", "Środki pieniężne w kasie i na rachunkach"),
    ("AKT.B.III.1.c.2", "Inne środki pieniężne"),
    ("AKT.B.III.1.c.3", "Inne aktywa pieniężne"),
    ("AKT.B.III.2", "Inne inwestycje krótkoterminowe"),
    ("AKT.B.IV", "Krótkoterminowe rozliczenia międzyokresowe"),
    ("AKT.C", "Należne wpłaty na kapitał (fundusz) podstawowy"),
    ("AKT.D", "Udziały (akcje) własne"),
)

_PASYWA: tuple[tuple[str, str], ...] = (
    ("PAS.A", "Kapitał (fundusz) własny"),
    ("PAS.A.I", "Kapitał (fundusz) podstawowy"),
    ("PAS.A.II", "Kapitał (fundusz) zapasowy"),
    ("PAS.A.II.1", "Nadwyżka wartości sprzedaży nad wartością nominalną udziałów"),
    ("PAS.A.II.9", "Pozostałe"),
    ("PAS.A.III", "Kapitał (fundusz) z aktualizacji wyceny"),
    ("PAS.A.III.1", "Z tytułu aktualizacji wartości godziwej"),
    ("PAS.A.III.9", "Pozostałe"),
    ("PAS.A.IV", "Pozostałe kapitały rezerwowe"),
    ("PAS.A.IV.1", "Tworzone zgodnie z umową (statutem) spółki"),
    ("PAS.A.IV.2", "Na udziały (akcje) własne"),
    ("PAS.A.IV.9", "Pozostałe"),
    ("PAS.A.V", "Zysk (strata) z lat ubiegłych"),
    ("PAS.A.VI", "Zysk (strata) netto"),
    ("PAS.A.VII", "Odpisy z zysku netto w ciągu roku obrotowego"),
    ("PAS.B", "Zobowiązania i rezerwy na zobowiązania"),
    ("PAS.B.I", "Rezerwy"),
    ("PAS.B.I.1", "Z tytułu odroczonego podatku dochodowego"),
    ("PAS.B.I.2", "Na świadczenia emerytalne i podobne"),
    ("PAS.B.I.2.1", "Długoterminowe"),
    ("PAS.B.I.2.2", "Krótkoterminowe"),
    ("PAS.B.I.3", "Pozostałe rezerwy"),
    ("PAS.B.I.3.1", "Długoterminowe"),
    ("PAS.B.I.3.2", "Krótkoterminowe"),
    ("PAS.B.II", "Zobowiązania długoterminowe"),
    ("PAS.B.II.1", "Wobec jednostek powiązanych"),
    ("PAS.B.II.2", "Wobec pozostałych jednostek, w których jednostka posiada zaangażowanie w kapitale"),
    ("PAS.B.II.3", "Wobec pozostałych jednostek"),
    ("PAS.B.II.3.a", "Kredyty i pożyczki"),
    ("PAS.B.II.3.b", "Z tytułu emisji dłużnych papierów wartościowych"),
    ("PAS.B.II.3.c", "Inne zobowiązania finansowe"),
    ("PAS.B.II.3.d", "Zobowiązania wekslowe"),
    ("PAS.B.II.3.e", "Inne"),
    ("PAS.B.III", "Zobowiązania krótkoterminowe"),
    ("PAS.B.III.1", "Wobec jednostek powiązanych"),
    ("PAS.B.III.1.a", "Z tytułu dostaw i usług"),
    ("PAS.B.III.1.a.1", "O okresie wymagalności do 12 miesięcy"),
    ("PAS.B.III.1.a.2", "O okresie wymagalności powyżej 12 miesięcy"),
    ("PAS.B.III.1.b", "Inne"),
    ("PAS.B.III.2", "Wobec pozostałych jednostek, w których jednostka posiada zaangażowanie w kapitale"),
    ("PAS.B.III.2.a", "Z tytułu dostaw i usług"),
    ("PAS.B.III.2.a.1", "O okresie wymagalności do 12 miesięcy"),
    ("PAS.B.III.2.a.2", "O okresie wymagalności powyżej 12 miesięcy"),
    ("PAS.B.III.2.b", "Inne"),
    ("PAS.B.III.3", "Wobec pozostałych jednostek"),
    ("PAS.B.III.3.a", "Kredyty i pożyczki"),
    ("PAS.B.III.3.b", "Z tytułu emisji dłużnych papierów wartościowych"),
    ("PAS.B.III.3.c", "Inne zobowiązania finansowe"),
    ("PAS.B.III.3.d", "Z tytułu dostaw i usług"),
    ("PAS.B.III.3.d.1", "O okresie wymagalności do 12 miesięcy"),
    ("PAS.B.III.3.d.2", "O okresie wymagalności powyżej 12 miesięcy"),
    ("PAS.B.III.3.e", "Zaliczki otrzymane na dostawy i usługi"),
    ("PAS.B.III.3.f", "Zobowiązania wekslowe"),
    ("PAS.B.III.3.g", "Z tytułu podatków, ceł, ubezpieczeń społecznych i zdrowotnych oraz innych tytułów publicznoprawnych"),
    ("PAS.B.III.3.h", "Z tytułu wynagrodzeń"),
    ("PAS.B.III.3.i", "Inne"),
    ("PAS.B.III.4", "Fundusze specjalne"),
    ("PAS.B.IV", "Rozliczenia międzyokresowe"),
    ("PAS.B.IV.1", "Ujemna wartość firmy"),
    ("PAS.B.IV.2", "Inne rozliczenia międzyokresowe"),
    ("PAS.B.IV.2.1", "Długoterminowe"),
    ("PAS.B.IV.2.2", "Krótkoterminowe"),
)

_POR: tuple[tuple[str, str], ...] = (
    ("POR.A", "Przychody netto ze sprzedaży i zrównane z nimi"),
    ("POR.A.I", "Przychody netto ze sprzedaży produktów"),
    ("POR.A.II", "Zmiana stanu produktów"),
    ("POR.A.III", "Koszt wytworzenia produktów na własne potrzeby jednostki"),
    ("POR.A.IV", "Przychody netto ze sprzedaży towarów"),
    ("POR.B", "Koszty działalności operacyjnej"),
    ("POR.B.I", "Amortyzacja"),
    ("POR.B.II", "Zużycie materiałów i energii"),
    ("POR.B.III", "Usługi obce"),
    ("POR.B.IV", "Podatki i opłaty"),
    ("POR.B.IV.1", "Podatek akcyzowy"),
    ("POR.B.IV.9", "Pozostałe"),
    ("POR.B.V", "Wynagrodzenia"),
    ("POR.B.VI", "Ubezpieczenia społeczne i inne świadczenia"),
    ("POR.B.VI.1", "Emerytalne"),
    ("POR.B.VI.9", "Pozostałe"),
    ("POR.B.VII", "Pozostałe koszty rodzajowe"),
    ("POR.B.VIII", "Wartość sprzedanych towarów"),
    ("POR.C", "Zysk (strata) ze sprzedaży"),
    *_pozostale_przychody("POR.D"),
    *_pozostale_koszty("POR.E"),
    ("POR.F", "Zysk (strata) z działalności operacyjnej"),
    *_przychody_finansowe("POR.G"),
    *_koszty_finansowe("POR.H"),
    ("POR.I", "Zysk (strata) brutto"),
    ("POR.J", "Podatek dochodowy"),
    ("POR.K", "Pozostałe obowiązkowe zmniejszenia zysku (zwiększenia straty)"),
    ("POR.L", "Zysk (strata) netto"),
)

_KAL: tuple[tuple[str, str], ...] = (
    ("KAL.A", "Przychody netto ze sprzedaży"),
    ("KAL.A.I", "Produktów"),
    ("KAL.A.II", "Towarów"),
    ("KAL.B", "Koszty sprzedanych produktów i towarów"),
    ("KAL.B.I", "Koszt wytworzenia sprzedanych produktów"),
    ("KAL.B.II", "Wartość sprzedanych towarów"),
    ("KAL.C", "Zysk (strata) brutto ze sprzedaży"),
    ("KAL.D", "Koszty sprzedaży"),
    ("KAL.E", "Koszty ogólnego zarządu"),
    ("KAL.F", "Zysk (strata) ze sprzedaży"),
    *_pozostale_przychody("KAL.G"),
    *_pozostale_koszty("KAL.H"),
    ("KAL.I", "Zysk (strata) z działalności operacyjnej"),
    *_przychody_finansowe("KAL.J"),
    *_koszty_finansowe("KAL.K"),
    ("KAL.L", "Zysk (strata) brutto"),
    ("KAL.M", "Podatek dochodowy"),
    ("KAL.N", "Pozostałe obowiązkowe zmniejszenia zysku"),
    ("KAL.O", "Zysk (strata) netto"),
)

_WYKAZ: tuple[tuple[str, str], ...] = (*_AKTYWA, *_PASYWA, *_POR, *_KAL)


def _czesc(kod: str) -> Czesc:
    czlony = kod.split(".")
    if czlony[0] == "AKT":
        return Czesc.AKTYWA
    if kod == "PAS.A.VI":
        return Czesc.WYNIK
    if czlony[0] == "PAS":
        return Czesc.PASYWA
    litera = czlony[1]
    if czlony[0] == "POR":
        return _CZESC_POR[litera]
    return _CZESC_KAL[litera]


_KODY = frozenset(kod for kod, _ in _WYKAZ)


def _nadrzedna(kod: str) -> str | None:
    rodzic = kod.rsplit(".", 1)[0]
    return rodzic if rodzic in _KODY else None


POZYCJE: tuple[Pozycja, ...] = tuple(
    Pozycja(kod=kod, tytul=tytul, nadrzedna=_nadrzedna(kod), czesc=_czesc(kod), techniczna=kod.endswith(".9"))
    for kod, tytul in _WYKAZ
)

# Pozycje, które są sumą składowych. Przypisać konto można tylko do składowej, więc mają własny odmowny kod.
POZYCJE_NADRZEDNE: frozenset[str] = frozenset(p.nadrzedna for p in POZYCJE if p.nadrzedna is not None)

# Podział na 12 miesięcy mają tylko należności i zobowiązania z dostaw i usług. Pozycja z podziałem to „1”, a „2” jest jej parą.
POZYCJE_Z_PODZIALEM_NA_12: frozenset[str] = frozenset(
    {
        "AKT.B.II.1.a.1",
        "AKT.B.II.2.a.1",
        "AKT.B.II.3.a.1",
        "PAS.B.III.1.a.1",
        "PAS.B.III.2.a.1",
        "PAS.B.III.3.d.1",
    }
)


@dataclass(frozen=True, slots=True)
class WzorzecBilansu:
    """Pozycje wzorcowe dla Wn i Ma. `po_12_*` dołącza parę „2” do pozycji z podziałem na 12 miesięcy."""

    wn: str
    ma: str
    po_12_wn: bool = False
    po_12_ma: bool = False


# Klucz to numer konta albo najbliższego konta nadrzędnego z tabeli. Konta bez wpisu (np. 840) wskazuje użytkownik.
WZORCE_BILANSU: dict[str, WzorzecBilansu] = {
    "010": WzorzecBilansu("AKT.A.II.1", "AKT.A.II.1"),
    "070": WzorzecBilansu("AKT.A.II.1", "AKT.A.II.1"),
    "020": WzorzecBilansu("AKT.A.I.3", "AKT.A.I.3"),
    "075": WzorzecBilansu("AKT.A.I.3", "AKT.A.I.3"),
    "030": WzorzecBilansu("AKT.A.IV.3", "AKT.A.IV.3"),
    "080": WzorzecBilansu("AKT.A.II.2", "AKT.A.II.2"),
    "100": WzorzecBilansu("AKT.B.III.1.c.1", "PAS.B.III.3.a"),
    "130": WzorzecBilansu("AKT.B.III.1.c.1", "PAS.B.III.3.a"),
    "131": WzorzecBilansu("AKT.B.III.1.c.1", "PAS.B.III.3.a"),
    "138": WzorzecBilansu("AKT.B.II.3.c", "PAS.B.III.3.a"),
    "139": WzorzecBilansu("AKT.B.II.3.c", "PAS.B.II.3.a"),
    "149": WzorzecBilansu("AKT.B.III.1.c.2", "PAS.B.III.3.i"),
    "200": WzorzecBilansu("AKT.B.II.3.a.1", "PAS.B.III.3.i", po_12_wn=True),
    "201": WzorzecBilansu("AKT.B.II.3.c", "PAS.B.III.3.e"),
    "210": WzorzecBilansu("AKT.B.II.3.c", "PAS.B.III.3.d.1", po_12_ma=True),
    **{str(numer): WzorzecBilansu("AKT.B.II.3.b", "PAS.B.III.3.g") for numer in range(220, 226)},
    "230": WzorzecBilansu("AKT.B.II.3.c", "PAS.B.III.3.h"),
    "240": WzorzecBilansu("AKT.B.II.3.c", "PAS.B.III.3.i"),
    "245": WzorzecBilansu("AKT.B.II.3.c", "PAS.B.III.3.i"),
    "246": WzorzecBilansu("AKT.C", "AKT.C"),
    "300": WzorzecBilansu("AKT.B.I.4", "PAS.B.III.3.d.1"),
    "310": WzorzecBilansu("AKT.B.I.1", "AKT.B.I.1"),
    "330": WzorzecBilansu("AKT.B.I.4", "AKT.B.I.4"),
    "640": WzorzecBilansu("AKT.B.IV", "AKT.B.IV"),
    "645": WzorzecBilansu("PAS.B.IV.2.2", "PAS.B.IV.2.2"),
    "800": WzorzecBilansu("PAS.A.I", "PAS.A.I"),
    "801": WzorzecBilansu("PAS.A.II.9", "PAS.A.II.9"),
    "802": WzorzecBilansu("PAS.A.IV.9", "PAS.A.IV.9"),
    "820": WzorzecBilansu("PAS.A.V", "PAS.A.V"),
    "860": WzorzecBilansu("PAS.A.V", "PAS.A.V"),
    "821": WzorzecBilansu("PAS.A.VII", "PAS.A.VII"),
}

# Konta rachunku zysków i strat według rodzaju (POR) i według kalkulacyjnego (KAL). Obie strony dostają tę samą pozycję.
WZORCE_POR: dict[str, str] = {
    "400": "POR.B.I",
    "401": "POR.B.II",
    "402": "POR.B.III",
    "403": "POR.B.IV.9",
    "404": "POR.B.V",
    "405": "POR.B.VI",
    "409": "POR.B.VII",
    "700": "POR.A.I",
    "701": "POR.A.IV",
    "730": "POR.B.VIII",
    "750": "POR.G.V",
    "755": "POR.H.IV",
    "760": "POR.D.IV",
    "765": "POR.E.III",
    "870": "POR.J",
}

WZORCE_KAL: dict[str, str] = {
    "700": "KAL.A.I",
    "701": "KAL.A.II",
    "730": "KAL.B.II",
    "750": "KAL.J.V",
    "755": "KAL.K.IV",
    "760": "KAL.G.IV",
    "765": "KAL.H.III",
    "870": "KAL.M",
}

# Konto emerytalne z polityki idzie do tej pozycji, a inne analityki 405 do drugiej.
POR_EMERYTALNE = "POR.B.VI.1"
POR_POZOSTALE_405 = "POR.B.VI.9"
