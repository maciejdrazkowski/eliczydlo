"""Generator XML zeznania PIT-36(32) wzór 3-1E: skala podatkowa z załącznikami PIT/B i PIT/O.

Kwoty pochodzą z `podatki.pit36_roczny.wylicz` (dochód i zaliczki podatnika), z danych
małżonka wpisanych w programie (wspólne rozliczenie, art. 6 ust. 2 ustawy o PIT) i z
ulg wpisanych przez człowieka (`podatki.pit36_ulgi`). Podatek liczy
`obliczenia.zaliczka_narastajaco_calkowita_skala` — ta sama funkcja i te same progi co
roczna skala w `pit36_roczny`.

Kolejność liczenia (art. 26 ust. 1 i art. 27f ustawy o PIT):
1. dochód przed składkami (P_89, PIT/B P_137) minus składki społeczne (P_208, P_210),
2. odliczenia od dochodu z PIT/O część B (P_212): darowizny, IKZE, ulga internetowa,
3. podstawa po odliczeniach (P_290, P_292); przy wspólnym rozliczeniu połowa podstawy
   dzieli się i mnoży przez dwa (P_295, P_296; zaokrąglenie do pełnych złotych, poz. 295),
4. ulga na dzieci (PIT/O część C, P_50 i P_51): najpierw ogranicza podatek (P_302, P_303),
   nadwyżka wraca jako dodatkowy zwrot (P_418) do limitu składek (art. 27f ust. 8–10).

Wspólne rozliczenie (poz. 6 = 2): podstawa obu małżonków (poz. 292 = suma poz. 290 i 291)
dzieli się na połowę, zaokrąglaną do pełnych złotych (poz. 295); podatek od tej połowy
mnoży się przez dwa (poz. 296), zgodnie z objaśnieniem wzoru.

Pozycje, których program nie obsługuje, zeznania nie tworzą (odmowa z kodem
`podatki.zeznanie_nieobslugiwane`), zamiast wpisywać zero:
* korekta remanentowa różna od zera,
* strata w roku albo odliczona strata z lat ubiegłych (poz. 206),
* składnik z PIT-11 podatnika (PIT/B wymaga przychodu i kosztów z PIT-11, a program
  ma tylko kwotę po składkach),
* zbycie składnika majątku w roku (PIT/B poz. 36–37 wymagają rozdzielenia),
* strata małżonka (poz. 142),
* ulga na dziecko przypisana małżonkowi, gdy w zeznaniu nie ma małżonka,
* ulga na dzieci bez wpisanego stanu cywilnego (jeden z `STANY_CYWILNE`): próg zależy od stanu,
  więc program nie zgaduje; wspólne rozliczenie bez sposobu zaliczek małżonka (P_53, P_55) też odmawia.

Załącznik PIT/D (ulga odsetkowa, wydatki mieszkaniowe) jest opcjonalny i program takiej ulgi nie
obsługuje, więc go nie dołącza. Liczba załączników (P_516) to jeden PIT/B.
Sposób zaliczek podatnika: kwartalny P_52, uproszczony P_54 (art. 44 ust. 3g i 6b); małżonka P_53 i P_55.

Pozycje wzoru, których program jeszcze nie wypełnia: doliczenia i podatek zagraniczny
(poz. 297–300), ulga na dzieci dla pełnoletnich (art. 27f ust. 6), darowizny małżonka
(PIT/O poz. 12, 14, 16, 18, 20, 22), ulgi z PIT/O części B poza wymienionymi w
`podatki.pit36_ulgi` (rehabilitacyjna, termomodernizacyjna, związki zawodowe, zabytki
i pozostałe), ulga dla rodzin 4+ i pozostałe części zeznania.
"""

from __future__ import annotations

import functools
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki import obliczenia, pit36_roczny, pit36_ulgi, rejestr_regul, zaliczki_sposob
from eliczydlo.podatki.pit36l_xml import ZaliczkaMiesiaca, sposob_zaliczek_roku

NAMESPACE_PIT36 = "http://crd.gov.pl/wzor/2026/10/13/14405/"
NAMESPACE_PIT_B = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITB36/"
NAMESPACE_PIT_O = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/24/eD/PITO3X/"
#: Typy danych wspólne (NIP, imię, data), `xsd:import` schematów wzoru.
NAMESPACE_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"
PLIK_XSD = "PIT-36(32)_v3-1E_schemat.xsd"
ROK_WZORU = 2026

_GROSZ = Decimal("0.01")
_ZLOTY = Decimal("1")
_ZERO = Decimal("0")

#: Stan cywilny do progu ulgi na dzieci (art. 27f ust. 2 pkt 1). `malzenstwo_caly_rok`: próg 112 000 zł
#: łącznie z dochodem małżonka (lit. a). `slub_w_trakcie_roku`: małżeństwo zawarte w trakcie roku, więc lit. a
#: nie zachodzi, a lit. b („w tym również przez część roku”) daje próg 56 000 zł liczony od dochodu podatnika. Wspólne
#: rozliczenie tego roku dalej wymaga małżonka (art. 6 ust. 2 pkt 2), ale dochodu małżonka do progu nie ma. `inny`: próg
#: 56 000 zł, a samotne wychowywanie (art. 6 ust. 4c) to flaga dziecka w `podatki.pit36_ulgi`. Program pyta o stan,
#: gdy zeznanie ma ulgę na dzieci, i nie zgaduje.
STAN_MALZENSTWO = "malzenstwo_caly_rok"
STAN_SLUB_W_TRAKCIE_ROKU = "slub_w_trakcie_roku"
STAN_INNY = "inny"
STANY_CYWILNE: tuple[str, ...] = (STAN_MALZENSTWO, STAN_SLUB_W_TRAKCIE_ROKU, STAN_INNY)

#: Miesiąc -> (należna zaliczka, zapłacona zaliczka) w pozycjach podatnika.
#: Kolumny art. 30g (np. P_316) zostają puste, bo program ich nie prowadzi.
_POZ_ZALICZEK: dict[int, tuple[str, str]] = {
    1: ("P_310", "P_328"),
    2: ("P_311", "P_329"),
    3: ("P_312", "P_330"),
    4: ("P_313", "P_331"),
    5: ("P_314", "P_332"),
    6: ("P_315", "P_333"),
    7: ("P_334", "P_355"),
    8: ("P_335", "P_356"),
    9: ("P_336", "P_357"),
    10: ("P_337", "P_358"),
    11: ("P_338", "P_359"),
    12: ("P_339", "P_360"),
}

#: Pozycje darowizn PIT/O części B dla podatnika w kolejności wzoru (art. 26 ust. 1 pkt 9).
_POZ_DAROWIZN: tuple[str, ...] = tuple(sorted(set(pit36_ulgi.RODZAJE_DAROWIZNY.values()), key=lambda p: int(p[2:])))

#: Pozycje-wybory schematu (jedna wartość „1”, a P_516 dwa kwadraty): sposób zaliczek podatnika
#: (P_52 kwartalny, P_54 uproszczony), małżonka (P_53, P_55), liczba załączników PIT/B (P_516, jeden).
_POZ_WYBOROW: tuple[str, ...] = ("P_516", "P_52", "P_53", "P_54", "P_55", "P_525")


@dataclass(frozen=True)
class AdresPolski:
    wojewodztwo: str
    powiat: str
    gmina: str
    miejscowosc: str
    kod_pocztowy: str
    nr_domu: str
    ulica: str | None = None
    nr_lokalu: str | None = None


@dataclass(frozen=True)
class DanePodatnikaP36:
    nip: str
    imie: str
    nazwisko: str
    data_urodzenia: date
    adres: AdresPolski
    kod_urzedu: str


@dataclass(frozen=True)
class DaneMalzonkaP36:
    """Małżonek we wspólnym rozliczeniu: dane identyfikacyjne i dochód ze
    stosunku pracy (PIT-11) oraz składki na ubezpieczenia społeczne, które
    pomniejszają dochód przed podstawą (poz. 209 i 211). Adres małżonka jest taki sam jak
    podatnika (poz. 6 = 2), więc w zeznaniu go nie ma."""

    #: NIP albo PESEL, zależnie od `rodzaj_identyfikatora`. XSD bierze jeden z dwóch elementów.
    identyfikator: str
    rodzaj_identyfikatora: str
    imie: str
    nazwisko: str
    data_urodzenia: date
    przychod: Decimal
    koszty: Decimal
    zaliczka_pobrana: Decimal
    #: `None` = składek nie wpisano; program ich nie zgaduje, więc zeznanie odmawia.
    skladki_spoleczne: Decimal | None
    #: Sposób wpłacania zaliczek małżonka (`miesieczne`, `kwartalne`, `uproszczone`). Wybór
    #: idzie do pozycji P_53 albo P_55; `None` = nie wpisano, a wspólne rozliczenie wtedy odmawia.
    sposob_zaliczek: str | None = None


@dataclass(frozen=True)
class DochodMalzonkaOsobnoP36:
    """Małżonek rozliczający się osobno: program nie wpisuje go do zeznania, ale jego dochód
    i składki wchodzą do progu ulgi na dzieci (art. 27f ust. 2 pkt 1 lit. a, ust. 2a)."""

    #: Dochód przed składkami społecznymi (przychód minus koszty) za rok.
    dochod: Decimal
    #: Składki społeczne zapłacone przez małżonka w roku (odejmowane od dochodu, ust. 2a).
    skladki_spoleczne: Decimal


def _element_identyfikatora(malzonek: DaneMalzonkaP36) -> str:
    """Nazwa elementu XML dla identyfikatora małżonka: `TIdentyfikatorOsobyFizycznej1`
    to wybór NIP albo PESEL, więc element musi odpowiadać wartości."""
    return "PESEL" if malzonek.rodzaj_identyfikatora == "pesel" else "NIP"


@dataclass(frozen=True)
class ZalacznikPitO:
    """Dane załącznika PIT/O części B i C za rok, policzone przez `wylicz`."""

    #: Pozycje podatnika z PIT/O bez darowizn, ulgi na dzieci i pozycji listy dzieci.
    poz: dict[str, Decimal]
    #: Darowizny podatnika: (pozycja PIT/O, rodzaj, nazwa, identyfikator, kraj, kwota).
    darowizny: tuple[pit36_ulgi.Darowizna, ...]
    #: Dzieci z ulgą (już po sprawdzeniu progów i miesięcy), w kolejności od najstarszego.
    dzieci: tuple[pit36_ulgi.DzieckoObliczone, ...]
    #: Odliczenie z ulgi na dzieci po ograniczeniu podatkiem, podatnik i małżonek.
    ulga_dzieci_podatnik: Decimal
    ulga_dzieci_malzonek: Decimal


@dataclass(frozen=True)
class Obliczenie:
    """Wartości pozycji zeznania PIT-36(32), PIT/B i PIT/O, bez zapisu do XML."""

    sposob_rozliczenia: int
    poz: dict[str, Decimal]
    podatek_do_zaplaty: Decimal
    nadplata: Decimal
    dodatkowy_zwrot: Decimal
    pit_o: ZalacznikPitO | None = field(default=None)


def _whole(kwota: Decimal) -> Decimal:
    return kwota.quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def podatek_skali(podstawa_pelna: Decimal, rok: int) -> Decimal:
    """Podatek od podstawy z groszami wg skali 12 % / 32 % (art. 27 ust. 1 ustawy o PIT):
    progi i kwota zmniejszająca z rejestru reguł na 1 grudnia roku, ten sam dzień co w
    `pit36_roczny`. Bez zaokrąglenia do złotego: P_296 ma grosze, a P_306 zaokrągla się dopiero
    po odjęciu ulg."""
    dzien = date(rok, 12, 1)
    return obliczenia.podatek_skali_z_groszami(
        podstawa_pelna,
        stawka_i=rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_STAWKA_I, dzien),
        stawka_ii=rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_STAWKA_II, dzien),
        prog=rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_PROG, dzien),
        kwota_zmniejszajaca_roczna=rejestr_regul.wartosc(
            rejestr_regul.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, dzien
        ),
    )


def _odmowa(komunikat: str) -> PodatkiError:
    return PodatkiError(komunikat, kod="podatki.zeznanie_nieobslugiwane")


def _wybory_zaliczek(sposob: str, malzonek: DaneMalzonkaP36 | None) -> dict[str, Decimal]:
    """Wybory sposobu zaliczek (art. 44 ust. 3i i 6d): podatnik P_52 (kwartalny) albo P_54
    (uproszczony), małżonek P_53 albo P_55. Miesięczne nie mają pozycji. Sposobu małżonka program nie
    zna poza wpisem, więc przy wspólnym rozliczeniu jego brak to odmowa, a nie domyślny miesięczny."""
    wybory: dict[str, Decimal] = {}
    if sposob == zaliczki_sposob.SPOSOB_KWARTALNE:
        wybory["P_52"] = _ZLOTY
    elif sposob == zaliczki_sposob.SPOSOB_UPROSZCZONE:
        wybory["P_54"] = _ZLOTY
    elif sposob != zaliczki_sposob.SPOSOB_MIESIECZNE:
        raise AssertionError(f"nieznany sposob zaliczek {sposob!r}")
    if malzonek is not None:
        sposob_m = malzonek.sposob_zaliczek
        if sposob_m is None:
            raise _odmowa(
                "Brak sposobu wpłacania zaliczek małżonka. Przy wspólnym rozliczeniu pozycja P_53 albo P_55 "
                "wymaga tej informacji; wpisz `podatki pit36-dane ustaw --malzonek-sposob-zaliczek`."
            )
        if sposob_m == zaliczki_sposob.SPOSOB_KWARTALNE:
            wybory["P_53"] = _ZLOTY
        elif sposob_m == zaliczki_sposob.SPOSOB_UPROSZCZONE:
            wybory["P_55"] = _ZLOTY
        elif sposob_m != zaliczki_sposob.SPOSOB_MIESIECZNE:
            raise _odmowa(f"Nieznany sposob zaliczek małżonka {sposob_m!r}.")
    return wybory


def _darowizny_pozycje(ulgi: pit36_ulgi.UlgiZeznania) -> dict[str, Decimal]:
    suma: dict[str, Decimal] = {}
    for d in ulgi.darowizny:
        poz = pit36_ulgi.RODZAJE_DAROWIZNY[d.rodzaj]
        suma[poz] = suma.get(poz, _ZERO) + d.kwota
    return suma


def _wpisy_podatnika_do_pit_o(dzieci: pit36_ulgi.UlgaNaDzieci) -> pit36_ulgi.UlgaNaDzieci:
    """Wpisy dzieci do PIT/O podatnika, gdy małżonka nie ma we wspólnym zeznaniu. PESEL bierze się z całego podziału
    dziecka: wpis małżonka z PESEL-em zostaje w wierszu P_E podatnika, bo to to samo dziecko."""
    pesele = {o.kolejnosc: o.dziecko.pesel for o in dzieci.dzieci if o.dziecko.pesel is not None}
    return replace(
        dzieci,
        dzieci=tuple(
            replace(o, dziecko=replace(o.dziecko, pesel=pesele.get(o.kolejnosc)))
            for o in dzieci.dzieci
            if o.dziecko.odlicza == pit36_ulgi.ODLICZA_PODATNIK
        ),
        przysluguje_malzonek=_ZERO,
    )


def wylicz(
    conn: sqlite3.Connection,
    rok: int,
    zaliczki: Sequence[ZaliczkaMiesiaca],
    *,
    malzonek: DaneMalzonkaP36 | None,
    ulgi: pit36_ulgi.UlgiZeznania,
    od_dzialalnosci: date | None = None,
    data_zakonczenia: date | None = None,
    stan_cywilny: str | None = None,
    malzonek_osobno: DochodMalzonkaOsobnoP36 | None = None,
) -> Obliczenie:
    """Liczy wszystkie pozycje zeznania za `rok` dla podatnika i (opcjonalnie)
    małżonka we wspólnym rozliczeniu, z ulgami `ulgi`. Odmawia tam, gdzie program
    nie ma danych do wiarygodnego wypełnienia pozycji (patrz docstring modułu).

    `stan_cywilny` (jeden z `STANY_CYWILNE`) i `malzonek_osobno` (dochód i składki małżonka
    rozliczającego się osobno) wchodzą do progu ulgi na dzieci. Dochód małżonka wchodzi do progu tylko przy
    `STAN_MALZENSTWO`. Przy dzieciach stan jest wymagany."""
    dane = pit36_roczny.wylicz(conn, rok, od_dzialalnosci=od_dzialalnosci, data_zakonczenia=data_zakonczenia)
    if dane.korekta_remanentowa != _ZERO:
        raise _odmowa(
            f"Rok {rok} ma korektę remanentową {dane.korekta_remanentowa:+} zł. Program nie "
            "rozstrzyga, w której pozycji wykazać różnicę remanentów; "
            "złóż zeznanie ręcznie: wydruk `podatki pit36 --rok` nie uwzględnia ulg ani małżonka."
        )
    if dane.dochod_roczny < _ZERO:
        raise _odmowa(
            f"Rok {rok} kończy się stratą {-dane.dochod_roczny} zł. Strata i jej rozliczanie "
            "w kolejnych latach nie mają pozycji w generatorze, złóż zeznanie ręcznie."
        )
    if dane.strata_odliczona != _ZERO:
        raise _odmowa(
            f"Rok {rok} odlicza stratę z lat ubiegłych {dane.strata_odliczona} zł (art. 9 ust. 3 "
            "ustawy o PIT). Generator tej pozycji (poz. 206) jeszcze nie obsługuje."
        )
    if dane.podstawa_z_pracy != _ZERO or dane.zaliczki_z_pracy != _ZERO:
        raise _odmowa(
            f"Rok {rok} ma dochód ze stosunku pracy z PIT-11 ({dane.podstawa_z_pracy} zł po składkach). "
            "PIT-36 wymaga przychodu i kosztów z PIT-11, a program ma tylko kwotę po składkach. "
            "Złóż zeznanie ręcznie: wydruk `podatki pit36 --rok` nie uwzględnia ulg ani małżonka."
        )
    if malzonek is not None and malzonek.koszty > malzonek.przychod:
        raise _odmowa(
            "Koszty małżonka są większe od przychodu, a generator nie obsługuje straty małżonka "
            "(poz. 142). Złóż zeznanie ręcznie: wydruk `podatki pit36 --rok` nie uwzględnia ulg ani małżonka."
        )
    # Przy rozliczeniu osobnym ulga przypisana małżonkowi zostaje w jego zeznaniu: wpis liczy się do liczby dzieci
    # i progu, ale nie do ulgi tego zeznania (patrz `ulga_m` niżej).
    if malzonek is None and malzonek_osobno is None and any(
        d.odlicza == pit36_ulgi.ODLICZA_MALZONEK for d in ulgi.dzieci
    ):
        raise _odmowa(
            "Ulga na dziecko jest przypisana małżonkowi, a w zeznaniu nie ma ani małżonka do wspólnego "
            "rozliczenia, ani jego dochodu przy rozliczeniu osobnym. Wpisz małżonka (`podatki pit36-dane ustaw`) "
            f"albo usuń wpis dziecka (`podatki pit36-ulgi usun --rok {rok} --rodzaj dziecko --id N`, N z `pokaz`)."
        )
    if stan_cywilny is not None and stan_cywilny not in STANY_CYWILNE:
        raise _odmowa(f"Nieznany stan cywilny {stan_cywilny!r}.")
    if ulgi.dzieci and stan_cywilny is None:
        raise _odmowa(
            f"Rok {rok} ma ulgę na dzieci, a program nie zna stanu cywilnego podatnika. Próg dochodu "
            "zależy od małżeństwa przez cały rok (art. 27f ust. 2 pkt 1). Wpisz stan "
            "(`podatki pit36-dane ustaw --stan-cywilny malzenstwo_caly_rok`, `slub_w_trakcie_roku` albo `inny`); "
            "program nie zgaduje."
        )
    if malzonek is not None and malzonek_osobno is not None:
        raise _odmowa(
            "Wpisano małżonka do wspólnego rozliczenia i dochód małżonka rozliczającego się osobno. "
            "Zostaw jedno z tych wpisów: dochód osobno usuwa `podatki pit36-dane ustaw --usun-malzonka-osobno`."
        )
    if malzonek_osobno is not None and stan_cywilny not in (STAN_MALZENSTWO, STAN_SLUB_W_TRAKCIE_ROKU):
        raise _odmowa(
            "Dochód małżonka rozliczającego się osobno wymaga stanu `malzenstwo_caly_rok` albo "
            "`slub_w_trakcie_roku` (`podatki pit36-dane ustaw --stan-cywilny ...`)."
        )
    if stan_cywilny == STAN_INNY and malzonek is not None:
        raise _odmowa("Stan cywilny `inny` przeczy wpisanemu małżonkowi. Popraw jeden z wpisów.")
    if stan_cywilny == STAN_MALZENSTWO and malzonek is None and malzonek_osobno is None and ulgi.dzieci:
        raise _odmowa(
            "Podatnik pozostaje w związku małżeńskim przez cały rok, a program nie zna dochodu małżonka. "
            "Próg ulgi (112 000 zł łącznie) wymaga go w każdym rozliczeniu: wpisz małżonka do wspólnego "
            "rozliczenia albo jego dochód i składki przy rozliczeniu osobnym "
            "(`podatki pit36-dane ustaw --malzonek-osobno-dochod … --malzonek-osobno-skladki-spoleczne …`)."
        )

    przychod = dane.przychod_roczny
    koszty = dane.koszty_roczne
    dochod_przed_skladkami = dane.dochod_roczny
    skladki = dane.odliczenie_skladek_spolecznych
    dochod_po_skladkach = dane.dochod_dzialalnosci
    zaliczki_nalezne_podatnika = _whole_zaliczka(dane.zaliczki_nalezne_rocznie)
    for z in zaliczki:
        _whole_zaliczka(z.nalezna)
        _whole_zaliczka(z.zaplacona)
    if sum((z.nalezna for z in zaliczki), _ZERO) != dane.zaliczki_nalezne_rocznie:
        raise AssertionError("suma miesięcznych zaliczek należnych ≠ zaliczki za rok")

    # Odliczenia od dochodu z PIT/O części B (art. 26 ust. 1 pkt 2b, 6a i 9). Ich suma
    # nie może przekroczyć dochodu po składkach, więc program odmawia, zamiast ją obcinać.
    darowizny = _darowizny_pozycje(ulgi)
    darowizny_razem = pit36_ulgi.darowizny_do_odliczenia(ulgi, rok, dochod_przed_skladkami)
    ikze = pit36_ulgi.ikze_do_odliczenia(ulgi, rok)
    internet = pit36_ulgi.ulga_internetowa(ulgi, rok)
    odliczenia_od_dochodu = darowizny_razem + ikze + internet
    if odliczenia_od_dochodu > dochod_po_skladkach:
        raise _odmowa(
            f"Odliczenia od dochodu z załącznika PIT/O ({odliczenia_od_dochodu} zł) są większe "
            f"od dochodu po składkach ({dochod_po_skladkach} zł). Program nie wpisuje ujemnej "
            "podstawy, złóż zeznanie ręcznie: wydruk `podatki pit36 --rok` nie uwzględnia ulg ani małżonka."
        )
    dochod_podatnika = dochod_po_skladkach - odliczenia_od_dochodu

    # Dochód małżonka do progu ulgi na dzieci: po składkach, we wspólnym i przy osobnym rozliczeniu.
    dochod_malzonka_do_progu = _ZERO
    if malzonek_osobno is not None:
        if malzonek_osobno.skladki_spoleczne > malzonek_osobno.dochod:
            raise _odmowa(
                "Składki małżonka rozliczającego się osobno są większe od jego dochodu przed składkami, "
                "a program nie obsługuje straty małżonka. Popraw je poleceniem `podatki pit36-dane ustaw "
                "--malzonek-osobno-dochod … --malzonek-osobno-skladki-spoleczne …`."
            )
        dochod_malzonka_do_progu = malzonek_osobno.dochod - malzonek_osobno.skladki_spoleczne

    if malzonek is not None:
        skladki_malzonka = malzonek.skladki_spoleczne
        if skladki_malzonka is None:
            raise _odmowa(
                f"Brak składek na ubezpieczenia społeczne małżonka za {rok}. Dochód małżonka do "
                "podstawy i ulgi liczy się po składkach (poz. 209 i 211), a program ich nie zgaduje. "
                "Wpisz je poleceniem `podatki pit36-dane ustaw` z `--malzonek-skladki-spoleczne` "
                "(razem z pozostałymi danymi małżonka)."
            )
        dochod_malzonka_przed = malzonek.przychod - malzonek.koszty
        if skladki_malzonka > dochod_malzonka_przed:
            raise _odmowa(
                "Składki małżonka są większe od jego dochodu przed składkami, a generator nie obsługuje "
                "straty małżonka (poz. 142). Złóż zeznanie ręcznie: wydruk `podatki pit36 --rok` nie uwzględnia ulg ani małżonka."
            )
        dochod_malzonka = dochod_malzonka_przed - skladki_malzonka
        dochod_malzonka_do_progu = dochod_malzonka
        zaliczka_malzonka = _whole_zaliczka(malzonek.zaliczka_pobrana)
        sposob = 2
        podstawa = dochod_podatnika + dochod_malzonka
        podstawa_pelna = obliczenia.podstawa_skali(podstawa / 2)
    else:
        dochod_malzonka = _ZERO
        dochod_malzonka_przed = _ZERO
        skladki_malzonka = _ZERO
        zaliczka_malzonka = _ZERO
        sposob = 1
        podstawa = dochod_podatnika
        podstawa_pelna = obliczenia.podstawa_skali(podstawa)

    podatek = podatek_skali(podstawa_pelna, rok) * (2 if sposob != 1 else 1)

    # Ulga na dzieci (art. 27f ust. 1 i 8–10). Najpierw ogranicza podatek; nadwyżka to
    # dodatkowy zwrot, ale nie więcej niż składki (ust. 9). Przy wspólnym rozliczeniu limit
    # liczy się z sumy składek obojga (ust. 10), a program składek zdrowotnych małżonka nie zna.
    # Dochód małżonka wchodzi do progu tylko przy `malzenstwo_caly_rok` (lit. a). Przy ślubie w trakcie roku próg
    # liczy się od dochodu podatnika (lit. b), więc małżonek wpisany do wspólnego albo osobnego rozliczenia go nie zmienia.
    dzieci = pit36_ulgi.ulga_na_dzieci(
        ulgi.dzieci,
        rok=rok,
        malzonek_wpisany=stan_cywilny == STAN_MALZENSTWO,
        dochod_podatnika=dochod_po_skladkach,
        dochod_malzonka=dochod_malzonka_do_progu,
    )
    # Ulga przypisana małżonkowi wchodzi do tego zeznania tylko przy wspólnym rozliczeniu.
    przysluguje_malzonek = dzieci.przysluguje_malzonek if malzonek is not None else _ZERO
    ulga_p = min(dzieci.przysluguje_podatnik, podatek)
    ulga_m = min(przysluguje_malzonek, podatek - ulga_p)
    nadwyzka = (dzieci.przysluguje_podatnik - ulga_p) + (przysluguje_malzonek - ulga_m)
    dodatkowy_zwrot = _ZERO
    skladki_do_zwrotu = _ZERO
    if nadwyzka > _ZERO:
        if malzonek is not None:
            raise _odmowa(
                f"Ulga na dzieci ({nadwyzka} zł) przewyższa podatek, a przy wspólnym rozliczeniu "
                "dodatkowy zwrot (art. 27f ust. 8–10) wymaga składek obojga małżonków, których "
                "program nie zna. Złóż zeznanie ręcznie: wydruk `podatki pit36 --rok` nie uwzględnia ulg ani małżonka."
            )
        skladki_do_zwrotu = skladki + dane.skladka_zdrowotna_zaplacona_w_roku
        dodatkowy_zwrot = min(nadwyzka, skladki_do_zwrotu)

    podatek_po_ulgach = podatek - ulga_p - ulga_m
    podatek_nalezny = _whole(podatek_po_ulgach)

    suma_naleznych = zaliczki_nalezne_podatnika + zaliczka_malzonka
    zaplacone_podatnika = sum((z.zaplacona for z in zaliczki), _ZERO)
    wplaty = zaplacone_podatnika + zaliczka_malzonka
    roznica = podatek_nalezny - wplaty

    poz: dict[str, Decimal] = {
        "P_6": Decimal(sposob),
        "P_516": _ZLOTY,
        **_wybory_zaliczek(sposob_zaliczek_roku(conn, rok, od_dzialalnosci), malzonek),
        "P_87": przychod,
        "P_88": koszty,
        "P_89": dochod_przed_skladkami,
        "P_91": zaliczki_nalezne_podatnika,
        "P_135": przychod,
        "P_136": koszty,
        "P_137": dochod_przed_skladkami,
        "P_138": zaliczki_nalezne_podatnika,
        "P_210": dochod_po_skladkach,
        "P_290": dochod_podatnika,
        "P_292": podstawa,
        "P_295": podstawa_pelna,
        "P_296": podatek,
        "P_301": podatek,
        "P_304": podatek_po_ulgach,
        "P_306": podatek_nalezny,
        "P_307": suma_naleznych,
        "P_340": sum((z.nalezna for z in zaliczki), _ZERO),
        "P_361": zaplacone_podatnika,
        "P_419": wplaty,
    }
    # Odliczenie nie przekracza dochodu (opis P_208 we wzorze). Pełna kwota składek zostaje tylko dla limitu
    # dodatkowego zwrotu ulgi na dzieci wyżej (art. 27f ust. 9).
    odliczone_skladki = min(skladki, max(dochod_przed_skladkami, _ZERO))
    if odliczone_skladki != _ZERO:
        poz["P_208"] = odliczone_skladki
    if odliczenia_od_dochodu != _ZERO:
        poz["P_212"] = odliczenia_od_dochodu
    if ulga_p != _ZERO:
        poz["P_302"] = ulga_p
    if ulga_m != _ZERO:
        poz["P_303"] = ulga_m
    if dodatkowy_zwrot != _ZERO:
        # P_418 to suma P_416 (ulga przysługująca minus odliczona) ograniczona do P_414 (składki
        # z art. 27f ust. 9). Bez tych pozycji zwrot wychodzi bez wykazanej podstawy, a XSD tego wymaga.
        poz["P_414"] = skladki_do_zwrotu
        poz["P_416"] = nadwyzka
        poz["P_418"] = dodatkowy_zwrot
    if malzonek is not None:
        poz |= {
            "P_139": malzonek.przychod,
            "P_140": malzonek.koszty,
            "P_141": dochod_malzonka_przed,
            "P_143": zaliczka_malzonka,
            "P_197": malzonek.przychod,
            "P_198": malzonek.koszty,
            "P_199": dochod_malzonka_przed,
            "P_200": zaliczka_malzonka,
            "P_209": skladki_malzonka,
            "P_211": dochod_malzonka,
            "P_291": dochod_malzonka,
        }
    # Wybór jednej z dwóch pozycji (wzór: P_308 albo P_309, P_433 albo P_435, P_434, P_436).
    if podatek_nalezny >= suma_naleznych:
        poz["P_308"] = podatek_nalezny - suma_naleznych
    else:
        poz["P_309"] = suma_naleznych - podatek_nalezny
    if roznica >= _ZERO:
        poz["P_433"] = roznica
    else:
        poz["P_435"] = -roznica
    # Dodatkowy zwrot z ulgi na dzieci pomniejsza dopłatę (P_434), a łączny zwrot (P_436)
    # to nadwyżka zwrotów ponad dopłatę.
    # P_434 istnieje tylko przy dopłacie (P_433); P_436 to zwrot łączny (dodatkowy zwrot
    # plus nadpłata, pomniejszone o dopłatę), więc pojawia się tylko przy zwrocie.
    if dodatkowy_zwrot != _ZERO:
        if roznica > _ZERO:
            poz["P_434"] = max(roznica - dodatkowy_zwrot, _ZERO)
        lacznie = max(dodatkowy_zwrot + max(-roznica, _ZERO) - max(roznica, _ZERO), _ZERO)
        if lacznie != _ZERO:
            poz["P_436"] = lacznie

    for z in zaliczki:
        poz_nal, poz_zap = _POZ_ZALICZEK[z.miesiac]
        poz[poz_nal] = z.nalezna
        poz[poz_zap] = z.zaplacona

    # Załącznik PIT/O składa każdy z rodziców za siebie. Bez małżonka w zeznaniu jego wpisy dzieci i jego ulga
    # nie wchodzą do PIT/O (są w jego zeznaniu). Próg i ulga podatnika liczą się z pełnego wyliczenia powyżej.
    dzieci_pit_o = dzieci if malzonek is not None else _wpisy_podatnika_do_pit_o(dzieci)
    pit_o: ZalacznikPitO | None = None
    if odliczenia_od_dochodu != _ZERO or dzieci_pit_o.dzieci:
        pit_o = _zalacznik_pit_o(
            darowizny=darowizny,
            ikze=ikze,
            internet=internet,
            odliczenia_od_dochodu=odliczenia_od_dochodu,
            dzieci=dzieci_pit_o,
            ulga_p=ulga_p,
            ulga_m=ulga_m,
            ulgi=ulgi,
            malzonek=malzonek is not None,
        )
        poz["P_525"] = _ZLOTY

    return Obliczenie(
        sposob_rozliczenia=sposob,
        poz=poz,
        podatek_do_zaplaty=max(roznica - dodatkowy_zwrot, _ZERO),
        nadplata=max(-roznica, _ZERO),
        dodatkowy_zwrot=dodatkowy_zwrot,
        pit_o=pit_o,
    )


def _zalacznik_pit_o(
    *,
    darowizny: dict[str, Decimal],
    ikze: Decimal,
    internet: Decimal,
    odliczenia_od_dochodu: Decimal,
    dzieci: pit36_ulgi.UlgaNaDzieci,
    ulga_p: Decimal,
    ulga_m: Decimal,
    ulgi: pit36_ulgi.UlgiZeznania,
    malzonek: bool,
) -> ZalacznikPitO:
    poz: dict[str, Decimal] = dict(darowizny)
    if internet != _ZERO:
        poz["P_27"] = internet
    if ikze != _ZERO:
        poz["P_31"] = ikze
    if odliczenia_od_dochodu != _ZERO:
        poz["P_42"] = odliczenia_od_dochodu
    if dzieci.dzieci:
        # Liczba dzieci, nie wpisów: dziecko rozdzielone między rodziców ma dwa wpisy, a jedno dziecko.
        poz["P_48"] = Decimal(len({o.kolejnosc for o in dzieci.dzieci}))
        if dzieci.przysluguje_podatnik != _ZERO:
            poz["P_48A"] = dzieci.przysluguje_podatnik
            poz["P_50"] = ulga_p
        if dzieci.przysluguje_malzonek != _ZERO:
            poz["P_48B"] = dzieci.przysluguje_malzonek
            poz["P_51"] = ulga_m
    poz["P_57"] = ulga_p
    if malzonek:
        poz["P_58"] = ulga_m
    return ZalacznikPitO(
        poz=poz,
        darowizny=ulgi.darowizny,
        dzieci=dzieci.dzieci,
        ulga_dzieci_podatnik=ulga_p,
        ulga_dzieci_malzonek=ulga_m,
    )


def _whole_zaliczka(kwota: Decimal) -> Decimal:
    """Zaliczka w pełnych złotych (TKwotaC). Grosze w zaliczce oznaczają błąd
    w danych, więc program nie zaokrągla jej po cichu."""
    if kwota != kwota.quantize(_ZLOTY):
        raise _odmowa(
            f"Zaliczka {kwota} zł ma grosze, a pozycja zeznania jest w pełnych złotych. "
            "Sprawdź wpis wpłaty (`podatki wplata lista`)."
        )
    return kwota.quantize(_ZLOTY)


def _tekst(kwota: Decimal, *, pelne_zlote: bool) -> str:
    if pelne_zlote:
        if kwota != kwota.quantize(_ZLOTY):
            raise AssertionError(f"{kwota}: pozycja w pełnych złotych ma grosze")
        return str(kwota.quantize(_ZLOTY))
    if kwota != kwota.quantize(_GROSZ):
        raise AssertionError(f"{kwota}: więcej niż dwa miejsca po przecinku")
    return f"{kwota.quantize(_GROSZ):.2f}"


_XSD_NS = "http://www.w3.org/2001/XMLSchema"


@functools.lru_cache(maxsize=4)
def _pozycje_wzoru(sciezka_xsd: Path) -> tuple[tuple[str, bool], ...]:
    """Pozycje `PozycjeSzczegolowe` wzoru w kolejności dokumentu, czyli w kolejności
    sekwencji, z flagą typu w pełnych złotych (`TKwotaCNieujemna`; reszta to grosze,
    `TKwota2Nieujemna`). Źródło prawdy to XSD, nie lista w kodzie."""
    drzewo = etree.parse(str(sciezka_xsd))
    (szczegoly,) = drzewo.xpath(
        "//xsd:element[@name='PozycjeSzczegolowe']", namespaces={"xsd": _XSD_NS}
    )
    pozycje: list[tuple[str, bool]] = []
    for e in szczegoly.iter(f"{{{_XSD_NS}}}element"):
        nazwa = e.get("name") or ""
        if nazwa.startswith("P_"):
            pozycje.append((nazwa, (e.get("type") or "").endswith("TKwotaCNieujemna")))
    return tuple(pozycje)


def buduj_xml(
    obl: Obliczenie,
    podatnik: DanePodatnikaP36,
    malzonek: DaneMalzonkaP36 | None,
    *,
    rok: int,
    katalog_xsd: Path,
    cel_zlozenia: int = 1,
) -> bytes:
    """XML zeznania PIT-36(32) z PIT/B, PIT/D i (gdy są ulgi) PIT/O, zwalidowany XSD
    PRZED zwróceniem. Deterministyczny: stała kolejność elementów, brak daty wytworzenia."""
    if rok != ROK_WZORU:
        raise PodatkiError(
            f"Wzór PIT-36(32) 3-1E obowiązuje od dochodów 2026 r., a zlecono rok {rok}. "
            "Brak wzoru dla tego roku, program nie zgaduje struktury.",
            kod="podatki.brak_wzoru_dla_roku",
        )
    ns = NAMESPACE_PIT36
    nsb = NAMESPACE_PIT_B
    nso = NAMESPACE_PIT_O

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, *, przestrzen: str = ns, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{przestrzen}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    root = etree.Element(f"{{{ns}}}Deklaracja", nsmap={None: ns, "zb36": nsb, "zo3x": nso})
    naglowek = el(root, "Naglowek")
    el(
        naglowek,
        "KodFormularza",
        "PIT-36",
        kodSystemowy="PIT-36 (32)",
        kodPodatku="PIT",
        rodzajZobowiazania="Z",
        wersjaSchemy="3-1E",
    )
    el(naglowek, "WariantFormularza", "32")
    if cel_zlozenia not in (1, 2):
        raise ValueError(f"CelZlozenia {cel_zlozenia} nie jest obsługiwany przez zeznanie PIT-36")
    el(naglowek, "CelZlozenia", str(cel_zlozenia), poz="P_10")
    el(naglowek, "Rok", str(rok))
    el(naglowek, "KodUrzedu", podatnik.kod_urzedu)

    podmiot1 = el(root, "Podmiot1", rola="Podatnik")
    osoba1 = el(podmiot1, "OsobaFizyczna")
    el(osoba1, "NIP", podatnik.nip)
    el(osoba1, "ImiePierwsze", podatnik.imie)
    el(osoba1, "Nazwisko", podatnik.nazwisko)
    el(osoba1, "DataUrodzenia", podatnik.data_urodzenia.isoformat(), poz="P_14")
    adres = el(podmiot1, "AdresZamieszkania", rodzajAdresu="RAD")
    a = podatnik.adres
    pol = el(adres, "AdresPol")
    el(pol, "KodKraju", "PL")
    el(pol, "Wojewodztwo", a.wojewodztwo)
    el(pol, "Powiat", a.powiat)
    el(pol, "Gmina", a.gmina)
    if a.ulica:
        el(pol, "Ulica", a.ulica)
    el(pol, "NrDomu", a.nr_domu)
    if a.nr_lokalu:
        el(pol, "NrLokalu", a.nr_lokalu)
    el(pol, "Miejscowosc", a.miejscowosc)
    el(pol, "KodPocztowy", a.kod_pocztowy)

    if malzonek is not None:
        podmiot2 = el(root, "Podmiot2", rola="Małżonek")
        osoba2 = el(podmiot2, "OsobaFizyczna")
        el(osoba2, _element_identyfikatora(malzonek), malzonek.identyfikator)
        el(osoba2, "ImiePierwsze", malzonek.imie)
        el(osoba2, "Nazwisko", malzonek.nazwisko)
        el(osoba2, "DataUrodzenia", malzonek.data_urodzenia.isoformat(), poz="P_26")

    poz = obl.poz
    pozycje = _pozycje_wzoru(katalog_xsd / PLIK_XSD)
    nieznane = set(poz) - {nazwa for nazwa, _ in pozycje}
    if nieznane:
        raise AssertionError(f"pozycje spoza wzoru {PLIK_XSD}: {sorted(nieznane)}")
    szczegoly = el(root, "PozycjeSzczegolowe")
    for nazwa, pelne_zlote in pozycje:
        if nazwa == "P_6":
            el(szczegoly, "P_6", str(obl.sposob_rozliczenia))
        elif nazwa in _POZ_WYBOROW:
            if nazwa in poz:
                el(szczegoly, nazwa, "1")
        elif nazwa in poz:
            el(szczegoly, nazwa, _tekst(poz[nazwa], pelne_zlote=pelne_zlote))

    # Oświadczenie (poz. 6 ust. 2a) i pouczenia: wzór przyjmuje wyłącznie wartość 1,
    # czyli potwierdzenie zapoznania się z treścią, nie zaznaczenie warunku.
    el(root, "Oswiadczenie", "1")
    el(root, "Pouczenia", "1")
    zalaczniki = el(root, "Zalaczniki")
    pitb = el(zalaczniki, "Zalacznik_PIT_B", przestrzen=nsb)
    nag_b = el(pitb, "Naglowek", przestrzen=nsb)
    el(nag_b, "KodFormularza", "PIT/B", przestrzen=nsb, kodSystemowy="PIT/B (23)", wersjaSchemy="1-0E")
    el(nag_b, "WariantFormularza", "23", przestrzen=nsb)
    podmiot_b = el(pitb, "Podmiot1", przestrzen=nsb)
    el(podmiot_b, "NIP", podatnik.nip, przestrzen=NAMESPACE_ETD)
    el(podmiot_b, "ImiePierwsze", podatnik.imie, przestrzen=NAMESPACE_ETD)
    el(podmiot_b, "Nazwisko", podatnik.nazwisko, przestrzen=NAMESPACE_ETD)
    el(podmiot_b, "DataUrodzenia", podatnik.data_urodzenia.isoformat(), przestrzen=NAMESPACE_ETD)
    szcz_b = el(pitb, "PozycjeSzczegolowe", przestrzen=nsb)
    przychod_b = poz["P_135"]
    koszty_b = poz["P_136"]
    dochod_b = poz["P_137"]
    el(szcz_b, "P_7", _tekst(przychod_b, pelne_zlote=False), przestrzen=nsb)
    el(szcz_b, "P_8", _tekst(koszty_b, pelne_zlote=False), przestrzen=nsb)
    el(szcz_b, "P_9", _tekst(dochod_b, pelne_zlote=False), przestrzen=nsb)

    if obl.pit_o is not None:
        _buduj_pit_o(zalaczniki, obl.pit_o, podatnik, malzonek, rok=rok)

    xml = etree.tostring(root, encoding="UTF-8")
    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + xml
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise PodatkiError(
            f"XML zeznania PIT-36(32) za {rok} nie przechodzi schematu {PLIK_XSD}, plik nie powstał:\n  "
            + "\n  ".join(wynik.bledy[:10]),
            kod="podatki.zeznanie_niezgodne_z_schematem",
        )
    return tresc


def _buduj_pit_o(
    zalaczniki: etree._Element,
    pit_o: ZalacznikPitO,
    podatnik: DanePodatnikaP36,
    malzonek: DaneMalzonkaP36 | None,
    *,
    rok: int,
) -> None:
    """Załącznik PIT/O: część B (darowizny, IKZE, internet), dzieci i część C (ulga na dzieci).
    Kolejność elementów idzie za sekwencją XSD `PIT_O(31)_Z3X_v1-0E.xsd`."""
    nso = NAMESPACE_PIT_O

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, *, przestrzen: str = nso, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{przestrzen}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    def kwota(poz: str) -> str:
        return f"{pit_o.poz[poz].quantize(_GROSZ):.2f}"

    zalacznik = el(zalaczniki, "Zalacznik_PIT_O")
    nag = el(zalacznik, "Naglowek")
    el(nag, "KodFormularza", "PIT/O", kodSystemowy="PIT/OD (31)", wersjaSchemy="1-0E")
    el(nag, "WariantFormularza", "31")
    podmiot1 = el(zalacznik, "Podmiot1", rola="Podatnik")
    el(podmiot1, "NIP", podatnik.nip, przestrzen=NAMESPACE_ETD)
    el(podmiot1, "ImiePierwsze", podatnik.imie, przestrzen=NAMESPACE_ETD)
    el(podmiot1, "Nazwisko", podatnik.nazwisko, przestrzen=NAMESPACE_ETD)
    el(podmiot1, "DataUrodzenia", podatnik.data_urodzenia.isoformat(), przestrzen=NAMESPACE_ETD)
    if malzonek is not None:
        podmiot2 = el(zalacznik, "Podmiot2", rola="Małżonek")
        el(podmiot2, _element_identyfikatora(malzonek), malzonek.identyfikator, przestrzen=NAMESPACE_ETD)
        el(podmiot2, "ImiePierwsze", malzonek.imie, przestrzen=NAMESPACE_ETD)
        el(podmiot2, "Nazwisko", malzonek.nazwisko, przestrzen=NAMESPACE_ETD)
        el(podmiot2, "DataUrodzenia", malzonek.data_urodzenia.isoformat(), przestrzen=NAMESPACE_ETD)

    szcz = el(zalacznik, "PozycjeSzczegolowe")
    for poz_darowizny in _POZ_DAROWIZN:
        if poz_darowizny in pit_o.poz:
            # Dane obdarowanych idą niżej (P_D); wartość sumy danej pozycji stoi przy P_11–P_21.
            el(szcz, poz_darowizny, kwota(poz_darowizny))
    for d in pit_o.darowizny:
        pd = el(szcz, "P_D", typ="G")
        el(pd, "P_D1", d.nazwa_obdarowanego)
        el(pd, "P_D2", d.identyfikator)
        el(pd, "P_D4", d.kraj)
        el(pd, "P_D5", f"{d.kwota.quantize(_GROSZ):.2f}")
    if "P_27" in pit_o.poz:
        el(szcz, "P_27", kwota("P_27"))
    if "P_31" in pit_o.poz:
        el(szcz, "P_31", kwota("P_31"))
    if "P_42" in pit_o.poz:
        el(szcz, "P_42", kwota("P_42"))
    if "P_48" in pit_o.poz:
        el(szcz, "P_48", str(int(pit_o.poz["P_48"])))
        if "P_48A" in pit_o.poz:
            el(szcz, "P_48A", kwota("P_48A"))
            el(szcz, "P_50", kwota("P_50"))
        if "P_48B" in pit_o.poz:
            el(szcz, "P_48B", kwota("P_48B"))
            el(szcz, "P_51", kwota("P_51"))
        # Jedno dziecko to jeden wiersz P_E: XSD wymaga unikalnego PESEL-u wśród P_E. Wpisy podziału
        # miesięcy sumują się w kolumnach podatnika (P_E5, P_E7) i małżonka (P_E6, P_E8) tego wiersza.
        wpisy_dzieci: dict[int, list[pit36_ulgi.DzieckoObliczone]] = {}
        for o in pit_o.dzieci:
            wpisy_dzieci.setdefault(o.kolejnosc, []).append(o)
        for wpisy in wpisy_dzieci.values():
            dziecko = next((o.dziecko for o in wpisy if o.dziecko.pesel is not None), wpisy[0].dziecko)
            pe = el(szcz, "P_E", typ="G")
            if dziecko.pesel is not None:
                el(pe, "P_E1", dziecko.pesel)
            else:
                el(pe, "P_E2", dziecko.imie)
                el(pe, "P_E3", dziecko.nazwisko)
                el(pe, "P_E4", dziecko.data_urodzenia.isoformat())
            for odlicza, nazwa_miesiecy, nazwa_kwoty in (
                (pit36_ulgi.ODLICZA_PODATNIK, "P_E5", "P_E7"),
                (pit36_ulgi.ODLICZA_MALZONEK, "P_E6", "P_E8"),
            ):
                czesci = [o for o in wpisy if o.dziecko.odlicza == odlicza]
                if czesci:
                    el(pe, nazwa_miesiecy, str(sum(o.dziecko.miesiace for o in czesci)))
                    suma_wiersza = sum((o.kwota_roczna for o in czesci), _ZERO)
                    el(pe, nazwa_kwoty, f"{suma_wiersza.quantize(_GROSZ):.2f}")
            el(pe, "P_E11", "1")
    el(szcz, "P_57", kwota("P_57"))
    if "P_58" in pit_o.poz:
        el(szcz, "P_58", kwota("P_58"))
