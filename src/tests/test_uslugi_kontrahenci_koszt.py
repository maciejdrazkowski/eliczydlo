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
