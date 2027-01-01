"""Faktura dla nabywcy krajowego bez NIP (BrakID) i faktura do paragonu (FP) przez CLI.

1. Nabywca `brak_id` (bez NIP) dostaje w bazie rodzaj `brak_id` i pusty NIP, a w XML FA(3)
   element `BrakID` zamiast `NIP`. Wiersz rejestru VAT dostaje numer kontrahenta BRAK.
2. Faktura do paragonu (FP) dla konsumenta bez NIP przechodzi i zapisuje się w rejestrze VAT z oznaczeniem FP
   (art. 106b ust. 5 ustawy o VAT dotyczy faktury na rzecz podatnika). FP dla nabywcy z numerem VAT UE albo
   identyfikatorem spoza UE przechodzi tak samo: program przyjmuje oznaczenie FP, a paragon niesie numer nabywcy.
3. Faktura do paragonu z 0 WDT (stawka spoza raportu kasy) to odmowa przed numerem: CLI zwraca 1 i nie zapisuje
   wiersza faktury.

Faktura 1 000,00 zł netto, stawka 23 %: VAT 230,00 zł (1000 × 23 / 100). Wystawienie w trybie
offline, żeby nic nie poszło do KSeF. Dowody czytane z bazy i z pliku XML, nie z komunikatu."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_IBAN_WLASNY = "PL61109010140000071219812874"
_FS = "{http://crd.gov.pl/wzor/2025/06/25/13775/}"


@pytest.fixture
def jdg(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    plik = tmp_path / "config.toml"
    assert main(["--config", str(plik), "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Jan Kowalski",
                 "--iban", _IBAN_WLASNY, "--domyslny"]) == 0
    # Księgowanie przychodu z faktury wymaga remanentu początkowego jako pozycji nr 1 księgi.
    assert main(["--config", str(plik), "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
                 "--wartosc", "0", "--spis-pusty"]) == 0
    return plik


def _baza(plik: Path) -> sqlite3.Connection:
    return db.polacz(plik.parent / "dane" / "k.db")


def _wystaw(plik: Path, *dodatkowe: str) -> int:
    return main([
        "--config", str(plik), "faktury", "wystaw",
        "--rok", "2026",
        "--data", "2026-10-01",
        "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "ul. Testowa 1",
        "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--nazwa", "Anna Nowak",
        "--adres-l1", "ul. Lipowa 2",
        "--adres-l2", "00-002 Kraków",
        "--pozycja", "Usługa:1:szt:1000,00:23",
        "--jst", "nie", "--gv", "nie", "--tryb-vat", "vat",
        "--tryb", "offline",
        "--termin", "2026-10-15",
        "--nabywca-rodzaj-id", "brak_id",
        *dodatkowe,
    ])


def test_brak_id_zapisuje_brakid_w_xml_i_rejestrze_bez_nip(jdg, capsys):
    assert _wystaw(jdg) == 0
    capsys.readouterr()

    conn = _baza(jdg)
    try:
        wiersz = conn.execute(
            "SELECT numer, nabywca_nip, nabywca_rodzaj_id, faktura_do_paragonu, brutto, sciezka_xml "
            "FROM faktura_sprzedazy"
        ).fetchone()
    finally:
        conn.close()
    numer, nip, rodzaj, fp, brutto, sciezka = wiersz
    assert (nip, rodzaj, fp, brutto) == ("", "brak_id", 0, "1230.00")

    drzewo = etree.parse(str(Path(sciezka)))
    dane = drzewo.find(f"{_FS}Podmiot2/{_FS}DaneIdentyfikacyjne")
    assert dane.find(f"{_FS}NIP") is None
    assert dane.find(f"{_FS}BrakID").text == "1"

    # R025#2: numer kontrahenta w rejestrze VAT to BRAK, a kwoty z faktury: 1000,00 netto + 230,00 VAT (23 %).
    conn = _baza(jdg)
    try:
        rejestr = conn.execute(
            "SELECT nr_kontrahenta, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = "
            "(SELECT id FROM faktura_sprzedazy WHERE numer = ?)",
            (numer,),
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in rejestr] == [("BRAK", "1000.00", "230.00")]


def test_fp_dla_konsumenta_niesie_oznaczenie_fp_w_rejestrze(jdg, capsys):
    """Art. 109 ust. 3d ustawy o VAT: faktura do paragonu dla konsumenta też nie zwiększa sprzedaży z kasy,
    więc rejestr musi mieć znacznik FP. Wymóg numeru nabywcy z art. 106b ust. 5 dotyczy tylko podatników."""
    assert _wystaw(jdg, "--fp") == 0, capsys.readouterr().out

    conn = _baza(jdg)
    try:
        assert tuple(
            conn.execute("SELECT nabywca_rodzaj_id, faktura_do_paragonu FROM faktura_sprzedazy").fetchone()
        ) == ("brak_id", 1)
        assert [w[0] for w in conn.execute("SELECT typ_dokumentu FROM rejestr_vat_sprzedaz")] == ["FP"]
    finally:
        conn.close()


def test_fp_z_wdt_odmowa_przed_numerem_w_cli(jdg, capsys):
    """Raport kasy nie niesie sprzedaży 0 WDT, więc FP z tą stawką nie przechodzi: odmowa przed numerem i bez wiersza."""
    rc = main([
        "--config", str(jdg), "faktury", "wystaw",
        "--rok", "2026", "--data", "2026-10-01", "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "ul. Testowa 1", "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--nazwa", "Muster GmbH", "--adres-l1", "Hauptstr. 1", "--adres-l2", "Berlin",
        "--nip", "123456789", "--nabywca-kraj", "DE", "--nabywca-rodzaj-id", "vat_ue",
        "--pozycja", "Towar:1:szt:1000,00:0 WDT",
        "--tryb-vat", "vat", "--tryb", "offline", "--termin", "2026-10-15",
        "--vat-ue-posrednik", "nie", "--fp", "--jst", "nie", "--gv", "nie",
    ])

    assert rc == 1
    assert "raport kasy nie niesie takiej sprzedaży" in capsys.readouterr().out
    conn = _baza(jdg)
    try:
        assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0
    finally:
        conn.close()
