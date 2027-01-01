"""Migracja 0439: należność od uczestnika PPK w pozycji listy płac.

Baza dochodzi do stanu ze scal-08 (wszystkie migracje przed 0439, a 0339 bez kolumny),
a pozycja listy już istnieje. Po migracji pozycja ma należność '0', czyli pozycję bez
należności, tak jak każda pozycja sprzed migracji. CHECK odrzuca znak minus.

Dane fikcyjne: PESEL ma poprawną sumę kontrolną, nazwisko jest wymyślone.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place.lista import KWOTY_MIESIECZNE, KWOTY_POZYCJI, PODSTAWA_REZYDENT
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

NOWA = "0439_naleznosc_od_uczestnika_ppk"


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


def _pesel(nr: int) -> str:
    """PESEL z poprawną cyfrą kontrolną: urodzony 1985-01-01, numer seryjny `nr`."""
    cyfry = [int(c) for c in f"850101{nr:04d}"]
    wagi = [1, 3, 7, 9, 1, 3, 7, 9, 1, 3]
    kontrolna = (10 - sum(c * w for c, w in zip(cyfry, wagi)) % 10) % 10
    return "".join(map(str, cyfry)) + str(kontrolna)


def _baza_przed_0439(tmp_path: Path) -> sqlite3.Connection:
    """Baza z migracjami sprzed 0439: kolumny `naleznosc_od_uczestnika` jeszcze nie ma."""
    katalog = tmp_path / "przed0439"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < NOWA:
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0439.db")
    db.migruj(conn, katalog=katalog)
    oznacz_podmiot(conn)
    return conn


def _pozycja_przed_0439(conn: sqlite3.Connection, tmp_path: Path, nr_osoby: int) -> int:
    """Pozycja za 12.2026 z brutto 3000,00 zł. Kolumny takie jak w `place.lista.wstaw_pozycje`
    przed 0439, czyli bez należności; pozostałe kwoty zero."""
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg, conn, kontekst=kontekst,
        imie="Anna", nazwisko="Testowa", pesel=_pesel(nr_osoby),
        rodzaj="umowa_zlecenia", obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        wynagradzany=True, kod_tytulu="041100", kup="procent20", zarzad_inny_platnik=None,
        pit2=False, ppk="nie_uczestniczy", dobrowolne_chorobowe=False, wymiar_etatu=None,
    )
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst,
        miesiac_tekst="2026-12", data_wyplaty_tekst="2027-01-10", numer_tekst="",
    )
    kwoty = {nazwa: "0" for nazwa in (*KWOTY_POZYCJI, *KWOTY_MIESIECZNE)}
    kwoty["brutto"] = "3000"
    dane = {
        "lista_plac_id": lista_id,
        "umowa_placowa_id": umowa_id,
        **kwoty,
        "podstawa_zaliczki": PODSTAWA_REZYDENT,
        "stan_zatwierdzonych": "",
        "rodzaj_152_154": None,
        "data_rachunku": None,
        "godziny": None,
        "dni_przepracowane": None,
    }
    kursor = conn.execute(
        f"INSERT INTO pozycja_listy_plac ({', '.join(dane)}) "
        f"VALUES ({', '.join('?' for _ in dane)})",
        tuple(dane.values()),
    )
    conn.commit()
    return db.wymagany_lastrowid(kursor)


def test_migracja_daje_istniejacej_pozycji_naleznosc_zero(tmp_path):
    """Pozycja sprzed 0439 po migracji ma należność '0' (typ TEXT), a brutto zostaje 3000."""
    conn = _baza_przed_0439(tmp_path)
    pozycja_id = _pozycja_przed_0439(conn, tmp_path, nr_osoby=1)
    kolumny = {wiersz[1] for wiersz in conn.execute("PRAGMA table_info(pozycja_listy_plac)")}
    assert "naleznosc_od_uczestnika" not in kolumny

    db.migruj(conn)

    assert conn.execute(
        "SELECT naleznosc_od_uczestnika, typeof(naleznosc_od_uczestnika), brutto "
        "FROM pozycja_listy_plac WHERE id = ?",
        (pozycja_id,),
    ).fetchone() == ("0", "text", "3000")


def test_naleznosc_po_migracji_przyjmuje_kwote_i_odrzuca_znak_minus(tmp_path):
    """CHECK z 0439 przepuszcza kwotę dodatnią z groszami i odrzuca wartość z minusem."""
    conn = _baza_przed_0439(tmp_path)
    pozycja_id = _pozycja_przed_0439(conn, tmp_path, nr_osoby=2)
    db.migruj(conn)

    conn.execute(
        "UPDATE pozycja_listy_plac SET naleznosc_od_uczestnika = '125.50' WHERE id = ?",
        (pozycja_id,),
    )
    assert conn.execute(
        "SELECT naleznosc_od_uczestnika FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone() == ("125.50",)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE pozycja_listy_plac SET naleznosc_od_uczestnika = '-5' WHERE id = ?",
            (pozycja_id,),
        )
