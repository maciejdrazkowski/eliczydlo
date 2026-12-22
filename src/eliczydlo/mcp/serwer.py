"""Serwer MCP wyłącznie do odczytu: `eliczydlo mcp` na stdio, dla klientów
MCP (np. aplikacji desktopowych).

Serwer jest KONSUMENTEM adapterów `klienci/polecenia.py`, nie nowym
adapterem: okno i strona go nie znają, kolejka go nie woła, ekranu ani
strony dla niego nie ma. Każde narzędzie to JEDEN adapter z listy odczytów
lokalnych (`klienci.zdalne.ODCZYTY_LOKALNE`), wywołany z konfiguracją
podmiotu tak samo jak polecenie z wiersza poleceń: `--config` albo
`ELICZYDLO_CONFIG`, `sesja.otworz_baze_do_odczytu`, koperta `Kontekst` z NIP-em z
configu i `uslugi.wejscie.operacja` wokół wywołania.

Krajnica odczytu jest dwustronna:

- REJESTR (`NARZEDZIA`) trzyma wyłącznie NAZWY adapterów — funkcję bierze
  dopiero `getattr` w chwili wywołania. Rejestr pilnuje test architektury
  (reguła 21 w `tests/test_architektura.py`): każda nazwa musi stać na
  `ODCZYTY_LOKALNE`, a moduł nie może mieć sztywnego odwołania do żadnej
  funkcji adaptera, więc narzędzia zapisu nie da się dopisać „obok” testu.
- RUNTIME (`_adapter_odczytu`) powtarza tę samą odmowę w chwili
  wywołania, żeby zła nazwa padła z własnym komunikatem, zanim cokolwiek
  dotknie bazy.

Baza jest tylko do odczytu: serwer nie migruje, nie zakłada pliku i nie
zapisuje podmiotu, a połączenie zamyka po każdym narzędziu. Nie ma wysyłki,
nie ma kolejki. Wynik narzędzia to jeden napis JSON (`_do_json`): kwota nigdy
nie jest liczbą JSON, nieznanego typu nie ma czym zastąpić, więc wychodzi
odmową. Pole ścieżki wychodzi jako sama nazwa pliku, bez katalogu.

Pakiet `mcp` (oficjalny SDK protokołu, MIT) jest zależnością opcjonalną
(extras `mcp` w `src/pyproject.toml`); importuje go dopiero `uruchom`, więc
program bez tego dodatku działa bez zmian. Opis podłączenia klientów:
`docs/MCP-ODCZYT.md`.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import traceback
from collections.abc import Sequence
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path, PurePath
from typing import Any

from eliczydlo.bledy import BladProgramuError, KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.klienci import polecenia, sesja, zdalne
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class ArgumentNarzedzia:
    """Jeden argument narzędzia: napis albo liczba całkowita. Mocniejsze
    typy (data, kwota) zostawiamy usługom — tam stoi ich walidacja i ich
    komunikat odmowy."""

    nazwa: str
    opis: str
    typ: type[int] | type[str] = str


@dataclass(frozen=True)
class NarzedzieOdczytu:
    """Jedno narzędzie serwera: nazwa widziana przez klienta MCP i nazwa
    adaptera z `ODCZYTY_LOKALNE`. Pola są 1:1 — jedno narzędzie, jeden
    adapter, żadnych kompozycji i żadnych decyzji w tym module."""

    nazwa: str
    adapter: str
    opis: str
    argumenty: tuple[ArgumentNarzedzia, ...] = ()


#: Zestaw narzędzi serwera: KPiR, rejestry VAT, podatki, terminy, skrzynka
#: pracy i kontrahenci. Każda nazwa w polu `adapter` MUSI stać na
#: `klienci.zdalne.ODCZYTY_LOKALNE`. Pilnuje tego reguła 21 w testach
#: architektury i runtime w `_adapter_odczytu`.
NARZEDZIA: tuple[NarzedzieOdczytu, ...] = (
    NarzedzieOdczytu(
        "pulpit",
        # Kopia ksiąg, nie serwer: zaległości VAT bez XML zakupu wracają z powodem, a nie kwotą.
        "pobierz_dane_pulpitu_z_kopii",
        "Ekran Pulpitu z kopii ksiąg na tym komputerze: stan księgi na rok, najbliższe terminy urzędowe, "
        "miesiące bez wpisów, blokady konfiguracji i zaległości.",
        (ArgumentNarzedzia("rok", "rok księgowy, np. 2026", int),),
    ),
    NarzedzieOdczytu(
        "kpir_wiersze",
        "pobierz_wiersze_ksiegi",
        "Wiersze księgi przychodów i rozchodów (KPiR) za rok. Każdy wiersz niesie "
        "kwoty z dekretu i sumy narastające od początku roku; sum miesięcznych wynik "
        "nie zawiera.",
        (ArgumentNarzedzia("rok", "rok księgowy, np. 2026", int),),
    ),
    NarzedzieOdczytu(
        "vat_sprzedaz",
        "pobierz_faktury_sprzedazy",
        "Faktury sprzedaży za rok z numerami KSeF i kwotą brutto, o każdym statusie, "
        "także szkicach i odrzuconych. To nie jest rejestr VAT: nie ma w nim netto ani "
        "VAT i nie odróżnia faktur weszłych do rejestru od pozostałych.",
        (ArgumentNarzedzia("rok", "rok księgowy, np. 2026", int),),
    ),
    NarzedzieOdczytu(
        "vat_zakup",
        "pobierz_faktury_zakupu",
        "Faktury zakupu za rok pobrane z KSeF, także w kwarantannie, pominięte i "
        "niezaksięgowane. To nie jest rejestr VAT zakupu: nie odróżnia faktur weszłych "
        "do rejestru od pozostałych.",
        (ArgumentNarzedzia("rok", "rok księgowy, np. 2026", int),),
    ),
    NarzedzieOdczytu(
        "podatki_zaliczka",
        "pobierz_dane_zaliczki",
        "Dane ekranu Podatki za miesiąc: zaliczka PIT narastająco, składka "
        "zdrowotna i podstawy, dokładnie jak je liczy program.",
        (ArgumentNarzedzia("miesiac", "miesiąc w zapisie RRRR-MM, np. 2026-08", str),),
    ),
    NarzedzieOdczytu(
        "podatki_platnosci",
        "pobierz_dane_platnosci",
        "Zobowiązania miesiąca z terminami płatności i instrukcją rachunku "
        "(mikrorachunek podatkowy, rachunek składkowy) — zakładka Płatności.",
        (ArgumentNarzedzia("okres", "miesiąc w zapisie RRRR-MM, np. 2026-08", str),),
    ),
    NarzedzieOdczytu(
        "skrzynka_pracy",
        # Kopia ksiąg, nie serwer: certyfikat KSeF leży w sekretach serwera, a MCP działa na tym komputerze.
        "pobierz_skrzynke_pracy_z_kopii",
        "Skrzynka pracy: wszystko, co czeka na właściciela — kroki "
        "rozliczenia, zamknięcia, terminy z terminarza — za podany miesiąc. "
        "Pusty napis znaczy miesiąc bieżący.",
        (ArgumentNarzedzia("okres", "RRRR-MM albo pusty napis dla miesiąca bieżącego", str),),
    ),
    NarzedzieOdczytu(
        "kontrahenci",
        "pobierz_wiersze_kontrahentow",
        "Kartoteka kontrahentów z rachunkami i stanem weryfikacji na "
        "białej liście VAT, taka jak na ekranie Kontrahenci.",
    ),
)


def _narzedzie(nazwa: str) -> NarzedzieOdczytu:
    """Narzędzie z rejestru albo odmowa z listą tego, co jest. Nazwa
    nieznana nie ma zastępczego „podobnego narzędzia” — klient ma dostać
    dokładną listę i wybrać sam."""
    for narzedzie in NARZEDZIA:
        if narzedzie.nazwa == nazwa:
            return narzedzie
    raise BladProgramuError(
        f"Serwer MCP nie ma narzędzia „{nazwa}”. Dostępne narzędzia: "
        + ", ".join(narzedzie.nazwa for narzedzie in NARZEDZIA)
        + ".",
        kod="mcp.narzedzie_nieznane",
    )


def _adapter_odczytu(nazwa_adaptera: str):
    """Funkcja adaptera PO NAZWIE z rejestru, z odmową PRZED `getattr`:
    nazwa spoza `ODCZYTY_LOKALNE` nigdy nie dojgnie do funkcji. To jest
    runtime'owa strona tej samej krajnicy, której w źródle pilnuje
    reguła 21."""
    if nazwa_adaptera not in zdalne.ODCZYTY_LOKALNE:
        raise BladProgramuError(
            f"Adapter „{nazwa_adaptera}” nie jest odczytem lokalnym. Serwer "
            "MCP woła wyłącznie funkcje z `klienci.zdalne.ODCZYTY_LOKALNE`; "
            "zapisy, wysyłki i kolejka są wyłącznie dla okna, strony i "
            "wiersza poleceń.",
            kod="mcp.adapter_poza_odczytami",
        )
    return getattr(polecenia, nazwa_adaptera)


def schemat_narzedzia(narzedzie: NarzedzieOdczytu) -> dict[str, Any]:
    """Schemat argumentów JSON Schema dla jednego narzędzia."""
    wlasciwosci: dict[str, Any] = {}
    for argument in narzedzie.argumenty:
        wlasciwosci[argument.nazwa] = {
            "type": "integer" if argument.typ is int else "string",
            "description": argument.opis,
        }
    return {
        "type": "object",
        "properties": wlasciwosci,
        "required": [argument.nazwa for argument in narzedzie.argumenty],
        "additionalProperties": False,
    }


def opis_narzedzi() -> list[dict[str, Any]]:
    """Czysta lista narzędzi jako dane — bez pakietu `mcp`. Tę samą listę
    widzi protokół (`uruchom`), test architektury i testy stdio, więc
    lista narzędzi na łączu nie może rozjechać się z rejestrem."""
    return [
        {
            "name": narzedzie.nazwa,
            "description": narzedzie.opis,
            "inputSchema": schemat_narzedzia(narzedzie),
            "annotations": {"readOnlyHint": True},
        }
        for narzedzie in NARZEDZIA
    ]


_OKRES_MIESIAC = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def _argumenty(
    narzedzie: NarzedzieOdczytu, argumenty: dict[str, Any] | None
) -> list[Any]:
    """Argumenty z żądania MCP na pozycyjną listę dla adaptera, z odmową
    dla nadmiaru, braków i złych typów. Adapter sam dalej waliduje treść
    (format okresu, rok) — tutaj tylko kształt."""
    dane = dict(argumenty) if argumenty else {}
    nadmiarowe = sorted(set(dane) - {a.nazwa for a in narzedzie.argumenty})
    if nadmiarowe:
        raise NieprawidloweDaneError(
            f"Narzędzie „{narzedzie.nazwa}” nie przyjmuje argumentów: "
            + ", ".join(nadmiarowe)
            + ".",
            kod="mcp.argument_nadmiarowy",
        )
    pozycyjne: list[Any] = []
    for argument in narzedzie.argumenty:
        if argument.nazwa not in dane:
            raise NieprawidloweDaneError(
                f"Narzędzie „{narzedzie.nazwa}” wymaga argumentu "
                f"„{argument.nazwa}”: {argument.opis}.",
                kod="mcp.argument_brak",
            )
        wartosc = dane[argument.nazwa]
        if argument.typ is int:
            if isinstance(wartosc, bool) or not isinstance(wartosc, int):
                raise NieprawidloweDaneError(
                    f"Argument „{argument.nazwa}” ma być liczbą całkowitą, "
                    f"jest: {wartosc!r}.",
                    kod="mcp.argument_typ",
                )
        elif not isinstance(wartosc, str):
            raise NieprawidloweDaneError(
                f"Argument „{argument.nazwa}” ma być napisem, jest: {wartosc!r}.",
                kod="mcp.argument_typ",
            )
        if argument.nazwa in ("okres", "miesiac") and wartosc and not _OKRES_MIESIAC.fullmatch(wartosc):
            raise NieprawidloweDaneError(
                f"Argument „{argument.nazwa}” ma zapis RRRR-MM z miesiącem 01-12, jest: {wartosc!r}.",
                kod="mcp.argument_okres",
            )
        pozycyjne.append(wartosc)
    return pozycyjne


def _do_json(wartosc: Any) -> Any:
    """Wynik adaptera na czysty JSON: dataclassa na słownik z nazwami pól,
    `Decimal` na napis w zapisie pozycyjnym (kwota nigdy nie jest liczbą
    JSON — ta sama zasada co w kodeku łącza zdalnego), data na ISO 8601,
    `Path` na samą nazwę pliku (katalog nie wychodzi poza program, patrz
    `_do_json_pola`). Typ spoza tej listy to odmowa, nigdy zgadywanie."""
    if wartosc is None or isinstance(wartosc, (bool, int, str)):
        return wartosc
    if isinstance(wartosc, Decimal):
        if not wartosc.is_finite():
            raise BladProgramuError(
                f"Kwota {wartosc} nie ma zapisu pozycyjnego.",
                kod="mcp.wynik_kwota",
            )
        return format(wartosc, "f")
    if isinstance(wartosc, (datetime, date)):
        return wartosc.isoformat()
    if isinstance(wartosc, PurePath):
        return _nazwa_pliku(str(wartosc))
    if is_dataclass(wartosc) and not isinstance(wartosc, type):
        return {
            pole.name: _do_json_pola(pole.name, getattr(wartosc, pole.name))
            for pole in fields(wartosc)
        }
    if isinstance(wartosc, (list, tuple)):
        return [_do_json(element) for element in wartosc]
    if isinstance(wartosc, (frozenset, set)):
        elementy = [_do_json(element) for element in wartosc]
        if not all(isinstance(element, str) for element in elementy):
            raise BladProgramuError(
                "Zbiór w wyniku narzędzia MCP ma prawo być tylko zbiorem napisów.",
                kod="mcp.wynik_zbior",
            )
        return sorted(elementy)
    if isinstance(wartosc, dict):
        return {str(klucz): _do_json(element) for klucz, element in wartosc.items()}
    raise BladProgramuError(
        f"Wynik narzędzia MCP zawiera typ "
        f"{type(wartosc).__module__}.{type(wartosc).__qualname__}, którego "
        "nie da się zapisać jako JSON bez zgadywania. Dopytaj o niego właściciela "
        "albo ogranicz narzędzie do adapterów o prostszych wynikach.",
        kod="mcp.wynik_typ",
    )


def _do_json_pola(nazwa: str, wartosc: Any) -> Any:
    """Pole `sciezka*` niesie ścieżkę pliku na dysku podmiotu, z katalogiem.
    Do wyniku idzie sama nazwa pliku: model nie potrzebuje katalogu, a okno
    otwiera plik ze swojej bazy, nie z wyniku narzędzia."""
    if nazwa.startswith("sciezka") and isinstance(wartosc, str):
        return _nazwa_pliku(wartosc)
    return _do_json(wartosc)


def _nazwa_pliku(sciezka: str) -> str:
    """Ostatni segment ścieżki, z `/` i `\\`: ścieżka mogła powstać na Windows."""
    return re.split(r"[\\/]", sciezka)[-1]


_SLOWO = r"[^\\/\s'\"“”„,;()\[\]]+"

#: Ścieżka w tekście komunikatu, gdy nie da się jej rozpoznać po korzeniu z configu:
#: `/katalog/...`, `C:\katalog\...`, `\\serwer\udział\...`, `.\...`, `./...`, `~/...`.
#: Segment katalogu może mieć dwa słowa (`Jan Kowalski` w `C:\Users\Jan Kowalski\...`,
#: nazwa konta Windows), ostatni segment nie ma spacji, więc zdanie po ścieżce zostaje.
#: Numer `FV/2026/1` nie jest ścieżką: ukośnik stoi przy literze albo cyfrze.
_SCIEZKA_W_TEKSCIE = re.compile(
    r"(?<![\w/\\.~])(?:[A-Za-z]:|\.{1,2}|~)?[\\/]+"
    rf"(?:{_SLOWO}(?: {_SLOWO})?[\\/]+)*{_SLOWO}"
)


def _korzenie(cfg: Konfiguracja) -> list[str]:
    """Ścieżki, które program zna z configu, katalogu domowego i tymczasowego,
    w zapisie systemowym i z `/`, najdłuższe pierwsze. Zamienia się je na
    znacznik PRZED regułą kształtu: tylko one wiernie niosą spacje (nazwa konta
    w `C:\\Users\\Jan Kowalski`), a z samego kształtu nie widać, gdzie taka
    ścieżka się kończy."""
    kandydaci: list[Path] = [cfg.katalog_glowny, Path.home(), Path(tempfile.gettempdir())]
    if cfg.sciezka_config is not None:
        kandydaci.append(cfg.sciezka_config)
    for klucz, wartosc in cfg.dane_surowe.get("sciezki", {}).items():
        if isinstance(wartosc, str):
            kandydaci.append(cfg.sciezka(klucz))
    korzenie: set[str] = set()
    for kandydat in kandydaci:
        bezwzgledna = kandydat.resolve()
        if bezwzgledna.parent == bezwzgledna:
            # Korzeń dysku albo `/`: zamieniłby cały tekst komunikatu.
            continue
        korzenie.update({str(bezwzgledna), bezwzgledna.as_posix()})
    return sorted(korzenie, key=len, reverse=True)


def _bez_sciezek(tekst: str, korzenie: Sequence[str] = ()) -> str:
    """Najpierw znane korzenie razem z ogonem ścieżki, potem reguła kształtu jako
    druga siatka. Korzeń kończy się na granicy nazwy, więc `/tmp` nie zjada
    `/tmpfoo`."""
    if korzenie:
        alternatywy = "|".join(re.escape(korzen) for korzen in korzenie)
        korzen_re = re.compile(
            rf"(?:{alternatywy})(?!\w)(?:[\\/][^\s'\"“”„,;()\[\]]*)?"
        )
        tekst = korzen_re.sub("<ścieżka>", tekst)
    return _SCIEZKA_W_TEKSCIE.sub("<ścieżka>", tekst)


def _bez_sciezek_w_wyniku(wartosc: Any, korzenie: Sequence[str]) -> Any:
    """Napisy w udanym wyniku bez ścieżek z programu. Pola `sciezka*` niosą już samą nazwę
    pliku, ale teksty (naprawa, bledy_zrodel, terminy_uwaga) niosą `str(wyjątku)` i pełną
    ścieżkę XML, która zdradza katalog i nazwę konta."""
    if isinstance(wartosc, str):
        return _bez_sciezek(wartosc, korzenie)
    if isinstance(wartosc, list):
        return [_bez_sciezek_w_wyniku(element, korzenie) for element in wartosc]
    if isinstance(wartosc, dict):
        return {klucz: _bez_sciezek_w_wyniku(element, korzenie) for klucz, element in wartosc.items()}
    return wartosc


def _komunikat_odmowy(odmowa: BladProgramuError, korzenie: Sequence[str] = ()) -> str:
    """Odmowa domenowa dla klienta MCP: kod i treść bez ścieżek. Treść
    z pełnymi ścieżkami zostaje w programie."""
    return f"{odmowa.kod or 'bez kodu'}: {_bez_sciezek(str(odmowa), korzenie)}"


async def _odczyt_dla_klienta(
    cfg: Konfiguracja, nazwa: str, argumenty: dict[str, Any] | None
) -> str:
    """Wywołanie narzędzia dla klienta MCP. Odmowa domenowa wychodzi jako
    `kod: treść bez ścieżek`, nieznany wyjątek jako ogólny komunikat (może
    nieść ścieżki z `OSError` albo `sqlite3.Error`), a szczegóły idą na stderr.
    Wyjątek z tej funkcji SDK zwraca jako błąd narzędzia (`isError`).
    Adapter blokuje (sqlite, schtasks, systemctl do 20 s), więc idzie w wątek,
    żeby pętla protokołu nie stanąła w trakcie odpowiedzi."""
    from anyio import to_thread

    try:
        return await to_thread.run_sync(_wykonaj_narzedzie, cfg, nazwa, argumenty)
    except BladProgramuError as odmowa:
        raise ValueError(_komunikat_odmowy(odmowa, _korzenie(cfg))) from None
    except Exception:
        traceback.print_exc(file=sys.stderr)
        raise RuntimeError(
            f"Narzędzie „{nazwa}” nie dało wyniku z przyczyny po stronie programu. "
            "Szczegóły są na stderr serwera MCP."
        ) from None


def _wykonaj_narzedzie(
    cfg: Konfiguracja, nazwa: str, argumenty: dict[str, Any] | None
) -> str:
    """Jedno narzędzie od strony bazy: otwarcie tylko do odczytu, koperta
    polecenia, adapter z rejestru, zamknięcie bazy. Wynik — jeden napis
    JSON do `TextContent`."""
    narzedzie = _narzedzie(nazwa)
    adapter = _adapter_odczytu(narzedzie.adapter)
    pozycyjne = _argumenty(narzedzie, argumenty)
    conn = sesja.otworz_baze_do_odczytu(cfg)
    kontekst = Kontekst.nowy(
        entity_id=cfg.firma_nip, source="cli", reason=f"mcp: {narzedzie.nazwa}"
    )
    try:
        with operacja(conn, kontekst):
            wynik = adapter(cfg, conn, *pozycyjne, kontekst=kontekst)
    finally:
        conn.close()
    return json.dumps(_bez_sciezek_w_wyniku(_do_json(wynik), _korzenie(cfg)), ensure_ascii=False)


def _brak_pakietu_mcp(blad: ImportError) -> bool:
    """Prawda, gdy brakuje samego pakietu `mcp` (albo jego podmodułu). Zainstalowany
    pakiet z błędem w środku (zepsuta instalacja, nie ta wersja) to inny komunikat."""
    if not isinstance(blad, ModuleNotFoundError):
        return False
    return blad.name == "mcp" or (blad.name or "").startswith("mcp.")


def uruchom(sciezka_config: str | None = None) -> int:
    """`eliczydlo mcp`: pętla protokołu MCP na stdio, do zamknięcia łącza
    przez klienta. Zwraca kod wyjścia procesu.

    Wszystko, co ma powiedzieć człowiekowi, idzie na stderr — stdout od
    pierwszej chwili należy do protokołu."""
    try:
        import anyio

        import mcp.types as typy
        from mcp.server.lowlevel import Server as SerwerMcp
        from mcp.server.stdio import stdio_server
    except ImportError as blad:
        if _brak_pakietu_mcp(blad):
            print(
                "BŁĄD: serwer MCP wymaga pakietu `mcp` (oficjalny SDK protokołu). "
                "Z katalogu src zainstaluj dodatek: pip install -e \".[mcp]\" "
                "(opis w docs/MCP-ODCZYT.md).",
                file=sys.stderr,
            )
        else:
            print(
                "BŁĄD: pakiet `mcp` jest zainstalowany, ale nie daje się z niego wczytać "
                f"({blad}). Zainstaluj go ponownie: pip install --force-reinstall \"mcp>=1.30.0,<2\".",
                file=sys.stderr,
            )
        return 1
    try:
        cfg = core_config.wczytaj(sciezka_config=sciezka_config)
    except KonfiguracjaError as odmowa:
        print(f"BŁĄD: {odmowa}", file=sys.stderr)
        return 1

    serwer = SerwerMcp("eliczydlo")

    # Bez parametru: SDK rozwiązuje adnotację żądania w globalach modułu, a `typy`
    # jest lokalne dla `uruchom`, więc handler z argumentem padałby na `func()`.
    @serwer.list_tools()
    async def _lista_narzedzi() -> list[typy.Tool]:
        return [
            typy.Tool(
                name=opis["name"],
                description=opis["description"],
                inputSchema=opis["inputSchema"],
                annotations=typy.ToolAnnotations(readOnlyHint=True),
            )
            for opis in opis_narzedzi()
        ]

    @serwer.call_tool()
    async def _wywolanie(
        nazwa: str, argumenty: dict[str, Any] | None
    ) -> list[typy.TextContent]:
        return [
            typy.TextContent(
                type="text", text=await _odczyt_dla_klienta(cfg, nazwa, argumenty)
            )
        ]

    async def _petla() -> None:
        async with stdio_server() as (czytaj, pisz):
            await serwer.run(czytaj, pisz, serwer.create_initialization_options())

    anyio.run(_petla)
    return 0

