"""Nowy silnik po stronie porównania: kontekst firmy i odwrócenie spłaszczenia przypadku."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly import spis
from eliczydlo.silnik import baza
from eliczydlo.silnik.kontekst import Kontekst, ZrodloSpraw, ZrodloTerminow, ZrodloZobowiazan
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zobowiazanie import PodatekPrzedawnienia, Sprawa, Zobowiazanie
from porownanie.model import Przypadek, Srodowisko
from porownanie.nowe import dane, kontekst

TERAZ = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
OD = "2026-01-01"
UTWORZONO = "2026-01-01T00:00:00.000Z"
NAZWA_FIRMY = "Firma Próbna F02"


@dataclass(frozen=True, slots=True)
class Pozycja:
    netto: Decimal
    stawka: str


@dataclass(frozen=True, slots=True)
class Rozliczenie:
    data: date
    pozycje: tuple[Pozycja, ...]
    liczba: int


def _zaloz_firme(sciezka: Path) -> None:
    """Fikcyjna JDG na KPiR ze skalą, zwolniona z VAT, z tym samym układem co w testach firmy."""
    conn: sqlite3.Connection = baza.otworz(sciezka)
    try:
        baza.migruj(conn, teraz=TERAZ)
        conn.execute(
            "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234563218', ?, ?)",
            (OD, UTWORZONO),
        )
        conn.execute(
            "INSERT INTO ustawienie (klucz, wartosc, od, utworzono) VALUES ('firma.nazwa', ?, ?, ?)",
            (NAZWA_FIRMY, OD, UTWORZONO),
        )
        conn.execute(
            "INSERT INTO forma_prawna (forma, ksiega, od, utworzono) VALUES ('JDG', 'KPIR', ?, ?)",
            (OD, UTWORZONO),
        )
        conn.execute(
            "INSERT INTO profil_vat (status, od, utworzono) VALUES ('zwolniony', ?, ?)",
            (OD, UTWORZONO),
        )
        conn.execute(
            "INSERT INTO profil_pit (forma, od, utworzono) VALUES ('SKALA', ?, ?)",
            (OD, UTWORZONO),
        )
    finally:
        conn.close()


def _brak_zobowiazan(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    return ()


def _brak_terminu(k: Kontekst, podatek: PodatekPrzedawnienia, okres: Okres) -> date | None:
    return None


def _brak_spraw(k: Kontekst) -> tuple[Sprawa, ...]:
    return ()


def _przypadek(dane_przypadku: tuple[tuple[str, str], ...], brak: tuple[str, ...] = ()) -> Przypadek:
    return Przypadek(
        id="przyklad:test/regula/001",
        modul="test",
        na_dzien=date(2026, 10, 31),
        cechy=("JDG", "KPIR", "SKALA", "ZWOLNIONY"),
        dane=dane_przypadku,
        brak=brak,
        pola=("liczba",),
    )


# Przychód F02 z opisu kroku: 600,00 + 600,00 + 300,00 = 1500,00 zł, data z przykładu zdarzenia.
PLASKIE_F02 = (
    ("data", "2026-10-20"),
    ("pozycje.0.netto", "600.00"),
    ("pozycje.0.stawka", "s23"),
    ("pozycje.1.netto", "600.00"),
    ("pozycje.1.stawka", "s23"),
    ("pozycje.2.netto", "300.00"),
    ("pozycje.2.stawka", "s23"),
    ("liczba", "3"),
)


def test_kontekst_oddaje_config_katalog_i_zrodla_w_kolejnosci_spisu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sciezka = tmp_path / "firma.db"
    _zaloz_firme(sciezka)
    katalog = tmp_path / "pliki"
    config = tmp_path / "config.toml"
    zobowiazania_kpir = ZrodloZobowiazan("kpir", _brak_zobowiazan)
    zobowiazania_vat = ZrodloZobowiazan("vat", _brak_zobowiazan)
    terminy = ZrodloTerminow("kpir", _brak_terminu)
    sprawy = ZrodloSpraw("kpir", _brak_spraw)
    monkeypatch.setattr(
        spis, "ZRODLA_ZOBOWIAZAN_MODULOW", ((zobowiazania_kpir,), (zobowiazania_vat,))
    )
    monkeypatch.setattr(spis, "ZRODLA_TERMINOW_MODULOW", ((terminy,),))
    monkeypatch.setattr(spis, "ZRODLA_SPRAW_MODULOW", ((sprawy,),))

    k = kontekst(Srodowisko(katalog=katalog, baza=sciezka, config=config, dzien=date(2026, 11, 1)))
    try:
        assert k.config == config
        assert k.katalog_plikow == katalog
        assert k.zrodla_zobowiazan == (zobowiazania_kpir, zobowiazania_vat)
        assert k.zrodla_terminow == (terminy,)
        assert k.zrodla_spraw == (sprawy,)
        assert k.firma.nazwa == NAZWA_FIRMY
        assert k.zegar.dzis() == date(2026, 11, 1)
        assert k.wykonawca.osoba == "porownanie"
    finally:
        k.conn.close()


def test_dane_odwracaja_splaszczenie_z_datami_i_kwotami() -> None:
    wynik = dane(_przypadek(PLASKIE_F02), Rozliczenie)
    assert wynik == Rozliczenie(
        data=date(2026, 10, 20),
        pozycje=(
            Pozycja(Decimal("600.00"), "s23"),
            Pozycja(Decimal("600.00"), "s23"),
            Pozycja(Decimal("300.00"), "s23"),
        ),
        liczba=3,
    )
    assert sum((p.netto for p in wynik.pozycje), Decimal("0")) == Decimal("1500.00")


def test_pusta_lista_bez_wpisow_i_bez_brak_to_pusta_krotka() -> None:
    wynik = dane(
        _przypadek((("data", "2026-10-20"), ("liczba", "0"))),
        Rozliczenie,
    )
    assert wynik.pozycje == ()
    assert wynik.liczba == 0


def test_pusta_lista_oznaczona_w_brak_jest_bledem_nie_pustym_wynikiem() -> None:
    # Pusta lista i jej brak to dwa różne przypadki. Gdy brak jest jawny, nie wolno wyjść pustą krotką.
    with pytest.raises(ValueError, match="pozycje"):
        dane(
            _przypadek((("data", "2026-10-20"), ("liczba", "0")), brak=("pozycje",)),
            Rozliczenie,
        )


def test_wpisy_listy_przy_brak_na_tej_liscie_sa_bledem() -> None:
    with pytest.raises(ValueError, match="pozycje"):
        dane(_przypadek(PLASKIE_F02, brak=("pozycje",)), Rozliczenie)


def test_brak_skalara_jest_bledem() -> None:
    with pytest.raises(ValueError, match="liczba"):
        dane(_przypadek(PLASKIE_F02, brak=("liczba",)), Rozliczenie)


def test_brak_pola_skalarnego_bez_wpisu_jest_bledem() -> None:
    bez_liczby = tuple(p for p in PLASKIE_F02 if p[0] != "liczba")
    with pytest.raises(ValueError, match="brak pola liczba"):
        dane(_przypadek(bez_liczby), Rozliczenie)


def test_nieznany_klucz_jest_bledem() -> None:
    with pytest.raises(ValueError, match="nieznany klucz dodatkowe"):
        dane(_przypadek((*PLASKIE_F02, ("dodatkowe", "1"))), Rozliczenie)


def test_zduplikowany_klucz_jest_bledem() -> None:
    with pytest.raises(ValueError, match="występuje dwa razy"):
        dane(_przypadek((*PLASKIE_F02, ("liczba", "4"))), Rozliczenie)


def test_kwota_z_przecinkiem_jest_bledem() -> None:
    zle = tuple(
        ("pozycje.0.netto", "600,00") if p[0] == "pozycje.0.netto" else p for p in PLASKIE_F02
    )
    with pytest.raises(ValueError, match="kwota nieczytelna"):
        dane(_przypadek(zle), Rozliczenie)
