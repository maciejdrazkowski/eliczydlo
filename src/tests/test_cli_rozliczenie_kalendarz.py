"""`rozliczenie kalendarz` z wiersza poleceń: eksport terminów do .ics.

Dowodem jest to, co program zrobił przez `main(argv)`: kod powrotu,
bajty pliku pod `20_BIEZACE/<rok>/kalendarz/` i wyjście na ekran.
Ta sama funkcja, którą wołają okno i strona
(`klienci.polecenia.zapisz_kalendarz`), więc parytet z CLI jest
prawdziwy, a nie deklarowany.

Para spółka/JDG: spółka nie ma w pliku JPK_V7, ZUS DRA ani PIT-36L, bo te
terminy liczy `uslugi.skrzynka.terminy_podmiotu` według formy prawnej. Jedyne
wydarzenie spółki w okresie to koniec wyjątku faktur poza KSeF (31.12.2026).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy, oznacz_profil_vat

_OKRES = ["--od", "2026-09-01", "--do", "2026-12-31"]
_NAZWA_PLIKU = "2026/kalendarz/terminy-2026-09-01_2026-12-31.ics"


def _podmiot(katalog: Path, forma: str, nip: str) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(f"założenie podmiotu {forma}", nip=nip),
        nip=nip,
        nazwa="Testowy Podmiot",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna=forma,
    )
    return wynik.plik_config


@pytest.fixture
def jdg(tmp_path: Path) -> Path:
    """Jednoosobowa działalność z profilem liniowym: zaliczka PIT dostaje nazwę z formy, a bez profilu
    program jej nie wpisuje (`uslugi.skrzynka._wplaty_pit_i_ryczaltu`)."""
    plik = _podmiot(tmp_path / "jdg", "jdg", NIP_TESTOWY)
    assert main(["--config", str(plik), "podatki", "profil", "zapisz", "--od", "2026-01-01",
                 "--forma-opodatkowania", "liniowy", "--status-vat", "niezarejestrowany",
                 "--czestotliwosc-jpk", "miesieczna", "--kod-urzedu-skarbowego", "1471",
                 "--nazwa-urzedu", "Urząd Skarbowy Testowy",
                 "--adres-urzedu", "ul. Testowa 1, 00-001 Warszawa"]) == 0
    return plik


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka bez okresu obrotowego i kartoteki CIT (jak fixture
    `spolka_bez_okresu` w `test_uslugi_skrzynka_spolka.py`) i z profilem VAT „niezarejestrowany”: start
    zostawia status pusty, a wtedy program nie zgaduje terminu JPK, tylko pokazuje brak (`uslugi.skrzynka._brak_jpk_vat`). Profil „niezarejestrowany” od 1.01.2026 wyłącza ten obowiązek. Jedyny termin okresu
    2026-09-01..2026-12-31 to koniec wyjątku faktur poza KSeF (art. 145m ustawy o VAT, 31.12.2026)."""
    plik = _podmiot(tmp_path / "spolka", "sp_zoo", NIP_TESTOWY_SPOLKA)
    sciezka_bazy = core_config.wczytaj(sciezka_config=plik).sciezka("baza_danych")
    conn = db.polacz(sciezka_bazy)
    try:
        oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    finally:
        conn.close()
    return plik


def _plik(plik_config: Path) -> Path:
    """Oczekiwane miejsce pliku liczone z configu, nie z wyjścia."""
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    return cfg.sciezka("biezace") / _NAZWA_PLIKU


def test_kalendarz_jdg_zapisuje_plik_i_wypisuje_sciezke(
    jdg: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--config", str(jdg), "rozliczenie", "kalendarz", *_OKRES]) == 0
    wyjscie = capsys.readouterr().out

    plik = _plik(jdg)
    assert plik.is_file(), plik
    assert plik.read_bytes().startswith(b"BEGIN:VCALENDAR\r\n")
    assert "Zapisano:" in wyjscie and str(plik) in wyjscie
    assert "SHA-256:" in wyjscie
    assert "10 wydarzeń" in wyjscie


def test_kalendarz_odmawia_gdy_od_jest_po_do_bez_pliku(
    jdg: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kod = main(
        [
            "--config",
            str(jdg),
            "rozliczenie",
            "kalendarz",
            "--od",
            "2026-12-31",
            "--do",
            "2026-09-01",
        ]
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wyjscie and "późniejszy" in wyjscie
    assert "Plik NIE powstał." in wyjscie
    assert not _plik(jdg).exists()
    assert not _plik(jdg).parent.exists()


def test_kalendarz_odmawia_zly_napis_daty_nazywajac_go(
    jdg: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kod = main(
        ["--config", str(jdg), "rozliczenie", "kalendarz", "--od", "2026-13-01", "--do", "2026-12-31"]
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wyjscie and "'2026-13-01'" in wyjscie and "RRRR-MM-DD" in wyjscie
    assert not _plik(jdg).exists()


def test_kalendarz_spolki_bez_rejestracji_vat_bez_jpk_i_dra(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--config", str(spolka), "rozliczenie", "kalendarz", *_OKRES]) == 0
    wyjscie = capsys.readouterr().out
    assert "Zapisano:" in wyjscie
    # Dodatnio: plik ma dokładnie jedno wydarzenie, koniec wyjątku KSeF z 31.12.2026. Sam brak
    # nieobecności przechodziłby też dla pustego pliku, więc tego nie wystarcza.
    assert "1 wydarzenie w pliku" in wyjscie

    bajty = _plik(spolka).read_bytes()
    wydarzenia = bajty.decode("utf-8").replace("\r\n ", "").split("BEGIN:VEVENT\r\n")[1:]
    assert len(wydarzenia) == 1
    assert "SUMMARY:Koniec wyjątku faktur poza KSeF (art. 145m ustawy o VAT)" in wydarzenia[0]
    assert "DTSTART;TZID=" in wydarzenia[0] and ":20261231T" in wydarzenia[0]

    assert b"ZUS DRA" not in bajty
    assert b"JPK_V7" not in bajty
    assert b"PIT-36L" not in bajty
