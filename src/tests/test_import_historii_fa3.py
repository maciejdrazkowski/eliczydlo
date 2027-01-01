"""Testy `import_historii.fa3.czytaj_fa3` — czytanie faktury z pliku FA(3)
innego programu, wprost wobec prawdziwej schemy `schemat_FA(3)_v1-0E.xsd`.

Dokumenty buduje generator `faktury.fa3.buduj_fa3` (ten sam, którego używa
wysyłka KSeF w tym programie), więc każdy pozytywny przypadek to plik
zgodny ze schemą MF, nie maska. Odmowy (KOR, waluta obca, wersja wzoru,
niespójne sumy) robią DROBNĄ mutację gotowego dokumentu lxml-em —
nadal schemat-pliki, tylko z polem skierowanym na odmowę.

Sumy netto/vat/brutto w asercjach policzone ręcznie, nie odczytane z
`DaneFaktury` (to samo źródło co kod pod testem — nie byłoby dowodem).

`faktura_xml` i `_przetworzony` służą też testom usługi, strony i okna
(`test_uslugi_import_historii.py`, `tests/web/test_web_import_historii.py`,
`test_gui_import_historii.py`).
"""

from __future__ import annotations

import copy
import hashlib
from datetime import date, datetime
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.import_historii.fa3 import NS_MAIN, czytaj_fa3
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from tests.stare_fikstury import XSD_DIR

_XSD = XSD_DIR / "schemat_FA(3)_v1-0E.xsd"

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)

_NS = {"f": NS_MAIN}

#: Prawdziwa przestrzeń nazw wzoru FA(2) — plik poprzedniej wersji wzoru
#: ma zostać odmówiony z czytelnym komunikatem, nigdy wczytany „na oko".
NS_FA2 = "http://crd.gov.pl/wzor/2023/06/29/12648/"


def faktura_xml(
    numer: str = "FV/2025/1",
    *,
    nabywca_nip: str = "1111111111",
    nabywca_nazwa: str = "Gmina Testowa",
    nabywca_brak_id: bool = False,
    data_sprzedazy: date | None = None,
    data_wystawienia: date = date(2025, 3, 14),
    termin_platnosci: date | None = date(2025, 4, 14),
) -> bytes:
    """Plik FA(3) v1-0E zgodny ze schemą: dwie pozycje (23% i 8%).

    Ręcznie: 1 szt × 1000.00 = 1000.00 netto / 230.00 VAT,
    2 szt × 100.00 = 200.00 netto / 16.00 VAT — razem
    netto 1200.00, VAT 246.00, brutto 1446.00.
    """
    dane = DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_sprzedazy or data_wystawienia,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=Podmiot(
            nip="" if nabywca_brak_id else nabywca_nip,
            nazwa=nabywca_nazwa,
            adres_l1="ul. Urzędowa 5",
            adres_l2="00-002 Testowo",
            rodzaj_id="brak_id" if nabywca_brak_id else "nip",
        ),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa programistyczna",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="23",
            ),
            PozycjaFaktury(
                nazwa="Szkolenie",
                ilosc=Decimal("2"),
                jm="szt",
                cena_netto=Decimal("100.00"),
                stawka_vat="8",
            ),
        ),
        termin_platnosci=termin_platnosci,
    )
    # `DataWytworzenia` ma w schemie dolna granice 2025-09-01 (moment wejscia
    # FA(3) v1-0E); daty FAKTURY moga byc wczesniejsze — import czyta
    # historie sprzed wejscia wzoru, naglowek wysylki juz nie.
    return buduj_fa3(dane, data_wytworzenia=datetime(2025, 9, 1, 12, 0, 0))


def _przetworzony(xml: bytes, sciezka: str, tekst: str) -> bytes:
    """Plik z jednym elementem przepisanym (reszta bez zmian) — mutacja
    pola pozostaje w granicach schemy, chyba że sam tekst łamie typ."""
    drzewo = etree.fromstring(xml)
    element = drzewo.find(sciezka, _NS)
    assert element is not None, sciezka
    element.text = tekst
    return etree.tostring(drzewo, xml_declaration=True, encoding="utf-8")


def test_czyta_fakture_podstawowa_z_pola_i_liczy_sumy():
    zawartosc = faktura_xml()

    faktura = czytaj_fa3(zawartosc, sciezka_xsd=_XSD)

    assert faktura.numer == "FV/2025/1"
    assert faktura.data_wystawienia == date(2025, 3, 14)
    assert faktura.data_sprzedazy == date(2025, 3, 14)
    assert faktura.sprzedawca_nip == "1122003017"
    assert faktura.nabywca_nip == "1111111111"
    assert faktura.nabywca_nazwa == "Gmina Testowa"
    assert faktura.nabywca_adres == "ul. Urzędowa 5"
    assert faktura.netto == Decimal("1200.00")
    assert faktura.vat == Decimal("246.00")
    assert faktura.brutto == Decimal("1446.00")
    assert faktura.waluta == "PLN"
    assert faktura.termin_platnosci == date(2025, 4, 14)
    assert faktura.liczba_pozycji == 2
    assert faktura.plik_sha256 == hashlib.sha256(zawartosc).hexdigest()


def test_bez_terminu_platnosci_termin_jest_nikt():
    faktura = czytaj_fa3(faktura_xml(termin_platnosci=None), sciezka_xsd=_XSD)
    assert faktura.termin_platnosci is None


def test_data_sprzedazy_inna_niz_wystawienia_idzie_z_pliku():
    """Generator bez P_6, gdy sprzedaż = wystawienie; z P_6 parser czyta
    datę sprzedaży z pliku, nie zgaduje jej z P_1."""
    faktura = czytaj_fa3(faktura_xml(data_sprzedazy=date(2025, 3, 31)), sciezka_xsd=_XSD)
    assert faktura.data_sprzedazy == date(2025, 3, 31)

    drzewo = etree.fromstring(faktura_xml(data_sprzedazy=date(2025, 3, 31)))
    p_6 = drzewo.find("f:Fa/f:P_6", _NS)
    assert p_6 is not None
    p_6.text = "2025-04-30"
    przepisana = czytaj_fa3(
        etree.tostring(drzewo, xml_declaration=True, encoding="utf-8"), sciezka_xsd=_XSD
    )
    assert przepisana.data_sprzedazy == date(2025, 4, 30)


def faktura_z_ratami_xml(numer: str = "FV/2025/1") -> bytes:
    """Plik FA(3) z dwoma różnymi terminami płatności (raty). TerminPlatnosci występuje w schemie wielokrotnie,
    więc plik jest zgodny ze schemą."""
    drzewo = etree.fromstring(faktura_xml(numer, termin_platnosci=date(2025, 4, 14)))
    pierwsza_rata = next(el for el in drzewo.iter() if el.tag.endswith("}TerminPlatnosci"))
    druga_rata = copy.deepcopy(pierwsza_rata)
    next(el for el in druga_rata.iter() if el.tag.endswith("}Termin")).text = "2025-05-14"
    pierwsza_rata.addnext(druga_rata)
    return etree.tostring(drzewo, xml_declaration=True, encoding="utf-8")


def test_kilka_rat_wchodzi_bez_terminu_i_zostawia_liczbe_terminow():
    """FA(3) z dwoma terminami płatności to nie odmowa: import nie wybiera żadnej daty, bo nie zna kwoty raty,
    więc termin zostaje pusty, a liczba terminów idzie do podglądu. Kwoty jak w `faktura_xml`: 1200.00 netto,
    1446.00 brutto. Pojedynczy termin liczy się jako jeden."""
    faktura = czytaj_fa3(faktura_z_ratami_xml(), sciezka_xsd=_XSD)

    assert faktura.termin_platnosci is None
    assert faktura.liczba_terminow_platnosci == 2
    assert faktura.netto == Decimal("1200.00")
    assert faktura.brutto == Decimal("1446.00")
    assert czytaj_fa3(faktura_xml(), sciezka_xsd=_XSD).liczba_terminow_platnosci == 1


def test_korekta_kor_jest_odmowiona():
    xml = _przetworzony(faktura_xml(), "f:Fa/f:RodzajFaktury", "KOR")
    with pytest.raises(NieprawidloweDaneError, match="RodzajFaktury='KOR'"):
        czytaj_fa3(xml, sciezka_xsd=_XSD)


def test_waluta_obca_jest_odmowiona():
    """Rejestr historii jest jednolity pieniężnie: EUR bez przeliczenia nie
    trafia do tego samego rejestru co PLN (decyzja D5 w WYNIK toru)."""
    xml = _przetworzony(faktura_xml(), "f:Fa/f:KodWaluty", "EUR")
    with pytest.raises(NieprawidloweDaneError, match="EUR"):
        czytaj_fa3(xml, sciezka_xsd=_XSD)


def test_plik_poprzedniej_wersji_wzoru_fa2_jest_odmowiony():
    xml = faktura_xml().replace(NS_MAIN.encode(), NS_FA2.encode())
    assert NS_FA2.encode() in xml
    with pytest.raises(NieprawidloweDaneError, match="v1-0E"):
        czytaj_fa3(xml, sciezka_xsd=_XSD)


def test_niespojne_sumy_naglowka_sa_odmowione():
    """P_15 podbity o 100 zł: plik dalej przechodzi schemę (kwota to kwota),
    ale tożsamość P_15 = ΣP_13 + ΣP_14 go wyłapuje."""
    xml = _przetworzony(faktura_xml(), "f:Fa/f:P_15", "1546.00")
    with pytest.raises(NieprawidloweDaneError, match="nie zgadza się"):
        czytaj_fa3(xml, sciezka_xsd=_XSD)


def test_odmowa_dla_zepsutego_xml():
    with pytest.raises(NieprawidloweDaneError, match="nie jest poprawnym XML"):
        czytaj_fa3(b"<faktura-bez-konca", sciezka_xsd=_XSD)


def test_odmowa_dla_pustego_pliku():
    with pytest.raises(NieprawidloweDaneError, match="Plik jest pusty"):
        czytaj_fa3(b"   \n", sciezka_xsd=_XSD)


def test_odmowa_dla_xmlu_spoza_wzoru_faktury():
    with pytest.raises(NieprawidloweDaneError, match="nie jest fakturą FA\\(3\\)"):
        czytaj_fa3(b"<?xml version='1.0'?><inny-dokument/>", sciezka_xsd=_XSD)


def test_brak_wymaganego_elementu_jest_odmowa_zgodnosci_ze_schema():
    """Plik w przestrzeni nazw FA(3) bez wymaganego `Adnotacje` przechodzi czytanie pól
    (parser go nie czyta), więc odrzuca go wyłącznie walidacja XSD. Usunięcie bloku
    `WalidatorXSD` z `czytaj_fa3` czerwieni ten test."""
    drzewo = etree.fromstring(faktura_xml())
    fa = drzewo.find("f:Fa", _NS)
    assert fa.find("f:Adnotacje", _NS) is not None
    fa.remove(fa.find("f:Adnotacje", _NS))
    xml = etree.tostring(drzewo, xml_declaration=True, encoding="utf-8")

    with pytest.raises(NieprawidloweDaneError, match="zgodny ze schemą FA\\(3\\)"):
        czytaj_fa3(xml, sciezka_xsd=_XSD)
