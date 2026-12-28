"""Czujka zmian przepisów ważnych dla programu: nowelizacje aktów bazowych,
rozporządzenia i obwieszczenia z frazami z naszej listy, komunikaty GUS i ZUS
oraz wydania API KSeF.

    python3 scripts/sprawdz_przepisy.py [--zglos] [--od RRRR-MM-DDTHH:MM:SS]
    python3 scripts/sprawdz_przepisy.py --zapisz-skroty [KLUCZ ...]

Źródła i filtry:

1. ELI Sejmu, zmiany deltowo: `changes/acts?since=...` od ostatnich dni (bieg
   dwa razy w tygodniu, więc okno `OKNO_DNI` nakrywa przerwę między biegami).
   Zgłoszenie dostaje nowy odnośnik do aktu bazowego z `AKTY_BAZOWE`: akt, który
   go zmienia, ogłasza jego tekst jednolity albo jest na nim wydany (`Podstawa prawna`).
   Odnośnik zapamiętany w `przepisy_odnosniki.json` nie daje zgłoszenia;
   metadane samego aktu bazowego bez nowego odnośnika to wpis w logu. Parametr `since` wymaga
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
5. Rejestr reguł programu: klucze bez wartości na dzień biegu, na 1.01 roku
   następnego od 1.11 (`nieznane_przepisy`), odsetki handlowe na początek
   następnego półrocza od 1.05 i 1.11. Tytuł zgłoszenia niesie datę, od której
   wartości brak, więc ten sam brak w kolejnych biegach nie otwiera nowego zgłoszenia.

Brzmienie jednostek z `podstawy` (skróty w `przepisy_skroty.json`): zmiana tekstu
jednolitego porównuje skrót wyciętej z PDF jednostki z zapisanym, a nowelizacja
albo brak jednostki w tekście daje zgłoszenie „do ręcznego sprawdzenia”; gdy takich jednostek
w akcie jest wiele, zgłoszenie ma jeden wiersz na akt. Odczyt PDF wymaga `pdftotext`
(pakiet poppler-utils). Skróty zapisuje `--zapisz-skroty` człowiek po obejrzeniu zmian.
Zmieniona jednostka zostaje przy starym skrócie z ostrzeżeniem, aż człowiek poda jej klucz:
`--zapisz-skroty 'ELI#jednostka'`. Polecenie bez kluczy zapisuje tylko nowe i niezmienione
jednostki; nieznany klucz kończy się błędem bez zapisu.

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
Workflow nie instaluje pakietu programu: moduły rejestru reguł
(`eliczydlo.podatki.rejestr_regul`, `bledy`) czytane są z `src/`
przez `sys.path`, a test architektury pilnuje, że importują tylko bibliotekę
standardową i siebie. Listy źródeł (`AKTY_BAZOWE`, `FRAZY_TYTULOW`) leżą w tym
skrypcie, bo to lista do pilnowania, nie wartość liczona przez program.
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.parse
import xml.etree.ElementTree as drzewo_xml
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache, partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _czujka import BladZrodla, Pobieracz, Raport, Zmiana, odmien, pobierz, tekst, wypisz, zglos  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from eliczydlo.podatki import rejestr_regul as rr  # noqa: E402

# --- ELI Sejmu ---


@dataclass(frozen=True)
class AktBazowy:
    """Akt, którego zmiana może dotknąć wartości liczone przez program.

    Klucze, których dotyka akt, nie są tu wpisane: wynikają z `podstawy` reguł
    w rejestrze (`klucze_aktu`), więc jedno źródło prawdy nie rozjedzie się z listą.
    """

    nazwa: str


#: Identyfikatory potwierdzone zapytaniami do API ELI (plik
#: `src/tests/dane/czujka_przepisy/eli-akty-bazowe-weryfikacja.json`); akt bez
#: potwierdzenia nie ma prawa tu wejść. Prawo przedsiębiorców, minimalne
#: wynagrodzenie i odsetki są tu jako akty bazowe rozporządzeń, nie ustaw.
AKTY_BAZOWE: Mapping[str, AktBazowy] = {
    "DU/1991/350": AktBazowy("ustawa o podatku dochodowym od osób fizycznych"),
    "DU/2004/535": AktBazowy("ustawa o podatku od towarów i usług"),
    "DU/1998/887": AktBazowy("ustawa o systemie ubezpieczeń społecznych"),
    # Płace: wpłata na PFRON i odpis na ZFŚS (stawki i progi z tych ustaw).
    "DU/1997/776": AktBazowy("ustawa o rehabilitacji zawodowej i społecznej oraz zatrudnianiu osób niepełnosprawnych"),
    "DU/1994/163": AktBazowy("ustawa o zakładowym funduszu świadczeń socjalnych"),
    "DU/2004/2135": AktBazowy("ustawa o świadczeniach opieki zdrowotnej finansowanych ze środków publicznych"),
    "DU/1992/86": AktBazowy("ustawa o podatku dochodowym od osób prawnych"),
    # Terminy, odsetki i zaokrąglenia (art. 63) nie mają kluczy w rejestrze reguł.
    "DU/1997/926": AktBazowy("ustawa - Ordynacja podatkowa"),
    "DU/1998/930": AktBazowy("ustawa o zryczałtowanym podatku dochodowym od niektórych przychodów osiąganych przez osoby fizyczne"),
    # Terminy sprawozdania i zamknięcia roku nie mają kluczy w rejestrze reguł.
    # Art. 16 KKS (czynny żal) i inne przepisy karnoskarbowe cytowane przez karty sytuacji podatkowych.
    "DU/1999/930": AktBazowy("ustawa - Kodeks karny skarbowy"),
    # Opłaty egzekucyjne (art. 64) z reguł EGZEKUCJA_* w rejestrze reguł.
    "DU/1966/151": AktBazowy("ustawa o postępowaniu egzekucyjnym w administracji"),
    # Rozporządzenie o odsetkach za zwłokę: karty cytują obwieszczenie o jego tekście jednolitym (DU/2021/703), więc akt bazowy.
    "DU/2005/1373": AktBazowy("rozporządzenie o naliczaniu odsetek za zwłokę oraz opłaty prolongacyjnej"),
    "DU/1994/591": AktBazowy("ustawa o rachunkowości"),
    "DU/1995/702": AktBazowy("ustawa o zasadach ewidencji i identyfikacji podatników i płatników"),
    "DU/2018/646": AktBazowy("ustawa - Prawo przedsiębiorców"),
    "DU/2018/2215": AktBazowy("ustawa o pracowniczych planach kapitałowych"),
    "DU/2025/1299": AktBazowy("rozporządzenie o prowadzeniu podatkowej księgi przychodów i rozchodów"),
    # Ustawa ramowa: wartości przychodzą z rozporządzeń pod jej podstawą.
    "DU/2002/1679": AktBazowy("ustawa o minimalnym wynagrodzeniu za pracę"),
    "DU/2025/620": AktBazowy("ustawa o rynku pracy i służbach zatrudnienia"),
    "DU/2018/2192": AktBazowy("ustawa o Funduszu Solidarnościowym"),
    "DU/2006/1121": AktBazowy("ustawa o ochronie roszczeń pracowniczych w razie niewypłacalności pracodawcy"),
    # Akt bazowy jest rozporządzeniem albo ustawą, a nie obwieszczeniem o jej tekście jednolitym:
    # zmiany przychodzą w ELI pod identyfikatorem aktu, a tekst jednolity jest tylko odnośnikiem.
    "DU/2002/1673": AktBazowy("ustawa o ubezpieczeniu społecznym z tytułu wypadków przy pracy i chorób zawodowych"),
    "DU/2002/1692": AktBazowy("rozporządzenie o różnicowaniu stopy procentowej składki na ubezpieczenie wypadkowe"),
    "DU/2003/2255": AktBazowy("ustawa o świadczeniach rodzinnych"),
    "DU/1999/636": AktBazowy("ustawa o świadczeniach pieniężnych z ubezpieczenia społecznego w razie choroby i macierzyństwa"),
    "DU/2013/403": AktBazowy("ustawa o przeciwdziałaniu nadmiernym opóźnieniom w transakcjach handlowych"),
    # Nowelizacja składki zdrowotnej: art. 4 daje podstawę i minimum na rok składkowy 2025.
    "DU/2024/1915": AktBazowy("ustawa o zmianie ustawy o świadczeniach opieki zdrowotnej (art. 4, rok składkowy 2025)"),
    "DU/2022/1377": AktBazowy("rozporządzenie o wynagrodzeniu płatnika i inkasenta z tytułu terminowego wpłacania podatków"),
    "DU/2016/932": AktBazowy("rozporządzenie o przesyłaniu ksiąg podatkowych za pomocą środków komunikacji elektronicznej"),
    "DU/2025/1294": AktBazowy("rozporządzenie o prowadzeniu ewidencji przychodów w ryczałcie"),
    "DU/2021/2105": AktBazowy("ustawa o zmianie ustawy o PIT, ustawy o CIT oraz niektórych innych ustaw"),
    # Zmiana stawki amortyzacji na rok (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT) z reguły `amort_zmiana_stawki_od_roku`.
    "DU/2026/1585": AktBazowy("ustawa o zmianie ustawy o PIT, ustawy o CIT i ustawy o zryczałtowanym podatku dochodowym"),
    # Art. 38ae ustawy o CIT (próg przychodów roku poprzedniego, klucz CIT_ART38AE_PROG_PRZYCHODOW_EURO) wprowadza art. 24.
    "DU/2026/1584": AktBazowy("ustawa o wsparciu przedsiębiorców sektorów energochłonnych (art. 24: art. 38ae ustawy o CIT)"),
    # Kwota zwolnienia z PCC w art. 9 pkt 6 (art. 3 tej ustawy) z reguły `pcc_ruchomosci_prog_zwolnienia`.
    "DU/2026/1354": AktBazowy("ustawa o zmianie ustawy o podatkach i opłatach lokalnych, ustawy o PIT oraz ustawy o PCC"),
    # Zwrot nadpłaty składki z wniosku RZS-R (uchylenie art. 81 ust. 2n–2p; od 17.09.2027 zwrot z urzędu) z reguły `ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R`.
    "DU/2026/1713": AktBazowy("ustawa o zmianie ustawy o świadczeniach opieki zdrowotnej finansowanych ze środków publicznych oraz niektórych innych ustaw (uchylenie art. 81 ust. 2n–2p)"),
    # Termin CRBR (14 dni, art. 40) i brzmienie art. 60 ust. 1 pkt 1 ustawy o przeciwdziałaniu praniu pieniędzy z reguły `CRBR_TERMIN_DNI_ROBOCZYCH`.
    "DU/2022/2185": AktBazowy("ustawa o zmianie niektórych ustaw w celu uproszczenia procedur administracyjnych"),
    "DU/2025/1815": AktBazowy("rozporządzenie o korzystaniu z Krajowego Systemu e-Faktur"),
    "DU/2025/1740": AktBazowy("rozporządzenie o przypadkach, w których nie ma obowiązku wystawiania faktur ustrukturyzowanych"),
    "DU/2019/1988": AktBazowy("rozporządzenie o szczegółowym zakresie danych w deklaracjach podatkowych i ewidencji VAT"),
    "DU/1974/141": AktBazowy("ustawa - Kodeks pracy"),
    "DU/1998/1005": AktBazowy("rozporządzenie o wysokości i trybie wypłaty wynagrodzenia płatnikom składek z tytułu zadań z ubezpieczenia społecznego"),
    "DU/1997/14": AktBazowy("rozporządzenie o urlopie wypoczynkowym i ekwiwalencie pieniężnym za urlop"),
    "DU/2024/1902": AktBazowy("rozporządzenie o zwolnieniach z obowiązku prowadzenia ewidencji sprzedaży przy zastosowaniu kas rejestrujących"),
    "DU/2013/167": AktBazowy("rozporządzenie o należnościach przysługujących pracownikowi z tytułu podróży służbowej"),
    "DU/1997/769": AktBazowy("ustawa o Krajowym Rejestrze Sądowym"),
    "DU/2000/959": AktBazowy("ustawa o podatku od czynności cywilnoprawnych"),
    "DU/2018/723": AktBazowy("ustawa o przeciwdziałaniu praniu pieniędzy oraz finansowaniu terroryzmu"),
    "DU/2000/1037": AktBazowy("ustawa - Kodeks spółek handlowych"),
    "DU/2018/647": AktBazowy("ustawa o Centralnej Ewidencji i Informacji o Działalności Gospodarczej i Punkcie Informacji dla Przedsiębiorcy"),
    # Limit wpłat na IKZE (art. 13a ust. 1a ustawy o IKE i IKZE).
    "DU/2004/1205": AktBazowy("ustawa o indywidualnych kontach emerytalnych oraz indywidualnych kontach zabezpieczenia emerytalnego"),
    # Składka na FEP (art. 36 ust. 1) z reguły `fep_stawka`.
    "DU/2008/1656": AktBazowy("ustawa o emeryturach pomostowych"),
    # Przepis przejściowy art. 38 ust. 2 (od strat powstałych w roku po 31.12.2018) z reguły `CIT_STRATA_UDZIAL_ROCZNY`.
    "DU/2018/2244": AktBazowy("ustawa o zmianie niektórych ustaw w celu wprowadzenia uproszczeń dla przedsiębiorców w prawie podatkowym i gospodarczym"),
}

#: Statusy w rejestrze ELI, przy których akt daje zgłoszenie; reszta (uchylony,
#: objęty tekstem jednolitym, wygasły) to pominięcie z dopiskiem w logu.
STATUSY_ZGLOSZENIA = frozenset({"obowiązujący", "akt jednorazowy", "bez statusu"})
#: Odnośniki metadanych ELI aktu zmieniającego, tekstu jednolitego albo wykonawczego, które wiążą go z aktem bazowym.
#: Kolejność ustala rodzaj zgłoszenia: tekst jednolity przed zmianą i aktem wykonawczym.
KLUCZE_ODNOSNIKOW = ("Tekst jednolity dla aktu", "Akty zmienione", "Podstawa prawna")
#: Rodzaj nowego aktu według odnośnika, w kolejności `KLUCZE_ODNOSNIKOW`.
RODZAJE_ODNOSNIKOW = {
    "Tekst jednolity dla aktu": "nowy tekst jednolity",
    "Akty zmienione": "zmiana",
    "Podstawa prawna": "nowy akt wykonawczy",
}
#: Odnośniki aktu bazowego zapamiętywane w `przepisy_odnosniki.json`: akty zmieniające, teksty jednolite
#: i akty wykonawcze. Odnośnik spoza tej pamięci to nowy odnośnik i daje zgłoszenie.
KLUCZE_ZAPAMIETANE = ("Akty zmieniające", "Inf. o tekście jednolitym", "Akty wykonawcze")
#: Stan aktów bazowych: daty z ELI i zapamiętane odnośniki. Zapisuje go `--zapisz-odnosniki` po obejrzeniu
#: zgłoszeń przez człowieka; bieg czujki go nie nadpisuje.
PLIK_ODNOSNIKOW = Path(__file__).resolve().parent / "przepisy_odnosniki.json"


@dataclass(frozen=True)
class StanAktu:
    """Co czujka pamięta o akcie bazowym: daty z ELI i odnośniki, które już są znane."""

    z_dnia: str | None
    w_zyciu_od: str | None
    odnosniki: frozenset[str]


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
        frozenset({"MP/2022/1238", "MP/2023/1456", "MP/2024/1084", "MP/2025/1274", "MP/2026/1163"}),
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
                "DU/2026/1213",
            }
        ),
    ),
    FrazaTytulow(
        "odsetek za zwłokę",
        "rozporządzenie MF o naliczaniu odsetek za zwłokę, jego nowelizacje i teksty jednolite "
        "(stawka odsetek na wydruku zaliczki)",
        frozenset({"DU/2015/2233", "DU/2020/728", "DU/2020/916", "DU/2021/703", "DU/2026/1228", "DU/2026/1706"}),
    ),
    FrazaTytulow(
        "budżetowa na rok",
        "ustawa budżetowa na kolejny rok (klucze `fp_stawka`, `fs_stawka` i `fgsp_stawka`: składki "
        "na Fundusz Pracy, Fundusz Solidarnościowy i FGŚP wynikają z niej)",
        frozenset({"DU/2026/62", "DU/2025/63", "DU/2024/122", "DU/2023/256", "DU/2022/270"}),
    ),
    FrazaTytulow(
        "wpłat na indywidualne konto zabezpieczenia emerytalnego",
        "obwieszczenie MRPiPS o kwocie wpłat na IKZE w roku (klucz `pit_ikze_limit_jdg`)",
        frozenset({"MP/2026/1062", "MP/2025/1156", "MP/2024/1055", "MP/2023/1339", "MP/2022/1006"}),
    ),
    FrazaTytulow(
        "o prowizorium budżetowym",
        "ustawa o prowizorium budżetowym, gdy budżet nie wejdzie w życie na czas (te same składki "
        "FP, FS i FGŚP, klucze `fp_stawka`, `fs_stawka`, `fgsp_stawka`)",
        frozenset({"DU/1994/338", "DU/1992/77", "DU/1980/112", "DU/1958/400", "DU/1958/2"}),
    ),
    FrazaTytulow(
        "odsetek ustawowych za opóźnienie w transakcjach handlowych",
        "obwieszczenie MF o wysokości odsetek handlowych na półrocze (klucz `odsetki_handlowe_stopa`)",
        # Obwieszczenie na półrocze 2024, na które wskazuje rejestr reguł (odsetki za 1.01 do 30.06.2024).
        frozenset({"MP/2026/1231", "MP/2026/642", "MP/2025/1257", "MP/2025/602", "MP/2024/1106", "MP/2024/546", "MP/2023/1465"}),
    ),
    FrazaTytulow(
        "przeciętnego miesięcznego wynagrodzenia w sektorze przedsiębiorstw",
        "obwieszczenie GUS o przeciętnym wynagrodzeniu w sektorze przedsiębiorstw; to za IV kwartał "
        "liczy się składka zdrowotna ryczałtu (klucz `ryczalt_zdrowotna_przecietne_iv_kw`); fraza łapie "
        "też obwieszczenia za pozostałe kwartały",
        frozenset({"MP/2026/1032", "MP/2026/720", "MP/2026/406", "MP/2026/118", "MP/2026/117"}),
    ),
    FrazaTytulow(
        "kwoty ograniczenia rocznej podstawy wymiaru składek",
        "obwieszczenie MRiPS o kwocie ograniczenia rocznej podstawy wymiaru składek "
        "(klucz `zus_kwota_ograniczenia_rocznej`)",
        frozenset({"MP/2026/1098", "MP/2025/1206", "MP/2024/1051", "MP/2023/1342", "MP/2022/1014"}),
    ),
    FrazaTytulow(
        "stawek podatku od towarów i usług",
        "rozporządzenia o obniżonych stawkach VAT; obwieszczenie z art. 146ef ust. 2 o stawkach 23 % i 8 % "
        "trafi tu, tylko jeśli jego tytuł zawiera tę frazę (na 15.12.2026 w ELI nie znaleziono takiego "
        "obwieszczenia)",
        frozenset({"DU/2026/1288", "DU/2026/1095", "DU/2026/771", "DU/2026/699", "DU/2026/642"}),
    ),
    FrazaTytulow(
        "stawki odsetek za zwłokę od zaległości podatkowych",
        "obwieszczenie MF o stawce odsetek za zwłokę (M.P., art. 56d Ordynacji), "
        "stawka w `ODSETKI_ZA_ZWLOKE_STAWKA`; nowe obwieszczenie zmienia stawkę od dnia zmiany stopy lombardowej",
        frozenset({"MP/2025/950", "MP/2025/1105", "MP/2025/1208", "MP/2025/1252", "MP/2026/269"}),
    ),
    FrazaTytulow(
        "zwolnienia z obowiązku prowadzenia przy użyciu programów komputerowych",
        "rozporządzenia MFiG o zwolnieniu z przesyłania ksiąg i ewidencji środków trwałych (JPK_ST za lata "
        "2026–2028 w rejestrze: `jpk_st_pit_zwolnienie`, `ksiegi_st_cit_zwolnienie`; 1697 dla ryczałtu)",
        frozenset({"DU/2026/1695", "DU/2026/1697", "DU/2026/1444"}),
    ),
    FrazaTytulow(
        "w sprawie przeciętnego wynagrodzenia w",
        "komunikat Prezesa GUS o przeciętnym wynagrodzeniu w kwartale (klucz `przecietne_kwartalne_pfron`, "
        "art. 2 pkt 4 ustawy o rehabilitacji); fraza łapie też pozostałe komunikaty tej serii",
        frozenset({"MP/2026/1122", "MP/2026/779", "MP/2026/457", "MP/2026/194", "MP/2026/192"}),
    ),
    FrazaTytulow(
        "przeciętnego wynagrodzenia miesięcznego w gospodarce narodowej",
        "obwieszczenie GUS o przeciętnym wynagrodzeniu w gospodarce narodowej (klucze `zfss_przecietne_rok` "
        "i `zfss_przecietne_ii_polrocze`, art. 5 ust. 7 ustawy o ZFSŚ)",
        frozenset({"MP/2026/232", "MP/2025/148", "MP/2024/137", "MP/2023/218", "MP/2022/266"}),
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


def opis_okna(regula: rr.Regula) -> str:
    """Wartość reguły z oknem dat, w którym obowiązuje."""
    koniec = f" do {regula.obowiazuje_do.isoformat()}" if regula.obowiazuje_do else " (bez końca)"
    return f"{regula.wartosc} od {regula.obowiazuje_od.isoformat()}{koniec}"


def klucze_aktu(eli: str) -> str:
    """Klucze rejestru z miejscem w akcie, z `podstawy` reguł, z wartością i oknem każdej reguły.

    Lista idzie wprost z rejestru, więc reguła dopisana z tym aktem w `podstawy`
    trafia do zgłoszenia bez zmiany czujki. API nie podaje, które jednostki
    nowelizacja zmieniła, więc lista obejmuje wszystkie klucze aktu.
    """
    jednostki: dict[str, list[str]] = {}
    okna: dict[str, list[str]] = {}
    for regula in rr.REGULY:
        miejsca = [podstawa.jednostka for podstawa in regula.podstawy if podstawa.eli == eli]
        if not miejsca:
            continue
        zebrane = jednostki.setdefault(regula.klucz, [])
        for miejsce in miejsca:
            if miejsce not in zebrane:
                zebrane.append(miejsce)
        okna.setdefault(regula.klucz, []).append(opis_okna(regula))
    if not jednostki:
        return "klucze nieprzypisane, sprawdź `podatki gotowosc`"
    lista = ", ".join(
        f"`{klucz}` ({'; '.join(miejsca)}): {' | '.join(okna[klucz])}" for klucz, miejsca in jednostki.items()
    )
    return f"wszystkie klucze tego aktu, bo API nie podaje zmienionych jednostek (pozostałych nie da się odróżnić): {lista}"


#: Akt bazowy związany z aktem zmieniającym: ELI aktu bazowego, klucz odnośnika i data odnośnika.
Dotkniecie = tuple[str, str, str | None]


def dotkniete_akty(
    referencje: object,
    akty: Mapping[str, AktBazowy],
    zapamietane: Mapping[str, StanAktu],
    eli_zmiany: str,
) -> list[Dotkniecie]:
    """Odnośniki metadanych ELI do aktów bazowych, których czujka jeszcze nie zapamiętała.

    O nowości rozstrzyga wyłącznie pamięć odnośników: data wejścia w życie zmiany
    nie decyduje. Nowelizacja z mocą wsteczną ma datę sprzed okna, a mimo to jest nowa,
    gdy jej odnośnika nie ma w pamięci. Akt bazowy bez zapamiętanego stanu jest pomijany,
    bo bez niego każdy odnośnik wyglądałby na nowy.
    """
    if not isinstance(referencje, dict):
        return []
    dotkniete: list[Dotkniecie] = []
    for klucz in KLUCZE_ODNOSNIKOW:
        grupa = referencje.get(klucz)
        if not isinstance(grupa, list):
            continue
        for odnosnik in grupa:
            if not isinstance(odnosnik, dict):
                continue
            eli = str(odnosnik.get("id", ""))
            if eli not in akty:
                continue
            data = odnosnik.get("date")
            stan = zapamietane.get(eli)
            if stan is None or eli_zmiany in stan.odnosniki:
                continue
            dotkniete.append((eli, klucz, data if isinstance(data, str) and data else None))
    return dotkniete


#: Co wiersz o akcie bazowym mówi o związku nowego aktu z tym aktem, według klucza odnośnika.
OPISY_ODNOSNIKOW = {
    "Tekst jednolity dla aktu": "ogłasza tekst jednolity",
    "Akty zmienione": "zmienia",
    "Podstawa prawna": "wydany na podstawie",
}


def rodzaj_nowego_aktu(dotkniete: Sequence[Dotkniecie]) -> str:
    """Rodzaj nowego aktu: tekst jednolity przed zmianą, zmianą przed aktem wykonawczym."""
    klucze = {klucz for _eli, klucz, _data in dotkniete}
    return next(RODZAJE_ODNOSNIKOW[klucz] for klucz in KLUCZE_ODNOSNIKOW if klucz in klucze)


def dotkniecia_aktu_bazowego(
    dotkniete: Sequence[Dotkniecie],
    akty: Mapping[str, AktBazowy],
    zapamietane: Mapping[str, StanAktu],
) -> list[str]:
    """Wiersze o aktach bazowych, których dotyczy nowy akt.

    Data aktu bazowego jest podpisana jako data tego aktu i jego wejście w życie,
    żeby nikt nie brał jej za datę zmiany.
    """
    wiersze: list[str] = []
    for eli, klucz, data in dotkniete:
        stan = zapamietane[eli]
        z_dnia = stan.z_dnia or "brak danych"
        w_zyciu_od = stan.w_zyciu_od or "brak danych"
        kiedy = f", data odnośnika {data}" if data else ""
        wiersze.append(
            f"- {akty[eli].nazwa} (`{eli}`), akt bazowy z dnia {z_dnia}, w życiu od {w_zyciu_od}: "
            f"{OPISY_ODNOSNIKOW[klucz]}{kiedy}; klucze rejestru: {klucze_aktu(eli)}"
        )
    return wiersze


def tytul_zmiany(pozycja: dict, dotkniete: Sequence[Dotkniecie], akty: Mapping[str, AktBazowy]) -> str:
    """Tytuł niesie nazwę ustawy i nowy akt; data wejścia w życie to data nowego aktu, nie aktu bazowego."""
    display = str(pozycja.get("displayAddress", pozycja.get("ELI", "?")))
    nazwy = list(dict.fromkeys(akty[eli].nazwa for eli, _klucz, _data in dotkniete))
    rodzaj = rodzaj_nowego_aktu(dotkniete)
    wejscie = pozycja.get("entryIntoForce")
    koniec = f", wejście w życie {wejscie}" if rodzaj != "nowy tekst jednolity" and isinstance(wejscie, str) and wejscie else ""
    return f"Przepisy: {', '.join(nazwy)}, {rodzaj} {display}{koniec}"


# --- Brzmienie jednostek z podstawy ---

#: Skróty brzmienia jednostek z `podstawy` reguł, klucz `ELI#jednostka`. Czujka je
#: tylko czyta; zapisuje je `--zapisz-skroty`, po obejrzeniu zmiany człowiekiem.
PLIK_SKROTOW = Path(__file__).resolve().parent / "przepisy_skroty.json"
#: Karty sytuacji podatkowych w wydaniu. Ich podstawy dokładają jednostki do czujki, a brzmienia
#: (skrót 12 znaków) czyta program, żeby wstrzymać wyjście po zmianie przepisu.
KATALOG_KART = Path(__file__).resolve().parents[1] / "eliczydlo" / "podatki" / "karty"
PLIK_BRZMIEN = KATALOG_KART / "brzmienia.json"
#: Znacznik brzmienia jednostki, której tekst nie został odczytany w tym biegu. Nie jest skrótem, więc karta z nią wstrzymuje się.
NIEODCZYTANO = "nieodczytano"
#: Jedyny odnośnik, z którego brzmienie wolno czytać: tekst jednolity ogłoszony przez zmianę.
TEKST_JEDNOLITY = "Tekst jednolity dla aktu"
#: Nowelizacje wydane po tekście jednolitym; gdy są, tekst jednolity nie jest już aktualny.
NOWELIZACJE_PO_TJ = "Nowelizacje po tekście jednolitym"
#: Jednostka z `podstawy` w zapisie polskim: artykuł, po nim opcjonalnie paragraf (`art. 81 § 2b`),
#: albo paragraf rozporządzenia bez artykułów (`§ 6 ust. 2`). Po nich opcjonalnie ustęp. Pkt i lit.
#: nie są wycinane osobno: porównuje się cały ustęp (albo paragraf, gdy ustępu nie ma), więc zmiana
#: innego punktu tego ustępu też daje zgłoszenie.
JEDNOSTKA = re.compile(
    r"(?:art\. (?P<artykul>\d+[a-z]*)(?: § (?P<paragraf_w_artykule>\d+[a-z]*))?|§ (?P<paragraf>\d+[a-z]*))"
    r"(?: ust\. (?P<ustep>\d+[a-z]*))?(?: pkt \d+[a-z]*)?(?: lit\. [a-z])?"
)
#: Wiersze PDF, które nie są treścią przepisu: nagłówki i stopki stron oraz numery stron.
SZUM_PDF = re.compile(r"\s*(Dziennik Ustaw\b|Dz\. U\. |Poz\. \d|-?\s*\d+\s*-?$)")
#: Numer przypisu doklejony do poprzedniego znaku, np. „1.29)” albo „podatku29)”. Numeracja
#: przypisów zmienia się między tekstami jednolitymi, więc zostawiona dawałaby fałszywe zmiany.
PRZYPIS = re.compile(r"(?<=\S)\d{1,3}\)")
#: Nagłówek artykułu i etykieta ustępu („2d.”) na początku wiersza. Ustęp dodany przepisem,
#: który jeszcze nie wszedł w życie, tekst jednolity drukuje w nawiasie ostrym („<1a.”).
NAGLOWEK_ARTYKULU = re.compile(r"\s*Art\. (\d+[a-z]*)\.")
ETYKIETA_USTEPU = re.compile(r"\s*<?(\d+[a-z]*)\.\s")
#: Etykieta paragrafu („§ 2b.”) na początku wiersza; w artykule bywa w tym samym wierszu co nagłówek.
ETYKIETA_PARAGRAFU = re.compile(r"\s*§ (\d+[a-z]*)\.(?:\s|$)")
_ROK_POZ = re.compile(r"(?:DU|MP)/(\d{4})/(\d+)")


@dataclass(frozen=True)
class SkrotJednostki:
    """Skrót brzmienia jednostki i tekst jednolity, z którego go wzięto.

    `stan_prawny` to nowelizacje wydane po tym tekście przy zapisie; pusty,
    gdy tekst jest aktualny.
    """

    eli_tekstu: str
    stan_prawny: tuple[str, ...]
    sha256: str


def klucz_skrotu(eli: str, jednostka: str) -> str:
    return f"{eli}#{jednostka}"


@lru_cache(maxsize=None)
def _podstawy_kart(katalog: Path) -> tuple[tuple[str, str, str, bool], ...]:
    """Czwórki (kod karty, akt, jednostka, wycinana) z podstaw wszystkich kart w katalogu wydania."""
    trojki: list[tuple[str, str, str, bool]] = []
    for plik in sorted(katalog.glob("*.toml")):
        with plik.open("rb") as dane:
            karta = tomllib.load(dane)
        podstawy = list(karta.get("najpierw", {}).get("podstawy", []))
        for wyjscie in karta.get("wyjscia", []):
            podstawy.extend(wyjscie.get("podstawy", []))
        trojki.extend(
            (plik.stem, str(podstawa["eli"]), str(podstawa["jednostka"]), bool(podstawa.get("wycinana", True))) for podstawa in podstawy
        )
    return tuple(trojki)


def karty_jednostki(eli: str, jednostka: str) -> tuple[str, ...]:
    """Kody kart, które cytują jednostkę aktu; pusta krotka, gdy żaden."""
    return tuple(dict.fromkeys(kod for kod, akt, jedn, _wycinana in _podstawy_kart(KATALOG_KART) if akt == eli and jedn == jednostka))


def nieodczytane_jednostki_kart(odczytane: Collection[str]) -> dict[str, tuple[str, ...]]:
    """Jednostki wycinane przez karty, których brzmienia nie zapisano w tym biegu, z kodami kart, które je cytują.

    Podstawa bez wycinania nie ma brzmienia do zapisania, więc nie wchodzi tu.
    """
    nieodczytane: dict[str, tuple[str, ...]] = {}
    for _kod, eli, jednostka, wycinana in _podstawy_kart(KATALOG_KART):
        klucz = klucz_skrotu(eli, jednostka)
        if wycinana and klucz not in odczytane:
            nieodczytane[klucz] = karty_jednostki(eli, jednostka)
    return nieodczytane


def pary_jednostek(eli: str) -> list[str]:
    """Jednostki z `podstawy` reguł dla aktu, bez powtórzeń, w kolejności rejestru, a potem jednostki kart."""
    jednostki: list[str] = []
    for regula in rr.REGULY:
        for podstawa in regula.podstawy:
            if podstawa.eli == eli and podstawa.jednostka not in jednostki:
                jednostki.append(podstawa.jednostka)
    for _kod, akt, jednostka, _wycinana in _podstawy_kart(KATALOG_KART):
        if akt == eli and jednostka not in jednostki:
            jednostki.append(jednostka)
    return jednostki


def _normalizuj(wiersze: Sequence[str]) -> str:
    """Tekst ustępu niezależny od podziału wierszy w PDF; dzielony wyraz jest składany."""
    tekst_ustepu = ""
    for wiersz in wiersze:
        czesc = " ".join(wiersz.split())
        if not czesc:
            continue
        if not tekst_ustepu:
            tekst_ustepu = czesc
        elif tekst_ustepu.endswith("-") and czesc[0].islower():
            tekst_ustepu = tekst_ustepu[:-1] + czesc
        else:
            tekst_ustepu += " " + czesc
    return tekst_ustepu


def _artykul(wiersze: Sequence[str], artykul: str) -> list[str] | None:
    """Ciało artykułu bez nagłówka; None, gdy nagłówka tego numeru nie ma albo jest dwa."""
    poczatki = [i for i, wiersz in enumerate(wiersze) if (naglowek := NAGLOWEK_ARTYKULU.match(wiersz)) and naglowek.group(1) == artykul]
    if len(poczatki) != 1:
        return None
    start = poczatki[0]
    koniec = next((i for i in range(start + 1, len(wiersze)) if NAGLOWEK_ARTYKULU.match(wiersze[i])), len(wiersze))
    return [NAGLOWEK_ARTYKULU.sub("", wiersze[start], count=1), *wiersze[start + 1 : koniec]]


def _paragraf(cialo: Sequence[str], paragraf: str) -> list[str] | None:
    """Paragraf bez etykiety `§ N.`, od niej do następnego `§` albo końca ciała; None przy zero albo dwóch trafieniach."""
    poczatki = [i for i, wiersz in enumerate(cialo) if (etykieta := ETYKIETA_PARAGRAFU.match(wiersz)) and etykieta.group(1) == paragraf]
    if len(poczatki) != 1:
        return None
    start = poczatki[0]
    koniec = next((i for i in range(start + 1, len(cialo)) if ETYKIETA_PARAGRAFU.match(cialo[i])), len(cialo))
    return [ETYKIETA_PARAGRAFU.sub("", cialo[start], count=1), *cialo[start + 1 : koniec]]


def wytnij_jednostke(tekst_aktu: str, jednostka: str) -> str | None:
    """Znormalizowane brzmienie jednostki z tekstu aktu; None, gdy nie da się jej jednoznacznie wyciąć.

    Zakres to artykuł (`art. N`) albo cały tekst rozporządzenia (`§ N` bez artykułu).
    Paragraf (`§ N`) to wiersze od jego etykiety do następnego `§` w zakresie; ustęp to
    wiersze od etykiety `N.` do następnej etykiety albo końca zakresu. Jednostka bez
    paragrafu i ustępu to cały artykuł. Brak jednoznacznego nagłówka, paragrafu albo
    ustępu daje None: czujka nie zgaduje, tylko prosi o ręczne sprawdzenie.
    """
    dopasowanie = JEDNOSTKA.fullmatch(jednostka)
    if dopasowanie is None:
        return None
    wiersze = [PRZYPIS.sub("", wiersz) for wiersz in tekst_aktu.splitlines() if not SZUM_PDF.match(wiersz)]
    artykul = dopasowanie.group("artykul")
    if artykul is None:
        zakres: list[str] | None = wiersze
        paragraf = dopasowanie.group("paragraf")
    else:
        zakres = _artykul(wiersze, artykul)
        paragraf = dopasowanie.group("paragraf_w_artykule")
    if zakres is None:
        return None
    if paragraf is not None:
        zakres = _paragraf(zakres, paragraf)
        if zakres is None:
            return None
    ustep = dopasowanie.group("ustep")
    if ustep is None:
        return _normalizuj(zakres)
    ustepy: list[tuple[str, list[str]]] = []
    for wiersz in zakres:
        etykieta = ETYKIETA_USTEPU.match(wiersz)
        if etykieta:
            ustepy.append((etykieta.group(1), [wiersz]))
        elif ustepy:
            ustepy[-1][1].append(wiersz)
    pasujace = [linie for etykieta, linie in ustepy if etykieta == ustep]
    if len(pasujace) != 1:
        return None
    return _normalizuj(pasujace[0])


def skrot_brzmienia(brzmienie: str) -> str:
    return hashlib.sha256(brzmienie.encode("utf-8")).hexdigest()


def tekst_pdf(bajty: bytes) -> str:
    """Tekst PDF w układzie wierszy (`pdftotext -layout`); brak programu to błąd źródła, nie pusty tekst."""
    if shutil.which("pdftotext") is None:
        raise BladZrodla("brak programu pdftotext (pakiet poppler-utils)")
    with tempfile.TemporaryDirectory() as katalog:
        plik = Path(katalog) / "akt.pdf"
        plik.write_bytes(bajty)
        wynik = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(plik), "-"], capture_output=True, check=False)
    if wynik.returncode != 0:
        raise BladZrodla(f"pdftotext nie odczytał PDF: {wynik.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return wynik.stdout.decode("utf-8")


def tekst_aktu(pobierz: Pobieracz, eli: str) -> str:
    """Tekst aktu z jego PDF w ELI."""
    return tekst_pdf(pobierz(f"{adres_szczegolow(eli)}/text.pdf"))


def _metadane(pobierz: Pobieracz, eli: str) -> dict:
    metadane = json.loads(tekst(pobierz(adres_szczegolow(eli))))
    if not isinstance(metadane, dict):
        raise ValueError(f"metadane {eli} nie są słownikiem")
    return metadane


def _odnosniki(metadane: Mapping[str, object], klucz: str) -> list[str]:
    referencje = metadane.get("references")
    grupa = referencje.get(klucz) if isinstance(referencje, dict) else None
    if not isinstance(grupa, list):
        return []
    return [str(odnosnik["id"]) for odnosnik in grupa if isinstance(odnosnik, dict) and "id" in odnosnik]


def _klucz_daty(eli: str) -> tuple[int, int]:
    """Rok i pozycja aktu z ELI: kolejność wydania w obrębie roku."""
    dopasowanie = _ROK_POZ.fullmatch(eli)
    return (int(dopasowanie.group(1)), int(dopasowanie.group(2))) if dopasowanie else (0, 0)


def biezacy_tekst(pobierz: Pobieracz, eli: str) -> tuple[str, tuple[str, ...]]:
    """Najnowszy tekst jednolity aktu i nowelizacje po nim; akt bez tekstu jednolitego jest swoim tekstem."""
    tekst_jednolite = sorted(_odnosniki(_metadane(pobierz, eli), "Inf. o tekście jednolitym"), key=_klucz_daty)
    if not tekst_jednolite:
        return eli, ()
    najnowszy = tekst_jednolite[-1]
    nowelizacje = sorted(_odnosniki(_metadane(pobierz, najnowszy), NOWELIZACJE_PO_TJ), key=_klucz_daty)
    return najnowszy, tuple(nowelizacje)


def wczytaj_skroty(sciezka: Path) -> dict[str, SkrotJednostki]:
    """Skróty z pliku; brak pliku to brak skrótów, a plik zepsuty to błąd źródła."""
    if not sciezka.exists():
        return {}
    try:
        zapisane = json.loads(sciezka.read_text(encoding="utf-8"))
    except (OSError, ValueError) as blad:
        raise BladZrodla(f"nie udało się wczytać {sciezka}: {blad}") from blad
    if not isinstance(zapisane, dict):
        raise BladZrodla(f"{sciezka} nie jest słownikiem skrótów")
    skroty: dict[str, SkrotJednostki] = {}
    for klucz, pozycja in zapisane.items():
        if not (
            isinstance(pozycja, dict)
            and isinstance(pozycja.get("eli_tekstu"), str)
            and isinstance(pozycja.get("sha256"), str)
            and isinstance(pozycja.get("stan_prawny"), list)
            and all(isinstance(wartosc, str) for wartosc in pozycja["stan_prawny"])
        ):
            raise BladZrodla(f"{sciezka}: pozycja {klucz} nie ma pól eli_tekstu, stan_prawny i sha256")
        skroty[klucz] = SkrotJednostki(pozycja["eli_tekstu"], tuple(pozycja["stan_prawny"]), pozycja["sha256"])
    return skroty


def zapisz_skroty(skroty: Mapping[str, SkrotJednostki], sciezka: Path) -> None:
    do_zapisu = {
        klucz: {"eli_tekstu": skrot.eli_tekstu, "stan_prawny": list(skrot.stan_prawny), "sha256": skrot.sha256}
        for klucz, skrot in sorted(skroty.items())
    }
    sciezka.write_text(json.dumps(do_zapisu, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _skroty_z_pliku(raport: Raport) -> dict[str, SkrotJednostki]:
    try:
        return wczytaj_skroty(PLIK_SKROTOW)
    except BladZrodla as blad:
        raport.ostrzezenia.append(str(blad))
        return {}


def zapisz_brzmienia(
    skroty: Mapping[str, SkrotJednostki], sciezka: Path, *, nieodczytane: Mapping[str, tuple[str, ...]] | None = None
) -> None:
    """Skróty brzmień w 12 znakach, tak jak je porównuje program (`karty_sytuacji.powod_wstrzymania`).

    Jednostka z `nieodczytane` dostaje znacznik zamiast skrótu sprzed biegu: stary skrót nie może uchodzić za aktualny.
    """
    dane = {klucz: skrot.sha256[:12] for klucz, skrot in sorted(skroty.items())}
    for klucz in nieodczytane or {}:
        dane[klucz] = NIEODCZYTANO
    sciezka.write_text(json.dumps(dane, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def klucze_jednostek(akty: Mapping[str, AktBazowy]) -> set[str]:
    return {klucz_skrotu(eli, jednostka) for eli in akty for jednostka in pary_jednostek(eli)}


def zapisz_skroty_aktow(
    raport: Raport, pobierz: Pobieracz, *, akty: Mapping[str, AktBazowy] = AKTY_BAZOWE, przyjete: frozenset[str] = frozenset()
) -> dict[str, SkrotJednostki]:
    """Zapisuje skrót brzmienia każdej jednostki z podstawy w bieżącym tekście jednolitym aktu.

    Jednostka, której nie da się wyciąć, nie dostaje skrótu, a jej dotychczasowy wpis zostaje.
    Bez skrótu zmiana tej jednostki idzie do ręcznego sprawdzenia, więc brak wpisu nie jest ciszą.
    Jednostka z zapisanym skrótem o innym sha256 zostaje przy starym wpisie z ostrzeżeniem, dopóki
    człowiek nie poda jej klucza w `przyjete`. Zwraca brzmienia odczytane w tym biegu, bo `brzmienia.json`
    dostaje z nich bieżący skrót, nawet gdy stary wpis w pliku skrótów został.
    Uszkodzony plik skrótów nie jest nadpisywany: zostaje bajt w bajt, a ostrzeżenie każe go naprawić.
    """
    odczytane: dict[str, SkrotJednostki] = {}
    zapis_dozwolony = True
    try:
        skroty = dict(wczytaj_skroty(PLIK_SKROTOW))
    except BladZrodla as blad:
        # Pusty słownik zapisany na miejsce uszkodzonego pliku przyjąłby każdą zmianę bez klucza.
        raport.ostrzezenia.append(f"{blad}; plik skrótów nietknięty, trzeba go naprawić przed --zapisz-skroty")
        skroty = {}
        zapis_dozwolony = False
    for eli in akty:
        try:
            tekst_jednolity, nowelizacje = biezacy_tekst(pobierz, eli)
            brzmienie = tekst_aktu(pobierz, tekst_jednolity)
        except (BladZrodla, ValueError) as blad:
            raport.ostrzezenia.append(f"{eli}: nie odczytano tekstu jednolitego ({blad})")
            continue
        for jednostka in pary_jednostek(eli):
            fragment = wytnij_jednostke(brzmienie, jednostka)
            if fragment is None:
                powod = "nie znaleziono jednostki w" if JEDNOSTKA.fullmatch(jednostka) else "zapis jednostki nieobsługiwany przez czujkę, nie wyciąto z"
                raport.ostrzezenia.append(f"{eli} {jednostka}: {powod} {tekst_jednolity}")
                continue
            klucz = klucz_skrotu(eli, jednostka)
            biezacy = SkrotJednostki(tekst_jednolity, nowelizacje, skrot_brzmienia(fragment))
            odczytane[klucz] = biezacy
            zapisany = skroty.get(klucz)
            if zapisany is not None and zapisany.sha256 != biezacy.sha256 and klucz not in przyjete:
                raport.ostrzezenia.append(
                    f"{eli} {jednostka}: brzmienie zmienione względem {zapisany.eli_tekstu}, "
                    f"obejrzyj i uruchom --zapisz-skroty '{klucz}'"
                )
                continue
            skroty[klucz] = biezacy
    if zapis_dozwolony:
        zapisz_skroty(skroty, PLIK_SKROTOW)
        raport.sprawdzone.append(f"zapisano {len(skroty)} skrótów do {PLIK_SKROTOW.name}")
    return odczytane


def wczytaj_odnosniki(sciezka: Path) -> dict[str, StanAktu]:
    """Stan aktów bazowych z pliku; brak pliku to brak stanu, a plik zepsuty to błąd źródła."""
    if not sciezka.exists():
        return {}
    try:
        zapisane = json.loads(sciezka.read_text(encoding="utf-8"))
    except (OSError, ValueError) as blad:
        raise BladZrodla(f"nie udało się wczytać {sciezka}: {blad}") from blad
    if not isinstance(zapisane, dict):
        raise BladZrodla(f"{sciezka} nie jest słownikiem stanu aktów")
    stan: dict[str, StanAktu] = {}
    for eli, pozycja in zapisane.items():
        if not (
            isinstance(pozycja, dict)
            and isinstance(pozycja.get("odnosniki"), list)
            and all(isinstance(odnosnik, str) for odnosnik in pozycja["odnosniki"])
            and all(pozycja.get(pole) is None or isinstance(pozycja.get(pole), str) for pole in ("z_dnia", "w_zyciu_od"))
        ):
            raise BladZrodla(f"{sciezka}: pozycja {eli} nie ma pól z_dnia, w_zyciu_od i odnosniki")
        stan[eli] = StanAktu(pozycja.get("z_dnia"), pozycja.get("w_zyciu_od"), frozenset(pozycja["odnosniki"]))
    return stan


def zapisz_odnosniki(stan: Mapping[str, StanAktu], sciezka: Path) -> None:
    do_zapisu = {
        eli: {"z_dnia": pozycja.z_dnia, "w_zyciu_od": pozycja.w_zyciu_od, "odnosniki": sorted(pozycja.odnosniki)}
        for eli, pozycja in sorted(stan.items())
    }
    sciezka.write_text(json.dumps(do_zapisu, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _dopisz_wpisy(sciezka: Path, nowe: Mapping[str, StanAktu]) -> None:
    """Dopisuje wpisy aktów spoza pliku tak, że istniejące wiersze zostają co do bajtu.

    Plik jest drukowany z wcięciem jednym znakiem, a wpis aktu zaczyna się wierszem ` "ELI": {`. Nowe wpisy wstawia
    się przed pierwszym wpisem pliku, w porządku rosnącym. Pełny zapis (`zapisz_odnosniki`) sortuje plik sam.
    """
    linie = sciezka.read_text(encoding="utf-8").split("\n")
    poczatek = linie.index("{")
    blok: list[str] = []
    for eli in sorted(nowe):
        pozycja = nowe[eli]
        tekst = json.dumps(
            {eli: {"z_dnia": pozycja.z_dnia, "w_zyciu_od": pozycja.w_zyciu_od, "odnosniki": sorted(pozycja.odnosniki)}},
            indent=1,
            ensure_ascii=False,
        )
        blok.extend(tekst.split("\n")[1:-1])
        blok[-1] += ","
    sciezka.write_text("\n".join(linie[: poczatek + 1] + blok + linie[poczatek + 1 :]), encoding="utf-8", newline="\n")


def _odnosniki_z_pliku(raport: Raport) -> dict[str, StanAktu]:
    try:
        return wczytaj_odnosniki(PLIK_ODNOSNIKOW)
    except BladZrodla as blad:
        raport.ostrzezenia.append(str(blad))
        return {}


def _odnosniki_metadanych(metadane: Mapping[str, object]) -> frozenset[str]:
    """Wszystkie odnośniki aktu bazowego, które czujka zapamiętuje: zmieniające, tekst jednolity i wykonawcze."""
    return frozenset(odnosnik for klucz in KLUCZE_ZAPAMIETANE for odnosnik in _odnosniki(metadane, klucz))


def zapisz_odnosniki_aktow(
    raport: Raport, pobierz: Pobieracz, *, przyjete: frozenset[str] = frozenset(), akty: Mapping[str, AktBazowy] = AKTY_BAZOWE
) -> None:
    """Zapisuje stan odnośników każdego aktu bazowego: daty z ELI i odnośniki z metadanych.

    Do pamięci trafiają tylko odnośniki `przyjete`, czyli te, które człowiek obejrzał w zgłoszeniu i podał
    w poleceniu. Nowy odnośnik, którego nie podano, nie trafia do pliku: zapisany wyciszyłby zgłoszenie na zawsze.
    Gdy stare akty mają nieprzyjęte odnośniki, wpisy starych aktów zostają w pliku co do bajtu, a zapisuje się tylko
    wpis aktu, którego w pliku jeszcze nie było. Bez takiego aktu plik zostaje bez zmian. Raport wymienia nieprzyjęte
    odnośniki w obu przypadkach.

    Akt, którego metadanych nie da się odczytać, zostaje z dotychczasowym wpisem, żeby błąd źródła
    nie wyczyścił pamięci i nie wywołał fali zgłoszeń przy następnym biegu.

    Akt spoza poprawnie wczytanego pliku dostaje wpis z całym bieżącym stanem odnośników, bez podawania ich
    w poleceniu: bez wpisu każdy jego odnośnik byłby nowy i polecenie nie dałoby się wykonać. Brakujący albo
    zepsuty plik nie daje takiej inicjacji.
    """
    try:
        stan = dict(wczytaj_odnosniki(PLIK_ODNOSNIKOW))
        plik_wczytany = PLIK_ODNOSNIKOW.exists()
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"{blad}; odnośniki trzeba przyjąć od nowa")
        stan = {}
        plik_wczytany = False
    nowy = dict(stan)
    nieprzyjete: set[str] = set()
    zauwazone: set[str] = set()
    zainicjowane: list[tuple[str, int]] = []
    for eli in akty:
        zapamietany = stan.get(eli)
        try:
            metadane = _metadane(pobierz, eli)
        except (BladZrodla, ValueError) as blad:
            raport.ostrzezenia.append(f"{eli}: nie odczytano metadanych ({blad}), odnośniki bez zmian")
            continue
        teraz = _odnosniki_metadanych(metadane)
        zauwazone |= teraz
        if zapamietany is None and plik_wczytany:
            zapamietane = teraz
            zainicjowane.append((eli, len(teraz)))
        else:
            zapamietane = zapamietany.odnosniki if zapamietany is not None else frozenset()
        nieprzyjete |= teraz - zapamietane - przyjete
        nowy[eli] = StanAktu(
            z_dnia=metadane.get("announcementDate") if isinstance(metadane.get("announcementDate"), str) else None,
            w_zyciu_od=metadane.get("entryIntoForce") if isinstance(metadane.get("entryIntoForce"), str) else None,
            odnosniki=zapamietane | (teraz & przyjete),
        )
    nieznane = przyjete - zauwazone
    if nieznane:
        raport.ostrzezenia.append(f"w metadanych aktów bazowych nie ma podanych odnośników: {', '.join(sorted(nieznane))}")
    if nieprzyjete:
        raport.ostrzezenia.append(
            "nie zapisano odnośników starych aktów: nowe, a nie podane w poleceniu: "
            f"{', '.join(sorted(nieprzyjete))}. Obejrzyj ich zgłoszenia i uruchom `--zapisz-odnosniki` "
            "z tymi, które przyjąłeś."
        )
    if nieznane:
        return
    if nieprzyjete:
        if not zainicjowane:
            return
        # Wpisy starych aktów wracają z pliku bez zmian, więc ich nieprzyjęte odnośniki nie trafiają do pamięci.
        _dopisz_wpisy(PLIK_ODNOSNIKOW, {eli: nowy[eli] for eli, _ in zainicjowane})
        for eli, ile in zainicjowane:
            raport.sprawdzone.append(f"{eli}: zainicjowano wpis aktu w {PLIK_ODNOSNIKOW.name}, odnośników: {ile}")
        raport.sprawdzone.append(f"zapisano wpis nowego aktu w {PLIK_ODNOSNIKOW.name}, stare akty bez zmian")
        return
    zapisz_odnosniki(nowy, PLIK_ODNOSNIKOW)
    for eli, ile in zainicjowane:
        raport.sprawdzone.append(f"{eli}: zainicjowano wpis aktu w {PLIK_ODNOSNIKOW.name}, odnośników: {ile}")
    raport.sprawdzone.append(f"zapisano odnośniki {len(akty)} aktów bazowych do {PLIK_ODNOSNIKOW.name}")


def jednostki_zmiany(
    pozycja: dict,
    dotkniete: Sequence[Dotkniecie],
    akty: Mapping[str, AktBazowy],
    skroty: Mapping[str, SkrotJednostki],
    czytaj: Callable[[str], str],
    raport: Raport,
) -> list[str]:
    """Wiersze o brzmieniu jednostek z podstawy aktów bazowych dotkniętych przez zmianę.

    Porównanie idzie tylko dla tekstu jednolitego, który zmiana sama ogłasza i który
    nie ma nowelizacji po sobie. Nowelizacja, akt bez tekstu jednolitego albo tekst
    z późniejszymi nowelizacjami nie ma jeszcze brzmienia do porównania, więc jednostka
    idzie do ręcznego sprawdzenia. Brak zapisanego skrótu też jest zgłoszeniem.
    Wiersz niesie kody kart, które cytują jednostkę, żeby było widać, co wstrzyma się po zmianie.
    """
    eli = str(pozycja.get("ELI", ""))
    po_tekscie = _odnosniki(pozycja, NOWELIZACJE_PO_TJ)
    wiersze: list[str] = []
    zbiorcze: set[tuple[str, str]] = set()
    for akt_eli, klucz, _data in dotkniete:
        powod: str | None = None
        if klucz != TEKST_JEDNOLITY:
            powod = "odnośnik nie podaje tekstu jednolitego"
        elif po_tekscie:
            powod = f"tekst jednolity ma nowelizacje po sobie ({', '.join(po_tekscie)})"
        if powod is not None:
            jednostki = pary_jednostek(akt_eli)
            if jednostki and (akt_eli, powod) not in zbiorcze:
                zbiorcze.add((akt_eli, powod))
                wiersze.append(_wiersz_zbiorczy(akt_eli, akty[akt_eli].nazwa, jednostki, powod))
                if len(jednostki) > LIMIT_NAZW_W_WIERSZU:
                    print(f"Pełna lista jednostek {akt_eli}: {', '.join(jednostki)}")
            continue
        for jednostka in pary_jednostek(akt_eli):
            opis = f"- {jednostka} w {akty[akt_eli].nazwa} (`{akt_eli}`)"
            kody = karty_jednostki(akt_eli, jednostka)
            dopisek = f"; karty: {', '.join(kody)}" if kody else ""
            zapisany = skroty.get(klucz_skrotu(akt_eli, jednostka))
            if zapisany is None:
                wiersze.append(f"{opis}: do ręcznego sprawdzenia, brak zapisanego skrótu (`--zapisz-skroty`){dopisek}")
                continue
            if zapisany.eli_tekstu == eli:
                continue
            try:
                brzmienie = czytaj(eli)
            except BladZrodla as blad:
                raport.ostrzezenia.append(f"nie odczytano tekstu {eli}: {blad}")
                wiersze.append(f"{opis}: do ręcznego sprawdzenia, nie odczytano tekstu {eli}{dopisek}")
                continue
            fragment = wytnij_jednostke(brzmienie, jednostka)
            if fragment is None:
                wiersze.append(f"{opis}: do ręcznego sprawdzenia, nie znaleziono jednostki w {eli}{dopisek}")
            elif skrot_brzmienia(fragment) == zapisany.sha256:
                raport.sprawdzone.append(f"{jednostka} w {akt_eli}: brzmienie bez zmiany względem {zapisany.eli_tekstu}")
            else:
                wiersze.append(
                    f"{opis}: ZMIANA BRZMIENIA względem {zapisany.eli_tekstu}; porównać z nowym tekstem i zapisać skrót{dopisek} "
                    f"(`--zapisz-skroty '{klucz_skrotu(akt_eli, jednostka)}'`)"
                )
    return wiersze


#: Ile nazw jednostek mieści zbiorczy wiersz; resztę podaje liczba po „i jeszcze”.
LIMIT_NAZW_W_WIERSZU = 20


def _wiersz_zbiorczy(akt_eli: str, nazwa: str, jednostki: Sequence[str], powod: str) -> str:
    """Jeden wiersz na akt zamiast wiersza na jednostkę: liczba, powód, pierwsze nazwy i liczba reszty.

    Akt z tysiącem jednostek zalewałby zgłoszenie tysiącem wierszy, a wszystkie jednostki i tak idą
    do ręcznego sprawdzenia. Karty idą z łącznej listy jednostek, bo zbiorczy wiersz nie ma jednej jednostki.
    """
    kody = tuple(dict.fromkeys(kod for jednostka in jednostki for kod in karty_jednostki(akt_eli, jednostka)))
    dopisek = f"; karty: {', '.join(kody)}" if kody else ""
    reszta = len(jednostki) - LIMIT_NAZW_W_WIERSZU
    ogon = f" i jeszcze {reszta}, pełna lista w logu biegu" if reszta > 0 else ""
    liczba = odmien(len(jednostki), "jednostka", "jednostki", "jednostek")
    return (
        f"- {len(jednostki)} {liczba} w {nazwa} (`{akt_eli}`): do ręcznego sprawdzenia, {powod}{dopisek}. "
        f"Jednostki: {', '.join(jednostki[:LIMIT_NAZW_W_WIERSZU])}{ogon}"
    )


def tresc_zmiany_eli(pozycja: dict, dotknie: list[str], jednostki: Sequence[str]) -> str:
    eli = str(pozycja.get("ELI", ""))
    linie = [
        f"Rejestr zmian ELI Sejmu przyniósł nowy akt związany z aktem bazowym programu: {pozycja.get('title', '(bez tytułu)')}",
        "",
        f"Adres: {pozycja.get('displayAddress', eli)} ({eli})",
        f"Status: {pozycja.get('status', 'nieznany')}. Typ: {pozycja.get('type', 'nieznany')}.",
        f"Ogłoszenie tego aktu: {pozycja.get('promulgation', '?')}. Wejście w życie tego aktu: {pozycja.get('entryIntoForce', 'brak danych')}.",
        "",
        "Akty bazowe, których dotyczy (data aktu bazowego to data tego aktu, nie zmiany):",
        *dotknie,
        "",
        "Zmienione jednostki: API ich nie podaje, sprawdź w tekście aktu.",
        *(["Brzmienie jednostek z podstawy:", *jednostki, ""] if jednostki else []),
        f"Dokument: {adres_szczegolow(eli)}/text.pdf, metadane: {adres_szczegolow(eli)}",
        "",
        "Co zrobić: porównać przepis z rejestrem reguł (`src/eliczydlo/podatki/rejestr_regul.py`) "
        "i modułami wskazanymi przy kluczach, uaktualnić wartości, jeśli akt je zmienia. Po przyjęciu "
        f"zmiany zamknąć zgłoszenie i uruchomić `--zapisz-odnosniki {eli}`, żeby odnośnik trafił do pamięci. "
        "Polecenie zapisze tylko podane odnośniki i odmówi, gdy są inne nowe odnośniki bez podania. "
        f"Do tego czasu zamknięte zgłoszenie może wrócić w oknie delty ({OKNO_DNI} dni).",
    ]
    return "\n".join(linie)


def sprawdz_zmiany_eli(
    raport: Raport,
    pobierz: Pobieracz,
    *,
    od: str,
    akty: Mapping[str, AktBazowy] = AKTY_BAZOWE,
    skroty: Mapping[str, SkrotJednostki] | None = None,
    czytaj: Callable[[str], str] | None = None,
    zapamietane: Mapping[str, StanAktu] | None = None,
) -> None:
    """Zgłasza nowe odnośniki do aktów bazowych: akty, które je zmieniają, ogłaszają ich tekst jednolity
    albo są na nich wydane. Odnośnik zapamiętany w pliku odnośników nie daje zgłoszenia.

    Strony zmian czyta do końca wskazanego przez `totalCount`; przerwana
    strona, śmieciowy JSON albo rejestr podający więcej zmian niż przeczytane
    to ostrzeżenie, bo bieg nie był pełny. Powtórzone wpisy składają się w
    jedno zgłoszenie na akt zmieniający.
    """
    if skroty is None:
        skroty = _skroty_z_pliku(raport)
    if czytaj is None:
        czytaj = partial(tekst_aktu, pobierz)
    if zapamietane is None:
        zapamietane = _odnosniki_z_pliku(raport)
    for eli in sorted(akty):
        if eli not in zapamietane:
            raport.ostrzezenia.append(f"brak zapamiętanych odnośników {eli} w {PLIK_ODNOSNIKOW.name} (`--zapisz-odnosniki`)")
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
        if eli in akty:
            # Metadane aktu bazowego zmieniają się także przy wpisie jego pochodnych, a nowy odnośnik
            # zgłasza akt, który go wnosi. Akt bazowy może jednak sam zmieniać inne akty bazowe,
            # więc jego odnośniki przechodzą dalej.
            raport.sprawdzone.append(
                f"metadane aktu bazowego {eli} w rejestrze zmian: bez zgłoszenia z tej pozycji, nowe odnośniki zgłasza pozycja ich aktu"
            )
        dotkniete = dotkniete_akty(pozycja.get("references"), akty, zapamietane, eli)
        if not dotkniete:
            continue
        if status not in STATUSY_ZGLOSZENIA:
            raport.sprawdzone.append(
                f"zmiany ELI: pominięto {display} (status {status!r}); dotyka aktów bazowych, ale sam już ich nie obowiązuje"
            )
            continue
        zgloszone += 1
        dotknie = dotkniecia_aktu_bazowego(dotkniete, akty, zapamietane)
        jednostki = jednostki_zmiany(pozycja, dotkniete, akty, skroty, czytaj, raport)
        raport.zmiany.append(
            Zmiana(
                zrodlo="ELI Sejmu: zmiany aktów",
                tytul=tytul_zmiany(pozycja, dotkniete, akty),
                tresc=tresc_zmiany_eli(pozycja, dotknie, jednostki),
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


# --- Brak wartości w rejestrze reguł ---


def _start_luki(klucz: str, na_dzien: date) -> date:
    """Dzień, od którego program nie zna wartości klucza: dzień po końcu ostatniego okna,
    które skończyło się przed `na_dzien`. Bez takiego okna brak sięga początku rejestru."""
    konce = [
        r.obowiazuje_do
        for r in rr.REGULY
        if r.klucz == klucz and r.obowiazuje_do is not None and r.obowiazuje_do < na_dzien
    ]
    if konce:
        return max(konce) + timedelta(days=1)
    return min(r.obowiazuje_od for r in rr.REGULY if r.klucz == klucz)


def _brakujace_na(na_dzien: date) -> list[tuple[str, date]]:
    return [(klucz, _start_luki(klucz, na_dzien)) for klucz in rr.brakujace(na_dzien)]


def _zgloszenie_braku(klucz: str, od_dnia: date) -> Zmiana:
    return Zmiana(
        zrodlo="Rejestr reguł programu",
        tytul=f"Przepisy: brak {klucz} na {od_dnia.isoformat()}",
        tresc=(
            f"Program nie zna wartości `{klucz}` od dnia {od_dnia.isoformat()}. Na ten dzień odmawia "
            "wyliczenia, zamiast liczyć starą stawką.\n\n"
            f"Skąd wziąć: {rr.gdzie_szukac(klucz)}.\n\n"
            "Co zrobić: dopisać wartość z przepisu do `src/eliczydlo/podatki/rejestr_regul.py` z datami "
            "okna i źródłem, a po przyjęciu zmiany zamknąć zgłoszenie. Zamknięte zgłoszenie wraca "
            "w kolejnym biegu, dopóki brak trwa."
        ),
    )


def _cel_odsetek(dzisiaj: date) -> date | None:
    """Początek następnego półrocza, którego okno odsetek handlowych czujka sprawdza:
    od 1.05 pytanie o 1.07, od 1.11 o 1.01 roku następnego. Okna są półroczne, więc
    sprawdzenie z góry daje czas na obwieszczenie przed startem okna."""
    if dzisiaj >= date(dzisiaj.year, 11, 1):
        return date(dzisiaj.year + 1, 1, 1)
    if dzisiaj >= date(dzisiaj.year, 5, 1):
        return date(dzisiaj.year, 7, 1)
    return None


def sprawdz_brak_wartosci(raport: Raport, *, dzisiaj: date) -> None:
    """Braki rejestru i przeciętnego wynagrodzenia: zgłoszenia z kodem 0, nie ostrzeżenia.

    Braki na dziś czytane są w każdym biegu. Od 1.11 czujka pyta o 1.01 roku następnego,
    a od 1.05 i 1.11 o odsetki na początek następnego półrocza. Tytuł niesie datę, od
    której wartości brak, więc ten sam brak w każdym biegu ma ten sam tytuł i otwarte
    zgłoszenie go blokuje."""
    zgloszenia: dict[str, Zmiana] = {}

    def dodaj(zmiana: Zmiana) -> None:
        zgloszenia.setdefault(zmiana.tytul, zmiana)

    for klucz, od_dnia in _brakujace_na(dzisiaj):
        dodaj(_zgloszenie_braku(klucz, od_dnia))
    if dzisiaj >= date(dzisiaj.year, 11, 1):
        for klucz, od_dnia in _brakujace_na(date(dzisiaj.year + 1, 1, 1)):
            dodaj(_zgloszenie_braku(klucz, od_dnia))
    cel = _cel_odsetek(dzisiaj)
    if cel is not None:
        for klucz, od_dnia in _brakujace_na(cel):
            if klucz == rr.ODSETEKI_HANDLOWE_STOPA:
                dodaj(_zgloszenie_braku(klucz, od_dnia))
    raport.zmiany.extend(zgloszenia.values())
    raport.sprawdzone.append(f"rejestr reguł na {dzisiaj.isoformat()}: braki zgłoszone {len(zgloszenia)}")


# --- Certyfikat klucza publicznego MF (wysyłka JPK) ---

#: Certyfikat, którym program szyfruje klucz AES przed wysyłką JPK (`jpk/szyfrowanie.py`).
CERTYFIKAT_MF_PROD = Path(__file__).resolve().parents[1] / "eliczydlo" / "jpk" / "certyfikaty" / "mf-prod.pem"
#: Zgłoszenie z tym wyprzedzeniem: nowy certyfikat przychodzi od MF pobieranego ze strony podatki.gov.pl,
#: a po wygaśnięciu bramka przestaje przyjmować wysyłkę.
DNI_ZAPASU_CERTYFIKATU_MF = 60


def koniec_waznosci_certyfikatu(plik: Path) -> date:
    """Dzień `notAfter` certyfikatu PEM. Stdlib nie czyta X.509, więc pyta `openssl x509`."""
    wynik = subprocess.run(
        ["openssl", "x509", "-in", str(plik), "-noout", "-enddate"],
        capture_output=True,
        text=True,
        check=True,
    )
    # Wyjście: `notAfter=Jul  7 10:34:11 2027 GMT`; podwójna spacja przed dniem jednoczyć.
    surowy = " ".join(wynik.stdout.strip().split("=", 1)[1].split())
    return datetime.strptime(surowy, "%b %d %H:%M:%S %Y %Z").date()


def sprawdz_certyfikat_mf(raport: Raport, *, dzisiaj: date, plik: Path = CERTYFIKAT_MF_PROD) -> None:
    """Certyfikat MF do szyfrowania JPK: zgłoszenie od `DNI_ZAPASU_CERTYFIKATU_MF` dni przed
    końcem ważności, a błąd odczytu to ostrzeżenie, nie zgłoszenie. Tytuł niesie datę
    końca, więc ten sam stan w kolejnych biegach ma jedno zgłoszenie."""
    try:
        koniec = koniec_waznosci_certyfikatu(plik)
    except (OSError, ValueError, subprocess.CalledProcessError) as blad:
        raport.ostrzezenia.append(f"nie odczytano certyfikatu MF {plik.name}: {blad}")
        return
    if dzisiaj < koniec - timedelta(days=DNI_ZAPASU_CERTYFIKATU_MF):
        raport.sprawdzone.append(f"certyfikat MF {plik.name}: ważny do {koniec.isoformat()}")
        return
    raport.zmiany.append(
        Zmiana(
            zrodlo="JPK: certyfikat MF",
            tytul=f"Przepisy: certyfikat MF {plik.name} wygasa {koniec.isoformat()}",
            tresc=(
                f"Certyfikat {plik.name}, którym program szyfruje klucz AES przed wysyłką JPK, "
                f"wygasa {koniec.isoformat()}. Od tego dnia bramka nie przyjmie wysyłki zaszyfrowanej tym certyfikatem.\n\n"
                "Co zrobić: pobrać nowy plik z Plików do pobrania na podatki.gov.pl (JPK_VAT, certyfikat MF), "
                f"podmienić `src/eliczydlo/jpk/certyfikaty/{plik.name}` i zamknąć zgłoszenie."
            ),
        )
    )
    raport.sprawdzone.append(f"certyfikat MF {plik.name}: zgłoszony, koniec {koniec.isoformat()}")


# --- Bieg i wyjście ---


def sprawdz(pobierz: Pobieracz = pobierz, *, od: str | None = None, dzisiaj: date | None = None) -> Raport:
    raport = Raport()
    moment = od or od_domyslny()
    sprawdz_zmiany_eli(raport, pobierz, od=moment)
    sprawdz_tytuly_eli(raport, pobierz)
    sprawdz_rss(raport, pobierz, adres=ADRES_RSS_GUS, nazwa="GUS komunikaty i obwieszczenia", frazy=SLOWA_GUS, od=moment)
    for adres, nazwa in ADRESY_RSS_ZUS:
        sprawdz_rss(raport, pobierz, adres=adres, nazwa=f"ZUS {nazwa}", frazy=SLOWA_ZUS, od=moment)
    sprawdz_releases_ksef(raport, pobierz, od=moment)
    dzien = dzisiaj or datetime.now(timezone.utc).date()
    sprawdz_brak_wartosci(raport, dzisiaj=dzien)
    sprawdz_certyfikat_mf(raport, dzisiaj=dzien)
    return raport


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Czujka zmian przepisów: ELI Sejmu, RSS GUS i ZUS, wydania API KSeF.")
    parser.add_argument("--zglos", action="store_true", help="tworzy zgłoszenia zmian bez otwartego zgłoszenia o tym tytule")
    parser.add_argument("--od", default=None, help="początek okna delty: zmiany ELI, pozycje RSS i wydania KSeF (domyślnie 9 dni wstecz)")
    parser.add_argument(
        "--zapisz-skroty", nargs="*", metavar="KLUCZ", default=None,
        help="zapisuje skróty brzmienia jednostek z podstawy (po obejrzeniu zmian), bez biegu czujki; "
        "podane klucze ELI#jednostka przyjmują zmieniony skrót, nieznany klucz to błąd i nic się nie zapisuje",
    )
    parser.add_argument(
        "--zapisz-odnosniki", nargs="*", metavar="ODNOSNIK", default=None,
        help="zapisuje podane odnośniki aktów bazowych (ELI z obejrzanego zgłoszenia, np. DU/2026/1713), bez biegu czujki; "
        "bez podania odnośnika odmawia, gdy są nowe odnośniki",
    )
    argumenty = parser.parse_args(argv)
    if argumenty.zapisz_skroty is not None:
        przyjete = frozenset(argumenty.zapisz_skroty)
        nieznane = przyjete - klucze_jednostek(AKTY_BAZOWE)
        if nieznane:
            blad = Raport()
            blad.ostrzezenia.append(f"nieznany klucz skrótu: {', '.join(sorted(nieznane))}, nic nie zapisano")
            wypisz(blad)
            return 1
        raport = Raport()
        odczytane = zapisz_skroty_aktow(raport, pobierz, akty=AKTY_BAZOWE, przyjete=przyjete)
        nieodczytane = nieodczytane_jednostki_kart(odczytane)
        for klucz, kody in nieodczytane.items():
            raport.ostrzezenia.append(f"{klucz}: brzmienie nieodczytane w tym biegu, wstrzymane karty: {', '.join(kody)}")
        zapisz_brzmienia(odczytane, PLIK_BRZMIEN, nieodczytane=nieodczytane)
        wypisz(raport)
        return 1 if raport.ostrzezenia else 0
    if argumenty.zapisz_odnosniki is not None:
        raport = Raport()
        zapisz_odnosniki_aktow(raport, pobierz, przyjete=frozenset(argumenty.zapisz_odnosniki))
        wypisz(raport)
        return 1 if raport.ostrzezenia else 0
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
