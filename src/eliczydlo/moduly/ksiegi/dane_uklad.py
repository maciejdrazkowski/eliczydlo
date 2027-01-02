"""Układ sprawozdania: salda jednej kolumny oraz wiersze załączników nr 1, 4 i 5 według tabel z N08-3-2.

Składnik wiersza to kod pozycji z rejestru N08-3-1 (np. `POR.A.I`), klucz innego wiersza tego samego załącznika
albo `powiazane:<kod>`, czyli suma kont jednostek powiązanych w tej pozycji. Minus przed składnikiem odejmuje go.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi.dane_polityka import WariantRzis, ZalacznikSprawozdania
from eliczydlo.moduly.ksiegi.dane_pozycje import POZYCJE
from eliczydlo.silnik.slad import Obliczenie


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
    # Nazwa elementu z XSD. Zał. 1 nie ma jej wcale (None). Zał. 4 i 5 czeka na krok 9, więc też None.
    element_xml: str | None


_KODY = frozenset(p.kod for p in POZYCJE)
# Pozycje zał. 1, które mają wiersz „od jednostek powiązanych” liczony z kont z `powiazana`.
_POWIAZANE = ("POR.A", "KAL.A", "KAL.B", "POR.G.II", "POR.G.III", "KAL.J.II", "KAL.J.III")


def klucz_pozycji(kod: str) -> str:
    return kod.lower().replace(".", "_")


def _r(zal: int, czesc: str, oznaczenie: str, tytul: str, skladniki: tuple[str, ...], poziom: int = 1) -> OpisWiersza:
    # Wiersz numerowany w załączniku: klucz od oznaczenia, np. `zal5_por_b_iv`.
    return OpisWiersza(
        klucz=f"zal{zal}_{czesc}_{oznaczenie.lower().replace('.', '_')}",
        oznaczenie=oznaczenie,
        tytul=tytul,
        poziom=poziom,
        skladniki=skladniki,
        element_xml=None,
    )


def _wt(nadrzedny: OpisWiersza, nr: int, tytul: str, skladniki: tuple[str, ...]) -> OpisWiersza:
    # Wiersz „w tym” bez numeru w załączniku: końcówka `_w_tym_<nr>` przy kluczu wiersza nadrzędnego.
    return OpisWiersza(
        klucz=f"{nadrzedny.klucz}_w_tym_{nr}",
        oznaczenie=nadrzedny.oznaczenie,
        tytul=tytul,
        poziom=nadrzedny.poziom + 1,
        skladniki=skladniki,
        element_xml=None,
    )


def _powiazane(nadrzedny: OpisWiersza, kod: str) -> OpisWiersza:
    # Kwota „od jednostek powiązanych” z kont z `powiazana` w pozycji `kod`.
    return OpisWiersza(
        klucz=f"{nadrzedny.klucz}_powiazane",
        oznaczenie=nadrzedny.oznaczenie,
        tytul="od jednostek powiązanych",
        poziom=nadrzedny.poziom + 1,
        skladniki=(f"powiazane:{kod}",),
        element_xml=None,
    )


def _zal1(kod: str, tytul: str) -> OpisWiersza:
    return OpisWiersza(
        klucz=klucz_pozycji(kod),
        oznaczenie=kod,
        tytul=tytul,
        poziom=kod.count("."),
        skladniki=(kod,),
        element_xml=None,
    )


def _zal1_powiazane(kod: str) -> OpisWiersza:
    return OpisWiersza(
        klucz=f"{klucz_pozycji(kod)}_powiazane",
        oznaczenie=kod,
        tytul="od jednostek powiązanych",
        poziom=kod.count(".") + 1,
        skladniki=(f"powiazane:{kod}",),
        element_xml=None,
    )


def _zal1_grupa(prefiks: str) -> tuple[OpisWiersza, ...]:
    wiersze = tuple(_zal1(p.kod, p.tytul) for p in POZYCJE if not p.techniczna and p.kod.startswith(prefiks))
    return (*wiersze, *(_zal1_powiazane(kod) for kod in _POWIAZANE if kod.startswith(prefiks)))


_ZAL1_BILANS = tuple(_zal1(p.kod, p.tytul) for p in POZYCJE if not p.techniczna and p.kod.startswith(("AKT.", "PAS.")))
_ZAL1_POR = _zal1_grupa("POR.")
_ZAL1_KAL = _zal1_grupa("KAL.")


def _zal5_bilans() -> tuple[OpisWiersza, ...]:
    # Numerowane pozycje zał. 5 z N08-3-2 „Zał. 5, bilans”. Podział B.II.a i B.III.b na 12 miesięcy idzie przez klucze numerowane.
    return (
        _r(5, "akt", "A.I", "Wartości niematerialne i prawne", ("AKT.A.I",)),
        _r(5, "akt", "A.II", "Rzeczowe aktywa trwałe", ("AKT.A.II",)),
        _r(5, "akt", "A.II.1", "Środki trwałe", ("AKT.A.II.1",), 2),
        _r(5, "akt", "A.II.2", "Środki trwałe w budowie", ("AKT.A.II.2",), 2),
        _r(5, "akt", "A.III", "Należności długoterminowe", ("AKT.A.III",)),
        _r(5, "akt", "A.IV", "Długoterminowe aktywa finansowe", ("AKT.A.IV",)),
        _r(5, "akt", "A.IV.1", "Nieruchomości", ("AKT.A.IV.1",), 2),
        _r(5, "akt", "A.IV.3", "Długoterminowe aktywa finansowe", ("AKT.A.IV.3",), 2),
        _r(5, "akt", "A.V", "Długoterminowe rozliczenia międzyokresowe", ("AKT.A.V",)),
        _r(5, "akt", "B.I", "Zapasy", ("AKT.B.I",)),
        _r(5, "akt", "B.II", "Należności krótkoterminowe", ("AKT.B.II",)),
        _r(5, "akt", "B.II.a", "Z tytułu dostaw i usług", ("AKT.B.II.1.a", "AKT.B.II.2.a", "AKT.B.II.3.a"), 2),
        _r(5, "akt", "B.II.a.1", "Do 12 miesięcy", ("AKT.B.II.1.a.1", "AKT.B.II.2.a.1", "AKT.B.II.3.a.1"), 3),
        _r(5, "akt", "B.II.a.2", "Powyżej 12 miesięcy", ("AKT.B.II.1.a.2", "AKT.B.II.2.a.2", "AKT.B.II.3.a.2"), 3),
        _r(5, "akt", "B.III", "Inwestycje krótkoterminowe", ("AKT.B.III",)),
        _r(5, "akt", "B.III.a", "Krótkoterminowe aktywa finansowe", ("AKT.B.III.1",), 2),
        _r(5, "akt", "B.III.c.1", "Środki pieniężne w kasie i na rachunkach", ("AKT.B.III.1.c.1",), 2),
        _r(5, "akt", "B.IV", "Krótkoterminowe rozliczenia międzyokresowe", ("AKT.B.IV",)),
        _r(5, "akt", "C", "Należne wpłaty na kapitał (fundusz) podstawowy", ("AKT.C",)),
        _r(5, "akt", "D", "Udziały (akcje) własne", ("AKT.D",)),
        _r(5, "pas", "A.I", "Kapitał (fundusz) podstawowy", ("PAS.A.I",)),
        _r(5, "pas", "A.II", "Kapitał (fundusz) zapasowy", ("PAS.A.II",)),
        _r(5, "pas", "A.II.1", "Nadwyżka wartości sprzedaży nad wartością nominalną", ("PAS.A.II.1",), 2),
        _r(5, "pas", "A.III", "Kapitał (fundusz) z aktualizacji wyceny", ("PAS.A.III",)),
        _r(5, "pas", "A.III.1", "Nadwyżka z aktualizacji wyceny", ("PAS.A.III.1",), 2),
        _r(5, "pas", "A.IV", "Pozostałe kapitały (fundusze) rezerwowe", ("PAS.A.IV",)),
        _r(5, "pas", "A.V", "Zysk (strata) z lat ubiegłych", ("PAS.A.V",)),
        _r(5, "pas", "A.VI", "Zysk (strata) netto", ("PAS.A.VI",)),
        _r(5, "pas", "A.VII", "Odpisy z zysku netto w ciągu roku obrotowego", ("PAS.A.VII",)),
        _r(5, "pas", "B.I", "Rezerwy na zobowiązania", ("PAS.B.I",)),
        _r(5, "pas", "B.I.2", "Emerytalne i podobne", ("PAS.B.I.2",), 2),
        _r(5, "pas", "B.II", "Zobowiązania i fundusze specjalne", ("PAS.B.II",)),
        _r(5, "pas", "B.II.3.a", "Kredyty i pożyczki", ("PAS.B.II.3.a",), 2),
        _r(5, "pas", "B.III", "Zobowiązania krótkoterminowe", ("PAS.B.III",)),
        _r(5, "pas", "B.III.a", "Kredyty", ("PAS.B.III.3.a",), 2),
        _r(5, "pas", "B.III.b", "Z tytułu dostaw i usług", ("PAS.B.III.1.a", "PAS.B.III.2.a", "PAS.B.III.3.d"), 2),
        _r(5, "pas", "B.III.b.1", "Do 12 miesięcy", ("PAS.B.III.1.a.1", "PAS.B.III.2.a.1", "PAS.B.III.3.d.1"), 3),
        _r(5, "pas", "B.III.b.2", "Powyżej 12 miesięcy", ("PAS.B.III.1.a.2", "PAS.B.III.2.a.2", "PAS.B.III.3.d.2"), 3),
        _r(5, "pas", "B.III.c", "Fundusze specjalne", ("PAS.B.III.4",), 2),
        _r(5, "pas", "B.IV", "Rozliczenia międzyokresowe", ("PAS.B.IV",)),
    )


def _zal5_por() -> tuple[OpisWiersza, ...]:
    # Zał. 5 porównawczy (N08-3-2, „Zał. 5, RZiS”). Klucze: `zal5_por_<oznaczenie>`.
    b_v = _r(5, "por", "B.V", "Ubezpieczenia społeczne i inne świadczenia", ("POR.B.VI",))
    b_vi = _r(5, "por", "B.VI", "Podatki i opłaty oraz pozostałe koszty rodzajowe", ("POR.B.IV", "POR.B.VII", "POR.B.VIII"))
    d = _r(5, "por", "D", "Pozostałe przychody operacyjne", ("POR.D",))
    e = _r(5, "por", "E", "Pozostałe koszty operacyjne", ("POR.E",))
    f = _r(5, "por", "F", "Przychody finansowe", ("POR.G",))
    g = _r(5, "por", "G", "Koszty finansowe", ("POR.H",))
    f_i = _r(5, "por", "F.I", "Dywidendy i udziały w zyskach, w jednostkach z zaangażowaniem w kapitale", ("POR.G.I.a.1", "POR.G.I.b.1"), 2)
    f_ii = _r(5, "por", "F.II", "Odsetki", ("POR.G.II",), 2)
    f_iii = _r(5, "por", "F.III", "Zysk z tytułu rozchodu aktywów finansowych", ("POR.G.III",), 2)
    return (
        _r(5, "por", "A.I", "Przychody netto ze sprzedaży", ("POR.A.I", "POR.A.IV")),
        _r(5, "por", "A.II", "Zmiana stanu produktów", ("POR.A.II",)),
        _r(5, "por", "A.III", "Koszt wytworzenia produktów na własne potrzeby", ("POR.A.III",)),
        _r(5, "por", "B.I", "Amortyzacja", ("POR.B.I",)),
        _r(5, "por", "B.II", "Zużycie materiałów i energii", ("POR.B.II",)),
        _r(5, "por", "B.III", "Usługi obce", ("POR.B.III",)),
        _r(5, "por", "B.IV", "Wynagrodzenia", ("POR.B.V",)),
        b_v,
        _wt(b_v, 1, "w tym emerytalne", ("POR.B.VI.1",)),
        b_vi,
        _wt(b_vi, 1, "w tym wartość sprzedanych towarów", ("POR.B.VIII",)),
        _r(5, "por", "C", "Zysk (strata) ze sprzedaży", ("POR.C",)),
        d,
        _wt(d, 1, "w tym aktualizacja wartości aktywów niefinansowych", ("POR.D.III",)),
        e,
        _wt(e, 1, "w tym aktualizacja wartości aktywów niefinansowych", ("POR.E.II",)),
        f,
        f_i,
        _powiazane(f_i, "POR.G.I.a.1"),
        f_ii,
        _powiazane(f_ii, "POR.G.II"),
        f_iii,
        _powiazane(f_iii, "POR.G.III"),
        _r(5, "por", "F.IV", "Aktualizacja wartości aktywów finansowych", ("POR.G.IV",), 2),
        g,
        _r(5, "por", "G.I", "Odsetki", ("POR.H.I",), 2),
        _r(5, "por", "G.II", "Strata z tytułu rozchodu aktywów finansowych", ("POR.H.II",), 2),
        _r(5, "por", "G.III", "Aktualizacja wartości aktywów finansowych", ("POR.H.III",), 2),
        _r(5, "por", "H", "Zysk (strata) brutto", ("POR.I",)),
        _r(5, "por", "I", "Podatek dochodowy i pozostałe obowiązkowe zmniejszenia zysku", ("POR.J", "POR.K")),
        _r(5, "por", "J", "Zysk (strata) netto", ("POR.L",)),
    )


def _zal5_kal() -> tuple[OpisWiersza, ...]:
    # Zał. 5 kalkulacyjny. Litery odpowiadają tabeli N08-3-2, nie rejestrowi N08-3-1 (tam KAL.F to zysk ze sprzedaży).
    g = _r(5, "kal", "F", "Pozostałe przychody operacyjne", ("KAL.G",))
    h = _r(5, "kal", "G", "Pozostałe koszty operacyjne", ("KAL.H",))
    j = _r(5, "kal", "H", "Przychody finansowe", ("KAL.J",))
    h_i = _r(5, "kal", "H.I", "Dywidendy i udziały w zyskach, w jednostkach z zaangażowaniem w kapitale", ("KAL.J.I.a.1", "KAL.J.I.b.1"), 2)
    h_ii = _r(5, "kal", "H.II", "Odsetki", ("KAL.J.II",), 2)
    h_iii = _r(5, "kal", "H.III", "Zysk z tytułu rozchodu aktywów finansowych", ("KAL.J.III",), 2)
    return (
        _r(5, "kal", "A", "Przychody netto ze sprzedaży", ("KAL.A",)),
        _r(5, "kal", "B", "Koszty sprzedanych produktów i towarów", ("KAL.B",)),
        _r(5, "kal", "C", "Koszty sprzedaży", ("KAL.D",)),
        _r(5, "kal", "D", "Koszty ogólnego zarządu", ("KAL.E",)),
        _r(5, "kal", "E", "Zysk (strata) ze sprzedaży", ("KAL.F",)),
        g,
        _wt(g, 1, "w tym aktualizacja wartości aktywów niefinansowych", ("KAL.G.III",)),
        h,
        _wt(h, 1, "w tym aktualizacja wartości aktywów niefinansowych", ("KAL.H.II",)),
        j,
        h_i,
        _powiazane(h_i, "KAL.J.I.a.1"),
        h_ii,
        _powiazane(h_ii, "KAL.J.II"),
        h_iii,
        _powiazane(h_iii, "KAL.J.III"),
        _r(5, "kal", "H.IV", "Aktualizacja wartości aktywów finansowych", ("KAL.J.IV",), 2),
        _r(5, "kal", "I", "Koszty finansowe", ("KAL.K",)),
        _r(5, "kal", "I.I", "Odsetki", ("KAL.K.I",), 2),
        _r(5, "kal", "I.II", "Strata z tytułu rozchodu aktywów finansowych", ("KAL.K.II",), 2),
        _r(5, "kal", "I.III", "Aktualizacja wartości aktywów finansowych", ("KAL.K.III",), 2),
        _r(5, "kal", "J", "Zysk (strata) brutto", ("KAL.L",)),
        _r(5, "kal", "K", "Podatek dochodowy i pozostałe obowiązkowe zmniejszenia zysku", ("KAL.M", "KAL.N")),
        _r(5, "kal", "L", "Zysk (strata) netto", ("KAL.O",)),
    )


def _zal4() -> tuple[OpisWiersza, ...]:
    a_a1 = _r(4, "akt", "A", "Aktywa trwałe", ("AKT.A",))
    b_akt = _r(4, "akt", "B", "Aktywa obrotowe", ("AKT.B",))
    pas_a = _r(4, "pas", "A", "Kapitał (fundusz) własny", ("PAS.A",))
    pas_b = _r(4, "pas", "B", "Zobowiązania i rezerwy na zobowiązania", ("PAS.B",))
    por_a = _r(4, "por", "A", "Przychody netto ze sprzedaży i zrównane z nimi", ("POR.A",))
    b_b = _r(4, "por", "B", "Koszty działalności operacyjnej", ("zal4_por_b_i", "zal4_por_b_ii", "zal4_por_b_iii", "zal4_por_b_iv"))
    c = _r(4, "por", "C", "Pozostałe przychody operacyjne i przychody finansowe", ("POR.D", "POR.G"))
    d = _r(4, "por", "D", "Pozostałe koszty operacyjne i koszty finansowe", ("POR.E", "POR.H"))
    return (
        a_a1,
        _wt(a_a1, 1, "w tym środki trwałe", ("AKT.A.II.1",)),
        b_akt,
        _wt(b_akt, 1, "w tym zapasy", ("AKT.B.I",)),
        _wt(b_akt, 2, "w tym należności krótkoterminowe", ("AKT.B.II",)),
        _r(4, "akt", "C", "Należne wpłaty na kapitał (fundusz) podstawowy", ("AKT.C",)),
        _r(4, "akt", "D", "Udziały (akcje) własne", ("AKT.D",)),
        pas_a,
        _wt(pas_a, 1, "w tym podstawowy", ("PAS.A.I",)),
        pas_b,
        _wt(pas_b, 1, "w tym rezerwy", ("PAS.B.I",)),
        _wt(pas_b, 2, "w tym kredyty i pożyczki", ("PAS.B.II.3.a", "PAS.B.III.3.a")),
        por_a,
        _wt(por_a, 1, "w tym zmiana stanu produktów", ("POR.A.II",)),
        b_b,
        _r(4, "por", "B.I", "Amortyzacja", ("POR.B.I",), 2),
        _r(4, "por", "B.II", "Zużycie materiałów i energii", ("POR.B.II",), 2),
        _r(4, "por", "B.III", "Wynagrodzenia i ubezpieczenia społeczne", ("POR.B.V", "POR.B.VI"), 2),
        _r(4, "por", "B.IV", "Usługi obce i pozostałe koszty rodzajowe", ("POR.B.III", "POR.B.IV", "POR.B.VII", "POR.B.VIII"), 2),
        c,
        _wt(c, 1, "w tym aktualizacja wartości aktywów", ("POR.D.III", "POR.G.IV")),
        d,
        _wt(d, 1, "w tym aktualizacja wartości aktywów", ("POR.E.II", "POR.H.III")),
        _r(4, "por", "E", "Podatek dochodowy i pozostałe obowiązkowe zmniejszenia zysku", ("POR.J", "POR.K")),
        _r(4, "por", "F", "Zysk (strata) netto", ("zal4_por_a", "-zal4_por_b", "zal4_por_c", "-zal4_por_d", "-zal4_por_e")),
    )


_ZAL5_BILANS = _zal5_bilans()
_ZAL5_POR = _zal5_por()
_ZAL5_KAL = _zal5_kal()
_ZAL4 = _zal4()


def opisy(zalacznik: ZalacznikSprawozdania, wariant: WariantRzis) -> tuple[OpisWiersza, ...]:
    """Wiersze załącznika w kolejności wydruku. Zał. 4 ma tylko układ rodzajowy (POR), więc wariantu nie wybiera."""
    por = wariant is WariantRzis.POROWNAWCZY
    match zalacznik:
        case ZalacznikSprawozdania.ZAL_1:
            return (*_ZAL1_BILANS, *(_ZAL1_POR if por else _ZAL1_KAL))
        case ZalacznikSprawozdania.ZAL_4:
            return _ZAL4
        case ZalacznikSprawozdania.ZAL_5:
            return (*_ZAL5_BILANS, *(_ZAL5_POR if por else _ZAL5_KAL))


def zal1(wiersz: OpisWiersza) -> bool:
    # Wiersze zał. 1 mają klucz od kodu pozycji, a zał. 4 i 5 zaczynają się od `zal`.
    return not wiersz.klucz.startswith("zal")


def _rodzic_kodu(skladnik: str) -> str | None:
    # Rodzic kodu zał. 1, gdy składnik jest podpozycją, a nie kluczem wiersza ani `powiazane:`.
    kod = skladnik.removeprefix("-")
    if kod.startswith(("powiazane:", "zal")) or "." not in kod:
        return None
    rodzic = kod.rsplit(".", 1)[0]
    return rodzic if rodzic in _KODY else None


def podzialy(zalacznik: ZalacznikSprawozdania, wariant: WariantRzis) -> frozenset[str]:
    """Pozycje nadrzędne, których podpozycje wymaga załącznik. Saldo przypisane wprost do takiej pozycji jest zbyt ogólne.

    W zał. 1 to każda nadrzędna z podpozycjami nietechnicznymi. W zał. 4 i 5 to rodzic każdej pozycji użytej w tabeli.
    """
    if zalacznik is ZalacznikSprawozdania.ZAL_1:
        return frozenset(p.nadrzedna for p in POZYCJE if p.nadrzedna is not None and not p.techniczna)
    return frozenset(
        rodzic
        for wiersz in opisy(zalacznik, wariant)
        for skladnik in wiersz.skladniki
        if (rodzic := _rodzic_kodu(skladnik)) is not None
    )


@dataclass(frozen=True, slots=True)
class WielkosciBilansowe:
    suma_aktywow: Decimal
    przychody_netto: Decimal


@dataclass(frozen=True, slots=True)
class WierszSprawozdania:
    kod: str
    oznaczenie: str
    tytul: str
    poziom: int
    biezacy: Decimal
    poprzedni: Decimal | None


@dataclass(frozen=True, slots=True)
class Sprawozdanie:
    okres_obrotowy_id: int
    dzien: date
    zalacznik: ZalacznikSprawozdania
    wariant: WariantRzis
    aktywa: tuple[WierszSprawozdania, ...]
    pasywa: tuple[WierszSprawozdania, ...]
    rzis: tuple[WierszSprawozdania, ...]
    uwagi: tuple[str, ...]
    obliczenie: Obliczenie


@dataclass(frozen=True, slots=True)
class PokazSprawozdanie:
    okres_obrotowy_id: int
    # None oznacza ostatni dzień okresu.
    dzien: date | None


@dataclass(frozen=True, slots=True)
class KwotaPorownawcza:
    pozycja: str
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszPorownawcze:
    okres_obrotowy_id: int
    pozycje: tuple[KwotaPorownawcza, ...]
