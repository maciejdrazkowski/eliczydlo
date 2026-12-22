"""Zapłaty faktury zakupu w walucie faktury i w złotych sprowadzone do jednej waluty (złote, kurs faktury).

Każda wartość oczekiwana jest policzona ręcznie: 4 000 EUR po kursie 4,0000 to 16 000 zł, 1 000 EUR to 4 000 zł,
a reszta po częściowej zapłacie to 3 000 EUR, czyli 12 000 zł. Konta w kartotece mają znaną walutę, bo program
nie zgaduje waluty rachunku."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as kontrahenci_cache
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
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    for iban, waluta in ((_RACHUNEK_PLN, "PLN"), (_RACHUNEK_EUR, "EUR"), (_RACHUNEK_USD, "USD")):
        polaczenie.execute(
            "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
            "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', ?, 'Firma testowa', ?, NULL, ?, 'recznie', 1, 0)",
            (NIP_TESTOWY, iban, waluta),
        )
    polaczenie.commit()
    yield polaczenie
    polaczenie.close()


def _faktura_w_walucie(conn, numer: str, waluta: str, brutto: str, kurs_nbp: str | None) -> int:
    """Faktura zakupu z KSeF w `waluta` (brutto = netto, VAT zero) z kursem NBP z faktury albo bez kursu."""
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
             data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
             waluta, netto, vat, brutto, kurs_nbp, sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', '1122003017', '2026-12-01', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z', ?, ?, '0.00', ?, ?, 'x.xml', 'hash', 'ok')
        """,
        (f"KSEF-{numer}", numer, _NIP_DOSTAWCY, waluta, brutto, brutto, kurs_nbp),
    )
    conn.commit()
    return int(kursor.lastrowid)


def _zasiej_zaplate(conn, faktura: int, kwota: str, dzien: str, rachunek_wlasny: str, hash_: str) -> None:
    """Obciążenie z wyciągu rachunku `rachunek_wlasny`, przypięte do faktury; dzień zlecenia równy dacie waluty."""
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, kontrahent_rachunek, faktura_zakupu_id, pewnosc_dopasowania, data_zlecenia) "
        "VALUES (?, ?, ?, 'Zapłata FZ', 'wyciag.csv', 'csv', ?, ?, ?, 'pewne', ?)",
        (rachunek_wlasny, dzien, f"-{kwota}", hash_, _RACHUNEK_SPOZA, faktura, dzien),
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
    assert blad.value.kod == "zaplata.ponad_brutto"


def test_zaplata_czesciowa_z_rachunku_eur_zostawia_12000_zl(conn):
    """1 000 EUR z rachunku EUR to 4 000 zł. Zostaje 3 000 EUR, czyli 12 000 zł: gotówka 12 000,01 zł to odmowa,
    a gotówka 12 000 zł zamyka fakturę."""
    faktura = _faktura_w_walucie(conn, "FZ/W-2", "EUR", "4000.00", "4,0000")
    _zasiej_zaplate(conn, faktura, "1000.00", "2026-12-15", _RACHUNEK_EUR, "h-w2")

    pozycja = _pozycja_listy(conn, faktura)
    assert not pozycja.zaplacona
    assert pozycja.komunikat_mpp is not None
    assert "Zapłacono 4000,00 zł z 16000,00 zł" in pozycja.komunikat_mpp
    assert "Pozostało 12000,00 zł" in pozycja.komunikat_mpp

    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "12000.01")
    assert blad.value.kod == "zaplata.ponad_brutto"

    _gotowka(conn, faktura, "12000.00")
    assert _pozycja_listy(conn, faktura).zaplacona


def test_zaplata_zlotowa_z_rachunku_pln_liczy_sie_wprost(conn):
    """Przelew 4 000 zł z rachunku PLN na fakturze 4 000 EUR (16 000 zł): zapłacone 4 000 zł, zostaje 12 000 zł."""
    faktura = _faktura_w_walucie(conn, "FZ/W-3", "EUR", "4000.00", "4,0000")
    _zasiej_zaplate(conn, faktura, "4000.00", "2026-12-15", _RACHUNEK_PLN, "h-w3")

    pozycja = _pozycja_listy(conn, faktura)
    assert not pozycja.zaplacona
    assert pozycja.komunikat_mpp is not None
    assert "Pozostało 12000,00 zł" in pozycja.komunikat_mpp

    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "12000.01")
    assert blad.value.kod == "zaplata.ponad_brutto"


def test_komunikat_kosztu_liczy_zaplate_eur_po_kursie_faktury_w_zlotych(conn):
    """Faktura 4 000 EUR po 4,0000 (koszt 16 000 zł). Przelew 1 000 EUR na rachunek spoza wykazu, dostawca czynny,
    bez ZAW-NR: 4 000 zł wypada z kosztów w 12.2026, a nie 1 000 (kwota w EUR porównana ze złotymi)."""
    faktura = _faktura_w_walucie(conn, "FZ/W-4", "EUR", "4000.00", "4,0000")
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip=_NIP_DOSTAWCY, dzien=date(2026, 12, 15), status_vat="Czynny", request_id="MF-TEST-0004"
    )
    _zasiej_zaplate(conn, faktura, "1000.00", "2026-12-15", _RACHUNEK_EUR, "h-w4")

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura)
    assert wynik.wylaczenia == ((2026, 12, Decimal("4000.00")),)


def test_zaplata_z_rachunku_w_innej_walucie_nie_jest_przeliczana(conn):
    """Przelew z rachunku USD na fakturze EUR: program nie zna kursu między tymi walutami, więc nie przelicza.
    Zapis gotówki i komunikat kosztu mówią to wprost, bez zgadniętej kwoty."""
    faktura = _faktura_w_walucie(conn, "FZ/W-5", "EUR", "4000.00", "4,0000")
    _zasiej_zaplate(conn, faktura, "100.00", "2026-12-15", _RACHUNEK_USD, "h-w5")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _gotowka(conn, faktura, "100.00")
    assert blad.value.kod == "zaplata.brak_kursu"

    wynik = uslugi_kontrahenci.komunikat_kosztu_faktury(conn, faktura)
    assert (wynik.wylaczenia, wynik.nieustalone, wynik.ostrzezenia) == ((), (), ())
    assert "nie przelicza na złote" in wynik.tekst
