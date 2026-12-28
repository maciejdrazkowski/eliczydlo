"""Wartości z przepisów, które dawniej były stałymi modułów, czyta rejestr reguł.

Każdy klucz ma wartość zgodną z przepisem (cytowanym przy wpisie w rejestrze)
i odmawia na dzień sprzed swojego okna. Skutki sprawdzane są na wyniku funkcji,
nie na samej obecności klucza."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bank import przelew_mpp
from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kontrahenci.bialalista import Platnosc, komunikat_kosztu
from eliczydlo.podatki import momenty
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.rejestr_vat import korekty as rv_korekty
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, oznacz_podmiot


@pytest.mark.parametrize(
    ("klucz", "dzien", "oczekiwana"),
    [
        # Art. 90 ust. 10 pkt 1 i 2 ustawy o VAT: 98 %, 10 000 zł, 2 %.
        (rr.VAT_PROG_PROPORCJI_100, date(2026, 1, 1), Decimal("0.98")),
        (rr.VAT_PROG_NIEODLICZONEGO_UST10, date(2026, 1, 1), Decimal("10000")),
        (rr.VAT_PROG_PROPORCJI_0, date(2026, 1, 1), Decimal("0.02")),
        # Art. 90 ust. 8: obrót poprzedniego roku poniżej 30 000 zł.
        (rr.VAT_PROG_OBROTU_UST8, date(2026, 1, 1), Decimal("30000")),
        # Art. 86a ust. 1: 50 % VAT z pojazdu używanego także poza firmą.
        (rr.VAT_UDZIAL_POJAZDU_MIESZANEGO, date(2026, 1, 1), Decimal("0.5")),
        # Art. 91 ust. 2 i 7a: wartość początkowa powyżej 15 000 zł.
        (rr.VAT_PROG_KORYGOWANIA_SRODKA, date(2026, 1, 1), Decimal("15000")),
        # Art. 89a ust. 1a: 90 dni od terminu płatności.
        (rr.VAT_DNI_ULGI_ZLE_DLUGI, date(2026, 1, 1), Decimal("90")),
        # Art. 103 ust. 1 i 2: deklaracja do 25. dnia.
        (rr.VAT_DZIEN_DEKLARACJI, date(2026, 1, 1), Decimal("25")),
        # Art. 106i ust. 3 pkt 1: faktura za usługę budowlaną w 30 dni.
        (rr.VAT_DNI_FAKTURY_BUDOWLANEJ, date(2026, 1, 1), Decimal("30")),
        # Art. 108a ust. 1a: kwota należności ogółem powyżej 15 000 zł.
        (rr.VAT_PROG_MPP_BRUTTO, date(2026, 8, 25), Decimal("15000.00")),
        # Art. 19 pkt 2 Prawa przedsiębiorców: transakcja powyżej 15 000 zł.
        (rr.PRAWO_PRZEDS_PROG_TRANSAKCJI, date(2026, 12, 15), Decimal("15000")),
        # Art. 117ba § 3 pkt 2 Ordynacji: ZAW-NR w 7 dni.
        (rr.BIALA_LISTA_DNI_ZAW_NR, date(2026, 12, 15), Decimal("7")),
    ],
)
def test_wartosc_z_rejestru_rowna_przepisowi(klucz: str, dzien: date, oczekiwana: Decimal):
    assert rr.wartosc(klucz, dzien) == oczekiwana


@pytest.mark.parametrize(
    "klucz",
    [
        rr.VAT_PROG_PROPORCJI_100,
        rr.VAT_PROG_PROPORCJI_0,
        rr.VAT_PROG_NIEODLICZONEGO_UST10,
        rr.VAT_PROG_OBROTU_UST8,
        rr.VAT_UDZIAL_POJAZDU_MIESZANEGO,
        rr.VAT_PROG_KORYGOWANIA_SRODKA,
        rr.VAT_DNI_ULGI_ZLE_DLUGI,
        rr.VAT_DZIEN_DEKLARACJI,
        rr.VAT_DNI_FAKTURY_BUDOWLANEJ,
        rr.VAT_PROG_MPP_BRUTTO,
        rr.VAT_MPP_NUMER_KSEF_W_KOMUNIKACIE,
    ],
)
def test_klucz_vat_odmawia_przed_wejsciem_ustawy(klucz: str):
    with pytest.raises(PodatkiError):
        rr.wartosc(klucz, date(2004, 4, 30))


@pytest.mark.parametrize(
    "klucz",
    [
        rr.PRAWO_PRZEDS_PROG_TRANSAKCJI,
        rr.BIALA_LISTA_DNI_ZAW_NR,
        rr.BIALA_LISTA_ZAPLATA_SPOZA_WYKAZU_WYKLUCZA_KOSZT,
    ],
)
def test_klucz_z_prawa_przedsiebiorcow_odmawia_przed_30_04_2018(klucz: str):
    with pytest.raises(PodatkiError):
        rr.wartosc(klucz, date(2018, 4, 29))


@pytest.mark.parametrize(
    "klucz",
    [
        rr.VAT_PROG_PROPORCJI_100,
        rr.VAT_PROG_PROPORCJI_0,
        rr.VAT_PROG_NIEODLICZONEGO_UST10,
        rr.VAT_PROG_OBROTU_UST8,
        rr.VAT_UDZIAL_POJAZDU_MIESZANEGO,
        rr.VAT_PROG_KORYGOWANIA_SRODKA,
        rr.VAT_DNI_ULGI_ZLE_DLUGI,
        rr.VAT_DZIEN_DEKLARACJI,
        rr.VAT_DNI_FAKTURY_BUDOWLANEJ,
        rr.VAT_PROG_MPP_BRUTTO,
        rr.PRAWO_PRZEDS_PROG_TRANSAKCJI,
        rr.BIALA_LISTA_DNI_ZAW_NR,
    ],
)
def test_nowe_klucze_nie_wchodza_do_stempla_miesiaca(klucz: str):
    """Stempel zamkniętego miesiąca liczy się z zakresu MIESIECZNY. Nowe klucze
    są w innych zakresach, więc dopisanie ich nie zmienia zamkniętych miesięcy."""
    zakresy = {r.zakres for r in rr.REGULY if r.klucz == klucz}
    assert zakresy
    assert rr.ZAKRES_MIESIECZNY not in zakresy


def test_zaw_nr_siodmy_dzien_w_komunikacie_kosztu():
    """Pozycja zapłacona 10.12.2026 bez rachunku w wykazie: ZAW-NR 17.12 (7 dni) zdejmuje
    wyłączenie kosztu, ZAW-NR 18.12 (8 dni) go nie zdejmuje."""
    faktura = date(2026, 12, 1)
    zaplata = date(2026, 12, 10)
    w_terminie = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=faktura,
        platnosci=[Platnosc(dostawca_czynny=True, data=zaplata, zlecenie=zaplata, kwota=Decimal("8000"), zaw_nr=date(2026, 12, 17))],
    )
    assert w_terminie.wylaczenia == ()
    assert w_terminie.ostrzezenia == ()

    po_terminie = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=faktura,
        platnosci=[Platnosc(dostawca_czynny=True, data=zaplata, zlecenie=zaplata, kwota=Decimal("8000"), zaw_nr=date(2026, 12, 18))],
    )
    assert po_terminie.wylaczenia == ((2026, 12, Decimal("8000")),)


def test_zaw_nr_termin_przesuniety_z_dnia_wolnego_na_nastepny_roboczy():
    """Zlecenie przelewu 18.12.2026 (piątek), od niego biegnie 7-dniowy termin ZAW-NR. Siódmy dzień to 25.12 (święto), potem 26.12 (sobota, też święto) i 27.12
    (niedziela). Art. 12 § 5 OP: koniec terminu to 28.12.2026 (poniedziałek), więc ZAW-NR z 28.12 jest w terminie
    i wyłączenia 8000 zł nie ma. ZAW-NR z 29.12 jest po terminie, więc 8000 zł wyłączone."""
    faktura = date(2026, 12, 1)
    zaplata = date(2026, 12, 18)
    w_terminie = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=faktura,
        platnosci=[Platnosc(dostawca_czynny=True, data=zaplata, zlecenie=zaplata, kwota=Decimal("8000"), zaw_nr=date(2026, 12, 28))],
    )
    assert w_terminie.wylaczenia == ()
    assert w_terminie.ostrzezenia == ()

    po_terminie = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=faktura,
        platnosci=[Platnosc(dostawca_czynny=True, data=zaplata, zlecenie=zaplata, kwota=Decimal("8000"), zaw_nr=date(2026, 12, 29))],
    )
    assert po_terminie.wylaczenia == ((2026, 12, Decimal("8000")),)


_NIP_DOSTAWCY = "1112223332"
_RACHUNEK_SPOZA = "10203040506070809010111213"
# Konto własne z walutą PLN w kartotece: bez niego program nie wie, w jakiej walucie był wyciąg.
_RACHUNEK_WLASNY_PLN = "PL27114020040000300201355387"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.mark.parametrize(("zlozenie", "w_terminie"), [("2026-12-17", True), ("2026-12-18", False)])
def test_zaw_nr_siodmy_dzien_w_terminie_a_osmy_nie(conn, zlozenie, w_terminie):
    """Faktura z 2026 na 20 000 zł, zapłata zlecona 10.12.2026 na rachunek spoza wykazu (dostawca czynny). ZAW-NR
    17.12 to 7 dni od zlecenia: przywraca koszt i nie ma ostrzeżenia. ZAW-NR 18.12 to 8 dni: koszt 20 000 zł wypada
    w 12.2026 i jest ostrzeżenie (art. 22p ust. 4 pkt 1 PIT i art. 117ba § 3 pkt 2 OP w brzmieniu do 31.12.2026).
    Wykaz 10.12 odmówił rachunku (przypisany = 0), więc brak potwierdzenia jest jawny, a nie brakiem wiersza.
    Wartości liczone ręcznie: 10.12 + 7 dni = 17.12, 10.12 + 8 dni = 18.12."""
    faktura_id = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, '2026-12-01',
                '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z',
                '2026-12-01T10:00:00Z', 'PLN', '20000.00', '0.00', '20000.00',
                'x.xml', 'hash', 'ok')
        """,
        ("KSEF-FZ-1", "FZ/1", _NIP_DOSTAWCY, NIP_TESTOWY),
    ).lastrowid
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip=_NIP_DOSTAWCY, dzien=date(2026, 12, 10), status_vat="Czynny", request_id="MF-TEST-ZAW-NR"
    )
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nazwa, iban, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', 'Testowa firma', ?, 'PLN', 'recznie', 1, 0)",
        (_RACHUNEK_WLASNY_PLN,),
    )
    conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
             typ_zrodla, hash_pozycji, kontrahent_rachunek, faktura_zakupu_id,
             pewnosc_dopasowania, data_zlecenia)
        VALUES (?, '2026-12-10', '-20000.00', 'Zapłata FZ', 'wyciag.csv', 'csv',
                'h-zaw-nr-1', ?, ?, 'pewne', '2026-12-10')
        """,
        (_RACHUNEK_WLASNY_PLN, _RACHUNEK_SPOZA, faktura_id),
    )
    conn.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany, "
        "request_id) VALUES (?, ?, ?, '2026-12-10', 0, 'MF-TEST-ZAW-NR-ODMOWA')",
        (_NIP_DOSTAWCY, _RACHUNEK_SPOZA, _RACHUNEK_SPOZA),
    )
    conn.execute(
        "INSERT INTO zawiadomienie_zaw_nr (nip, rachunek_znormalizowany, data_zlozenia) VALUES (?, ?, ?)",
        (_NIP_DOSTAWCY, _RACHUNEK_SPOZA, zlozenie),
    )
    conn.commit()

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura_id, rodzaj_ksiegi="kpir")

    if w_terminie:
        assert wynik.wylaczenia == ()
        assert wynik.ostrzezenia == ()
        assert "Koszt nie wymaga korekty" in wynik.tekst
    else:
        assert wynik.wylaczenia == ((2026, 12, Decimal("20000.00")),)
        assert len(wynik.ostrzezenia) == 1


def test_progu_15000_nie_przekracza_dokladnie_15000():
    """Art. 19 pkt 2 Prawa przedsiębiorców: wartość PRZEKRACZAJĄCA 15 000 zł. Dokładnie
    15 000 zł nie wywołuje żadnego wyłączenia ani ostrzeżenia."""
    na_granicy = komunikat_kosztu(
        brutto=Decimal("15000"),
        koszt=Decimal("15000"),
        data_wystawienia=date(2026, 12, 1),
        platnosci=[Platnosc(dostawca_czynny=True, data=date(2026, 12, 10), zlecenie=date(2026, 12, 10), kwota=Decimal("15000"))],
    )
    assert na_granicy.wylaczenia == ()
    assert na_granicy.ostrzezenia == ()

    ponad = komunikat_kosztu(
        brutto=Decimal("15000.01"),
        koszt=Decimal("15000.01"),
        data_wystawienia=date(2026, 12, 1),
        platnosci=[Platnosc(dostawca_czynny=True, data=date(2026, 12, 10), zlecenie=date(2026, 12, 10), kwota=Decimal("15000.01"))],
    )
    assert ponad.wylaczenia == ((2026, 12, Decimal("15000.01")),)


def test_zaplata_spoza_wykazu_wyklucza_koszt_tylko_dla_faktur_sprzed_2027():
    """Ta sama zapłata spoza wykazu: faktura z 2026 wyłącza koszt, faktura z 2027 tylko
    rodzi ostrzeżenie (DU/2026/1371 art. 3 ust. 2 liczy się z daty wystawienia)."""
    przed = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=date(2026, 12, 31),
        platnosci=[Platnosc(dostawca_czynny=True, data=date(2026, 12, 20), zlecenie=date(2026, 12, 20), kwota=Decimal("8000"))],
    )
    assert przed.wylaczenia == ((2026, 12, Decimal("8000")),)

    od_2027 = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=date(2027, 1, 4),
        platnosci=[Platnosc(dostawca_czynny=True, data=date(2027, 1, 10), zlecenie=date(2027, 1, 10), kwota=Decimal("8000"))],
    )
    assert od_2027.wylaczenia == ()
    assert len(od_2027.ostrzezenia) == 1


def test_numer_ksef_w_komunikacie_mpp_od_1_stycznia_2027():
    assert przelew_mpp.numer_ksef_w_komunikacie(date(2026, 12, 31)) is False
    assert przelew_mpp.numer_ksef_w_komunikacie(date(2027, 1, 1)) is True


def test_udzial_pojazdu_i_proporcja_odmawiaja_przed_wejsciem_ustawy():
    with pytest.raises(PodatkiError):
        rr.wartosc(rr.VAT_UDZIAL_POJAZDU_MIESZANEGO, date(2004, 4, 30))
    with pytest.raises(PodatkiError):
        rv_korekty.korekta_proporcji_ust10(
            Decimal("0.99"), Decimal("100"), na_dzien=date(2004, 4, 30)
        )


def test_ulga_zle_dlugi_liczy_90_dni_z_rejestru():
    """10.01.2027 + 90 dni = 10.04.2027, czyli okres korekty to kwiecień 2027."""
    assert rv_korekty.okres_ulgi_zle_dlugi(date(2027, 1, 10)) == "2027-04"


def test_termin_faktury_budowlanej_30_dni_od_wykonania():
    """Usługa budowlana wykonana 1.09.2026: faktura najpóźniej 1.10.2026 (art. 106i ust. 3 pkt 1)."""
    assert momenty.termin_wystawienia_faktury(
        date(2026, 9, 1), usluga_budowlana=True, nabywca_rodzaj_id="nip"
    ) == date(2026, 10, 1)
