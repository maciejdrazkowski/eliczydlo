"""Adnotacje i kontrole wystawienia faktury sprzedaży: P_18 przy np I, P_23 i art. 136 u pośrednika,
P_11Vat w każdym wierszu, prefiks PL przy WDT, np II i pośredniku, podstawa zwolnienia z art. 113 ust. 9
oraz ostrzeżenie o terminie z art. 106i. Liczby policzone ręcznie z przepisu, nie odczytane z kodu.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import httpx
import pytest
from lxml import etree

from eliczydlo.bledy import BladFormularzaFakturyError, FakturyError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury import numeracja, wystaw
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import (
    KLUCZ_ADNOTACJA_POSREDNIKA,
    KLUCZ_NR_VAT_UE_OSTATNIEGO,
    KLUCZ_STWIERDZENIE_POSREDNIKA,
    PODSTAWA_ZWOLNIENIA_UST_1,
    PODSTAWA_ZWOLNIENIA_UST_9,
    DaneFaktury,
    KursNbp,
    Podmiot,
    PozycjaFaktury,
)
from eliczydlo.faktury.odtworz import dane_z_fa3, sprawdz_odtworzenie
from eliczydlo.klienci.formularze_faktury import PolaFaktury, przygotuj_dane_faktury
from eliczydlo.podatki.momenty import data_obowiazku_vat
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.stare_fikstury import XSD_DIR, kontekst_testowy
from tests.test_faktury_korekta import cfg, conn

_XSD_SCIEZKA = XSD_DIR / "schemat_FA(3)_v1-0E.xsd"

_NS = {"f": "http://crd.gov.pl/wzor/2025/06/25/13775/"}

_SPRZEDAWCA = Podmiot(
    nip="1122003017", nazwa="kowalski.example Jan Kowalski", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"
)
_NABYWCA_UE = Podmiot(
    nip="123456789", nazwa="Muster GmbH", adres_l1="Hauptstr. 1", adres_l2="10115 Berlin",
    kod_kraju="DE", rodzaj_id="vat_ue",
)
_NABYWCA_PL = Podmiot(
    nip="1111111111", nazwa="Nabywca Testowy", adres_l1="ul. Krakowska 2", adres_l2="02-001 Warszawa",
)
_NABYWCA_NORWEGIA = Podmiot(
    nip="NO123456789MVA", nazwa="Norsk AS", adres_l1="Storgata 1", adres_l2="0155 Oslo",
    kod_kraju="NO", rodzaj_id="nr_id",
)
# Wystawienie 25.08.2026: kurs z ostatniego dnia roboczego przed obowiązkiem WDT (art. 20 ust. 1), czyli 24.08.
_KURS_VAT = KursNbp(waluta="EUR", kurs=Decimal("4.2500"), tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 24))
_KURS_PIT = KursNbp(waluta="EUR", kurs=Decimal("4.2600"), tabela="172/A/NBP/2026", data_publikacji=date(2026, 8, 24))


def _poz(stawka: str, cena: str, ilosc: str = "1") -> PozycjaFaktury:
    return PozycjaFaktury(
        nazwa=f"Pozycja {stawka}", ilosc=Decimal(ilosc), jm="szt", cena_netto=Decimal(cena), stawka_vat=stawka,
    )


def _faktura(
    *,
    pozycje: tuple[PozycjaFaktury, ...],
    nabywca: Podmiot = _NABYWCA_PL,
    data: date = date(2026, 8, 25),
    data_sprzedazy: date | None = None,
    usluga_budowlana: bool = False,
    **kwargs: object,
) -> DaneFaktury:
    waluta = "EUR" if any(p.stawka_vat == "0 WDT" for p in pozycje) else "PLN"
    kurs = _KURS_VAT if waluta == "EUR" else None
    kurs_pit = _KURS_PIT if waluta == "EUR" else None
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
        usluga_budowlana=usluga_budowlana,
        **kwargs,  # type: ignore[arg-type]
    )


def _xml(dane: DaneFaktury) -> etree._Element:
    return etree.fromstring(buduj_fa3(dane, data_wytworzenia=None))


def _tekst(xml: etree._Element, xpath: str) -> str | None:
    wezly = xml.xpath(xpath, namespaces=_NS)
    return None if not wezly else wezly[0].text


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD_SCIEZKA)


# --- np I: wskazanie, kto rozlicza podatek -----------------------------------------------------

def test_np_i_bez_wskazania_to_odmowa_domeny():
    with pytest.raises(ValueError, match="wymaga wskazania"):
        _faktura(pozycje=(_poz("np I", "100.00"),), nabywca=_NABYWCA_NORWEGIA)


@pytest.mark.parametrize(("rozlicza", "p18"), [(True, "1"), (False, "2")])
def test_np_i_p18_idzie_za_wskazaniem_nabywcy(rozlicza, p18):
    dane = _faktura(
        pozycje=(_poz("np I", "100.00"),), nabywca=_NABYWCA_NORWEGIA, nabywca_rozlicza_podatek=rozlicza,
    )
    assert _tekst(_xml(dane), "//f:Adnotacje/f:P_18") == p18
    assert dane.czy_odwrotne_obciazenie is rozlicza


def test_np_ii_p18_zawsze_jeden_bez_pytania_o_nabywce():
    dane = _faktura(pozycje=(_poz("np II", "100.00"),), nabywca=_NABYWCA_UE)
    assert _tekst(_xml(dane), "//f:Adnotacje/f:P_18") == "1"


def test_wskazanie_kto_rozlicza_poza_np_i_to_odmowa():
    with pytest.raises(ValueError, match="wyłącznie faktury z np I"):
        _faktura(pozycje=(_poz("np II", "100.00"),), nabywca=_NABYWCA_UE, nabywca_rozlicza_podatek=False)


def test_formularz_np_i_bez_wskazania_odmawia_przed_numerem():
    pola = PolaFaktury(
        jst="nie", gv="nie",
        data_wystawienia="2026-08-25", data_sprzedazy="2026-08-25", miejsce_wystawienia="Warszawa",
        sprzedawca_nip="1122003017", sprzedawca_nazwa="kowalski.example Jan Kowalski",
        sprzedawca_adres_l1="ul. Testowa 1", sprzedawca_adres_l2="00-001 Warszawa",
        nabywca_nip="NO123456789MVA", nabywca_nazwa="Norsk AS", nabywca_adres_l1="Storgata 1",
        nabywca_adres_l2="0155 Oslo", tryb_vat="vat", nabywca_kod_kraju="NO", nabywca_rodzaj_id="nr_id",
        waluta="EUR", kurs_vat="4,2500", tabela_vat="171/A/NBP/2026", data_publikacji_vat="2026-08-24",
        kurs_pit="4,2600", tabela_pit="172/A/NBP/2026", data_publikacji_pit="2026-08-24",
        nabywca_rozlicza_podatek="",
    )
    with pytest.raises(BladFormularzaFakturyError, match="nabywca rozlicza podatek") as blad:
        przygotuj_dane_faktury(pola, (_poz("np I", "100.00"),), rok_rozpoczecia_dzialalnosci=lambda: 2026)
    assert blad.value.pole == "nabywca rozlicza podatek"


# --- P_11Vat w każdym wierszu --------------------------------------------------------------------

def test_p11vat_w_kazdym_wierszu_stawki_z_podatkiem():
    # Trzy pozycje po 0,10 zł netto przy 23 %: 0,023 zł zaokrąglone do grosza daje 0,02 zł na wiersz.
    # Suma wierszy 0,06 zł to P_14_1, jak liczy program od dawna.
    dane = _faktura(pozycje=tuple(_poz("23", "0.10") for _ in range(3)))
    xml = _xml(dane)
    assert xml.xpath("//f:FaWiersz/f:P_11Vat/text()", namespaces=_NS) == ["0.02", "0.02", "0.02"]
    assert _tekst(xml, "//f:Fa/f:P_14_1") == "0.06"


def test_p11vat_pominiety_przy_stawce_bez_podatku():
    dane = _faktura(pozycje=(_poz("0 WDT", "100.00"),), nabywca=_NABYWCA_UE)
    assert _xml(dane).xpath("//f:FaWiersz/f:P_11Vat", namespaces=_NS) == []


# --- pośrednik w uproszczonej procedurze trójstronnej (art. 135–136) ----------------------------

def test_posrednik_p23_adnotacje_i_prefiks_pl(walidator):
    dane = _faktura(
        pozycje=(_poz("0 WDT", "1000.00"),), nabywca=_NABYWCA_UE,
        vat_ue_posrednik=True, vat_ue_ostatni="DE987654321",
    )
    xml = _xml(dane)
    assert _tekst(xml, "//f:Adnotacje/f:P_23") == "1"
    assert _tekst(xml, "//f:Podmiot1/f:PrefiksPodatnika") == "PL"
    opisy = {
        opis.xpath("string(f:Klucz)", namespaces=_NS): opis.xpath("string(f:Wartosc)", namespaces=_NS)
        for opis in xml.xpath("//f:Fa/f:DodatkowyOpis", namespaces=_NS)
    }
    assert opisy[KLUCZ_ADNOTACJA_POSREDNIKA] == "VAT: Faktura WE uproszczona na mocy art. 135–138 ustawy o ptu"
    assert opisy[KLUCZ_STWIERDZENIE_POSREDNIKA].startswith("podatek z tytułu dokonanej dostawy zostanie rozliczony")
    assert opisy[KLUCZ_NR_VAT_UE_OSTATNIEGO] == "DE987654321"
    assert walidator.waliduj(buduj_fa3(dane, data_wytworzenia=None)).ok


def test_zwykla_wdt_p23_dwa_i_prefiks_pl_bez_adnotacji(walidator):
    dane = _faktura(pozycje=(_poz("0 WDT", "1000.00"),), nabywca=_NABYWCA_UE, vat_ue_posrednik=False)
    xml = _xml(dane)
    assert _tekst(xml, "//f:Adnotacje/f:P_23") == "2"
    assert _tekst(xml, "//f:Podmiot1/f:PrefiksPodatnika") == "PL"
    assert xml.xpath("//f:Fa/f:DodatkowyOpis", namespaces=_NS) == []
    assert walidator.waliduj(buduj_fa3(dane, data_wytworzenia=None)).ok


def test_np_ii_niesie_prefiks_pl(walidator):
    dane = _faktura(pozycje=(_poz("np II", "100.00"),), nabywca=_NABYWCA_UE)
    assert _tekst(_xml(dane), "//f:Podmiot1/f:PrefiksPodatnika") == "PL"
    assert walidator.waliduj(buduj_fa3(dane, data_wytworzenia=None)).ok


def test_krajowa_bez_prefiksu():
    assert _tekst(_xml(_faktura(pozycje=(_poz("23", "100.00"),))), "//f:Podmiot1/f:PrefiksPodatnika") is None


def test_posrednik_bez_numeru_ostatniego_to_odmowa():
    with pytest.raises(ValueError, match="numer VAT UE ostatniego"):
        _faktura(pozycje=(_poz("0 WDT", "1000.00"),), nabywca=_NABYWCA_UE, vat_ue_posrednik=True)


def test_posrednik_poza_wdt_to_odmowa():
    with pytest.raises(ValueError, match="wyłącznie"):
        _faktura(
            pozycje=(_poz("np II", "100.00"),), nabywca=_NABYWCA_UE,
            vat_ue_posrednik=True, vat_ue_ostatni="DE987654321",
        )


def test_formularz_wdt_bez_wskazania_posrednika_odmawia():
    pola = PolaFaktury(
        jst="nie", gv="nie",
        data_wystawienia="2026-08-25", data_sprzedazy="2026-08-25", miejsce_wystawienia="Warszawa",
        sprzedawca_nip="1122003017", sprzedawca_nazwa="kowalski.example Jan Kowalski",
        sprzedawca_adres_l1="ul. Testowa 1", sprzedawca_adres_l2="00-001 Warszawa",
        nabywca_nip="123456789", nabywca_nazwa="Muster GmbH", nabywca_adres_l1="Hauptstr. 1",
        nabywca_adres_l2="10115 Berlin", tryb_vat="vat", nabywca_kod_kraju="DE", nabywca_rodzaj_id="vat_ue",
        waluta="EUR", kurs_vat="4,2500", tabela_vat="171/A/NBP/2026", data_publikacji_vat="2026-08-24",
        kurs_pit="4,2600", tabela_pit="172/A/NBP/2026", data_publikacji_pit="2026-08-24",
    )
    with pytest.raises(BladFormularzaFakturyError, match="pośrednik") as blad:
        przygotuj_dane_faktury(pola, (_poz("0 WDT", "1000.00"),), rok_rozpoczecia_dzialalnosci=lambda: 2026)
    assert blad.value.pole == "pośrednik w procedurze trójstronnej"


# --- podstawa zwolnienia z art. 113 ust. 1 albo ust. 9 --------------------------------------------

@pytest.mark.parametrize(
    ("data", "rok_rozpoczecia", "podstawa"),
    [
        (date(2026, 9, 1), 2026, PODSTAWA_ZWOLNIENIA_UST_9),  # rok rozpoczęcia działalności
        (date(2027, 2, 1), 2026, PODSTAWA_ZWOLNIENIA_UST_1),  # kolejny rok
    ],
)
def test_p19a_ust_9_tylko_w_roku_rozpoczecia(data, rok_rozpoczecia, podstawa):
    pola = PolaFaktury(
        jst="nie", gv="nie",
        data_wystawienia=data.isoformat(), data_sprzedazy=data.isoformat(), miejsce_wystawienia="Warszawa",
        sprzedawca_nip="1122003017", sprzedawca_nazwa="kowalski.example Jan Kowalski",
        sprzedawca_adres_l1="ul. Testowa 1", sprzedawca_adres_l2="00-001 Warszawa",
        nabywca_nip="1111111111", nabywca_nazwa="Nabywca Testowy", nabywca_adres_l1="ul. Krakowska 2",
        nabywca_adres_l2="02-001 Warszawa", tryb_vat="zwolniony_113",
    )
    pozycje = (_poz("zw", "500.00"),)
    dane = przygotuj_dane_faktury(pola, pozycje, rok_rozpoczecia_dzialalnosci=lambda: rok_rozpoczecia)("FV/1")
    assert _tekst(_xml(dane), "//f:P_19A") == podstawa


# --- ostrzeżenie o terminie wystawienia (art. 106i ust. 1 i 3) -----------------------------------

@pytest.mark.parametrize(
    ("dostawa", "wystawienie", "ostrzega"),
    [
        (date(2026, 11, 10), date(2026, 12, 15), False),  # ostatni dzień terminu
        (date(2026, 11, 10), date(2026, 12, 16), True),   # dzień po terminie
        (date(2026, 12, 3), date(2027, 1, 15), False),    # grudzień: termin do 15 stycznia
        (date(2026, 12, 3), date(2027, 1, 16), True),
    ],
)
def test_ostrzezenie_po_15_dniu_miesiaca_nastepnego(dostawa, wystawienie, ostrzega):
    dane = _faktura(
        pozycje=(_poz("23", "100.00"),), data=wystawienie, data_sprzedazy=dostawa,
    )
    assert bool(dane.ostrzezenia_terminu) is ostrzega


@pytest.mark.parametrize(
    ("wystawienie", "ostrzega"),
    [(date(2026, 12, 10), False), (date(2026, 12, 11), True)],
)
def test_usluga_budowlana_termin_30_dni_od_wykonania(wystawienie, ostrzega):
    # Wykonanie 10.11.2026 + 30 dni = 10.12.2026 (art. 106i ust. 3 pkt 1).
    dane = _faktura(
        pozycje=(_poz("23", "100.00"),), data=wystawienie, data_sprzedazy=date(2026, 11, 10),
        usluga_budowlana=True,
    )
    assert bool(dane.ostrzezenia_terminu) is ostrzega


def test_ostrzezenie_terminu_nie_blokuje_wystawienia():
    dane = _faktura(pozycje=(_poz("23", "100.00"),), data=date(2026, 12, 16), data_sprzedazy=date(2026, 11, 10))
    assert dane.ostrzezenia_terminu
    assert dane.netto == Decimal("100.00")


def test_podstawa_ust_9_bez_zwolnienia_to_odmowa():
    with pytest.raises(ValueError, match="ust. 9"):
        _faktura(pozycje=(_poz("23", "100.00"),), zwolnienie_ust_9=True)


def test_odtworzenie_zwolnienia_ust_9_z_xml():
    zwolniona = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/2", data_wystawienia=date(2026, 9, 1), data_sprzedazy=date(2026, 9, 1),
        miejsce_wystawienia="Warszawa", sprzedawca=_SPRZEDAWCA, nabywca=_NABYWCA_PL,
        tryb_vat="zwolniony_113", pozycje=(_poz("zw", "100.00"),), zwolnienie_ust_9=True,
    )
    xml_zw = buduj_fa3(zwolniona, data_wytworzenia=None)
    odtworzona = dane_z_fa3(xml_zw, zalacznik_15_wierszy=(False,), usluga_budowlana=False)
    assert odtworzona.zwolnienie_ust_9 is True
    sprawdz_odtworzenie(odtworzona, xml_zw)


def test_usluga_budowlana_dla_nabywcy_bez_identyfikatora_odmawia_przed_wystawieniem():
    """Konsument (BrakID) nie przesuwa obowiązku z usługą budowlaną. Remont wykonany 30.09.2026 i wystawiony
    05.10.2026 dla osoby prywatnej: z flagą wystawienie odmawia, a bez flagi obowiązek powstaje we wrześniu
    (art. 19a ust. 1 ustawy o VAT). Ręcznie: netto 1000,00 zł, VAT 23% = 230,00 zł, okres 2026-09, nie 2026-10."""
    konsument = Podmiot(nip="", nazwa="Jan Nowak", adres_l1="ul. Lipowa 3", adres_l2="00-002 Warszawa", rodzaj_id="brak_id")
    z_flaga = _faktura(
        pozycje=(_poz("23", "1000.00"),), nabywca=konsument,
        data=date(2026, 10, 5), data_sprzedazy=date(2026, 9, 30), usluga_budowlana=True,
    )
    with pytest.raises(FakturyError, match="BrakID"):
        wystaw._sprawdz_budowlana_nabywca(z_flaga)

    bez_flagi = _faktura(
        pozycje=(_poz("23", "1000.00"),), nabywca=konsument,
        data=date(2026, 10, 5), data_sprzedazy=date(2026, 9, 30), usluga_budowlana=False,
    )
    wystaw._sprawdz_budowlana_nabywca(bez_flagi)
    assert bez_flagi.vat == Decimal("230.00")
    assert data_obowiazku_vat(
        bez_flagi.data_sprzedazy, bez_flagi.data_wystawienia, usluga_budowlana=bez_flagi.usluga_budowlana,
        nabywca_rodzaj_id="brak_id",
    ) == date(2026, 9, 30)


def test_usluga_budowlana_dla_nabywcy_z_nip_zostaje_z_wystawieniem():
    """Nabywca z NIP (podatnik) przy usłudze budowlanej: obowiązek z wystawienia, 05.10.2026, nie z wykonania.
    Odmowy nie ma."""
    z_flaga = _faktura(
        pozycje=(_poz("23", "1000.00"),), nabywca=_NABYWCA_PL,
        data=date(2026, 10, 5), data_sprzedazy=date(2026, 9, 30), usluga_budowlana=True,
    )
    wystaw._sprawdz_budowlana_nabywca(z_flaga)
    assert data_obowiazku_vat(
        z_flaga.data_sprzedazy, z_flaga.data_wystawienia, usluga_budowlana=True, nabywca_rodzaj_id="nip"
    ) == date(2026, 10, 5)


def test_usluga_budowlana_bez_identyfikatora_odmawia_przez_wystawienie_i_nie_zuzywa_numeru(cfg, conn):
    """Odmowa idzie przez `uslugi.faktury.wystaw_i_zaksieguj`, a nie tylko przez prywatną kontrolę: przed
    rezerwacją numeru i przed wysyłką do KSeF, bez wiersza w `faktura_sprzedazy`. Numer FV/2026/1 zostaje wolny,
    więc pierwsza rezerwacja w roku dostaje go. Ręcznie: remont 30.09.2026, netto 1000,00 zł, VAT 23 % = 230,00 zł,
    wystawienie 05.10.2026 dla osoby prywatnej."""
    konsument = Podmiot(
        nip="", nazwa="Jan Nowak", adres_l1="ul. Lipowa 3", adres_l2="00-002 Warszawa", rodzaj_id="brak_id",
    )
    zapytania: list[str] = []

    def obsluga(request: httpx.Request) -> httpx.Response:
        zapytania.append(f"{request.method} {request.url.path}")
        return httpx.Response(500)

    with httpx.Client(transport=httpx.MockTransport(obsluga)) as klient:
        with pytest.raises(FakturyError) as blad:
            uslugi_faktury.wystaw_i_zaksieguj(
                cfg,
                conn,
                lambda numer: replace(
                    _faktura(
                        pozycje=(_poz("23", "1000.00"),), nabywca=konsument,
                        data=date(2026, 10, 5), data_sprzedazy=date(2026, 9, 30), usluga_budowlana=True,
                    ),
                    numer=numer,
                ),
                kontekst=kontekst_testowy("wystawienie"),
                rok=2026,
                nabywca_nip="",
                srodowisko="test",
                http=klient,
            )

    assert blad.value.kod == "faktury.budowlana_bez_identyfikatora"
    assert zapytania == [], "odmowa przed wysyłką: KSeF nie dostaje żadnego wywołania"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0
    assert numeracja.zarezerwuj_numer(conn, 2026).numer == "FV/2026/1"
