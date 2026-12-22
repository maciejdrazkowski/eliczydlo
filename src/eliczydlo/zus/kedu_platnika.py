"""Plik KEDU 5.7 płatnika składek: deklaracja ZUS DRA i imienne raporty RCA.

Zakres: płatnik z pracownikami i zleceniobiorcami oraz członkami zarządu
z wynagrodzeniem (kody 01 10 xx, 04 11 xx, 22 50 xx). Jeden plik zawiera
jedną deklarację ZUSDRA (sumy wszystkich osób) i, gdy są osoby z pozycją na liście,
jeden raport ZUSRCA z blokiem III na każdą parę osoba + kod tytułu. Osoba, której cały
czas pokrywa zasiłek ZUS, nie ma bloku RCA: jej okres niesie ZUSRSA. Bez żadnej osoby
w RCA DRA ma zerowe sumy i tylko RSA; XSD (`t_KEDU`) wymaga jednego elementu z wyboru, a ZUSDRA go spełnia.
Gdy są nieobecności z wynagrodzeniem za czas
choroby, plik niesie też jeden ZUSRSA z blokiem III na każdą nieobecność (kod 331), a zasiłki wypłacane przez ZUS za miesiąc DRA bez dni i kwoty.
Płatnikiem jest spółka (nazwa skrócona w II.p6) albo JDG z pracownikami (osoba fizyczna w II.p3, p7–p9); właściciel
JDG jest wtedy jednym z bloków III z kodem swojego okresu ubezpieczenia. Gdy taki właściciel jest na Małym ZUS Plus
w styczniu albo w pierwszym miesiącu tej formy, plik niesie też ZUSRCA2 (RCA cz. II) z jego przychodem, dochodem,
formą opodatkowania i podstawą (art. 18c ust. 9 pkt 1 u.s.u.s.). Gdy płatnik ma osoby w RCA, tę informację
niosą imienne raporty, a nie deklaracja ZUSDRA2 dla samego właściciela (art. 47 ust. 2 u.s.u.s.).
Moduł niczego nie liczy poza sumami kontrolnymi formularza; składki
przychodzą gotowe z zatwierdzonych pozycji listy płac (`place.lista`) albo
z kartoteki właściciela (`uslugi.zus`), a sumy DRA są wyprowadzane z tych
bloków.

Wypadkowa rozdziela się według tego, kto ją finansuje (jedna reguła dla
całego pliku):

* właściciel JDG finansuje wypadkową z własnych środków (art. 16 ust. 4 pkt 1
  u.s.u.s.): RCA III.B p10 i DRA IV.23 („finansowane przez ubezpieczonych”);
* pracownik (art. 16 ust. 3 u.s.u.s.): RCA III.B p14 i DRA IV.26
  („finansowane przez płatnika składek”).

IV.20 i IV.21 niosą sumę obu części, a III.B p29 musi zgadzać się z IV.37.

Źródła elementów i pól (niczego spoza nich):

* schemat `core/schematy_xsd/kedu_5_7.xsd` (namespace
  `http://www.zus.pl/2026/KEDU_5_7`; typy `t_DRA`, `t_RCA`, `t_DDORCA`);
* Załącznik nr 1 do specyfikacji EWD 2.27 („Zakres informacyjny dokumentu
  ZUS DRA” i „ZUS RCA”, ZUS BIP: Wymagania dla oprogramowania
  interfejsowego), rozdziały DRA I–XIII i RCA I–IV, III.A–III.C;
* wzorcowy `DRA_RCA.xml` z zestawu testowego ZUS dla wymiaru czasu pracy
  (001/001 przy umowie o pracę) i dla zgodności łącznej składki
  (RCA III.B p29 sumuje się do DRA IV.37).

Pola pomijane i dlaczego:

* blok X i XI (deklaracja dochodu i forma opodatkowania) — dotyczą osoby
  opłacającej składki wyłącznie za siebie, a płatnik spółki takiej nie ma;
* RCA III.D oraz pola PFRON i Fundusza Kościelnego — program ich nie liczy,
  a XSD ich nie wymaga (minOccurs=0). Składki z budżetu za wakacje składkowe (III.B p15–p18)
  niesie osobny raport ZUSRCA z kodem wakacyjnym (`DaneDraRca.osoby_budzetowe`), art. 47 ust. 2fa u.s.u.s.;
* RCA III.E (forma, dochód, podstawa i składka zdrowotna właściciela JDG z pracownikami, poradnik ZUS RCA)
  jest wpisywane dla właściciela: skala p1–p4, liniowy p5–p8, ryczałt p12–p17 (układ jak w bloku XI DRA,
  EWD 2.27, przychód narastająco w p13);
* RCA III.F (roczne rozliczenie składki zdrowotnej) tylko u właściciela JDG z pracownikami
  w kwietniu: poradnik ZUS DRA, „w ZUS RCA (blok III.F), jeżeli opłacasz składki za inne osoby”.
  Dopłata z tego rozliczenia wchodzi do VI.02 i IX.02 (ten sam blok poradnika: „Wysokość dopłaty
  należy również wykazać w blokach VI i IX”); zwrot idzie tylko do III.F p20 i p29 (przypis 8 poradnika:
  nadpłatę zalicza ZUS z urzędu), VI i IX zostają bez zmian;
* III.B p27 (obniżenie podstawy w pracowniczym programie emerytalnym) i p28
  (wpłata w ramach pracowniczego planu kapitałowego finansowana przez płatnika,
  EWD 2.27, Załącznik 1, s. 13). Wpłaty PPK idą do instytucji finansowej, nie do
  ZUS (art. 28 ust. 2 ustawy o PPK), więc w DRA p28 zostaje puste także przy `uczestniczy`;
* RCA III.B p2 (informacja o przekroczeniu rocznej podstawy wymiaru składek, wartość 2 przy płatniku składek):
  tylko gdy roczny limit 30-krotności ograniczył podstawę E i R tej osoby w miesiącu (`OsobaRca.przekroczenie_limitu`):
  z listy płac pracownika, w raporcie właściciela za siebie bez wakacji (pole 02 ZUS RCA: wypełnij, gdy ubezpieczony
  przekroczy roczną podstawę) i w raporcie właściciela z budżetem za wakacje (przykłady 5 i 6 instrukcji). Raport
  właściciela za siebie obok raportu wakacyjnego tego pola nie niesie ("tego pola nie wypełnia", przykłady 1, 5 i 6).
* pozostałe pola bloku III.B z zerową kwotą są pomijane: XSD ma je jako
  opcjonalne (minOccurs=0).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.zus.kedu import (
    PLIK_XSD,
    PRZESTRZEN_NAZW,
    WERSJA_SCHEMATU,
    DaneDraCz2,
    RocznaSkladkaWlasciciela,
    _kwota,
    sprawdz_termin_przesylania,
    zapisz_blok_cz2,
    zapisz_blok_rocznego,
)

_ZERO = Decimal("0.00")
_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")

@dataclass(frozen=True)
class ZdrowotnaWlascicielaRca:
    """RCA III.E (t_ZDR) właściciela JDG z pracownikami: forma opodatkowania obowiązująca w miesiącu,
    podstawa i składka na ubezpieczenie zdrowotne (poradnik ZUS RCA, III.E). Skala i liniowy niosą dochód
    miesiąca poprzedzającego; ryczałt nie ma dochodu, niesie przychód narastająco w roku."""

    #: 'skala', 'liniowy' albo 'ryczalt'.
    forma: str
    #: Dochód miesiąca poprzedzającego (skala p2, liniowy p6); None przy ryczałcie.
    dochod: Decimal | None
    podstawa: Decimal
    skladka: Decimal
    #: Przychód narastająco w roku do końca okresu (ryczałt p13); None przy skali i liniowym.
    przychod: Decimal | None = None


@dataclass(frozen=True)
class OsobaRca:
    """Blok ZUSRCA III: jedna osoba i jeden kod tytułu w miesiącu, z sumami
    wszystkich jej pozycji tego kodu. Kwoty są gotowe (po zaokrągleniach
    listy); moduł ich nie przelicza."""

    nazwisko: str
    imie: str
    pesel: str
    kod_tytulu: str
    #: Umowa o pracę: blok III.B p3, wymiar czasu pracy jako (licznik, mianownik) z umowy.
    #: Zleceniobiorca i członek zarządu nie mają wymiaru czasu pracy, więc `None` i bloku nie ma.
    wymiar: tuple[int, int] | None
    #: III.B p4: podstawa składek emerytalnej i rentowej; 0 gdy brak E/R.
    podstawa_emerytalna: Decimal
    #: III.B p5: podstawa składki chorobowej; 0 gdy brak chorobowego.
    podstawa_chorobowa: Decimal
    #: III.B p6: podstawa składki wypadkowej; 0 gdy brak wypadkowego.
    podstawa_wypadkowa: Decimal
    #: III.B p7 — składka emerytalna finansowana przez ubezpieczonego.
    emerytalne_ub: Decimal
    #: III.B p8 — składka rentowa finansowana przez ubezpieczonego.
    rentowe_ub: Decimal
    #: III.B p9 — składka chorobowa finansowana przez ubezpieczonego.
    chorobowe_ub: Decimal
    #: III.B p11 — składka emerytalna finansowana przez płatnika.
    emerytalne_pl: Decimal
    #: III.B p12 — składka rentowa finansowana przez płatnika.
    rentowe_pl: Decimal
    #: III.B p14 — składka wypadkowa finansowana przez płatnika (pracownik,
    #: art. 16 ust. 3 u.s.u.s.).
    wypadkowe_pl: Decimal
    #: III.C p1 — podstawa wymiaru składki zdrowotnej.
    podstawa_zdrowotna: Decimal
    #: III.C p4 — składka zdrowotna finansowana przez ubezpieczonego.
    zdrowotna: Decimal
    #: III.B p10 — składka wypadkowa finansowana przez ubezpieczonego: właściciel
    #: JDG (art. 16 ust. 4 pkt 1 u.s.u.s.). Dla pracownika 0.
    wypadkowe_ub: Decimal = _ZERO
    #: III.F: roczne rozliczenie składki zdrowotnej. Tylko właściciel JDG w kwietniu; dla pozostałych None.
    roczna: RocznaSkladkaWlasciciela | None = None
    #: III.E: forma, dochód, podstawa i składka zdrowotna właściciela JDG z pracownikami; None dla pracownika.
    zdrowotna_e: ZdrowotnaWlascicielaRca | None = None
    #: III.B p2 = 2: podstawa E i R osoby w tym miesiącu ograniczona rocznym limitem (30-krotność), więc
    #: płatnik informuje o przekroczeniu. Ustawia `uslugi.zus`: z listy płac albo dla właściciela, gdy limit obciął jego E i R.
    przekroczenie_limitu: bool = False
    #: III.B p15–p18: składki finansowane przez budżet państwa za wakacje składkowe (art. 16 ust. 4a u.s.u.s.).
    #: Niesie je raport z kodem wakacyjnym; poza wakacjami zero.
    budzet_emerytalne: Decimal = _ZERO
    budzet_rentowe: Decimal = _ZERO
    budzet_chorobowe: Decimal = _ZERO
    budzet_wypadkowe: Decimal = _ZERO
    #: III.C: raport z kodem wakacyjnym jej nie niesie (idzie w raporcie właściciela). Osoba bez wypłaty w miesiącu
    #: (zerowy blok) nie ma składki zdrowotnej do wykazania, więc też bez III.C.
    ma_zdrowotna: bool = True

    def skladki_spoleczne(self) -> Decimal:
        """III.B p29: suma od p. 07 do p. 26 (poradnik ZUS RCA): składki ubezpieczonego, płatnika i budżetu."""
        return (
            self.emerytalne_ub
            + self.rentowe_ub
            + self.chorobowe_ub
            + self.wypadkowe_ub
            + self.emerytalne_pl
            + self.rentowe_pl
            + self.wypadkowe_pl
            + self.budzet_emerytalne
            + self.budzet_rentowe
            + self.budzet_chorobowe
            + self.budzet_wypadkowe
        )


@dataclass(frozen=True)
class PlatnikOsoba:
    """Płatnik będący osobą fizyczną (JDG): II.p3 PESEL, II.p7–p9 nazwisko,
    imię i data urodzenia, tak jak w deklaracji właściciela (`kedu.buduj_xml`)."""

    pesel: str
    nazwisko: str
    imie: str
    data_urodzenia: date


@dataclass(frozen=True)
class NieobecnoscRsa:
    """Blok ZUSRSA III: jedna nieobecność jednej osoby z listy. Kwota to wynagrodzenie
    wypłacone za `liczba_dni` dni (III.B p6); moduł jej nie przelicza."""

    nazwisko: str
    imie: str
    pesel: str
    #: Kod tytułu z pozycji tej umowy, ten sam, który idzie do RCA.
    kod_tytulu: str
    #: III.B p2: kod świadczenia/przerwy (trzy cyfry, np. 331).
    kod_swiadczenia: str
    okres_od: date
    okres_do: date
    #: III.B p5, dni zasiłkowe. None dla zasiłku wypłacanego przez ZUS (XSD: minOccurs=0).
    liczba_dni: int | None
    #: III.B p6, wynagrodzenie za te dni. None dla zasiłku wypłacanego przez ZUS.
    kwota: Decimal | None


@dataclass(frozen=True)
class DaneDraRca:
    """Wszystko, co wchodzi do pliku płatnika. `stopa_wypadkowa` to tekst
    w postaci '1.67' (tak trzyma ją kartoteka), `fp_fs` i `fgsp` to sumy
    z pozycji list za cały okres. Płatnik to zawsze nazwa skrócona (II.p6, spółka i JDG); JDG dokłada
    osobę fizyczną (`platnik_osoba`: II.p3 i p7–p9)."""

    okres: str
    nip: str
    regon: str | None
    nazwa_skrocona: str
    platnik_osoba: PlatnikOsoba | None
    stopa_wypadkowa: str
    fp_fs: Decimal
    fgsp: Decimal
    osoby: tuple[OsobaRca, ...]
    data_wypelnienia: date
    producent: str
    symbol: str
    wersja: str
    #: I.p1 (`TERMIN_DO_15` albo `TERMIN_DO_20`), wybierany z formy prawnej płatnika.
    termin_przesylania: str
    #: DRA V.01: zasiłki chorobowe wypłacone przez płatnika za miesiąc należności (suma kwot ZUSRSA).
    zasilki_z_ubezpieczenia_chorobowego: Decimal
    #: DRA V.02: wynagrodzenie płatnika od tych zasiłków (`place.zasilki`); 0 bez zasiłków.
    wynagrodzenie_od_zasilkow: Decimal
    #: DRA V.03: zasiłki wypadkowe (314) wypłacone przez płatnika; 0 bez zasiłków wypadkowych.
    #: VIII.03: składka na FEP za okres (suma z zatwierdzonych pozycji); wchodzi do IX.02. Zero bez pracowników z FEP.
    fep: Decimal
    #: VIII.01: liczba pracowników (osob), za których płatnik opłaca składkę na FEP.
    liczba_pracownikow_fep: int
    #: VIII.02: liczba stanowisk pracy w szczególnych warunkach albo o szczególnym charakterze (art. 46 ust. 4 pkt 6c
    #: u.s.u.s.). Program jej nie zna: podaje ją człowiek przy budowie pliku, a przy pracownikach z FEP bez niej `buduj_xml` odmawia.
    liczba_stanowisk_fep: int | None = None
    zasilki_wypadkowe: Decimal = Decimal("0")
    #: Nieobecności z zatwierdzonych list za okres; pusta krotka = brak ZUSRSA w pliku.
    nieobecnosci: tuple[NieobecnoscRsa, ...] = ()
    #: Osoby z raportem wakacyjnym (kod z 05 14, 05 74 albo 05 94, III.B p15–p18). Osobny ZUSRCA przed raportem
    #: `osoby`; ich składki nie wchodzą do IV.37 ani IX.02, tylko do IV.10–IV.12 i IV.28–IV.30 (budżet).
    osoby_budzetowe: tuple[OsobaRca, ...] = ()
    #: ZUSRCA2 (RCA cz. II): właściciel JDG na Małym ZUS Plus w styczniu albo w pierwszym miesiącu MZP,
    #: gdy płatnik zgłasza osoby w RCA (art. 18c ust. 9 pkt 1 u.s.u.s.). Bez osób w RCA blok nie ma sensu.
    cz2: DaneDraCz2 | None = None


def _suma(wartosci: Iterable[Decimal]) -> Decimal:
    return sum(wartosci, _ZERO)


def _dziesietna(wezel: etree._Element, xpath: str) -> Decimal:
    """Wartość elementu z XML-u, już po zbudowaniu, sprawdzona niezależnie od
    sum policzonych w Pythonie."""
    znalezione = wezel.xpath(xpath, namespaces={"k": PRZESTRZEN_NAZW})
    if len(znalezione) != 1:
        raise NieprawidloweDaneError(f"Brak jednoznacznego pola {xpath} w KEDU płatnika.", kod="zus.dra_rca_kedu")
    return Decimal(znalezione[0].text)


def _suma_wezlow(wezel: etree._Element, xpath: str) -> Decimal:
    return sum((Decimal(e.text) for e in wezel.xpath(xpath, namespaces={"k": PRZESTRZEN_NAZW})), _ZERO)


def _kontrola_sum(root: etree._Element) -> None:
    """Sumy DRA i RCA liczone z ZAPISANEGO XML-u: Σ RCA = DRA pole po polu
    (III.B p29 = IV.37, III.C p4 = VI.02) i IX.02 = IV.37 + VI.07 + VII.03.
    Rozjazd to odmowa, nie plik."""
    iv_37 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:IV/k:p37")
    vi_02 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:VI/k:p2")
    vi_07 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:VI/k:p7")
    vii_03 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:VII/k:p3")
    viii_03 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:VIII/k:p3")
    ix_02 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:IX/k:p2")
    v_01 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:V/k:p1")
    v_02 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:V/k:p2")
    v_03 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:V/k:p3")
    v_05 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:V/k:p5")
    rca_29 = _suma_wezlow(root, "/k:KEDU/k:ZUSRCA/k:III/k:B/k:p29")
    # Składki z budżetu: III.B p15–p18 po wszystkich raportach idą do DRA IV.12 (em+rent) i IV.30 (chor+wyp).
    iv_12 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:IV/k:p12")
    iv_30 = _dziesietna(root, "/k:KEDU/k:ZUSDRA/k:IV/k:p30")
    rca_bud = (
        _suma_wezlow(root, "/k:KEDU/k:ZUSRCA/k:III/k:B/k:p15")
        + _suma_wezlow(root, "/k:KEDU/k:ZUSRCA/k:III/k:B/k:p16")
        + _suma_wezlow(root, "/k:KEDU/k:ZUSRCA/k:III/k:B/k:p17")
        + _suma_wezlow(root, "/k:KEDU/k:ZUSRCA/k:III/k:B/k:p18")
    )
    # VI.02 = składka zdrowotna z III.C p4 plus dopłata z rocznego rozliczenia: III.F p19 przy liniowym,
    # p11 przy skali (w bloku jest jedna forma, więc jedna z tych pól).
    rca_zdr = (
        _suma_wezlow(root, "/k:KEDU/k:ZUSRCA/k:III/k:C/k:p4")
        + _suma_wezlow(root, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p19")
        + _suma_wezlow(root, "/k:KEDU/k:ZUSRCA/k:III/k:F/k:p11")
    )
    if (
        rca_29 != iv_37 + iv_12 + iv_30
        or rca_bud != iv_12 + iv_30
        or rca_zdr != vi_02
        or vi_07 != vi_02
        or v_05 != v_01 + v_02 + v_03
        or ix_02 != iv_37 + vi_07 + vii_03 + viii_03 - v_05
    ):
        raise NieprawidloweDaneError(
            f"Sumy płatnika nie zgadzają się: RCA składki {rca_29} zł, DRA IV.37 {iv_37} zł + budżet IV.12 {iv_12} zł "
            f"i IV.30 {iv_30} zł (RCA budżet p15–p18 {rca_bud} zł), "
            f"RCA zdrowotna {rca_zdr} zł, DRA VI.07 {vi_07} zł, V.05 {v_05} zł (V.01 + V.02 + V.03), "
            f"IX.02 {ix_02} zł. "
            "Plik nie powstał.",
            kod="zus.dra_rca_niezgodne_sumy",
        )


def suma_v05(dane: DaneDraRca) -> Decimal:
    """DRA V.05: łączna kwota do potrącenia z należnych składek, czyli V.01 + V.02 + V.03 (V.04 jest zerowe).
    Poradnik ZUS DRA, blok V: „Łączna kwota do potrącenia (p. 01 + p. 02 + p. 03 + p. 04)”."""
    return dane.zasilki_z_ubezpieczenia_chorobowego + dane.wynagrodzenie_od_zasilkow + dane.zasilki_wypadkowe


def zdrowotna_do_przekazania(dane: DaneDraRca) -> Decimal:
    """VI.02: składka zdrowotna za miesiąc plus dopłata z rocznego rozliczenia właściciela (III.F p19).
    Poradnik ZUS DRA, blok XIII: „Wysokość dopłaty należy również wykazać w blokach VI i IX”."""
    return _suma(
        o.zdrowotna + (o.roczna.doplata if o.roczna is not None else _ZERO) for o in dane.osoby
    )


def kwota_do_zaplaty(dane: DaneDraRca) -> Decimal:
    """Kwota należna z DRA płatnika, pole IX.02: składki społeczne (ubezpieczonego
    i płatnika), zdrowotna, FP+FS+FGŚP i FEP, pomniejszone o V.05 (art. 46 ust. 2 u.s.u.s.).
    Ta sama suma, którą wpisuje `buduj_xml`, więc zaległość wpłaty i plik nie rozjadą się.
    Ujemny wynik to zasiłki większe niż składki: zwrot z ZUS (IX.01) nie jest obsługiwany, więc odmowa."""
    spoleczne = _suma(
        o.emerytalne_ub
        + o.rentowe_ub
        + o.chorobowe_ub
        + o.wypadkowe_ub
        + o.emerytalne_pl
        + o.rentowe_pl
        + o.wypadkowe_pl
        for o in dane.osoby
    )
    zdrowotna = zdrowotna_do_przekazania(dane)
    wynik = spoleczne + zdrowotna + dane.fp_fs + dane.fgsp + dane.fep - suma_v05(dane)
    if wynik < 0:
        raise NieprawidloweDaneError(
            f"Zasiłki wypłacone przez płatnika ({suma_v05(dane)} zł w V.05) przewyższają należne składki "
            f"({spoleczne + zdrowotna + dane.fp_fs + dane.fgsp + dane.fep} zł). Zwrot z ZUS (IX.01) nie jest "
            "obsługiwany: plik nie powstał.",
            kod="zus.dra_rca_zasilki_nadwyzka",
        )
    return wynik


def _zapisz_blok_e(blok_e: etree._Element, zdr: ZdrowotnaWlascicielaRca) -> None:
    """Pola III.E (t_ZDR) w kolejności XSD. Skala: p1 (flaga), p2 dochód, p3 podstawa, p4 składka; liniowy: p5
    (flaga), p6 dochód, p7 podstawa, p8 składka. Ryczałt, ten sam układ co blok XI DRA (EWD 2.27): p12 (flaga),
    p13 przychód narastająco, p14 „false” (składka od przychodów bieżącego roku, nie poprzedniego), p16 podstawa,
    p17 składka. Forma jest jedna, więc zapisuje się jedna grupa."""
    przychod = zdr.przychod
    if zdr.forma == "ryczalt":
        if przychod is None or zdr.dochod is not None:
            raise NieprawidloweDaneError(
                "III.E ryczałtu niesie przychód narastająco i nie ma dochodu.", kod="zus.dra_kedu"
            )
        etree.SubElement(blok_e, f"{{{PRZESTRZEN_NAZW}}}p12").text = "true"
        etree.SubElement(blok_e, f"{{{PRZESTRZEN_NAZW}}}p13").text = _kwota("III.E przychód", przychod)
        etree.SubElement(blok_e, f"{{{PRZESTRZEN_NAZW}}}p14").text = "false"
        etree.SubElement(blok_e, f"{{{PRZESTRZEN_NAZW}}}p16").text = _kwota("III.E podstawa", zdr.podstawa)
        etree.SubElement(blok_e, f"{{{PRZESTRZEN_NAZW}}}p17").text = _kwota("III.E składka", zdr.skladka)
        return
    dochod = zdr.dochod
    if przychod is not None or dochod is None:
        raise NieprawidloweDaneError(
            f"III.E formy {zdr.forma!r} niesie dochód miesiąca poprzedzającego, a nie przychód.",
            kod="zus.dra_kedu",
        )
    if zdr.forma == "skala":
        pierwsze = 1
    elif zdr.forma == "liniowy":
        pierwsze = 5
    else:
        raise NieprawidloweDaneError(
            f"Forma {zdr.forma!r} w III.E RCA nie jest obsługiwana.", kod="zus.dra_kedu"
        )
    etree.SubElement(blok_e, f"{{{PRZESTRZEN_NAZW}}}p{pierwsze}").text = "true"
    for nr, (nazwa, kwota) in enumerate(
        (
            ("dochod", dochod),
            ("podstawa", zdr.podstawa),
            ("składka", zdr.skladka),
        ),
        start=pierwsze + 1,
    ):
        etree.SubElement(blok_e, f"{{{PRZESTRZEN_NAZW}}}p{nr}").text = _kwota(f"III.E {nazwa}", kwota)


def buduj_xml(dane: DaneDraRca, *, katalog_xsd: Path) -> bytes:
    """KEDU z deklaracją DRA płatnika i raportem RCA, zwalidowany XSD przed
    zwróceniem (reguła twarda 8). Deterministyczny: te same dane dają te same bajty."""
    if not _OKRES.fullmatch(dane.okres):
        raise NieprawidloweDaneError(f"Okres {dane.okres!r} nie ma postaci RRRR-MM.", kod="zus.dra_rca_kedu")
    if not dane.osoby and not dane.nieobecnosci:
        raise NieprawidloweDaneError(
            f"Brak osób zgłaszanych w DRA za {dane.okres}: ani RCA, ani RSA nie ma czego nieść.",
            kod="zus.dra_rca_brak_osob",
        )
    if dane.osoby_budzetowe and not dane.osoby:
        raise NieprawidloweDaneError(
            "Raport wakacyjny (składki z budżetu) idzie obok raportu właściciela, a w tym pliku go brakuje.",
            kod="zus.dra_rca_brak_osob",
        )
    if not dane.nazwa_skrocona:
        raise NieprawidloweDaneError(
            "Płatnik DRA i RCA musi mieć nazwę skróconą (II.p6) z [zus] nazwa_skrocona_platnika.",
            kod="zus.dra_rca_platnik",
        )
    if dane.cz2 is not None and (dane.platnik_osoba is None or not dane.osoby):
        raise NieprawidloweDaneError(
            "RCA cz. II (ZUSRCA2) niesie dane właściciela JDG i idzie obok RCA z osobami, "
            "a w tym pliku brakuje jednego z nich.",
            kod="zus.dra_rca_cz2_bez_rca",
        )

    if (dane.fep > _ZERO) != (dane.liczba_pracownikow_fep > 0):
        raise NieprawidloweDaneError(
            "Składka FEP i liczba pracowników z FEP idą razem: albo jest składka bez osób, albo osoby bez składki.",
            kod="zus.dra_rca_fep",
        )
    if dane.liczba_pracownikow_fep > 0 and dane.liczba_stanowisk_fep is None:
        raise NieprawidloweDaneError(
            f"Za wypłaty w {dane.okres} są pracownicy z FEP (VIII.01: {dane.liczba_pracownikow_fep}), a DRA wymaga "
            "liczby stanowisk pracy w szczególnych warunkach albo o szczególnym charakterze (VIII.02, art. 46 ust. 4 "
            "pkt 6c u.s.u.s.). Program jej nie zna i nie zgaduje: podaj ją w polu „Stanowiska FEP (VIII.02)” przy "
            "DRA i RCA płatnika w oknie albo na stronie, a w wierszu poleceń `zus dra-rca-kedu --stanowiska-fep N`. "
            "Plik nie powstał.",
            kod="zus.dra_rca_stanowiska_fep",
        )
    if dane.liczba_pracownikow_fep == 0 and dane.liczba_stanowisk_fep is not None:
        raise NieprawidloweDaneError(
            "Liczba stanowisk FEP (VIII.02) jest podana, a w wypłatach nie ma pracowników z FEP. Podaj ją tylko przy "
            "pracownikach z FEP; bez nich pole zostaje puste. Plik nie powstał.",
            kod="zus.dra_rca_stanowiska_fep",
        )
    sprawdz_termin_przesylania(dane.termin_przesylania)
    ub_em = _suma(o.emerytalne_ub for o in dane.osoby)
    ub_re = _suma(o.rentowe_ub for o in dane.osoby)
    ub_ch = _suma(o.chorobowe_ub for o in dane.osoby)
    pl_em = _suma(o.emerytalne_pl for o in dane.osoby)
    pl_re = _suma(o.rentowe_pl for o in dane.osoby)
    ub_wy = _suma(o.wypadkowe_ub for o in dane.osoby)
    pl_wy = _suma(o.wypadkowe_pl for o in dane.osoby)
    zdrowotna = zdrowotna_do_przekazania(dane)
    liczba_osob = len({o.pesel for o in dane.osoby})

    e_razem = ub_em + pl_em
    r_razem = ub_re + pl_re
    spol_razem = e_razem + r_razem + ub_ch + ub_wy + pl_wy
    # Składki z budżetu (wakacje składkowe) są poza IV.37 i IX.02: idą tylko do IV.10–IV.12 i IV.28–IV.30.
    bud_em = _suma(o.budzet_emerytalne for o in dane.osoby_budzetowe)
    bud_re = _suma(o.budzet_rentowe for o in dane.osoby_budzetowe)
    bud_ch = _suma(o.budzet_chorobowe for o in dane.osoby_budzetowe)
    bud_wy = _suma(o.budzet_wypadkowe for o in dane.osoby_budzetowe)
    fp_fgsp = dane.fp_fs + dane.fgsp
    ix_02 = kwota_do_zaplaty(dane)

    ns = PRZESTRZEN_NAZW

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{ns}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    def identyfikacja_platnika(blok: etree._Element) -> None:
        # II płatnika w DRA i w RCA ma ten sam kształt, więc jeden zapis.
        el(blok, "p1", dane.nip)
        if dane.regon:
            el(blok, "p2", dane.regon)
        if dane.platnik_osoba is None:
            el(blok, "p6", dane.nazwa_skrocona)
        else:
            osoba_fizyczna = dane.platnik_osoba
            el(blok, "p3", osoba_fizyczna.pesel)
            el(blok, "p6", dane.nazwa_skrocona)
            el(blok, "p7", osoba_fizyczna.nazwisko.upper())
            el(blok, "p8", osoba_fizyczna.imie.upper())
            el(blok, "p9", osoba_fizyczna.data_urodzenia.isoformat())

    root = etree.Element(f"{{{ns}}}KEDU", nsmap={None: ns}, wersja_schematu=WERSJA_SCHEMATU)
    naglowek = el(root, "naglowek.KEDU")
    program = el(naglowek, "program")
    el(program, "producent", dane.producent)
    el(program, "symbol", dane.symbol)
    el(program, "wersja", dane.wersja)

    dra = el(root, "ZUSDRA", id_dokumentu="1")
    blok_i = el(dra, "I")
    el(blok_i, "p1", dane.termin_przesylania)
    identyfikator = el(blok_i, "p2")
    el(identyfikator, "p1", "01")
    el(identyfikator, "p2", dane.okres)

    identyfikacja_platnika(el(dra, "II"))

    blok_iii = el(dra, "III")
    el(blok_iii, "p1", str(liczba_osob))
    el(blok_iii, "p3", dane.stopa_wypadkowa)

    # IV: kolumny z EWD 2.27 — p1–p3 E, p4–p6 ubezpieczonego, p7–p9 płatnika;
    # p19–p21 chorobowa i wypadkowa (suma), p22–p24 przez ubezpieczonych, p25–p27 przez płatnika;
    # p37 to kwota do przekazania. Wypadkowa właściciela idzie do p23 (art. 16 ust. 4 pkt 1),
    # wypadkowa pracownika do p26 (art. 16 ust. 3); p20 i p21 to sumy obu części.
    wartosci_iv: dict[str, Decimal] = {
        "p1": e_razem + bud_em,
        "p2": r_razem + bud_re,
        "p3": e_razem + r_razem + bud_em + bud_re,
        "p4": ub_em,
        "p5": ub_re,
        "p6": ub_em + ub_re,
        "p7": pl_em,
        "p8": pl_re,
        "p9": pl_em + pl_re,
        "p10": bud_em,
        "p11": bud_re,
        "p12": bud_em + bud_re,
        "p19": ub_ch + bud_ch,
        "p20": ub_wy + pl_wy + bud_wy,
        "p21": ub_ch + bud_ch + ub_wy + pl_wy + bud_wy,
        "p22": ub_ch,
        "p23": ub_wy,
        "p24": ub_ch + ub_wy,
        "p25": _ZERO,
        "p26": pl_wy,
        "p27": pl_wy,
        "p28": bud_ch,
        "p29": bud_wy,
        "p30": bud_ch + bud_wy,
        "p37": spol_razem,
    }
    blok_iv = el(dra, "IV")
    for nr in range(1, 38):
        el(blok_iv, f"p{nr}", _kwota(f"IV.{nr:02d}", wartosci_iv.get(f"p{nr}", _ZERO)))

    # V: zasiłki wypłacone przez płatnika (V.01), wynagrodzenie płatnika od nich (V.02) i suma
    # wypadkowe (V.03) i suma do potrącenia (V.05). V.04 (FUS) jest zerowe: program go nie wypłaca.
    blok_v = el(dra, "V")
    el(blok_v, "p1", _kwota("V.01", dane.zasilki_z_ubezpieczenia_chorobowego))
    el(blok_v, "p2", _kwota("V.02", dane.wynagrodzenie_od_zasilkow))
    el(blok_v, "p3", _kwota("V.03", dane.zasilki_wypadkowe))
    el(blok_v, "p4", _kwota("V.04", _ZERO))
    el(blok_v, "p5", _kwota("V.05", suma_v05(dane)))

    # VI: zdrowotna finansowana przez ubezpieczonych (p2), do przekazania p5,
    # kwota do zapłaty p7 (p6 nie wypełnia się).
    blok_vi = el(dra, "VI")
    el(blok_vi, "p1", _kwota("VI.01", _ZERO))
    el(blok_vi, "p2", _kwota("VI.02", zdrowotna))
    el(blok_vi, "p3", _kwota("VI.03", _ZERO))
    el(blok_vi, "p4", _kwota("VI.04", _ZERO))
    el(blok_vi, "p5", _kwota("VI.05", zdrowotna))
    el(blok_vi, "p7", _kwota("VI.07", zdrowotna))

    blok_vii = el(dra, "VII")
    el(blok_vii, "p1", _kwota("VII.01", dane.fp_fs))
    el(blok_vii, "p2", _kwota("VII.02", dane.fgsp))
    el(blok_vii, "p3", _kwota("VII.03", fp_fgsp))

    # VIII (poradnik ZUS DRA, VIII): p1 liczba pracowników z FEP, p2 liczba stanowisk w szczególnych warunkach,
    # p3 suma składek (do IX.02). Stanowiska podaje człowiek (sprawdza to wyżej); bez pracowników z FEP p1 i p2 to zero.
    blok_viii = el(dra, "VIII")
    el(blok_viii, "p1", str(dane.liczba_pracownikow_fep))
    el(blok_viii, "p2", str(dane.liczba_stanowisk_fep or 0))
    el(blok_viii, "p3", _kwota("VIII.03", dane.fep))

    blok_ix = el(dra, "IX")
    el(blok_ix, "p1", _kwota("IX.01", _ZERO))
    el(blok_ix, "p2", _kwota("IX.02", ix_02))

    blok_xiii = el(dra, "XIII")
    el(blok_xiii, "p1", dane.data_wypelnienia.isoformat())

    # ZUSRCA tylko gdy są osoby z pozycją na liście: XSD wymaga w RCA co najmniej jednego
    # bloku III, więc pusty RCA nie przejdzie. Numer dokumentu idzie po kolei, bez dziury.
    nastepny_id = 2
    # Miesiąc bez wakacji: jeden ZUSRCA z blokami III wszystkich osób, numerowanymi od 1 w sposób ciągły
    # (EWD 2.27, tabele 9 i 10: bloki wielokrotne; XSD t_RCA: III maxOccurs unbounded).
    # Miesiąc wakacji: osobny ZUSRCA na parę (osoba, kod tytułu), jak w przykładach 4 i 7 instrukcji wakacyjnej:
    # raport z budżetem (art. 47 ust. 2fa u.s.u.s.) i raport za siebie to osobne dokumenty; raport wakacyjny idzie pierwszy.
    raporty: tuple[tuple[OsobaRca, ...], ...]
    if dane.osoby_budzetowe:
        raporty = tuple((osoba,) for osoba in (*dane.osoby_budzetowe, *dane.osoby))
    else:
        raporty = (dane.osoby,) if dane.osoby else ()
    for osoby_raportu in raporty:
        rca = el(root, "ZUSRCA", id_dokumentu=str(nastepny_id))
        nastepny_id += 1
        blok_rca_i = el(rca, "I")
        identyfikator_rca = el(blok_rca_i, "p1")
        el(identyfikator_rca, "p1", "01")
        el(identyfikator_rca, "p2", dane.okres)
        identyfikacja_platnika(el(rca, "II"))

        for nr, osoba in enumerate(osoby_raportu, start=1):
            blok = el(rca, "III", id_bloku=str(nr))
            dane_osoby = el(blok, "A")
            el(dane_osoby, "p1", osoba.nazwisko.upper())
            el(dane_osoby, "p2", osoba.imie.upper())
            el(dane_osoby, "p3", "P")
            el(dane_osoby, "p4", osoba.pesel)

            skladki = el(blok, "B")
            kod = el(skladki, "p1")
            el(kod, "p1", osoba.kod_tytulu[:4])
            el(kod, "p2", osoba.kod_tytulu[4])
            el(kod, "p3", osoba.kod_tytulu[5])
            if osoba.przekroczenie_limitu:
                el(skladki, "p2", "2")
            if osoba.wymiar is not None:
                wymiar = el(skladki, "p3")
                el(wymiar, "p1", f"{osoba.wymiar[0]:03d}")
                el(wymiar, "p2", f"{osoba.wymiar[1]:03d}")
            if osoba.podstawa_emerytalna:
                el(skladki, "p4", _kwota("III.B p4", osoba.podstawa_emerytalna))
            if osoba.podstawa_chorobowa:
                el(skladki, "p5", _kwota("III.B p5", osoba.podstawa_chorobowa))
            if osoba.podstawa_wypadkowa:
                el(skladki, "p6", _kwota("III.B p6", osoba.podstawa_wypadkowa))
            for pole, kwota, nazwa in (
                ("p7", osoba.emerytalne_ub, "III.B p7"),
                ("p8", osoba.rentowe_ub, "III.B p8"),
                ("p9", osoba.chorobowe_ub, "III.B p9"),
                ("p10", osoba.wypadkowe_ub, "III.B p10"),
                ("p11", osoba.emerytalne_pl, "III.B p11"),
                ("p12", osoba.rentowe_pl, "III.B p12"),
                ("p14", osoba.wypadkowe_pl, "III.B p14"),
            ):
                if kwota:
                    el(skladki, pole, _kwota(nazwa, kwota))
            for pole, kwota, nazwa in (
                ("p15", osoba.budzet_emerytalne, "III.B p15"),
                ("p16", osoba.budzet_rentowe, "III.B p16"),
                ("p17", osoba.budzet_chorobowe, "III.B p17"),
                ("p18", osoba.budzet_wypadkowe, "III.B p18"),
            ):
                if kwota:
                    el(skladki, pole, _kwota(nazwa, kwota))
            el(skladki, "p29", _kwota("III.B p29", osoba.skladki_spoleczne()))

            if osoba.ma_zdrowotna:
                zdrowotna_osoby = el(blok, "C")
                el(zdrowotna_osoby, "p1", _kwota("III.C p1", osoba.podstawa_zdrowotna))
                el(zdrowotna_osoby, "p4", _kwota("III.C p4", osoba.zdrowotna))

            if osoba.zdrowotna_e is not None:
                _zapisz_blok_e(el(blok, "E"), osoba.zdrowotna_e)

            if osoba.roczna is not None:
                zapisz_blok_rocznego(el(blok, "F"), osoba.roczna, oznaczenie="III.F")

        blok_rca_iv = el(rca, "IV")
        el(blok_rca_iv, "p1", dane.data_wypelnienia.isoformat())

        # ZUSRCA2 (RCA cz. II) zaraz za RCA: ten sam typ co ZUSDRA2, II to dane właściciela jak w RCA. W miesiącu wakacji
        # idzie za raportem zwykłym właściciela, a nie za raportem z budżetem.
        if dane.cz2 is not None and dane.platnik_osoba is not None and (
            not dane.osoby_budzetowe
            or (osoby_raportu[0] in dane.osoby and osoby_raportu[0].pesel == dane.platnik_osoba.pesel)
        ):
            rca2 = etree.SubElement(root, f"{{{ns}}}ZUSRCA2", id_dokumentu=str(nastepny_id))
            nastepny_id += 1
            zapisz_blok_cz2(
                rca2,
                dane.cz2,
                okres=dane.okres,
                data_wypelnienia=dane.data_wypelnienia,
                zapisz_ii=identyfikacja_platnika,
            )

    # RSA: imienny raport o nieobecnościach z wynagrodzeniem płatnika (kod 331) i o zasiłkach
    # (311, 312, 313, 314, 319, 327); zasiłek wypłacany przez ZUS idzie bez dni i kwoty. Osoba tylko z zasiłkiem nie ma bloku RCA.
    # Jeden ZUSRSA na cały plik, jeden blok III na każdą nieobecność; III.B p1
    # to kod tytułu w tym samym kształcie co w RCA (4+1+1 cyfry).
    if dane.nieobecnosci:
        rsa = el(root, "ZUSRSA", id_dokumentu=str(nastepny_id))
        blok_rsa_i = el(rsa, "I")
        identyfikator_rsa = el(blok_rsa_i, "p1")
        el(identyfikator_rsa, "p1", "01")
        el(identyfikator_rsa, "p2", dane.okres)
        identyfikacja_platnika(el(rsa, "II"))
        for nr, nieobecnosc in enumerate(dane.nieobecnosci, start=1):
            blok = el(rsa, "III", id_bloku=str(nr))
            dane_osoby = el(blok, "A")
            el(dane_osoby, "p1", nieobecnosc.nazwisko.upper())
            el(dane_osoby, "p2", nieobecnosc.imie.upper())
            el(dane_osoby, "p3", "P")
            el(dane_osoby, "p4", nieobecnosc.pesel)
            okres_b = el(blok, "B")
            kod = el(okres_b, "p1")
            el(kod, "p1", nieobecnosc.kod_tytulu[:4])
            el(kod, "p2", nieobecnosc.kod_tytulu[4])
            el(kod, "p3", nieobecnosc.kod_tytulu[5])
            el(okres_b, "p2", nieobecnosc.kod_swiadczenia)
            el(okres_b, "p3", nieobecnosc.okres_od.isoformat())
            el(okres_b, "p4", nieobecnosc.okres_do.isoformat())
            if nieobecnosc.liczba_dni is not None:
                el(okres_b, "p5", str(nieobecnosc.liczba_dni))
            if nieobecnosc.kwota is not None:
                el(okres_b, "p6", _kwota(f"RSA III.B p6 (blok {nr})", nieobecnosc.kwota))
        el(el(rsa, "XI"), "p1", dane.data_wypelnienia.isoformat())

    _kontrola_sum(root)

    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(root, encoding="UTF-8")
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise NieprawidloweDaneError(
            f"KEDU płatnika za {dane.okres} nie przechodzi schematu {PLIK_XSD} — "
            "plik nie powstał:\n  " + "\n  ".join(wynik.bledy[:10]),
            kod="zus.dra_rca_niezgodna_z_schematem",
        )
    return tresc


def wymiary_osoby_w_zapisanym_pliku(
    xml: bytes, *, pesel: str, kod_tytulu: str | None
) -> list[tuple[int, int] | None]:
    """III.B p3 (licznik, mianownik) każdego bloku RCA osoby o tym PESEL i kodzie tytułu w zapisanym pliku
    płatnika. Czyta sam plik, czyli to, co poszło do ZUS, a nie dane z kartoteki. `None` to blok bez p3
    (bez wymiaru), a pusta lista to brak bloku tej osoby w pliku. Brak kodu tytułu nie pasuje do żadnego bloku."""
    ns = {"k": PRZESTRZEN_NAZW}
    root = etree.fromstring(xml)
    wynik: list[tuple[int, int] | None] = []
    for blok in root.xpath("/k:KEDU/k:ZUSRCA/k:III[k:A/k:p4=$pesel]", namespaces=ns, pesel=pesel):
        kod = "".join(str(blok.xpath(f"string(k:B/k:p1/k:{czesc})", namespaces=ns)) for czesc in ("p1", "p2", "p3"))
        if kod != kod_tytulu:
            continue
        if not blok.xpath("k:B/k:p3", namespaces=ns):
            wynik.append(None)
            continue
        licznik = str(blok.xpath("string(k:B/k:p3/k:p1)", namespaces=ns))
        mianownik = str(blok.xpath("string(k:B/k:p3/k:p2)", namespaces=ns))
        wynik.append((int(licznik), int(mianownik)))
    return wynik
