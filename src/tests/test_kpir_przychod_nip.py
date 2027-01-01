"""Ręczny przychód KPiR: NIP kontrahenta jest opcjonalny (raport kasy), a podany musi przejść
sumę kontrolną. Nazwy kontrahenta program nie pyta, bo K_5A bierze się z `kontrahenci_cache`.

Wartości liczone ręcznie:
- NIP 1111111111: 1*6+1*5+1*7+1*2+1*3+1*4+1*5+1*6+1*7 = 45, 45 mod 11 = 1, ostatnia cyfra 1: poprawny.
- NIP 1111111112: ta sama reszta 1, ostatnia cyfra 2: błędny, ma być odrzucony.
- Kwota netto 1234,56 zł, bez VAT, trafia do kol. 11 (kol. 9 + kol. 10 = 1234,56 + 0,00).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db, zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import widok as kpir_widok
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot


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


@pytest.fixture
def przed_terminem(monkeypatch):
    # Termin zapisu za sierpień to 21.09.2026, więc 10.09.2026 nie daje ostrzeżenia.
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 9, 10, 9, 0).astimezone())


def _przychod(conn, cfg, *, nip: str, nr_ksef: str | None = None):
    return uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 10),
        nip_kontrahenta=nip,
        nazwa_kontrahenta="",
        opis="Sprzedaż bez faktury",
        kwota_netto=Decimal("1234.56"),
        nip_pracodawcow=[],
        nr_ksef=nr_ksef,
        nr_dowodu="PAR/2026/7",
    )


def test_przychod_bez_kontrahenta_zostawia_kol5_i_kol6_puste(conn, cfg, przed_terminem):
    _przychod(conn, cfg, nip="")

    wiersz = kpir_widok.wiersze_roku(conn, 2026)[-1]
    assert wiersz.kol5_id_podatkowy_kraj is None
    assert wiersz.kol6_nazwa is None
    assert wiersz.kol11_razem_przychod == Decimal("1234.56")


def test_przychod_z_bledna_suma_kontrolna_nip_odmawia_bez_wiersza(conn, cfg, przed_terminem):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przychod(conn, cfg, nip="1111111112")

    assert blad.value.kod == "kpir.nip_kontrahenta"
    # Zostaje tylko wiersz remanentu (lp 1), przychodu nie ma.
    assert len(kpir_widok.wiersze_roku(conn, 2026)) == 1


def test_przychod_zapisuje_nip_znormalizowany_bez_kresek(conn, cfg, przed_terminem):
    _przychod(conn, cfg, nip="111-111-11-11")

    wiersz = kpir_widok.wiersze_roku(conn, 2026)[-1]
    assert wiersz.kol5_id_podatkowy_kraj == "PL1111111111"
    assert wiersz.kol11_razem_przychod == Decimal("1234.56")


def test_przychod_z_data_zdarzenia_z_innego_roku_odmawia_bez_wiersza(conn, cfg, przed_terminem):
    # Rok 2026 w KPiR, a zdarzenie 5.12.2025 należy do roku 2025: odmowa przed zapisem, zostaje wiersz remanentu.
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            rok=2026,
            miesiac="2026-01",
            data_zdarzenia=date(2025, 12, 5),
            nip_kontrahenta="",
            nazwa_kontrahenta="",
            opis="Sprzedaż bez faktury",
            kwota_netto=Decimal("1234.56"),
            nip_pracodawcow=[],
            nr_dowodu="PAR/2025/12",
        )

    assert blad.value.kod == "kpir.data_inny_rok"
    assert len(kpir_widok.wiersze_roku(conn, 2026)) == 1


def test_przychod_z_numerem_ksef_w_zlym_wzorcu_odmawia_bez_wiersza(conn, cfg, przed_terminem):
    """Numer `123` trafiłby do K_3B JPK_PKPiR i walidacja XSD odrzuciłaby cały plik za rok
    (R004#5). Odmowa przed zapisem: zostaje tylko wiersz remanentu, bez przychodu."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przychod(conn, cfg, nip="", nr_ksef="123")

    assert blad.value.kod == "kpir.nr_ksef"
    assert len(kpir_widok.wiersze_roku(conn, 2026)) == 1


def test_przychod_z_poprawnym_numerem_ksef_zapisuje_go_w_kol3(conn, cfg, przed_terminem):
    _przychod(conn, cfg, nip="", nr_ksef="1111111111-20260701-0A1B2C-3D4E5F-01")

    wiersz = kpir_widok.wiersze_roku(conn, 2026)[-1]
    assert wiersz.kol3_nr_ksef == "1111111111-20260701-0A1B2C-3D4E5F-01"


def _przychod_reczny(conn, cfg, *, kwota: Decimal, opis: str = "Sprzedaż bez faktury", nr_dowodu: str = "PAR/2026/7"):
    return uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 10),
        nip_kontrahenta="",
        nazwa_kontrahenta="",
        opis=opis,
        kwota_netto=kwota,
        nip_pracodawcow=[],
        nr_dowodu=nr_dowodu,
    )


def test_przychod_z_kwota_o_trzech_miejscach_po_przecinku_odmawia_bez_wiersza(conn, cfg, przed_terminem):
    # "1.234" to 1,234 zł: trzy miejsca po przecinku, a K_7 przyjmuje grosze. Odmowa przed zapisem,
    # zostaje wiersz remanentu (lp 1), bez przychodu.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przychod_reczny(conn, cfg, kwota=Decimal("1.234"))

    assert blad.value.kod == "kpir.kwota_dokladnosc"
    assert len(kpir_widok.wiersze_roku(conn, 2026)) == 1


def test_przychod_z_opisem_dluzszym_niz_256_znakow_odmawia_bez_wiersza(conn, cfg, przed_terminem):
    # Opis 257 znaków przekracza K_6 (256). Odmowa przed zapisem, zostaje wiersz remanentu.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przychod_reczny(conn, cfg, kwota=Decimal("1234.50"), opis="A" * 257)

    assert blad.value.kod == "kpir.dlugosc_pola"
    assert len(kpir_widok.wiersze_roku(conn, 2026)) == 1


def test_przychod_z_numerem_dowodu_dluzszym_niz_256_znakow_odmawia_bez_wiersza(conn, cfg, przed_terminem):
    # Numer dowodu 257 znaków trafia do K_4, który ma tę samą granicę 256.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przychod_reczny(conn, cfg, kwota=Decimal("1234.50"), nr_dowodu="D" * 257)

    assert blad.value.kod == "kpir.dlugosc_pola"
    assert len(kpir_widok.wiersze_roku(conn, 2026)) == 1


def test_przychod_z_opisem_i_dowodem_po_256_znakow_przechodzi(conn, cfg, przed_terminem):
    # Granica: 256 znaków to jeszcze poprawny wpis. Kwota 1234,50 zł idzie do kol. 11 bez zmian.
    _przychod_reczny(conn, cfg, kwota=Decimal("1234.50"), opis="A" * 256, nr_dowodu="D" * 256)

    wiersz = kpir_widok.wiersze_roku(conn, 2026)[-1]
    assert wiersz.kol11_razem_przychod == Decimal("1234.50")
