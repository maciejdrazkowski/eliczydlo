"""Sprzedaż w walucie obcej i nabywca zagraniczny: model, kursy, formularz i XSD.

Liczby policzone ręcznie, nie odczytane z kodu: WDT 1000 EUR przy kursie VAT
4,2500 daje 4250,00 zł, a przy kursie KPiR 4,2600 daje 4260,00 zł.
"""

from __future__ import annotations

import base64
import re
import zlib
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from decimal import Decimal
from typing import Any

import pytest
from lxml import etree

from eliczydlo.bledy import BladFormularzaFakturyError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury import wizualizacja
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import (
    DaneFaktury,
    KursNbp,
    Podmiot,
    PozycjaFaktury,
    _czy_mpp_obowiazkowy,
    dzien_kursu_pit,
    dzien_kursu_vat,
)
from eliczydlo.faktury.wizualizacja import generuj_pdf
from eliczydlo.klienci.formularze_faktury import (
    PolaFaktury,
    WierszPozycji,
    pozycje_z_wierszy,
    przygotuj_dane_faktury,
)
from tests.stare_fikstury import XSD_DIR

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
# Wystawienie 25.08.2026 (wtorek): kurs z ostatniego dnia roboczego przed nim, czyli 24.08.
_KURS_VAT = KursNbp(
    waluta="EUR", kurs=Decimal("4.2500"), tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 24)
)
_KURS_PIT = KursNbp(
    waluta="EUR", kurs=Decimal("4.2600"), tabela="172/A/NBP/2026", data_publikacji=date(2026, 8, 24)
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
    nabywca_rozlicza: bool = False,
    potwierdzenie_wywozu: bool = False,
) -> DaneFaktury:
    # Przy np I wskazanie, kto rozlicza podatek, jest obowiązkowe; test podaje je jawnie.
    np_i = any(p.stawka_vat == "np I" for p in pozycje)
    return DaneFaktury(
        jst=False, gv=False,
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
        nabywca_rozlicza_podatek=nabywca_rozlicza if np_i else None,
        potwierdzenie_wywozu=potwierdzenie_wywozu,
    )


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD_SCIEZKA)


def test_identyfikator_na_pdf_nabywcy_z_ue_to_numer_vat_ue_z_prefiksem():
    assert wizualizacja._identyfikator(_NABYWCA_UE) == (
        "NR VAT UE",
        f"{_NABYWCA_UE.kod_kraju}{_NABYWCA_UE.nip}",
    )
    assert wizualizacja._identyfikator(_NABYWCA_SPOZA_UE) == ("NR ID", _NABYWCA_SPOZA_UE.nip)
    assert wizualizacja._identyfikator(_SPRZEDAWCA) == ("NIP", _SPRZEDAWCA.nip)


def test_naglowek_kwoty_w_walucie_ma_kod_a_dla_pln_zostaje_bez_zmian():
    assert wizualizacja._z_waluta("NETTO", "EUR") == "NETTO EUR"
    assert wizualizacja._z_waluta("NETTO", "PLN") == "NETTO"


def test_wdt_nie_ma_vat_w_zlotych_a_kwoty_zostaja_w_walucie():
    dane = _faktura(pozycje=(_poz("0 WDT", "1000.00"),))

    assert dane.netto == Decimal("1000.00")
    assert dane.brutto == Decimal("1000.00")
    assert dane.vat_pln == Decimal("0")


def test_pdf_faktury_wdt_w_eur_powstaje_z_numerem_vat_ue(tmp_path):
    sciezka = generuj_pdf(
        _faktura(pozycje=(_poz("0 WDT", "1000.00"),)),
        b"<Faktura>tresc</Faktura>",
        srodowisko="test",
        nr_ksef=None,
        sciezka_wyjsciowa=tmp_path / "FV_2026_1.pdf",
    )

    tresc = sciezka.read_bytes()
    assert tresc[:5] == b"%PDF-"
    assert tresc.rstrip().endswith(b"%%EOF")
    assert sciezka.stat().st_size > 1000
    # Nabywca z UE ma na PDF etykietę „NR VAT UE” i numer z prefiksem kraju (jak KodUE + NrVatUE).
    # Sam numer bez prefiksu albo etykieta „NIP” to błąd, który ten test ma złapać.
    assert b"NR VAT UE" in _tresc_pdf(sciezka)
    assert b"DE123456789" in _tresc_pdf(sciezka)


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


def test_dzien_kursu_vat_to_ostatni_dzien_roboczy_przed_obowiazkiem():
    # art. 31a ust. 1: 7.12.2026 to poniedziałek, dzień roboczy przed nim to piątek 4.12.
    assert dzien_kursu_vat(
        date(2026, 12, 7), date(2026, 12, 7), usluga_budowlana=False, nabywca_rodzaj_id="vat_ue"
    ) == date(2026, 12, 4)
    # Dostawa 1.12 (wtorek), faktura 10.12: obowiązek 1.12, kurs z poniedziałku 30.11.
    assert dzien_kursu_vat(
        date(2026, 12, 1), date(2026, 12, 10), usluga_budowlana=False, nabywca_rodzaj_id="vat_ue"
    ) == date(2026, 11, 30)
    # Usługa budowlana: obowiązek z wystawieniem faktury (art. 19a ust. 5 pkt 3 lit. a), 10.12 -> kurs 9.12.
    assert dzien_kursu_vat(
        date(2026, 12, 1), date(2026, 12, 10), usluga_budowlana=True, nabywca_rodzaj_id="vat_ue"
    ) == date(2026, 12, 9)
    # art. 31a ust. 2: faktura 3.12 wystawiona przed dostawą 10.12 -> kurs z dnia roboczego przed 3.12, czyli 2.12.
    assert dzien_kursu_vat(
        date(2026, 12, 10), date(2026, 12, 3), usluga_budowlana=False, nabywca_rodzaj_id="vat_ue"
    ) == date(2026, 12, 2)


def test_kurs_vat_konsumenta_budowlanej_idzie_sprzed_dnia_wykonania():
    # Remont dla osoby prywatnej (`brak_id`) wykonany 28.12.2026, faktura 5.01.2027. Konsument nie wchodzi w
    # regułę budowlaną (art. 19a ust. 5 pkt 3 lit. a w zw. z art. 106b ust. 1), więc obowiązek to 28.12 (poniedziałek).
    # Ręcznie: 24.12 i 25.12 to święta, 26.12 sobota, 27.12 niedziela, więc kurs z 23.12.2026 (środa).
    # Bez poprawki reguła budowlana dawała obowiązek 5.01.2027 i kurs z 4.01.2027.
    assert dzien_kursu_vat(
        date(2026, 12, 28), date(2027, 1, 5), usluga_budowlana=True, nabywca_rodzaj_id="brak_id"
    ) == date(2026, 12, 23)


def test_dzien_kursu_pomija_swieta_ustawowe():
    # 6.01.2027 (Trzech Króli) to święto: dzień roboczy przed 7.01.2027 (czwartek) to wtorek 5.01.
    assert dzien_kursu_vat(
        date(2027, 1, 7), date(2027, 1, 7), usluga_budowlana=False, nabywca_rodzaj_id="vat_ue"
    ) == date(2027, 1, 5)
    assert dzien_kursu_pit(date(2027, 1, 7), date(2027, 1, 7)) == date(2027, 1, 5)


def test_kurs_musi_pochodzic_z_ostatniego_dnia_roboczego_vat_i_kpir():
    z_piatku = KursNbp(
        waluta="EUR", kurs=Decimal("4.2500"), tabela="235/A/NBP/2026", data_publikacji=date(2026, 12, 4)
    )
    z_czwartku = KursNbp(
        waluta="EUR", kurs=Decimal("4.2500"), tabela="234/A/NBP/2026", data_publikacji=date(2026, 12, 3)
    )
    poz = (_poz("0 WDT", "100.00"),)
    dane = _faktura(
        pozycje=poz, kurs=z_piatku, kurs_pit=z_piatku,
        data=date(2026, 12, 7), data_sprzedazy=date(2026, 12, 7),
    )
    assert dane.netto_pln == Decimal("425.00")
    with pytest.raises(ValueError, match="art. 31a"):
        _faktura(
            pozycje=poz, kurs=z_czwartku, kurs_pit=z_piatku,
            data=date(2026, 12, 7), data_sprzedazy=date(2026, 12, 7),
        )
    with pytest.raises(ValueError, match="art. 11a"):
        _faktura(
            pozycje=poz, kurs=z_piatku, kurs_pit=z_czwartku,
            data=date(2026, 12, 7), data_sprzedazy=date(2026, 12, 7),
        )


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
        ((_poz("np II", "1000.00"),), _NABYWCA_UE),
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
        # Sprzedaż WDT: wskazanie pośrednika jest obowiązkowe; te testy dotyczą zwykłej WDT.
        vat_ue_posrednik="nie",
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
        data_publikacji_vat="2026-08-24",
        kurs_pit="4.2600",
        tabela_pit="172/A/NBP/2026",
        data_publikacji_pit="2026-08-24",
    )
    domyslne.update(nadpisania)
    return PolaFaktury(jst="nie", gv="nie", **domyslne)


def _pozycje_wdt() -> tuple[PozycjaFaktury, ...]:
    return pozycje_z_wierszy(
        (WierszPozycji(nazwa="Towar", ilosc="1", jm="szt", cena_netto="1000", stawka_vat="0 WDT"),)
    )


def test_formularz_przelicza_kursy_z_napisow():
    dane = przygotuj_dane_faktury(_pola(), _pozycje_wdt(), rok_rozpoczecia_dzialalnosci=lambda: 2026)("FV/2026/1")

    assert dane.kurs is not None and dane.kurs.kurs == Decimal("4.2500")
    assert dane.kurs_pit is not None and dane.kurs_pit.tabela == "172/A/NBP/2026"
    assert dane.netto_pln_kpir == Decimal("4260.00")


def test_formularz_kurs_bez_tabeli_to_odmowa():
    with pytest.raises(BladFormularzaFakturyError, match="trzech pól"):
        przygotuj_dane_faktury(_pola(tabela_vat=None), _pozycje_wdt(), rok_rozpoczecia_dzialalnosci=lambda: 2026)


def test_formularz_nieznany_rodzaj_identyfikatora_to_odmowa():
    with pytest.raises(BladFormularzaFakturyError, match="rodzaj identyfikatora"):
        przygotuj_dane_faktury(_pola(nabywca_rodzaj_id="PESEL"), _pozycje_wdt(), rok_rozpoczecia_dzialalnosci=lambda: 2026)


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
    # Czynność bez WDT (np. usługa zwykła): sprzedaż 20.08, faktura 25.08, obowiązek 20.08
    # (art. 19a ust. 1), kurs z dnia roboczego przed 20.08, czyli 19.08. Tabela z 20.08 odrzucona.
    assert dzien_kursu_vat(
        date(2026, 8, 20), date(2026, 8, 25), usluga_budowlana=False, nabywca_rodzaj_id="vat_ue"
    ) == date(2026, 8, 19)
    z_dnia_sprzedazy = KursNbp(
        waluta="EUR", kurs=Decimal("4.2500"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 20)
    )
    # KPiR dostaje kurs z 19.08 (przychód 20.08), żeby odmowa dotyczyła wyłącznie VAT.
    kpir_z_19_08 = KursNbp(
        waluta="EUR", kurs=Decimal("4.2600"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 19)
    )
    with pytest.raises(ValueError, match="art. 31a"):
        _faktura(
            pozycje=(_poz("np I", "100.00"),), kurs=z_dnia_sprzedazy, kurs_pit=kpir_z_19_08,
            data=date(2026, 8, 25), data_sprzedazy=date(2026, 8, 20),
        )
    z_wczoraj = KursNbp(
        waluta="EUR", kurs=Decimal("4.2500"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 19)
    )
    dane = _faktura(
        pozycje=(_poz("np I", "100.00"),), kurs=z_wczoraj, kurs_pit=kpir_z_19_08,
        data=date(2026, 8, 25), data_sprzedazy=date(2026, 8, 20),
    )
    assert dane.netto_pln == Decimal("425.00")


def test_wdt_z_fakturą_po_dostawie_liczy_kurs_z_wystawienia_art_20():
    # art. 20 ust. 1: WDT, dostawa 20.08 (czwartek), faktura 25.08 (wtorek). Obowiązek
    # powstaje z wystawieniem faktury, czyli 25.08. Kurs z dnia roboczego przed nim: 24.08.
    # Kurs z 19.08 (wczorajszy wg dostawy) jest odrzucony.
    assert dzien_kursu_vat(
        date(2026, 8, 20),
        date(2026, 8, 25),
        usluga_budowlana=False,
        nabywca_rodzaj_id="vat_ue",
        wdt=True,
    ) == date(2026, 8, 24)
    z_dnia_dostawy = KursNbp(
        waluta="EUR", kurs=Decimal("4.2500"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 19)
    )
    # KPiR (art. 14 ust. 1c PIT): przychód 20.08, więc kurs z 19.08 (osobny od VAT).
    kpir_z_19_08 = KursNbp(
        waluta="EUR", kurs=Decimal("4.2600"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 19)
    )
    with pytest.raises(ValueError, match="art. 31a"):
        _faktura(
            pozycje=(_poz("0 WDT", "100.00"),), kurs=z_dnia_dostawy, kurs_pit=kpir_z_19_08,
            data=date(2026, 8, 25), data_sprzedazy=date(2026, 8, 20),
        )
    z_dnia_wystawienia = KursNbp(
        waluta="EUR", kurs=Decimal("4.2500"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 24)
    )
    dane = _faktura(
        pozycje=(_poz("0 WDT", "100.00"),), kurs=z_dnia_wystawienia, kurs_pit=kpir_z_19_08,
        data=date(2026, 8, 25), data_sprzedazy=date(2026, 8, 20),
    )
    assert dane.netto_pln == Decimal("425.00")


def test_wdt_obowiazek_do_15_dnia_nastepnego_miesiaca_nie_do_dostawy():
    # Dostawa 29.10.2026 (czwartek), faktura 4.11.2026 (środa). Obowiązek 4.11, okres 2026-11.
    # Gdyby liczono od dostawy, okres wyszedłby 2026-10. Faktura po 15.11 nie przesuwa
    # obowiązku na 15.11, bo obowiązek to min(wystawienie, 15. dzień następnego miesiąca).
    assert dzien_kursu_vat(
        date(2026, 10, 29),
        date(2026, 11, 4),
        usluga_budowlana=False,
        nabywca_rodzaj_id="vat_ue",
        wdt=True,
    ) == date(2026, 11, 3)
    assert dzien_kursu_vat(
        date(2026, 10, 29),
        date(2026, 11, 20),
        usluga_budowlana=False,
        nabywca_rodzaj_id="vat_ue",
        wdt=True,
    ) == date(2026, 11, 13)


def test_faktura_wdt_z_inna_stawka_to_odmowa_bo_jeden_kurs_jednej_reguly():
    # Jedna faktura nie może mieć WDT i pozycji z inną stawką zagraniczną (np I): obowiązek
    # WDT liczy się inaczej (art. 20 ust. 1), a kurs jest jeden. Kursy podane poprawnie dla
    # dostawy 20.08 i wystawienia 25.08, żeby odmowa dotyczyła wyłącznie mieszanki.
    kpir_z_19_08 = KursNbp(
        waluta="EUR", kurs=Decimal("4.2600"), tabela="161/A/NBP/2026", data_publikacji=date(2026, 8, 19)
    )
    with pytest.raises(ValueError, match="0 WDT"):
        _faktura(
            pozycje=(_poz("0 WDT", "100.00"), _poz("np I", "50.00")),
            kurs=_KURS_VAT, kurs_pit=kpir_z_19_08,
            data=date(2026, 8, 25), data_sprzedazy=date(2026, 8, 20),
        )


def _tresc_pdf(sciezka: Path) -> bytes:
    """Strumienie PDF rozpakowane z Flate i ASCII85 (reportlab), jak w `test_faktury_rachunek_bankowy`."""
    polaczone = b""
    for strumien in re.findall(rb"stream\r?\n(.*?)endstream", sciezka.read_bytes(), re.DOTALL):
        try:
            polaczone += zlib.decompress(base64.a85decode(strumien.strip(), adobe=True))
        except (zlib.error, ValueError):
            continue
    return polaczone


def test_np_ii_tylko_dla_numeru_vat_ue_z_kraju_ue():
    # art. 100 ust. 1 pkt 4: np II to usługi dla podatnika z numerem VAT UE z innego państwa członkowskiego.
    nabywca_bez_vat_ue = Podmiot(
        nip="A1B2C3", nazwa="Kunde AG", adres_l1="Weg 2", adres_l2="80331 Monachium",
        kod_kraju="DE", rodzaj_id="nr_id",
    )
    with pytest.raises(ValueError, match="np II"):
        _faktura(pozycje=(_poz("np II", "100.00"),), nabywca=nabywca_bez_vat_ue)
    with pytest.raises(ValueError, match="np II"):
        _faktura(pozycje=(_poz("np II", "100.00"),), nabywca=_NABYWCA_SPOZA_UE)
    assert _faktura(pozycje=(_poz("np II", "100.00"),)).czy_odwrotne_obciazenie


def test_p18_odwrotne_obciazenie_tylko_dla_np_ii(walidator):
    xml_np_ii = buduj_fa3(_faktura(pozycje=(_poz("np II", "100.00"),)), data_wytworzenia=_CZAS)
    xml_np_i = buduj_fa3(_faktura(pozycje=(_poz("np I", "100.00"),)), data_wytworzenia=_CZAS)

    def p18(xml: bytes) -> str | None:
        wezly = etree.fromstring(xml).xpath("//*[local-name()='P_18']")
        assert len(wezly) == 1
        return wezly[0].text

    assert p18(xml_np_ii) == "1"
    assert p18(xml_np_i) == "2"
    assert walidator.waliduj(xml_np_ii).ok


def test_pdf_np_ii_niesie_napis_odwrotne_obciazenie(tmp_path):
    np_ii = generuj_pdf(
        _faktura(pozycje=(_poz("np II", "100.00"),)), b"<Faktura/>",
        srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=tmp_path / "np_ii.pdf",
    )
    np_i = generuj_pdf(
        _faktura(pozycje=(_poz("np I", "100.00"),)), b"<Faktura/>",
        srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=tmp_path / "np_i.pdf",
    )
    assert b"odwrotne" in _tresc_pdf(np_ii)
    assert b"odwrotne" not in _tresc_pdf(np_i)


def test_kurs_nbp_ponad_6_miejsc_albo_wykladnik_to_odmowa():
    # KursWaluty w FA(3): fractionDigits=6 i zwykły zapis. Odmowa przed numerem, nie po XSD.
    for zly in (Decimal("4.1234567"), Decimal("1E+1")):
        with pytest.raises(ValueError, match="6 miejsc"):
            KursNbp(waluta="EUR", kurs=zly, tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 24))
    KursNbp(waluta="EUR", kurs=Decimal("4.123456"), tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 24))


def test_odtworz_nabywca_vat_ue_i_nr_id_odtwarza_sie_bajt_w_bajt():
    """Nabywca z UE niesie w FA(3) `KodUE`+`NrVatUE`, a nabywca spoza UE `KodKraju`+`NrID`, oba bez NIP. Odtworzenie
    z tych elementów daje ten sam rodzaj identyfikatora, numer bez prefiksu i kraj, więc XML składa się bajt w bajt.
    Kod kraju GR daje prefiks VAT UE EL, a nie GR."""
    from eliczydlo.faktury import odtworz

    grecja = Podmiot(
        nip="123456789", nazwa="Hellas SA", adres_l1="Syntagma 1", adres_l2="10563 Ateny",
        kod_kraju="GR", rodzaj_id="vat_ue",
    )
    przypadki = (
        _faktura(pozycje=(_poz("0 WDT", "1000.00"),)),
        _faktura(pozycje=(_poz("0 WDT", "1000.00"),), nabywca=grecja),
        _faktura(pozycje=(_poz("0 EX", "1000.00"),), nabywca=_NABYWCA_SPOZA_UE),
    )
    for dane in przypadki:
        xml = buduj_fa3(dane, data_wytworzenia=_CZAS)
        odtworzone = odtworz.dane_z_fa3(
            xml, zalacznik_15_wierszy=(False,), usluga_budowlana=False,
            waluta="EUR", kurs=_KURS_VAT, kurs_pit=_KURS_PIT,
        )
        assert odtworzone.nabywca == dane.nabywca
        odtworz.sprawdz_odtworzenie(odtworzone, xml)
    assert b"<KodUE>EL</KodUE>" in buduj_fa3(przypadki[1], data_wytworzenia=_CZAS)


def test_odtworz_vat_ue_z_kodem_ue_innym_niz_kraj_adresu_to_odmowa():
    from eliczydlo.faktury import odtworz

    xml = buduj_fa3(_faktura(pozycje=(_poz("0 WDT", "1000.00"),)), data_wytworzenia=_CZAS)
    assert b"<KodUE>DE</KodUE>" in xml
    zly = xml.replace(b"<KodUE>DE</KodUE>", b"<KodUE>FR</KodUE>")
    with pytest.raises(ValueError, match="KodUE 'FR'"):
        odtworz.dane_z_fa3(
            zly, zalacznik_15_wierszy=(False,), usluga_budowlana=False,
            waluta="EUR", kurs=_KURS_VAT, kurs_pit=_KURS_PIT,
        )


def test_odtworz_faktury_obcej_bez_kursu_albo_z_inna_waluta_to_odmowa():
    from eliczydlo.faktury import odtworz

    xml = buduj_fa3(_faktura(pozycje=(_poz("0 WDT", "1000.00"),)), data_wytworzenia=_CZAS)
    with pytest.raises(ValueError, match="dwóch kursów"):
        odtworz.dane_z_fa3(xml, zalacznik_15_wierszy=(False,), usluga_budowlana=False, waluta="EUR")
    with pytest.raises(ValueError, match="KodWaluty"):
        odtworz.dane_z_fa3(
            xml, zalacznik_15_wierszy=(False,), usluga_budowlana=False, waluta="PLN", kurs=_KURS_VAT,
        )


def test_ostrzezenia_vat_ue_tylko_dla_wdt_i_np_ii():
    wdt = _faktura(pozycje=(_poz("0 WDT", "100.00"),))
    assert any("VAT UE" in o for o in wdt.ostrzezenia_vat_ue)
    assert any("25. dnia" in o for o in wdt.ostrzezenia_vat_ue)
    np_ii = _faktura(pozycje=(_poz("np II", "100.00"),))
    assert any("np II" in o for o in np_ii.ostrzezenia_vat_ue)
    assert _faktura(pozycje=(_poz("np I", "100.00"),)).ostrzezenia_vat_ue == ()


def test_np_i_z_odwrotnym_obciazeniem_bez_ostrzezen_np_ii_i_vat_ue():
    # Usługa dla firmy z USA (np I), nabywca rozlicza podatek (odwrotne obciążenie). Stawka to np I,
    # nie np II, a informacja podsumowująca VAT UE dotyczy tylko WDT i np II (art. 100 ust. 1 pkt 1 i 4
    # ustawy o VAT), więc żadne ostrzeżenie VAT UE nie powstaje. Przed poprawką były dwa: o np II i o informacji.
    faktura = _faktura(pozycje=(_poz("np I", "100.00"),), nabywca=_NABYWCA_SPOZA_UE, nabywca_rozlicza=True)
    assert faktura.czy_odwrotne_obciazenie is True
    assert faktura.ostrzezenia_vat_ue == ()


@pytest.mark.parametrize(("cena", "obowiazkowy"), [("3529.41", False), ("3529.42", True)])
def test_prog_mpp_liczy_rownowartosc_faktury_w_euro(cena: str, obowiazkowy: bool):
    """Próg 15 000 zł obejmuje równowartość w walucie (art. 108a ust. 1a ustawy o VAT), po kursie VAT 4,2500:
    3529,41 EUR to 14 999,99 zł, a 3529,42 EUR to 15 000,04 zł (15 000,035 zaokrąglone do grosza)."""
    pozycja = replace(_poz("0 WDT", cena), zalacznik_15=True)
    assert (
        _czy_mpp_obowiazkowy(
            (pozycja,), Decimal(cena), date(2026, 8, 25), nabywca_podatnik=True, kurs=Decimal("4.2500")
        ) is obowiazkowy
    )


def test_eksport_do_nabywcy_z_ue_bez_potwierdzenia_wywozu_to_odmowa():
    """Eksport 0 EX do nabywcy z UE (numer VAT UE) wymaga potwierdzenia wywozu poza UE (art. 2 pkt 8 lit. a
    ustawy o VAT). Bez flagi program odmawia: sam nie zgaduje, gdzie towar wyjechał."""
    with pytest.raises(ValueError, match="potwierdzeniem wywozu"):
        _faktura(pozycje=(_poz("0 EX", "1000.00"),), nabywca=_NABYWCA_UE)


def test_eksport_do_nabywcy_z_ue_z_potwierdzeniem_wywozu_przechodzi():
    """Z flagą ta sama faktura przechodzi: podstawa 0 EX to 1000,00 EUR (1 x 1000,00), VAT 0,00."""
    dane = _faktura(pozycje=(_poz("0 EX", "1000.00"),), nabywca=_NABYWCA_UE, potwierdzenie_wywozu=True)

    assert dane.potwierdzenie_wywozu is True
    assert dane.sumy_per_stawka()["0 EX"] == (Decimal("1000.00"), Decimal("0.00"))


def test_potwierdzenie_wywozu_bez_stawki_0_ex_to_odmowa():
    """Flaga wywozu bez stawki 0 EX nie ma czego potwierdzać, więc zostaje odrzucona zamiast cicho ignorowana."""
    with pytest.raises(ValueError, match="tylko stawki 0 EX"):
        _faktura(pozycje=(_poz("0 WDT", "1000.00"),), potwierdzenie_wywozu=True)
