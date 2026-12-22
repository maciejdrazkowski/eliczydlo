"""Faktura VAT RR, logika bez bazy (art. 116 ustawy o VAT): zwrot, termin wystawienia, tytuł przelewu
i decyzja o prawie do odliczenia. Oczekiwane wartości policzone ręcznie z przepisu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.rejestr_vat import vat_rr

RACHUNEK_ROLNIKA = "10203040506070809010111213"
INNY_RACHUNEK = "99203040506070809010111213"
DATA_WYSTAWIENIA = date(2026, 12, 20)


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
    assert vat_rr.najpozniej_wystawiona(date(2027, 4, 15), dostawa_ciagla=False) == date(2027, 4, 22)


def test_numer_w_osobnej_serii_rr():
    assert vat_rr.numer(2027, 1) == "RR/2027/0001"
    assert vat_rr.numer(2027, 12) == "RR/2027/0012"


def test_tytul_podpowiedz_niesie_numer_i_date_w_formacie_przelewu():
    """Podpowiedź na liście do zapłaty musi sama spełniać art. 116 ust. 6 pkt 3."""
    tytul = vat_rr.tytul_podpowiedz("RR/2026/0001", DATA_WYSTAWIENIA)
    assert tytul == "Zapłata faktury VAT RR/2026/0001 z 20.12.2026"
    assert vat_rr.tytul_wskazuje_numer_i_date(tytul, "RR/2026/0001", DATA_WYSTAWIENIA)


@pytest.mark.parametrize(
    "tytul",
    [
        "RR/2026/0001 z 20.12.2026",
        "Zapłata RR/2026/0001 z dnia 2026-12-20",
        "RR/2026/0001, faktura z 20.12.2026",
    ],
)
def test_tytul_z_numerem_i_data_wskazuje_fakture(tytul):
    assert vat_rr.tytul_wskazuje_numer_i_date(tytul, "RR/2026/0001", DATA_WYSTAWIENIA)


@pytest.mark.parametrize(
    "tytul",
    [
        "",
        "Zapłata za zboże",
        "RR/2026/0001",  # numer bez daty
        "20.12.2026",  # data bez numeru
        "RR/2026/00011 z 20.12.2026",  # numer jako fragment dłuższego
        "RR/2026/0001 z 21.12.2026",  # inna data
        "RR/2026/0001 z 120.12.2026",  # data jako fragment dłuższej liczby
        "RR/2026/0001 z 2.12.2026",  # dzień bez zera nie jest tą datą
    ],
)
def test_tytul_bez_numeru_lub_daty_nie_wskazuje_faktury(tytul):
    assert not vat_rr.tytul_wskazuje_numer_i_date(tytul, "RR/2026/0001", DATA_WYSTAWIENIA)


@pytest.mark.parametrize("zly", ["1010304050607080901011121", "1020304050607080901011121X", ""])
def test_rachunek_zle_zapisany_to_odmowa(zly):
    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_rr.znormalizuj_rachunek(zly)
    assert blad.value.kod == "rr.rachunek_zle_dane"


def test_rachunek_z_spacjami_jest_normalizowany():
    assert vat_rr.znormalizuj_rachunek("10 2030 4050 6070 8090 1011 1213") == RACHUNEK_ROLNIKA


def test_przelew_na_rachunek_rolnika_z_tytulem_daje_prawo():
    """Art. 116 ust. 6 pkt 2 i 3: zapłata z zwrotem na rachunek rolnika, tytuł z numerem i datą faktury,
    nabycie związane z dostawą."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        nabywca_vat_czynny=True,
        forma="przelew",
        rachunek_zaplaty=RACHUNEK_ROLNIKA,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
        tytul_wskazuje_fakture=True,
    )
    assert d.ma_prawo
    assert "art. 116 ust. 6 pkt 2" in d.powod
    assert "pkt 3" in d.powod


def test_przelew_bez_tytulu_z_numerem_i_data_odbiera_prawo_z_przepisem():
    """Art. 116 ust. 6 pkt 3: dokument zapłaty ma nieść numer i datę faktury. Brak tego to zapłata bez
    odliczenia, a nie odmowa, więc decyzja jest zwykłym wynikiem."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        nabywca_vat_czynny=True,
        forma="przelew",
        rachunek_zaplaty=RACHUNEK_ROLNIKA,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
        tytul_wskazuje_fakture=False,
        dokument_zaplaty_podany=False,
    )
    assert not d.ma_prawo
    assert "pkt 3" in d.powod


def test_gotowka_odbiera_prawo_z_przepisem():
    """Art. 116 ust. 6 pkt 2: zapłata gotówką nie idzie na rachunek rolnika, więc zwrot nie wchodzi do odliczenia."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        nabywca_vat_czynny=True,
        forma="gotowka",
        rachunek_zaplaty=None,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
        tytul_wskazuje_fakture=False,
    )
    assert not d.ma_prawo
    assert "art. 116 ust. 6 pkt 2" in d.powod


def test_przelew_na_obcy_rachunek_odbiera_prawo():
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        nabywca_vat_czynny=True,
        forma="przelew",
        rachunek_zaplaty=INNY_RACHUNEK,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
        tytul_wskazuje_fakture=True,
    )
    assert not d.ma_prawo


def test_brak_rachunku_rolnika_odbiera_prawo():
    """Bez rachunku w rejestrze program nie wie, czy zapłata trafiła na rachunek rolnika: odmowa."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        nabywca_vat_czynny=True,
        forma="przelew",
        rachunek_zaplaty=RACHUNEK_ROLNIKA,
        rachunek_rolnika=None,
        tytul_wskazuje_fakture=True,
    )
    assert not d.ma_prawo


def test_nabycie_niezwiazane_z_dostawa_odbiera_prawo():
    """Art. 116 ust. 6 pkt 1: nabycie musi być związane z dostawą opodatkowaną."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=False,
        nabywca_vat_czynny=True,
        forma="przelew",
        rachunek_zaplaty=RACHUNEK_ROLNIKA,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
        tytul_wskazuje_fakture=True,
    )
    assert not d.ma_prawo
    assert "pkt 1" in d.powod


def test_nabywca_nie_czynny_odbiera_prawo_z_przepisem():
    """Art. 88 ust. 4 ustawy o VAT: obniżenia i zwrotu nie stosuje się do podatnika, który nie jest VAT czynnym.
    Reszta warunków jest spełniona (przelew na rachunek rolnika z tytułem), więc tylko status odbiera prawo."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        nabywca_vat_czynny=False,
        forma="przelew",
        rachunek_zaplaty=RACHUNEK_ROLNIKA,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
        tytul_wskazuje_fakture=True,
    )
    assert not d.ma_prawo
    assert "art. 88 ust. 4" in d.powod


def test_dostawa_ciagla_ma_termin_7_dnia_miesiaca_nastepnego():
    """Art. 116 ust. 5c: dostawy z marca, faktura do 7. kwietnia, a nie do 8. marca jak przy ust. 5b.
    Z grudnia termin wypada w styczniu następnego roku."""
    assert vat_rr.najpozniej_wystawiona(date(2027, 3, 1), dostawa_ciagla=True) == date(2027, 4, 7)
    assert vat_rr.najpozniej_wystawiona(date(2027, 3, 1), dostawa_ciagla=False) == date(2027, 3, 8)
    assert vat_rr.najpozniej_wystawiona(date(2026, 12, 3), dostawa_ciagla=True) == date(2027, 1, 7)


def test_dokument_zaplaty_na_fakturze_daje_prawo_bez_tytulu():
    """Art. 116 ust. 6 pkt 3, drugi wariant: tytuł przelewu bez numeru i daty faktury, ale na fakturze są dane
    identyfikacyjne dokumentu zapłaty. Prawo wchodzi, a powód mówi, który wariant zadziałał."""
    d = vat_rr.decyzja_odliczenia(
        zwiazane_z_dostawa=True,
        nabywca_vat_czynny=True,
        forma="przelew",
        rachunek_zaplaty=RACHUNEK_ROLNIKA,
        rachunek_rolnika=RACHUNEK_ROLNIKA,
        tytul_wskazuje_fakture=False,
        dokument_zaplaty_podany=True,
    )
    assert d.ma_prawo
    assert "dane identyfikacyjne dokumentu zapłaty na fakturze" in d.powod
    assert "tytuł przelewu z numerem" not in d.powod
