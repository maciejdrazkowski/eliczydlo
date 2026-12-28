"""Waluty i zbiór faktur w przeglądzie kontrahentów (`uslugi.kontrahenci`, `kontrahenci.bialalista`).

Dane fikcyjne. Sumę zapłat faktury program liczy w walucie faktury: zapłata z rachunku w tej walucie wchodzi wprost,
zapłata z rachunku w złotych tylko z wierszem różnicy kursowej (kwota w walucie faktury), a gotówka tylko przy fakturze
w złotych. Bez tego nie wiadomo, ile zapłacono. Koszt i odmowa nadpłaty gotówką liczą się w złotych. Konta w kartotece
mają znaną walutę, bo program nie zgaduje waluty rachunku. Wartości policzone ręcznie: 4 000 EUR po kursie 4,0000 to
16 000 zł, 1 000 EUR to 4 000 zł.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bank import dopasowanie as bank_dopasowanie
from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kontrahenci.bialalista import Platnosc, komunikat_kosztu
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_RACHUNEK_PLN = "PL27114020040000300201355387"
_RACHUNEK_EUR = "DE89370400440532013000"
_RACHUNEK_USD = "GB82WEST12345698765432"
_RACHUNEK_SPOZA = "10203040506070809010111213"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    for iban, waluta in ((_RACHUNEK_PLN, "PLN"), (_RACHUNEK_EUR, "EUR"), (_RACHUNEK_USD, "USD")):
        polaczenie.execute(
            "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
            "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', ?, 'Firma testowa', ?, NULL, ?, 'recznie', 1, 0)",
            (NIP_TESTOWY, iban, waluta),
        )
    polaczenie.commit()
    # Różnica kursowa z `zatwierdz_dopasowanie` księguje się w KPiR, więc rok musi mieć remanent.
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    yield polaczenie
    polaczenie.close()


def _katalog_bazy(conn) -> Path:
    return Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent


def _xml_zakupu(conn, numer: str) -> str:
    """Fikcyjny plik FA(3) zakupu obok bazy testowej. P_18A = 2 (zwykły przelew), więc zapłata nie pyta o MPP,
    a kwoty w złotych idą z kursu faktury. Brak pliku przy zapłacie to osobny przypadek, nie domyślny."""
    sciezka = _katalog_bazy(conn) / f"{numer.replace('/', '-')}.xml"
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
        "<Fa><Adnotacje><P_18A>2</P_18A></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _faktura_w_walucie(conn, numer: str, waluta: str, brutto: str, kurs_nbp: str | None) -> int:
    """Faktura zakupu z KSeF w `waluta` (brutto = netto, VAT zero) z kursem NBP z faktury albo bez kursu. Data
    wykonania jest w bazie, jak przy każdej fakturze pobranej dziś: bez niej kurs VAT wymagałby pliku XML."""
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
             data_wystawienia, data_wykonania, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
             waluta, netto, vat, brutto, kurs_nbp, sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', '1122003017', '2026-12-01', '2026-12-01', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z', ?, ?, '0.00', ?, ?, ?, 'hash', 'ok')
        """,
        (f"KSEF-{numer}", numer, _NIP_DOSTAWCY, waluta, brutto, brutto, kurs_nbp, _xml_zakupu(conn, numer)),
    )
    conn.commit()
    return int(kursor.lastrowid)


def _zasiej_zaplate(conn, faktura: int, kwota: str, dzien: str, rachunek_wlasny: str, hash_: str) -> None:
    """Obciążenie z wyciągu rachunku `rachunek_wlasny`, przypięte do faktury; data zlecenia równa dacie waluty."""
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, kontrahent_rachunek, faktura_zakupu_id, pewnosc_dopasowania, data_zlecenia) "
        "VALUES (?, ?, ?, 'Zapłata FZ', 'wyciag.csv', 'csv', ?, ?, ?, 'pewne', ?)",
        (rachunek_wlasny, dzien, f"-{kwota}", hash_, _RACHUNEK_SPOZA, faktura, dzien),
    )
    conn.commit()


def _zasiej_odmowe_wykazu(conn, dzien: str) -> None:
    """Wykaz tego dnia odmówił przypisania rachunku spoza wykazu (`przypisany` 0). Odmowa to sprawdzenie, a nie brak wiersza."""
    conn.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany, "
        "request_id) VALUES (?, ?, ?, ?, 0, 'MF-TEST-W-ODMOWA')",
        (_NIP_DOSTAWCY, _RACHUNEK_SPOZA, _RACHUNEK_SPOZA, dzien),
    )
    conn.commit()


def _gotowka(conn, faktura: int, kwota: str, dzien: str = "2026-12-16") -> None:
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        data=date.fromisoformat(dzien),
        kwota_tekst=kwota,
        kontekst=kontekst_testowy("zaplata gotowka waluty"),
    )


def _pozycja_listy(conn, faktura: int):
    return {p.faktura.faktura_zakupu_id: p for p in uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))}[faktura]


def test_zaplata_w_calosci_z_rachunku_eur_nic_nie_zostaje_do_zaplaty(conn):
    """4 000 EUR po kursie 4,0000 to 16 000 zł. Pełna zapłata z rachunku EUR zamyka fakturę: nic do zapłaty,
    więc żadnego tytułu i żadnej kwoty do dopłacenia; gotówka ponad zero to odmowa."""
    faktura = _faktura_w_walucie(conn, "FZ/W-1", "EUR", "4000.00", "4,0000")
    _zasiej_zaplate(conn, faktura, "4000.00", "2026-12-15", _RACHUNEK_EUR, "h-w1")

    pozycja = _pozycja_listy(conn, faktura)
    assert pozycja.zaplacona
    assert pozycja.tytul_przelewu is None
    assert pozycja.komunikat_mpp == "Faktura jest już zapłacona: nie rób drugiego przelewu."

    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "0.01")
    assert blad.value.kod == "zaplata.nadplata"


def test_zaplata_czesciowa_z_rachunku_eur_zostawia_3000_eur(conn):
    """1 000 EUR z rachunku EUR za fakturę 4 000 EUR: zostaje 3 000 EUR. Gotówka jest w złotych, więc po zapisaniu
    12 000 zł program nie zna kwoty w euro i nie orzeka, czy faktura jest zapłacona. W złotych po kursie faktury
    (4 000 + 12 000 = 16 000) faktura jest pokryta, więc kolejna gotówka to odmowa."""
    faktura = _faktura_w_walucie(conn, "FZ/W-2", "EUR", "4000.00", "4,0000")
    _zasiej_zaplate(conn, faktura, "1000.00", "2026-12-15", _RACHUNEK_EUR, "h-w2")

    pozycja = _pozycja_listy(conn, faktura)
    assert not pozycja.zaplacona
    assert pozycja.komunikat_mpp is not None
    assert "Zapłacono 1000,00 EUR z 4000,00 EUR" in pozycja.komunikat_mpp
    assert "Pozostało 3000,00 EUR" in pozycja.komunikat_mpp

    _gotowka(conn, faktura, "12000.00")
    po = _pozycja_listy(conn, faktura)
    assert po.nieustalona is not None
    assert po.tytul_przelewu is None

    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "0.01")
    assert blad.value.kod == "zaplata.nadplata"


def _faktura_eur_bez_daty_wykonania(conn, numer: str) -> int:
    """Faktura w EUR z zapisanym kursem NBP, bez daty wykonania i bez pliku XML (ścieżka wskazuje plik, którego nie ma).
    Kurs VAT, a z nim kwota w złotych, da się odczytać tylko z tego pliku, więc brakuje go, a nie kursu."""
    faktura = _faktura_w_walucie(conn, numer, "EUR", "1000.00", "4.3000")
    conn.execute(
        "UPDATE faktura_zakupu SET data_wykonania = NULL, sciezka_xml = ? WHERE id = ?",
        (str(_katalog_bazy(conn) / "brak-pliku.xml"), faktura),
    )
    conn.commit()
    return faktura


def test_zaplata_gotowka_bez_xml_odmawia_kodem_xml_a_nie_kursu(conn):
    """Kurs jest zapisany, brakuje pliku XML. Odmowa nadpłaty ma kod `zaplata.brak_xml_zakupu`, a nie `bank.mpp_brak_kursu`,
    nazywa XML i nic nie zapisuje: bez kwoty w złotych nie wiadomo, czy zapłata nie przekroczy brutto."""
    faktura = _faktura_eur_bez_daty_wykonania(conn, "FZ/XML1")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "100.00")
    assert blad.value.kod == "zaplata.brak_xml_zakupu"
    assert "przywróć ten plik XML" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 0


def test_komunikat_kosztu_bez_xml_nazywa_xml_a_nie_kurs(conn):
    """Ten sam zakup: komunikat kosztu mówi o braku czytelnego pliku XML. Kurs NBP jest zapisany, więc zdanie o kursie
    byłoby nieprawdziwe."""
    faktura = _faktura_eur_bez_daty_wykonania(conn, "FZ/XML2")
    komunikat = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert komunikat.tekst.startswith("Nie ustalono kosztu")
    assert "bez czytelnego pliku XML" in komunikat.tekst
    assert "bez kursu NBP" not in komunikat.tekst


def _zaplata_z_rachunku_pln(
    conn, faktura: int, *, kwota: str, kwota_waluty: str, dzien: str, hash_: str
) -> None:
    """Przelew z rachunku w złotych za fakturę w EUR, przypisany przez `zatwierdz_dopasowanie` z kwotą w walucie
    faktury (`--kwota-waluty`). Netto w złotych z kursu faktury 4,0000 to 16 000 zł (4 000 EUR), tyle wymaga różnica."""
    conn.execute("UPDATE faktura_zakupu SET netto_pln = '16000.00' WHERE id = ?", (faktura,))
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, kontrahent_rachunek, data_zlecenia) "
        "VALUES (?, ?, ?, 'Zapłata FZ', 'wyciag.csv', 'csv', ?, ?, ?)",
        (_RACHUNEK_PLN, dzien, f"-{kwota}", hash_, _RACHUNEK_SPOZA, dzien),
    )
    conn.commit()
    bank_dopasowanie.zatwierdz_dopasowanie(
        conn,
        int(kursor.lastrowid),
        faktura_id=faktura,
        typ="zakup",
        kwota_waluty=Decimal(kwota_waluty),
    )


def test_zaplata_zlotowa_z_rachunku_pln_bez_kwoty_w_walucie_nie_wchodzi_do_nadplaty(conn):
    """Przelew 4 000 zł z rachunku PLN za fakturę 4 000 EUR bez wiersza różnicy kursowej: nie wiadomo, ile euro
    zapłacono, więc lista nie podaje tytułu ani reszty. Program nie zgaduje, więc nie zalicza 4 000 zł z wyciągu do
    sumy w euro i nie sprawdza gotówki na nadpłatę: zapis gotówki to odmowa, a nie suma 16 000 zł."""
    faktura = _faktura_w_walucie(conn, "FZ/W-3", "EUR", "4000.00", "4,0000")
    _zasiej_zaplate(conn, faktura, "4000.00", "2026-12-15", _RACHUNEK_PLN, "h-w3")

    pozycja = _pozycja_listy(conn, faktura)
    assert not pozycja.zaplacona
    assert pozycja.nieustalona is not None
    assert pozycja.tytul_przelewu is None
    assert "Nie ustalono" in (pozycja.komunikat_mpp or "")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "12000.00")
    assert blad.value.kod == "zaplata.brak_kursu"


def test_zaplata_z_rachunku_pln_pokrywa_czesc_w_walucie_faktury_a_nie_zlotowkach(conn):
    """2 000 EUR po kursie banku 4,30 (wyciąg 8 600 zł) za fakturę 4 000 EUR. Pokrywa 2 000 EUR, zostaje 2 000 EUR,
    czyli 8 000 zł po kursie faktury 4,0000. Liczy się kwota w walucie faktury, nie 8 600 zł z wyciągu."""
    faktura = _faktura_w_walucie(conn, "FZ/N1-A", "EUR", "4000.00", "4,0000")
    _zaplata_z_rachunku_pln(conn, faktura, kwota="8600.00", kwota_waluty="2000.00", dzien="2026-12-15", hash_="h-n1-a")

    pozycja = _pozycja_listy(conn, faktura)
    assert not pozycja.zaplacona
    assert "Zapłacono 2000,00 EUR z 4000,00 EUR" in pozycja.komunikat_mpp
    assert "Pozostało 2000,00 EUR" in pozycja.komunikat_mpp

    _gotowka(conn, faktura, "8000.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "0.01")
    assert blad.value.kod == "zaplata.nadplata"


def test_zaplata_calosc_z_rachunku_pln_po_kursie_3_90_zamyka_fakture_w_zlotych(conn):
    """4 000 EUR z rachunku w złotych, wyciąg 15 600 zł (kurs banku 3,90). Pokrywa całe 4 000 EUR, czyli 16 000 zł
    po kursie faktury, więc gotówka 0,01 zł to nadpłata. Wprost z wyciągu 15 600 zł zostawiałoby 400 zł do gotówki."""
    faktura = _faktura_w_walucie(conn, "FZ/N1-B", "EUR", "4000.00", "4,0000")
    _zaplata_z_rachunku_pln(conn, faktura, kwota="15600.00", kwota_waluty="4000.00", dzien="2026-12-15", hash_="h-n1-b")

    assert _pozycja_listy(conn, faktura).zaplacona
    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "0.01")
    assert blad.value.kod == "zaplata.nadplata"


def test_zaplata_czesciowa_3800_eur_po_kursie_4_30_zostawia_800_zl_w_gotowce(conn):
    """3 800 EUR z rachunku w złotych po kursie banku 4,30 (wyciąg 16 340 zł). Zostaje 200 EUR, czyli 800 zł po
    kursie faktury. Gotówka 800 zł przechodzi, a 0,01 zł ponad to to nadpłata. Wprost z wyciągu 16 340 zł byłoby
    już nadpłatą i odmawiałoby nawet 800 zł."""
    faktura = _faktura_w_walucie(conn, "FZ/N1-C", "EUR", "4000.00", "4,0000")
    _zaplata_z_rachunku_pln(conn, faktura, kwota="16340.00", kwota_waluty="3800.00", dzien="2026-12-15", hash_="h-n1-c")

    pozycja = _pozycja_listy(conn, faktura)
    assert not pozycja.zaplacona
    assert "Pozostało 200,00 EUR" in pozycja.komunikat_mpp

    _gotowka(conn, faktura, "800.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "0.01")
    assert blad.value.kod == "zaplata.nadplata"


def test_zaplata_calosc_z_rachunku_pln_po_kursie_4_30_poza_wykazem_zmniejsza_koszt_o_16000(conn):
    """4 000 EUR z rachunku w złotych, wyciąg 17 200 zł (kurs banku 4,30), rachunek spoza wykazu, dostawca czynny.
    Koszt faktury to 16 000 zł po kursie faktury 4,0000, więc zmniejszenie to 16 000 zł, a nie 17 200 zł z wyciągu."""
    faktura = _faktura_w_walucie(conn, "FZ/N1-D", "EUR", "4000.00", "4,0000")
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip=_NIP_DOSTAWCY, dzien=date(2026, 12, 15), status_vat="Czynny", request_id="MF-TEST-N1-D"
    )
    _zasiej_odmowe_wykazu(conn, "2026-12-15")
    _zaplata_z_rachunku_pln(conn, faktura, kwota="17200.00", kwota_waluty="4000.00", dzien="2026-12-15", hash_="h-n1-d")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert wynik.wylaczenia == ((2026, 12, Decimal("16000.00")),)


def test_zaplata_raty_z_rachunku_pln_po_kursie_4_1234_zamykaja_fakture_bez_reszty(conn):
    """Trzy raty z rachunku w złotych za 4 000 EUR: 1 333,33 + 1 333,33 + 1 333,34 EUR, każda po kursie banku 4,1234.
    Kwoty w walucie faktury dają sumę 4 000,00 EUR, czyli pełne pokrycie: gotówka 0,01 zł to nadpłata, a reszta wynosi 0,00."""
    faktura = _faktura_w_walucie(conn, "FZ/N1-E", "EUR", "4000.00", "4,0000")
    _zaplata_z_rachunku_pln(conn, faktura, kwota="5497.85", kwota_waluty="1333.33", dzien="2026-12-10", hash_="h-n1-e1")
    _zaplata_z_rachunku_pln(conn, faktura, kwota="5497.85", kwota_waluty="1333.33", dzien="2026-12-15", hash_="h-n1-e2")
    _zaplata_z_rachunku_pln(conn, faktura, kwota="5497.89", kwota_waluty="1333.34", dzien="2026-12-20", hash_="h-n1-e3")

    assert uslugi_kontrahenci._zaplacono(conn, faktura) == Decimal("4000.00")
    assert _pozycja_listy(conn, faktura).zaplacona
    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "0.01")
    assert blad.value.kod == "zaplata.nadplata"


def test_komunikat_kosztu_liczy_zaplate_eur_po_kursie_faktury_w_zlotych(conn):
    """Faktura 4 000 EUR po 4,0000 (koszt 16 000 zł). Przelew 1 000 EUR na rachunek spoza wykazu, dostawca czynny,
    bez ZAW-NR: 4 000 zł wypada z kosztów w 12.2026, a nie 1 000 (kwota w EUR porównana ze złotymi)."""
    faktura = _faktura_w_walucie(conn, "FZ/W-4", "EUR", "4000.00", "4,0000")
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip=_NIP_DOSTAWCY, dzien=date(2026, 12, 15), status_vat="Czynny", request_id="MF-TEST-0004"
    )
    _zasiej_odmowe_wykazu(conn, "2026-12-15")
    _zasiej_zaplate(conn, faktura, "1000.00", "2026-12-15", _RACHUNEK_EUR, "h-w4")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert wynik.wylaczenia == ((2026, 12, Decimal("4000.00")),)


def test_zaplata_z_rachunku_w_innej_walucie_nie_jest_przeliczana(conn):
    """Przelew z rachunku USD na fakturze EUR: program nie zna kursu między tymi walutami, więc nie przelicza.
    Zapis gotówki i komunikat kosztu mówią to wprost, bez zgadniętej kwoty."""
    faktura = _faktura_w_walucie(conn, "FZ/W-5", "EUR", "4000.00", "4,0000")
    _zasiej_zaplate(conn, faktura, "100.00", "2026-12-15", _RACHUNEK_USD, "h-w5")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "100.00")
    assert blad.value.kod == "zaplata.brak_kursu"

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert (wynik.wylaczenia, wynik.nieustalone, wynik.ostrzezenia) == ((), (), ())
    assert "nie przelicza zapłaty między dwiema walutami obcymi" in wynik.tekst


def _faktura_zakupu(conn: sqlite3.Connection, *, numer: str, brutto: str, waluta: str, nip: str) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, '2026-08-05',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', ?, ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (f"KSEF-{numer}", numer, nip, NIP_TESTOWY, waluta, brutto, brutto),
    )
    conn.commit()
    return int(cur.lastrowid)


def _pozycja_wyciagu(conn: sqlite3.Connection, *, faktura_id: int, kwota: str, hash_: str) -> None:
    conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
             hash_pozycji, faktura_zakupu_id)
        VALUES (?, '2026-08-10', ?, 'przelew', 'wyciag-fikcyjny.csv', 'csv', ?, ?)
        """,
        (_RACHUNEK_PLN, kwota, hash_, faktura_id),
    )
    conn.commit()


def test_zaplata_z_rachunku_pln_za_fakture_eur_bez_roznicy_nie_wchodzi_do_sumy(conn):
    """Bez kwoty w EUR program nie wie, ile z faktury zapłacono: to odmowa sumy, nie zgadnięta kwota."""
    fid = _faktura_zakupu(conn, numer="FZ/EUR/1", brutto="10000.00", waluta="EUR", nip=_NIP_DOSTAWCY)
    _pozycja_wyciagu(conn, faktura_id=fid, kwota="-12000.00", hash_="h-eur-1")

    with pytest.raises(BankError) as blad:
        uslugi_kontrahenci._zaplacono(conn, fid)

    assert blad.value.kod == "kontrahent.zaplata_bez_kwoty_w_walucie"


def test_zaplaty_w_zlotych_za_fakture_pln_sumuja_sie_w_zlotych(conn):
    """Dwie zapłaty z rachunku w PLN za fakturę w PLN: 12 000,00 zł + 8 000,00 zł = 20 000,00 zł."""
    fid = _faktura_zakupu(conn, numer="FZ/PLN/1", brutto="20000.00", waluta="PLN", nip=_NIP_DOSTAWCY)
    _pozycja_wyciagu(conn, faktura_id=fid, kwota="-12000.00", hash_="h-pln-1")
    _pozycja_wyciagu(conn, faktura_id=fid, kwota="-8000.00", hash_="h-pln-2")

    assert uslugi_kontrahenci._zaplacono(conn, fid) == Decimal("20000.00")


def test_zaplata_z_rachunku_w_walucie_obcej_nie_dostaje_kwoty_w_zlotych_bez_kursu():
    """Przy progu 15 000 zł zapłata 5 000 EUR bez kwoty w złotych (`kwota=None`) nie wlicza się do kosztu:
    komunikat mówi, że koszt jest nieustalony, i nie podaje kwoty do zmniejszenia kosztów."""
    wynik = komunikat_kosztu(
        brutto=Decimal("21000.00"),
        koszt=Decimal("21000.00"),
        data_wystawienia=date(2026, 8, 5),
        platnosci=[
            Platnosc(
                data=date(2026, 8, 10),
                kwota=None,
                dostawca_czynny=True,
                powod_nieustalenia="rachunek w walucie EUR bez kursu.",
            )
        ],
    )

    assert wynik.wylaczenia == ()
    assert wynik.nieustalone == ()
    assert "Nie ustalono kosztu zapłaty z 2026-08-10: rachunek w walucie EUR bez kursu." in wynik.tekst
    assert "Zmniejsz koszty" not in wynik.tekst
    assert "Koszt nie wymaga korekty" not in wynik.tekst


def test_czesciowa_zaplata_w_zlotych_za_fakture_eur_nie_oznacza_zaplaty(conn):
    """Faktura 10 000 EUR (bez kursu VAT, wiec zostaje na liscie), zaplacona 12 000 zl z rachunku PLN.
    Stary kod porownywal 12 000 z 10 000 i uznawal fakture za zaplacona. Teraz program nie zna kwoty w EUR:
    faktura nie jest zaplacona, nie dostaje tytulu przelewu ani komunikatu MPP, a lista mowi, czego nie ustalono."""
    fid = _faktura_zakupu(conn, numer="FZ/EUR/2", brutto="10000.00", waluta="EUR", nip="1111111111")
    conn.execute("UPDATE faktura_zakupu SET nr_ksef = 'KSEF-FZ/EUR/2', zrodlo = 'ksef' WHERE id = ?", (fid,))
    conn.commit()
    _pozycja_wyciagu(conn, faktura_id=fid, kwota="-12000.00", hash_="h-eur-2")

    pozycja = next(
        p for p in uslugi_kontrahenci.do_zaplaty(conn, date(2026, 8, 20)) if p.faktura.faktura_zakupu_id == fid
    )

    assert pozycja.zaplacona is False
    assert pozycja.tytul_przelewu is None
    assert pozycja.nieustalona is not None
    assert "Nie ustalono" in (pozycja.komunikat_mpp or "")
    assert pozycja.tekst_tytulu == "nie ustalono zapłaty: tytuł przelewu nie jest podany"


def test_liczniki_pomijaja_zagranicznego_dostawce_bez_polskiego_nip(conn):
    """Zagraniczny numer VAT (kod kraju, nie dziesięć cyfr) nie jest sprawdzany w wykazie, więc nie ma go w kaflu."""
    fid = _faktura_zakupu(conn, numer="FZ/DE/1", brutto="20000.00", waluta="PLN", nip=_NIP_DOSTAWCY)
    conn.execute("UPDATE faktura_zakupu SET sprzedawca_nip = 'DE123456789' WHERE id = ?", (fid,))
    conn.commit()

    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (0, 0, 0)
    assert uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn) == []
