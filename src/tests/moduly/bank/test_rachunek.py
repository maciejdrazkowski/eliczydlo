"""Usługa rachunków: dodanie, domyślny, wycofanie, zmiana waluty, lista z uwagą, odczyt dla innych modułów i ZUS."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.bank import baza_rachunek as baza
from eliczydlo.moduly.bank import usluga_odczyt, usluga_rachunek
from eliczydlo.moduly.bank.dane_rachunek import (
    DodajRachunek,
    PokazRachunki,
    PrzywrocRachunek,
    RodzajRachunku,
    UstawDomyslny,
    UstawRachunekZus,
    WycofajRachunek,
    ZmienRachunek,
    ZrodloRachunku,
)
from eliczydlo.moduly.bank.operacje import OPERACJE
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import BladTransakcji, transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Fikcyjne numery z poprawną sumą MOD 97, bo program sprawdza sumę przy każdym zapisie.
_A = "96123456780000000000000001"
_B = "62876543210000000000000002"
_C = "07111122223333000000000004"
# Zegar testowy to 31.12.2026 22:30 UTC, w Warszawie to już 31.12.2026, więc dzień wycofania jest ten sam.
_DZIEN_ZEGARA = date(2026, 12, 31)


@pytest.fixture
def k(tmp_path: Path) -> Kontekst:
    return kontekst_testowy(baza_testowa(tmp_path / "rachunki.sqlite"))


def _dodaj(
    k: Kontekst,
    numer: str = _A,
    *,
    waluta: str = "PLN",
    domyslny: bool = False,
    rodzaj: RodzajRachunku = RodzajRachunku.ROZLICZENIOWY,
) -> int:
    wynik = usluga_rachunek.dodaj_rachunek(
        k, DodajRachunek(nazwa="Konto bieżące", iban=numer, bank=None, waluta=waluta, domyslny=domyslny, rodzaj=rodzaj)
    )
    return wynik.id


def _dopisz_kontrahenta(k: Kontekst, numer: str, waluta: str | None = None) -> int:
    with transakcja(k.conn):
        return usluga_rachunek.dopisz_rachunek_kontrahenta_w_transakcji(
            k, "1122004005", "Dostawca", numer, waluta, ZrodloRachunku.WYKAZ, date(2027, 1, 2)
        )


def _wyciag(conn: sqlite3.Connection, numer: str, waluta: str | None) -> None:
    conn.execute(
        "INSERT INTO wyciag (rachunek, format, nazwa_pliku, skrot, utworzono) VALUES (?, 'mt940', 'wyciag.sta', ?, 'x')",
        (numer, f"wyciag-{numer}-{waluta}"),
    )
    conn.execute(
        "INSERT INTO wyciag_pozycja (wyciag_id, rachunek, waluta, data_waluty, kwota_wal, opis, skrot, utworzono) "
        "VALUES ((SELECT MAX(id) FROM wyciag), ?, ?, '2027-01-02', '10.00', 'Przelew testowy', ?, 'x')",
        (numer, waluta, f"poz-{numer}-{waluta}"),
    )


def _odmowa(funkcja: Callable[..., object], *argumenty: object) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        funkcja(*argumenty)
    return blad.value


def test_dodanie_zapisuje_rachunek_i_wpis_dziennika(k: Kontekst) -> None:
    id_ = _dodaj(k)
    wiersz = baza.wiersz_po_id(k.conn, id_)
    assert wiersz is not None
    assert (wiersz[5], wiersz[7], wiersz[9]) == (_A, "PLN", "recznie")
    assert len(dziennik.wpisy_wiersza(k.conn, "rachunek_bankowy", id_)) == 1


def test_numer_z_wyciagu_daje_zrodlo_wyciag(k: Kontekst) -> None:
    _wyciag(k.conn, _A, "PLN")
    id_ = _dodaj(k)
    wiersz = baza.wiersz_po_id(k.conn, id_)
    assert wiersz is not None and wiersz[9] == "wyciag"


def test_zly_numer_odmawia_i_wskazuje_pole(k: Kontekst) -> None:
    blad = _odmowa(usluga_rachunek.dodaj_rachunek, k, DodajRachunek("Konto", "PL1", None, "PLN", False, RodzajRachunku.INNY))
    assert (blad.kod, blad.pole) == ("bank.zly_numer", "iban")


def test_drugi_raz_ten_sam_numer_odmawia(k: Kontekst) -> None:
    _dodaj(k)
    blad = _odmowa(usluga_rachunek.dodaj_rachunek, k, DodajRachunek("Konto", _A, None, "PLN", False, RodzajRachunku.INNY))
    assert blad.kod == "bank.rachunek_jest"


def test_rachunek_vat_tylko_w_zlotych(k: Kontekst) -> None:
    blad = _odmowa(
        usluga_rachunek.dodaj_rachunek, k, DodajRachunek("VAT", _A, None, "EUR", False, RodzajRachunku.VAT)
    )
    assert (blad.kod, blad.pole) == ("bank.vat_tylko_pln", "waluta")
    assert _dodaj(k, _A, rodzaj=RodzajRachunku.VAT) > 0


def test_waluta_to_trzy_wielkie_litery(k: Kontekst) -> None:
    blad = _odmowa(usluga_rachunek.dodaj_rachunek, k, DodajRachunek("Konto", _A, None, "pln", False, RodzajRachunku.INNY))
    assert blad.kod == "bank.zla_waluta"


def test_nowy_domyslny_zdejmuje_poprzedni(k: Kontekst) -> None:
    pierwszy = _dodaj(k, _A, domyslny=True)
    drugi = _dodaj(k, _B, domyslny=True)
    wiersz_pierwszego = baza.wiersz_po_id(k.conn, pierwszy)
    wiersz_drugiego = baza.wiersz_po_id(k.conn, drugi)
    assert wiersz_pierwszego is not None and wiersz_pierwszego[11] == 0
    assert wiersz_drugiego is not None and wiersz_drugiego[11] == 1


def test_domyslny_tylko_czynny_rachunek_firmy(k: Kontekst) -> None:
    kontrahent = _dopisz_kontrahenta(k, _C)
    blad = _odmowa(usluga_rachunek.ustaw_domyslny, k, UstawDomyslny(kontrahent))
    assert blad.kod == "bank.domyslny_tylko_wlasny"


def test_domyslnego_nie_wycofa_sie(k: Kontekst) -> None:
    domyslny = _dodaj(k, _A, domyslny=True)
    blad = _odmowa(usluga_rachunek.wycofaj_rachunek, k, WycofajRachunek(domyslny, "Zamknięty"))
    assert blad.kod == "bank.rachunek_domyslny_wycofanie"


def test_wycofanie_wymaga_powodu(k: Kontekst) -> None:
    id_ = _dodaj(k)
    blad = _odmowa(usluga_rachunek.wycofaj_rachunek, k, WycofajRachunek(id_, "   "))
    assert (blad.kod, blad.pole) == ("bank.brak_powodu", "powod")


def test_wycofany_rachunek_przywraca_sie(k: Kontekst) -> None:
    id_ = _dodaj(k)
    usluga_rachunek.wycofaj_rachunek(k, WycofajRachunek(id_, "Bank zamknął konto"))
    wycofany = baza.wiersz_po_id(k.conn, id_)
    assert wycofany is not None and wycofany[14] == _DZIEN_ZEGARA.isoformat()
    usluga_rachunek.przywroc_rachunek(k, PrzywrocRachunek(id_))
    przywrocony = baza.wiersz_po_id(k.conn, id_)
    assert przywrocony is not None and przywrocony[14] is None


def test_nieistniejacy_rachunek_odmawia(k: Kontekst) -> None:
    blad = _odmowa(usluga_rachunek.wycofaj_rachunek, k, WycofajRachunek(999, "Brak"))
    assert blad.kod == "bank.brak_rachunku"


def test_zmiana_waluty_odmawia_gdy_jest_pozycja_w_innej_walucie(k: Kontekst) -> None:
    id_ = _dodaj(k, _A, waluta="PLN")
    _wyciag(k.conn, _A, "EUR")
    blad = _odmowa(usluga_rachunek.zmien_rachunek, k, ZmienRachunek(id_, "Konto", "USD"))
    assert (blad.kod, blad.pole) == ("bank.waluta_uzyta", "waluta")


def test_zmiana_nazwy_przechodzi_bez_przelewow(k: Kontekst) -> None:
    id_ = _dodaj(k)
    usluga_rachunek.zmien_rachunek(k, ZmienRachunek(id_, "Nowa nazwa", "EUR"))
    wiersz = baza.wiersz_po_id(k.conn, id_)
    assert wiersz is not None and (wiersz[3], wiersz[7]) == ("Nowa nazwa", "EUR")


def test_lista_pokazuje_uwage_o_numerze_z_wyciagu(k: Kontekst) -> None:
    _wyciag(k.conn, _C, None)
    lista = usluga_rachunek.rachunki_lista(k, PokazRachunki(None))
    assert lista.uwagi == (
        f"Na wyciągu jest rachunek {_C}, którego nie ma na liście. Dodaj go, jeżeli należy do firmy.",
    )
    _dodaj(k, _C)
    assert usluga_rachunek.rachunki_lista(k, PokazRachunki(None)).uwagi == ()


def test_odczyt_dla_innych_daje_wycofany_z_dniem_wycofania(k: Kontekst) -> None:
    id_ = _dodaj(k)
    usluga_rachunek.wycofaj_rachunek(k, WycofajRachunek(id_, "Zamknięty"))
    firmy = usluga_odczyt.rachunki(k)
    assert len(firmy) == 1
    assert (firmy[0].numer, firmy[0].do, firmy[0].rodzaj) == (_A, _DZIEN_ZEGARA, RodzajRachunku.ROZLICZENIOWY)


def test_odczyt_pomija_kontrahenta(k: Kontekst) -> None:
    _dopisz_kontrahenta(k, _C)
    assert usluga_odczyt.rachunki(k) == ()


def test_dopisz_kontrahenta_nie_dubluje_numeru(k: Kontekst) -> None:
    pierwszy = _dopisz_kontrahenta(k, "07 1111 2222 3333 0000 0000 0004")
    drugi = _dopisz_kontrahenta(k, f"PL{_C}")
    assert pierwszy == drugi


def test_dopisz_kontrahenta_wymaga_transakcji(k: Kontekst) -> None:
    with pytest.raises(BladTransakcji):
        usluga_rachunek.dopisz_rachunek_kontrahenta_w_transakcji(
            k, None, "Dostawca", _C, None, ZrodloRachunku.FAKTURA, date(2027, 1, 2)
        )


def test_rachunek_zus_zapisuje_ustawienie(k: Kontekst) -> None:
    usluga_rachunek.ustaw_rachunek_zus(k, UstawRachunekZus("9612 3456 7800 0000 0000 0000 01", date(2027, 1, 1)))
    assert usluga_zapisy.ustawienie_na(k, "bank.rachunek_skladkowy", date(2027, 2, 1)) == _A


def test_rachunek_zus_zly_numer_odmawia(k: Kontekst) -> None:
    blad = _odmowa(usluga_rachunek.ustaw_rachunek_zus, k, UstawRachunekZus("PL1", date(2027, 1, 1)))
    assert blad.kod == "bank.zly_numer"


def test_operacje_rachunkow_maja_klucze_i_potwierdzenie_dodania() -> None:
    klucze = {operacja.klucz for operacja in OPERACJE}
    assert klucze == {
        "bank.rachunki",
        "bank.rachunek_dodaj",
        "bank.rachunek_domyslny",
        "bank.rachunek_zmien",
        "bank.rachunek_wycofaj",
        "bank.rachunek_przywroc",
        "bank.rachunek_zus_ustaw",
    }
    dodaj = next(operacja for operacja in OPERACJE if operacja.klucz == "bank.rachunek_dodaj")
    assert dodaj.potwierdzenie is not None
