"""Zakup KSeF w walucie obcej: VAT i netto w rejestrze VAT oraz VAT w koszcie KPiR liczą się
kursem VAT z art. 31a ustawy o VAT (dzień roboczy przed dniem powstania obowiązku albo
wystawienia), a nie kursem PIT i nie walutą. Brak kursu VAT to odmowa przed zapisem.

Liczby policzone ręcznie: 1000,00 EUR netto i 230,00 EUR VAT po kursie VAT 4,30 to
4300,00 zł i 989,00 zł (230 × 4,30 = 989,00). Kurs PIT (art. 11a ust. 2 ustawy o PIT)
jest w tych testach inny, żeby było widać, który kurs wchodzi do którego pola."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import VatJpkError
from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import kursy as uslugi_kursy
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import kontekst_testowy
from tests.test_rejestr_vat_model import plik_xml_zakupu
from tests.test_kpir_vat_koszt import cfg, conn  # noqa: F401 (fixtury)

NIP_DOSTAWCY = "1112223344"


def _zakup_eur(
    conn: sqlite3.Connection,
    *,
    nr: str,
    data_wystawienia: str,
    data_wykonania: str | None,
    kurs_nbp: str | None,
    tabela_nbp: str | None = None,
    kurs_vat: str | None = None,
    tabela_vat: str | None = None,
    data_obowiazku: str | None = None,
    netto: str = "1000.00",
    vat: str = "230.00",
) -> int:
    """Faktura KSeF w EUR. Odbiór 2026-09-08, żeby okres i dzień przyjęcia były ustalone."""
    brutto = str(Decimal(netto) + Decimal(vat))
    netto_pln = None if kurs_nbp is None else str(Decimal(netto) * Decimal(kurs_nbp.replace(",", ".")))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo, netto_pln, kurs_nbp, tabela_nbp,
            data_wykonania, kurs_vat, tabela_vat, data_obowiazku, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', ?, '2026-09-08T10:00:00+00:00',
                  '2026-09-08T10:00:05+00:00', '2026-09-08T10:00:05+00:00', ?, ?, ?, 'EUR',
                  'zakup.xml', 'ksef', ?, ?, ?, ?, ?, ?, ?, 'ok')
        """,
        (
            f"KSEF-{nr}", f"FV/{nr}", NIP_DOSTAWCY, data_wystawienia, netto, vat, brutto,
            netto_pln, kurs_nbp, tabela_nbp, data_wykonania, kurs_vat, tabela_vat, data_obowiazku,
        ),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()
    return faktura_id


def _wiersz_rejestru(conn: sqlite3.Connection, faktura_id: int) -> tuple:
    # Usługi zostawiają `sqlite3.Row` w połączeniu (wyciek `row_factory`); asercja porównuje krotki.
    return tuple(conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
    ).fetchone())


def test_rejestr_przelicza_netto_i_vat_kursem_vat(conn):
    # Wykonanie 2026-09-01 (czwartek), wystawienie 2026-09-08: dzień kursu VAT to 2026-08-31,
    # a dzień kursu PIT to 2026-09-07. Kurs VAT 4,30 jest zapisany osobno od kursu PIT 4,31.
    fid = _zakup_eur(
        conn, nr="C082-1", data_wystawienia="2026-09-08", data_wykonania="2026-09-01",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
        kurs_vat="4,3000", tabela_vat="168/A/NBP/2026", data_obowiazku="2026-09-01",
    )

    rv_model.zasilanie_zakup(conn, fid, prawo_do_odliczenia="pelne")

    assert _wiersz_rejestru(conn, fid) == ("4300.00", "989.00")


def test_brak_kursu_vat_odmawia_przed_zapisem_wiersza(conn):
    fid = _zakup_eur(
        conn, nr="C082-2", data_wystawienia="2026-09-08", data_wykonania="2026-09-01",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
    )

    with pytest.raises(VatJpkError) as blad:
        rv_model.zasilanie_zakup(conn, fid, prawo_do_odliczenia="pelne")

    assert blad.value.kod == "rejestr_vat.kurs_vat_brak"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_kurs_vat_z_innej_daty_obowiazku_niz_zapisany_odmawia(conn):
    # Kurs VAT zapisano dla obowiązku 2026-09-01, a zapłata po odbiorze nie przesuwa go.
    # Zmieniony obowiązek (wykonanie 2026-09-05) unieważnia zapisany kurs: program nie zgaduje.
    fid = _zakup_eur(
        conn, nr="C082-3", data_wystawienia="2026-09-08", data_wykonania="2026-09-05",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
        kurs_vat="4,3000", tabela_vat="168/A/NBP/2026", data_obowiazku="2026-09-01",
    )

    with pytest.raises(VatJpkError) as blad:
        rv_model.zasilanie_zakup(conn, fid, prawo_do_odliczenia="pelne")

    assert blad.value.kod == "rejestr_vat.kurs_vat_brak"


def test_koszt_kpir_ma_vat_po_kursie_vat_a_netto_po_kursie_pit(conn, cfg):
    # Wykonanie i wystawienie 2026-09-08: jeden dzień kursu, więc PIT i VAT to ten sam kurs 4,30.
    # Netto 4300,00 zł + VAT nieodliczony 989,00 zł = koszt 5289,00 zł (prawo „brak”).
    fid = _zakup_eur(
        conn, nr="C197-1", data_wystawienia="2026-09-08", data_wykonania="2026-09-08",
        kurs_nbp="4,30", tabela_nbp="170/A/NBP/2026",
    )

    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, fid, kontekst=kontekst_testowy("zakup EUR"), miesiac="2026-09", kolumna_kosztu="15",
        odliczenie="brak"
    )

    koszt = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()
    assert Decimal(koszt[0]) == Decimal("5289.00")
    assert _wiersz_rejestru(conn, fid) == (None, None)


def test_koszt_kpir_przy_roznych_dniach_bierze_kurs_vat_dla_vat(conn, cfg):
    # PIT 4,31 (dzień 2026-09-07), VAT 4,30 (dzień 2026-08-31). Netto po PIT: 4310,00 zł.
    # VAT nieodliczony po VAT: 989,00 zł. Koszt 4310,00 + 989,00 = 5299,00 zł.
    fid = _zakup_eur(
        conn, nr="C197-2", data_wystawienia="2026-09-08", data_wykonania="2026-09-01",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
        kurs_vat="4,3000", tabela_vat="168/A/NBP/2026", data_obowiazku="2026-09-01",
    )

    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, fid, kontekst=kontekst_testowy("zakup EUR"), miesiac="2026-09", kolumna_kosztu="15",
        odliczenie="brak"
    )

    koszt = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()
    assert Decimal(koszt[0]) == Decimal("5299.00")


def test_pojazd_50_procent_po_kursie_vat(conn):
    # Rata 500 EUR netto + 115 EUR VAT, kurs VAT 4,30: netto 2150,00 zł, VAT 494,50 zł,
    # z czego odliczone 50 % (pojazd z art. 86a ust. 1): 247,25 zł.
    fid = _zakup_eur(
        conn, nr="C210-4", data_wystawienia="2026-09-08", data_wykonania="2026-09-08",
        kurs_nbp="4,30", tabela_nbp="170/A/NBP/2026", netto="500.00", vat="115.00",
    )

    rv_model.zasilanie_zakup(
        conn, fid, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )

    assert _wiersz_rejestru(conn, fid) == ("2150.00", "247.25")


def test_uzupelnienie_dopisuje_kurs_vat_gdy_pit_jest_juz_w_fakturze(conn, monkeypatch):
    # Kurs PIT był w fakturze z odbioru; kursu VAT brakowało. Uzupełnienie dopisuje tylko VAT.
    fid = _zakup_eur(
        conn, nr="C082-4", data_wystawienia="2026-09-08", data_wykonania="2026-09-01",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
    )

    def kurs_dnia(waluta, dzien, client=None):
        assert dzien == date(2026, 8, 31)
        return SimpleNamespace(
            blad=None, kurs=Decimal("4.3000"), tabela="168/A/NBP/2026", data_publikacji=date(2026, 8, 31)
        )

    monkeypatch.setattr(uslugi_kursy.nbp, "kurs_dnia", kurs_dnia)

    wynik = uslugi_kursy.uzupelnij_kurs_zakupu(
        None, conn, fid, kontekst=kontekst_testowy("kurs VAT"), z_nbp=True
    )

    assert wynik.zrodlo == "zapisany"
    assert wynik.kurs_vat == Decimal("4.3000")
    assert tuple(conn.execute(
        "SELECT kurs_vat, data_obowiazku FROM faktura_zakupu WHERE id = ?", (fid,)
    ).fetchone()) == ("4,3000", "2026-09-01")
    rv_model.zasilanie_zakup(conn, fid, prawo_do_odliczenia="pelne")
    assert _wiersz_rejestru(conn, fid) == ("4300.00", "989.00")


def test_wartosc_srodka_z_zakupu_w_eur_idzie_w_zlotych(conn):
    # Netto 1000 EUR po kursie PIT 4,31 = 4310,00 zł; VAT 230 EUR po kursie VAT 4,30 = 989,00 zł;
    # prawo „brak”: wartość początkowa 4310,00 + 989,00 = 5299,00 zł. Walutowe 1230 to był błąd (C197#1).
    fid = _zakup_eur(
        conn, nr="C197-3", data_wystawienia="2026-09-08", data_wykonania="2026-09-01",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
        kurs_vat="4,3000", tabela_vat="168/A/NBP/2026", data_obowiazku="2026-09-01",
    )
    rv_model.zasilanie_zakup(conn, fid, prawo_do_odliczenia="brak", srodek_trwaly=True)

    assert uslugi_kpir.wartosc_zakupu_jako_srodka(conn, fid) == Decimal("5299.00")


def test_skrzynka_srodka_z_zakupu_w_eur_pokazuje_zlote(conn, cfg):
    # Netto 5000,00 EUR po kursie PIT 4,31 = 21 550,00 zł; VAT 1150,00 EUR po kursie VAT 4,30 = 4 945,00 zł;
    # prawo „brak”: 21 550,00 + 4 945,00 = 26 495,00 zł. Powyżej 10 000 zł koszt w KPiR jest zerowy, więc zakup
    # czeka w skrzynce na przyjęcie środka. Skrzynka liczyła to z kwot w euro: 5000 + 1150 = 6150.
    fid = _zakup_eur(
        conn, nr="C197-4", data_wystawienia="2026-09-08", data_wykonania="2026-09-01",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
        kurs_vat="4,3000", tabela_vat="168/A/NBP/2026", data_obowiazku="2026-09-01",
        netto="5000.00", vat="1150.00",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, fid, kontekst=kontekst_testowy("zakup EUR"), miesiac="2026-09",
        kolumna_kosztu="15", odliczenie="brak", srodek_trwaly=True,
    )

    skrzynka = uslugi_kpir.zakupy_bez_przyjetego_srodka(conn)

    assert [(z.faktura_zakupu_id, z.wartosc) for z in skrzynka] == [(fid, Decimal("26495.00"))]


def test_flaga_kursu_w_widoku_czeka_na_kurs_vat_z_innego_dnia(conn):
    # Kurs PIT 4,31 (dzień 07.09) jest w obu fakturach. Wykonanie 01.09 daje dzień tabeli VAT 31.08,
    # więc bez zapisanego kursu VAT faktura czeka na uzupełnienie (okno i strona pokazują przycisk).
    # Z kursem VAT dla dnia obowiązku 01.09 nic nie brakuje.
    from eliczydlo.ksef import widok as ksef_widok

    bez_vat = _zakup_eur(
        conn, nr="C197-4", data_wystawienia="2026-09-08", data_wykonania="2026-09-01",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
    )
    z_vat = _zakup_eur(
        conn, nr="C197-5", data_wystawienia="2026-09-08", data_wykonania="2026-09-01",
        kurs_nbp="4,3100", tabela_nbp="170/A/NBP/2026",
        kurs_vat="4,3000", tabela_vat="168/A/NBP/2026", data_obowiazku="2026-09-01",
    )

    potrzeby = {w.id: w.potrzebuje_kursu for w in ksef_widok.faktury_zakupu_roku(conn, 2026)}

    assert potrzeby == {bez_vat: True, z_vat: False}
