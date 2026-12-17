"""Faktura VAT RR, logika bez bazy (art. 116 ustawy o VAT): zwrot, termin wystawienia
i decyzja o prawie do odliczenia. Oczekiwane wartości policzone ręcznie z przepisu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.rejestr_vat import vat_rr

RACHUNEK_ROLNIKA = "10203040506070809010111213"
INNY_RACHUNEK = "99203040506070809010111213"


def test_zwrot_7_procent_od_wartosci_netto():
    """10 000 zł netto × 0,07 = 700,00 zł; wartość z zwrotem 10 700,00 zł (art. 116 ust. 2 pkt 8–11)."""
    z = vat_rr.zwrot(Decimal("10000"), Decimal("0.07"))
    assert z.kwota == Decimal("700.00")
    assert z.brutto == Decimal("10700.00")


def test_zwrot_zaokragla_od_polowy_grosza_w_gore():
    """1,50 zł × 0,07 = 0,105 zł; połowa grosza idzie w górę do 0,11 zł (art. 116 ust. 2c)."""
    assert vat_rr.zwrot(Decimal("1.50"), Decimal("0.07")).kwota == Decimal("0.11")


def test_zwrot_ponizej_polowy_grosza_pomija_koncowke():
    """10,03 zł × 0,07 = 0,7021 zł; końcówka 0,21 grosza jest poniżej 0,5 grosza i znika (art. 116 ust. 2c)."""
    assert vat_rr.zwrot(Decimal("10.03"), Decimal("0.07")).kwota == Decimal("0.70")


def test_wystawienie_najpozniej_7_dnia_od_nabycia():
    """Nabycie 15.04.2027, art. 116 ust. 5b: najpóźniej 22.04.2027."""
    assert vat_rr.najpozniej_wystawiona(date(2027, 4, 15)) == date(2027, 4, 22)


def test_numer_w_osobnej_serii_rr():
    assert vat_rr.numer(2027, 1) == "RR/2027/0001"
    assert vat_rr.numer(2027, 12) == "RR/2027/0012"


@pytest.mark.parametrize("zly", ["1010304050607080901011121", "1020304050607080901011121X", ""])
def test_rachunek_zle_zapisany_to_odmowa(zly):
    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_rr.znormalizuj_rachunek(zly)
    assert blad.value.kod == "rr.rachunek_zle_dane"


def test_rachunek_z_spacjami_jest_normalizowany():
    assert vat_rr.znormalizuj_rachunek("10 2030 4050 6070 8090 1011 1213") == RACHUNEK_ROLNIKA


def test_przelew_na_rachunek_rolnika_daje_prawo():
    """Art. 116 ust. 6 pkt 2: zapłata z zwrotem na rachunek rolnika, nabycie związane z dostawą."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        forma="przelew",
        rachunek_zaplaty=RACHUNEK_ROLNIKA,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
    )
    assert d.ma_prawo
    assert "art. 116 ust. 6 pkt 2" in d.powod


def test_gotowka_odbiera_prawo_z_przepisem():
    """Art. 116 ust. 6 pkt 2: zapłata gotówką nie idzie na rachunek rolnika, więc zwrot nie wchodzi do odliczenia."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        forma="gotowka",
        rachunek_zaplaty=None,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
    )
    assert not d.ma_prawo
    assert "art. 116 ust. 6 pkt 2" in d.powod


def test_przelew_na_obcy_rachunek_odbiera_prawo():
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        forma="przelew",
        rachunek_zaplaty=INNY_RACHUNEK,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
    )
    assert not d.ma_prawo


def test_brak_rachunku_rolnika_odbiera_prawo():
    """Bez rachunku w rejestrze program nie wie, czy zapłata trafiła na rachunek rolnika: odmowa."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        forma="przelew",
        rachunek_zaplaty=RACHUNEK_ROLNIKA,
        rachunek_rolnika=None,
    )
    assert not d.ma_prawo


def test_nabycie_niezwiazane_z_dostawa_odbiera_prawo():
    """Art. 116 ust. 6 pkt 1: nabycie musi być związane z dostawą opodatkowaną."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=False,
        forma="przelew",
        rachunek_zaplaty=RACHUNEK_ROLNIKA,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
    )
    assert not d.ma_prawo
    assert "pkt 1" in d.powod
