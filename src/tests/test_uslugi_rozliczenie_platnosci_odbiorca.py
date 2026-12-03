"""Test — `podatki.urzedy` był
zbudowany, przetestowany i NIEWOŁANY, dokładnie ten sam kształt defektu
co tego samego dnia (`nierozstrzygniete_duplikaty_okresu` miała
komplet testów i żadnego wołającego). Zadanie „płatności nie mają
odbiorcy" nie jest zamknięte, dopóki `platnosci_miesiaca` faktycznie
pokazuje odbiorcę — więc DOWÓD IDZIE OD STRONY `platnosci_miesiaca`,
NIE OD STRONY `urzedy.znajdz` (ta ma już własne testy w
`tests/test_podatki_urzedy.py` — powtarzanie ich tutaj nie chroniłoby
przed niczym, dokładnie jak nauka z mówi).

Trzy stany `cfg.kod_urzedu_skarbowego`, nie dwa:

1. kod z wykazu -> `odbiorca` niesie prawdziwą nazwę urzędu,
2. kod spoza (celowo niepełnego) wykazu -> `odbiorca` niesie komunikat
   o braku, NIGDY pusty string i NIGDY wyjątek,
3. `config.toml [jpk] kod_urzedu_skarbowego` PUSTE (`Konfiguracja
   .kod_urzedu_skarbowego` rzuca `KonfiguracjaError`) -> `odbiorca`
   niesie komunikat o BRAKU KONFIGURACJI — inny tekst niż (2), bo to
   inny fakt: nic nie wpisano, a nie „wpisano coś, czego wykaz nie zna".
   To jest stan PRAWDZIWEGO `config.toml` repozytorium dziś (`[jpk]
   kod_urzedu_skarbowego = ""`) — czyli ścieżka, którą właściciel
   faktycznie trafi jako pierwszą, nie przypadek brzegowy."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config, db
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import NIP_TESTOWY, zasiej_zbieg_tytulow

OKRES = "2026-08"


def _cfg_conn(tmp_path: Path, *, kod_urzedu_skarbowego: str | None) -> tuple[core_config.Konfiguracja, sqlite3.Connection]:
    """Ta sama konstrukcja co `test_uslugi_rozliczenie_procesy.py::cfg_conn`
    (config.toml prawdziwie wczytany przez `core.config.wczytaj`, nie
    obiekt sklejony ręcznie) — TU jako funkcja, nie fixture, bo każdy
    test tego pliku potrzebuje INNEJ wartości `kod_urzedu_skarbowego`
    (w tym: linii CAŁKOWICIE nieobecnej w pliku, żeby odtworzyć
    dokładnie ten stan, jaki ma dziś prawdziwy `config.toml`)."""
    (tmp_path / "dane").mkdir()
    linia_kodu = (
        f'kod_urzedu_skarbowego = "{kod_urzedu_skarbowego}"\n'
        if kod_urzedu_skarbowego is not None
        else 'kod_urzedu_skarbowego = ""\n'
    )
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        f"[jpk]\n{linia_kodu}",
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    zasiej_zbieg_tytulow(conn)
    return cfg, conn


def test_kod_z_wykazu_daje_prawdziwa_nazwe_urzedu(tmp_path: Path):
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego="0202")
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES)
        pit, skladka, vat = wynik.pozycje

        assert pit.odbiorca == "URZĄD SKARBOWY W BOLESŁAWCU"
        assert vat.odbiorca == "URZĄD SKARBOWY W BOLESŁAWCU"
        # Składka idzie do ZUS, nie do urzędu skarbowego — jej nie dotyczy.
        assert skladka.odbiorca == ""
    finally:
        conn.close()


def test_kod_spoza_wykazu_niesie_komunikat_nie_pusty_string_nie_wyjatek(tmp_path: Path):
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego="9999")
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES)
        pit, _skladka, vat = wynik.pozycje

        for odbiorca in (pit.odbiorca, vat.odbiorca):
            assert odbiorca != ""
            assert "9999" in odbiorca
            assert "brak w wykazie" in odbiorca
    finally:
        conn.close()


def test_kod_pusty_niesie_komunikat_o_braku_konfiguracji_rozny_od_braku_w_wykazie(
    tmp_path: Path,
):
    """To jest stan `config.toml` repozytorium — nie
    przypadek brzegowy. `KonfiguracjaError` z `cfg.kod_urzedu_skarbowego`
    NIE MOŻE przebić się jako wyjątek z `platnosci_miesiaca` (ekran by
    się wywrócił zamiast pokazać pozostałe pięć pozycji) i NIE MOŻE dać
    tego samego tekstu co „kod spoza wykazu" — to są dwa różne fakty
    (nic nie wpisano / coś wpisano, wykaz tego nie zna) i dwie różne
    czynności naprawcze."""
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego=None)
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES)
        pit, _skladka, vat = wynik.pozycje

        for odbiorca in (pit.odbiorca, vat.odbiorca):
            assert odbiorca != ""
            assert "brak konfiguracji" in odbiorca
            assert "brak w wykazie" not in odbiorca
    finally:
        conn.close()


def test_kod_pusty_faktycznie_rzuca_konfiguracjaerror_z_wlasciwosci(tmp_path: Path):
    """Kontrola założenia: `Konfiguracja.kod_urzedu_skarbowego` rzuca
    `KonfiguracjaError` dla pustego pola — jeśli kiedyś przestanie, ten
    test czerwienieje pierwszy i mówi dlaczego, zanim ktokolwiek zacznie
    się zastanawiać, czemu `platnosci_miesiaca` mówi „brak w wykazie"
    zamiast „brak konfiguracji" dla świeżo zainstalowanego programu."""
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego=None)
    try:
        with pytest.raises(core_config.KonfiguracjaError):
            cfg.kod_urzedu_skarbowego
    finally:
        conn.close()
