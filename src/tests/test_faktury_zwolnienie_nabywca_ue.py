"""Zwolnienie z art. 113 ust. 1 ustawy o VAT dla nabywcy z numerem VAT UE: faktura z ostrzeżeniem.

Program nie odróżnia towaru od usługi. Dostawa towaru dla podatnika z UE przy zwolnieniu jest dostawą
krajową zwolnioną, gdy sprzedawca nie jest zarejestrowany jako VAT UE, więc zwolnienie jest poprawne.
Usługa dla takiego nabywcy ma miejsce świadczenia w jego państwie (art. 28b ust. 1), więc zwolnienie
jest błędne i właściwa jest stawka np. Testy sprawdzają, że faktura się wystawia z ostrzeżeniem,
a sprzedaż krajowa i opodatkowana dla tego samego nabywcy ostrzeżenia nie mają.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from tests.stare_fikstury import oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

_NIP_SPRZEDAWCY = "1122003017"
_NABYWCA_UE = Podmiot(
    nip="123456789",
    nazwa="Kontrahent Niemiecki",
    adres_l1="Hauptstr. 2",
    adres_l2="10115 Berlin",
    kod_kraju="DE",
    rodzaj_id="vat_ue",
)
_NABYWCA_KRAJOWY = Podmiot(
    nip="1111111111",
    nazwa="Gmina Testowa",
    adres_l1="ul. Urzędowa 2",
    adres_l2="00-002 Warszawa",
)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, _NIP_SPRZEDAWCY)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": _NIP_SPRZEDAWCY, "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _dane(nabywca: Podmiot, tryb_vat: str, stawka: str = "zw"):
    def zbuduj(numer: str) -> DaneFaktury:
        return DaneFaktury(
            jst=False, gv=False,
            numer=numer,
            data_wystawienia=date(2026, 8, 25),
            data_sprzedazy=date(2026, 8, 25),
            miejsce_wystawienia="Warszawa",
            sprzedawca=Podmiot(
                nip=_NIP_SPRZEDAWCY,
                nazwa="kowalski.example Jan Kowalski",
                adres_l1="ul. Testowa 1",
                adres_l2="00-001 Warszawa",
            ),
            nabywca=nabywca,
            tryb_vat=tryb_vat,
            pozycje=[
                PozycjaFaktury(
                    nazwa="Usługa testowa",
                    ilosc=Decimal("1"),
                    jm="usł.",
                    cena_netto=Decimal("100.00"),
                    stawka_vat=stawka,
                )
            ],
        )

    return zbuduj


def test_wystaw_zwolnienia_dla_nabywcy_z_ue_wystawia_fakture_z_ostrzezeniem(conn, cfg):
    wynik = faktury_wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=_dane(_NABYWCA_UE, "zwolniony_113"),
        rok=2026,
        nabywca_nip=_NABYWCA_UE.nip,
        tryb="offline",
        offline_przypadek="niedostepnosc",
    )

    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 1
    ostrzezenia = " ".join(wynik.ostrzezenia_vat_ue)
    assert "art. 28b ust. 1" in ostrzezenia
    assert "stawka „np”, a nie zwolnienie" in ostrzezenia
    assert "Przy dostawie towaru zwolnienie z art. 113 jest poprawne" in ostrzezenia


def test_ostrzezenie_tylko_dla_zwolnienia_dla_nabywcy_z_ue():
    assert len(_dane(_NABYWCA_UE, "zwolniony_113")("FV/2026/1").ostrzezenia_vat_ue) == 1
    assert _dane(_NABYWCA_KRAJOWY, "zwolniony_113")("FV/2026/1").ostrzezenia_vat_ue == ()
    assert _dane(_NABYWCA_UE, "vat", stawka="23")("FV/2026/1").ostrzezenia_vat_ue == ()
