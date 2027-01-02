"""Los tabel z rozdziałów 5 i 6 planu: pliki `los_tabel.tsv` i `tabele.tsv` oraz zgodność z `TABELE`."""

from __future__ import annotations

from importlib import resources

from eliczydlo.silnik.baza.klasy import TABELE

LOS_NAGLOWEK = "stara|los|nowa|modul|powod"
TABELE_NAGLOWEK = "tabela|klasa|tworzy"

# Moduły, które przenoszą dane albo tworzą tabelę. Lista zamknięta, żeby literówka w pliku nie zakładała nowego twórcy.
MODULY = frozenset(
    {
        "rdzen",
        "pcc",
        "ryczalt",
        "faktury",
        "bank",
        "kpir",
        "vat",
        "zus",
        "place",
        "ksiegi",
        "pit",
        "cit",
        "ordynacja",
        "doradca",
    }
)


def _wiersze(nazwa: str, naglowek: str) -> list[list[str]]:
    # Czytamy przez pakiet, nie przez ścieżkę względem testu, żeby test widział ten sam plik co program po instalacji.
    tekst = resources.files("eliczydlo.silnik.baza").joinpath(nazwa).read_text(encoding="utf-8")
    pierwsza, *reszta = tekst.splitlines()
    assert pierwsza == naglowek
    return [wiersz.split("|") for wiersz in reszta]


def _los() -> list[list[str]]:
    return _wiersze("los_tabel.tsv", LOS_NAGLOWEK)


def _tabele() -> list[list[str]]:
    return _wiersze("tabele.tsv", TABELE_NAGLOWEK)


def _nowe_nazwy() -> set[str]:
    return {nazwa for wiersz in _los() for nazwa in wiersz[2].split(",")}


def test_los_ma_207_roznych_starych_tabel() -> None:
    assert len({wiersz[0] for wiersz in _los()}) == 207


def test_los_ma_112_zostaje_i_95_scala() -> None:
    losy = [wiersz[1] for wiersz in _los()]
    assert losy.count("zostaje") == 112
    assert losy.count("scala") == 95


def test_nowa_ma_149_roznych_nazw() -> None:
    assert len(_nowe_nazwy()) == 149


def test_kazda_nazwa_z_nowa_jest_na_liscie_256_tabel() -> None:
    assert len(_tabele()) == 256
    lista = {wiersz[0] for wiersz in _tabele()}
    assert _nowe_nazwy() <= lista


def test_107_tabel_nie_ma_starego_zrodla_w_los() -> None:
    # Zbiorcza deklaracja PCC i uchwały wspólników to nowe tabele bez wiersza w los_tabel.tsv, więc licznik rośnie.
    lista = {wiersz[0] for wiersz in _tabele()}
    assert len(lista - _nowe_nazwy()) == 107


def test_modul_i_tworzy_sa_na_liscie_zamknietej() -> None:
    assert {wiersz[3] for wiersz in _los()} <= MODULY
    assert {wiersz[2] for wiersz in _tabele()} <= MODULY


def test_tabele_zgodne_z_tabele_tsv() -> None:
    # `Klasa` ma wartości StrEnum pisane małymi literami, a w pliku stoją nazwy członków, więc porównujemy `name`.
    wiersze = {wiersz[0]: wiersz for wiersz in _tabele()}
    for tabela, opis in TABELE.items():
        assert opis.klasa.name == wiersze[tabela][1]
        assert opis.tworzy == wiersze[tabela][2]
