"""Czujka zmian przepisów ważnych dla programu: nowelizacje aktów bazowych,
rozporządzenia i obwieszczenia z frazami z naszej listy, komunikaty GUS i ZUS
oraz wydania API KSeF.

    python3 scripts/sprawdz_przepisy.py [--zglos] [--od RRRR-MM-DDTHH:MM:SS]

Źródła i filtry:

1. ELI Sejmu, zmiany deltowo: `changes/acts?since=...` od ostatnich dni (bieg
   dwa razy w tygodniu, więc okno `OKNO_DNI` nakrywa przerwę między biegami).
   Zgłoszenie dostaje akt, który zmienia akt bazowy z `AKTY_BAZOWE`, ogłasza
   jego tekst jednolity albo sam jest aktem bazowym. Parametr `since` wymaga
   pełnego znacznika czasu: sama data zwraca HTTP 400. Odpowiedź jest czytana
   strona po stronie (`limit` i `offset` aż do `totalCount`), bo jedna strona
   nie nakrywa tygodnia zmian; przerwana strona albo rejestr podający więcej
   zmian niż przeczytane to ostrzeżenie, bo bieg byłby niepełny. Powtórzone
   wpisy składają się w jedno zgłoszenie na akt zmieniający. Dotknięcie aktu
   bazowego liczy się, gdy data wejścia w życie zmiany nie jest sprzed
   początku okna: rejestr podbija metadane dawno obowiązujących nowelizacji i
   takie podbicia wracałyby bieg po biegu. Status poza `STATUSY_ZGLOSZENIA`
   (akty uchylone, objęte tekstem jednolitym, wygasłe) daje pominięcie: te
   wpisy zalałyby zgłoszenia.
2. ELI Sejmu, wyszukiwanie po tytułach: frazy z `FRAZY_TYTULOW` (obwieszczenie
   o kwocie składki zdrowotnej, rozporządzenie o minimalnym wynagrodzeniu,
   odsetki za zwłokę). Wyszukiwarka zwraca pozycje od najnowszych, więc nowy
   akt wchodzi na pierwszą stronę; pozycja spoza listy `znane` frazy jest
   nowa. Szczegóły nowego aktu (podstawa prawna z artykułem) dochodzą z
   końcówki `acts/{ELI}`; nieudane pobranie szczegółów daje ostrzeżenie i nie
   kasuje zgłoszenia, bo wynik wyszukiwania wystarcza do jego treści.
3. Kanały RSS GUS i ZUS po frazach w tytułach (`SLOWA_GUS`, `SLOWA_ZUS`),
   tylko pozycje publikowane od początku okna; opisy pozycji bywają puste,
   więc filtr działa po tytule. Kanały trzymają wpisy tygodniami, więc bez
   okna ten sam komunikat wracałby bieg po biegu; pozycja bez czytelnej daty
   zostaje, bo nie da się udowodnić, że jest stara.
4. Wydania repozytorium CIRFMF/ksef-api: wydanie opublikowane (`published_at`)
   od początku okna daje zgłoszenie; szkice, wersje wstępne i starsze wydania
   są pomijane. Źródło podaje datę publikacji, więc czujka nie trzyma listy
   znanych tagów w kodzie: lista wymaga commita po każdym wydaniu, a zaległa
   zalała zgłoszeniami wszystkie wydania naraz. Schematy XSD i kontrakt
   OpenAPI KSeF pilnują pozostałe czujki, tu idzie tylko komunikat o
   wdrożeniu (harmonogram środowisk, certyfikaty).

Obwieszczenia o tekstach jednolitych aktów bazowych wpadają przez punkt 1
(odnośnik „Tekst jednolity dla aktu”), więc osobne frazy wyszukiwania dla
tekstów jednolitych byłyby drugim źródłem tego samego sygnału.

Czego czujka nie robi: nie czyta stron HTML gov.pl, podatki.gov.pl i zus.pl
(to źródła komunikatów technicznych, nie przepisów), nie czyta EUR-Lex (zmiany
dyrektywy VAT i tak przychodzą przez ustawę o VAT w ELI) i nie zgaduje. Źródło,
którego nie da się odczytać, daje ostrzeżenie w logu, nigdy zgłoszenie, a kod
wyjścia 1: bieg z ostrzeżeniem jest czerwony, bo nie był pełnym sprawdzeniem.
Ustalenie wartości i decyzja zostają przy człowieku: czujka tylko przywołuje
akt, klucze rejestru reguł i to, co zrobić.

`AKTY_BAZOWE` i `FRAZY_TYTULOW` to wspólny rejestr danych dla przyszłego
monitoringu w programie; identyfikatory ELI pochodzą z zapytań do API ELI
zapisanych w `src/tests/dane/czujka_przepisy/eli-akty-bazowe-weryfikacja.json`.
Workflow czujki nie instaluje pakietu programu, więc dane leżą w tym skrypcie,
a nie w module programu.
"""

from __future__ import annotations

import argparse
import email.utils
import json
import os
import sys
import urllib.parse
import xml.etree.ElementTree as drzewo_xml
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _czujka import BladZrodla, Pobieracz, Raport, Zmiana, pobierz, tekst, wypisz, zglos  # noqa: E402

# --- ELI Sejmu ---


@dataclass(frozen=True)
class AktBazowy:
    """Akt, którego zmiana może dotknąć wartości liczone przez program."""

    nazwa: str
    #: Klucze `src/eliczydlo/podatki/rejestr_regul.py`, których dotyka ten akt.
    klucze: tuple[str, ...] = ()


#: Identyfikatory potwierdzone zapytaniami do API ELI (plik
#: `src/tests/dane/czujka_przepisy/eli-akty-bazowe-weryfikacja.json`); akt bez
#: potwierdzenia nie ma prawa tu wejść. Prawo przedsiębiorców, minimalne
#: wynagrodzenie i odsetki są tu jako akty bazowe rozporządzeń, nie ustaw.
AKTY_BAZOWE: Mapping[str, AktBazowy] = {
    "DU/1991/350": AktBazowy(
        "ustawa o podatku dochodowym od osób fizycznych",
        (
            "pit_liniowy_stawka",
            "pit_skala_stawka_i",
            "pit_skala_stawka_ii",
            "pit_skala_prog",
            "pit_skala_kwota_zmniejszajaca_roczna",
            "pit_danina_solidarnosciowa_prog",
            "pit_danina_solidarnosciowa_stawka",
        ),
    ),
    "DU/2004/535": AktBazowy("ustawa o podatku od towarów i usług", ("limit_zwolnienia_vat_art113",)),
    # Próg odsetek z art. 23 ust. 1a i wskaźniki s.u.s. nie mają własnych kluczy.
    "DU/1998/887": AktBazowy("ustawa o systemie ubezpieczeń społecznych"),
    "DU/2004/2135": AktBazowy(
        "ustawa o świadczeniach opieki zdrowotnej finansowanych ze środków publicznych",
        (
            "skladka_zdrowotna_stawka",
            "skladka_zdrowotna_stawka_ogolna",
            "skladka_zdrowotna_minimum",
            "podstawa_minimalna_skladki_zdrowotnej",
        ),
    ),
    "DU/1992/86": AktBazowy("ustawa o podatku dochodowym od osób prawnych", ("cit_stawka_podstawowa", "cit_stawka_obnizona")),
    # Terminy, odsetki i zaokrąglenia (art. 63) nie mają kluczy w rejestrze reguł.
    "DU/1997/926": AktBazowy("ustawa - Ordynacja podatkowa"),
    # Progi ryczałtu nie mają kluczy w rejestrze reguł.
    "DU/1998/930": AktBazowy("ustawa o zryczałtowanym podatku dochodowym od niektórych przychodów osiąganych przez osoby fizyczne"),
    # Terminy sprawozdania i zamknięcia roku nie mają kluczy w rejestrze reguł.
    "DU/1994/591": AktBazowy("ustawa o rachunkowości"),
    "DU/2018/646": AktBazowy("ustawa - Prawo przedsiębiorców", ("ulga_na_start_limit_miesiecy",)),
    # Ustawa ramowa: wartości przychodzą z rozporządzeń pod jej podstawą.
    "DU/2002/1679": AktBazowy("ustawa o minimalnym wynagrodzeniu za pracę"),
    "DU/2005/1373": AktBazowy("rozporządzenie w sprawie naliczania odsetek za zwłokę oraz opłaty prolongacyjnej"),
}

#: Statusy w rejestrze ELI, przy których akt daje zgłoszenie; reszta (uchylony,
#: objęty tekstem jednolitym, wygasły) to pominięcie z dopiskiem w logu.
STATUSY_ZGLOSZENIA = frozenset({"obowiązujący", "akt jednorazowy", "bez statusu"})
#: Odnośniki metadanych ELI, których trafienie na akt bazowy znaczy zmianę.
KLUCZE_ODNOSNIKOW = ("Akty zmienione", "Tekst jednolity dla aktu")


@dataclass(frozen=True)
class FrazaTytulow:
    """Fraza tytułu u źródła i akty z tej rodziny, które program już obejrział."""

    fraza: str
    opis: str
    znane: frozenset[str]


#: Trafienia wyszukiwarki ELI liczone od pierwszej strony wyników (najnowsze
#: na górze), więc nowy akt zawsze na niej wyląduje; lista `znane` obejmuje
#: strony pierwsze próbek i starsze pozycje z tych stron.
FRAZY_TYTULOW: Sequence[FrazaTytulow] = (
    FrazaTytulow(
        "kwoty składki na ubezpieczenie zdrowotne",
        "obwieszczenie MF o wysokości kwoty składki zdrowotnej odliczanej od dochodu "
        "(klucz `skladka_zdrowotna_limit_odliczenia_roczny`)",
        frozenset({"MP/2022/1238", "MP/2023/1456", "MP/2024/1084", "MP/2025/1274"}),
    ),
    FrazaTytulow(
        "minimalnego wynagrodzenia",
        "rozporządzenie RM o minimalnym wynagrodzeniu i stawce godzinowej oraz nowelizacje "
        "ustawy ramowej (klucze `minimalne_wynagrodzenie`, `podstawa_minimalna_skladki_zdrowotnej`)",
        frozenset(
            {
                "DU/2017/1747",
                "DU/2018/1794",
                "DU/2019/1778",
                "DU/2020/1596",
                "DU/2021/1690",
                "DU/2022/1952",
                "DU/2023/1893",
                "DU/2024/1362",
                "DU/2025/1242",
            }
        ),
    ),
    FrazaTytulow(
        "odsetek za zwłokę",
        "rozporządzenie MF o naliczaniu odsetek za zwłokę, jego nowelizacje i teksty jednolite "
        "(stawka odsetek na wydruku zaliczki)",
        frozenset({"DU/2015/2233", "DU/2020/728", "DU/2020/916", "DU/2021/703", "DU/2026/1228"}),
    ),
    FrazaTytulow(
        "stawki odsetek za zwłokę od zaległości podatkowych",
        "obwieszczenie MF o stawce odsetek za zwłokę (M.P., art. 56d Ordynacji), "
        "stawka w `ODSETKI_ZA_ZWLOKE_STAWKA`; nowe obwieszczenie zmienia stawkę od dnia zmiany stopy lombardowej",
        frozenset({"MP/2025/950", "MP/2025/1105", "MP/2025/1208", "MP/2025/1252", "MP/2026/269"}),
    ),
)

ADRES_ZMIAN = "https://api.sejm.gov.pl/eli/changes/acts"
ADRES_SZUKANIA = "https://api.sejm.gov.pl/eli/acts/search"
ADRES_AKTU = "https://api.sejm.gov.pl/eli/acts"
#: Okno delty w dniach: biegi dwa razy w tygodniu, więc zapas na jeden opuszczony bieg.
OKNO_DNI = 9
#: Żądany rozmiar strony zmian ELI.
GRANICA_STRONY = 200
#: Granica stron zmian ELI w jednym biegu; przy tym rozmiarze strony to zapas
#: wielokrotnie większy od tygodnia wpisów, a przekroczenie to awaria źródła.
MAX_STRON_ZMIAN = 10


def od_domyslny(dzisiaj: datetime | None = None) -> str:
    """Znacznik czasu `since` dla bieżącego biegu, w pełnym formacie wymaganym przez ELI."""
    moment = dzisiaj or datetime.now(timezone.utc)
    return (moment - timedelta(days=OKNO_DNI)).strftime("%Y-%m-%dT00:00:00")


def adres_zmian(od: str, limit: int = GRANICA_STRONY, offset: int = 0) -> str:
    """Adres strony zmian ELI; `offset` przesuwa po kolejnych stronach odpowiedzi."""
    return f"{ADRES_ZMIAN}?{urllib.parse.urlencode({'since': od, 'limit': str(limit), 'offset': str(offset)})}"


def adres_szukania(fraza: str) -> str:
    """Adres wyszukiwania ELI; fraza w cudzysłowie, bo bez niego wyszukiwarka traktuje ją luźno."""
    return f"{ADRES_SZUKANIA}?{urllib.parse.urlencode({'title': f'\"{fraza}\"', 'limit': '5'})}"


def adres_szczegolow(eli: str) -> str:
    return f"{ADRES_AKTU}/{eli}"


# --- RSS GUS i ZUS ---

ADRES_RSS_GUS = "https://stat.gov.pl/rss/pl/5463/11.xml"
ADRESY_RSS_ZUS: Sequence[tuple[str, str]] = (
    ("https://www.zus.pl/o-zus/aktualnosci/-/asset_publisher/aktualnosci/rss", "aktualności"),
    ("https://www.zus.pl/o-zus/komunikaty/komunikaty-techniczne/-/asset_publisher/komunikaty-techniczne/rss", "komunikaty techniczne"),
    ("https://www.zus.pl/baza-wiedzy/biezace-wyjasnienia-komorek-merytorycznych/-/asset_publisher/biezace-wyjasnienia-komorek-merytorycznych/rss", "bieżące wyjaśnienia"),
)
#: Frazy tytułów: przeciętne wynagrodzenie napędza sufit ryczałtu i podstawę
#: zdrowotnej przy linii; ZUS ogłasza podstawę wymiaru składki zdrowotnej.
SLOWA_GUS: Sequence[str] = ("wynagrodzenia w sektorze przedsiębiorstw", "przeciętnego wynagrodzenia w")
SLOWA_ZUS: Sequence[str] = ("podstawa wymiaru", "składka zdrowotna", "wskaźniki i kwoty")

# --- Wydania API KSeF ---

ADRES_RELEASEY_KSEF = "https://api.github.com/repos/CIRFMF/ksef-api/releases?per_page=30"
#: Maksymalna długość cytatu treści wydania.
GRANICA_TRESCI_WYDANIA = 4000


# --- Zmiany ELI ---


def klucze_aktu(akt: AktBazowy) -> str:
    return ", ".join(f"`{klucz}`" for klucz in akt.klucze) if akt.klucze else "brak kluczy w rejestrze reguł"


def dotkniecia_aktu_bazowego(referencje: object, akty: Mapping[str, AktBazowy], od: str) -> list[str]:
    """Wiersze o aktach bazowych dotkniętych przez akt, z odnośników metadanych ELI.

    Dotknięcie liczy się, gdy data wejścia w życie zmiany nie jest sprzed
    początku okna `od`; dotknięcie bez daty zostaje, bo nie da się udowodnić,
    że jest stare. Porównanie po dziesięciu znakach porównuje same daty:
    znacznik `od` ma godzinę, odnośnik ELI tylko dzień.
    """
    if not isinstance(referencje, dict):
        return []
    wiersze: list[str] = []
    for klucz in KLUCZE_ODNOSNIKOW:
        grupa = referencje.get(klucz)
        if not isinstance(grupa, list):
            continue
        for odnosnik in grupa:
            if not isinstance(odnosnik, dict):
                continue
            eli = str(odnosnik.get("id", ""))
            akt = akty.get(eli)
            if akt is None:
                continue
            data = odnosnik.get("date")
            if isinstance(data, str) and data[:10] < od[:10]:
                continue
            kiedy = f" od {data}" if data else ""
            rodzaj = "zmienia" if klucz == "Akty zmienione" else "ogłasza tekst jednolity"
            wiersze.append(f"- {akt.nazwa} (`{eli}`): {rodzaj}{kiedy}; klucze rejestru: {klucze_aktu(akt)}")
    return wiersze


def tresc_zmiany_eli(pozycja: dict, dotknie: list[str]) -> str:
    eli = str(pozycja.get("ELI", ""))
    linie = [
        f"Rejestr zmian ELI Sejmu przyniósł akt, który dotyka aktów bazowych programu: {pozycja.get('title', '(bez tytułu)')}",
        "",
        f"Adres: {pozycja.get('displayAddress', eli)} ({eli})",
        f"Status: {pozycja.get('status', 'nieznany')}. Typ: {pozycja.get('type', 'nieznany')}.",
        f"Ogłoszenie: {pozycja.get('promulgation', '?')}, wpis w rejestrze zmian: {pozycja.get('changeDate', '?')}.",
        f"Wejście w życie: {pozycja.get('entryIntoForce', 'brak danych')}.",
        "",
        "Dotknięte akty bazowe:",
        *dotknie,
        "",
        f"Dokument: {adres_szczegolow(eli)}/text.pdf, metadane: {adres_szczegolow(eli)}",
        "",
        "Co zrobić: porównać przepis z rejestrem reguł (`src/eliczydlo/podatki/rejestr_regul.py`) "
        "i modułami wskazanymi przy kluczach, uaktualnić wartości, jeśli akt je zmienia, a po przyjęciu "
        "zmiany zamknąć zgłoszenie. Otwarte zgłoszenie blokuje duplikaty, a akt wypada z okna "
        f"{OKNO_DNI} dni od wpisu w rejestrze zmian, więc zamknięte nie wraca.",
    ]
    return "\n".join(linie)


def sprawdz_zmiany_eli(raport: Raport, pobierz: Pobieracz, *, od: str, akty: Mapping[str, AktBazowy] = AKTY_BAZOWE) -> None:
    """Zgłasza akty z delty ELI, które zmieniają albo ogłaszają akt bazowy, albo nim są.

    Strony zmian czyta do końca wskazanego przez `totalCount`; przerwana
    strona, śmieciowy JSON albo rejestr podający więcej zmian niż przeczytane
    to ostrzeżenie, bo bieg nie był pełny. Powtórzone wpisy składają się w
    jedno zgłoszenie na akt zmieniający.
    """
    pozycje: list[dict] = []
    wstrzymanie: str | None = None
    offset = 0
    for _ in range(MAX_STRON_ZMIAN):
        try:
            odpowiedz = json.loads(tekst(pobierz(adres_zmian(od, offset=offset))))
        except BladZrodla as blad:
            wstrzymanie = f"nie udało się pobrać strony od {offset}. zmiany ({blad})"
            break
        except ValueError as blad:
            wstrzymanie = f"strona od {offset}. zmiany nie jest dokumentem JSON ({blad})"
            break
        pozycje_strony = odpowiedz.get("items") if isinstance(odpowiedz, dict) else None
        if not isinstance(pozycje_strony, list):
            wstrzymanie = f"strona od {offset}. zmiany nie ma listy `items` (układ odpowiedzi mógł się zmienić)"
            break
        pozycje.extend(pozycja for pozycja in pozycje_strony if isinstance(pozycja, dict))
        offset += len(pozycje_strony)
        calosc = odpowiedz.get("totalCount")
        if not isinstance(calosc, int):
            calosc = None
        if calosc is not None and offset >= calosc:
            break
        if not pozycje_strony:
            wstrzymanie = "rejestr podaje więcej zmian, ale strona jest pusta"
            break
        if calosc is None and len(pozycje_strony) < GRANICA_STRONY:
            break
    else:
        wstrzymanie = f"przerwano po {MAX_STRON_ZMIAN} stronach ({len(pozycje)} zmian), rejestr podaje więcej"
    if wstrzymanie is not None:
        if not pozycje:
            raport.ostrzezenia.append(f"pominięto zmiany ELI: {wstrzymanie}")
            return
        raport.ostrzezenia.append(f"zmiany ELI: wczytano {len(pozycje)} zmian, ale nie do końca ({wstrzymanie})")
    widziane: set[str] = set()
    powtorzone = 0
    zgloszone = 0
    for pozycja in pozycje:
        eli = str(pozycja.get("ELI", ""))
        display = str(pozycja.get("displayAddress", eli or "?"))
        if eli in widziane:
            powtorzone += 1
            continue
        widziane.add(eli)
        status = str(pozycja.get("status", ""))
        dotknie = dotkniecia_aktu_bazowego(pozycja.get("references"), akty, od)
        if eli in akty:
            dotknie.append(
                f"- {akty[eli].nazwa} (`{eli}`): metadane samego aktu bazowego zmieniły się u źródła (status: {status})"
            )
        if not dotknie:
            continue
        if eli not in akty and status not in STATUSY_ZGLOSZENIA:
            raport.sprawdzone.append(
                f"zmiany ELI: pominięto {display} (status {status!r}); dotyka aktów bazowych, ale sam już ich nie obowiązuje"
            )
            continue
        zgloszone += 1
        raport.zmiany.append(
            Zmiana(
                zrodlo="ELI Sejmu: zmiany aktów",
                tytul=f"Przepisy: zmiana aktu pilnowanego przez program — {display} ({eli})",
                tresc=tresc_zmiany_eli(pozycja, dotknie),
            )
        )
    if powtorzone:
        raport.sprawdzone.append(
            f"zmiany ELI: pominięto {powtorzone} powtórzonych wpisów (jedno zgłoszenie na akt zmieniający)"
        )
    raport.sprawdzone.append(f"zmiany ELI od {od}: {len(pozycje)} zmian, {zgloszone} dotyka aktów bazowych")


# --- Tytuły ELI ---


def wiersze_podstawy(referencje: object) -> list[str]:
    """Wiersze „podstawa prawna” z odnośników metadanych, najpierw z artykułem."""
    if not isinstance(referencje, dict):
        return ["- brak odnośnika do podstawy prawnej w metadanych"]
    wiersze: list[str] = []
    z_art = referencje.get("Podstawa prawna z art.")
    if isinstance(z_art, list):
        wiersze.extend(
            f"- {odnosnik.get('art', '?')} (`{odnosnik.get('id', '?')}`)"
            for odnosnik in z_art
            if isinstance(odnosnik, dict)
        )
    sama = referencje.get("Podstawa prawna")
    if isinstance(sama, list):
        wiersze.extend(f"- `{odnosnik.get('id', '?')}`" for odnosnik in sama if isinstance(odnosnik, dict) and "art" not in odnosnik)
    if not wiersze:
        wiersze.append("- brak odnośnika do podstawy prawnej w metadanych")
    return wiersze


def tresc_tytulu(pozycja: dict, fraza: FrazaTytulow, podstawa: list[str]) -> str:
    eli = str(pozycja.get("ELI", ""))
    display = str(pozycja.get("displayAddress", eli))
    linie = [
        f"ELI Sejmu zwróciło akt, którego nie ma jeszcze na liście znanych frazy „{fraza.fraza}”:",
        "",
        str(pozycja.get("title", "(bez tytułu)")),
        "",
        f"Adres: {display} ({eli}); status: {pozycja.get('status', 'nieznany')}.",
        f"Ogłoszenie: {pozycja.get('promulgation', '?')}. Wejście w życie: {pozycja.get('entryIntoForce', 'brak danych')}.",
        "",
        f"Co pilnuje ta fraza: {fraza.opis}.",
        "",
        "Podstawa prawna z metadanych:",
        *podstawa,
        "",
        f"Dokument: {adres_szczegolow(eli)}/text.pdf",
        "",
        "Co zrobić: obejrzeć akt i uaktualnić program, jeśli zmienia wartości z opisu frazy; po obejrzeniu "
        "dopisać ELI do `znane` tej frazy w `src/scripts/sprawdz_przepisy.py` i zamknąć zgłoszenie "
        "(otwarte zgłoszenie blokuje duplikaty).",
    ]
    return "\n".join(linie)


def sprawdz_tytuly_eli(raport: Raport, pobierz: Pobieracz, *, frazy: Sequence[FrazaTytulow] = FRAZY_TYTULOW) -> None:
    """Zgłasza akty z pierwszej strony wyników, których ELI nie ma na liście znanych frazy."""
    for fraza in frazy:
        try:
            odpowiedz = json.loads(tekst(pobierz(adres_szukania(fraza.fraza))))
        except BladZrodla as blad:
            raport.ostrzezenia.append(f"pominięto tytuły „{fraza.fraza}”: {blad}")
            continue
        except ValueError as blad:
            raport.ostrzezenia.append(f"pominięto tytuły „{fraza.fraza}”: odpowiedź nie jest dokumentem JSON ({blad})")
            continue
        pozycje = odpowiedz.get("items") if isinstance(odpowiedz, dict) else None
        if not isinstance(pozycje, list) or not pozycje:
            raport.ostrzezenia.append(
                f"pominięto tytuły „{fraza.fraza}”: wyszukiwarka nie zwróciła pozycji (fraza albo układ odpowiedzi mógł się zmienić)"
            )
            continue
        nowe = [pozycja for pozycja in pozycje if isinstance(pozycja, dict) and pozycja.get("ELI") not in fraza.znane]
        if not nowe:
            raport.sprawdzone.append(f"tytuły „{fraza.fraza}”: bez nowych aktów ({len(pozycje)} pozycji)")
            continue
        for pozycja in nowe:
            eli = str(pozycja.get("ELI", ""))
            try:
                szczegoly = json.loads(tekst(pobierz(adres_szczegolow(eli))))
            except (BladZrodla, ValueError) as blad:
                raport.ostrzezenia.append(
                    f"szczegóły {eli} niedostępne ({blad}); podstawę prawną wzięto z wyniku wyszukiwania"
                )
                szczegoly = pozycja
            if not isinstance(szczegoly, dict):
                szczegoly = pozycja
            raport.zmiany.append(
                Zmiana(
                    zrodlo="ELI Sejmu: wyszukiwanie po tytułach",
                    tytul=f"Przepisy: nowy akt dla frazy „{fraza.fraza}” — {pozycja.get('displayAddress', eli)} ({eli})",
                    tresc=tresc_tytulu(pozycja, fraza, wiersze_podstawy(szczegoly.get("references"))),
                )
            )


# --- Kanały RSS ---


def moment_okna(od: str) -> datetime:
    """Początek okna jako czas UTC; znaczniki `since` są bez strefy i liczone jak UTC."""
    moment = datetime.fromisoformat(od)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def pozycje_rss(bajty: bytes) -> list[tuple[str, str, datetime | None]]:
    """Trójki (tytuł, dzień, moment publikacji) z kanału RSS.

    Moment jest aware albo `None`, gdy data u źródła nie nadaje się do
    odczytu; dzień jest wtedy surowym napisem z kanału.
    """
    try:
        kanal = drzewo_xml.fromstring(bajty).find("channel")
    except drzewo_xml.ParseError as blad:
        raise BladZrodla(f"odpowiedź nie jest poprawnym XML kanału RSS ({blad})") from blad
    if kanal is None:
        raise BladZrodla("odpowiedź nie ma elementu `channel` (układ kanału mógł się zmienić)")
    wynik: list[tuple[str, str, datetime | None]] = []
    for pozycja in kanal.iter("item"):
        tytul = " ".join((pozycja.findtext("title") or "").split())
        surowa = pozycja.findtext("pubDate") or ""
        try:
            moment = email.utils.parsedate_to_datetime(surowa)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            wynik.append((tytul, moment.strftime("%Y-%m-%d"), moment))
        except (TypeError, ValueError):
            wynik.append((tytul, surowa, None))
    if not wynik:
        raise BladZrodla("kanał nie zawiera żadnej pozycji (układ kanału mógł się zmienić)")
    return wynik

def sprawdz_rss(raport: Raport, pobierz: Pobieracz, *, adres: str, nazwa: str, frazy: Sequence[str], od: str) -> None:
    """Zgłasza pozycje kanału RSS opublikowane od początku okna, których tytuł pasuje do fraz.

    Kanały trzymają wpisy tygodniami; bez okna zamknięte zgłoszenie wracałoby
    w kolejnym biegu jako powtórka. Pozycja bez czytelnej daty zostaje, bo nie
    da się udowodnić, że jest stara.
    """
    try:
        pozycje = pozycje_rss(pobierz(adres))
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"pominięto kanał {nazwa}: {blad}")
        return
    pasujace = [(tytul, dzien, moment) for tytul, dzien, moment in pozycje if any(fraza in tytul.lower() for fraza in frazy)]
    granica = moment_okna(od)
    aktualne = [(tytul, dzien, moment) for tytul, dzien, moment in pasujace if moment is None or moment >= granica]
    stare = len(pasujace) - len(aktualne)
    if stare:
        raport.sprawdzone.append(f"kanał {nazwa}: pominięto {stare} pozycje sprzed {od[:10]} (kanał trzyma starsze wpisy)")
    if not aktualne:
        if not stare:
            raport.sprawdzone.append(f"kanał {nazwa}: {len(pozycje)} pozycji, żadna nie pasuje do fraz ({', '.join(frazy)})")
        return
    for tytul, dzien, _ in aktualne:
        trafione = ", ".join(fraza for fraza in frazy if fraza in tytul.lower())
        raport.zmiany.append(
            Zmiana(
                zrodlo=f"RSS: {nazwa}",
                tytul=f"Przepisy ({nazwa}): {tytul}",
                tresc=(
                    f"Kanał {nazwa} ({adres}) przyniósł pozycję pasującą do fraz programu: {trafione}.\n\n"
                    f"Data pozycji: {dzien or 'nieznana'}. Tytuł: {tytul}\n\n"
                    "Co zrobić: obejrzeć komunikat u źródła i uaktualnić program, jeśli zmienia wartości, "
                    "którymi program liczy (podstawy wymiaru, wskaźniki, progi, kwoty składki zdrowotnej). "
                    "Zgłoszenie można zamknąć po przeglądzie; pozycja wychodzi z okna delty sama po "
                    f"{OKNO_DNI} dniach, więc zamknięte zgłoszenie nie wraca w kolejnych biegach."
                ),
            )
        )


# --- Wydania API KSeF ---


def tresc_wydania(body: object) -> str:
    if not isinstance(body, str) or not body.strip():
        return "Treść wydania nie zawiera opisu."
    opis = body.strip()
    if len(opis) > GRANICA_TRESCI_WYDANIA:
        opis = opis[:GRANICA_TRESCI_WYDANIA] + "… (obcięto; całość pod adresem wydania)"
    return "Treść wydania u źródła:\n\n" + opis


def sprawdz_releases_ksef(raport: Raport, pobierz: Pobieracz, *, od: str) -> None:
    """Zgłasza wydania API KSeF opublikowane od początku okna; szkice i wersje wstępne pomija.

    GitHub podaje `published_at` w UTC, a `od` jest znacznikiem bez strefy
    licznym jak UTC, więc porównanie po 19 znakach porównuje sam znacznik bez
    litery strefy. Wydanie bez daty zostaje, bo nie da się udowodnić, że jest
    stare; pusta odpowiedź to ostrzeżenie, bo listy wydań nigdy nie są puste.
    """
    naglowki = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        naglowki["Authorization"] = f"Bearer {token}"
    try:
        wydania = json.loads(tekst(pobierz(ADRES_RELEASEY_KSEF, naglowki)))
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"pominięto wydania KSeF: {blad}")
        return
    except ValueError as blad:
        raport.ostrzezenia.append(f"pominięto wydania KSeF: odpowiedź nie jest dokumentem JSON ({blad})")
        return
    if not isinstance(wydania, list):
        raport.ostrzezenia.append("pominięto wydania KSeF: odpowiedź nie jest listą wydań (układ odpowiedzi mógł się zmienić)")
        return
    if not wydania:
        raport.ostrzezenia.append("pominięto wydania KSeF: odpowiedź nie zawiera żadnego wydania (repozytorium albo układ odpowiedzi mógł się zmienić)")
        return
    opublikowane = [wydanie for wydanie in wydania if isinstance(wydanie, dict) and not wydanie.get("draft") and not wydanie.get("prerelease")]
    nowe: list[dict] = []
    starsze = 0
    for wydanie in opublikowane:
        moment = wydanie.get("published_at")
        if isinstance(moment, str) and moment[:19] < od[:19]:
            starsze += 1
        else:
            nowe.append(wydanie)
    if not nowe:
        raport.sprawdzone.append(f"wydania KSeF: bez wydań od {od[:10]} ({starsze} starszych opublikowanych)")
        return
    if starsze:
        raport.sprawdzone.append(f"wydania KSeF: pominięto {starsze} starszych wydań")
    for wydanie in nowe:
        tag = str(wydanie.get("tag_name", "?"))
        raport.zmiany.append(
            Zmiana(
                zrodlo="GitHub: CIRFMF/ksef-api (wydania)",
                tytul=f"Przepisy KSeF: nowe wydanie API {tag}",
                tresc=(
                    f"Repozytorium dokumentacji KSeF opublikowało wydanie API w oknie delty.\n\n"
                    f"Wydanie: {tag} ({wydanie.get('published_at', 'data nieznana')}).\n\n"
                    f"Adres: {wydanie.get('html_url', ADRES_RELEASEY_KSEF)}\n\n"
                    f"{tresc_wydania(wydanie.get('body'))}\n\n"
                    "Schematy XSD i kontrakt OpenAPI pilnują pozostałe czujki; to zgłoszenie chodzi o "
                    "komunikaty wdrożeniowe: terminy środowisk TEST/DEMO/PROD, ograniczenia certyfikatów, "
                    "wyłączenia funkcji. Co zrobić: przeczytać harmonogram w treści wydania i porównać "
                    "z `src/eliczydlo/ksef/`, a po obejrzeniu zamknąć zgłoszenie. Wydanie wychodzi z okna "
                    f"delty samo po {OKNO_DNI} dniach, więc zamknięte nie wraca."
                ),
            )
        )


# --- Bieg i wyjście ---


def sprawdz(pobierz: Pobieracz = pobierz, *, od: str | None = None) -> Raport:
    raport = Raport()
    moment = od or od_domyslny()
    sprawdz_zmiany_eli(raport, pobierz, od=moment)
    sprawdz_tytuly_eli(raport, pobierz)
    sprawdz_rss(raport, pobierz, adres=ADRES_RSS_GUS, nazwa="GUS komunikaty i obwieszczenia", frazy=SLOWA_GUS, od=moment)
    for adres, nazwa in ADRESY_RSS_ZUS:
        sprawdz_rss(raport, pobierz, adres=adres, nazwa=f"ZUS {nazwa}", frazy=SLOWA_ZUS, od=moment)
    sprawdz_releases_ksef(raport, pobierz, od=moment)
    return raport


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Czujka zmian przepisów: ELI Sejmu, RSS GUS i ZUS, wydania API KSeF.")
    parser.add_argument("--zglos", action="store_true", help="tworzy zgłoszenia zmian bez otwartego zgłoszenia o tym tytule")
    parser.add_argument("--od", default=None, help="początek okna delty: zmiany ELI, pozycje RSS i wydania KSeF (domyślnie 9 dni wstecz)")
    argumenty = parser.parse_args(argv)
    # `pobierz` czytany z modułu w chwili wywołania, żeby testy mogły go podstawiać.
    raport = sprawdz(pobierz, od=argumenty.od)
    if argumenty.zglos:
        zglos(raport, etykieta="przepisy")
    wypisz(raport)
    print(f"\nSprawdzone bez zmian: {len(raport.sprawdzone)}, ostrzeżenia: {len(raport.ostrzezenia)}, zmiany: {len(raport.zmiany)}.")
    # Ostrzeżenie znaczy, że część źródeł nie została sprawdzona, więc ślepy bieg nie może być zielony;
    # zgłoszenia pozostałych źródeł powstały wcześniej i zostają, a ostrzeżenie zostaje w logu.
    return 1 if raport.ostrzezenia else 0


if __name__ == "__main__":
    sys.exit(main())
