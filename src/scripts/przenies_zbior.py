"""Zamiana wierszy zbioru przepisów na tabelę pokrycia programu.

Polecenia (wszystkie biorą `--zbior PLIK` i `--tory DIR`):

    klasy                                liczy podział wierszy zbioru na klasy A do J
    kandydaci --katalog DIR              zapisuje kandydatów akt z klas H i J
    pokrycie --losy DIR [--plik PLIK]    zapisuje tabelę pokrycia: id, paczka, klasa, modul, los, cel, uwaga

`pokrycie` sprawdza ścieżki z `zbior-sciezki.tsv` w katalogu tekstów aktów, który podaje
zmienna `ELICZYDLO_AKTY_ELI`. Bez niej kończy się kodem 2.

Zbiór, tory, losy i ścieżki leżą poza repozytorium. Do tabeli trafiają tylko
identyfikatory, klucze programu i uzasadnienia losów, nigdy treść przepisów.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import tomllib
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from eliczydlo.przepisy.gramatyka import JEDNOSTKA
from eliczydlo.przepisy.zbior import AKTY_PLIK, MODULY

#: Ta sama zmienna co w `akty_eli.py`: katalog tekstów aktów, z którego bierze się `zbior-sciezki.tsv`.
ZMIENNA_KATALOGU = "ELICZYDLO_AKTY_ELI"
POKRYCIE = Path(__file__).resolve().parents[1] / "tests" / "dane" / "przepisy" / "pokrycie.tsv"

KLASY = "ABCDEFGHIJ"
# Moduł przejmujący wiersz z kroku planu. Numer bez wpisu (N12 ekrany, N13 miesiąc, N16 zakupy,
# N18 sprzedaż) nie ma jeszcze modułu w liście, więc wiersz zostaje bez modułu.
MODUL_NUMERU: dict[str, str] = {
    "N01": "pit",
    "N02": "ryczalt",
    "N03": "kpir",
    "N04": "vat",
    "N05": "faktury",
    "N06": "place",
    "N07": "zus",
    "N08": "ksiegi",
    "N09": "cit",
    "N10": "rdzen",
    "N11": "ordynacja",
    "N14": "rdzen",
    "N15": "doradca",
    "N17": "bank",
    "N19": "vat",
}
NAGLOWEK_POKRYCIA = ("id", "paczka", "klasa", "modul", "los", "cel", "uwaga")

# Paczka, do której należy każdy tor. Wiersz z innej paczki o tym samym torze to powtórzenie,
# więc paczkę wyznacza tor, a nie plik losów, w którym akurat leży.
TOR_NA_PACZKE: dict[str, str] = {
    "C1": "N10-cykl-zycia-wspolnicy",
    "D1": "N11-ordynacja-terminy",
    "K1": "N05-faktury-ksef-bank",
    "O1": "N11-ordynacja-terminy",
    "O2": "N11-ordynacja-terminy",
    "P1a": "N01-pit",
    "P1b": "N01-pit",
    "P2": "N01-pit",
    "P3": "N02-ryczalt-ulgi",
    "P4": "N02-ryczalt-ulgi",
    "P5": "N03-kpir-srodki",
    "P6": "N03-kpir-srodki",
    "R1": "REJESTR",
    "R2": "REJESTR",
    "S1": "N08-ksiegi-sprawozdanie",
    "S2a": "N09-cit",
    "S2b": "N09-cit",
    "S3": "N09-cit",
    "S4": "N08-ksiegi-sprawozdanie",
    "S5a": "N10-cykl-zycia-wspolnicy",
    "S5b": "N10-cykl-zycia-wspolnicy",
    "V1": "N04-vat",
    "V2": "N04-vat",
    "V3": "N04-vat",
    "W1": "N06-place",
    "W2": "N06-place",
    "Z1": "N07-zus-wlasciciela",
    "Z2": "N07-zus-wlasciciela",
}

# Zbiór podaje DU/2003/1255 zamiast DU/2003/2255 w dwóch wierszach. Poprawka obejmuje tylko
# te wiersze i zgłasza błąd, gdy zbiór ma już inną wartość, bo wtedy trzeba ją usunąć.
POPRAWKI_AKTU: dict[str, tuple[str, str]] = {
    "W1-123": ("DU/2003/1255", "DU/2003/2255"),
    "W1-124": ("DU/2003/1255", "DU/2003/2255"),
}

# Nazwy losów z plików paczek, które mają jednoznaczny odpowiednik w tabeli pokrycia.
# Pozostałe (krok, nowy_krok, inny modul itd.) to decyzje modułu, więc zostają `czeka`.
LOS_Z_PLIKU: dict[str, str] = {
    "regula": "regula",
    "dane": "fakt",
    "operacja": "operacja",
    "znika": "poza",
    "opis": "poza",
}

_AKT = re.compile(r"(?:DU|MP)/\d{4}/\d+")
_ARTYKUL = re.compile(r"art\. (\d+[a-z]*)")
_FRAZY_NIESPRAWDZONE = ("nie badano", "nie sprawdzano", "nie weryfikowano")
# Liczba w zbiorze: cyfry z opcjonalnymi grupami tysięcy oddzielonymi spacją i ułamkiem.
_LICZBA = re.compile(r"\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?")
_STAN_PRAWNY = re.compile(r"stan prawny (\d{4}-\d{2}-\d{2})")
_KLUCZ = re.compile(r"[a-z][a-z_0-9]*\.[a-z][a-z_0-9]*")


@dataclass(frozen=True, slots=True)
class WierszZbioru:
    id: str
    tor: str
    rodzaj: str
    wartosc: str
    akt_eli: str
    jednostka: str
    zmiany_2027: str
    prawo: str
    poprawka_prawo: str


@dataclass(frozen=True, slots=True)
class WierszToru:
    cytat_eli: str
    tekst_jednolity: str
    okno: str


@dataclass(frozen=True, slots=True)
class WierszLosu:
    paczka: str
    los: str
    klucz: str
    krok: str
    powod: str


@dataclass(frozen=True, slots=True)
class WierszPokrycia:
    id: str
    paczka: str
    klasa: str
    modul: str
    los: str
    cel: str
    uwaga: str


@dataclass(frozen=True, slots=True)
class Recznie:
    """Rozstrzygnięcie wiersza z tekstu aktu: los, klucze celu, uzasadnienie z jednostką i linią.

    Wiersz bez celu (los `czeka`) nie ma klucza, z którego moduł by się wziął, więc podaje go `modul`.
    """

    los: str
    cel: tuple[str, ...]
    uwaga: str
    modul: str = ""


# Ręczne rozstrzygnięcia wierszy, których losy się rozbiegają albo których bliźniak ma inny los
# lub cel. Wynik tabeli jest liczony z tych wpisów, a nie wpisywany do pliku. Wiersz bez wpisu
# idzie zwykłą drogą. Bliźniak to wiersz o tej samej jednostce aktu; gdy bliźniaki różnią się
# tylko modułem, dostają ten sam cel, a uzasadnienie to mówi.
RECZNE: dict[str, Recznie] = {
    "O1-119": Recznie(
        "fakt",
        ("ordynacja.dzien_kursu_rekompensaty",),
        "art. 10 ust. 1a DU/2013/403, linia 438: kurs NBP z ostatniego dnia roboczego miesiąca przed wymagalnością to termin; bliźniak R2-136 ma ten sam fakt, a kwota rekompensaty zostaje przy O1-118",
    ),
    "O1-120": Recznie(
        "regula",
        ("ordynacja.odsetki_handlowe",),
        "art. 7 ust. 1 DU/2013/403, linia 269: odsetki od dnia wymagalności do dnia zapłaty; obie wersje losu wskazują tę samą regułę w N11-2-3",
    ),
    "O1-126": Recznie(
        "regula",
        ("ordynacja.odsetki_handlowe",),
        "art. 2 pkt 1-7 DU/2013/403, linia 73: zakres ustawy sprawdza ta sama reguła odsetki_handlowe w N11-2-3",
    ),
    "O1-127": Recznie(
        "fakt",
        ("ordynacja.odsetki_handlowe_leczniczy",),
        "art. 4 pkt 3 lit. a DU/2013/403, linia 163: stopa referencyjna NBP plus 8 punktów procentowych jest wartością; wybór tej stopy w regule odsetki_handlowe",
    ),
    "P5-064": Recznie(
        "fakt",
        ("kpir.prog_amortyzacji",),
        "art. 22d ust. 1 DU/1991/350, linia 1479: próg 10 000 zł; obie wersje losu opisują ten sam fakt w N03-2-13",
    ),
    "S5b-026": Recznie(
        "fakt",
        ("rdzen.regon_cyfry_podmiotu",),
        "§ 12 ust. 3 DU/2015/2009, linia 879: REGON podmiotu ma dziewięć cyfr; dwa okna od 17.12.2026 wg DU/2026/1676",
    ),
    "S5b-027": Recznie(
        "fakt",
        ("rdzen.regon_cyfry_jednostki",),
        "§ 12 ust. 8 DU/2015/2009, linia 951: REGON jednostki lokalnej ma czternaście cyfr; dwa okna od 17.12.2026 wg DU/2026/1676",
    ),
    "W1-138": Recznie(
        "regula",
        ("place.student_do_26",),
        "art. 6 ust. 4 DU/1998/887, linia 268: uczniowie i studenci do ukończenia 26 lat; obie wersje losu wskazują regułę N06-place-1-4",
    ),
    "Z1-048": Recznie(
        "regula",
        ("zus.termin_mzp",),
        "art. 36 ust. 14a DU/1998/887, linia 853: zmiana tytułu w styczniu do końca stycznia, w pozostałych przypadkach 7 dni od zmiany; regułę i terminy ma N07-2-1",
    ),
    "Z1-049": Recznie(
        "regula",
        ("zus.termin_mzp",),
        "art. 36 ust. 4b DU/1998/887, linia 834: rozpoczęcie działalności w styczniu, zgłoszenie do końca miesiąca, a przy terminie krótszym niż 7 dni 7 dni; ten sam termin_mzp co Z1-048",
    ),
    "R2-125": Recznie(
        "fakt",
        ("ksiegi.zamkniecie_ksiag",),
        "art. 12 ust. 2 pkt 1 DU/1994/591, linia 315: zamknięcie ksiąg w ciągu 3 miesięcy od dnia kończącego rok obrotowy; termin, bliźniak S5b-044 ma ten sam fakt",
    ),
    "C1-008": Recznie(
        "fakt",
        ("zus.ulga_na_start_okres",),
        "art. 18 ust. 1 DU/2018/646, linia 129: 6 miesięcy bez obowiązkowych ubezpieczeń; bliźniak R1-043 ma ten sam fakt, a regułę ulga_na_start zostawia N07-1-4",
    ),
    "Z1-022": Recznie(
        "fakt",
        ("zus.ulga_na_start_okres",),
        "art. 18 ust. 1 DU/2018/646, linia 129: 6 miesięcy bez obowiązkowych ubezpieczeń; bliźniak R1-043 ma ten sam fakt",
    ),
    "W1-001": Recznie(
        "fakt",
        ("rdzen.stawka_emerytalna",),
        "art. 22 ust. 1 pkt 1 DU/1998/887, linia 618: stawka składki emerytalnej; bliźniak R1-022 ma ten sam fakt w rdzen, różnica to podział na moduły",
    ),
    "W1-002": Recznie(
        "fakt",
        ("rdzen.stawka_rentowa",),
        "art. 22 ust. 1 pkt 2 DU/1998/887, linia 619: stawka składki rentowej; bliźniak R1-023 ma ten sam fakt w rdzen, różnica to podział na moduły",
    ),
    "W1-003": Recznie(
        "fakt",
        ("rdzen.stawka_chorobowa",),
        "art. 22 ust. 1 pkt 3 DU/1998/887, linia 620: stawka składki chorobowej; bliźniak R1-024 ma ten sam fakt w rdzen, różnica to podział na moduły",
    ),
    "P1a-087": Recznie(
        "fakt",
        ("rdzen.zdrowotna_stawka",),
        "art. 79 ust. 1 DU/2004/2135, linia 2814: stawka składki zdrowotnej; bliźniak R1-004 ma ten sam fakt, różnica to podział na moduły",
    ),
    "P3-130": Recznie(
        "fakt",
        ("rdzen.zdrowotna_stawka",),
        "art. 79 ust. 1 DU/2004/2135, linia 2814: stawka składki zdrowotnej; bliźniak R1-004 ma ten sam fakt, różnica to podział na moduły",
    ),
    "P3-125": Recznie(
        "fakt",
        ("zus.zdrowotna_ryczalt_progi",),
        "art. 81 ust. 2f pkt 1 DU/2004/2135, linia 2850: progi zdrowotnej w ryczałcie; bliźniak R1-038 ma ten sam fakt w zus, różnica to podział na moduły",
    ),
    "P3-126": Recznie(
        "fakt",
        ("zus.zdrowotna_ryczalt_progi",),
        "art. 81 ust. 2f pkt 3 DU/2004/2135: progi zdrowotnej w ryczałcie; bliźniak R1-039 ma ten sam fakt w zus, różnica to podział na moduły",
    ),
    "P3-127": Recznie(
        "fakt",
        ("zus.zdrowotna_ryczalt_progi",),
        "art. 81 ust. 2f pkt 1 DU/2004/2135: progi zdrowotnej w ryczałcie; bliźniak R1-040 ma ten sam fakt w zus, różnica to podział na moduły",
    ),
    "P3-128": Recznie(
        "fakt",
        ("zus.zdrowotna_ryczalt_progi",),
        "art. 81 ust. 2f pkt 2 DU/2004/2135: progi zdrowotnej w ryczałcie; bliźniak R1-041 ma ten sam fakt w zus, różnica to podział na moduły",
    ),
    "P3-129": Recznie(
        "fakt",
        ("zus.zdrowotna_ryczalt_progi",),
        "art. 81 ust. 2f pkt 3 DU/2004/2135: progi zdrowotnej w ryczałcie; bliźniak R1-042 ma ten sam fakt w zus, różnica to podział na moduły",
    ),
    "W1-026": Recznie(
        "fakt",
        ("rdzen.roczny_limit_podstawy",),
        "art. 19 ust. 10 SUS, obwieszczenie MP/2025/1206, linia 19: limit podstawy na 2026; bliźniak R1-020 ma ten sam fakt w rdzen",
    ),
    "W1-027": Recznie(
        "fakt",
        ("rdzen.roczny_limit_podstawy",),
        "art. 19 ust. 10 SUS, obwieszczenie MP/2026/1098, linia 19: limit podstawy na 2027; bliźniak R1-021 ma ten sam fakt w rdzen",
    ),
    "W1-045": Recznie(
        "fakt",
        ("rdzen.minimalne_wynagrodzenie",),
        "§ 1 DU/2025/1242, linia 20: kwota minimalnego wynagrodzenia na 2026; bliźniak R1-011 ma ten sam fakt w rdzen",
    ),
    "W1-046": Recznie(
        "fakt",
        ("rdzen.minimalne_wynagrodzenie",),
        "§ 1 DU/2026/1213, linia 21: kwota minimalnego wynagrodzenia na 2027; bliźniak R1-012 ma ten sam fakt w rdzen",
    ),
    "W1-007": Recznie(
        "regula",
        ("place.skladki_spoleczne",),
        "art. 16 ust. 1 DU/1998/887, linia 438: część wspólna składek; bliźniaki R1-027 i R1-028 mają tę regułę w place",
    ),
    "W1-008": Recznie(
        "fakt",
        ("place.rentowa_ubezpieczony",),
        "art. 16 ust. 1b DU/1998/887, linia 440: składka rentowa ubezpieczonego; bliźniak R1-029 ma ten sam fakt w place",
    ),
    "W1-009": Recznie(
        "fakt",
        ("place.rentowa_platnik",),
        "art. 16 ust. 1b DU/1998/887, linia 440: składka rentowa płatnika; bliźniak R1-030 ma ten sam fakt w place",
    ),
    "Z2-011": Recznie(
        "fakt",
        ("zus.skladka_zdrowotna_minimum",),
        "art. 79a ust. 1 pkt 1 DU/2004/2135: 9 % minimalnego wynagrodzenia (4806 zł) = 432,54 zł; klucz opisuje tę samą składkę minimalną; bliźniaki R1-006 i P2-129",
    ),
    "P2-129": Recznie(
        "fakt",
        ("zus.skladka_zdrowotna_minimum",),
        "art. 79a ust. 1 pkt 1 DU/2004/2135: 432,54 zł od 1.02.2026; klucz ma 432.54 w tym przepisie; bliźniaki R1-006 i Z2-011 ten sam fakt",
    ),
    "Z2-014": Recznie(
        "regula",
        ("zus.skladka_skala", "zus.skladka_liniowa"),
        "art. 79a ust. 1 pkt 1 w zw. z art. 81 ust. 2 i 2d DU/2004/2135: reguła wyboru skali i liniowej, nie wartość; wartość 445,50 ma R1-007 (zus.skladka_zdrowotna_minimum); bliźniak R1-013 był błędny, R1-013 to fakt 4950 zł w rdzen.minimalne_wynagrodzenie",
    ),
    "Z2-017": Recznie(
        "regula",
        ("zus.skladka_skala",),
        "art. 81 ust. 2d DU/2004/2135: składka skalowana, reguła; R1-009 to fakt 4806 zł w § 1 DU/2025/1242, nie bliźniak; wskazanie usunięte",
    ),
    "Z1-070": Recznie(
        "fakt",
        ("zus.pelna_podstawa_udzial",),
        "art. 18 ust. 8 DU/1998/887, linia 531: udział pełnej podstawy; bliźniak R2-072 ma ten sam fakt",
    ),
    "Z1-033": Recznie(
        "czeka",
        (),
        "los w pliku paczki: regula; krok N07-1-5; gorna_granica według art. 18c ust. 2 (wartość 0.60 bez klucza w dane)",
        modul="zus",
    ),
    "Z1-034": Recznie(
        "czeka",
        (),
        "los w pliku paczki: regula; krok N07-1-5; dolna_granica z płacy minimalnej ze stycznia (wartość 0.30 bez klucza w dane)",
        modul="zus",
    ),
    "Z1-035": Recznie(
        "fakt",
        ("zus.mzp_wspolczynnik",),
        "art. 18c ust. 3 DU/1998/887, linia 556: współczynnik MZP; bliźniak R2-078 ma ten sam fakt",
    ),
    "Z1-073": Recznie(
        "regula",
        ("zus.podstawa_czesci_miesiaca",),
        "art. 18 ust. 9 DU/1998/887, linia 534: podstawa za część miesiąca; bliźniak R2-081 ma tę regułę",
    ),
    "Z1-132": Recznie(
        "fakt",
        ("place.zasilek_wypadkowy_stawka",),
        "art. 9 ust. 1 DU/2002/1673, linia 147: stawka zasiłku wypadkowego; bliźniak R2-115 ma ten sam fakt w place, różnica to podział na moduły",
    ),
    "W1-107": Recznie(
        "fakt",
        ("place.zasilek_odliczenie",),
        "art. 45 ust. 1 DU/1999/636, linia 344: odliczenie od zasiłku; bliźniak R2-111 ma ten sam fakt",
    ),
    "W1-131": Recznie(
        "fakt",
        ("place.zasilek_opieka_chore_dziecko_wiek_lat",),
        "art. 34 DU/1999/636, linia 299: wyjątek wiekowy w opiece; klucz w dane ma wartość 2 z art. 34; bliźniak R2-110",
    ),
    "R2-109": Recznie(
        "fakt",
        ("place.zasilek_opieka_chore_dziecko_wiek_lat",),
        "art. 34 DU/1999/636, linia 299: wyjątek wiekowy w opiece, 2 lata; klucz w dane z tym samym przepisem; bliźniaki W1-131 i R2-110",
    ),
    "R2-108": Recznie(
        "fakt",
        ("place.zasilek_opieka_limit_laczny", "place.zasilek_opieka_limit_bez_grupy_a"),
        "art. 33 ust. 2 DU/1999/636: 60 dni łącznie i 30 dni, gdy opieka wyłącznie nad osobami z art. 32 ust. 1 pkt 2a, 2b i 3; klucze mają 60 i 30 w tym przepisie; bliźniaki W1-128 i W1-129 to dwa fakty tej jednostki, więc wiersz zbiorczy ma obie",
    ),
    "R2-088": Recznie(
        "fakt",
        ("zus.ulga_na_start_okres",),
        "art. 18 ust. 1 DU/2018/646, linia 129: 6 miesięcy bez obowiązkowych ubezpieczeń; bliźniaki Z1-022 i C1-008 mają ten sam fakt",
    ),
    "S1-042": Recznie(
        "fakt",
        ("ksiegi.zamkniecie_ksiag",),
        "art. 12 ust. 2 pkt 1 DU/1994/591, linia 315: termin zamknięcia ksiąg; bliźniaki S5b-044 i R2-125 mają ten sam fakt",
    ),
    "R2-093": Recznie(
        "fakt",
        ("zus.zdrowotna_bez_zbycia",),
        "art. 81 ust. 2zd pkt 3 DU/2004/2135, linia 2889: zdrowotna bez zbycia; bliźniaki C1-111 i Z2-025 mają ten sam fakt",
    ),
    "Z2-025": Recznie(
        "fakt",
        ("zus.zdrowotna_bez_zbycia",),
        "art. 81 ust. 2zd pkt 3 DU/2004/2135, linia 2889: zdrowotna bez zbycia; bliźniaki C1-111 i R2-093 mają ten sam fakt",
    ),
    "P3-131": Recznie(
        "fakt",
        ("rdzen.przecietne_iv_kwartal",),
        "obwieszczenie GUS MP/2026/117 z 22.01.2026, linia 22: przeciętne wynagrodzenie za IV kwartał; bliźniak R1-103 ma ten sam fakt w rdzen, różnica to podział na moduły",
    ),
    "C1-053": Recznie(
        "fakt",
        ("zus.preferencyjna_podstawa_udzial", "zus.preferencyjna_okres"),
        "art. 18a ust. 1 DU/1998/887: 30 % kwoty minimalnego wynagrodzenia i 24 miesiące; wiersz zbiorczy, klucze mają 0.30 i 24 w tym przepisie; bliźniaki R1-026 i R2-075 mają tylko 30 %, Z1-027 ma sam okres",
    ),
    "Z1-027": Recznie(
        "fakt",
        ("zus.preferencyjna_okres",),
        "art. 18a ust. 1 DU/1998/887: 24 miesiące kalendarzowe; klucz ma 24 w tym przepisie; bliźniak C1-053 (wiersz zbiorczy)",
    ),
    "R2-075": Recznie(
        "fakt",
        ("zus.preferencyjna_podstawa_udzial",),
        "art. 18a ust. 1 DU/1998/887: 30 %; okres 24 miesiące jest w C1-053 i Z1-027; bliźniaki Z1-028 i R1-026 ten sam klucz",
    ),
    "D1-003": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: warunek 9 % dla dochodów innych niż z zysków kapitałowych, art. 19 ust. 1 pkt 2 DU/1992/86; warunek nie jest wartością, a reguły cit.podatek_roku nie ma w dane; wartość 9 % ma R1-057 (cit.stawka_obnizona)",
        modul="cit",
    ),
    "P2-084": Recznie(
        "regula",
        ("pit.odliczenie_straty",),
        "art. 9 ust. 3 pkt 2 DU/1991/350: jednorazowe obniżenie do 5 000 000 zł; reguła, wartość ma R1-054 (pit.strata_limit_jednorazowy); klucz reguły nieobecny w dane, planuje paczka 3z4",
    ),
    "R1-054": Recznie(
        "fakt",
        ("pit.strata_limit_jednorazowy",),
        "art. 9 ust. 3 pkt 2 DU/1991/350: 5 000 000 zł; klucz ma 5000000 w tym przepisie; bliźniak P2-084 to reguła obniżenia, nie wartość",
    ),
    "R1-006": Recznie(
        "fakt",
        ("zus.skladka_zdrowotna_minimum",),
        "art. 79a ust. 1 pkt 1 DU/2004/2135: 432,54 zł (9 % z 4806 zł); klucz ma 432.54 od 1.02.2026 w tym przepisie; bliźniaki P2-129 i Z2-011 ten sam fakt",
    ),
    "R1-007": Recznie(
        "fakt",
        ("zus.skladka_zdrowotna_minimum",),
        "art. 79a ust. 1 pkt 1 DU/2004/2135: 445,50 zł (9 % z 4950 zł); klucz ma 445.50 od 1.02.2027 w tym przepisie; bliźniak Z2-014 to reguła skali i liniowej, nie wartość",
    ),
    "R1-005": Recznie(
        "fakt",
        ("zus.skladka_zdrowotna_minimum",),
        "art. 4 pkt 1 lit. a DU/2024/1915 (do art. 79a ust. 1 pkt 1): 314,96 zł (9 % z 3499,50 zł) w oknie od 25.09.2025 do 31.01.2026; klucz ma 314.96 w tym przepisie; bliźniak Z2-016 (75 %) to inny fakt",
    ),
    "R1-009": Recznie(
        "fakt",
        ("rdzen.minimalne_wynagrodzenie",),
        "§ 1 DU/2025/1242: 4806 zł od 1.01.2026; klucz ma 4806 w tym przepisie; bliźniak Z2-012 ten sam fakt; Z2-017 to reguła art. 81 ust. 2d",
    ),
    "R1-013": Recznie(
        "fakt",
        ("rdzen.minimalne_wynagrodzenie",),
        "§ 1 DU/2026/1213: 4950 zł od 1.01.2027; klucz ma 4950 od 2027-01-01 w tym przepisie; bliźniak Z2-013 ten sam fakt; Z2-014 to reguła",
    ),
    "R1-025": Recznie(
        "regula",
        ("zus.stopa_wypadkowa",),
        "rdzen.wypadkowa_najwyzsza_stopa_grup 0.0333 × rdzen.wypadkowa_udzial_malego_platnika 0.50 (fakt 50 % ma W1-005, Z1-055, R2-116); rozbieżność zaokrąglenia 1,665 i 1,67 %; nazwa zus.stopa_wypadkowa jak u W1-004 i Z1-134",
    ),
    "W1-005": Recznie(
        "fakt",
        ("rdzen.wypadkowa_udzial_malego_platnika",),
        "art. 28 ust. 1 DU/2002/1673: 50 % najwyższej stopy dla płatnika do 9 ubezpieczonych; klucz ma 0.50 w tym przepisie; bliźniaki Z1-055 i R2-116 ten sam fakt; stopę liczy R1-025",
    ),
    "Z1-055": Recznie(
        "fakt",
        ("rdzen.wypadkowa_udzial_malego_platnika",),
        "art. 28 ust. 1 DU/2002/1673: 50 % najwyższej stopy; klucz ma 0.50 w tym przepisie; bliźniaki W1-005 i R2-116; wspólnik jest osobnym płatnikiem, stopę dla firmy woła zus.usluga_stopa.stopa_firmy",
    ),
    "R2-116": Recznie(
        "fakt",
        ("rdzen.wypadkowa_udzial_malego_platnika",),
        "art. 28 ust. 1 DU/2002/1673: 50 % najwyższej stopy; klucz ma 0.50 w tym przepisie; bliźniaki W1-005 i Z1-055; połowa najwyższej stopy do 9, od 10 stopa z ZUS",
    ),
    "R1-048": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 22 ust. 2 pkt 1 DU/1991/350: 250 zł miesięcznie (pit.kup_podstawowe) i 3000 zł rocznie; klucza na roczny limit nie ma w dane; część miesięczna ma W1-064, roczna W1-065",
        modul="pit",
    ),
    "W1-064": Recznie(
        "fakt",
        ("pit.kup_podstawowe",),
        "art. 22 ust. 2 pkt 1 DU/1991/350: 250 zł miesięcznie; klucz ma 250 w tym przepisie; koszt podstawowy jest w module pit, nie place; bliźniak R1-048 to wiersz zbiorczy z rocznym limitem J",
    ),
    "W1-065": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: roczny limit 3000 zł z art. 22 ust. 2 pkt 1 DU/1991/350; klucza na roczny limit nie ma w dane (pit.kup_podstawowe to 250 zł miesięcznie); bliźniak R1-048 zbiorczy",
        modul="place",
    ),
    "R1-049": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 22 ust. 2 pkt 3 DU/1991/350: 300 zł miesięcznie i 3600 zł rocznie; klucza na roczny limit nie ma w dane; część miesięczna ma W1-066 (pit.kup_podwyzszone)",
        modul="pit",
    ),
    "W1-066": Recznie(
        "fakt",
        ("pit.kup_podwyzszone",),
        "art. 22 ust. 2 pkt 3 DU/1991/350: 300 zł miesięcznie; klucz ma 300 w tym przepisie; bliźniak R1-049 to wiersz zbiorczy z rocznym limitem J",
    ),
    "W1-128": Recznie(
        "fakt",
        ("place.zasilek_opieka_limit_laczny",),
        "art. 33 ust. 2 DU/1999/636: 60 dni w roku kalendarzowym; klucz ma 60 w tym przepisie; bliźniak R2-108 (zbiorczy)",
    ),
    "W1-129": Recznie(
        "fakt",
        ("place.zasilek_opieka_limit_bez_grupy_a",),
        "art. 33 ust. 2 DU/1999/636: 30 dni, gdy opieka wyłącznie nad osobami z art. 32 ust. 1 pkt 2a, 2b i 3; klucz ma 30 w tym przepisie; bliźniak R2-108 (zbiorczy)",
    ),
    "R2-119": Recznie(
        "fakt",
        ("vat.stawka_podstawowa",),
        "art. 146ef ust. 1 pkt 1 DU/2004/535: 23 %; klucz ma 0.23 w tym przepisie; bliźniaki V1-076 i V2-117 ten sam fakt; 8 % w tym wierszu nie jest w jego jednostce (pkt 2), ma je V1-077",
    ),
    "V1-077": Recznie(
        "fakt",
        ("vat.stawka_obnizona_8",),
        "art. 146ef ust. 1 pkt 2 DU/2004/535: 8 %, stawka czasowa; klucz vat.stawka_obnizona_8 ma 0.08 w tym przepisie; bliźniak V2-118 ten sam fakt; R2-119 zbiorczy",
    ),
    "V2-118": Recznie(
        "fakt",
        ("vat.stawka_obnizona_8",),
        "art. 146ef ust. 1 pkt 2 DU/2004/535: 8 %; klucz vat.stawka_obnizona_8 ma 0.08 w tym przepisie; bliźniak V1-077 ten sam fakt",
    ),
    "R2-128": Recznie(
        "fakt",
        ("cit.stawka_podstawowa", "cit.stawka_obnizona", "cit.limit_przychodow_euro"),
        "art. 19 ust. 1 pkt 1 i 2 DU/1992/86: 19 % i 9 % dla przychodów do 2 000 000 euro (pkt 2 lit. a); klucze mają 0.19, 0.09 i 2000000 EUR; bliźniaki S2a-001 i D1-004 ten sam fakt 19 %; R1-057 ten sam fakt 9 %; wiersz zbiorczy",
    ),
    "P2-083": Recznie(
        "regula",
        ("pit.odliczenie_straty",),
        "art. 9 ust. 3 pkt 1 DU/1991/350: obniżenie w pięciu latach, kwota nie więcej niż 50 % straty; reguła, 50 % ma R1-053 (pit.strata_udzial_roczny); klucz reguły nieobecny w dane, planuje paczka 3z4",
    ),
    "R1-053": Recznie(
        "fakt",
        ("pit.strata_udzial_roczny",),
        "art. 9 ust. 3 pkt 1 i 2 DU/1991/350: 50 % wysokości straty; klucz ma 0.5 w obu przepisach; bliźniak P2-083 to reguła odliczenia, nie wartość",
    ),
    "P2-085": Recznie(
        "regula",
        ("pit.odliczenie_straty",),
        "art. 9 ust. 3 pkt 1 i 2 DU/1991/350: obniżenie w najbliższych pięciu latach; reguła, 5 lat ma R1-055 (pit.strata_lata); klucz reguły nieobecny w dane, planuje paczka 3z4",
    ),
    "R1-105": Recznie(
        "fakt",
        ("kpir.jpk_pkpir_miesieczny", "kpir.jpk_pkpir_pozostali", "ryczalt.jpk_ewp_vat_miesieczny", "ryczalt.jpk_ewp_pozostali"),
        "Okna od 2026-01-01 i 2027-01-01 zgodne (EWP: N02-2-8; ST: kpir.jpk_st_przesylanie); sama lista XSD to stan czujki; jednostka nd, więc P5-004 i P3-082 (art. 66 ust. 1 pkt 2) nie są jej bliźniakami, wskazanie usunięte",
    ),
    "R2-103": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 32 ust. 1 pkt 1 DU/1999/636 (dziecko do 8 lat przy zamknięciu żłobka); klucza place.opieka_wiek_zamkniecie nie ma w dane; W1-125 ma inną jednostkę (art. 33 ust. 1 pkt 1), wskazanie usunięte",
        modul="place",
    ),
    "W1-125": Recznie(
        "fakt",
        ("place.zasilek_opieka_limit_grupa_a",),
        "art. 33 ust. 1 pkt 1 DU/1999/636: 60 dni w roku kalendarzowym; klucz ma 60 w tym przepisie; brak bliźniaka o tej samej jednostce",
    ),
    "R2-104": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 32 ust. 1 pkt 2 DU/1999/636 (chore dziecko do 14 lat); klucza place.opieka_wiek_chore nie ma w dane; W1-125 ma inną jednostkę, wskazanie usunięte",
        modul="place",
    ),
    "R2-105": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 32 ust. 1 pkt 2a DU/1999/636, warunek (orzeczenie o niepełnosprawności), wartość nd; klucza nie ma w dane; W1-126 ma inną jednostkę (art. 33 ust. 1 pkt 1a), wskazanie usunięte",
        modul="place",
    ),
    "W1-126": Recznie(
        "fakt",
        ("place.zasilek_opieka_limit_grupa_b",),
        "art. 33 ust. 1 pkt 1a DU/1999/636: 30 dni w roku kalendarzowym; klucz ma 30 w tym przepisie; bliźniak R2-107 (ten sam przepis i wartość)",
    ),
    "R2-107": Recznie(
        "fakt",
        ("place.zasilek_opieka_limit_grupa_b",),
        "art. 33 ust. 1 pkt 1a DU/1999/636: 30 dni; klucz ma 30 w tym przepisie; bliźniak W1-126",
    ),
    "R2-106": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 32 ust. 1 pkt 3 DU/1999/636, warunek nd; klucza nie ma w dane; W1-127 ma inną jednostkę (art. 33 ust. 1 pkt 2), wskazanie usunięte",
        modul="place",
    ),
    "W1-127": Recznie(
        "fakt",
        ("place.zasilek_opieka_limit_grupa_c",),
        "art. 33 ust. 1 pkt 2 DU/1999/636: 14 dni w roku kalendarzowym; klucz ma 14 w tym przepisie; brak bliźniaka o tej samej jednostce",
    ),
    "R2-113": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 61 ust. 1 pkt 2 lit. a DU/1999/636, warunek (niewięcej niż 20 ubezpieczonych); klucza nie ma w dane; W1-109 ma inną jednostkę (art. 61 ust. 1 pkt 1), wskazanie usunięte",
        modul="place",
    ),
    "W1-109": Recznie(
        "fakt",
        ("place.prog_platnika_zasilkow",),
        "art. 61 ust. 1 pkt 1 DU/1999/636: powyżej 20 ubezpieczonych; klucz nieobecny w dane (planowany); bliźniaki o tej samej jednostce: R2-112 i W2-047",
    ),
    "R2-124": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 23 ust. 1 pkt 43 lit. a DU/1991/350, warunek nd; klucza kpir.vat_nieodliczony nie ma w dane; bliźniak P2-052 ta sama jednostka; V2-088 to tiret drugie (inna jednostka)",
        modul="kpir",
    ),
    "R2-122": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 24 ust. 2 DU/1991/350, spis z pozycjami; klucz usługi kpir.usluga.zapisz_spis nie przechodzi walidatora _KLUCZ (dwie kropki) i nie jest kluczem faktu; kpir.dochod_roczny nieobecny w dane; bliźniaki P5-032 i P1a-037 ta sama jednostka",
        modul="kpir",
    ),
    "P3-037": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 12 ust. 1 pkt 4 DU/1998/930; zakres celu węższy niż R2-131 (brak ryczalt.punkt4_stawka_powiazany i ryczalt.stawka_8); klucze ryczalt.punkt4_* nieobecne w dane; podział robi stawka_przychodu",
        modul="ryczalt",
    ),
    "R2-131": Recznie(
        "czeka",
        (),
        "J, nierozstrzygalne: art. 12 ust. 1 pkt 4, ta sama jednostka co P3-037; zakres celu szerszy (ryczalt.punkt4_stawka_powiazany, ryczalt.stawka_8); klucze nieobecne w dane",
        modul="ryczalt",
    ),
    # Nierozstrzygalne wiersze bez celu: los czeka, moduł przepisu podany ręcznie.
}


def _czytaj_tsv(plik: Path, opcjonalne: tuple[str, ...] = ()) -> list[dict[str, str]]:
    """Czyta TSV bez cytowania pól. Wiersz musi mieć tyle pól, ile nagłówek.

    Brakujące pola z końca wiersza wolno tylko te z `opcjonalne`. Każdy inny wiersz to błąd z nazwą pliku
    i numerem wiersza, bo przesunięte kolumny nie mogą przejść po cichu.
    """
    # Cudzysłów w treści przepisu nie jest cytowaniem pola, więc wyłączamy go w czytniku.
    with plik.open(encoding="utf-8", newline="") as f:
        czytnik = csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        naglowek = next(czytnik, None)
        if naglowek is None:
            return []
        wynik: list[dict[str, str]] = []
        for pola in czytnik:
            if not pola:
                continue
            brak = naglowek[len(pola):]
            if len(pola) > len(naglowek) or any(k not in opcjonalne for k in brak):
                raise ValueError(f"{plik.name}, wiersz {czytnik.line_num}: {len(pola)} pól zamiast {len(naglowek)}")
            wynik.append(dict(zip(naglowek, pola + [""] * len(brak))))
    return wynik


def _jedno_pole(tekst: str) -> str:
    """Tabulator i znak nowej linii złamałyby układ kolumn, więc zamieniamy je na spacje."""
    return " ".join(tekst.split())


def wczytaj_zbior(plik: Path) -> tuple[WierszZbioru, ...]:
    wiersze: list[WierszZbioru] = []
    widziane: set[str] = set()
    for r in _czytaj_tsv(plik):
        if r["id"] in widziane:
            raise ValueError(f"zbiór ma dwa wiersze o id {r['id']}")
        widziane.add(r["id"])
        akt = r["akt_eli"]
        poprawka = POPRAWKI_AKTU.get(r["id"])
        if poprawka is not None:
            stary, nowy = poprawka
            if akt != stary:
                raise ValueError(f"poprawka {r['id']} nieaktualna: zbiór ma {akt!r}, nie {stary!r}")
            akt = nowy
        wiersze.append(
            WierszZbioru(
                id=r["id"],
                tor=r["tor"],
                rodzaj=r["rodzaj"],
                wartosc=r["wartosc"],
                akt_eli=akt,
                jednostka=r["jednostka"],
                zmiany_2027=r["zmiany_2027"],
                prawo=r["prawo"],
                poprawka_prawo=r["poprawka_prawo"],
            )
        )
    return tuple(wiersze)


def wczytaj_tory(katalog: Path) -> dict[str, WierszToru]:
    """Czyta tylko tory z tabeli paczek. Inne pliki w katalogu mają inny układ kolumn."""
    wynik: dict[str, WierszToru] = {}
    for tor in TOR_NA_PACZKE:
        for r in _czytaj_tsv(katalog / f"{tor}.tsv"):
            if r["id"] in wynik:
                raise ValueError(f"dwa wiersze toru dla {r['id']}")
            wynik[r["id"]] = WierszToru(
                cytat_eli=r["cytat_eli"],
                tekst_jednolity=r["tekst_jednolity"],
                okno=r["okno"],
            )
    return wynik


def _paczka_z_pliku(nazwa: str) -> str:
    """`N04-vat-4z4.losy.tsv` należy do paczki `N04-vat`; numer części jest w nazwie pliku."""
    bez_rozszerzenia = nazwa.removesuffix(".losy.tsv")
    return re.sub(r"-\d+z\d+$", "", bez_rozszerzenia)


def wczytaj_losy(katalog: Path) -> dict[str, tuple[WierszLosu, ...]]:
    wynik: dict[str, list[WierszLosu]] = {}
    for plik in sorted(katalog.glob("*.losy.tsv")):
        paczka = _paczka_z_pliku(plik.name)
        for r in _czytaj_tsv(plik, opcjonalne=("powod",)):
            wynik.setdefault(r["id"], []).append(
                WierszLosu(
                    paczka=paczka,
                    los=r["los"],
                    klucz=r["klucz_albo_funkcja"],
                    krok=r["krok"],
                    powod=r["powod"],
                )
            )
    return {id_: tuple(wiersze) for id_, wiersze in wynik.items()}


def sprawdz_sciezki(ids: set[str], plik: Path) -> None:
    """Każdy przepis zbioru ma w `akty/` swój tekst, inaczej nie ma skąd czytać jego treści.

    `zbior-sciezki.tsv` zapisuje wiersz także dla przepisu bez przyjętego miejsca, więc pusty `nowy_plik`
    to brak tekstu, a nie poprawna ścieżka.
    """
    if not plik.is_file():
        raise ValueError(f"brak {plik}: najpierw zapisz zbior-sciezki.tsv poleceniem przepisz_sciezki")
    miejsca = {r["id"]: r["nowy_plik"] for r in _czytaj_tsv(plik)}
    brak = sorted(ids - miejsca.keys())
    if brak:
        raise ValueError(f"brak ścieżki do tekstu dla {len(brak)} wierszy, np. {brak[0]}")
    bez_pliku = sorted(i for i in ids if not miejsca[i] or not (plik.parent / miejsca[i]).is_file())
    if bez_pliku:
        raise ValueError(f"brak pliku tekstu dla {len(bez_pliku)} wierszy, np. {bez_pliku[0]}")


def paczka_toru(tor: str) -> str:
    try:
        return TOR_NA_PACZKE[tor]
    except KeyError:
        raise ValueError(f"tor {tor!r} nie ma paczki w TOR_NA_PACZKE") from None


def _artykuly(tekst: str) -> set[str]:
    return set(_ARTYKUL.findall(tekst))


def _w_klasie_e(w: WierszZbioru) -> bool:
    # Zmiany w 2027 bez słowa „brak” na początku są do sprawdzenia, także gdy nie mają treści.
    zmiany = w.zmiany_2027.lower()
    if not zmiany.startswith("brak"):
        return True
    if any(fraza in zmiany for fraza in _FRAZY_NIESPRAWDZONE):
        return True
    return not _artykuly(zmiany) <= _artykuly(w.jednostka)


def _bez_cytatu(cytat: str) -> bool:
    czysty = cytat.strip()
    return czysty in ("", "nd") or "…" in czysty or "..." in czysty


def _jedna_liczba_z_miara(wartosc: str) -> bool:
    liczby = list(_LICZBA.finditer(wartosc))
    if len(liczby) != 1:
        return False
    return wartosc[liczby[0].end():].strip() != ""


def klasa(w: WierszZbioru, cytat: str) -> str:
    """Pierwsza pasująca klasa z A do J. Kolejność jest częścią zasady, bo klasy się nie wykluczają."""
    if w.akt_eli == "nd":
        return "A"
    if w.prawo != "potwierdzone" or w.poprawka_prawo not in ("", "nd"):
        return "B"
    if _AKT.fullmatch(w.akt_eli) is None:
        return "C"
    if JEDNOSTKA.fullmatch(w.jednostka) is None:
        return "D"
    if _w_klasie_e(w):
        return "E"
    if _bez_cytatu(cytat):
        return "F"
    if w.rodzaj in ("WARUNEK", "OBOWIAZEK"):
        return "G"
    if w.rodzaj == "LICZBA":
        return "H" if _jedna_liczba_z_miara(w.wartosc) else "I"
    if w.rodzaj == "TERMIN":
        return "J"
    raise ValueError(f"nieznany rodzaj {w.rodzaj!r} w {w.id}")


def klasy_wierszy(
    zbior: tuple[WierszZbioru, ...], tory: dict[str, WierszToru]
) -> dict[str, str]:
    wynik: dict[str, str] = {}
    for w in zbior:
        tor = tory.get(w.id)
        if tor is None:
            raise ValueError(f"brak toru dla {w.id}")
        wynik[w.id] = klasa(w, tor.cytat_eli)
    return wynik


def dzien_z_okna(okno: str) -> date | None:
    """Dzień stanu prawnego z okna toru albo `None`, gdy okno go nie podaje."""
    znaleziony = _STAN_PRAWNY.search(okno)
    return None if znaleziony is None else date.fromisoformat(znaleziony.group(1))


def wykaz_stanow(plik: Path) -> dict[str, date]:
    """Stan prawny tekstów z akty.toml po `eli_tekstu`. Tekst bez `stan_prawny` nie wchodzi do wyniku."""
    with plik.open("rb") as f:
        dane = tomllib.load(f)
    wynik: dict[str, date] = {}
    for akt in dane.get("akt", []):
        for tekst in akt.get("tekst", []):
            if "stan_prawny" in tekst:
                wynik[tekst["eli_tekstu"]] = tekst["stan_prawny"]
    return wynik


def _toml_tekst(tekst: str) -> str:
    # Ucieczki w napisie JSON pokrywają się z ucieczkami podstawowego napisu TOML.
    return json.dumps(tekst, ensure_ascii=False)


def zapisz_kandydatow(
    zbior: tuple[WierszZbioru, ...],
    tory: dict[str, WierszToru],
    klasy: dict[str, str],
    katalog: Path,
    stany: Mapping[str, date],
) -> tuple[Path, ...]:
    """Kandydat nie wchodzi do programu: klucz zostaje pusty, a moduł nieustawiony.

    Dzień stanu bierze się z okna toru, a gdy go brak, z `stan_prawny` tekstu w `stany` (akty.toml).
    Tekst to `tekst_jednolity` toru, a „bez t.j.” oznacza sam akt. Każda inna wartość zatrzymuje zapis,
    tak samo jak kandydat bez dnia w obu źródłach: nic nie powstaje, a jeden błąd wymienia wszystkie
    takie identyfikatory.
    """
    grupy: dict[str, list[str]] = {}
    bez_dnia: list[str] = []
    zly_tekst: list[str] = []
    for w in zbior:
        if klasy[w.id] not in ("H", "J"):
            continue
        tor = tory[w.id]
        if _AKT.fullmatch(tor.tekst_jednolity):
            tekst = tor.tekst_jednolity
        elif tor.tekst_jednolity == BEZ_TJ:
            tekst = w.akt_eli
        else:
            zly_tekst.append(f"{w.id} ({tor.tekst_jednolity!r})")
            continue
        dzien = dzien_z_okna(tor.okno) or stany.get(tekst)
        if dzien is None:
            bez_dnia.append(w.id)
            continue
        blok = "\n".join(
            [
                "[[kandydat]]",
                f"id = {_toml_tekst(w.id)}",
                'modul = ""',
                f"eli = {_toml_tekst(w.akt_eli)}",
                f"jednostka = {_toml_tekst(w.jednostka)}",
                'klucz = ""',
                'od_rodzaj = "znany_od"',
                f"od = {dzien.isoformat()}",
                f"odczytano_z = {_toml_tekst(tekst)}",
                "",
            ]
        )
        grupy.setdefault(paczka_toru(w.tor), []).append(blok)
    if zly_tekst:
        raise ValueError(
            f"kandydaci z nieznanym tekstem jednolitym ({len(zly_tekst)}): " + ", ".join(sorted(zly_tekst))
        )
    if bez_dnia:
        raise ValueError(
            f"kandydaci bez dnia stanu prawnego (brak w oknie toru i w akty.toml, {len(bez_dnia)}): "
            + ", ".join(sorted(bez_dnia))
        )
    katalog.mkdir(parents=True, exist_ok=True)
    zapisane: list[Path] = []
    for paczka, bloki in sorted(grupy.items()):
        plik = katalog / f"{paczka}.toml"
        with plik.open("w", encoding="utf-8", newline="") as f:
            f.write("\n".join(bloki))
        zapisane.append(plik)
    return tuple(zapisane)


def _cel(tekst: str) -> tuple[str, ...] | None:
    """Lista kluczy z losu. Klucz bez modułu bierze moduł poprzedniego, bo tak pisze plik losów.

    Zwraca `None`, gdy któryś klucz nie ma modułu z zamkniętej listy.
    """
    bez_nawiasow = re.sub(r"\([^)]*\)", "", tekst)
    czesci = [c.strip() for c in bez_nawiasow.split(",") if c.strip()]
    if not czesci:
        return None
    wynik: list[str] = []
    modul: str | None = None
    for czesc in czesci:
        if "." in czesc:
            modul = czesc.split(".")[0]
            wynik.append(czesc)
        elif modul is not None:
            wynik.append(f"{modul}.{czesc}")
        else:
            return None
    if not all(_KLUCZ.fullmatch(k) and k.split(".")[0] in MODULY for k in wynik):
        return None
    return tuple(wynik)


BRAK_UZASADNIENIA = "brak uzasadnienia w pliku losów"
#: Wartość `tekst_jednolity` toru, która oznacza akt bazowy zamiast tekstu jednolitego.
BEZ_TJ = "bez t.j."


def _modul_wiersza(krok: str, paczka: str) -> str:
    """Moduł, który przejmie wiersz. Liczy go numer kroku `N05-…`, a gdy krok go nie ma, część planu w nazwie paczki.

    Pusty wynik znaczy, że ta część planu nie ma modułu w liście.
    """
    numer = re.match(r"N(\d{2})-", krok) or re.match(r"N(\d{2})-", paczka)
    if numer is None:
        return ""
    return MODUL_NUMERU.get(f"N{numer.group(1)}", "")


def _modul_czekajacego(id_: str, paczka: str, krok: str) -> str:
    """Moduł wiersza `czeka` z kroku albo z paczki. Pusty wynik to błąd: każdy czekający fakt ma właściciela."""
    modul = _modul_wiersza(krok, paczka)
    if not modul:
        raise ValueError(f"wiersz {id_} czeka bez modułu (krok {krok!r}, paczka {paczka}); dodaj wpis RECZNE z modułem")
    return modul


def _czeka(w: WierszZbioru, paczka: str, klasa_: str, x: WierszLosu, powod: str) -> WierszPokrycia:
    uwaga = "; ".join(
        czesc
        for czesc in (
            f"los w pliku paczki: {x.los}",
            f"krok {x.krok}" if x.krok else "",
            powod.strip() or BRAK_UZASADNIENIA,
        )
        if czesc
    )
    modul = _modul_czekajacego(w.id, paczka, x.krok)
    return WierszPokrycia(w.id, paczka, klasa_, modul, "czeka", "", _jedno_pole(uwaga))


def _wiersz_recznego(
    w: WierszZbioru, paczka: str, klasa_: str, reczne: Recznie
) -> WierszPokrycia:
    for klucz in reczne.cel:
        if _KLUCZ.fullmatch(klucz) is None or klucz.split(".")[0] not in MODULY:
            raise ValueError(f"ręczny klucz {klucz!r} dla {w.id} nie ma modułu z listy")
    if reczne.cel:
        if reczne.modul:
            raise ValueError(f"ręczny wpis {w.id} ma cel i moduł; moduł bierze się z celu")
        moduly = {k.split(".")[0] for k in reczne.cel}
        modul = moduly.pop() if len(moduly) == 1 else ""
    else:
        if reczne.modul not in MODULY:
            raise ValueError(f"ręczny wpis {w.id} bez celu nie ma modułu z listy: {reczne.modul!r}")
        modul = reczne.modul
    return WierszPokrycia(
        w.id, paczka, klasa_, modul, reczne.los, ";".join(reczne.cel), _jedno_pole(reczne.uwaga)
    )


def _wiersz_pokrycia(
    w: WierszZbioru, klasa_: str, losy: tuple[WierszLosu, ...]
) -> WierszPokrycia:
    paczka = paczka_toru(w.tor)
    reczne = RECZNE.get(w.id)
    if reczne is not None:
        return _wiersz_recznego(w, paczka, klasa_, reczne)
    kandydaci = [x for x in losy if x.paczka == paczka] or list(losy)
    if not kandydaci:
        raise ValueError(f"brak losu dla {w.id}")
    rozne = {(x.los, x.klucz, x.krok, x.powod) for x in kandydaci}
    if len(rozne) > 1:
        opisy = sorted(f"{x.paczka}: {x.los}, {x.klucz}" for x in kandydaci)
        uwaga = "rozbieżne wiersze losów: " + " | ".join(opisy)
        modul = _modul_czekajacego(w.id, paczka, kandydaci[0].krok)
        return WierszPokrycia(w.id, paczka, klasa_, modul, "czeka", "", _jedno_pole(uwaga))
    x = kandydaci[0]
    los = LOS_Z_PLIKU.get(x.los)
    if los in ("fakt", "regula", "operacja"):
        cel = _cel(x.klucz)
        if cel is not None:
            moduly = {k.split(".")[0] for k in cel}
            modul = moduly.pop() if len(moduly) == 1 else ""
            return WierszPokrycia(
                w.id, paczka, klasa_, modul, los, ";".join(cel), _jedno_pole(x.powod) or BRAK_UZASADNIENIA
            )
        # Klucz bez celu zostaje `czeka`, a uwaga mówi, który klucz odrzucono, bo sam wiersz tego nie pokaże.
        odrzucenie = (
            "brak klucza w pliku losów"
            if not x.klucz.strip()
            else f"klucz {x.klucz!r} odrzucony, nie ma modułu z listy"
        )
        return _czeka(w, paczka, klasa_, x, "; ".join(c for c in (odrzucenie, x.powod.strip()) if c))
    if los == "poza" and x.powod.strip():
        return WierszPokrycia(w.id, paczka, klasa_, "", "poza", "", _jedno_pole(x.powod))
    return _czeka(w, paczka, klasa_, x, x.powod)


def pokrycie(
    zbior: tuple[WierszZbioru, ...],
    klasy: dict[str, str],
    losy: dict[str, tuple[WierszLosu, ...]],
) -> tuple[WierszPokrycia, ...]:
    wiersze: list[WierszPokrycia] = []
    for w in zbior:
        wiersz = _wiersz_pokrycia(w, klasy[w.id], losy.get(w.id, ()))
        wiersze.append(wiersz)
    return tuple(wiersze)


def zapisz_pokrycie(wiersze: tuple[WierszPokrycia, ...], plik: Path = POKRYCIE) -> None:
    plik.parent.mkdir(parents=True, exist_ok=True)
    with plik.open("w", encoding="utf-8", newline="") as f:
        f.write("\t".join(NAGLOWEK_POKRYCIA) + "\n")
        for w in wiersze:
            pola = (w.id, w.paczka, w.klasa, w.modul, w.los, w.cel, w.uwaga)
            f.write("\t".join(_jedno_pole(p) for p in pola) + "\n")


def _katalog_aktow() -> Path | None:
    """Katalog tekstów aktów z `ELICZYDLO_AKTY_ELI`. Brak albo pusta wartość to `None`."""
    wartosc = os.environ.get(ZMIENNA_KATALOGU, "").strip()
    return Path(wartosc) if wartosc else None


def _czytaj_argumenty(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Zamiana wierszy zbioru przepisów.")
    polecenia = parser.add_subparsers(dest="polecenie", required=True)
    wspolne = argparse.ArgumentParser(add_help=False)
    wspolne.add_argument("--zbior", type=Path, required=True, help="plik ZBIOR.tsv")
    wspolne.add_argument("--tory", type=Path, required=True, help="katalog z torami")
    polecenia.add_parser("klasy", parents=[wspolne], help="liczy podział na klasy A do J")
    kandydaci = polecenia.add_parser("kandydaci", parents=[wspolne], help="zapisuje kandydatów akt z klas H i J")
    kandydaci.add_argument("--katalog", type=Path, required=True)
    pokrycie_p = polecenia.add_parser("pokrycie", parents=[wspolne], help="zapisuje tabelę pokrycia")
    pokrycie_p.add_argument("--losy", type=Path, required=True, help="katalog z plikami *.losy.tsv")
    pokrycie_p.add_argument("--plik", type=Path, default=POKRYCIE)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _czytaj_argumenty(argv)
    zbior = wczytaj_zbior(args.zbior)
    tory = wczytaj_tory(args.tory)
    klasy = klasy_wierszy(zbior, tory)
    if args.polecenie == "klasy":
        licznik = Counter(klasy.values())
        for litera in KLASY:
            print(f"{litera} {licznik.get(litera, 0)}")
        print(f"suma {sum(licznik.values())}")
        return 0
    if args.polecenie == "kandydaci":
        try:
            zapisane = zapisz_kandydatow(zbior, tory, klasy, args.katalog, wykaz_stanow(AKTY_PLIK))
        except ValueError as blad:
            print(blad, file=sys.stderr)
            return 1
        print(f"zapisano {len(zapisane)} plików kandydatów")
        return 0
    katalog_aktow = _katalog_aktow()
    if katalog_aktow is None:
        print(f"brak {ZMIENNA_KATALOGU}: ustaw katalog tekstów aktów", file=sys.stderr)
        return 2
    sprawdz_sciezki({w.id for w in zbior}, katalog_aktow / "zbior-sciezki.tsv")
    zapisz_pokrycie(pokrycie(zbior, klasy, wczytaj_losy(args.losy)), args.plik)
    print(f"zapisano {len(zbior)} wierszy pokrycia")
    return 0


if __name__ == "__main__":
    sys.exit(main())
