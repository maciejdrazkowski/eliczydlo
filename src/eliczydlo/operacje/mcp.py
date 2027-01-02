"""Serwer MCP tylko do odczytu: `eliczydlo mcp` na stdio dla klientów MCP.

Narzędziem jest operacja odczytu firmy z wierszem `tak` w `narzedzia_mcp.tsv`. Wykonanie idzie przez
`operacje.wykonanie.odczytaj` z wejściem CLI i bazą tylko do odczytu. Zapis, sieć, wynik-plik, pola poufne,
pola pozycji i pliki wejściowe nie są narzędziami, nawet z `tak`, bo protokół przenosi tylko napisy.
Pakiet `mcp` (oficjalny SDK protokołu) jest zależnością opcjonalną i importuje się dopiero w `uruchom`.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import tomllib
import typing
from collections.abc import Awaitable, Callable
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from functools import partial
from pathlib import Path, PurePath

from eliczydlo.operacje.deklaracja import PoleWejscia, Skutek, WynikPlik, Zakres, typy_pol
from eliczydlo.operacje.rejestr import OperacjaRejestru, Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, sesja, sprawdz_baze_firmy
from eliczydlo.operacje.wejscie_danych import teksty_z_json, z_tekstow
from eliczydlo.operacje.wykonanie import odczytaj
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.pliki import Plik

PLIK_ZGOD = Path(__file__).with_name("narzedzia_mcp.tsv")
WYKONAWCA = Wykonawca(osoba="mcp", wejscie=Wejscie.CLI)
NAGLOWEK_ZGOD = ("klucz", "dostep", "powod")
TAK = "tak"
NIE = "nie"
KOD_NIEZNANE = "operacje.mcp_nieznane"
KOD_BRAK_PAKIETU = "operacje.mcp_brak_pakietu"
KOD_BLAD_PROGRAMU = "operacje.blad_programu"
ZNACZNIK_SCIEZKI = "<ścieżka>"
# Ogon ścieżki nie kończy się kropką, bo kropka na końcu zdania należy do zdania
_OGON_SCIEZKI = r"[\\/](?:[^\s'\"“”„,;()\[\]]*[^\s'\"“”„,;()\[\].])?"

logger = logging.getLogger(__name__)


class BladNarzedzia(Exception):
    """Odmowa narzędzia dla klienta MCP. Tekst ma kod i treść, bez ścieżek z configu."""

    def __init__(self, tekst: str) -> None:
        super().__init__(tekst)
        self.tekst = tekst


def nazwa_narzedzia(op: OperacjaRejestru) -> str:
    # Klucz z kropką nie wchodzi do nazwy narzędzia, więc kropkę zamienia się na podkreślenie
    return op.klucz.replace(".", "_")


def narzedzia(rejestr: Rejestr, zgody: Path) -> tuple[OperacjaRejestru, ...]:
    """Operacje wystawione jako narzędzia: odczyt firmy z wierszem `tak`. Operacja bez wiersza nie jest wystawiona."""
    tak = {klucz for klucz, dostep in _wczytaj_zgody(zgody).items() if dostep == TAK}
    wybrane = [op for op in rejestr.wszystkie() if op.klucz in tak and _czy_narzedzie(op)]
    return tuple(sorted(wybrane, key=lambda op: op.klucz))


def sprawdz_zgody(rejestr: Rejestr, zgody: Path) -> tuple[str, ...]:
    """Spis zgód zgodny z rejestrem: każda operacja odczytu ma wiersz, każdy wiersz ma operację. Pusta krotka to zgoda."""
    wiersze = _wczytaj_zgody(zgody)
    operacje = {op.klucz: op for op in rejestr.wszystkie()}
    brak = [
        f"{klucz}: operacja odczytu nie ma wiersza zgody"
        for klucz in sorted(operacje)
        if operacje[klucz].skutek is Skutek.ODCZYT and klucz not in wiersze
    ]
    obce = [f"{klucz}: wiersz zgody nie ma operacji w rejestrze" for klucz in sorted(wiersze) if klucz not in operacje]
    return tuple(brak + obce)


def dla_firmy(config: Path, sr: Srodowisko, kandydaci: tuple[OperacjaRejestru, ...]) -> tuple[OperacjaRejestru, ...]:
    """Narzędzia widoczne dla tej firmy: pomija operacje, których dostępność dla jej formy i dnia jest odmową."""
    dzien = sr.zegar.dzis()
    with sesja(sr, config, WYKONAWCA, tylko_odczyt=True) as k:
        return tuple(op for op in kandydaci if _dostepna(op, k, dzien))


def schemat(op: OperacjaRejestru) -> str:
    """JSON Schema argumentów narzędzia. Każde pole to napis, bo wejście operacji czyta napisy."""
    typy = typy_pol(op.polecenie)
    wlasciwosci: dict[str, object] = {}
    wymagane: list[str] = []
    for pole in op.pola:
        wlasciwosci[pole.nazwa] = {"type": "string", "description": _opis_pola(pole)}
        if _wymagane(pole, typy.get(pole.nazwa)):
            wymagane.append(pole.nazwa)
    schemat_narzedzia: dict[str, object] = {
        "type": "object",
        "properties": wlasciwosci,
        "required": wymagane,
        "additionalProperties": False,
    }
    return json.dumps(schemat_narzedzia, ensure_ascii=False)


def wykonaj_narzedzie(nazwa: str, argumenty: str, *, config: Path, sr: Srodowisko) -> str:
    """Wykonuje narzędzie i zwraca wynik jako JSON. Odmowa i błąd programu wychodzą jako `BladNarzedzia`."""
    korzenie = _korzenie(config)
    try:
        op = _narzedzie(nazwa, sr)
        dane = _dane(op, argumenty, korzenie)
        wynik = odczytaj(sr, config, WYKONAWCA, op, dane)
        return json.dumps(_do_json(wynik, korzenie), ensure_ascii=False)
    except BladNarzedzia:
        raise
    except Odmowa as odmowa:
        raise BladNarzedzia(_tekst_odmowy(odmowa.opis(), korzenie)) from None
    except Exception:
        # Szczegóły wyjątku idą do logu na stderr, a klient dostaje tylko ogólny komunikat
        logger.exception("Narzędzie MCP „%s” nie dało wyniku.", nazwa)
        raise BladNarzedzia(f"{KOD_BLAD_PROGRAMU}: Błąd programu.") from None


def uruchom(config: Path, sr: Srodowisko) -> int:
    """`eliczydlo mcp`: pętla protokołu MCP na stdio, do zamknięcia łącza przez klienta. Zwraca kod wyjścia.

    Wszystko, co ma powiedzieć człowiekowi, idzie na stderr, bo stdout należy do protokołu.
    """
    try:
        import mcp.types as typy
        from mcp.server.lowlevel import Server
        from mcp.server.stdio import stdio_server
    except ModuleNotFoundError as blad:
        if blad.name != "mcp" and not (blad.name or "").startswith("mcp."):
            raise
        opis = OpisOdmowy(
            kod=KOD_BRAK_PAKIETU,
            komunikat="Brakuje pakietu mcp.",
            co_dalej="Zainstaluj dodatek mcp.",
            pole=None,
            przepisy=(),
        )
        print(_tekst_odmowy(opis, ()), file=sys.stderr)
        return 1

    import anyio
    from anyio import to_thread

    try:
        sprawdz_baze_firmy(sr, config)
    except Odmowa as odmowa:
        print(_tekst_odmowy(odmowa.opis(), _korzenie(config)), file=sys.stderr)
        return 1

    serwer = Server("eliczydlo")

    # Dekoratory SDK nie mają adnotacji (mcp 1.30.0, `py.typed`), więc mypy czyta je jako nietypowane. Rejestracja idzie
    # przez zmienną o typie z parametru `func` z SDK: `list_tools` przyjmuje funkcję bez argumentów i zwraca tę samą.
    # Bez parametru SDK rozwiązuje adnotację żądania w globalach modułu, a `typy` jest lokalne dla `uruchom`.
    rejestruj_liste: Callable[
        [],
        Callable[
            [Callable[[], Awaitable[list[typy.Tool]]]],
            Callable[[], Awaitable[list[typy.Tool]]],
        ],
    ] = serwer.list_tools

    async def _lista_narzedzi() -> list[typy.Tool]:
        try:
            opisy = await to_thread.run_sync(_opisy, config, sr)
        except BladNarzedzia as blad:
            raise ValueError(blad.tekst) from None
        return [
            typy.Tool(
                name=nazwa,
                description=opis,
                inputSchema=json.loads(schemat_tekst),
                annotations=typy.ToolAnnotations(readOnlyHint=True),
            )
            for nazwa, opis, schemat_tekst in opisy
        ]

    rejestruj_liste()(_lista_narzedzi)

    # `call_tool` przyjmuje funkcję z nazwą narzędzia i argumentami, jak w parametrze `func` z SDK
    rejestruj_wywolanie: Callable[
        [],
        Callable[
            [Callable[..., Awaitable[list[typy.TextContent]]]],
            Callable[..., Awaitable[list[typy.TextContent]]],
        ],
    ] = serwer.call_tool

    async def _wywolanie(nazwa: str, argumenty: dict[str, object] | None) -> list[typy.TextContent]:
        tekst = json.dumps(argumenty or {}, ensure_ascii=False)
        try:
            wynik = await to_thread.run_sync(partial(wykonaj_narzedzie, nazwa, tekst, config=config, sr=sr))
        except BladNarzedzia as blad:
            raise ValueError(blad.tekst) from None
        return [typy.TextContent(type="text", text=wynik)]

    rejestruj_wywolanie()(_wywolanie)

    async def _petla() -> None:
        async with stdio_server() as (czytaj, pisz):
            await serwer.run(czytaj, pisz, serwer.create_initialization_options())

    anyio.run(_petla)
    return 0


def _opisy(config: Path, sr: Srodowisko) -> tuple[tuple[str, str, str], ...]:
    try:
        operacje = dla_firmy(config, sr, narzedzia(sr.rejestr, PLIK_ZGOD))
        return tuple((nazwa_narzedzia(op), op.opis, schemat(op)) for op in operacje)
    except Odmowa as odmowa:
        raise BladNarzedzia(_tekst_odmowy(odmowa.opis(), _korzenie(config))) from None
    except Exception:
        logger.exception("Lista narzędzi MCP nie powstała.")
        raise BladNarzedzia(f"{KOD_BLAD_PROGRAMU}: Błąd programu.") from None


def _narzedzie(nazwa: str, sr: Srodowisko) -> OperacjaRejestru:
    # Lista liczy się przy każdym wywołaniu, więc zgoda z pliku działa tak samo przy liście i przy wykonaniu
    for op in narzedzia(sr.rejestr, PLIK_ZGOD):
        if nazwa_narzedzia(op) == nazwa:
            return op
    opis = OpisOdmowy(
        kod=KOD_NIEZNANE,
        komunikat="Nie ma takiego narzędzia.",
        co_dalej="Wybierz narzędzie z listy.",
        pole=None,
        przepisy=(),
    )
    raise BladNarzedzia(_tekst_odmowy(opis, ()))


def _dane(op: OperacjaRejestru, argumenty: str, korzenie: tuple[str, ...]) -> object:
    teksty = teksty_z_json(op, argumenty)
    wynik = z_tekstow(op, teksty, {})
    if isinstance(wynik, tuple):
        if not wynik:
            raise ValueError(f"Operacja {op.klucz} nie zwróciła ani danych, ani odmowy.")
        raise BladNarzedzia("\n".join(_tekst_odmowy(opis, korzenie) for opis in wynik))
    return wynik


def _czy_narzedzie(op: OperacjaRejestru) -> bool:
    # Wejście i wynik mieszczą się w protokole: odczyt firmy, napisy bez plików i pól poufnych
    if op.skutek is not Skutek.ODCZYT or op.zakres is not Zakres.FIRMA or isinstance(op.wynik, WynikPlik):
        return False
    typy = typy_pol(op.polecenie)
    return all(
        not pole.poufne and not pole.pozycje and not _zawiera_plik(typy.get(pole.nazwa)) for pole in op.pola
    )


def _zawiera_plik(typ: object) -> bool:
    return typ is Plik or Plik in typing.get_args(typ)


def _dostepna(op: OperacjaRejestru, k: Kontekst, dzien: date) -> bool:
    if op.dostepnosc is None:
        return True
    try:
        return op.dostepnosc(k, dzien).odmowa is None
    except Odmowa:
        return False


def _opis_pola(pole: PoleWejscia) -> str:
    return " ".join(czesc for czesc in (pole.etykieta, pole.podpowiedz) if czesc)


def _wymagane(pole: PoleWejscia, typ: object) -> bool:
    # Pole nieobowiązkowe albo typu `X | None` nie jest wymagane, reszta jest
    return not pole.nieobowiazkowe and type(None) not in typing.get_args(typ)


def _wczytaj_zgody(zgody: Path) -> dict[str, str]:
    """Plik zgód: TSV z kolumnami klucz, dostep, powod. Zły wiersz to błąd programu, nie cicha zgoda."""
    linie = zgody.read_text(encoding="utf-8").splitlines()
    if not linie or tuple(linie[0].split("\t")) != NAGLOWEK_ZGOD:
        raise ValueError(f"Plik zgód {zgody} nie ma nagłówka {NAGLOWEK_ZGOD}.")
    dostepy: dict[str, str] = {}
    for numer, linia in enumerate(linie[1:], start=2):
        if not linia:
            continue
        czesci = linia.split("\t")
        if len(czesci) != 3:
            raise ValueError(f"Plik zgód {zgody}, wiersz {numer}: potrzeba 3 kolumn, jest {len(czesci)}.")
        klucz, dostep, powod = czesci
        if dostep not in (TAK, NIE):
            raise ValueError(f"Plik zgód {zgody}, wiersz {numer}: dostep ma być „tak” albo „nie”, jest „{dostep}”.")
        if dostep == NIE and not powod:
            raise ValueError(f"Plik zgód {zgody}, wiersz {numer}: odmowa nie ma powodu.")
        if klucz in dostepy:
            raise ValueError(f"Plik zgód {zgody}, wiersz {numer}: klucz {klucz} jest już w pliku.")
        dostepy[klucz] = dostep
    return dostepy


def _korzenie(config: Path) -> tuple[str, ...]:
    """Korzenie znane z configu: katalog firmy i ścieżki z `[sciezki]`. Tylko te zamieniają się na znacznik."""
    katalog = config.parent
    kandydaci = [katalog, katalog.resolve()]
    for wartosc in _sciezki_configu(config):
        sciezka = katalog / wartosc
        kandydaci.extend([sciezka, sciezka.resolve()])
    korzenie: set[str] = set()
    for kandydat in kandydaci:
        if kandydat.parent == kandydat:
            # Korzeń dysku zamieniłby cały tekst komunikatu
            continue
        korzenie.update({str(kandydat), kandydat.as_posix()})
    return tuple(sorted(korzenie, key=len, reverse=True))


def _sciezki_configu(config: Path) -> list[str]:
    try:
        with config.open("rb") as plik:
            dane = tomllib.load(plik)
    except (OSError, tomllib.TOMLDecodeError):
        return []
    sekcja = dane.get("sciezki")
    if not isinstance(sekcja, dict):
        return []
    return [wartosc for wartosc in sekcja.values() if isinstance(wartosc, str) and wartosc]


def _bez_korzeni(tekst: str, korzenie: tuple[str, ...]) -> str:
    if not korzenie:
        return tekst
    alternatywy = "|".join(re.escape(korzen) for korzen in korzenie)
    wzorzec = re.compile(rf"(?:{alternatywy})(?!\w)(?:{_OGON_SCIEZKI})?")
    return wzorzec.sub(ZNACZNIK_SCIEZKI, tekst)


def _tekst_odmowy(opis: OpisOdmowy, korzenie: tuple[str, ...]) -> str:
    pole = f"Pole „{opis.pole}”: " if opis.pole else ""
    tresc = f"{pole}{opis.komunikat} {opis.co_dalej}"
    return _bez_korzeni(f"{opis.kod}: {tresc}", korzenie)


def _do_json(wartosc: object, korzenie: tuple[str, ...]) -> object:
    """Wynik operacji jako dane JSON. Kwota zostaje napisem, a ścieżki z configu znikają."""
    if wartosc is None or isinstance(wartosc, (bool, int)):
        return wartosc
    if isinstance(wartosc, str):
        return _bez_korzeni(wartosc, korzenie)
    if isinstance(wartosc, Enum):
        return _do_json(wartosc.value, korzenie)
    if isinstance(wartosc, Decimal):
        if not wartosc.is_finite():
            raise ValueError(f"Kwota {wartosc} nie ma zapisu pozycyjnego.")
        return format(wartosc, "f")
    if isinstance(wartosc, (datetime, date)):
        return wartosc.isoformat()
    if isinstance(wartosc, PurePath):
        # Katalog pliku z programu nie wychodzi poza program, więc zostaje sama nazwa
        return wartosc.name
    if is_dataclass(wartosc) and not isinstance(wartosc, type):
        return {
            pole.name: _pole_json(pole.name, getattr(wartosc, pole.name), korzenie) for pole in fields(wartosc)
        }
    if isinstance(wartosc, (list, tuple)):
        return [_do_json(element, korzenie) for element in wartosc]
    if isinstance(wartosc, (set, frozenset)):
        elementy = [_do_json(element, korzenie) for element in wartosc]
        if not all(isinstance(element, str) for element in elementy):
            raise ValueError("Zbiór w wyniku narzędzia MCP ma prawo być tylko zbiorem napisów.")
        return sorted(str(element) for element in elementy)
    if isinstance(wartosc, dict):
        return {str(klucz): _do_json(element, korzenie) for klucz, element in wartosc.items()}
    raise ValueError(f"Wynik narzędzia MCP ma typ {type(wartosc).__qualname__}, którego nie da się zapisać jako JSON.")


def _pole_json(nazwa: str, wartosc: object, korzenie: tuple[str, ...]) -> object:
    # Pole `sciezka*` niesie ścieżkę na dysku podmiotu, więc do wyniku idzie sama nazwa pliku
    if nazwa.startswith("sciezka") and isinstance(wartosc, str):
        return re.split(r"[\\/]", wartosc)[-1]
    return _do_json(wartosc, korzenie)
