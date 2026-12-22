"""Metoda kasowa VAT od wystawienia faktury do JPK_V7K za II kwartał 2027 (art. 21 ust. 1 ustawy o VAT).

Liczby policzone ręcznie: faktura z 15.03.2027, netto 10 000,00 zł, VAT 2 300,00 zł (23 %), brutto
12 300,00 zł. Zapłata 4 000,00 zł z 10.05.2027 daje:
- VAT 2 300 × 4 000 / 12 300 = 747,97 zł (K_20),
- netto 10 000 × 4 000 / 12 300 = 3 252,03 zł (K_19).
Nabywca nie jest czynnym podatnikiem z wykazu, więc reszta 8 300 zł przypada w 180. dniu od
wykonania (11.09.2027, pkt 2) i nie wchodzi do II kwartału.

Faktura idzie w trybie offline: wysyłki do KSeF nie ma, a faktura i tak dostaje XML FA(3) z P_16 = 1.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_profil_vat

_IBAN_WLASNY = "PL61109010140000071219812874"
_NS = "{http://crd.gov.pl/wzor/2025/12/19/14089/}"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2027-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    finally:
        conn.close()
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _wystaw_fakture_kasowa(repo: Path) -> int:
    return _uruchom(
        repo,
        "faktury",
        "wystaw",
        "--rok",
        "2027",
        "--data",
        "2027-03-15",
        "--miejsce",
        "Warszawa",
        "--sprzedawca-adres-l1",
        "ul. Testowa 1",
        "--sprzedawca-adres-l2",
        "00-001 Warszawa",
        "--nip",
        "1111111111",
        "--nazwa",
        "Kontrahent Testowy",
        "--adres-l1",
        "ul. Nabywcy 2",
        "--adres-l2",
        "00-002 Warszawa",
        "--pozycja",
        "Usługa testowa:1:szt:10000.00:23",
        "--tryb-vat",
        "vat",
        "--tryb",
        "offline",
    )


def _przygotuj_kpir_i_nabywce(repo: Path) -> None:
    """Remanent początkowy 2027 (KPiR przyjmuje fakturę tylko z nim) i nabywca z wykazu jako
    niezarejestrowany: od tego zależy 180-dniowy termin reszty (art. 21 ust. 1 pkt 2)."""
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
        conn.execute(
            "INSERT INTO kontrahenci_cache (nip, nazwa, adres, data_zapisu, status_vat) "
            "VALUES ('1111111111', 'Kontrahent Testowy', 'ul. Nabywcy 2, 00-002 Warszawa', "
            "'2027-03-01', 'niezarejestrowany')"
        )
        conn.execute(
            "INSERT INTO status_vat_dostawcy_na_dzien (nip, dzien, status_vat, request_id) "
            "VALUES ('1111111111', '2027-03-15', 'niezarejestrowany', 'TEST-E2E-DZIEN-DOSTAWY')"
        )
        # Sprzedaż w I kwartale 2027 jest > 0, więc limit małego podatnika w trakcie roku wymaga kursu (art. 21 ust. 4).
        conn.execute(
            "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
            "VALUES (2027, '2026-10-01', '4.30', '193/A/NBP/2026', '2026-10-01')"
        )
        conn.commit()
    finally:
        conn.close()


def test_faktura_kasowa_zaplata_i_jpk_v7k_za_ii_kwartal_2027(repo, capsys):
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_WLASNY, "--domyslny") == 0
    assert _uruchom(repo, "podatki", "profil", "ustaw-metode-kasowa", "--id", "1", "--metoda-kasowa", "tak") == 0
    capsys.readouterr()
    _przygotuj_kpir_i_nabywce(repo)

    assert _wystaw_fakture_kasowa(repo) == 0

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        sciezka_xml = conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = 1").fetchone()[0]
    finally:
        conn.close()
    faktura = etree.parse(sciezka_xml).getroot()
    assert faktura.find(f".//{{*}}P_16").text == "1"

    assert _uruchom(repo, "podatki", "vat-kasowy", "zaplata", "--faktura", "1", "--data", "2027-05-10", "--kwota", "4000,00") == 0

    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        # Ewidencja pliku to jego miesiąc: sprzedaż z 10.05 wchodzi do pliku maja, pierwszego miesiąca II kwartału.
        maj = uslugi_jpk.generuj_v7k(cfg, conn, "2027-05", kontekst=kontekst_testowy(), uzasadnienie=None)
        # Plik czerwca zamyka kwartał i niesie P_39. Deklaracja za marzec 2027 leży poza programem, a w I kwartale
        # nie było zapłaty ani zakupu, więc nadwyżka wpisana jawnie to zero (program nie zgaduje P_39).
        uslugi_jpk.ustaw_nadwyzke_otwarcia(conn, "2027-06", "0", kontekst=kontekst_testowy())
        # Reszta 8 300 zł przypada dopiero 11.09.2027, więc nie ma jej w tym pliku.
        uslugi_jpk.generuj_v7k(cfg, conn, "2027-06", kontekst=kontekst_testowy(), uzasadnienie=None)
    finally:
        conn.close()
    jpk = etree.fromstring(maj.xml_bytes)
    assert jpk.find(f".//{_NS}K_19").text == "3252.03"
    assert jpk.find(f".//{_NS}K_20").text == "747.97"

    # Pomyłka we wpisie ma drogę wycofania: zapłata znika z listy, a kolejna generacja nie ma jej VAT.
    capsys.readouterr()
    assert _uruchom(repo, "podatki", "vat-kasowy", "lista") == 0
    assert "sprzedaz #1  2027-05-10  4000" in capsys.readouterr().out
    assert _uruchom(repo, "podatki", "vat-kasowy", "cofnij", "--rodzaj", "sprzedaz", "--id", "1") == 0
    assert _uruchom(repo, "podatki", "vat-kasowy", "cofnij", "--rodzaj", "sprzedaz", "--id", "1") == 1
    capsys.readouterr()
    assert _uruchom(repo, "podatki", "vat-kasowy", "lista") == 0
    assert "Brak zapłat" in capsys.readouterr().out


def test_cli_zaplata_zakupu_odmawia_gdy_zakup_nie_jest_kasowy(repo, capsys):
    assert _uruchom(repo, "podatki", "vat-kasowy", "zaplata-zakup", "--faktura", "1", "--data", "2027-05-10", "--kwota", "1150,00") == 1
    assert "nie jest na metodzie kasowej nabywcy" in capsys.readouterr().out


def _wystaw_do_nabywcy(repo: Path, *argv: str) -> int:
    """Faktura z 15.03.2027 w trybie offline; nabywcę i pozycję podaje wywołujący."""
    return _uruchom(
        repo,
        "faktury",
        "wystaw",
        "--rok",
        "2027",
        "--data",
        "2027-03-15",
        "--miejsce",
        "Warszawa",
        "--sprzedawca-adres-l1",
        "ul. Testowa 1",
        "--sprzedawca-adres-l2",
        "00-001 Warszawa",
        "--nazwa",
        "Kontrahent Testowy",
        "--adres-l1",
        "ul. Nabywcy 2",
        "--adres-l2",
        "00-002 Warszawa",
        "--tryb",
        "offline",
        *argv,
    )


def _xml_faktury(repo: Path, faktura_id: int) -> etree._Element:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        sciezka_xml = conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    finally:
        conn.close()
    return etree.parse(sciezka_xml).getroot()


def _wiersz_rejestru_sprzedazy(repo: Path, faktura_id: int) -> tuple:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return conn.execute(
            "SELECT okres, kasowa, nabywca_czynny, k_21 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
            (faktura_id,),
        ).fetchone()
    finally:
        conn.close()


def _profil_kasowy_z_kpir(repo: Path, capsys) -> None:
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_WLASNY, "--domyslny") == 0
    assert _uruchom(repo, "podatki", "profil", "ustaw-metode-kasowa", "--id", "1", "--metoda-kasowa", "tak") == 0
    capsys.readouterr()
    _przygotuj_kpir_i_nabywce(repo)


def test_wdt_na_metodzie_kasowej_idzie_zwykla_droga_bez_p16(repo, capsys):
    """WDT jest poza metodą kasową (art. 21 ust. 6 pkt 2 lit. b ustawy o VAT): nie odmawia się jej przez
    stawkę ani wykaz, a faktura niesie P_16 = 2. Ręcznie: WDT netto 10 000,00 zł, stawka 0 WDT, VAT 0,00 zł,
    brutto 10 000,00 zł."""
    _profil_kasowy_z_kpir(repo, capsys)

    assert _wystaw_do_nabywcy(
        repo,
        "--nabywca-kraj", "DE",
        "--nabywca-rodzaj-id", "vat_ue",
        "--nip", "123456789",
        "--pozycja", "Dostawa WDT:1:szt:10000.00:0 WDT",
        "--tryb-vat", "vat",
        "--vat-ue-posrednik", "nie",
    ) == 0

    faktura = _xml_faktury(repo, 1)
    assert faktura.find(".//{*}P_16").text == "2"
    assert Decimal(faktura.find(".//{*}P_15").text) == Decimal("10000.00")

    okres, kasowa, _, k_21 = _wiersz_rejestru_sprzedazy(repo, 1)
    assert (okres, kasowa) == ("2027-03", 0)
    assert Decimal(k_21) == Decimal("10000.00")


def test_nabywca_spoza_polski_na_metodzie_kasowej_bez_pytania_o_wykaz(repo, capsys):
    """Nabywca z nr_id nie ma wpisu w polskim wykazie NIP, więc program nie odmawia z powodu wykazu. Nabywca
    nie jest podatnikiem VAT czynnym w Polsce, więc stosuje się pkt 2 (180 dni), a faktura niesie P_16 = 1.
    Ręcznie: zwolnienie netto 10 000,00 zł, brutto 10 000,00 zł."""
    _profil_kasowy_z_kpir(repo, capsys)

    assert _wystaw_do_nabywcy(
        repo,
        "--nabywca-kraj", "US",
        "--nabywca-rodzaj-id", "nr_id",
        "--nip", "123456789",
        "--pozycja", "Usługa dla US:1:szt:10000.00:zw",
        "--tryb-vat", "zwolniony_113",
    ) == 0

    faktura = _xml_faktury(repo, 1)
    assert faktura.find(".//{*}P_16").text == "1"
    assert Decimal(faktura.find(".//{*}P_15").text) == Decimal("10000.00")

    _, kasowa, nabywca_czynny, _ = _wiersz_rejestru_sprzedazy(repo, 1)
    assert (kasowa, nabywca_czynny) == (1, 0)
