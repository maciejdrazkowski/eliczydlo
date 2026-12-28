"""Usługi korekt odliczenia VAT: pojazd (art. 86a), zmiana przeznaczenia środka (art. 91 ust. 7a),
ulga na złe długi wierzyciela (art. 89a). Wartości z planu 3.16 (research 59), policzone ręcznie
w komentarzach: rachunek i jednostka z przepisu. Testy sprawdzają wiersze rejestru i JPK."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError, NieprawidloweDaneError
from eliczydlo.core import db, dziennik, kwoty, zegar
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.fa3 import _NS_MAIN
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
from eliczydlo.rejestr_vat import korekty as rv_korekty
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import korekty_vat
from eliczydlo.uslugi import kursy as uslugi_kursy
from eliczydlo.uslugi import prawo_odliczenia
from eliczydlo.uslugi import zakupy_zagraniczne
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_uslugi_skrzynka import cfg  # noqa: F401 (fikstura konfiguracji dla skrzynki pracy)
from tests.test_rejestr_vat_model import (
    _dodaj_fakture_sprzedazy,
    _dodaj_fakture_zakupu,
    zasiej_obrot_roku_poprzedniego,
)
from tests.test_rejestr_vat_nabycie_towarow import _wnt_pln


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wejscie_pojazdu(conn, **kwargs):
    """Wpis pojazdu w testach. Proporcja art. 90 roku odliczenia liczy się z obrotu roku poprzedniego, więc gdy go
    w bazie nie ma, dokłada się jedną fakturę sprzedaży opodatkowanej 100 000 zł netto (proporcja 100 %). Gdy obrót
    roku poprzedniego test ustawił sam, nic nie dokłada."""
    faktura = kwargs["faktura_zakupu_id"]
    if conn.execute("SELECT 1 FROM faktura_zakupu WHERE id = ?", (faktura,)).fetchone() is not None:
        rok = int(rv.okres_odliczenia_zakupu(conn, faktura)[:4])
        zasiej_obrot_roku_poprzedniego(conn, rok)
    return korekty_vat.wejscie_pojazdu(conn, **kwargs)


def _zmien(
    conn,
    faktura,
    *,
    data_zmiany,
    prawo,
    rok_oddania=None,
    nieruchomosc=False,
    miesiac_oddania=None,
    proporcja=None,
    podstawa_pelnego=None,
    data_zlozenia_vat26=None,
):
    return korekty_vat.zmiana_przeznaczenia(
        conn,
        faktura_zakupu_id=faktura,
        data_zmiany=data_zmiany,
        prawo_do_odliczenia=prawo,
        proporcja=proporcja,
        rok_oddania=rok_oddania,
        miesiac_oddania=miesiac_oddania,
        nieruchomosc=nieruchomosc,
        podstawa_pelnego=podstawa_pelnego,
        data_zlozenia_vat26=data_zlozenia_vat26,
        kontekst=kontekst_testowy(),
    )


def _srodek_do_15000(conn, *, netto, vat, data, prawo):
    faktura = _dodaj_fakture_zakupu(conn, netto=netto, vat=vat, data=data)
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia=prawo, srodek_trwaly=True)
    return faktura


def test_srodek_20000_netto_przed_vat_daje_920_co_rok_od_01_2028(conn):
    # 20 000 zł netto, VAT 4 600 zł, zakup przed czynnym VAT: prawo 'brak'. Wartość początkowa
    # to netto + VAT nieodliczony = 24 600 zł > 15 000 zł (art. 91 ust. 7a, art. 22g ust. 3 PIT).
    # Oddany w 2027, zmiana 1.01.2027 na prawo pełne: różnica 4 600 zł, jedna piąta = 920 zł,
    # w pierwszym okresie każdego z pięciu lat 2027-2031, czyli założenia rat od 2028-01 (art. 91 ust. 2 i 3).
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    _zmien(conn, faktura, data_zmiany=date(2027, 1, 1), prawo="pelne", rok_oddania=2027)

    wynik = korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura)
    assert wynik == {f"{rok}-01": Decimal("920.00") for rok in range(2028, 2033)}
    assert sum(wynik.values()) == Decimal("4600.00")


def test_srodek_oddany_w_2024_zmiana_w_2026_daje_trzy_raty_po_2000_zl(conn):
    # Zakup 2024, VAT 10 000 zł, netto 20 000 zł: wartość początkowa 30 000 zł. Okres 2024-2028,
    # rata 10 000 / 5 = 2000 zł. Zmiana w 2026 (prawo brak -> pełne) koryguje lata 2026, 2027, 2028:
    # 3 x 2000 = 6000 zł, nie 10 000 zł i nie pięć rat od roku zmiany (art. 91 ust. 2 i 7a).
    faktura = _dodaj_fakture_zakupu(
        conn, netto="20000.00", vat="10000.00", data="2024-06-10", przyjecie_ksef="2024-06-10"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    _zmien(conn, faktura, data_zmiany=date(2026, 3, 1), prawo="pelne", rok_oddania=2024)

    wynik = korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura)
    assert wynik == {
        "2027-01": Decimal("2000.00"),
        "2028-01": Decimal("2000.00"),
        "2029-01": Decimal("2000.00"),
    }
    assert sum(wynik.values()) == Decimal("6000.00")


def test_zmiana_po_koncu_okresu_korekty_zapisuje_sie_bez_raty(conn):
    # Zakup i oddanie w 2016 (okres 2016-2020), zmiana w 2026: okres już minął, więc zmiana jest
    # w rejestrze, ale K_44 nie ma.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="20000.00", vat="4600.00", data="2016-06-10", przyjecie_ksef="2016-06-10"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    _zmien(conn, faktura, data_zmiany=date(2026, 3, 1), prawo="pelne", rok_oddania=2016)

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def test_nieruchomosc_oddana_w_2024_daje_osiem_rat_po_1000_zl(conn):
    # Nieruchomość: okres 10 lat z rejestru reguł (art. 91 ust. 2 zdanie pierwsze), czyli 2024-2033,
    # rata 10 000 / 10 = 1000 zł. Zmiana w 2026 zostawia lata 2026-2033: 8 x 1000 = 8000 zł, klucze
    # 2027-01 do 2034-01.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="20000.00", vat="10000.00", data="2024-06-10", przyjecie_ksef="2024-06-10"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    _zmien(conn, faktura, data_zmiany=date(2026, 3, 1), prawo="pelne", rok_oddania=2024, nieruchomosc=True)

    wynik = korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura)
    assert list(wynik) == [f"{rok}-01" for rok in range(2027, 2035)]
    assert set(wynik.values()) == {Decimal("1000.00")}
    assert sum(wynik.values()) == Decimal("8000.00")


def test_brak_roku_oddania_bez_ewidencji_to_odmowa_bez_wpisu(conn):
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2027, 1, 1), prawo="pelne", rok_oddania=None)

    assert blad.value.kod == "korekty.brak_roku_oddania"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_srodek_korekty").fetchone()[0] == 0


def test_brak_rodzaju_srodka_to_odmowa(conn):
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2027, 1, 1), prawo="pelne", rok_oddania=2027, nieruchomosc=None)

    assert blad.value.kod == "korekty.brak_nieruchomosci"


def test_zmiana_przed_rokiem_oddania_odmowa_bez_wpisu(conn):
    # Zakup w 2026, oddanie w 2027, zmiana 20.12.2026 (prawo brak -> pełne). Okres korekty z ust. 2
    # zaczyna się od 2027, więc zmiana z 2026 jest przed oddaniem: program jej nie liczy, odmowa bez wpisu.
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 12, 20), prawo="pelne", rok_oddania=2027)

    assert blad.value.kod == "korekty.zmiana_przed_oddaniem"
    assert "ręcznie" in str(blad.value)
    assert "ust. 7d" not in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_srodek_korekty").fetchone()[0] == 0


def test_rok_oddania_bierze_sie_z_ewidencji_srodka(conn):
    # Ewidencja ma przyjęcie do użytkowania 15.05.2024, więc rok 2024 bierze się z niej i nie trzeba go
    # podawać. Wynik jak w przypadku z podanym rokiem: 3 x 2000 zł (art. 91 ust. 2).
    faktura = _dodaj_fakture_zakupu(
        conn, netto="20000.00", vat="10000.00", data="2024-06-10", przyjecie_ksef="2024-06-10"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
    srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Ploter",
        kst="491",
        data_przyjecia=date(2024, 5, 15),
        wartosc_poczatkowa=Decimal("30000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=faktura,
    )

    _zmien(conn, faktura, data_zmiany=date(2026, 3, 1), prawo="pelne", rok_oddania=None)

    wynik = korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura)
    assert wynik == {
        "2027-01": Decimal("2000.00"),
        "2028-01": Decimal("2000.00"),
        "2029-01": Decimal("2000.00"),
    }


def test_rok_podany_rozny_od_ewidencji_to_odmowa(conn):
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="10000.00", data="2024-06-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
    srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Ploter",
        kst="491",
        data_przyjecia=date(2024, 5, 15),
        wartosc_poczatkowa=Decimal("30000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=faktura,
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 3, 1), prawo="pelne", rok_oddania=2023)

    assert blad.value.kod == "korekty.rok_rozni_sie_od_ewidencji"


def test_druga_zmiana_z_innym_rodzajem_srodka_to_odmowa(conn):
    faktura = _dodaj_fakture_zakupu(
        conn, netto="20000.00", vat="10000.00", data="2024-06-10", przyjecie_ksef="2024-06-10"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
    _zmien(conn, faktura, data_zmiany=date(2026, 3, 1), prawo="pelne", rok_oddania=2024, nieruchomosc=False)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2027, 6, 1), prawo="brak", rok_oddania=2024, nieruchomosc=True)

    assert blad.value.kod == "korekty.dane_srodka_inne"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def test_wartosc_rowna_15000_idzie_pod_ust_7b_brak_na_pelne_daje_plus_vat(conn):
    # Netto 14 000 zł + VAT 1 000 zł nieodliczony = 15 000 zł. Próg jest wyłączny dla korekty
    # wieloletniej (art. 91 ust. 2 i 7a), więc wartość równa 15 000 zł idzie pod ust. 7b i 7c.
    # Oddany w 12.2026, zmiana 1.01.2027 na pełne: w 12 miesiącach od końca 12.2026, więc +1 000 zł
    # w deklaracji za 2027-01.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="14000.00", vat="1000.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    _zmien(
        conn, faktura, data_zmiany=date(2027, 1, 1), prawo="pelne", rok_oddania=2026, miesiac_oddania=12, nieruchomosc=None
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2027-01": Decimal("1000.00")}


def test_srodek_12000_netto_oddany_03_2026_zmiana_10_2026_daje_minus_2760_w_10_2026(conn):
    # Netto 12 000 zł, VAT 2 760 zł (23 %) odliczony w całości, wartość początkowa 12 000 zł (art. 91 ust. 7b).
    # Oddany w 03.2026: okres kończy się 31.03.2026, 12 miesięcy upływa 31.03.2027. Zmiana w 10.2026 na
    # czynności zwolnione (brak prawa): korekta w dół o cały VAT, 2 760 zł, w deklaracji za 10.2026 (ust. 7c).
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="pelne")

    _zmien(
        conn, faktura, data_zmiany=date(2026, 10, 1), prawo="brak", rok_oddania=2026, miesiac_oddania=3, nieruchomosc=None
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-10": Decimal("-2760.00")}
    _sprzedaz, zakup = korekty_vat.wiersze_okresu(conn, "2026-10")
    assert [w.kwoty for w in zakup] == [{"k_44": Decimal("-2760.00")}]


def test_ta_sama_zmiana_w_05_2027_po_12_miesiacach_nie_daje_korekty(conn):
    # Od końca 03.2026 minęło już 12 miesięcy (31.03.2027), więc zmiana w 05.2027 nie daje korekty
    # (art. 91 ust. 7c). Zmiana i tak zapisuje się w rejestrze, bo od niej liczy się stan po zmianie.
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="pelne")

    _zmien(
        conn, faktura, data_zmiany=date(2027, 5, 1), prawo="brak", rok_oddania=2026, miesiac_oddania=3, nieruchomosc=None
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def test_zmiana_w_ostatnim_miesiacu_terminu_03_2027_jeszcze_daje_korekte(conn):
    # 12 miesięcy od końca okresu oddania 03.2026 kończy się 31.03.2027: zmiana 15.03.2027 mieści się w terminie.
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="pelne")

    _zmien(
        conn, faktura, data_zmiany=date(2027, 3, 15), prawo="brak", rok_oddania=2026, miesiac_oddania=3, nieruchomosc=None
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2027-03": Decimal("-2760.00")}


def test_zmiana_w_pierwszym_miesiacu_po_terminie_04_2027_nie_daje_korekty(conn):
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="pelne")

    _zmien(
        conn, faktura, data_zmiany=date(2027, 4, 1), prawo="brak", rok_oddania=2026, miesiac_oddania=3, nieruchomosc=None
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}


def test_rozliczenie_kwartalne_przesuwa_koniec_okresu_do_konca_kwartalu(conn):
    # Oddany w 05.2026 przy JPK kwartalnym: okres to II kwartał, koniec 30.06.2026, 12 miesięcy upływa
    # 30.06.2027. Zmiana w 06.2027 mieści się w terminie (art. 91 ust. 7c), a przy miesięcznym byłaby po nim.
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-05-10", prawo="pelne")

    _zmien(
        conn, faktura, data_zmiany=date(2027, 6, 10), prawo="brak", rok_oddania=2026, miesiac_oddania=5, nieruchomosc=None
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2027-06": Decimal("-2760.00")}


def test_zmiana_brak_na_pelne_w_09_2026_daje_plus_vat_w_deklaracji_zmiany(conn):
    # Zakup przy prawie 'brak' (wartość początkowa 12 000 + 2 760 = 14 760 zł ≤ 15 000 zł). Zmiana na pełne
    # w 09.2026, oddany w 03.2026: korekta +2 760 zł w deklaracji za 2026-09 (art. 91 ust. 7 i 7c).
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="brak")

    _zmien(
        conn, faktura, data_zmiany=date(2026, 9, 1), prawo="pelne", rok_oddania=2026, miesiac_oddania=3, nieruchomosc=None
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-09": Decimal("2760.00")}


def test_czesciowe_odliczenie_przy_wartosci_do_15000_to_odmowa_bez_wpisu(conn):
    # Przy wartości do 15 000 zł częściowe odliczenie liczy się rocznie (art. 91 ust. 1 i 2 zdanie trzecie),
    # a program tej korekty nie liczy: zmiana odmawia, zanim trafi do rejestru.
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="pelne")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(
            conn,
            faktura,
            data_zmiany=date(2026, 10, 1),
            prawo="czesciowe",
            proporcja=Decimal("0.5"),
            rok_oddania=2026,
            miesiac_oddania=3,
            nieruchomosc=None,
        )

    assert blad.value.kod == "korekty.maly_czesciowe"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_do_15000_bez_miesiaca_oddania_to_odmowa(conn):
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="pelne")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 10, 1), prawo="brak", rok_oddania=2026, nieruchomosc=None)

    assert blad.value.kod == "korekty.brak_miesiaca_oddania"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_do_15000_z_nieruchomoscia_to_odmowa(conn):
    # Rodzaj nieruchomości przepis pyta tylko przy wartości powyżej 15 000 zł.
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="pelne")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(
            conn,
            faktura,
            data_zmiany=date(2026, 10, 1),
            prawo="brak",
            rok_oddania=2026,
            miesiac_oddania=3,
            nieruchomosc=True,
        )

    assert blad.value.kod == "korekty.nieruchomosc_zbedna"


def test_do_15000_zmiana_przed_oddaniem_to_odmowa(conn):
    # Zakup w 01.2026, oddany w 03.2026: zmiana w 02.2026 jest przed oddaniem, a ust. 7c liczy od oddania.
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-01-10", prawo="pelne")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(
            conn, faktura, data_zmiany=date(2026, 2, 15), prawo="brak", rok_oddania=2026, miesiac_oddania=3, nieruchomosc=None
        )

    assert blad.value.kod == "korekty.zmiana_przed_oddaniem"


def test_do_15000_bez_profilu_metody_jpk_to_odmowa(conn):
    # Bez profilu nie wiadomo, czy podatnik jest kwartalny, a od tego zależy koniec okresu (ust. 7c).
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="pelne")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(
            conn, faktura, data_zmiany=date(2026, 10, 1), prawo="brak", rok_oddania=2026, miesiac_oddania=3, nieruchomosc=None
        )

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_do_15000_miesiac_bierze_sie_z_ewidencji_i_nie_moze_sie_z_nia_rozjechac(conn):
    # Przyjęcie do użytkowania 20.03.2026 w ewidencji: miesiąc 3 bierze się z niej, bez podawania.
    oznacz_profil_vat(conn)
    faktura = _srodek_do_15000(conn, netto="12000.00", vat="2760.00", data="2026-03-10", prawo="pelne")
    srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Drukarka",
        kst="491",
        data_przyjecia=date(2026, 3, 20),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=faktura,
    )

    _zmien(conn, faktura, data_zmiany=date(2026, 10, 1), prawo="brak", nieruchomosc=None)
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-10": Decimal("-2760.00")}

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(
            conn,
            faktura,
            data_zmiany=date(2026, 11, 1),
            prawo="pelne",
            miesiac_oddania=4,
            nieruchomosc=None,
        )
    assert blad.value.kod == "korekty.miesiac_rozni_sie_od_ewidencji"


def test_miesiac_oddania_przy_wartosci_powyzej_15000_to_odmowa(conn):
    # Netto 20 000 zł + VAT 10 000 zł nieodliczony: wartość 30 000 zł, korekta wieloletnia (ust. 7a).
    # Miesiąc oddania tu nie wchodzi w rachubę, więc program go nie przyjmuje.
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="10000.00", data="2024-06-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 3, 1), prawo="pelne", rok_oddania=2024, miesiac_oddania=6)

    assert blad.value.kod == "korekty.miesiac_zbedny"


def test_paliwo_230_zl_vat_bez_ewidencji_odlicza_115_zl(conn):
    # Paliwo: VAT 230 zł, pojazd nie przewozi 10 osób i nie ma ewidencji przebiegu, więc
    # odliczenie to połowa VAT: 230 × 1/2 = 115,00 zł (art. 86a ust. 1). Wiersz rejestru: K_43.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="wydatek", udzial_procent=50,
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
    # Sto procent wymaga jednej z podstaw: przewozu 10 osób, ewidencji przebiegu, konstrukcji (ust. 4 pkt 2 i ust. 9)
    # albo przeznaczenia do odprzedaży lub najmu bez ewidencji (ust. 5 pkt 1). Bez żadnej program odmawia.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wejscie_pojazdu(
            conn,
            faktura_zakupu_id=faktura,
            numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
            ewidencja_przebiegu=False,
            przewoz_10_osob=False,
            srodek_trwaly=False,
            kontekst=kontekst_testowy(),
        )
    assert blad.value.kod == "korekty.pojazd_bez_podstawy"
    # Komunikat wymienia podstawy 100 % z ustawy, a odmowa nie zostawia wpisu.
    assert "ust. 4 pkt 2 i ust. 9" in str(blad.value)
    assert "ust. 5 pkt 1" in str(blad.value)
    assert conn.execute("SELECT count(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_pojazd_100_procent_z_konstrukcja_i_z_odprzedaza_odlicza_cale_230_zl(conn):
    # Van z jednym rzędem siedzeń za przegrodą (art. 86a ust. 4 pkt 2 i ust. 9) i pojazd przeznaczony wyłącznie
    # do odprzedaży bez ewidencji (ust. 5 pkt 1): obie podstawy dają 100 %, więc VAT 230 zł odlicza się w całości.
    # Dla porównania 50 % to 115 zł. Bez nowych podstaw odmowa, a z nimi zapis z flagami i prawem „pełne”.
    van = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270104-ABCDEF000021-A1", netto="1000.00", vat="230.00", data="2027-01-04",
        przyjecie_ksef="2027-01-04",
    )
    na_sprzedaz = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270104-ABCDEF000022-A1", netto="1000.00", vat="230.00", data="2027-01-04",
        przyjecie_ksef="2027-01-04",
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=van, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100, ewidencja_przebiegu=False,
        przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        konstrukcja_wyklucza_prywatne=True,
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=na_sprzedaz, numer_pojazdu="WA00002", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        odprzedaz_najem_bez_ewidencji=True,
    )

    flagi = conn.execute(
        "SELECT faktura_zakupu_id, konstrukcja_wyklucza_prywatne, odprzedaz_najem_bez_ewidencji, udzial "
        "FROM rejestr_vat_pojazd ORDER BY faktura_zakupu_id"
    ).fetchall()
    assert [tuple(w) for w in flagi] == [(van, 1, 0, "1"), (na_sprzedaz, 0, 1, "1")]
    for faktura in (van, na_sprzedaz):
        wiersz = conn.execute(
            "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (faktura,),
        ).fetchone()
        assert wiersz["prawo_do_odliczenia"] == "pelne"
        assert wiersz["k_43"] == "230.00"


def test_zle_dlugi_termin_10_01_2027_daje_minus_1000_i_230_w_04_2027(conn, monkeypatch):
    # Faktura sprzedaży netto 1 000 zł, VAT 230 zł (stawka 23 %), termin płatności 10.01.2027,
    # brak zapłaty. 90 dni od 10.01.2027: 10.01 + 90 dni = 10.04.2027, więc ulga od 11.04 i okres
    # korekty to kwiecień 2027 (art. 89a ust. 1a, ust. 1). Korekta to K_19 = -1000 i K_20 = -230.
    # Nagłówek faktury niesie kwoty z pozycji (netto 1000, brutto 1230), inaczej program widzi brutto 0 i uzna
    # fakturę za zapłaconą w całości.
    faktura = _dodaj_fakture_sprzedazy(conn, data="2026-12-10")
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', netto = '1000.00', vat = '230.00', brutto = '1230.00', "
        "weryfikacja_bialej_listy = '{\"status_vat\": \"Czynny\"}' WHERE id = ?",
        (faktura,),
    )
    conn.commit()
    monkeypatch.setattr(
        faktury_odtworz,
        "termin_platnosci_z_xml",
        lambda _conn, _id: date(2027, 1, 10),
    )

    okres, _zdanie = korekty_vat.zastosuj_ulge_zle_dlugi(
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


def test_vat26_w_lutym_2027_i_przesuniecie_z_soboty(conn):
    # Pierwszy wydatek 4.01.2027: 25.02.2027 to czwartek, bez przesunięcia (art. 86a ust. 12).
    # Gdy JPK za 01.2027 wyszedł 15.02.2027, wcześniejsza wysyłka jest terminem (ust. 12 ostatnie zdanie).
    # Wydatek 10.08.2027: 25.09.2027 to sobota, więc termin to poniedziałek 27.09.2027 (art. 115 OP).
    assert rv_korekty.termin_vat26(date(2027, 1, 4)) == date(2027, 2, 25)
    assert rv_korekty.termin_vat26(date(2027, 1, 4), data_wyslania_jpk=date(2027, 2, 15)) == date(2027, 2, 15)
    assert rv_korekty.termin_vat26(date(2027, 8, 10)) == date(2027, 9, 27)


def test_pojazd_w_rejestrze_ma_terminarz_vat26(conn):
    # Art. 86a ust. 12: termin ma pojazd wyłącznie do działalności, z ewidencją przebiegu (udział 100 %).
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )

    terminy = korekty_vat.terminy_vat26(conn)

    assert [(t.faktura_zakupu_id, t.termin) for t in terminy] == [(faktura, date(2027, 2, 25))]


def test_dwie_faktury_tego_samego_pojazdu_daja_jeden_termin_vat26(conn):
    # Art. 86a ust. 12: termin ma pojazd, nie faktura. Auto WX12345 ma dwa wydatki (4.01 i 10.02.2027), auto WX99999
    # jeden (20.01.2027). Terminy: 25.02.2027 za pierwszy wydatek każdego auta, czyli dwa terminy, a nie trzy.
    # Numer z odstępem i małymi literami to ten sam pojazd (normalizacja przy wpisie).
    paliwo_1 = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270104-ABCDEF000011-A1", netto="1000.00", vat="230.00",
        data="2027-01-04", przyjecie_ksef="2027-01-04",
    )
    inny_pojazd = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270120-ABCDEF000012-A1", netto="2000.00", vat="460.00",
        data="2027-01-20", przyjecie_ksef="2027-01-20",
    )
    paliwo_2 = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270210-ABCDEF000013-A1", netto="500.00", vat="115.00",
        data="2027-02-10", przyjecie_ksef="2027-02-10",
    )
    for faktura, numer in ((paliwo_1, "WX12345"), (inny_pojazd, "WX99999"), (paliwo_2, " wx 12345 ")):
        _wejscie_pojazdu(
            conn, faktura_zakupu_id=faktura, numer_pojazdu=numer, rodzaj_wiersza="wydatek", udzial_procent=100,
            ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False,
            kontekst=kontekst_testowy(),
        )

    terminy = korekty_vat.terminy_vat26(conn)

    assert [(t.faktura_zakupu_id, t.termin) for t in terminy] == [
        (paliwo_1, date(2027, 2, 25)),
        (inny_pojazd, date(2027, 2, 25)),
    ]


def test_pojazd_bez_numeru_to_odmowa_bez_wpisu(conn):
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wejscie_pojazdu(
            conn, faktura_zakupu_id=faktura, numer_pojazdu="  ", rodzaj_wiersza="nabycie", udzial_procent=50,
            ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False,
            kontekst=kontekst_testowy(),
        )
    assert blad.value.kod == "korekty.pojazd_bez_numeru"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_pojazd_bez_obowiazku_vat26_nie_ma_terminu(conn):
    # Udział 50 %, przewóz 10 osób bez ewidencji i przewóz 10 osób z ewidencją to pojazdy bez obowiązku
    # informacji z art. 86a ust. 12 (przewóz 10 osób to art. 86a ust. 3 pkt 1 lit. b, poza regułą ust. 1), więc
    # terminarz ich nie pokazuje. Pojazd wyłącznie do działalności z ewidencją (100 %) w tym samym rejestrze ma termin.
    z_polowa = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270104-ABCDEF000001-A1", netto="1000.00", vat="230.00", data="2027-01-04"
    )
    z_przewozem = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270104-ABCDEF000002-A1", netto="2000.00", vat="460.00", data="2027-01-04"
    )
    z_ewidencja = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270104-ABCDEF000003-A1", netto="3000.00", vat="690.00", data="2027-01-04"
    )
    z_przewozem_i_ewidencja = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270104-ABCDEF000004-A1", netto="4000.00", vat="920.00", data="2027-01-04"
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=z_polowa, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50, ewidencja_przebiegu=False,
        przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=z_przewozem, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100, ewidencja_przebiegu=False,
        przewoz_10_osob=True, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=z_ewidencja, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100, ewidencja_przebiegu=True,
        przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=z_przewozem_i_ewidencja, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100, ewidencja_przebiegu=True,
        przewoz_10_osob=True, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )

    terminy = korekty_vat.terminy_vat26(conn)

    assert [(t.faktura_zakupu_id, t.termin) for t in terminy] == [(z_ewidencja, date(2027, 2, 25))]


def _przypnij_zegar(monkeypatch, dzien: date) -> None:
    """Zegar programu stoi na `dzien`, więc termin VAT-26 i odmowa daty z przyszłości nie zależą od dnia uruchomienia."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(dzien.year, dzien.month, dzien.day, 10, 0).astimezone())


def _pojazd_z_wydatkiem(conn, *, nr_ksef, data, numer="WA00001", netto="1000.00", vat="230.00"):
    faktura = _dodaj_fakture_zakupu(conn, nr_ksef=nr_ksef, netto=netto, vat=vat, data=data, przyjecie_ksef=data)
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu=numer, rodzaj_wiersza="wydatek", udzial_procent=100,
        ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    return faktura


def _pozycje_vat26_skrzynki(conn, cfg, dzisiaj):
    from eliczydlo.uslugi import skrzynka

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj, okres="2026-04")
    return [p for p in wynik.pozycje if "VAT-26" in p.tytul]


def test_terminy_vat26_po_terminie_liczy_sie_od_dnia_po_terminie(conn):
    # Pierwszy wydatek 10.03.2026 (wtorek): 25.04.2026 to sobota, więc termin to poniedziałek 27.04.2026
    # (art. 86a ust. 12 i art. 115 OP). W dniu terminu złożenie jest jeszcze w terminie: po terminie od 28.04.2026.
    faktura = _pojazd_z_wydatkiem(conn, nr_ksef="9999999999-20260310-ABCDEF000201-A1", data="2026-03-10")

    (w_terminie,) = korekty_vat.terminy_vat26(conn, dzisiaj=date(2026, 4, 27))
    (po_terminie,) = korekty_vat.terminy_vat26(conn, dzisiaj=date(2026, 4, 28))

    assert (w_terminie.faktura_zakupu_id, w_terminie.termin, w_terminie.po_terminie) == (faktura, date(2026, 4, 27), False)
    assert (po_terminie.termin, po_terminie.po_terminie, po_terminie.numer_pojazdu) == (date(2026, 4, 27), True, "WA00001")


def test_pojazd_bez_odnotowanej_daty_vat26_po_terminie_jest_pozycja_skrzynki(conn, monkeypatch, cfg):
    # Termin 27.04.2026 (jak wyżej), zegar 28.04.2026, bez daty złożenia: skrzynka ma pozycję po terminie, której
    # zdanie mówi o skutku z art. 86a ust. 13 i o braku odnotowanej daty.
    _przypnij_zegar(monkeypatch, date(2026, 4, 28))
    _pojazd_z_wydatkiem(conn, nr_ksef="9999999999-20260310-ABCDEF000201-A1", data="2026-03-10")

    (pozycja,) = _pozycje_vat26_skrzynki(conn, cfg, date(2026, 4, 28))

    assert pozycja.termin == date(2026, 4, 27)
    assert "nie ma odnotowanej daty złożenia" in pozycja.tytul
    assert "art. 86a ust. 13" in pozycja.zdanie
    assert "korekty-vat odnotuj-vat26 --numer WA00001" in pozycja.zdanie


def test_odnotowanie_vat26_przed_terminem_zdejmuje_pozycje_skrzynki(conn, monkeypatch, cfg):
    # Data złożenia 20.04.2026 jest przed terminem 27.04.2026: zdanie o skutku nie wraca, pozycja znika ze skrzynki,
    # a numer z odstępem i małymi literami trafia w ten sam pojazd (normalizacja jak przy wpisie).
    _przypnij_zegar(monkeypatch, date(2026, 4, 28))
    _pojazd_z_wydatkiem(conn, nr_ksef="9999999999-20260310-ABCDEF000201-A1", data="2026-03-10")

    zdanie = korekty_vat.odnotuj_vat26(
        conn, kontekst=kontekst_testowy(), numer_pojazdu=" wa 00001 ", data_zlozenia=date(2026, 4, 20)
    )

    assert zdanie == ""
    assert korekty_vat.terminy_vat26(conn) == ()
    assert _pozycje_vat26_skrzynki(conn, cfg, date(2026, 4, 28)) == []
    wpisy = conn.execute("SELECT numer_pojazdu, data_zlozenia FROM rejestr_vat_pojazd_vat26").fetchall()
    assert [tuple(w) for w in wpisy] == [
        ("WA00001", "2026-04-20")
    ]
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_pojazd_vat26_odnotowany'"
    ).fetchone()[0] == 1


def test_odnotowanie_vat26_po_terminie_mowi_o_skutku_i_zakupach_na_100(conn, monkeypatch):
    # Zakup 10.03.2026 na 100 %: termin 27.04.2026. Złożenie 12.05.2026 jest po terminie, więc do 30.04.2026 pojazd
    # liczy się jako mieszany (50 %), a pełne odliczenie działa od 1.05.2026 (art. 86a ust. 13 ustawy o VAT). Zakup
    # z 10.03.2026 zostaje na 100 %, więc zdanie go wymienia. Zegar 20.05.2026: data złożenia nie jest z przyszłości.
    _przypnij_zegar(monkeypatch, date(2026, 5, 20))
    faktura = _pojazd_z_wydatkiem(conn, nr_ksef="9999999999-20260310-ABCDEF000201-A1", data="2026-03-10")
    dowod = conn.execute("SELECT dowod_zakupu FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)).fetchone()[0]

    zdanie = korekty_vat.odnotuj_vat26(
        conn, kontekst=kontekst_testowy(), numer_pojazdu="WA00001", data_zlozenia=date(2026, 5, 12)
    )

    assert "do 2026-04-30" in zdanie
    assert "od 2026-05-01" in zdanie
    assert "50 %" in zdanie
    assert dowod in zdanie
    assert korekty_vat.terminy_vat26(conn) == ()


def test_zakup_na_100_przed_miesiacem_zlozenia_vat26_odmawia_przed_zapisem(conn, monkeypatch):
    # Złożenie 12.05.2026 (po terminie): pełne odliczenie od 1.05.2026. Zakup z 20.03.2026 na 100 % jest przed tym dniem,
    # więc odmowa bez wpisu pojazdu. Zakup z 20.05.2026 na 100 % przechodzi.
    _przypnij_zegar(monkeypatch, date(2026, 5, 20))
    _pojazd_z_wydatkiem(conn, nr_ksef="9999999999-20260310-ABCDEF000201-A1", data="2026-03-10")
    korekty_vat.odnotuj_vat26(
        conn, kontekst=kontekst_testowy(), numer_pojazdu="WA00001", data_zlozenia=date(2026, 5, 12)
    )
    zakup_marzec = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20260320-ABCDEF000202-A1", netto="500.00", vat="115.00",
        data="2026-03-20", przyjecie_ksef="2026-03-20",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wejscie_pojazdu(
            conn, faktura_zakupu_id=zakup_marzec, numer_pojazdu="WA00001", rodzaj_wiersza="wydatek",
            udzial_procent=100, ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False,
            kontekst=kontekst_testowy(),
        )
    assert blad.value.kod == "korekty.pojazd_vat26_spozniony"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 1

    zakup_maj = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20260520-ABCDEF000203-A1", netto="500.00", vat="115.00",
        data="2026-05-20", przyjecie_ksef="2026-05-20",
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=zakup_maj, numer_pojazdu="WA00001", rodzaj_wiersza="wydatek",
        udzial_procent=100, ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 2


def test_odnotowanie_vat26_odmawia_bez_zapisu(conn, monkeypatch):
    # Zegar 28.04.2026: data 29.04.2026 jest z przyszłości; numer, którego nie ma w rejestrze, to odmowa; po zapisaniu
    # 20.04.2026 druga data dla tego samego pojazdu to odmowa. W tabeli zostaje jeden wiersz.
    _przypnij_zegar(monkeypatch, date(2026, 4, 28))
    _pojazd_z_wydatkiem(conn, nr_ksef="9999999999-20260310-ABCDEF000201-A1", data="2026-03-10")

    with pytest.raises(NieprawidloweDaneError) as z_przyszlosci:
        korekty_vat.odnotuj_vat26(
            conn, kontekst=kontekst_testowy(), numer_pojazdu="WA00001", data_zlozenia=date(2026, 4, 29)
        )
    assert z_przyszlosci.value.kod == "korekty.vat26_z_przyszlosci"
    with pytest.raises(NieprawidloweDaneError) as bez_pojazdu:
        korekty_vat.odnotuj_vat26(
            conn, kontekst=kontekst_testowy(), numer_pojazdu="XX00001", data_zlozenia=date(2026, 4, 20)
        )
    assert bez_pojazdu.value.kod == "korekty.pojazd_nieznany"

    korekty_vat.odnotuj_vat26(
        conn, kontekst=kontekst_testowy(), numer_pojazdu="WA00001", data_zlozenia=date(2026, 4, 20)
    )
    with pytest.raises(NieprawidloweDaneError) as drugi_raz:
        korekty_vat.odnotuj_vat26(
            conn, kontekst=kontekst_testowy(), numer_pojazdu="WA00001", data_zlozenia=date(2026, 4, 21)
        )
    assert drugi_raz.value.kod == "korekty.vat26_juz_zapisany"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd_vat26").fetchone()[0] == 1


def test_proporcja_art90_ust4_zaokragla_w_gore_do_procenta():
    # Obrót z prawem 8 000 zł z 10 000 zł to 80 %. 8 001 zł to 80,01 %, czyli w górę do 81 % (ust. 4).
    assert rv_korekty.proporcja_art90(Decimal("8000"), Decimal("10000")) == Decimal("0.80")
    assert rv_korekty.proporcja_art90(Decimal("8001"), Decimal("10000")) == Decimal("0.81")


def test_ust10_pkt1_powyzej_98_procent_i_mniej_niz_10000_zl(conn):
    # Proporcja 99 % i nieodliczony VAT w roku 9 999,99 zł: wolno przyjąć 100 % (ust. 10 pkt 1).
    # Przy 10 000 zł warunek „mniejsza niż 10 000 zł” nie jest spełniony, więc nic nie wolno.
    dzien = date(2026, 1, 1)
    assert rv_korekty.korekta_proporcji_ust10(Decimal("0.99"), Decimal("9999.99"), na_dzien=dzien) == Decimal("1")
    assert rv_korekty.korekta_proporcji_ust10(Decimal("0.99"), Decimal("10000"), na_dzien=dzien) is None
    assert rv_korekty.korekta_proporcji_ust10(Decimal("0.98"), Decimal("100"), na_dzien=dzien) is None


def test_ust10_pkt2_nie_wiecej_niz_2_procent_daje_zero():
    # Proporcja 2 % wolno uznać za 0 % (ust. 10 pkt 2); 3 % już nie.
    dzien = date(2026, 1, 1)
    assert rv_korekty.korekta_proporcji_ust10(Decimal("0.02"), Decimal("500"), na_dzien=dzien) == Decimal("0")
    assert rv_korekty.korekta_proporcji_ust10(Decimal("0.03"), Decimal("500"), na_dzien=dzien) is None


def test_ust10_przed_2023_prog_nieodliczonego_to_500_zl():
    # Art. 90 ust. 10 pkt 1 przed Dz.U. 2023 poz. 1059 miał próg 500 zł, od 1.01.2023 jest 10 000 zł.
    # Rok 2022, proporcja 0,99, nieodliczony 4000 zł: 4000 nie jest poniżej 500, więc 100 % nie wolno.
    # Ten sam VAT w 2023 r. jest poniżej 10 000 zł, więc wolno. Nieodliczony 499,99 zł w 2022 r. wolno.
    assert rv_korekty.korekta_proporcji_ust10(Decimal("0.99"), Decimal("4000"), na_dzien=date(2022, 1, 1)) is None
    assert rv_korekty.korekta_proporcji_ust10(Decimal("0.99"), Decimal("499.99"), na_dzien=date(2022, 1, 1)) == Decimal("1")
    assert rv_korekty.korekta_proporcji_ust10(Decimal("0.99"), Decimal("4000"), na_dzien=date(2023, 1, 1)) == Decimal("1")


def test_proporcja_roku_bez_obrotu_w_roku_poprzednim_to_szacunek_ust8(conn):
    # Brak sprzedaży w roku poprzednim: obrót poniżej 30 000 zł, więc proporcja jest szacunkowa
    # (prewspółczynnik, ust. 8). Program jej nie wylicza i nie zgaduje.
    wynik = korekty_vat.proporcja_roku(conn, 2027)

    assert wynik.proporcja is None
    assert wynik.alternatywa is None


def test_proporcja_roku_z_obrotu_roku_poprzedniego(conn):
    # 2026: sprzedaż opodatkowana 80 000 zł netto (23 %) i zwolniona 20 000 zł (zw, K_10).
    # Obrót z prawem 80 000 zł, ogółem 100 000 zł: proporcja 80 % (ust. 3 i 4). Zwolniona liczy
    # się do mianownika jako bez prawa; gdyby wpadła do licznika, wyszłoby 100 %.
    # Nieodliczonego VAT w 2027 brak, więc ust. 10 pkt 1 nie dotyczy (proporcja 80 %).
    faktura_op = _dodaj_fakture_sprzedazy(
        conn, pozycje=(("23", "80000.00", "18400.00"),), data="2026-06-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_op)
    faktura_zw = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("zw", "20000.00", "0.00"),), data="2026-07-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_zw)

    wynik = korekty_vat.proporcja_roku(conn, 2027)

    assert wynik.obrot_z_prawem == Decimal("80000.00")
    assert wynik.obrot_calkowity == Decimal("100000.00")
    assert wynik.proporcja == Decimal("0.80")
    assert wynik.alternatywa is None


def test_proporcja_roku_liczy_raporty_kasy_jako_sprzedaz_z_prawem(conn, cfg):
    # 2026: raport RO brutto 369 000 zł przy stawce 23 % to netto 300 000 zł (369 000 * 100 / 123). Zwolniona
    # sprzedaż faktura zw 100 000 zł. Obrót z prawem 300 000 zł z 400 000 zł ogółem: proporcja 75 % (art. 90 ust. 3
    # i 4). Bez raportów kasy obrót z prawem wyszedłby 0 zł, czyli proporcja 0 %.
    uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg,
        conn,
        kontekst=kontekst_testowy("proporcja: raport kasy"),
        data_raportu="2026-06-10",
        brutto="369000,00",
        stawka="23",
    )
    faktura_zw = _dodaj_fakture_sprzedazy(conn, pozycje=(("zw", "100000.00", "0.00"),), data="2026-07-10")
    rv.zasilanie_sprzedaz(conn, faktura_zw)

    wynik = korekty_vat.proporcja_roku(conn, 2027)

    assert wynik.obrot_z_prawem == Decimal("300000.00")
    assert wynik.obrot_calkowity == Decimal("400000.00")
    assert wynik.proporcja == Decimal("0.75")


def test_zle_dlugi_zaplata_po_90_dniach_koryguje_w_okresie_minus_i_plus(conn, monkeypatch):
    oznacz_profil_vat(conn)
    # Zakup 1 230 zł brutto (VAT 230 zł), termin 10.01.2027, bez zapłaty: 90 dni to 10.04.2027,
    # więc K_46 = -230,00 w 04.2027 (art. 89b ust. 1). Zapłata 3.05.2027 idzie po końcu kwietnia
    # i daje ponowne odliczenie K_47 = +230,00 w 05.2027 (art. 89b ust. 4).
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    monkeypatch.setattr(
        faktury_odtworz, "termin_platnosci_zakupu_z_xml", lambda _conn, _id: date(2027, 1, 10)
    )
    monkeypatch.setattr(faktury_odtworz, "zaplaty_zakupu_z_xml", lambda _conn, _id, _brutto: [])
    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    assert [w.kwoty for w in zakup_kwiecien] == [{"k_46": Decimal("-230.00")}]

    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, "
        "typ_zrodla, hash_pozycji, faktura_zakupu_id) VALUES ('PL', '2027-05-03', '-1230.00', 'x', "
        "'x', 'mt940', 'hash-89b-zaplata', ?)",
        (faktura,),
    )
    conn.commit()

    _, zakup_maj = korekty_vat.wiersze_okresu(conn, "2027-05")
    assert [w.kwoty for w in zakup_maj] == [{"k_47": Decimal("230.00")}]
    assert korekty_vat.korekty_nabywcy_okresu(conn, "2027-05") == tuple(zakup_maj)


def test_skrzynka_pokazuje_korekte_89b_w_okresie_jpk(conn, monkeypatch, cfg):
    oznacz_profil_vat(conn)
    # Ten sam scenariusz co zap\u0142ata 3.05.2027: K_46 w 04.2027 trafia do skrzynki jako pozycja
    # z terminem JPK_V7M za 04.2027 (25.05.2027, wtorek). Test pilnuje \u015bcie\u017cki kodu skrzynki.
    from eliczydlo.uslugi import skrzynka

    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    monkeypatch.setattr(
        faktury_odtworz, "termin_platnosci_zakupu_z_xml", lambda _conn, _id: date(2027, 1, 10)
    )
    monkeypatch.setattr(faktury_odtworz, "zaplaty_zakupu_z_xml", lambda _conn, _id, _brutto: [])

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 4, 20), okres="2027-04")

    assert not [blad for blad in wynik.bledy_zrodel if blad[0] == "Korekta art. 89b"]
    pozycje = [p for p in wynik.pozycje if p.identyfikator.startswith("korekta-89b:2027-04:")]
    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2027, 5, 25)
    assert pozycje[0].kategoria == "Do zatwierdzenia"
    assert "-230.00" in pozycje[0].zdanie


def test_skrzynka_pokazuje_wyjasnienie_korekty_po_koncu_okresu_90_dnia(conn, monkeypatch, tmp_path, cfg):
    # Korekta na minus z 10.05.2027 nie zmienia K_46 w 04 i idzie do wyjaśnienia w 05.2027. Skrzynka czytana
    # publicznie (skrzynka_pracy, ta sama droga co ekran) musi pokazać ją jako pozycję „Do decyzji”.
    from eliczydlo.uslugi import skrzynka

    oznacz_profil_vat(conn)
    _zakup_z_xml(conn, tmp_path, "")
    _kor_zakupu_z_xml(conn, tmp_path, data="2027-05-10", korygowana_ksef=_NR_KSEF_PIERWOTNEJ)
    _termin_zakupu_stub(monkeypatch)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 5, 20), okres="2027-05")

    assert not [blad for blad in wynik.bledy_zrodel if blad[0] == "Wyjaśnienia korekt VAT"]
    pozycje = [p for p in wynik.pozycje if p.identyfikator.startswith("korekta-wyjasnienie:2027-05:")]
    assert len(pozycje) == 1
    assert pozycje[0].kategoria == "Do decyzji"
    assert "-23.00" in pozycje[0].zdanie


def test_proporcja_roku_liczy_nieodliczony_vat_z_zakupow_i_zdania(conn):
    # Zakup 2027 bez prawa do odliczenia (VAT 230 zł): nieodliczony VAT w roku to 230 zł. Obrotu
    # w 2026 brak, więc proporcja szacunkowa, a zdanie mówi, że podatnik zawiadamia urząd.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak")

    wynik = korekty_vat.proporcja_roku(conn, 2027)
    zdania = korekty_vat.zdania_proporcji(wynik)

    assert wynik.nieodliczony_w_roku == Decimal("230.00")
    assert zdania[0].startswith("Proporcja za 2027: szacunkowa (art. 90 ust. 8)")
    assert zdania[-1] == "Nieodliczony VAT z zakupów roku 2027: 230.00 zł."


def test_np_ii_z_prawem_nie_jest_liczona_dwa_razy_i_daje_50_procent(conn):
    # 2026: świadczenia np II 100 000 zł (K_11 i K_12, art. 100 ust. 1 pkt 4) z prawem do odliczenia
    # i zwolnione 100 000 zł (K_10) bez prawa. Proporcja 100 000 / 200 000 = 50 %. K_11 szło dotąd
    # bez prawa, więc program liczył 0 %; K_12 nie może dodać się drugi raz.
    faktura_np = _dodaj_fakture_sprzedazy(
        conn, pozycje=(("np II", "100000.00", "0.00"),), data="2026-06-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_np)
    faktura_zw = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("zw", "100000.00", "0.00"),), data="2026-07-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_zw)

    wynik = korekty_vat.proporcja_roku(conn, 2027)

    assert wynik.obrot_z_prawem == Decimal("100000.00")
    assert wynik.obrot_calkowity == Decimal("200000.00")
    assert wynik.proporcja == Decimal("0.50")


def test_obrot_oss_wchodzi_do_proporcji_bez_podwojnego_liczenia(conn):
    # 2026: zwolniona 100 000 zł (K_10, bez prawa) i faktura mieszana: 50 000 zł 23 % (K_19) oraz 150 000 zł
    # WSTO w procedurze OSS z dnia w rejestracji. OSS nie ma K_xx, więc jest tylko w pozycji faktury.
    # Obrót z prawem 50 000 + 150 000 = 200 000, ogółem 200 000 + 100 000 = 300 000, proporcja 2/3 zaokrąglona
    # w górę do 67 %. Gdyby OSS liczyć też z K_xx, wyszłoby więcej niż 200 000.
    from eliczydlo.uslugi import oss as uslugi_oss

    uslugi_oss.zarejestruj(conn, kontekst=kontekst_testowy(reason="test proporcji"), data_rejestracji=date(2026, 1, 1))
    faktura_zw = _dodaj_fakture_sprzedazy(conn, pozycje=(("zw", "100000.00", "0.00"),), data="2026-07-10")
    rv.zasilanie_sprzedaz(conn, faktura_zw)
    faktura_mieszana = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/2",
        pozycje=(("23", "50000.00", "11500.00"), ("np I", "150000.00", "0.00")),
        data="2026-08-10",
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET oss_rodzaj = 'wsto', oss_stawka_panstwa = '19', "
        "oss_zrodlo_stawki = 'test: DE 19 %' WHERE faktura_id = ? AND lp = 2",
        (faktura_mieszana,),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_mieszana)

    k_19, k_11 = conn.execute(
        "SELECT k_19, k_11 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_mieszana,)
    ).fetchone()
    assert (Decimal(k_19), k_11) == (Decimal("50000.00"), None)

    wynik = korekty_vat.proporcja_roku(conn, 2027)

    assert wynik.obrot_z_prawem == Decimal("200000.00")
    assert wynik.obrot_calkowity == Decimal("300000.00")
    assert wynik.proporcja == Decimal("0.67")


def test_np_i_przy_zwolnieniach_w_roku_odmawia_proporcji(conn):
    # np I (K_11 bez K_12) obok zwolnionej sprzedaży: czy w kraju dałaby prawo, zależy od tego,
    # czy w kraju byłaby zwolniona (art. 86 ust. 8 pkt 1). Program tego nie wie i nie zgaduje.
    faktura_np = _dodaj_fakture_sprzedazy(
        conn, pozycje=(("np I", "100000.00", "0.00"),), data="2026-06-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_np)
    faktura_zw = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("zw", "100000.00", "0.00"),), data="2026-07-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_zw)

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.proporcja_roku(conn, 2027)
    assert blad.value.kod == "korekty.np_bez_wskazania"


def _zakup_90_proc_i_sprzedaz_roku_50_proc(conn):
    # Zakup w 2026: netto 1 000 zł, VAT 230 zł, proporcja przy zakupie 90 %: odliczone 207 zł, nieodliczone 23 zł.
    # Sprzedaż 2026: opodatkowana 50 zł netto (z prawem) i zwolniona 50 zł: proporcja roku 50 %.
    # Odliczenie z proporcji roku to 115 zł, więc korekta roczna art. 91 ust. 1 to 115 − 207 = −92 zł.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.9"), podstawa_czesciowego="art90"
    )
    faktura_op = _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "50.00", "11.50"),), data="2026-06-10")
    rv.zasilanie_sprzedaz(conn, faktura_op)
    faktura_zw = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("zw", "50.00", "0.00"),), data="2026-07-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_zw)
    return faktura


def test_korekta_roczna_art91_ust1_idzie_do_k45_w_styczniu(conn):
    oznacz_profil_vat(conn)
    faktura = _zakup_90_proc_i_sprzedaz_roku_50_proc(conn)

    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {faktura: Decimal("-92.00")}
    _, zakup_styczen = korekty_vat.wiersze_okresu(conn, "2027-01")
    assert [w.kwoty for w in zakup_styczen] == [{"k_45": Decimal("-92.00")}]
    _, zakup_luty = korekty_vat.wiersze_okresu(conn, "2027-02")
    assert zakup_luty == ()


def test_korekta_roczna_przy_jpk_kwartalnym_idzie_w_marcu(conn):
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    _zakup_90_proc_i_sprzedaz_roku_50_proc(conn)

    _, zakup_styczen = korekty_vat.wiersze_okresu(conn, "2027-01")
    _, zakup_marzec = korekty_vat.wiersze_okresu(conn, "2027-03")
    assert zakup_styczen == ()
    assert [w.kwoty for w in zakup_marzec] == [{"k_45": Decimal("-92.00")}]


def test_np_i_bez_zwolnien_w_roku_wlicza_sie_z_prawem(conn):
    # Bez sprzedaży zwolnionej w roku każda czynność w kraju dałaby prawo, więc np I (100 000 zł)
    # to 100 % obrotu z prawem (art. 86 ust. 8 pkt 1 w zestawieniu z art. 90 ust. 3).
    faktura_np = _dodaj_fakture_sprzedazy(
        conn, pozycje=(("np I", "100000.00", "0.00"),), data="2026-06-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_np)

    wynik = korekty_vat.proporcja_roku(conn, 2027)

    assert wynik.obrot_z_prawem == Decimal("100000.00")
    assert wynik.proporcja == Decimal("1")


def test_pojazd_zmiana_na_pelne_daje_jedna_korekte_90b_w_miesiacu_zmiany(conn):
    # Nabycie 01.2025, VAT 23 000 zł, pojazd 50 %: odliczone 11 500 zł. Zmiana na wyłącznie firmowy
    # w 06.2026: różnica udziału to 50 % z 23 000 zł = 11 500 zł. Od nabycia do końca 60 miesięcy
    # zostaje 43 miesiące (06.2026-12.2029), więc 11 500 * 43 / 60 = 8 241,67 zł (art. 90b ust. 1 pkt 2
    # i ust. 4). Jedno K_44 w 2026-06, bez rat z art. 91 (jednej piątej co rok).
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(
        conn, netto="100000.00", vat="23000.00", data="2025-01-20", przyjecie_ksef="2025-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )

    _zmien(
        conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 6, 15),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-06": Decimal("8241.67")}


def test_pojazd_zmiana_na_pelne_bez_podstawy_to_odmowa_bez_wpisu(conn):
    # Pojazd 50 % (nabycie 01.2025, VAT 23 000 zł), zmiana 15.06.2026 na pełne bez ewidencji, konstrukcji, przewozu
    # ani odprzedaży: program nie wie, czy pojazd jest wyłącznie firmowy, więc odmawia. Brak wpisu zmiany, brak K_44
    # i brak terminu VAT-26 (art. 86a ust. 4 pkt 1 ustawy o VAT).
    faktura = _dodaj_fakture_zakupu(
        conn, netto="100000.00", vat="23000.00", data="2025-01-20", przyjecie_ksef="2025-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne")

    assert blad.value.kod == "korekty.pojazd_pelne_bez_podstawy"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}
    assert korekty_vat.terminy_vat26(conn) == ()


def test_pojazd_z_wydatkiem_pelnym_ma_termin_z_wydatku_zmiana_go_nie_dokleja(conn, monkeypatch):
    # Pojazd WA00001: nabycie 50 % (bez terminu, udział 50) i wydatek 100 % z ewidencją z 10.03.2026. Termin VAT-26 to
    # 25.04.2026, a że to sobota, poniedziałek 27.04.2026 (art. 86a ust. 12 i art. 115 OP). Zmiana nabycia na pełne
    # z ewidencją 15.04.2026 z datą złożenia VAT-26 w wierszu zmiany nie dokleja drugiego terminu: dla pojazdu jest
    # jeden termin, z wydatku. Zegar na 20.04.2026: termin jeszcze nie minął, a 28.04.2026 już tak.
    _przypnij_zegar(monkeypatch, date(2026, 4, 20))
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    nabycie = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20250120-ABCDEF000300-A1", netto="100000.00", vat="23000.00",
        data="2025-01-20", przyjecie_ksef="2025-01-20",
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=nabycie,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )
    wydatek = _pojazd_z_wydatkiem(conn, nr_ksef="9999999999-20260310-ABCDEF000301-A1", data="2026-03-10")
    _zmien(
        conn, nabycie, data_zmiany=date(2026, 4, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 4, 15),
    )

    (termin,) = korekty_vat.terminy_vat26(conn)
    assert (termin.faktura_zakupu_id, termin.termin, termin.po_terminie) == (wydatek, date(2026, 4, 27), False)
    (po_terminie,) = korekty_vat.terminy_vat26(conn, dzisiaj=date(2026, 4, 28))
    assert po_terminie.po_terminie is True


def test_pojazd_sprzed_0335_z_etykieta_brak_dostaje_odnotowanie_i_znika_z_terminarza(conn, monkeypatch):
    """Pojazd wpisany przed migracją 0335 ma numer `brak:<id faktury>` (etykieta z migracji, małymi literami). Wydatek
    100 % z ewidencją z 10.03.2026 daje termin 27.04.2026 (25.04 to sobota). Przy 20.04.2026 termin jeszcze nie minął,
    więc wiersz jest w terminarzu bez „po terminie”. Odnotowanie z tą etykietą ma przejść, a termin ma zniknąć.

    Przed poprawką `_numer_pojazdu` zamienia etykietę na `BRAK:…` i odmawia `korekty.pojazd_bez_numeru`, więc test
    pada na wywołaniu `odnotuj_vat26`."""
    _przypnij_zegar(monkeypatch, date(2026, 4, 20))
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _pojazd_z_wydatkiem(conn, nr_ksef="9999999999-20260310-ABCDEF000401-A1", data="2026-03-10")
    conn.execute(
        "UPDATE rejestr_vat_pojazd SET numer_pojazdu = ? WHERE faktura_zakupu_id = ?", (f"brak:{faktura}", faktura)
    )
    conn.commit()

    zdanie = korekty_vat.odnotuj_vat26(
        conn, kontekst=kontekst_testowy(), numer_pojazdu=f"brak:{faktura}", data_zlozenia=date(2026, 4, 20)
    )

    assert zdanie == ""
    assert conn.execute(
        "SELECT numer_pojazdu, data_zlozenia FROM rejestr_vat_pojazd_vat26"
    ).fetchall()[0][0] == f"brak:{faktura}"
    assert korekty_vat.terminy_vat26(conn) == ()


def test_zmiana_z_data_vat26_w_wierszu_zamyka_pojazd_takze_dla_pozniejszego_wydatku(conn, monkeypatch):
    """Odtworzenie recenzji: nabycie 50 % z 20.01.2025, zmiana 15.05.2026 na pełne z ewidencją z datą VAT-26 15.05.2026,
    potem paliwo 10.06.2026 (1 000 zł + 230 zł VAT) na 100 % z ewidencją. Zmiana z datą złożenia zamyka pojazd, więc
    paliwo nie ma nowego terminu i pojazd nie wchodzi do terminarza. Przed poprawką paliwo rodziło termin 27.07.2026
    i od 28.07 pojazd był „bez odnotowanej daty”, a to nieprawda: złożenie już jest w wierszu zmiany.

    Zegar 01.06.2026: wszystkie daty są w przeszłości albo dziś, bez przypadków z przyszłości."""
    _przypnij_zegar(monkeypatch, date(2026, 6, 1))
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    nabycie = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20250120-ABCDEF000402-A1", netto="100000.00", vat="23000.00",
        data="2025-01-20", przyjecie_ksef="2025-01-20",
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=nabycie, numer_pojazdu="WA00002", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=True, kontekst=kontekst_testowy(),
    )
    _zmien(
        conn, nabycie, data_zmiany=date(2026, 5, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 5, 15),
    )
    _pojazd_z_wydatkiem(
        conn, nr_ksef="9999999999-20260610-ABCDEF000403-A1", data="2026-06-10", numer="WA00002",
    )

    assert korekty_vat.terminy_vat26(conn) == ()


def test_paliwo_po_zmianie_z_vat26_nie_otwiera_nowego_terminu_pojazdu(conn, monkeypatch):
    """Nabycie 50 % z 20.01.2025, zmiana 15.06.2026 na pełne z ewidencją z VAT-26 złożonym 20.06.2026, potem paliwo
    10.07.2026 na 100 % z ewidencją. Zmiana z datą złożenia zamyka pojazd, więc paliwo nie tworzy terminu: skrzynka
    i terminarz nie mówią, że pojazd nie ma odnotowanej daty.

    Zegar 25.07.2026 (po dacie paliwa): gdyby paliwo otworzyło termin, byłby po terminie 27.08.2026 — pozycja zaległa
    dopiero później, więc tu sprawdzam sam fakt braku terminu, nie jego datę."""
    _przypnij_zegar(monkeypatch, date(2026, 7, 25))
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    nabycie = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20250120-ABCDEF000404-A1", netto="100000.00", vat="23000.00",
        data="2025-01-20", przyjecie_ksef="2025-01-20",
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=nabycie, numer_pojazdu="WA00003", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=True, kontekst=kontekst_testowy(),
    )
    _zmien(
        conn, nabycie, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 6, 20),
    )
    _pojazd_z_wydatkiem(
        conn, nr_ksef="9999999999-20260710-ABCDEF000405-A1", data="2026-07-10", numer="WA00003",
    )

    assert korekty_vat.terminy_vat26(conn) == ()


def test_pojazd_zmiana_na_pelne_z_konstrukcja_daje_k44_bez_terminu_vat26(conn):
    # Konstrukcja wykluczająca użytek prywatny (art. 86a ust. 4 pkt 2 i ust. 9) to podstawa pełnego odliczenia, ale
    # obowiązek VAT-26 z ust. 12 dotyczy pojazdu z ewidencją, więc terminu nie ma. K_44 liczy się jak przy ewidencji:
    # 11 500 * 43 / 60 = 8 241,67 zł w 2026-06.
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(
        conn, netto="100000.00", vat="23000.00", data="2025-01-20", przyjecie_ksef="2025-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )

    _zmien(conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="konstrukcja")

    assert korekty_vat.terminy_vat26(conn) == ()
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-06": Decimal("8241.67")}


def test_pojazd_w_walucie_obcej_koryguje_vat_w_zlotych_nie_w_eur(conn):
    # Zakup 20.01.2025 za 5 000 EUR netto, VAT 1 150 EUR, kurs NBP 4,5000 (ten sam dzień dla VAT i PIT).
    # VAT w złotych: 1 150 * 4,5 = 5 175 zł. Odliczone 50 % = 2 587,50 zł. Zmiana na 100 % w 06.2026:
    # od nabycia minęło 17 miesięcy, zostaje 43 z 60 (art. 90b ust. 1 pkt 1 i ust. 4):
    # 2 587,50 * 43 / 60 = 1 854,375, czyli 1 854,38 zł. Gdyby brano VAT w EUR, wyszłoby 412,08 zł.
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(
        conn, netto="5000.00", vat="1150.00", data="2025-01-20", przyjecie_ksef="2025-01-20"
    )
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.5000', netto_pln = '22500.00' WHERE id = ?",
        (faktura,),
    )
    conn.commit()
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )

    _zmien(
        conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 6, 15),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-06": Decimal("1854.38")}


def test_pojazd_do_15000_zl_zmieniony_w_12_miesiacach_daje_korekte_90b_ust6(conn):
    # Pojazd 10 000 zł netto, VAT 2 300 zł, 50 % odliczone (1 150 zł). Wartość początkowa to
    # 10 000 + 1 150 nieodliczone = 11 150 zł, czyli do 15 000 zł (art. 90b ust. 6). Zmiana w 12.2025,
    # 11 miesięcy od nabycia, w oknie. Okres korekty to 12 miesięcy, zostaje 1: 1 150 * 1 / 12 = 95,83 zł w 2025-12.
    # VAT-26 złożony w dniu zmiany, więc skutek jest w grudniu; okres deklaracji wynika z metody JPK za 2025 r.
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(
        conn, netto="10000.00", vat="2300.00", data="2025-01-20", przyjecie_ksef="2025-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )

    _zmien(
        conn, faktura, data_zmiany=date(2025, 12, 10), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2025, 12, 10),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2025-12": Decimal("95.83")}


def test_pojazd_do_15000_zl_zmieniony_po_12_miesiacach_nie_ma_korekty(conn):
    # Ten sam pojazd, zmiana w 03.2026, czyli 14 miesięcy od nabycia: art. 90b ust. 6 nie przewiduje
    # korekty. Zmiana zapisuje się w rejestrze, ale K_44 nie ma.
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(
        conn, netto="10000.00", vat="2300.00", data="2025-01-20", przyjecie_ksef="2025-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )

    _zmien(
        conn, faktura, data_zmiany=date(2026, 3, 10), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 3, 10),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def test_pojazd_zmiana_z_pelnego_na_pol_na_pol_daje_k44_z_art_90b(conn):
    # Nabycie 01.2026, VAT 23 000 zł odliczony w całości (pojazd 100 %, ewidencja przebiegu). Od 07.2026 użytek
    # mieszany: odliczenie 50 % (art. 86a ust. 1). Korekta w dół: 23 000 * 50 % * 54/60 = 10 350 zł w 2026-07.
    # 54 miesiące to 07.2026-12.2030, czyli reszta 60 miesięcy od 01.2026 (art. 90b ust. 1 pkt 1 i ust. 4).
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(
        conn, netto="100000.00", vat="23000.00", data="2026-01-20", przyjecie_ksef="2026-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )

    _zmien(conn, faktura, data_zmiany=date(2026, 7, 15), prawo="czesciowe", proporcja=Decimal("0.5"))

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-07": Decimal("-10350.00")}
    _, zakup_lipiec = korekty_vat.wiersze_okresu(conn, "2026-07")
    assert [w.kwoty for w in zakup_lipiec] == [{"k_44": Decimal("-10350.00")}]


def test_pojazd_zmiana_na_inna_proporcje_niz_50_procent_to_odmowa(conn):
    faktura = _dodaj_fakture_zakupu(
        conn, netto="100000.00", vat="23000.00", data="2026-01-20", przyjecie_ksef="2026-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 7, 15), prawo="czesciowe", proporcja=Decimal("0.3"))
    assert blad.value.kod == "korekty.pojazd_proporcja"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def _ulga_na_fakture_sprzedazy(conn, monkeypatch, *, brutto="1230.00"):
    # FV 1000 + 230 (brutto 1230), termin 2.02.2026, nabywca czynny z wykazu. Ulga od 3.05.2026
    # (90 dni), zastosowana 10.05.2026, więc okres ulgi to 2026-05 (art. 89a ust. 1 i 1a).
    faktura = _dodaj_fakture_sprzedazy(conn, data="2026-01-29")
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', brutto = ?, "
        "weryfikacja_bialej_listy = '{\"status_vat\": \"Czynny\"}' WHERE id = ?",
        (brutto, faktura),
    )
    conn.commit()
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2026, 2, 2))
    okres, _zdanie = korekty_vat.zastosuj_ulge_zle_dlugi(
        conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
    )
    assert okres == "2026-05"
    return faktura


def _wplata_z_wyciagu(conn, faktura, data, kwota):
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, "
        "typ_zrodla, hash_pozycji, faktura_sprzedazy_id) VALUES ('PL', ?, ?, 'x', 'x', 'mt940', ?, ?)",
        (data, str(kwota), f"hash-ulga-{faktura}-{data}-{kwota}", faktura),
    )
    conn.commit()


def _zlozenie_jpk(conn, okres, zlozono):
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, ?, 'przyjete', 'recznie')",
        (okres, zlozono),
    )
    conn.commit()


def test_ulga_na_fakturze_kasowej_bez_zaplaty_to_odmowa(conn, monkeypatch):
    # FV 1 000 + 230 = 1 230 zł na metodzie kasowej, bez zapłaty. Podatek należny z niej powstaje z zapłaty
    # (art. 21 ust. 1), więc nie został wykazany i ulga -230 zł byłaby odliczeniem czegoś, czego nie było.
    # Termin 2.02.2026, 90 dni do 3.05.2026, ulga 10.05.2026: wszystkie warunki czasu są spełnione.
    faktura = _dodaj_fakture_sprzedazy(conn, data="2026-01-29")
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute("UPDATE rejestr_vat_sprzedaz SET kasowa = 1 WHERE faktura_sprzedazy_id = ?", (faktura,))
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', brutto = '1230.00', "
        "weryfikacja_bialej_listy = '{\"status_vat\": \"Czynny\"}' WHERE id = ?",
        (faktura,),
    )
    conn.commit()
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2026, 2, 2))

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zastosuj_ulge_zle_dlugi(
            conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
        )

    assert blad.value.kod == "korekty.ulga_kasowa"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zle_dlugi").fetchone()[0] == 0


def test_ulga_na_fakturze_z_korekta_w_grupie_to_odmowa(conn, monkeypatch):
    # FV 1 000 + 230 = 1 230 zł, KOR (FK/2026/2) wskazuje tę fakturę. Ulga liczona od samej faktury pominęłaby
    # korektę (art. 89a ust. 1 i 4 razem z korektą), więc program odmawia zamiast zapisać ulgę z pierwotnych kwot.
    faktura = _dodaj_fakture_sprzedazy(conn, data="2026-01-29")
    rv.zasilanie_sprzedaz(conn, faktura)
    kor = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", nr_ksef=None, data="2026-03-10", pozycje=(("23", "500.00", "115.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', koryguje_fakture_id = ?, typ_korekty = 1 WHERE id = ?",
        (faktura, kor),
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', brutto = '1230.00', "
        "weryfikacja_bialej_listy = '{\"status_vat\": \"Czynny\"}' WHERE id = ?",
        (faktura,),
    )
    conn.commit()
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2026, 2, 2))

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zastosuj_ulge_zle_dlugi(
            conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
        )

    assert blad.value.kod == "korekty.ulga_grupa_z_korekta"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zle_dlugi").fetchone()[0] == 0


def test_ulga_zaplata_przed_zlozeniem_jpk_znosi_minus_w_obu_okresach(conn, monkeypatch):
    # Ulga w 05.2026, zapłata 20.05.2026, JPK za 05 złożony dopiero 25.06.2026. Zapłata do złożenia
    # znosi ulgę (art. 89a ust. 3), więc ani 05, ani 06 nie ma wiersza ulgi.
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _wplata_z_wyciagu(conn, faktura, "2026-05-20", "1230.00")
    _zlozenie_jpk(conn, "2026-05", "2026-06-25T09:00:00")

    sprzedaz_maj, _ = korekty_vat.wiersze_okresu(conn, "2026-05")
    sprzedaz_czerwiec, _ = korekty_vat.wiersze_okresu(conn, "2026-06")

    assert sprzedaz_maj == ()
    assert sprzedaz_czerwiec == ()


def test_ulga_zaplata_po_zlozeniu_jpk_daje_plus_w_okresie_zaplaty(conn, monkeypatch):
    # JPK za 05 złożony 25.05.2026, zapłata 10.06.2026. Ulga zostaje w 05 (-1000 i -230), a zapłata
    # po złożeniu daje plus w 06 (art. 89a ust. 4).
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _zlozenie_jpk(conn, "2026-05", "2026-05-25T09:00:00")
    _wplata_z_wyciagu(conn, faktura, "2026-06-10", "1230.00")

    sprzedaz_maj, _ = korekty_vat.wiersze_okresu(conn, "2026-05")
    sprzedaz_czerwiec, _ = korekty_vat.wiersze_okresu(conn, "2026-06")

    assert len(sprzedaz_maj) == 1
    assert sprzedaz_maj[0].kwoty == {"k_19": Decimal("-1000.00"), "k_20": Decimal("-230.00")}
    assert len(sprzedaz_czerwiec) == 1
    assert sprzedaz_czerwiec[0].kwoty == {"k_19": Decimal("1000.00"), "k_20": Decimal("230.00")}


def test_ulga_czesciowa_zaplata_przed_zlozeniem_znosi_tylko_zaplacona_czesc(conn, monkeypatch):
    # Zapłata 615 zł brutto przed złożeniem JPK (25.06.2026) i 615 zł po nim. Połowa brutto to połowa
    # ulgi: minus w 05 to -500 i -115, a późniejsza połowa daje plus 500 i 115 w 07 (art. 89a ust. 3 i 4).
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _wplata_z_wyciagu(conn, faktura, "2026-05-20", "615.00")
    _zlozenie_jpk(conn, "2026-05", "2026-06-25T09:00:00")
    _wplata_z_wyciagu(conn, faktura, "2026-07-10", "615.00")

    sprzedaz_maj, _ = korekty_vat.wiersze_okresu(conn, "2026-05")
    sprzedaz_lipiec, _ = korekty_vat.wiersze_okresu(conn, "2026-07")

    assert [w.kwoty for w in sprzedaz_maj] == [{"k_19": Decimal("-500.00"), "k_20": Decimal("-115.00")}]
    assert [w.kwoty for w in sprzedaz_lipiec] == [{"k_19": Decimal("500.00"), "k_20": Decimal("115.00")}]


def _faktura_12300_do_ulgi(conn, monkeypatch):
    # FV netto 10 000 + VAT 2 300 = brutto 12 300 zł, termin 2.02.2026, nabywca czynny. Ulga od 3.05.2026.
    faktura = _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "10000.00", "2300.00"),), data="2026-01-29")
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', brutto = '12300.00', "
        "weryfikacja_bialej_listy = '{\"status_vat\": \"Czynny\"}' WHERE id = ?",
        (faktura,),
    )
    conn.commit()
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2026, 2, 2))
    return faktura


def test_ulga_po_czesciowej_zaplacie_liczy_sie_od_nieuregulowanej_czesci(conn, monkeypatch):
    # Zapłata 100 zł w marcu, przed ulgą. Podstawa ulgi to 12 300 − 100 = 12 200 zł (art. 89a ust. 1, część
    # nieuregulowana). Netto 10 000 × 12 200 / 12 300 = 9 918,70 zł; VAT 2 300 × 12 200 / 12 300 = 2 281,30 zł.
    # Zapłata 6 100 zł w czerwcu, po złożeniu JPK za 05 (25.05.2026): to połowa podstawy, więc zwrot w 06
    # to połowa ulgi: netto 4 959,35 zł i VAT 1 140,65 zł (art. 89a ust. 4 w odniesieniu do tej części).
    oznacz_profil_vat(conn)
    faktura = _faktura_12300_do_ulgi(conn, monkeypatch)
    _wplata_z_wyciagu(conn, faktura, "2026-03-01", "100.00")
    okres, _zdanie = korekty_vat.zastosuj_ulge_zle_dlugi(
        conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
    )
    assert okres == "2026-05"
    _zlozenie_jpk(conn, "2026-05", "2026-05-25T09:00:00")
    _wplata_z_wyciagu(conn, faktura, "2026-06-10", "6100.00")

    sprzedaz_maj, _ = korekty_vat.wiersze_okresu(conn, "2026-05")
    sprzedaz_czerwiec, _ = korekty_vat.wiersze_okresu(conn, "2026-06")
    assert [w.kwoty for w in sprzedaz_maj] == [{"k_19": Decimal("-9918.70"), "k_20": Decimal("-2281.30")}]
    assert [w.kwoty for w in sprzedaz_czerwiec] == [{"k_19": Decimal("4959.35"), "k_20": Decimal("1140.65")}]


def test_ulga_na_fakturze_zaplaconej_w_calosci_przed_ulga_to_odmowa(conn, monkeypatch):
    # Zapłata 12 300 zł (cała brutto) w marcu: nie ma nieuregulowanej części, więc ulga nie ma podstawy.
    oznacz_profil_vat(conn)
    faktura = _faktura_12300_do_ulgi(conn, monkeypatch)
    _wplata_z_wyciagu(conn, faktura, "2026-03-01", "12300.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zastosuj_ulge_zle_dlugi(
            conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
        )
    assert blad.value.kod == "korekty.zaplacona"


def test_ulga_zaplata_gotowka_przed_zlozeniem_jpk_znosi_minus(conn, monkeypatch):
    # Zapłata gotówką (vat_kasowy_zaplata) przed złożeniem to zapłata jak z wyciągu (wspólne źródło
    # zapłat sprzedaży): ulga się nie zapisuje w 05.
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2026-05-20', '1230.00')",
        (faktura,),
    )
    conn.commit()
    _zlozenie_jpk(conn, "2026-05", "2026-06-25T09:00:00")

    sprzedaz_maj, _ = korekty_vat.wiersze_okresu(conn, "2026-05")

    assert sprzedaz_maj == ()


def _zlozenie_rodzaj(conn, rodzaj, okres, zlozono):
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', ?, ?, ?, 'przyjete', 'recznie')",
        (rodzaj, okres, zlozono),
    )
    conn.commit()


def test_ulga_kwartalna_zaplata_po_zlozeniu_jpk_v7k_daje_plus_w_okresie_zaplaty(conn, monkeypatch):
    # Podatnik kwartalny: ulga w 05.2026 należy do II kwartału, którego deklaracja to JPK_V7K za 06. Złożony
    # 25.07.2026. Zapłata 10.08.2026 jest po złożeniu: minus zostaje w 05 (-1000 i -230), a zwrot wraca
    # w 08 (art. 89a ust. 3 i 4). Sam brak wpisu V7M nie może tu decydować.
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _zlozenie_rodzaj(conn, "JPK_V7K", "2026-06", "2026-07-25T09:00:00")
    _wplata_z_wyciagu(conn, faktura, "2026-08-10", "1230.00")

    sprzedaz_maj, _ = korekty_vat.wiersze_okresu(conn, "2026-05")
    sprzedaz_czerwiec, _ = korekty_vat.wiersze_okresu(conn, "2026-06")
    sprzedaz_sierpien, _ = korekty_vat.wiersze_okresu(conn, "2026-08")

    assert [w.kwoty for w in sprzedaz_maj] == [{"k_19": Decimal("-1000.00"), "k_20": Decimal("-230.00")}]
    assert sprzedaz_czerwiec == ()
    assert [w.kwoty for w in sprzedaz_sierpien] == [{"k_19": Decimal("1000.00"), "k_20": Decimal("230.00")}]


def test_ulga_kwartalna_zaplata_przed_zlozeniem_jpk_v7k_znosi_minus(conn, monkeypatch):
    # Zapłata 10.06.2026 jest przed złożeniem deklaracji za II kwartał (25.07.2026): znosi ulgę w 05, więc
    # ani 05, ani 06 nie ma wiersza ulgi.
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _zlozenie_rodzaj(conn, "JPK_V7K", "2026-06", "2026-07-25T09:00:00")
    _wplata_z_wyciagu(conn, faktura, "2026-06-10", "1230.00")

    sprzedaz_maj, _ = korekty_vat.wiersze_okresu(conn, "2026-05")
    sprzedaz_czerwiec, _ = korekty_vat.wiersze_okresu(conn, "2026-06")

    assert sprzedaz_maj == ()
    assert sprzedaz_czerwiec == ()


def test_ulga_zaplata_po_terminie_bez_wpisu_zlozenia_to_odmowa_w_obu_okresach(conn, monkeypatch):
    # Brak wpisu złożenia za 05, a zapłata 10.08.2026 jest po terminie JPK_V7M za 05 (25.06.2026): deklaracja
    # powinna już być złożona. Program nie wie, czy zapłata była przed złożeniem (znosi ulgę w 05), czy po nim
    # (zwrot w 08), więc odmawia w obu okresach, zamiast zgadywać datę złożenia.
    oznacz_profil_vat(conn)
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _wplata_z_wyciagu(conn, faktura, "2026-08-10", "1230.00")

    for okres in ("2026-05", "2026-08"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            korekty_vat.wiersze_okresu(conn, okres)
        assert blad.value.kod == "korekty.brak_zlozenia"


def test_dwa_zlozenia_za_okres_ulgi_to_odmowa_a_nie_wybor(conn, monkeypatch):
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _zlozenie_rodzaj(conn, "JPK_V7M", "2026-05", "2026-06-25T09:00:00")
    _zlozenie_rodzaj(conn, "JPK_V7K", "2026-06", "2026-07-25T09:00:00")
    _wplata_z_wyciagu(conn, faktura, "2026-08-10", "1230.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wiersze_okresu(conn, "2026-05")
    assert blad.value.kod == "korekty.zlozenie_sprzeczne"


def test_nadplata_ponad_brutto_to_odmowa_a_nie_ciecie(conn, monkeypatch):
    # 1230 zł i 40 zł odsetek w tym samym przelewie, dwa wpisy w maju: w ewidencji zapłat jest 1270 zł przy brutto
    # 1230 zł. Program nie wie, która część to zapłata za fakturę, więc odmawia zamiast ciąć do brutto.
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _zlozenie_rodzaj(conn, "JPK_V7M", "2026-05", "2026-06-25T09:00:00")
    _wplata_z_wyciagu(conn, faktura, "2026-05-20", "1230.00")
    _wplata_z_wyciagu(conn, faktura, "2026-05-21", "40.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wiersze_okresu(conn, "2026-05")
    assert blad.value.kod == "korekty.zaplata_ponad_brutto"


def _zakup_z_xml(conn, tmp_path, platnosc_xml, nr_ksef=None):
    # Faktura zakupu 1000 + 230 (brutto 1230), termin 10.01.2027 z XML. Plik FA(3) z podanym
    # elementem Platnosc; sam termin stubuje test, a zapłaty czyta prawdziwy plik.
    kwargs = {"nr_ksef": nr_ksef} if nr_ksef is not None else {}
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04", **kwargs
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    sciezka = tmp_path / f"zakup-{faktura}.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS_MAIN}"><Fa>{platnosc_xml}</Fa></Faktura>',
        encoding="utf-8",
    )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura))
    conn.commit()
    return faktura


def _termin_zakupu_stub(monkeypatch):
    monkeypatch.setattr(
        faktury_odtworz, "termin_platnosci_zakupu_z_xml", lambda _conn, _id: date(2027, 1, 10)
    )


def _wyplata_zakupu(conn, faktura, data, kwota):
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, "
        "typ_zrodla, hash_pozycji, faktura_zakupu_id) VALUES ('PL', ?, ?, 'x', 'x', 'mt940', ?, ?)",
        (data, kwota, f"hash-89b-{faktura}-{data}-{kwota}", faktura),
    )
    conn.commit()


def test_korekty_nabywcy_okresu_parsuje_kazdy_xml_zakupu_raz(conn, tmp_path, monkeypatch):
    # Trzy faktury zakupu z XML: dwa odczyty zaległości nie parsują plików drugi raz, więc licznik `etree.fromstring`
    # ma wynieść 3 (jedno parsowanie na plik), a nie 6. Pamięć odczytu czyści się przed testem.
    oznacz_profil_vat(conn)
    faktury_odtworz._platnosc_z_pliku_pamiec.cache_clear()
    for i in range(3):
        _zakup_z_xml(conn, tmp_path, "", nr_ksef=f"9999999999-20270104-ABCDEF12345{i}-A1")
    liczba = {"n": 0}
    oryginalny_fromstring = faktury_odtworz.etree.fromstring

    def licznik(*args, **kwargs):
        liczba["n"] += 1
        return oryginalny_fromstring(*args, **kwargs)

    monkeypatch.setattr(faktury_odtworz.etree, "fromstring", licznik)
    korekty_vat.korekty_nabywcy_okresu(conn, "2027-04")
    korekty_vat.korekty_nabywcy_okresu(conn, "2027-04")

    assert liczba["n"] == 3
    faktury_odtworz._platnosc_z_pliku_pamiec.cache_clear()


def test_zakup_zaplata_gotowka_w_terminie_znosi_k46(conn, monkeypatch):
    oznacz_profil_vat(conn)
    # Zakup 1230 zł brutto, termin 10.01.2027, 90 dni do 10.04.2027, koniec miesiąca 30.04. Zapłata
    # gotówką 1.03.2027 (zaplata_bez_rachunku) zamyka sprawę przed końcem tego miesiąca: K_46 nie ma.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    _termin_zakupu_stub(monkeypatch)
    monkeypatch.setattr(faktury_odtworz, "zaplaty_zakupu_z_xml", lambda _conn, _id, _brutto: [])
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, '2027-03-01', '1230.00')",
        (faktura,),
    )
    conn.commit()

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()


def test_zakup_termin_z_xml_bez_stubu_daje_k46_w_kwietniu(conn, tmp_path):
    # Zakup 1230 zł brutto (VAT 230, pełne), termin 10.01.2027 czytany z FA(3) Platnosc/TerminPlatnosci/Termin,
    # bez stubu. 90 dni od 10.01.2027 to 10.04.2027, okres kończy się 30.04.2027, a bez zapłaty K_46 = -230 zł
    # w 04.2027. Gdyby odczyt terminu zwracał None, K_46 znikałby bez żadnego błędu.
    oznacz_profil_vat(conn)
    _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><TerminPlatnosci><Termin>2027-01-10</Termin></TerminPlatnosci></Platnosc>",
    )

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert [w.kwoty for w in zakup_kwiecien] == [{"k_46": Decimal("-230.00")}]


def test_jeden_odczyt_po_zaplacie_w_transakcji_nie_pokazuje_starego_k46(conn, tmp_path):
    # Jeden odczyt bez zapisu daje K_46 = -230 zł. Zapłata 1 230 zł z 10.03.2027 w transakcji w tym samym bloku zamyka
    # sprawę przed końcem okresu 90. dnia, więc drugi odczyt nie może oddać wyniku z pamięci pierwszego.
    from eliczydlo.core import odczyt  # noqa: PLC0415
    from eliczydlo.core.transakcja import transakcja  # noqa: PLC0415

    oznacz_profil_vat(conn)
    faktura = _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><TerminPlatnosci><Termin>2027-01-10</Termin></TerminPlatnosci></Platnosc>",
    )

    with odczyt.jeden_odczyt(conn):
        _, zakup_przed = korekty_vat.wiersze_okresu(conn, "2027-04")
        with transakcja(conn):
            conn.execute(
                "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, '2027-03-10', '1230.00')",
                (faktura,),
            )
        _, zakup_po = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert [w.kwoty for w in zakup_przed] == [{"k_46": Decimal("-230.00")}]
    assert zakup_po == ()


def test_zakup_bez_zaplaty_daje_korekte_89b_wiec_zawieszenie_jej_nie_zwalnia(conn, tmp_path):
    # Art. 99 ust. 7b pkt 5: okres z korektą art. 89b (K_46) nie jest zwolniony, nawet w zawieszeniu. Zakup 1230 zł brutto
    # (VAT 230), termin 10.01.2027, bez zapłaty: K_46 = -230 zł w 04.2027 (90. dzień 10.04.2027, art. 89b ust. 1).
    # Pytanie zawieszenia o ten okres ma być prawdziwe, a w maju (bez korekty) fałszywe.
    oznacz_profil_vat(conn)
    _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><TerminPlatnosci><Termin>2027-01-10</Termin></TerminPlatnosci></Platnosc>",
    )

    assert korekty_vat.czy_korekty_zle_dlugi_w_okresie(conn, "2027-04") is True
    assert korekty_vat.czy_korekty_zle_dlugi_w_okresie(conn, "2027-05") is False


def test_zakup_zaplata_w_ostatnim_dniu_okresu_90_dnia_nie_daje_k46_ani_k47(conn, monkeypatch, tmp_path):
    # Art. 89b ust. 1a: zapłata najpóźniej w ostatnim dniu okresu, w którym upłynął 90. dzień, zamyka sprawę.
    # Termin 10.01.2027, 90. dzień 10.04.2027, okres to kwiecień, więc granica to 30.04.2027. Zapłata 1230 zł
    # 30.04.2027: brak K_46 w 04 i brak K_47 w 05.
    oznacz_profil_vat(conn)
    faktura = _zakup_z_xml(conn, tmp_path, "")
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-04-30", "-1230.00")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    _, zakup_maj = korekty_vat.wiersze_okresu(conn, "2027-05")

    assert zakup_kwiecien == ()
    assert zakup_maj == ()


def test_zakup_zaplata_dzien_po_granicy_90_dnia_daje_k46_i_k47(conn, monkeypatch, tmp_path):
    # Ta sama faktura 1230 zł, zapłata 1.05.2027, dzień po granicy: K_46 = -230 zł w 04.2027 (VAT nieopłacony na
    # koniec kwietnia) i K_47 = +230 zł w 05.2027 (art. 89b ust. 1 i 4).
    oznacz_profil_vat(conn)
    faktura = _zakup_z_xml(conn, tmp_path, "")
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-05-01", "-1230.00")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    _, zakup_maj = korekty_vat.wiersze_okresu(conn, "2027-05")

    assert [w.kwoty for w in zakup_kwiecien] == [{"k_46": Decimal("-230.00")}]
    assert [w.kwoty for w in zakup_maj] == [{"k_47": Decimal("230.00")}]


def test_zakup_kwartalny_zaplata_30_06_nie_daje_k46_ani_k47(conn, monkeypatch, tmp_path):
    # Podatnik kwartalny: 90. dzień 10.04.2027 przypada w II kwartale, granica to 30.06.2027 (art. 89b ust. 1a).
    # Zapłata 30.06.2027 zamyka sprawę: brak K_46 w 06 i brak K_47 w 07.
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _zakup_z_xml(conn, tmp_path, "")
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-06-30", "-1230.00")

    _, zakup_czerwiec = korekty_vat.wiersze_okresu(conn, "2027-06")
    _, zakup_lipiec = korekty_vat.wiersze_okresu(conn, "2027-07")

    assert zakup_czerwiec == ()
    assert zakup_lipiec == ()


def test_zakup_kwartalny_zaplata_1_07_daje_k46_w_czerwcu_i_k47_w_lipcu(conn, monkeypatch, tmp_path):
    # Ta sama granica, zapłata 1.07.2027 dzień po końcu kwartału: K_46 = -230 zł w 06.2027 (ostatni miesiąc
    # kwartału), K_47 = +230 zł w 07.2027 (art. 89b ust. 1 i 4).
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _zakup_z_xml(conn, tmp_path, "")
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-07-01", "-1230.00")

    _, zakup_czerwiec = korekty_vat.wiersze_okresu(conn, "2027-06")
    _, zakup_lipiec = korekty_vat.wiersze_okresu(conn, "2027-07")

    assert [w.kwoty for w in zakup_czerwiec] == [{"k_46": Decimal("-230.00")}]
    assert [w.kwoty for w in zakup_lipiec] == [{"k_47": Decimal("230.00")}]


def test_zakup_zaplata_czesciowa_w_terminie_zmniejsza_k46_a_reszta_daje_k47(conn, monkeypatch):
    oznacz_profil_vat(conn)
    # 615 zł brutto zapłacone 1.03.2027 w terminie: połowa VAT (115 zł) jest już zapłacona, więc K_46 w 04.2027
    # to -115 zł. Druga połowa, 615 zł zapłacone 3.05.2027, daje K_47 = 115 zł w 05.2027 (art. 89b ust. 1 i 4).
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    _termin_zakupu_stub(monkeypatch)
    monkeypatch.setattr(faktury_odtworz, "zaplaty_zakupu_z_xml", lambda _conn, _id, _brutto: [])
    _wyplata_zakupu(conn, faktura, "2027-03-01", "-615.00")
    _wyplata_zakupu(conn, faktura, "2027-05-03", "-615.00")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    _, zakup_maj = korekty_vat.wiersze_okresu(conn, "2027-05")

    assert [w.kwoty for w in zakup_kwiecien] == [{"k_46": Decimal("-115.00")}]
    assert [w.kwoty for w in zakup_maj] == [{"k_47": Decimal("115.00")}]


def test_zakup_zaplacono_w_xml_liczy_sie_jako_zaplata_w_terminie(conn, monkeypatch, tmp_path):
    oznacz_profil_vat(conn)
    # Dokument FA(3) mówi 'zapłacono' 3.03.2027 (Platnosc/Zaplacono i DataZaplaty), a w ewidencji nic
    # nie ma. Zapłata z dokumentu jest dowodem: w terminie, więc K_46 nie powstaje.
    _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><Zaplacono>1</Zaplacono><DataZaplaty>2027-03-03</DataZaplaty></Platnosc>",
    )
    _termin_zakupu_stub(monkeypatch)

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()


def test_zakup_zaplata_z_xml_i_z_wyciagu_ta_sama_liczy_sie_raz(conn, monkeypatch, tmp_path):
    oznacz_profil_vat(conn)
    # Ta sama wpłata 3.05.2027 w wyciągu i w XML: liczy się raz, więc K_47 to 230 zł, a nie 460 zł.
    faktura = _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><Zaplacono>1</Zaplacono><DataZaplaty>2027-05-03</DataZaplaty></Platnosc>",
    )
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-05-03", "-1230.00")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    _, zakup_maj = korekty_vat.wiersze_okresu(conn, "2027-05")

    assert [w.kwoty for w in zakup_kwiecien] == [{"k_46": Decimal("-230.00")}]
    assert [w.kwoty for w in zakup_maj] == [{"k_47": Decimal("230.00")}]


def test_zakup_zaplacono_w_xml_bez_daty_to_odmowa(conn, monkeypatch, tmp_path):
    # 'Zapłacono' bez daty nie dowodzi, kiedy zapłacono, więc korekty nie da się ustalić: program odmawia,
    # zamiast uznać, że zapłacono w terminie albo nie zapłacono wcale.
    _zakup_z_xml(conn, tmp_path, "<Platnosc><Zaplacono>1</Zaplacono></Platnosc>")
    _termin_zakupu_stub(monkeypatch)

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wiersze_okresu(conn, "2027-04")
    assert blad.value.kod == "korekty.platnosc_xml_nieczytelna"


def test_zakup_uszkodzony_xml_to_odmowa(conn, tmp_path):
    # Plik, który jest, ale nie jest FA(3), to odmowa: bez terminu nie ma 90 dni. Brak pliku to inna gałąź (test niżej).
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    sciezka = tmp_path / "zepsuty.xml"
    sciezka.write_text("to nie jest xml", encoding="utf-8")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wiersze_okresu(conn, "2027-04")
    assert blad.value.kod == "korekty.brak_terminu_zakupu"


def _zakup_bez_xml(conn, sciezka):
    # Zakup 1000 + VAT 230 w 01.2027 z prawem pełnym, bez czytelnego XML: program nie zna terminu. Faktura spoza KSeF
    # ma w bazie pustą ścieżkę, bo kolumna `sciezka_xml` jest NOT NULL.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (sciezka, faktura))
    conn.commit()
    return faktura


def test_zakup_bez_sciezki_xml_idzie_do_wyjasnien_a_nie_znika(conn):
    # Faktura spoza KSeF nie ma XML. Dawniej `termin is None` pomijał ją bez śladów: 90-dniowa korekta art. 89b
    # przepadała bez komunikatu. Teraz pozycja `brak_xml` jest w wyjaśnieniach, a K_46 nie wchodzi do JPK.
    oznacz_profil_vat(conn)
    faktura = _zakup_bez_xml(conn, "")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()
    assert [(w.faktura_id, w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        (faktura, "brak_xml", Decimal("230.00"))
    ]


def test_zakup_z_brakiem_pliku_xml_idzie_do_wyjasnien(conn, tmp_path):
    # Baza odtworzona z kopii bez plików XML: ścieżka w bazie jest, plik nie ma. Skutek jak przy braku ścieżki.
    oznacz_profil_vat(conn)
    faktura = _zakup_bez_xml(conn, str(tmp_path / "nie-ma.xml"))

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()
    assert [(w.faktura_id, w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        (faktura, "brak_xml", Decimal("230.00"))
    ]


def test_zakup_zaplacono_w_xml_i_przelew_o_dzien_pozniej_to_jedna_zaplata(conn, monkeypatch, tmp_path):
    oznacz_profil_vat(conn)
    # Dokument mówi 'zapłacono' 1.03.2027, a przelew z wyciągu z datą waluty 2.03 to ta sama wpłata 1230 zł.
    # Liczy się raz (1230, a nie 2460), więc w terminie nie ma K_46 ani nadwyżki i program nie odmawia.
    faktura = _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><Zaplacono>1</Zaplacono><DataZaplaty>2027-03-01</DataZaplaty></Platnosc>",
    )
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-03-02", "-1230.00")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-04") == ()


def test_zakup_czesciowa_zaplata_z_xml_o_innej_dacie_liczy_sie_raz(conn, monkeypatch, tmp_path):
    oznacz_profil_vat(conn)
    # Dwie wpłaty po 615 zł. XML zna pierwszą z datą 1.03, wyciąg ma tę samą wpłatę z datą 2.03, więc liczy się
    # raz. K_46 w 04 to -115 (połowa VAT zapłacona w terminie), K_47 w 05 to 115. Różnica dat idzie do wyjaśnienia.
    faktura = _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><ZnacznikZaplatyCzesciowej>1</ZnacznikZaplatyCzesciowej>"
        "<ZaplataCzesciowa><KwotaZaplatyCzesciowej>615.00</KwotaZaplatyCzesciowej>"
        "<DataZaplatyCzesciowej>2027-03-01</DataZaplatyCzesciowej></ZaplataCzesciowa></Platnosc>",
    )
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-03-02", "-615.00")
    _wyplata_zakupu(conn, faktura, "2027-05-03", "-615.00")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    _, zakup_maj = korekty_vat.wiersze_okresu(conn, "2027-05")

    assert [w.kwoty for w in zakup_kwiecien] == [{"k_46": Decimal("-115.00")}]
    assert [w.kwoty for w in zakup_maj] == [{"k_47": Decimal("115.00")}]
    assert [(w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        ("data_w_xml", Decimal("615.00"))
    ]


def test_faktura_korygujaca_na_minus_nie_zatrzymuje_jpk_i_idzie_do_wyjasnien(conn, monkeypatch):
    # KOR na -1000 netto i -230 VAT, zaksięgowana w 03.2027. Program nie liczy dla niej K_46 (zmniejszałby
    # VAT faktury pierwotnej, a tego nie łączy sam) i nie odmawia JPK: pozycja do wyjaśnienia w 03.2027.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="-1000.00", vat="-230.00", data="2027-03-04", przyjecie_ksef="2027-03-04"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    _termin_zakupu_stub(monkeypatch)

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    wyjasnienia = korekty_vat.wyjasnienia_okresu(conn, "2027-03")

    assert zakup_kwiecien == ()
    assert [(w.rodzaj, w.kwota) for w in wyjasnienia] == [("korekta_na_minus", Decimal("-230.00"))]


def test_zakup_z_kilkoma_ratami_nie_liczy_k46_od_pierwszej_raty(conn, tmp_path):
    # Zakup 1230 zł brutto (VAT 230) z dwiema ratami: 10.01.2027 i 10.05.2027. FA(3) nie podaje kwoty każdej
    # raty, więc program nie wie, która część VAT jest po 90 dniach. Od pierwszej raty K_46 = −230 wypadłoby
    # w 04.2027 (10.01 + 90 dni = 10.04). Teraz K_46 nie ma, a pozycja idzie do wyjaśnień w 04.2027 z kwotą 230,00.
    oznacz_profil_vat(conn)
    faktura = _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><TerminPlatnosci><Termin>2027-01-10</Termin></TerminPlatnosci>"
        "<TerminPlatnosci><Termin>2027-05-10</Termin></TerminPlatnosci></Platnosc>",
    )

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()
    assert [(w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        ("wiele_terminow", Decimal("230.00"))
    ]


def test_zakup_z_ratami_zaplacony_w_calosci_nie_jest_pozycja_do_wyjasnienia(conn, tmp_path):
    # Ta sama faktura 1230 zł z ratami 10.01 i 10.05.2027, zapłacona w całości wyciągiem 10.03.2027. Nie ma czego
    # rozliczać po 90 dniach, więc pozycja 'wiele_terminow' nie wchodzi do wyjaśnień w 04.2027.
    oznacz_profil_vat(conn)
    faktura = _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><TerminPlatnosci><Termin>2027-01-10</Termin></TerminPlatnosci>"
        "<TerminPlatnosci><Termin>2027-05-10</Termin></TerminPlatnosci></Platnosc>",
    )
    _wyplata_zakupu(conn, faktura, "2027-03-10", "-1230.00")

    assert [w for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04") if w.rodzaj == "wiele_terminow"] == []


def test_zakup_z_trzema_ratami_wchodzi_do_wyjasnien_tylko_w_okresach_90_dnia(conn, tmp_path):
    # Raty 10.01, 10.02 i 10.03.2027 z brutto 1230 zł (VAT 230 zł). 90. dzień każdej raty wypada: 10.01 + 90 dni to
    # 10.04.2027 (04), 10.02 + 90 to 11.05.2027 (05), 10.03 + 90 to 8.06.2027 (06). Pozycja 'wiele_terminow' na 230 zł
    # wchodzi tylko w te trzy okresy, a w 03.2027 i 07.2027 nie ma jej wcale.
    oznacz_profil_vat(conn)
    faktura = _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><TerminPlatnosci><Termin>2027-01-10</Termin></TerminPlatnosci>"
        "<TerminPlatnosci><Termin>2027-02-10</Termin></TerminPlatnosci>"
        "<TerminPlatnosci><Termin>2027-03-10</Termin></TerminPlatnosci></Platnosc>",
    )

    for okres in ("2027-03", "2027-04", "2027-05", "2027-06", "2027-07"):
        wiele = [
            (w.rodzaj, w.faktura_id, w.kwota)
            for w in korekty_vat.wyjasnienia_okresu(conn, okres)
            if w.rodzaj == "wiele_terminow"
        ]
        oczekiwane = [("wiele_terminow", faktura, Decimal("230.00"))] if okres in ("2027-04", "2027-05", "2027-06") else []
        assert wiele == oczekiwane, okres


def test_kor_zerujaca_brutto_z_innym_vat_to_pozycja_a_nie_odmowa(conn, monkeypatch, tmp_path):
    # Zakup 1230 zł brutto (VAT 230). Korekta na minus zeruje brutto (netto -1070, VAT -160, brutto -1230), ale VAT po niej
    # to 70 zł. Odmowa blokowałaby cały JPK: program zgłasza różnicę jako pozycję do wyjaśnienia w 04.2027, bez K_46.
    oznacz_profil_vat(conn)
    _zakup_z_xml(conn, tmp_path, "")
    _kor_zakupu_z_xml(
        conn, tmp_path, data="2027-02-10", korygowana_ksef=_NR_KSEF_PIERWOTNEJ, netto="-1070.00", vat="-160.00"
    )
    _termin_zakupu_stub(monkeypatch)

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()
    assert [(w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        ("korekta_na_minus", Decimal("70.00"))
    ]


def test_zakup_starszy_niz_dwa_lata_z_zaplata_w_okresie_daje_k47(conn, monkeypatch):
    # Faktura zakupu 1000 + 230 z 10.01.2024, termin 10.02.2024 (stub), zapłata wyciągiem 10.03.2026. Art. 89b ust. 4
    # pozwala zwiększyć podatek naliczony w okresie zapłaty bez limitu od daty faktury: K_47 = 230 zł w 03.2026.
    # Kandydaci z ostatnich dwóch lat od wystawienia takiej zapłaty nie widzieli.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2024-01-10", przyjecie_ksef="2024-01-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_zakupu_z_xml", lambda _conn, _id: date(2024, 2, 10))
    monkeypatch.setattr(faktury_odtworz, "zaplaty_zakupu_z_xml", lambda _conn, _id, _brutto: [])
    _wyplata_zakupu(conn, faktura, "2026-03-10", "-1230.00")

    _, zakup = korekty_vat.wiersze_okresu(conn, "2026-03")

    assert [w.kwoty for w in zakup] == [{"k_47": Decimal("230.00")}]


def test_zakup_metody_kasowej_nie_ma_k46(conn, monkeypatch):
    # Zakup na metodzie kasowej (kasowa = 1) odlicza VAT dopiero przy zapłacie. Nieopłacony nie
    # jest VAT do odliczenia, więc korekta art. 89b go nie dotyczy.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE rejestr_vat_zakup SET kasowa = 1 WHERE faktura_zakupu_id = ?", (faktura,))
    conn.commit()
    _termin_zakupu_stub(monkeypatch)
    monkeypatch.setattr(faktury_odtworz, "zaplaty_zakupu_z_xml", lambda _conn, _id, _brutto: [])

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()


_NR_KSEF_PIERWOTNEJ = "9999999999-20260905-ABCDEF123456-A1"


def _kor_zakupu_z_xml(conn, tmp_path, *, data, korygowana_ksef, druga_ksef=None, netto="-100.00", vat="-23.00"):
    # Domyślnie faktura korygująca na minus: netto -100, VAT -23, brutto -123. XML FA(3) z RodzajFaktury KOR i numerem
    # KSeF faktury pierwotnej w DaneFaKorygowanej: po tym numerze program łączy korektę z fakturą zakupu.
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef="KOR-89B-1", netto=netto, vat=vat, data=data, przyjecie_ksef=data
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    korygowane = "".join(
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{numer}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        for numer in (korygowana_ksef, druga_ksef)
        if numer is not None
    )
    sciezka = tmp_path / f"kor-{faktura}.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS_MAIN}"><Fa>'
        f"<RodzajFaktury>KOR</RodzajFaktury>{korygowane}"
        "</Fa></Faktura>",
        encoding="utf-8",
    )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura))
    conn.commit()
    return faktura


def test_zakup_dwie_raty_z_xml_i_z_wyciagu_nie_znosza_sie(conn, monkeypatch, tmp_path):
    # Dwie raty po 615 zł (brutto 1230, VAT 230): wyciąg 1.03.2027 i XML 3.03.2027. Ta sama kwota, inna data, więc
    # to dwie wpłaty i obie się liczą: 1230 zł zapłacone w terminie, K_46 nie ma. Poprzedni program brał ratę z XML
    # za duplikat wpisu, zostawiał 615 zł nieopłacone i wpisywał K_46 = -115 zł.
    oznacz_profil_vat(conn)
    faktura = _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><ZnacznikZaplatyCzesciowej>1</ZnacznikZaplatyCzesciowej>"
        "<ZaplataCzesciowa><KwotaZaplatyCzesciowej>615.00</KwotaZaplatyCzesciowej>"
        "<DataZaplatyCzesciowej>2027-03-03</DataZaplatyCzesciowej></ZaplataCzesciowa></Platnosc>",
    )
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-03-01", "-615.00")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()
    assert [(w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        ("data_w_xml", Decimal("615.00"))
    ]


def test_zakup_dublet_z_xml_przy_sumie_ponad_brutto_jest_pomijany(conn, monkeypatch, tmp_path):
    # Wyciąg: 615 zł 1.03 i 615 zł 20.03; XML: 615 zł 3.03. Razem 1845 zł przy brutto 1230 zł. Wpis XML o kwocie
    # wpisu ewidencji i innej dacie to duplikat, więc odpada. Zostają 1230 zł zapłacone w terminie: K_46 nie ma.
    oznacz_profil_vat(conn)
    faktura = _zakup_z_xml(
        conn,
        tmp_path,
        "<Platnosc><ZnacznikZaplatyCzesciowej>1</ZnacznikZaplatyCzesciowej>"
        "<ZaplataCzesciowa><KwotaZaplatyCzesciowej>615.00</KwotaZaplatyCzesciowej>"
        "<DataZaplatyCzesciowej>2027-03-03</DataZaplatyCzesciowej></ZaplataCzesciowa></Platnosc>",
    )
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-03-01", "-615.00")
    _wyplata_zakupu(conn, faktura, "2027-03-20", "-615.00")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert zakup_kwiecien == ()
    assert [(w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        ("data_w_xml", Decimal("615.00"))
    ]


def test_zakup_kor_na_minus_zmniejsza_brutto_i_vat_przed_koncem_okresu_90(conn, monkeypatch, tmp_path):
    # Zakup 1230 zł brutto (VAT 230), termin 10.01.2027, 90 dni do 10.04.2027. Korekta na minus z 10.02.2027 (brutto
    # -123, VAT -23) wskazuje tę fakturę w XML. Po korekcie brutto 1107 zł, VAT 207 zł, bez zapłat: K_46 = -207 zł
    # w 04.2027, a nie -230 zł (art. 89b ust. 1, odliczenie i należność po korekcie).
    oznacz_profil_vat(conn)
    _zakup_z_xml(conn, tmp_path, "")
    _kor_zakupu_z_xml(conn, tmp_path, data="2027-02-10", korygowana_ksef=_NR_KSEF_PIERWOTNEJ)
    _termin_zakupu_stub(monkeypatch)

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")

    assert [w.kwoty for w in zakup_kwiecien] == [{"k_46": Decimal("-207.00")}]
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-04") == ()


def test_zakup_kor_zbiorcza_nie_zatrzymuje_jpk_i_idzie_do_wyjasnien(conn, monkeypatch, tmp_path):
    # Rabat za okres: jedna korekta na minus (VAT -23) wskazuje dwie faktury. Program nie dzieli jej między nie,
    # więc K_46 zostaje od kwot przed korektą (-230 zł w 04.2027), a korekta idzie do wyjaśnienia w 02.2027.
    oznacz_profil_vat(conn)
    _zakup_z_xml(conn, tmp_path, "")
    _kor_zakupu_z_xml(
        conn, tmp_path, data="2027-02-10", korygowana_ksef=_NR_KSEF_PIERWOTNEJ,
        druga_ksef="9999999999-20260906-ABCDEF123457-B2",
    )
    _termin_zakupu_stub(monkeypatch)

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    (wyjasnienie,) = korekty_vat.wyjasnienia_okresu(conn, "2027-02")

    assert [w.kwoty for w in zakup_kwiecien] == [{"k_46": Decimal("-230.00")}]
    assert (wyjasnienie.rodzaj, wyjasnienie.kwota) == ("korekta_na_minus", Decimal("-23.00"))
    assert "wskazuje 2 faktury" in wyjasnienie.powod


def test_zakup_kor_po_koncu_okresu_90_dnia_to_pytanie(conn, monkeypatch, tmp_path):
    # Ta sama faktura 1230 zł: K_46 = -230 zł w 04.2027, liczony od kwot przed korektą. Korekta na minus z 10.05.2027
    # (VAT -23) przychodzi po końcu okresu 90. dnia, więc nie zmienia K_46 i idzie do wyjaśnienia w 05.2027: program
    # nie rozdziela jej między okresy sam.
    oznacz_profil_vat(conn)
    _zakup_z_xml(conn, tmp_path, "")
    _kor_zakupu_z_xml(conn, tmp_path, data="2027-05-10", korygowana_ksef=_NR_KSEF_PIERWOTNEJ)
    _termin_zakupu_stub(monkeypatch)

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    _, zakup_maj = korekty_vat.wiersze_okresu(conn, "2027-05")

    assert [w.kwoty for w in zakup_kwiecien] == [{"k_46": Decimal("-230.00")}]
    assert zakup_maj == ()
    assert [(w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-05")] == [
        ("korekta_na_minus", Decimal("-23.00"))
    ]


def test_zakup_kwartalny_zaplata_do_konca_kwartalu_nie_daje_k46(conn, monkeypatch, tmp_path):
    # Podatnik kwartalny. Zakup 1230 zł, 90. dzień 10.04.2027 przypada w II kwartale, który kończy się 30.06.2027.
    # Zapłata 20.06.2027 jest w kwartale, więc w terminie (art. 89b ust. 1a): K_46 nie ma ani w 04, ani w 06.
    # Miesięczny podatnik dostałby K_46 = -230 w 04 i K_47 = +230 w 06.
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _zakup_z_xml(conn, tmp_path, "")
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-06-20", "-1230.00")

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    _, zakup_czerwiec = korekty_vat.wiersze_okresu(conn, "2027-06")

    assert zakup_kwiecien == ()
    assert zakup_czerwiec == ()


def test_zakup_kwartalny_nieoplacona_k46_w_ostatnim_miesiacu_kwartalu_i_k47_w_zaplacie(
    conn, monkeypatch, tmp_path
):
    # Ten sam zakup bez zapłaty do końca kwartału: K_46 = -230 zł w 06.2027 (ostatni miesiąc kwartału, bo JPK_V7K
    # składa się za kwartał), a nie w 04. Zapłata 10.08.2027 po kwartale daje K_47 = +230 zł w 08.2027.
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _zakup_z_xml(conn, tmp_path, "")
    _termin_zakupu_stub(monkeypatch)

    _, zakup_kwiecien = korekty_vat.wiersze_okresu(conn, "2027-04")
    _, zakup_czerwiec = korekty_vat.wiersze_okresu(conn, "2027-06")
    assert zakup_kwiecien == ()
    assert [w.kwoty for w in zakup_czerwiec] == [{"k_46": Decimal("-230.00")}]

    _wyplata_zakupu(conn, faktura, "2027-08-10", "-1230.00")
    _, zakup_czerwiec = korekty_vat.wiersze_okresu(conn, "2027-06")
    _, zakup_sierpien = korekty_vat.wiersze_okresu(conn, "2027-08")

    assert [w.kwoty for w in zakup_czerwiec] == [{"k_46": Decimal("-230.00")}]
    assert [w.kwoty for w in zakup_sierpien] == [{"k_47": Decimal("230.00")}]


def test_zakup_zaplaty_ewidencji_ponad_brutto_to_odmowa(conn, monkeypatch, tmp_path):
    # Wyciąg: 1000 zł i 300 zł w marcu 2027 przy brutto 1230 zł. Suma 1300 zł przekracza brutto. Program nie wie,
    # która część to zapłata za fakturę, więc odmawia, a nie tnie do 1230 zł.
    oznacz_profil_vat(conn)
    faktura = _zakup_z_xml(conn, tmp_path, "")
    _termin_zakupu_stub(monkeypatch)
    _wyplata_zakupu(conn, faktura, "2027-03-01", "-1000.00")
    _wyplata_zakupu(conn, faktura, "2027-03-02", "-300.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wiersze_okresu(conn, "2027-04")
    assert blad.value.kod == "korekty.zaplata_ponad_brutto"


def test_ulga_zaplata_bez_zlozenia_przed_terminem_to_pytanie(conn, monkeypatch):
    # Ulga w 05.2026 (1230 zł brutto), brak wpisu złożenia JPK za 05. Zapłata 10.06.2026 jest po końcu maja, ale
    # przed terminem JPK_V7M (25.06.2026). Brak wpisu nie znaczy, że deklaracja była złożona przed zapłatą: zapłata
    # liczy się jako przed złożeniem (znosi ulgę), a pozycja idzie do wyjaśnienia w 06.2026.
    oznacz_profil_vat(conn)
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _wplata_z_wyciagu(conn, faktura, "2026-06-10", "1230.00")

    sprzedaz_maj, _ = korekty_vat.wiersze_okresu(conn, "2026-05")
    sprzedaz_czerwiec, _ = korekty_vat.wiersze_okresu(conn, "2026-06")

    assert sprzedaz_maj == ()
    assert sprzedaz_czerwiec == ()
    assert [(w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2026-06")] == [
        ("brak_zlozenia", Decimal("1230.00"))
    ]


def test_ulga_zaplata_bez_zlozenia_po_terminie_to_odmowa(conn, monkeypatch):
    # Ta sama ulga, zapłata 20.07.2026, po terminie JPK_V7M za 05 (25.06.2026) i bez wpisu złożenia. Deklaracja
    # powinna już być złożona, więc program odmawia i pokazuje wpis do dodania, zamiast zgadywać datę złożenia.
    oznacz_profil_vat(conn)
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    _wplata_z_wyciagu(conn, faktura, "2026-07-20", "1230.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wiersze_okresu(conn, "2026-05")
    assert blad.value.kod == "korekty.brak_zlozenia"


# --- udział pojazdu z rejestru stawek: jedna reguła dla zapisu, zmiany i wyboru „pojazd-50” ---


def _udzial_z_rejestru(monkeypatch, wartosc: Decimal) -> None:
    nowe = tuple(
        replace(r, wartosc=wartosc) if r.klucz == rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)


def test_pojazd_50_zapisuje_udzial_z_rejestru_a_nie_stala(conn, monkeypatch):
    # Rejestr stawek (i etykieta w oknie) mówi 100 % (wartość 1). Tabela `rejestr_vat_pojazd` przyjmuje udział wyłącznie
    # 0,5 albo 1 (migracja 0164, art. 86a ust. 1 i 3: pojazd odlicza 50 % albo 100 %), więc scena nie może dać innej
    # wartości. Zapis bierze wartość z rejestru: 1 × 230,00 zł = 230,00 zł pełnego odliczenia. Stała 0,5 dałaby
    # 115,00 zł (częściowe), czyli inny wynik niż z rejestru.
    _udzial_z_rejestru(monkeypatch, Decimal("1"))
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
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
    assert tuple(wiersz) == ("pelne", None, "230.00")
    assert conn.execute("SELECT udzial FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (faktura,)).fetchone()[0] == "1"


def test_wybor_pojazd_50_w_formularzu_idzie_z_rejestru(conn, monkeypatch):
    # Wybór „pojazd-50” w formularzu liczy to samo co zapis pojazdu: udział z rejestru (30 %) razy proporcja art. 90
    # roku 2027. Obrót 2026: 80 000 zł z prawem i 20 000 zł zwolnione, więc proporcja 80 %. Ręcznie: 0,3 × 0,8 = 0,24.
    # Samo 0,3, bez proporcji, byłoby błędem.
    _udzial_z_rejestru(monkeypatch, Decimal("0.3"))
    sprzedaz = _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "80000.00", "18400.00"),), data="2026-06-10")
    rv.zasilanie_sprzedaz(conn, sprzedaz)
    zwolniona = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("zw", "20000.00", "0.00"),), data="2026-07-10"
    )
    rv.zasilanie_sprzedaz(conn, zwolniona)

    assert prawo_odliczenia.prawo_do_odliczenia(conn, "pojazd-50", 2027) == (
        "czesciowe",
        Decimal("0.24"),
        "pojazd_86a",
        Decimal("0.3"),
    )


def test_wybor_pojazd_50_bez_proporcji_odmawia(conn):
    # Sprzedaż 2026 mieszana (10 000 zł z prawem i 10 000 zł zwolnione) przy obrocie poniżej 30 000 zł: proporcja
    # art. 90 na 2027 jest szacunkowa (ust. 8), a program jej nie zgaduje. Zwolnienie w 2026 wyklucza regułę bez zwolnień.
    _sprzedaz_roku(conn, 2026, netto="10000.00", vat="2300.00", zwolnione="10000.00")
    _sprzedaz_roku(conn, 2027, netto="1000.00", vat="230.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(conn, "pojazd-50", 2027)
    assert blad.value.kod == "rejestr_vat.nabycie_proporcja"


def _sprzedaz_roku(conn, rok, *, netto, vat, zwolnione="0.00"):
    """Sprzedaż roku `rok` do obrotu: opodatkowana 23 % (netto `netto`, VAT `vat`) i zwolniona `zwolnione` (K_10)."""
    rv.zasilanie_sprzedaz(
        conn, _dodaj_fakture_sprzedazy(conn, numer=f"FV/{rok}/1", pozycje=(("23", netto, vat),), data=f"{rok}-06-10")
    )
    if Decimal(zwolnione) != 0:
        rv.zasilanie_sprzedaz(
            conn,
            _dodaj_fakture_sprzedazy(
                conn, numer=f"FV/{rok}/2", pozycje=(("zw", zwolnione, "0.00"),), data=f"{rok}-07-10"
            ),
        )


def _wiersz_sprzed_udzialu(conn, faktura):
    """Zakup 90 % z importu sprzed migracji 0407 i 0452: bez źródła proporcji, z udziałem `nieznany`."""
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.9"), podstawa_czesciowego="art90"
    )
    conn.execute(
        "UPDATE rejestr_vat_zakup SET podstawa_czesciowego = NULL, udzial_pojazdu = 'nieznany' "
        "WHERE faktura_zakupu_id = ?",
        (faktura,),
    )


def _zakup_pojazd_50(conn, *, proporcja_wstepna):
    """Zakup 2026 z importu usług, VAT 2 300 zł, z wyborem pojazd-50. Zapisana proporcja to udział 50 % razy proporcja
    wstępna (jak w `prawo_odliczenia`), a udział trafia do wiersza. Zwykłe zasilanie zakupu, potem udział jak przy
    imporcie."""
    faktura = _dodaj_fakture_zakupu(conn, netto="10000.00", vat="2300.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal(proporcja_wstepna),
        podstawa_czesciowego="pojazd_86a",
    )
    conn.execute("UPDATE rejestr_vat_zakup SET udzial_pojazdu = '0.5' WHERE faktura_zakupu_id = ?", (faktura,))
    return faktura


def test_pojazd_50_60_na_60_nie_daje_korekty_rocznej(conn):
    # Wstępna 60 %, roku 60 %: odliczone 0,5 × 0,6 × 2 300 = 690 zł w obu. Korekta 0. Bez udziału program
    # porównywał 0,3 (zapisane) z 0,6 (rok): nieodliczony 1 610 − 920 = +690 zł, czyli podwójne odliczenie.
    _sprzedaz_roku(conn, 2026, netto="60000.00", vat="13800.00", zwolnione="40000.00")
    _zakup_pojazd_50(conn, proporcja_wstepna="0.3")
    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {}


def test_pojazd_50_100_na_100_nie_daje_korekty_rocznej(conn):
    # Wstępna 100 %, roku 100 %: odliczone 0,5 × 2 300 = 1 150 zł w obu. Korekta 0. Stary kod dał +1 150 zł
    # (1 150 − 0, bo proporcja 100 % kasowała cały VAT jako pełny).
    _sprzedaz_roku(conn, 2026, netto="100000.00", vat="23000.00")
    _zakup_pojazd_50(conn, proporcja_wstepna="0.5")
    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {}


def test_pojazd_50_60_na_80_daje_plus_230(conn):
    # Wstępna 60 %: odliczone 0,5 × 0,6 × 2 300 = 690 zł. Roku 80 %: 0,5 × 0,8 × 2 300 = 920 zł. Korekta +230 zł.
    _sprzedaz_roku(conn, 2026, netto="80000.00", vat="18400.00", zwolnione="20000.00")
    faktura = _zakup_pojazd_50(conn, proporcja_wstepna="0.3")
    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {faktura: Decimal("230.00")}


def test_paliwo_pojazd_80_na_50_daje_minus_3450(conn):
    # Wydatek na pojazd (paliwo), VAT 23 000 zł, udział 50 %. Proporcja wstępna 80 % z roku 2025: odliczone
    # 0,5 × 0,8 × 23 000 = 9 200 zł. Proporcja roku 50 %: 0,5 × 0,5 × 23 000 = 5 750 zł. Korekta 5 750 − 9 200 = −3 450 zł.
    _sprzedaz_roku(conn, 2025, netto="80000.00", vat="18400.00", zwolnione="20000.00")
    _sprzedaz_roku(conn, 2026, netto="50000.00", vat="11500.00", zwolnione="50000.00")
    faktura = _dodaj_fakture_zakupu(
        conn, netto="100000.00", vat="23000.00", data="2026-01-20", przyjecie_ksef="2026-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00002",
        rodzaj_wiersza="wydatek",
        udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )
    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {faktura: Decimal("-3450.00")}


def test_wiersz_bez_zapisanego_udzialu_nie_dostaje_kwoty_tylko_wyjasnienie(conn, monkeypatch):
    # Wiersz z częściowym prawem zapisany przed udziałem pojazdu: nie wiadomo, czy to pojazd-50, więc korekty nie liczy.
    # Pozycja trafia do wyjaśnień przy korekcie stycznia, a nie do kwoty K_45.
    oznacz_profil_vat(conn)
    _sprzedaz_roku(conn, 2026, netto="50000.00", vat="11500.00", zwolnione="50000.00")
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    # Dokument bez terminu płatności: bez tego zakup bez pliku XML dostałby też pozycję `brak_xml` (art. 89b).
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_zakupu_z_xml", lambda _conn, _id: None)
    _wiersz_sprzed_udzialu(conn, faktura)
    wynik = korekty_vat.korekty_roczne(conn, 2026)
    assert wynik.zakup == {}
    assert [(n.strona, n.wiersz_id) for n in wynik.nieznane] == [("zakup", faktura)]
    pozycje = korekty_vat.wyjasnienia_okresu(conn, "2027-01")
    assert [(p.rodzaj, p.strona, p.faktura_id) for p in pozycje] == [("udzial_nieznany", "zakup", faktura)]
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-02") == ()


def test_bez_zwolnien_w_roku_poprzednim_i_biezacym_daje_sam_udzial(conn):
    # Nowa JDG: w 2026 brak obrotu, w 2027 sprzedaż 23 % bez zwolnień. Proporcja 100 % wynika z danych (art. 90 ust. 3),
    # więc pojazd-50 odlicza sam udział: 0,5 × 230 = 115 zł, a nie odmawia.
    _sprzedaz_roku(conn, 2027, netto="1000.00", vat="230.00")
    assert prawo_odliczenia.prawo_do_odliczenia(conn, "pojazd-50", 2027) == (
        "czesciowe",
        Decimal("0.5"),
        "pojazd_86a",
        Decimal("0.5"),
    )


def _np_i_i_zwolniona_w_2027(conn):
    for numer, stawka, data in (("FV/2027/1", "np I", "2027-02-10"), ("FV/2027/2", "zw", "2027-02-11")):
        rv.zasilanie_sprzedaz(
            conn, _dodaj_fakture_sprzedazy(conn, numer=numer, pozycje=((stawka, "1000.00", "0.00"),), data=data)
        )


def test_np_i_obok_zwolnionej_w_biezacym_roku_nie_blokuje_proporcji_z_roku_poprzedniego(conn):
    # 2026: 80 000 zł z prawem i 20 000 zł zwolnione, czyli 80 % na cały 2027 (art. 90 ust. 4). Sprzedaż z 2027 nie
    # wchodzi do tej proporcji, więc np I obok zwolnionej w 2027 nie może zatrzymać zakupu.
    _sprzedaz_roku(conn, 2026, netto="80000.00", vat="18400.00", zwolnione="20000.00")
    _np_i_i_zwolniona_w_2027(conn)
    assert korekty_vat.proporcja_roku(conn, 2027).proporcja == Decimal("0.80")


def test_np_i_obok_zwolnionej_przy_braku_obrotu_poprzedniego_to_szacunek(conn):
    # Bez obrotu 2026 i ze zwolnieniem w 2027 nie ma 100 % z danych: proporcja jest szacunkowa (ust. 8), bez wyjątku.
    _np_i_i_zwolniona_w_2027(conn)
    assert korekty_vat.proporcja_roku(conn, 2027).proporcja is None


def test_zwolnienie_po_zakupie_w_tym_samym_roku_daje_korekte_roczna(conn):
    # 2027: sprzedaż 1 000 zł bez zwolnień, więc przy zakupie pojazd-50 (VAT 230 zł) proporcja 100 %: odliczone 115 zł.
    # Później w 2027 sprzedaż zwolniona 250 zł: proporcja roku 1 000 / 1 250 = 80 %. Korekta roczna art. 91 ust. 1 idzie z
    # proporcji roku: 0,5 × 0,8 × 230 = 92 zł odliczone, różnica 92 − 115 = −23 zł.
    _sprzedaz_roku(conn, 2027, netto="1000.00", vat="230.00")
    wybor = prawo_odliczenia.prawo_do_odliczenia(conn, "pojazd-50", 2027)
    assert wybor == ("czesciowe", Decimal("0.5"), "pojazd_86a", Decimal("0.5"))
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-03-10", przyjecie_ksef="2027-03-10")
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia=wybor.prawo, proporcja=wybor.proporcja, podstawa_czesciowego=wybor.podstawa
    )
    conn.execute("UPDATE rejestr_vat_zakup SET udzial_pojazdu = '0.5' WHERE faktura_zakupu_id = ?", (faktura,))
    rv.zasilanie_sprzedaz(
        conn,
        _dodaj_fakture_sprzedazy(conn, numer="FV/2027/2", pozycje=(("zw", "250.00", "0.00"),), data="2027-09-10"),
    )
    assert korekty_vat.korekty_roczne(conn, 2027).zakup == {faktura: Decimal("-23.00")}


def test_odmowa_proporcja_art90_nie_radzi_opcji_ktora_tez_odmawia(conn):
    # Sprzedaż zwolniona w 2026 przy obrocie poniżej 30 000 zł: proporcja na 2027 jest szacunkowa (ust. 8). Komunikat
    # nie może radzić „pojazd-50” ani „pelne”: pierwsze też odmawia, drugie byłoby błędne przy zwolnieniach.
    _sprzedaz_roku(conn, 2026, netto="10000.00", vat="2300.00", zwolnione="10000.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(conn, "proporcja-art90", 2027)
    komunikat = str(blad.value)
    assert blad.value.kod == "rejestr_vat.nabycie_proporcja"
    assert "pojazd-50" not in komunikat
    assert "pelne" not in komunikat
    assert "szacunkowo (art. 90 ust. 8)" in komunikat
    assert "prewspółczynnik" not in komunikat


def test_odmowa_bez_proporcji_mowi_o_zakupie(conn):
    # Ten sam komunikat idzie z WNT i importu usług, więc nie może mówić, że „pojazd” nie zostanie wpisany.
    _sprzedaz_roku(conn, 2026, netto="10000.00", vat="2300.00", zwolnione="10000.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(conn, "pojazd-50", 2027)
    komunikat = str(blad.value)
    assert "pojazd z tego roku" not in komunikat
    assert "zakup nie zostanie zapisany" in komunikat
    assert "prewspółczynnik" not in komunikat


def test_rok_bez_obrotu_z_wierszem_bez_udzialu_nie_odmawia(conn):
    # Jedyny wiersz roku to zakup sprzed udziału pojazdu, a w roku nie ma sprzedaży. Proporcja nie jest potrzebna, bo
    # wiersz i tak nie dostaje kwoty. Odmowa zablokowałaby cały JPK stycznia zamiast jawnego wyjaśnienia.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    _wiersz_sprzed_udzialu(conn, faktura)
    wynik = korekty_vat.korekty_roczne(conn, 2026)
    assert wynik.zakup == {}
    assert [n.wiersz_id for n in wynik.nieznane] == [faktura]


def test_zmiana_pojazdu_na_udzial_z_rejestru_nie_odmawia(conn, monkeypatch):
    # Pojazd 100 % (ewidencja) od 01.2026, VAT 23 000 zł. Od 07.2026 użytek mieszany z udziałem 30 % z rejestru:
    # korekta w dół to 23 000 × (1 − 0,3) × 54/60 = 14 490,00 zł w 2026-07 (art. 90b ust. 1 pkt 1 i ust. 4).
    # Porównanie ze stałą 0,5 odrzuciłoby zmianę na 0,3 jako „inną proporcję”.
    _udzial_z_rejestru(monkeypatch, Decimal("0.3"))
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(
        conn, netto="100000.00", vat="23000.00", data="2026-01-20", przyjecie_ksef="2026-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )

    _zmien(conn, faktura, data_zmiany=date(2026, 7, 15), prawo="czesciowe", proporcja=Decimal("0.3"))

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-07": Decimal("-14490.00")}


def test_pojazd_100_procent_z_ewidencja_i_z_przewozem_odlicza_cale_230_zl(conn):
    # Pojazd wyłącznie firmowy z ewidencją przebiegu (art. 86a ust. 4 pkt 1) i pojazd przewożący co najmniej
    # 10 osób łącznie z kierowcą (ust. 3 pkt 1 lit. b): oba dają 100 %, więc VAT 230 zł odlicza się w całości.
    # Ręcznie: 50 % z 230 zł to 115 zł, czyli inny wynik niż 230 zł.
    firmowy = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270104-ABCDEF000031-A1", netto="1000.00", vat="230.00",
        data="2027-01-04", przyjecie_ksef="2027-01-04",
    )
    z_przewozem = _dodaj_fakture_zakupu(
        conn, nr_ksef="9999999999-20270104-ABCDEF000032-A1", netto="1000.00", vat="230.00",
        data="2027-01-04", przyjecie_ksef="2027-01-04",
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=firmowy, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True,
        przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=z_przewozem, numer_pojazdu="WA00002", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=False,
        przewoz_10_osob=True, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )

    wiersze = conn.execute(
        "SELECT faktura_zakupu_id, prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup ORDER BY faktura_zakupu_id"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [(firmowy, "pelne", "230.00"), (z_przewozem, "pelne", "230.00")]


def test_wydatek_na_pojazd_nie_ma_korekty_90b_przy_zmianie(conn):
    # Paliwo 1 000 + 230 zł (brutto 1 230 zł) wpisane jako wydatek na pojazd z połową VAT: odliczone 115 zł (art. 86a ust. 1).
    # Zmiana na pełne z ewidencją 4.07.2026, dwa miesiące po zakupie. Korekta z art. 90b ust. 1 dotyczy nabycia pojazdu,
    # nie paliwa, więc program odmawia bez zapisu. Gdyby policzył ją jak dla nabycia, wyszłoby 230 × 1/2 × 58/60 = 111,17 zł.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2026-05-04", przyjecie_ksef="2026-05-04"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="wydatek", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )
    assert conn.execute("SELECT rodzaj_wiersza FROM rejestr_vat_pojazd").fetchone()[0] == "wydatek"

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(
            conn, faktura, data_zmiany=date(2026, 7, 4), prawo="pelne", podstawa_pelnego="ewidencja",
            data_zlozenia_vat26=date(2026, 7, 4),
        )

    assert blad.value.kod == "korekty.zmiana_wydatku"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}


def test_pojazd_bez_rodzaju_to_odmowa_bez_wpisu(conn):
    # Program nie zgaduje, czy wiersz to nabycie czy wydatek: pusty rodzaj to odmowa przed zapisem do rejestru.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wejscie_pojazdu(
            conn,
            faktura_zakupu_id=faktura,
            numer_pojazdu="WA00001", rodzaj_wiersza="", udzial_procent=50,
            ewidencja_przebiegu=False,
            przewoz_10_osob=False,
            srodek_trwaly=False,
            kontekst=kontekst_testowy(),
        )
    assert blad.value.kod == "korekty.rodzaj_wiersza"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("data_zmiany", "oczekiwane"),
    [
        # 59. miesiąc od nabycia: zostaje 1 z 60 miesięcy. 23 000 × 50 % × 1 / 60 = 191,67 zł (art. 90b ust. 4).
        (date(2025, 12, 15), {"2025-12": Decimal("191.67")}),
        # 60. miesiąc: okres korekty już się skończył, zostaje 0 miesięcy, więc K_44 nie ma.
        (date(2026, 1, 15), {}),
        # 62. miesiąc: pozostało by -2. Ujemna kwota to błąd, więc K_44 nie ma w ogóle.
        (date(2026, 3, 10), {}),
    ],
)
def test_pojazd_powyzej_15000_granica_60_miesiecy_od_nabycia(conn, data_zmiany, oczekiwane):
    # Nabycie 01.2021, netto 100 000 zł, VAT 23 000 zł, 50 %: wartość początkowa 111 500 zł, więc okres 60 miesięcy.
    oznacz_profil_vat(conn, obowiazuje_od=date(2021, 1, 1))
    faktura = _dodaj_fakture_zakupu(
        conn, netto="100000.00", vat="23000.00", data="2021-01-20", przyjecie_ksef="2021-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )

    _zmien(
        conn, faktura, data_zmiany=data_zmiany, prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=data_zmiany,
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == oczekiwane


def test_pojazd_do_15000_zl_zmieniony_w_12_miesiacu_nie_ma_korekty(conn):
    # Pojazd do 15 000 zł (10 000 + 1 150 nieodliczone = 11 150 zł), nabycie 01.2021. Zmiana 15.01.2022 to 12. miesiąc
    # od nabycia. Okno z art. 90b ust. 6 ma 12 miesięcy, czyli kończy się przed tym miesiącem: K_44 nie ma. Zmiana
    # i tak zapisuje się w rejestrze. (W 11. miesiącu korekta jest: 939,17 zł, test wyżej.)
    oznacz_profil_vat(conn, obowiazuje_od=date(2021, 1, 1))
    faktura = _dodaj_fakture_zakupu(
        conn, netto="10000.00", vat="2300.00", data="2021-01-20", przyjecie_ksef="2021-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )

    _zmien(
        conn, faktura, data_zmiany=date(2022, 1, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2022, 1, 15),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def test_pojazd_do_15000_zmiana_w_5_miesiacu_liczy_okres_12_miesiecy(conn):
    # Netto 10 000 zł, VAT 2 300 zł, wartość początkowa 11 150 zł (z VAT nieodliczonym 1 150 zł): pojazd do 15 000 zł
    # (art. 90b ust. 6). Zakup 4.01.2026, odliczone 50 %, zmiana na pełne 15.06.2026, czyli po 5 miesiącach. Zostaje
    # 12 - 5 = 7 miesięcy okresu korekty: K_44 = 2 300 x 0,5 x 7/12 = 670,83 zł. Liczenie z 60 miesięcy dałoby 1 054,17 zł.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="10000.00", vat="2300.00", data="2026-01-04", przyjecie_ksef="2026-01-04")
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    _zmien(
        conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 6, 15),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-06": Decimal("670.83")}


def test_pojazd_100_proc_przy_spadku_proporcji_wchodzi_do_korekty_rocznej(conn):
    # Rok 2025: 80 000 zł z prawem i 20 000 zł zwolnione, proporcja 80 % na 2026. Zakup 10.03.2026, pojazd 100 % z
    # ewidencją odlicza 230 zł x 0,8 = 184 zł. Rok 2026: 60 000 zł z prawem i 40 000 zł zwolnione, proporcja 60 %.
    # Odliczenie spada z 184 zł do 138 zł, więc K_45 za 2026 to -46 zł. Pojazd był wyjąty z korekty rocznej.
    oznacz_profil_vat(conn)
    for numer, pozycje, data in (
        ("FV/2025/1", (("23", "80000.00", "18400.00"),), "2025-06-10"),
        ("FV/2025/2", (("zw", "20000.00", "0.00"),), "2025-07-10"),
        ("FV/2026/1", (("23", "60000.00", "13800.00"),), "2026-06-10"),
        ("FV/2026/2", (("zw", "40000.00", "0.00"),), "2026-07-10"),
    ):
        rv.zasilanie_sprzedaz(conn, _dodaj_fakture_sprzedazy(conn, numer=numer, pozycje=pozycje, data=data))
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-03-10", przyjecie_ksef="2026-03-10")
    korekty_vat.wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )

    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {faktura: Decimal("-46.00")}


def _pojazd_zmieniony_w_czerwcu_2026(
    conn, *, udzial_procent: int, prawo_po_zmianie: str, proporcja_po_zmianie: Decimal | None,
    podstawa_pelnego: str | None = None,
):
    """Pojazd kupiony 10.03.2026 z udziałem `udzial_procent` (rok 2025 i 2026 bez zwolnień, proporcja 100 %), zmiana
    przeznaczenia 15.06.2026. Przy zmianie na pełne z ewidencją program wymaga daty złożenia VAT-26 (ta sama data)."""
    oznacz_profil_vat(conn)
    for numer, pozycje, data in (
        ("FV/2025/1", (("23", "100000.00", "23000.00"),), "2025-06-10"),
        ("FV/2026/1", (("23", "100000.00", "23000.00"),), "2026-06-10"),
    ):
        rv.zasilanie_sprzedaz(conn, _dodaj_fakture_sprzedazy(conn, numer=numer, pozycje=pozycje, data=data))
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-03-10", przyjecie_ksef="2026-03-10")
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=udzial_procent,
        ewidencja_przebiegu=udzial_procent == 100, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    pelne_z_ewidencja = prawo_po_zmianie == "pelne" and podstawa_pelnego == "ewidencja"
    _zmien(
        conn, faktura, data_zmiany=date(2026, 6, 15), prawo=prawo_po_zmianie, proporcja=proporcja_po_zmianie,
        podstawa_pelnego=podstawa_pelnego,
        data_zlozenia_vat26=date(2026, 6, 15) if pelne_z_ewidencja else None,
    )
    return faktura


def test_pojazd_po_zmianie_wykorzystania_nie_dostaje_korekty_rocznej_z_wpisu(conn):
    # Pojazd 100 % (ewidencja) zmieniony w czerwcu 2026 na 50 %: wiersz zakupu niesie odliczenie z chwili wpisu, więc
    # korekty rocznej z tego wiersza nie liczy się (K_44 idzie w miesiącu zmiany). Proporcja po zmianie to 0,5, więc
    # pojazd idzie do wyjaśnień jak środek trwały, a zakup zostaje pusty. Przed poprawką był wyjątek.
    faktura = _pojazd_zmieniony_w_czerwcu_2026(
        conn, udzial_procent=100, prawo_po_zmianie="czesciowe", proporcja_po_zmianie=Decimal("0.5")
    )

    wynik = korekty_vat.korekty_roczne(conn, 2026)

    assert wynik.zakup == {}
    assert [z.wiersz_id for z in wynik.zmiany_pojazdu] == [faktura]


def test_pojazd_po_zmianie_na_50_proc_idzie_do_wyjasnien_przy_korekcie_w_styczniu(conn):
    # Pojazd 100 % zmieniony w czerwcu 2026 na 50 % (program przyjmuje dla pojazdu tylko 50 %, art. 86a ust. 1): proporcja
    # po zmianie 0,5 (nie 1), więc w pierwszym okresie 2027 pozycja do wyjaśnienia z powodem zmiany przeznaczenia,
    # bez kwoty K_45. Zmiana na 80 % odmawia (`korekty.pojazd_proporcja`), więc taki scenariusz nie istnieje dla pojazdu.
    faktura = _pojazd_zmieniony_w_czerwcu_2026(
        conn, udzial_procent=100, prawo_po_zmianie="czesciowe", proporcja_po_zmianie=Decimal("0.5")
    )

    _, zakup, wyjasnienia = korekty_vat._korekty_okresu(conn, "2027-01")

    assert zakup == ()
    assert [(w.rodzaj, w.faktura_id) for w in wyjasnienia if w.rodzaj == "zmiana_przeznaczenia"] == [
        ("zmiana_przeznaczenia", faktura)
    ]


def test_pojazd_100_zmieniony_na_50_przy_proporcji_1_nie_idzie_do_wyjasnien(conn):
    """Pojazd 100 % (proporcja art. 90 wpisu 1) kupiony 10.03.2026, zmieniony 15.06.2026 na 50 % (częściowe 0,5), przy
    proporcji roku 2026 równej 1 (cała sprzedaż z prawem). Zlecenie (Y04-06) pomija wiersz, gdy proporcja roku i proporcja
    art. 90 wpisu są równe 1: korekta roczna z wpisu jest zerem, bo wiersz zakupu niesie odliczenie z chwili wpisu.
    Warunek liczy się z proporcji wpisu, a nie z udziału po zmianie, więc zmiana na 50 % nie wymusza wyjaśnień.

    Przed poprawką warunek bierze prawo po zmianie (0,5 ≠ 1) i wiersz trafia do `zmiany_pojazdu`, więc test pada na
    `wynik.zmiany_pojazdu == ()`."""
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    for numer, pozycje, data in (
        ("FV/2026/1", (("23", "100000.00", "23000.00"),), "2026-06-10"),
    ):
        rv.zasilanie_sprzedaz(conn, _dodaj_fakture_sprzedazy(conn, numer=numer, pozycje=pozycje, data=data))
    faktura = _dodaj_fakture_zakupu(conn, netto="9000.00", vat="2070.00", data="2026-03-10", przyjecie_ksef="2026-03-10")
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00007", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    _zmien(conn, faktura, data_zmiany=date(2026, 6, 15), prawo="czesciowe", proporcja=Decimal("0.5"))

    wynik = korekty_vat.korekty_roczne(conn, 2026)

    assert wynik.zmiany_pojazdu == ()


def test_pojazd_po_zmianie_na_100_proc_nie_blokuje_jpk_za_styczen(conn):
    # Pojazd 50 % zmieniony w czerwcu 2026 na 100 %: proporcja roku 1 i proporcja po zmianie 1, więc wiersz nie wchodzi do
    # korekty rocznej (K_44 zrobił to w czerwcu) i nie ma pozycji o pojeździe w JPK za styczeń 2027. Przed poprawką rzucało wyjątek.
    faktura = _pojazd_zmieniony_w_czerwcu_2026(
        conn, udzial_procent=50, prawo_po_zmianie="pelne", proporcja_po_zmianie=None, podstawa_pelnego="ewidencja"
    )

    wynik = korekty_vat.korekty_roczne(conn, 2026)
    _, zakup, wyjasnienia = korekty_vat._korekty_okresu(conn, "2027-01")

    assert wynik.zakup == {}
    assert wynik.zmiany_pojazdu == ()
    assert zakup == ()
    assert not [w for w in wyjasnienia if w.faktura_id == faktura]


def test_zakup_czesciowy_bez_zrodla_proporcji_idzie_do_wyjasnien_a_nie_do_k45(conn, monkeypatch):
    # Zakup 2026 z proporcją 90 % bez źródła (wiersz sprzed migracji 0407). Rok 2026: 50 % proporcji, odliczone 207 zł,
    # korekta art. 91 ust. 1 według proporcji roku 115 zł, czyli -92 zł. Program nie zna źródła, więc kwoty nie liczy:
    # K_45 nie ma, a zakup jest pozycją do wyjaśnienia w 01.2027 z VAT 230 zł.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.9"), podstawa_czesciowego="art90"
    )
    # Wiersz sprzed migracji 0407 nie niesie źródła: zdejmujemy je tak, jak zostawiła go migracja.
    conn.execute("UPDATE rejestr_vat_zakup SET podstawa_czesciowego = NULL WHERE faktura_zakupu_id = ?", (faktura,))
    # Dokument bez terminu płatności: bez tego zakup bez pliku XML dostałby też pozycję `brak_xml` (art. 89b).
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_zakupu_z_xml", lambda _conn, _id: None)
    rv.zasilanie_sprzedaz(conn, _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "50.00", "11.50"),), data="2026-06-10"))
    rv.zasilanie_sprzedaz(
        conn, _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", pozycje=(("zw", "50.00", "0.00"),), data="2026-07-10")
    )

    _, zakup_styczen = korekty_vat.wiersze_okresu(conn, "2027-01")
    assert zakup_styczen == ()
    assert [(w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-01")] == [
        ("podstawa_nieznana", Decimal("230.00"))
    ]


def test_szacunek_proporcji_ust8_odlicza_pojazd_gdy_obrotu_roku_brak(conn):
    # 2025: 15 000 zł z prawem i 5 000 zł zwolnione, obrót 20 000 zł poniżej 30 000 zł: proporcja art. 90 dla 2026 jest
    # szacunkowa (ust. 8). Podatnik podaje 80 %, pojazd 100 % z ewidencją odlicza 230 zł x 0,8 = 184 zł, a źródło to szacunek.
    oznacz_profil_vat(conn)
    rv.zasilanie_sprzedaz(conn, _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "15000.00", "3450.00"),), data="2025-06-10"))
    rv.zasilanie_sprzedaz(
        conn, _dodaj_fakture_sprzedazy(conn, numer="FV/2025/2", pozycje=(("zw", "5000.00", "0.00"),), data="2025-07-10")
    )
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-03-10", przyjecie_ksef="2026-03-10")
    korekty_vat.wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        proporcja_szacunkowa=Decimal("0.8"),
    )

    prawo, proporcja, k_43, podstawa = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43, podstawa_czesciowego FROM rejestr_vat_zakup "
        "WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    assert prawo == "czesciowe"
    assert Decimal(proporcja) == Decimal("0.8")
    assert Decimal(k_43) == Decimal("184.00")
    assert podstawa == "szacunek_ust8"


def test_szacunek_zbedny_gdy_proporcja_z_obrotu_roku_jest_znana(conn):
    # 2025: 25 000 zł z prawem i 10 000 zł zwolnione, obrót 35 000 zł od 30 000 zł: proporcja z art. 90 istnieje,
    # więc szacunek z ust. 8 nie może jej zastąpić. Odmowa, bez wpisu.
    oznacz_profil_vat(conn)
    rv.zasilanie_sprzedaz(conn, _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "25000.00", "5750.00"),), data="2025-06-10"))
    rv.zasilanie_sprzedaz(
        conn, _dodaj_fakture_sprzedazy(conn, numer="FV/2025/2", pozycje=(("zw", "10000.00", "0.00"),), data="2025-07-10")
    )
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-03-10", przyjecie_ksef="2026-03-10")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wejscie_pojazdu(
            conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
            ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
            proporcja_szacunkowa=Decimal("0.8"),
        )

    assert blad.value.kod == "korekty.szacunek_zbedny"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_zaplata_dopisana_po_uldze_z_data_przed_ulga_zmniejsza_ulge(conn, monkeypatch):
    # Faktura 1230 zł brutto (1000 + VAT 230). Ulga 10.05.2026 bez zapłat, potem wyciąg z zapłatą 615 zł z 08.04.2026,
    # czyli sprzed ulgi. Nieuregulowana część to 615 zł, więc ulga idzie od połowy: netto 500 zł, VAT 115 zł (nie 1000 i 230).
    zaplaty = []
    monkeypatch.setattr(podatki_vat_kasowy, "zaplaty_sprzedazy", lambda _conn, _id: zaplaty)
    faktura = _faktura_do_ulgi(conn, monkeypatch)
    korekty_vat.zastosuj_ulge_zle_dlugi(
        conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
    )
    zaplaty.append((date(2026, 4, 8), Decimal("615.00")))

    sprzedaz, _ = korekty_vat.wiersze_okresu(conn, "2026-05")
    kwoty = {k: v for w in sprzedaz for k, v in w.kwoty.items()}
    assert kwoty == {"k_19": Decimal("-500.00"), "k_20": Decimal("-115.00")}
    assert [(w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2026-05") if w.rodzaj == "zaplata_po_uldze"] == [
        ("zaplata_po_uldze", Decimal("615.00"))
    ]


def _sprzedaz_2026_proporcja_60(conn):
    # Rok 2026: 60 000 zł netto z prawem (K_19, VAT 13 800 zł) i 40 000 zł zwolnione (K_10): proporcja roku 60 %.
    faktura_op = _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "60000.00", "13800.00"),), data="2026-06-10")
    rv.zasilanie_sprzedaz(conn, faktura_op)
    faktura_zw = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("zw", "40000.00", "0.00"),), data="2026-07-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_zw)


def test_pojazd_100_proc_odlicza_proporcje_roku_art90(conn):
    # Zakup w 2027, VAT 230 zł, pojazd 100 % z ewidencją, proporcja roku 2026 = 60 %: odliczone 230 × 0,6 = 138 zł.
    # Bez proporcji program wpisywał 230 zł, czyli pełne odliczenie.
    oznacz_profil_vat(conn)
    _sprzedaz_2026_proporcja_60(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-03-10", przyjecie_ksef="2027-03-10")
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )

    prawo, proporcja, k_43 = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    assert prawo == "czesciowe"
    assert Decimal(proporcja) == Decimal("0.6")
    assert Decimal(k_43) == Decimal("138.00")


def test_pojazd_bez_sprzedazy_zwolnionej_w_roku_poprzednim_odlicza_sam_udzial(conn):
    # Rok 2026 bez sprzedaży zwolnionej (K_10): działalność w pełni opodatkowana, art. 90 się nie stosuje. Pojazd 50 %
    # odlicza 50 % VAT: 230 zł x 0,5 = 115 zł. Odmowa z powodu braku obrotu była błędem.
    oznacz_profil_vat(conn)
    rv.zasilanie_sprzedaz(conn, _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "100000.00", "23000.00"),), data="2026-06-10"))
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-03-10", przyjecie_ksef="2027-03-10")
    korekty_vat.wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )

    prawo, proporcja, k_43 = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    assert prawo == "czesciowe"
    assert Decimal(proporcja) == Decimal("0.5")
    assert Decimal(k_43) == Decimal("115.00")


def test_pojazd_w_dzialalnosci_mieszanej_bez_obrotu_roku_poprzedniego_to_odmowa(conn):
    # Rok 2026: 20 000 zł opodatkowane i 5 000 zł zwolnione, obrót 25 000 zł poniżej 30 000 zł. Proporcja jest
    # szacunkowa (ust. 8), a program jej nie zgaduje: pojazd 100 % nie zostaje wpisany.
    oznacz_profil_vat(conn)
    opodatkowana = _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "20000.00", "4600.00"),), data="2026-06-10")
    rv.zasilanie_sprzedaz(conn, opodatkowana)
    zwolniona = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", pozycje=(("zw", "5000.00", "0.00"),), data="2026-07-10")
    rv.zasilanie_sprzedaz(conn, zwolniona)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-03-10", przyjecie_ksef="2027-03-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wejscie_pojazdu(
            conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
            ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        )

    assert blad.value.kod == "korekty.proporcja_brak"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_pojazd_bez_obrotu_roku_poprzedniego_to_odmowa_bez_proporcji(conn):
    # Obrót 2026 nie istnieje, a w 2027 jest sprzedaż zwolniona obok opodatkowanej: proporcja art. 90 dla 2027 jest
    # szacunkowa (ust. 8), a program jej nie zgaduje.
    oznacz_profil_vat(conn)
    _sprzedaz_roku(conn, 2027, netto="1000.00", vat="230.00", zwolnione="1000.00")
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-03-10", przyjecie_ksef="2027-03-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wejscie_pojazdu(
            conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
            ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        )

    assert blad.value.kod == "korekty.proporcja_brak"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_bez_zadnej_sprzedazy_pyta_o_czynnosci_zwolnione_a_szacunek_100_daje_art90(conn):
    # Czynny podatnik bez sprzedaży w 2026 i w 2027: nie ma działalności mieszanej. Bez szacunku odmowa pyta, czy firma
    # wykonuje czynności zwolnione, a program tego nie zgaduje. Szacunek 100 % to proporcja z danych (źródło art90):
    # pojazd 50 % odlicza 230 zł x 0,5 x 1 = 115 zł. Przed poprawką odmowa nie pytała o czynności zwolnione, a źródło
    # wychodziło jako szacunek_ust8.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-03-10", przyjecie_ksef="2027-03-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wejscie_pojazdu(
            conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
            ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        )

    assert blad.value.kod == "korekty.proporcja_brak"
    assert "czynności zwolnion" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0

    korekty_vat.wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        proporcja_szacunkowa=Decimal("1"),
    )

    prawo, proporcja, k_43, podstawa = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43, podstawa_czesciowego FROM rejestr_vat_zakup "
        "WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    assert prawo == "czesciowe"
    assert Decimal(proporcja) == Decimal("0.5")
    assert Decimal(k_43) == Decimal("115.00")
    assert podstawa == "art90"


def test_odpowiedz_100_procent_z_formularza_przechodzi_jako_art90(conn):
    # Klient zapisuje proporcję przez `parsuj_proporcje_ulamek`: „100%” to 1, a „1” i „100” są odrzucane (0 < p < 1).
    # Odmowa ma więc podawać zapis ze znakiem %. Liczby: netto 1000 zł, VAT 230 zł, pojazd 50 %, proporcja 100 %:
    # K_43 = 230 x 0,5 x 1 = 115 zł, źródło art90. Przed poprawką odmowa pisała „100 %” i radziła „1”, którą parser odrzuca.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-03-10", przyjecie_ksef="2027-03-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wejscie_pojazdu(
            conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
            ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        )
    assert blad.value.kod == "korekty.proporcja_brak"
    assert "podaj proporcję 100%" in str(blad.value)
    with pytest.raises(NieprawidloweDaneError):
        kwoty.parsuj_proporcje_ulamek("1")

    korekty_vat.wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
        proporcja_szacunkowa=kwoty.parsuj_proporcje_ulamek("100%"),
    )

    prawo, proporcja, k_43, podstawa = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43, podstawa_czesciowego FROM rejestr_vat_zakup "
        "WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    assert prawo == "czesciowe"
    assert Decimal(proporcja) == Decimal("0.5")
    assert Decimal(k_43) == Decimal("115.00")
    assert podstawa == "art90"


def test_pojazd_100_z_proporcja_60_zmiana_na_pol_na_pol_liczy_z_proporcji_nabycia(conn):
    # Wpis 100 % z ewidencją przy proporcji 60 % odlicza 138 zł (230 x 0,6). Zmiana na 50 % w czerwcu 2027 daje
    # odliczenie 69 zł (230 x 0,5 x 0,6), czyli efektywny udział 0,3 (art. 90b ust. 5: proporcja z chwili odliczenia).
    # Korekta: VAT nieodliczony 92 zł, wartość początkowa 1 000 + 92 = 1 092 zł ≤ 15 000 zł, okres 12 miesięcy,
    # od stycznia do czerwca minało 5, zostaje 7: K_44 = 230 x (0,3 - 0,6) x 7 / 12 = -40,25 zł w 06.2027.
    oznacz_profil_vat(conn)
    _sprzedaz_2026_proporcja_60(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )

    _zmien(conn, faktura, data_zmiany=date(2027, 6, 15), prawo="czesciowe", proporcja=Decimal("0.5"))

    zapis = conn.execute("SELECT prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_zmiana_przeznaczenia").fetchone()
    assert zapis[0] == "czesciowe"
    assert Decimal(zapis[1]) == Decimal("0.3")
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2027-06": Decimal("-40.25")}


def test_pojazd_100_z_proporcja_60_zmiana_na_pelne_nie_zmienia_odliczenia(conn):
    # Pojazd 100 % z ewidencją przy proporcji 60 % odlicza 138 zł. Zmiana na pełne użytkowanie zostawia to samo
    # odliczenie (230 x 1 x 0,6 = 138 zł), więc nie ma czego korygować: odmowa bez zapisu.
    oznacz_profil_vat(conn)
    _sprzedaz_2026_proporcja_60(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(
            conn, faktura, data_zmiany=date(2027, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
            data_zlozenia_vat26=date(2027, 6, 15),
        )

    assert blad.value.kod == "korekty.zmiana_bez_zmiany"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def _wejscie_nabycia(conn, faktura, *, udzial, ewidencja=False, przewoz=False):
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=udzial,
        ewidencja_przebiegu=ewidencja,
        przewoz_10_osob=przewoz,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )


def _wiersz_zakupu_pojazdu(conn, faktura):
    return conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()


def test_pojazd_50_proc_bez_podstawy_odlicza_polowe_vat(conn):
    # Faktura 1000,00 zł netto i VAT 230,00 zł. Bez podstawy z art. 86a ust. 3 i 4 udział to 50 %: 230 x 0,5 = 115,00 zł.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=50)

    assert tuple(_wiersz_zakupu_pojazdu(conn, faktura)) == ("czesciowe", "0.5", "115.00")


def test_pojazd_100_proc_z_ewidencja_odlicza_cala_kwote_vat(conn):
    # Sama ewidencja przebiegu (wyłączne użycie do działalności) daje 100 %: 230,00 zł VAT w całości.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=100, ewidencja=True)

    wiersz = _wiersz_zakupu_pojazdu(conn, faktura)
    assert wiersz[0] == "pelne"
    assert wiersz[2] == "230.00"


def test_pojazd_100_proc_z_przewozem_10_osob_odlicza_cala_kwote_vat(conn):
    # Przewóz co najmniej 10 osób bez ewidencji też daje 100 %: 230,00 zł VAT w całości.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=100, przewoz=True)

    wiersz = _wiersz_zakupu_pojazdu(conn, faktura)
    assert wiersz[0] == "pelne"
    assert wiersz[2] == "230.00"


def test_pojazd_po_ksiegowaniu_to_odmowa_bez_wiersza(conn):
    # Udział z pojazdu musi być znany przed księgowaniem, bo od niego zależy koszt w KPiR (art. 86a ust. 1).
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    conn.execute("UPDATE faktura_zakupu SET status_ksiegowania = 'zaksiegowana' WHERE id = ?", (faktura,))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wejscie_nabycia(conn, faktura, udzial=50)

    assert blad.value.kod == "korekty.pojazd_po_ksiegowaniu"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_pojazd_juz_w_rejestrze_to_odmowa_bez_wiersza(conn):
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=False)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wejscie_nabycia(conn, faktura, udzial=50)

    assert blad.value.kod == "korekty.pojazd_juz_w_rejestrze"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_zmiana_pojazdu_na_brak_to_odmowa_bez_zapisu(conn):
    # Zmiana na brak odliczenia nie ma toru w programie: art. 90b ust. 1 dotyczy zmiany między pełnym a 50 %,
    # a brak idzie art. 91 ust. 7a, którego program dla pojazdu nie liczy. Pojazd 100 % z ewidencją, zmiana na brak
    # w lutym: odmowa bez zapisu, zamiast kwoty z 60 miesięcy.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=100, ewidencja=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2027, 2, 1), prawo="brak")

    assert blad.value.kod == "korekty.pojazd_na_brak"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_pojazd_z_proporcja_zero_nie_zmienia_sie_na_pol_na_pol(conn):
    # Rok 2026 tylko ze sprzedazą zwolnioną (40 000 zł): proporcja art. 90 wynosi 0, więc pojazd 100 % wchodzi
    # z prawem 'brak' (odliczenie 0 zł). Zmiana na 50 % nadal daje 0 zł (0,5 x 0), więc nie ma czego korygować: odmowa bez zapisu.
    zwolnione = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("zw", "40000.00", "0.00"),), data="2026-06-10")
    rv.zasilanie_sprzedaz(conn, zwolnione)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=100, ewidencja=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2027, 3, 1), prawo="czesciowe", proporcja=Decimal("0.5"))

    assert blad.value.kod == "korekty.zmiana_bez_zmiany"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_zmiana_pojazdu_z_przewozem_10_osob_na_pol_na_pol_to_odmowa(conn):
    # Przewoz co najmniej 10 osób (art. 86a ust. 3 pkt 1 lit. b) daje 100 % bez użytku prywatnego, więc zmiana na 50 %
    # nie daje korekty z art. 90b ust. 1 pkt 1. Odmowa, bez zapisu.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=100, przewoz=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2027, 3, 1), prawo="czesciowe", proporcja=Decimal("0.5"))

    assert blad.value.kod == "korekty.pojazd_10_osob"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_zmiana_na_pol_na_pol_przy_zwolnieniu_w_roku_liczy_z_odliczenia_nabycia(conn):
    # Sprzedaż zwolniona w 2027 (K_10, 500 zł) nie blokuje zmiany: art. 90b ust. 5 bierze proporcję z chwili
    # odliczenia (tu 100 %), a nie z roku zmiany. Pojazd 100 % z ewidencją (1 000 + 230 zł), zmiana na 50 % w czerwcu:
    # VAT nieodliczony 0 zł, wartość 1 000 zł, okres 12 miesięcy, zostało 12 - 5 = 7 miesięcy.
    # K_44 = 230 x (0,5 - 1) x 7 / 12 = -67,08 zł w 06.2027.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=100, ewidencja=True)
    faktura_zw = _dodaj_fakture_sprzedazy(conn, pozycje=(("zw", "500.00", "0.00"),), data="2027-03-10")
    rv.zasilanie_sprzedaz(conn, faktura_zw)

    _zmien(conn, faktura, data_zmiany=date(2027, 6, 15), prawo="czesciowe", proporcja=Decimal("0.5"))

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2027-06": Decimal("-67.08")}


def test_pojazd_50_zmiana_na_pelne_z_ewidencja_liczy_korekte_w_gore(conn):
    # Pojazd 50 % (115 zł) przechodzi na wyłączne użycie do działalności z ewidencją w czerwcu 2027. Art. 90b ust. 1 pkt 2
    # daje korektę w górę: (1 - 0,5) x 230 x 7 / 12 = 67,08 zł w 06.2027 (okres i wiek zmiany jak wyżej).
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=50)

    _zmien(
        conn, faktura, data_zmiany=date(2027, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2027, 6, 15),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2027-06": Decimal("67.08")}


def test_pojazd_50_z_proporcja_60_zmiana_na_pelne_z_ewidencja_daje_korekte_w_gore_i_termin_vat26(conn, monkeypatch):
    # 2026: 60 000 zł z prawem i 40 000 zł zwolnione, proporcja 60 %. Pojazd 50 % z VAT 230 zł: odliczenie 0,5 × 0,6 = 0,3,
    # czyli K_43 = 230 × 0,3 = 69,00 zł. Zmiana 15.06.2027 na pełne użycie z ewidencją: odliczenie 1 × 0,6 = 0,6. Proporcja
    # art. 90 z chwili nabycia (0,6) zostaje (art. 90b ust. 5). Wartość początkowa 1 000 + 230 × 0,7 = 1 161 zł ≤ 15 000 zł,
    # więc okres korekty to 12 miesięcy; od stycznia do czerwca minęło 5, zostało 7.
    # Korekta w górę: 230 × (0,6 − 0,3) × 7/12 = 69 × 7/12 = 40,25 zł w 06.2027. Pojazd z ewidencją i pełnym użyciem
    # jest pełne z ewidencją (VAT-26 złożony w czerwcu, bez terminu do odnotowania), mimo że prawo zapisane jest jako częściowe z proporcją 0,6.
    # Informacja nie jest jeszcze złożona, więc zegar na 20.06.2027 pokazuje termin przed upływem.
    _przypnij_zegar(monkeypatch, date(2027, 6, 20))
    oznacz_profil_vat(conn)
    _sprzedaz_2026_proporcja_60(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=50)
    prawo, odliczenie, k_43 = _wiersz_zakupu_pojazdu(conn, faktura)
    assert (prawo, Decimal(odliczenie), k_43) == ("czesciowe", Decimal("0.3"), "69.00")

    _zmien(
        conn, faktura, data_zmiany=date(2027, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2027, 6, 15),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2027-06": Decimal("40.25")}
    # Zmiana z datą złożenia VAT-26 w wierszu nie ma terminu do odnotowania (`terminy_vat26`): informacja jest złożona.
    assert korekty_vat.terminy_vat26(conn) == ()
    zdanie = korekty_vat.zdanie_pojazdu_vat(conn, faktura)
    assert zdanie.startswith(
        f"Pojazd z faktury zakupu #{faktura}: udział 50 % VAT przy zakupie, od 2027-06-15 udział 100 %, "
        "odliczenie 60 % (udział × proporcja art. 90 60 %), źródło: "
    )


def test_zmiana_pojazdu_przy_kwartalnym_jpk_wchodzi_w_koniec_kwartalu(conn):
    # Podatnik kwartalny: zmiana w lipcu 2027 wchodzi w deklaracji za III kwartał, czyli JPK za 09.2027 (art. 90b ust. 4).
    # Miesiąc 07 nie jest okresem deklaracji, więc klucz to 09. Pozostało 12 - 6 = 6 miesięcy:
    # K_44 = 230 x (0,5 - 1) x 6 / 12 = -57,50 zł.
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=100, ewidencja=True)

    _zmien(conn, faktura, data_zmiany=date(2027, 7, 10), prawo="czesciowe", proporcja=Decimal("0.5"))

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2027-09": Decimal("-57.50")}


def test_zmiana_pojazdu_bez_metody_jpk_to_odmowa_bez_zapisu(conn):
    # Bez profilu nie wiadomo, czy podatnik jest kwartalny, a od tego zależy, w której deklaracji wejdzie korekta.
    # Odmowa przed zapisem, a nie kwota w złym okresie.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    _wejscie_nabycia(conn, faktura, udzial=100, ewidencja=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2027, 6, 15), prawo="czesciowe", proporcja=Decimal("0.5"))

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_srodek_z_wpisem_pojazdu_bez_danych_srodka_idzie_do_wyjasnien_i_nie_wchodzi_do_k44_ani_k45(conn):
    # Środek trwały z udziałem pojazdu 50 % (art. 86a ust. 1), zakup w 06.2026 za 1 000 zł netto i VAT 230 zł, bez danych
    # środka (roku oddania nie ma w ewidencji ani we wpisie). K_44 nie ma z czego policzyć, a K_45 czyta tylko zakupy bez
    # środków. Zakup daje dokładnie jedną pozycję (nie dwie: brak danych i osobna za pojazd) w 01.2027 z VAT 230 zł.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=True, kontekst=kontekst_testowy(),
    )

    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {}
    assert korekty_vat.wiersze_okresu(conn, "2027-01")[1] == ()
    pozycje = korekty_vat.wyjasnienia_okresu(conn, "2027-01")
    assert [(p.rodzaj, p.strona, p.faktura_id, p.kwota) for p in pozycje] == [
        ("podstawa_nieznana", "zakup", faktura, Decimal("230.00"))
    ]
    assert "dane-srodka" in pozycje[0].powod
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-02") == ()


def test_srodek_ze_zrodlem_pojazd_86a_idzie_do_wyjasnien(conn):
    # Środek trwały z zakupu bez wiersza pojazdu i bez zapisanego udziału, źródło `pojazd_86a`: połowa VAT z art. 86a
    # bez kwoty z proporcji. Program nie zgaduje udziału, więc zakup daje dokładnie jedną pozycję `udzial_nieznany`
    # w 01.2027 (VAT 230 zł), a K_44 i K_45 zostają puste.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="pojazd_86a",
        srodek_trwaly=True,
    )

    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {}
    assert korekty_vat.wiersze_okresu(conn, "2027-01")[1] == ()
    pozycje = korekty_vat.wyjasnienia_okresu(conn, "2027-01")
    assert [(p.rodzaj, p.faktura_id, p.kwota) for p in pozycje] == [("udzial_nieznany", faktura, Decimal("230.00"))]


def test_nieczytelny_xml_zakupu_daje_odmowe_predykatu_z_powodem_a_zawieszenie_nie_przewraca_listy(conn, tmp_path, cfg):
    # Zakup 1230 zł brutto (VAT 230), wpis w XML wskazuje plik, którego nie da się przeczytać jako FA(3). Termin 90 dni
    # (art. 89b ust. 1a) nie jest znany, więc program nie zgaduje K_46: odmowa `korekty.brak_terminu_zakupu`.
    # Predykat zawieszenia nie rzuca wtedy wyjątkiem: zwraca `None` z tym samym powodem, a generator JPK odmawia.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    sciezka = tmp_path / "zepsuty.xml"
    sciezka.write_text("to nie jest xml faktury", encoding="utf-8")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura))
    # Zawieszenie obejmuje kwiecień w całości, więc predykat idzie ścieżką zawieszenia (art. 99 ust. 7b pkt 5).
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2027-04-01", "2027-06-30", "wniosek testowy"),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.czy_korekty_zle_dlugi_w_okresie(conn, "2027-04")
    assert blad.value.kod == "korekty.brak_terminu_zakupu"

    dotyczy, powod = podatki_profil.jpk_dotyczy_okresu_z_powodem(cfg, conn, "2027-04", date(2026, 1, 1))
    assert dotyczy is None
    assert "korekty.brak_terminu_zakupu" not in powod
    assert "XML" in powod


def test_nierozstrzygniety_okres_zawieszenia_odmawia_generatora_i_nie_przepada_w_zaleglosciach(conn, tmp_path, cfg, monkeypatch):
    # Kwiecień zawieszony w całości (art. 99 ust. 7b pkt 5). Zakup 1230 zł brutto z plikiem XML, którego nie da się przeczytać:
    # termin 90 dni (art. 89b ust. 1a) nieznany, więc K_46 w 04.2027 nie da się policzyć i zawieszenie nie rozstrzyga okresu.
    # Zachowania: generator V7M odmawia `jpk.v7m_nieustalony` (a nie cicho pomija), a zaległości pokazują okres jako
    # nierozstrzygnięty (`nie_sprawdzono`), nie go nie ma. Termin JPK za kwiecień to 25.05.2027 (wtorek), a zaległości
    # obejmują terminy do wczoraj, więc okres wchodzi do nich od 26.05.2027.
    from eliczydlo.bledy import VatJpkError
    from eliczydlo.uslugi import jpk as uslugi_jpk
    from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci

    oznacz_profil_vat(conn)
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2027-04-01", "2027-06-30", "wniosek testowy"),
    )
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    sciezka = tmp_path / "zepsuty.xml"
    sciezka.write_text("nie xml", encoding="utf-8")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura))

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.generuj_v7m(cfg, conn, "2027-04", kontekst=kontekst_testowy())
    assert blad.value.kod == "jpk.v7m_nieustalony"

    zaleglosci = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 26))
    assert any(n.okres == "2027-04" and n.obowiazek == "JPK_V7M" for n in zaleglosci.nie_sprawdzono)


def test_zbycie_srodka_w_okresie_korekty_idzie_do_wyjasnien_bez_kwoty(conn):
    # Serwer: zakup 20 000 zł netto + VAT 4 600 zł z proporcją 60 % (odliczenie 0,6), przyjęty 2026-06. Wartość początkowa
    # 20 000 + 4 600 × 0,4 = 21 840 zł jest powyżej 15 000 zł, więc okres korekty to 5 lat, od 2026 do 2030 (art. 91 ust. 2).
    # Środek do 15 000 zł nie miałby okresu w 2028 r. Zbycie 2028-03-15 wypada w okresie korekty. Program zna datę zbycia z ewidencji, ale nie liczy jednorazowej korekty (art. 91 ust. 4 i 5), więc zbycie idzie
    # do wyjaśnień w 03.2028 bez kwoty K_44. Korekta roczna K_45 tego zakupu nie zawiera: to zakup z środkiem trwałym.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.6"), podstawa_czesciowego="art90", srodek_trwaly=True)
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Serwer", "340", date(2026, 6, 4), Decimal("21840.00"), faktura_zakupu_id=faktura,
        sposob_nabycia="D", dokument_przyjecia="FV/1",
    )
    # Zbycie ustawiam wprost na wierszu, bo pełna ścieżka zbycia (`zbadz_skladnik`) księguje też skutki PIT, których ten test nie
    # sprawdza. Kod przyczyny `S` (sprzedaż) jest ze słownika `PRZYCZYNY_ZBYCIA`.
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = ?, przyczyna_zbycia = 'S' WHERE id = ?",
        ("2028-03-15", srodek_id),
    )

    pozycje = korekty_vat.wyjasnienia_okresu(conn, "2028-03")
    assert [(p.rodzaj, p.faktura_id, p.kwota) for p in pozycje] == [("zbycie_w_okresie_korekty", faktura, Decimal("4600.00"))]
    assert korekty_vat.wyjasnienia_okresu(conn, "2028-04") == ()
    assert korekty_vat.korekty_roczne(conn, 2027).zakup == {}


def test_zakup_pojazd_86a_bez_wiersza_pojazdu_idzie_do_wyjasnien_a_nie_cicho(conn):
    # Zakup 1000 zł netto, VAT 230 zł, odliczenie częściowe ze źródłem pojazd_86a (połowa VAT, art. 86a ust. 1), bez wiersza
    # pojazdu i bez środka trwałego. Program nie zna udziału pojazdu, więc K_45 i K_44 nie mają kwoty. Zamiast ciszy zakup
    # idzie do wyjaśnień w 01.2027 z VAT 230,00 zł i powodem (art. 90b, wykorzystanie pojazdu).
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="pojazd_86a",
        srodek_trwaly=False,
    )

    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {}
    assert korekty_vat.wiersze_okresu(conn, "2027-01")[1] == ()
    pozycje = korekty_vat.wyjasnienia_okresu(conn, "2027-01")
    assert [(p.rodzaj, p.faktura_id, p.kwota) for p in pozycje] == [("pojazd_86a_bez_wiersza", faktura, Decimal("230.00"))]
    assert "art. 90b" in pozycje[0].powod
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-02") == ()


def test_zmiana_bez_zmiany_prawa_to_odmowa(conn):
    # Pojazd już w pełnym odliczeniu z ewidencją; zmiana na pełne z tą samą podstawą nie zmienia niczego.
    faktura = _dodaj_fakture_zakupu(conn, netto="100000.00", vat="23000.00", data="2025-01-20", przyjecie_ksef="2025-01-20")
    _wejscie_nabycia(conn, faktura, udzial=100, ewidencja=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(
        conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 6, 15),
    )

    assert blad.value.kod == "korekty.zmiana_bez_zmiany"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_zmiany_pojazdu_nie_po_kolei_to_odmowa(conn):
    # Zmiana z 15.06.2026 jest już w rejestrze. Zmiana z 1.03.2026 wpisana później to odmowa: zmiany idą w kolejności dat.
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(conn, netto="100000.00", vat="23000.00", data="2025-01-20", przyjecie_ksef="2025-01-20")
    _wejscie_nabycia(conn, faktura, udzial=50)
    _zmien(
        conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 6, 15),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 3, 1), prawo="brak")

    assert blad.value.kod == "korekty.zmiana_nie_po_kolei"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def test_zmiana_pojazdu_przed_zakupem_to_odmowa(conn):
    faktura = _dodaj_fakture_zakupu(conn, netto="100000.00", vat="23000.00", data="2025-01-20", przyjecie_ksef="2025-01-20")
    _wejscie_nabycia(conn, faktura, udzial=50)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(
            conn, faktura, data_zmiany=date(2024, 12, 31), prawo="pelne", podstawa_pelnego="ewidencja",
            data_zlozenia_vat26=date(2024, 12, 31),
        )

    assert blad.value.kod == "korekty.data_zmiany_przed_zakupem"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_zmiana_faktury_nie_bedacej_srodkiem_trwalym_to_odmowa(conn):
    # Zwykły zakup z prawem pełnym, bez flagi środka trwałego: zmiana przeznaczenia art. 91 ust. 7a go nie dotyczy.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-02-10")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=False)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 6, 15), prawo="brak")

    assert blad.value.kod == "korekty.nie_srodek_trwaly"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def _faktura_do_ulgi(conn, monkeypatch, *, data="2026-01-29", pozycje=(("23", "1000.00", "230.00"),),
                      brutto="1230.00", status_nabywcy="Czynny"):
    # Faktura sprzedaży bez zapłat, termin 2.02.2026 z XML (stub), nabywca NIP. Stawka 23 % daje podatek do
    # skorygowania, stawka 0 % nie daje.
    faktura = _dodaj_fakture_sprzedazy(conn, data=data, pozycje=pozycje)
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', brutto = ?, "
        "weryfikacja_bialej_listy = ? WHERE id = ?",
        (brutto, '{"status_vat": "' + status_nabywcy + '"}', faktura),
    )
    conn.commit()
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2026, 2, 2))
    return faktura


def test_ulga_za_stara_faktura_po_31_12_roku_wystawienia_plus_3_to_odmowa(conn, monkeypatch):
    # Faktura z 29.01.2026: 3 lata od końca roku wystawienia kończą się 31.12.2029 (art. 89a ust. 2 pkt 5).
    # Od 1.01.2030 ulga nie przysługuje: odmowa bez wpisu.
    faktura = _faktura_do_ulgi(conn, monkeypatch)

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zastosuj_ulge_zle_dlugi(
            conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2030, 1, 1), kontekst=kontekst_testowy()
        )

    assert blad.value.kod == "korekty.za_stara_faktura"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zle_dlugi").fetchone()[0] == 0


def test_ulga_w_dniu_31_12_roku_wystawienia_plus_3_jeszcze_przysluguje(conn, monkeypatch):
    # 31.12.2029 to ostatni dzień z ulgą (dzisiaj > 31.12 roku +3 to odmowa). Okres JPK wynika z terminu: 2026-05.
    faktura = _faktura_do_ulgi(conn, monkeypatch)

    okres, _zdanie = korekty_vat.zastosuj_ulge_zle_dlugi(
        conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2029, 12, 31), kontekst=kontekst_testowy()
    )

    assert okres == "2026-05"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zle_dlugi").fetchone()[0] == 1


def test_ulga_w_zlozonym_okresie_jpk_zwraca_zdanie_o_korekcie(conn, monkeypatch):
    # Ulga z 10.05.2026 wchodzi w JPK za 2026-05, który już złożono: wynik niesie zdanie o korekcie tego okresu.
    faktura = _faktura_do_ulgi(conn, monkeypatch)
    _zlozenie_jpk(conn, "2026-05", "2026-05-25T09:00:00")

    okres, zdanie = korekty_vat.zastosuj_ulge_zle_dlugi(
        conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
    )

    assert okres == "2026-05"
    assert zdanie == "Za 2026-05 JPK jest już złożony, więc trzeba złożyć korektę tego okresu."


def test_ulga_bez_zlozonego_jpk_nie_ma_zdania(conn, monkeypatch):
    # Bez złożenia za 2026-05 nie ma czego korygować w JPK: zdanie pusty napis.
    faktura = _faktura_do_ulgi(conn, monkeypatch)

    okres, zdanie = korekty_vat.zastosuj_ulge_zle_dlugi(
        conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
    )

    assert okres == "2026-05"
    assert zdanie == ""


def test_zmiana_pojazdu_w_zlozonym_okresie_jpk_zwraca_zdanie_o_korekcie(conn):
    # Pojazd 50 % kupiony 10.03.2026. Zmiana na 100 % z 15.05.2026, wpisana w sierpniu z VAT-26 z maja, a JPK za
    # 2026-05 już złożony: K_44 wchodzi w 2026-05 (dzień skutku to dzień zmiany), więc zdanie dotyczy tego okresu.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-03-10", przyjecie_ksef="2026-03-10")
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    _zlozenie_jpk(conn, "2026-05", "2026-05-25T09:00:00")

    zmiana, zdanie = _zmien(
        conn, faktura, data_zmiany=date(2026, 5, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 5, 15),
    )

    assert zmiana > 0
    assert list(korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura)) == ["2026-05"]
    assert zdanie == "Za 2026-05 JPK jest już złożony, więc trzeba złożyć korektę tego okresu."


def test_zdanie_o_zmianie_nie_wymienia_okresu_jpk_ktorego_kwota_sie_nie_zmienila(conn):
    """Pojazd 50 % kupiony 10.03.2026. Zmiana 15.05.2026 na pełne z ewidencją (VAT-26 z tą datą) zmienia K_44 w 2026-05,
    a JPK za 2026-05 już złożony: zdanie o korekcie dotyczy tego okresu. Potem zmiana 100 → 50 w 15.06.2027 (wiersz
    z prawem częściowym 0,5). Jej korekta wchodzi w okresy 2027, a 2026-05 zostaje z kwotą, którą urząd już przyjął.
    Zdanie o tej drugiej zmianie nie może wymieniać 2026-05: taka instrukcja byłaby fałszywa.

    Przed poprawką `_zdanie_o_zmianie` dla drugiej zmiany dawało zdanie o wszystkich kluczach, więc wymieniało 2026-05.
    Po poprawce zdanie zawiera tylko okresy, których kwota się zmieniła."""
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-03-10", przyjecie_ksef="2026-03-10")
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00009", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    _zlozenie_jpk(conn, "2026-05", "2026-05-25T09:00:00")
    _zmien(
        conn, faktura, data_zmiany=date(2026, 5, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 5, 15),
    )

    _, zdanie = _zmien(conn, faktura, data_zmiany=date(2027, 6, 15), prawo="czesciowe", proporcja=Decimal("0.5"))
    assert "2026-05" not in zdanie


def test_ulga_wobec_nabywcy_nieczynnego_to_odmowa(conn, monkeypatch):
    # Ulga wobec nabywcy spoza wykazu wymaga orzeczenia albo wpisu do rejestru długów (art. 89a ust. 2a).
    faktura = _faktura_do_ulgi(conn, monkeypatch, status_nabywcy="Niezarejestrowany")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zastosuj_ulge_zle_dlugi(
            conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
        )

    assert blad.value.kod == "korekty.nabywca_nieczynny"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zle_dlugi").fetchone()[0] == 0


def test_ulga_zastosowana_drugi_raz_to_odmowa_bez_drugiego_wpisu(conn, monkeypatch):
    # Pierwsze zastosowanie zapisuje jeden wiersz (stawka 23 %). Drugie trafia w ten sam klucz i odmawia.
    faktura = _faktura_do_ulgi(conn, monkeypatch)
    korekty_vat.zastosuj_ulge_zle_dlugi(
        conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zastosuj_ulge_zle_dlugi(
            conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
        )

    assert blad.value.kod == "korekty.ulga_juz_zastosowana"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zle_dlugi").fetchone()[0] == 1


def test_ulga_na_fakturze_bez_podatku_naleznego_to_odmowa(conn, monkeypatch):
    # Sprzedaż 0 % (brutto 1 000 zł) nie ma podatku należnego, więc ulga nie ma czego zmniejszyć. Odmowa bez wpisu.
    faktura = _faktura_do_ulgi(conn, monkeypatch, pozycje=(("0", "1000.00", "0.00"),), brutto="1000.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zastosuj_ulge_zle_dlugi(
            conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
        )

    assert blad.value.kod == "korekty.brak_podatku_naleznego"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zle_dlugi").fetchone()[0] == 0


def test_korekta_faktury_po_uldze_to_pozycja_do_wyjasnienia(conn, monkeypatch):
    # Faktura 1 000 + 230 zł, ulga w 05.2026 (minus 230 zł VAT). Potem faktura korygująca taką fakturę (FK), ktora
    # zmniejsza podatek należny drugi raz. Program nie zmienia JPK, ale zgłasza to jako pozycję do wyjaśnienia w 2026-05.
    faktura = _faktura_do_ulgi(conn, monkeypatch)
    korekty_vat.zastosuj_ulge_zle_dlugi(
        conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
    )
    kor = _dodaj_fakture_sprzedazy(
        conn,
        seria="FK",
        numer="FK/2026/1",
        pozycje=(("23", "1000.00", "230.00"),),
        data="2026-05-20",
        koryguje_fakture_id=faktura,
        typ_korekty=1,
    )
    conn.commit()

    wyjasnienia = [w for w in korekty_vat.wyjasnienia_okresu(conn, "2026-05") if w.rodzaj == "korekta_po_uldze"]

    assert [(w.faktura_id, w.kwota) for w in wyjasnienia] == [(faktura, Decimal("230.00"))]


def test_jpk_v7k_wczesniejsza_wysylka_skraca_termin_vat26(conn):
    # Kwartalny podatnik: pierwszy wydatek na auto 4.01.2027, termin z 25. dnia to 25.02.2027. JPK_V7K za 01.2027
    # (miesięczny plik ewidencji) przyjęty przez urząd 10.02.2027, więc wcześniejsza wysyłka jest terminem
    # (art. 86a ust. 12 ustawy o VAT): 10.02.2027, bez przesunięcia.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    _wejscie_pojazdu(
        conn, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=100,
        ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False, kontekst=kontekst_testowy(),
    )
    zlozenia_model.zapisz(
        conn, kanal="jpk_v7k", rodzaj="JPK_V7K", okres="2027-01", zlozono="2027-02-10", status="przyjete"
    )

    terminy = korekty_vat.terminy_vat26(conn)

    assert [(t.faktura_zakupu_id, t.termin) for t in terminy] == [(faktura, date(2027, 2, 10))]


def test_wartosc_skladnika_inna_niz_faktura_to_odmowa_zmiany(conn):
    # Faktura na trzy laptopy po 8 000 zł netto, VAT 23 %: netto 24 000 zł, VAT 5 520 zł. Ewidencja ma jeden
    # składnik za 8 000 zł. Wartość początkowa faktury to 24 000 zł (prawo pełne, VAT nieodliczony 0), więc składnik
    # nie jest całą fakturą: próg 15 000 zł i K_44 liczyłyby się od 24 000 zł. Program odmawia i nie zapisuje zmiany.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="24000.00", vat="5520.00", data="2026-03-05", przyjecie_ksef="2026-03-05"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop 1",
        kst="491",
        data_przyjecia=date(2026, 3, 10),
        wartosc_poczatkowa=Decimal("8000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=faktura,
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 6, 15), prawo="brak")

    assert blad.value.kod == "korekty.wartosc_skladnika_nie_faktury"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}


def _pojazd_50_proc_nabyty_01_2025(conn):
    # Nabycie 01.2025, netto 100 000 zł, VAT 23 000 zł, udział 50 %, bez ewidencji. Wartość początkowa to
    # 100 000 + nieodliczony VAT 11 500 = 111 500 zł, więc próg 15 000 zł nie dotyczy.
    faktura = _dodaj_fakture_zakupu(
        conn, netto="100000.00", vat="23000.00", data="2025-01-20", przyjecie_ksef="2025-01-20"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        kontekst=kontekst_testowy(),
    )
    return faktura


def test_pojazd_zmiana_na_pelne_ze_spozniona_vat26_przesuwa_k44_na_miesiac_zlozenia(conn):
    # Zmiana 15.06.2026 na pełne z ewidencją, VAT-26 złożony 12.08.2026, czyli po 30.06.2026 (koniec miesiąca zmiany,
    # art. 86a ust. 14). Pojazd jest wyłącznie firmowy dopiero od 1.08.2026 (art. 86a ust. 13), więc K_44 idzie w sierpniu.
    # Miesiące od 01.2025 do 08.2026: 19, pozostało 60 − 19 = 41. K_44 = 23 000 × (1 − 0,5) × 41 / 60 = 7 858,33 zł.
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _pojazd_50_proc_nabyty_01_2025(conn)

    _zmien(
        conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 8, 12),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-08": Decimal("7858.33")}


def test_pojazd_vat26_w_pierwszym_dniu_roboczym_po_niedzieli_jest_w_terminie(conn):
    # Zmiana 10.05.2026 na pełne z ewidencją, VAT-26 złożony 01.06.2026. Koniec maja to 31.05.2026, niedziela, więc
    # termin z art. 12 § 5 Ordynacji przesuwa się na poniedziałek 01.06.2026. Złożenie jest w terminie, skutek idzie od maja.
    # Miesiące od 01.2025 do 05.2026: 16, pozostało 60 − 16 = 44. K_44 = 23 000 × (1 − 0,5) × 44 / 60 = 8 433,33 zł.
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _pojazd_50_proc_nabyty_01_2025(conn)

    _zmien(
        conn, faktura, data_zmiany=date(2026, 5, 10), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2026, 6, 1),
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-05": Decimal("8433.33")}


def test_pojazd_zmiana_na_pelne_z_ewidencja_bez_daty_vat26_to_odmowa(conn):
    # Bez daty złożenia VAT-26 program nie wie, od którego miesiąca pojazd jest wyłącznie firmowy (art. 86a ust. 13
    # ustawy o VAT), więc odmawia i nie zapisuje zmiany ani K_44.
    faktura = _pojazd_50_proc_nabyty_01_2025(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja")

    assert blad.value.kod == "korekty.vat26_brak_daty"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}


def test_pojazd_data_vat26_przed_zmiana_albo_przy_innym_prawie_to_odmowa(conn):
    faktura = _pojazd_50_proc_nabyty_01_2025(conn)

    with pytest.raises(NieprawidloweDaneError) as przed:
        _zmien(
            conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="ewidencja",
            data_zlozenia_vat26=date(2026, 6, 14),
        )
    assert przed.value.kod == "korekty.vat26_przed_zmiana"

    with pytest.raises(NieprawidloweDaneError) as zbedna:
        _zmien(
            conn, faktura, data_zmiany=date(2026, 6, 15), prawo="pelne", podstawa_pelnego="przewoz10",
            data_zlozenia_vat26=date(2026, 6, 20),
        )
    assert zbedna.value.kod == "korekty.vat26_zbedna"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def _srodek_z_zmiana_oddanie_2025(conn):
    # Środek 10 000 zł netto, prawo pełne przy zakupie (VAT 2 300 zł odliczony), wartość początkowa 10 000 zł, więc
    # próg 15 000 zł: korekta jednorazowa, która wymaga miesiąca oddania. Zmiana 10.06.2025 na brak, oddanie wpisane
    # w zmianie jako 03.2025 (w 12 miesiącach od końca oddania, art. 91 ust. 7c). Koniec okresu oddania zależy od metody
    # JPK, więc profil obejmuje 2025 r.
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(conn, netto="10000.00", vat="2300.00", data="2025-03-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    _zmien(
        conn, faktura, data_zmiany=date(2025, 6, 10), prawo="brak", rok_oddania=2025, miesiac_oddania=3,
        nieruchomosc=None,
    )
    return faktura


def _przyjmij_srodek_2026_03(conn, faktura):
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Drukarka",
        kst="491",
        data_przyjecia=date(2026, 3, 10),
        wartosc_poczatkowa=Decimal("10000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=faktura,
    )


def test_srodek_z_pozniejszym_przyjeciem_sie_przyjmuje_a_zmiana_przed_nim_zostaje_do_rozliczenia(conn):
    # Korekta ma oddanie 03.2025 z zapisu zmiany (10.06.2025 na brak), a ewidencja podaje przyjęcie 10.03.2026. Przyjęcie
    # przechodzi: zapisane oddanie zastępuje data z ewidencji (wpis w dzienniku), a zmiana sprzed przyjęcia nie jest liczona.
    # Jej okres 2025-06 odmawia JPK z komunikatem do ręcznego rozliczenia, bez powołania art. 91 ust. 7d.
    faktura = _srodek_z_zmiana_oddanie_2025(conn)

    _przyjmij_srodek_2026_03(conn, faktura)

    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 1
    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (None, None)
    wpisy = [
        w for w in dziennik.wpisy(conn, encja="rejestr_vat_srodek_korekty")
        if w["operacja"] == "rejestr_vat_srodek_korekty_poprawiony"
    ]
    assert len(wpisy) == 1
    assert json.loads(wpisy[0]["dane_przed"])["rok_oddania"] == 2025
    assert json.loads(wpisy[0]["dane_po"])["rok_oddania"] == 2026

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura, okres_jpk="2025-06")
    assert blad.value.kod == "korekty.zmiana_przed_oddaniem"
    assert "ręcznie" in str(blad.value)
    assert "ust. 7d" not in str(blad.value)


def test_popraw_oddanie_po_zmianie_to_odmowa_i_nic_nie_zapisuje(conn):
    # Zmiana 10.06.2025 jest przed oddaniem 2026 (przyjęcie 10.03.2026). Program jej nie liczy, więc popraw odmawia
    # przed zapisem, a zapisane oddanie 2025-03 zostaje.
    faktura = _srodek_z_zmiana_oddanie_2025(conn)

    with pytest.raises(NieprawidloweDaneError) as przed:
        korekty_vat.popraw_oddanie_korekty(
            conn, faktura_zakupu_id=faktura, rok_oddania=2026, miesiac_oddania=3, kontekst=kontekst_testowy()
        )
    assert przed.value.kod == "korekty.zmiana_przed_oddaniem"
    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (2025, 3)


def test_popraw_oddanie_przy_srodku_w_ewidencji_zeruje_zapis_i_odmawia_innego_roku(conn):
    # Zmiana 10.06.2026 na brak z oddaniem 03.2026 zgadza się z ewidencją (przyjęcie 10.03.2026), więc zapis środka
    # przechodzi. Zapisane oddanie zeruje się, bo ewidencja je podaje. Rok 2025 nie zgadza się z ewidencją: odmowa.
    # Pełne odliczenie 2 300 zł VAT z zakupu, zmiana na brak po 3 miesiącach: K_44 w 06.2026 to −2 300 zł (jednorazowo,
    # ust. 7c, wszystko w 12 miesiącach od końca oddania 03.2026).
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="10000.00", vat="2300.00", data="2026-03-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    _zmien(
        conn, faktura, data_zmiany=date(2026, 6, 10), prawo="brak", rok_oddania=2026, miesiac_oddania=3,
        nieruchomosc=None,
    )
    _przyjmij_srodek_2026_03(conn, faktura)

    with pytest.raises(NieprawidloweDaneError) as zly_rok:
        korekty_vat.popraw_oddanie_korekty(
            conn, faktura_zakupu_id=faktura, rok_oddania=2025, miesiac_oddania=3, kontekst=kontekst_testowy()
        )
    assert zly_rok.value.kod == "korekty.oddanie_inne_niz_ewidencja"

    korekty_vat.popraw_oddanie_korekty(
        conn, faktura_zakupu_id=faktura, rok_oddania=2026, miesiac_oddania=3, kontekst=kontekst_testowy()
    )
    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (None, None)
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-06": Decimal("-2300.00")}


def test_popraw_oddanie_ze_zmiana_przed_przyjeciem_do_ewidencji_to_odmowa(conn):
    # Zmiana z 10.06.2025 jest przed przyjęciem środka 10.03.2026: okres korekty z oddania to nie policzy, więc odmowa
    # już przy pierwszym popraw, a nie dopiero przy kolejnym.
    faktura = _srodek_z_zmiana_oddanie_2025(conn)

    with pytest.raises(NieprawidloweDaneError) as przed:
        korekty_vat.popraw_oddanie_korekty(
            conn, faktura_zakupu_id=faktura, rok_oddania=2026, miesiac_oddania=3, kontekst=kontekst_testowy()
        )
    assert przed.value.kod == "korekty.zmiana_przed_oddaniem"


def test_popraw_oddanie_duzego_srodka_przed_zmiana_to_odmowa_i_nic_nie_zapisuje(conn):
    # Zakup 05.03.2025 z VAT 4 600 zł nieodliczonym: wartość 20 000 + 4 600 = 24 600 zł > 15 000 zł, korekta wieloletnia.
    # Zmiana 10.06.2025 na pełne. Oddanie 2026 jest po niej, więc ust. 2 jej nie obejmuje (program jej nie liczy): odmowa,
    # zapisane (2025, brak miesiąca) zostaje. Bez poprawki program zapisał 2026 i wywalał JPK każdego okresu.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2025-03-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
    _zmien(
        conn, faktura, data_zmiany=date(2025, 6, 10), prawo="pelne", rok_oddania=2025, miesiac_oddania=None,
        nieruchomosc=False,
    )

    with pytest.raises(NieprawidloweDaneError) as przed:
        korekty_vat.popraw_oddanie_korekty(
            conn, faktura_zakupu_id=faktura, rok_oddania=2026, miesiac_oddania=None, kontekst=kontekst_testowy()
        )
    assert przed.value.kod == "korekty.zmiana_przed_oddaniem"
    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (2025, None)


def test_popraw_oddanie_duzego_srodka_zeruje_zapisany_miesiac(conn):
    # Wartość 24 600 zł (20 000 + 4 600 VAT nieodliczony) > 15 000 zł: okres korekty liczy się od roku, miesiąc nie jest
    # daną korekty. Zmiana 10.06.2026 na pełne, oddanie 2026: poprawka z miesiącem 3 zapisuje (2026, brak miesiąca).
    # Bez poprawki zapis dostawał (2026, 3) i kolejna zmiana na tym samym oddaniu była odmowa.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2026-03-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
    _zmien(
        conn, faktura, data_zmiany=date(2026, 6, 10), prawo="pelne", rok_oddania=2026, miesiac_oddania=None,
        nieruchomosc=False,
    )

    korekty_vat.popraw_oddanie_korekty(
        conn, faktura_zakupu_id=faktura, rok_oddania=2026, miesiac_oddania=3, kontekst=kontekst_testowy()
    )
    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (2026, None)


def test_popraw_oddanie_malego_srodka_bez_miesiaca_to_odmowa(conn):
    # Netto 10 000 zł + VAT 2 300 zł odliczony: wartość 10 000 zł <= 15 000 zł, korekta jednorazowa z art. 91 ust. 7c,
    # która wymaga miesiąca oddania. Zmiana 10.06.2025 na brak, oddanie 03.2025. Popraw z samym rokiem odmawia,
    # a zapisane (2025, 3) zostaje; bez poprawki zapis dostawał (2025, brak) i K_44 się nie dało policzyć.
    faktura = _srodek_z_zmiana_oddanie_2025(conn)

    with pytest.raises(NieprawidloweDaneError) as bez_miesiaca:
        korekty_vat.popraw_oddanie_korekty(
            conn, faktura_zakupu_id=faktura, rok_oddania=2025, miesiac_oddania=None, kontekst=kontekst_testowy()
        )
    assert bez_miesiaca.value.kod == "korekty.brak_miesiaca_oddania"
    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (2025, 3)


def test_zmiana_przed_oddaniem_odmawia_tylko_swojego_okresu_jpk(conn):
    # Zakup 05.03.2025 z prawem brak, wartość 24 600 zł > 15 000 zł, 5 lat (nieruchomość nie). Zmiana 10.06.2025 na
    # pełne i zmiana 10.09.2026 na brak, oddanie wpisane przy obu jako 2025. Potem oddanie zostaje przestawione na 2026
    # (stary błąd), więc zmiana z 2025 jest przed oddaniem: jej okres 2025-06 odmawia (program jej nie liczy).
    # Zmiana z 2026: różnica VAT 4 600 zł (pełne na brak) w dół, po 4 600 / 5 = 920 zł w każdym z lat 2027-2031 (ust. 2 i 3),
    # ze znakiem minus. Okres 2027-01 nie jest okresem zmiany z 2025, więc liczy się normalnie.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2025-03-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
    _zmien(
        conn, faktura, data_zmiany=date(2025, 6, 10), prawo="pelne", rok_oddania=2025, miesiac_oddania=None,
        nieruchomosc=False,
    )
    _zmien(
        conn, faktura, data_zmiany=date(2026, 9, 10), prawo="brak", rok_oddania=2025, miesiac_oddania=None,
        nieruchomosc=False,
    )
    conn.execute("UPDATE rejestr_vat_srodek_korekty SET rok_oddania = 2026 WHERE faktura_zakupu_id = ?", (faktura,))

    with pytest.raises(NieprawidloweDaneError) as zla:
        korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura, "2025-06")
    assert zla.value.kod == "korekty.zmiana_przed_oddaniem"
    with pytest.raises(NieprawidloweDaneError):
        korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura)
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura, "2027-01") == {
        "2027-01": Decimal("-920"),
        "2028-01": Decimal("-920"),
        "2029-01": Decimal("-920"),
        "2030-01": Decimal("-920"),
        "2031-01": Decimal("-920"),
    }


def _zaplata_gotowka(conn, faktura, data, kwota):
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, ?, ?)",
        (faktura, data, kwota),
    )
    conn.commit()


def _zasiej_kpir_2026(conn):
    # Zakup zagraniczny księguje się w KPiR: remanent i tytuły jak w fiksturze testów zakupów zagranicznych.
    zasiej_zbieg_tytulow(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))


def _import_uslug_niemiec(cfg, conn):
    # Import usług od niemieckiego usługodawcy bez numeru VAT UE (BRAK): wystawienie i wykonanie 08.09.2026,
    # netto 10 000 zł, stawka 23 %, VAT 2 300 zł.
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg, conn, kontekst=kontekst_testowy(), numer_faktury="DE-IMP-1", nazwa_dostawcy="Kleinunternehmer Beispiel",
        adres_dostawcy="Testowa 1, Berlin", kraj_dostawcy="DE", nr_vat_dostawcy="BRAK", data_wystawienia="2026-09-08", data_wykonania="2026-09-08",
        data_zaplaty="2026-09-08", waluta="PLN", kwota_netto="10000.00", odliczenie="pelne", stawka_vat="23",
        potwierdzam_art_28b=True,
    )


def _dostawa_art17_niemiec(cfg, conn):
    # Dostawa towaru z art. 17 od niemieckiego dostawcy: wystawienie i dostawa 08.09.2026, netto 10 000 zł, VAT 2 300 zł.
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg, conn, kontekst=kontekst_testowy(), numer_faktury="DE-ART17-1", nazwa_dostawcy="Dostawca Rhein GmbH",
        adres_dostawcy="Testowa 1, Berlin", kraj_dostawcy="DE", nr_vat_dostawcy="DE123456789", data_wystawienia="2026-09-08",
        data_wykonania="2026-09-08", data_zaplaty="2026-09-08", waluta="PLN", kwota_netto="10000,00",
        odliczenie="pelne", towar_art17=True, stawka_vat="23", oswiadczenie_art17=True, kolumna_kosztu="15",
    )


def test_brak_xml_przed_uplywem_90_dni_od_wystawienia_nie_daje_pozycji(conn):
    # Faktura 04.01.2027 bez XML, bez zapłaty. Od 04.01 do 31.01 jest 27 dni, do 28.02 jest 55, do 31.03 jest 86,
    # więc 90. dzień to 04.04.2027. Okres 2027-03 kończy się 31.03, przed tym dniem: pozycji nie ma. Okres 2027-04
    # kończy się 30.04, po nim: pozycja jest.
    oznacz_profil_vat(conn)
    faktura = _zakup_bez_xml(conn, "")

    assert korekty_vat.wyjasnienia_okresu(conn, "2027-03") == ()
    assert [(w.faktura_id, w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        (faktura, "brak_xml", Decimal("230.00"))
    ]


@pytest.mark.parametrize("data_zaplaty", ["2027-03-01", "2027-04-04"])
def test_brak_xml_zaplacona_w_calosci_do_dnia_90_znika(conn, data_zaplaty):
    # Brutto 1230 zł zapłacone gotówką 01.03.2027 albo 04.04.2027. Dzień 04.04 to 90. dzień od 04.01 (patrz test
    # wyżej), więc ostatnia zapłata nie jest później niż granica i okres 2027-04 nie dostaje pozycji (art. 89b ust. 1a).
    oznacz_profil_vat(conn)
    faktura = _zakup_bez_xml(conn, "")
    _zaplata_gotowka(conn, faktura, data_zaplaty, "1230.00")

    assert korekty_vat.wyjasnienia_okresu(conn, "2027-04") == ()


def test_brak_xml_zaplacona_po_dniu_90_zostaje(conn):
    # Brutto 1230 zł zapłacone 05.04.2027, dzień po 90. dniu (04.04.2027). Zapłata późniejsza nie znosi pozycji.
    oznacz_profil_vat(conn)
    faktura = _zakup_bez_xml(conn, "")
    _zaplata_gotowka(conn, faktura, "2027-04-05", "1230.00")

    assert [(w.faktura_id, w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        (faktura, "brak_xml", Decimal("230.00"))
    ]


def test_brak_xml_czesciowo_zaplacona_zostaje(conn):
    # 615 zł z 1230 zł brutto zapłacone 01.03.2027, w terminie. Faktura nie jest zapłacona w całości: pozycja zostaje.
    oznacz_profil_vat(conn)
    faktura = _zakup_bez_xml(conn, "")
    _zaplata_gotowka(conn, faktura, "2027-03-01", "615.00")

    assert [(w.faktura_id, w.rodzaj, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2027-04")] == [
        (faktura, "brak_xml", Decimal("230.00"))
    ]


def test_brak_xml_krajowa_niezaplacona_po_90_dniach_daje_pozycje_w_kolejnych_okresach(conn):
    # Faktura krajowa 04.01.2027 bez XML i bez zapłaty. Po 04.04.2027 pozycja jest w okresie 2027-04 (koniec 30.04)
    # i w 2027-05 (koniec 31.05).
    oznacz_profil_vat(conn)
    faktura = _zakup_bez_xml(conn, "")

    for okres in ("2027-04", "2027-05"):
        assert [(w.faktura_id, w.rodzaj) for w in korekty_vat.wyjasnienia_okresu(conn, okres)] == [(faktura, "brak_xml")]


def test_brak_xml_import_uslug_nie_daje_pozycji(cfg, conn):
    # Wystawienie 08.09.2026 plus 90 dni: wrzesień 22 dni do 30.09, październik 31 (53), listopad 30 (83), grudzień 7
    # (90), czyli 07.12.2026. Okres 2026-12 kończy się 31.12, po tym dniu, więc bez wyłączenia dałby pozycję.
    oznacz_profil_vat(conn)
    _zasiej_kpir_2026(conn)
    _import_uslug_niemiec(cfg, conn)

    assert korekty_vat.wyjasnienia_okresu(conn, "2026-12") == ()
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-01") == ()


def test_brak_xml_art17_nie_daje_pozycji(cfg, conn):
    # Dostawa z art. 17 z 08.09.2026: 90. dzień od wystawienia to 07.12.2026, jak przy imporcie usług. Okres 2026-12
    # kończy się po nim, ale odwrotne obciążenie nie dostaje pozycji z terminu płatności.
    oznacz_profil_vat(conn)
    _zasiej_kpir_2026(conn)
    _dostawa_art17_niemiec(cfg, conn)

    assert korekty_vat.wyjasnienia_okresu(conn, "2026-12") == ()
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-01") == ()


@pytest.mark.parametrize("rok", [2002, 0])
def test_popraw_oddanie_poza_zakresem_lat_odmawia_przed_zapisem(conn, rok):
    # Ustawa o VAT z 2004 r. obejmuje lata 2004-2100. Rok 2002 i 0 dostają tę samą odmowę co przy zmianie przeznaczenia,
    # `korekty.rok_oddania_zly`, przed zapisem. Zapisane oddanie 03.2025 zostaje. Bez poprawki rok 2002 przeszedłby
    # zapis, a rok 0 wywaliłby `ValueError` z `date(0, ...)`.
    faktura = _srodek_z_zmiana_oddanie_2025(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.popraw_oddanie_korekty(
            conn, faktura_zakupu_id=faktura, rok_oddania=rok, miesiac_oddania=3, kontekst=kontekst_testowy()
        )
    assert blad.value.kod == "korekty.rok_oddania_zly"
    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (2025, 3)


def test_okres_jpk_z_ewidencja_zmiana_przed_przyjeciem_nie_podaje_popraw(conn):
    # Zakup 05.03.2025, wartość 24 600 zł (20 000 + VAT 4 600 nieodliczony) > 15 000 zł. Zmiana 10.06.2025 na pełne. Przyjęcie
    # 10.03.2026 w ewidencji, a zapisany rok oddania wyzerowany, jak zostawia `popraw` w tej gałęzi. Okres 2025-06 odmawia
    # (do ręcznego rozliczenia). Przyjęcie z ewidencji wyznacza oddanie, więc komunikat nie każe `oddanie-popraw`.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="20000.00", vat="4600.00", data="2025-03-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
    _zmien(
        conn, faktura, data_zmiany=date(2025, 6, 10), prawo="pelne", rok_oddania=2025, miesiac_oddania=None,
        nieruchomosc=False,
    )
    conn.execute("UPDATE rejestr_vat_srodek_korekty SET rok_oddania = NULL WHERE faktura_zakupu_id = ?", (faktura,))
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna, "
        "faktura_zakupu_id) VALUES ('Maszyna', '491', '2026-03-10', '24600', '0.20', ?)",
        (faktura,),
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura, okres_jpk="2025-06")

    assert blad.value.kod == "korekty.zmiana_przed_oddaniem"
    assert "ręcznie" in str(blad.value)
    assert "ust. 7d" not in str(blad.value)
    assert "oddanie-popraw" not in str(blad.value)


def test_przyjecie_z_oddaniem_innym_niz_zmiana_w_okresie_podaje_popraw(conn):
    # Zmiana 20.03.2026 na brak (małe środki, 10 000 zł), oddanie wpisane jako 2025-03. Przyjęcie 10.03.2026 jest przed
    # zmianą, a okres korekty z przyjęcia zaczyna się od marca 2026: zmiana w nim leży, więc `oddanie-popraw` ma sens
    # i komunikat go podaje. Odmowa przed zapisem środka, bez wpisu.
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(conn, netto="10000.00", vat="2300.00", data="2025-03-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    _zmien(
        conn, faktura, data_zmiany=date(2026, 3, 20), prawo="brak", rok_oddania=2025, miesiac_oddania=3,
        nieruchomosc=None,
    )

    with pytest.raises(KpirError) as blad:
        _przyjmij_srodek_2026_03(conn, faktura)

    assert blad.value.kod == "kpir.srodek_kolidje_z_korekta_vat"
    assert "oddanie-popraw" in str(blad.value)
    assert "ust. 7d" not in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_popraw_oddanie_z_ewidencja_zmiana_przed_przyjeciem_odmawia_bez_polecenia(conn):
    # Ewidencja ma środek z przyjęciem 10.03.2026, wpisany wprost w bazie po zmianie 10.06.2025 na brak (oddanie 03.2025).
    # Zmiana jest przed przyjęciem: program jej nie liczy, rozlicza się ją ręcznie. Przyjęcie z ewidencji wyznacza oddanie, więc
    # `oddanie-popraw` odmawia i nie może być poleceniem. Odmowa przed zapisem, zapisane oddanie 2025-03 zostaje.
    faktura = _srodek_z_zmiana_oddanie_2025(conn)
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna, "
        "faktura_zakupu_id) VALUES ('Drukarka', '491', '2026-03-10', '10000', '0.20', ?)",
        (faktura,),
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.popraw_oddanie_korekty(
            conn, faktura_zakupu_id=faktura, rok_oddania=2026, miesiac_oddania=3, kontekst=kontekst_testowy()
        )

    assert blad.value.kod == "korekty.zmiana_przed_oddaniem"
    assert "ręcznie" in str(blad.value)
    assert "ust. 7d" not in str(blad.value)
    assert "oddanie-popraw" not in str(blad.value)
    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (2025, 3)


def _srodek_male_zmiana_w_2026(conn):
    # Środek 10 000 zł netto, VAT 2 300 zł odliczony w pełni: wartość początkowa 10 000 zł, do progu 15 000 zł, więc korekta
    # jednorazowa z miesiącem oddania. Oddanie wpisane 01.2025, zmiana 10.03.2026 na brak. Od końca stycznia 2025 do marca
    # 2026 mija 14 miesięcy, więc przy oddaniu 2025-01 zmiana wypada poza 12-miesięczny termin (art. 91 ust. 7c).
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(conn, netto="10000.00", vat="2300.00", data="2025-01-20")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    _zmien(
        conn, faktura, data_zmiany=date(2026, 3, 10), prawo="brak", rok_oddania=2025, miesiac_oddania=1,
        nieruchomosc=None,
    )
    return faktura


def test_poprawka_oddania_zostawia_slad_i_zmienia_k44(conn):
    # Oddanie 2025-01 daje okres korekty do 2026-01, więc zmiana 2026-03 nie daje K_44. Poprawka na 2026-01 przesuwa
    # koniec do 2027-01: zmiana z pełnego na brak to 2 300 zł × (0 − 1) = −2 300,00 zł w okresie zmiany, 2026-03.
    # Dziennik ma stare oddanie 2025-01 i nowe 2026-01.
    faktura = _srodek_male_zmiana_w_2026(conn)
    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {}

    korekty_vat.popraw_oddanie_korekty(
        conn, faktura_zakupu_id=faktura, rok_oddania=2026, miesiac_oddania=1, kontekst=kontekst_testowy()
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura) == {"2026-03": Decimal("-2300.00")}
    wpisy = [
        w for w in dziennik.wpisy(conn, encja="rejestr_vat_srodek_korekty")
        if w["operacja"] == "rejestr_vat_srodek_korekty_poprawiony"
    ]
    assert len(wpisy) == 1
    assert json.loads(wpisy[0]["dane_przed"])["rok_oddania"] == 2025
    assert json.loads(wpisy[0]["dane_po"])["rok_oddania"] == 2026


def test_poprawka_oddania_po_zlozeniu_jpk_odmawia_bez_zmian(conn):
    # Ta sama faktura, a JPK za 01.2026 jest złożony. Poprawka na 2026-01 zmieniłaby okres korekty K_44 w tym JPK, więc
    # odmawia z okresem w komunikacie. Zapisane oddanie 2025-01 zostaje, wpisu w dzienniku nie ma.
    faktura = _srodek_male_zmiana_w_2026(conn)
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", okres="2026-01", zlozono="2026-02-10", status="przyjete"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.popraw_oddanie_korekty(
            conn, faktura_zakupu_id=faktura, rok_oddania=2026, miesiac_oddania=1, kontekst=kontekst_testowy()
        )

    assert blad.value.kod == "korekty.dane_srodka_zablokowane"
    assert "2026-01" in str(blad.value)
    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (2025, 1)
    assert [
        w for w in dziennik.wpisy(conn, encja="rejestr_vat_srodek_korekty")
        if w["operacja"] == "rejestr_vat_srodek_korekty_poprawiony"
    ] == []


def test_brak_xml_vat_rr_nie_daje_pozycji(conn):
    # VAT RR odlicza się dopiero przy zapłacie (art. 116 ust. 6 ustawy o VAT), więc 90 dni od terminu nie rodzi pozycji
    # brak_xml. Faktura bez XML i bez zapłaty, okres 2026-12, po 90 dniach od wystawienia 05.08.2026 (03.11.2026).
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-08-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE rejestr_vat_zakup SET dokument_zakupu = 'VAT_RR' WHERE faktura_zakupu_id = ?", (faktura,))
    conn.commit()

    wyjasnienia = korekty_vat.wyjasnienia_okresu(conn, "2026-12")
    assert not any(w.rodzaj == "brak_xml" and w.faktura_id == faktura for w in wyjasnienia)


def test_brak_xml_faktura_z_korekta_na_minus_zaplacona_po_korekcie_nie_daje_pozycji(conn, tmp_path):
    # Faktura 1230 zł brutto (netto 1000, VAT 230) bez pliku XML, korekta na minus -123 zł wskazuje jej numer KSeF.
    # Brutto po korekcie: 1230 - 123 = 1107 zł. Zapłacone 1107 zł 15.10.2026, w terminie do 03.11.2026. Porownanie z 1230 zł
    # zostawiało pozycję brak_xml, a po korekcie jej nie ma.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, nr_ksef=_NR_KSEF_PIERWOTNEJ, netto="1000.00", vat="230.00", data="2026-08-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = '' WHERE id = ?", (faktura,))
    conn.commit()
    _kor_zakupu_z_xml(conn, tmp_path, data="2026-12-10", korygowana_ksef=_NR_KSEF_PIERWOTNEJ)
    _zaplata_gotowka(conn, faktura, "2026-10-15", "1107.00")

    wyjasnienia = korekty_vat.wyjasnienia_okresu(conn, "2026-12")
    assert not any(w.rodzaj == "brak_xml" and w.faktura_id == faktura for w in wyjasnienia)


def test_brak_xml_faktura_w_walucie_obcej_nie_porownuje_sie_z_zlotowkowa_zaplata(conn):
    # Brutto 1230 w walucie obcej, zapłata 1230 zł z gotówki. Zapłaty są w złotych, a brutto w walucie, więc
    # porównania w jednej walucie nie ma i pozycja brak_xml zostaje (w terminie, po 90 dniach od wystawienia).
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-08-05")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR', sciezka_xml = '' WHERE id = ?", (faktura,))
    conn.commit()
    _zaplata_gotowka(conn, faktura, "2026-10-15", "1230.00")

    wyjasnienia = korekty_vat.wyjasnienia_okresu(conn, "2026-12")
    assert any(w.rodzaj == "brak_xml" and w.faktura_id == faktura for w in wyjasnienia)


def test_zakup_starszy_niz_okno_bez_xml_nie_blokuje_jpk(conn):
    # Zakup krajowy 15.01.2026, netto 1000, VAT 230, brutto 1230, po wpisie do rejestru bez pliku XML
    # (pusta ścieżka). Zapłata gotówką 1230 zł 10.02.2028.
    # JPK za 2028-02: okno dwóch lat zaczyna się 01.02.2026, więc zakup jest starszy niż okno, a zapłata
    # wypada w 2028-02. Bez XML termin jest nieznany (art. 89b ust. 1), więc K_46 i K_47 się nie liczą: `wiersze_okresu`
    # nie ma kwoty k_46 ani k_47 i nie rzuca. Pozycja `brak_xml` zostaje, bo zapłata nie jest w terminie: 90 dni od
    # wystawienia to 15.04.2026, a zapłata 10.02.2028 jest po nim. Bez poprawki `zaplaty_zakupu_z_xml` rzucało odmowę
    # `korekty.platnosc_xml_nieczytelna` i blokowało każdy JPK.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-01-15")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = '' WHERE id = ?", (faktura,))
    conn.commit()
    _zaplata_gotowka(conn, faktura, "2028-02-10", "1230.00")

    _, zakup = korekty_vat.wiersze_okresu(conn, "2028-02")
    assert all("k_46" not in w.kwoty and "k_47" not in w.kwoty for w in zakup)

    wyjasnienia = korekty_vat.wyjasnienia_okresu(conn, "2028-02")
    assert [(w.faktura_id, w.rodzaj, w.kwota) for w in wyjasnienia] == [(faktura, "brak_xml", Decimal("230.00"))]


#: Rada, którą niesie każde miejsce braku metody JPK w korektach (`korekty_vat._RADA_METODY_JPK`), dosłownie.
_RADA_KARTOTEKI_KOREKTY = "uzupełnij profil podatkowy, a w spółce kartotekę statusu VAT"


def _profil_tylko_do_konca_2026(conn) -> None:
    """Profil obejmuje 2026. Za 2027 nie ma ani profilu, ani kartoteki, więc metody JPK nie da się ustalić."""
    oznacz_profil_vat(conn, obowiazuje_do=date(2026, 12, 31))


def _zakup_z_prewspolczynnikiem(conn) -> int:
    """Zakup 2026 z częściowym prawem i źródłem `prewspolczynnik_86_2a` dopisanym po zapisie (wiersz bez źródła)."""
    _profil_tylko_do_konca_2026(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04")
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )
    conn.execute("UPDATE rejestr_vat_zakup SET podstawa_czesciowego = NULL WHERE faktura_zakupu_id = ?", (faktura,))
    rv.uzupelnij_podstawe_czesciowego(conn, faktura, "prewspolczynnik_86_2a")
    conn.commit()
    return faktura


def test_brak_metody_w_deklaracji_za_okres_wskazuje_kartoteke(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._deklaracja_za(conn, "2026-05")

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert _RADA_KARTOTEKI_KOREKTY in str(blad.value)


def test_brak_metody_w_koncu_okresu_90_dnia_wskazuje_kartoteke(conn):
    # Termin w styczniu i korekta w lutym: ten sam kwartał, więc koniec okresu zależy od metody JPK.
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._koniec_90_i_miejsce_k46(conn, "2026-01", "2026-02")

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert _RADA_KARTOTEKI_KOREKTY in str(blad.value)


def test_brak_metody_w_terminie_7c_wskazuje_kartoteke(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._ostatni_okres_7c(conn, 2026, 3)

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert _RADA_KARTOTEKI_KOREKTY in str(blad.value)


def test_brak_metody_w_okresie_zmiany_wskazuje_kartoteke(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._okres_rozliczeniowy(conn, date(2026, 10, 1))

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert _RADA_KARTOTEKI_KOREKTY in str(blad.value)


def test_brak_metody_w_pierwszym_okresie_roku_wskazuje_kartoteke(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._pierwszy_okres_roku(conn, 2026)

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert _RADA_KARTOTEKI_KOREKTY in str(blad.value)


def test_zdanie_o_prewspolczynniku_bez_metody_wskazuje_kartoteke(conn):
    # Zakup z prewspółczynnikiem bez metody: zdanie nie rozstrzyga okresu wyjaśnień i mówi, co uzupełnić.
    faktura = _zakup_z_prewspolczynnikiem(conn)

    zdanie = korekty_vat._zdanie_po_uzupelnieniu(conn, faktura)

    assert "nie wiadomo, w którym okresie zakup pojawi się w wyjaśnieniach" in zdanie
    assert _RADA_KARTOTEKI_KOREKTY in zdanie


def test_wyjasnienia_zakupu_bez_metody_wskazuja_kartoteke(conn):
    _zakup_z_prewspolczynnikiem(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._podstawy_nieznane_k45(conn, "2027-01", [])

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert _RADA_KARTOTEKI_KOREKTY in str(blad.value)


def test_korekta_roczna_nieznanego_udzialu_bez_metody_wskazuje_kartoteke(conn):
    _profil_tylko_do_konca_2026(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04")
    _wiersz_sprzed_udzialu(conn, faktura)
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._korekty_roczne_okresu(conn, "2027-01")

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert _RADA_KARTOTEKI_KOREKTY in str(blad.value)


def test_k44_srodka_nabycia_bez_metody_wskazuje_kartoteke(conn):
    _profil_tylko_do_konca_2026(conn)
    wynik = _wnt_pln(conn, odliczenie="czesciowe", proporcja=Decimal("0.5"), srodek_trwaly=True)
    conn.execute("UPDATE rejestr_vat_nabycie_towarow SET udzial_pojazdu = 'nieznany' WHERE id = ?", (wynik.id,))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._srodki_bez_korekty_k44(conn, "2027-01", [])

    assert blad.value.kod == "korekty.brak_metody_jpk"
    assert _RADA_KARTOTEKI_KOREKTY in str(blad.value)


def _xml_korekty_srodka(tmp_path, nazwa: str, nr_ksef_oryginalu: str) -> str:
    """XML FA(3) korekty z `RodzajFaktury` KOR i numerem KSeF korygowanej faktury, zapisany w katalogu testu."""
    sciezka = tmp_path / f"{nazwa}.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS_MAIN}"><Fa><RodzajFaktury>KOR</RodzajFaktury>'
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "<Adnotacje><P_16>2</P_16></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def test_korekta_przyjetego_srodka_nie_blokuje_zmiany_przeznaczenia(conn, tmp_path):
    """Środek 20 000 zł netto i VAT 4 600 zł z prawem pełnym, przyjęty w ewidencji za 20 000 zł. Potem korekta
    -1 000 zł netto i -230 zł VAT zaksięgowana do tego środka. Wartość początkowa po korekcie to 19 000 zł, więc
    składnik w ewidencji (20 000 zł) różni się od wartości faktury po korekcie. To nie jest drugi składnik: korekta
    zmienia wartość tego samego środka, więc zmiana przeznaczenia na `brak` ma się zapisać.
    Przed poprawką odmowa `korekty.wartosc_skladnika_nie_faktury`."""
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-SRODEK-PRZYJETY", netto="20000.00", vat="4600.00", data="2026-03-05", przyjecie_ksef="2026-03-05"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Maszyna",
        kst="491",
        data_przyjecia=date(2026, 3, 10),
        wartosc_poczatkowa=Decimal("20000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=faktura,
    )
    korekta = _dodaj_fakture_zakupu(
        conn, nr_ksef="KOR-SRODEK-PRZYJETY", netto="-1000.00", vat="-230.00", data="2026-06-20", przyjecie_ksef="2026-06-20"
    )
    conn.execute(
        "UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', sciezka_xml = ? WHERE id = ?",
        (_xml_korekty_srodka(tmp_path, "kor-srodek-n2", "ZAK-SRODEK-PRZYJETY"), korekta),
    )
    conn.commit()
    rv.zasilanie_zakup(conn, korekta, prawo_do_odliczenia="pelne", srodek_trwaly=True)

    zmiana, _zdanie = _zmien(conn, faktura, data_zmiany=date(2026, 6, 15), prawo="brak", rok_oddania=2026)

    assert isinstance(zmiana, int)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def _srodek_art90_z_korekta(conn, tmp_path, *, nr_ksef: str, nr_korekty: str, data_korekty: str) -> tuple[int, int]:
    """Zakup 20 000 zł netto i 4 600 zł VAT z 04.06.2026, prawo częściowe 0,5 (art. 90), przyjęty w ewidencji za 22 300 zł
    (20 000 + 4 600 x 0,5). Korekta KOR -5 000 zł netto i -1 150 zł VAT z prawem 0,5, z podaną datą. Proporcja roku 2026
    to 0,6 (60 000 zł z prawem, 40 000 zł zwolnione). Zwraca (zakup, korekta)."""
    oznacz_profil_vat(conn)
    for numer, pozycje, data in (
        ("FV/2026/1", (("23", "60000.00", "13800.00"),), "2026-06-10"),
        ("FV/2026/2", (("zw", "40000.00", "0.00"),), "2026-07-10"),
    ):
        rv.zasilanie_sprzedaz(conn, _dodaj_fakture_sprzedazy(conn, numer=numer, pozycje=pozycje, data=data))
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef=nr_ksef, netto="20000.00", vat="4600.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(
        conn, zakup, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90",
        srodek_trwaly=True,
    )
    srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Serwer", "340", date(2026, 6, 4), Decimal("22300.00"), faktura_zakupu_id=zakup,
        sposob_nabycia="D", dokument_przyjecia="FV/1",
    )
    # Rok i miesiąc oddania oraz rodzaj środka zapisuje się przez tę samą usługę co okno i CLI. Bez nich K_44 idzie do
    # wyjaśnień, a kwoty w teście by nie wyszły.
    korekty_vat.zapisz_dane_srodka(
        conn, faktura_zakupu_id=zakup, rok_oddania=None, miesiac_oddania=None, nieruchomosc=False,
        kontekst=kontekst_testowy("dane środka"),
    )
    korekta = _dodaj_fakture_zakupu(
        conn, nr_ksef=nr_korekty, netto="-5000.00", vat="-1150.00", data=data_korekty, przyjecie_ksef=data_korekty
    )
    conn.execute(
        "UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', sciezka_xml = ? WHERE id = ?",
        (_xml_korekty_srodka(tmp_path, nr_korekty.lower(), nr_ksef), korekta),
    )
    conn.commit()
    rv.zasilanie_zakup(
        conn, korekta, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90",
        srodek_trwaly=True,
    )
    return zakup, korekta


def test_k44_kandydaci_pomijaja_korekte_srodka_z_oryginalem_w_programie(conn, tmp_path):
    """Korekta środka, której faktura pierwotna jest środkiem w programie, nie jest osobnym kandydatem K_44: jej kwoty
    wchodzą do wartości i VAT oryginału. Korekta bez oryginału w programie zostaje kandydatem, bo inaczej jej VAT
    zniknąłby z K_44 bez pozycji do wyjaśnień. Przed poprawką lista kandydatów nie miała żadnej korekty."""
    oznacz_profil_vat(conn)
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-PROGRAM", netto="20000.00", vat="4600.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(
        conn, zakup, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90",
        srodek_trwaly=True,
    )
    korekta = _dodaj_fakture_zakupu(
        conn, nr_ksef="KOR-PROGRAM", netto="-1000.00", vat="-230.00", data="2026-12-28", przyjecie_ksef="2026-12-28"
    )
    osierocona = _dodaj_fakture_zakupu(
        conn, nr_ksef="KOR-OBCA", netto="-500.00", vat="-115.00", data="2026-12-28", przyjecie_ksef="2026-12-28"
    )
    for kor, nr_oryginalu in ((korekta, "ZAK-PROGRAM"), (osierocona, "NIE-MA-W-PROGRAMIE")):
        conn.execute(
            "UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', sciezka_xml = ? WHERE id = ?",
            (_xml_korekty_srodka(tmp_path, f"kor-n3-{kor}", nr_oryginalu), kor),
        )
        rv.zasilanie_zakup(
            conn, kor, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90",
            srodek_trwaly=True,
        )
    conn.commit()

    _, zakupy = korekty_vat.wiersze_okresu(conn, "2027-01")
    k44 = [w.faktura_zakupu_id for w in zakupy if "k_44" in w.kwoty]
    assert korekta not in k44
    # Zakup bez danych środka i korekta bez oryginału w programie idą do wyjaśnień, a korekta z oryginałem nie.
    wyjasnienia = {w.faktura_id for w in korekty_vat.wyjasnienia_okresu(conn, "2027-01")}
    assert korekta not in wyjasnienia
    assert zakup in wyjasnienia
    assert osierocona in wyjasnienia


def test_korekta_srodka_z_prawem_czesciowym_daje_jedna_pozycje_k44_69_zl(conn, tmp_path):
    """Środek z prawem 0,5, korekta -5 000 zł i -1 150 zł VAT, proporcja roku 2027 względem roku 2026 to 0,6.
    Wartość po korekcie 15 000 + 3 450 x 0,5 = 16 725 zł, więc okres korekty to 5 lat. Różnica za 2026:
    (0,6 - 0,5) x 3 450 / 5 = 69,00 zł. K_44 za 2027-01 to jedna pozycja z tą kwotą, a korekta nie ma wyjaśnienia."""
    zakup, korekta = _srodek_art90_z_korekta(
        conn, tmp_path, nr_ksef="ZAK-PART", nr_korekty="KOR-PART", data_korekty="2026-12-28"
    )

    _, zakupy = korekty_vat.wiersze_okresu(conn, "2027-01")

    k44 = [w for w in zakupy if "k_44" in w.kwoty]
    assert [(w.faktura_zakupu_id, w.kwoty["k_44"]) for w in k44] == [(zakup, Decimal("69.00"))]
    assert not any(p.faktura_id == korekta for p in korekty_vat.wyjasnienia_okresu(conn, "2027-01"))


def test_k44_za_rok_nie_liczy_korekty_z_pozniejszego_roku(conn, tmp_path):
    """Ta sama konstrukcja co wyżej, ale korekta jest z lutego 2028. Ponowne wygenerowanie JPK za 2027-01 nie może jej
    wliczać: wartość i VAT za K_44 tego roku to tylko zakup, bo korekta z 2028 jest po końcu 2027. VAT 4 600 zł, więc
    (0,6 - 0,5) x 4 600 / 5 = 92,00 zł. Przed poprawką korekta z 2028 zmieniała K_44 na 69,00 zł."""
    zakup, _ = _srodek_art90_z_korekta(
        conn, tmp_path, nr_ksef="ZAK-POZNIEJ", nr_korekty="KOR-POZNIEJ", data_korekty="2028-02-10"
    )

    _, zakupy = korekty_vat.wiersze_okresu(conn, "2027-01")

    k44 = [w for w in zakupy if "k_44" in w.kwoty]
    assert [(w.faktura_zakupu_id, w.kwoty["k_44"]) for w in k44] == [(zakup, Decimal("92.00"))]


def test_k44_z_korekta_srodka_bez_xml_odmawia(conn, tmp_path):
    """Korekta środka bez pliku XML nie wie, do którego oryginału należy. Liczenie K_44 po cichu wracałoby do
    wartości sprzed korekty, więc okres z K_44 odmawia (brak XML z KSeF, `faktury.zakup_bez_xml`)."""
    _, korekta = _srodek_art90_z_korekta(conn, tmp_path, nr_ksef="ZAK-BEZXML", nr_korekty="KOR-BEZXML", data_korekty="2026-12-28")
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ?, numer_faktury = 'FK/BEZXML' WHERE id = ?",
        (str(tmp_path / "brak.xml"), korekta),
    )
    conn.commit()

    # Komunikat podaje id i numer korekty, żeby było wiadomo, którą poprawić.
    with pytest.raises(faktury_odtworz.ZakupXmlError) as blad:
        korekty_vat.wiersze_okresu(conn, "2027-01")
    assert f"id={korekta}" in str(blad.value)
    assert "FK/BEZXML" in str(blad.value)


def _korekta_srodka_r5(conn, tmp_path, *, nazwa: str, netto: str, vat: str, data: str) -> int:
    """Korekta KOR do środka `ZAK-R5` z XML wskazującym oryginał, zaksięgowana z datą `data`."""
    korekta = _dodaj_fakture_zakupu(conn, nr_ksef=nazwa, netto=netto, vat=vat, data=data, przyjecie_ksef=data)
    conn.execute(
        "UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', sciezka_xml = ? WHERE id = ?",
        (_xml_korekty_srodka(tmp_path, nazwa.lower(), "ZAK-R5"), korekta),
    )
    conn.commit()
    rv.zasilanie_zakup(conn, korekta, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    return korekta


def test_przyjecie_miedzy_korektami_nie_blokuje_zmiany_przeznaczenia(conn, tmp_path):
    """Środek 20 000 zł netto i VAT 4 600 zł z prawem pełnym. Korekta KOR -1 000 zł netto i -230 zł VAT zaksięgowana
    w marcu 2026, przed przyjęciem. Składnik przyjęty 10.03.2026 za 19 000 zł, czyli 20 000 - 1 000 z korektą do dnia
    przyjęcia (VAT nieodliczony 0). Druga korekta KOR -2 000 zł netto i -460 zł VAT z 20.06.2026, już po przyjęciu.
    Składnik zgadza się z wartością z korektami do dnia przyjęcia, więc zmiana przeznaczenia się zapisuje.
    Przed poprawką dopuszczalne są tylko 20 000 zł (bez korekt) i 17 000 zł (wszystkie korekty), więc 19 000 zł
    daje `korekty.wartosc_skladnika_nie_faktury`."""
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-R5", netto="20000.00", vat="4600.00", data="2026-03-05", przyjecie_ksef="2026-03-05"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    _korekta_srodka_r5(conn, tmp_path, nazwa="KOR-R5-PRZED", netto="-1000.00", vat="-230.00", data="2026-03-06")
    srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Maszyna",
        kst="491",
        data_przyjecia=date(2026, 3, 10),
        wartosc_poczatkowa=Decimal("19000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=faktura,
    )
    _korekta_srodka_r5(conn, tmp_path, nazwa="KOR-R5-PO", netto="-2000.00", vat="-460.00", data="2026-06-20")

    zmiana, _zdanie = _zmien(conn, faktura, data_zmiany=date(2026, 6, 15), prawo="brak", rok_oddania=2026, nieruchomosc=False)

    assert isinstance(zmiana, int)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def _zakup_srodka_bez_odliczenia(conn, *, nr_ksef: str, netto: str, vat: str, data: str, wartosc: str) -> int:
    """Środek z prawem `brak` (cały VAT nieodliczony), przyjęty w ewidencji w dniu zakupu za `wartosc` (netto plus VAT)."""
    oznacz_profil_vat(conn)
    zakup = _dodaj_fakture_zakupu(conn, nr_ksef=nr_ksef, netto=netto, vat=vat, data=data, przyjecie_ksef=data)
    rv.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="brak", srodek_trwaly=True)
    srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Serwer", "340", date.fromisoformat(data), Decimal(wartosc), faktura_zakupu_id=zakup,
        sposob_nabycia="D", dokument_przyjecia="FV/1",
    )
    korekty_vat.zapisz_dane_srodka(
        conn, faktura_zakupu_id=zakup, rok_oddania=None, miesiac_oddania=None,
        nieruchomosc=None if Decimal(wartosc) <= Decimal("15000") else False,
        kontekst=kontekst_testowy("dane środka"),
    )
    return zakup


def _korekta_srodka_w_rejestrze(
    conn, tmp_path, *, nr_ksef: str, oryginal: str, netto: str, vat: str, data: str, prawo: str = "brak",
    proporcja: Decimal | None = None, podstawa: str | None = None,
) -> int:
    """KOR środka z XML wskazującym `oryginal`, zaksięgowana w rejestrze ze znacznikiem środka."""
    korekta = _dodaj_fakture_zakupu(conn, nr_ksef=nr_ksef, netto=netto, vat=vat, data=data, przyjecie_ksef=data)
    conn.execute(
        "UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', sciezka_xml = ? WHERE id = ?",
        (_xml_korekty_srodka(tmp_path, nr_ksef.lower(), oryginal), korekta),
    )
    conn.commit()
    rv.zasilanie_zakup(
        conn, korekta, prawo_do_odliczenia=prawo, proporcja=proporcja, podstawa_czesciowego=podstawa,
        srodek_trwaly=True,
    )
    return korekta


def test_zmiana_powyzej_progu_liczy_kazda_rate_z_vat_roku_raty(conn, tmp_path):
    """Środek 20 000 zł netto i VAT 4 600 zł, prawo brak, przyjęty 04.06.2026 za 24 600 zł (netto plus VAT nieodliczony).
    Zmiana na pełne 10.03.2027. Korekta -5 000 zł netto i -1 150 zł VAT z 10.06.2029.
    Raty z art. 91 ust. 3: klucz RRRR-01 idzie z VAT z korektami do roku poprzedniego, nie wcześniej niż rok zmiany.
    2028-01 i 2029-01 mają VAT 4 600 zł: 4 600 / 5 = 920,00 zł. 2030-01 i 2031-01 mają VAT 3 450 zł (korekta 2029 wchodzi
    od raty 2030): 3 450 / 5 = 690,00 zł. Przed poprawką wszystkie cztery raty liczono z VAT roku zmiany, czyli 920 zł,
    więc 2030-01 i 2031-01 dają 920,00 zł."""
    zakup = _zakup_srodka_bez_odliczenia(
        conn, nr_ksef="ZAK-RATY", netto="20000.00", vat="4600.00", data="2026-06-04", wartosc="24600.00"
    )
    _zmien(conn, zakup, data_zmiany=date(2027, 3, 10), prawo="pelne", nieruchomosc=False)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-RATY", oryginal="ZAK-RATY", netto="-5000.00", vat="-1150.00", data="2029-06-10"
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, zakup) == {
        "2028-01": Decimal("920.00"),
        "2029-01": Decimal("920.00"),
        "2030-01": Decimal("690.00"),
        "2031-01": Decimal("690.00"),
    }


def test_srodek_po_korekcie_z_2029_ma_raty_z_vat_roku_raty(conn, tmp_path):
    """Środek 16 000 zł netto i VAT 3 680 zł, prawo brak, przyjęty 04.06.2026 za 19 680 zł. Zmiana na pełne 10.07.2027.
    Korekta -5 000 zł netto i -1 150 zł VAT z 10.03.2029. Wartość do progu w roku zmiany to 19 680 zł (korekta 2029 nie
    wchodzi), więc to nie jest korekta jednorazowa, tylko raty.
    Raty: 2028-01 i 2029-01 z VAT 3 680 zł = 736,00 zł. 2030-01 i 2031-01 z VAT 2 530 zł (3 680 - 1 150) = 506,00 zł.
    Przed poprawką wartość liczyła się ze wszystkimi korektami: 13 530 zł, czyli jednorazowo, a zmiana w 07.2027 leży
    po 12 miesiącach od 06.2026, więc wynik to 0 zł i cztery raty znikają."""
    zakup = _zakup_srodka_bez_odliczenia(
        conn, nr_ksef="ZAK-PROG-ROK", netto="16000.00", vat="3680.00", data="2026-06-04", wartosc="19680.00"
    )
    _zmien(conn, zakup, data_zmiany=date(2027, 7, 10), prawo="pelne", nieruchomosc=False)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-PROG-ROK", oryginal="ZAK-PROG-ROK", netto="-5000.00", vat="-1150.00", data="2029-03-10"
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, zakup) == {
        "2028-01": Decimal("736.00"),
        "2029-01": Decimal("736.00"),
        "2030-01": Decimal("506.00"),
        "2031-01": Decimal("506.00"),
    }


def _pojazd_16000(conn) -> int:
    """Pojazd: 16 000 zł netto, VAT 3 680 zł, udział 50 %, nabycie 10.03.2026. Wartość 16 000 + 1 840 = 17 840 zł."""
    oznacz_profil_vat(conn, obowiazuje_od=date(2025, 1, 1))
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-POJ-16", netto="16000.00", vat="3680.00", data="2026-03-10", przyjecie_ksef="2026-03-10"
    )
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00016", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )
    return faktura


@pytest.mark.parametrize(
    ("nr_ksef", "data_korekty", "netto", "vat"),
    [
        # Korekta z 2028 zbija wartość do 13 380 zł. Przed poprawką próg liczył ją ze wszystkimi korektami, zmieniał
        # okres na 12 miesięcy i dawał 0 zł. Po poprawce korekta z 2028 nie wchodzi do roku zmiany.
        ("KOR-POJ-A", "2028-02-10", "-4000.00", "-920.00"),
        # Korekta z 11.2027 leży w roku zmiany, ale po niej. Przed poprawką VAT brał cały rok: 3 588 zł, czyli 1 405,30 zł.
        ("KOR-POJ-B", "2027-11-10", "-400.00", "-92.00"),
    ],
)
def test_pojazd_zmiana_w_04_2027_nie_zalezy_od_pozniejszej_korekty(conn, tmp_path, nr_ksef, data_korekty, netto, vat):
    """Zmiana na pełne 10.04.2027. Miesiące od nabycia do zmiany: 13, czyli pozostało 60 − 13 = 47 z 60 miesięcy.
    Kwota: 3 680 × (1 − 0,5) × 47 / 60 = 1 441,33 zł w okresie 2027-04. Okres 60 miesięcy, bo wartość 17 840 zł
    jest powyżej 15 000 zł."""
    zakup = _pojazd_16000(conn)
    _zmien(
        conn, zakup, data_zmiany=date(2027, 4, 10), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2027, 4, 10),
    )
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef=nr_ksef, oryginal="ZAK-POJ-16", netto=netto, vat=vat, data=data_korekty
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, zakup) == {"2027-04": Decimal("1441.33")}


def test_jednorazowa_korekta_do_15000_zl_liczy_vat_do_okresu_zmiany(conn, tmp_path):
    """Środek 10 000 zł netto i VAT 2 300 zł, prawo brak, przyjęty 10.06.2026 za 12 300 zł (do 15 000 zł, art. 91 ust. 7c).
    Zmiana na pełne 10.09.2026, w terminie 12 miesięcy od oddania: 2 300 × (1 − 0) = 2 300,00 zł w okresie 2026-09.
    Korekta -500 zł netto i -115 zł VAT z 05.11.2026 jest w tym samym roku, ale po zmianie, więc nie wchodzi do VAT
    okresu 2026-09. Przed poprawką VAT brał cały rok: 2 300 − 115 = 2 185,00 zł."""
    zakup = _zakup_srodka_bez_odliczenia(
        conn, nr_ksef="ZAK-MIES", netto="10000.00", vat="2300.00", data="2026-06-10", wartosc="12300.00"
    )
    _zmien(conn, zakup, data_zmiany=date(2026, 9, 10), prawo="pelne", nieruchomosc=None)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-MIES", oryginal="ZAK-MIES", netto="-500.00", vat="-115.00", data="2026-11-05"
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, zakup) == {"2026-09": Decimal("2300.00")}


def test_zbycie_w_okresie_korekty_bierze_vat_po_korekcie_roku_zbycia(conn, tmp_path):
    """Zakup 20 000 zł netto i VAT 4 600 zł, proporcja 60 %, przyjęty 04.06.2026 za 21 840 zł. Korekta z 2027:
    -5 000 zł netto i -1 150 zł VAT, prawo 60 %. Zbycie 15.03.2028 w okresie korekty. Wyjaśnienie na 2028-03 to VAT
    do roku 2028: 4 600 − 1 150 = 3 450,00 zł. Przed poprawką 4 600,00 zł, czyli VAT oryginału bez korekty."""
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-ZBYCIE", netto="20000.00", vat="4600.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.6"), podstawa_czesciowego="art90",
        srodek_trwaly=True,
    )
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Serwer", "340", date(2026, 6, 4), Decimal("21840.00"), faktura_zakupu_id=faktura,
        sposob_nabycia="D", dokument_przyjecia="FV/1",
    )
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-ZBYCIE", oryginal="ZAK-ZBYCIE", netto="-5000.00", vat="-1150.00", data="2027-05-10",
        prawo="czesciowe", proporcja=Decimal("0.6"), podstawa="art90",
    )
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = ?, przyczyna_zbycia = 'S' WHERE id = ?", ("2028-03-15", srodek_id)
    )
    conn.commit()

    pozycje = korekty_vat.wyjasnienia_okresu(conn, "2028-03")
    assert [(p.rodzaj, p.faktura_id, p.kwota) for p in pozycje] == [
        ("zbycie_w_okresie_korekty", faktura, Decimal("3450.00")),
    ]


def test_wiersz_k44_z_zmiany_jednorazowej_niesie_id_faktury_zakupu(conn, tmp_path):
    """Ta sama konstrukcja co `test_jednorazowa_korekta_do_15000_zl_liczy_vat_do_okresu_zmiany`: VAT 2 300 zł, zmiana
    10.09.2026, korekta -115 zł VAT w 11.2026 nie wchodzi. Wiersz K_44 w okresie 2026-09 ma kwotę 2 300,00 zł i id zakupu
    (`faktura_zakupu_id`), bo wiersz wskazuje fakturę źródłową. Przed poprawką `_wiersz_zakupu` nie przekazywał id, więc
    pole było `None` mimo że wiersz pochodzi z zakupu."""
    zakup = _zakup_srodka_bez_odliczenia(
        conn, nr_ksef="ZAK-ID-K44", netto="10000.00", vat="2300.00", data="2026-06-10", wartosc="12300.00"
    )
    _zmien(conn, zakup, data_zmiany=date(2026, 9, 10), prawo="pelne", nieruchomosc=None)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-ID-K44", oryginal="ZAK-ID-K44", netto="-500.00", vat="-115.00", data="2026-11-05"
    )

    _, zakupy = korekty_vat.wiersze_okresu(conn, "2026-09")

    k44 = [w for w in zakupy if "k_44" in w.kwoty]
    assert [(w.faktura_zakupu_id, w.kwoty["k_44"]) for w in k44] == [(zakup, Decimal("2300.00"))]


def test_wiersz_k44_z_raty_niesie_id_faktury_zakupu(conn, tmp_path):
    """Środek 20 000 zł netto i VAT 4 600 zł, zmiana 10.03.2027 na pełne, korekta -5 000 zł netto i -1 150 zł VAT z 2029.
    Rata 2028-01 wynosi 920,00 zł z VAT do 2027 (4 600 / 5). Wiersz K_44 dla okresu 2028-01 niesie id zakupu.
    Przed poprawką `_wiersz_zakupu` zwracał `None` w `faktura_zakupu_id`."""
    zakup = _zakup_srodka_bez_odliczenia(
        conn, nr_ksef="ZAK-ID-RATA", netto="20000.00", vat="4600.00", data="2026-06-04", wartosc="24600.00"
    )
    _zmien(conn, zakup, data_zmiany=date(2027, 3, 10), prawo="pelne", nieruchomosc=False)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-ID-RATA", oryginal="ZAK-ID-RATA", netto="-5000.00", vat="-1150.00", data="2029-06-10"
    )

    _, zakupy = korekty_vat.wiersze_okresu(conn, "2028-01")

    k44 = [w for w in zakupy if "k_44" in w.kwoty]
    assert [(w.faktura_zakupu_id, w.kwoty["k_44"]) for w in k44] == [(zakup, Decimal("920.00"))]


def _srodek_art90_2026(conn, *, nr_ksef: str) -> int:
    """Zakup 20 000 zł netto i 4 600 zł VAT z 04.06.2026, proporcja 50 % (art. 90), przyjęty w ewidencji za 22 300 zł
    (20 000 + 4 600 × 0,5). Wartość powyżej 15 000 zł, więc nieruchomość `False` (okres 5 lat). Zwraca id zakupu."""
    oznacz_profil_vat(conn)
    for numer, pozycje, data in (
        ("FV/2026/1", (("23", "60000.00", "13800.00"),), "2026-06-10"),
        ("FV/2026/2", (("zw", "40000.00", "0.00"),), "2026-07-10"),
    ):
        rv.zasilanie_sprzedaz(conn, _dodaj_fakture_sprzedazy(conn, numer=numer, pozycje=pozycje, data=data))
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef=nr_ksef, netto="20000.00", vat="4600.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(
        conn, zakup, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90",
        srodek_trwaly=True,
    )
    srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Serwer", "340", date(2026, 6, 4), Decimal("22300.00"), faktura_zakupu_id=zakup,
        sposob_nabycia="D", dokument_przyjecia="FV/1",
    )
    korekty_vat.zapisz_dane_srodka(
        conn, faktura_zakupu_id=zakup, rok_oddania=None, miesiac_oddania=None, nieruchomosc=False,
        kontekst=kontekst_testowy("dane środka"),
    )
    return zakup


def test_zapis_progu_nie_liczy_korekty_z_pozniejszego_roku(conn, tmp_path):
    """Środek 16 000 zł netto i 3 680 zł VAT, prawo `brak`, oddany 06.2026: wartość 19 680 zł, czyli powyżej 15 000 zł,
    więc nieruchomość trzeba podać. Korekta z 03.2028 (-5 000 zł netto, -1 150 zł VAT) zbija wartość do 13 530 zł, ale
    dopiero w roku 2028. Zapis oddania za 2026 liczy próg z korektami do 2026: 19 680 zł > 15 000 zł, więc bez
    nieruchomości odmowa `korekty.brak_nieruchomosci`. Przed poprawką próg liczył wszystkie korekty (13 530 zł), zapis
    przechodził jako mały i zapisywał miesiąc."""
    oznacz_profil_vat(conn)
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-ZP1", netto="16000.00", vat="3680.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="brak", srodek_trwaly=True)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-ZP1", oryginal="ZAK-ZP1", netto="-5000.00", vat="-1150.00", data="2028-03-10"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zapisz_dane_srodka(
            conn, faktura_zakupu_id=zakup, rok_oddania=2026, miesiac_oddania=6, nieruchomosc=None,
            kontekst=kontekst_testowy("zapis oddania"),
        )
    assert blad.value.kod == "korekty.brak_nieruchomosci"


def test_zapis_progu_liczy_korekte_z_roku_oddania(conn, tmp_path):
    """Ta sama konstrukcja, ale korekta -5 000 zł netto i -1 150 zł VAT z 05.10.2026, czyli w roku oddania. Wchodzi do
    progu 2026: 19 680 − 6 150 = 13 530 zł ≤ 15 000 zł, więc nieruchomość nie jest potrzebna i miesiąc oddania zostaje
    zapisany. Test pilnuje, że poprawka nie wyklucza korekt z roku oddania."""
    oznacz_profil_vat(conn)
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-ZP1B", netto="16000.00", vat="3680.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="brak", srodek_trwaly=True)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-ZP1B", oryginal="ZAK-ZP1B", netto="-5000.00", vat="-1150.00", data="2026-10-05"
    )

    korekty_vat.zapisz_dane_srodka(
        conn, faktura_zakupu_id=zakup, rok_oddania=2026, miesiac_oddania=6, nieruchomosc=None,
        kontekst=kontekst_testowy("zapis oddania"),
    )

    wiersz = conn.execute(
        "SELECT rok_oddania, miesiac_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?",
        (zakup,),
    ).fetchone()
    assert (wiersz[0], wiersz[1], wiersz[2]) == (2026, 6, None)


def test_zapis_danych_srodka_zwraca_zdanie_tylko_gdy_jpk_za_pierwszy_okres_zlozony(conn):
    """Środek 20 000 zł netto i 4 600 zł VAT z 04.06.2026, proporcja 50 % (art. 90), przyjęty w ewidencji za 22 300 zł.
    Pierwszy okres korekty K_44 po oddaniu w 2026 to 2027-01 (profil miesięczny). Dane środka zapisuje się pierwszy raz
    dopiero w teście, bez fixtury, która zapisuje je już sama.

    Przed złożeniem JPK za 2027-01 zapis zwraca pusty napis. Po złożeniu tego JPK zapis tych samych danych (bez zmiany,
    więc nic nie jest poprawiane) zwraca pusty napis także, bo wiersz się nie zmienia i zdanie o zmianie danych nie
    dotyczy. Zdanie o korekcie K_44 wraca przy pierwszym zapisie danych, gdy JPK za ten okres już został złożony.
    Przed poprawką każdy zapis zwraca zdanie tylko w jednym przypadku, więc drugi przypadek daje inną wartość."""
    oznacz_profil_vat(conn)
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-ZDANIE-SRODEK", netto="20000.00", vat="4600.00", data="2026-06-04",
        przyjecie_ksef="2026-06-04",
    )
    rv.zasilanie_zakup(
        conn, zakup, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90",
        srodek_trwaly=True,
    )
    srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Serwer", "340", date(2026, 6, 4), Decimal("22300.00"), faktura_zakupu_id=zakup,
        sposob_nabycia="D", dokument_przyjecia="FV/1",
    )
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2027-01', '2027-02-25', 'przyjete', 'recznie')"
    )
    conn.commit()

    zdanie = korekty_vat.zapisz_dane_srodka(
        conn, faktura_zakupu_id=zakup, rok_oddania=2026, miesiac_oddania=6, nieruchomosc=False,
        kontekst=kontekst_testowy(),
    )

    assert zdanie == "Za 2027-01 JPK jest już złożony, więc trzeba złożyć korektę tego okresu."
    ponownie = korekty_vat.zapisz_dane_srodka(
        conn, faktura_zakupu_id=zakup, rok_oddania=2026, miesiac_oddania=6, nieruchomosc=False,
        kontekst=kontekst_testowy(),
    )
    assert ponownie == ""


def test_zmiana_progu_nie_liczy_korekty_z_pozniejszego_roku(conn, tmp_path):
    """Środek 19 680 zł (jak wyżej), przyjęty w ewidencji 06.2026 z nieruchomością `False`. Korekta z 03.2029 zbija
    wartość do 13 530 zł. Zmiana na pełne 03.2027 liczy próg z korektami do 2027: 19 680 zł > 15 000 zł, więc bez
    nieruchomości odmowa `korekty.brak_nieruchomosci`. Przed poprawką próg liczył korektę z 2029, zmiana przechodziła
    jako mała i kończyła się odmową dopiero przy porównaniu z zapisanym rodzajem."""
    zakup = _zakup_srodka_bez_odliczenia(
        conn, nr_ksef="ZAK-ZP2", netto="16000.00", vat="3680.00", data="2026-06-04", wartosc="19680.00"
    )
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-ZP2", oryginal="ZAK-ZP2", netto="-5000.00", vat="-1150.00", data="2029-03-10"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, zakup, data_zmiany=date(2027, 3, 10), prawo="pelne", nieruchomosc=None)
    assert blad.value.kod == "korekty.brak_nieruchomosci"


def test_zmiana_progu_liczy_korekte_z_roku_zmiany(conn, tmp_path):
    """Środek jak wyżej, ale korekta -5 000 zł netto i -1 150 zł VAT z 05.10.2026 (w roku oddania) zbija wartość do
    13 530 zł. Oddanie 06.2026 zapisuje się jako mały środek (nieruchomość `None`), a zmiana 03.2027 liczy próg z
    korektami do 2027: 13 530 zł ≤ 15 000 zł. Zmiana przyjmuje się bez nieruchomości i zostaje jedna zmiana."""
    oznacz_profil_vat(conn)
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-ZP3", netto="16000.00", vat="3680.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="brak", srodek_trwaly=True)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-ZP3", oryginal="ZAK-ZP3", netto="-5000.00", vat="-1150.00", data="2026-10-05"
    )
    korekty_vat.zapisz_dane_srodka(
        conn, faktura_zakupu_id=zakup, rok_oddania=2026, miesiac_oddania=6, nieruchomosc=None,
        kontekst=kontekst_testowy("zapis oddania"),
    )

    _zmien(conn, zakup, data_zmiany=date(2027, 3, 10), prawo="pelne", rok_oddania=2026, miesiac_oddania=6, nieruchomosc=None)

    assert conn.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ?", (zakup,)
    ).fetchone()[0] == 1


def test_k44_prog_roku_poprzedniego_wyjasnienie_zmiany(conn, tmp_path):
    """Środek z art. 90 (proporcja 50 %), wartość 22 300 zł (20 000 + 4 600 × 0,5), zmiana na pełne 07.2027. Korekta z
    03.2028 (-8 000 zł netto, -1 840 zł VAT) zbija wartość do 2028 na 13 380 zł (12 000 + 2 760 × 0,5). Pierwszy okres
    2028 liczy próg z korektami do roku 2027 (rok − 1): 22 300 zł > 15 000 zł, więc okres korekty ma 5 lat i zmiana
    wchodzi do wyjaśnień za 2028-01 z VAT do 2027, czyli 4 600 zł. Przed poprawką próg liczył korektę z 2028 (13 380 zł),
    okres był jednoroczny i w 2028-01 nie było pozycji."""
    zakup = _srodek_art90_2026(conn, nr_ksef="ZAK-ROK1")
    _zmien(conn, zakup, data_zmiany=date(2027, 7, 10), prawo="pelne", nieruchomosc=False)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-ROK1", oryginal="ZAK-ROK1", netto="-8000.00", vat="-1840.00", data="2028-03-10",
        prawo="czesciowe", proporcja=Decimal("0.5"), podstawa="art90",
    )

    wyjasnienia = [
        p for p in korekty_vat.wyjasnienia_okresu(conn, "2028-01")
        if p.faktura_id == zakup and p.rodzaj == "zmiana_przeznaczenia"
    ]
    assert [p.kwota for p in wyjasnienia] == [Decimal("4600.00")]


def test_zbycie_w_oknie_liczy_prog_z_korektami_do_roku_zbycia(conn, tmp_path):
    """Środek jak w teście ROK1 (wartość 22 300 zł, okres 5 lat od 2026). Korekta z 03.2029 (-8 000 zł netto, -1 840 zł
    VAT) zbija wartość do 13 380 zł, ale dopiero w 2029. Zbycie 15.03.2028 ocenia okno z korektami do roku zbycia:
    22 300 zł > 15 000 zł, więc okres trwa do 2030 i zbycie w 2028 jest w oknie. Pozycja w wyjaśnieniach 2028-03 to VAT
    do 2028: 4 600,00 zł. Przed poprawką próg liczył korektę z 2029, środek był mały, okno kończyło się w 2026 i zbycie
    nie wchodziło do wyjaśnień."""
    zakup = _srodek_art90_2026(conn, nr_ksef="ZAK-ZBY")
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-ZBY", oryginal="ZAK-ZBY", netto="-8000.00", vat="-1840.00", data="2029-03-10",
        prawo="czesciowe", proporcja=Decimal("0.5"), podstawa="art90",
    )
    srodek_id = conn.execute("SELECT id FROM srodek_trwaly WHERE faktura_zakupu_id = ?", (zakup,)).fetchone()[0]
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = ?, przyczyna_zbycia = 'S' WHERE id = ?", ("2028-03-15", srodek_id)
    )
    conn.commit()

    pozycje = korekty_vat.wyjasnienia_okresu(conn, "2028-03")

    assert [(p.rodzaj, p.faktura_id, p.kwota) for p in pozycje] == [
        ("zbycie_w_okresie_korekty", zakup, Decimal("4600.00")),
    ]


def test_zmiana_mieszana_druga_zmiana_na_mala_wartosc_odmawia(conn, tmp_path):
    """Środek jak w teście ROK1 (22 300 zł). Zmiana 10.2026 na pełne liczy się ratalnie (wartość 22 300 zł). Korekta
    02.2027 (-8 000 zł netto, -1 840 zł VAT) zbija wartość do 2027 na 13 380 zł, więc zmiana 04.2027 na brak byłaby
    jednorazowa (art. 91 ust. 7c). Program trzyma rodzaj nieruchomości jeden na środek (zapisany przy oddaniu jako
    `False`), a mała wartość wymaga `None`, więc druga zmiana odmawia `korekty.dane_srodka_inne` i nie zapisuje się.
    To granica modelu danych, nie wynik rachunku: rozstrzyga, czy rodzaj nieruchomości ma być przy każdej zmianie.
    Test pilnuje obecnego zachowania do tej decyzji."""
    zakup = _srodek_art90_2026(conn, nr_ksef="ZAK-MIX")
    _zmien(conn, zakup, data_zmiany=date(2026, 10, 10), prawo="pelne", nieruchomosc=False)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-MIX", oryginal="ZAK-MIX", netto="-8000.00", vat="-1840.00", data="2027-02-10",
        prawo="czesciowe", proporcja=Decimal("0.5"), podstawa="art90",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zmien(conn, zakup, data_zmiany=date(2027, 4, 10), prawo="brak", nieruchomosc=None)
    assert blad.value.kod == "korekty.dane_srodka_inne"
    assert conn.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ?", (zakup,)
    ).fetchone()[0] == 1


def test_jpk_kwartalny_korekta_w_ostatnim_miesiacu_kwartalu_wchodzi_do_okresu(conn, tmp_path):
    """Podatnik kwartalny. Środek 10 000 zł netto i 2 300 zł VAT, prawo `brak`, przyjęty 10.06.2026: wartość 12 300 zł,
    mały, nieruchomość `None`. Zmiana na pełne 10.08.2026 należy do kwartału III, więc klucz to wrzesień (`2026-09`).
    Korekta -115 zł VAT z 05.09.2026 jest w tym samym okresie i wchodzi: 2 300 − 115 = 2 185,00 zł. Korekta -92 zł VAT
    z 05.10.2026 należy do okresu 2026-10 i nie wchodzi. Wynik: {`2026-09`: 2 185,00}."""
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-KW", netto="10000.00", vat="2300.00", data="2026-06-10", przyjecie_ksef="2026-06-10"
    )
    rv.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="brak", srodek_trwaly=True)
    srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Serwer", "340", date(2026, 6, 10), Decimal("12300.00"), faktura_zakupu_id=zakup,
        sposob_nabycia="D", dokument_przyjecia="FV/KW",
    )
    korekty_vat.zapisz_dane_srodka(
        conn, faktura_zakupu_id=zakup, rok_oddania=None, miesiac_oddania=None, nieruchomosc=None,
        kontekst=kontekst_testowy("dane środka"),
    )
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-KW-A", oryginal="ZAK-KW", netto="-500.00", vat="-115.00", data="2026-09-05"
    )
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-KW-B", oryginal="ZAK-KW", netto="-400.00", vat="-92.00", data="2026-10-05"
    )

    _zmien(conn, zakup, data_zmiany=date(2026, 8, 10), prawo="pelne", nieruchomosc=None)

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, zakup) == {"2026-09": Decimal("2185.00")}


def test_zakup_droga_z_decyzji_nie_zmienia_sie_po_korekcie_tego_samego_roku_w_dol(conn, tmp_path):
    """Środek 16 000 zł netto i VAT 3 680 zł, prawo `brak`, przyjęty 04.06.2026: wartość 19 680 zł, duży środek.
    Zmiana na pełne 10.07.2027 zapisuje drogę dużą (`nieruchomosc=False`). Korekta z 10.10.2027 (-5 000 zł netto,
    -1 150 zł VAT) jest w roku zmiany, więc VAT do roku poprzedniego każdej raty to 3 680 - 1 150 = 2 530 zł.
    Każda rata to 2 530 / 5 = 506,00 zł: klucze 2028-01, 2029-01, 2030-01 i 2031-01 (ostatnia dostaje resztę, też 506).
    Wartość w roku zmiany to 13 530 zł, poniżej progu, ale droga jest zapisana przy zmianie i odczyt jej nie przelicza.
    Przed poprawką próg liczył się drugi raz z tą korektą i wynik był pusty."""
    zakup = _zakup_srodka_bez_odliczenia(
        conn, nr_ksef="ZAK-DOL", netto="16000.00", vat="3680.00", data="2026-06-04", wartosc="19680.00"
    )
    _zmien(conn, zakup, data_zmiany=date(2027, 7, 10), prawo="pelne", nieruchomosc=False)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-DOL", oryginal="ZAK-DOL", netto="-5000.00", vat="-1150.00", data="2027-10-10"
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, zakup) == {
        "2028-01": Decimal("506.00"),
        "2029-01": Decimal("506.00"),
        "2030-01": Decimal("506.00"),
        "2031-01": Decimal("506.00"),
    }


def test_zakup_droga_z_decyzji_nie_zmienia_sie_po_korekcie_tego_samego_roku_w_gore(conn, tmp_path):
    """Środek 11 000 zł netto i VAT 2 530 zł, prawo `brak`, przyjęty 06.2026: wartość 13 530 zł, mały środek. Zmiana na
    pełne 10.03.2027 zapisuje drogę małą (`nieruchomosc=None`), jednorazowa korekta w okresie 2027-03. Korekta
    z 10.10.2027 (+2 000 zł netto, +460 zł VAT) podnosi wartość w roku zmiany do 15 990 zł, czyli powyżej progu.
    Droga zapisana zostaje mała, więc wynik to jedna pozycja 2 530,00 zł w 2027-03 (2 530 × 1, korekta z października
    jest po okresie zmiany). Przed poprawką odczyt liczył próg z korektą z roku zmiany, przechodził na drogę dużą
    i odmawiał `korekty.brak_nieruchomosci`."""
    oznacz_profil_vat(conn)
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-GORA", netto="11000.00", vat="2530.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="brak", srodek_trwaly=True)
    srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Serwer", "340", date(2026, 6, 4), Decimal("13530.00"), faktura_zakupu_id=zakup,
        sposob_nabycia="D", dokument_przyjecia="FV/1",
    )
    korekty_vat.zapisz_dane_srodka(
        conn, faktura_zakupu_id=zakup, rok_oddania=None, miesiac_oddania=None, nieruchomosc=None,
        kontekst=kontekst_testowy("dane środka"),
    )
    _zmien(conn, zakup, data_zmiany=date(2027, 3, 10), prawo="pelne", nieruchomosc=None)
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-GORA", oryginal="ZAK-GORA", netto="2000.00", vat="460.00", data="2027-10-10"
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, zakup) == {"2027-03": Decimal("2530.00")}


def test_pojazd_prog_z_korekta_po_okresie_zmiany_nie_zmienia_wyniku(conn, tmp_path):
    """Pojazd z art. 90b: 16 000 zł netto, VAT 3 680 zł, udział 50 %, nabycie 10.03.2026, wartość 17 840 zł. Zmiana na
    pełne 04.2027 daje 1 840 × 47 / 60 = 1 441,33 zł w okresie 2027-04. Korekta z 11.2027 (-4 000 zł netto, -920 zł VAT)
    jest po okresie zmiany, więc nie wchodzi ani do progu, ani do VAT okresu: wynik pozostaje 1 441,33 zł. Przed
    poprawką próg liczył korektę z 11.2027 (wartość 13 380 zł), okres skracał się do 12 miesięcy i wynik był 0 zł."""
    zakup = _pojazd_16000(conn)
    _zmien(
        conn, zakup, data_zmiany=date(2027, 4, 10), prawo="pelne", podstawa_pelnego="ewidencja",
        data_zlozenia_vat26=date(2027, 4, 10),
    )
    _korekta_srodka_w_rejestrze(
        conn, tmp_path, nr_ksef="KOR-POJ-C", oryginal="ZAK-POJ-16", netto="-4000.00", vat="-920.00", data="2027-11-10"
    )

    assert korekty_vat.korekty_zmiany_przeznaczenia(conn, zakup) == {"2027-04": Decimal("1441.33")}


def test_popraw_oddanie_w_ewidencji_nie_odmawia_brakiem_roku(conn):
    """Faktura 10 000 zł netto i 2 300 zł VAT z prawem pełnym (VAT odliczony), środek przyjęty w ewidencji 10.03.2026
    za 10 000 zł. Wartość początkowa dla PIT to netto, bo nieodliczony VAT wynosi zero, więc składnik 10 000 zł zgadza
    się z fakturą (przy 12 300 zł kontrola `korekty.wartosc_skladnika_nie_faktury` odmawia). Zmiana 10.06.2026 na brak
    z oddaniem zgodnym z ewidencją. Przy ewidencji zmiana zapisuje rok i miesiąc oddania jako NULL,
    bo biorą się z ewidencji. Poprawa oddania z rokiem 2026 i miesiącem 3 nie może odpowiadać `korekty.brak_roku_oddania`:
    rok z ewidencji wystarcza do progu. Przed poprawką `_czy_maly_srodek` brał zapisany rok (NULL) i odmawiał."""
    oznacz_profil_vat(conn, obowiazuje_od=date(2026, 1, 1))
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-POPRAWA", netto="10000.00", vat="2300.00", data="2026-03-10", przyjecie_ksef="2026-03-10"
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Serwer", "340", date(2026, 3, 10), Decimal("10000.00"), faktura_zakupu_id=faktura,
        sposob_nabycia="D", dokument_przyjecia="FV/POPRAWA",
    )
    _zmien(conn, faktura, data_zmiany=date(2026, 6, 10), prawo="brak", nieruchomosc=None)

    korekty_vat.popraw_oddanie_korekty(
        conn, faktura_zakupu_id=faktura, rok_oddania=2026, miesiac_oddania=3, kontekst=kontekst_testowy()
    )

    assert tuple(conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()) == (None, None)


def test_wpis_pojazdu_zwraca_zdanie_gdy_wpis_czlowieka_przegral_z_kursem_oryginalu(conn, tmp_path):
    """Pojazd przy korekcie w walucie, której wpis człowieka (PIT 4,2000, VAT 4,2500) przegrał z kursem oryginału.
    Kolejność wymusza usługa: wpis przyjmuje się tylko, gdy oryginału nie ma w programie
    (`_wymagaj_oryginalu_spoza_programu`), więc wpis zapisuje się najpierw, a oryginał `ZAK-POJAZD-EUR` trafia do programu
    dopiero potem. Oryginał ma kurs PIT 4,3000 i dzień tabeli VAT równy dniu PIT, więc kurs VAT to 4,3000.
    `wejscie_pojazdu` przy zapisie rejestru zwraca zdanie o rozbieżności i zapisuje je w dzienniku.
    Ręcznie: oryginał 100 EUR x 4,3000 = 430,00 zł netto; korekta -100 EUR. Asercje dotyczą zdania i dziennika, nie kwot
    pojazdu."""
    oznacz_profil_vat(conn)
    korekta = _dodaj_fakture_zakupu(
        conn, nr_ksef="KOR-POJAZD-EUR", netto="-100.00", vat="-23.00", data="2026-12-28", przyjecie_ksef="2026-12-28"
    )
    conn.execute(
        "UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', sciezka_xml = ?, waluta = 'EUR' WHERE id = ?",
        (_xml_korekty_srodka(tmp_path, "kor-pojazd-eur", "ZAK-POJAZD-EUR"), korekta),
    )
    conn.commit()
    uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn, korekta, kontekst=kontekst_testowy(), kurs_pit=Decimal("4.2000"), tabela_pit="173/A/NBP/2026",
        kurs_vat=Decimal("4.2500"), tabela_vat="173/A/NBP/2026", data_kursu=date(2026, 12, 23),
    )
    zakup = _dodaj_fakture_zakupu(
        conn, nr_ksef="ZAK-POJAZD-EUR", netto="100.00", vat="23.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '23.00', brutto = '123.00', netto_pln = '430.00', "
        "kurs_nbp = '4.3000', kurs_vat = '4.3000', tabela_nbp = '173/A/NBP/2026', tabela_vat = '173/A/NBP/2026', "
        "data_wykonania = '2026-06-04', data_obowiazku = '2026-06-04' WHERE id = ?",
        (zakup,),
    )
    conn.commit()
    rv.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="pelne")

    zdanie = _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=korekta,
        numer_pojazdu="WA00002", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False, przewoz_10_osob=False, srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )

    assert zdanie is not None
    assert "Wpisany ręcznie kurs faktury pierwotnej (PIT 4.2000, VAT 4.2500)" in zdanie
    assert "różni się od kursu z programu (PIT 4.3000, VAT 4.3000)" in zdanie
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_rozny_od_wpisu'"
    ).fetchone()[0] == 1
