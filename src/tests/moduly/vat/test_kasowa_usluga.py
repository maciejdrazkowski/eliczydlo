"""Usługi małego podatnika i metody kasowej: odmowy przed liczeniem i zapis sprzedaży brutto.

Zegar testowy to 31.12.2026, więc wpłaty i sprzedaż są z 2026 r. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.vat import usluga_kasowa
from eliczydlo.moduly.vat.dane import RodzajMalego, SprawdzKasowa, SprawdzMalego, Wplata, ZapiszSprzedazBrutto
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP_NABYWCY = "1234563218"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "firma.sqlite")
    try:
        yield replace(kontekst_testowy(conn), przepisy=wczytaj())
    finally:
        conn.close()


def _firma_czynna(k: Kontekst) -> Kontekst:
    # Atrapa firmy jest zwolniona, a usługi obowiązku wymagają firmy czynnej z 2026 r.
    cechy = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def test_maly_podatnik_bez_sprzedazy_za_poprzedni_rok_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_kasowa.maly_podatnik(k, SprawdzMalego(rok=2027, rodzaj=RodzajMalego.SPRZEDAZ))
    assert blad.value.kod == "vat.brak_sprzedazy_brutto"
    assert blad.value.pole == "rok"


def test_maly_podatnik_bez_kursu_w_programie_zglasza_rdzen(k: Kontekst) -> None:
    usluga_kasowa.zapisz_sprzedaz_brutto(
        k, ZapiszSprzedazBrutto(rok=2026, rodzaj=RodzajMalego.SPRZEDAZ, kwota=Decimal("8000000.00"))
    )
    with pytest.raises(Odmowa) as blad:
        usluga_kasowa.maly_podatnik(k, SprawdzMalego(rok=2027, rodzaj=RodzajMalego.SPRZEDAZ))
    assert blad.value.kod == "rdzen.brak_kursu"


def test_zapis_sprzedazy_brutto_zero_jest_poprawnym_wpisem(k: Kontekst) -> None:
    zapisane = usluga_kasowa.zapisz_sprzedaz_brutto(
        k, ZapiszSprzedazBrutto(rok=2026, rodzaj=RodzajMalego.SPRZEDAZ, kwota=Decimal("0.00"))
    )
    assert zapisane.id > 0
    kwota = usluga_zapisy.kwota_wpisana(k, usluga_kasowa.RODZAJ_PRZYCHODU, "SPRZEDAZ", Okres.rok(2026))
    assert kwota == Decimal("0.00")


def test_zapis_sprzedazy_brutto_drugi_taki_sam_wpis_to_odmowa(k: Kontekst) -> None:
    polecenie = ZapiszSprzedazBrutto(rok=2026, rodzaj=RodzajMalego.SPRZEDAZ, kwota=Decimal("0.00"))
    usluga_kasowa.zapisz_sprzedaz_brutto(k, polecenie)
    with pytest.raises(Odmowa) as blad:
        usluga_kasowa.zapisz_sprzedaz_brutto(k, polecenie)
    assert blad.value.kod == "baza.jest_czynny"


def test_kasowy_obowiazek_wplata_z_przyszlosci_to_odmowa(k: Kontekst) -> None:
    polecenie = SprawdzKasowa(
        wydanie=date(2026, 3, 1),
        nabywca_nip=NIP_NABYWCY,
        brutto=Decimal("1230.00"),
        wplaty=(Wplata("w1", date(2099, 1, 1), Decimal("615.00")),),
        dzien=date(2026, 8, 27),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_kasowa.kasowa_obowiazek(k, polecenie)
    assert blad.value.kod == "vat.wplata_z_przyszlosci"
    assert blad.value.pole == "wplaty.0.dzien"


def test_kasowy_obowiazek_status_nabywcy_nieznany_to_odmowa(k: Kontekst) -> None:
    # Nie ma wyniku sprawdzenia VAT nabywcy na dzień wydania, więc status jest nieznany, a nie nieczynny.
    polecenie = SprawdzKasowa(
        wydanie=date(2026, 3, 1),
        nabywca_nip=NIP_NABYWCY,
        brutto=Decimal("1230.00"),
        wplaty=(Wplata("w1", date(2026, 4, 10), Decimal("615.00")),),
        dzien=date(2026, 8, 27),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_kasowa.kasowa_obowiazek(_firma_czynna(k), polecenie)
    assert blad.value.kod == "vat.brak_statusu_nabywcy"


def test_kasowy_obowiazek_bez_nip_nabywcy_liczy_jak_nieczynnego(k: Kontekst) -> None:
    # Nabywca bez NIP nie jest czynnym podatnikiem, więc obowiązek idzie z wpłat i z 180 dni, bez sprawdzania statusu.
    polecenie = SprawdzKasowa(
        wydanie=date(2026, 3, 1),
        nabywca_nip=None,
        brutto=Decimal("1230.00"),
        wplaty=(Wplata("w1", date(2026, 4, 10), Decimal("615.00")),),
        dzien=date(2026, 8, 27),
    )
    wynik = usluga_kasowa.kasowa_obowiazek(_firma_czynna(k), polecenie)
    assert wynik.kwota("z_wplat").wartosc == Decimal("615.00")
    assert wynik.kwota("po_180_dniach").wartosc == Decimal("0")
    assert wynik.kwota("razem").wartosc == Decimal("615.00")
