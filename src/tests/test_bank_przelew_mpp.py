"""Przelew MPP za zakup i kontrola tytułu przelewu od 1.01.2027 (art. 108a,
108g i 105a ustawy o VAT).

Wartości oczekiwane liczone ręcznie:
- faktura 24 600,00 zł brutto, netto 20 000,00 zł: VAT = 20 000 × 23 % = 4 600,00 zł;
- brutto = 20 000 + 4 600 = 24 600,00 zł.
Dokument faktury to minimalny XML z polem P_18A (FA(3)), zapisany w katalogu
tymczasowym, bo P_18A czyta się z dokumentu, a nie z bazy."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import przelew_mpp
from eliczydlo.bledy import BankError, VatJpkError
from eliczydlo.core import db
from eliczydlo.faktury.odtworz import ZakupXmlError
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat
from tests.test_bank_dopasowanie import _dodaj_pozycje, _rachunek_wlasny

_NIP = "1112223344"
_NAMESPACE = "http://crd.gov.pl/wzor/2025/06/25/13775/"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
    # Firma jest czynnym podatnikiem VAT, więc o obowiązku decyduje dostawca.
    _status_nabywcy(polaczenie, "czynny")
    yield polaczenie
    polaczenie.close()


def _xml(tmp_path: Path, nazwa: str, p18a: str | None, p6: str | None = None) -> str:
    """Dokument FA(3) z polem P_18A; `p18a=None` daje dokument bez tego pola. `p6` to data wykonania, gdy ją podać."""
    adnotacje = "" if p18a is None else f"<Adnotacje><P_18A>{p18a}</P_18A></Adnotacje>"
    data_wykonania = "" if p6 is None else f"<P_6>{p6}</P_6>"
    sciezka = tmp_path / nazwa
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NAMESPACE}">'
        f"<Fa>{data_wykonania}{adnotacje}</Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _zakup(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str,
    numer: str,
    brutto: str = "24600.00",
    vat: str = "4600.00",
    sciezka: str = "x.xml",
    data: str = "2026-12-20",
    nip: str = _NIP,
) -> int:
    netto = str(Decimal(brutto) - Decimal(vat))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca Sp. z o.o.', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', ?, 'ok')
        """,
        (nr_ksef, numer, nip, data, data, data, data, netto, vat, brutto, sciezka),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _status_nabywcy(conn: sqlite3.Connection, status: str) -> None:
    """Profil podatkowy firmy od 1.01.2026: status VAT nabywcy, czyli tej firmy."""
    oznacz_profil_vat(conn, status_vat=status)


def _status_dostawcy(conn: sqlite3.Connection, status: str, nip: str = _NIP) -> None:
    """Odpowiedź wykazu na 4.01.2027, czyli dzień płatności z testów tej sekcji."""
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip=nip, dzien=date(2027, 1, 4), status_vat=status, request_id="REQ-TEST"
    )


# --- komunikat MPP (art. 108a ust. 3) ---


def test_komunikat_mpp_od_2027_podaje_kwote_podatku_brutto_ksef_i_nip(conn, tmp_path):
    # Netto 20 000 zł, VAT 4 600 zł, brutto 24 600 zł; płatność 4.01.2027.
    faktura = _zakup(
        conn,
        nr_ksef="KSEF-A",
        numer="FZ/1",
        sciezka=_xml(tmp_path, "a.xml", "1"),
    )

    komunikat = przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura, date(2027, 1, 1))

    assert komunikat is not None
    assert "kwota podatku 4600,00 zł" in komunikat
    assert "kwota brutto 24600,00 zł" in komunikat
    assert "numer KSeF KSEF-A" in komunikat
    assert f"NIP dostawcy {_NIP}" in komunikat


def test_komunikat_mpp_do_2026_podaje_numer_faktury_nie_ksef(conn, tmp_path):
    # Płatność 31.12.2026: art. 108a ust. 3 pkt 3 w brzmieniu z numerem faktury.
    faktura = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/9", sciezka=_xml(tmp_path, "a.xml", "1"))

    komunikat = przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura, date(2026, 12, 31))

    assert komunikat is not None
    assert "numer faktury FZ/9" in komunikat
    assert "KSEF-A" not in komunikat


def test_komunikat_mpp_nie_powstaje_dla_p18a_2(conn, tmp_path):
    faktura = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/2", sciezka=_xml(tmp_path, "a.xml", "2"))

    assert przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura, date(2027, 1, 1)) is None


def test_komunikat_mpp_odmawia_bez_pewnego_p18a(conn, tmp_path):
    # Brak pliku XML: P_18A nieznane, komunikat z domysłem byłby zgadywaniem.
    faktura = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/3", sciezka="brak.xml")
    bez_pola = _zakup(conn, nr_ksef="KSEF-B", numer="FZ/4", sciezka=_xml(tmp_path, "b.xml", None))

    with pytest.raises(BankError, match="da się ustalić P_18A"):
        przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura, date(2027, 1, 1))
    with pytest.raises(BankError, match="da się ustalić P_18A"):
        przelew_mpp.komunikat_mpp_dla_faktury(conn, bez_pola, date(2027, 1, 1))


# --- kontrola wyciągu od 1.01.2027 (art. 108g, 105a) ---


def test_dwie_faktury_ksef_w_jednym_przelewie_ostrzegaja_i_nie_sa_pewne(conn, tmp_path):
    # 1 230,00 zł + 2 460,00 zł w jednym przelewie 4.01.2027 r.
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/A", brutto="1230.00", vat="230.00")
    _zakup(conn, nr_ksef="KSEF-B", numer="FZ/B", brutto="2460.00", vat="460.00")
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-3690.00"), opis="Zapłata KSEF-A i KSEF-B", data_waluty="2027-01-04"
    )

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == ()
    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "2 faktur zakupu z numerem KSeF" in kandydat.powod
    assert "art. 108g" in kandydat.powod


def test_zakup_mpp_bez_vat_w_opisie_nie_jest_pewny_w_automacie(conn, tmp_path):
    """Faktura z P_18A = 1 i brutto 24 600,00 zł (powyżej progu) zapłacona zwykłym przelewem z numerem faktury
    w tytule, bez /VAT/. Automat nie uznaje dopasowania za pewne, więc znacznik MPP zostaje NULL i rozstrzyga
    człowiek (`bank rozstrzygnij`). Bez tego zapłata poszłaby do KPiR bez sankcji i bez kosztu do wyłączenia."""
    faktura = _zakup(
        conn, nr_ksef="KSEF-M", numer="FZ/MPP", sciezka=_xml(tmp_path, "mpp.xml", "1"), data="2027-01-04"
    )
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-24600.00"), opis="Przelew za FZ/MPP", data_waluty="2027-01-05"
    )

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == ()
    do_przejrzenia = [w for w in raport.do_przejrzenia if w.pozycja_id == pozycja_id]
    assert len(do_przejrzenia) == 1
    assert do_przejrzenia[0].kandydat is not None and do_przejrzenia[0].kandydat.faktura_id == faktura
    assert "opis wyciągu nie mówi, czy zapłacono w MPP" in do_przejrzenia[0].kandydat.powod
    wiersz = conn.execute(
        "SELECT faktura_zakupu_id, zaplata_mpp FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()
    assert wiersz[0] is None and wiersz[1] is None


def test_dostawca_zwolniony_bez_ostrzezenia_108g(conn):
    faktura = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/5", brutto="1230.00", vat="230.00")
    _status_dostawcy(conn, "Zwolniony")
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-1230.00"), opis="Przelew za FZ/5", data_waluty="2027-01-04"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None and kandydat.faktura_id == faktura
    assert "art. 108g" not in kandydat.powod


def test_dostawca_bez_statusu_ma_ostrzezenie_108g(conn):
    # Kontrola-zaprzeczenie: bez statusu w wykazie obowiązek zostaje.
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/6", brutto="1230.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-1230.00"), opis="Przelew za FZ/6", data_waluty="2027-01-04"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert "art. 108g" in kandydat.powod


def test_platnosc_31_12_2026_bez_ostrzezenia_wielu_faktur(conn):
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/A", brutto="1230.00", vat="230.00")
    _zakup(conn, nr_ksef="KSEF-B", numer="FZ/B", brutto="2460.00", vat="460.00")
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-1230.00"), opis="Zapłata KSEF-A i KSEF-B", data_waluty="2026-12-31"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert "art. 108g" not in kandydat.powod
    assert "faktur zakupu z numerem KSeF" not in kandydat.powod


def test_zakup_z_p18a_1_powyzej_15000_bez_uwagi_105a(conn, tmp_path):
    # Towar z załącznika nr 15 powyżej 15 000 zł (P_18A = 1) jest wyłączony z art. 105a ust. 1 przez ust. 3 pkt 5.
    _zakup(
        conn,
        nr_ksef="KSEF-C",
        numer="FZ/C",
        brutto="24600.00",
        vat="4000.00",
        sciezka=_xml(tmp_path, "c.xml", "1"),
    )
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-24600.00"), opis="Zapłata KSEF-C", data_waluty="2027-01-04"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert "art. 105a" not in kandydat.powod


def test_zakup_z_p18a_2_bez_mpp_dostaje_nieustalony_105a(conn, tmp_path):
    # Usługa 20 000 zł bez P_18A = 1 i bez MPP: program nie wie, czy to towar z zał. 15 czy usługa z zał. 16.
    _zakup(
        conn,
        nr_ksef="KSEF-C",
        numer="FZ/C",
        brutto="20000.00",
        vat="3000.00",
        sciezka=_xml(tmp_path, "c.xml", "2"),
    )
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-20000.00"), opis="Zapłata KSEF-C", data_waluty="2027-01-04"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert "art. 105a" in kandydat.powod
    assert "nieustalony" in kandydat.powod


def test_zakup_zaplacony_mpp_bez_uwagi_105a(conn, tmp_path):
    # Zapłata w MPP (ust. 3 pkt 6): podpole /VAT/ w opisie niesie kwotę VAT tej faktury.
    _zakup(
        conn,
        nr_ksef="KSEF-C",
        numer="FZ/C",
        brutto="20000.00",
        vat="3000.00",
        sciezka=_xml(tmp_path, "c.xml", "2"),
    )
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-20000.00"), opis="Zapłata KSEF-C /VAT/3000.00", data_waluty="2027-01-04"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert "art. 105a" not in kandydat.powod


# --- polecenie CLI `kontrahenci do-zaplaty` ---


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_do_zaplaty_podaje_komunikat_mpp_dla_p18a_1(repo, tmp_path, capsys):
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", sciezka=_xml(tmp_path, "a.xml", "1"))
    conn.close()

    kod = main(["--config", str(repo / "config.toml"), "kontrahenci", "do-zaplaty", "--data", "2027-01-04"])

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "komunikat MPP (art. 108a ust. 3 ustawy o VAT)" in wyjscie
    assert "kwota podatku 4600,00 zł" in wyjscie
    assert "kwota brutto 24600,00 zł" in wyjscie
    assert "numer KSeF KSEF-A" in wyjscie


# --- waluta obca: kwoty i próg w złotych (art. 108a ust. 1a i 3 ustawy o VAT) ---


def _zakup_w_euro(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    numer: str,
    netto: str,
    vat: str,
    brutto: str,
    kurs: str | None,
) -> int:
    """Zakup w EUR z P_18A = 1, wystawiony i wykonany 15.12.2026 (wtorek). Kurs PIT i kurs VAT pochodzą z tego
    samego dnia tabeli (14.12.2026), więc wystarczy `kurs_nbp`. `kurs=None` to brak kursu w bazie."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, data_wykonania, netto, vat, brutto, waluta,
            kurs_nbp, tabela_nbp, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca GmbH', '1122003017', ?, ?, ?, ?, ?, ?, ?, ?, 'EUR', ?, ?, ?, 'ok')
        """,
        (
            f"KSEF-{numer}", numer, _NIP, "2026-12-15", "2026-12-15", "2026-12-15", "2026-12-15",
            "2026-12-15", netto, vat, brutto, kurs, "114/A/NBP/2026" if kurs else None, _xml(tmp_path, f"{numer.replace('/', '_')}.xml", "1"),
        ),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def test_komunikat_mpp_w_euro_podaje_kwoty_w_zlotych(conn, tmp_path):
    # Netto 4 000,00 EUR, VAT 920,00 EUR, brutto 4 920,00 EUR, kurs 4,2000 (ręcznie):
    # VAT 920 × 4,2 = 3 864,00 zł; netto 4 000 × 4,2 = 16 800,00 zł; brutto 16 800 + 3 864 = 20 664,00 zł.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ/E1", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )

    komunikat = przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura, date(2027, 1, 4))

    assert komunikat is not None
    assert "kwota podatku 3864,00 zł" in komunikat
    assert "kwota brutto 20664,00 zł" in komunikat
    assert "920,00 zł" not in komunikat


def test_komunikat_mpp_w_euro_bez_kursu_odmawia(conn, tmp_path):
    # Bez kursu nie ma kwoty w złotych: komunikat z liczbą w euro podpisaną jako złote byłby błędem.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ/E2", netto="4000.00", vat="920.00", brutto="4920.00", kurs=None
    )

    with pytest.raises(BankError) as blad:
        przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura, date(2027, 1, 4))

    assert blad.value.kod == "bank.mpp_brak_kursu"


# --- przyczyna braku kwoty w złotych niesiona w `__cause__` (kod zostaje ten sam) ---


def test_kwoty_pln_brak_kursu_daje_kurs_w_przyczynie(conn, tmp_path):
    # 4 920,00 EUR, wykonanie i wystawienie 15.12.2026, bez kursu NBP: przyczyną jest kurs, nie XML.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ/P1", netto="4000.00", vat="920.00", brutto="4920.00", kurs=None
    )

    with pytest.raises(BankError) as blad:
        przelew_mpp.kwoty_pln_zakupu(conn, faktura)

    assert blad.value.kod == "bank.mpp_brak_kursu"
    assert isinstance(blad.value.__cause__, VatJpkError)
    assert not isinstance(blad.value.__cause__, ZakupXmlError)
    assert blad.value.__cause__.kod == "rejestr_vat.kurs_vat_brak"


def test_kwoty_pln_brak_pliku_xml_daje_xml_w_przyczynie(conn, tmp_path):
    # Kurs 4,2000 jest, ale wykonania nie ma w bazie, a pliku XML nie ma: dzień kursu VAT nie da się ustalić.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ/P2", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )
    conn.execute(
        "UPDATE faktura_zakupu SET data_wykonania = NULL, sciezka_xml = ? WHERE id = ?",
        (str(tmp_path / "brak.xml"), faktura),
    )
    conn.commit()

    with pytest.raises(BankError) as blad:
        przelew_mpp.kwoty_pln_zakupu(conn, faktura)

    assert blad.value.kod == "bank.mpp_brak_kursu"
    assert isinstance(blad.value.__cause__, ZakupXmlError)
    assert blad.value.__cause__.kod == "faktury.zakup_bez_xml"


def test_kwoty_pln_nieczytelny_p6_daje_xml_w_przyczynie(conn, tmp_path):
    # P_6 = "nie-data" nie jest datą: plik jest, ale nie niesie dnia wykonania, więc kurs VAT się nie ustala.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ/P3", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )
    sciezka = _xml(tmp_path, "FZ-P3-zla-data.xml", "1", p6="nie-data")
    conn.execute(
        "UPDATE faktura_zakupu SET data_wykonania = NULL, sciezka_xml = ? WHERE id = ?", (sciezka, faktura)
    )
    conn.commit()

    with pytest.raises(BankError) as blad:
        przelew_mpp.kwoty_pln_zakupu(conn, faktura)

    assert blad.value.kod == "bank.mpp_brak_kursu"
    assert isinstance(blad.value.__cause__, ZakupXmlError)
    assert blad.value.__cause__.kod == "faktury.zakup_xml_nieczytelny"


def test_kwoty_pln_nieznana_faktura_nie_udaje_braku_kursu(conn):
    # Brak wiersza to osobny kod, a nie `bank.mpp_brak_kursu`: dopasowanie nie przypisze mu tekstu o kursie.
    with pytest.raises(BankError) as blad:
        przelew_mpp.kwoty_pln_zakupu(conn, 999999)

    assert blad.value.kod == "bank.nieznana_faktura_zakupu"


def test_faktura_w_euro_przekracza_prog_w_zlotych(conn, tmp_path):
    # 3 700,00 EUR × 4,2000 = 15 540,00 zł: powyżej 15 000 zł, choć liczba 3 700 jest poniżej progu.
    # VAT 700 × 4,2 = 2 940,00 zł; netto 3 000 × 4,2 = 12 600,00 zł; suma 15 540,00 zł.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ/E3", netto="3000.00", vat="700.00", brutto="3700.00", kurs="4,2000"
    )

    lista = uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn, prog=Decimal("15000"))

    assert [f.faktura_zakupu_id for f in lista] == [faktura]


def test_licznik_bialej_listy_w_miesiacu_liczy_prog_w_zlotych(conn, tmp_path):
    # Ta sama faktura co wyżej: 3 700,00 EUR × 4,2000 = 15 540,00 zł, czyli w grudniu 2026 jedna faktura ponad próg.
    # Nie sprawdzona, więc (sprawdzone, ostrzeżenie, niesprawdzone) = (0, 0, 1).
    _zakup_w_euro(conn, tmp_path, numer="FZ/E5", netto="3000.00", vat="700.00", brutto="3700.00", kurs="4,2000")

    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-12") == (0, 0, 1)


def test_faktura_w_euro_bez_kursu_zostaje_na_liscie_sprawdzenia(conn, tmp_path):
    # Bez kursu nie wiadomo, czy próg przekroczono, więc faktura zostaje na liście, zamiast zniknąć jako niska.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ/E4", netto="8.00", vat="2.00", brutto="10.00", kurs=None
    )

    lista = uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn, prog=Decimal("15000"))

    assert [f.faktura_zakupu_id for f in lista] == [faktura]


def test_komunikat_kosztu_w_euro_liczy_prog_w_zlotych(conn, tmp_path):
    # Netto 4 000,00 EUR, VAT 920,00 EUR, brutto 4 920,00 EUR, kurs 4,2000 (ręcznie): brutto 4 920 × 4,2 = 20 664,00 zł,
    # ponad próg 15 000 zł. Komunikat kosztu nie może porównać 4 920 EUR z progiem w złotych (R018#5).
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ/E6", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )

    komunikat = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")

    assert "nie przekracza" not in komunikat.tekst
    # Brak wpisu w rejestrze VAT: próg jest przekroczony, ale części kosztowej program nie zna.
    assert "Faktura wystawiona przed 1.01.2027" in komunikat.tekst
    assert "Nie wiadomo, jaka część faktury wchodzi do kosztów" in komunikat.tekst


def test_komunikat_kosztu_w_euro_bez_kursu_zglasza_brak(conn, tmp_path):
    # Bez kursu NBP nie wiadomo, czy 4 920 EUR przekracza 15 000 zł: komunikat zgłasza brak, bez wyłączenia.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ/E7", netto="4000.00", vat="920.00", brutto="4920.00", kurs=None
    )

    komunikat = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")

    assert komunikat.tekst.startswith("Nie ustalono kosztu")
    assert "bez kursu NBP" in komunikat.tekst
    assert komunikat.wylaczenia == ()
