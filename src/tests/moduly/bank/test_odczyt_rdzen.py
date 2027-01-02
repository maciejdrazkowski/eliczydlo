"""Odczyty dla rdzenia: rachunki kontrahenta i pozycje wyciągu jako dokumenty przelewu.

Wartości z przykładów 17-01 do 17-07 i z rachunku 17-04 opisu N17-1-17. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.bank import baza_rachunek, baza_sprawdzenie, usluga_odczyt, usluga_rachunek
from eliczydlo.moduly.bank.dane_rachunek import DodajRachunek, RodzajRachunku, ZrodloRachunku
from eliczydlo.moduly.rdzen.dane_dokumenty import CelDokumentu, SzukajWpisu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.faktury import fabryka_faktur as fab

# Fikcyjne numery z poprawną sumą MOD 97, bo program sprawdza sumę przy każdym zapisie.
_FIRMA = "96123456780000000000000001"
_KONTRAHENT = "62876543210000000000000002"
_KONTRAHENT_DRUGI = "07111122223333000000000004"
_NIP = "1122004005"


@pytest.fixture
def k(tmp_path: Path) -> Kontekst:
    return kontekst_testowy(baza_testowa(tmp_path / "odczyt.sqlite"))


def _rachunek_firmy(k: Kontekst, numer: str, waluta: str = "PLN") -> None:
    usluga_rachunek.dodaj_rachunek(
        k,
        DodajRachunek(nazwa="Konto", iban=numer, bank=None, waluta=waluta, domyslny=False, rodzaj=RodzajRachunku.ROZLICZENIOWY),
    )


def _rachunek_kontrahenta(k: Kontekst, numer: str) -> int:
    with transakcja(k.conn):
        return usluga_rachunek.dopisz_rachunek_kontrahenta_w_transakcji(
            k, _NIP, "Dostawca", numer, None, ZrodloRachunku.WYKAZ, date(2027, 1, 2)
        )


def _sprawdzenie_rachunku(k: Kontekst, numer: str, na_dzien: str, wynik: int) -> None:
    baza_sprawdzenie.wstaw(
        k.conn,
        rodzaj="rachunek",
        nip=_NIP,
        rachunek_podany=numer,
        rachunek=numer,
        na_dzien=na_dzien,
        wynik=wynik,
        id_zapytania=None,
        chwila=None,
        blad=None,
        faktura_zakupu_id=None,
        utworzono="2027-01-02T10:00:00",
    )


def _wyciag(k: Kontekst, rachunek: str) -> int:
    kursor = k.conn.execute(
        "INSERT INTO wyciag (rachunek, format, nazwa_pliku, skrot, utworzono) VALUES (?, 'mt940', 'wyciag.sta', ?, 'T')",
        (rachunek, f"wyciag-{rachunek}"),
    )
    return int(kursor.lastrowid or 0)


def _pozycja(
    k: Kontekst,
    wyciag_id: int,
    rachunek: str,
    kolejnosc: int,
    kwota: str,
    *,
    opis: str = "Przelew",
    referencja: str | None = None,
    waluta: str | None = None,
) -> int:
    kursor = k.conn.execute(
        "INSERT INTO wyciag_pozycja (wyciag_id, kolejnosc, rachunek, waluta, data_waluty, kwota_wal, opis, referencja, skrot, utworzono) "
        "VALUES (?, ?, ?, ?, '2027-01-03', ?, ?, ?, ?, 'T')",
        (wyciag_id, kolejnosc, rachunek, waluta, kwota, opis, referencja, f"{wyciag_id}-{kolejnosc}"),
    )
    return int(kursor.lastrowid or 0)


def _zaplata_z_wyciagu(conn: sqlite3.Connection, pozycja_id: int, faktura_id: int, kwota_gr: int) -> int:
    kursor = conn.execute(
        "INSERT INTO zaplata (data, kwota_gr, waluta, kwota_wal, sposob, rodzaj_zapisu, koryguje_id, powod_korekty, utworzono, "
        "faktura_zakupu_id, wyciag_pozycja_id, wyciag_kwota_wal) "
        "VALUES ('2027-01-03', ?, 'PLN', NULL, 'wyciag', 'pierwotny', NULL, NULL, 'T', ?, ?, '1230.00')",
        (kwota_gr, faktura_id, pozycja_id),
    )
    return int(kursor.lastrowid or 0)


def _storno_zaplaty(conn: sqlite3.Connection, pierwotna_id: int, pozycja_id: int, faktura_id: int, kwota_gr: int) -> None:
    conn.execute(
        "INSERT INTO zaplata (data, kwota_gr, waluta, kwota_wal, sposob, rodzaj_zapisu, koryguje_id, powod_korekty, utworzono, "
        "faktura_zakupu_id, wyciag_pozycja_id, wyciag_kwota_wal) "
        "VALUES ('2027-01-04', ?, 'PLN', NULL, 'wyciag', 'storno', ?, 'Cofnięcie przypisania', 'T', ?, ?, '1230.00')",
        (-kwota_gr, pierwotna_id, faktura_id, pozycja_id),
    )


def _decyzja(conn: sqlite3.Connection, pozycja_id: int, rodzaj: str, decyzja: str = "przyjeta") -> int:
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja_decyzja (pozycja_id, rodzaj, decyzja, utworzono) VALUES (?, ?, ?, 'T')",
        (pozycja_id, rodzaj, decyzja),
    )
    return int(kursor.lastrowid or 0)


def _cofnij_decyzje(conn: sqlite3.Connection, pozycja_id: int, rodzaj: str, decyzja_id: int) -> None:
    conn.execute(
        "INSERT INTO wyciag_pozycja_decyzja (pozycja_id, rodzaj, decyzja, utworzono, cofa_id, powod_cofniecia) "
        "VALUES (?, ?, 'przyjeta', 'T', ?, 'Pomyłka')",
        (pozycja_id, rodzaj, decyzja_id),
    )


def _szukaj(k: Kontekst, tekst: str) -> tuple[int, ...]:
    wynik = usluga_odczyt.wpisy_do_dokumentu(k, SzukajWpisu(cel=CelDokumentu.WYCIAG, tekst=tekst, kwota=None, dzien=None))
    return tuple(t.wiersz_id for t in wynik)


# 17-01: kontrahent z dwoma rachunkami, jeden wycofany, zostaje jeden wiersz.
def test_kontrahent_z_dwoma_rachunkami_jeden_wycofany_daje_jeden_wiersz(k: Kontekst) -> None:
    _rachunek_kontrahenta(k, _KONTRAHENT)
    wycofany = _rachunek_kontrahenta(k, _KONTRAHENT_DRUGI)
    baza_rachunek.wycofaj(k.conn, wycofany, "2027-01-03", "Zamknięte konto")

    wynik = usluga_odczyt.rachunki_kontrahenta(k, _NIP)

    assert [r.numer for r in wynik] == [_KONTRAHENT]


# 17-02: rachunek bez sprawdzenia ma w_wykazie i sprawdzono puste.
def test_rachunek_bez_sprawdzenia_ma_puste_pola_wykazu(k: Kontekst) -> None:
    _rachunek_kontrahenta(k, _KONTRAHENT)

    [rachunek] = usluga_odczyt.rachunki_kontrahenta(k, _NIP)

    assert (rachunek.w_wykazie, rachunek.sprawdzono) == (None, None)


# 17-03: dwa sprawdzenia, 3.11 nie i 10.11 tak. Liczy się najnowszy z wynikiem.
def test_dwa_sprawdzenia_bierze_najnowsze_z_wynikiem(k: Kontekst) -> None:
    _rachunek_kontrahenta(k, _KONTRAHENT)
    _sprawdzenie_rachunku(k, _KONTRAHENT, "2026-11-03", 0)
    _sprawdzenie_rachunku(k, _KONTRAHENT, "2026-11-10", 1)

    [rachunek] = usluga_odczyt.rachunki_kontrahenta(k, _NIP)

    assert rachunek.w_wykazie is True
    assert rachunek.sprawdzono == date(2026, 11, 10)


# 17-04: szukanie po kwocie 1230,00. Pozycje -1230.00 i -1200.00 PLN. Najpierw -1230.00, kwota 1230.00.
def test_szukanie_po_kwocie_stawia_najblizsza_pierwsza(k: Kontekst) -> None:
    _rachunek_firmy(k, _FIRMA)
    wyciag = _wyciag(k, _FIRMA)
    dalsza = _pozycja(k, wyciag, _FIRMA, 1, "-1200.00")
    bliska = _pozycja(k, wyciag, _FIRMA, 2, "-1230.00")

    wynik = usluga_odczyt.wpisy_do_dokumentu(
        k, SzukajWpisu(cel=CelDokumentu.WYCIAG, tekst=None, kwota=Decimal("1230.00"), dzien=None)
    )

    assert [t.wiersz_id for t in wynik] == [bliska, dalsza]
    assert wynik[0].kwota == Decimal("1230.00")
    assert wynik[1].kwota == Decimal("1200.00")


# 17-05: pozycja na rachunku w EUR nie ma kwoty w złotych.
def test_pozycja_na_rachunku_eur_nie_ma_kwoty(k: Kontekst) -> None:
    _rachunek_firmy(k, _FIRMA, waluta="EUR")
    wyciag = _wyciag(k, _FIRMA)
    pozycja = _pozycja(k, wyciag, _FIRMA, 1, "-50.00")

    wpis = usluga_odczyt.wpis_dokumentu(k, CelDokumentu.WYCIAG, pozycja)

    assert wpis is not None
    assert wpis.kwota is None


# 17-06: pozycja z czynną zapłatą jest zaksięgowana. Po cofnięciu przypisania już nie.
def test_zaksiegowany_prawda_z_zaplata_a_po_storno_falsz(k: Kontekst) -> None:
    _rachunek_firmy(k, _FIRMA)
    wyciag = _wyciag(k, _FIRMA)
    pozycja = _pozycja(k, wyciag, _FIRMA, 1, "-1230.00")
    faktura = fab.zakup(k.conn, numer="ZAK/1", data_wystawienia=date(2026, 12, 20))
    zaplata = _zaplata_z_wyciagu(k.conn, pozycja, faktura, 123000)

    przypisana = usluga_odczyt.wpis_dokumentu(k, CelDokumentu.WYCIAG, pozycja)
    _storno_zaplaty(k.conn, zaplata, pozycja, faktura, 123000)
    cofnieta = usluga_odczyt.wpis_dokumentu(k, CelDokumentu.WYCIAG, pozycja)

    assert przypisana is not None and przypisana.zaksiegowany is True
    assert cofnieta is not None and cofnieta.zaksiegowany is False


@pytest.mark.parametrize("rodzaj", ["wplata", "prowizja"])
def test_przyjeta_decyzja_zaksiegowuje_a_jej_cofniecie_zdejmuje(k: Kontekst, rodzaj: str) -> None:
    _rachunek_firmy(k, _FIRMA)
    wyciag = _wyciag(k, _FIRMA)
    pozycja = _pozycja(k, wyciag, _FIRMA, 1, "800.00")
    decyzja = _decyzja(k.conn, pozycja, rodzaj)

    przyjeta = usluga_odczyt.wpis_dokumentu(k, CelDokumentu.WYCIAG, pozycja)
    _cofnij_decyzje(k.conn, pozycja, rodzaj, decyzja)
    cofnieta = usluga_odczyt.wpis_dokumentu(k, CelDokumentu.WYCIAG, pozycja)

    assert przyjeta is not None and przyjeta.zaksiegowany is True
    assert cofnieta is not None and cofnieta.zaksiegowany is False


def test_decyzja_bez_faktury_nie_zaksiegowuje(k: Kontekst) -> None:
    _rachunek_firmy(k, _FIRMA)
    wyciag = _wyciag(k, _FIRMA)
    pozycja = _pozycja(k, wyciag, _FIRMA, 1, "800.00")
    _decyzja(k.conn, pozycja, "bez_faktury")

    wpis = usluga_odczyt.wpis_dokumentu(k, CelDokumentu.WYCIAG, pozycja)

    assert wpis is not None
    assert wpis.zaksiegowany is False


# 17-07: wpis dla nieistniejącej pozycji to None.
def test_wpis_dla_nieistniejacej_pozycji_to_none(k: Kontekst) -> None:
    assert usluga_odczyt.wpis_dokumentu(k, CelDokumentu.WYCIAG, 999) is None


def test_inny_cel_niz_wyciag_to_blad_programu(k: Kontekst) -> None:
    with pytest.raises(ValueError):
        usluga_odczyt.wpis_dokumentu(k, CelDokumentu.WPLATA, 1)
    with pytest.raises(ValueError):
        usluga_odczyt.wpisy_do_dokumentu(k, SzukajWpisu(cel=CelDokumentu.WPLATA, tekst=None, kwota=None, dzien=None))


def test_numer_rowny_wyprzedza_numer_zawierajacy_tekst(k: Kontekst) -> None:
    _rachunek_firmy(k, _FIRMA)
    wyciag = _wyciag(k, _FIRMA)
    zawiera = _pozycja(k, wyciag, _FIRMA, 1, "-10.00", referencja="FV/12")
    rowny = _pozycja(k, wyciag, _FIRMA, 2, "-10.00", referencja="FV/1")
    _pozycja(k, wyciag, _FIRMA, 3, "-10.00", referencja="inna")

    wynik = _szukaj(k, tekst="FV/1")

    assert wynik[:2] == (rowny, zawiera)
    assert len(wynik) == 3
