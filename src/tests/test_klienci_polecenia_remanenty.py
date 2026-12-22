"""Okno i wiersz poleceń eksportują remanenty do TEGO SAMEGO pliku
(reguła 4 AGENTS.md: rozjazd GUI/CLI to defekt okna).

Wcześniej adapter okna `eksportuj_remanenty` wołał `kpir.eksport` wprost
i pisał `dane/eksport/remanenty_{rok}.csv`, a `eliczydlo kpir eksportuj
remanenty` pisał `dane/eksport/remanenty.csv` przez `uslugi.kpir`. Dowodem
zgodności są bajty pliku, nie ścieżka zwrócona przez funkcję."""

from __future__ import annotations

from pathlib import Path

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.klienci import polecenia, sesja
from tests.conftest import NIP_TESTOWY, kontekst_testowy


def _config(tmp_path: Path, *, zakonczenie: str | None = None, rozpoczecie: str = "2026-07-14") -> Path:
    plik = tmp_path / "config.toml"
    koniec = f"data_zakonczenia = {zakonczenie}\n" if zakonczenie else ""
    plik.write_bytes(
        (
            "[baza]\n"
            "migracja_przy_starcie = true\n"
            "[firma]\n"
            'nazwa = "Testowa"\n'
            f'nip = "{NIP_TESTOWY}"\n'
            'forma_prawna = "jdg"\n'
            "[dzialalnosc]\n"
            f"data_rozpoczecia = {rozpoczecie}\n"
            + koniec +
            "[sciezki]\n"
            'baza_danych = "dane/eliczydlo.db"\n'
            'eksport = "dane/eksport"\n'
        ).encode()
    )
    return plik


def _otworz(plik: Path):
    cfg = core_config.wczytaj(sciezka_config=plik)
    return cfg, sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")


def test_okno_i_cli_pisza_ten_sam_plik_remanentow(tmp_path, capsys):
    plik_config = _config(tmp_path)
    cfg, conn = _otworz(plik_config)
    try:
        conn.execute(
            "INSERT INTO remanent (rok, typ, data, wartosc) VALUES (?, ?, ?, ?)",
            (2026, "poczatkowy", "2026-07-14", "45000.00"),
        )
    finally:
        conn.close()

    assert main(["--config", str(plik_config), "kpir", "eksportuj", "remanenty"]) == 0
    capsys.readouterr()
    eksport = tmp_path / "dane" / "eksport"
    plik_cli = eksport / "remanenty.csv"
    bajty_cli = plik_cli.read_bytes()
    plik_cli.unlink()

    cfg, conn = _otworz(plik_config)
    try:
        wynik = polecenia.eksportuj_remanenty(cfg, conn, kontekst=kontekst_testowy())
    finally:
        conn.close()

    assert wynik == plik_cli
    assert plik_cli.read_bytes() == bajty_cli
    assert "poczatkowy" in bajty_cli.decode("utf-8")
    assert sorted(p.name for p in eksport.iterdir()) == ["remanenty.csv"], (
        "okno zostawiło drugi plik remanentów obok tego z CLI"
    )


def test_koncowy_na_31_12_gasnie_z_powodem_gdy_dzialalnosc_konczy_sie_w_roku(tmp_path):
    """Działalność zakończona 30.06.2026 (config): remanent końcowy na 31.12.2026 nie zastępuje spisu z dnia
    zakończenia (art. 14 ust. 5 ustawy o VAT). Przycisk na ekranie ma to pokazać przed kliknięciem, a nie
    dopiero odmową po kliknięciu. Bez poprawki pole `blokada_koncowy` byłoby puste."""
    # Zakończenie nie może wypaść przed rozpoczęciem (config.data_zakonczenia), więc działalność startuje wcześniej.
    plik_config = _config(tmp_path, zakonczenie="2026-06-30", rozpoczecie="2025-03-01")
    cfg, conn = _otworz(plik_config)
    try:
        dane = polecenia.pobierz_remanenty_roku(cfg, conn, 2026, kontekst=kontekst_testowy())
    finally:
        conn.close()

    assert dane.blokada_koncowy == (
        "Działalność zakończyła się albo przekształciła w tym roku (2026-06-30), "
        "więc remanent na 31.12.2026 nie zastępuje spisu na ten dzień. Spis z natury sporządza się przez "
        "`dzialalnosc spis` albo `przeksztalcenie spis`."
    )


def test_okno_bez_remanentow_nie_pisze_pliku(tmp_path):
    """Pusta tabela: ta sama odpowiedź co CLI („nic do wyeksportowania”),
    czyli `None` i brak pliku — nie plik z samym nagłówkiem."""
    cfg, conn = _otworz(_config(tmp_path))
    try:
        wynik = polecenia.eksportuj_remanenty(cfg, conn, kontekst=kontekst_testowy())
    finally:
        conn.close()
    assert wynik is None
    assert not (tmp_path / "dane" / "eksport" / "remanenty.csv").exists()
