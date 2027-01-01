"""Limit zwolnienia z VAT (art. 113 ust. 1 i 5 ustawy o VAT) dla spółki.

Art. 113 ust. 1 zwalnia sprzedaż „dokonywaną przez podatnika posiadającego siedzibę
działalności gospodarczej na terytorium kraju” bez wyłączenia spółek (t.j. Dz.U. 2026
poz. 1263, cytat z tekstu aktu). Ust. 5: „zwolnienie traci moc począwszy od czynności,
którą przekroczono tę kwotę”. Spółka na zwolnieniu ma więc tę samą odmowę faktury zw co JDG.

Spółkę na zwolnieniu modeluje `status_vat = "niezarejestrowany"` w `config.toml`: tak
program zna podmiot bez VAT-R (`uslugi.zwolnienie_vat._status_na_dzien`).

Liczby liczone ręcznie: rejestr 239 000,00 zł netto (sprzedaż 5 sierpnia 2026), faktura
zw 2 000,00 zł netto, razem 241 000,00 zł ponad limit roku 240 000,00 zł (start 1 stycznia
2026, limit pełny, art. 113 ust. 9 nie pomniejsza go). Faktura 1 000,00 zł daje 240 000,00
zł, czyli dokładnie limit: art. 113 ust. 1 mówi „nie przekroczyła”, więc odmowy nie ma.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import FakturyError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import zwolnienie_vat
from tests.stare_fikstury import NIP_TESTOWY
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

FORMY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])

_SPRZEDAWCA = Podmiot(
    nip=NIP_TESTOWY,
    nazwa="Testowa firma",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Testowo",
)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path: Path, forma_prawna: str) -> core_config.Konfiguracja:
    return core_config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": forma_prawna},
            "dzialalnosc": {
                "data_rozpoczecia": date(2026, 1, 1),
                "status_vat": "niezarejestrowany",
            },
            "podatki": {"kod_urzedu_skarbowego": "2213"},
            "jpk": {"kwota_przychodu_2024": "1000"},
        },
    )


def _sprzedaz_rejestru(conn, *, netto: str, dzien: str) -> None:
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data=dzien, pozycje=(("23", netto, "0.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)


def _faktura_zw(numer: str, *, netto: str, dzien: date) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=dzien,
        data_sprzedazy=dzien,
        miejsce_wystawienia="Testowo",
        sprzedawca=_SPRZEDAWCA,
        nabywca=Podmiot(
            nip="1111111111",
            nazwa="Nabywca testowy",
            adres_l1="ul. Testowa 2",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa testowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal(netto),
                stawka_vat="zw",
            ),
        ),
    )


@FORMY
def test_faktura_zw_po_przekroczeniu_odmawiana_na_torze_zapisu(tmp_path, conn, forma_prawna):
    """Odmowa idzie owijaczem `z_ostrzezeniami_limitu`, którym wystawiają wszystkie kanały
    przed rezerwacją numeru. Spółka (`sp_zoo`) idzie tym samym owijaczem, zanim gałąź
    toru ksiąg zrobi cokolwiek (`klienci.polecenia.wystaw_fakture`)."""
    _sprzedaz_rejestru(conn, netto="239000.00", dzien="2026-08-05")
    cfg = _cfg(tmp_path, forma_prawna)
    zbuduj_z_limitem, _ostrzezenia = zwolnienie_vat.z_ostrzezeniami_limitu(
        cfg, conn, lambda numer: _faktura_zw(numer, netto="2000.00", dzien=date(2026, 8, 5))
    )

    with pytest.raises(FakturyError) as blad:
        zbuduj_z_limitem("FV/2026/2")

    assert blad.value.kod == "uslugi.zwolnienie_vat.limit_zwolnienia"
    assert "Ta sprzedaż przekroczyłaby limit zwolnienia z VAT" in str(blad.value)
    assert "241000,00 z 240000,00 zł" in str(blad.value)


def test_odmowa_zw_spolki_jest_ta_sama_co_jdg(tmp_path, conn):
    _sprzedaz_rejestru(conn, netto="239000.00", dzien="2026-08-05")
    dane = _faktura_zw("FV/2026/2", netto="2000.00", dzien=date(2026, 8, 5))

    odmowa_jdg = zwolnienie_vat.odmowa_zw_po_przekroczeniu(_cfg(tmp_path, "jdg"), conn, dane)
    odmowa_spolki = zwolnienie_vat.odmowa_zw_po_przekroczeniu(_cfg(tmp_path, "sp_zoo"), conn, dane)

    assert odmowa_jdg is not None
    assert odmowa_spolki == odmowa_jdg


@FORMY
def test_faktura_zw_w_granicy_limitu_przechodzi(tmp_path, conn, forma_prawna):
    """Razem 240 000,00 zł to dokładnie limit: art. 113 ust. 1 zwalnia sprzedaż, która
    NIE przekroczyła kwoty, więc odmowy nie ma ani w JDG, ani w spółce."""
    _sprzedaz_rejestru(conn, netto="239000.00", dzien="2026-08-05")
    dane = _faktura_zw("FV/2026/2", netto="1000.00", dzien=date(2026, 8, 5))

    assert zwolnienie_vat.odmowa_zw_po_przekroczeniu(_cfg(tmp_path, forma_prawna), conn, dane) is None
