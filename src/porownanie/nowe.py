"""Nowy silnik po stronie porównania: kontekst firmy testowej i odwrócenie spłaszczenia przypadku.

Kontekst składa się jak `sesja` w `eliczydlo.operacje.srodowisko`, ale zwraca połączenie
jako wartość, bo porównanie nie ma bloku `with`. Połączenie zamyka koniec procesu polecenia.
"""

import dataclasses
import re
import tomllib
import uuid
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, cast, get_args, get_origin, get_type_hints

from eliczydlo.moduly import spis
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza.firma import wczytaj_firme
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from porownanie.model import Przypadek, Srodowisko

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

OSOBA = "porownanie"
FIRMY = Path(__file__).resolve().parent / "firmy"
# Południe dnia porównania: chwila nie wypada w sąsiedni dzień przy żadnej strefie.
POLUDNIE = time(12, 0)
_LICZBA = re.compile(r"-?\d+")


def wybory(firma: str, katalog: Path = FIRMY) -> tuple[WyborSprawy, ...]:
    """Odpowiedzi użytkownika z tabel `[[wybor]]` w `firma.toml`, w tej samej postaci co przy prawdziwym przeniesieniu.

    Pozycja niesie `sprawa` (identyfikator sprawy z budowy, `kod:hash`), `klucz` i `wybor`. Identyfikatora nie
    liczy się ponownie, bo budowa już go wylicza i zapisuje w pliku; sprawdzenie zgodności z kluczem jest w teście.
    """
    with (katalog / firma / "firma.toml").open("rb") as plik:
        dane: dict[str, object] = tomllib.load(plik)
    wynik: list[WyborSprawy] = []
    pozycje = dane.get("wybor", [])
    if not isinstance(pozycje, list):
        raise ValueError(f"firma {firma}: [[wybor]] musi być tablicą tabel")
    for pozycja in pozycje:
        if not isinstance(pozycja, dict) or not {"sprawa", "klucz", "wybor"} <= set(pozycja):
            raise ValueError(f"firma {firma}: pozycja [[wybor]] musi mieć sprawa, klucz i wybor")
        wynik.append(
            WyborSprawy(
                sprawa=str(pozycja["sprawa"]),
                wybor=str(pozycja["wybor"]),
                powod="odpowiedź użytkownika w firma.toml",
            )
        )
    return tuple(wynik)


def kontekst(s: Srodowisko) -> Kontekst:
    conn = otworz(s.baza)
    try:
        firma = wczytaj_firme(conn)
    except BaseException:
        # Odmowa przy odczycie firmy nie może zostawić otwartego połączenia.
        conn.close()
        raise
    return Kontekst(
        conn=conn,
        zegar=Zegar(staly=datetime.combine(s.dzien, POLUDNIE, tzinfo=WARSZAWA)),
        przepisy=zbior.wczytaj(),
        firma=firma,
        wykonawca=Wykonawca(osoba=OSOBA, wejscie=Wejscie.CLI),
        # Porównanie nie łączy się z siecią, więc port zgłasza błąd przy każdym użyciu.
        porty=Porty.zabronione(),
        config=s.config,
        katalog_plikow=s.katalog,
        zrodla_zobowiazan=spis.zrodla_zobowiazan(),
        zrodla_terminow=spis.zrodla_terminow(),
        zrodla_spraw=spis.zrodla_spraw(),
        # Każdy zapis w dzienniku ma numer polecenia. Porównanie nie ma użytkownika, więc numer daje każde wywołanie kontekstu.
        id_polecenia=str(uuid.uuid4()),
    )


def dane[D: DataclassInstance](p: Przypadek, typ: type[D]) -> D:
    """Odwraca spłaszczenie `p.dane` do dataclassy `typ`.

    Pusta lista to brak wpisów bez wpisu w `brak`. Lista z wpisem w `brak` jest nieznana,
    więc nie może wyjść jako pusta, bo wtedy odpowiedź bez danych wyglądałaby na zerową.
    """
    plaskie = _plaskie(p.dane)
    brak = frozenset(p.brak)
    zuzyte: set[str] = set()
    wynik = _obiekt(typ, "", plaskie, brak, zuzyte)
    nieznane = sorted(set(plaskie) - zuzyte)
    if nieznane:
        raise ValueError(f"{p.id}: nieznany klucz {', '.join(nieznane)}")
    return cast(D, wynik)


def _plaskie(pary: tuple[tuple[str, str], ...]) -> dict[str, str]:
    plaskie: dict[str, str] = {}
    for klucz, wartosc in pary:
        # Drugi wpis tego samego klucza zmieniłby wynik po cichu, więc odmowa.
        if klucz in plaskie:
            raise ValueError(f"klucz {klucz} występuje dwa razy")
        plaskie[klucz] = wartosc
    return plaskie


def _obiekt(
    typ: type[DataclassInstance],
    prefiks: str,
    plaskie: dict[str, str],
    brak: frozenset[str],
    zuzyte: set[str],
) -> object:
    hints = get_type_hints(typ)
    pola = {
        pole.name: _wartosc(
            hints[pole.name], _klucz(prefiks, pole.name), plaskie, brak, zuzyte
        )
        for pole in dataclasses.fields(typ)
    }
    # Konstruktor przyjmuje pola po nazwie, a typ jest znany dopiero w czasie biegu.
    return cast(object, typ(**pola))


def _wartosc(
    typ: object,
    klucz: str,
    plaskie: dict[str, str],
    brak: frozenset[str],
    zuzyte: set[str],
) -> object:
    if get_origin(typ) is tuple:
        return _lista(typ, klucz, plaskie, brak, zuzyte)
    if isinstance(typ, type) and dataclasses.is_dataclass(typ):
        return _obiekt(typ, klucz, plaskie, brak, zuzyte)
    if klucz in brak:
        raise ValueError(f"pole {klucz} jest nieznane")
    if klucz not in plaskie:
        raise ValueError(f"brak pola {klucz}")
    zuzyte.add(klucz)
    return _skalar(typ, klucz, plaskie[klucz])


def _lista(
    typ: object,
    klucz: str,
    plaskie: dict[str, str],
    brak: frozenset[str],
    zuzyte: set[str],
) -> tuple[object, ...]:
    args = get_args(typ)
    if len(args) != 2 or args[1] is not Ellipsis:
        raise TypeError(f"lista {klucz} ma typ inny niż tuple[X, ...]")
    wpisy: list[object] = []
    numer = 0
    while _jest_wpis(klucz, numer, plaskie):
        wpisy.append(_wartosc(args[0], f"{klucz}.{numer}", plaskie, brak, zuzyte))
        numer += 1
    if klucz in brak and wpisy:
        raise ValueError(f"lista {klucz} ma wpisy, a stoi w brak")
    if klucz in brak:
        raise ValueError(f"lista {klucz} jest nieznana, a nie pusta")
    return tuple(wpisy)


def _jest_wpis(klucz: str, numer: int, plaskie: dict[str, str]) -> bool:
    prefiks = f"{klucz}.{numer}"
    return any(k == prefiks or k.startswith(prefiks + ".") for k in plaskie)


def _skalar(typ: object, klucz: str, tekst: str) -> object:
    if typ is str:
        return tekst
    if typ is bool:
        if tekst == "true":
            return True
        if tekst == "false":
            return False
        raise ValueError(f"{klucz}: oczekiwano true albo false, jest {tekst!r}")
    if typ is int:
        if not _LICZBA.fullmatch(tekst):
            raise ValueError(f"{klucz}: oczekiwano liczby całkowitej, jest {tekst!r}")
        return int(tekst)
    if typ is date:
        return date.fromisoformat(tekst)
    if typ is Decimal:
        try:
            kwota = Decimal(tekst)
        except InvalidOperation as blad:
            raise ValueError(f"{klucz}: kwota nieczytelna, jest {tekst!r}") from blad
        if not kwota.is_finite():
            raise ValueError(f"{klucz}: kwota nieskończona albo nie-liczba, jest {tekst!r}")
        return kwota
    raise TypeError(f"nieobsługiwany typ pola {klucz}: {typ!r}")


def _klucz(prefiks: str, nazwa: str) -> str:
    return nazwa if prefiks == "" else f"{prefiks}.{nazwa}"
