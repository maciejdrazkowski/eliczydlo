"""Tabele zestawień: zapisy roku, sumy sprzed roku, liczniki, liczba wpisów i dekrety roku.

Reguł i odmów tu nie ma. Każde zapytanie wykonuje się raz na wywołanie, więc liczba zapytań nie rośnie z liczbą dekretów.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi.dane_dekret import KursDekretu, PozycjaDekretu, RodzajDowodu, Strona, ZrodloDekretu, ZrodloKursu
from eliczydlo.moduly.ksiegi.dane_zestawienie import DekretOkresu
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu
from eliczydlo.silnik.kwoty import z_groszy

# Dowód z nagłówka, a gdy go nagłówek nie ma (przeniesienie), z uzupełnienia. Data dowodu bez wpisu to data operacji.
_DOWOD = (
    "COALESCE(d.rodzaj_dowodu, u.rodzaj_dowodu), COALESCE(d.numer_dowodu, u.numer_dowodu), "
    "CASE WHEN COALESCE(d.rodzaj_dowodu, u.rodzaj_dowodu) IS NULL THEN NULL "
    "ELSE COALESCE(d.data_dowodu, u.data_dowodu, d.data_operacji) END"
)

# Zapisy zatwierdzonych dekretów roku z nagłówkiem, storno i korygowanym dekretem. Kolejność to kolejność dziennika.
_ZAPISY_ROKU = (
    "SELECT z.id, d.id, d.numer, d.data_operacji, d.data_ujecia, d.data_zaksiegowania, d.zrodlo, d.rodzaj_zapisu, "
    "o.numer, o.data_ujecia, s.numer, s.data_ujecia, "
    f"{_DOWOD}, d.opis, d.osoba_odpowiedzialna, z.lp, z.strona, z.kwota_gr, z.konto_id, kt.numer "
    "FROM zapis AS z "
    "JOIN dekret AS d ON d.id = z.dekret_id "
    "JOIN konto AS kt ON kt.id = z.konto_id "
    "LEFT JOIN dekret_uzupelnienie_dowodu AS u ON u.dekret_id = d.id "
    "LEFT JOIN dekret AS o ON o.id = d.koryguje_id "
    "LEFT JOIN dekret AS s ON s.koryguje_id = d.id AND s.rodzaj_zapisu = 'storno' "
    "WHERE d.okres_obrotowy_id = ? AND d.zatwierdzono IS NOT NULL "
    "ORDER BY d.data_ujecia, d.numer, z.lp"
)

_SUMY_PRZED_ROKIEM = (
    "SELECT z.konto_id, z.strona, SUM(z.kwota_gr) FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
    "WHERE d.zatwierdzono IS NOT NULL AND d.data_ujecia < ? GROUP BY z.konto_id, z.strona"
)

_LICZNIKI_ROKU = (
    "SELECT COUNT(CASE WHEN zatwierdzono IS NOT NULL THEN 1 END), COALESCE(MAX(numer), 0), "
    "COUNT(CASE WHEN zatwierdzono IS NULL THEN 1 END) FROM dekret WHERE okres_obrotowy_id = ?"
)

# Wpisy liczy się bez storn, bez dekretów wystornowanych oraz bez bilansu otwarcia i przeniesienia wyniku.
# Robocze wchodzą, bo liczba wpisów obejmuje też je.
_LICZBA_WPISOW = (
    "SELECT COUNT(*) FROM dekret AS d WHERE d.data_ujecia >= ? AND d.data_ujecia <= ? "
    "AND d.rodzaj_zapisu <> 'storno' AND d.zrodlo NOT IN ('BILANS_OTWARCIA', 'PRZENIESIENIE_WYNIKU') "
    "AND NOT EXISTS (SELECT 1 FROM dekret AS s WHERE s.koryguje_id = d.id AND s.rodzaj_zapisu = 'storno')"
)

_NAGLOWKI_OKRESU = (
    "SELECT d.id, d.numer, d.data_operacji, d.data_ujecia, d.data_zaksiegowania, "
    f"{_DOWOD}, d.opis, d.osoba_odpowiedzialna, d.dokument_id, d.zrodlo, d.rodzaj_zapisu, d.koryguje_id, "
    "kw.waluta, kw.kurs, kw.dzien, kw.tabela, kw.zrodlo "
    "FROM dekret AS d "
    "LEFT JOIN dekret_uzupelnienie_dowodu AS u ON u.dekret_id = d.id "
    "LEFT JOIN dekret_kurs_waluty AS kw ON kw.dekret_id = d.id "
    "WHERE d.okres_obrotowy_id = ? AND d.zatwierdzono IS NOT NULL ORDER BY d.numer"
)

_POZYCJE_OKRESU = (
    "SELECT z.dekret_id, k.numer, z.strona, z.kwota_gr, z.waluta, z.kwota_wal, z.opis "
    "FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id JOIN konto AS k ON k.id = z.konto_id "
    "WHERE d.okres_obrotowy_id = ? AND d.zatwierdzono IS NOT NULL ORDER BY z.dekret_id, z.lp"
)

type _SurowyZapis = tuple[
    int, int, int, str, str, str, str, str, int | None, str | None, int | None, str | None,
    str | None, str | None, str | None, str, str | None, int, str, int, int, str,
]
type _SurowyNaglowek = tuple[
    int, int, str, str, str, str | None, str | None, str | None, str, str | None, int | None, str, str,
    int | None, str | None, str | None, str | None, str | None, str | None,
]
type _SurowaPozycja = tuple[int, str, str, int, str | None, str | None, str | None]


@dataclass(frozen=True, slots=True)
class ZapisRoku:
    zapis_id: int
    dekret_id: int
    numer: int
    data_operacji: date
    data_ujecia: date
    data_zaksiegowania: date
    zrodlo: ZrodloDekretu
    rodzaj_zapisu: RodzajZapisu
    # Dla storna i poprawki numer i dzień dekretu, który korygują.
    koryguje_numer: int | None
    koryguje_data: date | None
    # Dla dekretu z stornem numer i dzień tego storna.
    storno_numer: int | None
    storno_data: date | None
    rodzaj_dowodu: RodzajDowodu | None
    numer_dowodu: str | None
    data_dowodu: date | None
    opis: str
    osoba: str | None
    lp: int
    strona: Strona
    # Kwota w groszach ze znakiem: storno ma ujemną kwotę przy tej samej stronie.
    kwota_gr: int
    konto_id: int
    konto_numer: str


@dataclass(frozen=True, slots=True)
class LicznikiRoku:
    zatwierdzonych: int
    najwyzszy_numer: int
    roboczych: int


def zapisy_roku(conn: sqlite3.Connection, okres_id: int) -> tuple[ZapisRoku, ...]:
    wiersze: list[_SurowyZapis] = conn.execute(_ZAPISY_ROKU, (okres_id,)).fetchall()
    return tuple(_zapis(wiersz) for wiersz in wiersze)


def sumy_przed_rokiem(conn: sqlite3.Connection, od: date) -> tuple[tuple[int, Strona, int], ...]:
    # Sumy w groszach po koncie i stronie dla zatwierdzonych zapisów sprzed dnia `od`.
    wiersze: list[tuple[int, str, int]] = conn.execute(_SUMY_PRZED_ROKIEM, (od.isoformat(),)).fetchall()
    return tuple((konto_id, Strona[strona], suma) for konto_id, strona, suma in wiersze)


def liczniki_roku(conn: sqlite3.Connection, okres_id: int) -> LicznikiRoku:
    wiersz: tuple[int, int, int] = conn.execute(_LICZNIKI_ROKU, (okres_id,)).fetchone()
    zatwierdzonych, najwyzszy, roboczych = wiersz
    return LicznikiRoku(zatwierdzonych=zatwierdzonych, najwyzszy_numer=najwyzszy, roboczych=roboczych)


def liczba_wpisow(conn: sqlite3.Connection, od: date, do: date) -> int:
    wiersz: tuple[int] = conn.execute(_LICZBA_WPISOW, (od.isoformat(), do.isoformat())).fetchone()
    return int(wiersz[0])


def dekrety_okresu(conn: sqlite3.Connection, okres_id: int) -> tuple[DekretOkresu, ...]:
    # Dwa zapytania: pozycje roku, potem nagłówki. Pozycje łączy się z nagłówkiem w pamięci.
    pozycje: dict[int, list[PozycjaDekretu]] = {}
    surowe_pozycje: list[_SurowaPozycja] = conn.execute(_POZYCJE_OKRESU, (okres_id,)).fetchall()
    for dekret_id, konto, strona, kwota_gr, waluta, kwota_wal, opis in surowe_pozycje:
        pozycje.setdefault(dekret_id, []).append(
            PozycjaDekretu(
                konto=konto,
                strona=Strona[strona],
                kwota=z_groszy(kwota_gr),
                opis=opis,
                waluta=waluta,
                kwota_waluty=None if kwota_wal is None else Decimal(kwota_wal),
            )
        )
    naglowki: list[_SurowyNaglowek] = conn.execute(_NAGLOWKI_OKRESU, (okres_id,)).fetchall()
    return tuple(_dekret(wiersz, tuple(pozycje.get(wiersz[0], []))) for wiersz in naglowki)


def _zapis(w: _SurowyZapis) -> ZapisRoku:
    (
        zapis_id, dekret_id, numer, operacji, ujecia, zaksiegowano, zrodlo, rodzaj_zapisu,
        koryguje_numer, koryguje_data, storno_numer, storno_data,
        rodzaj_dowodu, numer_dowodu, data_dowodu, opis, osoba, lp, strona, kwota_gr, konto_id, konto_numer,
    ) = w
    return ZapisRoku(
        zapis_id=zapis_id,
        dekret_id=dekret_id,
        numer=numer,
        data_operacji=date.fromisoformat(operacji),
        data_ujecia=date.fromisoformat(ujecia),
        data_zaksiegowania=date.fromisoformat(zaksiegowano),
        zrodlo=ZrodloDekretu[zrodlo],
        rodzaj_zapisu=RodzajZapisu(rodzaj_zapisu),
        koryguje_numer=koryguje_numer,
        koryguje_data=_data(koryguje_data),
        storno_numer=storno_numer,
        storno_data=_data(storno_data),
        rodzaj_dowodu=None if rodzaj_dowodu is None else RodzajDowodu[rodzaj_dowodu],
        numer_dowodu=numer_dowodu,
        data_dowodu=_data(data_dowodu),
        opis=opis,
        osoba=osoba,
        lp=lp,
        strona=Strona[strona],
        kwota_gr=kwota_gr,
        konto_id=konto_id,
        konto_numer=konto_numer,
    )


def _dekret(w: _SurowyNaglowek, pozycje: tuple[PozycjaDekretu, ...]) -> DekretOkresu:
    (
        id_, numer, operacji, ujecia, zaksiegowano, rodzaj_dowodu, numer_dowodu, data_dowodu, opis, osoba,
        dokument_id, zrodlo, rodzaj_zapisu, koryguje_id, waluta, kurs, dzien, tabela, zrodlo_kursu,
    ) = w
    kurs_dekretu: KursDekretu | None = None
    if waluta is not None and kurs is not None and dzien is not None and zrodlo_kursu is not None:
        kurs_dekretu = KursDekretu(
            waluta=waluta,
            kurs=Decimal(kurs),
            dzien=date.fromisoformat(dzien),
            tabela=tabela,
            zrodlo=ZrodloKursu[zrodlo_kursu],
        )
    return DekretOkresu(
        id=id_,
        numer=numer,
        zrodlo=ZrodloDekretu[zrodlo],
        rodzaj_zapisu=RodzajZapisu(rodzaj_zapisu),
        koryguje_id=koryguje_id,
        data_operacji=date.fromisoformat(operacji),
        data_ujecia=date.fromisoformat(ujecia),
        data_zaksiegowania=date.fromisoformat(zaksiegowano),
        rodzaj_dowodu=None if rodzaj_dowodu is None else RodzajDowodu[rodzaj_dowodu],
        numer_dowodu=numer_dowodu,
        data_dowodu=_data(data_dowodu),
        opis=opis,
        osoba_odpowiedzialna=osoba,
        dokument_id=dokument_id,
        kurs=kurs_dekretu,
        pozycje=pozycje,
    )


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)
