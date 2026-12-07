"""Faktura zaliczkowa jako `Zamowienie` i faktura rozliczeniowa ROZ (art. 106f
ustawy o VAT), z odjęciem zaliczek w sumach, rejestrze VAT i KPiR.

Liczby oczekiwane są liczone ręcznie, nie przez funkcje testowane:
- zaliczka 1230,00 zł brutto przy 23%: K_P = 1230 × 23 / 123 = 230,00, netto 1000,00;
- zamówienie 3000,00 zł netto: VAT 690,00, brutto 3690,00;
- ROZ: netto 3000 − 1000 = 2000,00, VAT 690 − 230 = 460,00, do zapłaty 3690 − 1230 = 2460,00;
- KPiR z ROZ: pełne netto 3000,00 (zaliczka nie jest przychodem, art. 14 ust. 3 pkt 1 PIT).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

import eliczydlo
from eliczydlo.bledy import FakturyError
from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.fa3 import _NS_MAIN, buduj_fa3
from eliczydlo.faktury.model import (
    DaneFaktury,
    DaneZaliczki,
    Podmiot,
    PozycjaFaktury,
    ZaliczkaRozliczana,
)
from eliczydlo.faktury.numeracja import zarezerwuj_numer
from eliczydlo.rejestr_vat import model as rv_model

_NS = {"f": _NS_MAIN}
_XSD = Path(eliczydlo.__file__).resolve().parent / "core" / "schematy_xsd" / "schemat_FA(3)_v1-0E.xsd"
_NR_KSEF_ZAL = "1234563218-20260310-ABCDEF123456-AB"

_ZAMOWIENIE = (
    PozycjaFaktury(
        nazwa="Projekt instalacji",
        ilosc=Decimal("1"),
        jm="szt.",
        cena_netto=Decimal("3000.00"),
        stawka_vat="23",
    ),
)
_ZALICZKA = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 3, 10))


def _podmiot(nip: str, nazwa: str) -> Podmiot:
    return Podmiot(nip=nip, nazwa=nazwa, adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")


def _zal() -> DaneFaktury:
    return DaneFaktury(
        numer="ZAL/2026/1",
        data_wystawienia=date(2026, 3, 10),
        data_sprzedazy=_ZALICZKA.data_otrzymania,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("5260250274", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_ZAMOWIENIE,
        zaliczka=_ZALICZKA,
    )


def _roz(rozliczane: tuple[ZaliczkaRozliczana, ...] | None = None) -> DaneFaktury:
    if rozliczane is None:
        rozliczane = (
            ZaliczkaRozliczana(numer="ZAL/2026/1", nr_ksef=_NR_KSEF_ZAL, zaliczka=_ZALICZKA),
        )
    return DaneFaktury(
        numer="ROZ/2026/1",
        data_wystawienia=date(2026, 4, 30),
        data_sprzedazy=date(2026, 4, 30),
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("5260250274", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_ZAMOWIENIE,
        rozliczone_zaliczki=rozliczane,
    )


# --- FA(3): zaliczka ma zamówienie, nie wiersze faktury ----------------------


def test_zaliczka_w_fa3_ma_zamowienie_a_nie_fawiersz():
    xml = buduj_fa3(_zal())
    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.find("f:FaWiersz", _NS) is None
    zamowienie = fa.find("f:Zamowienie", _NS)
    # Wartość zamówienia z podatkiem: 3000,00 + 690,00 = 3690,00.
    assert zamowienie.findtext("f:WartoscZamowienia", namespaces=_NS) == "3690.00"
    wiersz = zamowienie.find("f:ZamowienieWiersz", _NS)
    assert wiersz.findtext("f:P_11NettoZ", namespaces=_NS) == "3000.00"
    assert wiersz.findtext("f:P_11VatZ", namespaces=_NS) == "690.00"
    assert wiersz.findtext("f:P_12Z", namespaces=_NS) == "23"
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


# --- FA(3): ROZ -----------------------------------------------------------------


def test_roz_sumy_sa_pomniejszone_o_zaliczki_a_przychod_jest_pelnym_netto():
    dane = _roz()
    assert dane.netto == Decimal("2000.00")
    assert dane.vat == Decimal("460.00")
    assert dane.brutto == Decimal("2460.00")
    assert dane.netto_do_przychodu == Decimal("3000.00")


def test_roz_xml_odwoluje_zaliczke_i_przechodzi_xsd():
    xml = buduj_fa3(_roz())
    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.findtext("f:RodzajFaktury", namespaces=_NS) == "ROZ"
    assert fa.findtext("f:P_13_1", namespaces=_NS) == "2000.00"
    assert fa.findtext("f:P_14_1", namespaces=_NS) == "460.00"
    assert fa.findtext("f:P_15", namespaces=_NS) == "2460.00"
    zaliczka = fa.find("f:FakturaZaliczkowa", _NS)
    assert zaliczka.findtext("f:NrKSeFFaZaliczkowej", namespaces=_NS) == _NR_KSEF_ZAL
    # Pełne zamówienie zostaje w wierszach; sumy w P_13 są pomniejszone.
    assert len(fa.findall("f:FaWiersz", _NS)) == 1
    assert fa.find("f:Zamowienie", _NS) is None
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


def test_roz_bez_nr_ksef_zaliczki_wskazuje_ja_numerem_faktury():
    bez_ksef = ZaliczkaRozliczana(numer="ZAL/2026/1", nr_ksef=None, zaliczka=_ZALICZKA)
    xml = buduj_fa3(_roz((bez_ksef,)))
    zaliczka = etree.fromstring(xml).find("f:Fa/f:FakturaZaliczkowa", _NS)
    assert zaliczka.findtext("f:NrKSeFZN", namespaces=_NS) == "1"
    assert zaliczka.findtext("f:NrFaZaliczkowej", namespaces=_NS) == "ZAL/2026/1"
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


def test_roz_odmawia_gdy_zaliczki_przekraczaja_zamowienie():
    nadmiar = ZaliczkaRozliczana(
        numer="ZAL/2026/2",
        nr_ksef=None,
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("4000.00"), stawka="23", data_otrzymania=date(2026, 3, 10)),
    )
    with pytest.raises(ValueError):
        _roz((nadmiar,))


# --- baza: rejestr VAT, okres, powiązanie ZAL z ROZ ----------------------------


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "rozliczenie.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wystawiona_zaliczka(conn, *, data_otrzymania: str, data_wystawienia: str) -> int:
    """Wiersz ZAL tak, jak zapisuje go `faktury.wystaw`: nagłówek to kwoty zaliczki,
    pozycje to zamówienie."""
    szkic = zarezerwuj_numer(conn, 2026, "ZAL")
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', data_wystawienia = ?, data_sprzedazy = ?, "
        "sprzedawca_nip = '1234563218', nabywca_nip = '5260250274', nabywca_nazwa = 'Nabywca Testowy', "
        "tryb_vat = 'vat', netto = '1000.00', vat = '230.00', brutto = '1230.00' WHERE id = ?",
        (data_wystawienia, data_otrzymania, szkic.id),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
        "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
        "VALUES (?, 1, 'Projekt instalacji', '1', 'szt.', '3000.00', '3000.00', '23', '690.00', '3690.00', 0, 0)",
        (szkic.id,),
    )
    return szkic.id


def test_zaliczka_wplacona_w_marcu_a_wystawiona_w_kwietniu_idzie_do_marca(conn):
    faktura_id = _wystawiona_zaliczka(conn, data_otrzymania="2026-03-10", data_wystawienia="2026-04-02")
    rv_model.zasilanie_sprzedaz(conn, faktura_id)
    okres = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0]
    # Obowiązek VAT z chwilą otrzymania zapłaty (art. 19a ust. 8), nie z daty wystawienia.
    assert okres == "2026-03"


def test_rejestr_vat_roz_odejmuje_zaliczke_od_pelnego_zamowienia(conn):
    zaliczka_id = _wystawiona_zaliczka(conn, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10")
    roz = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', data_wystawienia = '2026-04-30', "
        "data_sprzedazy = '2026-04-30', sprzedawca_nip = '1234563218', nabywca_nip = '5260250274', "
        "nabywca_nazwa = 'Nabywca Testowy', tryb_vat = 'vat', netto = '2000.00', vat = '460.00', "
        "brutto = '2460.00', netto_przychodu = '3000.00' WHERE id = ?",
        (roz.id,),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
        "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
        "VALUES (?, 1, 'Projekt instalacji', '1', 'szt.', '3000.00', '3000.00', '23', '690.00', '3690.00', 0, 0)",
        (roz.id,),
    )
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)",
        (roz.id, zaliczka_id),
    )
    rv_model.zasilanie_sprzedaz(conn, roz.id)
    wiersz = conn.execute(
        "SELECT k_19, k_20 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (roz.id,)
    ).fetchone()
    # VAT w rejestrze to część pozostała: 690,00 − 230,00 = 460,00; netto 3000 − 1000 = 2000.
    assert tuple(wiersz) == ("2000.00", "460.00")


def test_zaliczka_nie_rozlicza_sie_dwa_razy(conn):
    zaliczka_id = _wystawiona_zaliczka(conn, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10")
    pierwsze = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (pierwsze.id,))
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)",
        (pierwsze.id, zaliczka_id),
    )
    # Druga faktura rozliczająca tę samą zaliczkę zliczyłaby VAT dwa razy.
    with pytest.raises(FakturyError, match="już rozliczona"):
        faktury_wystaw._sprawdz_zaliczki_do_rozliczenia(conn, "ROZ", (zaliczka_id,))


def test_roz_bez_zaliczek_i_zaliczka_w_serii_fv_sa_odmowa(conn):
    with pytest.raises(FakturyError):
        faktury_wystaw._sprawdz_zaliczki_do_rozliczenia(conn, "ROZ", ())
    with pytest.raises(FakturyError):
        faktury_wystaw._sprawdz_zaliczki_do_rozliczenia(conn, "FV", (1,))
