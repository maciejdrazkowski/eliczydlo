"""Różnice kursowe z art. 24c ustawy o PIT przy przypisaniu pozycji wyciągu do faktury
w walucie obcej (`bank.dopasowanie.zatwierdz_dopasowanie`).

Oczekiwane kwoty policzone RĘCZNIE z przepisu, nie funkcją programu:
- zakup: koszt po kursie NBP z dnia faktury 180,00 EUR x 4,3100 = 775,80 zł; zapłata
  783,00 zł z rachunku w złotych, 180 x 783 / 180 = 783,00 zł; zapłacono więcej niż
  koszt NBP, więc ujemna różnica i koszt 783,00 - 775,80 = 7,20 zł (art. 24c ust. 3 pkt 2),
- sprzedaż: przychód po kursie NBP 1 000,00 EUR x 4,3100 = 4 310,00 zł; wpływ na rachunek
  w euro po kursie 4,2500 to 1 000,00 x 4,2500 = 4 250,00 zł; wpłynęło mniej, więc koszt
  4 250,00 - 4 310,00 = -60,00 zł, czyli koszt 60,00 zł (art. 24c ust. 3 pkt 1).
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import model as bank_model
from eliczydlo.bank import rozrachunki
from eliczydlo.bledy import BankError, KpirError, KsefError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import roznice_kursowe
from eliczydlo.kpir import srodki_trwale
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kursy import nbp
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import eksport as eksport_modul
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.worker import rodzaje
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy
from tests.test_likwidacja_jdg import _cfg as _cfg_jdg


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _rachunek(polaczenie, "PL0", "PLN")
    _rachunek(polaczenie, "PL1", "EUR")
    yield polaczenie
    polaczenie.close()


def _rachunek(conn: sqlite3.Connection, iban: str, waluta: str | None) -> None:
    conn.execute(
        """
        INSERT INTO rachunek_bankowy
            (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban,
             nazwa_banku, waluta, zrodlo, aktywny, domyslny)
        VALUES ('wlasny', NULL, 'Testowa firma', ?, NULL, ?, 'recznie', 1, 0)
        """,
        (iban, waluta),
    )
    conn.commit()


def _faktura_zakupu_zagraniczna(
    conn: sqlite3.Connection,
    *,
    numer: str = "DA-0001",
    waluta: str = "EUR",
    netto: str = "180.00",
    brutto: str | None = None,
    netto_pln: str | None = "775.80",
    kurs: str = "4.3100",
    data: str = "2026-09-08",
) -> int:
    """Faktura spoza KSeF tak, jak ją zapisuje `rejestr_vat.import_uslug.zapisz_fakture`
    (migracja 0050): kurs NBP i kwota netto w złotych na fakturze."""
    nr_ksef = f"POZA-KSEF/IE1234567FA/{numer}"
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            zrodlo, kraj_dostawcy, dostawca_nr_vat, kurs_nbp, tabela_nbp,
            data_zaplaty, netto_pln, vat_obcy_pln, vat_obcy_do_kosztow,
            podatek_import_pln
        ) VALUES (?, ?, NULL, 'Dostawca Alfa Ireland, Limited', '1122003017',
                  ?, ?, ?, ?, ?, '0.00', ?, ?, '', 'poza_ksef', 'IE', 'IE1234567FA',
                  ?, '173/A/NBP/2026', ?, ?, '0.00', NULL, '0.00')
        """,
        (
            nr_ksef,
            numer,
            data,
            data,
            data,
            data,
            netto,
            netto if brutto is None else brutto,
            waluta,
            None if netto_pln is None else kurs,
            data,
            netto_pln,
        ),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _faktura_sprzedazy_zagraniczna(
    conn: sqlite3.Connection, *, numer: str = "FV/2026/1", koryguje: int | None = None
) -> int:
    """Faktura sprzedaży w euro: 1 000,00 EUR, przychód w złotych po kursie NBP 4,3100. Korekta (FK) wskazuje
    `koryguje` już przy wstawieniu: schemat nie przyjmuje serii FK bez faktury korygowanej."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        numer=numer,
        data="2026-09-08",
        pozycje=(("23", "1000.00", "0.00"),),
        waluta="EUR",
        koryguje=koryguje,
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET netto_pln_kpir = '4310.00', kurs_pit_nbp = '4.3100' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def _pozycja(conn, *, kwota: str, data: str, rachunek: str = "PL0", opis: str = "przelew") -> int:
    pozycja = bank_model.PozycjaWyciagu(
        rachunek_wlasny=rachunek,
        data_waluty=data,
        kwota=Decimal(kwota),
        opis=opis,
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    return bank_model.importuj(conn, [pozycja]).zaimportowane[0]


def _kpir(conn: sqlite3.Connection) -> list[tuple[str, Decimal, Decimal, str]]:
    """Wpisy różnic kursowych (dowód wewnętrzny); remanent początkowy to inny wiersz KPiR."""
    wiersze = conn.execute(
        "SELECT miesiac, kol10_pozostale_przychody, kol15_pozostale_wydatki, zrodlo_typ "
        "FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny' ORDER BY id"
    ).fetchall()
    return [(m, Decimal(k10), Decimal(k15), typ) for m, k10, k15, typ in wiersze]


def _roznice(conn: sqlite3.Connection) -> list[tuple]:
    wiersze = conn.execute(
        "SELECT pozycja_id, data_platnosci, wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci "
        "FROM roznica_kursowa ORDER BY id"
    ).fetchall()
    return [tuple(w) for w in wiersze]


def _przypisanie(conn: sqlite3.Connection, pozycja_id: int) -> tuple:
    return tuple(
        conn.execute(
            "SELECT faktura_zakupu_id, faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?",
            (pozycja_id,),
        ).fetchone()
    )


def test_zakup_zaplata_w_zlotych_daje_koszt_7_20_w_miesiacu_zaplaty(conn):
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "783.00", None)]
    # Koszt 7,20 zł w kol. 15 w październiku, nie we wrześniu z datą faktury.
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]


def test_zaplata_w_zamknietym_miesiacu_odmawia_bez_zapisu_i_po_otwarciu_przechodzi(conn):
    """Faktura 180 EUR (koszt po NBP 775,80 zł) i złotowa zapłata 783,00 zł z 2026-10-12. Ręcznie: 775,80 - 783,00
    = -7,20 zł, czyli koszt 7,20 zł w kol. 15 października. Zamknięty październik odmawia (kod kpir.miesiac_zamkniety),
    a odmowa nie zostawia żadnego przypisania ani wpisu. Po otwarciu to samo przypisanie przechodzi."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-10")
    stan = (_przypisanie(conn, pozycja_id), _roznice(conn), _kpir(conn))

    with pytest.raises(KpirError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))
    assert blad.value.kod == "kpir.miesiac_zamkniety"
    assert (_przypisanie(conn, pozycja_id), _roznice(conn), _kpir(conn)) == stan

    kpir_zamkniecie.otworz_miesiac(conn, "2026-10", "zaplata z pozniejszego wyciagu")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "783.00", None)]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]


def test_zakup_w_usd_zaplacony_w_zlotych_nie_jest_odmawiany(conn):
    """Dziewięć z dziesięciu zakupów w walucie to USD, zapłacone z konta w złotych. Koszt
    5,18 USD x 3,9251 = 20,33 zł (NBP); zapłata 21,00 zł, różnica 21,00 - 20,33 = 0,67 zł kosztu."""
    faktura_id = _faktura_zakupu_zagraniczna(
        conn, numer="DB-0001", waluta="USD", netto="5.18", netto_pln="20.33", kurs="3.9251", data="2026-10-31"
    )
    pozycja_id = _pozycja(conn, kwota="-21.00", data="2026-11-02")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("5.18"))

    assert _roznice(conn) == [(pozycja_id, "2026-11-02", "20.33", "21.00", None)]
    assert _kpir(conn) == [("2026-11", Decimal("0"), Decimal("0.67"), "dowod_wewnetrzny")]


def test_zakup_zaplata_nizsza_niz_koszt_nbp_daje_przychod_5_80(conn):
    """Zapłacono 770,00 zł, a koszt po kursie NBP to 775,80 zł: dodatnia różnica,
    czyli przychód 5,80 zł w kol. 10 (art. 24c ust. 2 pkt 2)."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-770.00", data="2026-10-12")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert _kpir(conn) == [("2026-10", Decimal("5.80"), Decimal("0"), "dowod_wewnetrzny")]


def test_zakup_zaplata_rowna_kosztowi_nbp_nie_daje_wpisu_kpir(conn):
    """Zapłata równa kosztowi po kursie NBP: różnicy nie ma, więc KPiR nic nie dostaje. Wiersz
    `roznica_kursowa` zostaje, bo jego kwota w walucie zajmuje całą fakturę i kolejna zapłata musi to widzieć."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-775.80", data="2026-10-12")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "775.80", None)]
    assert _kpir(conn) == []


def test_sprzedaz_wplyw_na_rachunek_eur_daje_koszt_60_w_miesiacu_wplywu(conn):
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="1000.00", data="2026-10-15", rachunek="PL1", opis="FV/2026/1")

    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kurs_platnosci=Decimal("4.2500")
    )

    assert _przypisanie(conn, pozycja_id) == (None, faktura_id)
    assert _roznice(conn) == [(pozycja_id, "2026-10-15", "4310.00", "4250.00", "4.2500")]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("60.00"), "dowod_wewnetrzny")]


def test_sprzedaz_wplyw_wyzszy_niz_przychod_nbp_daje_przychod(conn, kurs_nbp):
    kurs_nbp["kurs"] = Decimal("4.3500")
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="1000.00", data="2026-10-15", rachunek="PL1", opis="FV/2026/1")

    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kurs_platnosci=Decimal("4.3500")
    )

    # 1 000,00 x 4,3500 = 4 350,00 zł, różnica 4 350,00 - 4 310,00 = 40,00 zł przychodu.
    assert _kpir(conn) == [("2026-10", Decimal("40.00"), Decimal("0"), "dowod_wewnetrzny")]


def test_zaplata_zakupu_przed_faktura_ksieguje_roznice_z_data_faktury(conn):
    """Zapłata 05.09 za fakturę z 08.09 (180 EUR, netto_pln 775,80 zł), 783,00 zł z konta w złotych. Koszt powstaje
    z dniem wystawienia faktury (art. 24c ust. 7, art. 22 ust. 6b), więc wpis KPiR jest z 08.09 i ma 7,20 zł w kol. 15.
    Zapłata zostaje zapisana w dniu, w którym przyszła, a ostrzeżenie podaje obie daty."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, data="2026-09-08")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-09-05")

    ostrzezenia = dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-09-05", "775.80", "783.00", None)]
    assert _kpir(conn) == [("2026-09", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]
    assert len(ostrzezenia) == 1
    assert "2026-09-05" in ostrzezenia[0]
    assert "2026-09-08" in ostrzezenia[0]
    assert "DA-0001" in ostrzezenia[0]
    assert "7,20" in ostrzezenia[0]


def test_zakup_przed_faktura_w_nastepnym_roku_bierze_rok_wpisu_kpir(conn):
    """Zapłata 30.12.2026 za fakturę z 05.01.2027: wpis KPiR idzie w 2027 (z datą faktury), więc eksport roku
    zmienia się na 2027, a nie na rok zapłaty. Storno i poprawka wskazują ten sam rok."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    faktura_id = _faktura_zakupu_zagraniczna(conn, data="2027-01-05")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-12-30")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert _kpir(conn) == [("2027-01", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]
    assert uslugi_bank._lata_roznicy_kursowej(conn, pozycja_id) == [2027]


_KOMUNIKAT_ZALICZKI = "Program jeszcze nie rozlicza zapłaty zaliczki. Przypisanie nie zostało zapisane."


@pytest.mark.parametrize("rodzaj", ["ZAL", "KOR_ZAL"])
def test_zaliczka_zakupu_z_ksef_odmawia_przed_i_po_wystawieniu(conn, rodzaj):
    """Faktura zaliczkowa z KSeF (ZAL i KOR_ZAL) nie dokumentuje kosztu, więc jej zapłata nie ma dnia różnicy. Odmowa
    obowiązuje przed datą faktury i po niej, bo program nie rozlicza zapłaty zaliczki. Nic nie zapisuje się ani w KPiR,
    ani w przypisaniu."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, data="2026-09-08")
    conn.execute("UPDATE faktura_zakupu SET zrodlo = 'ksef', rodzaj_faktury = ? WHERE id = ?", (rodzaj, faktura_id))
    conn.commit()
    przed = _pozycja(conn, kwota="-783.00", data="2026-09-05")
    po = _pozycja(conn, kwota="-783.00", data="2026-09-10")

    for pozycja_id in (przed, po):
        with pytest.raises(BankError) as blad:
            dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))
        assert blad.value.kod == "bank.roznica_zaliczka"
        assert _KOMUNIKAT_ZALICZKI in str(blad.value)
        assert _przypisanie(conn, pozycja_id) == (None, None)

    assert _kpir(conn) == []
    assert _roznice(conn) == []


def test_zaliczka_sprzedazy_w_walucie_odmawia_przed_i_po_wystawieniu(conn):
    """Faktura zaliczkowa sprzedaży (seria ZAL) w euro: wpływ przed wystawieniem i po nim odmawia tak jak zaliczka zakupu.
    Zaliczka nie jest przychodem w dniu wpływu, a program jej nie rozlicza, więc żadna data różnicy nie wchodzi w grę."""
    faktura_id = _faktura_sprzedazy_zagraniczna(conn, numer="ZAL/2026/1")
    conn.execute("UPDATE faktura_sprzedazy SET seria = 'ZAL' WHERE id = ?", (faktura_id,))
    conn.commit()
    przed = _pozycja(conn, kwota="1000.00", data="2026-09-05", rachunek="PL1", opis="ZAL/2026/1")
    po = _pozycja(conn, kwota="1000.00", data="2026-09-10", rachunek="PL1", opis="ZAL/2026/1")

    for pozycja_id in (przed, po):
        with pytest.raises(BankError) as blad:
            dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")
        assert blad.value.kod == "bank.roznica_zaliczka"
        assert _KOMUNIKAT_ZALICZKI in str(blad.value)
        assert _przypisanie(conn, pozycja_id) == (None, None)

    assert _kpir(conn) == []
    assert _roznice(conn) == []


def test_przedplata_sprzedazy_okresowej_odmawia_przed_koncem_okresu(conn):
    """Usługa okresowa: dzień przychodu to koniec okresu, czyli data sprzedaży na fakturze (art. 14 ust. 1e PIT).
    Faktura z 08.09 za okres do 30.09: wpływ 20.09 odmawia, bo przychód jeszcze nie powstał. Wpływ 02.10 przechodzi:
    1 000 x 4,2500 = 4 250,00 zł wobec przychodu NBP 4 310,00 zł, koszt 60,00 zł w miesiącu wpływu."""
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    conn.execute(
        "UPDATE faktura_sprzedazy SET data_sprzedazy = '2026-09-30', usluga_okresowa = 1 WHERE id = ?", (faktura_id,)
    )
    conn.commit()
    wczesniej = _pozycja(conn, kwota="1000.00", data="2026-09-20", rachunek="PL1", opis="FV/2026/1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, wczesniej, faktura_id=faktura_id, typ="sprzedaz")

    assert blad.value.kod == "bank.roznica_przed_faktura"
    assert _przypisanie(conn, wczesniej) == (None, None)

    pozniej = _pozycja(conn, kwota="1000.00", data="2026-10-02", rachunek="PL1", opis="FV/2026/1")
    dop.zatwierdz_dopasowanie(conn, pozniej, faktura_id=faktura_id, typ="sprzedaz")

    assert _roznice(conn) == [(pozniej, "2026-10-02", "4310.00", "4250.00", "4.2500")]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("60.00"), "dowod_wewnetrzny")]


def test_faktura_w_zlotych_bez_zmian_nawet_gdy_zaplata_przed_wystawieniem(conn):
    """Różnica kursowa dotyczy tylko faktur w walucie obcej: faktura w złotych przypisuje
    się jak dawniej, bez kursu i bez wpisu w KPiR."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-09-08")
    pozycja_id = _pozycja(conn, kwota="1230.00", data="2026-09-05", opis="FV/2026/2")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")

    assert _przypisanie(conn, pozycja_id) == (None, faktura_id)
    assert _kpir(conn) == []
    assert _roznice(conn) == []


def test_zakup_w_walucie_bez_kursu_bierze_kurs_nbp(conn):
    """Bez podanego kursu program bierze kurs NBP z tabeli (art. 24c ust. 4): 4,2500 z fixture `kurs_nbp`.
    Ta sama kwota co z jawnym kursem: 180,00 x 4,2500 = 765,00 zł, koszt NBP 775,80 zł, przychód 10,80 zł."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "765.00", "4.2500")]


def test_zakup_w_walucie_z_kursem_na_rachunku_eur_daje_roznice(conn):
    """Zapłata 180,00 EUR z rachunku w euro po kursie 4,2500: 180 x 4,2500 = 765,00 zł,
    koszt NBP 775,80 zł, więc przychód 10,80 zł (art. 24c ust. 2 pkt 2)."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")

    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.2500")
    )

    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "765.00", "4.2500")]
    assert _kpir(conn) == [("2026-10", Decimal("10.80"), Decimal("0"), "dowod_wewnetrzny")]


def test_zaplaty_czesciowe_z_rachunku_w_walucie_faktury_licza_kazda_czesc(conn, kurs_nbp):
    """Zakup 180,00 EUR (netto = brutto), netto_pln 775,80 zł, kurs NBP 4,4000. Z konta w euro 100,00 EUR, potem 80,00 EUR.
    Pierwsza: część NBP 775,80 x 100 / 180 = 431,00 zł, zapłata 100 x 4,4000 = 440,00 zł, różnica 9,00 zł.
    Druga: część NBP 775,80 - 431,00 = 344,80 zł, zapłata 80 x 4,4000 = 352,00 zł, różnica 7,20 zł. Razem koszt 16,20 zł."""
    kurs_nbp["kurs"] = Decimal("4.4000")
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="180.00")
    pierwsza = _pozycja(conn, kwota="-100.00", data="2026-10-12", rachunek="PL1")
    druga = _pozycja(conn, kwota="-80.00", data="2026-10-13", rachunek="PL1")

    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4000"))
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4000"))

    assert _roznice(conn) == [
        (pierwsza, "2026-10-12", "431.00", "440.00", "4.4000"),
        (druga, "2026-10-13", "344.80", "352.00", "4.4000"),
    ]
    assert _kpir(conn) == [
        ("2026-10", Decimal("0"), Decimal("9.00"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny"),
    ]


def test_kurs_przy_zlotych_na_rachunku_pln_odmowa(conn):
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.3500")
        )

    assert blad.value.kod == "bank.roznica_kurs_zbedny"
    assert _przypisanie(conn, pozycja_id) == (None, None)


def test_kurs_przy_fakturze_w_zlotych_odmowa(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/3", data="2026-09-08")
    pozycja_id = _pozycja(conn, kwota="1230.00", data="2026-10-12", opis="FV/2026/3")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kurs_platnosci=Decimal("4.2500")
        )

    assert blad.value.kod == "bank.roznica_kurs_zbedny"


def test_druga_zaplata_po_pelnym_pokryciu_faktury_odmowa(conn):
    """Pierwsza zapłata z konta w złotych pokrywa całe 180,00 EUR. Druga nie ma już czego pokryć,
    więc jest odmową, a wiersz KPiR i pierwszy wiersz zostają bez zmian."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pierwsza = _pozycja(conn, kwota="-783.00", data="2026-10-12")
    druga = _pozycja(conn, kwota="-783.00", data="2026-10-13")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert blad.value.kod == "bank.roznica_kwota_waluty_poza_zakresem"
    assert _przypisanie(conn, druga) == (None, None)
    assert _roznice(conn) == [(pierwsza, "2026-10-12", "775.80", "783.00", None)]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]


def test_rachunek_bez_waluty_odmowa_zamiast_zgadywania_zlotych(conn):
    _rachunek(conn, "PL9", None)
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", rachunek="PL9")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert blad.value.kod == "bank.brak_waluty_rachunku"
    assert _przypisanie(conn, pozycja_id) == (None, None)


def test_faktura_w_walucie_bez_kursu_w_bazie_odmowa(conn):
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto_pln=None)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert blad.value.kod == "bank.roznica_brak_kursu_faktury"
    assert _przypisanie(conn, pozycja_id) == (None, None)


def test_znak_kwoty_nie_pasuje_do_typu_faktury_odmowa(conn):
    # Wpływ 783,00 przy fakturze zakupu: kierunek sprawdza `_sprawdz_fakture_dopasowania`,
    # zanim ruszy różnica kursowa, więc kod to `bank.kierunek_platnosci`, a nie `bank.roznica_znak_kwoty`.
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="783.00", data="2026-10-12")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert blad.value.kod == "bank.kierunek_platnosci"
    assert _przypisanie(conn, pozycja_id) == (None, None)


def test_zaplata_czesciowa_z_rachunku_pln_liczy_roznice_tylko_z_zaplaconej_czesci(conn):
    """Faktura 180,00 EUR (netto 180,00, NBP 775,80 zł). Przelew 391,50 zł z konta w złotych
    pokrywa 90,00 EUR. Koszt NBP tej części: 775,80 x 90 / 180 = 387,90 zł. Zapłacono 391,50 zł,
    więc koszt 391,50 - 387,90 = 3,60 zł. Niezapłacona reszta (90 EUR) nie daje różnicy."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-391.50", data="2026-10-12")

    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("90.00")
    )

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "387.90", "391.50", None)]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("3.60"), "dowod_wewnetrzny")]


def test_zaplata_z_rachunku_pln_bez_kwoty_waluty_odmowa(conn):
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-391.50", data="2026-10-12")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert blad.value.kod == "bank.roznica_brak_kwoty_waluty"
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _kpir(conn) == []
    assert _roznice(conn) == []


def test_kwota_waluty_wieksza_niz_faktura_odmowa(conn):
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.01")
        )

    assert blad.value.kod == "bank.roznica_kwota_waluty_poza_zakresem"
    assert _przypisanie(conn, pozycja_id) == (None, None)


def test_kwota_waluty_przy_rachunku_w_walucie_faktury_odmowa(conn):
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn,
            pozycja_id,
            faktura_id=faktura_id,
            typ="zakup",
            kurs_platnosci=Decimal("4.2500"),
            kwota_waluty=Decimal("180.00"),
        )

    assert blad.value.kod == "bank.roznica_kwota_waluty_zbedna"
    assert _przypisanie(conn, pozycja_id) == (None, None)


def test_druga_zaplata_z_rachunku_pln_liczy_roznice_z_drugiej_czesci(conn):
    """Faktura 180,00 EUR (netto 180,00, netto_pln 775,80). Dwa przelewy z konta w złotych po 90,00 EUR:
    pierwszy 391,50 zł, drugi 392,00 zł. Koszt NBP każdej części: 775,80 x 90 / 180 = 387,90 zł.
    Różnice: 391,50 - 387,90 = 3,60 zł i 392,00 - 387,90 = 4,10 zł kosztu. Części netto dają
    387,90 + 387,90 = 775,80 zł, czyli netto_pln co do grosza."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pierwsza = _pozycja(conn, kwota="-391.50", data="2026-10-12")
    druga = _pozycja(conn, kwota="-392.00", data="2026-10-13")

    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("90.00"))
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("90.00"))

    assert _przypisanie(conn, druga) == (faktura_id, None)
    assert _roznice(conn) == [
        (pierwsza, "2026-10-12", "387.90", "391.50", None),
        (druga, "2026-10-13", "387.90", "392.00", None),
    ]
    assert _kpir(conn) == [
        ("2026-10", Decimal("0"), Decimal("3.60"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("0"), Decimal("4.10"), "dowod_wewnetrzny"),
    ]


def test_zaplaty_czesciowe_z_vat_dziela_netto_pln_wedlug_brutto(conn):
    """Faktura 1 000,00 EUR netto, 1 230,00 EUR brutto, netto_pln 4 310,00 zł (kurs NBP 4,3100).
    Połowa brutto to 615,00 EUR, a netto tej części 1 000 x 615 / 1 230 = 500,00 EUR, czyli koszt NBP
    500 x 4,31 = 2 155,00 zł (netto_pln x 615 / 1 230). Przelew 2 700,00 zł za 615,00 EUR daje wartość
    netto części 1 000 x 2 700 / 1 230 = 2 195,12 zł, różnica 40,12 zł kosztu. Drugi przelew 2 800,00 zł
    za kolejne 615,00 EUR: koszt NBP 4 310,00 - 2 155,00 = 2 155,00 zł, wartość 1 000 x 2 800 / 1 230 =
    2 276,42 zł, różnica 121,42 zł kosztu."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", brutto="1230.00", netto_pln="4310.00")
    pierwsza = _pozycja(conn, kwota="-2700.00", data="2026-10-12")
    druga = _pozycja(conn, kwota="-2800.00", data="2026-10-13")

    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("615.00"))
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("615.00"))

    assert _roznice(conn) == [
        (pierwsza, "2026-10-12", "2155.00", "2195.12", None),
        (druga, "2026-10-13", "2155.00", "2276.42", None),
    ]
    assert _kpir(conn) == [
        ("2026-10", Decimal("0"), Decimal("40.12"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("0"), Decimal("121.42"), "dowod_wewnetrzny"),
    ]


def test_zaplata_ponad_pozostala_czesc_faktury_odmowa(conn):
    """Po 90,00 EUR z 180,00 EUR zostaje 90,00 EUR. Zapłata na 100,00 EUR jest odmową, a przypisanie
    i wiersz pierwszej zapłaty zostają bez zmian."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pierwsza = _pozycja(conn, kwota="-391.50", data="2026-10-12")
    druga = _pozycja(conn, kwota="-435.00", data="2026-10-13")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("90.00"))

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("100.00"))

    assert blad.value.kod == "bank.roznica_kwota_waluty_poza_zakresem"
    assert _przypisanie(conn, druga) == (None, None)
    assert [w[0] for w in _roznice(conn)] == [pierwsza]


def test_kwota_waluty_z_wiecej_niz_dwoma_miejscami_odmowa(conn):
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-391.50", data="2026-10-12")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("90.005"))

    assert blad.value.kod == "bank.roznica_kwota_waluty_poza_zakresem"
    assert _przypisanie(conn, pozycja_id) == (None, None)


def test_zaplata_w_walucie_faktury_po_czesci_w_zlotych_przekracza_reszte_odmowa(conn):
    """Pierwsza część z konta w złotych już pokryła 90,00 EUR, więc zostało 90,00 EUR. Przelew z konta w euro
    na całe 180,00 EUR przekroczyłby fakturę: odmowa z zakresem, bez przypisania i bez zmiany pierwszego wiersza."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pierwsza = _pozycja(conn, kwota="-391.50", data="2026-10-12")
    druga = _pozycja(conn, kwota="-180.00", data="2026-10-13", rachunek="PL1")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("90.00"))

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, druga, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.2500")
        )

    assert blad.value.kod == "bank.roznica_kwota_waluty_poza_zakresem"
    assert _przypisanie(conn, druga) == (None, None)
    assert [w[0] for w in _roznice(conn)] == [pierwsza]


def test_sprzedaz_czesciowa_z_rachunku_pln_daje_koszt_27_50(conn):
    """Faktura sprzedaży 1 000,00 EUR, przychód NBP 1 000 x 4,3100 = 4 310,00 zł. Wpływ 1 050,00 zł
    na konto w złotych za 250,00 EUR pokrywa 250 / 1 000 części: przychód NBP tej części
    4 310 x 250 / 1 000 = 1 077,50 zł, wartość wpływu 1 000 x 1 050 / 1 000 = 1 050,00 zł, wpłynęło mniej,
    więc koszt 27,50 zł (art. 24c ust. 3 pkt 1)."""
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="1050.00", data="2026-10-15", rachunek="PL0", opis="FV/2026/1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kwota_waluty=Decimal("250.00"))

    assert _przypisanie(conn, pozycja_id) == (None, faktura_id)
    assert _roznice(conn) == [(pozycja_id, "2026-10-15", "1077.50", "1050.00", None)]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("27.50"), "dowod_wewnetrzny")]


def test_kwota_waluty_przy_fakturze_w_zlotych_odmowa(conn):
    """Faktura w złotych nie ma walutowej części. Podana kwota była wcześniej po cichu ignorowana,
    a przypisanie przechodziło, więc użytkownik sądził, że zapisano zapłatę częściową."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/4", data="2026-09-08")
    pozycja_id = _pozycja(conn, kwota="1230.00", data="2026-10-12", opis="FV/2026/4")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kwota_waluty=Decimal("90.00")
        )

    assert blad.value.kod == "bank.roznica_kwota_waluty_zbedna"
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []


def _przypisz_jak_automat(conn: sqlite3.Connection, pozycja_id: int, faktura_id: int) -> None:
    """Stan pary sprzed zmiany automatu: samo FK, bez wiersza różnicy. Dziś `dopasuj_wszystkie` z
    `roznica_w_kpir=True` nie zapisuje takiej pary dla faktury w walucie obcej, tylko oddaje ją do przejrzenia.
    Taki stan zostaje w danych zapisanych wcześniej, więc test ustawia go wprost, a odmowa ręcznego przelewu
    ma go chronić."""
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = ?, pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_id, pozycja_id),
    )
    conn.commit()


def test_automat_bez_wiersza_roznicy_blokuje_zaplate_w_zlotych_za_ta_sama_fakture(conn):
    """Para z rachunku w euro za całe 180,00 EUR, zapisana bez wiersza różnicy przez automat sprzed zmiany, więc
    program nie zna tej kwoty. Ręczny przelew 391,50 zł za 90,00 EUR na tę samą fakturę liczyłby koszt 3,60 zł
    od faktury już zapłaconej. Musi być odmowa, a przypisanie i KPiR zostają bez zmian."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    automat = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1", opis="Zaplata DA-0001")
    _przypisz_jak_automat(conn, automat, faktura_id)
    reczna = _pozycja(conn, kwota="-391.50", data="2026-10-13")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, reczna, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("90.00")
        )

    assert blad.value.kod == "bank.roznica_inna_pozycja_bez_wiersza"
    assert _przypisanie(conn, reczna) == (None, None)
    assert _przypisanie(conn, automat) == (faktura_id, None)
    assert _roznice(conn) == []
    assert _kpir(conn) == []


def test_automat_bez_wiersza_roznicy_blokuje_zaplate_z_rachunku_w_walucie_faktury(conn):
    """Ta sama sytuacja z rachunku w euro: drugi przelew 180,00 EUR z kursem jest odmową, bo
    pierwsza para nie ma wiersza, z którego program wie, co pokryła."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    automat = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1", opis="Zaplata DA-0001")
    _przypisz_jak_automat(conn, automat, faktura_id)
    reczna = _pozycja(conn, kwota="-180.00", data="2026-10-13", rachunek="PL1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, reczna, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.2500")
        )

    assert blad.value.kod == "bank.roznica_inna_pozycja_bez_wiersza"
    assert _przypisanie(conn, reczna) == (None, None)
    assert _roznice(conn) == []


def test_czesci_netto_narastajaco_zaokraglaja_sie_do_netto_pln_co_do_grosza(conn):
    """Faktura 180,00 EUR, netto_pln 775,81 zł. Dwa przelewy z konta w złotych po 90,00 EUR.
    Koszt NBP pierwszej części: 775,81 x 90 / 180 = 387,905, zaokrąglone w górę do 387,91 zł.
    Druga część liczy się jako 775,81 - 387,91 = 387,90 zł, a nie jako osobne zaokrąglenie
    387,91 zł, bo wtedy części dałyby 775,82 zł. Różnice: 391,50 - 387,91 = 3,59 zł i
    392,00 - 387,90 = 4,10 zł kosztu."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto_pln="775.81")
    pierwsza = _pozycja(conn, kwota="-391.50", data="2026-10-12")
    druga = _pozycja(conn, kwota="-392.00", data="2026-10-13")

    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("90.00"))
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("90.00"))

    assert _roznice(conn) == [
        (pierwsza, "2026-10-12", "387.91", "391.50", None),
        (druga, "2026-10-13", "387.90", "392.00", None),
    ]
    assert _kpir(conn) == [
        ("2026-10", Decimal("0"), Decimal("3.59"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("0"), Decimal("4.10"), "dowod_wewnetrzny"),
    ]


# --- automat a faktura w walucie obcej (R017#1) ---
#
# Dane: faktura sprzedaży 1 000,00 EUR, netto_pln_kpir 4 310,00 zł (kurs NBP 4,3100 z dnia wystawienia).
# Wpływ 1 000,00 EUR na rachunek w euro, z numerem faktury w tytule. Kurs NBP z dnia przed wpływem 4,2500.
# Ręcznie: wartość wpływu 1 000,00 × 4,2500 = 4 250,00 zł; część netto po kursie NBP 4 310,00 zł;
# różnica 4 250,00 − 4 310,00 = −60,00 zł, czyli koszt 60,00 zł w miesiącu wpływu (art. 24c ust. 3 pkt 1).


def _wplyw_eur_z_numerem_faktury(conn: sqlite3.Connection) -> tuple[int, int]:
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="1000.00", data="2026-10-12", rachunek="PL1", opis="FV/2026/1")
    return faktura_id, pozycja_id


def test_automat_nie_zapisuje_pary_z_faktura_w_walucie_bez_roznicy_kursowej(conn):
    """Regresja: `dopasuj_wszystkie` zapisywał taką parę jako 'pewne' bez wiersza różnicy, więc 60,00 zł
    kosztu nie trafiało do KPiR, a ręczne rozstrzygnięcie potem odmawiało. Teraz para idzie do przejrzenia
    z prośbą o kurs i nic nie zapisuje."""
    faktura_id, pozycja_id = _wplyw_eur_z_numerem_faktury(conn)

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == ()
    assert [w.pozycja_id for w in raport.do_przejrzenia] == [pozycja_id]
    kandydat = raport.do_przejrzenia[0].kandydat
    assert (kandydat.faktura_id, kandydat.pewnosc) == (faktura_id, "niepewne")
    assert "kurs" in kandydat.powod
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []
    assert _kpir(conn) == []


def test_reczne_rozstrzygniecie_po_odmowie_automatu_liczy_koszt_60_w_kpir(conn):
    faktura_id, pozycja_id = _wplyw_eur_z_numerem_faktury(conn)
    dop.dopasuj_wszystkie(conn)

    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kurs_platnosci=Decimal("4.2500")
    )

    assert _przypisanie(conn, pozycja_id) == (None, faktura_id)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "4310.00", "4250.00", "4.2500")]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("60.00"), "dowod_wewnetrzny")]


def test_spolka_automat_zapisuje_pare_z_faktura_w_walucie_bez_kursu(conn):
    """Księgi handlowe: różnicę kursową liczy domknięcie rozrachunków, więc automat zapisuje parę jak dawniej."""
    faktura_id, pozycja_id = _wplyw_eur_z_numerem_faktury(conn)

    raport = dop.dopasuj_wszystkie(conn, roznica_w_kpir=False)

    assert raport.dopasowane_automatycznie == (pozycja_id,)
    assert _przypisanie(conn, pozycja_id) == (None, faktura_id)
    assert _kpir(conn) == []


# --- cofnięcie przypisania (R017#1 droga naprawy, C001#4) ---


def _para_zapisana_przez_dawny_automat(conn: sqlite3.Connection, pozycja_id: int, faktura_id: int) -> None:
    """Dane sprzed poprawki: dawny automat zapisywał samo FK i 'pewne' bez wiersza różnicy. Nowy automat
    tak nie zapisuje, więc ta funkcja istnieje tylko po to, żeby odtworzyć dane historyczne do naprawy."""
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ?, pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_id, pozycja_id),
    )
    conn.commit()


def test_cofniecie_pary_z_dawnego_automatu_i_rozstrzygniecie_z_kursem(conn):
    faktura_id, pozycja_id = _wplyw_eur_z_numerem_faktury(conn)
    _para_zapisana_przez_dawny_automat(conn, pozycja_id, faktura_id)

    dop.cofnij_przypisanie(conn, pozycja_id)

    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert conn.execute("SELECT pewnosc_dopasowania FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == "niepewne"
    assert _roznice(conn) == []
    assert _kpir(conn) == []

    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kurs_platnosci=Decimal("4.2500")
    )

    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("60.00"), "dowod_wewnetrzny")]


def test_cofniecie_zaplaty_z_roznica_stornuje_wpis_kpir(conn):
    """Przypisanie z kursem 4,2500 wpisało koszt 60,00 zł w październiku. Cofnięcie dokłada w miesiącu
    tego wpisu (art. 22 ust. 7c ustawy o PIT) wpis o kwocie −60,00 zł w kol. 15 i kasuje wiersz różnicy. Suma kosztu z obu wpisów: 60,00 − 60,00 = 0,00."""
    faktura_id, pozycja_id = _wplyw_eur_z_numerem_faktury(conn)
    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kurs_platnosci=Decimal("4.2500")
    )

    dop.cofnij_przypisanie(conn, pozycja_id)

    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []
    assert _kpir(conn) == [
        ("2026-10", Decimal("0"), Decimal("60.00"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("0"), Decimal("-60.00"), "dowod_wewnetrzny"),
    ]
    operacje = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'wyciag_pozycja' AND encja_id = ? ORDER BY id",
        (pozycja_id,),
    ).fetchall()
    assert operacje[-1][0] == "dopasowanie_platnosci_cofniete"


def test_cofniecie_nieprzypisanej_pozycji_odmawia(conn):
    _faktura_id, pozycja_id = _wplyw_eur_z_numerem_faktury(conn)

    with pytest.raises(BankError) as blad:
        dop.cofnij_przypisanie(conn, pozycja_id)

    assert blad.value.kod == "bank.brak_przypisania"


def test_zakup_reprezentacja_nie_daje_roznicy_w_kpir(conn):
    """Faktura 180,00 EUR, netto_pln 775,80 zł, reprezentacja: koszt w KPiR wynosi zero, więc wpisu różnicy nie ma.
    Bez tego wyjątku zapłata 783,00 zł dałaby koszt 783,00 - 775,80 = 7,20 zł w kol. 15. Wiersz zapłaty niesie
    netto po kursie NBP jak każda inna, bo z niego kolejna rata liczy resztę."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    conn.execute("UPDATE faktura_zakupu SET reprezentacja = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "783.00", None)]
    assert _kpir(conn) == []


def test_zakup_pominiety_nie_daje_roznicy_w_kpir(conn):
    """Ta sama faktura 180,00 EUR, ale pominięta w księgach (migracja 0039): jej koszt nie wchodzi do KPiR."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) VALUES (?, 'poza księgą')",
        (faktura_id,),
    )
    conn.commit()
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "783.00", None)]
    assert _kpir(conn) == []


def _srodek_przyjety(
    conn: sqlite3.Connection, faktura_id: int, data_przyjecia: str, *, wartosc: str = "775.80", oznaczona: bool = True
) -> int:
    """Środek z faktury zakupu o stawce 20 %. Faktura dostaje znacznik środka trwałego bez rejestru VAT, tak jak przy
    przyjęciu z dokumentu; `oznaczona=False` zostawia go puste, żeby sprawdzić odmowę korekty."""
    cur = conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, "
        "stawka_amortyzacji_roczna, faktura_zakupu_id) VALUES ('Maszyna', '320', ?, ?, '0.20', ?)",
        (data_przyjecia, wartosc, faktura_id),
    )
    if oznaczona:
        conn.execute("UPDATE faktura_zakupu SET srodek_trwaly_bez_rejestru = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _korekty(conn: sqlite3.Connection) -> list[tuple]:
    """Kwota doliczona do środka i id środka z każdego wiersza różnicy (NULL, gdy środka nie korygowano)."""
    return [tuple(w) for w in conn.execute("SELECT korekta_srodka, korekta_srodka_id FROM roznica_kursowa ORDER BY id")]


def _wartosc_srodka(conn: sqlite3.Connection, srodek_id: int) -> str:
    return conn.execute("SELECT wartosc_poczatkowa FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0]


def test_zakup_srodek_zaplata_w_dniu_przyjecia_odmawia(conn):
    """Faktura 180,00 EUR za środek przyjęty do używania 12.10, zapłata 783,00 zł też 12.10: różnica z tego dnia koryguje
    cenę nabycia (art. 22g ust. 5), więc program odmawia z poleceniem i nic nie zapisuje."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    _srodek_przyjety(conn, faktura_id, "2026-10-12")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert blad.value.kod == "bank.roznica_srodek_trwaly"
    assert "--potwierdz-srodek" in str(blad.value)
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []
    assert _kpir(conn) == []


def test_zakup_srodek_zaplata_po_przyjeciu_daje_roznice_w_kpir(conn):
    """Środek przyjęty do używania 1.10, zapłata 783,00 zł za 180,00 EUR 12.10: różnica po przyjęciu nie koryguje ceny nabycia,
    więc idzie do KPiR jak przy każdym zakupie: 783,00 - 775,80 = 7,20 zł kosztu w kol. 15 (art. 24c ust. 3 pkt 2)."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    _srodek_przyjety(conn, faktura_id, "2026-10-01")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "783.00", None)]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]


def test_sprzedaz_zaplata_zlotowa_czesciowa_zostawia_reszte_w_walucie_faktury(conn):
    """FV 1 000,00 EUR, przelew 1 050,00 zł z konta w złotych pokrywa 250,00 EUR. Rozrachunki pokazują
    750,00 EUR do zapłaty, a nie zdejmują całej faktury z listy."""
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="1050.00", data="2026-09-20", opis="FV/2026/1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kwota_waluty=Decimal("250.00"))

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert [(f.numer, f.waluta, f.do_zaplaty, f.uwaga_pokrycia) for f in raport.nieoplacone_faktury] == [
        ("FV/2026/1", "EUR", Decimal("750.00"), None)
    ]


def test_zaplata_zlotowa_bez_wiersza_roznicy_zostaje_na_liscie_z_uwaga(conn):
    """Pozycja z konta w złotych przypisana do faktury w euro bez wiersza różnicy (stan sprzed zmiany automatu): nie wiadomo,
    ile pokryła, więc faktura zostaje z pełnym brutto i uwagą, a nie znika."""
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="1050.00", data="2026-09-20", opis="FV/2026/1")
    conn.execute("UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ? WHERE id = ?", (faktura_id, pozycja_id))
    conn.commit()

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert [(f.numer, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [("FV/2026/1", Decimal("1000.00"))]
    assert raport.nieoplacone_faktury[0].uwaga_pokrycia is not None


_POBIERZ_NBP = nbp.pobierz  # prawdziwa funkcja, zanim fixture `kurs_nbp` ją podmieni


def _ostatni_dzien_roboczy_przed(dzien: date) -> date:
    """Dzień roboczy przed `dzien`, bez weekendów (w testach nie ma świąt): z tej tabeli bierze się kurs."""
    wstecz = dzien - timedelta(days=1)
    while wstecz.weekday() >= 5:
        wstecz -= timedelta(days=1)
    return wstecz


@pytest.fixture(autouse=True)
def kurs_nbp(monkeypatch):
    """Kurs NBP z ostatniego dnia roboczego przed zapłatą dla każdego testu: 4,2500, bez sieci. Atrapa dostaje dzień
    zapłaty, zapisuje go w `stan["dni"]` i zwraca tabelę z dnia roboczego przed nim. Test z innym kursem
    w tabeli ustawia `kurs_nbp["kurs"]`, a brak tabeli symuluje `kurs_nbp["kurs"] = None` z `kurs_nbp["blad"]`."""
    stan = {"kurs": Decimal("4.2500"), "blad": None, "dni": []}

    def pobierz(waluta, dzien, *args, **kwargs):
        stan["dni"].append(dzien)
        return SimpleNamespace(
            kurs=stan["kurs"],
            tabela="173/A/NBP/2026",
            data_publikacji=_ostatni_dzien_roboczy_przed(dzien),
            blad=stan["blad"],
        )

    monkeypatch.setattr("eliczydlo.kursy.nbp.pobierz", pobierz)
    return stan


def test_kurs_spoza_tabeli_nbp_odmawia(conn):
    """Literówka: 4,3500 zamiast tabeli NBP 4,2500 przy 180,00 EUR. Odmowa, bez przypisania i bez wiersza różnicy.
    Kurs 4,3500 dałby koszt inny niż z tabeli, więc program go nie przyjmuje."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.3500")
        )

    assert blad.value.kod == "bank.roznica_kurs_nie_z_nbp"
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []
    assert _kpir(conn) == []


def test_brak_kursu_nbp_w_tabeli_odmawia(conn, kurs_nbp):
    kurs_nbp["kurs"] = None
    kurs_nbp["blad"] = "brak tabeli"
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert blad.value.kod == "bank.roznica_brak_kursu_nbp"
    assert _przypisanie(conn, pozycja_id) == (None, None)


def test_cofniecie_przypisania_storniuje_roznice_w_kpir(conn):
    """Zapłata 180,00 EUR z rachunku w euro po kursie NBP 4,2500 daje przychód 10,80 zł. Cofnięcie: wiersz różnicy
    znika, pozycja wraca bez przypisania, a w KPiR jest storno kol. 10 kwotą -10,80 zł, więc suma przychodu wraca do zera."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    dop.cofnij_przypisanie(conn, pozycja_id)

    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []
    assert _kpir(conn) == [
        ("2026-10", Decimal("10.80"), Decimal("0"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("-10.80"), Decimal("0"), "dowod_wewnetrzny"),
    ]


def test_cofniecie_przy_zamknietym_miesiacu_odmawia_bez_zmian(conn, monkeypatch):
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")
    monkeypatch.setattr(kpir_model, "czy_miesiac_zamkniety", lambda conn, miesiac: True)

    with pytest.raises(KpirError):
        dop.cofnij_przypisanie(conn, pozycja_id)

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert len(_roznice(conn)) == 1
    assert len(_kpir(conn)) == 1


def test_wyplata_z_rachunku_walutowego_daje_ostrzezenie_o_srodkach_wlasnych(conn):
    """Wypłata 180,00 EUR z rachunku w euro za fakturę w euro: różnicę liczy się z zapłaty, ale nie z własnych
    środków w euro (art. 24c ust. 3 pkt 3). Ostrzeżenie wraca do wołającego, a przypisanie się zapisuje."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")

    ostrzezenia = dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert len(ostrzezenia) == 1
    assert "art. 24c ust. 3 pkt 3" in ostrzezenia[0]
    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)


def test_wplata_z_rachunku_pln_nie_daje_ostrzezenia(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/4", data="2026-09-08")
    pozycja_id = _pozycja(conn, kwota="1230.00", data="2026-10-12", opis="FV/2026/4")

    assert dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz") == ()


# Tabele fikcyjne (numery nie są z NBP): 30.11.2026 (poniedziałek) kurs EUR 4,4732, 27.11.2026 (piątek) 4,4673.
_TABELE_NBP_GRUDZIEN = {
    "2026-11-30": ("231/A/NBP/2026", 4.4732),
    "2026-11-27": ("230/A/NBP/2026", 4.4673),
}


def _atrapa_nbp(monkeypatch, tabele: dict[str, tuple[str, float]], zapytania: list[str]) -> None:
    """Prawdziwe `nbp.pobierz` na `httpx.MockTransport`. `tabele` to dzień publikacji -> (numer, kurs EUR); dzień bez
    tabeli dostaje 404 jak API NBP. `zapytania` zbiera daty, o które pyta program, w kolejności."""

    def odpowiedz(zadanie: httpx.Request) -> httpx.Response:
        dzien = zadanie.url.path.rstrip("/").rsplit("/", 1)[-1]
        zapytania.append(dzien)
        if dzien not in tabele:
            return httpx.Response(404)
        numer, kurs = tabele[dzien]
        return httpx.Response(200, json=[{"no": numer, "effectiveDate": dzien, "rates": [{"code": "EUR", "mid": kurs}]}])

    klient = httpx.Client(transport=httpx.MockTransport(odpowiedz))
    monkeypatch.setattr(nbp, "_dzis", lambda: date(2026, 12, 31))
    monkeypatch.setattr(
        "eliczydlo.kursy.nbp.pobierz",
        lambda waluta, na_dzien, *args, **kwargs: _POBIERZ_NBP(waluta, na_dzien, client=klient),
    )


def test_zaplata_we_wtorek_1_12_bierze_kurs_z_poniedzialku_30_11(conn, monkeypatch):
    """Zapłata we wtorek 1.12.2026 z rachunku w euro za fakturę 1 000,00 EUR (netto_pln 4 310,00 zł z dnia faktury).
    Ostatni dzień roboczy przed zapłatą to poniedziałek 30.11, tabela z 30.11 podaje 4,4732: 1 000,00 x 4,4732 = 4 473,20 zł.
    Koszt w KPiR: 4 473,20 - 4 310,00 = 163,20 zł w miesiącu zapłaty (art. 24c ust. 3 pkt 2). Program pyta API tylko o 30.11."""
    zapytania: list[str] = []
    _atrapa_nbp(monkeypatch, _TABELE_NBP_GRUDZIEN, zapytania)
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-1000.00", data="2026-12-01", rachunek="PL1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert zapytania == ["2026-11-30"]
    assert _roznice(conn) == [(pozycja_id, "2026-12-01", "4310.00", "4473.20", "4.4732")]
    assert _kpir(conn) == [("2026-12", Decimal("0"), Decimal("163.20"), "dowod_wewnetrzny")]


def test_zaplata_w_poniedzialek_30_11_bierze_kurs_z_piatku_27_11(conn, monkeypatch):
    """Zapłata w poniedziałek 30.11: ostatni dzień roboczy przed nią to piątek 27.11, tabela podaje 4,4673.
    1 000,00 x 4,4673 = 4 467,30 zł, koszt 4 467,30 - 4 310,00 = 157,30 zł. Program schodzi z 29.11 (niedziela) i 28.11 (sobota)."""
    zapytania: list[str] = []
    _atrapa_nbp(monkeypatch, _TABELE_NBP_GRUDZIEN, zapytania)
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-1000.00", data="2026-11-30", rachunek="PL1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert zapytania == ["2026-11-29", "2026-11-28", "2026-11-27"]
    assert _roznice(conn) == [(pozycja_id, "2026-11-30", "4310.00", "4467.30", "4.4673")]
    assert _kpir(conn) == [("2026-11", Decimal("0"), Decimal("157.30"), "dowod_wewnetrzny")]


def test_kurs_z_tabeli_30_11_przy_zaplacie_1_12_przechodzi(conn, monkeypatch):
    """Kurs 4,4732 podany przy zapłacie 1.12 to kurs z tabeli z 30.11, więc przypisanie się zapisuje."""
    _atrapa_nbp(monkeypatch, _TABELE_NBP_GRUDZIEN, [])
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-1000.00", data="2026-12-01", rachunek="PL1")

    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4732")
    )

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-12-01", "4310.00", "4473.20", "4.4732")]


def test_kurs_z_tabeli_sprzed_dnia_roboczego_odmawia_i_podaje_date_30_11(conn, monkeypatch):
    """Kurs 4,4673 z tabeli 27.11 przy zapłacie 1.12 nie jest kursem z ostatniego dnia roboczego przed zapłatą: to
    tabela z 30.11 (4,4732). Odmowa podaje datę tabeli 30.11, a nie 27.11, i nic nie zapisuje."""
    _atrapa_nbp(monkeypatch, _TABELE_NBP_GRUDZIEN, [])
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-1000.00", data="2026-12-01", rachunek="PL1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4673")
        )

    assert blad.value.kod == "bank.roznica_kurs_nie_z_nbp"
    assert "4.4732" in str(blad.value)
    assert "z 2026-11-30" in str(blad.value)
    assert "2026-11-27" not in str(blad.value)
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []
    assert _kpir(conn) == []


def test_nbp_dostaje_dzien_zaplaty_a_nie_dzien_wczesniejszy(conn, kurs_nbp):
    """Program podaje NBP dzień zapłaty (poniedziałek 12.10.2026); dzień roboczy przed nim wybiera już `pobierz`."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert kurs_nbp["dni"] and set(kurs_nbp["dni"]) == {date(2026, 10, 12)}


def test_storno_kosztu_zmniejsza_kol15_i_nie_zapisuje_minus_zera(conn):
    """Zapłata 783,00 zł za 180,00 EUR (koszt NBP 775,80 zł): koszt 7,20 zł w kol. 15. Cofnięcie zapisuje -7,20 w kol. 15,
    a kol. 10 zostaje zerem bez znaku: w bazie "0", a nie "-0"."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    dop.cofnij_przypisanie(conn, pozycja_id)

    assert _kpir(conn) == [
        ("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("0"), Decimal("-7.20"), "dowod_wewnetrzny"),
    ]
    zapisane = conn.execute(
        "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'dowod_wewnetrzny' ORDER BY id"
    ).fetchall()
    assert [tuple(w) for w in zapisane] == [("0", "7.20"), ("0", "-7.20")]


def test_ponowne_przypisanie_po_cofnieciu_liczy_roznice_raz(conn):
    """Cofnięcie stornuje przychód 10,80 zł, a ponowne przypisanie wpisuje go jeszcze raz. W KPiR suma przychodu to
    10,80 zł (nie 21,60 zł), a suma kosztu zero."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")
    dop.cofnij_przypisanie(conn, pozycja_id)

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    wpisy = _kpir(conn)
    assert sum((przychod for _, przychod, _, _ in wpisy), Decimal("0")) == Decimal("10.80")
    assert sum((koszt for _, _, koszt, _ in wpisy), Decimal("0")) == Decimal("0")
    assert len(_roznice(conn)) == 1
    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)


def test_kurs_nbp_pobierany_przed_zapisem_przypisania(conn, monkeypatch):
    """Uwaga 16 recenzji W53. Ta sama zapłata co w teście o 30.11 (1 000,00 EUR, kurs 4,4732 z poniedziałku 30.11):
    zapytanie do NBP ma się odbyć PRZED `BEGIN IMMEDIATE`, bo sieć nie może czekać wewnątrz blokady pisarza.
    W chwili pytania połączenie nie jest w transakcji. Zapytanie idzie o 30.11, a przypisanie zapisuje się jak przy
    poprzednim teście (1 000,00 x 4,4732 = 4 473,20 zł). Bez poprawki pytanie pada w trakcie transakcji.
    """
    zapytania: list[str] = []
    _atrapa_nbp(monkeypatch, _TABELE_NBP_GRUDZIEN, zapytania)
    pobierz_atrapa = nbp.pobierz
    stan_przy_pytaniu: list[bool] = []

    def pobierz_sprawdzajacy(waluta, na_dzien, *args, **kwargs):
        stan_przy_pytaniu.append(conn.in_transaction)
        return pobierz_atrapa(waluta, na_dzien, *args, **kwargs)

    monkeypatch.setattr("eliczydlo.kursy.nbp.pobierz", pobierz_sprawdzajacy)
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-1000.00", data="2026-12-01", rachunek="PL1")
    conn.commit()

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert stan_przy_pytaniu == [False]
    assert zapytania == ["2026-11-30"]
    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _kpir(conn) == [("2026-12", Decimal("0"), Decimal("163.20"), "dowod_wewnetrzny")]


def test_korekta_w_walucie_obcej_odmawia_roznicy(conn):
    """Korekta (FK) w euro nie ma różnicy kursowej w tym module. Bez odmowy przy `faktura.korekta`
    zapłata 1 000,00 EUR z kursem 4,2500 liczyłaby się jak zwykła faktura: 4 250,00 zł wobec
    4 310,00 zł z kursu NBP, czyli koszt 60,00 zł w KPiR. Odmowa zostawia wszystko bez zmian."""
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    korekta_id = _faktura_sprzedazy_zagraniczna(conn, numer="FK/2026/1", koryguje=faktura_id)
    pozycja_id = _pozycja(conn, kwota="1000.00", data="2026-10-15", rachunek="PL1", opis="FK/2026/1")

    with pytest.raises(BankError) as blad:
        roznice_kursowe.zaksieguj_pare(
            conn,
            pozycja_id=pozycja_id,
            faktura_id=korekta_id,
            typ="sprzedaz",
            kwota=Decimal("1000.00"),
            data_platnosci=date(2026, 10, 15),
            waluta_rachunku="EUR",
            kurs_platnosci=Decimal("4.2500"),
            kwota_waluty=None,
            wynik_nbp=None,
        )

    assert blad.value.kod == "bank.roznica_korekta"
    assert _roznice(conn) == []
    assert _kpir(conn) == []


def test_faktura_z_brutto_zero_odmawia_roznicy(conn):
    """Faktura z brutto zero nie ma czego pokryć, więc z niej różnicy nie liczy się wcale, zanim
    dojdzie do dzielenia przez brutto."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="0.00", brutto="0.00", netto_pln="0.00")
    pozycja_id = _pozycja(conn, kwota="-10.00", data="2026-10-12", rachunek="PL1")

    with pytest.raises(BankError) as blad:
        roznice_kursowe.zaksieguj_pare(
            conn,
            pozycja_id=pozycja_id,
            faktura_id=faktura_id,
            typ="zakup",
            kwota=Decimal("-10.00"),
            data_platnosci=date(2026, 10, 12),
            waluta_rachunku="EUR",
            kurs_platnosci=Decimal("4.2500"),
            kwota_waluty=None,
            wynik_nbp=None,
        )

    assert blad.value.kod == "bank.roznica_brutto"
    assert _roznice(conn) == []
    assert _kpir(conn) == []


def test_rachunek_w_innej_walucie_obcej_odmawia_roznicy(conn):
    """Przelew z rachunku w dolarach za fakturę w euro. Program nie przelicza zapłaty między dwiema
    walutami obcymi, więc odmawia przed jakimkolwiek zapisem."""
    _rachunek(conn, "PL2", "USD")
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL2")

    with pytest.raises(BankError) as blad:
        roznice_kursowe.zaksieguj_pare(
            conn,
            pozycja_id=pozycja_id,
            faktura_id=faktura_id,
            typ="zakup",
            kwota=Decimal("-180.00"),
            data_platnosci=date(2026, 10, 12),
            waluta_rachunku="USD",
            kurs_platnosci=Decimal("4.2500"),
            kwota_waluty=None,
            wynik_nbp=None,
        )

    assert blad.value.kod == "bank.roznica_waluta_rachunku"
    assert _roznice(conn) == []
    assert _kpir(conn) == []


def test_w_ksiegach_kurs_przy_przypisaniu_odmawia(conn):
    """Przy `roznica_w_kpir=False` różnicę rozlicza domknięcie rozrachunków, więc kurs podany przy
    przypisaniu jest odmową. Bez odmowy zostałby po cichu zignorowany."""
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="1000.00", data="2026-10-15", rachunek="PL1", opis="FV/2026/1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn,
            pozycja_id,
            faktura_id=faktura_id,
            typ="sprzedaz",
            kurs_platnosci=Decimal("4.2500"),
            roznica_w_kpir=False,
        )

    assert blad.value.kod == "bank.roznica_w_ksiegach"
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []


def test_w_ksiegach_kwota_waluty_przy_przypisaniu_odmawia(conn):
    faktura_id = _faktura_sprzedazy_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="1000.00", data="2026-10-15", rachunek="PL1", opis="FV/2026/1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn,
            pozycja_id,
            faktura_id=faktura_id,
            typ="sprzedaz",
            kwota_waluty=Decimal("1000.00"),
            roznica_w_kpir=False,
        )

    assert blad.value.kod == "bank.roznica_w_ksiegach"
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []


def _stan_sprzed_poprawki(conn: sqlite3.Connection) -> tuple[int, int]:
    """Faktura zakupu 1000,00 EUR (netto_pln 4310,00 zł) i jedna zapłata 2100,00 zł z konta w złotych
    z kwotą w walucie faktury 1000,00 EUR. Tak wygląda wiersz po migracji 0280: brutto wpisane jako pokryte.
    Różnica 2100,00 - 4310,00 = -2210,00 zł, czyli przychód 2210,00 zł w kol. 10."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-2100.00", data="2026-10-12")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("1000.00"))
    return faktura_id, pozycja_id


def _wiersz_roznicy(conn: sqlite3.Connection, pozycja_id: int) -> int:
    return conn.execute("SELECT id FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone()[0]


def test_popraw_kwote_waluty_przelicza_kpir_stornem_i_przyjmuje_druga_zaplate(conn):
    """Poprawka wiersza po migracji z 1000,00 na 500,00 EUR. Część netto po NBP: 4310,00 x 500 / 1000 = 2155,00 zł,
    zapłacone 2100,00 zł, przychód 55,00 zł. Stary wpis 2210,00 zł idzie w storno. Drugi przelew 2150,00 zł za
    500,00 EUR: część NBP 2155,00 zł, przychód 5,00 zł. Suma KPiR: 2210 - 2210 + 55 + 5 = 60,00 zł."""
    faktura_id, pierwsza = _stan_sprzed_poprawki(conn)

    roznice_kursowe.popraw_kwote_waluty(
        conn, roznica_id=_wiersz_roznicy(conn, pierwsza), kwota_waluty=Decimal("500.00")
    )

    assert _roznice(conn) == [(pierwsza, "2026-10-12", "2155.00", "2100.00", None)]
    druga = _pozycja(conn, kwota="-2150.00", data="2026-10-13")
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("500.00"))

    assert _roznice(conn) == [
        (pierwsza, "2026-10-12", "2155.00", "2100.00", None),
        (druga, "2026-10-13", "2155.00", "2150.00", None),
    ]
    assert _kpir(conn) == [
        ("2026-10", Decimal("2210"), Decimal("0"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("-2210"), Decimal("0"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("55"), Decimal("0"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("5"), Decimal("0"), "dowod_wewnetrzny"),
    ]
    assert sum(k10 for _, k10, _, _ in _kpir(conn)) == Decimal("60")
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'roznica_kursowa_popraw_kwote_waluty'"
    ).fetchone()[0] == 1


def test_popraw_kwote_waluty_poza_zakresem_odmawia_bez_zmiany(conn):
    """Po jednej zapłacie zostało 1000,00 EUR: 1000,01 EUR i zero to odmowa. Po drugiej zapłacie 500,00 EUR
    (pierwszy wiersz poprawiony na 500,00) zostaje 500,00 EUR: 500,01 EUR na drugim wierszu to odmowa."""
    faktura_id, pierwsza = _stan_sprzed_poprawki(conn)
    stan = (_roznice(conn), _kpir(conn))

    for kwota in (Decimal("1000.01"), Decimal("0")):
        with pytest.raises(BankError) as blad:
            roznice_kursowe.popraw_kwote_waluty(conn, roznica_id=_wiersz_roznicy(conn, pierwsza), kwota_waluty=kwota)
        assert blad.value.kod == "bank.roznica_kwota_waluty_poza_zakresem"
    assert (_roznice(conn), _kpir(conn)) == stan

    roznice_kursowe.popraw_kwote_waluty(
        conn, roznica_id=_wiersz_roznicy(conn, pierwsza), kwota_waluty=Decimal("500.00")
    )
    druga = _pozycja(conn, kwota="-2150.00", data="2026-10-13")
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("500.00"))
    stan = (_roznice(conn), _kpir(conn))

    with pytest.raises(BankError) as blad:
        roznice_kursowe.popraw_kwote_waluty(
            conn, roznica_id=_wiersz_roznicy(conn, druga), kwota_waluty=Decimal("500.01")
        )
    assert blad.value.kod == "bank.roznica_kwota_waluty_poza_zakresem"
    assert (_roznice(conn), _kpir(conn)) == stan


def test_popraw_wiersza_nieostatniego_odmawia_i_lista_oznacza_ostatni(conn):
    """Druga zapłata (500,00 EUR) liczy się z pierwszej (500,00 EUR), więc poprawa pierwszej na 400,00 EUR
    to odmowa. Lista pokazuje, że poprawialny jest tylko wiersz drugiej zapłaty."""
    faktura_id, pierwsza = _stan_sprzed_poprawki(conn)
    roznice_kursowe.popraw_kwote_waluty(
        conn, roznica_id=_wiersz_roznicy(conn, pierwsza), kwota_waluty=Decimal("500.00")
    )
    druga = _pozycja(conn, kwota="-2150.00", data="2026-10-13")
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("500.00"))
    stan = (_roznice(conn), _kpir(conn))

    with pytest.raises(BankError) as blad:
        roznice_kursowe.popraw_kwote_waluty(
            conn, roznica_id=_wiersz_roznicy(conn, pierwsza), kwota_waluty=Decimal("400.00")
        )
    assert blad.value.kod == "bank.roznica_popraw_nieostatni"
    assert (_roznice(conn), _kpir(conn)) == stan
    assert [(w.pozycja_id, w.poprawialny) for w in roznice_kursowe.wiersze_do_poprawy(conn)] == [
        (pierwsza, False),
        (druga, True),
    ]


def test_popraw_w_zamknietym_miesiacu_odmawia_przed_zapisem(conn):
    _, pierwsza = _stan_sprzed_poprawki(conn)
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-10')")
    conn.commit()
    stan = (_roznice(conn), _kpir(conn))

    with pytest.raises(KpirError) as blad:
        roznice_kursowe.popraw_kwote_waluty(
            conn, roznica_id=_wiersz_roznicy(conn, pierwsza), kwota_waluty=Decimal("500.00")
        )
    assert blad.value.kod == "kpir.miesiac_zamkniety"
    assert (_roznice(conn), _kpir(conn)) == stan
    assert _kpir(conn) == [("2026-10", Decimal("2210"), Decimal("0"), "dowod_wewnetrzny")]


def test_popraw_do_zerowej_roznicy_zostaje_samo_storno(conn):
    """Przelew 2155,00 zł za 1000,00 EUR (wiersz po migracji): 2155,00 - 4310,00 = -2155,00 zł, przychód 2155,00 zł.
    Poprawka na 500,00 EUR: część NBP 4310,00 x 500 / 1000 = 2155,00 zł równa się zapłacie, więc różnicy nie ma.
    KPiR dostaje storno 2155,00 zł, nowego wpisu nie ma, a wiersz nie wskazuje na żadny wpis."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-2155.00", data="2026-10-12")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("1000.00"))

    roznice_kursowe.popraw_kwote_waluty(
        conn, roznica_id=_wiersz_roznicy(conn, pozycja_id), kwota_waluty=Decimal("500.00")
    )

    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "2155.00", "2155.00", None)]
    assert conn.execute("SELECT kpir_wpis_id FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone()[0] is None
    assert _kpir(conn) == [
        ("2026-10", Decimal("2155"), Decimal("0"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("-2155"), Decimal("0"), "dowod_wewnetrzny"),
    ]


def test_zakup_srodek_zaplata_przed_przyjeciem_po_zgodzie_koryguje_wartosc_bez_kpir(conn):
    """Środek przyjęty 12.10, zapłata 783,00 zł też 12.10 za 180,00 EUR. Różnica 783,00 - 775,80 = 7,20 zł jest doliczana
    do wartości początkowej (art. 22g ust. 5), więc po jawnej zgodzie wiersz zapisuje kwotę korekty i id środka, KPiR
    nie dostaje wpisu, a ostrzeżenia nie ma, bo nic nie zostaje do rozstrzygnięcia."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    srodek_id = _srodek_przyjety(conn, faktura_id, "2026-10-12")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")

    ostrzezenia = dop.zatwierdz_dopasowanie(
        conn,
        pozycja_id,
        faktura_id=faktura_id,
        typ="zakup",
        kwota_waluty=Decimal("180.00"),
        potwierdz_srodek_trwaly=True,
    )

    assert ostrzezenia == ()
    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "783.00", None)]
    assert _korekty(conn) == [("7.20", srodek_id)]
    assert _wartosc_srodka(conn, srodek_id) == "783.00"
    assert _kpir(conn) == []


def test_zaplata_srodka_przed_przyjeciem_koryguje_wartosc_poczatkowa_i_plan(conn):
    """Zakup 3 000,00 EUR netto (brutto = netto), netto_pln 12 900,00 zł, środek przyjęty 10.09 z wartością 12 900,00 zł
    bez odpisów. Zapłata 13 140,00 zł z konta w złotych 08.09 za 3 000,00 EUR: różnica 13 140,00 - 12 900,00 = 240,00 zł.
    Korekta podnosi cenę nabycia do 13 140,00 zł, a plan odpisów sumuje się do tej kwoty, nie do 12 900,00 zł."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="3000.00", netto_pln="12900.00", kurs="4.3000", data="2026-09-05")
    srodek_id = _srodek_przyjety(conn, faktura_id, "2026-09-10", wartosc="12900.00")
    pozycja_id = _pozycja(conn, kwota="-13140.00", data="2026-09-08", opis="Zaplata DA-0001")

    ostrzezenia = dop.zatwierdz_dopasowanie(
        conn,
        pozycja_id,
        faktura_id=faktura_id,
        typ="zakup",
        kwota_waluty=Decimal("3000.00"),
        potwierdz_srodek_trwaly=True,
    )

    assert ostrzezenia == ()
    assert _roznice(conn) == [(pozycja_id, "2026-09-08", "12900.00", "13140.00", None)]
    assert _korekty(conn) == [("240.00", srodek_id)]
    assert _wartosc_srodka(conn, srodek_id) == "13140.00"
    assert sum((p.kwota for p in srodki_trwale.plan_odpisow(conn, srodek_id)), Decimal("0")) == Decimal("13140.00")


def test_korekta_nie_idzie_gdy_wartosc_srodka_rozni_sie_od_faktury(conn):
    """Środek przyjęty z wartością 800,00 zł, a faktura daje 775,80 zł. Program nie wie, skąd ta różnica, więc nie
    zmienia wartości początkowej. Zostaje ostrzeżenie z powodem, a wiersz ma pustą korektę."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    srodek_id = _srodek_przyjety(conn, faktura_id, "2026-10-12", wartosc="800.00")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")

    ostrzezenia = dop.zatwierdz_dopasowanie(
        conn,
        pozycja_id,
        faktura_id=faktura_id,
        typ="zakup",
        kwota_waluty=Decimal("180.00"),
        potwierdz_srodek_trwaly=True,
    )

    assert len(ostrzezenia) == 1
    assert "7,20" in ostrzezenia[0]
    assert "różni się od faktury" in ostrzezenia[0]
    assert _wartosc_srodka(conn, srodek_id) == "800.00"
    assert _korekty(conn) == [(None, None)]


def test_srodek_z_faktury_bez_oznaczenia_nie_jest_korygowany(conn):
    """Środek bez znacznika środka trwałego na fakturze: korekta się nie wykonuje, a ostrzeżenie mówi dlaczego."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    srodek_id = _srodek_przyjety(conn, faktura_id, "2026-10-12", oznaczona=False)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")

    ostrzezenia = dop.zatwierdz_dopasowanie(
        conn,
        pozycja_id,
        faktura_id=faktura_id,
        typ="zakup",
        kwota_waluty=Decimal("180.00"),
        potwierdz_srodek_trwaly=True,
    )

    assert len(ostrzezenia) == 1
    assert "nie jest oznaczona jako środek trwały" in ostrzezenia[0]
    assert _wartosc_srodka(conn, srodek_id) == "775.80"
    assert _korekty(conn) == [(None, None)]


def test_zakup_srodek_zaplata_przed_przyjeciem_zerowa_roznica_przechodzi_bez_zgody(conn):
    """Zapłata 775,80 zł za 180,00 EUR przy kursie faktury 4,3100 daje różnicę zero: zgody nie trzeba, a wiersz
    powstaje bez wpisu KPiR i bez ostrzeżenia."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    _srodek_przyjety(conn, faktura_id, "2026-10-12")
    pozycja_id = _pozycja(conn, kwota="-775.80", data="2026-10-12", opis="Zaplata DA-0001")

    ostrzezenia = dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    assert ostrzezenia == ()
    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "775.80", None)]
    assert _kpir(conn) == []


def test_przyjecie_srodka_po_roznicy_w_kpir_odmawia_przed_zapisem(conn):
    """Zapłata 10.10 za 180,00 EUR przed przyjęciem środka: różnica 7,20 zł poszła do KPiR (kol. 15). Przyjęcie 12.10
    z tą fakturą odmawia, bo ta różnica zostałaby w KPiR, a cena nabycia jej by nie zawierała (art. 22g ust. 5)."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-10", opis="Zaplata DA-0001")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]

    with pytest.raises(KpirError) as blad:
        srodki_trwale._sprawdz_roznice_w_kpir_przed_przyjeciem(conn, faktura_id, date(2026, 10, 12))

    assert blad.value.kod == "kpir.srodek_roznica_w_kpir"
    assert "bank cofnij-przypisanie" in str(blad.value)
    # Przyjęcie po dacie tej zapłaty nie jest konfliktem: różnica z dnia zapłaty nie dotyczy ceny nabycia.
    srodki_trwale._sprawdz_roznice_w_kpir_przed_przyjeciem(conn, faktura_id, date(2026, 10, 9))


def test_dwie_raty_500_eur_daja_po_50_zl_kosztu(conn):
    """Faktura 1000,00 EUR, netto_pln 4300,00 zł. Raty 500 EUR z rachunku w złotych po 2200,00 zł. Netto każdej raty
    po kursie faktury to 4300 x 500 / 1000 = 2150 zł, więc koszt każdej to 2200 - 2150 = 50 zł (kol. 15). Druga rata
    nie bierze na siebie netto pierwszej."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, numer="DA-0002", netto="1000.00", netto_pln="4300.00")
    p1 = _pozycja(conn, kwota="-2200.00", data="2026-10-10", opis="Rata 1 DA-0002")
    p2 = _pozycja(conn, kwota="-2200.00", data="2026-10-20", opis="Rata 2 DA-0002")

    dop.zatwierdz_dopasowanie(conn, p1, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("500.00"))
    dop.zatwierdz_dopasowanie(conn, p2, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("500.00"))

    assert _roznice(conn) == [
        (p1, "2026-10-10", "2150.00", "2200.00", None),
        (p2, "2026-10-20", "2150.00", "2200.00", None),
    ]
    assert _kpir(conn) == [
        ("2026-10", Decimal("0"), Decimal("50.00"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("0"), Decimal("50.00"), "dowod_wewnetrzny"),
    ]


def test_reprezentacja_zapisuje_netto_rat_bez_kosztu_w_kpir(conn):
    """Ta sama faktura 1000,00 EUR oznaczona jako reprezentacja przed pierwszą ratą. Netto każdej raty (2150 zł) zapisuje
    się mimo to, więc druga rata liczy się od 4300 - 2150 = 2150 zł, a nie od 4300 zł. KPiR nie ma żadnego wpisu."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, numer="DA-0003", netto="1000.00", netto_pln="4300.00")
    conn.execute("UPDATE faktura_zakupu SET reprezentacja = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    p1 = _pozycja(conn, kwota="-2200.00", data="2026-10-10", opis="Rata 1 DA-0003")
    p2 = _pozycja(conn, kwota="-2200.00", data="2026-10-20", opis="Rata 2 DA-0003")

    dop.zatwierdz_dopasowanie(conn, p1, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("500.00"))
    dop.zatwierdz_dopasowanie(conn, p2, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("500.00"))

    assert _roznice(conn) == [
        (p1, "2026-10-10", "2150.00", "2200.00", None),
        (p2, "2026-10-20", "2150.00", "2200.00", None),
    ]
    assert _kpir(conn) == []


def test_rozstrzygniecie_z_rachunku_walutowego_wymaga_kursu_nbp_a_zlotowe_nie(conn):
    """Predykat, po którym strona decyduje o zleceniu workerowi: zapłata z rachunku w walucie faktury potrzebuje kursu
    NBP, zapłata z rachunku w złotych nie. Predykat niczego nie zapisuje."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    w_zlotych = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")
    w_euro = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1", opis="Zaplata DA-0001 EUR")

    assert dop.rozstrzygniecie_wymaga_kursu_nbp(conn, w_euro, typ="zakup", faktura_id=faktura_id)
    assert not dop.rozstrzygniecie_wymaga_kursu_nbp(conn, w_zlotych, typ="zakup", faktura_id=faktura_id)
    assert _przypisanie(conn, w_euro) == (None, None)


def test_worker_rozstrzyga_zaplate_z_rachunku_walutowego_raz(conn, tmp_path, monkeypatch):
    """Adapter rodzaju `bank_rozstrzygnij` w workerze pobiera kurs NBP (atrapa) i zapisuje przypisanie jeden raz.
    Kurs 4,3500 x 180,00 EUR = 783,00 zł, koszt 783,00 - 775,80 = 7,20 zł (art. 24c ust. 3 pkt 2)."""
    cfg = _cfg(tmp_path)
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1", opis="Zaplata DA-0001 EUR")
    wywolania: list[date] = []

    def atrapa_nbp(waluta: str, dzien: date, client=None) -> nbp.WynikKursu:
        wywolania.append(dzien)
        return nbp.WynikKursu(
            waluta=waluta,
            na_dzien=dzien,
            kurs=Decimal("4.3500"),
            tabela="200/A/NBP/2026",
            data_publikacji=date(2026, 10, 9),
        )

    monkeypatch.setattr(nbp, "pobierz", atrapa_nbp)
    adapter = rodzaje.adapter("bank_rozstrzygnij")
    adapter(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        pozycja_id=pozycja_id,
        faktura_id=faktura_id,
        typ="zakup",
    )

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "783.00", "4.3500")]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]
    assert len(wywolania) == 1
    # Powtórzenie tej samej pozycji odmawia i nie dokłada drugiego przypisania ani wiersza.
    with pytest.raises(BankError):
        adapter(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            pozycja_id=pozycja_id,
            faktura_id=faktura_id,
            typ="zakup",
        )
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "775.80", "783.00", "4.3500")]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]


def test_reprezentacji_nie_zmienia_sie_po_zaplacie_z_roznica(conn, tmp_path):
    """Po zapłacie z różnicą oznaczenie reprezentacji zostaje takie, jakie było: zmiana przestawiłaby część netto
    tej zapłaty względem kosztu w KPiR. Odmowa idzie przed zapisem."""
    cfg = _cfg(tmp_path)
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.oznacz_zakup_jako_reprezentacje(
            cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id, reprezentacja=True
        )

    assert blad.value.kod == "kpir.reprezentacja_z_roznica_kursowa"
    assert conn.execute("SELECT reprezentacja FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0] == 0


def test_poprawka_kwoty_za_srodek_przelicza_wartosc_poczatkowa(conn, tmp_path):
    """Faktura 180,00 EUR (netto_pln 775,80 zł), środek przyjęty 12.10, zapłata 12.10 za 783,00 zł po zgodzie: korekta
    7,20 zł, wartość 783,00 zł. Poprawka kwoty w walucie na 150,00 EUR daje część NBP 775,80 x 150 / 180 = 646,50 zł,
    więc różnica 783,00 - 646,50 = 136,50 zł. Stara korekta 7,20 zł zdejmuje się, nowa 136,50 zł dolicza się:
    wartość 775,80 + 136,50 = 912,30 zł. KPiR nie ma wpisu i nie ma ostrzeżenia."""
    cfg = _cfg(tmp_path)
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    srodek_id = _srodek_przyjety(conn, faktura_id, "2026-10-12")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")
    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"), potwierdz_srodek_trwaly=True
    )

    wynik = uslugi_bank.popraw_kwote_roznicy(
        cfg, conn, _wiersz_roznicy(conn, pozycja_id), Decimal("150.00"), kontekst=kontekst_testowy()
    )

    assert wynik.zmieniono is True
    assert wynik.ostrzezenia == ()
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "646.50", "783.00", None)]
    assert _korekty(conn) == [("136.50", srodek_id)]
    assert _wartosc_srodka(conn, srodek_id) == "912.30"
    assert _kpir(conn) == []


def test_cofniecie_zdejmuje_korekte_ze_srodka(conn):
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    srodek_id = _srodek_przyjety(conn, faktura_id, "2026-10-12")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")
    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"), potwierdz_srodek_trwaly=True
    )

    roznice_kursowe.cofnij_pare(conn, pozycja_id)

    assert _wartosc_srodka(conn, srodek_id) == "775.80"
    assert _roznice(conn) == []


def test_srodek_z_odpisami_nie_zmienia_sie_przy_poprawce_ani_cofnieciu(conn, tmp_path):
    """Odpis już jest w KPiR, więc plan odpisów liczy się od korygowanej wartości. Korekty nie da się zdjąć po
    cichu: poprawka i cofnięcie odmawiają przed zapisem, a zmiana zostaje ręczna."""
    cfg = _cfg(tmp_path)
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    srodek_id = _srodek_przyjety(conn, faktura_id, "2026-10-12")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12", opis="Zaplata DA-0001")
    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"), potwierdz_srodek_trwaly=True
    )
    wpis_odpisu = kpir_model.zaksieguj_roznice_kursowa(
        conn,
        rok=2026,
        miesiac="2026-11",
        data_zdarzenia=date(2026, 11, 2),
        numer_dowodu="ODPIS-TEST",
        opis="Odpis testowy",
        kol10=Decimal("0"),
        kol15=Decimal("10.00"),
    )
    conn.execute(
        "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, kpir_wpis_id) VALUES (?, '2026-11', '10.00', ?)",
        (srodek_id, wpis_odpisu),
    )
    conn.commit()
    stan = (_roznice(conn), _korekty(conn), _wartosc_srodka(conn, srodek_id))

    with pytest.raises(BankError) as popraw:
        uslugi_bank.popraw_kwote_roznicy(
            cfg, conn, _wiersz_roznicy(conn, pozycja_id), Decimal("150.00"), kontekst=kontekst_testowy()
        )
    assert popraw.value.kod == "bank.roznica_srodek_z_odpisami"

    with pytest.raises(BankError) as cofnij:
        roznice_kursowe.cofnij_pare(conn, pozycja_id)
    assert cofnij.value.kod == "bank.roznica_srodek_z_odpisami"

    assert (_roznice(conn), _korekty(conn), _wartosc_srodka(conn, srodek_id)) == stan


def test_poprawka_kwoty_po_zakonczeniu_dzialalnosci_odmawia_przed_zapisem(conn, tmp_path):
    """Zapłata 10.07.2026 za 180,00 EUR (netto_pln 775,80 zł) jest zaksięgowana, zanim ustawiono koniec działalności,
    z różnicą 783,00 - 775,80 = 7,20 zł w KPiR. Koniec ustawiony na 30.06 i poprawka na 150,00 EUR: nowy wpis z datą
    10.07 wypada po końcu, więc `kpir.po_zakonczeniu` odmawia przed storno. Wiersz i KPiR zostają takie same."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, data="2026-06-15")
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-07-10", opis="Zaplata DA-0001")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))
    roznice_przed = _roznice(conn)
    kpir_przed = _kpir(conn)
    assert len(kpir_przed) == 1

    cfg = _cfg_jdg(tmp_path, zakonczenie=date(2026, 6, 30), rozpoczecie=date(2026, 1, 1))
    with pytest.raises(KpirError) as blad:
        uslugi_bank.popraw_kwote_roznicy(
            cfg, conn, _wiersz_roznicy(conn, pozycja_id), Decimal("150.00"), kontekst=kontekst_testowy()
        )

    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert _roznice(conn) == roznice_przed
    assert _kpir(conn) == kpir_przed


def test_pominiecie_faktury_z_roznica_kursowa_odmawia_przed_zapisem(conn, tmp_path):
    """Faktura 180,00 EUR zapłacona 10.10 za 783,00 zł ma wpis różnicy 7,20 zł w KPiR (kol. 15). Pominięcie i jego
    cofnięcie odmawiają kodem `ksef.pominiecie_z_roznica_kursowa` przed zapisem: nie ma wiersza pominiecie_faktury_zakupu
    i KPiR zostaje taki sam."""
    cfg = _cfg(tmp_path)
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-10", opis="Zaplata DA-0001")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("180.00"))
    kpir_przed = _kpir(conn)
    assert kpir_przed == [("2026-10", Decimal("0"), Decimal("7.20"), "dowod_wewnetrzny")]

    with pytest.raises(KsefError) as pomin:
        uslugi_ksef.pomin_fakture_zakupu(cfg, conn, faktura_id, powod="test", kontekst=kontekst_testowy())
    assert pomin.value.kod == "ksef.pominiecie_z_roznica_kursowa"

    with pytest.raises(KsefError) as cofnij:
        uslugi_ksef.cofnij_pominiecie(cfg, conn, faktura_id, kontekst=kontekst_testowy())
    assert cofnij.value.kod == "ksef.pominiecie_z_roznica_kursowa"

    assert conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 0
    assert _kpir(conn) == kpir_przed


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {},
            "jpk": {},
            "sciezki": {"baza_danych": "dane/k.db", "eksport": "dane/eksport", "biezace": "biezace"},
        },
    )


def _kol10_kpir_csv(cfg: Konfiguracja) -> list[str]:
    """Kolumna 10 (pozostałe przychody) `kpir-2026.csv` z eksportu, wiersz po wierszu."""
    with (cfg.sciezka("eksport") / "kpir-2026.csv").open(encoding="utf-8", newline="") as f:
        return [wiersz["Pozostałe przychody"] for wiersz in csv.DictReader(f)]


def test_poprawka_kwoty_przepisuje_kpir_csv(conn, tmp_path):
    """Poprawka kwoty zmienia KPiR, więc `kpir-2026.csv` ma pokazywać to samo co baza. Zakup 1000,00 EUR (netto po
    kursie NBP 4310,00 zł), zapłata 2100,00 zł: wpis 2210,00 zł w kol. 10. Poprawka na 500,00 EUR: część NBP
    4310,00 x 500 / 1000 = 2155,00 zł, różnica 2100,00 - 2155,00 = -55,00 zł, czyli przychód 55,00 zł. Plik ma mieć
    kolejno stary wpis 2210,00, jego storno -2210,00 i nowy wpis 55,00, tak jak księga."""
    cfg = _cfg(tmp_path)
    _, pozycja_id = _stan_sprzed_poprawki(conn)
    eksportuj_po_zmianie(cfg, conn, 2026)
    assert "2210.00" in _kol10_kpir_csv(cfg)

    uslugi_bank.popraw_kwote_roznicy(
        cfg, conn, _wiersz_roznicy(conn, pozycja_id), Decimal("500.00"), kontekst=kontekst_testowy()
    )

    assert _kol10_kpir_csv(cfg)[-3:] == ["2210.00", "-2210.00", "55.00"]


def test_zatwierdzenie_zaplaty_z_roznica_przepisuje_kpir_csv(conn, tmp_path):
    """Przypisanie zapłaty z konta w złotych do faktury w euro liczy różnicę w tej samej transakcji i dopisuje wpis
    KPiR, więc `kpir-2026.csv` ma go pokazać od razu. Faktura 1000,00 EUR (netto po kursie NBP 4310,00 zł), zapłata
    2100,00 zł: przychód 2210,00 zł w kol. 10."""
    cfg = _cfg(tmp_path)
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-2100.00", data="2026-10-12")

    uslugi_bank.zatwierdz_dopasowanie(
        cfg,
        conn,
        pozycja_id,
        faktura_id=faktura_id,
        typ="zakup",
        kwota_waluty=Decimal("1000.00"),
        kontekst=kontekst_testowy(),
    )

    assert "2210.00" in _kol10_kpir_csv(cfg)


def test_poprawka_na_te_same_wartosci_nic_nie_zapisuje(conn, tmp_path):
    """Kwota 1000,00 EUR jest już zapisana, a część NBP (4310,00 zł) i wartość płatności (2100,00 zł) są takie
    same. Poprawka nie robi storna ani nowego wpisu, nie zostawia wpisu w dzienniku i zgłasza brak zmiany. Liczba
    wpisów KPiR zostaje jedna."""
    cfg = _cfg(tmp_path)
    _, pozycja_id = _stan_sprzed_poprawki(conn)
    roznica_id = _wiersz_roznicy(conn, pozycja_id)
    kpir_przed = _kpir(conn)
    roznice_przed = _roznice(conn)
    dziennik_przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    assert len(kpir_przed) == 1

    wynik = uslugi_bank.popraw_kwote_roznicy(cfg, conn, roznica_id, Decimal("1000.00"), kontekst=kontekst_testowy())

    assert wynik.zmieniono is False
    assert wynik.eksport == []
    assert len(_kpir(conn)) == 1
    assert _kpir(conn) == kpir_przed
    assert _roznice(conn) == roznice_przed
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == dziennik_przed


def test_roznica_kursowa_po_zakonczeniu_dzialalnosci_odmawia_bez_przypisania(tmp_path, conn):
    """Działalność zakończona 30.06.2026. Zapłata 10.07.2026 z rachunku w euro po kursie 4,2500 za fakturę
    180,00 EUR, koszt NBP 775,80 zł: 180 x 4,2500 = 765,00 zł, przychód 775,80 - 765,00 = 10,80 zł.
    Wpis KPiR z datą po zakończeniu nie powstaje: odmowa `kpir.po_zakonczeniu`, przypisanie cofnięte, KPiR bez zmian."""
    cfg = _cfg_jdg(tmp_path, zakonczenie=date(2026, 6, 30), rozpoczecie=date(2026, 1, 1))
    faktura_id = _faktura_zakupu_zagraniczna(conn, data="2026-06-15")
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-07-10", rachunek="PL1")

    with pytest.raises(KpirError) as blad:
        uslugi_bank.zatwierdz_dopasowanie(
            cfg,
            conn,
            pozycja_id,
            faktura_id=faktura_id,
            typ="zakup",
            kontekst=kontekst_testowy(),
            kurs_platnosci=Decimal("4.2500"),
        )

    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _kpir(conn) == []
    assert _roznice(conn) == []


def test_roznica_kursowa_w_dniu_zakonczenia_idzie_do_kpir(tmp_path, conn):
    """Ta sama faktura, zapłata 30.06.2026 (dzień zakończenia jest dopuszczalny): przychód 10,80 zł w czerwcu."""
    cfg = _cfg_jdg(tmp_path, zakonczenie=date(2026, 6, 30), rozpoczecie=date(2026, 1, 1))
    faktura_id = _faktura_zakupu_zagraniczna(conn, data="2026-06-15")
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-06-30", rachunek="PL1")

    uslugi_bank.zatwierdz_dopasowanie(
        cfg,
        conn,
        pozycja_id,
        faktura_id=faktura_id,
        typ="zakup",
        kontekst=kontekst_testowy(),
        kurs_platnosci=Decimal("4.2500"),
    )

    assert _kpir(conn) == [("2026-06", Decimal("10.80"), Decimal("0"), "dowod_wewnetrzny")]


def test_vat_obcy_do_kosztow_wchodzi_do_roznicy_zakupu_poza_ksef(conn, kurs_nbp):
    """Zakup spoza KSeF: 1 000,00 EUR netto i 190,00 EUR polskiego VAT, który firma wlicza do kosztów
    (vat_obcy_do_kosztow = 1). Brutto 1 190,00 EUR, koszt w złotych 4 300,00 zł + 817,00 zł VAT = 5 117,00 zł.
    Zapłata 1 190,00 EUR z konta w euro po kursie 4,4000: 1 190 x 4,4000 = 5 236,00 zł, więc różnica
    5 236,00 - 5 117,00 = 119,00 zł kosztu (art. 24c ust. 3 pkt 2). Bez VAT w koszcie wyszłoby 100,00 zł."""
    kurs_nbp["kurs"] = Decimal("4.4000")
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", brutto="1190.00", netto_pln="4300.00")
    conn.execute(
        "UPDATE faktura_zakupu SET vat = '190.00', vat_obcy_pln = '817.00', vat_obcy_do_kosztow = 1 WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    pozycja_id = _pozycja(conn, kwota="-1190.00", data="2026-10-12", rachunek="PL1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4000"))

    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "5117.00", "5236.00", "4.4000")]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("119.00"), "dowod_wewnetrzny")]


def test_faktura_ksef_bez_vat_z_prawem_brak_liczy_roznice_z_netto(conn):
    """Faktura KSeF w euro bez VAT (0,00), wiersz rejestru z prawem `brak`. Nic nie dopłaca się do kosztu, więc
    różnica liczy się z samego netto: 180,00 x 4,2500 = 765,00 zł wobec kosztu NBP 775,80 zł, przychód 10,80 zł."""
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    rv_model.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="brak")
    conn.execute("UPDATE faktura_zakupu SET zrodlo = 'ksef' WHERE id = ?", (faktura_id,))
    conn.commit()
    pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek="PL1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _kpir(conn) == [("2026-10", Decimal("10.80"), Decimal("0"), "dowod_wewnetrzny")]


def _kolumna_kpir_csv(cfg: Konfiguracja, rok: int, kolumna: str) -> list[str]:
    """Wartości kolumny `kolumna` z `kpir-RRRR.csv` w eksporcie, wiersz po wierszu."""
    with (cfg.sciezka("eksport") / f"kpir-{rok}.csv").open(encoding="utf-8", newline="") as f:
        return [wiersz[kolumna] for wiersz in csv.DictReader(f)]


def test_rata_po_zmianie_podstawy_kosztu_liczy_czesc_nbp_z_proporcji(conn, kurs_nbp):
    """Zakup 1 190,00 EUR brutto (netto 1 000,00 EUR, VAT 190,00 EUR), netto_pln 4 300,00 zł, bez VAT w koszcie.
    Rata 595,00 EUR po kursie 4,40: część NBP 4 300 x 595 / 1 190 = 2 150,00 zł, zapłata 1 000 x 595 / 1 190 x 4,40
    = 2 200,00 zł, koszt 50,00 zł. Potem VAT wchodzi do kosztu: podstawa 1 190,00 EUR, 5 117,00 zł.
    Druga rata 595,00 EUR: część NBP 5 117 x 595 / 1 190 = 2 558,50 zł, zapłata 1 190 x 595 / 1 190 x 4,40 = 2 618,00 zł,
    koszt 59,50 zł. Odjęcie zapisanej części 2 150,00 zł dałoby 2 967,00 zł i przychód 349,00 zł, a to błąd."""
    kurs_nbp["kurs"] = Decimal("4.4000")
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", brutto="1190.00", netto_pln="4300.00", kurs="4.3000")
    conn.execute(
        "UPDATE faktura_zakupu SET vat = '190.00', vat_obcy_pln = '817.00', vat_obcy_do_kosztow = 0 WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    pierwsza = _pozycja(conn, kwota="-595.00", data="2026-10-12", rachunek="PL1")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4000"))

    conn.execute("UPDATE faktura_zakupu SET vat_obcy_do_kosztow = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    druga = _pozycja(conn, kwota="-595.00", data="2026-10-13", rachunek="PL1")
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4000"))

    assert _roznice(conn) == [
        (pierwsza, "2026-10-12", "2150.00", "2200.00", "4.4000"),
        (druga, "2026-10-13", "2558.50", "2618.00", "4.4000"),
    ]
    assert _kpir(conn) == [
        ("2026-10", Decimal("0"), Decimal("50.00"), "dowod_wewnetrzny"),
        ("2026-10", Decimal("0"), Decimal("59.50"), "dowod_wewnetrzny"),
    ]


def test_popraw_raty_po_zmianie_podstawy_liczy_czesc_nbp_z_proporcji(conn, tmp_path):
    """Ta sama faktura, obie raty z konta w złotych. Rata 1: 595,00 EUR za 2 618,00 zł, koszt 50,00 zł (bez VAT w koszcie).
    Potem VAT w koszcie; rata 2 za 2 618,00 zł, 595,00 EUR: koszt 59,50 zł. Poprawka kwoty w walucie raty 2 na 590,00 EUR:
    część NBP 5 117 x 1 185 / 1 190 - 2 558,50 = 5 095,50 - 2 558,50 = 2 537,00 zł, zapłata 1 190 x 2 618 / 1 190 = 2 618,00 zł,
    koszt 81,00 zł. Stary wpis 59,50 zł idzie w storno -59,50 zł. Część NBP liczona z zapisanej raty 1 (2 150,00 zł)
    dałaby 2 945,50 zł i przychód 327,50 zł, czego nie ma być."""
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", brutto="1190.00", netto_pln="4300.00", kurs="4.3000")
    conn.execute(
        "UPDATE faktura_zakupu SET vat = '190.00', vat_obcy_pln = '817.00', vat_obcy_do_kosztow = 0 WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    pierwsza = _pozycja(conn, kwota="-2618.00", data="2026-10-12")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("595.00"))

    conn.execute("UPDATE faktura_zakupu SET vat_obcy_do_kosztow = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    druga = _pozycja(conn, kwota="-2618.00", data="2026-10-13")
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("595.00"))
    assert _roznice(conn)[1] == (druga, "2026-10-13", "2558.50", "2618.00", None)

    roznice_kursowe.popraw_kwote_waluty(conn, roznica_id=_wiersz_roznicy(conn, druga), kwota_waluty=Decimal("590.00"))

    assert _roznice(conn) == [
        (pierwsza, "2026-10-12", "2150.00", "2200.00", None),
        (druga, "2026-10-13", "2537.00", "2618.00", None),
    ]
    assert [w[2] for w in _kpir(conn)] == [
        Decimal("50.00"),
        Decimal("59.50"),
        Decimal("-59.50"),
        Decimal("81.00"),
    ]


def test_ksef_z_vat_bez_wpisu_w_rejestrze_vat_odmawia_do_zaksiegowania(conn, kurs_nbp):
    """Faktura KSeF w euro z VAT 190,00 EUR, której nie ma jeszcze w rejestrze VAT zakupu: nie wiadomo, ile VAT wchodzi
    do kosztu, więc zapłata z konta w euro odmawia z poleceniem zaksięgowania faktury. Nic się nie zapisuje."""
    kurs_nbp["kurs"] = Decimal("4.4000")
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", brutto="1190.00", netto_pln="4300.00", kurs="4.3000")
    conn.execute("UPDATE faktura_zakupu SET vat = '190.00', zrodlo = 'ksef' WHERE id = ?", (faktura_id,))
    conn.commit()
    pozycja_id = _pozycja(conn, kwota="-1190.00", data="2026-10-12", rachunek="PL1")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4000"))

    assert blad.value.kod == "bank.roznica_brak_rejestru_vat"
    assert "kpir zaksieguj zakup" in str(blad.value)
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []
    assert _kpir(conn) == []


def test_ksef_z_vat_po_zaksiegowaniu_zakupu_przechodzi(conn, kurs_nbp):
    """Ta sama faktura po zasileniu rejestru VAT z prawem pełnym: VAT nie wchodzi do kosztu, więc koszt to netto 1 000,00 EUR
    (4 300,00 zł). Zapłata 1 000 x 1 190 / 1 190 x 4,40 = 4 400,00 zł, koszt 100,00 zł w kol. 15."""
    kurs_nbp["kurs"] = Decimal("4.4000")
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", brutto="1190.00", netto_pln="4300.00", kurs="4.3000")
    conn.execute("UPDATE faktura_zakupu SET vat = '190.00' WHERE id = ?", (faktura_id,))
    conn.commit()
    rv_model.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE faktura_zakupu SET zrodlo = 'ksef' WHERE id = ?", (faktura_id,))
    conn.commit()
    pozycja_id = _pozycja(conn, kwota="-1190.00", data="2026-10-12", rachunek="PL1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4000"))

    assert _przypisanie(conn, pozycja_id) == (faktura_id, None)
    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "4300.00", "4400.00", "4.4000")]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("100.00"), "dowod_wewnetrzny")]


def test_ksef_z_prawem_czesciowym_wlicza_nieodliczony_vat_do_kosztu(conn, kurs_nbp):
    """Faktura KSeF 1 000,00 EUR netto, VAT 230,00 EUR, brutto 1 230,00 EUR, netto_pln 4 300,00 zł, kurs VAT 4,32.
    VAT w złotych 230 x 4,32 = 993,60 zł. Prawo 0,5: nieodliczony VAT 993,60 x 0,5 = 496,80 zł, koszt w złotych
    4 300,00 + 496,80 = 4 796,80 zł, netto w walucie 1 000 + 230 x 496,80 / 993,60 = 1 115,00 EUR.
    Zapłata 1 230,00 EUR po kursie 4,40: 1 115 x 4,40 = 4 906,00 zł. Różnica 4 906,00 - 4 796,80 = 109,20 zł w kol. 15."""
    kurs_nbp["kurs"] = Decimal("4.4000")
    faktura_id = _faktura_zakupu_zagraniczna(conn, netto="1000.00", brutto="1230.00", netto_pln="4300.00", kurs="4.3200")
    conn.execute("UPDATE faktura_zakupu SET vat = '230.00' WHERE id = ?", (faktura_id,))
    conn.commit()
    rv_model.zasilanie_zakup(
        conn, faktura_id, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )
    conn.execute("UPDATE faktura_zakupu SET zrodlo = 'ksef' WHERE id = ?", (faktura_id,))
    conn.commit()
    pozycja_id = _pozycja(conn, kwota="-1230.00", data="2026-10-12", rachunek="PL1")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kurs_platnosci=Decimal("4.4000"))

    assert _roznice(conn) == [(pozycja_id, "2026-10-12", "4796.80", "4906.00", "4.4000")]
    assert _kpir(conn) == [("2026-10", Decimal("0"), Decimal("109.20"), "dowod_wewnetrzny")]


def test_poprawka_przedplaty_na_przelomie_lat_eksportuje_oba_lata(conn, tmp_path):
    """Zakup 1 000,00 EUR (netto po kursie NBP 4 310,00 zł) z faktury z 5.01.2027, zapłacony z konta w złotych 30.12.2026
    kwotą 2 155,00 zł. Koszt powstaje w styczniu 2027, więc przychód 2 155,00 zł (2 155 - 4 310 = -2 155) jest w KPiR
    w styczniu 2027. Poprawka na 500,00 EUR: część NBP 4 310 x 500 / 1 000 = 2 155,00 zł, zapłata 2 155,00 zł, różnicy nie ma.
    Storno -2 155,00 zł też idzie w styczniu 2027, więc eksport ma objąć 2027 (wpis i storno) i 2026 (zapłata)."""
    cfg = _cfg(tmp_path)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    faktura_id = _faktura_zakupu_zagraniczna(conn, data="2027-01-05", netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-2155.00", data="2026-12-30")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("1000.00"))
    assert _kpir(conn) == [("2027-01", Decimal("2155.00"), Decimal("0"), "dowod_wewnetrzny")]

    wynik = uslugi_bank.popraw_kwote_roznicy(
        cfg, conn, _wiersz_roznicy(conn, pozycja_id), Decimal("500.00"), kontekst=kontekst_testowy()
    )

    assert wynik.zmieniono is True
    assert _roznice(conn) == [(pozycja_id, "2026-12-30", "2155.00", "2155.00", None)]
    assert _kpir(conn) == [
        ("2027-01", Decimal("2155.00"), Decimal("0"), "dowod_wewnetrzny"),
        ("2027-01", Decimal("-2155.00"), Decimal("0"), "dowod_wewnetrzny"),
    ]
    assert {plik.name for plik in wynik.eksport} >= {"kpir-2026.csv", "kpir-2027.csv"}
    assert _kolumna_kpir_csv(cfg, 2027, "Pozostałe przychody")[-2:] == ["2155.00", "-2155.00"]


def _poprawka_przedplaty_na_przelomie_lat(conn, tmp_path) -> tuple[Path, int]:
    """Ten sam scenariusz co `test_poprawka_przedplaty_na_przelomie_lat_eksportuje_oba_lata`: zakup 2027, zapłata 2026."""
    cfg = _cfg(tmp_path)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    faktura_id = _faktura_zakupu_zagraniczna(conn, data="2027-01-05", netto="1000.00", netto_pln="4310.00")
    pozycja_id = _pozycja(conn, kwota="-2155.00", data="2026-12-30")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup", kwota_waluty=Decimal("1000.00"))
    return cfg, pozycja_id


def test_poprawka_roznicy_nie_przepisuje_wyciagow_i_ich_blad_nie_blokuje_kpir(conn, tmp_path, monkeypatch):
    """Poprawka kwoty w walucie zmienia tylko KPiR roku wpisu i roku zapłaty, więc wyciągów nie regeneruje.
    Gdyby regenerowała, zablokowany plik wyciągów w arkuszu zatrzymałby też eksport KPiR."""
    cfg, pozycja_id = _poprawka_przedplaty_na_przelomie_lat(conn, tmp_path)
    wywolania: list[int] = []

    def wyciagi_zablokowane(*_args, **_kwargs):
        wywolania.append(1)
        raise OSError("plik wyciągów jest otwarty w arkuszu")

    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", wyciagi_zablokowane)

    wynik = uslugi_bank.popraw_kwote_roznicy(
        cfg, conn, _wiersz_roznicy(conn, pozycja_id), Decimal("500.00"), kontekst=kontekst_testowy()
    )

    assert wynik.zmieniono is True
    assert wywolania == []
    assert {plik.name for plik in wynik.eksport} >= {"kpir-2026.csv", "kpir-2027.csv"}


def test_blad_eksportu_jednego_roku_nie_ukrywa_drugiego_i_mowi_ktory_rok(conn, tmp_path, monkeypatch):
    cfg, pozycja_id = _poprawka_przedplaty_na_przelomie_lat(conn, tmp_path)
    oryginalny = eksportuj_po_zmianie

    def po_zmianie(cfg_, conn_, *lata):
        if 2027 in lata:
            raise OSError("zablokowany plik KPiR 2027")
        return oryginalny(cfg_, conn_, *lata)

    monkeypatch.setattr(eksport_modul, "eksportuj_po_zmianie", po_zmianie)

    wynik = uslugi_bank.popraw_kwote_roznicy(
        cfg, conn, _wiersz_roznicy(conn, pozycja_id), Decimal("500.00"), kontekst=kontekst_testowy()
    )

    assert wynik.zmieniono is True
    assert any(plik.name == "kpir-2026.csv" for plik in wynik.eksport)
    assert any("2027" in ostrzezenie for ostrzezenie in wynik.ostrzezenia)
