"""Układ sprawozdania: salda jednej kolumny, wiersze załączników nr 1, 4 i 5 oraz nazwy elementów XML.

Składnik wiersza to kod pozycji załącznika nr 1 (np. `POR.A.I`), klucz innego wiersza zał. 4 albo 5 (`zal4_por_a`)
albo `powiazane:<kod>`, czyli suma kont jednostek powiązanych w tej pozycji. Minus przed składnikiem odejmuje go.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi.dane_polityka import WariantRzis, ZalacznikSprawozdania
from eliczydlo.moduly.ksiegi.dane_pozycje import POZYCJE


@dataclass(frozen=True, slots=True)
class SaldoPozycji:
    # bilans: jedna strona salda na dzień; RZiS: obroty okresu bez przeniesienia wyniku. termin None = nie dotyczy albo nieznany
    konto: str
    pozycja: str
    wn: Decimal
    ma: Decimal
    wystapilo: bool
    termin: date | None
    pozycja_po_12: str | None
    powiazana: bool


@dataclass(frozen=True, slots=True)
class Kolumna:
    dzien: date
    salda: tuple[SaldoPozycji, ...]


@dataclass(frozen=True, slots=True)
class DaneUkladu:
    zalacznik: ZalacznikSprawozdania
    # Polityka na ostatni dzień okresu
    wariant: WariantRzis
    biezacy: Kolumna
    # None = firma nie miała poprzedniego roku ksiąg
    poprzedni: Kolumna | None


@dataclass(frozen=True, slots=True)
class OpisWiersza:
    klucz: str
    oznaczenie: str
    tytul: str
    poziom: int
    skladniki: tuple[str, ...]
    # None przy zał. 1, bo jego wydruk nie wchodzi do pliku XML
    element_xml: str | None


# Pozycje zał. 1, które mają wiersz „od jednostek powiązanych” obliczany z kont z `powiazana`.
_POWIAZANE = ("POR.A", "KAL.A", "KAL.B", "POR.G.II", "POR.G.III", "KAL.J.II", "KAL.J.III")


def klucz_pozycji(kod: str) -> str:
    return kod.lower().replace(".", "_")


def _element(prefiks: str | None, oznaczenie: str) -> str:
    nazwa = oznaczenie.replace(".", "_").upper()
    return nazwa if prefiks is None else f"{prefiks}_{nazwa}"


def _glowny(zal: int, czesc: str, oznaczenie: str, tytul: str, skladniki: tuple[str, ...], prefiks: str | None) -> OpisWiersza:
    return OpisWiersza(
        klucz=f"zal{zal}_{czesc}_{oznaczenie.lower().replace('.', '_')}",
        oznaczenie=oznaczenie,
        tytul=tytul,
        poziom=1,
        skladniki=skladniki,
        element_xml=_element(prefiks, oznaczenie),
    )


def _pod(zal: int, czesc: str, oznaczenie: str, tytul: str, skladniki: tuple[str, ...], prefiks: str | None, poziom: int = 2) -> OpisWiersza:
    # Wiersz „w tym” albo podpozycja: klucz idzie od oznaczenia wiersza, a nie od sumy, żeby nie zderzył się z sumą główną.
    return OpisWiersza(
        klucz=f"zal{zal}_{czesc}_{oznaczenie.lower().replace('.', '_')}",
        oznaczenie=oznaczenie,
        tytul=tytul,
        poziom=poziom,
        skladniki=skladniki,
        element_xml=_element(prefiks, oznaczenie),
    )


def _zal1(kod: str, tytul: str, poziom: int) -> OpisWiersza:
    return OpisWiersza(klucz=klucz_pozycji(kod), oznaczenie=kod, tytul=tytul, poziom=poziom, skladniki=(kod,), element_xml=None)


def _powiazane(kod: str) -> OpisWiersza:
    return OpisWiersza(
        klucz=f"{klucz_pozycji(kod)}_powiazane",
        oznaczenie=kod,
        tytul="od jednostek powiązanych",
        poziom=kod.count(".") + 1,
        skladniki=(f"powiazane:{kod}",),
        element_xml=None,
    )


_ZAL1_POR = tuple(
    [_zal1(p.kod, p.tytul, p.kod.count(".")) for p in POZYCJE if not p.techniczna and (p.kod.startswith("AKT.") or p.kod.startswith("PAS.") or p.kod.startswith("POR."))]
    + [_powiazane(kod) for kod in _POWIAZANE if kod.startswith("POR.")]
)
_ZAL1_KAL = tuple(
    [_zal1(p.kod, p.tytul, p.kod.count(".")) for p in POZYCJE if not p.techniczna and (p.kod.startswith("AKT.") or p.kod.startswith("PAS.") or p.kod.startswith("KAL."))]
    + [_powiazane(kod) for kod in _POWIAZANE if kod.startswith("KAL.")]
)

_ZAL5_BILANS_AKTYWA = (
    _glowny(5, "akt", "A.I", "Wartości niematerialne i prawne", ("AKT.A.I",), "Aktywa"),
    _glowny(5, "akt", "A.II", "Rzeczowe aktywa trwałe", ("AKT.A.II",), "Aktywa"),
    _pod(5, "akt", "A.II.1", "Środki trwałe", ("AKT.A.II.1",), "Aktywa"),
    _pod(5, "akt", "A.II.2", "Środki trwałe w budowie", ("AKT.A.II.2",), "Aktywa"),
    _glowny(5, "akt", "A.III", "Należności długoterminowe", ("AKT.A.III",), "Aktywa"),
    _glowny(5, "akt", "A.IV", "Długoterminowe aktywa finansowe", ("AKT.A.IV",), "Aktywa"),
    _pod(5, "akt", "A.IV.1", "Nieruchomości", ("AKT.A.IV.1",), "Aktywa"),
    _pod(5, "akt", "A.IV.3", "Długoterminowe aktywa finansowe", ("AKT.A.IV.3",), "Aktywa"),
    _glowny(5, "akt", "A.V", "Długoterminowe rozliczenia międzyokresowe", ("AKT.A.V",), "Aktywa"),
    _glowny(5, "akt", "B.I", "Zapasy", ("AKT.B.I",), "Aktywa"),
    _glowny(5, "akt", "B.II", "Należności krótkoterminowe", ("AKT.B.II",), "Aktywa"),
    _pod(5, "akt", "B.II.a", "Z tytułu dostaw i usług", ("AKT.B.II.1.a", "AKT.B.II.2.a", "AKT.B.II.3.a"), "Aktywa"),
    _pod(5, "akt", "B.II.a.1", "Do 12 miesięcy", ("AKT.B.II.1.a.1", "AKT.B.II.2.a.1", "AKT.B.II.3.a.1"), "Aktywa", 3),
    _pod(5, "akt", "B.II.a.2", "Powyżej 12 miesięcy", ("AKT.B.II.1.a.2", "AKT.B.II.2.a.2", "AKT.B.II.3.a.2"), "Aktywa", 3),
    _glowny(5, "akt", "B.III", "Inwestycje krótkoterminowe", ("AKT.B.III",), "Aktywa"),
    _pod(5, "akt", "B.III.a", "Krótkoterminowe aktywa finansowe", ("AKT.B.III.1",), "Aktywa"),
    _pod(5, "akt", "B.III.c.1", "Środki pieniężne w kasie i na rachunkach", ("AKT.B.III.1.c.1",), "Aktywa"),
    _glowny(5, "akt", "B.IV", "Krótkoterminowe rozliczenia międzyokresowe", ("AKT.B.IV",), "Aktywa"),
    _glowny(5, "akt", "C", "Należne wpłaty na kapitał (fundusz) podstawowy", ("AKT.C",), "Aktywa"),
    _glowny(5, "akt", "D", "Udziały (akcje) własne", ("AKT.D",), "Aktywa"),
)

_ZAL5_BILANS_PASYWA = (
    _glowny(5, "pas", "A.I", "Kapitał (fundusz) podstawowy", ("PAS.A.I",), "Pasywa"),
    _glowny(5, "pas", "A.II", "Kapitał (fundusz) zapasowy", ("PAS.A.II",), "Pasywa"),
    _pod(5, "pas", "A.II.1", "Nadwyżka wartości sprzedaży nad wartością nominalną", ("PAS.A.II.1",), "Pasywa"),
    _glowny(5, "pas", "A.III", "Kapitał (fundusz) z aktualizacji wyceny", ("PAS.A.III",), "Pasywa"),
    _pod(5, "pas", "A.III.1", "Nadwyżka z aktualizacji wyceny", ("PAS.A.III.1",), "Pasywa"),
    _glowny(5, "pas", "A.IV", "Pozostałe kapitały (fundusze) rezerwowe", ("PAS.A.IV",), "Pasywa"),
    _glowny(5, "pas", "A.V", "Zysk (strata) z lat ubiegłych", ("PAS.A.V",), "Pasywa"),
    _glowny(5, "pas", "A.VI", "Zysk (strata) netto", ("PAS.A.VI",), "Pasywa"),
    _glowny(5, "pas", "A.VII", "Odpisy z zysku netto w ciągu roku obrotowego", ("PAS.A.VII",), "Pasywa"),
    _glowny(5, "pas", "B.I", "Rezerwy na zobowiązania", ("PAS.B.I",), "Pasywa"),
    _pod(5, "pas", "B.I.2", "Emerytalne i podobne", ("PAS.B.I.2",), "Pasywa"),
    _glowny(5, "pas", "B.II", "Zobowiązania i fundusze specjalne", ("PAS.B.II",), "Pasywa"),
    _pod(5, "pas", "B.II.3.a", "Kredyty i pożyczki", ("PAS.B.II.3.a",), "Pasywa"),
    _glowny(5, "pas", "B.III", "Zobowiązania krótkoterminowe", ("PAS.B.III",), "Pasywa"),
    _pod(5, "pas", "B.III.a", "Kredyty", ("PAS.B.III.3.a",), "Pasywa"),
    _pod(5, "pas", "B.III.b", "Z tytułu dostaw i usług", ("PAS.B.III.1.a", "PAS.B.III.2.a", "PAS.B.III.3.d"), "Pasywa"),
    _pod(5, "pas", "B.III.b.1", "Do 12 miesięcy", ("PAS.B.III.1.a.1", "PAS.B.III.2.a.1", "PAS.B.III.3.d.1"), "Pasywa", 3),
    _pod(5, "pas", "B.III.b.2", "Powyżej 12 miesięcy", ("PAS.B.III.1.a.2", "PAS.B.III.2.a.2", "PAS.B.III.3.d.2"), "Pasywa", 3),
    _pod(5, "pas", "B.III.c", "Fundusze specjalne", ("PAS.B.III.4",), "Pasywa"),
    _glowny(5, "pas", "B.IV", "Rozliczenia międzyokresowe", ("PAS.B.IV",), "Pasywa"),
)

ZAL5_BILANS: tuple[OpisWiersza, ...] = (*_ZAL5_BILANS_AKTYWA, *_ZAL5_BILANS_PASYWA)

# Wiersze RZiS zał. 5 według układu porównawczego: zał. 5 ma własne etykiety, a składniki są z zał. 1 (POR).
ZAL5_RZIS_POR: tuple[OpisWiersza, ...] = (
    _glowny(5, "por", "A.I", "Przychody netto ze sprzedaży", ("POR.A.I", "POR.A.IV"), None),
    _glowny(5, "por", "A.II", "Zmiana stanu produktów", ("POR.A.II",), None),
    _glowny(5, "por", "A.III", "Koszt wytworzenia produktów na własne potrzeby", ("POR.A.III",), None),
    _glowny(5, "por", "B.I", "Amortyzacja", ("POR.B.I",), None),
    _glowny(5, "por", "B.II", "Zużycie materiałów i energii", ("POR.B.II",), None),
    _glowny(5, "por", "B.III", "Usługi obce", ("POR.B.III",), None),
    _glowny(5, "por", "B.IV", "Podatki i opłaty", ("POR.B.V",), None),
    _glowny(5, "por", "B.V", "Wynagrodzenia", ("POR.B.VI",), None),
    _pod(5, "por", "B.V.1", "w tym emerytalne", ("POR.B.VI.1",), None),
    _glowny(5, "por", "B.VI", "Ubezpieczenia społeczne i inne świadczenia", ("POR.B.IV", "POR.B.VII", "POR.B.VIII"), None),
    _pod(5, "por", "B.VI.1", "w tym wartość sprzedanych towarów", ("POR.B.VIII",), None),
    _glowny(5, "por", "C", "Zysk (strata) ze sprzedaży", ("POR.C",), None),
    _glowny(5, "por", "D", "Pozostałe przychody operacyjne", ("POR.D",), None),
    _pod(5, "por", "D.3", "w tym aktualizacja wartości aktywów niefinansowych", ("POR.D.III",), None),
    _glowny(5, "por", "E", "Pozostałe koszty operacyjne", ("POR.E",), None),
    _pod(5, "por", "E.2", "w tym aktualizacja wartości aktywów niefinansowych", ("POR.E.II",), None),
    _glowny(5, "por", "F", "Przychody finansowe", ("POR.G",), None),
    _pod(5, "por", "F.I", "Dywidendy i udziały w zyskach, w jednostkach z zaangażowaniem w kapitale", ("POR.G.I.a.1", "POR.G.I.b.1"), None),
    _pod(5, "por", "F.I.a", "od jednostek powiązanych", ("POR.G.I.a.1",), None, 3),
    _pod(5, "por", "F.II", "Odsetki", ("POR.G.II",), None),
    _pod(5, "por", "F.II.powiazane", "od jednostek powiązanych", ("powiazane:POR.G.II",), None, 3),
    _pod(5, "por", "F.III", "Zysk z tytułu rozchodu aktywów finansowych", ("POR.G.III",), None),
    _pod(5, "por", "F.III.powiazane", "od jednostek powiązanych", ("powiazane:POR.G.III",), None, 3),
    _pod(5, "por", "F.IV", "Aktualizacja wartości aktywów finansowych", ("POR.G.IV",), None),
    _glowny(5, "por", "G", "Koszty finansowe", ("POR.H",), None),
    _pod(5, "por", "G.I", "Odsetki", ("POR.H.I",), None),
    _pod(5, "por", "G.II", "Strata z tytułu rozchodu aktywów finansowych", ("POR.H.II",), None),
    _pod(5, "por", "G.III", "Aktualizacja wartości aktywów finansowych", ("POR.H.III",), None),
    _glowny(5, "por", "H", "Zysk (strata) z działalności operacyjnej", ("POR.I",), None),
    _glowny(5, "por", "I", "Zysk (strata) brutto", ("POR.J", "POR.K"), None),
    _glowny(5, "por", "J", "Zysk (strata) netto", ("POR.L",), None),
)

ZAL5_RZIS_KAL: tuple[OpisWiersza, ...] = (
    _glowny(5, "kal", "A", "Przychody netto ze sprzedaży", ("KAL.A",), None),
    _glowny(5, "kal", "B", "Koszty sprzedanych produktów i towarów", ("KAL.B",), None),
    _glowny(5, "kal", "C", "Zysk (strata) brutto ze sprzedaży", ("KAL.D",), None),
    _glowny(5, "kal", "D", "Koszty sprzedaży", ("KAL.E",), None),
    _glowny(5, "kal", "E", "Koszty ogólnego zarządu", ("KAL.F",), None),
    _glowny(5, "kal", "F", "Pozostałe przychody operacyjne", ("KAL.G",), None),
    _pod(5, "kal", "F.III", "w tym aktualizacja wartości aktywów niefinansowych", ("KAL.G.III",), None),
    _glowny(5, "kal", "G", "Pozostałe koszty operacyjne", ("KAL.H",), None),
    _pod(5, "kal", "G.II", "w tym aktualizacja wartości aktywów niefinansowych", ("KAL.H.II",), None),
    _glowny(5, "kal", "H", "Przychody finansowe", ("KAL.J",), None),
    _pod(5, "kal", "H.I", "Dywidendy i udziały w zyskach, w jednostkach z zaangażowaniem w kapitale", ("KAL.J.I.a.1", "KAL.J.I.b.1"), None),
    _pod(5, "kal", "H.I.a", "od jednostek powiązanych", ("KAL.J.I.a.1",), None, 3),
    _pod(5, "kal", "H.II", "Odsetki", ("KAL.J.II",), None),
    _pod(5, "kal", "H.II.powiazane", "od jednostek powiązanych", ("powiazane:KAL.J.II",), None, 3),
    _pod(5, "kal", "H.III", "Zysk z tytułu rozchodu aktywów finansowych", ("KAL.J.III",), None),
    _pod(5, "kal", "H.III.powiazane", "od jednostek powiązanych", ("powiazane:KAL.J.III",), None, 3),
    _pod(5, "kal", "H.IV", "Aktualizacja wartości aktywów finansowych", ("KAL.J.IV",), None),
    _glowny(5, "kal", "I", "Koszty finansowe", ("KAL.K",), None),
    _pod(5, "kal", "I.I", "Odsetki", ("KAL.K.I",), None),
    _pod(5, "kal", "I.II", "Strata z tytułu rozchodu aktywów finansowych", ("KAL.K.II",), None),
    _pod(5, "kal", "I.III", "Aktualizacja wartości aktywów finansowych", ("KAL.K.III",), None),
    _glowny(5, "kal", "J", "Zysk (strata) brutto", ("KAL.L",), None),
    _glowny(5, "kal", "K", "Podatek dochodowy i pozostałe obowiązkowe zmniejszenia zysku", ("KAL.M", "KAL.N"), None),
    _glowny(5, "kal", "L", "Zysk (strata) netto", ("KAL.O",), None),
)

_ZAL4_BILANS = (
    _glowny(4, "akt", "A", "Aktywa trwałe", ("AKT.A",), "Aktywa"),
    _pod(4, "akt", "A.1", "w tym środki trwałe", ("AKT.A.II.1",), "Aktywa"),
    _glowny(4, "akt", "B", "Aktywa obrotowe", ("AKT.B",), "Aktywa"),
    _pod(4, "akt", "B.1", "w tym zapasy", ("AKT.B.I",), "Aktywa"),
    _pod(4, "akt", "B.2", "w tym należności krótkoterminowe", ("AKT.B.II",), "Aktywa"),
    _glowny(4, "akt", "C", "Należne wpłaty na kapitał (fundusz) podstawowy", ("AKT.C",), "Aktywa"),
    _glowny(4, "akt", "D", "Udziały (akcje) własne", ("AKT.D",), "Aktywa"),
    _glowny(4, "pas", "A", "Kapitał (fundusz) własny", ("PAS.A",), "Pasywa"),
    _pod(4, "pas", "A.1", "w tym podstawowy", ("PAS.A.I",), "Pasywa"),
    _glowny(4, "pas", "B", "Zobowiązania i rezerwy na zobowiązania", ("PAS.B",), "Pasywa"),
    _pod(4, "pas", "B.1", "w tym rezerwy", ("PAS.B.I",), "Pasywa"),
    _pod(4, "pas", "B.2", "w tym kredyty i pożyczki", ("PAS.B.II.3.a", "PAS.B.III.3.a"), "Pasywa"),
)

_ZAL4_RZIS = (
    _glowny(4, "por", "A", "Przychody netto ze sprzedaży i zrównane z nimi", ("POR.A",), None),
    _pod(4, "por", "A.1", "w tym zmiana stanu produktów", ("POR.A.II",), None),
    _glowny(4, "por", "B", "Koszty działalności operacyjnej", ("zal4_por_b_i", "zal4_por_b_ii", "zal4_por_b_iii", "zal4_por_b_iv"), None),
    _pod(4, "por", "B.I", "Amortyzacja", ("POR.B.I",), None, 3),
    _pod(4, "por", "B.II", "Zużycie materiałów i energii", ("POR.B.II",), None, 3),
    _pod(4, "por", "B.III", "Usługi obce", ("POR.B.V", "POR.B.VI"), None, 3),
    _pod(4, "por", "B.IV", "Pozostałe koszty", ("POR.B.III", "POR.B.IV", "POR.B.VII", "POR.B.VIII"), None, 3),
    _glowny(4, "por", "C", "Pozostałe przychody operacyjne i przychody finansowe", ("POR.D", "POR.G"), None),
    _pod(4, "por", "C.1", "w tym aktualizacja wartości aktywów", ("POR.D.III", "POR.G.IV"), None),
    _glowny(4, "por", "D", "Pozostałe koszty operacyjne i koszty finansowe", ("POR.E", "POR.H"), None),
    _pod(4, "por", "D.1", "w tym aktualizacja wartości aktywów", ("POR.E.II", "POR.H.III"), None),
    _glowny(4, "por", "E", "Podatek dochodowy i pozostałe obowiązkowe zmniejszenia zysku", ("POR.J", "POR.K"), None),
    _glowny(4, "por", "F", "Zysk (strata) netto", ("zal4_por_a", "-zal4_por_b", "zal4_por_c", "-zal4_por_d", "-zal4_por_e"), None),
)

ZAL4: tuple[OpisWiersza, ...] = (*_ZAL4_BILANS, *_ZAL4_RZIS)


def _zal1_opisy(wariant: WariantRzis) -> tuple[OpisWiersza, ...]:
    return _ZAL1_POR if wariant is WariantRzis.POROWNAWCZY else _ZAL1_KAL


def opisy(zalacznik: ZalacznikSprawozdania, wariant: WariantRzis) -> tuple[OpisWiersza, ...]:
    """Wiersze wydruku i XML w kolejności załącznika. Zał. 4 ma tylko układ rodzajowy (POR), więc wariant tam nie wybiera tabeli."""
    match zalacznik:
        case ZalacznikSprawozdania.ZAL_1:
            return (*_ZAL1_BILANS, *_zal1_opisy(wariant))
        case ZalacznikSprawozdania.ZAL_4:
            return ZAL4
        case ZalacznikSprawozdania.ZAL_5:
            rzis = ZAL5_RZIS_POR if wariant is WariantRzis.POROWNAWCZY else ZAL5_RZIS_KAL
            return (*ZAL5_BILANS, *rzis)


_ZAL1_BILANS = tuple(
    _zal1(p.kod, p.tytul, p.kod.count(".")) for p in POZYCJE if not p.techniczna and p.kod[:4] in ("AKT.", "PAS.")
)


def podzialy(zalacznik: ZalacznikSprawozdania, wariant: WariantRzis) -> frozenset[str]:
    """Pozycje nadrzędne, których podpozycje wymaga załącznik. Saldo przypisane wprost do takiej pozycji jest zbyt ogólne.

    W zał. 1 to każda nadrzędna z podpozycjami nietechnicznymi. W zał. 4 i 5 to rodzic każdej pozycji użytej w tabeli.
    """
    if zalacznik is ZalacznikSprawozdania.ZAL_1:
        return frozenset(p.nadrzedna for p in POZYCJE if p.nadrzedna is not None and not p.techniczna)
    wiersze = opisy(zalacznik, wariant)
    return frozenset(
        rodzic
        for wiersz in wiersze
        for skladnik in wiersz.skladniki
        if (rodzic := _rodzic_kodu(skladnik)) is not None
    )


def _rodzic_kodu(skladnik: str) -> str | None:
    if "." not in skladnik or skladnik.startswith(("powiazane:", "zal")) or skladnik.startswith("-"):
        return None
    rodzic = skladnik.rsplit(".", 1)[0]
    return rodzic if rodzic in {p.kod for p in POZYCJE} else None


# Krzyżowe sprawdzenie pozostaje w testach: każdy składnik wiersza jest kodem zał. 1 albo kluczem wiersza.
ZNAK_MINUS = "-"
UDZIAL_NIEZERO = Decimal(0)
DATA_ZAKRES = date(2024, 1, 1)
