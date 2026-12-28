"""Dowód, że wszystkie cztery schemy XSD używane w programie ładują się i
walidują CAŁKOWICIE OFFLINE — bez jednego wyjścia w sieć — mimo że same
schemy (i ich zależności) deklarują `xsd:import`/`xsd:include` na adresy
`http://crd.gov.pl/...`.

Defekt, który ten test ma trwale zablokować: `WalidatorXSD` (a pod spodem
sam `xmlschema`) rozwiązywał te importy przez prawdziwe HTTP. Bez
internetu nie dało się zwalidować dokumentu przed wysyłką do urzędu, a
awaria serwera MF zapalała cały zestaw testów walidacji XSD na czerwono.
Naprawa jest w `eliczydlo/core/xsd.py`: `uri_mapper=` przekazywany do
`xmlschema.XMLSchema` — pełne uzasadnienie wyboru `uri_mapper=`
zamiast `locations=`/`base_url=` (z DOWODEM, że `locations=` nie
wystarcza dla łańcucha `xsd:include`) jest w
`eliczydlo/core/schematy_xsd/README.md`.

Sieć blokowana DETERMINISTYCZNIE w dwóch miejscach jednocześnie:
  * `urllib.request.urlopen` — ogólna warstwa stdlib,
  * `xmlschema.resources.xml_resource.urlopen` — to jest REALNA nazwa,
    której `xmlschema` faktycznie używa przy pobieraniu każdego zasobu
    (główna schema, `xsd:import`, `xsd:include`): moduł robi
    `from urllib.request import urlopen`, więc ta referencja w jego
    przestrzeni nazw już wskazuje na oryginalną funkcję w chwili importu
    — podmiana samego `urllib.request.urlopen` PO fakcie by tego miejsca
    nie dotknęła. Zweryfikowane ręcznie przed napisaniem tego testu
    (bez podmiany tej drugiej referencji naprawiony `xsd.py` i tak by
    przeszedł test bez zarzutu, bo sam nigdy nie strzela w sieć — ale
    test miałby dziurę: nie wykrywałby regresji, w której ktoś dodał NOWY,
    nieprzechwycony przez `uri_mapper` import).

Blokada jest selektywna: rzuca `urllib.error.URLError` (prawdziwy
podtyp `OSError`, dokładnie jak przy realnej awarii sieci) dla KAŻDEGO
adresu `http://`/`https://`, a `file://` przepuszcza bez zmian — inaczej
nawet poprawnie zmapowany lokalny plik nie dałby się wczytać. Ten test MA
PADAĆ, gdyby ktoś przywrócił zdalny import: przy nieprzechwyconej próbie
sieciowej `WalidatorXSD` rzuci `URLError` zamiast się zbudować.

Zakres (a)/(b)/(c) na schemę:
  * FA(3), JPK_V7M(3), UPO v4-3 — (a) ładuje się, (b) waliduje poprawny
    dokument, (c) odrzuca zepsuty. Dla FA(3)/V7M poprawny dokument budują
    prawdziwe generatory produkcyjne (`faktury.fa3.buduj_fa3`,
    `jpk.v7m.buduj_xml`) — ten sam wzorzec co w `test_faktury_fa3.py` /
    `test_jpk_v7m.py`. Dla UPO — nie ma generatora w tym programie (UPO
    przychodzi Z ZEWNĄTRZ, z bramki KSeF), więc dokument jest ręcznie
    sklecony wprost wg schemy (wzorce `TNip`/`TNumerReferencyjny`/
    `TSkrotDokumentu` itd. z `upo-v4-3.xsd`).
  * JPK_PKPiR(3) — TYLKO (a)+(c). Generator PKPiR jeszcze nie istnieje w
    programie, a ręczne sklecenie poprawnego
    dokumentu wymaga doboru wielu wzajemnie zależnych typów zaimportowa-
    nych/dołączonych z `StrukturyDanych`/`ElementarneTypyDanych`/
    `KodyUrzedowSkarbowych` (m.in. `etd:TIdentyfikatorOsobyFizycznej2`,
    `kus:TKodUS`) bez wsparcia żadnego buildera domenowego —
    nieproporcjonalny koszt wobec celu TEGO testu (dowiedzenie, że
    rozwiązywanie importów/include'ów działa offline), skoro (a) już
    dowodzi, że CAŁY graf zależności PKPiR (JPK_PKPiR(3).xsd ->
    StrukturyDanych_v10-0E -> ElementarneTypyDanych_v10-0E ->
    KodyKrajow_v10-0E, plus KodyUrzedowSkarbowych_v8-0E) ładuje się bez
    sieci — to jest dokładnie ten sam mechanizm (`uri_mapper`), który
    (b) ćwiczy na pozostałych trzech schemach."""

from __future__ import annotations

import urllib.error
import urllib.request
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import xmlschema
import xmlschema.resources.xml_resource as xmlschema_xml_resource

from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core import xsd as xsd_modul
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.jpk.dane import DaneOkresuJPK
from eliczydlo.jpk.v7m import buduj_xml as buduj_v7m_xml

XSD_DIR = SCHEMATY_XSD_DOMYSLNE


@pytest.fixture(autouse=True)
def zablokuj_siec(monkeypatch):
    """Podmienia `urlopen` wszędzie tam, gdzie realnie jest wołany — patrz
    uzasadnienie w docstringu modułu. Każde `http(s)://` rzuca
    `URLError`; `file://` (lokalna rezolucja przez `uri_mapper`) przechodzi
    bez zmian."""
    # Schemat zbudowany wcześniej w tym samym procesie nie dotyka już sieci, więc dowód offline by był pusty.
    xsd_modul._schema.cache_clear()
    prawdziwy_urlopen = xmlschema_xml_resource.urlopen

    def zablokowany(url, *args, **kwargs):
        cel = url.full_url if isinstance(url, urllib.request.Request) else url
        if isinstance(cel, str) and cel.startswith(("http://", "https://")):
            raise urllib.error.URLError(f"SIEĆ ZABLOKOWANA W TEŚCIE: {cel}")
        return prawdziwy_urlopen(url, *args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", zablokowany)
    monkeypatch.setattr(xmlschema_xml_resource, "urlopen", zablokowany)


def _sciezka(nazwa: str) -> Path:
    plik = XSD_DIR / nazwa
    assert plik.is_file(), f"Brak pliku {plik} — patrz {XSD_DIR / 'README.md'}"
    return plik


# --- FA(3) --------------------------------------------------------------

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip="1111111111",
    nazwa="Gmina Testowa",
    adres_l1="ul. Urzędowa 5",
    adres_l2="00-002 Testowo",
)


def test_fa3_laduje_sie_offline():
    WalidatorXSD(_sciezka("schemat_FA(3)_v1-0E.xsd"))


def test_fa3_waliduje_poprawny_dokument_offline():
    walidator = WalidatorXSD(_sciezka("schemat_FA(3)_v1-0E.xsd"))
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/OFFLINE",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa testowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("100.00"),
                stawka_vat="zw",
            ),
        ),
    )
    xml = buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0))
    wynik = walidator.waliduj(xml)
    assert wynik.ok, wynik.bledy


def test_fa3_odrzuca_zepsuty_dokument_offline():
    walidator = WalidatorXSD(_sciezka("schemat_FA(3)_v1-0E.xsd"))
    with pytest.raises(xmlschema.XMLSchemaValidationError):
        walidator.waliduj_lub_wyjatek(b'<Faktura xmlns="urn:cos:innego"><Zle/></Faktura>')


# --- JPK_V7M(3) -----------------------------------------------------------


def test_v7m_laduje_sie_offline():
    WalidatorXSD(_sciezka("JPK_V7M(3)_schemat.xsd"))


def test_v7m_waliduje_poprawny_dokument_offline():
    walidator = WalidatorXSD(_sciezka("JPK_V7M(3)_schemat.xsd"))
    dane = DaneOkresuJPK(
        okres="2026-10", sprzedaz=(), zakup=(), p_39_nadwyzka_z_poprzedniej=Decimal("0")
    )
    xml = buduj_v7m_xml(
        dane,
        nip="1122003017",
        imie="Jan",
        nazwisko="Kowalski",
        data_urodzenia=date(1990, 1, 1),
        email="test@example.com",
        kod_urzedu="0202",
        data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0),
    )
    wynik = walidator.waliduj(xml)
    assert wynik.ok, wynik.bledy


def test_v7m_odrzuca_zepsuty_dokument_offline():
    walidator = WalidatorXSD(_sciezka("JPK_V7M(3)_schemat.xsd"))
    with pytest.raises(xmlschema.XMLSchemaValidationError):
        walidator.waliduj_lub_wyjatek(b'<JPK xmlns="http://crd.gov.pl/wzor/2025/12/19/14090/"></JPK>')


# --- UPO v4-3 --------------------------------------------------------------
#
# UPO nie ma generatora w tym programie (to dokument PRZYCHODZĄCY z
# bramki KSeF, program go tylko odbiera i waliduje) — dokument sklecony
# ręcznie wprost wg wzorców regex ze schemy (TNip, TNumerReferencyjny,
# TSkrotDokumentu — 44 znaki, NumerKSeFDokumentu).

_UPO_POPRAWNY = """<?xml version="1.0" encoding="UTF-8"?>
<Potwierdzenie xmlns="http://upo.schematy.mf.gov.pl/KSeF/v4-3">
    <NazwaPodmiotuPrzyjmujacego>Ministerstwo Finansów</NazwaPodmiotuPrzyjmujacego>
    <NumerReferencyjnySesji>20260825-AB-1234567890-ABCDEF0123-FF</NumerReferencyjnySesji>
    <Uwierzytelnienie>
        <IdKontekstu>
            <Nip>1122003017</Nip>
        </IdKontekstu>
        <NumerReferencyjnyTokenaKSeF>20260825-AB-2234567890-ABCDEF0124-FE</NumerReferencyjnyTokenaKSeF>
    </Uwierzytelnienie>
    <NazwaStrukturyLogicznej>schemat_FA(3)_v1-0E.xsd</NazwaStrukturyLogicznej>
    <KodFormularza>FA</KodFormularza>
    <Dokument>
        <NipSprzedawcy>1122003017</NipSprzedawcy>
        <NumerKSeFDokumentu>1122003017-20260825-ABCDEF-012345-FF</NumerKSeFDokumentu>
        <NumerFaktury>FV/2026/1</NumerFaktury>
        <DataWystawieniaFaktury>2026-08-25</DataWystawieniaFaktury>
        <DataPrzeslaniaDokumentu>2026-08-25T10:00:00Z</DataPrzeslaniaDokumentu>
        <DataNadaniaNumeruKSeF>2026-08-25T10:05:00Z</DataNadaniaNumeruKSeF>
        <SkrotDokumentu>XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX</SkrotDokumentu>
        <TrybWysylki>Online</TrybWysylki>
    </Dokument>
</Potwierdzenie>
"""

# Celowo zepsuty: `NazwaPodmiotuPrzyjmujacego` ma atrybut `fixed=` w
# schemie (musi być dosłownie "Ministerstwo Finansów") — każda inna
# treść jest z definicji niepoprawna.
_UPO_ZEPSUTY = _UPO_POPRAWNY.replace(
    "<NazwaPodmiotuPrzyjmujacego>Ministerstwo Finansów</NazwaPodmiotuPrzyjmujacego>",
    "<NazwaPodmiotuPrzyjmujacego>Cos innego</NazwaPodmiotuPrzyjmujacego>",
)
assert _UPO_ZEPSUTY != _UPO_POPRAWNY


def test_upo_laduje_sie_offline():
    WalidatorXSD(_sciezka("upo-v4-3.xsd"))


def test_upo_waliduje_poprawny_dokument_offline():
    walidator = WalidatorXSD(_sciezka("upo-v4-3.xsd"))
    wynik = walidator.waliduj(_UPO_POPRAWNY)
    assert wynik.ok, wynik.bledy


def test_upo_odrzuca_zepsuty_dokument_offline():
    walidator = WalidatorXSD(_sciezka("upo-v4-3.xsd"))
    with pytest.raises(xmlschema.XMLSchemaValidationError):
        walidator.waliduj_lub_wyjatek(_UPO_ZEPSUTY)


# --- JPK_PKPiR(3) -----------------------------------------------------
#
# Tylko (a)+(c) — patrz uzasadnienie w docstringu modułu (brak generatora
# produkcyjnego, nieukończony).


def test_pkpir_laduje_sie_offline():
    """(a) — dowodzi, że CAŁY łańcuch zależności PKPiR (import
    StrukturyDanych_v10-0E -> include ElementarneTypyDanych_v10-0E ->
    include KodyKrajow_v10-0E, plus import KodyUrzedowSkarbowych_v8-0E)
    rozwiązuje się lokalnie, offline."""
    WalidatorXSD(_sciezka("JPK_PKPiR(3).xsd"))


def test_pkpir_odrzuca_zepsuty_dokument_offline():
    """(c) — pusty `<JPK>` bez żadnego z wymaganych elementów potomnych
    (Naglowek/Podmiot1/PKPIRInfo/PKPIRCtrl) jest z definicji niepoprawny."""
    walidator = WalidatorXSD(_sciezka("JPK_PKPiR(3).xsd"))
    with pytest.raises(xmlschema.XMLSchemaValidationError):
        walidator.waliduj_lub_wyjatek(
            b'<JPK xmlns="http://jpk.mf.gov.pl/wzor/2024/10/30/10302/"></JPK>'
        )


# --- JPK_ST(1) --------------------------------------------------------
#
# Schema dołożona. Importuje dokładnie te same dwie
# schemy pomocnicze co JPK_PKPiR(3) — więc gdyby rezolucja lokalna
# przestała działać, oba zestawy testów padłyby razem. Trzymane osobno
# mimo to: `uri_mapper` dopasowuje pliki po nazwie z URL-a, a nie po
# tym, kto o nie prosi, i akurat ten mechanizm łatwo zepsuć w sposób
# działający dla jednej schemy, a nie dla drugiej.


def test_st_laduje_sie_offline():
    """(a) — cały graf zależności JPK_ST(1) rozwiązuje się lokalnie."""
    WalidatorXSD(_sciezka("JPK_ST(1)_v1-2.xsd"))


def test_st_odrzuca_zepsuty_dokument_offline():
    """(c) — pusty `<JPK>` bez Naglowka i Podmiot1 jest niepoprawny."""
    walidator = WalidatorXSD(_sciezka("JPK_ST(1)_v1-2.xsd"))
    with pytest.raises(xmlschema.XMLSchemaValidationError):
        walidator.waliduj_lub_wyjatek(
            b'<JPK xmlns="http://jpk.mf.gov.pl/wzor/2024/11/26/11262/"></JPK>'
        )
