"""Generator XML zeznania PIT-36L z załącznikiem PIT/B.

Kwoty pochodzą WYŁĄCZNIE z `podatki.pit36l_roczny.DaneRoczneP36L` (jedno
źródło: `pit36l_roczny.wylicz`) i z miesięcznych zaliczek silnika
`podatki.deklaracja.wylicz_narastajaco` (`zaliczki_miesieczne` niżej).
Moduł nie liczy podatku drugi raz: pozycje pośrednie formularza (np.
poz. 50, 67, 70, 72) wynikają z objaśnień wzoru przy zerowych pozycjach,
których program nie obsługuje, a każda pozycja, którą zna też
`DaneRoczneP36L`, jest z nią porównywana (asercja, nie ciche nadpisanie).

Źródło semantyki pozycji: objaśnienia wzoru w arkuszu `styl.xsl` CRD
(PIT-36L(21) 2-0E: crd.gov.pl/wzor/2026/09/17/14379/styl.xsl, SHA-256
6bf760b6…1a81; PIT/B(23): crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/
27/eD/PITB36X/PIT_B(23)_Z36X_v1-0E.xsl, SHA-256 0db73d7a…563d; pobrane;
tekst objaśnień 1-0E identyczny z 2-0E). Cytaty niżej są z
tych arkuszy. Przepisy: ustawa o PIT t.j. Dz.U. 2026 poz. 592 (ELI).

Strata roku (dochód roczny ujemny) nie jest odmową. Poz. 30 PIT-36L jest zerem,
a kwota straty idzie do poz. 31, bo schemat nie przyjmuje wartości ujemnej w poz. 30.
W PIT/B strata zajmuje miejsce dochodu: poz. 10, 25 i 33 zamiast poz. 9, 24 i 32.
W roku straty nie ma odliczenia straty z lat ubiegłych ani składki zdrowotnej, bo
odliczenie nie może obniżyć dochodu poniżej zera (art. 9 ust. 3, art. 30c ust. 2 pkt 2).

Pozycje, których program nie obsługuje, i dlaczego zeznanie wtedy NIE
powstaje (`podatki.zeznanie_nieobslugiwane`, nigdy cichy zerowy wpis):

* korekta remanentowa różna od zera — art. 24 ust. 2 ustawy każe dochód
  powiększyć albo pomniejszyć o różnicę remanentów, a kolumna d poz. 30
  to „Dochód (b – c)”; objaśnienia wzoru nie mówią, czy różnica remanentów
  idzie do kolumny c (koszty), więc program tego nie rozstrzyga;
* odliczenie straty z lat ubiegłych (art. 9 ust. 3) wpisuje się w poz. 38–39 tylko
  dla wzoru z `pozycje_straty_zweryfikowane`; dla pozostałych wzorów zeznanie
  z odliczeniem nie powstaje;
* zbycie składnika majątku w roku (PIT/B poz. 36–37 wymagają wydzielenia
  przychodu i kosztów zbycia, których silnik roczny nie rozdziela) — odmowa
  dotyczy tylko środków trwałych z ewidencji, resztę zbyć (wyposażenie,
  sprzedaż zaksięgowana ręcznie) sprawdza wydruk kontrolny pytaniem;
* zaliczka zapłacona z groszami (poz. 103–136 są w pełnych złotych).

Sposób zaliczek (P_17 kwartalny, P_18 uproszczony) idzie z profilu, a miesięczne nie zgłaszają
nic. Składki społeczne zapłacone w roku idą do P_40 (art. 26 ust. 1 pkt 2 lit. a) z
`dane.odliczenie_skladek_spolecznych`; ich zbieg tytułów (kod 05 10, docs/FUNKCJE.md, sekcja „Co robi”) pilnuje
`podatki.skladki_spoleczne.tryb_skladek_w_miesiacu`, a inny kod tytułu to odmowa. Pomijane, bo program ich nie prowadzi (pozycje opcjonalne w schemacie):
korekta (P_7), informacje dodatkowe (P_11–P_16 i P_19–P_21), zwolnienia (P_22–P_27),
działy specjalne (P_33–P_37), ulgi P_42–P_49, część G.1–G.3 i G.5
(P_51–P_66, P_68, P_69, P_71), doliczenia i podatek zagraniczny (P_75–
P_77), PIT/O (P_79), podatek z art. 30g (P_91–P_102, P_116–P_129, P_138),
P_139–P_144, część M (P_147–P_170), P_171, OPP (P_172–P_175), kontakt i
rachunek (P_176–P_193), IP Box w PIT/B (P_26–P_29, wtedy poz. 32 PIT/B =
poz. 24: „Do kwoty z poz. 24 należy dodać kwotę z poz. 28”, a poz. 28 = 0
przy poz. 26 = 0), zawieszenie działalności (PIT/B P_34–P_35, P_39) i
składki społeczne w kosztach (PIT/B P_38).
"""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import deklaracja, wplaty, zaliczki_sposob
from eliczydlo.podatki.pit36l_roczny import DaneRoczneP36L
from eliczydlo.podatki.wzory_pit36l import WzorPit36L, wzor_dla_roku

#: Schemat ORD-ZU przyjmuje treść uzasadnienia do 2000 znaków (typ TTekstowy1).
MAKS_ZNAKOW_UZASADNIENIA = 2000

_GROSZ = Decimal("0.01")
_ZLOTY = Decimal("1")
_ZERO = Decimal("0")

#: Numery pozycji zaliczek miesięcznych (poz. 84 formularza): miesiąc ->
#: (należna zaliczka, zapłacona zaliczka). Kolumny „podatek z art. 30g”
#: (P_91–P_102, P_116–P_128) pomijane — patrz docstring modułu.
_POZ_ZALICZEK: dict[int, tuple[str, str]] = {
    1: ("P_85", "P_103"),
    2: ("P_86", "P_104"),
    3: ("P_87", "P_105"),
    4: ("P_88", "P_106"),
    5: ("P_89", "P_107"),
    6: ("P_90", "P_108"),
    7: ("P_109", "P_130"),
    8: ("P_110", "P_131"),
    9: ("P_111", "P_132"),
    10: ("P_112", "P_133"),
    11: ("P_113", "P_134"),
    12: ("P_114", "P_135"),
}


@dataclass(frozen=True)
class DanePodatnika:
    """Część B wzoru: NIP, nazwisko, pierwsze imię, data urodzenia (poz.
    10), oraz urząd z części A. Adresu wzór PIT-36L(21) nie ma."""

    nip: str
    imie: str
    nazwisko: str
    data_urodzenia: date
    kod_urzedu: str


@dataclass(frozen=True)
class ZaliczkaMiesiaca:
    miesiac: int
    nalezna: Decimal
    zaplacona: Decimal


@dataclass(frozen=True)
class Pozycja:
    poz: str
    opis: str
    kwota: Decimal


@dataclass(frozen=True)
class PozycjaTekstowa:
    """Pozycja tekstowa (`TZnakowy`), np. źródło straty (poz. 38), albo wybór `TWybor1`
    o wartości 1 (sposób zaliczek, P_17 i P_18). Nie wchodzi
    do sum ani do wydruku kwot. `przed` to numer pozycji z kwotą, przed którą
    pozycja tekstowa stoi w sekwencji schematu (P_38 przed P_39)."""

    poz: str
    tekst: str
    przed: str


@dataclass(frozen=True)
class PozycjeZeznania:
    """Pozycje do XML i do wydruku kontrolnego — jedna lista dla obu."""

    zeznanie: tuple[Pozycja, ...]
    pitb: tuple[Pozycja, ...]
    #: Pozycje tekstowe zeznania (poz. 38, źródło straty); puste, gdy brak straty.
    tekstowe: tuple[PozycjaTekstowa, ...] = ()

    def kwota(self, poz: str) -> Decimal:
        for p in self.zeznanie:
            if p.poz == poz:
                return p.kwota
        raise KeyError(poz)


def zaliczki_miesieczne(
    conn: sqlite3.Connection,
    rok: int,
    *,
    od_dzialalnosci: date | None = None,
    data_zakonczenia: date | None = None,
) -> tuple[ZaliczkaMiesiaca, ...]:
    """Zaliczka należna i zapłacona za każdy miesiąc roku od pierwszego
    miesiąca z wpisami KPiR (ten sam start co `pit36l_roczny.wylicz`).

    Należna = `zaliczka_biezaca` silnika miesięcznego (art. 44 ust. 3f
    ustawy o PIT); zapłacona = wpłaty ZA okres (ewidencja wpłat, reguła
    per okres jak w `pit36l_roczny`). Miesiące przed startem nie mają
    pozycji w zeznaniu."""
    # Wszystkie miesiące od startu do grudnia: wpłata za okres po zakończeniu działalności (kwartał
    # zamknięty w połowie, zapłacony później) też należy do roku, więc musi mieć swój wiersz.
    miesiace = kpir_zamkniecie_roku.miesiace_roku(conn, rok)
    koniec = kpir_zamkniecie_roku.miesiac_koncowy_roku(conn, rok)
    # Ten sam koniec co `pit36l_roczny.wylicz`: bez daty w configu i przy wpisie przekształcenia zaliczka nie może
    # liczyć składki za cały ostatni miesiąc.
    koniec_dzialalnosci = kpir_zamkniecie_roku.koniec_dzialalnosci(conn, data_zakonczenia)
    start = miesiace[0]
    # Wpłaty za miesiąc końca kwartału wchodzą do zaliczki, tak jak w `wylicz_miesiac_zaliczki`.
    wplaty_do_konca = deklaracja.wplaty_do_konca_dzialalnosci(conn, koniec_dzialalnosci, od_dzialalnosci=od_dzialalnosci)
    wynik: list[ZaliczkaMiesiaca] = []
    zaplacone_poprzednio = _ZERO
    poprzedni = f"{rok}-{int(start[5:7]) - 1:02d}" if int(start[5:7]) > 1 else None
    if poprzedni is not None:
        zaplacone_poprzednio = wplaty.suma_zaplacona_za_okresy_do(
            conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=rok, do_miesiaca=poprzedni
        )
    for miesiac in miesiace:
        # Po zakończeniu działalności nic nie przybywa do należnych: przebieg kończy się miesiącem remanentu.
        if miesiac > koniec:
            # Po końcu jedyną należną jest zaliczka za kwartał, którego miesiąc 3 wypada po końcu (art. 44 ust. 3g).
            nalezna = (
                deklaracja.wylicz_miesiac_zaliczki(
                    conn,
                    start,
                    miesiac,
                    od_dzialalnosci=od_dzialalnosci,
                    koniec_dzialalnosci=koniec_dzialalnosci,
                ).zaliczka_biezaca
                if deklaracja.kwartal_platny_po_koncu(
                    conn, miesiac, koniec_dzialalnosci, od_dzialalnosci=od_dzialalnosci
                )
                else _ZERO
            ) if koniec_dzialalnosci is not None else _ZERO
        else:
            nalezna = deklaracja.wylicz_narastajaco(
                conn,
                start,
                miesiac,
                rok=rok,
                od_dzialalnosci=od_dzialalnosci,
                # Zaliczka za niepełny kwartał wychodzi w miesiącu 3 kwartału (wiersz poniżej), jak w widoku
                # `wylicz_miesiac_zaliczki`. Flaga zamykająca kwartał w miesiącu końca dałaby ją drugi raz.
                koniec_przebiegu=False,
                data_zakonczenia=koniec_dzialalnosci,
                wplaty_do=(
                    wplaty_do_konca
                    if koniec_dzialalnosci is not None and miesiac == koniec_dzialalnosci.strftime("%Y-%m")
                    else None
                ),
            ).zaliczka_biezaca
        zaplacone = wplaty.suma_zaplacona_za_okresy_do(
            conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=rok, do_miesiaca=miesiac
        )
        wynik.append(
            ZaliczkaMiesiaca(
                miesiac=int(miesiac[5:7]),
                nalezna=nalezna,
                zaplacona=zaplacone - zaplacone_poprzednio,
            )
        )
        zaplacone_poprzednio = zaplacone
    return tuple(wynik)


def sposob_zaliczek_roku(
    conn: sqlite3.Connection, rok: int, od_dzialalnosci: date | None = None
) -> str:
    """Sposób wpłacania zaliczek za `rok`: miesięczne, kwartalne albo uproszczone.

    Zeznanie informuje o kwartalnym (art. 44 ust. 3i) i uproszczonym (ust. 6d) sposobie, więc
    potrzebuje jednego sposobu za cały rok. Miesiące liczą się od pierwszego wpisu KPiR, tak jak
    w `zaliczki_miesieczne`, a rok bez wpisów nie ma zaliczek do zgłoszenia. Każdy miesiąc bierze
    profil z dnia, który rozstrzyga formę (`dzien_profilu_w_okresie`), jak w deklaracji."""
    miesiace = kpir_zamkniecie_roku.miesiace_do_zamkniecia(conn, rok)
    # Ta sama bramka art. 22k ust. 11 co silnik zaliczek: kwartalne bez odpowiedzi odmawia tutaj powodem.
    sposoby = {deklaracja.sposob_zaliczek_za_okres(conn, m, od_dzialalnosci) for m in miesiace}
    if len(sposoby) > 1:
        raise PodatkiError(
            f"Rok {rok} obejmuje więcej niż jeden sposób wpłacania zaliczek ({', '.join(sorted(sposoby))}). "
            "Zeznanie informuje o jednym sposobie za cały rok, więc złóż je ręcznie z wydruku "
            "`podatki pit36l --rok`.",
            kod="podatki.sposob_zaliczek_nieobslugiwany",
        )
    return sposoby.pop() if sposoby else zaliczki_sposob.SPOSOB_MIESIECZNE


def zbycie_skladnika_w_roku(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy w roku zbyto składnik majątku z ewidencji z przychodem albo kosztem
    ze zbycia — PIT/B poz. 36 i 37.

    Źródłem jest `wylaczenie_ze_skladki`, do której `zbadz_skladnik` zapisuje
    wiersz przy każdym zbyciu z przychodem albo kosztem. Nie używamy
    `srodek_trwaly.kpir_wpis_zbycia_id`: ten klucz powstaje tylko wtedy, gdy
    zbycie samo zakłada wpis KPiR (przychód bez faktury albo koszt większy od
    zera), więc sprzedaż za fakturę bez kosztu go nie ma.

    Ograniczenie: brama widzi WYŁĄCZNIE środki trwałe z ewidencji. Nie widzi
    zbycia wyposażenia powyżej 1 500 zł, składników o okresie używania do
    roku ani sprzedaży środka trwałego zaksięgowanej w KPiR ręcznie, bez
    powiązania z ewidencją. Dlatego wydruk kontrolny `podatki pit36l-xml`
    pyta wprost, czy w roku było zbycie składnika majątku."""
    wiersz = conn.execute(
        "SELECT COUNT(*) FROM wylaczenie_ze_skladki "
        "WHERE rok = ? AND srodek_trwaly_id IS NOT NULL",
        (rok,),
    ).fetchone()
    return bool(wiersz[0])


def _calkowita(kwota: Decimal, co: str, *, nalezna: bool = False) -> Decimal:
    if kwota != kwota.quantize(_ZLOTY):
        if nalezna:
            raise PodatkiError(
                f"{co} = {kwota} zł ma grosze, a ta pozycja zeznania jest w pełnych "
                "złotych — zaliczka należna pochodzi z silnika zaliczek (art. 44 "
                "ust. 3f ustawy o PIT), więc to wskazuje na błąd w danych zaliczek. "
                "Sprawdź `podatki zaliczka`, złóż zeznanie ręcznie.", kod="podatki.zeznanie_nieobslugiwane"
            )
        raise PodatkiError(
            f"{co} = {kwota} zł ma grosze, a ta pozycja zeznania jest w pełnych "
            "złotych — program nie zaokrągla wpłaty za Ciebie. Sprawdź wpis w "
            "ewidencji wpłat (`podatki wplata lista`) albo złóż zeznanie ręcznie.", kod="podatki.zeznanie_nieobslugiwane"
        )
    return kwota.quantize(_ZLOTY)


def pozycje(
    dane: DaneRoczneP36L,
    zaliczki: Sequence[ZaliczkaMiesiaca],
    *,
    stawka_pit: Decimal,
    sposob_zaliczek: str,
) -> PozycjeZeznania:
    """Pozycje zeznania i PIT/B z danych rocznych. Odmawia (patrz
    docstring modułu) zamiast wypełniać pozycje, których nie zna."""
    if dane.korekta_remanentowa != _ZERO:
        raise PodatkiError(
            f"Rok {dane.rok} ma korektę remanentową {dane.korekta_remanentowa:+} zł "
            "(art. 24 ust. 2 ustawy o PIT). Objaśnienia wzoru PIT-36L(21) nie mówią, "
            "czy różnicę remanentów wpisuje się w kolumnie kosztów (poz. 29), skoro "
            "dochód (poz. 30) to „b – c” — program tego nie rozstrzyga. Złóż "
            "zeznanie ręcznie z wydruku `podatki pit36l --rok`.", kod="podatki.zeznanie_nieobslugiwane"
        )
    if dane.strata_odliczona != _ZERO and not wzor_dla_roku(dane.rok).pozycje_straty_zweryfikowane:
        raise PodatkiError(
            f"Rok {dane.rok} odlicza stratę z lat ubiegłych {dane.strata_odliczona} zł (art. 9 ust. 3 "
            "ustawy o PIT). Pozycje straty na wzorze tego roku nie są sprawdzone, więc program ich "
            "nie wypełnia. Złóż zeznanie ręcznie z wydruku `podatki pit36l --rok`.",
            kod="podatki.zeznanie_nieobslugiwane",
        )
    if dane.przychod_roczny - dane.koszty_roczne != dane.dochod_roczny:
        raise AssertionError("dochód roczny bez korekty remanentowej ≠ przychód − koszty")

    suma_naleznych = sum((z.nalezna for z in zaliczki), _ZERO)
    suma_zaplaconych = sum((z.zaplacona for z in zaliczki), _ZERO)
    # Niezmiennik, nie warunek danych: suma miesięcznych zaliczek należnych
    # i zaliczka należna narastająco za grudzień są liczone tą samą sumą z
    # `deklaracja.wylicz_narastajaco` (art. 44 ust. 3f), więc różnica to błąd.
    if suma_naleznych != dane.zaliczki_nalezne_rocznie:
        raise AssertionError(
            f"suma miesięcznych zaliczek należnych {suma_naleznych} ≠ zaliczki "
            f"należne za rok {dane.zaliczki_nalezne_rocznie}"
        )
    if suma_zaplaconych != dane.zaliczki_zaplacone_rocznie:
        raise PodatkiError(
            f"Wpłaty zaliczek za miesiące od pierwszego miesiąca księgi "
            f"({suma_zaplaconych} zł) różnią się od wpłat za cały rok "
            f"{dane.rok} ({dane.zaliczki_zaplacone_rocznie} zł) — w ewidencji są "
            "wpłaty za okresy sprzed pierwszego wpisu KPiR. Popraw okres wpłaty "
            "(`podatki wplata lista`) albo złóż zeznanie ręcznie.", kod="podatki.zeznanie_nieobslugiwane"
        )

    przychod = dane.przychod_roczny
    koszty = dane.koszty_roczne
    dochod = dane.dochod_roczny
    # Poz. 30 to dochód dodatni, a strata roku idzie do poz. 31 (zob. docstring modułu).
    dochod_dodatni = max(dochod, _ZERO)
    strata_roku = max(-dochod, _ZERO)
    # „Suma odliczeń nie może przekroczyć dochodu z poz. 30” (objaśnienie
    # części F). `pit36l_roczny` ucina podstawę w zerze tym samym skutkiem.
    # Składki społeczne (poz. 40) odejmują się przed zdrowotną i stratą (art. 26 ust. 1 pkt 2 lit. a
    # i art. 30c ust. 2 pkt 1), więc poz. 41 i podstawa liczą się z dochodu po nich.
    p40 = min(dane.odliczenie_skladek_spolecznych, dochod_dodatni)
    dochod_po_p40 = dochod_dodatni - p40
    p41 = min(dane.odliczenie_skladki_zdrowotnej, dochod_po_p40)
    strata = dane.strata_odliczona
    if strata + p41 > dochod_po_p40:
        raise PodatkiError(
            f"Rok {dane.rok}: odliczenie straty ({strata} zł) i składki zdrowotnej ({p41} zł) razem "
            f"przekraczają dochód po składkach społecznych ({dochod_po_p40} zł). Objaśnienia wzoru nie mówią, którą kwotę "
            "wpisać w poz. 39 i 41 w takim przypadku. Złóż zeznanie ręcznie z wydruku "
            "`podatki pit36l --rok`.",
            kod="podatki.zeznanie_nieobslugiwane",
        )
    # Poz. 50: „Od sumy kwot z poz. 30 i 35 należy odjąć sumę kwot z poz. od
    # 39 do 49”; poz. 67: „Do kwoty z poz. 50 należy dodać kwoty z poz. 52
    # oraz 61 i 66”; poz. 70: „Do kwoty z poz. 67 należy dodać kwotę z poz.
    # 68, a następnie odjąć kwotę z poz. 69”; poz. 72: „Od kwoty z poz. 70
    # należy odjąć kwotę z poz. 71” — poz. 39 to odliczona strata, poz. 41 składka,
    # pozycje 35–38, 42–49, 52, 61, 66, 68, 69 i 71 są zerowe (nieobsługiwane),
    # więc 50 = 67 = 70 = 72. Poz. 40 to składki społeczne zapłacone w roku, nie zero.
    p50 = dochod_po_p40 - p41 - strata
    p73 = p50.quantize(_ZLOTY, rounding=ROUND_HALF_UP)
    if p73 != dane.podstawa_opodatkowania:
        raise AssertionError(f"poz. 73 {p73} ≠ podstawa {dane.podstawa_opodatkowania}")
    # Poz. 74: „Należy obliczyć podatek od podstawy z poz. 73” (19 %).
    p74 = (p73 * stawka_pit).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    # Poz. 78 = 74 + 76 − 77, poz. 80 = 78 − 79 (76, 77, 79 zerowe); poz. 81
    # „Kwota z poz. 80” po zaokrągleniu do pełnych złotych.
    p81 = p74.quantize(_ZLOTY, rounding=ROUND_HALF_UP)
    if p81 != dane.podatek_nalezny_roczny:
        raise AssertionError(f"poz. 81 {p81} ≠ podatek należny {dane.podatek_nalezny_roczny}")
    # Poz. 82: „Należy wpisać sumę kwot z poz. 32 i 37” (37 — działy
    # specjalne, zero).
    p32 = _calkowita(
        dane.zaliczki_nalezne_rocznie, "Suma zaliczek należnych", nalezna=True
    )
    p82 = p32
    # Poz. 137: „Należy wpisać sumę kwot z poz. 129 i 136” (129 — art. 30g,
    # zero). Poz. 145: „Od sumy kwot z poz. 81, 138, 139, 142, 143 i 144
    # należy odjąć kwotę z poz. 137. Jeżeli wynik jest liczbą ujemną,
    # należy wpisać 0”; poz. 146 odwrotnie.
    p136 = _calkowita(suma_zaplaconych, "Suma zaliczek zapłaconych")
    p137 = p136
    if p81 - p137 != dane.kwota_do_doplaty:
        raise AssertionError(f"poz. 81 − 137 ≠ kwota do dopłaty {dane.kwota_do_doplaty}")

    zeznanie: list[Pozycja] = [
        Pozycja("P_28", "Pozarolnicza działalność gospodarcza — przychód", przychod),
        Pozycja("P_29", "Pozarolnicza działalność gospodarcza — koszty uzyskania przychodów", koszty),
        Pozycja("P_30", "Pozarolnicza działalność gospodarcza — dochód", dochod_dodatni),
    ]
    if strata_roku > _ZERO:
        zeznanie.append(Pozycja("P_31", "Pozarolnicza działalność gospodarcza — strata", strata_roku))
    zeznanie.append(Pozycja("P_32", "Pozarolnicza działalność gospodarcza — należna zaliczka", p32))
    tekstowe: list[PozycjaTekstowa] = []
    # Informacja o sposobie zaliczek w zeznaniu (art. 44 ust. 3i dla kwartalnego, ust. 6d dla
    # uproszczonego). Wybór stoi przed P_28, bo tak nakazuje kolejność schematu.
    if sposob_zaliczek == zaliczki_sposob.SPOSOB_KWARTALNE:
        tekstowe.append(PozycjaTekstowa("P_17", "1", przed="P_28"))
    elif sposob_zaliczek == zaliczki_sposob.SPOSOB_UPROSZCZONE:
        tekstowe.append(PozycjaTekstowa("P_18", "1", przed="P_28"))
    elif sposob_zaliczek != zaliczki_sposob.SPOSOB_MIESIECZNE:
        raise ValueError(f"Nieznany sposób zaliczek {sposob_zaliczek!r}")
    if strata != _ZERO:
        tekstowe.append(PozycjaTekstowa("P_38", "pozarolnicza działalność gospodarcza", "P_39"))
        zeznanie.append(Pozycja("P_39", "Straty z lat ubiegłych", strata))
    if p40 > _ZERO:
        zeznanie.append(
            Pozycja("P_40", "Składki na ubezpieczenia społeczne (art. 26 ust. 1 pkt 2 lit. a)", p40)
        )
    if p41 > _ZERO:
        zeznanie.append(
            Pozycja("P_41", "Składki na ubezpieczenie zdrowotne (art. 30c ust. 2 pkt 2)", p41)
        )
    zeznanie += [
        Pozycja("P_50", "Dochód po odliczeniach", p50),
        Pozycja("P_67", "Podstawa obliczenia podatku", p50),
        Pozycja("P_70", "Podstawa obliczenia podatku po zwiększeniach i zmniejszeniach", p50),
        Pozycja("P_72", "Podstawa obliczenia podatku po odliczeniu", p50),
        Pozycja("P_73", "Podstawa obliczenia podatku (po zaokrągleniu)", p73),
        Pozycja("P_74", "Obliczony podatek (art. 30c ust. 1, 19 %)", p74),
        Pozycja("P_78", "Podatek", p74),
        Pozycja("P_80", "Podatek po odliczeniach", p74),
        Pozycja("P_81", "Podatek należny (po zaokrągleniu)", p81),
        Pozycja("P_82", "Suma należnych zaliczek za rok podatkowy", p82),
    ]
    if p81 >= p82:
        zeznanie.append(Pozycja("P_83", "Różnica: podatek należny − suma zaliczek", p81 - p82))
    else:
        zeznanie.append(Pozycja("P_84", "Różnica: suma zaliczek − podatek należny", p82 - p81))
    for z in zaliczki:
        poz_nal, poz_zap = _POZ_ZALICZEK[z.miesiac]
        opis_nal = f"Należna zaliczka za miesiąc {z.miesiac}"
        opis_zap = f"Zapłacona zaliczka za miesiąc {z.miesiac}"
        zeznanie.append(Pozycja(poz_nal, opis_nal, _calkowita(z.nalezna, opis_nal, nalezna=True)))
        zeznanie.append(Pozycja(poz_zap, opis_zap, _calkowita(z.zaplacona, opis_zap)))
    zeznanie += [
        Pozycja("P_115", "Razem należna zaliczka", p32),
        Pozycja("P_136", "Razem zapłacona zaliczka", p136),
        Pozycja("P_137", "Suma wpłat dokonanych przez podatnika", p137),
    ]
    if p81 >= p137:
        zeznanie.append(Pozycja("P_145", "PODATEK DO ZAPŁATY", p81 - p137))
    else:
        zeznanie.append(Pozycja("P_146", "NADPŁATA", p137 - p81))

    # PIT/B: poz. 22 „Suma kwot z poz. 7 i 15”, poz. 23 „Suma kwot z poz. 8 i
    # 17” (15, 17 — spółki, brak); objaśnienie 3): „W poz. 30 i 31 należy
    # wpisać odpowiednio kwoty z poz. 22 i 23, natomiast w poz. 32 i 33
    # odpowiednio kwoty z poz. 29 i 27” (IP Box pominięty: 29 = 24, 27 = 0).
    # PIT/B: dochód i strata to wybór z jednej pozycji (XSD: P_9 albo P_10, P_24 albo
    # P_25, P_32 albo P_33). Przy stracie wpisuje się pozycje straty, z kwotą straty.
    if dochod < _ZERO:
        poz_dochod, poz_lacznie, poz_po_doliczeniu = "P_10", "P_25", "P_33"
        opis_wyniku = "strata"
        wynik_pitb = strata_roku
    else:
        poz_dochod, poz_lacznie, poz_po_doliczeniu = "P_9", "P_24", "P_32"
        opis_wyniku = "dochód"
        wynik_pitb = dochod
    pitb = (
        Pozycja("P_7", "Działalność gospodarcza — przychód", przychod),
        Pozycja("P_8", "Działalność gospodarcza — koszty uzyskania przychodów", koszty),
        Pozycja(poz_dochod, f"Działalność gospodarcza — {opis_wyniku}", wynik_pitb),
        Pozycja("P_22", "Łącznie — przychody", przychod),
        Pozycja("P_23", "Łącznie — koszty uzyskania przychodów", koszty),
        Pozycja(poz_lacznie, f"Łącznie — {opis_wyniku}", wynik_pitb),
        Pozycja("P_30", "Łącznie po doliczeniu — przychody", przychod),
        Pozycja("P_31", "Łącznie po doliczeniu — koszty uzyskania przychodów", koszty),
        Pozycja(poz_po_doliczeniu, f"Łącznie po doliczeniu — {opis_wyniku}", wynik_pitb),
    )
    return PozycjeZeznania(zeznanie=tuple(zeznanie), pitb=pitb, tekstowe=tuple(tekstowe))


#: Pozycje typu `TKwotaCNieujemna` (pełne złote) w schemacie; reszta
#: używanych pozycji to `TKwota2Nieujemna` (złote i grosze).
_PELNE_ZLOTE = frozenset(
    {"P_32", "P_73", "P_81", "P_82", "P_83", "P_84", "P_115", "P_136", "P_137"}
    | {p for para in _POZ_ZALICZEK.values() for p in para}
)


def _tekst(poz: str, kwota: Decimal, *, pelne_zlote: frozenset[str] = _PELNE_ZLOTE) -> str:
    """TKwotaC (pełne złote) albo TKwota2 (grosze) — wg typu pozycji.
    PIT/B ma wyłącznie pozycje w groszach (`pelne_zlote=frozenset`)."""
    if poz in pelne_zlote:
        if kwota != kwota.quantize(_ZLOTY):
            raise AssertionError(f"{poz} = {kwota}: pozycja w pełnych złotych ma grosze")
        return str(kwota.quantize(_ZLOTY))
    if kwota != kwota.quantize(_GROSZ):
        raise AssertionError(f"{poz} = {kwota}: więcej niż dwa miejsca po przecinku")
    return f"{kwota.quantize(_GROSZ):.2f}"


def buduj_xml(
    poz: PozycjeZeznania,
    podatnik: DanePodatnika,
    wzor: WzorPit36L,
    *,
    katalog_xsd: Path,
    cel_zlozenia: int = 1,
    uzasadnienie: str | None = None,
) -> bytes:
    """XML zeznania, zwalidowany XSD wzoru PRZED zwróceniem (AGENTS.md, reguła
    twarda 8). `cel_zlozenia` 1 to złożenie, 2 to korekta złożonego zeznania
    (P_6 w schemacie). `uzasadnienie` (tylko przy korekcie) idzie do pliku w załączniku
    `Zalacznik_ORD-ZU` (P_13), bo urząd ma je dostać w pliku, a nie tylko w bazie. Próg i jego
    sprawdzenie są w `podatki.korekta` przed wywołaniem, nie tutaj. Bez uzasadnienia załącznika nie ma.
    Deterministyczny: brak daty wytworzenia w schemacie, kolejność
    elementów stała — dwa wywołania z tymi samymi danymi dają te same
    bajty."""
    if cel_zlozenia not in (1, 2):
        raise ValueError(f"CelZlozenia {cel_zlozenia} nie jest obsługiwany przez zeznanie PIT-36L")
    if uzasadnienie is not None and cel_zlozenia != 2:
        raise ValueError("Uzasadnienie przyczyn korekty dotyczy tylko CelZlozenia 2")
    if uzasadnienie is not None and len(uzasadnienie) > MAKS_ZNAKOW_UZASADNIENIA:
        raise PodatkiError(
            f"Uzasadnienie korekty ma {len(uzasadnienie)} znaków, a załącznik ORD-ZU przyjmuje "
            f"{MAKS_ZNAKOW_UZASADNIENIA}. Skróć je, plik nie powstał.",
            kod="podatki.uzasadnienie_za_dlugie",
        )
    ns = wzor.przestrzen_nazw
    nsb = wzor.pitb_przestrzen_nazw
    nsmap: dict[str | None, str] = {None: ns, "zb": nsb}

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, *, przestrzen: str = ns, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{przestrzen}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    root = etree.Element(f"{{{ns}}}Deklaracja", nsmap=nsmap)
    naglowek = el(root, "Naglowek")
    el(
        naglowek,
        "KodFormularza",
        "PIT-36L",
        kodSystemowy="PIT36L (21)",
        kodPodatku="PPL",
        rodzajZobowiazania="Z",
        wersjaSchemy=wzor.wersja_schemy,
    )
    el(naglowek, "WariantFormularza", "21")
    el(naglowek, "CelZlozenia", str(cel_zlozenia), poz="P_6")
    el(naglowek, "Rok", str(wzor.rok))
    el(naglowek, "KodUrzedu", podatnik.kod_urzedu)

    podmiot = el(root, "Podmiot1", rola="Podatnik")
    osoba = el(podmiot, "OsobaFizyczna")
    el(osoba, "NIP", podatnik.nip)
    el(osoba, "ImiePierwsze", podatnik.imie)
    el(osoba, "Nazwisko", podatnik.nazwisko)
    el(osoba, "DataUrodzenia", podatnik.data_urodzenia.isoformat(), poz="P_10")

    szczegoly = el(root, "PozycjeSzczegolowe")
    for p in poz.zeznanie:
        for t in poz.tekstowe:
            if t.przed == p.poz:
                el(szczegoly, t.poz, t.tekst)
        el(szczegoly, p.poz, _tekst(p.poz, p.kwota))
    # Poz. 178: „W poz. 178–189 należy podać liczbę załączników” — jeden PIT/B.
    el(szczegoly, "P_178", "1")

    zalaczniki = el(root, "Zalaczniki")
    pitb = el(zalaczniki, "Zalacznik_PIT_B", przestrzen=nsb)
    naglowek_b = el(pitb, "Naglowek", przestrzen=nsb)
    el(
        naglowek_b,
        "KodFormularza",
        "PIT/B",
        przestrzen=nsb,
        kodSystemowy=wzor.pitb_kod_systemowy,
        wersjaSchemy=wzor.pitb_wersja_schemy,
    )
    el(naglowek_b, "WariantFormularza", wzor.pitb_wariant, przestrzen=nsb)
    szczegoly_b = el(pitb, "PozycjeSzczegolowe", przestrzen=nsb)
    for p in poz.pitb:
        el(szczegoly_b, p.poz, _tekst(p.poz, p.kwota, pelne_zlote=frozenset()), przestrzen=nsb)
    if uzasadnienie is not None:
        nsz = wzor.ordzu_przestrzen_nazw
        zalacznik_z = etree.SubElement(zalaczniki, f"{{{nsz}}}Zalacznik_ORD-ZU", nsmap={"zzu": nsz})
        naglowek_z = el(zalacznik_z, "Naglowek", przestrzen=nsz)
        el(
            naglowek_z,
            "KodFormularza",
            "ORD-ZU",
            przestrzen=nsz,
            kodSystemowy="ORD-ZU (3)",
            wersjaSchemy=wzor.ordzu_wersja_schemy,
        )
        el(naglowek_z, "WariantFormularza", "3", przestrzen=nsz)
        szczegoly_z = el(zalacznik_z, "PozycjeSzczegolowe", przestrzen=nsz)
        el(szczegoly_z, "P_13", uzasadnienie, przestrzen=nsz)

    # Pouczenia: schemat dopuszcza wyłącznie wartość 1 („potwierdzenie
    # zapoznania się z treścią i akceptację poniższych pouczeń”) — bez tego
    # elementu plik nie jest zeznaniem. Akceptuje je osoba, która plik
    # składa; wydruk kontrolny CLI mówi to wprost.
    el(root, "Pouczenia", "1")

    xml = etree.tostring(root, encoding="UTF-8")
    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + xml
    wynik = WalidatorXSD(katalog_xsd / wzor.plik_xsd).waliduj(tresc)
    if not wynik.ok:
        raise PodatkiError(
            f"XML zeznania PIT-36L za {wzor.rok} nie przechodzi schematu "
            f"{wzor.plik_xsd} — plik nie powstał:\n  " + "\n  ".join(wynik.bledy[:10]), kod="podatki.zeznanie_niezgodne_z_schematem"
        )
    return tresc
