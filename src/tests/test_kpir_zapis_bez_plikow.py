"""Zapis zakupu bez plików eksportu (`uslugi.kpir.zaksieguj_zakup`) zapisuje to samo co
`zaksieguj_zakup_i_eksportuj`, a bez kolumny kosztu odmawia zamiast przyjmować kolumnę 15.

Wartości oczekiwane liczone ręcznie:
- zakup z KSeF, netto 500,00 zł, VAT 115,00 zł, prawo pełne: koszt w kol. 15 = 500,00 zł, VAT naliczony K_43 = 115,00 zł;
- oryginał 20 000,00 zł netto jako środek trwały z pełnym odliczeniem (VAT 4 600,00 zł), korekta KOR -5 000,00 zł
  netto i VAT -1 150,00 zł, przyczyna `pozostale`: brak wpisu KPiR korekty, K_40 = -5 000,00 zł, K_41 = -1 150,00 zł.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.fa3 import _NS_MAIN
from eliczydlo.kpir import model as kpir_model
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import plik_xml_zakupu

NIP_DOSTAWCY = "1112223344"


def _cfg(katalog: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=katalog,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


@pytest.fixture
def baza(tmp_path):
    """Świeża baza JDG w osobnym katalogu, z zerowym remanentem początkowym 2026."""
    otwarte: list[sqlite3.Connection] = []

    def zaloz(nazwa: str):
        katalog = tmp_path / nazwa
        katalog.mkdir()
        polaczenie = db.polacz(katalog / "test.db")
        db.migruj(polaczenie)
        oznacz_podmiot(polaczenie)
        kpir_model.zapisz_remanent_poczatkowy(
            polaczenie, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
        )
        otwarte.append(polaczenie)
        return polaczenie, _cfg(katalog)

    yield zaloz
    for polaczenie in otwarte:
        polaczenie.close()


def _faktura(
    conn,
    *,
    nr_ksef: str,
    netto: str,
    vat: str,
    data: str = "2026-08-05",
    rodzaj_faktury: str | None = None,
    sciezka_xml: str | None = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, rodzaj_faktury, status_walidacji_xsd, zrodlo
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', '', ?, 'ok', 'ksef')
        """,
        (
            nr_ksef,
            f"FV/{nr_ksef}",
            NIP_DOSTAWCY,
            data,
            f"{data}T09:00:00+00:00",
            data,
            data,
            netto,
            vat,
            str(Decimal(netto) + Decimal(vat)),
            rodzaj_faktury,
        ),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    sciezka = sciezka_xml or plik_xml_zakupu(conn, f"zakup-{faktura_id}")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (sciezka, faktura_id))
    conn.commit()
    return faktura_id


def _xml_korekty(katalog: Path, nazwa: str, nr_ksef_oryginalu: str) -> str:
    """XML korekty z `DaneFaKorygowanej`: program czyta z niego numer KSeF faktury, którą korekta koryguje."""
    sciezka = katalog / nazwa
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Faktura xmlns="{_NS_MAIN}"><Fa>'
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "</Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _liczby_zakupu(conn) -> tuple[Decimal, Decimal]:
    """Kolumna 15 wpisu zakupu KPiR i K_43 rejestru VAT zakupu, jako liczby. Remanent początkowy też jest wierszem
    `kpir_wpis` (pozycja nr 1, kol. 15 = 0), więc wiersz wybiera się po `zrodlo_typ`, a nie po pierwszej pozycji."""
    kol15 = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    k43 = conn.execute("SELECT k_43 FROM rejestr_vat_zakup").fetchone()[0]
    return Decimal(str(kol15)), Decimal(str(k43))


def _pliki_eksportu(katalog: Path) -> list[Path]:
    eksport = katalog / "eksport"
    return [p for p in eksport.rglob("*") if p.is_file()] if eksport.exists() else []


def test_zapis_bez_plikow_daje_te_same_wiersze_co_z_eksportem(baza):
    conn_bez, cfg_bez = baza("bez-plikow")
    conn_z, cfg_z = baza("z-eksportem")
    faktura_bez = _faktura(conn_bez, nr_ksef="ZAK-1", netto="500.00", vat="115.00")
    faktura_z = _faktura(conn_z, nr_ksef="ZAK-1", netto="500.00", vat="115.00")

    wynik = uslugi_kpir.zaksieguj_zakup(
        cfg_bez, conn_bez, faktura_bez, kontekst=kontekst_testowy(), miesiac="2026-08",
        kolumna_kosztu="15", odliczenie="pelne",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg_z, conn_z, faktura_z, kontekst=kontekst_testowy(), miesiac="2026-08",
        kolumna_kosztu="15", odliczenie="pelne",
    )

    assert wynik.wpis_id is not None
    assert wynik.rejestr_vat_id is not None
    assert _liczby_zakupu(conn_bez) == _liczby_zakupu(conn_z) == (Decimal("500.00"), Decimal("115.00"))
    assert _pliki_eksportu(cfg_bez.katalog_glowny) == []
    assert _pliki_eksportu(cfg_z.katalog_glowny) != []


def test_adapter_bez_kolumny_kosztu_odmawia_przed_zapisem(baza):
    conn, cfg = baza("adapter")
    faktura = _faktura(conn, nr_ksef="ZAK-2", netto="500.00", vat="115.00")

    with pytest.raises(TypeError):
        polecenia.zaksieguj_fakture_zakupu(
            cfg, conn, faktura, kontekst=kontekst_testowy(), miesiac="2026-08"
        )

    # Remanent początkowy jest wpisem kpir_wpis, więc liczymy tylko wiersze zakupu.
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0


def test_korekta_srodka_bez_wpisu_zapisuje_te_same_kwoty_i_opis(baza, tmp_path):
    conn_bez, cfg_bez = baza("korekta-bez-plikow")
    conn_z, cfg_z = baza("korekta-z-eksportem")
    wyniki = []
    for conn, cfg in ((conn_bez, cfg_bez), (conn_z, cfg_z)):
        oryginal = _faktura(
            conn, nr_ksef="ZAK-SRODEK-VAT", netto="20000.00", vat="4600.00", data="2026-12-10"
        )
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, oryginal, kontekst=kontekst_testowy(), miesiac="2026-12",
            kolumna_kosztu="15", srodek_trwaly=True, odliczenie="pelne",
        )
        korekta = _faktura(
            conn, nr_ksef="KOR-SRODEK-VAT", netto="-5000.00", vat="-1150.00", data="2026-12-28",
            rodzaj_faktury="KOR",
            sciezka_xml=_xml_korekty(cfg.katalog_glowny, "kor-srodek.xml", "ZAK-SRODEK-VAT"),
        )
        wyniki.append((korekta, conn))

    (korekta_bez, _), (korekta_z, _) = wyniki
    zapis = uslugi_kpir.zaksieguj_zakup(
        cfg_bez, conn_bez, korekta_bez, kontekst=kontekst_testowy(), miesiac="2026-12",
        kolumna_kosztu="15", przyczyna_korekty="pozostale",
    )
    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg_z, conn_z, korekta_z, kontekst=kontekst_testowy(), miesiac="2026-12",
        kolumna_kosztu="15", przyczyna_korekty="pozostale",
    )

    assert zapis.tylko_vat is True
    assert zapis.wpis_id is None
    assert wynik.wpis_id is None
    assert wynik.opis_kosztu == zapis.opis_bez_wpisu
    assert "Oryginał to środek trwały" in wynik.opis_kosztu
    for conn, korekta in ((conn_bez, korekta_bez), (conn_z, korekta_z)):
        k40, k41 = conn.execute(
            "SELECT k_40, k_41 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
        ).fetchone()
        assert (Decimal(str(k40)), Decimal(str(k41))) == (Decimal("-5000.00"), Decimal("-1150.00"))
