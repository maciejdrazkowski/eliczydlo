"""Komunikat kosztu faktury zakupu na podstawie zapisów w bazie.

Zapłaty to pozycje wyciągu przypięte do faktury (`faktura_zakupu_id`) oraz
zapisy `zaplata_bez_rachunku`. Wykaz MF potwierdza rachunek tylko wtedy,
gdy istnieje pozytywne sprawdzenie z dnia zapłaty. Wartości oczekiwane są
policzone ręcznie z przepisu (art. 22p ust. 1, 2 i 4 ustawy o PIT,
art. 3 ust. 2 DU/2026/1371)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bank import dopasowanie as bank_dopasowanie
from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kontrahenci.bialalista import Platnosc, komunikat_kosztu
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7k import _zapisz_config

_NIP_DOSTAWCY = "1111111111"
_RACHUNEK_WYKAZ = "61109010140000071219812874"
_RACHUNEK_SPOZA = "10203040506070809010111213"
# Konto własne w kartotece z walutą PLN: pozycje wyciągu w testach idą z niego, a waluta jest znana.
_RACHUNEK_WLASNY_PLN = "PL27114020040000300201355387"
_RACHUNEK_WLASNY_EUR = "PL02101000710000000000000099"


@pytest.fixture
def cfg(tmp_path: Path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    _zasiej_rachunek(polaczenie, _RACHUNEK_WLASNY_PLN, "PLN")
    yield polaczenie
    polaczenie.close()


def _zasiej_fakture(conn, brutto: str, data_wystawienia: str, numer: str) -> int:
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, ?,
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'PLN', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (f"KSEF-{numer}", numer, _NIP_DOSTAWCY, NIP_TESTOWY, data_wystawienia, brutto, brutto),
    )
    conn.commit()
    return int(kursor.lastrowid)


def _przelicz_na_euro(conn, faktura_id: int, kurs_nbp: str | None) -> None:
    """Faktura w euro z kursem NBP i datą wykonania równą dacie wystawienia, więc kurs VAT to ten sam kurs. Data jest
    w bazie, jak przy każdej fakturze pobranej dziś: bez niej kurs VAT wymagałby pliku XML."""
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = ?, data_wykonania = data_wystawienia WHERE id = ?",
        (kurs_nbp, faktura_id),
    )


def _zasiej_rachunek(conn, iban: str, waluta: str) -> None:
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
        "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', ?, 'Firma testowa', ?, NULL, ?, 'recznie', 1, 0)",
        (NIP_TESTOWY, iban, waluta),
    )
    conn.commit()


def _zasiej_zaplate_z_wyciagu(
    conn,
    faktura_id: int,
    kwota: str,
    data_waluty: str,
    rachunek: str,
    hash_: str,
    data_zlecenia: str | None = None,
    rachunek_wlasny: str = _RACHUNEK_WLASNY_PLN,
) -> int:
    """Zapłata z wyciągu. Bez podanej daty zlecenia przelewu przyjmuje się datę waluty; test bez daty zeruje
    kolumnę osobno. Zwraca id pozycji wyciągu."""
    kursor = conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
             typ_zrodla, hash_pozycji, kontrahent_rachunek, faktura_zakupu_id,
             pewnosc_dopasowania, data_zlecenia)
        VALUES (?, ?, ?, 'Zapłata FZ', 'wyciag.csv', 'csv', ?, ?, ?, 'pewne', ?)
        """,
        (rachunek_wlasny, data_waluty, f"-{kwota}", hash_, rachunek, faktura_id, data_zlecenia or data_waluty),
    )
    conn.commit()
    return int(kursor.lastrowid)


def _zasiej_rachunek_wlasny(conn, iban: str, waluta: str) -> None:
    """Rachunek własny z kartoteki z walutą; bez tego program nie wie, w jakiej walucie był wyciąg."""
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nazwa, iban, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', 'Testowa firma', ?, ?, 'recznie', 1, 0)",
        (iban, waluta),
    )
    conn.commit()


def _zasiej_roznice_kursowa(conn, pozycja_id: int, faktura_id: int, kwota_waluty: str) -> None:
    """Wiersz `roznica_kursowa` zapłaty z rachunku w złotych: część faktury w jej walucie, jaką pokrywa pozycja."""
    conn.execute(
        "INSERT INTO roznica_kursowa (pozycja_id, faktura_zakupu_id, data_platnosci, kwota_waluty, "
        "wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
        "VALUES (?, ?, '2026-12-15', ?, '21000.00', '21300.00', NULL, NULL)",
        (pozycja_id, faktura_id, kwota_waluty),
    )
    conn.commit()


def _zasiej_pozytywne_sprawdzenie(conn, rachunek: str, dzien: str) -> None:
    conn.execute(
        """
        INSERT INTO weryfikacja_rachunku
            (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia,
             przypisany, request_id)
        VALUES (?, ?, ?, ?, 1, 'MF-TEST-0001')
        """,
        (_NIP_DOSTAWCY, rachunek, rachunek, dzien),
    )
    conn.commit()


def _zasiej_status_vat(conn, dzien: str, status: str = "Czynny") -> None:
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip=_NIP_DOSTAWCY, dzien=date.fromisoformat(dzien), status_vat=status, request_id="MF-TEST-0002"
    )


def test_mieszana_zaplata_z_wyciagu_wyklucza_tylko_czesc_spoza_wykazu(conn):
    """Faktura 15.12.2026 na 20 000 zł: 12 000 zł na rachunek potwierdzony
    tego samego dnia i 8 000 zł na rachunek bez potwierdzenia. Koszt
    wypada z 8 000 zł w miesiącu zapłaty 12.2026."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/1")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_pozytywne_sprawdzenie(conn, _RACHUNEK_WYKAZ, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "12000.00", "2026-12-15", _RACHUNEK_WYKAZ, "h1")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "8000.00", "2026-12-15", _RACHUNEK_SPOZA, "h2")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("8000.00")),)


def test_przydzial_rozdzialu_jest_zaplata_w_komunikacie_kosztu(conn):
    """Faktura 15.12.2026 na 18 000 zł opłacona przydziałem 18 000 zł z przelewu spoza wykazu (pozycja wyciągu bez FK,
    przydział w `wyciag_pozycja_przypisanie_zakup`). Komunikat widzi tę zapłatę z kwotą przydziału: bez znacznika MPP
    wyłącza 18 000 zł w 12.2026, a przydział z MPP już nie wyłącza."""
    faktura_id = _zasiej_fakture(conn, "18000.00", "2026-12-15", "FZ/R1")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "18000.00", "2026-12-15", _RACHUNEK_SPOZA, "hPR1")
    pozycja = conn.execute("SELECT id FROM wyciag_pozycja WHERE hash_pozycji = 'hPR1'").fetchone()[0]
    conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = NULL WHERE id = ?", (pozycja,))
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie_zakup (pozycja_id, faktura_zakupu_id, kwota_grosze, zaplata_mpp) "
        "VALUES (?, ?, 1800000, NULL)",
        (pozycja, faktura_id),
    )
    conn.commit()

    bez_znacznika = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")
    assert bez_znacznika.wylaczenia == ((2026, 12, Decimal("18000.00")),)

    conn.execute("UPDATE wyciag_pozycja_przypisanie_zakup SET zaplata_mpp = 1 WHERE pozycja_id = ?", (pozycja,))
    conn.commit()

    z_mpp = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")
    assert z_mpp.wylaczenia == ()


def test_zaw_nr_zapisany_przywraca_koszt_zaplaty_spoza_wykazu(conn):
    """Zapłata 10.02.2027 na 20 000 zł, rachunek spoza wykazu, faktura z
    15.12.2026. Bez ZAW-NR koszt wypada w 02.2027. Po zapisaniu ZAW-NR
    z 13.02.2027 (3 dni od zlecenia przelewu) koszt wraca."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/2")
    _zasiej_status_vat(conn, "2027-02-10")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2027-02-10", _RACHUNEK_SPOZA, "h3")

    przed = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")
    assert przed.wylaczenia == ((2027, 2, Decimal("20000.00")),)

    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek="PL 10 2030 4050 6070 8090 1011 1213",
        data_zlozenia=date(2027, 2, 13),
        kontekst=kontekst_testowy("zaw-nr test"),
    )

    po = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")
    assert po.wylaczenia == ()


def test_faktura_2027_zaplata_spoza_wykazu_nie_wyklucza_kosztu(conn):
    """Faktura 4.01.2027 na 20 000 zł, przelew na rachunek spoza wykazu:
    koszt zostaje, jest tylko ostrzeżenie z art. 117ba OP."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2027-01-04", "FZ/3")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2027-01-05", _RACHUNEK_SPOZA, "h4")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ()
    assert len(wynik.ostrzezenia) == 1


def test_zaplata_mpp_z_wyciagu_nie_wyklucza_kosztu(conn):
    """Faktura 15.12.2026 na 18 000 zł, przelew 15.12.2026 na rachunek spoza wykazu. Bez znacznika MPP
    wyklucza 18 000 zł w 12.2026. Pozycja wyciągu oznaczona jako MPP (kolumna `zaplata_mpp`) nie wyklucza."""
    faktura_id = _zasiej_fakture(conn, "18000.00", "2026-12-15", "FZ/6")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "18000.00", "2026-12-15", _RACHUNEK_SPOZA, "h6")

    bez_mpp = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")
    assert bez_mpp.wylaczenia == ((2026, 12, Decimal("18000.00")),)

    conn.execute("UPDATE wyciag_pozycja SET zaplata_mpp = 1 WHERE faktura_zakupu_id = ?", (faktura_id,))
    conn.commit()

    z_mpp = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")
    assert z_mpp.wylaczenia == ()


def test_gotowka_zapisana_w_bazie_wyklucza_koszt(conn):
    """Gotówka 20 000 zł w 03.2027 za fakturę z 20.02.2027 (zapis
    `zaplata_bez_rachunku`, bo płatność nie przechodzi przez wyciąg):
    koszt wyłączony w 03.2027."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2027-02-20", "FZ/4")
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura_id,
        data=date(2027, 3, 1),
        kwota_tekst="20000,00",
        kontekst=kontekst_testowy("gotowka test"),
        dzisiaj=date(2027, 3, 1),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2027, 3, Decimal("20000.00")),)


def test_wplyw_z_wyciagu_nie_jest_zaplata_dostawcy(conn):
    """Dodatnia pozycja wyciągu przypięta do faktury zakupu nie jest zapłatą."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/5")
    conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
             typ_zrodla, hash_pozycji, faktura_zakupu_id)
        VALUES ('PL00', '2026-12-15', '20000.00', 'Zwrot', 'wyciag.csv', 'csv', 'h5', ?)
        """,
        (faktura_id,),
    )
    conn.commit()

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


@pytest.mark.parametrize("kwota_tekst", ["0", "-5", "12,345", "abc", "", "NaN", "1E+30"])
def test_zaplata_bez_rachunku_odrzuca_zero_ujemne_ulamek_grosza_i_smieci(conn, kwota_tekst):
    """Kwota zapisana w bazie wchodzi do wyliczenia kosztu, więc zero, minus,
    ułamek grosza i napis spoza liczby to odmowa przed jakimkolwiek zapisem."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2027-02-20", "FZ/6")
    with pytest.raises(NieprawidloweDaneError):
        uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
            conn,
            faktura_zakupu_id=faktura_id,
            data=date(2027, 3, 1),
            kwota_tekst=kwota_tekst,
            kontekst=kontekst_testowy("gotowka odmowa"),
        )
    wiersze = conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0]
    assert wiersze == 0


def test_sprawdzenie_rachunku_odmawia_nip_innego_niz_sprzedawca_faktury(conn, tmp_path):
    """C158#2: potwierdzony rachunek dowolnego NIP nie zdejmuje z listy faktury innego dostawcy. Przed poprawką
    `kontrahenci sprawdz-rachunek --nip 2222222222 --faktura <id>` kończyło się zgodą (kod 0), a faktura
    20 000,00 zł od dostawcy 1111111111 znikała z listy. Teraz odmowa przed zapytaniem do wykazu: zero wpisów
    weryfikacji i faktura dalej na liście (20 000,00 zł > 15 000 zł). Kwota zgodna z progiem, nie wyliczana."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2027-02-20", "FZ/9")
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})

    with pytest.raises(NieprawidloweDaneError, match="nie jest sprzedawcą"):
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg,
            conn,
            "2222222222",
            _RACHUNEK_WYKAZ,
            na_dzien=date(2027, 2, 21),
            faktura_zakupu_id=faktura_id,
            kontekst=kontekst_testowy("kontrahenci sprawdź rachunek", nip=NIP_TESTOWY),
        )

    assert conn.execute("SELECT COUNT(*) FROM weryfikacja_rachunku").fetchone()[0] == 0
    lista = uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn, prog=Decimal("15000"))
    assert [f.faktura_zakupu_id for f in lista] == [faktura_id]


def test_zaplata_bez_rachunku_odmawia_nadplaty(conn):
    """C158#5: gotówka wpisana drugi raz nie przekracza brutto. Faktura 2 000,00 zł brutto, 1 500,00 zł już
    zapisane. Dokładne domknięcie 500,00 zł (suma 2 000,00 zł) przechodzi, a 600,00 zł (suma 2 100,00 zł)
    jest odmową bez nowego wiersza. Przed poprawką drugi wpis powstawał i metoda kasowa rzucała
    `vat_kasowy_zakup_nadplata` bez drogi wyjścia."""
    faktura_id = _zasiej_fakture(conn, "2000.00", "2027-02-20", "FZ/8")
    kontekst = kontekst_testowy("kontrahenci zaplata bez rachunku")
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn, faktura_zakupu_id=faktura_id, data=date(2027, 3, 1), kwota_tekst="1500,00", kontekst=kontekst
    )

    with pytest.raises(NieprawidloweDaneError, match="nadpłaty"):
        uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
            conn, faktura_zakupu_id=faktura_id, data=date(2027, 3, 2), kwota_tekst="600,00", kontekst=kontekst
        )
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1

    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn, faktura_zakupu_id=faktura_id, data=date(2027, 3, 2), kwota_tekst="500,00", kontekst=kontekst
    )
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 2


def test_zaplata_bez_rachunku_waluta_obca_odmawia_dopiero_przy_pokryciu_faktury(conn):
    """Faktura 5 000 EUR, kurs VAT 4,30 (wykonanie w dniu wystawienia, bez zapłaty), brutto w złotych 21 500 zł.
    Gotówka 21 750 zł (kurs dnia zapłaty 4,35) przechodzi, bo faktura jeszcze nie jest pokryta. Po niej 100 zł to
    odmowa: faktura jest już opłacona. Przed poprawką 21 750 zł było odmową od limitu po kursie VAT."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2027-02-20", "FZ/EUR")
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', netto = '5000.00', vat = '0.00', kurs_nbp = '4,3000', "
        "data_wykonania = data_wystawienia WHERE id = ?",
        (faktura_id,),
    )
    kontekst = kontekst_testowy("kontrahenci zaplata bez rachunku")

    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn, faktura_zakupu_id=faktura_id, data=date(2027, 3, 1), kwota_tekst="21750,00", kontekst=kontekst
    )
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1

    with pytest.raises(NieprawidloweDaneError, match="nadpłaty") as blad:
        uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
            conn, faktura_zakupu_id=faktura_id, data=date(2027, 3, 2), kwota_tekst="100,00", kontekst=kontekst
        )
    assert blad.value.kod == "zaplata.nadplata"
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1


def test_zaplata_bez_rachunku_waluta_obca_odmawia_gdy_wyciag_juz_pokrywa_w_walucie(conn):
    """Faktura 5 000 EUR, brutto 5 000 EUR. Kurs NBP faktury 4,2000 (zapłaty w złotych), kurs VAT 4,3000 z dnia
    wykonania 10.02.2027, więc brutto po kursie VAT to 21 500 zł. Przelew z rachunku w euro pokrywa 5 000 EUR. Gotówka
    100 zł to nadpłata: faktura jest pokryta w walucie. Porównanie w złotych (21 000 zł wobec 21 500 zł) by ją przepuściło,
    bo idzie dwoma kursami. Przed poprawką wiersz 100 zł powstawał."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2027-02-20", "FZ/EUR-DWA-KURSY")
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', netto = '5000.00', vat = '0.00', kurs_nbp = '4,2000', "
        "kurs_vat = '4,3000', data_wykonania = '2027-02-10', data_obowiazku = '2027-02-10' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    _zasiej_rachunek_wlasny(conn, _RACHUNEK_WLASNY_EUR, "EUR")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "5000.00", "2027-02-25", _RACHUNEK_SPOZA, "h-dwa-kursy", rachunek_wlasny=_RACHUNEK_WLASNY_EUR
    )

    with pytest.raises(NieprawidloweDaneError, match="nadpłaty") as blad:
        uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
            conn,
            faktura_zakupu_id=faktura_id,
            data=date(2027, 3, 1),
            kwota_tekst="100,00",
            kontekst=kontekst_testowy("gotowka po pokryciu w walucie"),
            dzisiaj=date(2027, 3, 1),
        )

    assert blad.value.kod == "zaplata.nadplata"
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 0


def test_ta_sama_gotowka_za_fakture_w_walucie_drugi_raz_odmawia(conn):
    """Faktura 5 000 EUR, brutto po kursie VAT 4,30 to 21 500 zł. Gotówka 21 000 zł (kurs dnia zapłaty 4,20) nie pokrywa
    jeszcze tej kwoty, więc powtórzony wpis przechodził i podwajał wyłączenie kosztu do 42 000 zł."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2027-02-20", "FZ/EUR")
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', netto = '5000.00', vat = '0.00', kurs_nbp = '4,3000', "
        "data_wykonania = data_wystawienia WHERE id = ?",
        (faktura_id,),
    )
    kontekst = kontekst_testowy("kontrahenci zaplata bez rachunku")
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn, faktura_zakupu_id=faktura_id, data=date(2027, 3, 1), kwota_tekst="21000,00", kontekst=kontekst
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
            conn, faktura_zakupu_id=faktura_id, data=date(2027, 3, 1), kwota_tekst="21000,00", kontekst=kontekst
        )

    assert blad.value.kod == "zaplata.juz_zapisana"
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1


def test_zaplata_bez_rachunku_zwraca_kwote_z_napisu_z_formularza(conn):
    """Napis z przecinkiem i spacją tysięcy (zapis z okna) daje tę samą kwotę
    co `1234.56`; zwrot to kwota zapisana w bazie."""
    faktura_id = _zasiej_fakture(conn, "2000.00", "2027-02-20", "FZ/7")

    zwrot = uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura_id,
        data=date(2027, 3, 1),
        kwota_tekst="1 234,56",
        kontekst=kontekst_testowy("gotowka z napisu"),
        dzisiaj=date(2027, 3, 1),
    )

    assert zwrot == Decimal("1234.56")
    zapisana = conn.execute("SELECT kwota FROM zaplata_bez_rachunku").fetchone()[0]
    assert zapisana == "1234.56"


def test_srodek_bez_wiersza_rejestru_vat_dostaje_zdanie_o_odpisach(conn):
    """Środek trwały u nabywcy bez prawa do odliczenia, czyli bez wiersza rejestru VAT. Faktura 20 000 zł zapłacona
    poza wyciągiem na rachunek spoza wykazu. Koszt idzie przez odpisy, więc komunikat ma mówić, że przy zapłacie bez
    rachunku trzeba wyłączyć część odpisów (art. 22p ust. 3 pkt 1 PIT, w spółce art. 15d ust. 1 CIT), a nie że zapłata
    nie zmienia kosztów. Środek rozpoznaje `kpir.czy_zakup_srodkiem` z `srodek_trwaly_bez_rejestru`. Przed poprawką
    srodek liczył się tylko z wiersza rejestru, więc zdanie nie padało."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/SRODEK")
    conn.execute("UPDATE faktura_zakupu SET srodek_trwaly_bez_rejestru = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h-srodek")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert "Środek trwały: koszt wchodzi do KPiR przez odpisy" in wynik.tekst
    assert "art. 22p ust. 3 pkt 1 ustawy o PIT" in wynik.tekst
    assert "art. 15d ust. 1 ustawy o CIT" in wynik.tekst
    assert "Nie wiadomo, jaka część faktury wchodzi do kosztów" not in wynik.tekst


def test_zaw_nr_odrzuca_rachunek_bez_26_cyfr(conn):
    with pytest.raises(NieprawidloweDaneError):
        uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
            conn,
            nip=_NIP_DOSTAWCY,
            rachunek="PL 12 3456",
            data_zlozenia=date(2027, 2, 13),
            kontekst=kontekst_testowy("zaw-nr krotki"),
        )


def test_zaw_nr_przy_pierwszej_zaplacie_zwalnia_nastepna_zaplate_na_ten_rachunek(conn):
    """Faktury 1.09.2026 po 20 000 zł, dwie zapłaty na ten sam rachunek spoza wykazu. Pierwsza 10.10.2026,
    ZAW-NR 12.10.2026 (2 dni, w terminie 7 dni). Druga 10.11.2026 bez własnego ZAW-NR: ZAW-NR z pierwszej
    zapłaty obowiązuje dla każdej późniejszej, więc koszt 20 000 zł z 11.2026 zostaje."""
    faktura_a = _zasiej_fakture(conn, "20000.00", "2026-09-01", "FZ/A")
    faktura_b = _zasiej_fakture(conn, "20000.00", "2026-09-01", "FZ/B")
    _zasiej_status_vat(conn, "2026-10-10")
    _zasiej_status_vat(conn, "2026-11-10")
    _zasiej_zaplate_z_wyciagu(conn, faktura_a, "20000.00", "2026-10-10", _RACHUNEK_SPOZA, "h-a")
    _zasiej_zaplate_z_wyciagu(conn, faktura_b, "20000.00", "2026-11-10", _RACHUNEK_SPOZA, "h-b")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek="PL 10 2030 4050 6070 8090 1011 1213",
        data_zlozenia=date(2026, 10, 12),
        kontekst=kontekst_testowy("zaw-nr para"),
    )

    wynik_b = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_b, rodzaj_ksiegi="kpir")
    assert wynik_b.wylaczenia == ()
    assert wynik_b.ostrzezenia == ()


def test_zaw_nr_poza_terminem_od_pierwszej_zaplaty_nie_przywraca_kosztu(conn):
    """Pierwsza zapłata 10.10.2026, ZAW-NR 30.10.2026 (20 dni, poza terminem 7 dni). Zawiadomienie nie
    obowiązuje, więc 20 000 zł wypada z kosztów w 10.2026."""
    faktura_a = _zasiej_fakture(conn, "20000.00", "2026-09-01", "FZ/A")
    _zasiej_status_vat(conn, "2026-10-10")
    _zasiej_zaplate_z_wyciagu(conn, faktura_a, "20000.00", "2026-10-10", _RACHUNEK_SPOZA, "h-a")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek="PL 10 2030 4050 6070 8090 1011 1213",
        data_zlozenia=date(2026, 10, 30),
        kontekst=kontekst_testowy("zaw-nr poza terminem"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_a, rodzaj_ksiegi="kpir")
    assert wynik.wylaczenia == ((2026, 10, Decimal("20000.00")),)


def test_zaw_nr_liczy_sie_od_zaplaty_spoza_wykazu_nie_od_dnia_potwierdzenia(conn):
    """Faktura 1.09.2026 na 20 000 zł, dwie zapłaty po 10 000 zł na ten sam rachunek spoza wykazu. Pierwsza 10.10.2026
    wykaz potwierdził tego dnia, więc nie zaczyna terminu. Druga 10.11.2026 bez potwierdzenia: ZAW-NR 12.11.2026 (2 dni od
    zlecenia) jest w terminie. Liczenie od pierwszej zapłaty dałoby 33 dni i wyłączenie 10 000 zł w 11.2026."""
    faktura = _zasiej_fakture(conn, "20000.00", "2026-09-01", "FZ/P1")
    _zasiej_status_vat(conn, "2026-10-10")
    _zasiej_status_vat(conn, "2026-11-10")
    _zasiej_pozytywne_sprawdzenie(conn, _RACHUNEK_SPOZA, "2026-10-10")
    _zasiej_zaplate_z_wyciagu(conn, faktura, "10000.00", "2026-10-10", _RACHUNEK_SPOZA, "h-p1a")
    _zasiej_zaplate_z_wyciagu(conn, faktura, "10000.00", "2026-11-10", _RACHUNEK_SPOZA, "h-p1b")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_SPOZA,
        data_zlozenia=date(2026, 11, 12),
        kontekst=kontekst_testowy("zaw-nr od drugiej zaplaty"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert (wynik.wylaczenia, wynik.ostrzezenia) == ((), ())


def test_zaplata_mpp_nie_zaczyna_terminu_zaw_nr(conn):
    """Faktura 1.09.2026 na 20 000 zł. Pierwsza zapłata 10.10.2026 w MPP nie zaczyna terminu ZAW-NR (art. 22p ust. 4
    pkt 3 PIT). Druga 10.11.2026 przelewem, ZAW-NR 12.11.2026 w terminie: koszt 20 000 zł zostaje."""
    faktura = _zasiej_fakture(conn, "20000.00", "2026-09-01", "FZ/P2")
    _zasiej_status_vat(conn, "2026-10-10")
    _zasiej_status_vat(conn, "2026-11-10")
    _zasiej_zaplate_z_wyciagu(conn, faktura, "10000.00", "2026-10-10", _RACHUNEK_SPOZA, "h-p2a")
    _zasiej_zaplate_z_wyciagu(conn, faktura, "10000.00", "2026-11-10", _RACHUNEK_SPOZA, "h-p2b")
    conn.execute("UPDATE wyciag_pozycja SET zaplata_mpp = 1 WHERE hash_pozycji = 'h-p2a'")
    conn.commit()
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_SPOZA,
        data_zlozenia=date(2026, 11, 12),
        kontekst=kontekst_testowy("zaw-nr po mpp"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert (wynik.wylaczenia, wynik.ostrzezenia) == ((), ())


def test_zaplata_za_fakture_do_progu_nie_zaczyna_terminu_zaw_nr(conn):
    """Faktura 2 000 zł zapłacona 10.10.2026 na rachunek spoza wykazu nie wymaga zawiadomienia, więc nie zaczyna
    terminu. Faktura 20 000 zł zapłacona 10.11.2026 na ten sam rachunek ma ZAW-NR 12.11.2026 w terminie: koszt zostaje."""
    mala = _zasiej_fakture(conn, "2000.00", "2026-09-01", "FZ/P3a")
    duza = _zasiej_fakture(conn, "20000.00", "2026-09-01", "FZ/P3b")
    _zasiej_status_vat(conn, "2026-10-10")
    _zasiej_status_vat(conn, "2026-11-10")
    _zasiej_zaplate_z_wyciagu(conn, mala, "2000.00", "2026-10-10", _RACHUNEK_SPOZA, "h-p3a")
    _zasiej_zaplate_z_wyciagu(conn, duza, "20000.00", "2026-11-10", _RACHUNEK_SPOZA, "h-p3b")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_SPOZA,
        data_zlozenia=date(2026, 11, 12),
        kontekst=kontekst_testowy("zaw-nr po zaplacie do progu"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, duza, rodzaj_ksiegi="kpir")
    assert (wynik.wylaczenia, wynik.ostrzezenia) == ((), ())


def test_koszt_zaksiegowanej_faktury_bierze_kwote_z_kpir(conn):
    """Faktura 24 600 zł brutto (netto 20 000 zł, VAT 4 600 zł), zaksięgowana w KPiR z kwotą 21 000 zł (kol. 12).
    Zapłata 10 000 zł spoza wykazu w 12.2026. Komunikat liczy koszt z KPiR, a nie z netto, więc wyłączenie to 8 536,59 zł."""
    faktura = _zasiej_fakture_z_vat(conn, "20000.00", "4600.00", "24600.00", "2026-12-15", "FZ/K9")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura, "10000.00", "2026-12-15", _RACHUNEK_SPOZA, "h-k9")
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, kol12_zakup_towarow, zrodlo_typ, zrodlo_id) "
        "VALUES (2026, 1, '2026-12', '2026-12-15', 'Faktura zakupu', '21000.00', 'faktura_zakupu', ?)",
        (faktura,),
    )
    conn.commit()

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")

    # 10 000 zł x 21 000 zł / 24 600 zł = 8 536,59 zł. Z netto (20 000 zł) wyszłoby 8 130,08 zł.
    assert wynik.wylaczenia == ((2026, 12, Decimal("8536.59")),)
    assert "Nie wiadomo" not in wynik.tekst


def test_komunikat_kosztu_nieistniejacej_faktury_to_odmowa(conn):
    with pytest.raises(NieprawidloweDaneError):
        uslugi_kontrahenci.komunikat_kosztu_faktury(conn, 999, rodzaj_ksiegi="kpir")


def test_zaplata_mpp_nie_wyklucza_kosztu_ani_nie_ostrzega_przy_rachunku_spoza_wykazu(conn):
    """Faktura 15.12.2026 na 23 000 zł zapłacona przelewem MPP na rachunek spoza wykazu.
    Art. 22p ust. 4 pkt 3 PIT i art. 117ba § 3 pkt 4 OP wyłączają przepisy o rachunku, więc
    koszt zostaje i nie ma ani wyłączenia, ani ostrzeżenia."""
    faktura_id = _zasiej_fakture(conn, "23000.00", "2026-12-15", "FZ/8")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "23000.00", "2026-12-15", _RACHUNEK_SPOZA, "h6")
    conn.execute("UPDATE wyciag_pozycja SET zaplata_mpp = 1 WHERE faktura_zakupu_id = ?", (faktura_id,))
    conn.commit()

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_zaw_nr_przy_pierwszej_zaplacie_obejmuje_kolejna_zaplate_na_ten_rachunek(conn):
    """Dwie faktury z 10.12.2026 po 20 000 zł na ten sam rachunek spoza wykazu. Pierwsza zapłata
    16.12.2026, ZAW-NR złożony 18.12.2026 (2 dni od zlecenia, w terminie 7 dni). Druga zapłata
    15.01.2027 nie ma własnego ZAW-NR, ale ten obejmuje ją jako zapłatę na ten sam rachunek:
    koszt zostaje, bez ostrzeżenia."""
    pierwsza = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/9")
    druga = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/10")
    for dzien in ("2026-12-16", "2027-01-15"):
        _zasiej_status_vat(conn, dzien)
    _zasiej_zaplate_z_wyciagu(conn, pierwsza, "20000.00", "2026-12-16", _RACHUNEK_SPOZA, "h7")
    _zasiej_zaplate_z_wyciagu(conn, druga, "20000.00", "2027-01-15", _RACHUNEK_SPOZA, "h8")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek="PL 10 2030 4050 6070 8090 1011 1213",
        data_zlozenia=date(2026, 12, 18),
        kontekst=kontekst_testowy("zaw-nr pierwsza zaplata"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, druga, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_faktura_w_euro_liczy_prog_i_koszt_w_zlotych_po_kursie_nbp(conn):
    """Faktura 15.12.2026 na 5 000 EUR, kurs NBP 4,2000 zł: to 21 000 zł, więc przekracza
    15 000 zł. Zapłata 5 000 EUR na rachunek spoza wykazu wyłącza koszt w 12.2026 w równowartości
    21 000 zł. Bez przeliczenia próg widziałby 5 000 i nie oceniałby nic."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/11")
    _przelicz_na_euro(conn, faktura_id, "4.2000")
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_rachunek_wlasny(conn, _RACHUNEK_WLASNY_EUR, "EUR")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "5000.00", "2026-12-15", _RACHUNEK_SPOZA, "h9", rachunek_wlasny=_RACHUNEK_WLASNY_EUR
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("21000.00")),)
    assert "nie przekracza" not in wynik.tekst


def test_faktura_w_euro_zaplacona_z_rachunku_pln_liczy_koszt_z_czesci_faktury_po_kursie_nbp(conn):
    """Faktura 15.12.2026 na 5 000 EUR, kurs NBP 4,2000 zł (21 000 zł). Przelew 21 300 zł z rachunku w złotych
    (kurs banku wyższy). Wiersz różnicy kursowej: ta zapłata pokrywa 5 000 EUR. Koszt to 5 000 EUR po kursie NBP,
    czyli 21 000 zł. Nie 21 300 zł z wyciągu i nie 89 460 zł (21 300 razy 4,2000)."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/40")
    _przelicz_na_euro(conn, faktura_id, "4.2000")
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    pozycja_id = _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "21300.00", "2026-12-15", _RACHUNEK_SPOZA, "h40", rachunek_wlasny=_RACHUNEK_WLASNY_PLN
    )
    _zasiej_roznice_kursowa(conn, pozycja_id, faktura_id, "5000.00")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("21000.00")),)


def test_faktura_w_euro_zaplata_z_rachunku_pln_bez_wiersza_roznicy_nie_jest_oceniana(conn):
    """Ta sama faktura i rachunek w złotych, ale bez wiersza różnicy kursowej: nie wiadomo, jaką częścią faktury
    była zapłata. Program nie mnoży kwoty z wyciągu ani nie zgaduje kwoty w euro: "Nie ustalono kosztu", bez wyłączeń."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/41")
    _przelicz_na_euro(conn, faktura_id, "4.2000")
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "21300.00", "2026-12-15", _RACHUNEK_SPOZA, "h41", rachunek_wlasny=_RACHUNEK_WLASNY_PLN
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert "Nie ustalono kosztu zapłaty z 2026-12-15" in wynik.tekst
    assert wynik.wylaczenia == ()


def test_faktura_w_euro_zaplata_z_rachunku_bez_waluty_w_kartotece_nie_jest_oceniana(conn):
    """Rachunek własny pozycji nie ma wpisu w kartotece, więc nie wiadomo, w jakiej walucie był wyciąg.
    Program nie zgaduje złotych: "Nie ustalono kosztu", bez wyłączeń."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/42")
    _przelicz_na_euro(conn, faktura_id, "4.2000")
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "5000.00", "2026-12-15", _RACHUNEK_SPOZA, "h42")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert "Nie ustalono kosztu zapłaty z 2026-12-15" in wynik.tekst
    assert wynik.wylaczenia == ()


def test_faktura_w_euro_zaplata_z_rachunku_pln_bez_wiersza_nie_blokuje_oceny_reszty(conn):
    """Faktura 15.12.2026 na 5 000 EUR, kurs NBP 4,2000 zł (21 000 zł, powyżej progu). Zapłata z rachunku
    w złotych (16 900 zł na wyciągu) nie ma wiersza różnicy kursowej, więc jej kwoty program nie zna i jej nie
    ocenia. Zapłata 1 000 EUR z rachunku w euro to 4 200 zł po kursie NBP i idzie na rachunek spoza wykazu bez ZAW-NR,
    przy czynnym dostawcy: wyłączenie 4 200 zł w 12.2026 i ostrzeżenie art. 117ba. Nieustalona zapłata nie wchodzi do żadnej sumy."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/43")
    _przelicz_na_euro(conn, faktura_id, "4.2000")
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_status_vat(conn, "2026-12-16")
    _zasiej_rachunek_wlasny(conn, _RACHUNEK_WLASNY_EUR, "EUR")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "16900.00", "2026-12-15", _RACHUNEK_SPOZA, "h43a", rachunek_wlasny=_RACHUNEK_WLASNY_PLN
    )
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "1000.00", "2026-12-16", _RACHUNEK_SPOZA, "h43b", rachunek_wlasny=_RACHUNEK_WLASNY_EUR
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert "Nie ustalono kosztu zapłaty z 2026-12-15" in wynik.tekst
    assert wynik.wylaczenia == ((2026, 12, Decimal("4200.00")),)
    assert len(wynik.ostrzezenia) == 1
    assert "2026-12-16" in wynik.ostrzezenia[0]


def test_faktura_w_euro_ponizej_progu_nie_ocenia_zaplat_bez_wiersza_roznicy(conn):
    """Faktura 15.12.2026 na 1 000 EUR, kurs NBP 4,2000 zł: 4 200 zł, poniżej 15 000 zł. Zapłata z rachunku
    w złotych bez wiersza różnicy nie zmienia wyniku: próg wypada przed oceną zapłat, więc nie ma
    "Nie ustalono kosztu" ani wyłączeń."""
    faktura_id = _zasiej_fakture(conn, "1000.00", "2026-12-15", "FZ/44")
    _przelicz_na_euro(conn, faktura_id, "4.2000")
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "4300.00", "2026-12-15", _RACHUNEK_SPOZA, "h44", rachunek_wlasny=_RACHUNEK_WLASNY_PLN
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.tekst.startswith("Transakcja nie przekracza 15 000 zł")
    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_zaplata_bez_daty_zlecenia_dostaje_date_po_dopasowaniu_i_wylacza_koszt(conn):
    """Faktura 10.12.2026 na 20 000 zł, zapłata z wyciągu 16.12.2026 na rachunek spoza wykazu. Dopasowanie
    automatyczne nie ustawia daty zlecenia (NULL): zapłata wpada do „bez daty” i nie wyłącza kosztu. Po uzupełnieniu
    zlecenia na 15.12.2026 (status VAT czynny tego dnia, rachunek poza wykazem) koszt wypada w 12.2026 o 20 000 zł."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/50")
    _zasiej_status_vat(conn, "2026-12-15")
    pozycja_id = _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2026-12-16", _RACHUNEK_SPOZA, "h50")
    conn.execute("UPDATE wyciag_pozycja SET data_zlecenia = NULL WHERE id = ?", (pozycja_id,))
    conn.commit()

    przed = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert przed.wylaczenia == ()
    assert przed.bez_daty == ((2026, 12, Decimal("20000.00")),)
    assert "Nie ustalono, czy zapłata" in przed.tekst

    bank_dopasowanie.ustaw_date_zlecenia(conn, pozycja_id, data_zlecenia=date(2026, 12, 15))

    po = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert po.bez_daty == ()
    assert po.wylaczenia == ((2026, 12, Decimal("20000.00")),)


def test_data_zlecenia_po_walucie_i_dla_pozycji_bez_faktury_to_odmowa(conn):
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/51")
    pozycja_id = _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2026-12-16", _RACHUNEK_SPOZA, "h51")
    obca = _zasiej_zaplate_z_wyciagu(conn, None, "5.00", "2026-12-16", _RACHUNEK_SPOZA, "h52")

    with pytest.raises(BankError) as po_walucie:
        bank_dopasowanie.ustaw_date_zlecenia(conn, pozycja_id, data_zlecenia=date(2026, 12, 17))
    with pytest.raises(BankError) as bez_faktury:
        bank_dopasowanie.ustaw_date_zlecenia(conn, obca, data_zlecenia=date(2026, 12, 15))

    assert po_walucie.value.kod == "bank.data_zlecenia_po_walucie"
    assert bez_faktury.value.kod == "bank.data_zlecenia_nie_dotyczy"


def test_faktura_w_walucie_bez_kursu_nbp_zglasza_brak_oceny(conn):
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/12")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
    conn.commit()

    komunikat = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert komunikat.tekst.startswith("Nie ustalono kosztu")
    assert komunikat.wylaczenia == ()


def test_import_uslug_i_zwolniony_dostawca_nie_wykluczaja_kosztu(conn):
    """Faktura 1.12.2026 na 20 000 zł zapłacona na rachunek spoza wykazu. Przy dostawcy z zagranicy i przy
    dostawcy zwolnionym z VAT koszt zostaje; bez odpowiedzi wykazu komunikat mówi, że nie ustalono."""
    zagraniczna = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/91")
    conn.execute("UPDATE faktura_zakupu SET kraj_dostawcy = 'IE' WHERE id = ?", (zagraniczna,))
    krajowa = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/92")
    _zasiej_zaplate_z_wyciagu(conn, zagraniczna, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h91")
    _zasiej_zaplate_z_wyciagu(conn, krajowa, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h92")

    assert uslugi_kontrahenci.komunikat_kosztu_faktury(conn, zagraniczna, rodzaj_ksiegi="kpir").wylaczenia == ()
    nieznany = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, krajowa, rodzaj_ksiegi="kpir")
    assert (nieznany.wylaczenia, nieznany.nieustalone) == ((), ((2026, 12, Decimal("20000.00")),))
    _zasiej_status_vat(conn, "2026-12-15", "Zwolniony")
    zwolniony = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, krajowa, rodzaj_ksiegi="kpir")
    assert (zwolniony.wylaczenia, zwolniony.nieustalone, zwolniony.ostrzezenia) == ((), (), ())


def test_gotowka_za_fakture_w_walucie_obcej_dostaje_ostrzezenie_o_roznicy(conn):
    """C038#9: gotówka 20 000,00 zł za fakturę w EUR nie idzie przez rachunek ani wyciąg, więc program nie liczy
    od niej różnicy kursowej. Komunikat kosztu tej faktury ma to powiedzieć, a zaraz po zapisie pokazują go CLI, okno i strona."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2027-02-20", "FZ/W1")
    _przelicz_na_euro(conn, faktura_id, "4.0000")
    conn.commit()
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura_id,
        data=date(2027, 3, 1),
        kwota_tekst="20000,00",
        kontekst=kontekst_testowy("gotowka EUR"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert len(wynik.ostrzezenia) == 1
    assert wynik.ostrzezenia[0].startswith("Zapłata bez rachunku za fakturę w walucie EUR: program nie liczy różnicy kursowej")
    assert wynik.tekst.endswith(wynik.ostrzezenia[0])
    assert wynik.ostrzezenia[0].endswith("w jakiejkolwiek formie (art. 24c ust. 7 ustawy o PIT).")


def test_gotowka_za_fakture_w_walucie_obcej_w_spolce_podaje_ustawe_o_cit(conn):
    """Spółka prowadzi księgi handlowe, więc dzień zapłaty ustala art. 15a ust. 7 ustawy o CIT, a nie PIT."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2027-02-20", "FZ/W3")
    _przelicz_na_euro(conn, faktura_id, "4.0000")
    conn.commit()
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura_id,
        data=date(2027, 3, 1),
        kwota_tekst="20000,00",
        kontekst=kontekst_testowy("gotowka EUR spolka"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="ksiegi_handlowe")

    assert len(wynik.ostrzezenia) == 1
    assert wynik.ostrzezenia[0].endswith("w jakiejkolwiek formie (art. 15a ust. 7 ustawy o CIT).")
    assert "PIT" not in wynik.ostrzezenia[0]


def test_gotowka_za_fakture_w_zlotych_nie_dostaje_ostrzezenia_o_walucie(conn):
    """Faktura w PLN nie ma różnicy kursowej, więc gotówka za nią nie niesie ostrzeżenia o walucie."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2027-02-20", "FZ/W2")
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura_id,
        data=date(2027, 3, 1),
        kwota_tekst="20000,00",
        kontekst=kontekst_testowy("gotowka PLN"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.ostrzezenia == ()
    assert "w walucie" not in wynik.tekst


def test_wykaz_sprawdza_sie_na_dzien_zlecenia_a_nie_waluty(conn):
    """Faktura 10.12.2026 na 20 000 zł. Zlecenie przelewu 15.12.2026, waluta 16.12.2026. Rachunek był w wykazie
    tylko 15.12.2026, a status VAT dostawcy czynny oba dni. Art. 22p ust. 1 pkt 2 i ust. 4 pkt 1 PIT: liczy się dzień zlecenia,
    więc koszt zostaje. Przy dniu waluty (16.12) wykazu by nie było i program wyłączyłby 20 000 zł."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/20")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_status_vat(conn, "2026-12-16")
    _zasiej_pozytywne_sprawdzenie(conn, _RACHUNEK_WYKAZ, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "20000.00", "2026-12-16", _RACHUNEK_WYKAZ, "h20", data_zlecenia="2026-12-15"
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_wykaz_z_dnia_waluty_nie_zastepuje_dnia_zlecenia(conn):
    """Odwrotność: rachunek potwierdzony 16.12.2026 (dzień waluty), ale zlecenie 15.12.2026 bez potwierdzenia
    tego dnia. Rachunek spoza wykazu na dzień zlecenia, więc przy czynnym dostawcy 20 000 zł wypada w 12.2026."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/21")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_pozytywne_sprawdzenie(conn, _RACHUNEK_WYKAZ, "2026-12-16")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "20000.00", "2026-12-16", _RACHUNEK_WYKAZ, "h21", data_zlecenia="2026-12-15"
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)


def test_zaplata_bez_daty_zlecenia_nie_wyklucza_kosztu_tylko_jest_nieustalona(conn):
    """Faktura 10.12.2026 na 20 000 zł, zapłata 16.12.2026 na rachunek spoza wykazu, data zlecenia nieznana (NULL).
    Program nie zgaduje daty z waluty: nie wyłącza kosztu i nie wystawia ostrzeżenia, tylko wpisuje „bez daty”.
    Dostawca zagraniczny (dostawa rozlicza nabywca) nie potrzebuje daty: jego 20 000 zł zostaje bez skutku."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/22")
    _zasiej_status_vat(conn, "2026-12-16")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2026-12-16", _RACHUNEK_SPOZA, "h22")
    conn.execute("UPDATE wyciag_pozycja SET data_zlecenia = NULL WHERE faktura_zakupu_id = ?", (faktura_id,))
    conn.commit()

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ()
    assert wynik.nieustalone == ()
    assert wynik.ostrzezenia == ()
    assert wynik.bez_daty == ((2026, 12, Decimal("20000.00")),)
    assert "bank zlecenie --pozycja" in wynik.tekst

    zagraniczna = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/23")
    conn.execute("UPDATE faktura_zakupu SET kraj_dostawcy = 'IE' WHERE id = ?", (zagraniczna,))
    _zasiej_zaplate_z_wyciagu(conn, zagraniczna, "20000.00", "2026-12-16", _RACHUNEK_SPOZA, "h23")
    conn.execute("UPDATE wyciag_pozycja SET data_zlecenia = NULL WHERE faktura_zakupu_id = ?", (zagraniczna,))
    conn.commit()
    bez_skutku = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, zagraniczna, rodzaj_ksiegi="kpir")
    assert (bez_skutku.wylaczenia, bez_skutku.bez_daty) == ((), ())


def test_wylaczenie_kosztu_liczy_sie_w_miesiacu_zlecenia_a_nie_waluty(conn):
    """Faktura 10.12.2026 na 20 000 zł, zlecenie przelewu 31.12.2026, waluta 4.01.2027. Rachunek spoza wykazu,
    dostawca czynny w dniu zlecenia, bez ZAW-NR. Art. 22p ust. 2 PIT: koszt wyklucza się w miesiącu, w którym zlecono
    przelew, czyli 12.2026. Od daty waluty (01.2027) program wyliczyłby błędny miesiąc."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/60")
    _zasiej_status_vat(conn, "2026-12-31")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "20000.00", "2027-01-04", _RACHUNEK_SPOZA, "h60", data_zlecenia="2026-12-31"
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)
    assert wynik.bez_daty == ()


def test_lista_do_zaplaty_bez_tytulu_dla_zaplaconej_i_bez_pominietej(conn):
    """Trzy faktury po 20 000 zł jednego dostawcy: zapłacona zostaje bez tytułu przelewu, pominięta znika,
    a nieopłacona ma tytuł i nie dostaje przelewu zbiorczego z zapłaconą."""
    zaplacona, pominieta, czeka = (
        _zasiej_fakture(conn, "20000.00", "2026-12-01", numer) for numer in ("FZ/81", "FZ/82", "FZ/83")
    )
    _zasiej_zaplate_z_wyciagu(conn, zaplacona, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h81")
    conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) VALUES (?, 'prywatna')", (pominieta,)
    )
    conn.commit()

    lista = {p.faktura.faktura_zakupu_id: p for p in uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))}

    assert set(lista) == {zaplacona, czeka}
    assert lista[zaplacona].zaplacona and lista[zaplacona].tytul_przelewu is None
    assert "zapłacona" in (lista[zaplacona].komunikat_mpp or "")
    assert not lista[czeka].zaplacona and lista[czeka].przelew_zbiorczy is None


def test_wycofana_faktura_nie_wchodzi_na_liste_do_zaplaty(conn):
    """Wycofanej faktury nie ma czego opłacać, więc lista „Do zapłaty” i lista sprawdzenia rachunku jej nie pokazują."""
    wycofana = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/WYC-1")
    czeka = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/WYC-2")
    conn.execute(
        "UPDATE faktura_zakupu SET anulowany_powod = 'błędna faktura', anulowano_data = '2026-12-05' WHERE id = ?",
        (wycofana,),
    )
    conn.commit()

    assert [p.faktura.faktura_zakupu_id for p in uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))] == [czeka]
    assert [f.faktura_zakupu_id for f in uslugi_kontrahenci.faktury_do_sprawdzenia_rachunku(conn)] == [czeka]


def _faktura_w_euro(conn, numer: str, kurs_nbp: str | None) -> int:
    """Faktura 4 000,00 EUR z kursem NBP na fakturze (albo bez kursu, gdy `kurs_nbp` to None)."""
    faktura = _zasiej_fakture(conn, "4000.00", "2026-12-01", numer)
    _przelicz_na_euro(conn, faktura, kurs_nbp)
    conn.commit()
    return faktura


def test_faktura_w_euro_progi_liczy_sie_w_zlotych(conn):
    """4 000,00 EUR przy kursie NBP 4,0000 to 16 000,00 zł: powyżej 15 000 zł, więc trafia na listę sprawdzenia
    rachunku. Samo 4 000 nie przekracza progu, więc bez przeliczenia faktura by na niej nie była."""
    faktura = _faktura_w_euro(conn, "FZ/EUR-1", "4,0000")

    assert [f.faktura_zakupu_id for f in uslugi_kontrahenci.faktury_do_sprawdzenia_rachunku(conn)] == [faktura]
    lista = {p.faktura.faktura_zakupu_id: p for p in uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))}
    assert lista[faktura].faktura.brutto_pln == Decimal("16000.00")
    assert lista[faktura].powyzej_progu


def test_komunikat_kosztu_faktury_w_euro_wylacza_koszt_w_zlotych(conn):
    """Faktura 4 000,00 EUR (16 000,00 zł wg kursu 4,0000), zapłata 16 000 zł z rachunku w złotych na rachunek
    spoza wykazu, dostawca czynny, bez ZAW-NR. Przelew pokrywa 4 000,00 EUR, więc wiersz różnicy niesie tę kwotę
    w walucie faktury; 16 000,00 zł wypada z kosztów w 12.2026."""
    faktura = _faktura_w_euro(conn, "FZ/EUR-2", "4,0000")
    _zasiej_status_vat(conn, "2026-12-15")
    pozycja = _zasiej_zaplate_z_wyciagu(conn, faktura, "16000.00", "2026-12-15", _RACHUNEK_SPOZA, "h-eur-2")
    _zasiej_roznice_kursowa(conn, pozycja, faktura, "4000.00")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert wynik.wylaczenia == ((2026, 12, Decimal("16000.00")),)


def test_faktura_w_euro_bez_kursu_nie_podaje_kwoty_i_trafia_na_liste(conn):
    """Faktura 4 000,00 EUR bez kursu NBP: program nie wie, czy przekracza 15 000 zł, więc trafia na listę
    sprawdzenia rachunku, a komunikat kosztu nie podaje żadnej kwoty (także 16 000,00 zł, których nie zna)."""
    faktura = _faktura_w_euro(conn, "FZ/EUR-3", None)
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura, "16000.00", "2026-12-15", _RACHUNEK_SPOZA, "h-eur-3")

    assert faktura in [f.faktura_zakupu_id for f in uslugi_kontrahenci.faktury_do_sprawdzenia_rachunku(conn)]
    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert (wynik.wylaczenia, wynik.nieustalone, wynik.ostrzezenia) == ((), (), ())
    assert "bez kursu NBP" in wynik.tekst
    assert "16000" not in wynik.tekst and "16 000" not in wynik.tekst


def test_oznaczenie_progu_i_sprawdzenia_w_liscie_do_zaplaty(conn):
    """Faktura 14 999,99 zł bez sprawdzenia: poniżej progu, sprawdzenie nieobowiązkowe, brak pozytywnego
    sprawdzenia. Faktura 18 450,00 zł z pozytywnym sprawdzeniem 27.08.2026: powyżej progu, sprawdzenie
    obowiązkowe, a na liście widać datę tego sprawdzenia. Obie zostają na liście."""
    mala = _zasiej_fakture(conn, "14999.99", "2026-08-01", "FZ/M1")
    duza = _zasiej_fakture(conn, "18450.00", "2026-08-01", "FZ/M2")
    conn.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, "
        "przypisany, request_id, request_datetime, blad, faktura_zakupu_id, kwota_transakcji) "
        "VALUES (?, ?, ?, '2026-08-27', 1, 'MF-M2', '2026-08-27T10:00:00', NULL, ?, '18450.00')",
        (_NIP_DOSTAWCY, _RACHUNEK_WYKAZ, _RACHUNEK_WYKAZ, duza),
    )
    conn.commit()

    lista = {p.faktura.faktura_zakupu_id: p for p in uslugi_kontrahenci.do_zaplaty(conn, date(2026, 8, 28))}

    assert lista[mala].oznaczenie_sprawdzenia == (
        "Do 15 000 zł: sprawdzenie rachunku nieobowiązkowe; brak pozytywnego sprawdzenia rachunku w wykazie."
    )
    assert lista[duza].oznaczenie_sprawdzenia == (
        "Powyżej 15 000 zł: sprawdzenie rachunku obowiązkowe; "
        "ostatnie pozytywne sprawdzenie rachunku 2026-08-27."
    )


def _zaplata_z_dniem_zlecenia(conn, faktura: int, data_waluty: str, dzien: str | None, hash_: str) -> int:
    """Zapłata 20 000 zł z wyciągu na rachunek spoza wykazu, dostawca czynny w obu dniach (zlecenia i waluty)."""
    _zasiej_zaplate_z_wyciagu(conn, faktura, "20000.00", data_waluty, _RACHUNEK_SPOZA, hash_)
    pozycja = int(conn.execute("SELECT id FROM wyciag_pozycja WHERE hash_pozycji = ?", (hash_,)).fetchone()[0])
    conn.execute("UPDATE wyciag_pozycja SET data_zlecenia = ? WHERE id = ?", (dzien, pozycja))
    conn.commit()
    return pozycja


def test_data_zlecenia_przesuwa_wykaz_na_date_zlecenia(conn):
    """Przelew zlecono 31.12.2026, waluta 4.01.2027. Rachunek był w wykazie 31.12, a 4.01 nie sprawdzono go wcale.
    Liczy się dzień zlecenia: zapłata jest w wykazie, więc nie ma wyłączenia w 01.2027 ani ostrzeżenia."""
    faktura = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/Z1")
    _zasiej_status_vat(conn, "2026-12-31")
    _zasiej_status_vat(conn, "2027-01-04")
    _zasiej_pozytywne_sprawdzenie(conn, _RACHUNEK_SPOZA, "2026-12-31")
    _zaplata_z_dniem_zlecenia(conn, faktura, "2027-01-04", "2026-12-31", "h-z1")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert (wynik.wylaczenia, wynik.ostrzezenia) == ((), ())


def test_zaw_nr_liczy_sie_od_dnia_zlecenia_nie_od_daty_waluty(conn):
    """Zlecono 31.12.2026, waluta 4.01.2027, ZAW-NR 8.01.2027: 8 dni od zlecenia, czyli poza 7-dniowym terminem.
    Od daty waluty byłoby to 4 dni i termin by został dotrzymany. Koszt 20 000 zł wypada w miesiącu zlecenia."""
    faktura = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/Z2")
    _zasiej_status_vat(conn, "2026-12-31")
    _zasiej_status_vat(conn, "2027-01-04")
    _zaplata_z_dniem_zlecenia(conn, faktura, "2027-01-04", "2026-12-31", "h-z2")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek="PL 10 2030 4050 6070 8090 1011 1213",
        data_zlozenia=date(2027, 1, 8),
        kontekst=kontekst_testowy("zaw-nr od zlecenia"),
        dzisiaj=date(2027, 1, 9),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)


def test_zaplata_bez_dnia_zlecenia_nie_orzeka_o_wylaczeniu(conn):
    """Zapłata 15.12.2026 z wyciągu bez dnia zlecenia, na rachunek spoza wykazu, dostawca czynny. Bez dnia nie wiadomo,
    czy rachunek był w wykazie, więc program nie wylicza wyłączenia ani ostrzeżenia, tylko mówi, co uzupełnić."""
    faktura = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/Z3")
    _zasiej_status_vat(conn, "2026-12-15")
    _zaplata_z_dniem_zlecenia(conn, faktura, "2026-12-15", None, "h-z3")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")
    assert (wynik.wylaczenia, wynik.nieustalone, wynik.ostrzezenia) == ((), (), ())
    assert wynik.bez_daty == ((2026, 12, Decimal("20000.00")),)
    assert "brak daty zlecenia przelewu" in wynik.tekst


def test_ustaw_date_zlecenia_odrzuca_date_pozniejsza_niz_waluta(conn):
    """Data zlecenia 31.12.2026 przy walucie 4.01.2027 zapisuje się; data 5.01.2027, po walucie, to odmowa."""
    faktura = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/Z4")
    pozycja = _zaplata_z_dniem_zlecenia(conn, faktura, "2027-01-04", None, "h-z4")

    bank_dopasowanie.ustaw_date_zlecenia(conn, pozycja, data_zlecenia=date(2026, 12, 31))
    zapisany = conn.execute("SELECT data_zlecenia FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0]
    assert zapisany == "2026-12-31"
    with pytest.raises(BankError):
        bank_dopasowanie.ustaw_date_zlecenia(conn, pozycja, data_zlecenia=date(2027, 1, 5))


def _zasiej_fakture_z_vat(conn, netto: str, vat: str, brutto: str, data_wystawienia: str, numer: str) -> int:
    faktura_id = _zasiej_fakture(conn, brutto, data_wystawienia, numer)
    conn.execute("UPDATE faktura_zakupu SET netto = ?, vat = ? WHERE id = ?", (netto, vat, faktura_id))
    conn.commit()
    return faktura_id


def _rejestr_zakupu(conn, faktura_id: int, prawo: str, proporcja: str | None = None) -> None:
    conn.execute(
        "INSERT INTO rejestr_vat_zakup (okres, faktura_zakupu_id, nazwa_dostawcy, dowod_zakupu, data_zakupu, "
        "prawo_do_odliczenia, proporcja_odliczenia) VALUES ('2026-12', ?, 'Dostawca', ?, '2026-12-15', ?, ?)",
        (faktura_id, f"FZ-VAT-{faktura_id}", prawo, proporcja),
    )
    conn.commit()


def test_gotowka_wylacza_koszt_netto_a_nie_brutto_gdy_vat_odliczony(conn):
    """Czynny podatnik odlicza VAT: faktura 20 000,00 netto, 4 600,00 VAT, 24 600,00 brutto, zapłacona gotówką
    20.12.2026. Do KPiR wchodzi netto 20 000,00, więc wyłączenie w 12.2026 to 20 000,00 zł, nie 24 600,00 zł."""
    faktura = _zasiej_fakture_z_vat(conn, "20000.00", "4600.00", "24600.00", "2026-12-15", "FZ/VAT1")
    _rejestr_zakupu(conn, faktura, "pelne")
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        data=date(2026, 12, 20),
        kwota_tekst="24600,00",
        kontekst=kontekst_testowy("gotowka VAT odliczony"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)


def test_gotowka_czesciowa_wylacza_czesc_kosztu_przy_proporcji_odliczenia(conn):
    """Proporcja 0,5: do KPiR wchodzi 20 000,00 netto i połowa VAT (4 600,00 : 2 = 2 300,00), razem 22 300,00 zł.
    Gotówka 12 300,00 zł to połowa brutto 24 600,00 zł, więc wyłącza 11 150,00 zł (22 300,00 : 2)."""
    faktura = _zasiej_fakture_z_vat(conn, "20000.00", "4600.00", "24600.00", "2026-12-15", "FZ/VAT2")
    _rejestr_zakupu(conn, faktura, "czesciowe", "0.5")
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        data=date(2026, 12, 20),
        kwota_tekst="12300,00",
        kontekst=kontekst_testowy("gotowka VAT czesciowy"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("11150.00")),)


def test_vat_bez_wpisu_w_rejestrze_nie_podaje_kwoty_kosztu(conn):
    """Faktura z VAT bez wpisu w rejestrze VAT: nie wiadomo, czy VAT wchodzi do kosztów, więc program nie podaje
    kwoty ani wyłączenia, tylko mówi, co zrobić."""
    faktura = _zasiej_fakture_z_vat(conn, "20000.00", "4600.00", "24600.00", "2026-12-15", "FZ/VAT3")
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        data=date(2026, 12, 20),
        kwota_tekst="24600,00",
        kontekst=kontekst_testowy("gotowka VAT bez rejestru"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ()
    assert "Nie wiadomo, jaka część faktury" in wynik.tekst


def test_czesciowo_zaplacona_faktura_nie_dostaje_pelnego_komunikatu_mpp(conn):
    """Faktura 24 600,00 zł brutto (netto 20 000,00, VAT 4 600,00), 10 000,00 zł już zapłacone z wyciągu.
    Komunikat MPP z pełnym VAT i brutto nadpłaciłby 10 000 zł, więc pokazuje, ile zapłacono (10 000,00 zł),
    ile zostało (14 600,00 zł), i nie podaje kwoty MPP dla całości."""
    faktura = _zasiej_fakture_z_vat(conn, "20000.00", "4600.00", "24600.00", "2026-12-15", "FZ/MPP1")
    _zasiej_zaplate_z_wyciagu(conn, faktura, "10000.00", "2026-12-20", "61109010140000071219812874", "h-mpp1")

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 28))

    assert len(pozycje) == 1
    assert pozycje[0].zaplacona is False
    assert "Zapłacono 10000,00 zł z 24600,00 zł" in pozycje[0].komunikat_mpp
    assert "Pozostało 14600,00 zł" in pozycje[0].komunikat_mpp


def _zaplac_gotowke(conn, faktura_id: int, kwota: str, dzien: str) -> None:
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura_id,
        data=date.fromisoformat(dzien),
        kwota_tekst=kwota,
        kontekst=kontekst_testowy("zaplata gotowka"),
    )


def test_zaplata_gotowka_ponad_brutto_odmowa(conn):
    """Faktura 20 000,00 zł. Pierwsza zapłata gotówką 20 000,00 zł przechodzi (suma równa brutto). Druga taka sama
    dałaby zapłat 40 000,00 zł przy brutto 20 000,00 zł, więc program odmawia i drugiego wiersza nie zapisuje."""
    faktura = _zasiej_fakture(conn, "20000.00", "2026-08-20", "FZ/GOT-1")
    _zaplac_gotowke(conn, faktura, "20000.00", "2026-08-21")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac_gotowke(conn, faktura, "20000.00", "2026-08-21")

    assert blad.value.kod == "zaplata.nadplata"
    liczba = conn.execute(
        "SELECT COUNT(*) FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()[0]
    assert liczba == 1


def test_zaplata_gotowka_z_przyszlosci_odmowa(conn, monkeypatch):
    """Zegar ustawiony na 22.12.2026: zapłata z 23.12.2026 to odmowa, a z dnia dzisiejszego przechodzi."""
    monkeypatch.setattr(uslugi_kontrahenci, "_dzis", lambda: date(2026, 12, 22))
    faktura = _zasiej_fakture(conn, "1000.00", "2026-08-20", "FZ/GOT-2")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplac_gotowke(conn, faktura, "1000.00", "2026-12-23")

    assert blad.value.kod == "zaplata.data_z_przyszlosci"
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 0
    _zaplac_gotowke(conn, faktura, "1000.00", "2026-12-22")
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1


def test_cofnij_ostatnia_zaplate_gotowka_zostawia_slad_w_dzienniku(conn, cfg):
    """Zapłaty gotówką za fakturę 12 000,00 zł: 5 000,00 zł (21.08) i 7 000,00 zł (22.08), suma 12 000,00 zł, bez
    odmowy. Cofnięcie usuwa późniejszą (7 000,00 zł), zostaje 5 000,00 zł, a dziennik niesie jej dawny stan i powód."""
    faktura = _zasiej_fakture(conn, "12000.00", "2026-08-20", "FZ/GOT-3")
    _zaplac_gotowke(conn, faktura, "5000.00", "2026-08-21")
    _zaplac_gotowke(conn, faktura, "7000.00", "2026-08-22")

    wpis_id = conn.execute(
        "SELECT MAX(id) FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()[0]
    cofnieta = uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
        cfg,
        conn,
        faktura_zakupu_id=faktura,
        wpis_id=wpis_id,
        powod="druga zaplata to pomylka",
        kontekst=kontekst_testowy("cofnij gotowke"),
    )

    assert cofnieta.kwota == Decimal("7000.00")
    kwoty = [
        w[0]
        for w in conn.execute(
            "SELECT kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ? ORDER BY id", (faktura,)
        ).fetchall()
    ]
    assert kwoty == ["5000.00"]
    slad = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'zaplata_bez_rachunku_cofnieta'"
    ).fetchall()
    assert len(slad) == 1
    assert "7000.00" in slad[0][0]
    assert "druga zaplata to pomylka" in slad[0][1]


def _zasiej_wpis_kpir_zakupu(conn, faktura_id: int) -> None:
    """Wpis KPiR za zakup w grudniu 2026, jak zapisuje go ksiegowanie faktury zakupu (`zrodlo_typ` faktura_zakupu)."""
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa,
            kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow,
            kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi,
            zrodlo_typ, zrodlo_id, miesiac_zamkniety
        ) VALUES (2026, 1, 12, '2026-12-15', 'FZ/1', 'Dostawca', 'ul. X 1',
                  'Zakup', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, '',
                  'faktura_zakupu', ?, 0)
        """,
        (faktura_id,),
    )
    conn.commit()


def test_cofniecie_gotowki_ponad_prog_z_wpisem_kpir_podaje_uwage(conn, cfg):
    # Gotówka 20 000 zł za zakup ponad próg, a za ten zakup jest wpis w KPiR: program nie cofa korekty kosztu sam
    # (art. 22p ust. 2 PIT), więc cofnięcie zwraca uwagę z numerem miesiąca. Bez wpisu w KPiR uwagi nie ma.
    z_kpir = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/UWAGA-KPIR")
    _zaplac_gotowke(conn, z_kpir, "20000.00", "2026-12-10")
    _zasiej_wpis_kpir_zakupu(conn, z_kpir)
    bez_kpir = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/UWAGA-BEZ")
    _zaplac_gotowke(conn, bez_kpir, "20000.00", "2026-12-10")

    wpis_z_kpir = conn.execute(
        "SELECT MAX(id) FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ?", (z_kpir,)
    ).fetchone()[0]
    wpis_bez_kpir = conn.execute(
        "SELECT MAX(id) FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ?", (bez_kpir,)
    ).fetchone()[0]

    cofniete = uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
        cfg, conn, faktura_zakupu_id=z_kpir, wpis_id=wpis_z_kpir, powod="pomylka", kontekst=kontekst_testowy("cofnij")
    )
    assert cofniete.kwota == Decimal("20000.00")
    assert "art. 22p ust. 2" in cofniete.uwaga
    assert "2026-12" in cofniete.uwaga

    bez = uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
        cfg, conn, faktura_zakupu_id=bez_kpir, wpis_id=wpis_bez_kpir, powod="pomylka", kontekst=kontekst_testowy("cofnij")
    )
    assert bez.uwaga == ""


def test_cofnij_bez_zapisu_i_bez_powodu_odmowa(conn, cfg):
    faktura = _zasiej_fakture(conn, "1000.00", "2026-08-20", "FZ/GOT-4")

    with pytest.raises(NieprawidloweDaneError) as bez_zapisu:
        uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
            cfg, conn, faktura_zakupu_id=faktura, wpis_id=1, powod="pomylka", kontekst=kontekst_testowy("cofnij")
        )
    assert bez_zapisu.value.kod == "zaplata.brak_zapisu"

    _zaplac_gotowke(conn, faktura, "1000.00", "2026-08-21")
    wpis_id = conn.execute("SELECT id FROM zaplata_bez_rachunku").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError) as bez_powodu:
        uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
            cfg, conn, faktura_zakupu_id=faktura, wpis_id=wpis_id, powod="   ", kontekst=kontekst_testowy("cofnij")
        )
    assert bez_powodu.value.kod == "zaplata.brak_powodu"
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1


def test_cofnij_odmawia_gdy_wpis_nie_jest_juz_ostatni(conn, cfg):
    """Lista pokazała zapłatę 5 000,00 zł (21.08). Potem dopisano 7 000,00 zł (22.08). Cofnięcie starej zapłaty
    odmawia przed zapisem: usunęłoby inną zapłatę, niż użytkownik widział, a obie zostałyby w bazie bez zmian."""
    faktura = _zasiej_fakture(conn, "12000.00", "2026-08-20", "FZ/GOT-5")
    _zaplac_gotowke(conn, faktura, "5000.00", "2026-08-21")
    pokazany = conn.execute("SELECT MAX(id) FROM zaplata_bez_rachunku").fetchone()[0]
    _zaplac_gotowke(conn, faktura, "7000.00", "2026-08-22")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
            cfg,
            conn,
            faktura_zakupu_id=faktura,
            wpis_id=pokazany,
            powod="pomylka",
            kontekst=kontekst_testowy("cofnij stara"),
        )
    assert blad.value.kod == "zaplata.nie_ostatnia"
    kwoty = [
        w[0] for w in conn.execute("SELECT kwota FROM zaplata_bez_rachunku ORDER BY id").fetchall()
    ]
    assert kwoty == ["5000.00", "7000.00"]
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zaplata_bez_rachunku_cofnieta'").fetchone()[0] == 0


def test_lista_cofniec_zaczyna_sie_od_najnowszego_wpisu(conn):
    """Zapłaty gotówką: faktura A 21.08 (id 1), faktura B 22.08 (id 2), faktura A 23.08 (id 3). Lista ma najpierw A
    z jej najnowszym wpisem (id 3, 23.08, 1 000,00 zł), potem B z id 2. Każda pozycja niesie `wpis_id` do cofnięcia."""
    fa = _zasiej_fakture(conn, "3000.00", "2026-08-20", "FZ/GOT-6")
    fb = _zasiej_fakture(conn, "3000.00", "2026-08-20", "FZ/GOT-7")
    _zaplac_gotowke(conn, fa, "1000.00", "2026-08-21")
    _zaplac_gotowke(conn, fb, "1000.00", "2026-08-22")
    _zaplac_gotowke(conn, fa, "1000.00", "2026-08-23")
    id_wpisow = [w[0] for w in conn.execute("SELECT id FROM zaplata_bez_rachunku ORDER BY id").fetchall()]

    lista = uslugi_kontrahenci.faktury_z_zaplata_bez_rachunku(conn)

    assert [(p.faktura_zakupu_id, p.wpis_id, p.data_ostatniej, p.kwota_ostatniej) for p in lista] == [
        (fa, id_wpisow[2], date(2026, 8, 23), Decimal("1000.00")),
        (fb, id_wpisow[1], date(2026, 8, 22), Decimal("1000.00")),
    ]


def _zasiej_sprawdzenie_rachunku(conn, rachunek: str, dzien: str, przypisany: int) -> None:
    """Wiersz sprawdzenia rachunku w wykazie: `przypisany` 1 to pozytywne, 0 to odmowne."""
    conn.execute(
        """
        INSERT INTO weryfikacja_rachunku
            (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia,
             przypisany, request_id)
        VALUES (?, ?, ?, ?, ?, 'MF-TEST-0003')
        """,
        (_NIP_DOSTAWCY, rachunek, rachunek, dzien, przypisany),
    )
    conn.commit()


def test_odmowne_sprawdzenie_z_dnia_zaplaty_nie_potwierdza_rachunku(conn):
    """Faktura 15.12.2026 na 20 000 zł, zapłata 15.12.2026 na rachunek spoza wykazu. Wykaz tego dnia odmówił
    przypisania rachunku (przypisany = 0). Odmowa nie potwierdza rachunku, więc koszt 20 000 zł wypada w 12.2026."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/W1")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_sprawdzenie_rachunku(conn, _RACHUNEK_SPOZA, "2026-12-15", 0)
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h-w1")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)


def test_pozytywne_sprawdzenie_z_dnia_wczesniejszego_nie_potwierdza_zaplaty(conn):
    """Faktura 15.12.2026 na 20 000 zł. Rachunek był w wykazie 14.12.2026, a zapłata 15.12.2026 poszła na niego.
    Potwierdzenie z innego dnia nie wystarcza: koszt 20 000 zł wypada w 12.2026."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/W2")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_pozytywne_sprawdzenie(conn, _RACHUNEK_SPOZA, "2026-12-14")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h-w2")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)


@pytest.mark.parametrize("przypadek", ["dostawca_nieczynny", "odwrotne_obciazenie", "dostawca_zagraniczny"])
def test_pierwsza_zaplata_dla_zaw_nr_pomija_zaplate_bez_skutku(conn, przypadek):
    """Dostawca zapłacony 10.12.2026 na rachunek spoza wykazu za fakturę A, zanim faktura B (15.12.2026, dostawca
    czynny) poszła na ten sam rachunek. Zapłata A nie ma skutku w kosztach: dostawca był wtedy nieczynny
    (`dostawca_nieczynny`), faktura A jest z odwrotnym obciążeniem (`odwrotne_obciazenie`) albo dostawca jest zagraniczny
    (`dostawca_zagraniczny`). Pierwszą zapłatą dla ZAW-NR jest więc B z 15.12. ZAW-NR z 13.12 jest przed nią, nie
    obejmuje B, i koszt 20 000,00 zł wypada w 12.2026. Gdyby A liczyła się jako pierwsza (10.12), ZAW-NR z 13.12
    mieściłby się w 7 dniach i koszt by wrócił."""
    fa = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/N2-A")
    fb = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/N2-B")
    if przypadek == "odwrotne_obciazenie":
        conn.execute("UPDATE faktura_zakupu SET art17_dostawa = 1 WHERE id = ?", (fa,))
    elif przypadek == "dostawca_zagraniczny":
        conn.execute("UPDATE faktura_zakupu SET kraj_dostawcy = 'DE' WHERE id = ?", (fa,))
    conn.commit()
    kontrahenci_cache.zapisz_status_na_dzien(
        conn,
        nip=_NIP_DOSTAWCY,
        dzien=date(2026, 12, 10),
        status_vat="Nieczynny" if przypadek == "dostawca_nieczynny" else "Czynny",
        request_id="MF-TEST-N2-A",
    )
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, fa, "20000.00", "2026-12-10", _RACHUNEK_SPOZA, "h-n2-a")
    _zasiej_zaplate_z_wyciagu(conn, fb, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h-n2-b")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_SPOZA,
        data_zlozenia=date(2026, 12, 13),
        kontekst=kontekst_testowy("zaw-nr przed pierwsza zaplata"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, fb, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)


def test_zaw_nr_innego_rachunku_nie_przywraca_kosztu(conn):
    """Zapłata 15.12.2026 na 20 000 zł na rachunek spoza wykazu. ZAW-NR z 18.12.2026 dotyczy innego rachunku (z wykazu),
    więc nie liczy się do tej zapłaty: koszt 20 000 zł wypada w 12.2026."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/W3")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h-w3")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_WYKAZ,
        data_zlozenia=date(2026, 12, 18),
        kontekst=kontekst_testowy("zaw-nr innego rachunku"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)


def test_zaw_nr_sprzed_zaplaty_nie_zastepuje_pozniejszego_poza_terminem(conn):
    """Zapłata 10.02.2027 na 20 000 zł na rachunek spoza wykazu, faktura z 15.12.2026. ZAW-NR z 5.01.2027 jest sprzed
    zapłaty, więc się do niej nie liczy. ZAW-NR z 20.02.2027 jest 10 dni od zlecenia, czyli poza 7-dniowym terminem:
    koszt 20 000 zł wypada w 02.2027."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/W4")
    _zasiej_status_vat(conn, "2027-02-10")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2027-02-10", _RACHUNEK_SPOZA, "h-w4")
    for data_zlozenia in (date(2027, 1, 5), date(2027, 2, 20)):
        uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
            conn,
            nip=_NIP_DOSTAWCY,
            rachunek=_RACHUNEK_SPOZA,
            data_zlozenia=data_zlozenia,
            kontekst=kontekst_testowy("zaw-nr sprzed i poza terminem"),
            dzisiaj=date(2027, 3, 1),
        )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2027, 2, Decimal("20000.00")),)


def test_zaw_nr_liczy_sie_od_zlecenia_przelewu_a_nie_od_daty_waluty(conn):
    """Faktura 15.12.2026 na 20 000 zł, zlecenie przelewu 15.12, waluta 16.12, ZAW-NR 23.12 (8 dni od zlecenia).
    Termin 7 dni biegnie od zlecenia, więc do 22.12 i ZAW-NR 23.12 go nie obejmuje: koszt wypada w 12.2026
    (waluta 16.12 też jest w 12.2026). Przed poprawką termin liczył się od waluty i koszt się przywracał."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/31")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "20000.00", "2026-12-16", _RACHUNEK_SPOZA, "h31", data_zlecenia="2026-12-15"
    )
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_SPOZA,
        data_zlozenia=date(2026, 12, 23),
        kontekst=kontekst_testowy("zaw-nr test"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)


def test_zaw_nr_zlozony_w_dniu_zlecenia_przed_waluta_obejmuje_zaplate(conn):
    """Faktura 15.12.2026 na 20 000 zł, zlecenie 15.12, waluta 16.12, ZAW-NR 15.12. Zawiadomienie złożone w dniu
    zlecenia, przed walutą, mieści się w terminie 7 dni od zlecenia: koszt zostaje. Przed poprawką zapytanie
    szukało ZAW-NR dopiero od daty waluty i koszt wypadał."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/32")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "20000.00", "2026-12-16", _RACHUNEK_SPOZA, "h32", data_zlecenia="2026-12-15"
    )
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_SPOZA,
        data_zlozenia=date(2026, 12, 15),
        kontekst=kontekst_testowy("zaw-nr test"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_komunikaty_o_statusie_vat_i_wykazie_podaja_date_zlecenia_a_nie_waluty(conn):
    """Faktura 10.12.2026 na 20 000 zł, zlecenie 15.12.2026, waluta 16.12.2026, bez wpisu statusu VAT ani wykazu.
    Status VAT i wykaz ocenia się na dzień zlecenia, więc komunikat ma wskazywać 15.12.2026 (ostrzeżenie i „Nie ustalono”),
    a nie datę waluty 16.12.2026, której program nie ocenia."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/70")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "20000.00", "2026-12-16", _RACHUNEK_SPOZA, "h70", data_zlecenia="2026-12-15"
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.nieustalone == ((2026, 12, Decimal("20000.00")),)
    assert "z dnia zlecenia przelewu" in wynik.tekst
    assert "ze zlecenia z 2026-12-15" in wynik.tekst
    assert "2026-12-16" not in wynik.tekst


def test_zaw_nr_w_pierwszym_dniu_roboczym_po_terminie_z_zlecenia_w_piatek_obejmuje_zaplate(conn):
    """Faktura 15.12.2026 na 20 000 zł, zlecenie 18.12 (piątek), waluta 18.12, ZAW-NR 28.12. Siódmy dzień to 25.12
    (święto), a 26-27.12 to weekend i święto, więc ostatni dzień terminu to poniedziałek 28.12: koszt zostaje.
    Przed poprawką termin liczył 10 dni od waluty i koszt wypadał."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/33")
    _zasiej_status_vat(conn, "2026-12-18")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2026-12-18", _RACHUNEK_SPOZA, "h33")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_SPOZA,
        data_zlozenia=date(2026, 12, 28),
        kontekst=kontekst_testowy("zaw-nr test"),
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_zaw_nr_z_data_z_przyszlosci_odmawia_bez_zapisu(conn):
    # ZAW-NR z 27.12.2027 złożony 20.12.2027 to data z przyszłości. Odmowa przed zapisem: nie ma wiersza, który
    # zdjąłby koszt z wyłączenia na zawsze.
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
            conn,
            nip=_NIP_DOSTAWCY,
            rachunek=_RACHUNEK_WYKAZ,
            data_zlozenia=date(2027, 12, 27),
            kontekst=kontekst_testowy("zaw-nr z przyszlosci"),
            dzisiaj=date(2027, 12, 20),
        )

    assert blad.value.kod == "kontrahent.zaw_nr_data_z_przyszlosci"
    assert conn.execute("SELECT COUNT(*) FROM zawiadomienie_zaw_nr").fetchone()[0] == 0


def test_zaw_nr_w_terminie_da_sie_usunac_i_koszt_wraca_do_wylaczenia(conn):
    # Zapłata 10.12.2026 na rachunek spoza wykazu, termin 7 dni minął 15.12.2026 (dziś 28.12.2026). ZAW-NR 13.12.2026
    # mieści się w terminie, więc koszt zostaje. Po usunięciu wpisu bez zawiadomienia termin minął, więc koszt wypada,
    # a w dzienniku zostaje dawny wpis. Dla terminu jeszcze trwającego bez ZAW-NR program nie wyłącza, tylko ostrzega.
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/Z22")
    _zasiej_status_vat(conn, "2026-12-10")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2026-12-10", _RACHUNEK_SPOZA, "h-z22")
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_SPOZA,
        data_zlozenia=date(2026, 12, 13),
        kontekst=kontekst_testowy("zaw-nr w terminie"),
        dzisiaj=date(2026, 12, 28),
    )
    assert uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir").wylaczenia == ()

    (wpis,) = uslugi_kontrahenci.lista_zawiadomien_zaw_nr(conn)
    uslugi_kontrahenci.usun_zawiadomienie_zaw_nr(
        conn, zawiadomienie_id=wpis.id, powod="zly dzien", kontekst=kontekst_testowy("usun zaw-nr")
    )

    assert uslugi_kontrahenci.lista_zawiadomien_zaw_nr(conn) == ()
    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")
    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)
    slad = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'zawiadomienie_zaw_nr_usuniete'"
    ).fetchall()
    assert len(slad) == 1
    assert "2026-12-13" in slad[0][0]


def test_usuniecie_zaw_nr_bez_powodu_albo_bez_wpisu_odmawia(conn):
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK_WYKAZ,
        data_zlozenia=date(2026, 12, 18),
        kontekst=kontekst_testowy("zaw-nr do usuniecia"),
        dzisiaj=date(2026, 12, 28),
    )
    (wpis,) = uslugi_kontrahenci.lista_zawiadomien_zaw_nr(conn)

    with pytest.raises(NieprawidloweDaneError) as bez_powodu:
        uslugi_kontrahenci.usun_zawiadomienie_zaw_nr(
            conn, zawiadomienie_id=wpis.id, powod="   ", kontekst=kontekst_testowy("usun bez powodu")
        )
    with pytest.raises(NieprawidloweDaneError) as bez_wpisu:
        uslugi_kontrahenci.usun_zawiadomienie_zaw_nr(
            conn, zawiadomienie_id=wpis.id + 100, powod="pomylka", kontekst=kontekst_testowy("usun nieistniejacy")
        )

    assert bez_powodu.value.kod == "kontrahent.zaw_nr_brak_powodu"
    assert bez_wpisu.value.kod == "kontrahent.zaw_nr_brak_wpisu"
    assert len(uslugi_kontrahenci.lista_zawiadomien_zaw_nr(conn)) == 1


def test_zaplata_przelewem_przy_obowiazku_mpp_zapowiada_wylaczenie_z_pkt_3():
    """Faktura z obowiązkiem MPP (P_18A = 1) 40 000 zł, zapłacona zwykłym przelewem na rachunek z wykazu.
    Rachunek z wykazu nie zdejmuje wyłączenia z art. 22p ust. 1 pkt 3, więc komunikat wymienia tę przyczynę i nie
    kończy się zdaniem „Koszt nie wymaga korekty”. Kwoty wyłączenia komunikat nie liczy: wyłączenia zostają puste.

    MUTACJA-DOWOD: usunięcie linii o `poza_obowiazkowym_mpp` w `komunikat_kosztu` — tekst znów zawiera „nie wymaga korekty”
    i nie ma „pkt 3”.
    """
    wynik = komunikat_kosztu(
        brutto=Decimal("40000.00"),
        koszt=Decimal("40000.00"),
        data_wystawienia=date(2026, 11, 10),
        platnosci=[
            Platnosc(
                data=date(2026, 12, 5),
                kwota=Decimal("40000.00"),
                w_wykazie=True,
                zlecenie=date(2026, 12, 3),
                dostawca_czynny=True,
                poza_obowiazkowym_mpp=True,
            )
        ],
    )

    assert "art. 22p ust. 1 pkt 3" in wynik.tekst
    assert "Wyłączenie dotyczy tylko kosztu pozycji z załącznika nr 15" in wynik.tekst
    assert "Koszt nie wymaga korekty" not in wynik.tekst
    assert wynik.wylaczenia == ()


def test_zaplata_przelewem_mpp_bez_flagi_nie_dostaje_linii_pkt_3():
    """Zapłata MPP (`zaplata_mpp`) albo faktura bez obowiązku MPP nie ma flagi, więc komunikat nie wspomina pkt 3."""
    wynik = komunikat_kosztu(
        brutto=Decimal("40000.00"),
        koszt=Decimal("40000.00"),
        data_wystawienia=date(2026, 11, 10),
        platnosci=[
            Platnosc(
                data=date(2026, 12, 5),
                kwota=Decimal("40000.00"),
                w_wykazie=True,
                zaplata_mpp=True,
                zlecenie=date(2026, 12, 3),
                dostawca_czynny=True,
            )
        ],
    )

    assert "pkt 3" not in wynik.tekst
    assert "Koszt nie wymaga korekty z tych zapłat." in wynik.tekst


def test_zaplata_mpp_juz_wylaczona_z_innego_tytulu_nie_wylacza_drugi_raz():
    """Ta sama zapłata z flagą obowiązku MPP trafia też do `wylaczenia` z rachunku spoza wykazu bez ZAW-NR.
    Komunikat mówi, że tej części nie wyłącza się drugi raz, i nie dodaje jej do wyłączeń ponownie.

    MUTACJA-DOWOD: liczenie flagi do `wylaczone` (drugie wyłączenie tej samej kwoty) — `wylaczenia` ma 80 000 zł.
    """
    wynik = komunikat_kosztu(
        brutto=Decimal("40000.00"),
        koszt=Decimal("40000.00"),
        data_wystawienia=date(2026, 11, 10),
        platnosci=[
            Platnosc(
                data=date(2026, 12, 5),
                kwota=Decimal("40000.00"),
                w_wykazie=False,
                zlecenie=date(2026, 12, 3),
                dostawca_czynny=True,
                poza_obowiazkowym_mpp=True,
            )
        ],
    )

    assert wynik.wylaczenia == ((2026, 12, Decimal("40000.00")),)
    assert "nie wyłącza się drugi raz" in wynik.tekst
    # Wyłączenie tej zapłaty to spoza wykazu z dostawcą czynnym (pkt 2), a miesiąc to miesiąc zlecenia (12.2026).
    assert "art. 22p ust. 1 pkt 2" in wynik.tekst
    assert "w miesiącu 12.2026" in wynik.tekst
    assert "Zmniejsz koszty w miesiącu 12.2026" in wynik.tekst


def test_zaplata_mpp_bez_znanej_kwoty_nie_znika_z_komunikatu():
    """Zapłata MPP bez kwoty w złotych nie wchodzi do wyłączeń (kwoty nie ma), ale komunikat ma powiedzieć, że
    dotyczy ją pkt 3 i że przez brak kwoty nie podaje się wyłączenia. Bez tego zdania zapłata znika z tekstu.

    MUTACJA-DOWOD: pominięcie `continue` dla kwoty `None` przed sprawdzeniem MPP — tekst nie zawiera „pkt 3” ani
    „nie zna kwoty”, a wyłączenia dalej są puste.
    """
    wynik = komunikat_kosztu(
        brutto=Decimal("40000.00"),
        koszt=Decimal("40000.00"),
        data_wystawienia=date(2026, 11, 10),
        platnosci=[
            Platnosc(
                data=date(2026, 12, 5),
                kwota=None,
                powod_nieustalenia="brak kursu NBP",
                poza_obowiazkowym_mpp=True,
            )
        ],
    )

    assert wynik.wylaczenia == ()
    assert "Nie ustalono kosztu zapłaty z 2026-12-05: brak kursu NBP" in wynik.tekst
    assert "obowiązkiem MPP" in wynik.tekst
    assert "art. 22p ust. 1 pkt 3" in wynik.tekst
    assert "kwoty wyłączenia nie podaję" in wynik.tekst


def _ustaw_xml_z_p18a(conn, faktura_id: int, tmp_path: Path, p18a: str) -> None:
    """Faktura zakupu z XML, w którym P_18A to `p18a` (obowiązek MPP czytany z dokumentu, nie z flagi)."""
    sciezka = tmp_path / f"fz{faktura_id}.xml"
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
        f"<Fa><Adnotacje><P_18A>{p18a}</P_18A></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura_id))
    conn.commit()


@pytest.mark.parametrize(
    ("zaplata_mpp", "ma_zdanie_pkt_3"),
    [(None, False), (0, True), (1, False)],
    ids=["mpp_nieznane", "mpp_nie", "mpp_tak"],
)
def test_faktura_mpp_zaplacona_zwyklym_przelewem_przez_usluge(conn, tmp_path, zaplata_mpp, ma_zdanie_pkt_3):
    """Y05-24 przez `komunikat_kosztu_faktury`: faktura z P_18A = 1 na 40 000,00 zł brutto (netto 32 520,33 zł,
    VAT 7 479,67 zł), zapłacona jednym przelewem na rachunek spoza wykazu.

    Z `zaplata_mpp = 0` komunikat mówi o wyłączeniu z pkt 3 i nie ma „Koszt nie wymaga korekty”. Z `NULL` (nie wiadomo,
    czy przelew poszedł w MPP) komunikat mówi, że nie wiadomo, i też nie kończy się „nie wymaga korekty”. Z `1`
    (MPP) nie ma linii o pkt 3.

    MUTACJA-DOWOD: `not w["zaplata_mpp"]` zamiast `== 0` — przypadek NULL dostaje linię o pkt 3 jak zapłata poza MPP.
    """
    faktura_id = _zasiej_fakture(conn, "40000.00", "2026-10-10", "FZ/MPP-USL")
    _ustaw_xml_z_p18a(conn, faktura_id, tmp_path, "1")
    _zasiej_status_vat(conn, "2026-10-10")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "40000.00", "2026-10-10", _RACHUNEK_SPOZA, "hMPP-USL")
    conn.execute(
        "UPDATE wyciag_pozycja SET zaplata_mpp = ? WHERE faktura_zakupu_id = ?", (zaplata_mpp, faktura_id)
    )
    conn.commit()

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert ("art. 22p ust. 1 pkt 3" in wynik.tekst) is ma_zdanie_pkt_3
    assert "Koszt nie wymaga korekty" not in wynik.tekst
    if zaplata_mpp is None:
        assert "nie wiadomo" in wynik.tekst
    if zaplata_mpp == 0:
        assert "Wyłączenie dotyczy tylko kosztu pozycji z załącznika nr 15" in wynik.tekst
        assert wynik.wylaczenia == ()


def test_zaplata_juz_wylaczona_z_pkt_2_podaje_tytul_i_miesiac_wyłączenia(conn, tmp_path):
    """Recenzja (niska): zapłata z zleceniem 31.03.2026 i walutą 01.04.2026 na rachunek spoza wykazu, bez ZAW-NR,
    dostawca czynny, z flagą MPP. Wyłączenie idzie z pkt 2 w miesiącu zlecenia (03.2026). Zdanie o już wyłączonej
    zapłacie ma wskazać pkt 2 i miesiąc wyłączenia, a nie pkt 3 i miesiąc waluty.

    Kwoty ręcznie: faktura brutto 40 000,00 zł, netto 32 520,33 zł, zapłata 32 520,33 zł (kwota w PLN do kosztu).

    MUTACJA-DOWOD: wzięcie miesiąca z `p.data` zamiast wyłączenia (04.2026) i napis pkt 3 zamiast pkt 2.
    """
    faktura_id = _zasiej_fakture(conn, "40000.00", "2026-03-10", "FZ/MPP-PKT2")
    _ustaw_xml_z_p18a(conn, faktura_id, tmp_path, "1")
    _zasiej_status_vat(conn, "2026-03-31")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "32520.33", "2026-04-01", _RACHUNEK_SPOZA, "hPKT2", data_zlecenia="2026-03-31"
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    assert wynik.wylaczenia == ((2026, 3, Decimal("32520.33")),)
    assert "art. 22p ust. 1 pkt 2" in wynik.tekst
    assert "03.2026" in wynik.tekst
    assert "04.2026" not in wynik.tekst
