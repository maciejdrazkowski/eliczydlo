"""Słownik kodów urzędów skarbowych (`TKodUS`, cztery cyfry — element
`Naglowek/KodUrzedu` w każdym JPK i pole `cfg.kod_urzedu_skarbowego`) na
nazwę urzędu.

## Jedno źródło: plik XSD Ministerstwa Finansów

Wykaz powstaje przy imporcie z oficjalnego pliku
`core/schematy_xsd/KodyUrzedowSkarbowych_v8-0E.xsd`: enumeracja `TKodUS`
(`xsd:simpleType`) niesie jeden `xsd:enumeration value="NNNN"` na urząd,
a nazwa urzędu stoi w następującym po nim `xsd:documentation`. Program
nie trzyma osobnej listy przepisanej ręcznie — druga kopia rozjechałaby
się z oryginałem przy pierwszym zarządzeniu o scaleniu urzędów i nic by
o tym nie powiedziała.

Właściciel może podstawić nowszy plik MF o TEJ SAMEJ nazwie w innym
katalogu (`config.toml [sciezki] xsd`, patrz
`core/schematy_xsd/README.md`). `wykaz_dla(cfg)` czyta wtedy ten plik;
pakowany `WYKAZ` służy wywołaniom, które nie mają `cfg`. Wynik czytania
jest pamiętany po rozwiązanej ścieżce, `st_mtime_ns` i `st_size` pliku,
więc podstawienie (albo podmiana) pliku o tej samej nazwie jest widoczne
bez restartu programu. Zepsuty plik (brak, brak wyliczeń, kod nie z
czterech cyfr, powtórzony kod, pusta nazwa) to `RuntimeError` z nazwą
pliku — program nie działa na połowicznym słowniku.

## Kod spoza wykazu — `znaleziono=False`, nigdy zgadywanie

`znajdz` nie rzuca wyjątku dla kodu spoza wykazu i nie zwraca pustego
napisu udającego odpowiedź — zwraca `WynikUrzedu(znaleziono=False, ...)`
z komunikatem „kod X — brak w wykazie z dnia DD.MM.RRRR”. Data w tym
komunikacie pochodzi z wykazu, w którym szukano, i mówi, kiedy źródło
mogło przestać być aktualne. Program nie ma prawa udawać, że wie.

## Kod w `config.toml` — odmowa, nie zgadywana nazwa

Kod z `config.toml` spoza wykazu zatrzymuje program, zanim trafi do
dokumentu albo przelewu: `uslugi.ustawienia.zapisz_dane_firmy` (ekran
„Ustawienia firmy”) i `podatki.profil.kod_urzedu_dla_okresu` (nagłówek
JPK) odmawiają, oba przez `wykaz_dla(cfg)`, a `uslugi.podatki
.odbiorca_urzedu_skarbowego` pokazuje komunikat o braku z tego samego
wykazu. Kartoteka (profil podatkowy) ZOSTAJE źródłem nadrzędnym: kod z
profilu spoza wykazu wraca bez odmowy i ma własne ostrzeżenie o
niezgodności nazwy, bo właściciel wpisuje tam urząd ręcznie, wraz z
adresem.

## Adres: XSD niesie WYŁĄCZNIE nazwę

Każdy `<xsd:documentation>` niesie samą nazwę urzędu. `adres` w
`WpisUrzedu` jest więc `None` dla KAŻDEJ pozycji — celowo `None`, nie
pusty string: pusty string wyglądałby jak potwierdzone „urząd nie ma
adresu", `None` mówi „źródło tego nie niesie".

## Data obowiązywania i skrót — dyscyplina `rejestr_regul.py`

XSD nie jest rejestrem zmian, tylko zrzutem stanu na dzień pobrania, więc
`obowiazuje_od` nie jest datą ustanowienia urzędu. Dla pliku pakowanego
(skrót `sha256` równy skrótowi pliku z pakietu) to data jego pobrania
(`_DATA_WYKAZU`, patrz `core/schematy_xsd/README.md`). Dla pliku
podstawionego przez `[sciezki] xsd` program nie zna daty pobrania, więc
bierze datę modyfikacji pliku (UTC). `obowiazuje_do` zostaje `None`
(do odwołania). `zrodlo` niesie nazwę pliku, enumerację, skąd plik
pochodzi i `sha256` jego bajtów — żeby dało się sprawdzić, z której
wersji pliku program korzystał."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from eliczydlo.core import config as core_config

#: Nazwa pliku MF w katalogu schematów — pakowanym albo wskazanym przez
#: `config.toml [sciezki] xsd`. Podstawiony plik musi ją mieć, bo po niej
#: program go szuka.
PLIK_ZRODLOWY = "KodyUrzedowSkarbowych_v8-0E.xsd"

#: Przestrzeń nazw pliku `KodyUrzedowSkarbowych` (prefiks `kus`) i sama
#: schemy XSD (prefiks `xsd`) — `ElementTree` rozróżnia je pełnym URI.
_NS_KUS = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/KodyUrzedowSkarbowych/"
_NS_XSD = "http://www.w3.org/2001/XMLSchema"
_TYP_KODU = "TKodUS"

#: Data pobrania `KodyUrzedowSkarbowych_v8-0E.xsd` — patrz
#: `core/schematy_xsd/README.md`, wiersz `KodyUrzedowSkarbowych_v8-0E.xsd`
#: (kolumna „Pobrano”, plik doszedł jako zależność
#: `JPK_V7M(3)_schemat.xsd`/`JPK_PKPiR(3).xsd`).
_DATA_WYKAZU = date(2026, 8, 26)


@dataclass(frozen=True)
class WpisUrzedu:
    """Jedna pozycja wykazu — kod, nazwa i okno dat, w którym ten wpis
    jest aktualny."""

    kod: str
    nazwa: str
    #: `None` — jedyne dostępne źródło (patrz docstring modułu) nie
    #: niesie adresów. NIE jest to samo co "urząd nie ma adresu".
    adres: str | None
    obowiazuje_od: date
    #: `None` = do odwołania — patrz `kpir.model.CiaglaoscRemanentow` dla
    #: tej samej konwencji gdzie indziej w programie.
    obowiazuje_do: date | None
    zrodlo: str

    def obowiazuje(self, dzien: date) -> bool:
        if dzien < self.obowiazuje_od:
            return False
        return self.obowiazuje_do is None or dzien <= self.obowiazuje_do


@dataclass(frozen=True)
class WynikUrzedu:
    """Wynik `znajdz` — nigdy wyjątek, nigdy pusty string udający
    odpowiedź. `znaleziono=False` niesie własny, czytelny `komunikat`
    zamiast ciszy."""

    kod: str
    znaleziono: bool
    nazwa: str | None
    adres: str | None
    komunikat: str


def _sciezka_zrodla(katalog_xsd: Path | None) -> Path:
    return (
        katalog_xsd if katalog_xsd is not None else core_config.SCHEMATY_XSD_DOMYSLNE
    ) / PLIK_ZRODLOWY


def _odmowa(sciezka: Path, powod: str) -> RuntimeError:
    return RuntimeError(
        f"Plik wykazu urzędów skarbowych {sciezka}: {powod}."
    )


def _cztery_cyfry(kod: str) -> bool:
    # `str.isdigit` przepuszcza cyfry spoza ASCII (np. arabskie), a kod
    # `TKodUS` w JPK musi być czterema cyframi łacińskimi.
    return len(kod) == 4 and kod.isascii() and kod.isdigit()


def _zrodlo(*, skrot: str, obowiazuje_od: date, pakowany: bool) -> str:
    if pakowany:
        return (
            f"core/schematy_xsd/{PLIK_ZRODLOWY} (enumeracja {_TYP_KODU}), "
            "pobrane z http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/"
            f"KodyUrzedowSkarbowych/{PLIK_ZRODLOWY} dnia {_DATA_WYKAZU.isoformat()} "
            f"(patrz core/schematy_xsd/README.md); sha256 {skrot}"
        )
    return (
        f"{PLIK_ZRODLOWY} (enumeracja {_TYP_KODU}) podstawiony przez config.toml "
        f"[sciezki] xsd, data modyfikacji pliku {obowiazuje_od.isoformat()} "
        f"(data pobrania nieznana); sha256 {skrot}"
    )


def _skrot_pakowanego() -> str:
    sciezka = _sciezka_zrodla(None)
    try:
        return hashlib.sha256(sciezka.read_bytes()).hexdigest()
    except OSError as blad:
        raise _odmowa(sciezka, "nie znaleziono pliku w pakiecie programu") from blad


#: Skrót pliku pakowanego — rozpoznaje go po TREŚCI, nie po katalogu: kopia
#: bajt w bajt do katalogu wskazanego przez `[sciezki] xsd` niesie tę samą
#: datę pobrania co oryginał.
_SKROT_PAKOWANEGO = _skrot_pakowanego()


def _parsuj(
    dane: bytes, *, sciezka: Path, skrot: str, pakowany: bool, obowiazuje_od: date
) -> tuple[WpisUrzedu, ...]:
    try:
        korzen = ET.fromstring(dane)
    except ET.ParseError as blad:
        raise _odmowa(sciezka, f"nie jest poprawnym XML ({blad})") from blad
    # `xsd:simpleType` jest elementem schemy XSD (nie docelowej przestrzeni
    # KUS) — jego `name` dopiero nazywa typ w przestrzeni `kus:`.
    typ = next(
        (
            t
            for t in korzen.findall(f"{{{_NS_XSD}}}simpleType")
            if t.get("name") == _TYP_KODU
        ),
        None,
    )
    if typ is None:
        raise _odmowa(sciezka, f"nie zawiera typu {_TYP_KODU}")

    zrodlo = _zrodlo(skrot=skrot, obowiazuje_od=obowiazuje_od, pakowany=pakowany)
    wpisy: dict[str, WpisUrzedu] = {}
    for wyliczenie in typ.iter(f"{{{_NS_XSD}}}enumeration"):
        kod = wyliczenie.get("value", "")
        nazwa = (
            wyliczenie.findtext(f"{{{_NS_XSD}}}annotation/{{{_NS_XSD}}}documentation") or ""
        ).strip()
        if not _cztery_cyfry(kod):
            raise _odmowa(sciezka, f"kod {kod!r} nie jest czterema cyframi")
        if kod in wpisy:
            raise _odmowa(sciezka, f"kod {kod} występuje więcej niż raz")
        if not nazwa:
            raise _odmowa(sciezka, f"kod {kod} nie ma nazwy w xsd:documentation")
        wpisy[kod] = WpisUrzedu(
            kod=kod,
            nazwa=nazwa,
            adres=None,
            obowiazuje_od=obowiazuje_od,
            obowiazuje_do=None,
            zrodlo=zrodlo,
        )
    if not wpisy:
        raise _odmowa(sciezka, f"typ {_TYP_KODU} nie zawiera ani jednego wyliczenia")
    return tuple(wpisy[kod] for kod in sorted(wpisy))


#: Pamięć o przeczytanych plikach: rozwiązana ścieżka -> (sygnatura pliku
#: `st_mtime_ns`/`st_size`, wykaz, skrót). Jeden wpis na ścieżkę, żeby
#: kolejne wersje podstawionego pliku nie roiły się w pamięci.
_CACHE: dict[str, tuple[tuple[int, int], tuple[WpisUrzedu, ...], str]] = {}


def _czytaj(sciezka: Path) -> tuple[tuple[WpisUrzedu, ...], str]:
    """`(wykaz, skrót sha256)` z `sciezka`, z pamięcią podręczną po
    sygnaturze pliku."""
    sciezka = sciezka.resolve()
    try:
        stat = sciezka.stat()
        dane = sciezka.read_bytes()
    except FileNotFoundError as blad:
        raise _odmowa(sciezka, "nie znaleziono pliku w tym katalogu") from blad
    except OSError as blad:
        raise _odmowa(sciezka, f"nie można wczytać ({blad})") from blad

    sygnatura = (stat.st_mtime_ns, stat.st_size)
    zapis = _CACHE.get(str(sciezka))
    if zapis is not None and zapis[0] == sygnatura:
        return zapis[1], zapis[2]

    skrot = hashlib.sha256(dane).hexdigest()
    pakowany = skrot == _SKROT_PAKOWANEGO
    obowiazuje_od = (
        _DATA_WYKAZU
        if pakowany
        else datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).date()
    )
    wpisy = _parsuj(
        dane, sciezka=sciezka, skrot=skrot, pakowany=pakowany, obowiazuje_od=obowiazuje_od
    )
    _CACHE[str(sciezka)] = (sygnatura, wpisy, skrot)
    return wpisy, skrot


def wczytaj_wykaz(katalog_xsd: Path | None = None) -> tuple[WpisUrzedu, ...]:
    """Wykaz z `{katalog_xsd}/PLIK_ZRODLOWY`, a bez argumentu — z pliku
    pakowanego. Posortowany po kodzie. Odmawia `RuntimeError` z nazwą
    pliku, gdy pliku nie ma albo nie da się z niego zbudować kompletnego
    wykazu (patrz docstring modułu)."""
    return _czytaj(_sciezka_zrodla(katalog_xsd))[0]


def sha256_zrodla(katalog_xsd: Path | None = None) -> str:
    """Skrót `sha256` pliku, z którego zbudowany jest wykaz dla
    `katalog_xsd` — ten sam, który `wczytaj_wykaz` niesie w `zrodlo`."""
    return _czytaj(_sciezka_zrodla(katalog_xsd))[1]


WYKAZ: tuple[WpisUrzedu, ...] = wczytaj_wykaz()


def wykaz_dla(cfg: core_config.Konfiguracja) -> tuple[WpisUrzedu, ...]:
    """Wykaz z katalogu schematów wskazanego przez `cfg` (`config.toml
    [sciezki] xsd`, a bez wpisu — katalog pakowany). Jedna funkcja dla
    wszystkich miejsc, które odmawiają kodu z `config.toml`."""
    return wczytaj_wykaz(cfg.sciezka("xsd"))


def _wpis_na_dzien(kod: str, dzien: date, wykaz: Sequence[WpisUrzedu]) -> WpisUrzedu | None:
    for wpis in wykaz:
        if wpis.kod == kod and wpis.obowiazuje(dzien):
            return wpis
    return None


def znajdz(
    kod: str,
    na_dzien: date | None = None,
    *,
    wykaz: Sequence[WpisUrzedu] | None = None,
) -> WynikUrzedu:
    """Nazwa urzędu dla `kod` (`TKodUS`, cztery cyfry), aktualna na
    `na_dzien` (domyślnie dziś), w `wykaz` (domyślnie pakowany `WYKAZ`;
    kod z `config.toml` sprawdzaj przez `wykaz_dla(cfg)`) — patrz
    docstring modułu, sekcja „Kod spoza wykazu”. Kod spoza wykazu (albo
    spoza okna dat wpisu, który akurat WYGASŁ) zwraca
    `WynikUrzedu(znaleziono=False, ...)` z komunikatem wprost mówiącym,
    że to WYKAZ może być nieaktualny, nie że kod jest błędny — bo tego
    program stąd nie wie."""
    dzien = na_dzien if na_dzien is not None else date.today()
    wpisy = WYKAZ if wykaz is None else wykaz
    wpis = _wpis_na_dzien(kod, dzien, wpisy)
    if wpis is None:
        data_wykazu = wpisy[0].obowiazuje_od if wpisy else _DATA_WYKAZU
        return WynikUrzedu(
            kod=kod,
            znaleziono=False,
            nazwa=None,
            adres=None,
            komunikat=(
                f"kod {kod} — brak w wykazie z dnia "
                f"{data_wykazu.strftime('%d.%m.%Y')}"
            ),
        )
    return WynikUrzedu(
        kod=kod,
        znaleziono=True,
        nazwa=wpis.nazwa,
        adres=wpis.adres,
        komunikat=wpis.nazwa,
    )


def szukaj(tekst: str, *, wykaz: Sequence[WpisUrzedu] | None = None) -> tuple[WpisUrzedu, ...]:
    """Wpisy, których kod albo nazwa zawiera `tekst` — bez względu na
    wielkość liter (`casefold`), bo właściciel pisze „bolesławiec", a
    wykaz trzyma wielkie litery. Pusty `tekst` daje cały wykaz."""
    wpisy = WYKAZ if wykaz is None else wykaz
    if not tekst:
        return tuple(wpisy)
    igla = tekst.casefold()
    return tuple(
        wpis for wpis in wpisy if igla in wpis.kod.casefold() or igla in wpis.nazwa.casefold()
    )
