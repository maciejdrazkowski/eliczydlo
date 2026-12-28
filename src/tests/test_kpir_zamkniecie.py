"""Testy kpir.zamkniecie: blokada edycji zamkniętego miesiąca i jedyny
wyjątek — uzupełnienie kolumny 3 (nr KSeF), bez zmiany innych kolumn,
logowane w dzienniku zdarzeń."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError
from eliczydlo.core import db, dziennik
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()

def _dodaj_wpis_zakupu(conn: sqlite3.Connection, miesiac: str, nr_ksef: str) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'F/1', '1112223344', 'Dostawca', '1122003017', ?, ?, ?, ?, 100.0, 23.0, 123.0, 'PLN', 'x.xml', 'ok')
        """,
        (nr_ksef, f"{miesiac}-15", f"{miesiac}-15", f"{miesiac}-15", f"{miesiac}-15"),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    wpis_id = kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac=miesiac).wpis_id
    assert wpis_id is not None  # sprzedawca "Dostawca" != faktura testowa, nie filtrowana
    return wpis_id

def test_zamkniecie_ustawia_flage_i_zapisuje_sume_kontrolna(conn: sqlite3.Connection):
    """Suma kontrolna liczy przychód z kol. 11 i koszty z kol. 12, 13 i 16, tak jak `zamknij_miesiac`.
    Kolumny ustawione tu wprost, bo test sprawdza sumę, a nie księgowanie. Ręcznie: przychód 1000,00 zł;
    koszty 200,00 + 30,00 + 70,00 = 300,00 zł. Pominięcie kol. 13 dałoby koszty 270,00, a kol. 16 — 230,00."""
    wpis_id = _dodaj_wpis_zakupu(conn, "2026-07", "ZAM-1")
    conn.execute(
        "UPDATE kpir_wpis SET kol11_razem_przychod = ?, kol12_zakup_towarow = ?, "
        "kol13_koszty_uboczne_zakupu = ?, kol16_razem_wydatki = ? WHERE id = ?",
        ("1000.00", "200.00", "30.00", "70.00", wpis_id),
    )
    conn.commit()
    zamkniecie.zamknij_miesiac(conn, "2026-07")

    assert zamkniecie.czy_zamkniety(conn, "2026-07") is True
    conn.row_factory = sqlite3.Row
    zamkniete = conn.execute(
        "SELECT miesiac_zamkniety FROM kpir_wpis WHERE miesiac = '2026-07'"
    ).fetchall()
    assert all(w["miesiac_zamkniety"] == 1 for w in zamkniete)

    suma = conn.execute(
        "SELECT suma_kontrolna_kpir FROM zamkniecie_miesiaca WHERE okres = '2026-07'"
    ).fetchone()[0]
    assert suma == "przychod=1000.00;koszty=300.00"

def test_podwojne_zamkniecie_blokowane(conn: sqlite3.Connection):
    zamkniecie.zamknij_miesiac(conn, "2026-07")
    with pytest.raises(zamkniecie.KpirError):
        zamkniecie.zamknij_miesiac(conn, "2026-07")

def test_nowy_wpis_w_zamknietym_miesiacu_zablokowany(conn: sqlite3.Connection):
    zamkniecie.zamknij_miesiac(conn, "2026-07")
    with pytest.raises(kpir_model.KpirError):
        _dodaj_wpis_zakupu(conn, "2026-07", "PO-ZAMKNIECIU")

def test_uzupelnienie_kol3_dziala_mimo_zamknietego_miesiaca(conn: sqlite3.Connection):
    wpis_id = _dodaj_wpis_zakupu(conn, "2026-07", "PRZED-ZAMKNIECIEM")
    # Symulacja: faktura dostarczona po zamknięciu bez nr KSeF wypełnionego
    # w momencie księgowania (tu wypełniony od razu przez zaksieguj_fakture_zakupu,
    # więc dla testu czyścimy kol.3 ręcznie, żeby zasymulować "dostawę przed fakturą").
    conn.execute("UPDATE kpir_wpis SET kol3_nr_ksef = NULL WHERE id = ?", (wpis_id,))
    conn.commit()

    zamkniecie.zamknij_miesiac(conn, "2026-07")

    conn.row_factory = sqlite3.Row
    przed = dict(conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone())

    zamkniecie.uzupelnij_nr_ksef(conn, wpis_id, "DOSLANY-PO-ZAMKNIECIU")

    po = dict(conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone())
    assert po["kol3_nr_ksef"] == "DOSLANY-PO-ZAMKNIECIU"

    # Żadna inna kolumna się nie zmieniła.
    roznice = {
        k: (przed[k], po[k])
        for k in przed
        if k != "kol3_nr_ksef" and przed[k] != po[k]
    }
    assert roznice == {}

    wpisy_dziennika = dziennik.wpisy(conn, encja="kpir_wpis")
    ostatni = [w for w in wpisy_dziennika if w["operacja"] == "uzupelnienie_kol3_nr_ksef"][-1]
    assert "DOSLANY-PO-ZAMKNIECIU" in ostatni["dane_po"]

def test_uzupelnienie_kol3_odrzuca_nadpisanie_juz_wypelnionej(conn: sqlite3.Connection):
    wpis_id = _dodaj_wpis_zakupu(conn, "2026-07", "MA-JUZ-NUMER")
    with pytest.raises(zamkniecie.KpirError):
        zamkniecie.uzupelnij_nr_ksef(conn, wpis_id, "INNY-NUMER")

def test_zamkniecie_zapisuje_czym_policzono(conn: sqlite3.Connection):
    """. Suma kontrolna mówi, CO było w księdze. Wersja reguł mówi,
    JAKIMI kwotami przepisowymi liczono ten miesiąc — bez niej poprawka
    stawki wprowadzona rok później zmienia wynik dla tego samego okresu i
    nie zostawia śladu."""
    from datetime import date

    from eliczydlo.podatki import rejestr_regul

    _dodaj_wpis_zakupu(conn, "2026-07", "ZAM-WERSJA")
    zamkniecie.zamknij_miesiac(conn, "2026-07")

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT wersja_regul FROM zamkniecie_miesiaca WHERE okres = '2026-07'"
    ).fetchone()
    assert wiersz["wersja_regul"] == rejestr_regul.wersja_regul(date(2026, 7, 1))


def _dodaj_fakture_zakupu(conn: sqlite3.Connection, data: str, netto: float, nr_ksef: str) -> int:
    """Faktura KSeF w PLN bez VAT nieodliczonego: koszt do dochodu równa się netto."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'F/2026/12', '1112223344', 'Dostawca', '1122003017', ?, ?, ?, ?, ?, 230.0, 1230.0, 'PLN', 'x.xml', 'ok')
        """,
        (nr_ksef, data, data, data, data, netto),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def test_otwarcie_miesiaca_pozwala_zaksiegowac_spozniona_fakture(conn: sqlite3.Connection):
    """Ręcznie: faktura zakupu 1000,00 zł netto z 2026-12-20 wchodzi w grudniu, więc koszt do dochodu grudnia
    to 1000,00 zł + 0,00 zł VAT nieodliczonego = 1000,00 zł. Przed otwarciem zamknięty grudzień odmawia
    (kod kpir.miesiac_zamkniety), po otwarciu wpis powstaje i koszt jest 1000,00 zł."""
    faktura_id = _dodaj_fakture_zakupu(conn, "2026-12-20", 1000.0, "SPOZNIONA-1")
    zamkniecie.zamknij_miesiac(conn, "2026-12")

    with pytest.raises(KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac="2026-12")
    assert blad.value.kod == "kpir.miesiac_zamkniety"

    zamkniecie.otworz_miesiac(conn, "2026-12", "spozniona faktura")
    wynik = kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac="2026-12")

    assert wynik is not None and wynik.wpis_id is not None
    assert kpir_model.suma_kosztow_do_dochodu(conn, "2026-12") == Decimal("1000.00")
    assert zamkniecie.czy_zamkniety(conn, "2026-12") is False


def test_otwarcie_miesiaca_po_zamknieciu_roku_odmawia(conn: sqlite3.Connection):
    """Rok 2026 zapieczętowany: pieczęć roku zamyka też grudzień, więc jego otwarcie odmawia (kod kpir.rok_zamkniety),
    a pieczęć miesiąca zostaje."""
    zamkniecie.zamknij_miesiac(conn, "2026-12")
    conn.execute(
        "INSERT INTO zamkniecie_roku (rok, suma_kontrolna, dochod_roczny, remanent_poczatkowy, remanent_koncowy) "
        "VALUES (2026, 'test', '0', '0', '0')"
    )
    conn.commit()

    with pytest.raises(KpirError) as blad:
        zamkniecie.otworz_miesiac(conn, "2026-12", "spozniona faktura")
    assert blad.value.kod == "kpir.rok_zamkniety"
    assert zamkniecie.czy_zamkniety(conn, "2026-12") is True


def test_otwarcie_miesiaca_niezamknietego_odmawia(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        zamkniecie.otworz_miesiac(conn, "2026-11", "spozniona faktura")
    assert blad.value.kod == "kpir.miesiac_nie_zamkniety"


def test_otwarcie_miesiaca_bez_powodu_odmawia_przed_zapisem(conn: sqlite3.Connection):
    zamkniecie.zamknij_miesiac(conn, "2026-12")

    for powod in ("", "   "):
        with pytest.raises(KpirError) as blad:
            zamkniecie.otworz_miesiac(conn, "2026-12", powod)
        assert blad.value.kod == "kpir.powod_pusty"
    assert zamkniecie.czy_zamkniety(conn, "2026-12") is True


def test_otwarcie_miesiaca_zdejmuje_pieczec_i_zapisuje_slad(conn: sqlite3.Connection):
    """Pusty lipiec: suma sumy kontrolnej to `przychod=0;koszty=0`, bo nie ma żadnego wpisu KPiR. Po otwarciu nie ma
    pieczęci, a dziennik trzyma sumę sprzed otwarcia i powód."""
    zamkniecie.zamknij_miesiac(conn, "2026-07")
    zamkniecie.otworz_miesiac(conn, "2026-07", "spozniona faktura")

    assert zamkniecie.czy_zamkniety(conn, "2026-07") is False

    ostatni = dziennik.wpisy(conn, encja="zamkniecie_miesiaca")[-1]
    assert ostatni["operacja"] == "otwarcie_miesiaca"
    assert "przychod=" in ostatni["dane_przed"]
    assert "spozniona faktura" in ostatni["dane_po"]
