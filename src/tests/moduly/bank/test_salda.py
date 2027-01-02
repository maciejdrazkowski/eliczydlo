"""Salda rachunków na dzień: przykłady 5-13 i 5-14 z opisu N17-1-5."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.bank import usluga_rachunek, usluga_salda, usluga_wyciag
from eliczydlo.moduly.bank.dane_rachunek import DodajRachunek, RodzajRachunku
from eliczydlo.moduly.bank.dane_wyciag import SaldoBanku, WgrajWyciag
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.pliki import Plik
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Fikcyjny numer z poprawną sumą MOD 97, bo program sprawdza ją przy dodawaniu rachunku.
_A = "96123456780000000000000001"
_B = "62876543210000000000000002"

_CSV = (
    "Data operacji;Data księgowania;Opis operacji;Kwota;Saldo po operacji;"
    "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny\n"
    "2026-11-12;2026-11-12;Oplata;-300,00;;;;REF6"
).encode("utf-8")


@pytest.fixture
def k(tmp_path: Path) -> Kontekst:
    kontekst = kontekst_testowy(baza_testowa(tmp_path / "salda.sqlite"))
    return replace(kontekst, katalog_plikow=tmp_path / "pliki")


def _rachunek(k: Kontekst, numer: str) -> int:
    return usluga_rachunek.dodaj_rachunek(
        k,
        DodajRachunek(nazwa="Konto", iban=numer, bank=None, waluta="PLN", domyslny=False, rodzaj=RodzajRachunku.ROZLICZENIOWY),
    ).id


def _mt940_zamkniecie(saldo: str, dzien: str) -> bytes:
    linie = [
        ":20:WYC1",
        f":25:{_A}",
        ":28C:1/1",
        f":60F:C261101PLN{saldo}",
        f":62F:C{dzien}PLN{saldo}",
        "-",
    ]
    return "\n".join(linie).encode("ascii")


def _saldo_rachunku(k: Kontekst, rachunek_id: int, dzien: date) -> SaldoBanku:
    wiersze = [w for w in usluga_salda.salda(k, dzien) if w.rachunek_id == rachunek_id]
    assert len(wiersze) == 1
    return wiersze[0]


def test_5_13_saldo_z_zamkniecia_i_operacje_po_nim(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    usluga_wyciag.wgraj_wyciag(
        k,
        WgrajWyciag(
            plik=Plik(nazwa="wyciag.sta", typ_mime="text/plain", tresc=_mt940_zamkniecie("10000,00", "261110")),
            profil=None,
            rachunek_id=rachunek,
            powod_rozjazdu=None,
        ),
    )
    usluga_wyciag.wgraj_wyciag(
        k,
        WgrajWyciag(
            plik=Plik(nazwa="wyciag.csv", typ_mime="text/csv", tresc=_CSV),
            profil=None,
            rachunek_id=rachunek,
            powod_rozjazdu=None,
        ),
    )
    wiersz = _saldo_rachunku(k, rachunek, date(2026, 11, 30))
    assert wiersz.saldo == Decimal("10000.00")
    assert wiersz.operacje_po_saldzie == Decimal("-300.00")
    assert wiersz.stan_na == date(2026, 11, 12)


def test_5_14_rachunek_bez_wyciagu_nie_ma_salda(k: Kontekst) -> None:
    rachunek = _rachunek(k, _B)
    wiersz = _saldo_rachunku(k, rachunek, date(2026, 11, 30))
    assert wiersz.saldo is None
    assert wiersz.stan_na is None
    assert wiersz.operacje_po_saldzie == Decimal("0")
