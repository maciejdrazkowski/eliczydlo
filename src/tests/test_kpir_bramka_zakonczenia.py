"""Bramka zakończenia działalności (`wymagaj_przed_zakonczeniem`) stoi przed odpisem amortyzacyjnym,
zbyciem składnika i zakupem, którego miesiąc wpisu jest po zakończeniu. Koniec działalności: 30.06.2026."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.faktury.fa3 import _NS_MAIN
from eliczydlo.bledy import KpirError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import srodki_trwale
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

ZERO = Decimal("0")


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1), "data_zakonczenia": date(2026, 6, 30)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _remanent_poczatkowy(cfg: Konfiguracja, conn: sqlite3.Connection, kontekst) -> None:
    # Spis na 1.01: spis na dzień zakończenia i tak nie jest wpisem, a data po 30.06 odmawiałaby przed zapisem.
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=ZERO, kontekst=kontekst
    )


def _srodek(conn: sqlite3.Connection) -> int:
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 1, 10),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )


def _faktura_zakupu(conn: sqlite3.Connection, *, data: str) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, rodzaj_faktury, status_walidacji_xsd
        ) VALUES ('ZAK-ZAK', 'FZ/ZAK', '1112223344', 'Dostawca Testowy', '1122003017',
                  ?, ?, ?, ?, '1000.00', '0.00', '1000.00', 'PLN', 'x.xml', NULL, 'ok')
        """,
        (data, f"{data}T08:00:00+00:00", data, data),
    )
    conn.commit()
    return cur.lastrowid


def test_odpis_w_miesiacu_po_zakonczeniu_odmawia_bez_wpisu(cfg, conn, kontekst):
    _remanent_poczatkowy(cfg, conn, kontekst)
    srodek = _srodek(conn)

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_odpis_i_eksportuj(cfg, conn, srodek, "2026-09", kontekst=kontekst)

    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE miesiac = '2026-09'").fetchone()[0] == 0


def test_odpis_w_miesiacu_zakonczenia_przechodzi(cfg, conn, kontekst):
    _remanent_poczatkowy(cfg, conn, kontekst)
    srodek = _srodek(conn)

    wynik = uslugi_kpir.zaksieguj_odpis_i_eksportuj(cfg, conn, srodek, "2026-06", kontekst=kontekst)

    assert wynik.kpir_wpis_id is not None


def test_zbycie_po_zakonczeniu_odmawia_przed_zapisem(cfg, conn, kontekst):
    # Sprzedaż 15.09.2026 po zakończeniu 30.06.2026: przychód 5 000 zł nie ma gdzie wejść w KPiR.
    _remanent_poczatkowy(cfg, conn, kontekst)
    srodek = _srodek(conn)

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zbadz_skladnik_i_eksportuj(
            cfg,
            conn,
            srodek,
            kontekst=kontekst,
            data_zbycia=date(2026, 9, 15),
            przyczyna="S",
            dokument="FV/2026/9",
            przychod=Decimal("5000"),
        )

    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek,)).fetchone()[0] is None


def test_zakup_z_miesiacem_po_zakonczeniu_odmawia_mimo_wczesniejszej_faktury(cfg, conn, kontekst):
    # Faktura z 20.06.2026 (przed zakończeniem), wpis w sierpniu: sierpień jest po zakończeniu.
    _remanent_poczatkowy(cfg, conn, kontekst)
    faktura = _faktura_zakupu(conn, data="2026-06-20")

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, faktura, miesiac="2026-08", kolumna_kosztu="15", odliczenie="pelne", kontekst=kontekst
        )

    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_id = ?", (faktura,)).fetchone()[0] == 0


def _cfg_bez_konca(tmp_path) -> Konfiguracja:
    # Ta sama działalność co w `cfg`, bez daty zakończenia: odpis za lipiec wchodzi przed wpisaniem końca.
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def test_storno_odpisu_za_miesiac_po_zakonczeniu_tworzy_wiersz_storna(cfg, conn, kontekst, tmp_path):
    """E088 #3. Odpis za lipiec wpisany przed zakończeniem 30.06 zdejmuje się storniem po zakończeniu. Bramka
    zakończenia nie odmawia, bo storno tylko równoważy wpis, którego w księdze być nie powinno."""
    _remanent_poczatkowy(cfg, conn, kontekst)
    srodek = _srodek(conn)
    uslugi_kpir.zaksieguj_odpis_i_eksportuj(_cfg_bez_konca(tmp_path), conn, srodek, "2026-07", kontekst=kontekst)

    wynik = uslugi_kpir.stornuj_odpis_i_eksportuj(cfg, conn, srodek, "2026-07", kontekst=kontekst)

    assert wynik.kpir_wpis_id is not None
    kwoty = [Decimal(kwota) for (kwota,) in conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE miesiac = '2026-07'"
    )]
    assert len(kwoty) == 2 and sum(kwoty, ZERO) == ZERO
    assert conn.execute(
        "SELECT COUNT(*) FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? AND miesiac = '2026-07'", (srodek,)
    ).fetchone()[0] == 0


def _korekta_zakupu(conn: sqlite3.Connection, katalog, *, data_wystawienia: str, data_nadania: str) -> int:
    # Korekta KOR z KSeF, wystawiona i otrzymana po zakończeniu 30.06. Dane fikcyjne. Koryguje fakturę spoza KSeF
    # (NrKSeFN), więc księgowanie bierze potwierdzenie `oryginal_spoza_programu`.
    xml = katalog / "korekta-zak.xml"
    xml.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS_MAIN}"><Fa>'
        "<DaneFaKorygowanej><NrFaKorygowanej>FV/ZAK-PRZED</NrFaKorygowanej><NrKSeFN>1</NrKSeFN>"
        "</DaneFaKorygowanej></Fa></Faktura>",
        encoding="utf-8",
    )
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, rodzaj_faktury, status_walidacji_xsd
        ) VALUES ('KOR-ZAK', 'FK/ZAK', '1112223344', 'Dostawca Testowy', '1122003017',
                  ?, ?, ?, ?, '-300.00', '0.00', '-300.00', 'PLN', ?, 'KOR', 'ok')
        """,
        (data_wystawienia, data_nadania, data_nadania, data_nadania, str(xml)),
    )
    conn.commit()
    return cur.lastrowid


def test_korekta_otrzymana_po_zakonczeniu_ksieguje_sie_w_ostatnim_miesiacu(cfg, conn, kontekst, tmp_path):
    """E088 #4. Korekta otrzymana 2.07 przy zakończeniu 30.06 idzie do czerwca, ostatniego miesiąca działalności
    (art. 22 ust. 7f ustawy o PIT), mimo że wystawiono ją po zakończeniu."""
    _remanent_poczatkowy(cfg, conn, kontekst)
    korekta = _korekta_zakupu(
        conn, tmp_path, data_wystawienia="2026-07-01", data_nadania="2026-07-02T08:00:00+00:00"
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, korekta, miesiac="2026-06", kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty="pozostale",
        oryginal_spoza_programu=True, kontekst=kontekst,
    )

    assert wynik.wpis_id is not None
    assert conn.execute("SELECT miesiac FROM kpir_wpis WHERE zrodlo_id = ?", (korekta,)).fetchone()[0] == "2026-06"


def test_korekta_otrzymana_po_zakonczeniu_w_lipcu_odmawia(cfg, conn, kontekst, tmp_path):
    _remanent_poczatkowy(cfg, conn, kontekst)
    korekta = _korekta_zakupu(
        conn, tmp_path, data_wystawienia="2026-07-01", data_nadania="2026-07-02T08:00:00+00:00"
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, korekta, miesiac="2026-07", kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty="pozostale",
            oryginal_spoza_programu=True, kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_poza_miesiacem_otrzymania"
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_id = ?", (korekta,)).fetchone()[0] == 0
