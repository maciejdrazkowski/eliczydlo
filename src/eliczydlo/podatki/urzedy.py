"""Słownik kodów urzędów skarbowych (`TKodUS`, cztery cyfry — element
`Naglowek/KodUrzedu` w każdym JPK i pole `cfg.kod_urzedu_skarbowego`) na
nazwę urzędu —.

## Po co

Program potrafi wskazać mikrorachunek podatkowy z samego NIP-u
(`podatki.mikrorachunek`), ale nie umiał powiedzieć, do jakiego urzędu
ten numer należy — właściciel widział numer konta i kwotę bez nazwy
adresata. Przelew wykonywany w zaufaniu do samego numeru, bez możliwości
sprawdzenia nazwy, jest dokładnie tym rodzajem kroku, przy którym
pomyłka wychodzi po miesiącach, nie od razu.

## Świadomie MAŁY wykaz — ta sama zasada co `kody_tytulu.py`

Oficjalny wykaz (`core/schematy_xsd/KodyUrzedowSkarbowych_v8-0E.xsd`,
enumeracja `TKodUS`) liczy 800 pozycji. Ten moduł koduje TYLKO te, które
program realnie potrafi dziś wskazać skądkolwiek — dwa kody rzeczywiście
używane w istniejących fixture'ach programu (grep po repo:
`kod_urzedu_skarbowego = "0202"` w testach CLI, `"1435"` w testach
`podatki.profil`). `cfg.kod_urzedu_skarbowego` w prawdziwym
`config.toml` jest dziś PUSTE — pierwsza rzeczywista wartość jeszcze nie
wpisana, więc nie ma dziś TRZECIEGO kodu, który program „realnie
wskazuje" produkcyjnie. Dopisanie wykazu do końca (czterysta pozycji na
wyrost) byłoby przepisywaniem bez potrzeby — dokładnie to, przed czym
ostrzega `kody_tytulu.py`.

### WYKAZ JEST NIEPEŁNY. Jak dopisać kolejny kod

1. Otwórz `core/schematy_xsd/KodyUrzedowSkarbowych_v8-0E.xsd`, znajdź
   `<xsd:enumeration value="XXXX"><xsd:documentation>NAZWA</...>`.
2. Dopisz do `WYKAZ` niżej: `WpisUrzedu(kod="XXXX", nazwa="NAZWA",
   adres=None, obowiazuje_od=_DATA_WYKAZU, obowiazuje_do=None,
   zrodlo=_ZRODLO_WYKAZU)` — albo, jeśli wpis zastępuje kod
   zlikwidowany/scalony, ustaw `obowiazuje_do` na starym wpisie i dodaj
   nowy z `obowiazuje_od` od dnia zmiany (patrz sekcja „Data
   obowiązywania" niżej).
3. `adres` zostaje `None` — patrz sekcja „Adres" niżej, dopóki nie
   znajdzie się źródło z adresami.

Niepełny wykaz opisany jako niepełny jest uczciwy; niepełny udający
kompletny jest pułapką — dlatego `znajdz` nigdy nie milczy i nigdy nie
zgaduje (patrz niżej).

## Kod nieznany to nie błąd krytyczny i nie pusty ciąg

`znajdz` nigdy nie rzuca wyjątku dla kodu spoza wykazu i nigdy nie
zwraca pustego napisu udającego odpowiedź — zwraca `WynikUrzedu
(znaleziono=False, ...)` z `komunikat` wprost mówiącym, że wykaz mógł
być nieaktualny wcześniej, niż kod właściciela jest zły ("kod 9999 —
brak w wykazie z dnia DD.MM.RRRR"). Program nie ma prawa udawać, że wie.

## Adres: XSD niesie WYŁĄCZNIE nazwę

Sprawdzone wprost w pliku źródłowym — każdy `<xsd:documentation>` w
`KodyUrzedowSkarbowych_v8-0E.xsd` niesie samą nazwę urzędu (np. „URZĄD
SKARBOWY W BOLESŁAWCU"), żadnego adresu. `adres` w `WpisUrzedu` zostaje
więc `None` dla KAŻDEJ pozycji, dopóki nie znajdzie się osobne źródło z
adresami — to nie jest luka w tym module, tylko luka w jedynym źródle,
które ten moduł ma. Celowo `None`, nie pusty string: pusty string
wyglądałby jak potwierdzone „urząd nie ma adresu", `None` mówi „nikt
tego nie sprawdził".

## Data obowiązywania i źródło — dyscyplina `rejestr_regul.py`

Urzędy skarbowe bywają łączone i przemianowywane — wykaz bez daty za
dwa lata skłamie i nikt się nie dowie, od kiedy. Każda pozycja niesie
`obowiazuje_od`/`obowiazuje_do` (jak `kpir.model.CiaglaoscRemanentow` —
`None` znaczy „do odwołania") i `zrodlo`, dokładnie tak jak każda
`Regula` w `rejestr_regul.py` niesie datę i podstawę. Różnica: XSD nie
niesie daty wejścia w życie KAŻDEJ pozycji osobno (nie jest to rejestr
zmian, tylko zrzut stanu na dzień pobrania), więc `obowiazuje_od`
wszystkich dzisiejszych wpisów to data pobrania pliku
(`core/schematy_xsd/README.md`), nie data ustanowienia urzędu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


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


#: Data pobrania `KodyUrzedowSkarbowych_v8-0E.xsd` — patrz
#: `core/schematy_xsd/README.md`, wiersz `KodyUrzedowSkarbowych_v8-0E.xsd`
#: (kolumna „Pobrano”, plik doszedł jako zależność
#: `JPK_V7M(3)_schemat.xsd`/`JPK_PKPiR(3).xsd`).
_DATA_WYKAZU = date(2026, 8, 26)
_ZRODLO_WYKAZU = (
    "core/schematy_xsd/KodyUrzedowSkarbowych_v8-0E.xsd (enumeracja TKodUS), "
    "pobrane z http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/"
    f"KodyUrzedowSkarbowych/KodyUrzedowSkarbowych_v8-0E.xsd dnia {_DATA_WYKAZU.isoformat()} "
    "(patrz core/schematy_xsd/README.md)"
)

#: PATRZ DOCSTRING MODUŁU, sekcja „WYKAZ JEST NIEPEŁNY" — dwie pozycje,
#: bo to jedyne dwa kody realnie używane w programie dziś (fixture'y
#: testów; `cfg.kod_urzedu_skarbowego` produkcyjnie jest jeszcze puste).
WYKAZ: tuple[WpisUrzedu, ...] = (
    WpisUrzedu(
        kod="0202",
        nazwa="URZĄD SKARBOWY W BOLESŁAWCU",
        adres=None,
        obowiazuje_od=_DATA_WYKAZU,
        obowiazuje_do=None,
        zrodlo=_ZRODLO_WYKAZU,
    ),
    WpisUrzedu(
        kod="1435",
        nazwa="PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE",
        adres=None,
        obowiazuje_od=_DATA_WYKAZU,
        obowiazuje_do=None,
        zrodlo=_ZRODLO_WYKAZU,
    ),
)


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


def _wpis_na_dzien(kod: str, dzien: date) -> WpisUrzedu | None:
    for wpis in WYKAZ:
        if wpis.kod == kod and wpis.obowiazuje(dzien):
            return wpis
    return None


def znajdz(kod: str, na_dzien: date | None = None) -> WynikUrzedu:
    """Nazwa urzędu dla `kod` (`TKodUS`, cztery cyfry), aktualna na
    `na_dzien` (domyślnie dziś) — patrz docstring modułu, sekcja „Kod
    nieznany to nie błąd krytyczny i nie pusty ciąg". Kod spoza wykazu
    (albo spoza okna dat wpisu, który akurat WYGASŁ) zwraca
    `WynikUrzedu(znaleziono=False, ...)` z komunikatem wprost mówiącym,
    że to WYKAZ może być nieaktualny, nie że kod jest błędny — bo tego
    program stąd nie wie."""
    dzien = na_dzien if na_dzien is not None else date.today()
    wpis = _wpis_na_dzien(kod, dzien)
    if wpis is None:
        return WynikUrzedu(
            kod=kod,
            znaleziono=False,
            nazwa=None,
            adres=None,
            komunikat=(
                f"kod {kod} — brak w wykazie z dnia "
                f"{_DATA_WYKAZU.strftime('%d.%m.%Y')}"
            ),
        )
    return WynikUrzedu(
        kod=kod,
        znaleziono=True,
        nazwa=wpis.nazwa,
        adres=wpis.adres,
        komunikat=wpis.nazwa,
    )
