"""Faktura zaliczkowa (ZAL): kwoty z wzoru art. 106f ust. 1 pkt 3 ustawy o VAT,
XML FA(3) ze schemą MF, odtworzenie z XML, numeracja w osobnej serii, rejestr
VAT z kwot zaliczki i brak wpisu w KPiR przy zaliczce.

Liczby oczekiwane są liczone ręcznie (nie przez funkcje testowane):
K_P = Z_B × S_P / (100 + S_P), zaokrąglone do grosza.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

import eliczydlo
from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.fa3 import _NS_MAIN, buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury
from eliczydlo.faktury.numeracja import zarezerwuj_numer
from eliczydlo.faktury.odtworz import dane_z_fa3, sprawdz_odtworzenie
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi.faktury import niezaksiegowane

_NS = {"f": _NS_MAIN}
_XSD = Path(eliczydlo.__file__).resolve().parent / "core" / "schematy_xsd" / "schemat_FA(3)_v1-0E.xsd"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "zal.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _podmiot(nip: str, nazwa: str) -> Podmiot:
    return Podmiot(nip=nip, nazwa=nazwa, adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")


def _zamowienie(stawka: str = "23") -> tuple[PozycjaFaktury, ...]:
    return (
        PozycjaFaktury(
            nazwa="Projekt instalacji",
            ilosc=Decimal("1"),
            jm="szt.",
            cena_netto=Decimal("1000.00"),
            stawka_vat=stawka,
        ),
    )


def _faktura_zal(zaliczka: DaneZaliczki, pozycje=None) -> DaneFaktury:
    return DaneFaktury(
        numer="ZAL/2026/1",
        data_wystawienia=date(2026, 3, 10),
        data_sprzedazy=zaliczka.data_otrzymania,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("5260250274", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=pozycje if pozycje is not None else _zamowienie(),
        zaliczka=zaliczka,
    )


# --- wzór art. 106f ust. 1 pkt 3 ----------------------------------------------


@pytest.mark.parametrize(
    ("zb", "stawka", "kp", "netto"),
    [
        ("123.00", "23", "23.00", "100.00"),
        ("100.00", "23", "18.70", "81.30"),
        ("100.00", "8", "7.41", "92.59"),
        ("100.00", "5", "4.76", "95.24"),
        ("100.00", "0", "0.00", "100.00"),
    ],
)
def test_podatek_zaliczki_z_wzoru_art_106f(zb, stawka, kp, netto):
    zaliczka = DaneZaliczki(kwota_zaplaty=Decimal(zb), stawka=stawka, data_otrzymania=date(2026, 3, 10))
    assert zaliczka.kwota_podatku == Decimal(kp)
    assert zaliczka.netto == Decimal(netto)


def test_zaliczka_na_sprzedaz_zwolniona_jest_odmowa():
    with pytest.raises(ValueError):
        DaneZaliczki(kwota_zaplaty=Decimal("123.00"), stawka="zw", data_otrzymania=date(2026, 3, 10))


def test_zaliczka_bez_dodatniej_kwoty_jest_odmowa():
    with pytest.raises(ValueError):
        DaneZaliczki(kwota_zaplaty=Decimal("0"), stawka="23", data_otrzymania=date(2026, 3, 10))


def test_sumy_faktury_zaliczkowej_sa_kwotami_zaliczki_a_nie_zamowienia():
    dane = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("123.00"), stawka="23", data_otrzymania=date(2026, 3, 10)))
    # Zamówienie na 1000,00 zł netto nie wchodzi do sum: zaliczka to 123,00 zł brutto.
    assert dane.netto == Decimal("100.00")
    assert dane.vat == Decimal("23.00")
    assert dane.brutto == Decimal("123.00")
    assert dane.sumy_per_stawka() == {"23": (Decimal("100.00"), Decimal("23.00"))}


def test_pozycje_zamowienia_musza_miec_stawke_zaliczki():
    with pytest.raises(ValueError):
        _faktura_zal(
            DaneZaliczki(kwota_zaplaty=Decimal("123.00"), stawka="23", data_otrzymania=date(2026, 3, 10)),
            pozycje=_zamowienie(stawka="8"),
        )


# --- FA(3) ---------------------------------------------------------------------


def test_fa3_zaliczki_ma_rodzaj_zal_i_kwoty_z_wzoru():
    dane = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("100.00"), stawka="23", data_otrzymania=date(2026, 3, 10)))
    xml = buduj_fa3(dane)
    root = etree.fromstring(xml)
    fa = root.find("f:Fa", _NS)
    assert fa.find("f:RodzajFaktury", _NS).text == "ZAL"
    assert fa.find("f:P_13_1", _NS).text == "81.30"
    assert fa.find("f:P_14_1", _NS).text == "18.70"
    assert fa.find("f:P_15", _NS).text == "100.00"
    # Pozycje zamówienia idą do `Zamowienie`, a nie do `FaWiersz` (art. 106f ust. 1 pkt 4).
    assert fa.find("f:FaWiersz", _NS) is None
    wiersze = fa.findall("f:Zamowienie/f:ZamowienieWiersz", _NS)
    assert len(wiersze) == 1
    assert wiersze[0].find("f:P_11NettoZ", _NS).text == "1000.00"


def test_fa3_zaliczki_przechodzi_walidacje_xsd():
    dane = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("123.00"), stawka="23", data_otrzymania=date(2026, 3, 10)))
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(buduj_fa3(dane))


def test_odtworzenie_z_xml_zachowuje_zaliczke_i_bajty():
    dane = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("100.00"), stawka="23", data_otrzymania=date(2026, 3, 10)))
    xml = buduj_fa3(dane)
    odtworzona = dane_z_fa3(xml, zalacznik_15_wierszy=[False], usluga_budowlana=False)
    assert odtworzona.zaliczka == DaneZaliczki(kwota_zaplaty=Decimal("100.00"), stawka="23", data_otrzymania=date(2026, 3, 10))
    sprawdz_odtworzenie(odtworzona, xml)


# --- baza: numeracja, CHECK, rejestr VAT, KPiR -------------------------------


def test_numeracja_zal_jest_osobna_seria(conn):
    pierwsza = zarezerwuj_numer(conn, 2026, "ZAL")
    assert pierwsza.numer == "ZAL/2026/1"
    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (pierwsza.id,))
    druga = zarezerwuj_numer(conn, 2026, "ZAL")
    assert druga.numer == "ZAL/2026/2"
    # Seria FV liczy się od własnego 1, niezależnie od zaliczek.
    assert zarezerwuj_numer(conn, 2026, "FV").numer == "FV/2026/1"


def test_zaliczka_nie_moze_wskazywac_korygowanej_faktury(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria, koryguje_fakture_id, typ_korekty) "
            "VALUES ('ZAL/2026/9', 2026, 9, 'ZAL', 1, 1)"
        )


def _przyjeta_zaliczka(conn) -> int:
    szkic = zarezerwuj_numer(conn, 2026, "ZAL")
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', data_wystawienia = '2026-03-10', "
        "data_sprzedazy = '2026-03-10', sprzedawca_nip = '1234563218', nabywca_nip = '5260250274', "
        "nabywca_nazwa = 'Nabywca Testowy', tryb_vat = 'vat', netto = '81.30', vat = '18.70', "
        "brutto = '100.00' WHERE id = ?",
        (szkic.id,),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
        "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
        "VALUES (?, 1, 'Projekt instalacji', '1', 'szt.', '1000.00', '1000.00', '23', '230.00', '1230.00', 0, 0)",
        (szkic.id,),
    )
    return szkic.id


def test_rejestr_vat_zaliczki_bierze_kwoty_zaliczki_nie_zamowienia(conn):
    faktura_id = _przyjeta_zaliczka(conn)
    rv_model.zasilanie_sprzedaz(conn, faktura_id)
    wiersz = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    ).fetchone()
    # Miesiąc otrzymania (art. 19a ust. 8) i kwoty zaliczki: netto 81,30, podatek 18,70.
    assert tuple(wiersz) == ("2026-03", "81.30", "18.70")


def test_zaliczka_nie_trafia_do_wpisow_brakujacych_w_kpir(conn):
    faktura_id = _przyjeta_zaliczka(conn)
    rv_model.zasilanie_sprzedaz(conn, faktura_id)
    # Zaliczka ma wiersz w rejestrze VAT i brak wpisu w KPiR z założenia: nie
    # może być zgłoszona jako niezaksięgowana.
    assert [f for f in niezaksiegowane(conn) if f.numer.startswith("ZAL/")] == []


# --- migracja 0067: straż kluczy obcych ---------------------------------------


def test_0067_odrzuca_zlamane_wskazanie_na_fakture_i_nie_zapisuje_migracji(tmp_path):
    """Osierocona `zastepuje_fakture_id` wskazuje na `faktura_sprzedazy`, więc
    przebudowa 0067 musi się cofnąć na straży, a migracja nie może zostać
    zapisana jako zastosowana."""
    katalog = tmp_path / "bez_0067"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0067_faktury_zaliczkowe":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0067.db")
    db.migruj(conn, katalog=katalog)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, zastepuje_fakture_id) "
        "VALUES ('FV/2026/1', 2026, 1, 999999)"
    )
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")

    with pytest.raises(sqlite3.IntegrityError, match="zlamane"):
        db.migruj(conn)

    assert "0067_faktury_zaliczkowe" not in db.zastosowane_migracje(conn)
    conn.close()
