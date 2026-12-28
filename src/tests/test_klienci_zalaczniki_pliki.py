"""Pliki zapisywane przez adaptery rejestracji dokumentów (uwagi C143#2, C144#3, C144#4, C144#5).

Każdy test zaczyna od pliku ucietego w poprzedniej próbie (awaria dysku w trakcie zapisu),
o tej samej nazwie co plik z treścią, którą wgrywa użytkownik. Program nie może uznać takiego
pliku za kompletny: ma go nadpisać pełną treścią.

Test załącznika rocznego sprawdza też rok: panel „Załączniki roczne” wybiera dokumenty po
`data_dokumentu`, więc bez daty dokument nie pojawia się na liście roku.
Testy są czerwone bez poprawki: plik ucięty zostaje, a dokument bez daty nie wchodzi do listy roku.
"""

from __future__ import annotations

import contextlib
import hashlib
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

PDF = b"%PDF-1.4\n% zestawienie roczne 2026, dane testowe\n%%EOF\n"
XML = b'<?xml version="1.0" encoding="UTF-8"?>\n<Deklaracja dane="testowe"/>\n'


def _sciezka_biezaca(cfg, *czesci: str, nazwa: str, zawartosc: bytes) -> Path:
    skrot = hashlib.sha256(zawartosc).hexdigest()[:12]
    return cfg.sciezka("biezace").joinpath(*czesci) / f"{skrot}-{nazwa}"


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport", "baza_danych": "test.db"},
        },
    )


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_potwierdzenie_przelewu_nadpisuje_uciety_plik(cfg, conn, kontekst) -> None:
    sciezka = _sciezka_biezaca(cfg, "wplaty-platnika", nazwa="przelew.pdf", zawartosc=PDF)
    sciezka.parent.mkdir(parents=True)
    sciezka.write_bytes(PDF[:10])
    # Usługa składek może odmówić (dane testowe), ale plik zapisuje adapter przed jej wywołaniem.
    with contextlib.suppress(Exception):
        polecenia.zaplac_skladki_platnika_z_bajtow(
            cfg,
            conn,
            kontekst=kontekst,
            okres="2026-08",
            data_tekst="2026-09-20",
            kwota_tekst="0,00",
            nazwa="przelew.pdf",
            zawartosc=PDF,
        )

    assert sciezka.read_bytes() == PDF


def test_pit4r_z_bajtow_nadpisuje_uciety_plik(cfg, conn, kontekst) -> None:
    sciezka = _sciezka_biezaca(cfg, "2026", "pit4r", nazwa="pit4r.xml", zawartosc=XML)
    sciezka.parent.mkdir(parents=True)
    sciezka.write_bytes(XML[:12])
    # Odnotowanie złożenia może odmówić (brak rejestru w bazie testowej), plik i tak zapisuje adapter.
    with contextlib.suppress(Exception):
        polecenia.odnotuj_pit4r_z_bajtow(
            cfg,
            conn,
            kontekst=kontekst,
            rok=2026,
            nazwa="pit4r.xml",
            zawartosc=XML,
            zlozono="2027-01-20",
        )

    assert sciezka.read_bytes() == XML


def test_zalacznik_roczny_z_bajtow_nadpisuje_uciety_plik_i_dostaje_rok(cfg, conn, kontekst) -> None:
    sciezka = _sciezka_biezaca(cfg, "2026", "zalaczniki-roczne", nazwa="zestawienie.pdf", zawartosc=PDF)
    sciezka.parent.mkdir(parents=True)
    sciezka.write_bytes(PDF[:10])

    polecenia.zarejestruj_zalacznik_roczny_z_bajtow(
        cfg, conn, 2026, "zestawienie.pdf", PDF, "2026-03-15", kontekst=kontekst
    )

    assert sciezka.read_bytes() == PDF
    assert len(uslugi_dokumenty.zalaczniki_roku(conn, 2026)) == 1


def test_zalacznik_wskazany_z_dysku_jest_kopiowany_do_katalogu_roku(cfg, conn, kontekst, tmp_path: Path) -> None:
    pobrane = tmp_path / "pobrane"
    pobrane.mkdir()
    zrodlo = pobrane / "zestawienie.pdf"
    zrodlo.write_bytes(PDF)

    polecenia.zarejestruj_zalacznik_roczny(cfg, conn, str(zrodlo), 2026, "2026-03-15", kontekst=kontekst)
    zrodlo.unlink()  # porządki w katalogu pobranych nie mogą zabrać załącznika z rejestru

    kopia = _sciezka_biezaca(cfg, "2026", "zalaczniki-roczne", nazwa="zestawienie.pdf", zawartosc=PDF)
    assert kopia.read_bytes() == PDF
    assert len(uslugi_dokumenty.zalaczniki_roku(conn, 2026)) == 1


def test_zalacznik_roczny_z_bajtow_sprzata_plik_gdy_rejestracja_odmowi(cfg, conn, kontekst, monkeypatch) -> None:
    """Rejestracja w dokumentach odmawia po zapisie pliku: wyjątek idzie dalej, a plik, którego wcześniej nie było, znika.
    Przed poprawką funkcja kończyła się `NameError` (brak importu `transakcja` i `sprzataj_po_wycofaniu`), więc test pada
    na `pytest.raises(RuntimeError)`, a nie na asercji o pliku."""

    def odmowa(*_args, **_kwargs):
        raise RuntimeError("odmowa rejestracji")

    monkeypatch.setattr(uslugi_dokumenty, "zarejestruj_plik", odmowa)
    sciezka = _sciezka_biezaca(cfg, "2026", "zalaczniki-roczne", nazwa="zestawienie.pdf", zawartosc=PDF)

    with pytest.raises(RuntimeError, match="odmowa rejestracji"):
        polecenia.zarejestruj_zalacznik_roczny_z_bajtow(
            cfg, conn, 2026, "zestawienie.pdf", PDF, "2026-03-15", kontekst=kontekst
        )

    assert not sciezka.exists()
