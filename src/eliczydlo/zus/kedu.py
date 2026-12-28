"""Pliki KEDU 5.7: deklaracja ZUS DRA za miesiąc oraz zgłoszenia ZUS: ZUA i ZZA (`buduj_zgloszenie_xml`),
ZWUA (`buduj_wyrejestrowanie_xml`). Zgłoszenia ZPA nie ma: spółka z KRS zgłasza dane do US (NIP-8).

Zakres: płatnik to ubezpieczony opłacający składki wyłącznie za siebie,
kod tytułu ubezpieczenia 05 10/05 12 (składki standardowe: przy zbiegu
tytułów z działalności idzie tylko zdrowotna, bez zbiegu składki
społeczne są pełne — art. 18 ust. 8 u.s.u.s.), 05 40 (ulga na start —
też tylko zdrowotna), 05 70/05 72 (preferencyjna podstawa, art. 18a
u.s.u.s.) albo 05 90/05 92 (Mały ZUS Plus, art. 18c u.s.u.s.). Przy
niezerowych składkach społecznych blok IV i podstawy bloku X wypełniane
są kwotami z `podatki.skladki_spoleczne.tryb_skladek_w_miesiacu`; inny
kod tytułu zatrzymuje już warstwa usług i `tryb_skladek_w_miesiacu`,
sprawdzenie kodu w `buduj_xml` zostaje jako obrona samego generatora.
Kwoty składki pochodzą wyłącznie z `podatki.deklaracja
.skladka_za_miesiac_wg_profilu` (składa je warstwa usług, `uslugi.zus`);
ten moduł niczego nie liczy poza sumami kontrolnymi formularza.

Źródła elementów i pól (niczego spoza nich):

* schemat `core/schematy_xsd/kedu_5_7.xsd` (namespace
  `http://www.zus.pl/2026/KEDU_5_7`);
* Załącznik nr 1 do specyfikacji EWD 2.27 („Zakres informacyjny dokumentu
  ZUS DRA”, ZUS BIP: Wymagania dla oprogramowania interfejsowego →
  Dokumenty ubezpieczeniowe) i specyfikacja EWD 2.27, rozdział 2.1
  (nagłówek KEDU: wypełnia się tylko element `program`);
* wzorcowy plik `DRA.xml` z danych testowych ZUS (ten sam pakiet) dla pól,
  które Załącznik 1 opisuje jako „Wprowadzić kwotę” bez reguły, kiedy je
  pomijać (blok IV p1–p37, V p1–p5);
* wydruk DRA 01 09/2026 z e-Płatnika 5.7 (test) dla bloków VII, VIII,
  X i XI.

Pola pomijane i dlaczego:

* nagłówek dokumentu, `identyfikacja.PL`, cechy, statusy, I.p3 i I.p4,
  VI.p6, stopka — Załącznik 1: „Nie wypełniać”;
* II.p4 i II.p5 (dokument tożsamości) — płatnik ma PESEL; wzorcowy
  `DRA.xml` ZUS też ich nie ma przy PESEL-u;
* III.p3 (stopa wypadkowa), X.p6 — puste na wydruku wzorcowym;
* XI poza formą obowiązującą w miesiącu. XII (roczne rozliczenie) buduje się tylko za kwiecień,
  z danymi z `RocznaSkladkaWlasciciela` (poradnik ZUS DRA, „w ZUS DRA (blok XII), jeżeli prowadzisz
  działalność gospodarczą jednoosobowo”); bez nich DRA za kwiecień powstaje bez bloku XII, co jest poprawne,
  gdy rocznego rozliczenia nie ma (art. 81 ust. 2; wołający podaje wtedy `roczna=None`).
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.core.xsd import WalidatorXSD

PLIK_XSD = "kedu_5_7.xsd"
PRZESTRZEN_NAZW = "http://www.zus.pl/2026/KEDU_5_7"
#: EWD 2.27, Tabela 1: „Dla bieżącej wersji KEDU przyjmuje stałą wartość 1”.
WERSJA_SCHEMATU = "1"
#: Termin przesyłania deklaracji (I.p1, pole słownikowe; poradnik ZUS DRA, sekcja I): 3 to do 15. dnia
#: następnego miesiąca (płatnik z osobowością prawną, art. 47 ust. 1 pkt 3 u.s.u.s.), 6 to do 20. dnia
#: (pozostali płatnicy, pkt 4). Kod wybiera wołający z formy prawnej podmiotu.
TERMIN_DO_15 = "3"
TERMIN_DO_20 = "6"


def sprawdz_termin_przesylania(termin: str) -> None:
    if termin not in (TERMIN_DO_15, TERMIN_DO_20):
        raise NieprawidloweDaneError(
            f"Termin przesyłania {termin!r} nie jest kodem I.p1 (3 albo 6).", kod="zus.dra_kedu"
        )
#: Kod 05 10 (składki standardowe). Przy zbiegu tytułów z działalności
#: idzie tylko zdrowotna; bez zbiegu składki społeczne są pełne.
KOD_UBEZPIECZENIA_ZDROWOTNE = "0510"
#: Tytuły, przy których składki społeczne z działalności bywają ZEROWE:
#: 05 10/05 12 — zbieg tytułów (idzie wtedy tylko zdrowotna), 05 40 —
#: ulga na start (art. 18 ust. 1 ustawy o przedsiębiorcach; od składki
#: zdrowotnej przedsiębiorca nie jest zwolniony), 05 43 — wspólnik przy etacie co najmniej
#: minimalnym (składki społeczne dobrowolne, art. 9 ust. 1 u.s.u.s.; zdrowotna wspólnika idzie do DRA).
#: Przy 05 10/05 12 bez zbiegu składki są pełne (art. 18 ust. 8 u.s.u.s.), więc generator
#: przyjmuje tam zarówno zera, jak i pełne kwoty.
KODY_MOZNA_ZERO = ("0510", "0512", "0540", "0543")
#: Tytuły z NIEZEROWYMI składkami społecznymi z definicji, wykazywanymi
#: w bloku IV i podstawami w bloku X: 05 70/05 72 (preferencyjna podstawa, art. 18a
#: u.s.u.s.), 05 90/05 92 (Mały ZUS Plus, art. 18c u.s.u.s.).
KODY_Z_SKLADNEKAMI = ("0570", "0572", "0590", "0592")
#: Jedyne czterocyfrowe początki kodu, dla których generator buduje DRA.
KODY_DRA = KODY_MOZNA_ZERO + KODY_Z_SKLADNEKAMI

_ZERO = Decimal("0.00")
_GROSZ = Decimal("0.01")
_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_PESEL_WAGI = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
#: Dziesiątki w polu miesiąca PESEL-u (mm // 20) -> stulecie urodzenia.
_PESEL_STULECIA = {0: 1900, 1: 2000, 2: 2100, 3: 2200, 4: 1800}


@dataclass(frozen=True)
class RocznaSkladkaWlasciciela:
    """Roczne rozliczenie składki zdrowotnej właściciela JDG za rok składkowy zaczęty w roku `rok`:
    blok ZUS DRA XII (płatnik bez osób) albo ZUS RCA III.F (płatnik z osobami). Ten sam typ XSD
    (`t_RRSR`). Kwoty gotowe z usługi rozliczeń (liniowy); moduł ich nie liczy poza różnicą do
    dopłaty i zwrotu."""

    #: p1: rok, za który jest rozliczenie.
    rok: int
    #: p14: dochód z działalności za rok (bez zbycia, jeśli nie wliczone).
    dochod: Decimal
    #: p16: roczna podstawa wymiaru: dochód, nie niższy niż minimalna roczna podstawa.
    podstawa: Decimal
    #: p17: roczna składka.
    skladka_roczna: Decimal
    #: p18: suma miesięcznych należnych składek za rok składkowy.
    suma_miesiecznych: Decimal
    #: p15: właściciel świadomie doliczył zbycie do podstawy (art. 81 ust. 2ze u.ś.o.z.).
    zbycie_wliczone: bool
    #: Forma opodatkowania roku: 'skala' albo 'liniowy'. Blok XII (i III.F) ma osobne pola dla każdej formy.
    forma: str

    @property
    def doplata(self) -> Decimal:
        """p19 (p28): składka roczna wyższa od sumy miesięcznych."""
        return max(self.skladka_roczna - self.suma_miesiecznych, _ZERO)

    @property
    def zwrot(self) -> Decimal:
        """p20 (p29): nadpłata z rocznego rozliczenia. Poradnik ZUS DRA (przypis 8) mówi, że ZUS sam
        zalicza ją z urzędu na poczet bieżących składek, chyba że płatnik złoży wniosek o zwrot, więc
        program wykazuje ją w bloku rocznym i nie pomniejsza miesięcznych składek ani IX.02. Ten opis dotyczy
        wniosku RZS-R za rozliczenia do 2026 r.; od rozliczenia za 2027 r. zwrot idzie z urzędu bez wniosku
        (art. 81 ust. 2m ustawy o świadczeniach, Dz.U. 2026 poz. 1713)."""
        return max(self.suma_miesiecznych - self.skladka_roczna, _ZERO)


def zapisz_blok_rocznego(blok: etree._Element, roczna: RocznaSkladkaWlasciciela, *, oznaczenie: str) -> None:
    """Pola bloku rocznego (p1–p29 typu `t_RRSR`) w kolejności XSD, do elementu `blok`: `III.F` w RCA
    albo `XII` w DRA. Wypełnia się tylko jedna para: dopłata (p19, p28) albo zwrot (p20, p29), bo
    poradnik ZUS DRA (przypis 18) każe podać wyłącznie jedną kwotę: „do dopłaty (p. 28) albo do zwrotu
    (p. 29)”. Forma jedna, więc łączna kwota równa kwocie z formy: skala (p. 11 = p. 28, p. 12 = p. 29), liniowy
    (p. 19 = p. 28, p. 20 = p. 29)."""
    ns = PRZESTRZEN_NAZW

    def el(nazwa: str, tekst: str) -> None:
        etree.SubElement(blok, f"{{{ns}}}{nazwa}").text = tekst

    el("p1", str(roczna.rok))
    if roczna.forma == "skala":
        # Skala: p4 forma, p5 dochód, p6 zbycie, p8 podstawa, p9 składka, p10 suma miesięcznych,
        # p11 dopłata (p. 09 – p. 10) albo p12 zwrot (p. 10 – p. 09). p7 (należny podatek) wypełnia się
        # tylko przy obniżeniu składki do zaliczki (przypis 15 poradnika), więc zostaje puste.
        el("p4", "true")
        el("p5", _kwota(f"{oznaczenie} p5", roczna.dochod))
        if roczna.zbycie_wliczone:
            el("p6", "true")
        el("p8", _kwota(f"{oznaczenie} p8", roczna.podstawa))
        el("p9", _kwota(f"{oznaczenie} p9", roczna.skladka_roczna))
        el("p10", _kwota(f"{oznaczenie} p10", roczna.suma_miesiecznych))
        if roczna.doplata > 0:
            el("p11", _kwota(f"{oznaczenie} p11", roczna.doplata))
            el("p28", _kwota(f"{oznaczenie} p28", roczna.doplata))
        if roczna.zwrot > 0:
            el("p12", _kwota(f"{oznaczenie} p12", roczna.zwrot))
            el("p29", _kwota(f"{oznaczenie} p29", roczna.zwrot))
    elif roczna.forma == "liniowy":
        el("p13", "true")
        el("p14", _kwota(f"{oznaczenie} p14", roczna.dochod))
        if roczna.zbycie_wliczone:
            el("p15", "true")
        el("p16", _kwota(f"{oznaczenie} p16", roczna.podstawa))
        el("p17", _kwota(f"{oznaczenie} p17", roczna.skladka_roczna))
        el("p18", _kwota(f"{oznaczenie} p18", roczna.suma_miesiecznych))
        if roczna.doplata > 0:
            el("p19", _kwota(f"{oznaczenie} p19", roczna.doplata))
            el("p28", _kwota(f"{oznaczenie} p28", roczna.doplata))
        if roczna.zwrot > 0:
            el("p20", _kwota(f"{oznaczenie} p20", roczna.zwrot))
            el("p29", _kwota(f"{oznaczenie} p29", roczna.zwrot))
    else:
        raise NieprawidloweDaneError(
            f"Forma {roczna.forma!r} w rocznym rozliczeniu składki nie jest obsługiwana.", kod="zus.dra_kedu"
        )


@dataclass(frozen=True)
class ZdrowotnaWspolnika:
    """Składka zdrowotna wspólnika za miesiąc: podstawa (100 % przeciętnego wynagrodzenia, art. 81 ust. 2za)
    i składka (9 %). W XI idzie jako forma „bez formy opodatkowania”, bo nie jest dochodem z działalności."""

    podstawa: Decimal
    skladka: Decimal


@dataclass(frozen=True)
class DaneDraCz2:
    """Blok ZUSDRA2 (DRA cz. II) dla osoby opłacającej składki wyłącznie za siebie w
    Małym ZUS Plus: przychód i dochód z pozarolniczej działalności za rok poprzedni,
    forma opodatkowania za ten sam rok i podstawa wymiaru na rok DRA (art. 18c ust. 9
    pkt 2 i art. 46 ust. 4 pkt 3a u.s.u.s.). `forma` to 'liniowy' albo 'skala': obie
    wpisują się w „opodatkowanie na zasadach ogólnych” (EWD 2.27, blok IV)."""

    przychod: Decimal
    dochod: Decimal
    podstawa: Decimal
    forma: str


@dataclass(frozen=True)
class DaneDRA:
    """Wszystko, co wchodzi do deklaracji. `forma` to 'liniowy', 'skala' albo
    'ryczalt' (forma obowiązująca w miesiącu), `dochod_podstawy` to dochód
    miesiąca poprzedzającego (ujemny przy stracie; do bloku XI idzie wtedy
    0,00 — patrz `dochod_do_bloku_xi`), `podstawa` to podstawa wymiaru składki
    zdrowotnej (dochód, nie mniej niż podstawa minimalna; przy ryczałcie procent
    przeciętnego wynagrodzenia), `skladka` to składka zdrowotna należna za `okres`."""

    okres: str
    nip: str
    regon: str | None
    pesel: str
    nazwisko: str
    imie: str
    data_urodzenia: date
    kod_tytulu: str
    forma: str
    dochod_podstawy: Decimal
    podstawa: Decimal
    skladka: Decimal
    data_wypelnienia: date
    producent: str
    symbol: str
    wersja: str
    #: I.p1 (`TERMIN_DO_15` albo `TERMIN_DO_20`), wybierany z formy prawnej podmiotu.
    termin_przesylania: str
    #: II.p6 płatnika: nazwa skrócona z `[zus] nazwa_skrocona_platnika`. Poradnik ZUS DRA wpisuje ją także dla JDG.
    nazwa_skrocona: str
    #: Podstawa emerytalna i rentowa po limicie rocznej podstawy (art. 19 ust. 3 u.s.u.s.). Idzie do X.02.
    #: Zero, gdy roczny limit jest wyczerpany: wtedy składki E i R są zerowe, a to nie jest brak danych.
    podstawa_er: Decimal
    #: Składki społeczne z działalności (kod 05 70); dla 05 10 i 05 40
    #: wszystkie zerowe. Kwoty NALEŻNE za `okres` — blok IV DRA to
    #: „zestawienie należnych składek”. Przedsiębiorca finansuje własne
    #: składki ze środków ubezpieczonego (art. 16 ust. 4 pkt 1 u.s.u.s.),
    #: więc kolumny „finansowana przez ubezpieczonych” dostają należne minus
    #: część z budżetu, a kolumny płatnika zostają zerowe. `podstawa_spol` to pełna
    #: podstawa bez limitu: od niej liczy się wypadkowa (X.04), a chorobowa od `podstawa_chorobowej_spol`.
    podstawa_spol: Decimal = Decimal("0.00")
    podstawa_chorobowej_spol: Decimal = Decimal("0.00")
    emerytalne: Decimal = Decimal("0.00")
    rentowe: Decimal = Decimal("0.00")
    chorobowe: Decimal = Decimal("0.00")
    wypadkowe: Decimal = Decimal("0.00")
    #: Część należnych składek finansowana z budżetu państwa za wakacje
    #: składkowe (art. 16 ust. 4a u.s.u.s.). Idzie do kolumny budżetu bloku IV,
    #: nie do kolumny ubezpieczonego.
    budzet_emerytalne: Decimal = Decimal("0.00")
    budzet_rentowe: Decimal = Decimal("0.00")
    budzet_chorobowe: Decimal = Decimal("0.00")
    budzet_wypadkowe: Decimal = Decimal("0.00")
    #: Blok VII DRA: FP i FS ŁĄCZNIE (VII.01/VII.03; stawka z ustawy
    #: budżetowej — art. 260 ustawy o rynku pracy i służbach zatrudnienia,
    #: art. 4 ust. 2 ustawy o Funduszu Solidarnościowym). FGŚP (VII.02)
    #: dla przedsiębiorcy bez pracowników zawsze 0,00 (art. 9–10 ustawy
    #: o ochronie roszczeń pracowniczych) i pola nie potrzebuje.
    fp_fs: Decimal = Decimal("0.00")
    #: Roczne rozliczenie składki zdrowotnej właściciela (blok XII). Tylko w kwietniu, bo za kwiecień
    #: składa się je w DRA; przy innym miesiącu i przy braku w kwietniu buduj_xml odmawia.
    roczna: RocznaSkladkaWlasciciela | None = None
    #: Przychód narastająco w roku do końca okresu (blok XI p13), tylko przy `forma` 'ryczalt';
    #: ryczałt nie ma dochodu, więc przy nim `dochod_podstawy` nie trafia do bloku XI.
    przychod_roku: Decimal | None = None
    #: Numer deklaracji (I.p2.p1): 1 dla deklaracji pierwotnej, 2 i dalej dla korekt (art. 47 ust. 3 u.s.u.s.).
    numer: int = 1
    #: Składka zdrowotna wspólnika jednoosobowej spółki z o.o. (VI.02 i blok XI „bez formy opodatkowania”),
    #: odrębna od składki JDG. `None`, gdy okres wspólnika nie obejmuje miesiąca.
    zdrowotna_wspolnika: ZdrowotnaWspolnika | None = None
    #: Blok ZUSDRA2 w tym samym KEDU: tylko w DRA za styczeń albo za pierwszy miesiąc Małego
    #: ZUS Plus w roku (art. 18c ust. 9 pkt 2 u.s.u.s.); `None` poza tymi miesiącami.
    dra_cz2: DaneDraCz2 | None = None
    #: JDG zawieszona w całym miesiącu (art. 36a ust. 3 u.s.u.s.): nie płaci składki za siebie, więc `skladka`, `podstawa`
    #: i `dochod_podstawy` są zerowe, a blok XI JDG się nie wypełnia. Zostaje składka zdrowotna wspólnika, jeśli jest.
    jdg_zawieszona: bool = False


def _kwota(nazwa: str, wartosc: Decimal) -> str:
    if wartosc < 0:
        raise NieprawidloweDaneError(
            f"{nazwa} = {wartosc} zł: kwota ujemna. Typy kwot KEDU nie "
            "dopuszczają minusa, a Załącznik 1 nie mówi, jak zapisać stratę.", kod="zus.dra_kedu"
        )
    if wartosc != wartosc.quantize(_GROSZ):
        raise NieprawidloweDaneError(f"{nazwa} = {wartosc}: więcej niż dwa miejsca po przecinku.", kod="zus.dra_kedu")
    return f"{wartosc.quantize(_GROSZ):.2f}"


def pesel_ma_poprawna_cyfre_kontrolna(pesel: str) -> bool:
    """Suma kontrolna PESEL-u bez daty urodzenia. Wywołujący sprawdza
    wcześniej, że to jedenaście cyfr; ta funkcja nie zgaduje kształtu."""
    cyfry = [int(c) for c in pesel]
    return (10 - sum(w * c for w, c in zip(_PESEL_WAGI, cyfry[:10], strict=True)) % 10) % 10 == cyfry[10]


def sprawdz_pesel(pesel: str, data_urodzenia: date) -> None:
    """Cyfra kontrolna i zgodność z datą urodzenia. Komunikaty bez wartości:
    to dana osobowa, a komunikat idzie na stronę."""
    if len(pesel) != 11 or not (pesel.isascii() and pesel.isdigit()):
        raise NieprawidloweDaneError("PESEL płatnika nie ma 11 cyfr.", kod="zus.dra_kedu")
    if not pesel_ma_poprawna_cyfre_kontrolna(pesel):
        raise NieprawidloweDaneError("PESEL płatnika ma błędną cyfrę kontrolną.", kod="zus.dra_kedu")
    miesiac_pola = int(pesel[2:4])
    stulecie = _PESEL_STULECIA.get(miesiac_pola // 20)
    if stulecie is None or (
        stulecie + int(pesel[0:2]), miesiac_pola % 20, int(pesel[4:6])
    ) != (data_urodzenia.year, data_urodzenia.month, data_urodzenia.day):
        raise NieprawidloweDaneError(
            "Data urodzenia z config.toml [podatnik] nie zgadza się z datą "
            "zakodowaną w PESEL-u płatnika. Popraw jedno z nich.", kod="zus.dra_kedu"
        )


def data_urodzenia_z_pesel(pesel: str) -> date:
    """Data urodzenia zakodowana w PESEL-u (rok, miesiąc z przesunięciem stulecia, dzień). Bez sprawdzania cyfry
    kontrolnej: wywołujący ma już PESEL po `_sprawdz_zgloszenie` albo `sprawdz_pesel`."""
    miesiac_pola = int(pesel[2:4])
    stulecie = _PESEL_STULECIA.get(miesiac_pola // 20)
    if stulecie is None:
        raise NieprawidloweDaneError("PESEL ma miesiąc spoza zakresu.", kod="zus.zgloszenie_dane")
    try:
        return date(stulecie + int(pesel[0:2]), miesiac_pola % 20, int(pesel[4:6]))
    except ValueError:
        raise NieprawidloweDaneError("PESEL ma dzień urodzenia spoza kalendarza.", kod="zus.zgloszenie_dane") from None


def sprawdz_format_okresu(okres: str) -> None:
    """Format RRRR-MM. Sam format nie decyduje, którym generatorem DRA za okres się zajmiemy."""
    if not _OKRES.fullmatch(okres):
        raise NieprawidloweDaneError(f"Okres {okres!r} nie ma postaci RRRR-MM.", kod="zus.dra_kedu")


def dochod_do_bloku_xi(dochod_podstawy: Decimal) -> Decimal:
    """Kwota dochodu miesiąca poprzedzającego wpisywana do bloku XI (p2 na
    skali, p6 na liniowym). Przy stracie 0,00, nie kwota ujemna: ZUS, FAQ
    „Zmiany od 2022 r.” (zus.pl): „Jeśli płatnik będzie
    miał stratę to czy przyjmujemy jako dochód kwotę 0 zł? Tak. W polu
    dotyczącym dochodu (dla przedsiębiorcy opodatkowanego na zasadach
    ogólnych) należy wykazać kwotę 0 zł. Natomiast w podstawie wymiaru
    składki – kwotę minimalnego wynagrodzenia.” Podstawę i składkę liczy
    wołający; ta funkcja dotyczy wyłącznie pola dochodu."""
    return max(dochod_podstawy, _ZERO)


def numer_deklaracji_z_xml(tresc: bytes) -> int | None:
    """Numer deklaracji DRA z pliku KEDU (I.p2.p1): 1 dla deklaracji pierwotnej, 2 i dalej dla korekt.
    `None`, gdy plik nie jest KEDU z DRA (np. skan wydruku): rejestr zapisuje wtedy wpis bez numeru."""
    try:
        root = etree.fromstring(tresc)
    except etree.XMLSyntaxError:
        return None
    numer = root.findtext(f"{{{PRZESTRZEN_NAZW}}}ZUSDRA/{{{PRZESTRZEN_NAZW}}}I/{{{PRZESTRZEN_NAZW}}}p2/{{{PRZESTRZEN_NAZW}}}p1")
    if numer is None or not re.fullmatch(r"\d{2}", numer):
        return None
    return int(numer)


def data_wypelnienia_z_xml(tresc: bytes) -> date | None:
    """Data wypełnienia DRA (ZUSDRA/XIII p1) z pliku KEDU; `None`, gdy pliku nie da się odczytać jako DRA z tą datą."""
    try:
        root = etree.fromstring(tresc)
    except etree.XMLSyntaxError:
        return None
    tekst = root.findtext(f"{{{PRZESTRZEN_NAZW}}}ZUSDRA/{{{PRZESTRZEN_NAZW}}}XIII/{{{PRZESTRZEN_NAZW}}}p1")
    if tekst is None:
        return None
    try:
        return date.fromisoformat(tekst)
    except ValueError:
        return None


def wiersze_rsa_z_xml(tresc: bytes) -> frozenset[tuple[str, str, str, str]] | None:
    """Wiersze ZUSRSA z pliku KEDU jako (PESEL, kod świadczenia, od, do), daty w postaci RRRR-MM-DD. Plik bez ZUSRSA
    daje pusty zbiór, a treść, której nie da się odczytać jako DRA, `None`."""
    try:
        root = etree.fromstring(tresc)
    except etree.XMLSyntaxError:
        return None
    ns = f"{{{PRZESTRZEN_NAZW}}}"
    if root.find(f"{ns}ZUSDRA") is None:
        return None
    return frozenset(
        (
            blok.findtext(f"{ns}A/{ns}p4", ""),
            blok.findtext(f"{ns}B/{ns}p2", ""),
            blok.findtext(f"{ns}B/{ns}p3", ""),
            blok.findtext(f"{ns}B/{ns}p4", ""),
        )
        for blok in root.findall(f"{ns}ZUSRSA/{ns}III")
    )


def zapisz_blok_cz2(
    dokument: etree._Element,
    cz2: DaneDraCz2,
    *,
    okres: str,
    data_wypelnienia: date,
    zapisz_ii: Callable[[etree._Element], None],
) -> None:
    """Pola bloku cz. II (ZUSDRA2 w DRA albo ZUSRCA2 w RCA, ten sam typ `t_DRR2`) w kolejności XSD:
    I, II, III, IV, V. Układ wg EWD 2.27, „ZAKRES INFORMACYJNY DOKUMENTU ZUS DRA cz.II” (`ewd227.txt`:467-583)
    i „ZUS RCA cz.II” (`ewd227.txt`:583-691): I p1 numer deklaracji i p2 rok podstawy, II dane płatnika
    (pisze je wołający przez `zapisz_ii`, bo DRA i RCA mają ten sam kształt, ale różne źródła danych),
    III p1 przychód za rok poprzedni, p2 podstawa na rok, p3 dochód za rok poprzedni, IV kolumny formy
    opodatkowania (zasady ogólne: p5 przychód, p6 dochód), V data wypełnienia. Typy kwot i zakresy lat
    sprawdza schemat przy `buduj_xml`."""
    if cz2.forma not in ("liniowy", "skala"):
        raise NieprawidloweDaneError(
            f"Blok cz. II obsługuje formę zasady ogólne (skala albo liniowy), a podano {cz2.forma!r}.",
            kod="zus.dra_cz2_forma",
        )

    blok_i = _el(dokument, "I")
    _el(blok_i, "p1", "01")
    _el(blok_i, "p2", okres[:4])

    zapisz_ii(_el(dokument, "II"))

    blok_iii = _el(dokument, "III")
    _el(blok_iii, "p1", _kwota("Przychód za rok poprzedni (III.1)", cz2.przychod))
    _el(blok_iii, "p2", _kwota("Podstawa na rok (III.2)", cz2.podstawa))
    # Strata za rok poprzedni idzie jako 0,00, tak jak w bloku XI (`dochod_do_bloku_xi`): pole dochodu
    # zasad ogólnych nie przyjmuje kwoty ujemnej.
    _el(blok_iii, "p3", _kwota("Dochód za rok poprzedni (III.3)", dochod_do_bloku_xi(cz2.dochod)))

    # Karta i ryczałt (p1-p4) nie dotyczą zasad ogólnych: zera, jak w pozostałych blokach DRA.
    blok_iv = _el(dokument, "IV")
    zero = _kwota("zero", _ZERO)
    for nr in range(1, 5):
        _el(blok_iv, f"p{nr}", zero)
    _el(blok_iv, "p5", _kwota("Przychód zasady ogólne (IV.5)", cz2.przychod))
    _el(blok_iv, "p6", _kwota("Dochód zasady ogólne (IV.6)", dochod_do_bloku_xi(cz2.dochod)))

    _el(_el(dokument, "V"), "p1", data_wypelnienia.isoformat())


def _zapisz_ii_dra(blok_ii: etree._Element, dane: DaneDRA) -> None:
    """II płatnika w DRA cz. II: osoba fizyczna z config.toml i PESEL z kartoteki."""
    _el(blok_ii, "p1", dane.nip)
    if dane.regon:
        _el(blok_ii, "p2", dane.regon)
    _el(blok_ii, "p3", dane.pesel)
    _el(blok_ii, "p6", dane.nazwa_skrocona)
    _el(blok_ii, "p7", dane.nazwisko.upper())
    _el(blok_ii, "p8", dane.imie.upper())
    _el(blok_ii, "p9", dane.data_urodzenia.isoformat())


def _zapisz_dra_cz2(root: etree._Element, dane: DaneDRA) -> None:
    """Blok ZUSDRA2 (DRA cz. II, numer 02 w kolekcji) obok ZUSDRA. Układ w `zapisz_blok_cz2`."""
    cz2 = dane.dra_cz2
    if cz2 is None:
        raise NieprawidloweDaneError("Brak danych bloku ZUSDRA2.", kod="zus.dra_kedu")
    dra2 = etree.SubElement(root, f"{{{PRZESTRZEN_NAZW}}}ZUSDRA2", id_dokumentu="2")
    zapisz_blok_cz2(
        dra2,
        cz2,
        okres=dane.okres,
        data_wypelnienia=dane.data_wypelnienia,
        zapisz_ii=lambda blok_ii: _zapisz_ii_dra(blok_ii, dane),
    )


def buduj_xml(dane: DaneDRA, *, katalog_xsd: Path) -> bytes:
    """KEDU z deklaracją DRA o numerze `dane.numer` (01 pierwotna, 02 i dalej korekty) i, gdy
    `dane.dra_cz2` jest podane, z blokiem ZUSDRA2 (DRA cz. II, numer 02) w tym samym pliku.
    Zwalidowany XSD przed zwróceniem (AGENTS.md, reguła twarda 8). Deterministyczny: te same
    dane dają te same bajty."""
    sprawdz_termin_przesylania(dane.termin_przesylania)
    if not 1 <= dane.numer <= 99:
        raise NieprawidloweDaneError(
            f"Numer deklaracji DRA {dane.numer} nie jest z zakresu 1-99.", kod="zus.dra_kedu"
        )
    sprawdz_format_okresu(dane.okres)
    # Brak `roczna` w kwietniu to brak obowiązku (bez działalności w roku składkowym, ryczałt, karta):
    # DRA idzie bez bloku XII. Decyzję podejmuje wołający (`uslugi.zus._roczne_rozliczenie_wlasciciela`),
    # a nie ten generator.
    if not dane.okres.endswith("-04") and dane.roczna is not None:
        raise NieprawidloweDaneError(
            f"Roczne rozliczenie składki (blok XII) idzie tylko za kwiecień, a DRA za {dane.okres} "
            "je niesie. Plik nie powstał.", kod="zus.dra_xii_nie_w_kwietniu"
        )
    kod = dane.kod_tytulu[:4]
    if len(dane.kod_tytulu) != 6 or kod not in KODY_DRA:
        raise NieprawidloweDaneError(
            f"Kod tytułu ubezpieczenia {dane.kod_tytulu!r} jest poza zakresem "
            "generatora (05 10 xx/05 12 xx — składki standardowe albo zbieg, "
            "05 40 xx — ulga na start, 05 70 xx/05 72 xx — preferencyjna "
            "podstawa, 05 90 xx/05 92 xx — Mały ZUS Plus). Tryb składek z "
            "tytułu rozstrzyga `podatki.skladki_spoleczne"
            ".tryb_skladek_w_miesiacu`; to samo sprawdzenie tu, gdyby dane "
            "przyszły z boku.", kod="zus.dra_kedu"
        )
    if dane.podstawa_er < _ZERO or dane.podstawa_er > dane.podstawa_spol:
        raise NieprawidloweDaneError(
            f"Podstawa emerytalno-rentowa {dane.podstawa_er} zł musi mieścić się w podstawie składek "
            f"{dane.podstawa_spol} zł i nie może być ujemna.", kod="zus.dra_kedu"
        )
    ze_skladkami = any(
        w != _ZERO
        for w in (
            dane.podstawa_spol,
            dane.podstawa_chorobowej_spol,
            dane.emerytalne,
            dane.rentowe,
            dane.chorobowe,
            dane.wypadkowe,
        )
    )
    if ze_skladkami:
        # Kod tytułu mówi o TYTULE, nie o kwocie: przy 05 10/05 12 bez
        # zbiegu składki społeczne są pełne (art. 18 ust. 8 u.s.u.s.),
        # więc niezerowe kwoty to reguła, nie wyjątek. Z tytułem sprzeczne
        # są dwie rzeczy: ulga na start zwalnia ze składek społecznych
        # w całości (art. 18 ust. 1 ustawy o przedsiębiorcach), a kwoty
        # niezerowe bez pełnego zestawu podstaw i składek dawałyby DRA
        # z dziurą w bloku IV albo X.
        if kod == "0540":
            raise NieprawidloweDaneError(
                "Kod 0540 (ulga na start) oznacza zerowe składki społeczne "
                "z działalności, a podano niezerowe.", kod="zus.dra_kedu"
            )
        # Po wyczerpaniu rocznego limitu podstawa E/R i składki E i R są zerowe (art. 19 ust. 3 u.s.u.s.),
        # więc zero tam przy niezerowej wypadkowej to wynik limitu, a nie brak danych.
        brakuje = [
            n
            for n, w in (("podstawa_spol", dane.podstawa_spol), ("wypadkowe", dane.wypadkowe))
            if w <= _ZERO
        ]
        if dane.podstawa_er > _ZERO:
            brakuje += [
                n
                for n, w in (("emerytalne", dane.emerytalne), ("rentowe", dane.rentowe))
                if w <= _ZERO
            ]
        elif dane.emerytalne != _ZERO or dane.rentowe != _ZERO:
            raise NieprawidloweDaneError(
                "Składki emerytalna i rentowa są niezerowe, a podstawa emerytalno-rentowa wynosi zero.",
                kod="zus.dra_kedu",
            )
        if brakuje:
            raise NieprawidloweDaneError(
                "Niezerowe składki społeczne wymagają pełnego zestawu "
                "(podstawa, wypadkowa, a przy niezerowej podstawie emerytalno-rentowej także "
                f"emerytalna i rentowa), a podano zero albo ujemną: {', '.join(brakuje)}.", kod="zus.dra_kedu"
            )
    elif kod not in KODY_MOZNA_ZERO:
        raise NieprawidloweDaneError(
            f"Kod {kod} (preferencyjna podstawa albo Mały ZUS Plus) wymaga "
            "niezerowych składek społecznych.", kod="zus.dra_kedu"
        )
    if dane.jdg_zawieszona and (dane.skladka != _ZERO or dane.podstawa != _ZERO):
        raise NieprawidloweDaneError(
            "JDG zawieszona w całym miesiącu nie ma składki zdrowotnej z działalności, a podano niezerową.",
            kod="zus.dra_kedu",
        )
    if not dane.jdg_zawieszona:
        if dane.forma not in ("liniowy", "skala", "ryczalt"):
            raise NieprawidloweDaneError(f"Forma opodatkowania {dane.forma!r} nie jest obsługiwana.", kod="zus.dra_kedu")
        if (dane.forma == "ryczalt") != (dane.przychod_roku is not None):
            raise NieprawidloweDaneError(
                "Przychód narastająco w roku (blok XI p13) jest wymagany przy ryczałcie i tylko przy nim.",
                kod="zus.dra_kedu",
            )

    skladka = _kwota("Składka zdrowotna", dane.skladka)
    podstawa = _kwota("Podstawa składki zdrowotnej", dane.podstawa)
    dochod = _kwota(
        "Dochód miesiąca poprzedzającego", dochod_do_bloku_xi(dane.dochod_podstawy)
    )
    zero = _kwota("zero", _ZERO)

    if dane.podstawa < dane.dochod_podstawy:
        raise NieprawidloweDaneError(
            f"Podstawa {podstawa} zł jest niższa od dochodu {dochod} zł.", kod="zus.dra_kedu"
        )

    ns = PRZESTRZEN_NAZW

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{ns}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    def _suma(blok: etree._Element, *nazwy: str) -> Decimal:
        wartosci = (blok.findtext(f"{{{ns}}}{n}") for n in nazwy)
        return sum((Decimal(w) for w in wartosci if w is not None), _ZERO)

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
    el(identyfikator, "p1", f"{dane.numer:02d}")
    el(identyfikator, "p2", dane.okres)

    blok_ii = el(dra, "II")
    el(blok_ii, "p1", dane.nip)
    if dane.regon:
        el(blok_ii, "p2", dane.regon)
    el(blok_ii, "p3", dane.pesel)
    el(blok_ii, "p6", dane.nazwa_skrocona)
    el(blok_ii, "p7", dane.nazwisko.upper())
    el(blok_ii, "p8", dane.imie.upper())
    el(blok_ii, "p9", dane.data_urodzenia.isoformat())

    blok_iii = el(dra, "III")
    el(blok_iii, "p1", "1")

    blok_iv = el(dra, "IV")
    for nr in range(1, 38):
        el(blok_iv, f"p{nr}", zero)
    if ze_skladkami:
        # Blok IV to sześć grup po trzy pola (emerytalna, rentowa, suma;
        # chorobowa, wypadkowa, suma): należne (p1–p3, p19–p21), finansowane
        # przez ubezpieczonego (p4–p6, p22–p24), przez płatnika (p7–p9,
        # p25–p27), z budżetu państwa (p10–p12, p28–p30), PFRON (p13–p15,
        # p31–p33) i Fundusz Kościelny (p16–p18, p34–p36). Układ wynika z
        # numeracji bloku w XSD; przy zmianie wzoru EWD sprawdzić go od nowa.
        # Przedsiębiorca finansuje składki ze środków ubezpieczonego (art. 16
        # ust. 4 pkt 1 u.s.u.s.); za wakacje składkowe część należną finansuje
        # budżet (art. 16 ust. 4a), więc ubezpieczony ma tam zero.
        emerytalna = _kwota("Składka emerytalna (IV.01)", dane.emerytalne)
        rentowa = _kwota("Składka rentowa (IV.02)", dane.rentowe)
        chorobowa = _kwota("Składka chorobowa (IV.19)", dane.chorobowe)
        wypadkowa = _kwota("Składka wypadkowa (IV.20)", dane.wypadkowe)
        def _wpisz(pole: str, kwota: str) -> None:
            # Pętle wyżej utworzyły wszystkie p1–p37 jako zero; tu się je
            # NADPISUJE, bo drugi element o tej samej nazwie nie przejdzie
            # schematu.
            blok_iv.find(f"{{{ns}}}{pole}").text = kwota

        _wpisz("p1", emerytalna)
        _wpisz("p2", rentowa)
        _wpisz("p3", _kwota("IV.03", _suma(blok_iv, "p1", "p2")))
        _wpisz("p4", _kwota("IV.04", dane.emerytalne - dane.budzet_emerytalne))
        _wpisz("p5", _kwota("IV.05", dane.rentowe - dane.budzet_rentowe))
        _wpisz("p6", _kwota("IV.06", _suma(blok_iv, "p4", "p5")))
        _wpisz("p10", _kwota("IV.10", dane.budzet_emerytalne))
        _wpisz("p11", _kwota("IV.11", dane.budzet_rentowe))
        _wpisz("p12", _kwota("IV.12", _suma(blok_iv, "p10", "p11")))
        _wpisz("p19", chorobowa)
        _wpisz("p20", wypadkowa)
        _wpisz("p21", _kwota("IV.21", _suma(blok_iv, "p19", "p20")))
        _wpisz("p22", _kwota("IV.22", dane.chorobowe - dane.budzet_chorobowe))
        _wpisz("p23", _kwota("IV.23", dane.wypadkowe - dane.budzet_wypadkowe))
        _wpisz("p24", _kwota("IV.24", _suma(blok_iv, "p22", "p23")))
        _wpisz("p28", _kwota("IV.28", dane.budzet_chorobowe))
        _wpisz("p29", _kwota("IV.29", dane.budzet_wypadkowe))
        _wpisz("p30", _kwota("IV.30", _suma(blok_iv, "p28", "p29")))
        _wpisz(
            "p37",
            _kwota(
                "IV.37",
                # IV.37 to kwota do przekazania przez ubezpieczonego i płatnika:
                # kolumny ubezpieczonego (p6, p24) i płatnika (p9, p27). Część z
                # budżetu (p12, p30) do niej nie wchodzi, bo nie płaci jej
                # ubezpieczony.
                _suma(blok_iv, "p6", "p9", "p24", "p27"),
            ),
        )

    blok_v = el(dra, "V")
    for nr in range(1, 6):
        el(blok_v, f"p{nr}", zero)

    # VI.02 = składka za miesiąc plus dopłata z rocznego rozliczenia (XII p19); poradnik ZUS DRA, blok XIII:
    # „Wysokość dopłaty należy również wykazać w blokach VI i IX”. Zwrot w VI nie wchodzi (przypis 8, zob. `RocznaSkladkaWlasciciela.zwrot`).
    zdrowotna_razem = dane.skladka + (dane.roczna.doplata if dane.roczna is not None else _ZERO)
    if dane.zdrowotna_wspolnika is not None:
        zdrowotna_razem += dane.zdrowotna_wspolnika.skladka
    blok_vi = el(dra, "VI")
    el(blok_vi, "p1", zero)
    el(blok_vi, "p2", _kwota("VI.02", zdrowotna_razem))
    el(blok_vi, "p3", zero)
    el(blok_vi, "p4", zero)
    # Sumy kontrolne z opisów pól formularza liczone z wpisanych elementów:
    # VI.05 = 01 + 02, VI.07 = 05 - 06 (06 puste),
    # IX.02 = IV.37 + VI.07 + VII.03 + VIII.03 - V.05.
    el(blok_vi, "p5", _kwota("VI.05", _suma(blok_vi, "p1", "p2")))
    el(blok_vi, "p7", _kwota("VI.07", _suma(blok_vi, "p5")))

    blok_vii = el(dra, "VII")
    for nr in range(1, 4):
        el(blok_vii, f"p{nr}", zero)
    if dane.fp_fs != _ZERO:
        # Blok VII (EWD 2.27, opisy pól): p1 = Fundusz Pracy i Fundusz
        # Solidarnościowy łącznie (art. 260 ustawy o rynku pracy każe
        # stawkę FP ustawie budżetowej, art. 4 ust. 2 ustawy o FS —
        # kwota jedna), p2 = FGŚP (przedsiębiorca bez pracowników: 0,00,
        # art. 9–10 ustawy o ochronie roszczeń pracowniczych), p3 = suma.
        blok_vii.find(f"{{{ns}}}p1").text = _kwota(
            "FP i FS (VII.01)", dane.fp_fs
        )
        blok_vii.find(f"{{{ns}}}p3").text = _kwota("VII.03", _suma(blok_vii, "p1", "p2"))

    blok_viii = el(dra, "VIII")
    el(blok_viii, "p1", "0")
    el(blok_viii, "p2", "0")
    el(blok_viii, "p3", zero)

    blok_ix = el(dra, "IX")
    el(blok_ix, "p1", zero)
    el(
        blok_ix,
        "p2",
        _kwota(
            "IX.02",
            _suma(blok_iv, "p37") + _suma(blok_vi, "p7") + _suma(blok_vii, "p3")
            + _suma(blok_viii, "p3") - _suma(blok_v, "p5"),
        ),
    )

    blok_x = el(dra, "X")
    kod_bloku = el(blok_x, "p1")
    el(kod_bloku, "p1", dane.kod_tytulu[:4])
    el(kod_bloku, "p2", dane.kod_tytulu[4])
    el(kod_bloku, "p3", dane.kod_tytulu[5])
    el(blok_x, "p2", zero)
    el(blok_x, "p3", zero)
    el(blok_x, "p4", zero)
    el(blok_x, "p5", podstawa)
    if ze_skladkami:
        # Blok X (deklaracja dochodu osób opłacających składki wyłącznie
        # za siebie): p2 podstawa emerytalno-rentowa, p3 chorobowa,
        # p4 wypadkowa — podstawa składek społecznych (art. 18 ust. 8,
        # 18a albo 18c u.s.u.s.); p5 (zdrowotna) już wpisana wyżej.
        blok_x.find(f"{{{ns}}}p2").text = _kwota(
            "Podstawa emerytalno-rentowa (X.02)", dane.podstawa_er
        )
        blok_x.find(f"{{{ns}}}p3").text = _kwota(
            "Podstawa chorobowa (X.03)", dane.podstawa_chorobowej_spol
        )
        blok_x.find(f"{{{ns}}}p4").text = _kwota(
            "Podstawa wypadkowa (X.04)", dane.podstawa_spol
        )

    # XI: p1–p4 skala, p5–p8 liniowy, p12–p17 ryczałt (p13 przychód, p16 podstawa, p17 składka).
    # Przy ryczałcie p14 „false”: podstawa liczy się z przychodów bieżącego roku, nie poprzedniego.
    # Zaznaczona tylko forma miesiąca.
    blok_xi = el(dra, "XI")
    pole_skladki: str | None = None
    if not dane.jdg_zawieszona:
        if dane.forma == "ryczalt" and dane.przychod_roku is not None:
            el(blok_xi, "p12", "true")
            el(blok_xi, "p13", _kwota("Przychód narastająco w roku", dane.przychod_roku))
            el(blok_xi, "p14", "false")
            el(blok_xi, "p16", podstawa)
            el(blok_xi, "p17", skladka)
            pole_skladki = "p17"
        else:
            pierwsze = 1 if dane.forma == "skala" else 5
            el(blok_xi, f"p{pierwsze}", "true")
            el(blok_xi, f"p{pierwsze + 1}", dochod)
            el(blok_xi, f"p{pierwsze + 2}", podstawa)
            el(blok_xi, f"p{pierwsze + 3}", skladka)
            pole_skladki = f"p{pierwsze + 3}"
    if dane.zdrowotna_wspolnika is not None:
        # Składka wspólnika nie ma formy opodatkowania (art. 81 ust. 2za): p18 zaznacza formę „bez formy”,
        # p19 to podstawa, p20 składka. Stoi obok formy JDG, bo płatnik-osoba niesie jeden blok XI.
        wspolnik = dane.zdrowotna_wspolnika
        el(blok_xi, "p18", "true")
        el(blok_xi, "p19", _kwota("XI.19 podstawa wspólnika", wspolnik.podstawa))
        el(blok_xi, "p20", _kwota("XI.20 składka wspólnika", wspolnik.skladka))

    # Spójność wpisanych sum: IX.02 = IV.37 (społeczne, jeśli są) + VI.07
    # (zdrowotna) + VII.03 + VIII.03 − V.05; blok XI pokazuje wyłącznie
    # zdrowotną.
    do_zaplaty = _suma(blok_ix, "p2")
    zdrowotna_w_ix = (
        do_zaplaty - _suma(blok_iv, "p37") - _suma(blok_vii, "p3")
    )
    skladka_wspolnika_w_xi = _suma(blok_xi, "p20")
    oczekiwana_wspolnika = dane.zdrowotna_wspolnika.skladka if dane.zdrowotna_wspolnika is not None else _ZERO
    if (
        zdrowotna_w_ix != zdrowotna_razem
        or (pole_skladki is not None and _suma(blok_xi, pole_skladki) != dane.skladka)
        or skladka_wspolnika_w_xi != oczekiwana_wspolnika
    ):
        raise NieprawidloweDaneError(
            f"Sumy DRA za {dane.okres} nie zgadzają się ze składką zdrowotną "
            f"({zdrowotna_razem} zł z dopłatą): IX.02 = {do_zaplaty} zł, z tego zdrowotna "
            f"{zdrowotna_w_ix} zł (IV.37 = {_suma(blok_iv, 'p37')} zł, "
            f"VII.03 = {_suma(blok_vii, 'p3')} zł).", kod="zus.dra_kedu"
        )

    if dane.roczna is not None:
        zapisz_blok_rocznego(el(dra, "XII"), dane.roczna, oznaczenie="XII")

    blok_xiii = el(dra, "XIII")
    el(blok_xiii, "p1", dane.data_wypelnienia.isoformat())

    if dane.dra_cz2 is not None:
        _zapisz_dra_cz2(root, dane)

    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(root, encoding="UTF-8")
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise NieprawidloweDaneError(
            f"KEDU z DRA za {dane.okres} nie przechodzi schematu {PLIK_XSD} — "
            "plik nie powstał:\n  " + "\n  ".join(wynik.bledy[:10]), kod="zus.dra_niezgodna_z_schematem"
        )
    return tresc


#: Zgłoszenia ZUA i ZZA buduje `buduj_zgloszenie_xml` (DU/2026/518 § 1 ust. 1 pkt 1 i 3). Mają
#: ten sam układ bloków I, II, III i V w schemacie, więc jeden generator.
RODZAJE_ZGLOSZEN = ("ZUA", "ZZA")
#: Wykaz kodów przyczyny wyrejestrowania ubezpieczonego (ZWUA, blok IV p3, typ
#: `t_KodPrzyczynyWyrejestrUbezp_B_3`). Źródło: rozporządzenie Ministra Rodziny, Pracy i Polityki
#: Społecznej z 9 kwietnia 2026 r. (Dz.U. 2026 poz. 518), załącznik nr 24 „Kody wykorzystywane przy
#: wypełnianiu dokumentów”, pkt VII („Kod przyczyny wyrejestrowania ubezpieczonego”). Kod 100 to
#: ustanie tytułu do ubezpieczeń, a 500 zgon; pozostałe opisują inne przyczyny z tego samego wykazu.
KODY_PRZYCZYN_WYREJESTROWANIA = ("100", "500", "600", "700", "750", "800")
#: Tytuły z grupy 01 to pracownicy (załącznik nr 24, pkt I.1, 01 10 pracownik). Przy wyrejestrowaniu
#: pracownika ZUS wymaga bloku V (rozwiązanie stosunku pracy), którego program nie wypełnia.
_GRUPA_PRACOWNIKA = "01"
#: Zgłoszenie umowy o dzieło (RUD) nie ma typu w `kedu_5_7.xsd`, więc generator go nie buduje.
#: Kanał według zus.pl (formularz „Zgłoszenie umowy o dzieło”, aktualizacja 30 czerwca 2026 r.):
#: formularz jest do wypełnienia i wydruku z PDF oraz dostępny na eZUS.
_RUD_BRAK_WZORU = (
    "Zgłoszenie umowy o dzieło (RUD) nie ma typu w schemacie kedu_5_7.xsd, więc program go nie buduje. "
    "Według zus.pl formularz RUD („Zgłoszenie umowy o dzieło”) wypełnia się i drukuje z PDF "
    "albo wypełnia na eZUS, gdzie jest dostępny."
)
#: Termin zgłoszenia do ubezpieczeń: 7 dni od daty powstania obowiązku (art. 36 ust. 4 ustawy o
#: systemie ubezpieczeń społecznych). Ustawa nie ma własnej reguły na dzień wolny, więc działa KPA przez art. 123
#: u.s.u.s.: koniec terminu przypadający na sobotę albo dzień wolny przechodzi na następny dzień roboczy
#: (art. 57 § 4 KPA). Tu jest termin ustawowy; przesunięcie robi wołający (`terminarz.przesun_na_dzien_roboczy`
#: albo `terminarz.najblizsze`), bo Skrzynka i zaległości zachowują obie daty.
DNI_NA_ZGLOSZENIE = 7
#: Termin zgłoszenia wyrejestrowania: 7 dni od zaistnienia faktu wygaśnięcia tytułu (art. 36 ust. 11
#: ustawy o systemie ubezpieczeń społecznych), z tym samym przesunięciem co zgłoszenie (art. 57 § 4 KPA).
DNI_NA_WYREJESTROWANIE = 7


@dataclass(frozen=True)
class OsobaZgloszenia:
    """Osoba, której dotyczy zgłoszenie: blok III (`t_DAU`) w ZUA i ZZA."""

    pesel: str
    nazwisko: str
    imie: str
    data_urodzenia: date


@dataclass(frozen=True)
class Adres:
    """Adres zameldowania albo zamieszkania (`t_ADZMAP`, `t_ADKRAP`): p1 kod pocztowy, p2 miejscowość, p3 gmina,
    p4 ulica, p5 numer domu, p6 numer lokalu, p7 telefon. Pole `None` albo puste to brak, nie wartość zastępcza.
    """

    kod_pocztowy: str | None
    miejscowosc: str | None
    gmina: str | None
    ulica: str | None
    numer_domu: str | None
    numer_lokalu: str | None
    telefon: str | None


@dataclass(frozen=True)
class AdresKorespondencyjny:
    """Adres do korespondencji (`t_ADKB`): p1 kod pocztowy, p2 miejscowość, p3 ulica, p4 numer domu, p5 numer lokalu,
    p6 skrytka pocztowa (program jej nie wpisuje), p7 telefon. `t_ADKB` nie niesie gminy.
    """

    kod_pocztowy: str | None
    miejscowosc: str | None
    ulica: str | None
    numer_domu: str | None
    numer_lokalu: str | None
    telefon: str | None


@dataclass(frozen=True)
class DaneZgloszenia:
    """Dane osoby zgłoszenia ZUA i ZZA poza blokiem III, z karty osoby.

    Blok IV (`t_DEOZ`): p2 `Nazwisko` to nazwisko rodowe, p3 `Obywatelstwo`, p4 `Plec` to płeć (`K` albo `M`, jak
    `PlecTyp` w `osoba.xsd`). Ta kolejność jest też kolejnością art. 36 ust. 10 („nazwisko rodowe, obywatelstwo i
    płeć”). Imienia p1 program nie wpisuje: kartoteka ma jedno imię, a schemat nie opisuje, czym p1 jest.
    `kod_zawodu` idzie do ZUA X p1 i ZZA V p2, `kod_oddzialu_nfz` do ZUA VII p2 i ZZA VI p2.
    `adres_zameldowania` idzie do ZUA XI i ZZA VIII. `adres_zamieszkania` (ZUA XII, ZZA IX) i `adres_korespondencyjny`
    (ZUA XIII, ZZA X) są `None`, gdy nie ma ich w karcie: wtedy adres jest taki jak zameldowania albo go nie ma.
    Brak pola odmawia z nazwą pola, bez wartości zastępczej.
    """

    nazwisko_rodowe: str | None
    obywatelstwo: str | None
    plec: str | None
    kod_zawodu: str | None
    kod_oddzialu_nfz: str | None
    adres_zameldowania: Adres
    adres_zamieszkania: Adres | None
    adres_korespondencyjny: AdresKorespondencyjny | None


#: Kody Małego ZUS Plus (art. 18c u.s.u.s.), pierwsze cztery cyfry sześciocyfrowego kodu tytułu: 05 90 i 05 92.
KODY_MALY_ZUS_PLUS_ZGLOSZENIE = ("0590", "0592")


def termin_zgloszenia(data_powstania: date, opis: str, *, kod_tytulu: str | None = None) -> tuple[date, str]:
    """Ustawowy termin zgłoszenia ZUA i ZZA: 7 dni od daty powstania obowiązku ubezpieczenia. Bez przesunięcia.

    Mały ZUS Plus, który zaczął się w styczniu, ma termin późniejszy z dwóch: koniec stycznia albo 7 dni od powstania
    obowiązku (art. 36 ust. 4b u.s.u.s.: gdy koniec miesiąca jest bliżej niż 7 dni, zgłoszenie idzie w 7 dni). Podaje się
    `kod_tytulu`, żeby reguła dotyczyła tylko tych kodów; bez niego liczy się zwykłe 7 dni.

    Zwraca parę `(data_ustawowa, opis)`. Wołający podaje ją jako termin przesuwalny (`terminy_jednorazowe`) albo
    przesuwa sam przez `terminarz.przesun_na_dzien_roboczy`, żeby mieć datę efektywną: z soboty albo dnia wolnego
    na następny dzień roboczy (art. 57 § 4 KPA przez art. 123 u.s.u.s.). Opis podaje wołający, bo tu wiadomo tylko,
    jaki to termin, a nie kogo dotyczy w skrzynce.
    """
    termin = data_powstania + timedelta(days=DNI_NA_ZGLOSZENIE)
    if (
        kod_tytulu is not None
        and kod_tytulu.replace(" ", "")[:4] in KODY_MALY_ZUS_PLUS_ZGLOSZENIE
        and data_powstania.month == 1
    ):
        termin = max(date(data_powstania.year, 1, 31), termin)
    return termin, opis


def termin_wyrejestrowania(ostatni_dzien_tytulu: date, opis: str) -> tuple[date, str]:
    """Ustawowy termin zgłoszenia wyrejestrowania ZWUA: 7 dni od ostatniego dnia tytułu do ubezpieczeń. Bez przesunięcia.

    Ustawa liczy od zaistnienia faktu wygaśnięcia tytułu, nie podaje dnia, w którym ten fakt ma być
    liczony. Liczenie od ostatniego dnia tytułu daje wcześniejszy z dopuszczalnych terminów, więc jest
    bezpieczne. Zwraca parę `(data_ustawowa, opis)` jak `termin_zgloszenia`; przesunięcie robi wołający.
    """
    return ostatni_dzien_tytulu + timedelta(days=DNI_NA_WYREJESTROWANIE), opis


def _sprawdz_zgloszenie(osoba: OsobaZgloszenia, nip_platnika: str, kod_tytulu: str) -> None:
    """Format i zgodność PESEL-u z datą urodzenia zgłaszanej osoby. Komunikaty bez wartości:
    to dane osobowe, a komunikat trafia na ekran."""
    pesel = osoba.pesel
    if len(pesel) != 11 or not (pesel.isascii() and pesel.isdigit()):
        raise NieprawidloweDaneError("PESEL zgłaszanej osoby nie ma 11 cyfr.", kod="zus.zgloszenie_dane")
    if not pesel_ma_poprawna_cyfre_kontrolna(pesel):
        raise NieprawidloweDaneError("PESEL zgłaszanej osoby ma błędną cyfrę kontrolną.", kod="zus.zgloszenie_dane")
    miesiac_pola = int(pesel[2:4])
    stulecie = _PESEL_STULECIA.get(miesiac_pola // 20)
    data = osoba.data_urodzenia
    if stulecie is None or (
        stulecie + int(pesel[0:2]), miesiac_pola % 20, int(pesel[4:6])
    ) != (data.year, data.month, data.day):
        raise NieprawidloweDaneError(
            "Data urodzenia zgłaszanej osoby nie zgadza się z datą zakodowaną w PESEL-u.", kod="zus.zgloszenie_dane"
        )
    _sprawdz_nip(nip_platnika)
    if not re.fullmatch(r"\d{6}", kod_tytulu):
        raise NieprawidloweDaneError(
            f"Kod tytułu ubezpieczenia {kod_tytulu!r} nie ma 6 cyfr.", kod="zus.zgloszenie_dane"
        )


def _sprawdz_nip(nip_platnika: str) -> None:
    if len(nip_platnika) != 10 or not (nip_platnika.isascii() and nip_platnika.isdigit()):
        raise NieprawidloweDaneError("NIP płatnika nie ma 10 cyfr.", kod="zus.zgloszenie_dane")


def _el(parent: etree._Element, nazwa: str, tekst: str | None = None) -> etree._Element:
    e = etree.SubElement(parent, f"{{{PRZESTRZEN_NAZW}}}{nazwa}")
    if tekst is not None:
        e.text = tekst
    return e


#: Składki społeczne, których zakres osoby czyni ją objętą ubezpieczeniami społecznymi (ZUA, nie ZZA).
_SKLADKI_SPOLECZNE = ("emerytalne", "rentowe", "chorobowe", "wypadkowe")


def _sprawdz_rodzaj_do_zakresu(rodzaj: str, podlega: tuple[str, ...], dobrowolne_chorobowe: bool) -> None:
    """ZUA zgłasza do ubezpieczeń społecznych i zdrowotnego, ZZA tylko do zdrowotnego. Zakres składek osoby
    z kartoteki rozstrzyga więc rodzaj: ZUA bez żadnej składki społecznej i bez wniosku o chorobowe (zbieg z etatem,
    ulga na start, wspólnik z tytułem jdg) to odmowa, bo pusty blok VI byłby złym formularzem, a ZZA przy składce
    społecznej albo z wnioskiem o chorobowe też. Komunikat bez wartości: to dane osobowe."""
    spoleczne = dobrowolne_chorobowe or any(s in _SKLADKI_SPOLECZNE for s in podlega)
    if rodzaj == "ZUA" and not spoleczne:
        raise NieprawidloweDaneError(
            "Osoba ma tylko składkę zdrowotną (zbieg z etatem albo ulga na start), więc nie zgłasza się ZUA. "
            "Złóż ZZA, czyli zgłoszenie do ubezpieczenia zdrowotnego.", kod="zus.zgloszenie_dane"
        )
    if rodzaj == "ZZA" and spoleczne:
        raise NieprawidloweDaneError(
            "Osoba ma składki społeczne z tego tytułu, a ZZA zgłasza tylko do ubezpieczenia zdrowotnego. "
            "Złóż ZUA, czyli zgłoszenie do ubezpieczeń społecznych i zdrowotnego.", kod="zus.zgloszenie_dane"
        )


def _koperta_kedu(rodzaj: str, *, producent: str, symbol: str, wersja: str) -> tuple[etree._Element, etree._Element]:
    """Korzeń KEDU z nagłówkiem programu i pusty blok `ZUS<rodzaj>`. Zwraca (korzeń, dokument)."""
    root = etree.Element(f"{{{PRZESTRZEN_NAZW}}}KEDU", nsmap={None: PRZESTRZEN_NAZW}, wersja_schematu=WERSJA_SCHEMATU)
    program = _el(_el(root, "naglowek.KEDU"), "program")
    _el(program, "producent", producent)
    _el(program, "symbol", symbol)
    _el(program, "wersja", wersja)
    dokument = etree.SubElement(root, f"{{{PRZESTRZEN_NAZW}}}ZUS{rodzaj}", id_dokumentu="1")
    return root, dokument


def _zapisz_platnika_i_osobe(dokument: etree._Element, nip_platnika: str, osoba: OsobaZgloszenia) -> None:
    """Blok II (płatnik) i blok III (`t_DAU`, osoba) wspólne dla ZUA, ZZA i ZWUA."""
    _el(_el(dokument, "II"), "p1", nip_platnika)
    blok_iii = _el(dokument, "III")
    _el(blok_iii, "p1", osoba.pesel)
    _el(blok_iii, "p5", osoba.nazwisko.upper())
    _el(blok_iii, "p6", osoba.imie.upper())
    _el(blok_iii, "p7", osoba.data_urodzenia.isoformat())


def _braki_adresu(
    etykieta: str, kod: str | None, miejscowosc: str | None, numer_domu: str | None
) -> list[str]:
    """Nazwy pól adresu, których brakuje. Adres bez kodu, miejscowości albo numeru domu nie jest adresem. Ulicy nie
    ma na liście, bo miejscowość może nie mieć ulic."""
    pola = (
        ("kod pocztowy", kod),
        ("miejscowość", miejscowosc),
        ("numer domu", numer_domu),
    )
    return [f"{etykieta}: {nazwa}" for nazwa, wartosc in pola if not (wartosc or "").strip()]


def _sprawdz_braki_danych(dane: DaneZgloszenia, *, rodzaj: str, zdrowotne: bool) -> None:
    """Odmowa, gdy brakuje pola, które trafi do pliku. Komunikat nazywa pola, nie podaje wartości: to dane osobowe,
    a komunikat trafia na ekran. Kod NFZ jest w pliku zawsze w ZZA (blok VI) i w ZUA, gdy jest ubezpieczenie
    zdrowotne (blok VII), więc tylko wtedy go wymaga."""
    braki: list[str] = []
    if not (dane.nazwisko_rodowe or "").strip():
        braki.append("nazwisko rodowe (blok IV p2)")
    if not (dane.obywatelstwo or "").strip():
        braki.append("obywatelstwo (blok IV p3)")
    if dane.plec not in ("K", "M"):
        braki.append("płeć (blok IV p4)")
    if not (dane.kod_zawodu or "").strip():
        braki.append("kod wykonywanego zawodu")
    if (rodzaj == "ZZA" or zdrowotne) and not (dane.kod_oddzialu_nfz or "").strip():
        braki.append("kod oddziału NFZ")
    zameldowanie = dane.adres_zameldowania
    braki += _braki_adresu(
        "adres zameldowania", zameldowanie.kod_pocztowy, zameldowanie.miejscowosc, zameldowanie.numer_domu,
    )
    if dane.adres_zamieszkania is not None:
        zamieszkanie = dane.adres_zamieszkania
        braki += _braki_adresu(
            "adres zamieszkania", zamieszkanie.kod_pocztowy, zamieszkanie.miejscowosc, zamieszkanie.numer_domu,
        )
    if dane.adres_korespondencyjny is not None:
        korespondencja = dane.adres_korespondencyjny
        braki += _braki_adresu(
            "adres do korespondencji", korespondencja.kod_pocztowy, korespondencja.miejscowosc,
            korespondencja.numer_domu,
        )
    if braki:
        raise NieprawidloweDaneError(
            "W karcie osoby brakuje: " + ", ".join(braki) + ". Uzupełnij je poleceniem `place osoba dane` "
            "(w oknie: Kartoteka płacowa, „Dane do zgłoszenia ZUS…”; na stronie: Kartoteka płacowa, sekcja "
            "„Dane do zgłoszenia ZUA i ZZA”), zanim zgłoszenie powstanie.",
            kod="zus.zgloszenie_brak_danych",
        )


def _zapisz_pola(blok: etree._Element, *pola: str | None) -> None:
    """Pola bloku w kolejności schematu: pierwsza wartość to p1. Pusta wartość to element pominięty (`minOccurs=0`),
    ale numer kolejnych pól zostaje, bo każde pole ma swoje miejsce w kolejności."""
    for numer, wartosc in enumerate(pola, start=1):
        if wartosc is not None and wartosc.strip():
            _el(blok, f"p{numer}", wartosc.strip())


def _zapisz_dane_osobowe(dokument: etree._Element, dane: DaneZgloszenia) -> None:
    """Blok IV (`t_DEOZ`): nazwisko rodowe p2, obywatelstwo p3 i płeć p4. Imię p1 zostaje puste.
    Wołający sprawdza braki przez `_sprawdz_braki_danych`."""
    blok_iv = _el(dokument, "IV")
    _zapisz_pola(
        blok_iv, None, (dane.nazwisko_rodowe or "").upper(), (dane.obywatelstwo or "").upper(), dane.plec
    )


def _zapisz_adres(blok: etree._Element, adres: Adres) -> None:
    """Adres zameldowania albo zamieszkania (`t_ADZMAP`, `t_ADKRAP`): p1 kod, p2 miejscowość, p3 gmina, p4 ulica,
    p5 numer domu, p6 numer lokalu, p7 telefon. Program nie wpisuje p8 (państwo i kod zagraniczny): obsługuje tylko
    adresy w Polsce, a p8 w schemacie jest typu telefonu."""
    _zapisz_pola(
        blok, adres.kod_pocztowy, adres.miejscowosc, adres.gmina, adres.ulica, adres.numer_domu,
        adres.numer_lokalu, adres.telefon,
    )


def _zapisz_adres_korespondencyjny(blok: etree._Element, adres: AdresKorespondencyjny) -> None:
    """Adres do korespondencji (`t_ADKB`): p1 kod, p2 miejscowość, p3 ulica, p4 numer domu, p5 numer lokalu,
    p6 skrytka pocztowa (nie wpisywana), p7 telefon."""
    _zapisz_pola(
        blok, adres.kod_pocztowy, adres.miejscowosc, adres.ulica, adres.numer_domu, adres.numer_lokalu, None,
        adres.telefon,
    )


def _zapisz_adresy(dokument: etree._Element, dane: DaneZgloszenia, nazwy: tuple[str, str, str]) -> None:
    """Adresy zgłoszenia. Zameldowanie zawsze, zamieszkanie i do korespondencji tylko gdy są w karcie: na formularzu
    wypełnia się je, gdy różnią się od zameldowania. `nazwy` to bloki zameldowania, zamieszkania i korespondencji."""
    zameldowanie, zamieszkanie, korespondencja = nazwy
    _zapisz_adres(_el(dokument, zameldowanie), dane.adres_zameldowania)
    if dane.adres_zamieszkania is not None:
        _zapisz_adres(_el(dokument, zamieszkanie), dane.adres_zamieszkania)
    if dane.adres_korespondencyjny is not None:
        _zapisz_adres_korespondencyjny(_el(dokument, korespondencja), dane.adres_korespondencyjny)


def _zapisz_kod_tytulu(blok: etree._Element, kod_tytulu: str) -> None:
    """Pole `p1` typu `t_KodTytuluUbezpieczenia_6` w bloku V (ZUA, ZZA) albo IV (ZWUA)."""
    kod = _el(blok, "p1")
    _el(kod, "p1", kod_tytulu[:4])
    _el(kod, "p2", kod_tytulu[4])
    _el(kod, "p3", kod_tytulu[5])


def _zapisz_ubezpieczenia_zua(
    dokument: etree._Element,
    podlega: tuple[str, ...],
    data_powstania: date,
    dobrowolne_chorobowe_od: date | None,
    kod_oddzialu_nfz: str,
) -> None:
    """Bloki VI, VII i VIII ZUA. VI: data powstania obowiązku i znaczniki obowiązkowych ubezpieczeń (w formularzu
    X w polu, w XML `true`; pola bez X są puste). VII: data powstania obowiązku zdrowotnego i kod oddziału NFZ.
    VIII: wniosek o dobrowolne chorobowe, p5 i od dnia p6 (art. 14 ust. 1 i 1a ustawy o systemie ubezpieczeń
    społecznych); `dobrowolne_chorobowe_od` wybiera wołający według terminu zgłoszenia."""
    blok_vi = _el(dokument, "VI")
    _el(blok_vi, "p1", data_powstania.isoformat())
    for pole, skladka in (
        ("p2", "emerytalne"),
        ("p3", "rentowe"),
        ("p4", "chorobowe"),
        ("p5", "wypadkowe"),
    ):
        if skladka in podlega:
            _el(blok_vi, pole, "true")
    if "zdrowotne" in podlega:
        blok_vii = _el(dokument, "VII")
        _el(blok_vii, "p1", data_powstania.isoformat())
        _el(blok_vii, "p2", kod_oddzialu_nfz)
    if dobrowolne_chorobowe_od is not None:
        blok_viii = _el(dokument, "VIII")
        _el(blok_viii, "p5", "true")
        _el(blok_viii, "p6", dobrowolne_chorobowe_od.isoformat())


def _waliduj_kedu(root: etree._Element, rodzaj: str, katalog_xsd: Path) -> bytes:
    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(root, encoding="UTF-8")
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise NieprawidloweDaneError(
            f"Zgłoszenie {rodzaj} nie przechodzi schematu {PLIK_XSD}, plik nie powstał:\n  "
            + "\n  ".join(wynik.bledy[:10]), kod="zus.zgloszenie_niezgodne_z_schematem"
        )
    return tresc


def buduj_zgloszenie_xml(
    rodzaj: str,
    osoba: OsobaZgloszenia,
    kod_tytulu: str,
    data_powstania: date,
    *,
    dane_osobowe: DaneZgloszenia,
    podlega: tuple[str, ...],
    dobrowolne_chorobowe_od: date | None,
    nip_platnika: str,
    producent: str,
    symbol: str,
    wersja: str,
    katalog_xsd: Path,
) -> bytes:
    """KEDU z jednym zgłoszeniem ZUA albo ZZA dla `osoba` z kodem `kod_tytulu`.

    `data_powstania` to data powstania obowiązku ubezpieczenia. ZUA niesie ją w VI p1 i VII p1 (ubezpieczenie
    zdrowotne), ZZA w VI p1, a I p1 jest zaznaczone (zgłoszenie do ubezpieczeń). I p3 (data nadania) wypełnia ZUS,
    więc program jej nie wpisuje. Termin liczy `termin_zgloszenia`. Płatnikiem jest `nip_platnika` (blok II).
    Blok IV niesie `dane_osobowe` (nazwisko rodowe, obywatelstwo, płeć), a brak pól potrzebnych w pliku odmawia
    z nazwą pola.

    `podlega` to składki obowiązkowe osoby (`emerytalne`, `rentowe`, `chorobowe`, `wypadkowe`, `zdrowotne`):
    VI p2–p5 zaznaczają emerytalne, rentowe, chorobowe i wypadkowe. Dobrowolne chorobowe nie jest w `podlega`.

    `dobrowolne_chorobowe_od` to wniosek o dobrowolne chorobowe (ZUA, blok VIII p5 i p6): dzień od którego ma
    obowiązywać (art. 14 ust. 1 i 1a ustawy o systemie ubezpieczeń społecznych). Wołający podaje dzień
    powstania obowiązku przy zgłoszeniu w terminie, a dzień złożenia po terminie. `None` to brak wniosku, bo ZZA go nie niesie, a pracownik nie składa go
    dobrowolnie. Adresy, kod zawodu i kod NFZ idą z `dane_osobowe`; bloku bez tych danych w pliku nie ma.

    Wyrejestrowanie buduje `buduj_wyrejestrowanie_xml`. Zgłoszenia płatnika (ZPA) nie ma: spółka z KRS zgłasza dane do US.
    Dla RUD funkcja odmawia z kanałem według zus.pl. Wynik przechodzi walidację XSD przed zwróceniem;
    niezgodny plik nie powstaje.
    """
    if rodzaj == "RUD":
        raise NieprawidloweDaneError(_RUD_BRAK_WZORU, kod="zus.zgloszenie_brak_wzoru")
    if rodzaj not in RODZAJE_ZGLOSZEN:
        raise NieprawidloweDaneError(f"Ten generator nie buduje zgłoszenia {rodzaj!r}.", kod="zus.zgloszenie_dane")
    _sprawdz_zgloszenie(osoba, nip_platnika, kod_tytulu)
    _sprawdz_rodzaj_do_zakresu(rodzaj, podlega, dobrowolne_chorobowe_od is not None)
    _sprawdz_braki_danych(dane_osobowe, rodzaj=rodzaj, zdrowotne="zdrowotne" in podlega)
    root, dokument = _koperta_kedu(rodzaj, producent=producent, symbol=symbol, wersja=wersja)
    _el(_el(dokument, "I"), "p1", "true")
    _zapisz_platnika_i_osobe(dokument, nip_platnika, osoba)
    _zapisz_dane_osobowe(dokument, dane_osobowe)
    blok_v = _el(dokument, "V")
    _zapisz_kod_tytulu(blok_v, kod_tytulu)
    kod_zawodu = (dane_osobowe.kod_zawodu or "").strip()
    kod_nfz = (dane_osobowe.kod_oddzialu_nfz or "").strip()
    if rodzaj == "ZUA":
        _zapisz_ubezpieczenia_zua(dokument, podlega, data_powstania, dobrowolne_chorobowe_od, kod_nfz)
        _el(_el(dokument, "X"), "p1", kod_zawodu)
        _zapisz_adresy(dokument, dane_osobowe, ("XI", "XII", "XIII"))
    else:
        _el(blok_v, "p2", kod_zawodu)
        blok_vi = _el(dokument, "VI")
        _el(blok_vi, "p1", data_powstania.isoformat())
        _el(blok_vi, "p2", kod_nfz)
        _zapisz_adresy(dokument, dane_osobowe, ("VIII", "IX", "X"))
    return _waliduj_kedu(root, rodzaj, katalog_xsd)


def buduj_wyrejestrowanie_xml(
    osoba: OsobaZgloszenia,
    kod_tytulu: str,
    ostatni_dzien_tytulu: date,
    kod_przyczyny: str,
    *,
    nip_platnika: str,
    producent: str,
    symbol: str,
    wersja: str,
    katalog_xsd: Path,
) -> bytes:
    """KEDU z wyrejestrowaniem ZUS ZWUA osoby `osoba` z tytułu `kod_tytulu`.

    `ostatni_dzien_tytulu` to ostatni dzień tytułu do ubezpieczeń. Wyrejestrowanie idzie z dniem następnym
    (poradnik ZUS ZWUA: pracownik zatrudniony do 12 stycznia 2019 r. wyrejestrowany z dniem 13 stycznia
    2019 r.), więc ten dzień plus jeden trafia do bloku IV p2. Termin zgłoszenia liczy `termin_wyrejestrowania`.
    `kod_przyczyny` musi być z `KODY_PRZYCZYN_WYREJESTROWANIA` (blok IV p3); wyboru przyczyny nie robi generator.

    Osoba z grupy 01 odmawia: wyrejestrowanie pracownika niesie blok V (rozwiązanie stosunku pracy), którego
    program nie wypełnia. Dla pozostałych tytułów blok V nie jest wypełniany. Wynik przechodzi walidację XSD.
    """
    _sprawdz_zgloszenie(osoba, nip_platnika, kod_tytulu)
    if kod_tytulu.startswith(_GRUPA_PRACOWNIKA):
        # Import tutaj: `terminarz` ciągnie `podatki`, a `podatki.ubezpieczenie` importuje ten moduł.
        from eliczydlo.terminarz.model import przesun_na_dzien_roboczy

        ustawowy, _ = termin_wyrejestrowania(ostatni_dzien_tytulu, "")
        termin = przesun_na_dzien_roboczy(ustawowy)
        raise NieprawidloweDaneError(
            "Wyrejestrowanie pracownika wymaga bloku V (rozwiązanie stosunku pracy), którego program nie wypełnia. "
            f"Złóż ZWUA w ePłatniku albo w eZUS (dawne PUE ZUS) do {termin.isoformat()} "
            f"({DNI_NA_WYREJESTROWANIE} dni od ostatniego dnia tytułu, z przesunięciem na dzień roboczy).",
            kod="zus.zgloszenie_brak_bloku_v",
        )
    if kod_przyczyny not in KODY_PRZYCZYN_WYREJESTROWANIA:
        raise NieprawidloweDaneError(
            f"Kod przyczyny wyrejestrowania {kod_przyczyny!r} nie jest w wykazie z załącznika nr 24.",
            kod="zus.zgloszenie_dane",
        )
    root, dokument = _koperta_kedu("ZWUA", producent=producent, symbol=symbol, wersja=wersja)
    _el(_el(dokument, "I"), "p1", "true")
    _zapisz_platnika_i_osobe(dokument, nip_platnika, osoba)
    blok_iv = _el(dokument, "IV")
    _zapisz_kod_tytulu(blok_iv, kod_tytulu)
    _el(blok_iv, "p2", (ostatni_dzien_tytulu + timedelta(days=1)).isoformat())
    _el(blok_iv, "p3", kod_przyczyny)
    return _waliduj_kedu(root, "ZWUA", katalog_xsd)
