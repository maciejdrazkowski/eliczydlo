"""Kontrahent spoza Polski w KPiR (kol. 5) i w JPK_PKPiR (K_4A, K_4B, K_5A, K_5B).

Dane syntetyczne: numer VAT UE 123456789 nabywcy z Niemiec, faktura w EUR z przychodem
po kursie PIT 4,2600 (1000 EUR x 4,2600 = 4260,00 zł). Adres i nazwa pochodzą z faktury,
bo cache kontrahentów zna wyłącznie NIP.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import VatJpkError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import pkpir as jpk_pkpir
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kpir import model as kpir_model

_NR_KSEF = "1234567890-20261005-ABCDEF123456-A1"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def _faktura_wdt_w_eur(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef,
            waluta, kurs_nbp, kurs_pit_nbp, netto_pln_kpir,
            nabywca_kod_kraju, nabywca_rodzaj_id
        ) VALUES (
            'FV/2026/1', 2026, 1, '2026-10-05', '2026-10-05',
            '1122003017', '123456789', 'Muster GmbH', 'Hauptstr. 1, 10115 Berlin',
            'vat', '1000.00', '0.00', '1000.00', 'przyjeta', ?,
            'EUR', '4.2500', '4.2600', '4260.00',
            'DE', 'vat_ue'
        )
        """,
        (_NR_KSEF,),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _zaksieguj(conn: sqlite3.Connection, faktura_id: int | None, kraj: str = "DE") -> int:
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 5),
        kraj_kontrahenta=kraj,
        nip_kontrahenta="123456789",
        nazwa_kontrahenta="Muster GmbH",
        opis="Faktura FV/2026/1",
        kwota_netto=Decimal("4260.00"),
        nip_pracodawcow=[],
        nr_ksef=_NR_KSEF,
        zrodlo_id=faktura_id,
    )


def _wiersz_jpk(conn: sqlite3.Connection, wpis_id: int) -> etree._Element:
    conn.row_factory = sqlite3.Row
    wiersz = jpk_pkpir._wiersz_pkpir(
        conn, None, conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    )
    korzen = etree.Element("PKPIR")
    jpk_pkpir._wiersz(korzen, wiersz)
    element = korzen.find("PKPIRWiersz")
    assert element is not None
    return element


def test_kol5_kpir_niesie_kod_kraju_i_numer_vat_ue_bez_prefiksu_pl(conn):
    faktura_id = _faktura_wdt_w_eur(conn)
    wpis_id = _zaksieguj(conn, faktura_id)

    kol5 = conn.execute(
        "SELECT kol5_id_podatkowy_kraj FROM kpir_wpis WHERE id = ?", (wpis_id,)
    ).fetchone()[0]
    assert kol5 == "DE123456789"


def test_jpk_pkpir_dla_kontrahenta_z_ue_ma_kod_kraju_i_adres_z_faktury(conn):
    faktura_id = _faktura_wdt_w_eur(conn)
    wpis_id = _zaksieguj(conn, faktura_id)

    korzen = _wiersz_jpk(conn, wpis_id)

    assert korzen.findtext("K_4A") == "DE"
    assert korzen.findtext("K_4B") == "123456789"
    assert korzen.findtext("K_5A") == "Muster GmbH"
    assert korzen.findtext("K_5B") == "Hauptstr. 1, 10115 Berlin"
    # Kwota przychodu w KPiR to kurs PIT z faktury (4260,00 zł), nie kurs VAT.
    assert korzen.findtext("K_7") == "4260.00"


def test_kontrahent_zagraniczny_bez_faktury_zrodlowej_to_odmowa_jpk(conn):
    wpis_id = _zaksieguj(conn, None)

    with pytest.raises(VatJpkError) as blad:
        _wiersz_jpk(conn, wpis_id)
    assert blad.value.kod == "jpk.brak_adresu_kontrahenta"


def _faktura_bez_identyfikatora(conn: sqlite3.Connection, kraj: str) -> int:
    """Faktura dla nabywcy BrakID: NIP pusty, kod kraju bez numeru. Dane syntetyczne."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef,
            nabywca_kod_kraju, nabywca_rodzaj_id
        ) VALUES (
            'FV/2026/2', 2026, 2, '2026-10-05', '2026-10-05',
            '1122003017', '', 'Anna Nowak', 'ul. Ogrodowa 3, 00-001 Warszawa',
            'vat', '500.00', '0.00', '500.00', 'przyjeta', ?,
            ?, 'brak_id'
        )
        """,
        (_NR_KSEF, kraj),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _zaksieguj_bez_identyfikatora(conn: sqlite3.Connection, faktura_id: int, kraj: str) -> int:
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 5),
        kraj_kontrahenta=kraj,
        nip_kontrahenta="",
        nazwa_kontrahenta="Anna Nowak",
        opis="Faktura FV/2026/2",
        kwota_netto=Decimal("500.00"),
        nip_pracodawcow=[],
        nr_ksef=_NR_KSEF,
        zrodlo_id=faktura_id,
    )


@pytest.mark.parametrize("kraj", ["PL", "DE"])
def test_nabywca_bez_identyfikatora_ma_nazwe_i_adres_z_faktury_bez_k4(conn, kraj):
    """Nabywca BrakID ma w kol. 5 sam kod kraju, bez numeru. Nie ma wtedy K_4A ani K_4B, a K_5A
    i K_5B idą z faktury. Przed poprawką krajowy nabywca odmawiał ("brak nazwy kontrahenta NIP",
    bo szukał pustego NIP-u w cache), a nabywca z UE dostawał K_4A "DE" i pusty K_4B."""
    faktura_id = _faktura_bez_identyfikatora(conn, kraj)
    wpis_id = _zaksieguj_bez_identyfikatora(conn, faktura_id, kraj)

    korzen = _wiersz_jpk(conn, wpis_id)

    assert korzen.find("K_4A") is None
    assert korzen.find("K_4B") is None
    assert korzen.findtext("K_5A") == "Anna Nowak"
    assert korzen.findtext("K_5B") == "ul. Ogrodowa 3, 00-001 Warszawa"
    assert korzen.findtext("K_7") == "500.00"


def test_numer_vat_ue_nie_jest_porownywany_z_nip_pracodawcow(conn):
    # Art. 9a dotyczy NIP-ów pracodawców. Numer VAT UE o tej samej cyfrowej treści to inny identyfikator.
    faktura_id = _faktura_wdt_w_eur(conn)
    wpis_id = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 5),
        kraj_kontrahenta="DE",
        nip_kontrahenta="123456789",
        nazwa_kontrahenta="Muster GmbH",
        opis="Faktura FV/2026/1",
        kwota_netto=Decimal("4260.00"),
        nip_pracodawcow=["123456789"],
        potwierdzono_9a=False,
        nr_ksef=_NR_KSEF,
        zrodlo_id=faktura_id,
    )

    assert wpis_id > 0


def _przychod_bez_nr_ksef(conn: sqlite3.Connection, faktura_id: int | None) -> int:
    """Przychód 4260,00 zł (1000 EUR x 4,2600) bez numeru KSeF, jak faktura offline. Dane syntetyczne."""
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 5),
        kraj_kontrahenta="DE",
        nip_kontrahenta="123456789",
        nazwa_kontrahenta="Muster GmbH",
        opis="Faktura FV/2026/1",
        kwota_netto=Decimal("4260.00"),
        nip_pracodawcow=[],
        nr_ksef=None,
        zrodlo_id=faktura_id,
    )


def test_k3a_przychodu_z_faktury_bez_numeru_ksef_to_numer_faktury(conn):
    # Faktura FV/2026/1 bez numeru KSeF: K_3A to jej numer, a nie wymyślony KPIR/2026/lp (objasnienie 4 PKPiR).
    faktura_id = _faktura_wdt_w_eur(conn)
    wpis_id = _przychod_bez_nr_ksef(conn, faktura_id)

    assert _wiersz_jpk(conn, wpis_id).findtext("K_3A") == "FV/2026/1"


def test_k3a_wpisu_sprzed_poprawki_dostaje_numer_faktury_przy_generowaniu(conn):
    # Wpis zapisany z pustą kol. 4 (dawny zapis): generowanie bierze numer faktury z faktura_sprzedazy.
    faktura_id = _faktura_wdt_w_eur(conn)
    wpis_id = _przychod_bez_nr_ksef(conn, faktura_id)
    conn.execute("UPDATE kpir_wpis SET kol4_nr_dowodu = NULL WHERE id = ?", (wpis_id,))
    conn.commit()

    assert _wiersz_jpk(conn, wpis_id).findtext("K_3A") == "FV/2026/1"


def test_k3a_przychodu_zagranicznego_bez_faktury_odmawia_zamiast_numeru_kpir(conn):
    # Wpis bez faktury nie ma dowodu i nie ma adresu do K_5B: kontrahent spoza Polski bierze adres tylko
    # z faktury (`_kontrahent_z_faktury`). Generowanie przerywa się przed K_3A, więc program nie wstawia
    # zastępczego numeru KPIR/rok/lp ani adresu.
    wpis_id = _przychod_bez_nr_ksef(conn, None)

    with pytest.raises(VatJpkError) as blad:
        _wiersz_jpk(conn, wpis_id)
    assert blad.value.kod == "jpk.brak_adresu_kontrahenta"


def test_krajowy_nip_sprawdzony_bez_karty_odmawia_jak_brak_wiersza(conn, tmp_path):
    """Sprawdzenie NIP-u bez adresu zapisuje tylko historię (`status_vat_dostawcy_na_dzien`), a karty nie ma.
    K_5B bierze adres z karty, więc JPK odmawia tym samym kodem i zdaniem co przy braku rekordu w ogóle.

    MUTACJA-DOWOD: odczyt adresu z historii (zamiast odmowy) — `_ustal_adres` nie podnosi wyjątku.
    """
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip="1234567890", dzien=date(2026, 8, 26), status_vat="Czynny", request_id="MF-K5B"
    )
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})

    with pytest.raises(VatJpkError) as blad:
        jpk_pkpir._ustal_adres(conn, cfg, lp=1, rok=2026, kol5_id_podatkowy_kraj="PL1234567890")

    assert blad.value.kod == "jpk.brak_adresu_kontrahenta"
    assert "NIP 1234567890" in str(blad.value)
    assert "kontrahenci sprawdz 1234567890" in str(blad.value)
