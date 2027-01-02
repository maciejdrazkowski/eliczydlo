"""Jedyny wykonawca operacji: odczyt, zapis, wysyłka i wykonanie z potwierdzeniem.

Wiersze `wykonanie_operacji` zapisuje i czyta `silnik.baza.wykonanie`. Skutek zapisuje usługa
we własnej transakcji, a stan końcowy wiersza ustala ten moduł z wyniku i z dziennika.
"""

from __future__ import annotations

import errno
import hashlib
import logging
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum, auto
from typing import TYPE_CHECKING, cast, get_type_hints

from eliczydlo.operacje import blokada
from eliczydlo.operacje.deklaracja import Operacja, Skutek, StanWykonania, Zakres
from eliczydlo.operacje.srodowisko import Srodowisko, sesja
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.baza import wykonanie as tabela
from eliczydlo.silnik.baza.plik import pliki_oczekujace
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import INNE_DANE, Odmowa, OpisOdmowy
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.potwierdzenie import skrot as skrot_potwierdzenia
from eliczydlo.silnik.transakcja import transakcja, zajeta
from eliczydlo.silnik.wybor import Gdy

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from _typeshed import DataclassInstance

    from eliczydlo.operacje.deklaracja import KrokPotwierdzenia, PoleWejscia, WieleDokumentow
    from eliczydlo.silnik.firma import Cechy

logger = logging.getLogger(__name__)

_JUZ_WYKONANE = OpisOdmowy(
    kod="operacje.juz_wykonane",
    komunikat="Ta operacja z polem poufnym już się wykonała albo trwa.",
    co_dalej="Sprawdź wynik w rejestrze wykonań. Ponowienie wymaga nowego identyfikatora.",
    pole=None,
    przepisy=(),
)
_TYLKO_LOKALNIE = OpisOdmowy(
    kod="operacje.tylko_lokalnie",
    komunikat="Tej operacji nie wykonuje się zdalnie ani w tle.",
    co_dalej="Wykonaj ją lokalnie, w programie na tym komputerze.",
    pole=None,
    przepisy=(),
)
_NIEAKTUALNE = OpisOdmowy(
    kod="potwierdzenie.nieaktualne",
    komunikat="Dane zmieniły się po podglądzie.",
    co_dalej="Pokaż nowy podgląd i potwierdź go ponownie.",
    pole=None,
    przepisy=(),
)
_PRZEPISZ_NIEZGODNE = OpisOdmowy(
    kod="potwierdzenie.przepisz_niezgodne",
    komunikat="Przepisana wartość nie zgadza się z podglądem.",
    co_dalej="Przepisz dokładnie to, co pokazał podgląd.",
    pole=None,
    przepisy=(),
)
_W_TOKU = OpisOdmowy(
    kod="operacje.w_toku",
    komunikat="Ta wysyłka już trwa.",
    co_dalej="Poczekaj na wynik i sprawdź go w rejestrze wykonań.",
    pole=None,
    przepisy=(),
)
_WYNIK_NIEZNANY = OpisOdmowy(
    kod="operacje.wynik_nieznany",
    komunikat="Poprzednia wysyłka tych danych nie ma znanego wyniku.",
    co_dalej="Sprawdź jej wynik. Nową wysyłkę można zrobić po przyjęciu albo odrzuceniu.",
    pole=None,
    przepisy=(),
)
_JUZ_WYSLANE = OpisOdmowy(
    kod="operacje.juz_wyslane",
    komunikat="Ten dokument został już wysłany i przyjęty. Drugiej wysyłki nie ma.",
    co_dalej="Wynik sprawdzisz we wpisach firmy. Ponowienie z tym samym identyfikatorem polecenia pokaże zapisany wynik.",
    pole=None,
    przepisy=(),
)
_BAZA_ZAJETA = OpisOdmowy(
    kod="operacje.baza_zajeta",
    komunikat="Baza jest zajęta przez inny proces. Nic nie zapisano.",
    co_dalej="Poczekaj, aż tamten proces się skończy, i wykonaj polecenie ponownie z tym samym identyfikatorem.",
    pole=None,
    przepisy=(),
)
_TYLKO_ODCZYT = OpisOdmowy(
    kod="operacje.tylko_do_odczytu",
    komunikat="Katalog firmy jest tylko do odczytu. Nic nie zapisano.",
    co_dalej="Zmień uprawnienia katalogu firmy i wykonaj polecenie ponownie z tym samym identyfikatorem.",
    pole=None,
    przepisy=(),
)
_PELNY_DYSK = OpisOdmowy(
    kod="operacje.pelny_dysk",
    komunikat="Na dysku zabrakło miejsca. Nic nie zapisano.",
    co_dalej="Zwolnij miejsce na dysku i wykonaj polecenie ponownie z tym samym identyfikatorem.",
    pole=None,
    przepisy=(),
)
_POWTORZONY_DOKUMENT = OpisOdmowy(
    kod="operacje.powtorzony_dokument",
    komunikat="Ten dokument jest na liście więcej niż raz.",
    co_dalej="Usuń powtórzenie z listy.",
    pole=None,
    przepisy=(),
)
_BEZ_FIRMY = OpisOdmowy(
    kod="operacje.bez_firmy",
    komunikat="Ta operacja działa na firmie, a nie wskazano jej configu.",
    co_dalej="Wskaż firmę, z którą ma działać ta operacja.",
    pole=None,
    przepisy=(),
)
_OSOBNY_PROCES = OpisOdmowy(
    kod="operacje.osobny_proces",
    komunikat="Ta operacja wykonuje się w osobnym procesie programu, nie na stronie.",
    co_dalej="Uruchom ją poleceniem w wierszu poleceń. Na stronie zobaczysz tylko podgląd.",
    pole=None,
    przepisy=(),
)
_POLE_WYMAGANE = "operacje.pole_wymagane"
_POLE_NIE_DOTYCZY = "operacje.pole_nie_dotyczy"
# Zapis wyniku po skutku usługi nie udał się. Skutek mógł już dojść, więc polecenie nie idzie od nowa z nowym id.
_UWAGA_SKUTEK_MOGL = (
    "Zapis wyniku nie udał się, a skutek mógł już zostać zapisany. "
    "Nie wpisuj polecenia od nowa: ponów je z tym samym identyfikatorem."
)


@dataclass(frozen=True, slots=True)
class Zlecenie[D: DataclassInstance, W, R, P]:
    config: Path | None
    wykonawca: Wykonawca
    op: Operacja[D, W, R, P]
    dane: D
    id_polecenia: str
    skrot: str | None = None
    przepisane: str | None = None
    # Ustawia się tylko dla dokumentu grupy wielu dokumentów, który wykonawca bierze z kolejki
    id_grupy: str | None = None


@dataclass(frozen=True, slots=True)
class ZlecenieGrupy[D: DataclassInstance, W, R, P]:
    config: Path | None
    wykonawca: Wykonawca
    op: Operacja[D, W, R, P]
    dane: tuple[D, ...]
    id_polecenia: str
    id_grupy: str
    skrot: str | None = None
    przepisane: str | None = None


@dataclass(frozen=True, slots=True)
class Przygotowane[P]:
    podglad: P
    skrot: str
    przepisz: str


@dataclass(frozen=True, slots=True)
class PrzygotowaneGrupy[P]:
    dokumenty: tuple[Przygotowane[P], ...]
    # Zdania z `podsumowanie` idą przed listą i wchodzą do skrótu grupy
    zdania: tuple[str, ...]
    skrot: str
    przepisz: str


@dataclass(frozen=True, slots=True)
class Wykonanie[W]:
    id_polecenia: str
    operacja: str
    stan: StanWykonania
    wynik: W | None
    odmowa: OpisOdmowy | None
    powtorka: bool
    uwagi: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Dokument[D, P]:
    dane: D
    id_polecenia: str
    dane_json: str
    skrot_danych: str
    przyg: Przygotowane[P]


@dataclass(frozen=True, slots=True)
class _Proba[D: DataclassInstance, W, R, P]:
    op: Operacja[D, W, R, P]
    dane: D
    id_polecenia: str
    dane_json: str
    skrot_danych: str
    # Skrót podglądu i przepisanie od użytkownika, tylko dla operacji z potwierdzeniem
    skrot: str | None
    przepisane: str | None
    # Id grupy ustawia się tylko dla dokumentu wysyłki wielu dokumentów
    id_grupy: str | None
    config: Path
    wykonawca: Wykonawca


@dataclass(frozen=True, slots=True)
class _SladPliku:
    # Plik nie wchodzi do wiersza, zostaje z niego nazwa i skrót treści.
    nazwa: str
    sha256: str


@dataclass(frozen=True, slots=True)
class _ZapisanyDokument[D: DataclassInstance, W]:
    # Dokument grupy, którego wiersz już jest. Stan czyta ta sama sesja, która sprawdziła zgodność wiersza.
    dane: D
    id_polecenia: str
    dane_json: str
    skrot_danych: str
    skrot_podgladu: str
    stan: Wykonanie[W]


# Stan z wynikiem, którego może nie być. Wywołania wiążą go z deklarowanym typem, tak jak `_uruchom` wiąże `wynik`:
# Operacja jest niezmienna względem W, więc W wywołania ma być dokładnie W operacji.
type _Stan[W] = tuple[StanWykonania, W | None, OpisOdmowy | None]


class _Zdarzenie(Enum):
    # Jak skończyło się wywołanie funkcji wykonującej, zanim wykonawca zapytał usługę o wynik
    WYNIK = auto()
    ODMOWA = auto()
    BLAD = auto()
    # Proces zniknął po zapisie usługi albo wynik liczy się z dziennika przy pokazaniu stanu
    BEZ_ZDARZENIA = auto()


class _SkutekMogl(Exception):
    """Stan końcowy po zniknięciu procesu nie zapisał się, a usługa mogła już zapisać skutek. Odmowa byłaby kłamstwem."""


def odczytaj[D: DataclassInstance, W, R, P](
    sr: Srodowisko, config: Path | None, wykonawca: Wykonawca, op: Operacja[D, W, R, P], dane: D
) -> W:
    if op.skutek is not Skutek.ODCZYT:
        raise ValueError(f"Operacja {op.klucz} nie jest odczytem, nie wolno jej odczytać.")
    if op.zakres is Zakres.PROGRAM:
        k_programu = _kontekst_programu(sr, config, wykonawca, None)
        opis = _sprawdz_wejscie(k_programu, op, dane)
        if opis is not None:
            raise _do_wyjatku(opis)
        return _wywolaj(op.klucz, op.zakres, op.wykonaj, k_programu, dane)
    with sesja(sr, _firma_config(config), wykonawca, tylko_odczyt=True) as k:
        opis = _sprawdz_wejscie(k, op, dane)
        if opis is not None:
            raise _do_wyjatku(opis)
        # Zapis z tej sesji pada na bazie tylko do odczytu, więc błąd bazy idzie do wołającego.
        return _wywolaj(op.klucz, op.zakres, op.wykonaj, k, dane)


def przygotuj[D: DataclassInstance, W, R, P](
    sr: Srodowisko, config: Path | None, wykonawca: Wykonawca, op: Operacja[D, W, R, P], dane: D
) -> Przygotowane[P]:
    # Podgląd idzie na połączeniu tylko do odczytu, więc nie zapisuje wiersza i nie dotyka sieci.
    if _potwierdzenie(op).wiele is not None:
        raise ValueError(f"Operacja {op.klucz} ma wiele dokumentów, podgląd idzie przez przygotuj_wiele.")
    if op.zakres is Zakres.PROGRAM:
        return _przygotowane(_kontekst_programu(sr, config, wykonawca, None), op, dane, z_przepisem=True)
    with sesja(sr, _firma_config(config), wykonawca, tylko_odczyt=True) as k:
        return _przygotowane(k, op, dane, z_przepisem=True)


def przygotuj_wiele[D: DataclassInstance, W, R, P](
    sr: Srodowisko, config: Path | None, wykonawca: Wykonawca, op: Operacja[D, W, R, P], dane: tuple[D, ...]
) -> PrzygotowaneGrupy[P]:
    _sprawdz_firmowa(op)
    _wiele(op)
    with sesja(sr, _firma_config(config), wykonawca, tylko_odczyt=True) as k:
        return _grupa_podgladu(k, op, dane)


def wykonaj[D: DataclassInstance, W, R, P](sr: Srodowisko, z: Zlecenie[D, W, R, P]) -> Wykonanie[W]:
    if z.op.zakres is Zakres.PROGRAM:
        return _wykonaj_program(sr, z)
    try:
        config = _firma_config(z.config)
    except Odmowa as blad:
        return _odmowa(z.op, z.id_polecenia, blad.opis(), powtorka=False)
    _sprawdz_do_wykonania(z)
    dane_json = _dane_json(z.op, z.dane)
    proba = _Proba(
        op=z.op,
        dane=z.dane,
        id_polecenia=z.id_polecenia,
        dane_json=dane_json,
        skrot_danych=_skrot(dane_json),
        skrot=z.skrot,
        przepisane=z.przepisane,
        id_grupy=z.id_grupy,
        config=config,
        wykonawca=z.wykonawca,
    )
    return _wykonaj_dokument(sr, proba)


def _wykonaj_dokument[D: DataclassInstance, W, R, P](sr: Srodowisko, p: _Proba[D, W, R, P]) -> Wykonanie[W]:
    # Sesja odmawia przed zapisem, gdy baza jest nowsza, uszkodzona albo config nie wskazuje bazy. Odmowa dotyczy
    # tylko tego dokumentu: dokumenty wysłane wcześniej zostają ze swoim wynikiem.
    try:
        return _wykonaj(sr, p)
    except Odmowa as blad:
        return _odmowa(p.op, p.id_polecenia, blad.opis(), powtorka=False)


def _zapisane_dokumenty[D: DataclassInstance, W, R, P](
    sr: Srodowisko, config: Path, z: ZlecenieGrupy[D, W, R, P]
) -> tuple[_ZapisanyDokument[D, W], ...] | None:
    # Ponowienie z tym samym id grupy i tymi samymi danymi oddaje zapisane wyniki. Nie wolno go zatrzymać podglądem,
    # bo dokumenty już wysłane podgląd odrzuca. Zwraca dokumenty z wierszami, gdy każdy ma wiersz. Skrót podglądu
    # bierze się z wiersza, bo skrót grupy nie pasuje do podglądu jednego dokumentu. Stan wiersza czyta ta sama sesja.
    dokumenty: list[tuple[D, str, str, str]] = []
    for dane in z.dane:
        dane_json = _dane_json(z.op, dane)
        skrot_danych = _skrot(dane_json)
        dokumenty.append((dane, _id_dokumentu(z.id_grupy, skrot_danych), dane_json, skrot_danych))
    zapisane: list[_ZapisanyDokument[D, W]] = []
    with sesja(sr, config, z.wykonawca, tylko_odczyt=True) as k:
        wiersze = [tabela.czytaj(k.conn, id_polecenia) for _, id_polecenia, _, _ in dokumenty]
        for wiersz, (dane, id_polecenia, dane_json, skrot_danych) in zip(wiersze, dokumenty, strict=True):
            # Wiersz innej operacji albo z innymi danymi nie jest zapisanym wynikiem: zlecenie odmówi go jako inne dane.
            if wiersz is None or wiersz.operacja != z.op.klucz or wiersz.skrot_danych != skrot_danych:
                return None
            if wiersz.skrot_podgladu is None:
                raise ValueError(f"Wiersz {id_polecenia} grupy nie ma skrótu podglądu: błąd programu.")
            zapisane.append(
                _ZapisanyDokument(
                    dane=dane,
                    id_polecenia=id_polecenia,
                    dane_json=dane_json,
                    skrot_danych=skrot_danych,
                    skrot_podgladu=wiersz.skrot_podgladu,
                    stan=_zapisany(k.conn, z.op, id_polecenia, wiersz, powtorka=True),
                )
            )
    return tuple(zapisane)


def wykonaj_wiele[D: DataclassInstance, W, R, P](
    sr: Srodowisko, z: ZlecenieGrupy[D, W, R, P]
) -> tuple[Wykonanie[W], ...]:
    try:
        config = _sprawdz_grupy(z)
        zapisane = _zapisane_dokumenty(sr, config, z)
    except Odmowa as blad:
        return _odmowy_grupy(z, blad.opis(), powtorka=False)
    if zapisane is not None:
        return tuple(
            _wykonaj_dokument(
                sr,
                _Proba(
                    op=z.op,
                    dane=zap.dane,
                    id_polecenia=zap.id_polecenia,
                    dane_json=zap.dane_json,
                    skrot_danych=zap.skrot_danych,
                    skrot=zap.skrot_podgladu,
                    przepisane=z.przepisane,
                    id_grupy=z.id_grupy,
                    config=config,
                    wykonawca=z.wykonawca,
                ),
            )
            for zap in zapisane
        )
    dokumenty = _zatwierdzone_dokumenty(sr, config, z)
    if isinstance(dokumenty, OpisOdmowy):
        return _odmowy_grupy(z, dokumenty, powtorka=False)
    # Wiersze wszystkich dokumentów powstają przed pierwszą wysyłką, żeby grupa była widoczna w rejestrze
    zlecenie = _zlec_grupe(sr, z, config, dokumenty)
    if isinstance(zlecenie, OpisOdmowy):
        return _odmowy_grupy(z, zlecenie, powtorka=True)
    return tuple(
        _wykonaj_dokument(
            sr,
            _Proba(
                op=z.op,
                dane=dok.dane,
                id_polecenia=dok.id_polecenia,
                dane_json=dok.dane_json,
                skrot_danych=dok.skrot_danych,
                skrot=dok.przyg.skrot,
                przepisane=None,
                id_grupy=z.id_grupy,
                config=config,
                wykonawca=z.wykonawca,
            ),
        )
        for dok in dokumenty
    )


def zlec_wiele[D: DataclassInstance, W, R, P](
    sr: Srodowisko, z: ZlecenieGrupy[D, W, R, P]
) -> tuple[Wykonanie[W], ...]:
    try:
        config = _sprawdz_grupy(z)
        zapisane = _zapisane_dokumenty(sr, config, z)
    except Odmowa as blad:
        return _odmowy_grupy(z, blad.opis(), powtorka=False)
    if zapisane is not None:
        # Ponowienie zlecenia tej samej grupy oddaje stan zapisanych wierszy, bez nowego podglądu i bez zapisu
        return tuple(zap.stan for zap in zapisane)
    dokumenty = _zatwierdzone_dokumenty(sr, config, z)
    if isinstance(dokumenty, OpisOdmowy):
        return _odmowy_grupy(z, dokumenty, powtorka=False)
    zlecenie = _zlec_grupe(sr, z, config, dokumenty)
    if isinstance(zlecenie, OpisOdmowy):
        return _odmowy_grupy(z, zlecenie, powtorka=True)
    return zlecenie


def zlec[D: DataclassInstance, W, R, P](sr: Srodowisko, z: Zlecenie[D, W, R, P]) -> Wykonanie[W]:
    if z.op.zakres is Zakres.PROGRAM:
        raise ValueError(f"Operacja {z.op.klucz} zakresu PROGRAM nie idzie do kolejki.")
    _sprawdz_do_zlecenia(z)
    try:
        config = _firma_config(z.config)
    except Odmowa as blad:
        return _odmowa(z.op, z.id_polecenia, blad.opis(), powtorka=False)
    try:
        return _zlec_w_sesji(sr, z, config)
    except Odmowa as blad:
        return _odmowa(z.op, z.id_polecenia, blad.opis(), powtorka=False)


def _podglad_przed_zapisem[D: DataclassInstance, W, R, P](
    sr: Srodowisko, z: Zlecenie[D, W, R, P], config: Path
) -> Przygotowane[P] | OpisOdmowy | None:
    # Podgląd idzie przed zapisem, na połączeniu tylko do odczytu. Gdy wiersz już jest, podglądu
    # nie liczy się: powtórka oddaje zapisany stan albo odmowę o innych danych.
    if z.op.potwierdzenie is None:
        return None
    with sesja(sr, config, z.wykonawca, tylko_odczyt=True) as k:
        if tabela.czytaj(k.conn, z.id_polecenia) is not None:
            return None
        return _zgodny_podglad_zlecenia(k, z)


def _zlec_w_sesji[D: DataclassInstance, W, R, P](sr: Srodowisko, z: Zlecenie[D, W, R, P], config: Path) -> Wykonanie[W]:
    zgodny = _podglad_przed_zapisem(sr, z, config)
    if isinstance(zgodny, OpisOdmowy):
        return _odmowa(z.op, z.id_polecenia, zgodny, powtorka=False)
    with sesja(sr, config, z.wykonawca, tylko_odczyt=False, id_polecenia=z.id_polecenia) as k:
        dane_json = _dane_json(z.op, z.dane)
        skrot = _skrot(dane_json)
        teraz = sr.zegar.teraz()
        # Odczyt idzie w tej samej transakcji co wstawienie: dwa zlecenia z jednym id nie zobaczą wolnego wiersza naraz.
        try:
            with transakcja(k.conn):
                wiersz = tabela.czytaj(k.conn, z.id_polecenia)
                if wiersz is not None:
                    if wiersz.operacja != z.op.klucz or wiersz.skrot_danych != skrot:
                        return _odmowa(z.op, z.id_polecenia, INNE_DANE, powtorka=True)
                    return _zapisany(k.conn, z.op, z.id_polecenia, wiersz, powtorka=True)
                opis = _sprawdz_wejscie(k, z.op, z.dane)
                if opis is not None:
                    return _odmowa(z.op, z.id_polecenia, opis, powtorka=False)
                # Wiersz zapisuje podgląd, który człowiek widział, i jego skrót, bo wykonawca w tle sprawdza zgodność z nim
                _wstaw(
                    k.conn,
                    z.wykonawca,
                    z.op.klucz,
                    z.id_polecenia,
                    None,
                    dane_json,
                    skrot,
                    None if zgodny is None else do_json(zgodny.podglad),
                    None if zgodny is None else z.skrot,
                    "zlecone",
                    teraz,
                )
        except (sqlite3.OperationalError, OSError) as blad:
            opis = _opis_bazy(blad)
            if opis is None:
                raise
            return _odmowa(z.op, z.id_polecenia, opis, powtorka=False)
        return Wykonanie(z.id_polecenia, z.op.klucz, StanWykonania.ZLECONE, None, None, powtorka=False)


def _zgodny_podglad_zlecenia[D: DataclassInstance, W, R, P](
    k: Kontekst, z: Zlecenie[D, W, R, P]
) -> Przygotowane[P] | OpisOdmowy:
    # Ten sam podgląd co przy potwierdzeniu: inny skrót albo przepisanie odmawia, zanim powstanie wiersz
    try:
        przyg = _przygotowane(k, z.op, z.dane, z_przepisem=True)
    except Odmowa as blad:
        return blad.opis()
    if przyg.skrot != z.skrot:
        return _NIEAKTUALNE
    if przyg.przepisz and z.przepisane != przyg.przepisz:
        return _PRZEPISZ_NIEZGODNE
    return przyg


def wykonania_grupy(k: Kontekst, id_grupy: str) -> tuple[tuple[str, str, str], ...]:
    # Odczyt dla strony: (id_polecenia, operacja, stan) każdego wykonania grupy w tej firmie, w kolejności zlecenia
    return tabela.wiersze_grupy(k.conn, id_grupy)


def stan[D: DataclassInstance, W, R, P](k: Kontekst, op: Operacja[D, W, R, P], id_polecenia: str) -> Wykonanie[W] | None:
    wiersz = tabela.czytaj(k.conn, id_polecenia)
    if wiersz is None or wiersz.operacja != op.klucz:
        return None
    return _pokaz(k, op, id_polecenia, wiersz, powtorka=True)


def _wykonaj_program[D: DataclassInstance, W, R, P](sr: Srodowisko, z: Zlecenie[D, W, R, P]) -> Wykonanie[W]:
    # Operacja programu nie bierze blokady firmy, więc powtórkę rozpoznaje zapisany wynik niżej, a nie blokada
    if z.op.skutek is not Skutek.ZAPIS:
        raise ValueError(f"Operacja {z.op.klucz} zakresu PROGRAM musi być zapisem.")
    if z.op.osobny_proces and z.wykonawca.wejscie is Wejscie.STRONA:
        return _odmowa(z.op, z.id_polecenia, _OSOBNY_PROCES, powtorka=False)
    _sprawdz_wspolne(z)
    # Zapisany wynik idzie przed podglądem: po przełączeniu podgląd odmawia, a powtórka ma oddać wynik wcześniejszego przebiegu
    if z.op.zapisany_wynik is not None:
        try:
            zapisany = z.op.zapisany_wynik(_kontekst_programu(sr, z.config, z.wykonawca, z.id_polecenia, None), z.dane)
        except Odmowa as blad:
            return _odmowa(z.op, z.id_polecenia, blad.opis(), powtorka=False)
        if isinstance(zapisany, OpisOdmowy):
            return _odmowa(z.op, z.id_polecenia, zapisany, powtorka=True)
        if zapisany is not None:
            return Wykonanie(z.id_polecenia, z.op.klucz, StanWykonania.WYKONANE, zapisany, None, powtorka=True)
    potwierdzony: str | None = None
    if z.op.potwierdzenie is not None:
        przyg = _zgodny_podglad_programu(sr, z)
        if isinstance(przyg, OpisOdmowy):
            return _odmowa(z.op, z.id_polecenia, przyg, powtorka=False)
        potwierdzony = skrot_potwierdzenia(przyg.podglad)
    k = _kontekst_programu(sr, z.config, z.wykonawca, z.id_polecenia, potwierdzony)
    opis = _sprawdz_wejscie(k, z.op, z.dane)
    if opis is not None:
        return _odmowa(z.op, z.id_polecenia, opis, powtorka=False)
    try:
        wynik = _wywolaj(z.op.klucz, z.op.zakres, z.op.wykonaj, k, z.dane)
    except Odmowa as blad:
        return _odmowa(z.op, z.id_polecenia, blad.opis(), powtorka=False)
    return Wykonanie(z.id_polecenia, z.op.klucz, StanWykonania.WYKONANE, wynik, None, powtorka=False)


def _zgodny_podglad_programu[D: DataclassInstance, W, R, P](
    sr: Srodowisko, z: Zlecenie[D, W, R, P]
) -> Przygotowane[P] | OpisOdmowy:
    # Podgląd liczy się ponownie przed wykonaniem, bo dane mogły się zmienić po potwierdzeniu.
    # Gdy podglądu nie da się policzyć, jego odmowa idzie przed wykonaniem: bez podglądu nie ma czego potwierdzić,
    # a funkcja operacji nie sprawdza skrótu sama.
    try:
        przyg = _przygotowane(_kontekst_programu(sr, z.config, z.wykonawca, None), z.op, z.dane, z_przepisem=True)
    except Odmowa as blad:
        return blad.opis()
    if przyg.skrot != z.skrot:
        return _NIEAKTUALNE
    if przyg.przepisz and z.przepisane != przyg.przepisz:
        return _PRZEPISZ_NIEZGODNE
    return przyg


def _opis_bazy(blad: BaseException) -> OpisOdmowy | None:
    # Błędy zapisu, które nie są błędem programu: katalog tylko do odczytu, pełny dysk, zajęta baza.
    # None oznacza inny błąd, który wołający zgłasza dalej.
    if isinstance(blad, OSError):
        if blad.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
            return _TYLKO_ODCZYT
        if blad.errno == errno.ENOSPC:
            return _PELNY_DYSK
        return None
    if isinstance(blad, sqlite3.OperationalError):
        if zajeta(blad):
            return _BAZA_ZAJETA
        # Kod rozszerzony, np. SQLITE_READONLY_DIRECTORY, nie równa się kodowi podstawowemu, więc maska zostaje.
        if (blad.sqlite_errorcode & 0xFF) == sqlite3.SQLITE_READONLY:
            return _TYLKO_ODCZYT
        if blad.sqlite_errorcode == sqlite3.SQLITE_FULL:
            return _PELNY_DYSK
    return None


def _wykonaj[D: DataclassInstance, W, R, P](sr: Srodowisko, p: _Proba[D, W, R, P]) -> Wykonanie[W]:
    poufne = _ma_poufne(p.op)
    with sesja(sr, p.config, p.wykonawca, tylko_odczyt=False, id_polecenia=p.id_polecenia) as k:
        wiersz = tabela.czytaj(k.conn, p.id_polecenia)
        if wiersz is not None and (wiersz.operacja != p.op.klucz or wiersz.skrot_danych != p.skrot_danych):
            return _odmowa(p.op, p.id_polecenia, INNE_DANE, powtorka=True)
        # Blokada idzie przed wierszem, żeby dwa procesy nie zobaczyły wolnego wiersza naraz.
        try:
            uchwyt = blokada.zajmij(sr.baza(p.config), p.id_polecenia)
        except OSError as blad:
            # Brak prawa zapisu do katalogu `zajmij` zgłasza jako `Odmowę`, a ta nie jest `OSError` i idzie wyżej.
            # Tu trafiają pozostałe błędy zapisu, np. pełny dysk. Blokada jeszcze niczego nie zapisała, więc odmowa idzie przed skutkiem.
            opis = _opis_bazy(blad)
            if opis is None:
                raise
            return _odmowa(p.op, p.id_polecenia, opis, powtorka=False)
        if uchwyt is None:
            if poufne:
                return _odmowa(p.op, p.id_polecenia, _JUZ_WYKONANE, powtorka=True)
            return Wykonanie(p.id_polecenia, p.op.klucz, StanWykonania.W_TOKU, None, None, powtorka=True)
        try:
            return _pod_blokada(sr, k, p)
        finally:
            blokada.zwolnij(uchwyt)


def _pod_blokada[D: DataclassInstance, W, R, P](sr: Srodowisko, k: Kontekst, p: _Proba[D, W, R, P]) -> Wykonanie[W]:
    teraz = sr.zegar.teraz()
    try:
        przed = _przed_skutkiem(sr, k, p, teraz)
    except _SkutekMogl:
        return _w_toku_po_skutku(p.op, p.id_polecenia)
    except (sqlite3.OperationalError, OSError) as blad:
        # Błąd przed skutkiem wycofuje całą transakcję, więc nic nie zostało zapisane
        opis = _opis_bazy(blad)
        if opis is None:
            raise
        return _odmowa(p.op, p.id_polecenia, opis, powtorka=False)
    if isinstance(przed, Wykonanie):
        return przed
    return _uruchom(przed, p.op, p.dane, p.id_polecenia)


def _w_toku_po_skutku[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], id_polecenia: str) -> Wykonanie[W]:
    # Nie odmowa: skutek może być zapisany, a odmowa kazałaby wpisać polecenie ponownie z nowym id.
    return Wykonanie(id_polecenia, op.klucz, StanWykonania.W_TOKU, None, None, powtorka=False, uwagi=(_UWAGA_SKUTEK_MOGL,))


def _przed_skutkiem[D: DataclassInstance, W, R, P](
    sr: Srodowisko, k: Kontekst, p: _Proba[D, W, R, P], teraz: datetime
) -> Wykonanie[W] | Kontekst:
    # Wszystko przed wywołaniem operacji: odczyt wiersza, odmowy i zapis `w_toku`. Gdy nic więcej nie ma
    # wykonać, oddaje gotowy wynik; w przeciwnym razie kontekst dla operacji.
    # Gdy wiersz pokazuje, że skutek mógł już zostać zapisany, błąd całej transakcji, także przy COMMIT, jest niepewny.
    skutek_mogl = False
    try:
        with transakcja(k.conn):
            wiersz = tabela.czytaj(k.conn, p.id_polecenia)
            # Sprawdzenie idzie tu, po zajęciu blokady: wiersz mógł powstać od innego zlecenia z tym id po wstępnym odczycie.
            if wiersz is not None and (wiersz.operacja != p.op.klucz or wiersz.skrot_danych != p.skrot_danych):
                return _odmowa(p.op, p.id_polecenia, INNE_DANE, powtorka=True)
            # Niepewna wysyłka nie wraca do wykonania, nawet gdy dziennik jest pusty.
            if wiersz is not None and (wiersz.stan in ("wykonane", "niepewne") or _ma_wpisy(k.conn, p.id_polecenia)):
                # Wiersz z wpisami w dzienniku albo już zakończony nie wykonuje się drugi raz.
                skutek_mogl = True
                if wiersz.stan in ("zlecone", "w_toku"):
                    # Proces zniknął po zapisie usługi, więc stan końcowy dopisuje się z dziennika.
                    _koniec_po_zniknieciu(k, p.op, p.id_polecenia, teraz)
                if _ma_poufne(p.op):
                    return _odmowa(p.op, p.id_polecenia, _JUZ_WYKONANE, powtorka=True)
                return _pokaz(k, p.op, p.id_polecenia, _czytaj_po_koncu(k.conn, p.id_polecenia), powtorka=True)
            opis = _sprawdz_wejscie(k, p.op, p.dane)
            if opis is not None:
                return _odmowa_przed_skutkiem(k, p, wiersz, opis)
    except (sqlite3.OperationalError, OSError) as blad:
        opis_bazy = _opis_bazy(blad)
        if not skutek_mogl or opis_bazy is None:
            raise
        # Skutek mógł już zapisać poprzedni proces, więc błąd zapisu, także przy COMMIT, nie znaczy, że nic nie zapisano.
        # Kod SQLite (przy OSError errno) idzie do logu, bez danych użytkownika.
        kod = blad.sqlite_errorcode if isinstance(blad, sqlite3.Error) else blad.errno
        logger.error(
            "Zapis stanu końcowego %s nie udał się (%s, kod %s): polecenie %s w toku.",
            p.op.klucz,
            opis_bazy.kod,
            kod,
            p.id_polecenia,
        )
        raise _SkutekMogl() from blad

    przyg: Przygotowane[P] | None = None
    if p.op.potwierdzenie is not None:
        podglad = _potwierdzony_podglad(sr, p)
        if isinstance(podglad, OpisOdmowy):
            return _odmowa_przed_skutkiem(k, p, wiersz, podglad)
        przyg = podglad

    # Podgląd operacji z polem poufnym nie trafia do wiersza: usługa może w nim zwrócić wartość, którą
    # właśnie odebrała, a wiersz trafia na dysk, także do pliku -wal.
    zapisywany = None if przyg is None or _ma_poufne(p.op) else przyg
    # Sprawdzenie innych wysyłek i wstawienie własnego wiersza idą w jednej transakcji z blokadą pisarza. Gdyby
    # sprawdzenie szło przed nią, dwa procesy z różnymi id i tymi samymi danymi obie przeszłyby je przed wstawieniem.
    opis_innych: OpisOdmowy | None = None
    with transakcja(k.conn):
        if _wysylka(p.op):
            opis_innych = _blokada_innych(k, sr.baza(p.config), p.op, p.id_polecenia, p.skrot_danych)
        if opis_innych is None:
            if wiersz is None:
                _wstaw(
                    k.conn,
                    p.wykonawca,
                    p.op.klucz,
                    p.id_polecenia,
                    p.id_grupy,
                    p.dane_json,
                    p.skrot_danych,
                    None if zapisywany is None else do_json(zapisywany.podglad),
                    None if zapisywany is None else zapisywany.skrot,
                    "w_toku",
                    teraz,
                )
            else:
                tabela.ponow(k.conn, p.id_polecenia, teraz)
    if opis_innych is not None:
        return _odmowa_przed_skutkiem(k, p, wiersz, opis_innych)
    return k if przyg is None else replace(k, potwierdzony_podglad=skrot_potwierdzenia(przyg.podglad))


def _uruchom[D: DataclassInstance, W, R, P](
    k: Kontekst, op: Operacja[D, W, R, P], dane: D, id_polecenia: str
) -> Wykonanie[W]:
    # Wynik i odmowa są zmiennymi o deklarowanym typie: dosłowne None w wywołaniu rozszerzałoby W do W | None,
    # a Operacja jest niezmienna względem W, więc takie wywołanie nie pasuje do op.
    wynik: W | None = None
    odmowa: OpisOdmowy | None = None
    zdarzenie: _Zdarzenie = _Zdarzenie.WYNIK
    try:
        wynik = _wywolaj(op.klucz, op.zakres, op.wykonaj, k, dane)
    except Odmowa as blad:
        zdarzenie, odmowa = _Zdarzenie.ODMOWA, blad.opis()
    except Exception:
        logger.exception("Operacja %s zgłosiła błąd programu.", op.klucz)
        zdarzenie = _Zdarzenie.BLAD
    try:
        wyjscie = _stan_po_zdarzeniu(k, op, id_polecenia, zdarzenie, wynik, odmowa)
        stan, wynik_zapisany, odmowa = wyjscie
        teraz = k.zegar.teraz()
        with transakcja(k.conn):
            _zapisz_koniec(k.conn, id_polecenia, stan, wynik_zapisany, odmowa, teraz)
    except (sqlite3.OperationalError, OSError) as blad:
        opis = _opis_bazy(blad)
        if opis is None:
            raise
        # Operacja mogła już zapisać skutek, więc wiersz zostaje w_toku z wpisami w dzienniku.
        # Kolejne wywołanie z tym id dokończy stan z dziennika i nie wykona operacji drugi raz.
        logger.error("Zapis wyniku %s nie udał się (%s): polecenie %s w toku.", op.klucz, opis.kod, id_polecenia)
        return _w_toku_po_skutku(op, id_polecenia)
    return Wykonanie(
        id_polecenia,
        op.klucz,
        stan,
        wynik_zapisany,
        odmowa,
        powtorka=False,
        uwagi=_uwagi(k.conn, id_polecenia, stan),
    )


def _stan_po_zdarzeniu[D: DataclassInstance, W, R, P](
    k: Kontekst,
    op: Operacja[D, W, R, P],
    id_polecenia: str,
    zdarzenie: _Zdarzenie,
    wynik: W | None,
    odmowa: OpisOdmowy | None,
) -> _Stan[W]:
    if _wysylka(op):
        return _stan_wysylki(k, op, id_polecenia, zdarzenie, odmowa)
    return _stan_koncowy(k.conn, op, id_polecenia, wynik, odmowa, blad=zdarzenie is _Zdarzenie.BLAD)


def _stan_koncowy[D: DataclassInstance, W, R, P](
    conn: sqlite3.Connection,
    op: Operacja[D, W, R, P],
    id_polecenia: str,
    wynik: W | None,
    odmowa: OpisOdmowy | None,
    *,
    blad: bool,
) -> _Stan[W]:
    # Tabela stanu końcowego ZAPIS i SIEC bez potwierdzenia. Wpisy dziennika mówią, czy usługa zdążyła zapisać skutek.
    wpisy = _ma_wpisy(conn, id_polecenia)
    zapis = op.skutek is Skutek.ZAPIS
    if wynik is not None:
        if zapis and wpisy:
            return StanWykonania.WYKONANE, wynik, None
        if op.stan_wyniku is None:
            return StanWykonania.WYKONANE, wynik, None
        stan_wyniku = op.stan_wyniku(wynik)
        if isinstance(stan_wyniku, OpisOdmowy):
            return StanWykonania.ODMOWA, wynik, stan_wyniku
        if stan_wyniku not in (StanWykonania.WYKONANE, StanWykonania.NIEPEWNE):
            raise ValueError(f"Stan wyniku operacji {op.klucz} może być tylko wykonany albo niepewny.")
        return stan_wyniku, wynik, None
    if zapis and wpisy:
        # Skutek jest zapisany, więc brak wyniku nie cofa wykonania. Błąd idzie do logu.
        logger.error("Operacja %s zapisała skutek, ale nie oddała wyniku.", op.klucz)
        return StanWykonania.WYKONANE, None, None
    if blad:
        return StanWykonania.BLAD, None, None
    return StanWykonania.ODMOWA, None, odmowa


def _stan_wysylki[D: DataclassInstance, W, R, P](
    k: Kontekst,
    op: Operacja[D, W, R, P],
    id_polecenia: str,
    zdarzenie: _Zdarzenie,
    odmowa: OpisOdmowy | None = None,
) -> _Stan[W]:
    # Tabela stanu końcowego SIEC z potwierdzeniem. Stan oddaje usługa, a nie wynik funkcji wykonującej.
    odczytaj_wynik = op.odczytaj_wynik
    stan_wyniku = op.stan_wyniku
    if odczytaj_wynik is None or stan_wyniku is None:
        raise ValueError(f"Wysyłka {op.klucz} wymaga odczytu wyniku i stanu wyniku.")
    try:
        wynik = odczytaj_wynik(k, id_polecenia)
    except Odmowa as blad:
        # Próba na pewno nie dotarła, więc wolno ją ponowić z nowym identyfikatorem
        return StanWykonania.ODMOWA, None, blad.opis()
    if wynik is None:
        if zdarzenie in (_Zdarzenie.WYNIK, _Zdarzenie.BEZ_ZDARZENIA) or _ma_wpisy(k.conn, id_polecenia):
            logger.error("Wysyłka %s ma zamiar w dzienniku, ale usługa nie zna wyniku.", op.klucz)
            return StanWykonania.NIEPEWNE, None, None
        if zdarzenie is _Zdarzenie.ODMOWA:
            return StanWykonania.ODMOWA, None, odmowa
        return StanWykonania.BLAD, None, None
    oddany = stan_wyniku(wynik)
    if isinstance(oddany, OpisOdmowy):
        return StanWykonania.ODMOWA, wynik, oddany
    if oddany not in (StanWykonania.WYKONANE, StanWykonania.NIEPEWNE):
        raise ValueError(f"Stan wyniku wysyłki {op.klucz} może być tylko wykonany, niepewny albo odrzucony.")
    return oddany, wynik, None


def _koniec_po_zniknieciu[D: DataclassInstance, W, R, P](
    k: Kontekst, op: Operacja[D, W, R, P], id_polecenia: str, teraz: datetime
) -> None:
    # Zniknięcie procesu z wpisami w dzienniku: ZAPIS zostaje wykonany bez wyniku, SIEC idzie w błąd, a wysyłka pyta usługę.
    if _wysylka(op):
        wyjscie = _stan_wysylki(k, op, id_polecenia, _Zdarzenie.BEZ_ZDARZENIA)
        stan, wynik, odmowa = wyjscie
        _zapisz_koniec(k.conn, id_polecenia, stan, wynik, odmowa, teraz)
        return
    stan_bez_wysylki = StanWykonania.WYKONANE if op.skutek is Skutek.ZAPIS else StanWykonania.BLAD
    _zapisz_koniec(k.conn, id_polecenia, stan_bez_wysylki, None, None, teraz)


def _zapisz_koniec(
    conn: sqlite3.Connection,
    id_polecenia: str,
    stan: StanWykonania,
    wynik: object | None,
    odmowa: OpisOdmowy | None,
    teraz: datetime,
) -> None:
    tabela.zapisz_koniec(
        conn,
        id_polecenia,
        _stan_bazy(stan),
        do_json(wynik) if wynik is not None else None,
        do_json(odmowa) if odmowa is not None else None,
        teraz,
    )


def _pokaz[D: DataclassInstance, W, R, P](
    k: Kontekst, op: Operacja[D, W, R, P], id_polecenia: str, wiersz: tabela.Wiersz, *, powtorka: bool
) -> Wykonanie[W]:
    if _wysylka(op) and wiersz.stan == "niepewne":
        # Niepewny wiersz nikt nie nadpisuje, a jego stan usługa liczy przy każdym pokazaniu
        wyjscie = _stan_wysylki(k, op, id_polecenia, _Zdarzenie.BEZ_ZDARZENIA)
        stan, wynik, odmowa = wyjscie
        return Wykonanie(id_polecenia, op.klucz, stan, wynik, odmowa, powtorka=powtorka, uwagi=_uwagi(k.conn, id_polecenia, stan))
    return _zapisany(k.conn, op, id_polecenia, wiersz, powtorka=powtorka)


def _zapisany[D: DataclassInstance, W, R, P](
    conn: sqlite3.Connection,
    op: Operacja[D, W, R, P],
    id_polecenia: str,
    wiersz: tabela.Wiersz,
    *,
    powtorka: bool,
) -> Wykonanie[W]:
    wynik = _wynik_z_json(op, wiersz.wynik_json) if wiersz.wynik_json is not None else None
    odmowa = z_json(OpisOdmowy, wiersz.odmowa_json) if wiersz.odmowa_json is not None else None
    stan = StanWykonania[wiersz.stan.upper()]
    return Wykonanie(
        id_polecenia,
        op.klucz,
        stan,
        wynik,
        odmowa,
        powtorka=powtorka,
        uwagi=_uwagi(conn, id_polecenia, stan),
    )


def _blokada_innych[D: DataclassInstance, W, R, P](
    k: Kontekst, baza: Path, op: Operacja[D, W, R, P], id_polecenia: str, skrot_danych: str
) -> OpisOdmowy | None:
    # Ta sama wysyłka z innego wiersza: trwająca blokuje. Stan każdego kandydata ustala _stan_wysylki z dziennika,
    # więc przyjęcie blokuje jako już wysłane, także gdy wiersz jest zamknięty, a nieznany wynik jako wynik nieznany.
    # Odrzucenie i wiersz bez wpisów w dzienniku nie blokują.
    # Blokada leży obok bazy z sesji, więc w trybie KOPIA nie wchodzi w żywą bazę.
    for id_innego, stan_innego in tabela.czytaj_nieodrzucone(k.conn, op.klucz, skrot_danych, id_polecenia):
        if stan_innego in ("zlecone", "w_toku"):
            uchwyt = blokada.zajmij(baza, id_innego)
            if uchwyt is None:
                return _W_TOKU
            blokada.zwolnij(uchwyt)
            # Wolna blokada znaczy tylko, że proces zniknął. Bez wpisów w dzienniku wysyłka nie mogła dojść.
            if not _ma_wpisy(k.conn, id_innego):
                continue
        stan, _, _ = _stan_wysylki(k, op, id_innego, _Zdarzenie.BEZ_ZDARZENIA, None)
        # Zamiar w dzienniku: przyjęcie znaczy, że wysyłka doposzła, a nieznany wynik, że nie wiadomo, czy poszła
        if stan is StanWykonania.NIEPEWNE:
            return _WYNIK_NIEZNANY
        if stan is StanWykonania.WYKONANE:
            return _JUZ_WYSLANE
    return None


def _potwierdzony_podglad[D: DataclassInstance, W, R, P](
    sr: Srodowisko, p: _Proba[D, W, R, P]
) -> Przygotowane[P] | OpisOdmowy:
    # Ponowny podgląd na osobnym połączeniu tylko do odczytu, zanim usługa zapisze zamiar
    try:
        with sesja(sr, p.config, p.wykonawca, tylko_odczyt=True) as k_odczytu:
            przyg = _przygotowane(k_odczytu, p.op, p.dane, z_przepisem=p.id_grupy is None)
    except Odmowa as blad:
        return blad.opis()
    if przyg.skrot != p.skrot:
        return _NIEAKTUALNE
    if przyg.przepisz and p.przepisane != przyg.przepisz:
        return _PRZEPISZ_NIEZGODNE
    return przyg


def _przygotowane[D: DataclassInstance, W, R, P](
    k: Kontekst | KontekstProgramu, op: Operacja[D, W, R, P], dane: D, *, z_przepisem: bool
) -> Przygotowane[P]:
    pot = _potwierdzenie(op)
    # Pola poufne nie wchodzą do podglądu, więc podgląd ich nie widzi i nie sprawdza ich braku
    bez_poufnych = _bez_poufnych(op, dane)
    opis = _sprawdz_wejscie(k, op, bez_poufnych, w_podgladzie=True)
    if opis is not None:
        raise _do_wyjatku(opis)
    podglad = _wywolaj(op.klucz, op.zakres, pot.podglad, k, bez_poufnych)
    przepisz = pot.przepisz(podglad) if z_przepisem and pot.przepisz is not None else ""
    return Przygotowane(podglad=podglad, skrot=_skrot_podgladu(k, op, bez_poufnych, podglad), przepisz=przepisz)


def _grupa_podgladu[D: DataclassInstance, W, R, P](
    k: Kontekst, op: Operacja[D, W, R, P], dane: tuple[D, ...]
) -> PrzygotowaneGrupy[P]:
    wiele = _wiele(op)
    numery = tuple(_numer_dokumentu(op, dana) for dana in dane)
    if len(set(numery)) != len(numery):
        raise _do_wyjatku(_POWTORZONY_DOKUMENT)
    # Podsumowanie idzie przed podglądami, bo jego odmowa ma wrócić do wejścia bez podglądu dokumentu
    zdania = wiele.podsumowanie(k, numery) if wiele.podsumowanie is not None else ()
    dokumenty = tuple(_przygotowane(k, op, dana, z_przepisem=False) for dana in dane)
    return PrzygotowaneGrupy(
        dokumenty=dokumenty,
        zdania=zdania,
        skrot=_skrot_grupy(k, op.klucz, dokumenty, zdania),
        # Przy wielu dokumentach program sam każe przepisać ich liczbę
        przepisz=str(len(dane)),
    )


def _zatwierdzone_dokumenty[D: DataclassInstance, W, R, P](
    sr: Srodowisko, config: Path, z: ZlecenieGrupy[D, W, R, P]
) -> tuple[_Dokument[D, P], ...] | OpisOdmowy:
    # Grupa idzie tylko wtedy, gdy podgląd grupy i jej zdania są takie, jakie potwierdzono
    try:
        grupa = przygotuj_wiele(sr, config, z.wykonawca, z.op, z.dane)
    except Odmowa as blad:
        return blad.opis()
    if grupa.skrot != z.skrot:
        return _NIEAKTUALNE
    if z.przepisane != grupa.przepisz:
        return _PRZEPISZ_NIEZGODNE
    dokumenty: list[_Dokument[D, P]] = []
    for dane, przyg in zip(z.dane, grupa.dokumenty, strict=True):
        dane_json = _dane_json(z.op, dane)
        skrot_danych = _skrot(dane_json)
        dokumenty.append(
            _Dokument(
                dane=dane,
                id_polecenia=_id_dokumentu(z.id_grupy, skrot_danych),
                dane_json=dane_json,
                skrot_danych=skrot_danych,
                przyg=przyg,
            )
        )
    return tuple(dokumenty)


def _zlec_grupe[D: DataclassInstance, W, R, P](
    sr: Srodowisko, z: ZlecenieGrupy[D, W, R, P], config: Path, dokumenty: tuple[_Dokument[D, P], ...]
) -> tuple[Wykonanie[W], ...] | OpisOdmowy:
    # Zapis wszystkich wierszy grupy idzie w jednej transakcji, a stan każdego wiersza czyta ta sama sesja.
    # Druga sesja mogłaby odmówić już po zapisie i odmowa by kłamała o wierszach, które powstały.
    try:
        with sesja(sr, config, z.wykonawca, tylko_odczyt=False) as k:
            byly = _zapisz_zlecone(k, z, dokumenty)
            if isinstance(byly, OpisOdmowy):
                return byly
            return tuple(
                _stan_zleconego(k, z.op, dok.id_polecenia, byl) for dok, byl in zip(dokumenty, byly, strict=True)
            )
    except Odmowa as blad:
        return blad.opis()


def _zapisz_zlecone[D: DataclassInstance, W, R, P](
    k: Kontekst, z: ZlecenieGrupy[D, W, R, P], dokumenty: tuple[_Dokument[D, P], ...]
) -> tuple[bool, ...] | OpisOdmowy:
    teraz = k.zegar.teraz()
    # Odczyt i wstawienie w jednej transakcji, jak przy pojedynczym zleceniu: wiersz z tym id nie może pojawić się między nimi
    try:
        with transakcja(k.conn):
            wiersze = tuple(tabela.czytaj(k.conn, dok.id_polecenia) for dok in dokumenty)
            for dok, wiersz in zip(dokumenty, wiersze, strict=True):
                if wiersz is not None and (wiersz.operacja != z.op.klucz or wiersz.skrot_danych != dok.skrot_danych):
                    return INNE_DANE
            for dok, wiersz in zip(dokumenty, wiersze, strict=True):
                if wiersz is None:
                    _wstaw(
                        k.conn,
                        z.wykonawca,
                        z.op.klucz,
                        dok.id_polecenia,
                        z.id_grupy,
                        dok.dane_json,
                        dok.skrot_danych,
                        do_json(dok.przyg.podglad),
                        dok.przyg.skrot,
                        "zlecone",
                        teraz,
                    )
    except (sqlite3.OperationalError, OSError) as blad:
        opis = _opis_bazy(blad)
        if opis is None:
            raise
        return opis
    return tuple(wiersz is not None for wiersz in wiersze)


def _stan_zleconego[D: DataclassInstance, W, R, P](
    k: Kontekst, op: Operacja[D, W, R, P], id_polecenia: str, byl: bool
) -> Wykonanie[W]:
    if not byl:
        return Wykonanie(id_polecenia, op.klucz, StanWykonania.ZLECONE, None, None, powtorka=False)
    # Wiersz sprzed zlecenia zostaje w tej samej sesji, więc jego brak to błąd programu
    wiersz = tabela.czytaj(k.conn, id_polecenia)
    if wiersz is None:
        raise ValueError(f"Wiersz {id_polecenia} grupy zniknął w trakcie zlecenia: błąd programu.")
    return _zapisany(k.conn, op, id_polecenia, wiersz, powtorka=True)


def _odmowy_grupy[D: DataclassInstance, W, R, P](
    z: ZlecenieGrupy[D, W, R, P], opis: OpisOdmowy, *, powtorka: bool
) -> tuple[Wykonanie[W], ...]:
    # Odmowa grupy zatrzymuje całość, więc każdy dokument dostaje ten sam powód i nic nie zostaje zlecone
    return tuple(
        Wykonanie(
            _id_dokumentu(z.id_grupy, _skrot(_dane_json(z.op, dane))),
            z.op.klucz,
            StanWykonania.ODMOWA,
            None,
            opis,
            powtorka=powtorka,
        )
        for dane in z.dane
    )


def _odmowa[D: DataclassInstance, W, R, P](
    op: Operacja[D, W, R, P], id_polecenia: str, opis: OpisOdmowy, *, powtorka: bool
) -> Wykonanie[W]:
    return Wykonanie(id_polecenia, op.klucz, StanWykonania.ODMOWA, None, opis, powtorka=powtorka)


def _odmowa_przed_skutkiem[D: DataclassInstance, W, R, P](
    k: Kontekst, p: _Proba[D, W, R, P], wiersz: tabela.Wiersz | None, opis: OpisOdmowy
) -> Wykonanie[W]:
    # Wiersz zlecony, który odmowa zatrzymała przed skutkiem, zamyka się odmową i nie czeka na wykonanie
    if wiersz is not None:
        with transakcja(k.conn):
            _zapisz_koniec(k.conn, p.id_polecenia, StanWykonania.ODMOWA, None, opis, k.zegar.teraz())
    return _odmowa(p.op, p.id_polecenia, opis, powtorka=False)


def _uwagi(conn: sqlite3.Connection, id_polecenia: str, stan: StanWykonania) -> tuple[str, ...]:
    if stan is StanWykonania.WYKONANE and pliki_oczekujace(conn, id_polecenia):
        return ("Zapisano, ale plik nie powstał. Ponów zapis poleceniem rdzen.pliki_ponow.",)
    return ()


def _sprawdz_wejscie[D: DataclassInstance, W, R, P](
    k: Kontekst | KontekstProgramu, op: Operacja[D, W, R, P], dane: D, *, w_podgladzie: bool = False
) -> OpisOdmowy | None:
    # Krok 2 kolejności: tylko lokalnie, potem pola z `gdy` i dostępność dnia.
    if op.tylko_lokalnie and k.wykonawca.wejscie in (Wejscie.ZDALNE, Wejscie.WORKER):
        return _TYLKO_LOKALNIE
    if isinstance(k, KontekstProgramu):
        _sprawdz_bez_firmy(op)
        return None
    try:
        if op.dzien is None:
            # Rejestr odrzuca `gdy` i `dostepnosc` bez `dzien`, więc nie ma tu czego sprawdzać.
            return None
        dzien = op.dzien(dane)
        dzien_cech = dzien if op.dzien_firmy is None else op.dzien_firmy(k, dane)
        cechy = k.firma.na_dzien(dzien_cech)
        opis = _sprawdz_pola(op.pola, dane, cechy, w_podgladzie=w_podgladzie)
        if opis is not None:
            return opis
        if op.dostepnosc is not None:
            dostepnosc = op.dostepnosc(k, dzien)
            if dostepnosc.odmowa is not None:
                return dostepnosc.odmowa
        return None
    except Odmowa as blad:
        return blad.opis()


def _sprawdz_pola(
    pola: tuple[PoleWejscia, ...], dane: object, cechy: Cechy, *, w_podgladzie: bool
) -> OpisOdmowy | None:
    # Reguła `gdy` działa na każdym poziomie: pola dataklasy i pola każdej pozycji `tuple[X, ...]`. Pozycje
    # sprawdza się nawet wtedy, gdy pole nadrzędne nie ma własnej reguły, bo reguła może być tylko w pozycji.
    for pole in pola:
        if w_podgladzie and pole.poufne:
            # Wartość poufna przychodzi dopiero przy wykonaniu, więc podgląd jej nie wymaga
            continue
        wartosc = getattr(dane, pole.nazwa)
        if pole.gdy != Gdy():
            if pole.gdy.pasuje(cechy):
                if wartosc is None and not pole.nieobowiazkowe:
                    return OpisOdmowy(
                        kod=_POLE_WYMAGANE,
                        komunikat=f"Pole {pole.etykieta} jest wymagane dla tej firmy.",
                        co_dalej="Uzupełnij pole.",
                        pole=pole.nazwa,
                        przepisy=(),
                    )
            elif wartosc is not None:
                return OpisOdmowy(
                    kod=_POLE_NIE_DOTYCZY,
                    komunikat=f"Pole {pole.etykieta} nie dotyczy tej firmy.",
                    co_dalej="Wyczyść pole.",
                    pole=pole.nazwa,
                    przepisy=(),
                )
        if pole.pozycje and wartosc is not None:
            for pozycja in _elementy_pozycji(wartosc):
                opis = _sprawdz_pola(pole.pozycje, pozycja, cechy, w_podgladzie=w_podgladzie)
                if opis is not None:
                    return opis
    return None


def _sprawdz_firmowa[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P]) -> None:
    if op.zakres is Zakres.PROGRAM:
        raise ValueError(f"Operacja {op.klucz} ma zakres PROGRAM, więc nie ma wielu dokumentów.")


def _sprawdz_bez_firmy[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P]) -> None:
    # Program nie ma firmy, więc pola z `gdy` i dostępność dnia nie mają czego sprawdzić
    if op.dostepnosc is not None or any(pole.gdy != Gdy() for pole in _pola_wszystkie(op.pola)):
        raise ValueError(f"Operacja {op.klucz} zakresu PROGRAM nie ma firmy, więc nie sprawdza gdy ani dostępności.")


def _wywolaj[D: DataclassInstance, T](
    klucz: str,
    zakres: Zakres,
    funkcja: Callable[[Kontekst, D], T] | Callable[[KontekstProgramu, D], T],
    k: Kontekst | KontekstProgramu,
    dane: D,
) -> T:
    # Deklaracja niesie funkcję z Kontekstem albo z KontekstProgramu, a zakres mówi która. Zawężenie po zakresie
    # i po k nie przenosi się na funkcję, więc wybór jest tu jeden, po sprawdzeniu zgodności k z zakresem.
    if zakres is Zakres.FIRMA:
        if isinstance(k, KontekstProgramu):
            raise ValueError(f"Operacja {klucz} ma zakres FIRMA i dostała kontekst programu.")
        firmowa = cast("Callable[[Kontekst, D], T]", funkcja)
        return firmowa(k, dane)
    if isinstance(k, Kontekst):
        raise ValueError(f"Operacja {klucz} ma zakres PROGRAM i dostała kontekst firmy.")
    programowa = cast("Callable[[KontekstProgramu, D], T]", funkcja)
    return programowa(k, dane)


def _kontekst_programu(
    sr: Srodowisko,
    config: Path | None,
    wykonawca: Wykonawca,
    id_polecenia: str | None,
    potwierdzony_podglad: str | None = None,
) -> KontekstProgramu:
    # Program nie otwiera bazy firmy, więc nie ma połączenia, firmy ani portów
    return KontekstProgramu(
        katalog_danych=sr.katalog_danych,
        config=config,
        zegar=sr.zegar,
        przepisy=zbior.wczytaj(),
        wykonawca=wykonawca,
        id_polecenia=id_polecenia,
        potwierdzony_podglad=potwierdzony_podglad,
    )


def _potwierdzenie[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P]) -> KrokPotwierdzenia[D, P]:
    if op.potwierdzenie is None:
        raise ValueError(f"Operacja {op.klucz} nie ma potwierdzenia, nie wolno jej przygotować.")
    return op.potwierdzenie


def _wiele[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P]) -> WieleDokumentow[P]:
    wiele = _potwierdzenie(op).wiele
    if wiele is None:
        raise ValueError(f"Operacja {op.klucz} nie ma wielu dokumentów.")
    return wiele


def _sprawdz_do_wykonania[D: DataclassInstance, W, R, P](z: Zlecenie[D, W, R, P]) -> None:
    _sprawdz_wspolne(z)
    if z.op.skutek is Skutek.ODCZYT:
        raise ValueError(f"Operacja {z.op.klucz} jest odczytem, wykonuje ją odczytaj.")
    # Dokument grupy wielu dokumentów ma id_grupy, a pojedyncze zlecenie go nie ma
    if z.op.potwierdzenie is not None and z.op.potwierdzenie.wiele is not None and z.id_grupy is None:
        raise ValueError(f"Operacja {z.op.klucz} ma wiele dokumentów i idzie przez wykonaj_wiele.")


def _sprawdz_do_zlecenia[D: DataclassInstance, W, R, P](z: Zlecenie[D, W, R, P]) -> None:
    _sprawdz_wspolne(z)
    if z.op.skutek is Skutek.ODCZYT:
        raise ValueError(f"Operacja {z.op.klucz} jest odczytem i nie idzie do kolejki.")
    # Kolejka wykonuje wysyłkę z potwierdzeniem (zlecenie jest tylko dla SIEC); zwykły zapis z potwierdzeniem idzie przez wykonaj
    if z.op.potwierdzenie is not None and z.op.skutek is not Skutek.SIEC:
        raise ValueError(f"Operacja {z.op.klucz} z potwierdzeniem, która nie jest wysyłką, nie idzie do kolejki.")
    if z.op.potwierdzenie is not None and z.op.potwierdzenie.wiele is not None:
        raise ValueError(f"Operacja {z.op.klucz} ma wiele dokumentów i idzie przez zlec_wiele.")
    # Kolejka nie niesie wartości poufnej, a operacja tylko lokalnie nie wykonuje się w tle
    if _ma_poufne(z.op):
        raise ValueError(f"Operacja {z.op.klucz} z polem poufnym nie idzie do kolejki.")
    if z.op.tylko_lokalnie:
        raise ValueError(f"Operacja {z.op.klucz} tylko lokalnie nie idzie do kolejki.")
    if _ma_plik(z.op, z.dane):
        # Kolejka trzyma tylko nazwę i skrót pliku, więc zlecony zapis nie miałby bajtów.
        raise ValueError(f"Operacja {z.op.klucz} z plikiem nie idzie do kolejki.")


def _sprawdz_wspolne[D: DataclassInstance, W, R, P](z: Zlecenie[D, W, R, P]) -> None:
    if z.op.potwierdzenie is None:
        if z.skrot is not None or z.przepisane is not None:
            raise ValueError(f"Operacja {z.op.klucz} bez potwierdzenia nie ma skrótu ani przepisania.")
    elif z.skrot is None:
        raise ValueError(f"Operacja {z.op.klucz} z potwierdzeniem wymaga skrótu podglądu.")


def _sprawdz_grupy[D: DataclassInstance, W, R, P](z: ZlecenieGrupy[D, W, R, P]) -> Path:
    _sprawdz_firmowa(z.op)
    _wiele(z.op)
    if z.op.skutek is not Skutek.SIEC:
        raise ValueError(f"Operacja {z.op.klucz} wielu dokumentów musi być wysyłką.")
    if z.skrot is None:
        raise ValueError(f"Grupa operacji {z.op.klucz} wymaga skrótu podglądu.")
    return _firma_config(z.config)


def _firma_config(config: Path | None) -> Path:
    # Bez configu operacja firmy to odmowa dla wołającego, bo firmę wybiera użytkownik
    if config is None:
        raise _do_wyjatku(_BEZ_FIRMY)
    return config


def _do_wyjatku(opis: OpisOdmowy) -> Odmowa:
    return Odmowa(
        kod=opis.kod,
        komunikat=opis.komunikat,
        co_dalej=opis.co_dalej,
        pole=opis.pole,
        przepisy=opis.przepisy,
    )


def _elementy_pozycji(wartosc: object) -> tuple[object, ...]:
    # Lista pozycji to krotka wierszy, a pojedyncza dataklasa (np. adres) to jeden element
    return wartosc if isinstance(wartosc, tuple) else (wartosc,)


def _pola_wszystkie(pola: tuple[PoleWejscia, ...]) -> Iterator[PoleWejscia]:
    # Pola na każdym poziomie: pola dataklasy i, po każdym z nich, pola jego pozycji
    for pole in pola:
        yield pole
        yield from _pola_wszystkie(pole.pozycje)


def _wartosci_pol(pola: tuple[PoleWejscia, ...], dane: object) -> Iterator[object]:
    # Wartości pól na każdym poziomie, w tej samej kolejności co `_pola_wszystkie`
    for pole in pola:
        wartosc = getattr(dane, pole.nazwa)
        yield wartosc
        if pole.pozycje and wartosc is not None:
            for pozycja in _elementy_pozycji(wartosc):
                yield from _wartosci_pol(pole.pozycje, pozycja)


def _przeksztalc_pola[D: DataclassInstance](
    pola: tuple[PoleWejscia, ...], dane: D, zamien: Callable[[PoleWejscia, object], object]
) -> D:
    # Zamienia wartości pól dataklasy i pól jej pozycji. Pozycje przechodzą element po elemencie, a zwraca
    # te same dane, gdy żadna wartość się nie zmieniła.
    zmiany: dict[str, object] = {}
    for pole in pola:
        wartosc = getattr(dane, pole.nazwa)
        wejscie = wartosc
        if pole.pozycje and wartosc is not None:
            if isinstance(wartosc, tuple):
                wejscie = tuple(_przeksztalc_pola(pole.pozycje, pozycja, zamien) for pozycja in wartosc)
            else:
                wejscie = _przeksztalc_pola(pole.pozycje, wartosc, zamien)
        nowa = zamien(pole, wejscie)
        if nowa is not wartosc:
            zmiany[pole.nazwa] = nowa
    return replace(dane, **zmiany) if zmiany else dane


def _ma_poufne[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P]) -> bool:
    return any(pole.poufne for pole in _pola_wszystkie(op.pola))


def _ma_plik[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], dane: D) -> bool:
    return any(isinstance(wartosc, Plik) for wartosc in _wartosci_pol(op.pola, dane))


def _wysylka[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P]) -> bool:
    return op.skutek is Skutek.SIEC and op.potwierdzenie is not None


def _bez_poufnych[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], dane: D) -> D:
    # Pola poufne, także w pozycjach, nie wchodzą do podglądu
    if not _ma_poufne(op):
        return dane
    return _przeksztalc_pola(op.pola, dane, lambda pole, wartosc: None if pole.poufne else wartosc)


def _numer_dokumentu[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], dane: D) -> int:
    # Wiele dokumentów ma jedno pole liczbowe, a deklaracja pilnuje, że to ono identyfikuje dokument
    wartosc: object = getattr(dane, op.pola[0].nazwa)
    if not isinstance(wartosc, int) or isinstance(wartosc, bool):
        raise ValueError(f"Operacja {op.klucz} wielu dokumentów ma pole, które nie jest liczbą.")
    return wartosc


def _dane_json[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], dane: D) -> str:
    # Pola poufne nie wchodzą do wiersza, plik zostaje jako nazwa i skrót treści. Dotyczy to też pozycji.
    def zamien(pole: PoleWejscia, wartosc: object) -> object:
        if pole.poufne:
            return None
        if isinstance(wartosc, Plik):
            return _SladPliku(nazwa=wartosc.nazwa, sha256=hashlib.sha256(wartosc.tresc).hexdigest())
        return wartosc

    return do_json(_przeksztalc_pola(op.pola, dane, zamien))


def _skrot(dane_json: str) -> str:
    return hashlib.sha256(dane_json.encode("utf-8")).hexdigest()


def _skrot_podgladu[D: DataclassInstance, W, R, P](
    k: Kontekst | KontekstProgramu, op: Operacja[D, W, R, P], dane: D, podglad: object
) -> str:
    # Krótki skrót, który człowiek przepisuje do potwierdzenia: klucz operacji, firma, polecenie i podgląd
    # Program nie ma firmy, więc jej miejsce w skrócie zostaje puste
    firma = k.firma.id if isinstance(k, Kontekst) else None
    tekst = do_json((op.klucz, firma, _dane_json(op, dane), podglad))
    return hashlib.sha256(tekst.encode("utf-8")).hexdigest()[:16]


def _skrot_grupy[P](k: Kontekst, klucz: str, dokumenty: tuple[Przygotowane[P], ...], zdania: tuple[str, ...]) -> str:
    tekst = do_json((klucz, k.firma.id, tuple(dokumenty_skrot.skrot for dokumenty_skrot in dokumenty), zdania))
    return hashlib.sha256(tekst.encode("utf-8")).hexdigest()[:16]


def _id_dokumentu(id_grupy: str, skrot_danych: str) -> str:
    # Dwa skróty są stałej długości, więc sklejenie bez separatora nie miesza par.
    return hashlib.sha256((id_grupy + skrot_danych).encode("utf-8")).hexdigest()[:32]


def _wynik_z_json[D: DataclassInstance, W, R, P](op: Operacja[D, W, R, P], tekst: str) -> W:
    # Typ wyniku bierze się z adnotacji funkcji wykonującej, bo Operacja go nie przechowuje.
    typ = get_type_hints(op.wykonaj)["return"]
    return cast("W", z_json(typ, tekst))


def _stan_bazy(stan: StanWykonania) -> str:
    return stan.name.lower()


def _czytaj_po_koncu(conn: sqlite3.Connection, id_polecenia: str) -> tabela.Wiersz:
    wiersz = tabela.czytaj(conn, id_polecenia)
    if wiersz is None:
        raise ValueError(f"Wiersz wykonania {id_polecenia} zniknął w trakcie wykonania: błąd programu.")
    return wiersz


def _ma_wpisy(conn: sqlite3.Connection, id_polecenia: str) -> bool:
    return len(wpisy_polecenia(conn, id_polecenia)) > 0


def _wstaw(
    conn: sqlite3.Connection,
    wykonawca: Wykonawca,
    klucz: str,
    id_polecenia: str,
    id_grupy: str | None,
    dane_json: str,
    skrot_danych: str,
    podglad_json: str | None,
    skrot_podgladu: str | None,
    stan: str,
    teraz: datetime,
) -> None:
    tabela.wstaw(
        conn,
        id_polecenia=id_polecenia,
        id_grupy=id_grupy,
        operacja=klucz,
        wejscie=wykonawca.wejscie.name,
        osoba=wykonawca.osoba,
        dane_json=dane_json,
        skrot_danych=skrot_danych,
        podglad_json=podglad_json,
        skrot_podgladu=skrot_podgladu,
        stan=stan,
        teraz=teraz,
    )
