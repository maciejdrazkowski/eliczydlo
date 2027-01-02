"""Wiersz poleceń do operacji: `eliczydlo <modul> <operacja> …`.

Każde pole operacji staje się opcją, a wykonanie idzie tą samą drogą co strona.
Kody wyjścia: 0 wykonane, 1 odmowa lub odrzucenie, 2 zła składnia,
3 niepewne, 4 błąd programu, 5 w toku.
"""

from __future__ import annotations

import argparse
import calendar
import getpass
import hashlib
import json
import mimetypes
import os
import re
import shlex
import sys
import tomllib
import traceback
import types
import typing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.operacje import zadania
from eliczydlo.operacje.deklaracja import (
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WynikKarta,
    WynikLista,
    WynikPlik,
    Zakres,
    sprawdz_plik,
    typy_pol,
)
from eliczydlo.operacje.posrednik import ustaw_posrednika
from eliczydlo.operacje.srodowisko import KOD_BRAK_CONFIGU, srodowisko_programu
from eliczydlo.operacje.wejscie_danych import teksty_z_json, z_tekstow
from eliczydlo.operacje.wykonanie import (
    Wykonanie,
    Zlecenie,
    ZlecenieGrupy,
    odczytaj,
    przygotuj,
    przygotuj_wiele,
    wykonaj,
    wykonaj_wiele,
)
from eliczydlo.operacje.zdalny_klient import OdpowiedzDokumentu, koduj_dokument
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.kwoty import kwota_tekst, wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.slad import Kwota

if TYPE_CHECKING:
    from collections.abc import Iterable

    from _typeshed import DataclassInstance

    from eliczydlo.operacje.deklaracja import Nazwy
    from eliczydlo.operacje.rejestr import OperacjaRejestru, Rejestr
    from eliczydlo.operacje.srodowisko import Srodowisko
    from eliczydlo.operacje.wykonanie import Przygotowane, PrzygotowaneGrupy

WERSJA_JSON = 1
KOD_OK = 0
KOD_ODMOWA = 1
KOD_SKLADNIA = 2
KOD_NIEPEWNE = 3
KOD_BLAD = 4
KOD_W_TOKU = 5
# Wynik grupy dostaje kod najgorszego dokumentu, więc kody sprawdza się od najgorszego
KOLEJNOSC_GORSZYCH = (KOD_BLAD, KOD_NIEPEWNE, KOD_W_TOKU, KOD_ODMOWA, KOD_OK)
KOD_POUFNE_W_ARGUMENCIE = "operacje.pole_poufne_w_argumencie"
# Operacje, które nie czytają configu firmy. Ich `--config` może wskazywać plik, którego jeszcze nie ma.
_BEZ_CZYTANIA_CONFIGU = frozenset({"rdzen.firma_zaloz"})
KOD_BRAK_ZAPISZ_DO = "operacje.brak_zapisz_do"
KOD_BLAD_PROGRAMU = "operacje.blad_programu"
WZOR_ID = re.compile(r"[0-9a-f]{32}")
# Opcje, które program dopisuje sam przy wypisywaniu gotowego polecenia, więc nie przepisuje ich z wejścia
OPCJE_POTWIERDZENIA = ("--potwierdzam", "--id-polecenia", "--przepisz")
# Spis kluczy jest poleceniem programu, a nie operacją, więc nie ma w nim pól ani konfiguracji
SPIS_MODUL = "operacje"
# Zadania w tle i zdalne wejście to polecenia programu, obok modułów operacji
ZADANIA_POLECENIE = "zadania"
ZDALNIE_POLECENIE = "zdalnie"
MCP_POLECENIE = "mcp"
ZAKRESY_ZDALNE = ("odczyt", "pelny")


class _BladSkladni(Exception):
    """Wejście, którego nie da się odczytać jako polecenia. Kończy się kodem 2."""


@dataclass(frozen=True, slots=True)
class _Opcje:
    # Operacja programu może nie mieć configu, bo firmy jeszcze nie ma
    config: Path | None
    json: bool
    zapisz_do: Path | None
    id_polecenia: str
    potwierdzam: str | None
    przepisz: str | None
    argv: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Podane:
    # Pary zamiast słowników: pole dataclass nie niesie `dict`, a kształt danych widać już w typie.
    teksty: tuple[tuple[str, str], ...]
    pliki: tuple[tuple[str, Plik], ...]
    pole_wiele: str | None
    wiele: tuple[str, ...]


def zbuduj_parser(rejestr: Rejestr) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eliczydlo", description="Operacje programu z wiersza poleceń.", allow_abbrev=False
    )
    moduly = parser.add_subparsers(dest="modul", metavar="MODUL", required=True)
    spis = moduly.add_parser(SPIS_MODUL, help="spis kluczy operacji programu", allow_abbrev=False)
    spis.add_argument("--json", action="store_true", help="spis jako JSON z numerem wersji")
    zadania_parser = moduly.add_parser(
        ZADANIA_POLECENIE, help="wykonuje zadania w tle z kolejek firm", allow_abbrev=False
    )
    zadania_parser.add_argument(
        "--config", type=Path, action="append", required=True, help="config firmy; opcji można podać kilka"
    )
    zdalnie_parser = moduly.add_parser(
        ZDALNIE_POLECENIE, help="jedno żądanie zdalne z wejścia, jedna odpowiedź na wyjściu", allow_abbrev=False
    )
    zdalnie_parser.add_argument("--config", type=Path, required=True, help="config firmy")
    zdalnie_parser.add_argument("--zakres", choices=ZAKRESY_ZDALNE, required=True, help="zakres klucza zdalnego")
    zdalnie_parser.add_argument("--osoba", required=True, help="osoba, na której wykonuje się polecenie")
    mcp_parser = moduly.add_parser(MCP_POLECENIE, help="serwer MCP tylko do odczytu, na stdio", allow_abbrev=False)
    mcp_parser.add_argument("--config", type=Path, required=True, help="config firmy")
    operacje = rejestr.wszystkie()
    for modul in sorted({_modul(op) for op in operacje}):
        modul_parser = moduly.add_parser(modul, help=f"operacje modułu {modul}", allow_abbrev=False)
        polecenia = modul_parser.add_subparsers(dest="polecenie", metavar="OPERACJA", required=True)
        for op in operacje:
            if _modul(op) == modul:
                _dodaj_operacje(polecenia, op)
    return parser


def wypisz[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], wynik: Wykonanie[W], *, json: bool) -> None:
    if json:
        print(
            _koperta(
                stan=wynik.stan.name.lower(),
                id_polecenia=wynik.id_polecenia,
                wynik=wynik.wynik,
                odmowa=() if wynik.odmowa is None else (wynik.odmowa,),
                uwagi=wynik.uwagi,
                pliki=_pliki(wynik.wynik),
            )
        )
        return
    if wynik.powtorka:
        print("Zapisany wynik tego polecenia.")
    _wypisz_wynik(op, wynik.wynik)
    if wynik.odmowa is not None:
        _wypisz_odmowe(wynik.odmowa)
    for uwaga in wynik.uwagi:
        print(f"Uwaga: {uwaga}")
    _wypisz_stan(op, wynik)


def _dodaj_operacje(polecenia: argparse._SubParsersAction[argparse.ArgumentParser], op: OperacjaRejestru) -> None:
    parser = polecenia.add_parser(
        _nazwa_polecenia(op),
        help=_bez_procentow(op.nazwa),
        description=op.opis,
        epilog=f"Cofnięcie: {op.cofniecie}" if op.cofniecie else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.set_defaults(operacja=op)
    # Operacja programu działa bez firmy, więc config jest wymagany tylko dla operacji firmy
    parser.add_argument(
        "--config",
        required=op.zakres is Zakres.FIRMA,
        type=Path,
        metavar="PLIK",
        help="plik konfiguracji firmy",
    )
    parser.add_argument("--json", action="store_true", help="wynik jako JSON zamiast tekstu")
    parser.add_argument("--dane", type=Path, metavar="PLIK.json", help="pola tekstowe i pozycje w JSON")
    parser.add_argument(
        "--id-polecenia",
        metavar="ID",
        help="32 znaki szesnastkowe; to samo id i te same dane oddają zapisany wynik",
    )
    if op.potwierdzenie is not None:
        parser.add_argument(
            "--potwierdzam", metavar="SKROT", help="skrót z podglądu; bez niego program pokazuje podgląd"
        )
        parser.add_argument("--przepisz", metavar="TEKST", help="tekst przepisany z podglądu, gdy program o to prosi")
    if isinstance(op.wynik, WynikPlik):
        parser.add_argument("--zapisz-do", type=Path, metavar="PLIK", help="miejsce zapisu pliku z wyniku")
    _dodaj_pola(parser, op)


def _dodaj_pola(parser: argparse.ArgumentParser, op: OperacjaRejestru) -> None:
    typy = typy_pol(op.polecenie)
    wiele = _pole_wiele(op)
    for pole in op.pola:
        typ = _bez_braku(typy.get(pole.nazwa))
        if typing.get_origin(typ) is tuple:
            # Pozycje idą tylko przez --dane, bo jedna opcja nie opisze listy
            continue
        pomoc = pole.etykieta + (f" ({pole.podpowiedz})" if pole.podpowiedz else "")
        if isinstance(typ, type) and issubclass(typ, Enum):
            # Wybór przyjmuje nazwę członka, więc pomoc podaje tę samą pisownię
            pomoc += ": " + ", ".join(wartosc.name for wartosc in typ)
        if pole.poufne:
            # Pole poufne nie ma opcji w pomocy: wartość wolno podać tylko przez pytanie bez echa
            parser.add_argument(_flaga(pole.nazwa), dest=_dest(pole.nazwa), help=argparse.SUPPRESS)
            continue
        parser.add_argument(
            _flaga(pole.nazwa),
            dest=_dest(pole.nazwa),
            metavar=pole.nazwa.upper(),
            action="append" if pole.nazwa == wiele else "store",
            help=_bez_procentow(pomoc),
        )


def main(argv: list[str], sr: Srodowisko | None = None) -> int:
    srodowisko = sr if sr is not None else srodowisko_programu()
    if argv and argv[0].startswith("--config"):
        # Opcja --config idzie po nazwie operacji, więc przed nią argparse wziąłby ścieżkę za nazwę modułu
        return _skladnia("--config podaj po nazwie operacji: eliczydlo <modul> <operacja> --config PLIK")
    try:
        ns = zbuduj_parser(srodowisko.rejestr).parse_args(argv)
    except SystemExit as koniec:
        return koniec.code if isinstance(koniec.code, int) else KOD_SKLADNIA
    modul: object = getattr(ns, "modul")
    if modul == SPIS_MODUL:
        return _spis(srodowisko.rejestr, _flaga_json(ns))
    if modul == ZADANIA_POLECENIE:
        configi = tuple(_sciezki(ns, "config"))
        # Zadania idą do KSeF i Drive, więc bez pośrednika nie startują wcale.
        try:
            for zrodlo in sorted({_zrodlo_sekretow(config) for config in configi}):
                ustaw_posrednika(zrodlo, os.environ, wymagany=True)
        except Odmowa as odmowa:
            return _odmowa_wejscia((odmowa.opis(),), False)
        return zadania.uruchom(configi, srodowisko)
    if modul == ZDALNIE_POLECENIE:
        return _zdalnie(srodowisko, ns)
    if modul == MCP_POLECENIE:
        return _mcp(srodowisko, ns)
    try:
        return _uruchom(srodowisko, _operacja(ns), ns, argv)
    except Odmowa as odmowa:
        return _odmowa_wejscia((odmowa.opis(),), _flaga_json(ns))
    except Exception:
        # Błąd programu to nie odmowa użytkownika: kod 4. Ślad idzie na stderr, bo stdout niesie wynik albo kopertę.
        _slad_bledu(_operacja(ns).klucz)
        return _blad_programu(_flaga_json(ns))


def _zdalnie(sr: Srodowisko, ns: argparse.Namespace) -> int:
    # Moduł zdalne importuje ten plik po kody i koperty, więc importuje się dopiero przy poleceniu
    from eliczydlo.operacje import zdalne

    config = _sciezka(ns, "config")
    osoba = _tekst_opcji(ns, "osoba")
    zakres = _tekst_opcji(ns, "zakres")
    if config is None or osoba is None or zakres is None:
        return _skladnia("zdalnie wymaga --config, --zakres i --osoba")
    zakres_zdalny = zdalne.ZakresZdalny.ODCZYT if zakres == "odczyt" else zdalne.ZakresZdalny.PELNY
    return zdalne.obsluz(
        sys.stdin.buffer,
        sys.stdout.buffer,
        config=config,
        zakres=zakres_zdalny,
        osoba=osoba,
        sr=sr,
    )


def _mcp(sr: Srodowisko, ns: argparse.Namespace) -> int:
    # Pakiet mcp to dodatek, więc moduł serwera importuje się dopiero przy poleceniu
    from eliczydlo.operacje import mcp

    config = _sciezka(ns, "config")
    if config is None:
        return _skladnia("mcp wymaga --config")
    return mcp.uruchom(config, sr)


def _spis(rejestr: Rejestr, json_wyj: bool) -> int:
    # Sortowanie po kluczu daje listom funkcji stałą kolejność, niezależną od kolejności modułów w rejestrze
    operacje = sorted(rejestr.wszystkie(), key=lambda op: op.klucz)
    if json_wyj:
        wiersze = [
            {"klucz": op.klucz, "nazwa": op.nazwa, "skutek": op.skutek.name.lower(), "zakres": op.zakres.name.lower()}
            for op in operacje
        ]
        print(json.dumps({"wersja": WERSJA_JSON, "operacje": wiersze}, ensure_ascii=False))
        return KOD_OK
    for op in operacje:
        print(f"{op.klucz}\t{op.nazwa}\t{op.skutek.name.lower()}\t{op.zakres.name.lower()}")
    return KOD_OK


def _uruchom[D: DataclassInstance, W, R, P](
    sr: Srodowisko, op: Operacja[D, W, R, P], ns: argparse.Namespace, argv: list[str]
) -> int:
    json_wyj = _flaga_json(ns)
    config = _sciezka(ns, "config")
    if config is None and op.zakres is Zakres.FIRMA:
        return _skladnia("brak --config")
    # Brak pliku configu to odmowa z krokiem dalej, a nie wyjątek z odczytu, bo wskaże go użytkownik.
    # Zakładanie firmy configu nie czyta: jego config powstaje w --katalog (RDZEN-1), więc brak pliku nie jest tu odmową.
    if config is not None and not config.is_file() and op.klucz not in _BEZ_CZYTANIA_CONFIGU:
        return _odmowa_wejscia(
            (
                _odmowa(
                    KOD_BRAK_CONFIGU,
                    "Nie ma pliku configu wskazanej firmy.",
                    "Wskaż istniejący config.toml firmy albo załóż firmę ponownie.",
                ),
            ),
            json_wyj,
        )
    # Operacja SIEC idzie do urzędu przez pośrednika, więc bez hasła odmawia przed dotknięciem danych.
    zrodlo = "" if config is None else _zrodlo_sekretow(config)
    ustaw_posrednika(zrodlo, os.environ, wymagany=op.skutek is Skutek.SIEC)
    zapisz_do = _sciezka(ns, "zapisz_do")
    if isinstance(op.wynik, WynikPlik) and zapisz_do is None:
        return _odmowa_wejscia(
            (
                _odmowa(
                    KOD_BRAK_ZAPISZ_DO,
                    "Wynik to plik, a nie podano --zapisz-do.",
                    "Podaj w --zapisz-do miejsce na plik.",
                ),
            ),
            json_wyj,
        )
    poufne = [pole for pole in op.pola if pole.poufne and _tekst_opcji(ns, _dest(pole.nazwa)) is not None]
    if poufne:
        return _odmowa_wejscia(
            tuple(
                _odmowa(
                    KOD_POUFNE_W_ARGUMENCIE,
                    "Pola poufnego nie podaje się w argumencie, bo argumenty widać na liście procesów.",
                    "Usuń opcję. Program zapyta o wartość bez echa.",
                    pole.nazwa,
                )
                for pole in poufne
            ),
            json_wyj,
        )
    id_polecenia = _id_polecenia(ns, sr)
    if id_polecenia is None:
        return _skladnia("--id-polecenia wymaga 32 znaków szesnastkowych")
    try:
        podane = _zbierz_pola(ns, op)
    except _BladSkladni as blad:
        return _skladnia(str(blad))
    except Odmowa as odmowa:
        return _odmowa_wejscia((odmowa.opis(),), json_wyj)
    opcje = _Opcje(
        config=config,
        json=json_wyj,
        zapisz_do=zapisz_do,
        id_polecenia=id_polecenia,
        potwierdzam=_tekst_opcji(ns, "potwierdzam"),
        przepisz=_tekst_opcji(ns, "przepisz"),
        argv=tuple(argv),
    )
    wykonawca = Wykonawca(osoba=_osoba(), wejscie=Wejscie.CLI)
    if op.potwierdzenie is None:
        return _bez_potwierdzenia(sr, op, wykonawca, opcje, podane)
    if op.potwierdzenie.wiele is not None:
        return _grupa(sr, op, wykonawca, opcje, podane)
    return _pojedynczo(sr, op, wykonawca, opcje, podane)


def _bez_potwierdzenia[D: DataclassInstance, W, R, P](
    sr: Srodowisko, op: Operacja[D, W, R, P], wykonawca: Wykonawca, opcje: _Opcje, podane: _Podane
) -> int:
    wynik = z_tekstow(op, _z_poufnymi(op, dict(podane.teksty)), dict(podane.pliki))
    if isinstance(wynik, tuple):
        return _odmowa_wejscia(wynik, opcje.json)
    if op.skutek is Skutek.ODCZYT:
        # Odczyt nie ma zapisu ani wiersza wykonania, więc idzie przez `odczytaj`, jak w zdalnym wejściu i na stronie
        try:
            odczytany = odczytaj(sr, opcje.config, wykonawca, op, wynik)
        except Odmowa as odmowa:
            return _odmowa_wejscia((odmowa.opis(),), opcje.json)
        return _zakoncz(
            op, Wykonanie(opcje.id_polecenia, op.klucz, StanWykonania.WYKONANE, odczytany, None, powtorka=False), opcje
        )
    wykonanie = wykonaj(
        sr,
        Zlecenie(config=opcje.config, wykonawca=wykonawca, op=op, dane=wynik, id_polecenia=opcje.id_polecenia),
    )
    return _zakoncz(op, wykonanie, opcje)


def _pojedynczo[D: DataclassInstance, W, R, P](
    sr: Srodowisko, op: Operacja[D, W, R, P], wykonawca: Wykonawca, opcje: _Opcje, podane: _Podane
) -> int:
    wynik = z_tekstow(op, dict(podane.teksty), dict(podane.pliki))
    if isinstance(wynik, tuple):
        return _odmowa_wejscia(wynik, opcje.json)
    if opcje.potwierdzam is None:
        try:
            przyg = przygotuj(sr, opcje.config, wykonawca, op, wynik)
        except Odmowa as odmowa:
            return _odmowa_wejscia((odmowa.opis(),), opcje.json)
        _wypisz_podglad(op, przyg, opcje)
        zgoda = _zgoda(opcje, przyg.skrot, przyg.przepisz)
        if zgoda is None:
            return KOD_ODMOWA
        skrot, przepisane = zgoda
    else:
        # Podgląd z potwierdzonym skrótem sprawdza wykonawca w sesji skutku. Powtórka zapisanego wyniku nie może
        # zależeć od podglądu liczonego po skutku, bo np. rachunek już ustawiony jako domyślny nie ma podglądu.
        skrot, przepisane = opcje.potwierdzam, opcje.przepisz
    dane = z_tekstow(op, _z_poufnymi(op, dict(podane.teksty)), dict(podane.pliki))
    if isinstance(dane, tuple):
        return _odmowa_wejscia(dane, opcje.json)
    wykonanie = wykonaj(
        sr,
        Zlecenie(
            config=opcje.config,
            wykonawca=wykonawca,
            op=op,
            dane=dane,
            id_polecenia=opcje.id_polecenia,
            skrot=skrot,
            przepisane=przepisane,
        ),
    )
    return _zakoncz(op, wykonanie, opcje)


def _grupa[D: DataclassInstance, W, R, P](
    sr: Srodowisko, op: Operacja[D, W, R, P], wykonawca: Wykonawca, opcje: _Opcje, podane: _Podane
) -> int:
    nazwa = podane.pole_wiele
    assert nazwa is not None, "wiele bez pola, a kontrola deklaracji tego nie dopuszcza"
    dokumenty: list[D] = []
    odmowy: list[OpisOdmowy] = []
    for wartosc in podane.wiele:
        wynik = z_tekstow(op, {**dict(podane.teksty), nazwa: wartosc}, dict(podane.pliki))
        if isinstance(wynik, tuple):
            odmowy.extend(wynik)
        else:
            dokumenty.append(wynik)
    if odmowy:
        return _odmowa_wejscia(odmowy, opcje.json)
    if opcje.potwierdzam is not None and dokumenty:
        # Z potwierdzeniem podgląd liczy samo wykonanie. Tutaj odmówiłby powtórce, bo wysłany dokument nie ma już podglądu.
        skrot, przepisane = opcje.potwierdzam, opcje.przepisz
    else:
        try:
            grupa = przygotuj_wiele(sr, opcje.config, wykonawca, op, tuple(dokumenty))
        except Odmowa as odmowa:
            return _odmowa_wejscia((odmowa.opis(),), opcje.json)
        if not dokumenty:
            _wypisz_zdania(grupa.zdania)
            return _skladnia("podaj co najmniej jeden dokument")
        _wypisz_grupe(op, grupa, opcje)
        zgoda = _zgoda(opcje, grupa.skrot, grupa.przepisz)
        if zgoda is None:
            return KOD_ODMOWA
        skrot, przepisane = zgoda
    wyniki = wykonaj_wiele(
        sr,
        ZlecenieGrupy(
            config=opcje.config,
            wykonawca=wykonawca,
            op=op,
            dane=tuple(dokumenty),
            id_polecenia=opcje.id_polecenia,
            # Wspólne id grupy jest też id polecenia, bo plan nie podaje osobnego id dla samej grupy
            id_grupy=opcje.id_polecenia,
            skrot=skrot,
            przepisane=przepisane,
        ),
    )
    for wykonanie in wyniki:
        wypisz(op, wykonanie, json=opcje.json)
    return _najgorszy([_kod(wykonanie.stan) for wykonanie in wyniki])


def _zakoncz[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], wykonanie: Wykonanie[W], opcje: _Opcje) -> int:
    if (
        opcje.zapisz_do is not None
        and wykonanie.stan is StanWykonania.WYKONANE
        and isinstance(wykonanie.wynik, Plik)
    ):
        try:
            _zapisz_plik(opcje.zapisz_do, wykonanie.wynik.tresc)
        except OSError as blad:
            print(f"eliczydlo: nie można zapisać {opcje.zapisz_do}: {blad}", file=sys.stderr)
            return KOD_BLAD
    wypisz(op, wykonanie, json=opcje.json)
    return _kod(wykonanie.stan)


def _zapisz_plik(sciezka: Path, tresc: bytes) -> None:
    # Plik powstaje obok celu i zastępuje go dopiero po pełnym zapisie, więc przerwany zapis nie psuje poprzedniej kopii
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    try:
        tymczasowy.write_bytes(tresc)
        os.replace(tymczasowy, sciezka)
    except OSError:
        tymczasowy.unlink(missing_ok=True)
        raise


def _wypisz_podglad[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], przyg: Przygotowane[P], opcje: _Opcje) -> None:
    skutki = _skutki(przyg.podglad)
    if opcje.json:
        print(_koperta(stan=None, id_polecenia=opcje.id_polecenia, podglad=przyg.podglad, skrot=przyg.skrot))
        return
    potwierdzenie = op.potwierdzenie
    assert potwierdzenie is not None, "podgląd bez potwierdzenia nie powstaje"
    for skutek in skutki:
        print(skutek)
    for kolumna in potwierdzenie.dane:
        print(f"{kolumna.naglowek}: {_tekst(_pole(przyg.podglad, kolumna.nazwa), kolumna.nazwy, kolumna.brak)}")
    print(potwierdzenie.pytanie(przyg.podglad))
    print(f"Skrót podglądu: {przyg.skrot}")
    if przyg.przepisz:
        print(f"Przepisz: {przyg.przepisz}")
    if not _interaktywnie(opcje):
        print(f"Aby wykonać, uruchom: {_polecenie(opcje, przyg.skrot, przyg.przepisz)}")


def _wypisz_grupe[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], grupa: PrzygotowaneGrupy[P], opcje: _Opcje) -> None:
    potwierdzenie = op.potwierdzenie
    wiele = potwierdzenie.wiele if potwierdzenie is not None else None
    assert wiele is not None, "podgląd grupy bez wiele nie powstaje"
    if opcje.json:
        print(
            _koperta(
                stan=None,
                id_polecenia=opcje.id_polecenia,
                podglad=tuple(dokument.podglad for dokument in grupa.dokumenty),
                skrot=grupa.skrot,
                uwagi=grupa.zdania,
            )
        )
        return
    # Zdania idą przed listą, żeby człowiek najpierw zobaczył, co obejmuje potwierdzenie
    _wypisz_zdania(grupa.zdania)
    for dokument in grupa.dokumenty:
        etykieta, wartosc = wiele.wiersz(dokument.podglad)
        print(f"{etykieta}: {wartosc}")
    print(wiele.pytanie(len(grupa.dokumenty)))
    print(f"Skrót podglądu grupy: {grupa.skrot}")
    if grupa.przepisz:
        print(f"Przepisz: {grupa.przepisz}")
    if not _interaktywnie(opcje):
        print(f"Aby wykonać, uruchom: {_polecenie(opcje, grupa.skrot, grupa.przepisz)}")


def _zgoda(opcje: _Opcje, skrot: str, przepisz: str) -> tuple[str, str | None] | None:
    """Pytanie o zgodę tylko w terminalu. Bez terminala zgoda przychodzi w wywołaniu z --potwierdzam."""
    if not _interaktywnie(opcje):
        return None
    if _pytaj("Wpisz TAK: ").strip() != "TAK":
        print("Anulowano, nic nie zapisano.")
        return None
    if opcje.przepisz is not None:
        return skrot, opcje.przepisz
    if przepisz:
        return skrot, _pytaj(f"Przepisz {przepisz}: ")
    return skrot, None


def _z_poufnymi[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], teksty: dict[str, str]) -> dict[str, str]:
    """Pyta o pola poufne dopiero wtedy, gdy są potrzebne do wykonania, nigdy w podglądzie."""
    wynik = dict(teksty)
    for pole in op.pola:
        if pole.poufne:
            wynik[pole.nazwa] = _sekret(pole.etykieta)
    return wynik


def _wypisz_wynik[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], wynik: W | None) -> None:
    if wynik is None:
        return
    rodzaj = op.wynik
    if isinstance(rodzaj, WynikKarta):
        print(rodzaj.zdanie(wynik))
        for kolumna in rodzaj.pola:
            print(f"{kolumna.naglowek}: {_tekst(_pole(wynik, kolumna.nazwa), kolumna.nazwy, kolumna.brak)}")
    elif isinstance(rodzaj, WynikLista):
        _wypisz_liste(rodzaj, wynik)
    elif isinstance(wynik, Plik):
        print(f"Plik {wynik.nazwa}, {len(wynik.tresc)} bajtów.")


def _wypisz_liste[R, W](lista: WynikLista[R], wynik: W) -> None:
    wiersze = _pole(wynik, "wiersze")
    if not isinstance(wiersze, tuple):
        raise TypeError("wiersze wyniku listy muszą być krotką")
    uwagi = _pole(wynik, "uwagi")
    if not isinstance(uwagi, tuple) or not all(isinstance(uwaga, str) for uwaga in uwagi):
        raise TypeError("uwagi wyniku listy muszą być krotką tekstów")
    if not wiersze:
        # Uwaga tłumaczy pustą listę, np. filtrem, więc wtedy zamiast ogólnego zdania o braku wpisów idzie ona
        if uwagi:
            for uwaga in uwagi:
                print(f"Uwaga: {uwaga}")
        else:
            print(lista.pusto)
        return
    print(" | ".join(kolumna.naglowek for kolumna in lista.kolumny))
    for wiersz in wiersze:
        print(" | ".join(_tekst(_pole(wiersz, k.nazwa), k.nazwy, k.brak) for k in lista.kolumny))
    for uwaga in uwagi:
        print(f"Uwaga: {uwaga}")


def _wypisz_stan[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], wynik: Wykonanie[W]) -> None:
    match wynik.stan:
        case StanWykonania.WYKONANE | StanWykonania.ODMOWA:
            return
        case StanWykonania.NIEPEWNE:
            print(f"Wynik nieznany, id polecenia: {wynik.id_polecenia}. Nie wysyłaj ponownie tym samym id.")
            if op.po_niepewnym:
                print(f"Sprawdź: {', '.join(op.po_niepewnym)}.")
        case StanWykonania.ZLECONE | StanWykonania.W_TOKU:
            print(f"Operacja w toku, id polecenia: {wynik.id_polecenia}.")
        case StanWykonania.BLAD:
            if wynik.odmowa is None:
                print(f"Błąd programu: {KOD_BLAD_PROGRAMU}, id polecenia: {wynik.id_polecenia}.")


def _wypisz_odmowe(odmowa: OpisOdmowy) -> None:
    print(odmowa.komunikat)
    print(odmowa.co_dalej)
    if odmowa.pole is not None:
        print(f"Pole: {odmowa.pole}")
    print(f"Kod: {odmowa.kod}")


def _wypisz_zdania(zdania: Iterable[str]) -> None:
    for zdanie in zdania:
        print(zdanie)


def _odmowa_wejscia(opisy: Iterable[OpisOdmowy], json_wyj: bool) -> int:
    lista = tuple(opisy)
    if json_wyj:
        print(_koperta(stan="odmowa", id_polecenia=None, odmowa=lista))
    else:
        for opis in lista:
            _wypisz_odmowe(opis)
    return KOD_ODMOWA


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str | None = None) -> OpisOdmowy:
    return OpisOdmowy(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole, przepisy=())


def _koperta(
    *,
    stan: str | None,
    id_polecenia: str | None,
    wynik: object = None,
    odmowa: Iterable[OpisOdmowy] = (),
    podglad: object = None,
    skrot: str | None = None,
    uwagi: Iterable[str] = (),
    pliki: Iterable[dict[str, object]] = (),
    dokumenty: Iterable[OdpowiedzDokumentu] | None = None,
) -> str:
    dane: dict[str, object] = {
        "wersja": WERSJA_JSON,
        "stan": stan,
        "id_polecenia": id_polecenia,
        "wynik": _json(wynik),
        "odmowa": [_json(opis) for opis in odmowa],
        "podglad": _json(podglad),
        "skrot": skrot,
        "pliki": list(pliki),
        "uwagi": list(uwagi),
    }
    # Pole dokumentów jest tylko przy wielu dokumentach, więc zwykłe wyjście zostaje takie samo
    if dokumenty is not None:
        dane["dokumenty"] = [koduj_dokument(dokument) for dokument in dokumenty]
    return json.dumps(dane, ensure_ascii=False)


def _json(obiekt: object) -> object:
    # Plik ma bajty, których kodek nie zapisuje; jego treść idzie do pliku, a w JSON zostają metadane
    if obiekt is None or isinstance(obiekt, Plik):
        return None
    zakodowany: object = json.loads(do_json(obiekt))
    return zakodowany


def _pliki(wynik: object) -> tuple[dict[str, object], ...]:
    if not isinstance(wynik, Plik):
        return ()
    return (
        {
            "nazwa": wynik.nazwa,
            "typ_mime": wynik.typ_mime,
            "bajty": len(wynik.tresc),
            "sha256": hashlib.sha256(wynik.tresc).hexdigest(),
        },
    )


def _polecenie(opcje: _Opcje, skrot: str, przepisz: str) -> str:
    czesci = [
        *_bez_opcji(opcje.argv, OPCJE_POTWIERDZENIA),
        "--id-polecenia",
        opcje.id_polecenia,
        "--potwierdzam",
        skrot,
    ]
    if przepisz:
        czesci += ["--przepisz", przepisz]
    return " ".join(["eliczydlo", *(shlex.quote(czesc) for czesc in czesci)])


def _bez_opcji(argv: tuple[str, ...], nazwy: tuple[str, ...]) -> list[str]:
    wynik: list[str] = []
    pomin_wartosc = False
    for token in argv:
        if pomin_wartosc:
            pomin_wartosc = False
        elif token in nazwy:
            pomin_wartosc = True
        elif not any(token.startswith(f"{nazwa}=") for nazwa in nazwy):
            wynik.append(token)
    return wynik


def _tekst(wartosc: object, nazwy: Nazwy, brak: str) -> str:
    if wartosc is None:
        return brak
    if isinstance(wartosc, bool):
        return "tak" if wartosc else "nie"
    if isinstance(wartosc, Enum):
        for wartosc_wyliczenia, napis in nazwy:
            if wartosc_wyliczenia is wartosc:
                return napis
        return wartosc.name.lower()
    if isinstance(wartosc, Kwota):
        return wartosc_tekst(wartosc.wartosc, wartosc.jednostka)
    if isinstance(wartosc, Decimal):
        return kwota_tekst(wartosc)
    if isinstance(wartosc, Okres):
        return _okres_tekst(wartosc)
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    return str(wartosc)


def _okres_tekst(okres: Okres) -> str:
    # Cały miesiąc pokazuje się jako RRRR-MM, bo tak wpisuje się go w poleceniu
    ostatni_dzien = calendar.monthrange(okres.do.year, okres.do.month)[1]
    caly_miesiac = (
        okres.od.year == okres.do.year
        and okres.od.month == okres.do.month
        and okres.od.day == 1
        and okres.do.day == ostatni_dzien
    )
    if caly_miesiac:
        return f"{okres.od.year:04d}-{okres.od.month:02d}"
    return f"{okres.od.isoformat()} do {okres.do.isoformat()}"


def _skutki(podglad: object) -> tuple[str, ...]:
    # Potwierdzenie bez skutków nie ma czego pokazać, więc pusta albo zła lista to błąd programu, nie pusty podgląd
    skutki = _pole(podglad, "skutki")
    if not isinstance(skutki, tuple) or not skutki or not all(isinstance(skutek, str) for skutek in skutki):
        raise TypeError("podgląd potwierdzenia musi mieć niepustą krotkę skutków tekstowych")
    return skutki


def _najgorszy(kody: list[int]) -> int:
    for kod in KOLEJNOSC_GORSZYCH:
        if kod in kody:
            return kod
    return KOD_OK


def _kod(stan: StanWykonania) -> int:
    match stan:
        case StanWykonania.WYKONANE:
            return KOD_OK
        case StanWykonania.ODMOWA:
            return KOD_ODMOWA
        case StanWykonania.NIEPEWNE:
            return KOD_NIEPEWNE
        case StanWykonania.BLAD:
            return KOD_BLAD
        case StanWykonania.ZLECONE | StanWykonania.W_TOKU:
            return KOD_W_TOKU


def _id_polecenia(ns: argparse.Namespace, sr: Srodowisko) -> str | None:
    podany = _tekst_opcji(ns, "id_polecenia")
    if podany is None:
        return sr.nowe_id()
    return podany if WZOR_ID.fullmatch(podany) else None


def _zbierz_pola(ns: argparse.Namespace, op: OperacjaRejestru) -> _Podane:
    teksty: dict[str, str] = {}
    dane = _sciezka(ns, "dane")
    if dane is not None:
        teksty.update(teksty_z_json(op, _czytaj_tekst(dane)))
    plikowe = _pola_plikow(op)
    pole_wiele = _pole_wiele(op)
    pliki: dict[str, Plik] = {}
    wiele: tuple[str, ...] = ()
    for pole in op.pola:
        nazwa = pole.nazwa
        # Wartość z --dane przepadłaby po cichu, bo te pola biorą dane z opcji albo z pytania
        if nazwa in teksty and pole.poufne:
            raise _BladSkladni(f"pole poufne {nazwa} podaje się pytaniem bez echa, a nie w --dane")
        if nazwa in teksty and nazwa == pole_wiele:
            raise _BladSkladni(f"pole wielokrotne {nazwa} podaje się opcjami, a nie w --dane")
        if nazwa == pole_wiele:
            wiele = tuple(_lista_opcji(ns, _dest(nazwa)))
            continue
        wartosc = _tekst_opcji(ns, _dest(nazwa))
        if wartosc is None:
            continue
        if nazwa in teksty:
            raise _BladSkladni(f"pole {nazwa} podano i w --dane, i w opcji")
        if nazwa in plikowe:
            pliki[nazwa] = _wczytaj_plik(pole, Path(wartosc))
        else:
            teksty[nazwa] = wartosc
    return _Podane(
        teksty=tuple(teksty.items()), pliki=tuple(pliki.items()), pole_wiele=pole_wiele, wiele=wiele
    )


def _czytaj_tekst(sciezka: Path) -> str:
    try:
        return sciezka.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as blad:
        raise _BladSkladni(f"nie można odczytać {sciezka}: {blad}") from blad


def _wczytaj_plik(pole: PoleWejscia, sciezka: Path) -> Plik:
    # Rozmiar i rozszerzenie sprawdza się przed czytaniem, żeby za duży plik nie trafił do pamięci
    try:
        rozmiar = sciezka.stat().st_size
    except OSError as blad:
        raise _BladSkladni(f"nie można odczytać {sciezka}: {blad}") from blad
    sprawdz_plik(pole, sciezka.name, rozmiar)
    try:
        tresc = sciezka.read_bytes()
    except OSError as blad:
        raise _BladSkladni(f"nie można odczytać {sciezka}: {blad}") from blad
    typ, _ = mimetypes.guess_type(sciezka.name)
    return Plik(nazwa=sciezka.name, typ_mime=typ or "application/octet-stream", tresc=tresc)


def _pola_plikow(op: OperacjaRejestru) -> frozenset[str]:
    typy = typy_pol(op.polecenie)
    return frozenset(pole.nazwa for pole in op.pola if _bez_braku(typy.get(pole.nazwa)) is Plik)


def _pole_wiele(op: OperacjaRejestru) -> str | None:
    # Wiele dokumentów ma jedno pole, a deklaracja pilnuje, że to liczba
    krok = op.potwierdzenie
    if krok is None or krok.wiele is None or not op.pola:
        return None
    return op.pola[0].nazwa


def _bez_braku(typ: object) -> object:
    # `X | None` to pole nieobowiązkowe; do wyboru opcji liczy się tylko X
    if typing.get_origin(typ) in (typing.Union, types.UnionType):
        czesci = [czesc for czesc in typing.get_args(typ) if czesc is not type(None)]
        if len(czesci) == 1:
            return czesci[0]
    return typ


def _modul(op: OperacjaRejestru) -> str:
    return op.klucz.split(".", 1)[0]


def _nazwa_polecenia(op: OperacjaRejestru) -> str:
    return op.klucz.split(".", 1)[1].replace("_", "-")


def _flaga(nazwa: str) -> str:
    return "--" + nazwa.replace("_", "-")


def _dest(nazwa: str) -> str:
    return f"pole_{nazwa}"


def _bez_procentow(tekst: str) -> str:
    # argparse formatuje pomoc jak napis z `%`, więc znak procentu trzeba podwoić
    return tekst.replace("%", "%%")


def _operacja(ns: argparse.Namespace) -> OperacjaRejestru:
    wybrana: object = getattr(ns, "operacja")
    assert isinstance(wybrana, Operacja), "parser ustawia operację dla każdej podkomendy"
    return wybrana


def _tekst_opcji(ns: argparse.Namespace, nazwa: str) -> str | None:
    wartosc: object = getattr(ns, nazwa, None)
    return wartosc if isinstance(wartosc, str) else None


def _sciezka(ns: argparse.Namespace, nazwa: str) -> Path | None:
    wartosc: object = getattr(ns, nazwa, None)
    return wartosc if isinstance(wartosc, Path) else None


def _sciezki(ns: argparse.Namespace, nazwa: str) -> list[Path]:
    wartosc: object = getattr(ns, nazwa, None)
    if not isinstance(wartosc, list):
        return []
    return [sciezka for sciezka in wartosc if isinstance(sciezka, Path)]


def _lista_opcji(ns: argparse.Namespace, nazwa: str) -> list[str]:
    wartosc: object = getattr(ns, nazwa, None)
    if not isinstance(wartosc, list):
        return []
    return [element for element in wartosc if isinstance(element, str)]


def _flaga_wlaczona(ns: argparse.Namespace, nazwa: str) -> bool:
    wartosc: object = getattr(ns, nazwa, False)
    return wartosc is True


def _zrodlo_sekretow(config: Path) -> str:
    """Wartość `[sekrety] zrodlo` z configu firmy. Pusty tekst znaczy brak pośrednika.

    Brak pliku albo sekcji daje pusty tekst, tak samo jak źródło inne niż systemd. Zepsuty TOML też daje pusty
    tekst, bo jego błąd zgłosi operacja, która config czyta. Tu nie ma po co go powtarzać.
    """
    if not config.is_file():
        return ""
    try:
        dane = tomllib.loads(config.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError:
        return ""
    sekcja: object = dane.get("sekrety")
    zrodlo: object = sekcja.get("zrodlo") if isinstance(sekcja, dict) else None
    return zrodlo if isinstance(zrodlo, str) else ""


def _flaga_json(ns: argparse.Namespace) -> bool:
    return _flaga_wlaczona(ns, "json")


def _pole(obiekt: object, nazwa: str) -> object:
    wartosc: object = getattr(obiekt, nazwa)
    return wartosc


def _terminal() -> bool:
    return sys.stdin.isatty()


def _interaktywnie(opcje: _Opcje) -> bool:
    # Wynik w JSON nie może dostać pytań, bo zepsułyby format
    return not opcje.json and _terminal()


def _pytaj(pytanie: str) -> str:
    return input(pytanie)


def _sekret(etykieta: str) -> str:
    if _terminal():
        return getpass.getpass(f"{etykieta}: ")
    return sys.stdin.readline().rstrip("\r\n")


def _osoba() -> str:
    return getpass.getuser()


def _skladnia(komunikat: str) -> int:
    print(f"eliczydlo: {komunikat}", file=sys.stderr)
    return KOD_SKLADNIA


def _slad_bledu(klucz: str) -> None:
    # Program nie zakłada pliku logu w wierszu poleceń, więc ślad wypisuje się wprost na stderr
    print(f"eliczydlo: błąd programu w operacji {klucz}", file=sys.stderr)
    traceback.print_exc(file=sys.stderr)


def _blad_programu(json_wyj: bool) -> int:
    if json_wyj:
        print(_koperta(stan=StanWykonania.BLAD.name.lower(), id_polecenia=None))
    else:
        print(f"Błąd programu: {KOD_BLAD_PROGRAMU}. Opis błędu jest na stderr.")
    return KOD_BLAD


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
