"""Znacznik dowodu bez numeru KSeF w JPK_V7M (C029#2, C031#2): NrKSeF, OFF, BFK albo DI.

Wcześniej generator znał tylko NrKSeF, BFK i OFF, więc RO, WEW i import towarów (art. 33a)
szły jako BFK, a każda faktura offline bez numeru jako OFF. XSD mówi co innego: OFF to tylko
faktura z art. 106nf ust. 1 (awaria), DI to dowód inny niż faktura, BFK to faktura spoza KSeF.

Dane testowe są zmyślone. Każdy przypadek ma wartość policzoną ręcznie z reguły w werdykcie."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m as jpk_v7m
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.rejestr_vat import nabycie
from tests.stare_fikstury import REPO_ROOT
from tests.test_rejestr_vat_nabycie_towarow import (  # noqa: F401 (fikstury bazy: `cfg_i_baza` bierze drugą)
    _faktura,
    cfg_i_baza,
    cfg_i_baza_bez_profilu,
)

_XSD = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_V7M(3)_schemat.xsd"
_NUMER_KSEF = "1234567890-20260901-ABCDEF123456-A1"
_WYBOR = {"NrKSeF", "OFF", "BFK", "DI"}


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD)


def _sprzedaz(lp, dowod, znacznik, *, nr_ksef=None, typ=None):
    return jpk_dane.WierszSprzedazy(
        lp=lp,
        nr_kontrahenta="BRAK",
        nazwa_kontrahenta="Nabywca testowy",
        dowod_sprzedazy=dowod,
        data_wystawienia="2026-11-05",
        data_sprzedazy=None,
        nr_ksef=nr_ksef,
        typ_dokumentu=typ,
        gtu=(),
        tp=False,
        kwoty={"k_19": Decimal("1000.00"), "k_20": Decimal("230.00")},
        znacznik=znacznik,
    )


def _zakup_papierowy() -> jpk_dane.WierszZakupu:
    return jpk_dane.WierszZakupu(
        lp=1,
        nr_dostawcy="5260000005",
        nazwa_dostawcy="Dostawca papierowy",
        dowod_zakupu="PAP/1",
        data_zakupu="2026-11-04",
        data_wplywu=None,
        nr_ksef=None,
        dokument_zakupu=None,
        imp=False,
        srodek_trwaly=False,
        kwoty={"k_42": Decimal("500.00"), "k_43": Decimal("115.00")},
        znacznik="BFK",
    )


def _dokument(sprzedaz, zakup=()) -> bytes:
    dane = jpk_dane.DaneOkresuJPK(
        okres="2026-11",
        sprzedaz=tuple(sprzedaz),
        zakup=tuple(zakup),
        p_39_nadwyzka_z_poprzedniej=Decimal("0"),
    )
    return jpk_v7m.buduj_xml(
        dane,
        nip="1122003017",
        imie="Jan",
        nazwisko="Testowy",
        data_urodzenia=date(1990, 1, 1),
        email="eliczydlo@example.test",
        kod_urzedu="0202",
        data_wytworzenia=datetime(2026, 12, 1, 8, 0, 0),
    )


def _znaczniki(xml: bytes, wiersz: str) -> list[str]:
    """Element wyboru (NrKSeF, OFF, BFK albo DI) każdego wiersza danego rodzaju, po kolei."""
    wynik = []
    for w in etree.fromstring(xml).iter():
        if etree.QName(w).localname != wiersz:
            continue
        wybor = [etree.QName(c).localname for c in w if etree.QName(c).localname in _WYBOR]
        assert len(wybor) == 1, f"wiersz {wiersz} ma {wybor}, a schema chce dokładnie jeden"
        wynik.append(wybor[0])
    return wynik


@pytest.mark.parametrize(
    ("nr_ksef", "off", "przypadek", "oczekiwany"),
    [
        (_NUMER_KSEF, 0, None, None),  # numer KSeF: zapisuje się NrKSeF, znacznik nie jest potrzebny
        (_NUMER_KSEF, 1, "awaria", None),  # awaria, która po czasie dostała numer: nadal NrKSeF
        (None, 1, "awaria", "OFF"),  # art. 106nf ust. 1
        (None, 1, None, "DI"),  # offline24 bez przypadku
        (None, 1, "niedostepnosc", "DI"),  # art. 106nh
        (None, 1, "komunikat", "BFK"),  # art. 106ng: awaria całkowita, faktura spoza KSeF
        (None, 0, None, "BFK"),  # faktura spoza KSeF bez trybu offline
    ],
)
def test_znacznik_sprzedazy_wedlug_trybu(nr_ksef, off, przypadek, oczekiwany):
    wynik = jpk_dane.znacznik_sprzedazy(nr_ksef=nr_ksef, off=off, offline_przypadek=przypadek)
    assert wynik == oczekiwany


@pytest.mark.parametrize(("rodzaj", "oczekiwany"), [("WNT", "BFK"), ("IMP", "DI")])
def test_znacznik_nabycia_import_towarow_to_di(rodzaj, oczekiwany):
    assert jpk_dane.znacznik_nabycia(rodzaj) == oczekiwany


def test_dokument_z_roznymi_dowodami_przechodzi_xsd(walidator):
    """RO i WEW to DI, offline24 bez numeru to DI, awaria to OFF, numer KSeF to NrKSeF,
    a zakup spoza KSeF to BFK. Cały plik ma przejść schemat MF."""
    sprzedaz = [
        _sprzedaz(1, "RO/2026/1", "DI", typ="RO"),
        _sprzedaz(2, "WEW/2026/1", "DI", typ="WEW"),
        _sprzedaz(3, "FV/2026/1", "DI"),
        _sprzedaz(4, "FV/2026/2", "OFF"),
        _sprzedaz(5, "FV/2026/3", None, nr_ksef=_NUMER_KSEF),
    ]
    xml = _dokument(sprzedaz, [_zakup_papierowy()])

    assert walidator.waliduj(xml).ok is True
    assert _znaczniki(xml, "SprzedazWiersz") == ["DI", "DI", "DI", "OFF", "NrKSeF"]
    assert _znaczniki(xml, "ZakupWiersz") == ["BFK"]
    typy = [w.findtext("{*}TypDokumentu") for w in etree.fromstring(xml).iter() if etree.QName(w).localname == "SprzedazWiersz"]
    assert typy[:2] == ["RO", "WEW"]


def test_wiersz_bez_numeru_i_bez_znacznika_odmawia_bez_pliku():
    """Brak numeru KSeF i brak znacznika to brak danych. Generator nie zgaduje OFF ani BFK."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dokument([_sprzedaz(1, "FV/2026/9", None)])
    assert blad.value.kod == "jpk.brak_znacznika_dowodu"
    assert "FV/2026/9" in str(blad.value)


def test_zakup_bez_numeru_dostawcy_odmawia_bez_pliku():
    """XSD wymaga NrDostawcy w ZakupWiersz. Brak numeru to brak danych: generator nie wpisuje
    wypełniacza (ani pustego elementu), tylko odmawia z kodem."""
    zakup = replace(_zakup_papierowy(), nr_dostawcy=None)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dokument([_sprzedaz(1, "FV/2026/9", "DI")], [zakup])
    assert blad.value.kod == "jpk.brak_nr_dostawcy"
    assert "PAP/1" in str(blad.value)


@pytest.mark.parametrize(
    ("dokument", "bfk", "oczekiwany"),
    [
        ("VAT_RR", True, "DI"),  # VAT RR wystawiony poza KSeF: dowód inny niż faktura (tabela MF)
        ("MK", True, "BFK"),
        (None, True, "BFK"),
        (None, False, None),  # bez flagi i bez numeru: odmowa w generatorze, nie zgadywanie
    ],
)
def test_znacznik_zakupu_bez_numeru_ksef(dokument, bfk, oczekiwany):
    assert jpk_dane.znacznik_zakupu(nr_ksef=None, bfk=bfk, dokument_zakupu=dokument) == oczekiwany


@pytest.mark.parametrize(
    ("przypadek", "oczekiwany"),
    [("awaria", "OFF"), ("komunikat", "BFK"), ("niedostepnosc", "DI"), (None, "DI")],
)
def test_wdt_z_faktura_offline_przechodzi_zbierz_i_xml(cfg_i_baza, przypadek, oczekiwany):
    """Dostawa WDT wchodzi do `zbierz` z trybem offline faktury. Wcześniej zapytanie WDT nie
    niesieło `offline_przypadek` i `zbierz` padał (IndexError), więc JPK za taki okres nie
    powstawał. Dowód wywozu przed terminem daje wykazanie 1000 zł w okresie 2026-09."""
    cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn, 1, data="2026-09-15", pozycje=(("0 WDT", "1000.00"),),
        offline=True, offline_przypadek=przypadek
    )
    nabycie.zapisz_dowod(
        conn,
        faktura_sprzedazy_id=faktura,
        rodzaj="WDT",
        data_otrzymania=date(2026, 10, 26),
        dokument="CMR 17/2026",
    )

    dane = jpk_dane.zbierz(conn, "2026-09")
    wdt = [w for w in dane.sprzedaz if "k_21" in w.kwoty]
    assert len(wdt) == 1
    assert wdt[0].kwoty == {"k_21": Decimal("1000.00")}
    assert wdt[0].znacznik == oczekiwany

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
    xml = jpk_v7m.generuj(conn, cfg, "2026-09", data_wytworzenia=datetime(2026, 10, 20, 8, 0, 0)).xml_bytes
    assert WalidatorXSD(_XSD).waliduj(xml).ok is True
    assert _znaczniki(xml, "SprzedazWiersz") == [oczekiwany]


def test_dosylka_po_zaksiegowaniu_daje_nr_ksef_z_faktury_nie_z_rejestru(cfg_i_baza):
    """Faktura offline zaksięgowana bez numeru, potem dosłana (`ksef dosylka`): numer zapisuje
    się tylko w `faktura_sprzedazy`, kopia w rejestrze zostaje pusta. JPK bierze numer z faktury,
    więc wiersz niesie NrKSeF, a nie oznaczenie DI."""
    cfg, conn = cfg_i_baza
    numer = "1122003017-20260915-ABCDEF-123456-01"
    faktura = _faktura(
        conn, 2, data="2026-09-15", pozycje=(("23", "1000.00"),), offline_przypadek="awaria"
    )
    assert conn.execute(
        "SELECT nr_ksef FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura,)
    ).fetchone()[0] is None
    # Tak zapisuje dosyłkę `ksef/dosylka.py`: status i numer w fakturze, rejestr bez zmian.
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', nr_ksef = ? WHERE id = ?", (numer, faktura)
    )
    conn.commit()

    dane = jpk_dane.zbierz(conn, "2026-09")
    wiersz = next(w for w in dane.sprzedaz if "k_19" in w.kwoty)
    assert wiersz.nr_ksef == numer
    assert wiersz.znacznik is None

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
    xml = jpk_v7m.generuj(conn, cfg, "2026-09", data_wytworzenia=datetime(2026, 10, 20, 8, 0, 0)).xml_bytes
    assert WalidatorXSD(_XSD).waliduj(xml).ok is True
    numery = [e.text for e in etree.fromstring(xml).iter() if etree.QName(e).localname == "NrKSeF"]
    assert numery == [numer]
    assert _znaczniki(xml, "SprzedazWiersz") == ["NrKSeF"]
