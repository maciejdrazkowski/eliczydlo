"""Czujka nowych wzorów dokumentów MF i ZUS oraz zgodności skopiowanych schem XSD.

    python3 scripts/sprawdz_wzory.py [--zglos] [--katalog KATALOG ...]

Dwa sprawdzenia, po jednym zgłoszeniu na każdą zmianę u źródła, i trzecie,
czy każda czcionka w kole ma licencję:

1. Skrót (SHA-256) każdego pliku `*.xsd` z katalogów schematów (`katalogi`) porównany z
   plikiem pod jego oficjalnym adresem. Adres wychodzi z `targetNamespace`
   pliku, bo MF trzyma się reguły: wzór w Centralnym Repozytorium Wzorów
   (`http://crd.gov.pl/wzor/RRRR/MM/DD/ID/`) leży pod `schemat.xsd`, schemat
   dziedzinowy (`http://crd.gov.pl/xml/schematy/dziedzinowe/...`) pod własną
   nazwą. Pliki, których adresu tak nie da się wyznaczyć, mają wpis w
   `ZRODLA_JAWNE`; `BEZ_ADRESU` wymienia jedyny plik bez źródła do porównania.
   Test `test_scripts_sprawdz_wzory.py` pilnuje, że każdy plik katalogu ma
   źródło.
2. Nowy wariant w rodzinie, której używamy: lista identyfikatorów CRD na
   stronie KAS „Struktury JPK” (JPK_V7M i JPK_V7K), lista załączników XSD na
   stronie „Struktury JPK w podatkach dochodowych” (JPK_PKPiR, JPK_ST
   i sąsiedzi), katalogi schematów FA i UPO w repozytorium dokumentacji KSeF
   oraz wersja specyfikacji KEDU na BIP ZUS.
3. Od 1 listopada do 31 stycznia stałe zgłoszenie „Wzory: sprawdź w CRD
   warianty na rok R+1”, niezależne od dwóch poprzednich. Nowych wariantów
   PIT i VAT-UE nie widać w indeksach, więc przypomina o ręcznym sprawdzeniu
   katalogu CRD i o obwieszczeniu o stawkach VAT.

Czego czujka nie robi: nie edytuje schematów i nie zgaduje adresów. Źródło,
którego nie da się odczytać, daje ostrzeżenie w logu, nigdy zgłoszenie, a kod
wyjścia 1: bieg z ostrzeżeniem jest czerwony, bo nie był pełnym sprawdzeniem.
Katalogu CRD nie da się czytać skryptem (ścieżki `/krd/` zwracają 403, a
`/wps/portal/krd` przekierowuje na stronę główną ePUAP), a strona MF
„Struktury dokumentów XML” jest archiwum kończącym się na PIT-36L(17).
Nowego wariantu PIT-36L i załączników PIT tu zatem nie widać: widać tylko
zmianę skrótu istniejących kopii. Te warianty sprawdza się w katalogu CRD
w przeglądarce.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _czujka import BladZrodla, Pobieracz, Raport, Zmiana, linki, pobierz, sha256, tekst, wypisz, zglos  # noqa: E402

#: Katalog `src/`: od niego liczą się katalogi schematów (`katalogi`) i `pyproject.toml`.
KORZEN_ZRODEL = Path(__file__).resolve().parent.parent

# --- Strony indeksów: tu pojawia się następca wzoru, którego używamy ---

STRONA_JPK_VAT = "https://www.gov.pl/web/kas/struktury-jpk"
#: Identyfikatory CRD całej rodziny JPK_V7M i JPK_V7K: (1), (2), (3).
ZNANE_ID_CRD_JPK_VAT = frozenset({"9393", "9394", "11148", "11149", "14089", "14090"})

STRONA_JPK_PD = "https://www.gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych"
#: Nazwy plików XSD w załącznikach strony (bez znaków zerowej szerokości).
ZNANE_XSD_JPK_PD = frozenset(
    {
        "Struktura_Schemat_JPK_PKPIR(3)_v1-0.xsd",
        "Struktura_Schemat_JPK_ST(1)_v1-2.xsd",
        "Struktura_Schemat_JPK_EWP(4)_v1-0.xsd",
        "Schemat_JPK_KR_PD(1)_v1-1.xsd",
        "Schemat_JPK_ST_KR(1)_v1-0.xsd",
    }
)

#: Repozytorium dokumentacji API KSeF; nowy schemat FA albo UPO dokłada tu plik.
KATALOG_KSEF_DOCS = "https://api.github.com/repos/CIRFMF/ksef-api/contents/"
SUROWE_GITHUB = "https://raw.githubusercontent.com/CIRFMF/ksef-api/main/"
ZNANE_SCHEMATY_FA = frozenset({"schemat_FA(2)_v1-0E.xsd", "schemat_FA(3)_v1-0E.xsd"})
ZNANE_SCHEMATY_UPO = frozenset({"upo-v4-3.xsd"})

STRONA_ZUS_KEDU = "https://bip.zus.pl/inne/wymagania-dla-oprogramowania-interfejsowego/dokumenty-ubezpieczeniowe"
ZNANA_WERSJA_KEDU = "2.27"


# --- Źródła plików, których adresu nie wyznacza targetNamespace ---


@dataclass(frozen=True)
class ZalacznikStrony:
    """Załącznik XSD strony `STRONA_JPK_PD`, odnajdywany po nazwie pliku."""

    nazwa: str


@dataclass(frozen=True)
class StalyAdres:
    """Adres stały, którego zawartość może się zmienić (repozytorium dokumentacji)."""

    url: str


@dataclass(frozen=True)
class KeduZus:
    """Schemat KEDU w wersji specyfikacji, którą ma program."""

    wersja: str


ZRODLA_JAWNE: dict[str, ZalacznikStrony | StalyAdres | KeduZus] = {
    "JPK_PKPiR(3).xsd": ZalacznikStrony("Struktura_Schemat_JPK_PKPIR(3)_v1-0.xsd"),
    "JPK_ST(1)_v1-2.xsd": ZalacznikStrony("Struktura_Schemat_JPK_ST(1)_v1-2.xsd"),
    "JPK_EWP(4)_schemat.xsd": ZalacznikStrony("Struktura_Schemat_JPK_EWP(4)_v1-0.xsd"),
    "Schemat_JPK_KR_PD_1_1.xsd": ZalacznikStrony("Schemat_JPK_KR_PD(1)_v1-1.xsd"),
    "upo-v4-3.xsd": StalyAdres(SUROWE_GITHUB + "faktury/upo/schemy/upo-v4-3.xsd"),
    # Import wzorów wskazuje przestrzeń UNECE, której nie ma w repozytorium CRD; kopia pochodzi z CRD.
    "CountryCode.xsd": StalyAdres("http://crd.gov.pl/xml/schematy/zewnetrzne/2008/05/09/CountryCode.xsd"),
    "adres.xsd": StalyAdres("http://crd.gov.pl/xml/schematy/adres/2009/11/09/adres.xsd"),
    # Słowniki e-Sprawozdania: przestrzenie CRD bez reguły `wzor/`, kopie w katalogu są z CRD.
    "instytucja.xsd": StalyAdres("http://crd.gov.pl/xml/schematy/instytucja/2009/11/16/instytucja.xsd"),
    "meta.xsd": StalyAdres("http://crd.gov.pl/xml/schematy/meta/2009/11/16/meta.xsd"),
    "osoba.xsd": StalyAdres("http://crd.gov.pl/xml/schematy/osoba/2009/11/16/osoba.xsd"),
    "struktura.xsd": StalyAdres("http://crd.gov.pl/xml/schematy/struktura/2009/11/16/struktura.xsd"),
    "kedu_5_7.xsd": KeduZus(ZNANA_WERSJA_KEDU),
}

#: Nazwa pliku -> powód, dla którego nie ma adresu do porównania skrótu.
BEZ_ADRESU = {
    "xmldsig-core-schema.xsd": (
        "schemat W3C z rekomendacji z 2002 r. bez numeru wersji; serwer w3.org odrzuca "
        "żądania skryptów (HTTP 403), więc skrótu nie ma z czym porównać"
    ),
}


class BladKonfiguracji(ValueError):
    """Plik schematu bez źródła: usterka tabel w tym skrypcie, nie zmiana u źródła."""


# --- Odczyt stron ---


def identyfikatory_crd(adresy: Iterable[str]) -> set[str]:
    wyrazenie = re.compile(r"crd\.gov\.pl/wzor/\d{4}/\d{2}/\d{2}/(\d+)/")
    return {dopasowanie.group(1) for adres in adresy for dopasowanie in [wyrazenie.search(adres)] if dopasowanie}


def xsd_zalaczniki(strona: str, baza: str) -> dict[str, str]:
    """Nazwa pliku XSD -> adres załącznika, z odnośników `/attachment/` strony."""
    wynik: dict[str, str] = {}
    for adres, opis in linki(strona):
        if not adres.startswith("/attachment/"):
            continue
        nazwa = re.search(r"(\S+\.xsd)\b", opis)
        if nazwa:
            wynik[nazwa.group(1)] = urllib.parse.urljoin(baza, adres)
    return wynik


def wersje_kedu(strona: str, baza: str) -> dict[str, str]:
    """Wersja specyfikacji -> adres schematu KEDU, z odnośników `.xsd` strony BIP ZUS."""
    wynik: dict[str, str] = {}
    for adres, opis in linki(strona):
        wersja = re.search(r"schematu KEDU dla specyfikacji w wersji (\d+\.\d+)", opis)
        if wersja and ".xsd" in adres:
            wynik[wersja.group(1)] = urllib.parse.urljoin(baza, adres)
    return wynik


def nowsze_wersje(wersje: Iterable[str], znana: str) -> list[str]:
    """Wersje nowsze niż znana, porównane po kolejnych liczbach (2.28 > 2.27, 2.100 > 2.99)."""
    return sorted(
        (wersja for wersja in wersje if _liczby(wersja) > _liczby(znana)),
        key=_liczby,
    )


def _liczby(wersja: str) -> tuple[int, ...]:
    return tuple(int(czesc) for czesc in wersja.split("."))


#: Korzeń schematu z dowolnym prefiksem albo bez niego: `<xsd:schema`, `<xs:schema` i `<schema xmlns="…XMLSchema"`
#: (CountryCode.xsd z CRD ma korzeń bez prefiksu).
_KORZEN_SCHEMATU = re.compile(rb"<(?:[\w.-]+:)?schema[\s>]")


def wyglada_jako_xsd(bajty: bytes) -> bool:
    return bajty.lstrip().startswith(b"<?xml") and _KORZEN_SCHEMATU.search(bajty) is not None


def pobierz_xsd(pobierz: Pobieracz, adres: str) -> bytes:
    """Pobiera schemat; strona błędu w odpowiedzi 200 albo 202 to `BladZrodla`, nie „plik się zmienił”."""
    bajty = pobierz(adres)
    if not wyglada_jako_xsd(bajty):
        raise BladZrodla(f"odpowiedź spod {adres} nie jest schemą XSD (pierwsze bajty: {bajty[:60]!r})")
    return bajty


# --- Indeksy: nowy wariant ---


def sprawdz_indeks_crd_jpk_vat(raport: Raport, pobierz: Pobieracz, *, strona_url: str = STRONA_JPK_VAT, znane: frozenset[str] = ZNANE_ID_CRD_JPK_VAT) -> None:
    """Nowy identyfikator CRD rodziny JPK_V7M i JPK_V7K na stronie KAS."""
    try:
        odnosniki = linki(tekst(pobierz(strona_url)))
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"pominięto indeks JPK_VAT: {blad}")
        return
    znalezione = identyfikatory_crd(adres for adres, _ in odnosniki)
    if not znalezione & znane:
        raport.ostrzezenia.append(f"pominięto indeks JPK_VAT: {strona_url} nie zawiera żadnego znanego identyfikatora CRD (układ strony mógł się zmienić)")
        return
    nowe = sorted(znalezione - znane)
    if not nowe:
        raport.sprawdzone.append(f"{strona_url}: identyfikatory CRD bez zmian ({len(znalezione)})")
        return
    opisy_nowych = [f"- {opis}: {adres}" for adres, opis in odnosniki if any(f"/{identyfikator}/" in adres for identyfikator in nowe)]
    znane_tekst = ", ".join(sorted(znane))
    nowe_tekst = ", ".join(nowe)
    raport.zmiany.append(
        Zmiana(
            zrodlo="gov.pl: Struktury JPK",
            tytul=f"Wzory MF: nowe identyfikatory CRD w „Struktury JPK”: {nowe_tekst}",
            tresc=(
                "Na stronie KAS pojawił się wzór rodziny JPK_V7M i JPK_V7K, którego program nie zna.\n\n"
                f"Strona: {strona_url}\n\n"
                f"Znane identyfikatory: {znane_tekst}\n\n"
                "Nowe:\n" + "\n".join(opisy_nowych) + "\n\n"
                "Co zrobić: otworzyć nowy wzór w Centralnym Repozytorium Wzorów, porównać z "
                "`JPK_V7M(3)_schemat.xsd`, uaktualnić generator i schemat w "
                "`src/eliczydlo/core/schematy_xsd/` (opis w README tego katalogu), a po przyjęciu dopisać "
                "identyfikator do `ZNANE_ID_CRD_JPK_VAT` w `src/scripts/sprawdz_wzory.py`."
            ),
        )
    )


def sprawdz_indeks_jpk_pd(raport: Raport, pobierz: Pobieracz, *, strona_url: str = STRONA_JPK_PD, znane: frozenset[str] = ZNANE_XSD_JPK_PD) -> dict[str, str]:
    """Nowy załącznik XSD na stronie podatków dochodowych; zwraca załączniki do porównania skrótów."""
    try:
        zalaczniki = xsd_zalaczniki(tekst(pobierz(strona_url)), strona_url)
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"pominięto indeks JPK_PD: {blad}")
        return {}
    if not zalaczniki.keys() & znane:
        raport.ostrzezenia.append(f"pominięto indeks JPK_PD: {strona_url} nie zawiera żadnego znanego załącznika XSD (układ strony mógł się zmienić)")
        return {}
    nowe = sorted(zalaczniki.keys() - znane)
    if not nowe:
        raport.sprawdzone.append(f"{strona_url}: załączniki XSD bez zmian ({len(zalaczniki)})")
    else:
        nowe_tekst = ", ".join(nowe)
        znane_tekst = ", ".join(sorted(znane))
        raport.zmiany.append(
            Zmiana(
                zrodlo="gov.pl: Struktury JPK w podatkach dochodowych",
                tytul=f"Wzory MF: nowe załączniki XSD w „Struktury JPK w podatkach dochodowych”: {nowe_tekst}",
                tresc=(
                    "Na stronie KAS pojawił się schemat JPK podatków dochodowych, którego program nie zna.\n\n"
                    f"Strona: {strona_url}\n\n"
                    f"Znane załączniki: {znane_tekst}\n\n"
                    "Nowe:\n" + "\n".join(f"- {nazwa}: {zalaczniki[nazwa]}" for nazwa in nowe) + "\n\n"
                    "Co zrobić: pobrać nowy schemat, porównać z kopią w `src/eliczydlo/core/schematy_xsd/`, "
                    "uaktualnić generator (opis w README tego katalogu), a po przyjęciu dopisać nazwę do "
                    "`ZNANE_XSD_JPK_PD` w `src/scripts/sprawdz_wzory.py`."
                ),
            )
        )
    return zalaczniki


def sprawdz_indeks_ksef_docs(raport: Raport, pobierz: Pobieracz, katalog: str, znane: frozenset[str], nazwa: str) -> dict[str, str]:
    """Nowy plik XSD w katalogu repozytorium dokumentacji KSeF; zwraca nazwa -> adres surowy."""
    adres_api = KATALOG_KSEF_DOCS + katalog
    naglowki = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        naglowki["Authorization"] = f"Bearer {token}"
    try:
        pozycje = json.loads(tekst(pobierz(adres_api, naglowki)))
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"pominięto indeks {nazwa}: {blad}")
        return {}
    except ValueError as blad:
        raport.ostrzezenia.append(f"pominięto indeks {nazwa}: {adres_api} nie zwrócił listy plików ({blad})")
        return {}
    if not isinstance(pozycje, list):
        raport.ostrzezenia.append(f"pominięto indeks {nazwa}: {adres_api} nie zwrócił listy plików")
        return {}
    schemy = {pozycja["name"] for pozycja in pozycje if isinstance(pozycja, dict) and pozycja.get("type") == "file" and pozycja["name"].endswith(".xsd")}
    if not schemy & znane:
        raport.ostrzezenia.append(f"pominięto indeks {nazwa}: {adres_api} nie zawiera żadnego znanego pliku XSD (układ katalogu mógł się zmienić)")
        return {}
    nowe = sorted(schemy - znane)
    if not nowe:
        raport.sprawdzone.append(f"{adres_api}: pliki XSD bez zmian ({len(schemy)})")
    else:
        nowe_tekst = ", ".join(nowe)
        znane_tekst = ", ".join(sorted(znane))
        raport.zmiany.append(
            Zmiana(
                zrodlo=f"github: CIRFMF/ksef-api/{katalog}",
                tytul=f"Wzory KSeF: nowe schematy {nazwa}: {nowe_tekst}",
                tresc=(
                    f"W repozytorium dokumentacji KSeF pojawił się schemat {nazwa}, którego program nie zna.\n\n"
                    f"Katalog: {adres_api}\n\n"
                    f"Znane pliki: {znane_tekst}\n\n"
                    "Nowe:\n" + "\n".join(f"- {nazwa_pliku}" for nazwa_pliku in nowe) + "\n\n"
                    "Co zrobić: pobrać nowy schemat, porównać z kopią w `src/eliczydlo/core/schematy_xsd/`, "
                    "uaktualnić generator i walidację (opis w README tego katalogu), a po przyjęciu dopisać "
                    "nazwę do listy znanych schematów w `src/scripts/sprawdz_wzory.py`."
                ),
            )
        )
    return {nazwa_pliku: SUROWE_GITHUB + katalog + "/" + nazwa_pliku for nazwa_pliku in schemy}


def sprawdz_indeks_zus(raport: Raport, pobierz: Pobieracz, *, strona_url: str = STRONA_ZUS_KEDU, znana: str = ZNANA_WERSJA_KEDU) -> dict[str, str]:
    """Nowa wersja specyfikacji KEDU na BIP ZUS; zwraca wersja -> adres schematu."""
    try:
        wersje = wersje_kedu(tekst(pobierz(strona_url)), strona_url)
    except BladZrodla as blad:
        raport.ostrzezenia.append(f"pominięto indeks KEDU: {blad}")
        return {}
    if znana not in wersje:
        raport.ostrzezenia.append(f"pominięto indeks KEDU: {strona_url} nie zawiera schematu dla wersji {znana} (układ strony mógł się zmienić)")
        return {}
    nowsze = nowsze_wersje(wersje, znana)
    if not nowsze:
        raport.sprawdzone.append(f"{strona_url}: schemat KEDU w wersji {znana} jest najnowszą na stronie")
        return wersje
    nowsze_tekst = ", ".join(nowsze)
    raport.zmiany.append(
        Zmiana(
            zrodlo="BIP ZUS: dokumenty ubezpieczeniowe",
            tytul=f"Wzory ZUS: nowa wersja schematu KEDU: {nowsze_tekst}",
            tresc=(
                "Na BIP ZUS pojawiła się specyfikacja KEDU nowsza niż ta, wg której program pisze dokumenty.\n\n"
                f"Strona: {strona_url}\n\n"
                f"Wersja programu: {znana}. Nowe: {nowsze_tekst}.\n\n"
                "Pliki:\n" + "\n".join(f"- {wersja}: {wersje[wersja]}" for wersja in nowsze) + "\n\n"
                "Co zrobić: pobrać nowy schemat i specyfikację, porównać z `kedu_5_7.xsd` i Zakresem informacyjnym "
                "dokumentu ZUS DRA, uaktualnić `src/eliczydlo/zus/kedu.py`, a po przyjęciu podnieść "
                "`ZNANA_WERSJA_KEDU` w `src/scripts/sprawdz_wzory.py`."
            ),
        )
    )
    return wersje


# --- Skróty plików katalogu ---


def adres_crd(nazwa: str, namespace: str) -> str | None:
    """Adres w Centralnym Repozytorium Wzorów według reguły MF, albo None."""
    if namespace.startswith("http://crd.gov.pl/wzor/"):
        return namespace + "schemat.xsd"
    if namespace.startswith("http://crd.gov.pl/xml/schematy/dziedzinowe/"):
        return namespace + nazwa
    return None


def target_namespace(bajty: bytes) -> str | None:
    dopasowanie = re.search(rb"targetNamespace=[\"']([^\"']+)[\"']", bajty)
    return dopasowanie.group(1).decode("utf-8", "replace") if dopasowanie else None


def zrodlo_pliku(nazwa: str, namespace: str | None, zalaczniki: dict[str, str], kedu: dict[str, str]) -> tuple[str, str] | None:
    """(adres, opis źródła) pliku katalogu; None, gdy plik nie ma adresu (patrz `BEZ_ADRESU`)."""
    if nazwa in BEZ_ADRESU:
        return None
    if nazwa in ZRODLA_JAWNE:
        zrodlo = ZRODLA_JAWNE[nazwa]
        if isinstance(zrodlo, ZalacznikStrony):
            if zrodlo.nazwa not in zalaczniki:
                raise BladZrodla(f"{nazwa}: załącznik {zrodlo.nazwa} nie znaleziony na {STRONA_JPK_PD}")
            return zalaczniki[zrodlo.nazwa], f"załącznikiem {zrodlo.nazwa} na stronie KAS"
        if isinstance(zrodlo, StalyAdres):
            return zrodlo.url, "repozytorium dokumentacji KSeF"
        if zrodlo.wersja not in kedu:
            raise BladZrodla(f"{nazwa}: schemat KEDU w wersji {zrodlo.wersja} nie znaleziony na {STRONA_ZUS_KEDU}")
        return kedu[zrodlo.wersja], f"schematem KEDU dla specyfikacji {zrodlo.wersja} na BIP ZUS"
    if namespace is None:
        raise BladKonfiguracji(f"{nazwa}: brak targetNamespace i brak wpisu w ZRODLA_JAWNE ani BEZ_ADRESU")
    adres = adres_crd(nazwa, namespace)
    if adres is None:
        raise BladKonfiguracji(
            f"{nazwa}: targetNamespace {namespace} nie jest adresem Centralnego Repozytorium Wzorów; "
            "dopisz źródło do ZRODLA_JAWNE albo BEZ_ADRESU"
        )
    return adres, "Centralnym Repozytorium Wzorów"


def katalogi(korzen: Path) -> tuple[Path, ...]:
    """Katalogi schematów XSD pod `korzen`: `core/schematy_xsd`, dopóki istnieje, i każdy `moduly/*/schematy`.

    Stary katalog jest sprawdzany, dopóki istnieje, bo moduły przenoszą z niego schematy po kolei.
    """
    pakiet = korzen / "eliczydlo"
    stary = pakiet / "core" / "schematy_xsd"
    nowe = sorted(katalog for katalog in pakiet.glob("moduly/*/schematy") if katalog.is_dir())
    return ((stary,) if stary.is_dir() else ()) + tuple(nowe)


def sciezka_w_repozytorium(plik: Path) -> str:
    """Ścieżka od korzenia repozytorium, żeby zgłoszenie i ostrzeżenie wskazywały ten sam plik na każdym runnerze."""
    try:
        return plik.resolve().relative_to(KORZEN_ZRODEL.parent).as_posix()
    except ValueError:
        return plik.as_posix()


def pliki_schematow(katalogi: tuple[Path, ...]) -> dict[str, Path]:
    """Nazwa pliku XSD -> ścieżka we wszystkich katalogach; ta sama nazwa musi mieć w każdym z nich tę samą sumę."""
    wynik: dict[str, Path] = {}
    for katalog in katalogi:
        if not katalog.is_dir():
            raise BladKonfiguracji(f"katalog schematów nie istnieje: {katalog}")
        for plik in sorted(katalog.glob("*.xsd")):
            poprzedni = wynik.get(plik.name)
            if poprzedni is None:
                wynik[plik.name] = plik
            elif sha256(poprzedni.read_bytes()) != sha256(plik.read_bytes()):
                raise BladKonfiguracji(f"{plik.name}: ta sama nazwa z inną sumą w {poprzedni} i w {plik}")
    if not wynik:
        raise BladKonfiguracji(f"brak plików XSD w katalogach: {', '.join(str(k) for k in katalogi)}")
    return wynik


def sprawdz_skroty(raport: Raport, pobierz: Pobieracz, katalogi: tuple[Path, ...], zalaczniki: dict[str, str], kedu: dict[str, str]) -> None:
    for nazwa, plik in sorted(pliki_schematow(katalogi).items()):
        if nazwa in BEZ_ADRESU:
            raport.sprawdzone.append(f"{nazwa}: bez porównania ({BEZ_ADRESU[nazwa]})")
            continue
        lokalne = plik.read_bytes()
        try:
            zrodlo = zrodlo_pliku(nazwa, target_namespace(lokalne), zalaczniki, kedu)
        except BladZrodla as blad:
            raport.ostrzezenia.append(f"pominięto skrót {nazwa}: {blad}")
            continue
        assert zrodlo is not None
        adres, opis = zrodlo
        try:
            zdalne = pobierz_xsd(pobierz, adres)
        except BladZrodla as blad:
            raport.ostrzezenia.append(f"pominięto skrót {nazwa}: {blad}")
            continue
        skrot_lokalny, skrot_zdalny = sha256(lokalne), sha256(zdalne)
        if skrot_lokalny == skrot_zdalny:
            raport.sprawdzone.append(f"{nazwa}: skrót zgodny z {opis} ({adres})")
            continue
        raport.zmiany.append(
            Zmiana(
                zrodlo=opis,
                tytul=f"Wzory: plik {nazwa} różni się od źródła (skrót źródła {skrot_zdalny[:12]})",
                tresc=(
                    f"Lokalna kopia `{nazwa}` nie jest bajt w bajt tym, co dziś serwuje źródło: {opis}.\n\n"
                    f"Plik do zmiany: `{sciezka_w_repozytorium(plik)}`\n\n"
                    f"Adres: {adres}\n\n"
                    f"Skrót lokalny: {skrot_lokalny}\n\n"
                    f"Skrót źródła: {skrot_zdalny}\n\n"
                    "Kopie w Centralnym Repozytorium Wzorów są niezmienne, więc różnica znaczy, że lokalny plik "
                    "był zmieniony albo pobrany z innego miejsca. Załącznik na gov.pl i repozytorium dokumentacji "
                    "KSeF mogą się zmienić w miejscu. Co zrobić: pobrać plik ze źródła, obejrzeć różnicę "
                    "(porównanie plików rozbitych po znacznikach), uaktualnić kopię i generator, jeśli zmiana "
                    "dotyczy pól, które program wypełnia (opis w README katalogu schematów)."
                ),
            )
        )


# --- Warianty, których czujka nie widzi ---

#: Wzory, których nowy wariant na rok podatkowy sprawdza się ręcznie w katalogu CRD.
WZORY_CRD_NA_ROK = (
    "PIT-36", "PIT-36L", "PIT-28", "PIT-4R", "PIT-11", "PIT-R", "ORD-ZU", "VAT-UE", "VAT-UEK",
    "CIT-8", "CIT-8E", "PIT-8AR", "SFJMAZ", "SFJMIZ",
)


def rok_wariantow_crd(dzis: date) -> int | None:
    """Rok, na który sprawdza się warianty w CRD, albo None poza oknem 1.11 R do 31.01 R+1.

    Rok w tytule to R+1 także w styczniu, więc zgłoszenie z listopada i z
    stycznia ma ten sam tytuł i nie dubluje się.
    """
    if dzis.month >= 11:
        return dzis.year + 1
    if dzis.month == 1:
        return dzis.year
    return None


def sprawdz_warianty_crd(raport: Raport, dzis: date) -> None:
    """Przypomnienie o ręcznym sprawdzeniu wariantów; nie zależy od wyników pozostałych źródeł."""
    rok = rok_wariantow_crd(dzis)
    if rok is None:
        return
    raport.zmiany.append(
        Zmiana(
            zrodlo="crd.gov.pl: katalog wzorów",
            tytul=f"Wzory: sprawdź w CRD warianty na rok {rok}",
            tresc=(
                "Katalogu Centralnego Repozytorium Wzorów nie da się czytać skryptem, więc czujka nowego "
                f"wariantu na rok {rok} nie zobaczy. Trzeba go sprawdzić ręcznie w przeglądarce.\n\n"
                f"Wzory do sprawdzenia: {', '.join(WZORY_CRD_NA_ROK)}. Szukać wariantu z ważnością od 1 stycznia {rok}.\n\n"
                "Stawki VAT: obwieszczenie z art. 146ef ust. 2 ustawy o VAT, które kończy stawki 23 % i 8 % "
                "(ust. 1), ogłasza Minister Finansów w Monitorze Polskim w terminie do 31 października roku, "
                "dla którego spełniono warunki z ust. 1. Czujka fraz może tego obwieszczenia nie znaleźć, "
                "więc trzeba sprawdzić ręcznie w M.P., czy się ukazało."
            ),
        )
    )


# --- Czcionki w kole ---

#: Rozszerzenia czcionek, które program dołącza do koła razem z licencją.
ROZSZERZENIA_CZCIONEK = frozenset({".ttf", ".otf", ".woff2"})
#: Tekst licencji, po którym pozna się plik LICENSE. Sam plik o innej treści nie dowodzi, że czcionkę wolno rozpowszechniać.
TEKST_LICENCJI_CZCIONEK = "SIL OPEN FONT LICENSE Version 1.1"


def wzorce_kola(pyproject: Path) -> tuple[str, ...]:
    """Wzorce `package-data` pakietu `eliczydlo`: to, co `pip wheel` bierze do koła."""
    dane = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    wzorce: object = dane["tool"]["setuptools"]["package-data"]["eliczydlo"]
    if not isinstance(wzorce, list) or not all(isinstance(wzorzec, str) for wzorzec in wzorce):
        raise BladKonfiguracji(f"{pyproject}: package-data eliczydlo nie jest listą napisów")
    return tuple(wzorce)


def problemy_czcionek(pakiet: Path, wzorce: tuple[str, ...]) -> list[str]:
    """Czcionki pod `pakiet` bez licencji w tym samym katalogu albo poza kołem: jeden opis na problem.

    Czcionka trafia do koła razem z programem, więc jej licencja musi być obok niej i w tym samym kole.
    """
    problemy: list[str] = []
    for czcionka in sorted(p for p in pakiet.rglob("*") if p.suffix in ROZSZERZENIA_CZCIONEK and p.is_file()):
        licencje = [
            p
            for p in sorted(czcionka.parent.glob("LICENSE*"))
            if p.is_file() and TEKST_LICENCJI_CZCIONEK in p.read_text(encoding="utf-8", errors="replace")
        ]
        if not licencje:
            problemy.append(f"{sciezka_w_repozytorium(czcionka)}: brak pliku LICENSE* z tekstem „{TEKST_LICENCJI_CZCIONEK}” w tym katalogu")
            continue
        for plik in (czcionka, licencje[0]):
            wzgledna = PurePosixPath(plik.relative_to(pakiet).as_posix())
            if not any(wzgledna.full_match(wzorzec) for wzorzec in wzorce):
                problemy.append(f"{sciezka_w_repozytorium(plik)}: poza kołem, brak wzorca w package-data")
    return problemy


def sprawdz(katalogi: tuple[Path, ...], pobierz: Pobieracz = pobierz, dzis: date | None = None) -> Raport:
    raport = Raport()
    sprawdz_warianty_crd(raport, date.today() if dzis is None else dzis)
    sprawdz_indeks_crd_jpk_vat(raport, pobierz)
    zalaczniki = sprawdz_indeks_jpk_pd(raport, pobierz)
    sprawdz_indeks_ksef_docs(raport, pobierz, "faktury/schemy/FA", ZNANE_SCHEMATY_FA, "faktur FA")
    sprawdz_indeks_ksef_docs(raport, pobierz, "faktury/upo/schemy", ZNANE_SCHEMATY_UPO, "UPO")
    kedu = sprawdz_indeks_zus(raport, pobierz)
    sprawdz_skroty(raport, pobierz, katalogi, zalaczniki, kedu)
    return raport


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Czujka nowych wzorów dokumentów MF i ZUS oraz zgodności skopiowanych schem XSD.")
    parser.add_argument("--zglos", action="store_true", help="tworzy zgłoszenia zmian bez otwartego zgłoszenia o tym tytule")
    parser.add_argument("--katalog", type=Path, action="append", metavar="KATALOG", help="katalog schematów XSD, można podać kilka razy (domyślnie katalogi programu)")
    argumenty = parser.parse_args(argv)
    raport = sprawdz(tuple(argumenty.katalog) if argumenty.katalog else katalogi(KORZEN_ZRODEL), pobierz)
    raport.ostrzezenia.extend(problemy_czcionek(KORZEN_ZRODEL / "eliczydlo", wzorce_kola(KORZEN_ZRODEL / "pyproject.toml")))
    if argumenty.zglos:
        zglos(raport)
    wypisz(raport)
    print(f"\nSprawdzone bez zmian: {len(raport.sprawdzone)}, ostrzeżenia: {len(raport.ostrzezenia)}, zmiany: {len(raport.zmiany)}.")
    # Ostrzeżenie znaczy, że część źródeł nie została sprawdzona, więc ślepy bieg nie może być zielony;
    # zgłoszenia pozostałych źródeł powstały wcześniej i zostają, a ostrzeżenie zostaje w logu.
    return 1 if raport.ostrzezenia else 0


if __name__ == "__main__":
    sys.exit(main())
