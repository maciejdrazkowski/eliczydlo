"""Testy `faktury.odtworz` — odtworzenie `DaneFaktury` z zapisanego XML
FA(3) plus straż round-trip (`sprawdz_odtworzenie`).

Kluczowy dowód, którego te testy pilnują: `sprawdz_odtworzenie` MUSI
odmówić (wyjątek), gdy odtworzenie nie odbudowuje oryginału bajt w bajt —
"prawie to samo" nie jest dopuszczalnym wynikiem, bo ten PDF idzie do
kontrahenta (patrz docstring modułu pod testem). Test odmowy psuje
odtworzone dane celowo (błędna flaga załącznika 15), nie mockuje
`buduj_fa3` — to jest dowód, że straż DZIAŁA, a nie tylko istnieje."""

from __future__ import annotations

import copy
import sqlite3
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.core import db
from eliczydlo.bledy import FakturyError
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, KursNbp, Podmiot, PozycjaFaktury
from eliczydlo.faktury.odtworz import (
    ZaplataXml,
    ZakupXmlError,
    WieleTerminowError,
    dane_z_fa3,
    korygowane_zakupu_z_xml,
    nr_ksef_korygowanych_zakupu,
    odpowiedz_p16_zakupu,
    odtworz_z_bazy,
    sprawdz_odtworzenie,
    termin_platnosci_z_xml,
    termin_platnosci_zakupu_z_xml,
    wymagaj_xml_zakupu_z_ksef,
    zaplaty_zakupu_z_xml,
)
from eliczydlo.oss.model import OssPozycja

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
_WYTWORZENIE = datetime(2026, 8, 25, 12, 0, 0)

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()

def test_round_trip_wiele_pozycji_kilka_stawek_vat():
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/1",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 20),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa='Usługa budowlana & "specjalna" <test>',
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("20000.00"),
                stawka_vat="23",
                zalacznik_15=True,
            ),
            PozycjaFaktury(
                nazwa="Materiały",
                ilosc=Decimal("10"),
                jm="szt",
                cena_netto=Decimal("50.00"),
                stawka_vat="8",
                zalacznik_15=False,
            ),
            PozycjaFaktury(
                nazwa="Usługa dodatkowa",
                ilosc=Decimal("2.5"),
                jm="godz",
                cena_netto=Decimal("120.00"),
                stawka_vat="5",
                zalacznik_15=False,
            ),
            PozycjaFaktury(
                nazwa="Eksport towaru krajowego 0%",
                ilosc=Decimal("3"),
                jm="szt",
                cena_netto=Decimal("999.99"),
                stawka_vat="0",
                zalacznik_15=False,
            ),
        ),
        termin_platnosci=date(2026, 9, 24),
        usluga_budowlana=True,
    )
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)

    odtworzone = dane_z_fa3(
        xml,
        zalacznik_15_wierszy=(True, False, False, False),
        usluga_budowlana=True,
    )

    # sprawdz_odtworzenie nie rzuca -> XML odbudowany bajt w bajt.
    sprawdz_odtworzenie(odtworzone, xml)

    assert odtworzone == dane
    assert buduj_fa3(odtworzone, data_wytworzenia=_WYTWORZENIE) == xml

def test_round_trip_zwolniony_113():
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/2",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa zwolniona",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1500.00"),
                stawka_vat="zw",
            ),
        ),
    )
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)

    odtworzone = dane_z_fa3(xml, zalacznik_15_wierszy=(False,), usluga_budowlana=False)

    sprawdz_odtworzenie(odtworzone, xml)
    assert odtworzone == dane
    assert odtworzone.tryb_vat == "zwolniony_113"

def test_round_trip_z_terminem_platnosci_i_bez():
    wspolne = dict(
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="zw",
            ),
        ),
    )

    dane_z_terminem = DaneFaktury(jst=False, gv=False, numer="FV/2026/3", termin_platnosci=date(2026, 9, 24), **wspolne)
    xml_z_terminem = buduj_fa3(dane_z_terminem, data_wytworzenia=_WYTWORZENIE)
    odtworzone_z_terminem = dane_z_fa3(
        xml_z_terminem, zalacznik_15_wierszy=(False,), usluga_budowlana=False
    )
    sprawdz_odtworzenie(odtworzone_z_terminem, xml_z_terminem)
    assert odtworzone_z_terminem.termin_platnosci == date(2026, 9, 24)

    dane_bez_terminu = DaneFaktury(jst=False, gv=False, numer="FV/2026/4", **wspolne)
    xml_bez_terminu = buduj_fa3(dane_bez_terminu, data_wytworzenia=_WYTWORZENIE)
    odtworzone_bez_terminu = dane_z_fa3(
        xml_bez_terminu, zalacznik_15_wierszy=(False,), usluga_budowlana=False
    )
    sprawdz_odtworzenie(odtworzone_bez_terminu, xml_bez_terminu)
    assert odtworzone_bez_terminu.termin_platnosci is None


# Liczby ręcznie: faktura SME na 5 000,00 zł netto, zwolnienie w DE z numerem EX PL123456EX.
# Nabywca z NIP, bo dane testowe są fikcyjne; kraj SME idzie wyłącznie z P_19C.
_SME_SPRZEDAWCA = Podmiot(
    nip="1122003017", nazwa="Testowa Sp.", adres_l1="ul. A 1", adres_l2="00-001 Warszawa"
)
_SME_NABYWCA = Podmiot(nip="1111111111", nazwa="Nabywca", adres_l1="ul. B 2", adres_l2="00-002 B")


def _faktura_sme(**zmiany) -> DaneFaktury:
    dane = dict(
        numer="FV/2027/1",
        data_wystawienia=date(2027, 3, 10),
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SME_SPRZEDAWCA,
        nabywca=_SME_NABYWCA,
        tryb_vat="zwolniony_113",
        zwolnienie_sme_kraj="DE",
        zwolnienie_sme_ex="PL123456EX",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usluga", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("5000.00"), stawka_vat="zw"
            ),
        ),
    )
    dane.update(zmiany)
    return DaneFaktury(jst=False, gv=False, **dane)


def test_round_trip_zwolnienie_sme_odtwarza_kraj_i_numer_ex_z_p_19c():
    dane = _faktura_sme()
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)
    # P_19C niesie podstawę, numer EX i państwo; bez P_19A (inna podstawa niż krajowa).
    assert "numer EX PL123456EX, państwo DE".encode("utf-8") in xml
    assert b"<P_19A>" not in xml

    odtworzone = dane_z_fa3(xml, zalacznik_15_wierszy=(False,), usluga_budowlana=False)

    sprawdz_odtworzenie(odtworzone, xml)
    assert odtworzone == dane
    assert odtworzone.zwolnienie_sme_kraj == "DE"
    assert odtworzone.zwolnienie_sme_ex == "PL123456EX"


def test_p_19c_w_obcym_ksztalcie_odmawia_odtworzenia():
    xml = buduj_fa3(_faktura_sme(), data_wytworzenia=_WYTWORZENIE)
    uszkodzony = xml.replace(b"numer EX PL123456EX", b"numer EX 123")
    assert uszkodzony != xml

    with pytest.raises(ValueError, match="P_19C"):
        dane_z_fa3(uszkodzony, zalacznik_15_wierszy=(False,), usluga_budowlana=False)

def test_round_trip_pozycja_zalacznika_15_powyzej_progu_mpp_p18a_1():
    """Próg MPP: 15000 zł BRUTTO — pozycja poniżej testu wcześniej (kilka
    stawek) daje P_18A="1"; tu osobno sprawdzamy sam mechanizm P_18A="1"
    faktury jednopozycyjnej z załącznika 15 powyżej progu."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/5",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Laptop z załącznika 15",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("20000.00"),
                stawka_vat="23",
                zalacznik_15=True,
            ),
        ),
    )
    assert dane.czy_mpp_obowiazkowy is True
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)
    assert b"<P_18A>1</P_18A>" in xml

    odtworzone = dane_z_fa3(xml, zalacznik_15_wierszy=(True,), usluga_budowlana=False)
    sprawdz_odtworzenie(odtworzone, xml)
    assert odtworzone.pozycje[0].zalacznik_15 is True
    assert odtworzone.czy_mpp_obowiazkowy is True

def test_sprawdz_odtworzenie_odmawia_gdy_flaga_zalacznika_15_bledna():
    """Dowód, że straż DZIAŁA: ta sama faktura co w teście powyżej (P_18A
    zależy od zalacznik_15), ale `dane_z_fa3` dostaje BŁĘDNĄ flagę
    (False zamiast True) — `sprawdz_odtworzenie` MUSI to złapać, bo
    inaczej odtworzony PDF pokazywałby zwykły VAT bez adnotacji o MPP."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/6",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Laptop z załącznika 15",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("20000.00"),
                stawka_vat="23",
                zalacznik_15=True,
            ),
        ),
    )
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)

    odtworzone_zle = dane_z_fa3(xml, zalacznik_15_wierszy=(False,), usluga_budowlana=False)

    with pytest.raises(FakturyError, match="P_18A"):
        sprawdz_odtworzenie(odtworzone_zle, xml)

def test_nabywca_z_brakid_odtwarza_sie_jako_brak_id_bajt_w_bajt():
    """Nabywca krajowy bez NIP niesie w FA(3) `BrakID` zamiast `NIP`. Odtworzenie daje
    rodzaj `brak_id` i pusty NIP, więc ponowne złożenie XML daje ten sam dokument
    bajt w bajt. Sprzedawca bez NIP to dalej błąd dokumentu."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/9",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="zw",
            ),
        ),
    )
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)
    assert xml.count(b"<NIP>1111111111</NIP>") == 1
    bez_nip = xml.replace(b"<NIP>1111111111</NIP>", b"<BrakID>1</BrakID>")

    odtworzone = dane_z_fa3(bez_nip, zalacznik_15_wierszy=(False,), usluga_budowlana=False)

    assert odtworzone.nabywca.nip == ""
    assert odtworzone.nabywca.rodzaj_id == "brak_id"
    sprawdz_odtworzenie(odtworzone, bez_nip)

    sprzedawca_bez_nip = xml.replace(b"<NIP>1122003017</NIP>", b"<BrakID>1</BrakID>")
    assert sprzedawca_bez_nip != xml
    with pytest.raises(ValueError, match="f:NIP"):
        dane_z_fa3(sprzedawca_bez_nip, zalacznik_15_wierszy=(False,), usluga_budowlana=False)


def _dane_oss_konsument_de() -> DaneFaktury:
    """Sprzedaż OSS w PLN: 100,00 zł netto dla konsumenta z Niemiec (BrakID, KodKraju DE). Stawka
    państwa 19 % jest w `P_12_XII`, a w Polsce nie ma VAT (np I, wsto). Kwota i stawka wzięte z opisu
    sprzedaży, bez przeliczania."""
    return DaneFaktury(
        jst=False,
        gv=False,
        numer="FV/2027/1",
        data_wystawienia=date(2027, 3, 15),
        data_sprzedazy=date(2027, 3, 15),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=Podmiot(
            nip="",
            nazwa="Konsument",
            adres_l1="Hauptstrasse 1",
            adres_l2="10115 Berlin",
            kod_kraju="DE",
            rodzaj_id="brak_id",
        ),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("100.00"),
                stawka_vat="np I",
                oss=OssPozycja("wsto", Decimal("19"), "DE: 19 %"),
            ),
        ),
        nabywca_rozlicza_podatek=False,
    )


def test_konsument_z_ue_przy_sprzedazy_oss_odtwarza_sie_bajt_w_bajt():
    """Nabywca bez NIP z UE przy sprzedaży OSS niesie w FA(3) `BrakID` i kod kraju DE. Oznaczenie OSS jest
    w bazie (`oss_wierszy`), więc odtworzenie dać ten sam dokument bajt w bajt. Bez poprawki odtworzenie
    rzucało `ValueError`, bo BrakID był dopuszczony tylko dla kraju PL, i PDF takiej faktury nie dawał się odbudować."""
    dane = _dane_oss_konsument_de()
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)
    assert b"<BrakID>1</BrakID>" in xml
    oss = (dane.pozycje[0].oss,)

    odtworzone = dane_z_fa3(xml, zalacznik_15_wierszy=(False,), usluga_budowlana=False, oss_wierszy=oss)

    assert odtworzone.nabywca.rodzaj_id == "brak_id"
    assert odtworzone.nabywca.kod_kraju == "DE"
    assert odtworzone.pozycje[0].oss == OssPozycja("wsto", Decimal("19"), "DE: 19 %")
    sprawdz_odtworzenie(odtworzone, xml)


def test_brakid_z_ue_bez_sprzedazy_oss_i_sprzedaz_oss_w_walucie_odmawiaja():
    """Konsument z UE bez oznaczenia OSS nie ma prawa do odtworzenia z BrakID (to nie jest sprzedaż OSS). Sprzedaż
    OSS w walucie obcej niesie `KursWaluty` na wierszu, a program nie odtwarza waluty ani kursu z XML: odmowa, nie PDF
    bez kursu."""
    dane = _dane_oss_konsument_de()
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)

    with pytest.raises(ValueError, match="krajowy BrakID"):
        dane_z_fa3(xml, zalacznik_15_wierszy=(False,), usluga_budowlana=False)

    z_kursem = xml.replace(b"</P_12_XII>", b"</P_12_XII><KursWaluty>4.30</KursWaluty>")
    assert z_kursem != xml
    with pytest.raises(ValueError, match="KursWaluty"):
        dane_z_fa3(
            z_kursem,
            zalacznik_15_wierszy=(False,),
            usluga_budowlana=False,
            oss_wierszy=(dane.pozycje[0].oss,),
        )


def test_dane_z_fa3_odmawia_gdy_liczba_flag_zalacznika_15_sie_nie_zgadza():
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/7",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("100.00"),
                stawka_vat="zw",
            ),
        ),
    )
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)

    with pytest.raises(ValueError, match="zalacznik_15_wierszy"):
        dane_z_fa3(xml, zalacznik_15_wierszy=(), usluga_budowlana=False)

def test_odtworz_z_bazy_czyta_xml_i_flagi_z_bazy(conn, tmp_path):
    """Zapisuje wiersz `faktura_sprzedazy`/`pozycja_faktury_sprzedazy` i
    prawdziwy XML na dysku — dokładnie to, co zostawia
    `faktury.wystaw.wystaw` — i sprawdza, że `odtworz_z_bazy` składa z
    tego to samo `DaneFaktury`, które wygenerowało oryginalny XML."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/8",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa budowlana",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="zw",
                zalacznik_15=True,
            ),
            PozycjaFaktury(
                nazwa="Materiały",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("500.00"),
                stawka_vat="zw",
                zalacznik_15=False,
            ),
        ),
        usluga_budowlana=True,
    )
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)
    sciezka_xml = tmp_path / "FV_2026_8.xml"
    sciezka_xml.write_bytes(xml)

    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, sprzedawca_nip, nabywca_nip, nabywca_nazwa,
            nabywca_adres, tryb_vat, sciezka_xml, usluga_budowlana
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "FV/2026/8", 2026, 8, "1122003017", "1111111111", "Gmina Testowa",
            "ul. Urzędowa 5, 00-002 Testowo", "zwolniony_113", str(sciezka_xml), 1,
        ),
    )
    faktura_id = conn.execute(
        "SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/8'"
    ).fetchone()[0]
    for lp, pozycja in enumerate(dane.pozycje, start=1):
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                faktura_id, lp, pozycja.nazwa, str(pozycja.ilosc), pozycja.jm,
                str(pozycja.cena_netto), str(pozycja.wartosc_netto), pozycja.stawka_vat,
                str(pozycja.kwota_vat(dane.data_sprzedazy)),
                str(pozycja.wartosc_brutto(dane.data_sprzedazy)),
                1 if pozycja.zalacznik_15 else 0,
            ),
        )
    conn.commit()

    odtworzone = odtworz_z_bazy(conn, faktura_id)

    assert odtworzone == dane
    sprawdz_odtworzenie(odtworzone, xml)

def test_odtworz_z_bazy_bierze_walute_i_kursy_z_kolumn(conn, tmp_path):
    """WDT do nabywcy z UE w EUR. XML niesie `KodWaluty` i `KursWaluty` na wierszu, ale nie tabelę NBP ani datę
    publikacji, więc walutę i oba kursy odtwarza się z kolumn faktury (migracja 0065). Brak kursu VAT w bazie to
    odmowa z powodem, a nie kurs domyślny. Ręcznie: 1000 EUR przy kursie VAT 4,2500 to 4250,00 zł, przy kursie
    KPiR 4,2600 to 4260,00 zł."""
    kurs_vat = KursNbp(waluta="EUR", kurs=Decimal("4.2500"), tabela="171/A/NBP/2026", data_publikacji=date(2026, 8, 24))
    kurs_pit = KursNbp(waluta="EUR", kurs=Decimal("4.2600"), tabela="172/A/NBP/2026", data_publikacji=date(2026, 8, 24))
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/8",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=Podmiot(
            nip="123456789", nazwa="Muster GmbH", adres_l1="Hauptstr. 1", adres_l2="10115 Berlin",
            kod_kraju="DE", rodzaj_id="vat_ue",
        ),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Towar", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="0 WDT",
            ),
        ),
        waluta="EUR",
        kurs=kurs_vat,
        kurs_pit=kurs_pit,
    )
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)
    sciezka_xml = tmp_path / "FV_2026_8.xml"
    sciezka_xml.write_bytes(xml)

    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, sprzedawca_nip, nabywca_nip, nabywca_nazwa,
            nabywca_adres, tryb_vat, sciezka_xml, usluga_budowlana,
            waluta, kurs_nbp, tabela_nbp, data_publikacji_kursu,
            kurs_pit_nbp, tabela_pit_nbp, data_publikacji_pit_kursu,
            nabywca_kod_kraju, nabywca_rodzaj_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "FV/2026/8", 2026, 8, "1122003017", "123456789", "Muster GmbH",
            "Hauptstr. 1, 10115 Berlin", "vat", str(sciezka_xml), 0,
            "EUR", "4.2500", "171/A/NBP/2026", "2026-08-24",
            "4.2600", "172/A/NBP/2026", "2026-08-24",
            "DE", "vat_ue",
        ),
    )
    faktura_id = conn.execute(
        "SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/8'"
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15
        ) VALUES (?, 1, 'Towar', '1', 'szt', '1000.00', '1000.00', '0 WDT', '0.00', '1000.00', 0)
        """,
        (faktura_id,),
    )
    conn.commit()

    odtworzone = odtworz_z_bazy(conn, faktura_id)

    assert (odtworzone.waluta, odtworzone.kurs, odtworzone.kurs_pit) == ("EUR", kurs_vat, kurs_pit)
    assert odtworzone.netto_pln == Decimal("4250.00")
    assert odtworzone.netto_pln_kpir == Decimal("4260.00")
    sprawdz_odtworzenie(odtworzone, xml)

    conn.execute("UPDATE faktura_sprzedazy SET kurs_nbp = NULL WHERE id = ?", (faktura_id,))
    conn.commit()
    with pytest.raises(ValueError, match="nie ma w bazie kursu NBP do VAT"):
        odtworz_z_bazy(conn, faktura_id)


def _dane_do_xml(numer: str, termin: date | None) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zw",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="zw",
            ),
        ),
        termin_platnosci=termin,
    )

def _wstaw_zakup(conn: sqlite3.Connection, *, zrodlo: str, sciezka_xml: str) -> int:
    """Zakup 1000,00 + 230,00 zł. `zrodlo` = 'ksef' z pustym albo wskazanym plikiem, albo 'poza_ksef' z pustą ścieżką."""
    nr_ksef = "9999999999-20260905-ABCDEF123456-A1" if zrodlo == "ksef" else "POZA-KSEF/DE1/F-9"
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd,
            zrodlo
        ) VALUES (?, 'F/9', '1112223344', 'Dostawca', '1122003017',
                  '2026-09-10', '2026-09-10', '2026-09-10', '2026-09-10',
                  '1000.00', '230.00', '1230.00', 'PLN', ?, 'ok', ?)
        """,
        (nr_ksef, sciezka_xml, zrodlo),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _xml_zakupu_z_terminem_i_zaplata(termin: date, zaplacono: str | None) -> bytes:
    """FA(3) zakupu z terminem płatności i, gdy `zaplacono` jest podane, z `Zaplacono`/`DataZaplaty`."""
    xml = etree.fromstring(buduj_fa3(_dane_do_xml("FZ/1", termin), data_wytworzenia=_WYTWORZENIE))
    platnosc = next(el for el in xml.iter() if el.tag.endswith("}Platnosc"))
    if zaplacono is not None:
        przestrzen = platnosc.tag[: platnosc.tag.index("}") + 1]
        etree.SubElement(platnosc, przestrzen + "Zaplacono").text = "1"
        etree.SubElement(platnosc, przestrzen + "DataZaplaty").text = zaplacono
    return etree.tostring(xml, xml_declaration=True, encoding="UTF-8")


def test_xml_zakupu_w_pamieci_czyta_sie_raz_i_po_zmianie_pliku_od_nowa(conn, tmp_path, monkeypatch):
    """Termin i zapłaty zakupu nie parsują XML przy każdym wywołaniu. Dwa odczyty terminu i jeden zapłat dają jedno
    parsowanie pliku; zamiana pliku (nowy inode) daje nowe parsowanie i nowy termin. Bez pamięci liczba wynosi 3."""
    faktury_odtworz._platnosc_z_pliku_pamiec.cache_clear()
    sciezka = tmp_path / "zakup.xml"
    sciezka.write_bytes(_xml_zakupu_z_terminem_i_zaplata(date(2026, 10, 1), None))
    faktura = _wstaw_zakup(conn, zrodlo="ksef", sciezka_xml=str(sciezka))

    wywolania: list[Path] = []
    oryginal = faktury_odtworz._fa_z_pliku

    def licz(sciezka_arg: Path) -> etree._Element:
        wywolania.append(sciezka_arg)
        return oryginal(sciezka_arg)

    monkeypatch.setattr(faktury_odtworz, "_fa_z_pliku", licz)

    assert termin_platnosci_zakupu_z_xml(conn, faktura) == date(2026, 10, 1)
    assert termin_platnosci_zakupu_z_xml(conn, faktura) == date(2026, 10, 1)
    assert zaplaty_zakupu_z_xml(conn, faktura, Decimal("1230.00")) == []
    assert len(wywolania) == 1

    nowy = tmp_path / "zakup.tmp"
    nowy.write_bytes(_xml_zakupu_z_terminem_i_zaplata(date(2026, 11, 15), "2026-11-20"))
    nowy.replace(sciezka)

    assert termin_platnosci_zakupu_z_xml(conn, faktura) == date(2026, 11, 15)
    assert zaplaty_zakupu_z_xml(conn, faktura, Decimal("1230.00")) == [
        ZaplataXml(date(2026, 11, 20), Decimal("1230.00"), True)
    ]
    assert len(wywolania) == 2


def test_xml_zakupu_z_bledem_nie_zapamietuje_odmowy(conn, tmp_path, monkeypatch):
    """Odmowa odczytu (plik nieczytelny) nie trafia do pamięci: po naprawie pliku termin wraca bez restartu."""
    faktury_odtworz._platnosc_z_pliku_pamiec.cache_clear()
    sciezka = tmp_path / "zakup.xml"
    sciezka.write_text("to nie jest xml", encoding="utf-8")
    faktura = _wstaw_zakup(conn, zrodlo="ksef", sciezka_xml=str(sciezka))

    with pytest.raises(ZakupXmlError) as blad:
        termin_platnosci_zakupu_z_xml(conn, faktura)
    assert blad.value.kod == "faktury.zakup_xml_nieczytelny"

    nowy = tmp_path / "zakup.tmp"
    nowy.write_bytes(_xml_zakupu_z_terminem_i_zaplata(date(2026, 10, 1), None))
    nowy.replace(sciezka)

    assert termin_platnosci_zakupu_z_xml(conn, faktura) == date(2026, 10, 1)


def test_zakup_z_ksef_bez_pliku_odmawia_metody_kasowej_z_instrukcja(conn, tmp_path):
    """Zakup z KSeF bez XML na dysku: nie wiadomo, czy sprzedawca ma P_16, więc odtworz odmawia (VatJpkError z kodem)
    i podaje, co zrobić: przywrócić plik albo pobrać fakturę ponownie po numerze KSeF. Bez poprawki zwracał
    `False` i odliczenie szło bez dowodu."""
    from eliczydlo.bledy import VatJpkError

    faktura = _wstaw_zakup(conn, zrodlo="ksef", sciezka_xml=str(tmp_path / "zniknal.xml"))

    with pytest.raises(VatJpkError) as blad:
        wymagaj_xml_zakupu_z_ksef(conn, faktura, "czy sprzedawca rozlicza VAT metodą kasową (P_16)")

    assert blad.value.kod == "faktury.zakup_bez_xml"
    assert "nie ma pliku XML" in str(blad.value)
    assert "przywróć ten plik XML" in str(blad.value)
    assert "`ksef pull` pomija numery" in str(blad.value)
    assert "eliczydlo backup" not in str(blad.value)


def test_zakup_z_ksef_bez_pliku_odmawia_platnosci_z_xml(conn, tmp_path):
    """`zaplaty_zakupu_z_xml` bez pliku zakupu z KSeF to odmowa z kodem, nie pusta lista: pusta lista
    znaczyłaby „nie zapłacono”, a program nie wie tego z dokumentu."""
    faktura = _wstaw_zakup(conn, zrodlo="ksef", sciezka_xml=str(tmp_path / "zniknal.xml"))

    with pytest.raises(ZakupXmlError) as blad:
        zaplaty_zakupu_z_xml(conn, faktura, Decimal("1230.00"))

    assert blad.value.kod == "faktury.zakup_bez_xml"


def test_zakup_spoza_ksef_bez_xml_nie_odmawia_metody_kasowej(conn):
    """Zakup spoza KSeF nie ma XML z zasady (`sciezka_xml` pusta). Brak pliku nie odmawia, a odpowiedź
    o P_16 to `None` (nie wiadomo), a nie `False`."""

    faktura = _wstaw_zakup(conn, zrodlo="poza_ksef", sciezka_xml="")

    wymagaj_xml_zakupu_z_ksef(conn, faktura, "czy sprzedawca rozlicza VAT metodą kasową (P_16)")
    assert odpowiedz_p16_zakupu(conn, faktura) is None


_ODCZYTY_ZAKUPU_Z_ODMOWA = [
    pytest.param(lambda conn, faktura: termin_platnosci_zakupu_z_xml(conn, faktura), id="termin"),
    pytest.param(lambda conn, faktura: nr_ksef_korygowanych_zakupu(conn, faktura), id="nr_ksef_korygowanych"),
    pytest.param(lambda conn, faktura: zaplaty_zakupu_z_xml(conn, faktura, Decimal("1230.00")), id="zaplaty"),
    pytest.param(
        lambda conn, faktura: wymagaj_xml_zakupu_z_ksef(conn, faktura, "czy sprzedawca rozlicza VAT metodą kasową (P_16)"),
        id="metoda_kasowa",
    ),
]


@pytest.mark.parametrize("odczyt", _ODCZYTY_ZAKUPU_Z_ODMOWA)
def test_zakup_z_ksef_bez_pliku_xml_odmawia_kodem_i_droga_wyjscia(conn, tmp_path, odczyt):
    """Brak pliku XML zakupu z KSeF: każdy odczyt z dokumentu odmawia `ZakupXmlError` z kodem `faktury.zakup_bez_xml`
    i drogą wyjścia (przywrócenie pliku z własnej kopii). Wyjątek jest `ValueError`, więc wołający łapiący ValueError
    (kpir, podatki.vat_kasowy, prognoza, korekty) dostają odmowę jak przed zmianą. Bez poprawki to był goły ValueError."""
    faktura = _wstaw_zakup(conn, zrodlo="ksef", sciezka_xml=str(tmp_path / "zniknal.xml"))

    with pytest.raises(ZakupXmlError) as blad:
        odczyt(conn, faktura)

    assert isinstance(blad.value, ValueError)
    assert blad.value.kod == "faktury.zakup_bez_xml"
    assert "nie ma pliku XML" in str(blad.value)
    assert "przywróć ten plik XML" in str(blad.value)
    assert "nie jest poprawnym XML" not in str(blad.value)


@pytest.mark.parametrize("odczyt", _ODCZYTY_ZAKUPU_Z_ODMOWA)
def test_zakup_z_ksef_z_nieczytelnym_xml_odmawia_innym_kodem(conn, tmp_path, odczyt):
    """Plik jest, ale nie czyta się jako FA(3). Kod i komunikat różnią się od braku pliku: droga to przywrócenie
    dobrej kopii, a komunikat nie mówi, że pliku nie ma."""
    sciezka = tmp_path / "zepsuty.xml"
    sciezka.write_text("to nie jest xml", encoding="utf-8")
    faktura = _wstaw_zakup(conn, zrodlo="ksef", sciezka_xml=str(sciezka))

    with pytest.raises(ZakupXmlError) as blad:
        odczyt(conn, faktura)

    assert isinstance(blad.value, ValueError)
    assert blad.value.kod == "faktury.zakup_xml_nieczytelny"
    assert "nie jest poprawnym XML" in str(blad.value)
    assert "przywróć go z własnej kopii katalogu faktur" in str(blad.value)
    assert "nie ma pliku XML" not in str(blad.value)


def test_zakup_xml_bez_elementu_fa_to_nieczytelny(conn, tmp_path):
    sciezka = tmp_path / "obcy.xml"
    sciezka.write_text('<?xml version="1.0" encoding="UTF-8"?><Inny/>', encoding="utf-8")
    faktura = _wstaw_zakup(conn, zrodlo="ksef", sciezka_xml=str(sciezka))

    with pytest.raises(ZakupXmlError, match="nie ma elementu Fa") as blad:
        nr_ksef_korygowanych_zakupu(conn, faktura)

    assert blad.value.kod == "faktury.zakup_xml_nieczytelny"


def test_zakup_z_ksef_bez_sciezki_xml_to_brak_pliku(conn):
    faktura = _wstaw_zakup(conn, zrodlo="ksef", sciezka_xml="")

    with pytest.raises(ZakupXmlError) as blad:
        termin_platnosci_zakupu_z_xml(conn, faktura)

    assert blad.value.kod == "faktury.zakup_bez_xml"
    assert "ścieżka pusta" in str(blad.value)


@pytest.mark.parametrize(
    "odczyt",
    [
        pytest.param(lambda conn, faktura: termin_platnosci_zakupu_z_xml(conn, faktura), id="termin"),
        pytest.param(lambda conn, faktura: zaplaty_zakupu_z_xml(conn, faktura, Decimal("1230.00")), id="zaplaty"),
    ],
)
def test_zakup_spoza_ksef_bez_xml_odmawia_bez_drogi_przywrocenia(conn, odczyt):
    """Zakup spoza KSeF nie ma XML z zasady, więc nie ma pliku do przywrócenia: komunikat mówi to wprost."""
    faktura = _wstaw_zakup(conn, zrodlo="poza_ksef", sciezka_xml="")

    with pytest.raises(ZakupXmlError) as blad:
        odczyt(conn, faktura)

    assert blad.value.kod == "faktury.zakup_bez_xml"
    assert "spoza KSeF" in str(blad.value)
    assert "przywróć" not in str(blad.value)


def test_korygowane_zakupu_bez_pliku_to_brak_powiazania_a_nieczytelny_to_odmowa(conn, tmp_path):
    """Korekta bez pliku nie wskazuje faktury (pusta lista, jak przed zmianą). Korekta z plikiem, którego nie da się
    czytać, to odmowa z kodem `faktury.zakup_xml_nieczytelny`."""
    faktura = _wstaw_zakup(conn, zrodlo="ksef", sciezka_xml=str(tmp_path / "zniknal.xml"))
    assert korygowane_zakupu_z_xml(conn, faktura) == []

    sciezka = tmp_path / "zepsuty.xml"
    sciezka.write_text("to nie jest xml", encoding="utf-8")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura))
    conn.commit()

    with pytest.raises(ZakupXmlError) as blad:
        korygowane_zakupu_z_xml(conn, faktura)

    assert blad.value.kod == "faktury.zakup_xml_nieczytelny"


def _wstaw_fakture(
    conn: sqlite3.Connection, numer: str, sciezka_xml: str | None, nr_w_roku: int
) -> int:
    cur = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria, sciezka_xml) "
        "VALUES (?, ?, ?, 'FV', ?)",
        (numer, 2026, nr_w_roku, sciezka_xml),
    )
    conn.commit()
    assert cur.lastrowid is not None
    return cur.lastrowid

def test_termin_platnosci_z_xml_czyta_element_z_dokumentu(conn, tmp_path):
    """Raport rozrachunków bierze termin z DOKUMENTU faktury: prawdziwy
    XML FA(3) z terminem daje tę datę, XML bez elementu daje None,
    a brak pliku albo pusta ścieżka w bazie to odmowa z powodem —
    nie zgadywana wartość."""
    sciezka = tmp_path / "FV_2026_9.xml"
    sciezka.write_bytes(
        buduj_fa3(_dane_do_xml("FV/2026/9", date(2026, 9, 24)), data_wytworzenia=_WYTWORZENIE)
    )
    id_z_terminem = _wstaw_fakture(conn, "FV/2026/9", str(sciezka), 9)
    assert termin_platnosci_z_xml(conn, id_z_terminem) == date(2026, 9, 24)

    sciezka_bez = tmp_path / "FV_2026_10.xml"
    sciezka_bez.write_bytes(
        buduj_fa3(_dane_do_xml("FV/2026/10", None), data_wytworzenia=_WYTWORZENIE)
    )
    id_bez = _wstaw_fakture(conn, "FV/2026/10", str(sciezka_bez), 10)
    assert termin_platnosci_z_xml(conn, id_bez) is None

    id_brak_pliku = _wstaw_fakture(conn, "FV/2026/11", str(tmp_path / "nie-ma.xml"), 11)
    with pytest.raises(ValueError, match="nie istnieje"):
        termin_platnosci_z_xml(conn, id_brak_pliku)

    id_bez_sciezki = _wstaw_fakture(conn, "FV/2026/12", None, 12)
    with pytest.raises(ValueError, match="nie ma zapisanego XML"):
        termin_platnosci_z_xml(conn, id_bez_sciezki)

    with pytest.raises(ValueError, match="Nie ma faktury"):
        termin_platnosci_z_xml(conn, 99999)


def test_termin_platnosci_z_xml_kilka_rat_to_odmowa_a_nie_pierwsza_rata(conn, tmp_path):
    """Dokument z dwoma różnymi terminami (raty) nie daje pierwszego terminu. FA(3) nie podaje kwoty każdej
    raty, więc odczyt zgłasza `WieleTerminowError`, a nie wybiera 24.09.2026 jako jedynego terminu."""
    xml = etree.fromstring(
        buduj_fa3(_dane_do_xml("FV/2026/13", date(2026, 9, 24)), data_wytworzenia=_WYTWORZENIE)
    )
    pierwsza_rata = next(el for el in xml.iter() if el.tag.endswith("}TerminPlatnosci"))
    druga_rata = copy.deepcopy(pierwsza_rata)
    next(el for el in druga_rata.iter() if el.tag.endswith("}Termin")).text = "2026-10-24"
    pierwsza_rata.addnext(druga_rata)
    sciezka = tmp_path / "FV_2026_13.xml"
    sciezka.write_bytes(etree.tostring(xml, xml_declaration=True, encoding="UTF-8"))
    id_raty = _wstaw_fakture(conn, "FV/2026/13", str(sciezka), 13)

    with pytest.raises(WieleTerminowError, match="2 różnych terminów"):
        termin_platnosci_z_xml(conn, id_raty)


def test_round_trip_faktury_na_metodzie_kasowej():
    """P_16 = 1 wraca do danych, więc PDF po dosyłce niesie wyrazy „metoda kasowa” i ten sam XML."""
    podstawa = _dane_do_xml("FV/2026/1", date(2026, 9, 24))
    # Metodę kasową wybiera podatnik VAT czynny, więc pozycja ma stawkę podatku, a nie zwolnienie.
    pozycja = replace(podstawa.pozycje[0], stawka_vat="23")
    dane = replace(podstawa, tryb_vat="vat", pozycje=(pozycja,), metoda_kasowa=True)
    odtworzone = dane_z_fa3(buduj_fa3(dane), zalacznik_15_wierszy=(False,), usluga_budowlana=False)
    assert odtworzone.metoda_kasowa is True


def test_odtworzenie_niesie_rodzaj_towar_usluga_z_zalacznika_15():
    """Rodzaj towar/usługa z załącznika nr 15 wraca z odtworzenia faktury (`towar_zal15_wierszy` z bazy),
    bo XML go nie niesie. Bez poprawki `dane_z_fa3` nie zna tego argumentu, a plan z tej faktury gubi rodzaj.
    Oczekiwane: 2 × 30 000,00 zł netto towaru z pierwszej pozycji; druga pozycja to usługa."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/7",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Stal", ilosc=Decimal("2"), jm="t", cena_netto=Decimal("30000.00"), stawka_vat="23",
                zalacznik_15=True, towar_zal15=True,
            ),
            PozycjaFaktury(
                nazwa="Montaż", ilosc=Decimal("1"), jm="usł", cena_netto=Decimal("500.00"), stawka_vat="23",
                zalacznik_15=True, towar_zal15=False,
            ),
        ),
    )
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)

    odtworzone = dane_z_fa3(
        xml, zalacznik_15_wierszy=(True, True), towar_zal15_wierszy=(True, False), usluga_budowlana=False
    )

    assert [p.towar_zal15 for p in odtworzone.pozycje] == [True, False]
    assert odtworzone.pozycje[0].wartosc_netto == Decimal("60000.00")


@pytest.mark.parametrize("flaga", [None, True, False])
def test_odtworz_z_bazy_niesie_flage_dostawy_srodka_z_kolumny(conn, tmp_path, flaga):
    """Flaga `dostawa_srodka_trwalego` nie jest w XML FA(3), więc wraca z kolumny `faktura_sprzedazy`. Przed poprawką
    `odtworz_z_bazy` podawała ją do `dane_z_fa3`, którego sygnatura jej nie znała, więc każde odtworzenie z bazy padało
    `TypeError` (dekretacja, korekta i wznowienie idą tą drogą). Odpowiedź „tak” i „nie” ma wrócić taka, jaką zapisano,
    a brak odpowiedzi (NULL) ma wrócić jako `None`."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/9",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Samochód firmowy",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("20000.00"),
                stawka_vat="zw",
            ),
        ),
        dostawa_srodka_trwalego=flaga,
    )
    xml = buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE)
    sciezka_xml = tmp_path / "FV_2026_9.xml"
    sciezka_xml.write_bytes(xml)

    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, sprzedawca_nip, nabywca_nip, nabywca_nazwa,
            nabywca_adres, tryb_vat, sciezka_xml, dostawa_srodka_trwalego
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "FV/2026/9", 2026, 9, "1122003017", "1111111111", "Gmina Testowa",
            "ul. Urzędowa 5, 00-002 Testowo", "zwolniony_113", str(sciezka_xml),
            None if flaga is None else int(flaga),
        ),
    )
    faktura_id = conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/9'").fetchone()[0]
    for lp, pozycja in enumerate(dane.pozycje, start=1):
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                faktura_id, lp, pozycja.nazwa, str(pozycja.ilosc), pozycja.jm,
                str(pozycja.cena_netto), str(pozycja.wartosc_netto), pozycja.stawka_vat,
                str(pozycja.kwota_vat(dane.data_sprzedazy)),
                str(pozycja.wartosc_brutto(dane.data_sprzedazy)),
                1 if pozycja.zalacznik_15 else 0,
            ),
        )
    conn.commit()

    odtworzone = odtworz_z_bazy(conn, faktura_id)

    assert odtworzone.dostawa_srodka_trwalego is flaga
    assert odtworzone == dane
