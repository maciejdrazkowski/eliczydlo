"""Testy ostrzeżeń PRZED zapłatą zakupów: `uslugi.kontrahenci
.ostrzezenia_przed_zaplata_zakupow` i karty w skrzynce pracy
(`kontrola:zaplata-*`). Rachunek sprzedawcy czytany jest z DOKUMENTU
faktury (elementy `Platnosc/RachunekBankowy/NrRB`), a dokumenty w
zasiewie używają przestrzeni nazw FA(3) wersji 2023 — czytanie po
nazwach lokalnych ma być odporne na wersje schematu."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

RACHUNEK_NOWY = "61109010140000071219812874"
RACHUNEK_STARY = "24114010820000321005123456"

_SZABLON_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Fa xmlns="http://crd.gov.pl/wzor/2023/06/29/12648/">\n'
    "  <Naglowek/>\n"
    "  <Platnosc>\n"
    "    <RachunekBankowy>\n"
    "      <NrRB>{rachunek}</NrRB>\n"
    "    </RachunekBankowy>\n"
    "  </Platnosc>\n"
    "</Fa>\n"
)



def _dodaj_fakture_zakupu(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    numer: str,
    nip: str,
    rachunek: str | None,
    data: str = "2026-11-10",
) -> int:
    sciezka_xml = ""
    if rachunek is not None:
        plik = tmp_path / f"{numer.replace('/', '_')}.xml"
        plik.write_text(_SZABLON_XML.format(rachunek=rachunek), encoding="utf-8")
        sciezka_xml = str(plik)
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto, sciezka_xml, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, ?, '2026-11-10T10:00:00Z',
                '2026-11-10T10:00:00Z', '2026-11-10T10:00:00Z', 'PLN',
                '813.01', '186.99', '1000.00', ?, 'ok')
        """,
        (f"KSEF-{numer}", numer, nip, NIP_TESTOWY, data, sciezka_xml),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def _dopasuj_do_wyciagu(conn: sqlite3.Connection, faktura_zakupu_id: int, data: str) -> None:
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, faktura_zakupu_id
        ) VALUES ('PL61', ?, '-1000.00', 'zapłata faktury', 'w.mt940',
                  'mt940', ?, ?)
        """,
        (data, f"hash-{faktura_zakupu_id}", faktura_zakupu_id),
    )
    conn.commit()


def _dodaj_sprawdzenie(
    conn: sqlite3.Connection,
    *,
    nip: str,
    rachunek_znormalizowany: str,
    przypisany: int,
    data_sprawdzenia: str = "2026-12-01",
) -> None:
    conn.execute(
        """
        INSERT INTO weryfikacja_rachunku
            (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia,
             przypisany, request_id, request_datetime)
        VALUES (?, 'PL ' || ?, ?, ?, ?, 'req', '2026-12-01 09:00:00')
        """,
        (nip, rachunek_znormalizowany, rachunek_znormalizowany, data_sprawdzenia, przypisany),
    )
    conn.commit()


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {
                "kod_urzedu_skarbowego": "2213",
                "nip_pracodawcow": ["9999999999"],
            },
            "jpk": {"kwota_przychodu_2024": "1000"},
            "sciezki": {
                "baza_danych": "dane/k.db",
                "eksport": "dane/eksport",
                "biezace": "biezace",
            },
        },
    )


def test_rachunki_z_dokumentu_sa_znormalizowane_i_odporne_na_przestrzen_nazw(
    conn, tmp_path
):
    identyfikator = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek="PL " + RACHUNEK_NOWY
    )

    assert uslugi_kontrahenci.rachunki_faktury_zakupu(conn, identyfikator) == (
        RACHUNEK_NOWY,
    )


def test_rachunki_z_dokumentu_bez_pliku_sa_puste(conn, tmp_path):
    identyfikator = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=None
    )

    assert uslugi_kontrahenci.rachunki_faktury_zakupu(conn, identyfikator) == ()
    assert uslugi_kontrahenci.rachunki_faktury_zakupu(conn, 999999) == ()


def test_odmowne_sprawdzenie_wykazu_daje_karte_spoza_wykazu(conn, cfg, tmp_path):
    identyfikator = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=0
    )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn)
    assert len(ostrzezenia) == 1
    assert ostrzezenia[0].rodzaj == "spoza_wykazu"
    assert ostrzezenia[0].rachunek == RACHUNEK_NOWY
    assert ostrzezenia[0].faktura_zakupu_id == identyfikator

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 7))
    klucze = {p.identyfikator for p in wynik.pozycje}
    assert f"kontrola:zaplata-spoza-wykazu:{identyfikator}" in klucze
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator.startswith("kontrola:zaplata-spoza-wykazu")
    )
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert "SPOZA wykazem MF" in pozycja.tytul
    assert "art. 22p ust. 1 ustawy o PIT" in pozycja.zdanie


def test_inny_rachunek_niz_poprzednia_platnosc_daje_karte(conn, cfg, tmp_path):
    """Poprzednia płatność temu samemu sprzedawcy szła na stary rachunek;
    nowa faktura wskazuje inny. Porównanie bierze dokument OSTATNIEJ
    opłaconej faktury (po dacie waluty pozycji wyciągu)."""
    poprzednia = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_STARY
    )
    _dopasuj_do_wyciagu(conn, poprzednia, "2026-10-05")
    nowa = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/2", nip="7250001018", rachunek=RACHUNEK_NOWY
    )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn)

    assert [(o.rodzaj, o.rachunek, o.rachunek_poprzedni) for o in ostrzezenia] == [
        ("inny_rachunek", RACHUNEK_NOWY, RACHUNEK_STARY)
    ]
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 7))
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator.startswith("kontrola:zaplata-inny-rachunek")
    )
    assert pozycja.tytul.endswith("inny niż przy ostatniej płatności")
    assert RACHUNEK_STARY in pozycja.zdanie


def test_ten_sam_rachunek_i_dodatnie_sprawdzenie_nie_daja_karty(conn, cfg, tmp_path):
    poprzednia = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dopasuj_do_wyciagu(conn, poprzednia, "2026-10-05")
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=1
    )
    nowa = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/2", nip="7250001018", rachunek=RACHUNEK_NOWY
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn) == ()
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 7))
    assert not [p for p in wynik.pozycje if p.identyfikator.startswith("kontrola:zaplata-")]


def test_faktura_oplacona_nie_daje_karty_nawet_ze_zmiana_rachunku(conn, cfg, tmp_path):
    """Ostrzeżenie służy PRZED zapłatą: faktura, którą już zapłacono
    (pozycja wyciągu), nie wraca do skrzynki."""
    faktura = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dopasuj_do_wyciagu(conn, faktura, "2026-12-05")
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=0
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn) == ()


def test_bez_sprawdzenia_i_bez_poprzedniej_platnosci_nie_ma_karty(conn, cfg, tmp_path):
    """Pierwsza faktura nowego sprzedawcy bez żadnego sprawdzenia: program
    niczego nie wie, więc niczego nie twierdzi. Ekrany zakupów mają swoją
    kartę progu 15 000 zł dla braku POTWIERDZENIA."""
    _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn) == ()
