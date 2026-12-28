"""Nabywca krajowy bez NIP (`BrakID` w FA(3)) i faktura do paragonu (FP).

Reguły sprawdzane obserwowalnym skutkiem:
- nabywca `brak_id` to polski podmiot bez NIP: NIP musi być pusty, a nabywca spoza
  Polski nie może mieć `BrakID` (w XML FA(3) to element `BrakID` z wartością 1);
- faktura do paragonu (FP) jest dla nabywcy z NIP, z numerem VAT UE albo z identyfikatorem spoza UE (art. 106b ust. 5
  ustawy o VAT: paragon niesie numer nabywcy), a także dla konsumenta (`brak_id`); FP nie jest odmawiana wg rodzaju
  identyfikatora, bo program nie sprawdza paragonu, tylko przyjmuje oznaczenie FP;
- w trybie `vat` FP przyjmuje tylko stawki raportu kasy (23, 8 i 5 %); inna stawka to odmowa przed numerem, bo
  jej kwota nie trafiłaby do deklaracji; w zwolnieniu (`zwolniony_113`) FP niesie `zw`;
- formularz zamienia pusty NIP przy `brak_id` na pusty napis, a NIP przy `brak_id`
  i brak NIP przy `nip` to odmowa, nie wartość domyślna."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from lxml import etree

from eliczydlo.bledy import BladFormularzaFakturyError
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.klienci.formularze_faktury import (
    PolaFaktury,
    WierszPozycji,
    pozycje_z_wierszy,
    przygotuj_dane_faktury,
)

_NS = {"f": "http://crd.gov.pl/wzor/2025/06/25/13775/"}
_WYTWORZENIE = date(2026, 8, 25)
_SPRZEDAWCA = Podmiot(nip="1122003017", nazwa="Jan Kowalski", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa")


def _pozycja(stawka: str = "23") -> PozycjaFaktury:
    return PozycjaFaktury(
        nazwa="Usługa",
        ilosc=Decimal("1"),
        jm="szt",
        cena_netto=Decimal("100.00"),
        stawka_vat=stawka,
    )


def _dane(nabywca: Podmiot, **nadpisania: Any) -> DaneFaktury:
    domyslne: dict[str, Any] = dict(
        jst=False,
        gv=False,
        numer="FV/2026/5",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=nabywca,
        tryb_vat="vat",
        pozycje=(_pozycja(),),
    )
    return DaneFaktury(**(domyslne | nadpisania))


_BEZ_ID = Podmiot(nip="", nazwa="Anna Nowak", adres_l1="ul. Lipowa 2", adres_l2="00-002 Kraków", rodzaj_id="brak_id")


def test_brak_id_bez_nip_to_poprawny_nabywca_krajowy():
    assert _BEZ_ID.rodzaj_id == "brak_id"
    assert _BEZ_ID.nip == ""


def test_brak_id_z_nip_to_odmowa():
    with pytest.raises(ValueError, match="nie ma NIP"):
        Podmiot(nip="1111111111", nazwa="Anna", adres_l1="ul. X 1", adres_l2="00-000 X", rodzaj_id="brak_id")


def test_brak_id_dla_konsumenta_z_ue_przechodzi():
    """Konsument z państwa UE nie ma numeru VAT UE; OSS (art. 22a, 28k) wymaga BrakID."""
    nabywca = Podmiot(
        nip="", nazwa="Hans", adres_l1="Str. 1", adres_l2="10115 Berlin", kod_kraju="DE", rodzaj_id="brak_id"
    )
    assert nabywca.rodzaj_id == "brak_id"


def test_brak_id_dla_nabywcy_spoza_ue_przechodzi():
    """Nabywca spoza UE bez identyfikatora (np. osoba prywatna z USA) wybiera „brak_id” jawnie.
    Program nie wpisuje wypełniacza w miejsce numeru, więc pole NIP zostaje puste."""
    nabywca = Podmiot(
        nip="", nazwa="Jan", adres_l1="Main St 1", adres_l2="Boston", kod_kraju="US", rodzaj_id="brak_id"
    )
    assert nabywca.rodzaj_id == "brak_id"
    assert nabywca.nip == ""


def test_xml_fa3_brak_id_spoza_ue_niesie_brakid_i_kod_kraju():
    nabywca = Podmiot(
        nip="", nazwa="Jan", adres_l1="Main St 1", adres_l2="Boston", kod_kraju="US", rodzaj_id="brak_id"
    )
    drzewo = etree.fromstring(buduj_fa3(_dane(nabywca), data_wytworzenia=_WYTWORZENIE))

    podmiot2 = drzewo.find("f:Podmiot2", _NS)
    assert podmiot2.find("f:DaneIdentyfikacyjne/f:NIP", _NS) is None
    assert podmiot2.find("f:DaneIdentyfikacyjne/f:BrakID", _NS).text == "1"
    assert podmiot2.find("f:Adres/f:KodKraju", _NS).text == "US"


def test_xml_fa3_dla_brak_id_niesie_brakid_zamiast_nip():
    xml = buduj_fa3(_dane(_BEZ_ID), data_wytworzenia=_WYTWORZENIE)
    drzewo = etree.fromstring(xml)

    dane_id = drzewo.find("f:Podmiot2/f:DaneIdentyfikacyjne", _NS)
    assert dane_id.find("f:NIP", _NS) is None
    assert dane_id.find("f:BrakID", _NS).text == "1"


def test_faktura_do_paragonu_dla_konsumenta_przechodzi():
    """Art. 109 ust. 3d ustawy o VAT: faktura do paragonu nie zwiększa sprzedaży z raportu kasy, też dla konsumenta."""
    assert _dane(_BEZ_ID, faktura_do_paragonu=True).faktura_do_paragonu is True


def test_faktura_do_paragonu_dla_nabywcy_z_numerem_vat_ue_przechodzi():
    """Art. 106b ust. 5 ustawy o VAT: paragon z numerem VAT UE nabywcy pozwala na fakturę na rzecz podatnika.
    Pozycja 100,00 zł netto przy 23 % to VAT 23,00 zł i brutto 123,00 zł. Przed poprawką to była odmowa."""
    nabywca = Podmiot(
        nip="123456789", nazwa="Muster GmbH", adres_l1="Hauptstr. 1", adres_l2="Berlin", kod_kraju="DE", rodzaj_id="vat_ue"
    )

    dane = _dane(nabywca, faktura_do_paragonu=True)

    assert dane.faktura_do_paragonu is True
    assert (dane.netto, dane.vat, dane.brutto) == (Decimal("100.00"), Decimal("23.00"), Decimal("123.00"))


def test_faktura_do_paragonu_dla_nabywcy_spoza_ue_z_identyfikatorem_przechodzi():
    """Identyfikator podatkowy spoza UE (`nr_id`) to numer, za pomocą którego nabywca jest zidentyfikowany na
    potrzeby podatku (art. 106b ust. 5). Ta sama kwota: 100,00 zł netto, VAT 23,00 zł, brutto 123,00 zł."""
    nabywca = Podmiot(
        nip="1234567890", nazwa="Jan Smith", adres_l1="Main St 1", adres_l2="Boston", kod_kraju="US", rodzaj_id="nr_id"
    )

    dane = _dane(nabywca, faktura_do_paragonu=True)

    assert dane.faktura_do_paragonu is True
    assert (dane.netto, dane.vat, dane.brutto) == (Decimal("100.00"), Decimal("23.00"), Decimal("123.00"))


def test_faktura_do_paragonu_z_nip_zostaje_oznaczona():
    nabywca = Podmiot(nip="1111111111", nazwa="Anna Nowak", adres_l1="ul. X 1", adres_l2="00-000 X")

    dane = _dane(nabywca, faktura_do_paragonu=True)

    assert dane.faktura_do_paragonu is True


def test_faktura_bez_oznaczenia_fp_domyslnie_nie_jest_fp():
    nabywca = Podmiot(nip="1111111111", nazwa="Anna Nowak", adres_l1="ul. X 1", adres_l2="00-000 X")

    assert _dane(nabywca).faktura_do_paragonu is False


def _pola(**nadpisania: Any) -> PolaFaktury:
    domyslne: dict[str, Any] = dict(
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca_nip="1122003017",
        sprzedawca_nazwa="Jan Kowalski",
        sprzedawca_adres_l1="ul. Testowa 1",
        sprzedawca_adres_l2="00-001 Warszawa",
        nabywca_nip="",
        nabywca_nazwa="Anna Nowak",
        nabywca_adres_l1="ul. Lipowa 2",
        nabywca_adres_l2="00-002 Kraków",
        tryb_vat="vat",
        nabywca_rodzaj_id="brak_id",
    )
    return PolaFaktury(jst="nie", gv="nie", **(domyslne | nadpisania))


def _pozycje():
    return pozycje_z_wierszy((WierszPozycji(nazwa="Towar", ilosc="1", jm="szt", cena_netto="1000", stawka_vat="23"),))


def test_formularz_brak_id_z_pustym_nip_przechodzi_do_nabywcy_bez_id():
    zbuduj = przygotuj_dane_faktury(_pola(), _pozycje(), rok_rozpoczecia_dzialalnosci=lambda: 2026)

    dane = zbuduj("FV/2026/1")

    assert dane.nabywca.rodzaj_id == "brak_id"
    assert dane.nabywca.nip == ""


def test_formularz_brak_id_z_wpisanym_nip_to_odmowa():
    with pytest.raises(BladFormularzaFakturyError, match="NIP nabywcy"):
        przygotuj_dane_faktury(_pola(nabywca_nip="1111111111"), _pozycje(), rok_rozpoczecia_dzialalnosci=lambda: 2026)


def test_formularz_nip_bez_wartosci_to_odmowa():
    with pytest.raises(BladFormularzaFakturyError, match="NIP nabywcy"):
        przygotuj_dane_faktury(
            _pola(nabywca_rodzaj_id="nip", nabywca_nip=""), _pozycje(), rok_rozpoczecia_dzialalnosci=lambda: 2026
        )


def test_formularz_fp_dla_konsumenta_przechodzi():
    zbuduj = przygotuj_dane_faktury(
        _pola(faktura_do_paragonu=True), _pozycje(), rok_rozpoczecia_dzialalnosci=lambda: 2026
    )

    assert zbuduj("FV/2026/2").faktura_do_paragonu is True


def test_formularz_fp_z_nip_przechodzi():
    zbuduj = przygotuj_dane_faktury(
        _pola(nabywca_rodzaj_id="nip", nabywca_nip="1111111111", faktura_do_paragonu=True),
        _pozycje(),
        rok_rozpoczecia_dzialalnosci=lambda: 2026,
    )

    assert zbuduj("FV/2026/2").faktura_do_paragonu is True


def test_formularz_fp_dla_nabywcy_z_numerem_vat_ue_przechodzi():
    zbuduj = przygotuj_dane_faktury(
        _pola(nabywca_rodzaj_id="vat_ue", nabywca_nip="123456789", nabywca_kod_kraju="DE", faktura_do_paragonu=True),
        _pozycje(),
        rok_rozpoczecia_dzialalnosci=lambda: 2026,
    )

    dane = zbuduj("FV/2026/3")

    assert dane.nabywca.rodzaj_id == "vat_ue"
    assert dane.faktura_do_paragonu is True


def test_formularz_fp_jako_napis_to_odmowa():
    with pytest.raises(BladFormularzaFakturyError, match="tak albo nie"):
        przygotuj_dane_faktury(
            _pola(nabywca_rodzaj_id="nip", nabywca_nip="1111111111", faktura_do_paragonu="tak"),
            _pozycje(),
            rok_rozpoczecia_dzialalnosci=lambda: 2026,
        )


def _pozycje_ze_stawka(stawka: str):
    return pozycje_z_wierszy((WierszPozycji(nazwa="Towar", ilosc="1", jm="szt", cena_netto="1000", stawka_vat=stawka),))


_NABYWCA_VAT_UE = {"nabywca_rodzaj_id": "vat_ue", "nabywca_nip": "123456789", "nabywca_kod_kraju": "DE"}
_NABYWCA_NR_ID = {"nabywca_rodzaj_id": "nr_id", "nabywca_nip": "123456789", "nabywca_kod_kraju": "US"}
_NABYWCA_NIP = {"nabywca_rodzaj_id": "nip", "nabywca_nip": "1111111111"}


@pytest.mark.parametrize(
    ("stawka", "nabywca"),
    [
        ("0 WDT", _NABYWCA_VAT_UE),
        ("np II", _NABYWCA_VAT_UE),
        ("0 EX", _NABYWCA_NR_ID),
        ("np I", _NABYWCA_NR_ID),
    ],
)
def test_faktura_do_paragonu_z_stawka_spoza_raportu_kasy_to_odmowa(stawka, nabywca):
    """Odmowa przed numerem dla każdej stawki spoza raportu kasy w trybie `vat`. Nabywcy są dobrani tak, żeby
    kontrole nabywcy przechodziły, więc odmowa idzie z reguły FP."""
    with pytest.raises(BladFormularzaFakturyError, match="raport kasy nie niesie takiej sprzedaży"):
        przygotuj_dane_faktury(
            _pola(faktura_do_paragonu=True, **nabywca), _pozycje_ze_stawka(stawka), rok_rozpoczecia_dzialalnosci=lambda: 2026
        )


def test_odmowa_fp_mowi_ze_sprzedazy_nie_wpisuje_sie_drugi_raz_do_kpir():
    with pytest.raises(BladFormularzaFakturyError) as blad:
        przygotuj_dane_faktury(
            _pola(faktura_do_paragonu=True, **_NABYWCA_VAT_UE), _pozycje_ze_stawka("0 WDT"), rok_rozpoczecia_dzialalnosci=lambda: 2026
        )

    assert blad.value.pole == "faktura do paragonu"
    assert "Sprzedaży z tej faktury nie wpisuje się drugi raz z raportu fiskalnego do KPiR (w spółce do ksiąg)." in (
        blad.value.komunikat
    )


def test_formularz_fp_ze_stawka_0_w_trybie_vat_przechodzi():
    """Raport kasy niesie 0 % (K_13), więc FP z tą stawką przechodzi tak jak FP z 23 %: odmowy nie ma."""
    zbuduj = przygotuj_dane_faktury(
        _pola(faktura_do_paragonu=True, **_NABYWCA_NIP),
        _pozycje_ze_stawka("0"),
        rok_rozpoczecia_dzialalnosci=lambda: 2026,
    )

    dane = zbuduj("FV/2026/5")

    assert (dane.tryb_vat, dane.faktura_do_paragonu) == ("vat", True)
    assert dane.pozycje[0].stawka_vat == "0"


def test_formularz_fp_ze_zw_w_trybie_vat_to_odmowa():
    """W trybie `vat` pozycji `zw` nie ma, także w FP. Raport kasy `zw` nie zmienia tej reguły: zwolnienie to zwolniony_113."""
    with pytest.raises(BladFormularzaFakturyError, match="pozycji ze stawką 'zw'"):
        przygotuj_dane_faktury(
            _pola(faktura_do_paragonu=True, **_NABYWCA_NIP),
            _pozycje_ze_stawka("zw"),
            rok_rozpoczecia_dzialalnosci=lambda: 2026,
        )


def test_formularz_fp_ze_zw_w_zwolnieniu_przechodzi():
    """Zwolniony (art. 113) nie składa JPK_V7M, więc FP ze `zw` nie gubi kwoty w deklaracji: odmowy nie ma."""
    zbuduj = przygotuj_dane_faktury(
        _pola(tryb_vat="zwolniony_113", faktura_do_paragonu=True),
        _pozycje_ze_stawka("zw"),
        rok_rozpoczecia_dzialalnosci=lambda: 2025,
    )

    dane = zbuduj("FV/2026/6")

    assert (dane.tryb_vat, dane.faktura_do_paragonu) == ("zwolniony_113", True)
    assert dane.pozycje[0].stawka_vat == "zw"


def test_formularz_fp_z_wdt_to_odmowa_przed_numerem():
    pola = _pola(
        nabywca_rodzaj_id="vat_ue", nabywca_nip="123456789", nabywca_kod_kraju="DE",
        faktura_do_paragonu=True, vat_ue_posrednik="nie",
    )
    pozycje = pozycje_z_wierszy(
        (WierszPozycji(nazwa="Towar", ilosc="1", jm="szt", cena_netto="1000", stawka_vat="0 WDT"),)
    )

    # Odmowa pada już w `przygotuj_dane_faktury`, więc nie powstaje funkcja, która dostałaby numer.
    with pytest.raises(BladFormularzaFakturyError, match="raport kasy nie niesie takiej sprzedaży"):
        przygotuj_dane_faktury(pola, pozycje, rok_rozpoczecia_dzialalnosci=lambda: 2026)


def test_formularz_fp_dla_nabywcy_spoza_ue_z_identyfikatorem_przechodzi():
    zbuduj = przygotuj_dane_faktury(
        _pola(nabywca_rodzaj_id="nr_id", nabywca_nip="123456789", nabywca_kod_kraju="US", faktura_do_paragonu=True),
        _pozycje(),
        rok_rozpoczecia_dzialalnosci=lambda: 2026,
    )

    assert zbuduj("FV/2026/2").faktura_do_paragonu is True
