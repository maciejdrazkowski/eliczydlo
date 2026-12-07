"""Środek trwały powyżej progu art. 22d ust. 1 PIT nie idzie kosztem do KPiR.

Próg liczy się od wartości początkowej z faktury: netto plus VAT, którego
nie odlicza się (art. 22g ust. 3 PIT). Do progu włącznie koszt wchodzi do
KPiR jak dotąd. Wszystkie oczekiwane kwoty są policzone ręcznie, nie przez
testowany kod.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import kontekst_testowy, oznacz_podmiot

NIP_DOSTAWCY = "1112223344"
POLOWA = Decimal("0.5")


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


def _faktura(
    conn: sqlite3.Connection,
    *,
    nr: str,
    netto: str,
    vat: str,
    zrodlo: str = "ksef",
) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, zrodlo
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', '2026-08-05', '2026-08-05',
                  '2026-08-05', '2026-08-05', ?, ?, ?, 'PLN', 'zakup.xml', ?)
        """,
        (nr, f"FV/{nr}", NIP_DOSTAWCY, netto, vat, str(Decimal(netto) + Decimal(vat)), zrodlo),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _ksieguj(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    faktura_id: int,
    *,
    odliczenie: str = "pelne",
    proporcja: Decimal | None = None,
    srodek: bool = False,
) -> uslugi_kpir.WynikZaksiegowaniaZakupu:
    return uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2026-08",
        kolumna_kosztu="13",
        odliczenie=odliczenie,
        proporcja=proporcja,
        srodek_trwaly=srodek,
    )


def _kol13(conn: sqlite3.Connection, faktura_id: int) -> Decimal:
    wiersz = conn.execute(
        "SELECT kol13_koszty_uboczne_zakupu FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchone()
    return Decimal(wiersz[0])


def _rejestr(conn: sqlite3.Connection, faktura_id: int) -> tuple[Decimal | None, ...]:
    wiersz = conn.execute(
        "SELECT k_40, k_41, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    return tuple(Decimal(w) if w is not None else None for w in wiersz)


def test_srodek_12300_netto_nie_wchodzi_do_kpir_jako_koszt(conn, cfg):
    # 12 300 zł netto, VAT 2 829 zł, pełne odliczenie: wartość początkowa 12 300 zł > 10 000 zł.
    f = _faktura(conn, nr="S1", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    assert _kol13(conn, f) == Decimal("0")


def test_srodek_12300_koszt_idzie_odpisem_wedlug_stawki_raz(conn, cfg):
    f = _faktura(conn, nr="S2", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    srodek_id = kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Serwer",
        "491",
        date(2026, 8, 5),
        Decimal("12300.00"),
        Decimal("0.20"),
    )
    # 12 300 × 0,20 = 2 460 rocznie, 205,00 miesięcznie; pierwsza rata miesiąc po przyjęciu.
    kpir_srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    odpis = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'odpis_amortyzacyjny' AND zrodlo_id = ?",
        (srodek_id,),
    ).fetchone()
    assert Decimal(odpis[0]) == Decimal("205.00")
    # Cały plan sumuje się do wartości początkowej: koszt raz, nie 24 600.
    plan = kpir_srodki_trwale.plan_odpisow(conn, srodek_id)
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("12300.00")
    assert _kol13(conn, f) == Decimal("0")


@pytest.mark.parametrize(
    ("netto", "vat", "odliczenie", "proporcja", "kol13"),
    [
        # Dokładnie 10 000,00 zł wartości początkowej: próg nie jest przekroczony, koszt zostaje.
        ("10000.00", "2300.00", "pelne", None, "10000.00"),
        # Grosz ponad próg: koszt znika z KPiR.
        ("10000.01", "2300.00", "pelne", None, "0.00"),
        ("9999.99", "2299.99", "pelne", None, "9999.99"),
        # Wartość początkowa 10 000,00 zł przez VAT nieodliczony: nadal koszt.
        ("9999.99", "0.01", "brak", None, "9999.99"),
        # Wartość początkowa 10 000,01 zł: powyżej progu.
        ("9999.99", "0.02", "brak", None, "0.00"),
        # Brak odliczenia: 9 000 zł netto + 2 070 zł VAT nieodliczonego = 11 070 zł.
        ("9000.00", "2070.00", "brak", None, "0.00"),
        # Ten sam zakup z pełnym odliczeniem: wartość 9 000 zł, koszt zostaje.
        ("9000.00", "2070.00", "pelne", None, "9000.00"),
        # Połowa VAT nieodliczona: 1 035 zł, wartość 10 035 zł.
        ("9000.00", "2070.00", "czesciowe", POLOWA, "0.00"),
        # Zaokrąglenie: 0,03 × 0,5 = 0,015 → 0,02 odliczone, 0,01 nieodliczone, wartość 10 000,00 zł.
        ("9999.99", "0.03", "czesciowe", POLOWA, "9999.99"),
    ],
)
def test_prog_liczy_sie_od_wartosci_poczatkowej_z_vat_nieodliczonym(
    conn, cfg, netto, vat, odliczenie, proporcja, kol13
):
    f = _faktura(conn, nr="P1", netto=netto, vat=vat)
    _ksieguj(conn, cfg, f, odliczenie=odliczenie, proporcja=proporcja, srodek=True)
    assert _kol13(conn, f) == Decimal(kol13)


def test_srodek_bez_flagi_nie_zmienia_kosztu_powyzej_progu(conn, cfg):
    f = _faktura(conn, nr="P2", netto="20000.00", vat="4600.00")
    _ksieguj(conn, cfg, f, srodek=False)
    assert _kol13(conn, f) == Decimal("20000.00")


def test_srodek_netto_nie_wchodzi_do_kpir_jako_koszt(conn, cfg):
    # Netto 20 000 zł, pełne odliczenie: wartość początkowa 20 000 zł > 10 000 zł, koszt tylko odpisami (art. 22d ust. 1 PIT).
    f = _faktura(conn, nr="P3", netto="20000.00", vat="4600.00")
    _ksieguj(conn, cfg, f, srodek=True)
    assert _kol13(conn, f) == Decimal("0")
    assert _rejestr(conn, f) == (Decimal("20000.00"), Decimal("4600.00"), None, None)


def test_srodek_powyzej_progu_wpis_ma_opis_i_faktura_zaksiegowana(conn, cfg):
    f = _faktura(conn, nr="P4", netto="20000.00", vat="4600.00")
    wynik = _ksieguj(conn, cfg, f, srodek=True)
    assert wynik.wpis_id is not None
    opis, suma = conn.execute(
        "SELECT kol8_opis, kol16_razem_wydatki FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)
    ).fetchone()
    assert "art. 22d ust. 1" in opis
    assert "przyjmij go w ewidencji" in opis
    assert Decimal(suma) == Decimal("0")
    status = conn.execute(
        "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (f,)
    ).fetchone()[0]
    assert status == "zaksiegowana"


def test_srodek_czesciowe_bez_proporcji_odmawia_bez_wpisu(conn, cfg):
    f = _faktura(conn, nr="P5", netto="12300.00", vat="2829.00")
    with pytest.raises(NieprawidloweDaneError):
        _ksieguj(conn, cfg, f, odliczenie="czesciowe", proporcja=None, srodek=True)
    liczba = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    assert liczba == 0


def test_zakup_spoza_ksef_prog_liczy_sie_od_netto_pln(conn):
    # Kwota netto w walucie 2 500 EUR × 4,3000 = 10 750,00 zł: powyżej progu w złotych.
    f = _faktura(conn, nr="POZA-KSEF/P6/1", netto="2500.00", vat="0.00", zrodlo="poza_ksef")
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.3000', "
        "tabela_nbp = '149/A/NBP/2026', netto_pln = '10750.00' WHERE id = ?",
        (f,),
    )
    conn.commit()
    wpis_id = kpir_model.zaksieguj_fakture_zakupu(
        conn, f, miesiac="2026-08", kolumna_kosztu="13", srodek_trwaly=True
    )
    assert wpis_id is not None
    kol13 = conn.execute(
        "SELECT kol13_koszty_uboczne_zakupu FROM kpir_wpis WHERE id = ?", (wpis_id,)
    ).fetchone()[0]
    assert Decimal(kol13) == Decimal("0")


def test_domena_odmawia_ujemnego_vat_nieodliczonego(conn):
    f = _faktura(conn, nr="P7", netto="12300.00", vat="2829.00")
    with pytest.raises(ValueError, match="nie może być ujemny"):
        kpir_model.zaksieguj_fakture_zakupu(
            conn,
            f,
            miesiac="2026-08",
            kolumna_kosztu="13",
            srodek_trwaly=True,
            vat_nieodliczony=Decimal("-1"),
        )


@pytest.mark.parametrize(
    ("vat", "odliczenie", "proporcja", "oczekiwane"),
    [
        ("230.00", "pelne", None, "0.00"),
        ("230.00", "brak", None, "230.00"),
        ("230.00", "czesciowe", POLOWA, "115.00"),
        ("0.03", "czesciowe", POLOWA, "0.01"),
    ],
)
def test_vat_nieodliczony_wartosci_reczne(vat, odliczenie, proporcja, oczekiwane):
    assert rv_model.vat_nieodliczony(Decimal(vat), odliczenie, proporcja) == Decimal(oczekiwane)


@pytest.mark.parametrize(
    ("odliczenie", "proporcja"),
    [("czesciowe", None), ("czesciowe", Decimal("1")), ("pelne", POLOWA)],
)
def test_vat_nieodliczony_odmawia_zlej_proporcji(odliczenie, proporcja):
    with pytest.raises(ValueError):
        rv_model.vat_nieodliczony(Decimal("230.00"), odliczenie, proporcja)
