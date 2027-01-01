"""Migracja 0227: podstawa z etatu z pozycji listy płac do kartoteki podstaw.

Baza dochodzi do stanu sprzed 0227 (wszystkie migracje poza nią, kolumna
`podstawa_etatu` w pozycji jeszcze istnieje). Pozycje powstają usługą, a wartość
w kolumnie dopisuje się tak, jak zapisywała ją stara droga. Po migracji wartości są
w kartotece, kolumny nie ma, a miesiąc z różnymi kwotami nie dostaje okna.

Dane fikcyjne: PESEL-e mają poprawną sumę kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

NOWA = "0227_podstawa_etatu_z_pozycji"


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


def _baza_przed_0227(tmp_path: Path):
    katalog = tmp_path / "przed0227"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != NOWA:
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0227.db")
    db.migruj(conn, katalog=katalog)
    oznacz_podmiot(conn)
    return conn


def _umowa(cfg, conn, kontekst, nr: int) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg, conn, kontekst=kontekst,
        imie="Anna", nazwisko="Testowa", pesel=_pesel(nr),
        rodzaj="umowa_zlecenia", obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        wynagradzany=True, kod_tytulu="041100", kup="procent20", zarzad_inny_platnik=None,
        pit2=False, ppk="nie_uczestniczy", dobrowolne_chorobowe=False, wymiar_etatu=None,
        naleznosc_umowy_tekst="3000,00",
    )


def _lista(cfg, conn, kontekst, *, miesiac: str, data_wyplaty: str, numer: str) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst,
        miesiac_tekst=miesiac, data_wyplaty_tekst=data_wyplaty, numer_tekst=numer,
    )


def _pozycja_z_legacy_podstawa(cfg, conn, kontekst, *, umowa_id: int, lista_id: int, kwota: str) -> None:
    """Pozycja tak jak dziś (usługa) i wartość w kolumnie, jaką zapisywała stara droga."""
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="3000", godziny_tekst="90",
    ).id
    conn.execute(
        "UPDATE pozycja_listy_plac SET podstawa_etatu = ? WHERE id = ?", (kwota, pozycja_id)
    )


def _osoba(conn, umowa_id: int) -> int:
    return place_kartoteka.pobierz_umowe(conn, umowa_id).ubezpieczony_id


def test_migracja_przenosi_podstawy_pozycji_do_kartoteki_i_usuwa_kolumne(tmp_path, kontekst):
    """Osoba A: pozycja za 12.2026 z 4950,00 zł, osoba B: pozycja za 11.2026 z 4806,00 zł.
    Po migracji każda ma okno jednego miesiąca, a kolumny w pozycji nie ma."""
    cfg = _cfg(tmp_path)
    conn = _baza_przed_0227(tmp_path)
    uslugi_place.zapisz_stope_wypadkowa(
        cfg, conn, kontekst=kontekst, obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        stopa_tekst="1,67", podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    umowa_a = _umowa(cfg, conn, kontekst, 1)
    umowa_b = _umowa(cfg, conn, kontekst, 2)
    lista_a = _lista(cfg, conn, kontekst, miesiac="2026-12", data_wyplaty="2027-01-10", numer="12/2026")
    lista_b = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10", numer="11/2026")
    _pozycja_z_legacy_podstawa(cfg, conn, kontekst, umowa_id=umowa_a, lista_id=lista_a, kwota="4950.00")
    _pozycja_z_legacy_podstawa(cfg, conn, kontekst, umowa_id=umowa_b, lista_id=lista_b, kwota="4806.00")

    db.migruj(conn)

    kolumny = [r[1] for r in conn.execute("PRAGMA table_info(pozycja_listy_plac)")]
    assert "podstawa_etatu" not in kolumny
    okna = [tuple(w) for w in conn.execute(
        "SELECT ubezpieczony_id, miesiac_od, miesiac_do, kwota FROM podstawa_etatu ORDER BY ubezpieczony_id"
    )]
    assert okna == [
        (_osoba(conn, umowa_a), "2026-12", "2026-12", "4950.00"),
        (_osoba(conn, umowa_b), "2026-11", "2026-11", "4806.00"),
    ]


def test_migracja_nie_rusza_okna_ktore_miesiac_juz_pokrywa(tmp_path, kontekst):
    """Osoba C ma w kartotece 4806,00 zł od 07.2026 bez końca. Pozycja za 11.2026 z 4950,00 zł
    nie zmienia tej podstawy: kartoteka jest źródłem, a pozycja była zapisana przed nią."""
    cfg = _cfg(tmp_path)
    conn = _baza_przed_0227(tmp_path)
    uslugi_place.zapisz_stope_wypadkowa(
        cfg, conn, kontekst=kontekst, obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        stopa_tekst="1,67", podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    umowa_c = _umowa(cfg, conn, kontekst, 3)
    osoba_c = _osoba(conn, umowa_c)
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=osoba_c, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4806.00"),
    )
    lista_c = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10", numer="11/2026")
    _pozycja_z_legacy_podstawa(cfg, conn, kontekst, umowa_id=umowa_c, lista_id=lista_c, kwota="4950.00")

    db.migruj(conn)

    okna = [tuple(w) for w in conn.execute(
        "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu WHERE ubezpieczony_id = ?", (osoba_c,)
    )]
    assert okna == [("2026-07", None, "4806.00")]


def test_migracja_miesiac_z_roznymi_kwotami_nie_dostaje_okna(tmp_path, kontekst):
    """Osoba D: dwie listy za 10.2026 z 4806,00 zł i 4900,00 zł. Program nie wybiera jednej
    kwoty, więc miesiąc nie dostaje okna i nic nie zgaduje. Osoba E: dwie listy za 09.2026
    z tą samą kwotą 4806,00 zł daje jedno okno."""
    cfg = _cfg(tmp_path)
    conn = _baza_przed_0227(tmp_path)
    uslugi_place.zapisz_stope_wypadkowa(
        cfg, conn, kontekst=kontekst, obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        stopa_tekst="1,67", podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    umowa_d = _umowa(cfg, conn, kontekst, 4)
    umowa_e = _umowa(cfg, conn, kontekst, 5)
    lista_d1 = _lista(cfg, conn, kontekst, miesiac="2026-10", data_wyplaty="2026-11-10", numer="10/2026-a")
    lista_d2 = _lista(cfg, conn, kontekst, miesiac="2026-10", data_wyplaty="2026-11-10", numer="10/2026-b")
    _pozycja_z_legacy_podstawa(cfg, conn, kontekst, umowa_id=umowa_d, lista_id=lista_d1, kwota="4806.00")
    _pozycja_z_legacy_podstawa(cfg, conn, kontekst, umowa_id=umowa_d, lista_id=lista_d2, kwota="4900.00")
    lista_e1 = _lista(cfg, conn, kontekst, miesiac="2026-09", data_wyplaty="2026-10-10", numer="09/2026-a")
    lista_e2 = _lista(cfg, conn, kontekst, miesiac="2026-09", data_wyplaty="2026-10-10", numer="09/2026-b")
    _pozycja_z_legacy_podstawa(cfg, conn, kontekst, umowa_id=umowa_e, lista_id=lista_e1, kwota="4806.00")
    _pozycja_z_legacy_podstawa(cfg, conn, kontekst, umowa_id=umowa_e, lista_id=lista_e2, kwota="4806.00")

    db.migruj(conn)

    osoba_d = _osoba(conn, umowa_d)
    osoba_e = _osoba(conn, umowa_e)
    assert podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=osoba_d, miesiac="2026-10"
    ) is None
    assert [tuple(w) for w in conn.execute(
        "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu WHERE ubezpieczony_id = ?", (osoba_e,)
    )] == [("2026-09", "2026-09", "4806.00")]
