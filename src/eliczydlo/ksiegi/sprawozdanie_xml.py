"""e-Sprawozdanie finansowe w XML wzoru MF: SFJMAZ(2) dla jednostki małej (załącznik
nr 5 do ustawy o rachunkowości) i SFJMIZ(2) dla jednostki mikro (załącznik nr 4).

Moduł nie czyta bazy. Dostaje gotowe `Sprawozdanie` (pozycje zał. 5, w złotych),
dane podmiotu, nagłówek i teksty, a zwraca bajty XML zwalidowane schematem wzoru.
Odmowy o brakujących danych należą do usługi, która ten moduł wywołuje; tu jest
tylko to, czego schemat i mapowanie wymagają.

## Mapowanie zał. 4 na zał. 5

Mikro bierze te same konta co mała i sumuje je do pozycji zał. 4. Pozycje zał. 5
są już sumami kont (ze znakiem i wpływem na wynik), więc zał. 4 składa się z nich:

* aktywa trwałe = A.I + A.II + A.IV; aktywa obrotowe = B.I + B.II + B.III + B.IV,
  z czego zapasy to B.I, a należności krótkoterminowe to B.II (zał. 4 wymienia
  tylko te dwie pozycje „w tym”, reszta aktywów obrotowych jest w sumie grupy);
* należne wpłaty na kapitał (C aktywów) idą do sumy aktywów i do `Aktywa_C` w obu wzorach;
  odpisy z zysku netto (A.VII pasywów) idą do sumy kapitału, a `Pasywa_A_VII` jest tylko w zał. 5,
  bo zał. 4 nie ma osobnej pozycji dla A.V–A.VII;
* kapitał własny = A.I..A.VII, a kapitał podstawowy to A.I; zobowiązania i rezerwy
  = B.I..B.IV, rezerwy to B.I, kredyty i pożyczki to B.II (konto 139) i część B.III
  z konta 138;
* RZiS: przychody = A.I; koszty z zał. 5, przy czym „pozostałe koszty” zał. 4
  to B.III (usługi obce) i B.VI (w tym wartość sprzedanych towarów), a
  wynagrodzenia z ubezpieczeniami to B.IV + B.V; C (pozostałe przychody i zyski)
  = D + F, bo zał. 4 nie ma osobnej pozycji przychodów finansowych; D (pozostałe
  koszty i straty) = E + G z tego samego powodu; E = podatek; F = wynik netto.

## Pozycje, których program nie liczy

Pozycje zał. 5 bez mapowania (A.III, F.I–F.IV, D.1, E.1, G.I–G.III) nie są
wpisywane, bo schemat ich nie wymaga: wymagane są sumy grup i wynik. Gdyby schemat
wymagał pozycji, której program nie liczy, wpis zero wymagałby zer obrotów na
kontach tej pozycji; w obu schematach takiego przypadku nie ma.

Kwoty w złotych z groszami, zapis `RRRR.GG`. Schemat wymaga obu kwot, więc brak roku
poprzedniego jest zerem TYLKO dla spółki, która powstała w tym okresie. Ten warunek sprawdza
usługa przez `ksiegi_sprawozdanie.wymagaj_roku_poprzedniego`, zanim moduł cokolwiek zbuduje.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.bledy import KsiegiError
from eliczydlo.ksiegi.sprawozdanie import Sprawozdanie, WierszSprawozdania

#: Przestrzenie nazw z nagłówków schematów wzorów i ich importów.
NS_MALA = "http://crd.gov.pl/wzor/2025/08/07/13818/"
NS_MIKRO = "http://crd.gov.pl/wzor/2025/08/12/13821/"
NS_STRUKTURA_MALA = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2025/07/31/eD/JednostkaMalaStruktury/"
NS_STRUKTURA_MIKRO = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2025/07/31/eD/JednostkaMikroStruktury/"
NS_DTSF = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2025/07/31/eD/StrukturyDanychSprFin/"
NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"
NS_STR = "http://crd.gov.pl/xml/schematy/struktura/2009/11/16/"

SCHEMAT_MALA = "SFJMAZ(2)_v1-0E_schemat.xsd"
SCHEMAT_MIKRO = "SFJMIZ(2)_v1-0E_schemat.xsd"

#: Kod formy prawnej spółki z o.o. w słowniku `TFormaPrawna` schematu.
FORMA_SP_ZOO = "17"

#: `TWybor1_2` z opisów pól schematu: 1 tak, 2 nie.
TAK = "1"
NIE = "2"

#: `P_5B` pyta, czy NIE istnieją okoliczności zagrożenia: 1 brak okoliczności, 2 wystąpiły.
#: Pytanie jest przeczące, więc „tak” zagrożenia daje kod 2 (sprawdzone w obu schematach).
ZAGROZENIE_BRAK = "1"
ZAGROZENIE_WYSTAPILO = "2"

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class AdresSiedziby:
    """Siedziba w `AdresPol` wzoru. Kod kraju to zawsze PL (stała schematu), a
    ulica i numer lokalu są opcjonalne; `None` to brak w configu."""

    wojewodztwo: str
    powiat: str
    gmina: str
    miejscowosc: str
    kod_pocztowy: str
    nr_domu: str
    ulica: str | None
    nr_lokalu: str | None


@dataclass(frozen=True)
class Podmiot:
    nazwa: str
    nip: str
    krs: str
    adres: AdresSiedziby


@dataclass(frozen=True)
class Naglowek:
    okres_od: date
    okres_do: date
    data_sporzadzenia: date
    #: Średnioroczne zatrudnienie w etatach (P_7 w obu wzorach).
    zatrudnienie: Decimal
    #: Obowiązek badania przez biegłego rewidenta (P_8 w obu wzorach).
    badanie: bool


@dataclass(frozen=True)
class Teksty:
    """Teksty z tabeli `sprawozdanie_teksty` i zasady z polityki rachunkowości."""

    uproszczenia: str
    kontynuacja: bool
    zagrozenie: bool
    zagrozenie_opis: str | None
    informacja_dodatkowa: str
    #: P_6A, P_6B, P_6C: metody wyceny, pomiar wyniku, sposób sporządzenia.
    zasady_wycena: tuple[str, ...]
    zasady_wynik: tuple[str, ...]
    zasady_sporzadzenie: tuple[str, ...]


def nazwa_pliku(rodzaj: str, rok: int) -> str:
    """Nazwa pliku w katalogu sprawozdania: wzór i rok, bez spacji i nawiasów."""
    wzor = "SFJMAZ" if rodzaj == "mala" else "SFJMIZ"
    return f"e-sprawozdanie-{wzor}-{rok}.xml"


def _grosze(wartosc: Decimal) -> str:
    return f"{wartosc.quantize(_GROSZ):.2f}"


def _wiersz(wiersze: tuple[WierszSprawozdania, ...], pozycja: str) -> WierszSprawozdania | None:
    for w in wiersze:
        if w.pozycja == pozycja:
            return w
    return None


def _kwoty(wiersze: tuple[WierszSprawozdania, ...], *pozycje: str) -> tuple[Decimal, Decimal]:
    """Suma kwoty bieżącej i poprzedniej pozycji; brak wiersza i brak roku poprzedniego to zero."""
    bieżaca = poprzednia = _ZERO
    for p in pozycje:
        w = _wiersz(wiersze, p)
        if w is not None:
            bieżaca += w.kwota
            poprzednia += _ZERO if w.kwota_poprzedni is None else w.kwota_poprzedni
    return bieżaca, poprzednia


def _odejmij(a: tuple[Decimal, Decimal], b: tuple[Decimal, Decimal]) -> tuple[Decimal, Decimal]:
    return a[0] - b[0], a[1] - b[1]


def _dodaj(*kwoty: tuple[Decimal, Decimal]) -> tuple[Decimal, Decimal]:
    return sum((k[0] for k in kwoty), _ZERO), sum((k[1] for k in kwoty), _ZERO)


class _Pisarz:
    """Buduje drzewo XML. Przestrzeń każdego elementu jest jawna, bo schematy
    rozróżniają je przez `elementFormDefault` (lokalne elementy typu z importu
    mają przestrzeń swojego schematu)."""

    def el(self, parent: etree._Element, ns: str, nazwa: str, tekst: str | None = None, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{ns}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    def pozycja(self, parent: etree._Element, ns: str, nazwa: str, kwoty: tuple[Decimal, Decimal]) -> etree._Element:
        """`TPozycjaSprawozdania`: KwotaA (bieżąca) i KwotaB (poprzednia). Grupa
        („w tym”) ma te same dwie kwoty; jej podpozycje dochodzą po nich."""
        e = self.el(parent, ns, nazwa)
        self.el(e, NS_DTSF, "KwotaA", _grosze(kwoty[0]))
        self.el(e, NS_DTSF, "KwotaB", _grosze(kwoty[1]))
        return e


def _adres(p: _Pisarz, parent: etree._Element, adres: AdresSiedziby) -> None:
    # Elementy AdresPol są lokalne w schemacie StrukturyDanychSprFin, więc mają jego przestrzeń.
    pol = p.el(parent, NS_DTSF, "AdresPol")
    p.el(pol, NS_DTSF, "KodKraju", "PL")
    p.el(pol, NS_DTSF, "Wojewodztwo", adres.wojewodztwo)
    p.el(pol, NS_DTSF, "Powiat", adres.powiat)
    p.el(pol, NS_DTSF, "Gmina", adres.gmina)
    if adres.ulica is not None:
        p.el(pol, NS_DTSF, "Ulica", adres.ulica)
    p.el(pol, NS_DTSF, "NrDomu", adres.nr_domu)
    if adres.nr_lokalu is not None:
        p.el(pol, NS_DTSF, "NrLokalu", adres.nr_lokalu)
    p.el(pol, NS_DTSF, "Miejscowosc", adres.miejscowosc)
    p.el(pol, NS_DTSF, "KodPocztowy", adres.kod_pocztowy)


def _informacje_ogolne(
    p: _Pisarz, parent: etree._Element, ns: str, podmiot: Podmiot, naglowek: Naglowek, teksty: Teksty
) -> None:
    """P_1 do P_8 wspólne dla małej i mikro. P_2 (czas działalności) i P_9/P_10
    (pozycje użytkownika) nie są wypełniane: schemat ich nie wymaga."""
    p1 = p.el(parent, ns, "P_1")
    p1a = p.el(p1, ns, "P_1A")
    p.el(p1a, NS_DTSF, "NazwaFirmy", podmiot.nazwa)
    _adres(p, p.el(p1a, NS_DTSF, "Siedziba"), podmiot.adres)
    p1b = p.el(p1, ns, "P_1B")
    p.el(p1b, ns, "FormaPrawna", FORMA_SP_ZOO)
    p.el(p1, ns, "P_1C", podmiot.nip)
    p.el(p1, ns, "P_1D", podmiot.krs)
    p3 = p.el(parent, ns, "P_3")
    p.el(p3, NS_DTSF, "DataOd", naglowek.okres_od.isoformat())
    p.el(p3, NS_DTSF, "DataDo", naglowek.okres_do.isoformat())
    p.el(parent, ns, "P_4", teksty.uproszczenia)
    p5 = p.el(parent, ns, "P_5")
    p.el(p5, ns, "P_5A", TAK if teksty.kontynuacja else NIE)
    p.el(p5, ns, "P_5B", ZAGROZENIE_WYSTAPILO if teksty.zagrozenie else ZAGROZENIE_BRAK)
    if teksty.zagrozenie and teksty.zagrozenie_opis is not None:
        p.el(p5, ns, "P_5C", teksty.zagrozenie_opis)
    p6 = p.el(parent, ns, "P_6")
    for nazwa, zasady in (
        ("P_6A", teksty.zasady_wycena),
        ("P_6B", teksty.zasady_wynik),
        ("P_6C", teksty.zasady_sporzadzenie),
    ):
        for zasada in zasady:
            p.el(p6, ns, nazwa, zasada)
    p.el(parent, ns, "P_7", _grosze(naglowek.zatrudnienie))
    p.el(parent, ns, "P_8", TAK if naglowek.badanie else NIE)


def _naglowek_dokumentu(
    p: _Pisarz, parent: etree._Element, ns_tresc: str, ns_struktura: str, naglowek: Naglowek,
    kod: str, kod_systemowy: str, wariant: str,
) -> None:
    n = p.el(parent, ns_tresc, "Naglowek")
    p.el(n, NS_DTSF, "OkresOd", naglowek.okres_od.isoformat())
    p.el(n, NS_DTSF, "OkresDo", naglowek.okres_do.isoformat())
    p.el(n, NS_DTSF, "DataSporzadzenia", naglowek.data_sporzadzenia.isoformat())
    p.el(n, ns_struktura, "KodSprawozdania", kod, kodSystemowy=kod_systemowy, wersjaSchemy="1-0E")
    p.el(n, ns_struktura, "WariantSprawozdania", wariant)


def _dokument(ns_tresc: str, nazwa_jednostki: str) -> tuple[etree._Element, etree._Element]:
    """Korzeń `Dokument` z pustymi `OpisDokumentu` i `DaneDokumentu` (schemat nie wymaga
    ich treści) oraz `TrescDokumentu` z formatem 90 i kodowaniem XML."""
    root = etree.Element(
        f"{{{ns_tresc}}}Dokument",
        nsmap={None: ns_tresc, "dtsf": NS_DTSF, "etd": NS_ETD, "str": NS_STR},
    )
    p = _Pisarz()
    p.el(root, ns_tresc, "OpisDokumentu")
    p.el(root, ns_tresc, "DaneDokumentu")
    tresc = p.el(root, ns_tresc, "TrescDokumentu", format="90", kodowanie="XML")
    jednostka = p.el(tresc, ns_tresc, nazwa_jednostki)
    return root, jednostka


def _zbuduj_mala(spr: Sprawozdanie, podmiot: Podmiot, naglowek: Naglowek, teksty: Teksty) -> etree._Element:
    root, jednostka = _dokument(NS_MALA, "JednostkaMala")
    p = _Pisarz()
    _naglowek_dokumentu(
        p, jednostka, NS_MALA, NS_STRUKTURA_MALA, naglowek,
        "SprFinJednostkaMalaWZlotych", "SFJMAZ (2)", "2",
    )
    wprowadzenie = p.el(jednostka, NS_MALA, "WprowadzenieDoSprawozdaniaFinansowegoJednostkaMala")
    _informacje_ogolne(p, wprowadzenie, NS_MALA, podmiot, naglowek, teksty)
    _bilans_mala(p, p.el(jednostka, NS_MALA, "BilansJednostkaMala"), spr.aktywa, spr.pasywa)
    _rzis_mala(p, p.el(jednostka, NS_MALA, "RZiSJednostkaMala"), spr.rzis)
    _dodatkowe(p, jednostka, NS_MALA, "DodatkoweInformacjeIObjasnieniaJednostkaMala", teksty)
    return root


def _bilans_mala(p: _Pisarz, bilans: etree._Element, aktywa: tuple[WierszSprawozdania, ...], pasywa: tuple[WierszSprawozdania, ...]) -> None:
    """Bilans zał. 5. Każda grupa i „Aktywa”/„Pasywa” niesie sumę; podpozycje tylko te, które program liczy."""
    ns = NS_STRUKTURA_MALA
    a_trwale = _dodaj(_kwoty(aktywa, "A.I"), _kwoty(aktywa, "A.II"), _kwoty(aktywa, "A.IV"))
    b_obrotowe = _kwoty(aktywa, "B.I", "B.II", "B.III", "B.IV")
    naleznosci_kapital = _kwoty(aktywa, "C")
    kapital = _kwoty(pasywa, "A.I", "A.II", "A.IV", "A.V", "A.VI", "A.VII")
    zobowiazania = _kwoty(pasywa, "B.I", "B.II", "B.III", "B.IV")
    el_aktywa = p.pozycja(bilans, ns, "Aktywa", _dodaj(a_trwale, b_obrotowe, naleznosci_kapital))
    el_a = p.pozycja(el_aktywa, ns, "Aktywa_A", a_trwale)
    p.pozycja(el_a, ns, "Aktywa_A_I", _kwoty(aktywa, "A.I"))
    el_a_ii = p.pozycja(el_a, ns, "Aktywa_A_II", _kwoty(aktywa, "A.II"))
    _wtym(p, el_a_ii, aktywa, "A.II.1 w tym", "Aktywa_A_II_1")
    _wtym(p, el_a_ii, aktywa, "A.II.2 w tym", "Aktywa_A_II_2")
    p.pozycja(el_a, ns, "Aktywa_A_IV", _kwoty(aktywa, "A.IV"))
    el_b = p.pozycja(el_aktywa, ns, "Aktywa_B", b_obrotowe)
    p.pozycja(el_b, ns, "Aktywa_B_I", _kwoty(aktywa, "B.I"))
    el_b_ii = p.pozycja(el_b, ns, "Aktywa_B_II", _kwoty(aktywa, "B.II"))
    _wtym(p, el_b_ii, aktywa, "B.II.A w tym", "Aktywa_B_II_A")
    el_b_iii = p.pozycja(el_b, ns, "Aktywa_B_III", _kwoty(aktywa, "B.III"))
    if _wiersz(aktywa, "B.III.A w tym") is not None:
        el_b_iii_a = p.pozycja(el_b_iii, ns, "Aktywa_B_III_A", _kwoty(aktywa, "B.III.A w tym"))
        _wtym(p, el_b_iii_a, aktywa, "B.III.A.1 w tym", "Aktywa_B_III_A_1")
    p.pozycja(el_b, ns, "Aktywa_B_IV", _kwoty(aktywa, "B.IV"))
    p.pozycja(el_aktywa, ns, "Aktywa_C", naleznosci_kapital)

    el_pasywa = p.pozycja(bilans, ns, "Pasywa", _dodaj(kapital, zobowiazania))
    el_pa = p.pozycja(el_pasywa, ns, "Pasywa_A", kapital)
    p.pozycja(el_pa, ns, "Pasywa_A_I", _kwoty(pasywa, "A.I"))
    p.pozycja(el_pa, ns, "Pasywa_A_II", _kwoty(pasywa, "A.II"))
    p.pozycja(el_pa, ns, "Pasywa_A_IV", _kwoty(pasywa, "A.IV"))
    p.pozycja(el_pa, ns, "Pasywa_A_V", _kwoty(pasywa, "A.V"))
    p.pozycja(el_pa, ns, "Pasywa_A_VI", _kwoty(pasywa, "A.VI"))
    p.pozycja(el_pa, ns, "Pasywa_A_VII", _kwoty(pasywa, "A.VII"))
    el_pb = p.pozycja(el_pasywa, ns, "Pasywa_B", zobowiazania)
    p.pozycja(el_pb, ns, "Pasywa_B_I", _kwoty(pasywa, "B.I"))
    el_pb_ii = p.pozycja(el_pb, ns, "Pasywa_B_II", _kwoty(pasywa, "B.II"))
    _wtym(p, el_pb_ii, pasywa, "B.II w tym", "Pasywa_B_II_1")
    el_b_iii = p.pozycja(el_pb, ns, "Pasywa_B_III", _kwoty(pasywa, "B.III"))
    _wtym(p, el_b_iii, pasywa, "B.III w tym", "Pasywa_B_III_A")
    _wtym(p, el_b_iii, pasywa, "B.III.B w tym", "Pasywa_B_III_B")
    p.pozycja(el_pb, ns, "Pasywa_B_IV", _kwoty(pasywa, "B.IV"))


def _wtym(
    p: _Pisarz, parent: etree._Element, wiersze: tuple[WierszSprawozdania, ...], oznaczenie: str, nazwa: str
) -> None:
    """Podpozycja „w tym” jako dziecko pozycji nadrzędnej. Brak wiersza (zero w obu
    kolumnach) to brak elementu: schemat ma te elementy jako opcjonalne."""
    if _wiersz(wiersze, oznaczenie) is not None:
        p.pozycja(parent, NS_STRUKTURA_MALA, nazwa, _kwoty(wiersze, oznaczenie))


def _rzis_mala(p: _Pisarz, rzis_el: etree._Element, rzis: tuple[WierszSprawozdania, ...]) -> None:
    """RZiS wariantu porównawczego zał. 5. H i J są wymagane przez schemat i liczą się z pozycji programu."""
    ns = NS_STRUKTURA_MALA
    por = p.el(rzis_el, ns, "RZiSPor")
    przychody = _kwoty(rzis, "A.I")
    koszty_sprzedazy = _kwoty(rzis, "B.I", "B.II", "B.III", "B.IV", "B.V", "B.VI")
    zysk_sprzedazy = _odejmij(przychody, koszty_sprzedazy)
    ko = _kwoty(rzis, "D")
    ke = _kwoty(rzis, "E")
    kf = _kwoty(rzis, "F")
    kg = _kwoty(rzis, "G")
    brutto = _odejmij(_dodaj(zysk_sprzedazy, ko, kf), _dodaj(ke, kg))
    podatek = _kwoty(rzis, "I")
    netto = _odejmij(brutto, podatek)

    a = p.pozycja(por, ns, "A", przychody)
    p.pozycja(a, ns, "A_I", _kwoty(rzis, "A.I"))
    b = p.pozycja(por, ns, "B", koszty_sprzedazy)
    p.pozycja(b, ns, "B_I", _kwoty(rzis, "B.I"))
    p.pozycja(b, ns, "B_II", _kwoty(rzis, "B.II"))
    p.pozycja(b, ns, "B_III", _kwoty(rzis, "B.III"))
    p.pozycja(b, ns, "B_IV", _kwoty(rzis, "B.IV"))
    b_v = p.pozycja(b, ns, "B_V", _kwoty(rzis, "B.V"))
    if _wiersz(rzis, "B.V w tym") is not None:
        p.pozycja(b_v, ns, "B_V_1", _kwoty(rzis, "B.V w tym"))
    b_vi = p.pozycja(b, ns, "B_VI", _kwoty(rzis, "B.VI"))
    if _wiersz(rzis, "B.VI w tym") is not None:
        p.pozycja(b_vi, ns, "B_VI_1", _kwoty(rzis, "B.VI w tym"))
    p.pozycja(por, ns, "C", zysk_sprzedazy)
    p.pozycja(por, ns, "D", ko)
    p.pozycja(por, ns, "E", ke)
    p.pozycja(por, ns, "F", kf)
    p.pozycja(por, ns, "G", kg)
    p.pozycja(por, ns, "H", brutto)
    p.pozycja(por, ns, "I", podatek)
    p.pozycja(por, ns, "J", netto)


def _dodatkowe(p: _Pisarz, jednostka: etree._Element, ns: str, nazwa: str, teksty: Teksty) -> None:
    """Informacja dodatkowa (art. 45 ust. 1 pkt 2); jeden akapit to jedna pozycja `TInformacjaDodatkowa`."""
    dod = p.el(jednostka, ns, nazwa)
    info = p.el(dod, ns, "DodatkoweInformacjeIObjasnienia")
    p.el(info, NS_DTSF, "Opis", teksty.informacja_dodatkowa)


def _zbuduj_mikro(spr: Sprawozdanie, podmiot: Podmiot, naglowek: Naglowek, teksty: Teksty) -> etree._Element:
    root, jednostka = _dokument(NS_MIKRO, "JednostkaMikro")
    p = _Pisarz()
    _naglowek_dokumentu(
        p, jednostka, NS_MIKRO, NS_STRUKTURA_MIKRO, naglowek,
        "SprFinJednostkaMikroWZlotych", "SFJMIZ (2)", "2",
    )
    informacje = p.el(jednostka, NS_MIKRO, "InformacjeOgolneJednostkaMikro")
    _informacje_ogolne(p, informacje, NS_MIKRO, podmiot, naglowek, teksty)
    _bilans_mikro(p, p.el(jednostka, NS_MIKRO, "BilansJednostkaMikro"), spr.aktywa, spr.pasywa)
    _rzis_mikro(p, p.el(jednostka, NS_MIKRO, "RZiSJednostkaMikro"), spr.rzis)
    _dodatkowe(p, jednostka, NS_MIKRO, "DodatkoweInformacjeIObjasnieniaJednostkaMala", teksty)
    return root


def _bilans_mikro(p: _Pisarz, bilans: etree._Element, aktywa: tuple[WierszSprawozdania, ...], pasywa: tuple[WierszSprawozdania, ...]) -> None:
    """Bilans zał. 4 z tych samych pozycji co zał. 5 (zob. docstring modułu). Pozycji D aktywów
    (udziały własne) program nie liczy, więc jej nie ma; C (należne wpłaty) idzie jak w zał. 5."""
    ns = NS_STRUKTURA_MIKRO
    a_trwale = _kwoty(aktywa, "A.I", "A.II", "A.IV")
    b_obrotowe = _kwoty(aktywa, "B.I", "B.II", "B.III", "B.IV")
    naleznosci_kapital = _kwoty(aktywa, "C")
    kapital = _kwoty(pasywa, "A.I", "A.II", "A.IV", "A.V", "A.VI", "A.VII")
    zobowiazania = _kwoty(pasywa, "B.I", "B.II", "B.III", "B.IV")
    el_aktywa = p.pozycja(bilans, ns, "Aktywa", _dodaj(a_trwale, b_obrotowe, naleznosci_kapital))
    p.pozycja(el_aktywa, ns, "Aktywa_A", a_trwale)
    el_b = p.pozycja(el_aktywa, ns, "Aktywa_B", b_obrotowe)
    p.pozycja(el_b, ns, "Aktywa_B_1", _kwoty(aktywa, "B.I"))
    p.pozycja(el_b, ns, "Aktywa_B_2", _kwoty(aktywa, "B.II"))
    p.pozycja(el_aktywa, ns, "Aktywa_C", naleznosci_kapital)

    el_pasywa = p.pozycja(bilans, ns, "Pasywa", _dodaj(kapital, zobowiazania))
    el_a = p.pozycja(el_pasywa, ns, "Pasywa_A", kapital)
    p.pozycja(el_a, ns, "Pasywa_A_1", _kwoty(pasywa, "A.I"))
    el_b = p.pozycja(el_pasywa, ns, "Pasywa_B", zobowiazania)
    p.pozycja(el_b, ns, "Pasywa_B_1", _kwoty(pasywa, "B.I"))
    p.pozycja(el_b, ns, "Pasywa_B_2", _kwoty(pasywa, "B.II", "B.III w tym"))


def _rzis_mikro(p: _Pisarz, rzis_el: etree._Element, rzis: tuple[WierszSprawozdania, ...]) -> None:
    """RZiS zał. 4: pozycje zał. 5 sumowane według mapowania z docstringu modułu."""
    ns = NS_STRUKTURA_MIKRO
    przychody = _kwoty(rzis, "A.I")
    koszty = _kwoty(rzis, "B.I", "B.II", "B.III", "B.IV", "B.V", "B.VI")
    pozostale_przychody = _kwoty(rzis, "D", "F")
    pozostale_koszty = _kwoty(rzis, "E", "G")
    podatek = _kwoty(rzis, "I")
    netto = _odejmij(_dodaj(przychody, pozostale_przychody), _dodaj(koszty, pozostale_koszty, podatek))

    p.pozycja(rzis_el, ns, "A", przychody)
    b = p.pozycja(rzis_el, ns, "B", koszty)
    p.pozycja(b, ns, "B_I", _kwoty(rzis, "B.I"))
    p.pozycja(b, ns, "B_II", _kwoty(rzis, "B.II"))
    p.pozycja(b, ns, "B_III", _kwoty(rzis, "B.IV", "B.V"))
    p.pozycja(b, ns, "B_IV", _kwoty(rzis, "B.III", "B.VI"))
    p.pozycja(rzis_el, ns, "C", pozostale_przychody)
    p.pozycja(rzis_el, ns, "D", pozostale_koszty)
    p.pozycja(rzis_el, ns, "E", podatek)
    p.pozycja(rzis_el, ns, "F", netto)


def zbuduj(
    rodzaj: str,
    spr: Sprawozdanie,
    *,
    podmiot: Podmiot,
    naglowek: Naglowek,
    teksty: Teksty,
    katalog_xsd: Path,
) -> bytes:
    """XML e-Sprawozdania (`mala` albo `mikro`), zwalidowany schematem wzoru PRZED zwróceniem.

    Deterministyczny: te same dane dają te same bajty. Niezgodność ze schematem to
    `KsiegiError`, a nie plik na dysku (reguła twarda 8 z AGENTS.md)."""
    if rodzaj == "mala":
        root = _zbuduj_mala(spr, podmiot, naglowek, teksty)
        schemat = SCHEMAT_MALA
    elif rodzaj == "mikro":
        root = _zbuduj_mikro(spr, podmiot, naglowek, teksty)
        schemat = SCHEMAT_MIKRO
    else:
        raise ValueError(f"rodzaj {rodzaj!r} nie jest obsługiwany")
    xml = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
    wynik = WalidatorXSD(katalog_xsd / schemat).waliduj(xml)
    if not wynik.ok:
        raise KsiegiError(
            f"e-Sprawozdanie ({rodzaj}) nie przechodzi schematu {schemat} — plik nie powstał:\n  "
            + "\n  ".join(wynik.bledy[:10]),
            kod="ksiegi.sprawozdanie_xml_niezgodne",
        )
    # Builder pisze tylko pozycje z listy wzoru. Pozycja spoza niej (np. pasywa A.III) znika z pliku po cichu,
    # więc sumy pliku muszą zgadzać się z bilansem, a nie tylko przechodzić XSD.
    aktywa_w_pliku = _kwota_elementu(root, "Aktywa")
    pasywa_w_pliku = _kwota_elementu(root, "Pasywa")
    if aktywa_w_pliku != spr.suma_aktywow or pasywa_w_pliku != spr.suma_pasywow:
        raise KsiegiError(
            f"e-Sprawozdanie ({rodzaj}) nie niesie wszystkich pozycji bilansu: w pliku aktywa {aktywa_w_pliku}, "
            f"pasywa {pasywa_w_pliku}, a w bilansie {spr.suma_aktywow} i {spr.suma_pasywow}. Pozycja spoza wzoru "
            "nie wchodzi do pliku, więc plik nie powstał.",
            kod="ksiegi.xml_pozycja_poza_wzorem",
        )
    return xml


def _kwota_elementu(root: etree._Element, nazwa: str) -> Decimal:
    """Kwota bieżąca sumy (`KwotaA`) elementu o tej nazwie lokalnej, np. `Aktywa` albo `Pasywa`."""
    wynik = root.xpath(f"//*[local-name()='{nazwa}']/*[local-name()='KwotaA']/text()")
    return Decimal(wynik[0])
