"""Reprezentacja nie jest kosztem uzyskania przychodów (art. 23 ust. 1 pkt 23 PIT).

Oczekiwane kwoty liczone ręcznie:
- zakup netto 1 000,00 zł, VAT 230,00 zł, odliczenie `brak`: cały VAT idzie do
  kosztu (rejestr VAT, art. 23 ust. 1 pkt 43 lit. a), koszt = 1 000,00 + 230,00 =
  1 230,00 zł,
- ten sam zakup oznaczony jako reprezentacja: koszt = 0,00 zł, bo wydatek na
  reprezentację (gastronomia, żywność, napoje) nie jest kosztem, także w części VAT,
- oznaczenie po zaksięgowaniu: odmowa, bo wpis KPiR nie ma przeksięgowania.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import plik_xml_zakupu

NIP_DOSTAWCY = "1112223344"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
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
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def _faktura(conn: sqlite3.Connection, *, nr: str, netto: str, vat: str) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Restauracja Testowa', '1122003017', '2026-08-05', '2026-08-05',
                  '2026-08-05', '2026-08-05', ?, ?, ?, 'PLN', 'zakup.xml', 'ksef', 'ok')
        """,
        (nr, f"FV/{nr}", NIP_DOSTAWCY, netto, vat, str(Decimal(netto) + Decimal(vat))),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()
    return faktura_id


def _ksieguj(conn: sqlite3.Connection, cfg: Konfiguracja, faktura_id: int) -> None:
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2026-08",
        kolumna_kosztu="15",
        odliczenie="brak",
        proporcja=None,
        srodek_trwaly=False,
    )


def _koszt_w_kpir(conn: sqlite3.Connection, faktura_id: int) -> Decimal:
    wiersz = conn.execute(
        "SELECT kol16_razem_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchone()
    return Decimal(wiersz[0])


def _oznacz(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, *, reprezentacja: bool) -> None:
    uslugi_kpir.oznacz_zakup_jako_reprezentacje(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        faktura_zakupu_id=faktura_id,
        reprezentacja=reprezentacja,
    )


def test_zakup_bez_oznaczenia_ma_koszt_netto_plus_vat(conn, cfg):
    # 1 000,00 + 230,00 (VAT nieodliczony przy `brak`) = 1 230,00 zł w kol. 16.
    f = _faktura(conn, nr="R1", netto="1000.00", vat="230.00")
    _ksieguj(conn, cfg, f)
    assert _koszt_w_kpir(conn, f) == Decimal("1230.00")


def test_reprezentacja_zeruje_koszt_razem_z_vat(conn, cfg):
    f = _faktura(conn, nr="R2", netto="1000.00", vat="230.00")
    _oznacz(cfg, conn, f, reprezentacja=True)
    _ksieguj(conn, cfg, f)
    assert _koszt_w_kpir(conn, f) == Decimal("0.00")
    opis = conn.execute(
        "SELECT kol8_opis FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (f,),
    ).fetchone()[0]
    assert "reprezentacja" in opis
    assert "art. 23 ust. 1 pkt 23" in opis


def test_cofniecie_oznaczenia_przed_ksiegowaniem_przywraca_koszt(conn, cfg):
    f = _faktura(conn, nr="R3", netto="1000.00", vat="230.00")
    _oznacz(cfg, conn, f, reprezentacja=True)
    _oznacz(cfg, conn, f, reprezentacja=False)
    _ksieguj(conn, cfg, f)
    assert _koszt_w_kpir(conn, f) == Decimal("1230.00")


def test_oznaczenie_po_zaksieguj_odmawia_i_nie_zmienia_wpisu(conn, cfg):
    f = _faktura(conn, nr="R4", netto="1000.00", vat="230.00")
    _ksieguj(conn, cfg, f)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _oznacz(cfg, conn, f, reprezentacja=True)
    assert blad.value.kod == "kpir.faktura_zakupu_juz_zaksiegowana"
    assert _koszt_w_kpir(conn, f) == Decimal("1230.00")
    flaga = conn.execute("SELECT reprezentacja FROM faktura_zakupu WHERE id = ?", (f,)).fetchone()[0]
    assert flaga == 0


def test_lista_do_ksiegowania_pokazuje_flage_i_znika_po_zaksiegowaniu(conn, cfg):
    f = _faktura(conn, nr="R5", netto="1000.00", vat="230.00")
    _oznacz(cfg, conn, f, reprezentacja=True)
    lista = uslugi_kpir.zakupy_do_ksiegowania(conn)
    assert [(z.faktura_zakupu_id, z.reprezentacja) for z in lista] == [(f, True)]
    _ksieguj(conn, cfg, f)
    assert uslugi_kpir.zakupy_do_ksiegowania(conn) == ()


def test_spolka_nie_ma_kpir_wiec_oznaczenie_odmawia_bez_zmiany_bazy(conn, tmp_path):
    cfg_spolka = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "Spolka Testowa sp. z o.o.", "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )
    f = _faktura(conn, nr="R6", netto="1000.00", vat="230.00")
    with pytest.raises(KonfiguracjaError) as blad:
        _oznacz(cfg_spolka, conn, f, reprezentacja=True)
    assert blad.value.kod == "konfiguracja.forma_prawna_bez_kpir"
    flaga = conn.execute("SELECT reprezentacja FROM faktura_zakupu WHERE id = ?", (f,)).fetchone()[0]
    assert flaga == 0


def test_oznaczenie_brakujacej_faktury_odmawia(conn, cfg):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _oznacz(cfg, conn, 999, reprezentacja=True)
    assert blad.value.kod == "kpir.brak_faktury_zakupu"
