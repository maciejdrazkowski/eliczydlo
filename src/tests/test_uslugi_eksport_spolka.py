"""Eksport toru wspólnego
rozgałęziony po `prowadzi_ksiegi_handlowe(cfg)`.

Wcześniej `uslugi.eksport.eksportuj_po_zmianie` wołała
bezwarunkowo `kpir_eksport.eksportuj_wszystko`, więc katalog eksportu
spółki dostawał cztery pliki toru KPiR (`kpir-{rok}.csv`,
`remanenty.csv`, `srodki-trwale.csv`, `zamkniecia.csv`) — cudzą księgę,
której spółka nie prowadzi. Trzy testy:

1. spółka NIE dostaje plików toru KPiR — ani w liście zwróconej, ani na
   dysku (reguła 3 AGENTS.md: lista jest deklaracją, katalog dowodem);
2. JDG dostaje dokładnie te same siedem plików co wcześniej —
   para chroniąca tor KPiR przed regresją;
3. spółka dostaje w zamian dziennik księgowań i zestawienie obrotów
   i sald swojego okresu — „nie pisz cudzej księgi" bez „napisz własną"
   zamieniłoby lukę na inną lukę.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import eksport as uslugi_eksport
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_OPERACJA = date(2027, 3, 1)
_ROK = 2027

#: Pliki toru KPiR, których spółka z o.o. nie dostaje, bo nie powstają dla podmiotu
#: prowadzącego księgi rachunkowe.
_PLIKI_TORU_KPIR = (
    f"kpir-{_ROK}.csv",
    "remanenty.csv",
    "srodki-trwale.csv",
    "zamkniecia.csv",
    "zamkniecia-roczne.csv",
)


@pytest.fixture
def spolka(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Spółka z o.o. założona procedurą startu (`uslugi.inicjacja.
    zaloz_podmiot`), z otwartym okresem obrotowym, zasianym planem kont
    i jednym zaksięgowanym dekretem — ten sam wzorzec, którego już
    używa `test_uslugi_ksiegi_dokumenty.py::spolka`, plus jeden dekret,
    żeby dziennik i zestawienie miały co pokazać."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="FV 1/2027",
        pozycje=[
            PozycjaDekretu("200", "Wn", Decimal("1230.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
            PozycjaDekretu("221", "Ma", Decimal("230.00")),
        ],
    )
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Jednoosobowa działalność — druga gałąź tego samego szablonu, bez
    żadnego dekretu (tor KPiR nie potrzebuje ksiąg rachunkowych do
    wygenerowania swoich siedmiu plików)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa Jan Kowalski",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


def test_spolka_nie_dostaje_plikow_toru_kpir(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    cfg, conn = spolka
    katalog = cfg.sciezka("eksport")

    pliki = uslugi_eksport.eksportuj_po_zmianie(cfg, conn, _ROK)

    nazwy_zwrocone = {p.name for p in pliki}
    for nazwa in _PLIKI_TORU_KPIR:
        assert nazwa not in nazwy_zwrocone, (
            f"{nazwa} nie powinien wyjść z eksportu spółki — to plik toru KPiR"
        )
        assert not (katalog / nazwa).exists(), (
            f"{nazwa} nie powinien powstać w katalogu eksportu spółki"
        )


def test_jdg_dostaje_wciaz_osiem_plikow_toru_kpir(
    jdg: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    cfg, conn = jdg
    katalog = cfg.sciezka("eksport")

    pliki = uslugi_eksport.eksportuj_po_zmianie(cfg, conn, _ROK)

    nazwy = sorted(p.name for p in pliki)
    assert nazwy == sorted(
        [
            "dziennik-zdarzen.jsonl",
            f"kpir-{_ROK}.csv",
            f"rejestr-vat-sprzedaz-{_ROK}.csv",
            f"rejestr-vat-zakup-{_ROK}.csv",
            "remanenty.csv",
            "srodki-trwale.csv",
            "zamkniecia.csv",
            "zamkniecia-roczne.csv",
        ]
    )
    assert all((katalog / n).is_file() for n in nazwy)


def test_jdg_z_dwoma_latami_dostaje_zamkniecia_roczne_raz(
    jdg: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Eksport po zmianie dla dwóch lat zwraca `zamkniecia-roczne.csv` jeden raz: plik ma wszystkie lata, a lista
    trafia do człowieka. Przed poprawką funkcja dopisuje go raz na każdy rok, więc liczba 2 zamiast 1 pada na asercji."""
    cfg, conn = jdg

    pliki = uslugi_eksport.eksportuj_po_zmianie(cfg, conn, _ROK, _ROK + 1)

    assert [p.name for p in pliki].count("zamkniecia-roczne.csv") == 1


def test_spolka_dostaje_dziennik_i_obroty(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    cfg, conn = spolka
    katalog = cfg.sciezka("eksport")

    pliki = uslugi_eksport.eksportuj_po_zmianie(cfg, conn, _ROK)

    # PEŁNA lista nazw, nie prefiks: para JDG wyżej
    # przypina dokładny zestaw siedmiu plików, a spółka do miała
    # tu wyłącznie `startswith` — czyli asercję, którą przeszedłby także
    # eksport dokładający spółce cudze pliki.
    nazwy = sorted(p.name for p in pliki)
    assert nazwy == sorted(
        [
            f"dziennik-{_START.isoformat()}_{_KONIEC.isoformat()}.csv",
            "dziennik-zdarzen.jsonl",
            f"obroty-salda-{_START.isoformat()}_{_KONIEC.isoformat()}-syntetycznie.csv",
            f"rejestr-vat-sprzedaz-{_ROK}.csv",
            f"rejestr-vat-zakup-{_ROK}.csv",
        ]
    ), nazwy
    assert all((katalog / n).is_file() for n in nazwy), "plik zadeklarowany, nie zapisany"

    dziennik = katalog / f"dziennik-{_START.isoformat()}_{_KONIEC.isoformat()}.csv"
    tresc_dziennika = dziennik.read_bytes().decode("utf-8")
    assert "200" in tresc_dziennika and "1230.00" in tresc_dziennika


def test_sciezka_zestawienia_ta_sama_dla_zapisu_i_dla_odczytu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """`uslugi.rozliczenie.artefakty_miesiaca` przewidywała
    ścieżkę zrzutu obrotów i sald z WŁASNEJ pary parametrów (`na_dzien` =
    koniec miesiąca, `syntetycznie=False`), a `nazwa_pliku_zestawienia`
    niesie oba — więc przewidziana nazwa nie trafiała w zapisany plik
    NIGDY i krok 7 spółki zawsze mówił „brak pliku".

    Dowodem jest `Artefakt.gotowy` liczony przez `is_file`, nie
    porównanie dwóch napisów w teście (reguła twarda 3).

    MUTACJA-DOWOD: przywrócenie w `_sciezka_zestawienia_ksiag`
    wywołania `uslugi_ksiegi.obroty_i_salda(..., na_dzien=koniec
    miesiąca)` czerwieni ten test na asercji `zestawienie.gotowy`."""
    cfg, conn = spolka

    uslugi_eksport.eksportuj_po_zmianie(cfg, conn, _ROK)
    artefakty = uslugi_rozliczenie.artefakty_miesiaca(cfg, conn, f"{_ROK}-03")

    zestawienie = [a for a in artefakty if "obroty i salda" in a.nazwa]
    assert len(zestawienie) == 1, [a.nazwa for a in artefakty]
    assert zestawienie[0].gotowy, zestawienie[0]
    assert Path(zestawienie[0].sciezka).is_file()
