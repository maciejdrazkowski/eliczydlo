"""Sprzedaż w walucie obcej i nabywca zagraniczny: model, kursy, formularz i XSD.

Liczby policzone ręcznie, nie odczytane z kodu: WDT 1000 EUR przy kursie VAT
4,2500 daje 4250,00 zł, a przy kursie KPiR 4,2600 daje 4260,00 zł.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from lxml import etree

from eliczydlo.bledy import BladFormularzaFakturyError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, KursNbp, Podmiot, PozycjaFaktury, dzien_kursu_vat
from eliczydlo.klienci.formularze_faktury import (
    PolaFaktury,
    WierszPozycji,
    pozycje_z_wierszy,
    przygotuj_dane_faktury,
)
from tests.conftest import XSD_DIR

_XSD_SCIEZKA = XSD_DIR / "schemat_FA(3)_v1-0E.xsd"
_CZAS = datetime(2026, 8, 25, 12, 0, 0)

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA_UE = Podmiot(
    nip="123456789",
    nazwa="Muster GmbH",
    adres_l1="Hauptstr. 1",
    adres_l2="10115 Berlin",
    kod_kraju="DE",
    rodzaj_id="vat_ue",
)
_NABYWCA_SPOZA_UE = Podmiot(
    nip="987654321",
    nazwa="Sample Inc",
    adres_l1="5th Avenue 1",
    adres_l2="New York",
    kod_kraju="US",
    rodzaj_id="nr_id",
)
_KURS_VAT = KursNbp(
    waluta="EUR", kurs=Decimal("4.2500"), tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 20)
)
_KURS_PIT = KursNbp(
    waluta="EUR", kurs=Decimal("4.2600"), tabela="172/A/NBP/2026", data_publikacji=date(2026, 8, 20)
)


def _poz(stawka: str, cena: str, ilosc: str = "1") -> PozycjaFaktury:
    return PozycjaFaktury(
        nazwa=f"Pozycja {stawka}",
        ilosc=Decimal(ilosc),
        jm="szt",
        cena_netto=Decimal(cena),
        stawka_vat=stawka,
    )


def _faktura(
    *,
    pozycje: tuple[PozycjaFaktury, ...],
    nabywca: Podmiot = _NABYWCA_UE,
    waluta: str = "EUR",
    kurs: KursNbp | None = _KURS_VAT,
    kurs_pit: KursNbp | None = _KURS_PIT,
    data: date = date(2026, 8, 25),
    data_sprzedazy: date | None = None,
) -> DaneFaktury:
    return DaneFaktury(
        numer="FV/2026/1",
        data_wystawienia=data,
        data_sprzedazy=data if data_sprzedazy is None else data_sprzedazy,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=nabywca,
        tryb_vat="vat",
        pozycje=pozycje,
        waluta=waluta,
        kurs=kurs,
        kurs_pit=kurs_pit,
    )


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD_SCIEZKA)


def test_kurs_nbp_odrzuca_pln_i_zly_numer_tabeli():
    with pytest.raises(ValueError, match="waluty obcej"):
        KursNbp(waluta="PLN", kurs=Decimal("1"), tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 20))
    with pytest.raises(ValueError, match="173/A/NBP/2026"):
        KursNbp(waluta="EUR", kurs=Decimal("4.25"), tabela="171-A-NBP-2026", data_publikacji=date(2026, 8, 20))


def test_kurs_nbp_zerowy_to_odmowa():
    # Kurs 0 nie jest kursem: przy `<= 0` zmienionym na `< 0` przechodziłby cicho.
    with pytest.raises(ValueError, match="skończoną liczbą dodatnią"):
        KursNbp(waluta="EUR", kurs=Decimal("0"), tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 20))


def test_wdt_przelicza_podstawe_po_kursie_vat_i_kpir():
    dane = _faktura(pozycje=(_poz("0 WDT", "1000.00"),))

    assert dane.netto == Decimal("1000.00")
    assert dane.netto_pln == Decimal("4250.00")
    assert dane.netto_pln_kpir == Decimal("4260.00")


def test_faktura_w_walucie_przyjmuje_tylko_stawki_zagraniczne():
    with pytest.raises(ValueError, match="tylko stawki"):
        _faktura(pozycje=(_poz("23", "100.00"),))


def test_faktura_w_walucie_bez_obu_kursow_to_odmowa():
    with pytest.raises(ValueError, match="dwóch kursów"):
        _faktura(pozycje=(_poz("0 WDT", "100.00"),), kurs_pit=None)


def test_kurs_vat_opublikowany_w_dniu_obowiazku_to_odmowa():
    z_dnia_obowiazku = KursNbp(
        waluta="EUR", kurs=Decimal("4.2500"), tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 25)
    )
    with pytest.raises(ValueError, match="art. 31a"):
        _faktura(pozycje=(_poz("0 WDT", "100.00"),), kurs=z_dnia_obowiazku)


def test_wdt_wymaga_nabywcy_z_vat_ue():
    with pytest.raises(ValueError, match="numerem VAT UE"):
        _faktura(pozycje=(_poz("0 WDT", "100.00"),), nabywca=_NABYWCA_SPOZA_UE)


def test_eksport_wymaga_nabywcy_spoza_ue():
    with pytest.raises(ValueError, match="spoza UE"):
        _faktura(pozycje=(_poz("0 EX", "100.00"),), nabywca=_NABYWCA_UE)


def test_podmiot_zagraniczny_bez_identyfikatora_to_odmowa():
    with pytest.raises(ValueError, match="nie ma NIP"):
        Podmiot(nip="123", nazwa="x", adres_l1="a", adres_l2="b", kod_kraju="DE", rodzaj_id="nip")
    with pytest.raises(ValueError, match="kraju z UE"):
        Podmiot(nip="123", nazwa="x", adres_l1="a", adres_l2="b", kod_kraju="US", rodzaj_id="vat_ue")


@pytest.mark.parametrize(
    "pozycje, nabywca",
    [
        ((_poz("0 WDT", "1000.00"),), _NABYWCA_UE),
        ((_poz("0 EX", "1000.00"),), _NABYWCA_SPOZA_UE),
        ((_poz("np I", "1000.00"),), _NABYWCA_UE),
        ((_poz("np II", "1000.00"),), _NABYWCA_SPOZA_UE),
        ((_poz("0 WDT", "600.00"), _poz("np I", "400.00")), _NABYWCA_UE),
    ],
)
def test_faktura_w_walucie_waliduje_sie_wobec_xsd(walidator, pozycje, nabywca):
    xml = buduj_fa3(_faktura(pozycje=pozycje, nabywca=nabywca), data_wytworzenia=_CZAS)

    wynik = walidator.waliduj(xml)
    assert wynik.bledy == []
    assert wynik.ok is True


def test_wdt_niesie_kod_waluty_kurs_i_numer_vat_ue():
    xml = buduj_fa3(_faktura(pozycje=(_poz("0 WDT", "1000.00"),)), data_wytworzenia=_CZAS)
    root = etree.fromstring(xml)

    def tekst(nazwa: str) -> str:
        wezly = root.xpath(f"//*[local-name()='{nazwa}']")
        assert len(wezly) == 1, nazwa
        return wezly[0].text

    assert tekst("KodWaluty") == "EUR"
    assert tekst("KursWaluty") == "4.2500"
    assert tekst("KodUE") == "DE"
    assert tekst("NrVatUE") == "123456789"
    assert Decimal(tekst("P_13_6_2")) == Decimal("1000")


def _pola(**nadpisania: Any) -> PolaFaktury:
    domyslne: dict[str, Any] = dict(
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca_nip="1122003017",
        sprzedawca_nazwa="kowalski.example Jan Kowalski",
        sprzedawca_adres_l1="ul. Testowa 1",
        sprzedawca_adres_l2="00-001 Warszawa",
        nabywca_nip="123456789",
        nabywca_nazwa="Muster GmbH",
        nabywca_adres_l1="Hauptstr. 1",
        nabywca_adres_l2="10115 Berlin",
        tryb_vat="vat",
        waluta="EUR",
        nabywca_kod_kraju="DE",
        nabywca_rodzaj_id="vat_ue",
        kurs_vat="4.2500",
        tabela_vat="171/A/NBP/2026",
        data_publikacji_vat="2026-08-20",
        kurs_pit="4.2600",
        tabela_pit="172/A/NBP/2026",
        data_publikacji_pit="2026-08-20",
    )
    domyslne.update(nadpisania)
    return PolaFaktury(**domyslne)


def _pozycje_wdt() -> tuple[PozycjaFaktury, ...]:
    return pozycje_z_wierszy(
        (WierszPozycji(nazwa="Towar", ilosc="1", jm="szt", cena_netto="1000", stawka_vat="0 WDT"),)
    )


def test_formularz_przelicza_kursy_z_napisow():
    dane = przygotuj_dane_faktury(_pola(), _pozycje_wdt())("FV/2026/1")

    assert dane.kurs is not None and dane.kurs.kurs == Decimal("4.2500")
    assert dane.kurs_pit is not None and dane.kurs_pit.tabela == "172/A/NBP/2026"
    assert dane.netto_pln_kpir == Decimal("4260.00")


def test_formularz_kurs_bez_tabeli_to_odmowa():
    with pytest.raises(BladFormularzaFakturyError, match="trzech pól"):
        przygotuj_dane_faktury(_pola(tabela_vat=None), _pozycje_wdt())


def test_formularz_nieznany_rodzaj_identyfikatora_to_odmowa():
    with pytest.raises(BladFormularzaFakturyError, match="rodzaj identyfikatora"):
        przygotuj_dane_faktury(_pola(nabywca_rodzaj_id="PESEL"), _pozycje_wdt())


def test_kurs_nbp_nieskonczony_albo_nan_to_odmowa_z_komunikatem():
    # NaN i nieskończoność nie mogą wyjść jako InvalidOperation z porównania.
    for zly in (Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(ValueError, match="skończoną"):
            KursNbp(waluta="EUR", kurs=zly, tabela="172/A/NBP/2026", data_publikacji=date(2026, 8, 20))


def test_numer_vat_ue_z_prefiksem_kraju_to_odmowa():
    # Prefiks kraju jest w KodUE, w NrVatUE go nie ma (XSD: wzorzec NrVatUE).
    with pytest.raises(ValueError, match="bez prefiksu"):
        Podmiot(nip="DE123456789", nazwa="x", adres_l1="a", adres_l2="b", kod_kraju="DE", rodzaj_id="vat_ue")
    with pytest.raises(ValueError, match="1-12"):
        Podmiot(nip="12 34", nazwa="x", adres_l1="a", adres_l2="b", kod_kraju="DE", rodzaj_id="vat_ue")


def test_kurs_vat_z_dnia_sprzedazy_przy_pozniejszej_fakturze_to_odmowa():
    # Sprzedaż 20.08, faktura 25.08: dzień kursu VAT to 20.08 (wcześniejsza data),
    # więc tabela opublikowana 20.08 jest odrzucona, a tabela z 19.08 przechodzi.
    assert dzien_kursu_vat(date(2026, 8, 20), date(2026, 8, 25)) == date(2026, 8, 20)
    z_dnia_sprzedazy = KursNbp(
        waluta="EUR", kurs=Decimal("4.2500"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 20)
    )
    # KPiR dostaje kurs z 19.08 (przychód 20.08), żeby odmowa dotyczyła wyłącznie VAT.
    kpir_z_19_08 = KursNbp(
        waluta="EUR", kurs=Decimal("4.2600"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 19)
    )
    with pytest.raises(ValueError, match="art. 31a"):
        _faktura(
            pozycje=(_poz("0 WDT", "100.00"),), kurs=z_dnia_sprzedazy, kurs_pit=kpir_z_19_08,
            data=date(2026, 8, 25), data_sprzedazy=date(2026, 8, 20),
        )
    z_wczoraj = KursNbp(
        waluta="EUR", kurs=Decimal("4.2500"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 19)
    )
    dane = _faktura(
        pozycje=(_poz("0 WDT", "100.00"),), kurs=z_wczoraj, kurs_pit=kpir_z_19_08,
        data=date(2026, 8, 25), data_sprzedazy=date(2026, 8, 20),
    )
    assert dane.netto_pln == Decimal("425.00")
