"""Testy `bank.rozrachunki` — nieopłacone faktury z liczbą dni po
terminie oraz wpłaty bez przypisanej faktury. Termin płatności raport
czyta z dokumentu faktury (XML FA(3)), więc testowe faktury dostają
stub XML z (albo bez) elementu `Platnosc/TerminPlatnosci/Termin`."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import model as bank_model
from eliczydlo.bank import rozrachunki
from eliczydlo.bledy import BankError
from eliczydlo.core import db
from eliczydlo.uslugi import prognoza_gotowki
from tests.conftest import NIP_TESTOWY
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _faktura_i_korekta

_SZABLON_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
    '<Fa id="FA">{platnosc}</Fa></Faktura>'
)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    # Rachunek własny "PL0" w PLN: dopasowanie porownuje kwoty tylko w walucie rachunku.
    polaczenie.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL0', NULL, 'PLN', 'recznie', 1, 0)"
    )
    polaczenie.commit()
    yield polaczenie
    polaczenie.close()


def _dodaj_pozycje(conn, **nadpisania) -> int:
    domyslne = dict(
        rachunek_wlasny="PL0",
        data_waluty="2026-09-05",
        kwota=Decimal("1230.00"),
        opis="",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    domyslne.update(nadpisania)
    pozycja = bank_model.PozycjaWyciagu(**domyslne)
    raport = bank_model.importuj(conn, [pozycja])
    return raport.zaimportowane[0]


def _dopisz_xml(conn, katalog: Path, numer: str, termin: str | None) -> Path:
    """Dopisuje fakturze z bazy plik XML z (albo bez) terminem płatności —
    tyle, ile raport rozrachunków z tego pliku czyta."""
    id_faktury, sciezka_baza = conn.execute(
        "SELECT id, sciezka_xml FROM faktura_sprzedazy WHERE numer = ?", (numer,)
    ).fetchone()
    if sciezka_baza is not None:
        raise AssertionError(f"{numer} ma już XML: {sciezka_baza}")
    platnosc = (
        "<Platnosc><TerminPlatnosci>"
        f"<Termin>{termin}</Termin></TerminPlatnosci></Platnosc>"
        if termin is not None
        else ""
    )
    sciezka = katalog / f"{numer.replace('/', '_')}.xml"
    sciezka.write_bytes(_SZABLON_XML.format(platnosc=platnosc).encode("utf-8"))
    conn.execute(
        "UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?",
        (str(sciezka), id_faktury),
    )
    conn.commit()
    return sciezka


def test_faktura_bez_wplaty_jest_nieoplacona_z_dniami_po_terminie(conn, tmp_path):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    # Termin z faktury (XML), nie z uniformowej liczby dni od wystawienia:
    # 2026-09-15 przy dniu kontrolnym 2026-09-30 to 15 dni po terminie.
    _dopisz_xml(conn, tmp_path, "FV/2026/1", "2026-09-15")

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))

    assert len(raport.nieoplacone_faktury) == 1
    f = raport.nieoplacone_faktury[0]
    assert f.numer == "FV/2026/1"
    assert f.termin_platnosci == date(2026, 9, 15)
    assert f.dni_po_terminie == 15
    assert f.powod_bez_terminu is None


def test_faktura_przed_terminem_ma_ujemna_liczbe_dni(conn, tmp_path):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-25", pozycje=(("23", "1000.00", "230.00"),))
    _dopisz_xml(conn, tmp_path, "FV/2026/1", "2026-10-08")

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    f = raport.nieoplacone_faktury[0]
    assert f.dni_po_terminie == -8


def test_faktura_bez_terminu_w_xml_nie_dostaje_dni_i_nie_ma_domyslnych_14(conn, tmp_path):
    """Faktura bez elementu TerminPlatnosci zostaje BEZ TERMINU z powodem
    i BEZ liczby dni: uniformowe 14 dni od wystawienia to zgadywanie
    (reguła twarda 5), nie obliczenie."""
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dopisz_xml(conn, tmp_path, "FV/2026/1", termin=None)

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    f = raport.nieoplacone_faktury[0]
    assert f.termin_platnosci is None
    assert f.dni_po_terminie is None
    assert f.powod_bez_terminu == "faktura nie ma elementu TerminPlatnosci w XML"


def test_faktura_bez_pliku_xml_ma_powod_bez_terminu(conn):
    """Ścieżka XML zapisana w bazie, ale pliku nie ma na dysku: pozycja
    zostaje na liście jako BEZ TERMINU z powodem, raport się nie wywala
    i niczego nie zgaduje."""
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    conn.execute(
        "UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE numer = ?",
        ("/nie/ma/takiego/FV_2026_1.xml", "FV/2026/1"),
    )
    conn.commit()

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    f = raport.nieoplacone_faktury[0]
    assert f.termin_platnosci is None
    assert f.dni_po_terminie is None
    assert "nie istnieje" in f.powod_bez_terminu


def test_faktura_bez_sciezki_xml_ma_powod_bez_terminu(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    f = raport.nieoplacone_faktury[0]
    assert f.termin_platnosci is None
    assert "nie ma zapisanego XML" in f.powod_bez_terminu


def test_sformatuj_tekstowo_pisze_bez_terminu_z_powodem(conn, tmp_path):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dopisz_xml(conn, tmp_path, "FV/2026/1", termin=None)

    tekst = rozrachunki.sformatuj_tekstowo(
        rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    )
    assert "BEZ TERMINU" in tekst
    assert "TerminPlatnosci" in tekst
    assert "termin za" not in tekst.split("Nieopłacone")[1].split("Wpłaty")[0]


def test_faktura_oplacona_znika_z_listy_po_dopasowaniu(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    dop.dopasuj_wszystkie(conn)

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.nieoplacone_faktury == ()


def test_faktura_robocza_nie_wchodzi_do_raportu(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", status="robocza", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.nieoplacone_faktury == ()


def test_wplata_bez_faktury_wymieniona_w_raporcie(conn):
    _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="wplata bez tytulu", data_waluty="2026-09-10")

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert len(raport.wplaty_bez_faktury) == 1
    assert raport.wplaty_bez_faktury[0].kwota == Decimal("500.00")


def test_wyplaty_ujemne_nie_liczą_się_jako_wplaty_bez_faktury(conn):
    _dodaj_pozycje(conn, kwota=Decimal("-500.00"), opis="oplata")
    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.wplaty_bez_faktury == ()


def _faktura_zakupu_testowa(conn, *, nr: str) -> int:
    """Faktura zakupu 100,00 zł od dostawcy o fikcyjnym NIP-ie; wiersz, do którego da się przypiąć wpływ."""
    kursor = conn.execute(
        "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip, "
        "data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, "
        "waluta, sciezka_xml) VALUES (?, ?, '1234563218', 'Dostawca Testowy', ?, '2026-09-01', '2026-09-01', "
        "'2026-09-01', '2026-09-01', '100.00', '0', '100.00', 'PLN', 'x.xml')",
        (nr, f"FZ/{nr}", NIP_TESTOWY),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def test_wplata_przypisana_do_faktury_zakupu_nie_jest_bez_faktury(conn):
    """Zwrot 100,00 zł od dostawcy przypisany do faktury zakupu (`wyciag_pozycja.faktura_zakupu_id`)
    nie jest wpłatą bez faktury. Ręcznie: 100,00 > 0 i data waluty 10.09 <= 30.09, więc bez
    przypisania pozycja stałaby na liście.

    MUTACJA-DOWOD: usunięcie warunku `faktura_zakupu_id IS NULL` z zapytania czerwieni test."""
    faktura = _faktura_zakupu_testowa(conn, nr="KZ/1")
    zwrot = _dodaj_pozycje(conn, kwota=Decimal("100.00"), opis="zwrot od dostawcy", data_waluty="2026-09-10")
    conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = ? WHERE id = ?", (faktura, zwrot))
    conn.commit()

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.wplaty_bez_faktury == ()


def test_wplata_rozdzielona_na_zakup_nie_jest_bez_faktury(conn):
    """To samo 100,00 zł, ale przydzielone rozdziałem zakupu (`wyciag_pozycja_przypisanie_zakup`),
    a nie przypisane wprost. Bez tego warunku pozycja wraca na listę wpłat bez faktury.

    MUTACJA-DOWOD: usunięcie warunku `NOT IN (... wyciag_pozycja_przypisanie_zakup)` czerwieni test."""
    faktura = _faktura_zakupu_testowa(conn, nr="KZ/2")
    zwrot = _dodaj_pozycje(conn, kwota=Decimal("100.00"), opis="zwrot od dostawcy", data_waluty="2026-09-10")
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie_zakup (pozycja_id, faktura_zakupu_id, kwota_grosze) "
        "VALUES (?, ?, 10000)",
        (zwrot, faktura),
    )
    conn.commit()

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.wplaty_bez_faktury == ()


def test_raport_na_dzien_nie_widzi_faktur_ani_wplat_z_pozniejszych_dat(conn):
    """Dzień kontrolny 30.09.2026 uruchomiony w grudniu. Faktura z 1.09 zapłacona 5.11 jest na
    30.09 nieopłacona: 1000,00 + 230,00 = 1230,00 zł. Faktura z 1.12 nie wchodzi, a wpłata z 3.12
    nie wchodzi na listę wpłat bez faktury."""
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-12-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1", data_waluty="2026-11-05")
    _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="wplata bez tytulu", data_waluty="2026-12-03")
    dop.dopasuj_wszystkie(conn)

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))

    assert [(f.numer, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [
        ("FV/2026/1", Decimal("1230.00"))
    ]
    assert raport.wplaty_bez_faktury == ()


def test_wplata_bez_faktury_niesie_walute_rachunku(conn):
    """Wpływ 1000 EUR na rachunek w EUR wychodzi jako EUR, a nie „zł”. Rachunek spoza kartoteki
    to „waluta nieznana”, nie złotówki."""
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'EU0', NULL, 'EUR', 'recznie', 1, 0)"
    )
    conn.commit()
    _dodaj_pozycje(conn, rachunek_wlasny="EU0", kwota=Decimal("1000.00"), opis="wplyw EUR")
    _dodaj_pozycje(
        conn, rachunek_wlasny="XX0", kwota=Decimal("200.00"), opis="rachunek spoza kartoteki",
        data_waluty="2026-09-06",
    )

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))

    assert [(w.kwota, w.waluta) for w in raport.wplaty_bez_faktury] == [
        (Decimal("1000.00"), "EUR"),
        (Decimal("200.00"), None),
    ]
    tekst = rozrachunki.sformatuj_tekstowo(raport)
    assert "1000.00 EUR" in tekst
    assert "waluta nieznana" in tekst


def test_wplata_dopasowana_znika_z_listy_wplat_bez_faktury(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    dop.dopasuj_wszystkie(conn)

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.wplaty_bez_faktury == ()


def test_sformatuj_tekstowo_zawiera_kluczowe_dane(conn, tmp_path):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dopisz_xml(conn, tmp_path, "FV/2026/1", "2026-09-15")
    _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="wplata bez tytulu")

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    tekst = rozrachunki.sformatuj_tekstowo(raport)
    assert "FV/2026/1" in tekst
    assert "termin 2026-09-15" in tekst
    assert "500.00" in tekst
    assert "2026-09-30" in tekst


def test_korekta_bez_platnosci_wchodzi_w_naleznosc_faktury(conn, tmp_path):
    """Korekta bez własnej płatności nie jest osobną pozycją: liczy się w należności faktury,
    którą koryguje, z terminem faktury. Ręcznie: 738,00 + 369,00 = 1107,00 zl."""
    _faktura_i_korekta(conn)
    _dopisz_xml(conn, tmp_path, "FV/2026/2", "2026-10-17")
    _dopisz_xml(conn, tmp_path, "FK/2026/1", "2026-11-02")

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 10, 20))

    assert [(f.numer, f.brutto, f.do_zaplaty, f.termin_platnosci) for f in raport.nieoplacone_faktury] == [
        ("FV/2026/2", Decimal("738.00"), Decimal("1107.00"), date(2026, 10, 17)),
    ]


def test_korekta_zerujaca_fakture_nie_daje_naleznosci(conn):
    """FV 1230,00 i korekta do zera (-1230,00), obie z terminem: nic nie zostało do zapłaty, więc raport jest pusty.
    Przed poprawką korekta wpada jako -1230,00 w oknie, a faktura jako 1230,00 pełnej kwoty."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", data="2026-09-03", pozycje=(("23", "-1000.00", "-230.00"),), koryguje=faktura_id
    )

    assert rozrachunki.zbuduj_raport(conn, date(2026, 9, 30)).nieoplacone_faktury == ()


def test_korekta_czesciowa_pomniejsza_naleznosc_faktury(conn):
    """FV 1230,00 i korekta -123,00 bez płatności: jedna należność 1107,00 (1230,00 - 123,00), bez osobnej pozycji korekty."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", data="2026-09-03", pozycje=(("23", "-100.00", "-23.00"),), koryguje=faktura_id
    )

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert [(f.numer, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [("FV/2026/1", Decimal("1107.00"))]


def test_wplata_za_korekte_numerem_fk_zdejmuje_tylko_korekte(conn, tmp_path):
    _faktura_i_korekta(conn)
    _dopisz_xml(conn, tmp_path, "FV/2026/2", "2026-10-17")
    _dopisz_xml(conn, tmp_path, "FK/2026/1", "2026-11-02")
    _dodaj_pozycje(conn, kwota=Decimal("369.00"), opis="Doplata FK/2026/1", data_waluty="2026-10-20")
    raport_dop = dop.dopasuj_wszystkie(conn)
    assert len(raport_dop.dopasowane_automatycznie) == 1

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 10, 20))
    assert [f.numer for f in raport.nieoplacone_faktury] == ["FV/2026/2"]
    assert raport.wplaty_bez_faktury == ()


def test_termin_z_kolumny_faktury_nie_czyta_xml(conn, monkeypatch):
    """Dwie nieopłacone faktury sprzedaży. Pierwsza ma `termin_platnosci` 2026-12-01 w kolumnie, druga NULL, więc XML
    czytany jest tylko dla drugiej: jedno wywołanie `termin_platnosci_z_xml`. Przed poprawką czytano oba (dwa wywołania)."""
    from eliczydlo.faktury import odtworz as faktury_odtworz

    z_kolumna = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/91", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),)
    )
    conn.execute("UPDATE faktura_sprzedazy SET termin_platnosci = '2026-12-01' WHERE id = ?", (z_kolumna,))
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/92", data="2026-09-02", pozycje=(("23", "500.00", "115.00"),))
    conn.commit()

    wywolania: list[int] = []
    prawdziwa = faktury_odtworz.termin_platnosci_z_xml

    def liczona(conn_, faktura_id):
        wywolania.append(faktura_id)
        return prawdziwa(conn_, faktura_id)

    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", liczona)
    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))

    assert len(wywolania) == 1
    assert {f.numer: f.termin_platnosci for f in raport.nieoplacone_faktury}["FV/2026/91"] == date(2026, 12, 1)


def test_korekta_z_reczna_zaplata_nie_wchodzi_do_naleznosci_faktury(conn):
    """Faktura kasowa FV 1230,00 zł (1000,00 netto + 230,00 VAT) i jej korekta +123,00 zł (100,00 + 23,00), obie
    opłacone ręcznie w ewidencji VAT kasowego: 1230,00 zł i 123,00 zł. Korekta ma własną zapłatę, więc nie wchodzi do
    należności faktury pierwotnej: 1230,00 - 1230,00 = 0,00 zł, a korekta 123,00 - 123,00 = 0,00 zł. Raport nie pokazuje
    żadnej z nich. Przed poprawką należność pierwotnej wynosiła 1230,00 + 123,00 = 1353,00 zł, więc zostawało 123,00 zł."""
    fv_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/31", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    fk_id = _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/31", data="2026-09-05", pozycje=(("23", "100.00", "23.00"),), koryguje=fv_id
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) VALUES (?, '2026-09-10', '1230.00')",
        (fv_id,),
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) VALUES (?, '2026-09-12', '123.00')",
        (fk_id,),
    )
    conn.commit()

    assert rozrachunki.zbuduj_raport(conn, date(2026, 9, 30)).nieoplacone_faktury == ()


def test_reczna_zaplata_kasowa_pomniejsza_naleznosc_raz(conn):
    """Faktura sprzedaży 1230,00 zł (1000,00 netto + 230,00 VAT) na metodzie kasowej. Ręczna zapłata 300,00 zł z
    ewidencji VAT kasowego zostawia 1230,00 - 300,00 = 930,00 zł do zapłaty, a `_reszta_przed_platnoscia` też 930,00 zł,
    nie 630,00 zł (wcześniej zapłata odejmowała się dwa razy). Przed poprawką raport pokazywał całe 1230,00 zł,
    bo nałeżność nie czytała ewidencji. Druga zapłata 930,00 zł zamyka fakturę: raport jest pusty."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/9", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) VALUES (?, '2026-09-10', '300.00')",
        (faktura_id,),
    )
    conn.commit()

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert [(f.numer, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [("FV/2026/9", Decimal("930.00"))]
    assert dop._reszta_przed_platnoscia(conn, "sprzedaz", faktura_id, date(2026, 9, 30)) == Decimal("930.00")

    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) VALUES (?, '2026-09-20', '930.00')",
        (faktura_id,),
    )
    conn.commit()
    assert rozrachunki.zbuduj_raport(conn, date(2026, 9, 30)).nieoplacone_faktury == ()


def test_wplata_czesciowa_zostawia_reszte_do_zaplaty(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    pierwsza = _dodaj_pozycje(conn, kwota=Decimal("300.00"), opis="rata")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="sprzedaz")
    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert [(f.numer, f.brutto, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [
        ("FV/2026/1", Decimal("1230.00"), Decimal("930.00"))
    ]
    assert "930.00 zł (reszta z 1230.00)" in rozrachunki.sformatuj_tekstowo(raport)

    druga = _dodaj_pozycje(conn, kwota=Decimal("930.00"), opis="reszta", data_waluty="2026-09-20")
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="sprzedaz")
    assert rozrachunki.zbuduj_raport(conn, date(2026, 9, 30)).nieoplacone_faktury == ()


def test_wplata_za_fakture_z_korekta_zamyka_oba_dokumenty(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", data="2026-09-03", pozycje=(("23", "-100.00", "-23.00"),), koryguje=faktura_id
    )
    pozycja = _dodaj_pozycje(conn, kwota=Decimal("1107.00"), opis="za fakture po korekcie")
    dop.zatwierdz_dopasowanie(conn, pozycja, faktura_id=faktura_id, typ="sprzedaz")
    # FV 1230,00 + FK -123,00 = należność 1107,00, a wpłata 1107,00 zamyka obie. FK nie zostaje na liście.
    assert rozrachunki.zbuduj_raport(conn, date(2026, 9, 30)).nieoplacone_faktury == ()


def test_nadplata_po_korekcie_zmniejszajacej_pokazuje_kwote_do_zwrotu(conn):
    """FV 1000,00 zł, wpłata 900,00 zł, korekta -300,00 zł: nabywcy należy się 200,00 zł.
    Ręcznie: 1000 - 300 = 700, 700 - 900 = -200, czyli do zwrotu 200,00. Korekty nie ma na liście osobno."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("0 WDT", "1000.00", "0.00"),)
    )
    pozycja = _dodaj_pozycje(conn, kwota=Decimal("900.00"), opis="rata")
    dop.zatwierdz_dopasowanie(conn, pozycja, faktura_id=faktura_id, typ="sprzedaz")
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", data="2026-09-03", pozycje=(("0 WDT", "-300.00", "0.00"),), koryguje=faktura_id
    )

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))

    assert [(f.numer, f.brutto, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [
        ("FV/2026/1", Decimal("1000.00"), Decimal("-200.00"))
    ]
    assert "200.00 zł do zwrotu" in rozrachunki.sformatuj_tekstowo(raport)


def test_nadplata_po_korekcie_idzie_do_prognozy_jako_kwota_do_zwrotu(conn):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("0 WDT", "1000.00", "0.00"),)
    )
    pozycja = _dodaj_pozycje(conn, kwota=Decimal("900.00"), opis="rata")
    dop.zatwierdz_dopasowanie(conn, pozycja, faktura_id=faktura_id, typ="sprzedaz")
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", data="2026-09-03", pozycje=(("0 WDT", "-300.00", "0.00"),), koryguje=faktura_id
    )

    # Ta sama kwota co w raporcie: prognoza czyta `zbuduj_raport`, a nie drugie zapytanie. Ręcznie: -200,00.
    naleznosci = prognoza_gotowki._naleznosci_prognozy(conn, date(2026, 9, 30))

    assert [(n.numer, n.brutto) for n in naleznosci] == [("FV/2026/1", Decimal("-200.00"))]


def test_korekta_walutowa_po_zaplacie_w_innej_walucie_zostaje_osobna_pozycja(conn):
    """FV 1000 EUR zapłacona na rachunek w PLN bez kwoty w walucie faktury nie jest rozliczona w tej walucie:
    faktura zostaje w swojej kwocie 1000 EUR z uwagą, a korekta +200 EUR nie jest w jej należności i stoi
    na liście jako 200 EUR."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("0 WDT", "1000.00", "0.00"),), waluta="EUR"
    )
    pozycja = _dodaj_pozycje(conn, kwota=Decimal("1000.00"), opis="wplata na konto PLN")
    conn.execute("UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ? WHERE id = ?", (faktura_id, pozycja))
    conn.commit()
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", data="2026-09-03", pozycje=(("0 WDT", "200.00", "0.00"),),
        koryguje=faktura_id, waluta="EUR",
    )

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))

    assert [(f.numer, f.do_zaplaty, f.waluta) for f in raport.nieoplacone_faktury] == [
        ("FV/2026/1", Decimal("1000.00"), "EUR"),
        ("FK/2026/1", Decimal("200.00"), "EUR"),
    ]
    assert raport.nieoplacone_faktury[0].uwaga_pokrycia is not None


def test_wplata_czesciowa_za_fakture_z_korekta_nie_liczy_korekty_drugi_raz(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", data="2026-09-03", pozycje=(("23", "-100.00", "-23.00"),), koryguje=faktura_id
    )
    pozycja = _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="rata za fakture po korekcie")
    dop.zatwierdz_dopasowanie(conn, pozycja, faktura_id=faktura_id, typ="sprzedaz")
    # Należność 1230,00 - 123,00 = 1107,00, po wpłacie 500,00 zostaje 607,00. Korekta nie jest
    # osobną pozycją ze swoimi -123,00, bo już jest w należności FV.
    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert [(f.numer, f.brutto, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [
        ("FV/2026/1", Decimal("1230.00"), Decimal("607.00"))
    ]


def test_wplata_rozdzielona_zamyka_dwie_faktury_i_nie_zostaje_bez_faktury(conn):
    """Wpłata 1330,00 zł rozdzielona: 1230,00 zł na FV/2026/1 (brutto 1230,00) i 100,00 zł na FV/2026/2 (brutto
    100,00). Ręcznie: 1230,00 + 100,00 = 1330,00. Obie faktury zamknięte, wpłata nie trafia do "bez faktury"."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    fv2 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-09-02", pozycje=(("23", "81.30", "18.70"),))
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1330.00"), opis="przelew za dwie faktury")

    dop.rozdziel_wplate(conn, wplata, przydzialy=[(fv1, Decimal("1230.00")), (fv2, Decimal("100.00"))])

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.nieoplacone_faktury == ()
    assert raport.wplaty_bez_faktury == ()


def test_wplata_rozdzielona_liczy_korekte_w_naleznosci_faktury(conn):
    """FV/2026/1 brutto 1230,00 z korektą FK -123,00 bez płatności: należność 1107,00. Wpłata 1207,00 rozdzielona:
    1107,00 na FV/2026/1 i 100,00 na FV/2026/2. Ręcznie: 1107,00 + 100,00 = 1207,00. Raport pusty."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", data="2026-09-03", pozycje=(("23", "-100.00", "-23.00"),), koryguje=fv1
    )
    fv2 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-09-02", pozycje=(("23", "81.30", "18.70"),))
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1207.00"), opis="przelew po korekcie")

    dop.rozdziel_wplate(conn, wplata, przydzialy=[(fv1, Decimal("1107.00")), (fv2, Decimal("100.00"))])

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert raport.nieoplacone_faktury == ()
    assert raport.wplaty_bez_faktury == ()


def test_rozdzial_odmawia_gdy_przydzialy_nie_daja_kwoty_wplaty(conn):
    """1230,00 + 90,00 = 1320,00, a wpłata to 1330,00: reszty 10,00 zł program nie przypisuje sam. Odmowa i nic
    nie zapisane."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    fv2 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-09-02", pozycje=(("23", "73.17", "16.83"),))
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1330.00"), opis="przelew za dwie faktury")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_wplate(conn, wplata, przydzialy=[(fv1, Decimal("1230.00")), (fv2, Decimal("90.00"))])

    assert blad.value.kod == "bank.rozdzial_suma"
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie").fetchone()[0] == 0


def test_rozdzial_odmawia_faktury_juz_oplaconej(conn):
    """FV/2026/1 (1230,00 zł) opłacona w całości pozycją 1230,00 zł. Drugi przydział 100,00 zł na tę samą fakturę jest odmową."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    zaplata = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="pelna zaplata FV1")
    dop.zatwierdz_dopasowanie(conn, zaplata, faktura_id=fv1, typ="sprzedaz")
    wplata = _dodaj_pozycje(conn, kwota=Decimal("100.00"), opis="druga wplata")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_wplate(conn, wplata, przydzialy=[(fv1, Decimal("100.00"))])

    assert blad.value.kod == "bank.faktura_juz_oplacona"


def test_baza_odmawia_przydzialu_ponad_kwote_wplaty(conn):
    """Wpłata 1330,00 zł (133000 gr). Przydział 140000 gr (1400,00 zł) przekracza ją: trigger odmawia już na wstawieniu."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1330.00"), opis="przelew")

    with pytest.raises(sqlite3.DatabaseError, match="przekraczają"):
        conn.execute(
            "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, ?)",
            (wplata, fv1, 140000),
        )


def test_cofniecie_rozdzielonej_wplaty_przywraca_obie_faktury(conn):
    """Wpłata 1330,00 zł rozdzielona na 1230,00 zł (FV/2026/1) i 100,00 zł (FV/2026/2), potem cofnięta: obie faktury
    znowu nieopłacone w pełnej kwocie, a wpłata 1330,00 zł wraca do wpłat bez faktury."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    fv2 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-09-02", pozycje=(("23", "81.30", "18.70"),))
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1330.00"), opis="przelew za dwie faktury")
    dop.rozdziel_wplate(conn, wplata, przydzialy=[(fv1, Decimal("1230.00")), (fv2, Decimal("100.00"))])

    dop.cofnij_przypisanie(conn, wplata)

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))
    assert [(f.numer, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [
        ("FV/2026/1", Decimal("1230.00")),
        ("FV/2026/2", Decimal("100.00")),
    ]
    assert [(w.pozycja_id, w.kwota) for w in raport.wplaty_bez_faktury] == [(wplata, Decimal("1330.00"))]


def test_faktura_nadplacona_przydzialem_stoi_jako_kwota_do_zwrotu(conn):
    """FV/2026/1 brutto 1230,00 zł, korekta FK/2026/1 brutto -123,00 zł, wpłata 1230,00 zł rozdzielona
    przydziałem 1230,00 zł na FV/2026/1, bez żadnej wpłaty bezpośrednio z wyciągu.
    Należność po korekcie: 1230,00 - 123,00 = 1107,00 zł. Pokryte: 1230,00 zł. Reszta: 1107,00 - 1230,00 = -123,00 zł,
    to nadpłata: przydział liczy się jak wpłata bezpośrednia, więc na liście stoi FV/2026/1 z kwotą 123,00 zł do
    zwrotu, a korekta wchodzi w tę kwotę i nie jest osobną pozycją."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", data="2026-09-03", koryguje=fv1, pozycje=(("23", "-100.00", "-23.00"),)
    )
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="zapłata rozdzielona")
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, 123000)",
        (wplata, fv1),
    )
    conn.commit()

    raport = rozrachunki.zbuduj_raport(conn, date(2026, 9, 30))

    assert [(f.numer, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [("FV/2026/1", Decimal("-123.00"))]
