"""Golden z pola: październik 2026, pierwsza sprzedaż kowalski.example (Orion).

Scenariusz: w październiku 2026 firma wystawia trzy dokumenty sprzedaży
jednemu nabywcy, P.P.H.U. „Orion” Anna Zielińska (podmiot powiązany):
FV/2026/1 (07.10) 600,00 zł netto, FV/2026/2 (10.10) 600,00 zł netto
i FK/2026/1 (19.10, korekta sprzedaży z 10.10) 300,00 zł netto; VAT
138,00 + 138,00 + 69,00 = 345,00 zł. KPiR 2026: październik przychód
1500,00 zł. Rejestr zakupów pusty, ewidencja wpłat pusta. Do 25 listopada
mija termin JPK_V7M za październik i wpłaty VAT należnego 345,00 zł
z rejestru sprzedaży, bez zakupów.

Dlaczego oczekiwany wynik jest poprawny: 600 + 600 + 300 = 1500 (księga),
a 23% od każdej pozycji to 138, 138 i 69, razem 345 (rejestr VAT).
Korekta idzie do rejestru różnicą „po” minus „przed” (tak liczy rejestr od
migracji 0041). Korekta podnosi fakturę z 10.10 z 600 zł do 900 zł netto,
bo tylko powiększenie tej faktury o 300 zł netto daje 1500 zł w księdze
i 345 zł VAT. Zaliczka PIT-36L to 19% dochodu narastająco pomniejszonego
o zapłacone składki (puste, bo nic nie wpłacono): 19% z 1500,00 zł =
285,00 zł. Składka za październik liczy się z dochodu września (0 zł),
więc to znowu minimum 432,54 zł.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rejestr_vat
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.conftest import kontekst_testowy
from tests.golden_pole.przypadki_pola import (
    NIP_FIRMY,
    NIP_POWIAZANY,
    NAZWA_POWIAZANY,
    XSD_JPK_V7M,
    dodaj_fakture_sprzedazy_powiazany,
    zapisz_remanent_poczatkowy_2026,
)

_OKRES = "2026-10"
_MIESIAC_STARTU = "2026-07"

#: Trzy dokumenty sprzedaży scenariusza: numer, data wystawienia,
#: netto, VAT. Numery KSeF mają tylko kształt wymagany przez schemę JPK.
_DOKUMENTY = (
    ("FV/2026/1", "2026-10-07", "600.00", "138.00"),
    ("FV/2026/2", "2026-10-10", "600.00", "138.00"),
    ("FK/2026/1", "2026-10-19", "300.00", "69.00"),
)


def _ksieguj_sprzedaz(baza) -> None:
    """Zapisuje trzy dokumenty scenariusza w księdze (kol. 9)."""
    zapisz_remanent_poczatkowy_2026(baza)
    for numer, data, netto, _ in _DOKUMENTY:
        kpir_model.zaksieguj_przychod(
            baza,
            rok=2026,
            miesiac=_OKRES,
            data_zdarzenia=date.fromisoformat(data),
            kraj_kontrahenta="PL",
            nip_kontrahenta=NIP_POWIAZANY,
            nazwa_kontrahenta=NAZWA_POWIAZANY,
            opis=numer,
            kwota_netto=Decimal(netto),
            nip_pracodawcow=[],
        )


def test_pazdziernik_2026_kpir_przychod_1500_i_zaliczka_285(baza) -> None:
    _ksieguj_sprzedaz(baza)
    wynik = deklaracja.wylicz_narastajaco(baza, _MIESIAC_STARTU, _OKRES)
    assert (wynik.przychod, wynik.koszty, wynik.dochod) == (
        Decimal("1500.00"),
        Decimal("0"),
        Decimal("1500.00"),
    )
    assert (wynik.zaliczka_narastajaco, wynik.zaliczka_biezaca) == (
        Decimal("285.00"),
        Decimal("285.00"),
    )
    assert (wynik.miesiac_podstawy_skladki, wynik.dochod_podstawy_skladki) == (
        "2026-09",
        Decimal("0"),
    )
    assert wynik.skladka_zdrowotna == Decimal("432.54")


def _zasil_rejestr(baza) -> None:
    """Zapisuje trzy dokumenty scenariusza w rejestrze VAT sprzedaży. Nabywca jest
    podmiotem powiązanym, więc faktury mają znacznik TP, a korekta bierze
    go z faktury korygowanej."""
    fv1 = dodaj_fakture_sprzedazy_powiazany(
        baza,
        numer=_DOKUMENTY[0][0],
        data_wystawienia=_DOKUMENTY[0][1],
        nr_ksef="1122003017-20261007-ABCDEF012345-A1",
        pozycje=(("23", _DOKUMENTY[0][2], _DOKUMENTY[0][3], False),),
    )
    fv2 = dodaj_fakture_sprzedazy_powiazany(
        baza,
        numer=_DOKUMENTY[1][0],
        data_wystawienia=_DOKUMENTY[1][1],
        nr_ksef="1122003017-20261010-ABCDEF012346-A1",
        pozycje=(("23", _DOKUMENTY[1][2], _DOKUMENTY[1][3], False),),
    )
    rejestr_vat.zasilanie_sprzedaz(baza, fv1, tp=True)
    rejestr_vat.zasilanie_sprzedaz(baza, fv2, tp=True)
    fk = dodaj_fakture_sprzedazy_powiazany(
        baza,
        numer=_DOKUMENTY[2][0],
        data_wystawienia=_DOKUMENTY[2][1],
        data_sprzedazy=_DOKUMENTY[1][1],
        nr_ksef="1122003017-20261019-ABCDEF012347-A1",
        pozycje=(
            ("23", "600.00", "138.00", True),
            ("23", "900.00", "207.00", False),
        ),
        koryguje=fv2,
        typ_korekty=2,
    )
    rejestr_vat.zasilanie_sprzedaz(baza, fk)


def test_pazdziernik_2026_rejestr_vat_nalezny_345(baza) -> None:
    _zasil_rejestr(baza)
    dane = jpk_dane.zbierz(baza, _OKRES)
    assert [w.dowod_sprzedazy for w in dane.sprzedaz] == [d[0] for d in _DOKUMENTY]
    assert [w.tp for w in dane.sprzedaz] == [True, True, True]
    assert {w.nr_kontrahenta for w in dane.sprzedaz} == {NIP_POWIAZANY}
    assert dane.zakup == ()
    assert dane.p_37_suma_podstaw == Decimal("1500.00")
    assert dane.p_38_podatek_nalezny == Decimal("345.00")
    assert dane.p_48_podatek_naliczony == Decimal("0")
    assert dane.p_51_do_zaplaty == Decimal("345.00")


def _zasiej_profil_czynny_od_wrzesnia(baza) -> None:
    """Scenariusz: firma jest czynnym podatnikiem VAT od 1.09.2026, a wcześniej była niezarejestrowana
    (profil z fikstury). Produkcyjna droga JPK_V7M za miesiąc bez profilu czynnego odmawia, więc golden
    musi mieć profil obowiązujący za październik."""
    podatki_profil.zaplanuj_zmiane(
        baza,
        obowiazuje_od=date(2026, 9, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        metoda_kasowa=False,
    )


def _wartosci_pola(xml, nazwa: str) -> list[Decimal]:
    """Wartości wszystkich elementów `nazwa` (bez przestrzeni nazw) w XML, jako Decimal."""
    return [
        Decimal(el.text)
        for el in xml.iter()
        if isinstance(el.tag, str) and el.tag.rpartition("}")[2] == nazwa
    ]


def test_pazdziernik_2026_jpk_v7m_przechodzi_xsd(cfg_pole, baza) -> None:
    """Droga produkcyjna (`uslugi.jpk.generuj_v7m`, z bramą metody) za październik: XML przechodzi XSD
    i nosi kwoty scenariusza. Ręcznie: K_19 = 600 + 600 + 300 = 1500,00 zł netto; K_20 = 138 + 138 + 69 =
    345,00 zł VAT; P_38 = 345 zł należnego; P_51 = 345 zł do zapłaty (P_48 = 0)."""
    _zasil_rejestr(baza)
    _zasiej_profil_czynny_od_wrzesnia(baza)
    _zapisz_nadwyzke_otwarcia_testu(baza, "2026-10", Decimal("0"))
    wynik = uslugi_jpk.generuj_v7m(
        cfg_pole,
        baza,
        _OKRES,
        kontekst=kontekst_testowy("JPK_V7M za październik 2026", nip=NIP_FIRMY),
        data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0),
    )
    assert WalidatorXSD(XSD_JPK_V7M).waliduj(wynik.xml_bytes).ok is True
    assert wynik.xml_bytes.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    assert wynik.dane.p_38_podatek_nalezny == Decimal("345.00")
    assert len(wynik.dane.sprzedaz) == 3
    assert wynik.sciezka_xml.name == "JPK_V7M_2026-10.xml"

    xml = etree.fromstring(wynik.xml_bytes)
    assert sum(_wartosci_pola(xml, "K_19")) == Decimal("1500")
    assert sum(_wartosci_pola(xml, "K_20")) == Decimal("345")
    assert _wartosci_pola(xml, "P_38") == [Decimal("345")]
    assert _wartosci_pola(xml, "P_51") == [Decimal("345")]


def test_listopad_2026_zaliczka_pazdziernika_285_nie_jest_zaleglascia(baza) -> None:
    # Art. 44 ust. 15: 19 % z 1500 zł = 285 zł za październik, nie przekracza 1000 zł, więc
    # w listopadzie nie jest zaległością ani wpłatą. Przed poprawką zaległość wynosiła 285 zł.
    _ksieguj_sprzedaz(baza)
    wynik = deklaracja.wylicz_narastajaco(baza, _MIESIAC_STARTU, "2026-11")
    assert wynik.zaliczka_narastajaco == Decimal("285.00")
    assert wynik.zaleglosc_zaliczek == Decimal("0")
    assert wynik.zaliczka_do_zaplaty == Decimal("0")


def test_listopad_2026_narastajaco_ponad_1000_wplacana_cala_roznica(baza) -> None:
    # Październik 1500 zł + listopad 4000 zł = 5500 zł; 19 % = 1045 zł > 1000 zł. Wpłacie podlega
    # cała kwota 1045 zł, także 285 zł z października. Należność za listopad to 1045 - 285 = 760 zł.
    _ksieguj_sprzedaz(baza)
    kpir_model.zaksieguj_przychod(
        baza,
        rok=2026,
        miesiac="2026-11",
        data_zdarzenia=date(2026, 11, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta=NIP_POWIAZANY,
        nazwa_kontrahenta=NAZWA_POWIAZANY,
        opis="FV/2026/4",
        kwota_netto=Decimal("4000.00"),
        nip_pracodawcow=[],
    )
    wynik = deklaracja.wylicz_narastajaco(baza, _MIESIAC_STARTU, "2026-11")
    assert wynik.zaliczka_narastajaco == Decimal("1045.00")
    assert wynik.zaliczka_biezaca == Decimal("760.00")
    assert wynik.zaleglosc_zaliczek == Decimal("0")
    assert wynik.zaliczka_do_zaplaty == Decimal("1045.00")
