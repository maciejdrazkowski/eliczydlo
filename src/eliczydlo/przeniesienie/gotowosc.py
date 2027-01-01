"""Moduły potrzebne do przeniesienia firmy i ich gotowość.

Tabela P1 z planu daje moduły dla każdego układu form i ksiąg. Dane firmy dokładają
moduły tabel, które mają zawartość, oraz wspólników spółki cywilnej. Moduł zgłasza
gotowość wpisem w `GOTOWE`, a brak wpisu dla któregoś układu go zatrzymuje.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie
from eliczydlo.silnik.wybor import Gdy

# Plik losów tabel należy do silnika bazy. Tu tylko czyta kolumnę `modul`.
LOS_TABEL = Path(__file__).resolve().parents[1] / "silnik" / "baza" / "los_tabel.tsv"

# Tabela P1: stałe moduły trafiają do każdego układu, reszta zależy od formy i księgi.
WYMAGANIA: tuple[tuple[Gdy, tuple[str, ...]], ...] = (
    (Gdy(), ("rdzen", "faktury", "bank", "vat", "ordynacja", "pcc")),
    (
        Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KPIR,), opodatkowanie=(Opodatkowanie.SKALA,)),
        ("kpir", "pit", "zus"),
    ),
    (
        Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KPIR,), opodatkowanie=(Opodatkowanie.LINIOWY,)),
        ("kpir", "pit", "zus"),
    ),
    (
        Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.EWIDENCJA_RYCZALTU,), opodatkowanie=(Opodatkowanie.RYCZALT,)),
        ("ryczalt", "zus"),
    ),
    (
        Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,), opodatkowanie=(Opodatkowanie.SKALA,)),
        ("ksiegi", "pit", "zus"),
    ),
    (
        Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,), opodatkowanie=(Opodatkowanie.LINIOWY,)),
        ("ksiegi", "pit", "zus"),
    ),
    (Gdy(forma=(Forma.SPOLKA_CYWILNA,), ksiega=(Ksiega.KPIR,)), ("kpir", "pit", "zus")),
    (Gdy(forma=(Forma.SPOLKA_CYWILNA,), ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), ("ryczalt", "zus")),
    (Gdy(forma=(Forma.SPOLKA_CYWILNA,), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), ("ksiegi", "pit", "zus")),
    (
        Gdy(forma=(Forma.SPOLKA_ZOO,), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,), opodatkowanie=(Opodatkowanie.CIT,)),
        ("ksiegi", "cit"),
    ),
    (
        Gdy(
            forma=(Forma.SPOLKA_ZOO,),
            ksiega=(Ksiega.KSIEGI_RACHUNKOWE,),
            opodatkowanie=(Opodatkowanie.CIT_ESTONSKI,),
        ),
        ("ksiegi", "cit"),
    ),
)


@dataclass(frozen=True, slots=True)
class Gotowosc:
    modul: str
    gdy: Gdy


# Wpisy dokładają moduły, gdy są gotowe. Na razie żaden moduł nie jest gotowy.
GOTOWE: tuple[Gotowosc, ...] = ()


def moduly_gotowe() -> tuple[str, ...]:
    """Nazwy modułów z `GOTOWE`, posortowane i bez powtórek. Zapis i odczyt blokad biorą je stąd."""
    return tuple(sorted({wpis.modul for wpis in GOTOWE}))


@dataclass(frozen=True, slots=True)
class BrakTabeli:
    tabele: frozenset[str]
    nazwa: str


# Tabele, które wymagają wyjaśnienia przed przełączeniem, zanim moduł będzie kompletny.
BRAKI_TABEL: tuple[BrakTabeli, ...] = (
    BrakTabeli(frozenset({"oss_rejestracja", "ioss_rejestracja"}), "kwoty OSS i IOSS"),
)


def brakujace(firma: Firma, niepuste: frozenset[str]) -> tuple[str, ...]:
    """Moduły niegotowe dla firmy, a potem nazwy braków tabel z `BRAKI_TABEL`.

    `niepuste` to nazwy starych tabel z danymi. Moduł, który nie ma gotowego wpisu
    dla któregoś z układów wymagających go, trafia do wyniku.
    """
    zestawy = _zestawy_cech(firma)
    wymagajacy: dict[str, list[Cechy]] = {}
    for cechy in zestawy:
        for modul in _moduly_cech(cechy):
            wymagajacy.setdefault(modul, []).append(cechy)
    # Tabela z danymi wymaga swojego modułu u firmy na każdym układzie.
    for modul in _moduly_tabel(niepuste):
        wymagajacy.setdefault(modul, []).extend(zestawy)
    niegotowe = sorted(
        modul
        for modul, potrzebne in wymagajacy.items()
        if not all(_gotowy(modul, cechy) for cechy in potrzebne)
    )
    nazwy = tuple(brak.nazwa for brak in BRAKI_TABEL if brak.tabele & niepuste)
    return (*niegotowe, *nazwy)


def _zestawy_cech(firma: Firma) -> tuple[Cechy, ...]:
    zestawy = [okres.cechy for okres in firma.okresy]
    for okres in firma.okresy:
        if okres.cechy.forma is not Forma.SPOLKA_CYWILNA:
            continue
        for wspolnik in firma.wspolnicy:
            dzien = max(okres.okno.od, wspolnik.okno.od)
            if okres.okno.zawiera(dzien) and wspolnik.okno.zawiera(dzien):
                zestawy.append(firma.cechy_wspolnika(wspolnik.id, dzien))
    return tuple(zestawy)


def _moduly_cech(cechy: Cechy) -> frozenset[str]:
    return frozenset(modul for gdy, moduly in WYMAGANIA if gdy.pasuje(cechy) for modul in moduly)


def _moduly_tabel(niepuste: frozenset[str]) -> frozenset[str]:
    mapa = _modul_tabeli()
    return frozenset(mapa[tabela] for tabela in niepuste if tabela in mapa)


def modul_tabeli(tabela: str) -> str | None:
    """Moduł, który los tabeli starej bazy przypisuje tabeli, albo `None`, gdy los jej nie zna."""
    return _modul_tabeli().get(tabela)


def ma_stara_historie(modul: str) -> bool:
    """Czy los przypisuje modułowi jakiś tabelę starego programu, czyli czy ma on dane do przeniesienia."""
    return modul in _modul_tabeli().values()


def _gotowy(modul: str, cechy: Cechy) -> bool:
    return any(wpis.modul == modul and wpis.gdy.pasuje(cechy) for wpis in GOTOWE)


@cache
def _modul_tabeli() -> dict[str, str]:
    wiersze = LOS_TABEL.read_text(encoding="utf-8").splitlines()
    mapa: dict[str, str] = {}
    # Pierwszy wiersz to nagłówek: stara|los|nowa|modul|powod.
    for wiersz in wiersze[1:]:
        kolumny = wiersz.split("|")
        if len(kolumny) != 5:
            raise ValueError(f"Zły wiersz w {LOS_TABEL.name}: {wiersz}")
        mapa[kolumny[0]] = kolumny[3]
    return mapa
