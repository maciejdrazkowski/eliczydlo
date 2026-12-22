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

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_RACHUNEK_WYKAZ = "61109010140000071219812874"
_RACHUNEK_SPOZA = "10203040506070809010111213"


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
    conn, faktura_id: int, kwota: str, data_waluty: str, rachunek: str, hash_: str
) -> None:
    conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
             typ_zrodla, hash_pozycji, kontrahent_rachunek, faktura_zakupu_id,
             pewnosc_dopasowania)
        VALUES ('PL00', ?, ?, 'Zapłata FZ', 'wyciag.csv', 'csv', ?, ?, ?, 'pewne')
        """,
        (data_waluty, f"-{kwota}", hash_, rachunek, faktura_id),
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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert wynik.wylaczenia == ((2026, 12, Decimal("8000.00")),)


def test_zaw_nr_zapisany_przywraca_koszt_zaplaty_spoza_wykazu(conn):
    """Zapłata 10.02.2027 na 20 000 zł, rachunek spoza wykazu, faktura z
    15.12.2026. Bez ZAW-NR koszt wypada w 02.2027. Po zapisaniu ZAW-NR
    z 13.02.2027 (3 dni od zlecenia przelewu) koszt wraca."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2026-12-15", "FZ/2")
    _zasiej_status_vat(conn, "2027-02-10")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2027-02-10", _RACHUNEK_SPOZA, "h3")

    przed = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)
    assert przed.wylaczenia == ((2027, 2, Decimal("20000.00")),)

    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        conn,
        nip=_NIP_DOSTAWCY,
        rachunek="PL 10 2030 4050 6070 8090 1011 1213",
        data_zlozenia=date(2027, 2, 13),
        kontekst=kontekst_testowy("zaw-nr test"),
    )

    po = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)
    assert po.wylaczenia == ()


def test_faktura_2027_zaplata_spoza_wykazu_nie_wyklucza_kosztu(conn):
    """Faktura 4.01.2027 na 20 000 zł, przelew na rachunek spoza wykazu:
    koszt zostaje, jest tylko ostrzeżenie z art. 117ba OP."""
    faktura_id = _zasiej_fakture(conn, "20000.00", "2027-01-04", "FZ/3")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "20000.00", "2027-01-05", _RACHUNEK_SPOZA, "h4")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

    assert wynik.wylaczenia == ()
    assert len(wynik.ostrzezenia) == 1


def test_zaplata_mpp_z_wyciagu_nie_wyklucza_kosztu(conn):
    """Faktura 15.12.2026 na 18 000 zł, przelew 15.12.2026 na rachunek spoza wykazu. Bez znacznika MPP
    wyklucza 18 000 zł w 12.2026. Pozycja wyciągu oznaczona jako MPP (kolumna `zaplata_mpp`) nie wyklucza."""
    faktura_id = _zasiej_fakture(conn, "18000.00", "2026-12-15", "FZ/6")
    _zasiej_status_vat(conn, "2026-12-15")
    _zasiej_zaplate_z_wyciagu(conn, faktura_id, "18000.00", "2026-12-15", _RACHUNEK_SPOZA, "h6")

    bez_mpp = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)
    assert bez_mpp.wylaczenia == ((2026, 12, Decimal("18000.00")),)

    conn.execute("UPDATE wyciag_pozycja SET zaplata_mpp = 1 WHERE faktura_zakupu_id = ?", (faktura_id,))
    conn.commit()

    z_mpp = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)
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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id)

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
        uslugi_kontrahenci.komunikat_kosztu_faktury(conn, 999)


def test_import_uslug_i_zwolniony_dostawca_nie_wykluczaja_kosztu(conn):
    """Faktura 1.12.2026 na 20 000 zł zapłacona na rachunek spoza wykazu. Przy dostawcy z zagranicy i przy
    dostawcy zwolnionym z VAT koszt zostaje; bez odpowiedzi wykazu komunikat mówi, że nie ustalono."""
    zagraniczna = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/91")
    conn.execute("UPDATE faktura_zakupu SET kraj_dostawcy = 'IE' WHERE id = ?", (zagraniczna,))
    krajowa = _zasiej_fakture(conn, "20000.00", "2026-12-01", "FZ/92")
    _zasiej_zaplate_z_wyciagu(conn, zagraniczna, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h91")
    _zasiej_zaplate_z_wyciagu(conn, krajowa, "20000.00", "2026-12-15", _RACHUNEK_SPOZA, "h92")

    assert uslugi_kontrahenci.komunikat_kosztu_faktury(conn, zagraniczna).wylaczenia == ()
    nieznany = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, krajowa)
    assert (nieznany.wylaczenia, nieznany.nieustalone) == ((), ((2026, 12, Decimal("20000.00")),))
    _zasiej_status_vat(conn, "2026-12-15", "Zwolniony")
    zwolniony = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, krajowa)
    assert (zwolniony.wylaczenia, zwolniony.nieustalone, zwolniony.ostrzezenia) == ((), (), ())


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
