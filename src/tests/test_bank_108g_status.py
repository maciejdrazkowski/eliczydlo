"""Art. 108g ust. 1 i 3 ustawy o VAT: numer KSeF w tytule przelewu za fakturę ustrukturyzowaną jest
obowiązkiem tylko wtedy, gdy NABYWCA (ta firma) i DOSTAWCA są czynnymi podatnikami VAT na dzień
płatności. Status firmy bierze się z jej kartoteki na tę datę, status dostawcy z odpowiedzi wykazu
zapisanej na tę datę (`status_vat_dostawcy_na_dzien`, migracja 0229). Ostatnie sprawdzenie dostawcy
w `kontrahenci_cache` nie jest dowodem na dzień płatności.

Wartości oczekiwane liczone ręcznie: faktura 24 600,00 zł brutto = 20 000,00 zł netto + 4 600,00 zł
VAT (23 %). Dwie faktury po 12 300,00 zł brutto = po 10 000,00 zł netto + 2 300,00 zł VAT.
Płatność 4.01.2027 r., czyli po 1.01.2027 r.; 31.12.2026 r. przepisu jeszcze nie ma.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bank import dopasowanie as dop
from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_bank_dopasowanie import _dodaj_pozycje, _rachunek_wlasny

NIP_A = "1112223344"
NIP_B = "2223334455"
DZIEN = date(2027, 1, 4)
TYTUL_FZ1 = "Za fakturę FZ/1; nr KSeF KSEF-A"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
    yield polaczenie
    polaczenie.close()


def _zakup(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str,
    numer: str,
    nip: str,
    brutto: str = "24600.00",
    vat: str = "4600.00",
) -> int:
    netto = str(Decimal(brutto) - Decimal(vat))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca Sp. z o.o.', '1122003017', '2026-12-20', '2026-12-20',
                  '2026-12-20', '2026-12-20', ?, ?, ?, 'PLN', 'x.xml', 'ok')
        """,
        (nr_ksef, numer, nip, netto, vat, brutto),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _wykaz(conn: sqlite3.Connection, nip: str, status: str, dzien: date = DZIEN) -> None:
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip=nip, dzien=dzien, status_vat=status, request_id=f"REQ-{nip}-{dzien}"
    )


def _przelew(conn: sqlite3.Connection, kwota: str, opis: str, dzien: date = DZIEN) -> int:
    return _dodaj_pozycje(conn, kwota=Decimal(kwota), opis=opis, data_waluty=dzien.isoformat())


# --- przypadki z planu: profil nabywcy i status dostawcy na dzień płatności ---


def test_nabywca_zwolniony_w_01_2027_bez_ostrzezenia_108g(conn):
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="zwolniony")
    pozycja = _przelew(conn, "-24600.00", "Przelew za FZ/1")

    kandydat = dop.dopasuj_pozycje(conn, pozycja)

    assert kandydat is not None
    assert "art. 108g" not in kandydat.powod


def test_nabywca_czynny_dostaje_ostrzezenie_z_gotowym_tytulem(conn):
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="czynny")
    _wykaz(conn, NIP_A, "Czynny")
    pozycja = _przelew(conn, "-24600.00", "Przelew za FZ/1")

    obowiazek = dop.obowiazek_108g(conn, nip=NIP_A, nr_ksef="KSEF-A", data_platnosci=DZIEN)
    kandydat = dop.dopasuj_pozycje(conn, pozycja)

    # Stan „tak” daje konkretne zdanie o obowiązku; „nieustalony” też zawiera „art. 108g”, więc
    # sama obecność tej frazy nie dowodzi stanu „tak”.
    assert obowiazek.stan == "tak"
    assert kandydat is not None
    assert "musi zawierać numer KSeF (art. 108g ustawy o VAT)" in kandydat.powod
    assert "Nie wiadomo" not in kandydat.powod
    assert f"tytuł: {TYTUL_FZ1}" in kandydat.powod


def test_dostawca_zwolniony_na_dzien_platnosci_bez_ostrzezenia_mimo_czynnego_w_cache(conn):
    # Ostatnie sprawdzenie w cache mówi „Czynny”, ale wykaz na 4.01.2027 mówi „Zwolniony”.
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="czynny")
    kontrahenci_cache.zapisz(conn, nip=NIP_A, adres="ul. Testowa 1", status_vat="Czynny")
    _wykaz(conn, NIP_A, "Zwolniony")
    pozycja = _przelew(conn, "-24600.00", "Przelew za FZ/1")

    kandydat = dop.dopasuj_pozycje(conn, pozycja)

    assert kandydat is not None
    assert "art. 108g" not in kandydat.powod


def test_brak_sprawdzenia_wykazu_na_dzien_platnosci_daje_ostrzezenie_z_poleceniem(conn):
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="czynny")
    kontrahenci_cache.zapisz(conn, nip=NIP_A, adres="ul. Testowa 1", status_vat="Czynny")
    pozycja = _przelew(conn, "-24600.00", "Przelew za FZ/1")

    kandydat = dop.dopasuj_pozycje(conn, pozycja)

    assert kandydat is not None
    assert "art. 108g" in kandydat.powod
    assert f"kontrahenci sprawdz {NIP_A} --data 2027-01-04" in kandydat.powod


def test_dwie_faktury_nabywca_zwolniony_bez_ostrzezenia(conn):
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/A", nip=NIP_A, brutto="12300.00", vat="2300.00")
    _zakup(conn, nr_ksef="KSEF-B", numer="FZ/B", nip=NIP_B, brutto="12300.00", vat="2300.00")
    oznacz_profil_vat(conn, status_vat="zwolniony")
    _wykaz(conn, NIP_A, "Czynny")
    _wykaz(conn, NIP_B, "Czynny")
    pozycja = _przelew(conn, "-24600.00", "Zapłata KSEF-A i KSEF-B")

    assert dop.dopasuj_pozycje(conn, pozycja) is None


def test_dwie_faktury_nabywca_czynny_dostaja_ostrzezenie(conn):
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/A", nip=NIP_A, brutto="12300.00", vat="2300.00")
    _zakup(conn, nr_ksef="KSEF-B", numer="FZ/B", nip=NIP_B, brutto="12300.00", vat="2300.00")
    oznacz_profil_vat(conn, status_vat="czynny")
    _wykaz(conn, NIP_A, "Czynny")
    _wykaz(conn, NIP_B, "Czynny")
    pozycja = _przelew(conn, "-24600.00", "Zapłata KSEF-A i KSEF-B")

    kandydat = dop.dopasuj_pozycje(conn, pozycja)

    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "przelew wymienia 2 faktur zakupu z numerem KSeF" in kandydat.powod
    assert "art. 108g" in kandydat.powod


def test_dwie_faktury_platnosc_31_12_2026_bez_ostrzezenia(conn):
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/A", nip=NIP_A, brutto="12300.00", vat="2300.00")
    _zakup(conn, nr_ksef="KSEF-B", numer="FZ/B", nip=NIP_B, brutto="12300.00", vat="2300.00")
    oznacz_profil_vat(conn, status_vat="czynny")
    _wykaz(conn, NIP_A, "Czynny", dzien=date(2026, 12, 31))
    _wykaz(conn, NIP_B, "Czynny", dzien=date(2026, 12, 31))

    assert (
        dop._wiele_faktur_ksef_w_przelewie(conn, Decimal("24600.00"), "Zapłata KSEF-A i KSEF-B", date(2026, 12, 31))
        is None
    )


def test_rozdzial_w_mpp_nie_dostaje_uwagi_105a_a_108g_zostaje(conn):
    """Przelew 5.02.2027 z podpolem /VAT/4600,00 (suma VAT dwóch faktur po 2300,00 zł), tytuł bez numerów KSeF.
    Rozdział jest zapłatą w MPP, więc przydział każdej faktury ma znacznik 1 i uwaga art. 105a nie pada
    (wyłączenie z ust. 3 pkt 6). Art. 108g zostaje, bo w tytule nie ma numeru KSeF. Liczone ręcznie: dwie faktury
    po 12 300,00 zł brutto, VAT 2 × 2 300,00 zł = 4 600,00 zł = /VAT/. Uwaga o art. 105a dotyczy zapłaty poza MPP,
    więc przy rozdziale w MPP jej nie ma; VAT jednej faktury (2 300,00) nie jest tu miarą, bo dowodem jest suma (4 600,00)."""
    fa = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/A", nip=NIP_A, brutto="12300.00", vat="2300.00")
    fb = _zakup(conn, nr_ksef="KSEF-B", numer="FZ/B", nip=NIP_A, brutto="12300.00", vat="2300.00")
    oznacz_profil_vat(conn, status_vat="czynny")
    _wykaz(conn, NIP_A, "Czynny", dzien=date(2027, 2, 5))
    pozycja = _przelew(conn, "-24600.00", "Zapłata FZ/A i FZ/B /VAT/4600,00", dzien=date(2027, 2, 5))

    dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(fa, Decimal("12300.00")), (fb, Decimal("12300.00"))])
    uwagi = dop.uwagi_zakupu_przy_rozstrzygnieciu(conn, pozycja, fa)

    znaczniki = [
        w[0]
        for w in conn.execute(
            "SELECT zaplata_mpp FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ? ORDER BY faktura_zakupu_id",
            (pozycja,),
        )
    ]
    assert znaczniki == [1, 1]
    assert "105a" not in uwagi
    assert "art. 108g" in uwagi


def test_rozdzial_w_mpp_bez_vat_w_opisie_nie_dostaje_uwagi_105a(conn):
    """Odpowiedź „MPP tak” przy rozdziale bez /VAT/ w opisie: każdy przydział dostaje znacznik 1, bo odpowiedź
    obejmuje każdą fakturę przelewu. Uwaga art. 105a nie pada (zapłata w MPP), a art. 108g zostaje, bo tytuł nie ma
    numeru KSeF. Dwie faktury po 12 300,00 zł brutto, VAT 2 × 2 300,00 zł, przelew 24 600,00 zł."""
    fa = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/A", nip=NIP_A, brutto="12300.00", vat="2300.00")
    fb = _zakup(conn, nr_ksef="KSEF-B", numer="FZ/B", nip=NIP_A, brutto="12300.00", vat="2300.00")
    oznacz_profil_vat(conn, status_vat="czynny")
    _wykaz(conn, NIP_A, "Czynny", dzien=date(2027, 2, 5))
    pozycja = _przelew(conn, "-24600.00", "Zapłata FZ/A i FZ/B", dzien=date(2027, 2, 5))

    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(fa, Decimal("12300.00")), (fb, Decimal("12300.00"))], zaplata_mpp=True
    )
    uwagi = dop.uwagi_zakupu_przy_rozstrzygnieciu(conn, pozycja, fa)

    znaczniki = [
        w[0]
        for w in conn.execute(
            "SELECT zaplata_mpp FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ? ORDER BY faktura_zakupu_id",
            (pozycja,),
        )
    ]
    assert znaczniki == [1, 1]
    assert "105a" not in uwagi
    assert "art. 108g" in uwagi


# --- lista „Do zapłaty” i polecenie CLI: zdanie o obowiązku ---


def test_do_zaplaty_podaje_zdanie_gdy_nabywca_zwolniony(conn):
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="zwolniony")

    (pozycja,) = uslugi_kontrahenci.do_zaplaty(conn, DZIEN)

    assert pozycja.obowiazek_108g.stan == "nie"
    assert pozycja.obowiazek_108g.zdanie.startswith("Art. 108g ustawy o VAT nie obowiązuje przy tej płatności")
    assert "status: zwolniony" in pozycja.obowiazek_108g.zdanie


def test_do_zaplaty_nieustalony_gdy_brak_statusu_dostawcy(conn):
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="czynny")

    (pozycja,) = uslugi_kontrahenci.do_zaplaty(conn, DZIEN)

    assert pozycja.obowiazek_108g.stan == "nieustalony"
    assert f"kontrahenci sprawdz {NIP_A} --data 2027-01-04" in pozycja.obowiazek_108g.zdanie


def test_rozstrzygniecie_zakupu_dopisuje_uwage_108g(conn):
    faktura = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="czynny")
    _wykaz(conn, NIP_A, "Czynny")
    pozycja = _przelew(conn, "-24600.00", "Przelew bez numeru")

    uwagi = dop.uwagi_zakupu_przy_rozstrzygnieciu(conn, pozycja, faktura)

    assert "art. 108g" in uwagi
    assert f"tytuł: {TYTUL_FZ1}" in uwagi


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _baza_cli(repo: Path):
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    _rachunek_wlasny(conn, "PL0", "PLN")
    return conn


def test_cli_do_zaplaty_pisze_zdanie_o_braku_obowiazku(repo, capsys):
    conn = _baza_cli(repo)
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="zwolniony")
    conn.close()

    kod = main(["--config", str(repo / "config.toml"), "kontrahenci", "do-zaplaty", "--data", "2027-01-04"])

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "tytuł przelewu: Za fakturę FZ/1; nr KSeF KSEF-A" in wyjscie
    assert "Art. 108g ustawy o VAT nie obowiązuje przy tej płatności" in wyjscie


def test_cli_rozstrzygnij_zakup_wypisuje_uwage_108g(repo, capsys):
    conn = _baza_cli(repo)
    faktura = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="czynny")
    _wykaz(conn, NIP_A, "Czynny")
    pozycja = _przelew(conn, "-24600.00", "Przelew bez numeru")
    conn.close()

    kod = main(
        ["--config", str(repo / "config.toml"), "bank", "rozstrzygnij", "--pozycja", str(pozycja), "--faktura-zakup", str(faktura), "--mpp", "nie"]
    )

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "art. 108g" in wyjscie
    assert f"tytuł: {TYTUL_FZ1}" in wyjscie


def test_wpis_wykazu_na_dzien_zapisuje_sie_z_request_id(tmp_path):
    # Zapytanie z datą płatności zapisuje status dla tego dnia, a nie tylko w cache.
    import httpx

    from eliczydlo.core.config import Konfiguracja

    conn = db.polacz(tmp_path / "w.db")
    db.migruj(conn)
    oznacz_podmiot(conn)

    zapytania: list[httpx.Request] = []

    def odpowiedz(request: httpx.Request) -> httpx.Response:
        zapytania.append(request)
        return httpx.Response(
            200,
            json={
                "result": {
                    "requestId": "REQ-WYKAZ-1",
                    "subject": {
                        "name": "Dostawca",
                        "statusVat": "Zwolniony",
                        "workingAddress": "ul. Testowa 2",
                        "accountNumbers": [],
                    },
                }
            },
        )

    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})
    with httpx.Client(transport=httpx.MockTransport(odpowiedz)) as client:
        uslugi_kontrahenci.sprawdz_i_zapisz_cache(
            cfg, conn, NIP_A, DZIEN, kontekst=kontekst_testowy("test 108g"), client=client
        )

    # Wykaz pyta na dzień płatności (parametr `date`), nie na dzisiejszy dzień.
    assert [z.url.params["date"] for z in zapytania] == ["2027-01-04"]
    assert kontrahenci_cache.status_na_dzien(conn, NIP_A, DZIEN) == "Zwolniony"
    (request_id,) = conn.execute(
        "SELECT request_id FROM status_vat_dostawcy_na_dzien WHERE nip = ?", (NIP_A,)
    ).fetchone()
    assert request_id == "REQ-WYKAZ-1"
    conn.close()


def test_usluga_rozstrzygniecia_zwraca_uwage_108g_dla_recznie_wskazanej_faktury(conn, tmp_path, kontekst, monkeypatch):
    """Okno i strona nie wołały kontroli zakupu (C001#11): jedyne wywołanie było w CLI. Usługa zatwierdzenia ma
    zwracać uwagi, a klienci je pokazują. Płatność 24 600,00 zł w 2027 r. bez numeru KSeF w tytule, faktura od
    czynnego dostawcy: art. 108g obowiązuje, więc usługa zwraca uwagę dla tej faktury obok listy plików eksportu."""
    from eliczydlo.core.config import Konfiguracja
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "sciezki": {"baza_danych": "dane/k.db", "eksport": "dane/eksport", "biezace": "biezace"},
        },
    )
    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", lambda _cfg, _conn, lata=None: [])
    faktura = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="czynny")
    _wykaz(conn, NIP_A, "Czynny")
    pozycja = _przelew(conn, "-24600.00", "Przelew bez numeru")

    wynik = uslugi_bank.zatwierdz_dopasowanie(
        cfg,
        conn,
        pozycja,
        faktura_id=faktura,
        typ="zakup",
        zaplata_mpp=False,
        kontekst=kontekst,
    )

    assert wynik.eksport == []
    assert "art. 108g" in wynik.uwagi
    assert f"tytuł: {TYTUL_FZ1}" in wynik.uwagi


def _cfg_eksportu(tmp_path: Path):
    from eliczydlo.core.config import Konfiguracja

    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "Testowa", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
        },
    )


def test_rozstrzygniecie_zakupu_zwraca_uwage_108g_dla_klientow(conn, tmp_path):
    # Usługa oddaje dopisek kontroli zakupu po zapisie; CLI, strona i okno pokazują ten sam tekst.
    from eliczydlo.uslugi import bank as uslugi_bank

    faktura = _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    oznacz_profil_vat(conn, status_vat="czynny")
    _wykaz(conn, NIP_A, "Czynny")
    pozycja = _przelew(conn, "-24600.00", "Przelew bez numeru")

    wynik = uslugi_bank.zatwierdz_dopasowanie(
        _cfg_eksportu(tmp_path),
        conn,
        pozycja,
        faktura_id=faktura,
        typ="zakup",
        zaplata_mpp=False,
        kontekst=kontekst_testowy("test 108g"),
    )

    # Ręcznie: płatność 24 600,00 zł = brutto faktury 24 600,00 zł, zapłata 4.01.2027, wykaz „Czynny” na ten dzień,
    # więc obowiązek art. 108g wychodzi „tak” i tytuł bez numeru KSeF dostaje dopisek.
    assert "musi zawierać numer KSeF (art. 108g ustawy o VAT)" in wynik.uwagi
    assert f"tytuł: {TYTUL_FZ1}" in wynik.uwagi
    assert not wynik.uwagi.startswith("; ")
