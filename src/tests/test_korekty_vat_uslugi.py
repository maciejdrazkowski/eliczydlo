"""Usługi korekt odliczenia VAT: pojazd (art. 86a), zmiana przeznaczenia środka (art. 91 ust. 7a),
ulga na złe długi wierzyciela (art. 89a). Wartości z planu 3.16 (research 59), policzone ręcznie
w komentarzach: rachunek i jednostka z przepisu. Testy sprawdzają wiersze rejestru i JPK."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import korekty_vat
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_srodek_20000_netto_przed_vat_daje_920_co_rok_od_01_2028(conn):
    # 20 000 zł netto, VAT 4 600 zł, zakup przed czynnym VAT: prawo 'brak'. Wartość początkowa
    # to netto + VAT nieodliczony = 24 600 zł > 15 000 zł (art. 91 ust. 7a, art. 22g ust. 3 PIT).
    # Od 1.01.2027 prawo pełne: różnica 4 600 zł, jedna piąta = 920 zł, w pierwszym okresie
    # każdego z pięciu lat od 2028 (art. 91 ust. 2 i 3).
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    korekty_vat.zmiana_przeznaczenia(
        conn,
        faktura_zakupu_id=faktura,
        data_zmiany=date(2027, 1, 1),
        prawo_do_odliczenia="pelne",
        proporcja=None,
        kontekst=kontekst_testowy(),
    )

    wynik = korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura)
    assert wynik == {f"{rok}-01": Decimal("920.00") for rok in range(2028, 2033)}
    assert sum(wynik.values()) == Decimal("4600.00")


def test_zmiana_przeznaczenia_srodek_o_wartosci_progowej_bez_korekty(conn):
    # Netto 14 000 zł + VAT 1 000 zł nieodliczony = 15 000 zł: próg jest wyłączny (art. 91 ust. 2
    # i 7a: korekty nie ma, gdy wartość początkowa nie przekracza 15 000 zł). Zmiana odmawia.
    faktura = _dodaj_fakture_zakupu(conn, netto="14000.00", vat="1000.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zmiana_przeznaczenia(
            conn,
            faktura_zakupu_id=faktura,
            data_zmiany=date(2027, 1, 1),
            prawo_do_odliczenia="pelne",
            proporcja=None,
            kontekst=kontekst_testowy(),
        )
    assert blad.value.kod == "korekty.prog_nieprzekroczony"


def test_paliwo_230_zl_vat_bez_ewidencji_odlicza_115_zl(conn):
    # Paliwo: VAT 230 zł, pojazd nie przewozi 10 osób i nie ma ewidencji przebiegu, więc
    # odliczenie to połowa VAT: 230 × 1/2 = 115,00 zł (art. 86a ust. 1). Wiersz rejestru: K_43.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    korekty_vat.wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )

    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43 FROM rejestr_vat_zakup "
        "WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    assert wiersz["prawo_do_odliczenia"] == "czesciowe"
    assert wiersz["proporcja_odliczenia"] == "0.5"
    assert wiersz["k_43"] == "115.00"


def test_pelne_100_procent_bez_podstawy_odmowa(conn):
    # Sto procent wymaga przewozu 10 osób albo ewidencji przebiegu (art. 86a ust. 3 i 4 pkt 1).
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wejscie_pojazdu(
            conn,
            faktura_zakupu_id=faktura,
            udzial_procent=100,
            ewidencja_przebiegu=False,
            przewoz_10_osob=False,
            srodek_trwaly=False,
            kontekst=kontekst_testowy(),
        )
    assert blad.value.kod == "korekty.pojazd_bez_podstawy"


def test_zle_dlugi_termin_10_01_2027_daje_minus_1000_i_230_w_04_2027(conn, monkeypatch):
    # Faktura sprzedaży netto 1 000 zł, VAT 230 zł (stawka 23 %), termin płatności 10.01.2027,
    # brak zapłaty. 90 dni od 10.01.2027: 10.01 + 90 dni = 10.04.2027, więc ulga od 11.04 i okres
    # korekty to kwiecień 2027 (art. 89a ust. 1a, ust. 1). Korekta to K_19 = -1000 i K_20 = -230.
    faktura = _dodaj_fakture_sprzedazy(conn, data="2026-12-10")
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', "
        "weryfikacja_bialej_listy = '{\"status_vat\": \"Czynny\"}' WHERE id = ?",
        (faktura,),
    )
    conn.commit()
    monkeypatch.setattr(
        faktury_odtworz,
        "termin_platnosci_z_xml",
        lambda _conn, _id: date(2027, 1, 10),
    )

    okres = korekty_vat.zastosuj_ulge_zle_dlugi(
        conn,
        faktura_sprzedazy_id=faktura,
        dzisiaj=date(2027, 4, 11),
        kontekst=kontekst_testowy(),
    )
    assert okres == "2027-04"

    sprzedaz, zakup = korekty_vat.wiersze_okresu(conn, "2027-04")
    dane = jpk_dane.zbierz(
        conn, "2027-04", korekty=jpk_dane.KorektyZakupu(sprzedaz=sprzedaz, zakup=zakup)
    )
    assert dane.k_19 == Decimal("-1000.00")
    assert dane.k_20 == Decimal("-230.00")


def test_zle_dlugi_w_dniu_90_jeszcze_za_wczesnie(conn, monkeypatch):
    # Dzień 90 od terminu (10.04.2027) to jeszcze za wcześnie: ulga od 11.04 (art. 89a ust. 1a).
    faktura = _dodaj_fakture_sprzedazy(conn, data="2026-12-10")
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', "
        "weryfikacja_bialej_listy = '{\"status_vat\": \"Czynny\"}' WHERE id = ?",
        (faktura,),
    )
    conn.commit()
    monkeypatch.setattr(
        faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2027, 1, 10)
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zastosuj_ulge_zle_dlugi(
            conn,
            faktura_sprzedazy_id=faktura,
            dzisiaj=date(2027, 4, 10),
            kontekst=kontekst_testowy(),
        )
    assert blad.value.kod == "korekty.za_wczesnie"
