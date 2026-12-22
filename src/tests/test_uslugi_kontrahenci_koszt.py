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
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_RACHUNEK_WYKAZ = "61109010140000071219812874"
_RACHUNEK_SPOZA = "10203040506070809010111213"
_RACHUNEK_WLASNY_PLN = "PL61109010140000071219812874"
_RACHUNEK_WLASNY_EUR = "PL02101000710000000000000099"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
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


def _zasiej_zaplate_z_wyciagu(
    conn,
    faktura_id: int,
    kwota: str,
    data_waluty: str,
    rachunek: str,
    hash_: str,
    data_zlecenia: str | None = None,
    rachunek_wlasny: str = "PL00",
) -> int:
    """Zapłata z wyciągu. Bez podanej daty zlecenia przelewu przyjmuje się datę waluty, jak w testach sprzed
    `data_zlecenia`; test bez daty zeruje kolumnę osobno. Zwraca id pozycji wyciągu."""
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
    """Faktura 5 000 EUR, kurs VAT 4,30 (dzień wystawienia, bez wykonania i zapłaty), brutto w złotych 21 500 zł.
    Gotówka 21 750 zł (kurs dnia zapłaty 4,35) przechodzi, bo faktura jeszcze nie jest pokryta. Po niej 100 zł to
    odmowa: faktura jest już opłacona. Przed poprawką 21 750 zł było odmową od limitu po kursie VAT."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2027-02-20", "FZ/EUR")
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', netto = '5000.00', vat = '0.00', kurs_nbp = '4,3000' WHERE id = ?",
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


def test_ta_sama_gotowka_za_fakture_w_walucie_drugi_raz_odmawia(conn):
    """Faktura 5 000 EUR, brutto po kursie VAT 4,30 to 21 500 zł. Gotówka 21 000 zł (kurs dnia zapłaty 4,20) nie pokrywa
    jeszcze tej kwoty, więc powtórzony wpis przechodził i podwajał wyłączenie kosztu do 42 000 zł."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2027-02-20", "FZ/EUR")
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', netto = '5000.00', vat = '0.00', kurs_nbp = '4,3000' WHERE id = ?",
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
    )

    assert zwrot == Decimal("1234.56")
    zapisana = conn.execute("SELECT kwota FROM zaplata_bez_rachunku").fetchone()[0]
    assert zapisana == "1234.56"


def test_zaw_nr_odrzuca_rachunek_bez_26_cyfr(conn):
    with pytest.raises(NieprawidloweDaneError):
        uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
            conn,
            nip=_NIP_DOSTAWCY,
            rachunek="PL 12 3456",
            data_zlozenia=date(2027, 2, 13),
            kontekst=kontekst_testowy("zaw-nr krotki"),
        )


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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, druga)

    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_faktura_w_euro_liczy_prog_i_koszt_w_zlotych_po_kursie_nbp(conn):
    """Faktura 15.12.2026 na 5 000 EUR, kurs NBP 4,2000 zł: to 21 000 zł, więc przekracza
    15 000 zł. Zapłata 5 000 EUR na rachunek spoza wykazu wyłącza koszt w 12.2026 w równowartości
    21 000 zł. Bez przeliczenia próg widziałby 5 000 i nie oceniałby nic."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/11")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.2000' WHERE id = ?", (faktura_id,))
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_rachunek_wlasny(conn, _RACHUNEK_WLASNY_EUR, "EUR")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "5000.00", "2026-12-15", _RACHUNEK_SPOZA, "h9", rachunek_wlasny=_RACHUNEK_WLASNY_EUR
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert wynik.wylaczenia == ((2026, 12, Decimal("21000.00")),)
    assert "nie przekracza" not in wynik.tekst


def test_faktura_w_euro_zaplacona_z_rachunku_pln_liczy_koszt_z_czesci_faktury_po_kursie_nbp(conn):
    """Faktura 15.12.2026 na 5 000 EUR, kurs NBP 4,2000 zł (21 000 zł). Przelew 21 300 zł z rachunku w złotych
    (kurs banku wyższy). Wiersz różnicy kursowej: ta zapłata pokrywa 5 000 EUR. Koszt to 5 000 EUR po kursie NBP,
    czyli 21 000 zł. Nie 21 300 zł z wyciągu i nie 89 460 zł (21 300 razy 4,2000)."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/40")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.2000' WHERE id = ?", (faktura_id,))
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_rachunek_wlasny(conn, _RACHUNEK_WLASNY_PLN, "PLN")
    pozycja_id = _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "21300.00", "2026-12-15", _RACHUNEK_SPOZA, "h40", rachunek_wlasny=_RACHUNEK_WLASNY_PLN
    )
    _zasiej_roznice_kursowa(conn, pozycja_id, faktura_id, "5000.00")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert wynik.wylaczenia == ((2026, 12, Decimal("21000.00")),)


def test_faktura_w_euro_zaplata_z_rachunku_pln_bez_wiersza_roznicy_nie_jest_oceniana(conn):
    """Ta sama faktura i rachunek w złotych, ale bez wiersza różnicy kursowej: nie wiadomo, jaką częścią faktury
    była zapłata. Program nie mnoży kwoty z wyciągu ani nie zgaduje kwoty w euro: "Nie ustalono kosztu", bez wyłączeń."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/41")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.2000' WHERE id = ?", (faktura_id,))
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_rachunek_wlasny(conn, _RACHUNEK_WLASNY_PLN, "PLN")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "21300.00", "2026-12-15", _RACHUNEK_SPOZA, "h41", rachunek_wlasny=_RACHUNEK_WLASNY_PLN
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert "Nie ustalono kosztu zapłaty z 2026-12-15" in wynik.tekst
    assert wynik.wylaczenia == ()


def test_faktura_w_euro_zaplata_z_rachunku_bez_waluty_w_kartotece_nie_jest_oceniana(conn):
    """Rachunek własny pozycji nie ma wpisu w kartotece, więc nie wiadomo, w jakiej walucie był wyciąg.
    Program nie zgaduje złotych: "Nie ustalono kosztu", bez wyłączeń."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/42")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.2000' WHERE id = ?", (faktura_id,))
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "5000.00", "2026-12-15", _RACHUNEK_SPOZA, "h42")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert "Nie ustalono kosztu zapłaty z 2026-12-15" in wynik.tekst
    assert wynik.wylaczenia == ()


def test_faktura_w_euro_zaplata_z_rachunku_pln_bez_wiersza_nie_blokuje_oceny_reszty(conn):
    """Faktura 15.12.2026 na 5 000 EUR, kurs NBP 4,2000 zł (21 000 zł, powyżej progu). Zapłata z rachunku
    w złotych (16 900 zł na wyciągu) nie ma wiersza różnicy kursowej, więc jej kwoty program nie zna i jej nie
    ocenia. Zapłata 1 000 EUR z rachunku w euro to 4 200 zł po kursie NBP i idzie na rachunek spoza wykazu bez ZAW-NR,
    przy czynnym dostawcy: wyłączenie 4 200 zł w 12.2026 i ostrzeżenie art. 117ba. Nieustalona zapłata nie wchodzi do żadnej sumy."""
    faktura_id = _zasiej_fakture(conn, "5000.00", "2026-12-15", "FZ/43")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.2000' WHERE id = ?", (faktura_id,))
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_status_vat(conn, "2026-12-16")
    _zasiej_rachunek_wlasny(conn, _RACHUNEK_WLASNY_PLN, "PLN")
    _zasiej_rachunek_wlasny(conn, _RACHUNEK_WLASNY_EUR, "EUR")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "16900.00", "2026-12-15", _RACHUNEK_SPOZA, "h43a", rachunek_wlasny=_RACHUNEK_WLASNY_PLN
    )
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "1000.00", "2026-12-16", _RACHUNEK_SPOZA, "h43b", rachunek_wlasny=_RACHUNEK_WLASNY_EUR
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert "Nie ustalono kosztu zapłaty z 2026-12-15" in wynik.tekst
    assert wynik.wylaczenia == ((2026, 12, Decimal("4200.00")),)
    assert len(wynik.ostrzezenia) == 1
    assert "2026-12-16" in wynik.ostrzezenia[0]


def test_faktura_w_euro_ponizej_progu_nie_ocenia_zaplat_bez_wiersza_roznicy(conn):
    """Faktura 15.12.2026 na 1 000 EUR, kurs NBP 4,2000 zł: 4 200 zł, poniżej 15 000 zł. Zapłata z rachunku
    w złotych bez wiersza różnicy nie zmienia wyniku: próg wypada przed oceną zapłat, więc nie ma
    "Nie ustalono kosztu" ani wyłączeń."""
    faktura_id = _zasiej_fakture(conn, "1000.00", "2026-12-15", "FZ/44")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.2000' WHERE id = ?", (faktura_id,))
    conn.commit()
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_rachunek_wlasny(conn, _RACHUNEK_WLASNY_PLN, "PLN")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "4300.00", "2026-12-15", _RACHUNEK_SPOZA, "h44", rachunek_wlasny=_RACHUNEK_WLASNY_PLN
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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

    przed = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert przed.wylaczenia == ()
    assert przed.bez_daty == ((2026, 12, Decimal("20000.00")),)
    assert "Nie ustalono, czy zapłata" in przed.tekst

    bank_dopasowanie.ustaw_date_zlecenia(conn, pozycja_id, data_zlecenia=date(2026, 12, 15))

    po = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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

    komunikat = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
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
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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
    bez_skutku = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, zagraniczna)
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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)
    assert wynik.bez_daty == ()


def test_lista_do_zaplaty_bez_tytulu_dla_zaplaconej_i_bez_pominietej(conn):
    """Trzy faktury po 20 000 zł jednego dostawcy: zapłacona zostaje bez tytułu przelewu, pominięta znika,
    a nieopłacona ma tytuł i nie dostaje przelewu zbiorczego z zapłaconą."""
    zaplacona, pominieta, czeka = (
        _zasiej_fakture(conn, "20000.00", "2026-12-01", numer) for numer in ("FZ/81", "FZ/82", "FZ/83")
    )
    # Lista liczy zapłaty w walucie faktury, więc rachunek wyciągu musi mieć walutę w kartotece.
    _zasiej_rachunek_wlasny(conn, "PL00", "PLN")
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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_komunikaty_o_statusie_vat_i_wykazie_podaja_dzien_zlecenia_a_nie_waluty(conn):
    """Faktura 10.12.2026 na 20 000 zł, zlecenie 15.12.2026, waluta 16.12.2026, bez wpisu statusu VAT ani wykazu.
    Status VAT i wykaz ocenia się na dzień zlecenia, więc komunikat ma wskazywać 15.12.2026 (ostrzeżenie i „Nie ustalono”),
    a nie datę waluty 16.12.2026, której program nie ocenia."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-10", "FZ/70")
    _zasiej_zaplate_z_wyciagu(
        conn, faktura_id, "20000.00", "2026-12-16", _RACHUNEK_SPOZA, "h70", data_zlecenia="2026-12-15"
    )

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()
