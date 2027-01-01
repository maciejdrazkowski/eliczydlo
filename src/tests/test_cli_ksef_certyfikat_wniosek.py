"""Brama polecenia `ksef certyfikat-wniosek` — odmowy PRZED wyjściem w sieć.

Wniosek o certyfikat tworzy zasób po stronie KSeF (liczy się do limitu
wniosków), więc każda odmowa ma przyjść przed uwierzytelnieniem: środowisko
poza test/demo, brak `--nazwa` i `--referencja`, `--nazwa` razem z
`--referencja`, jawne `--srodowisko` odbiegające od configu bez
`--potwierdzam-srodowisko`. Sieć jest tu atrapą: te testy dowodzą bramy i
tej funkcji decyzji co `ksef pull` (reguła 4), nie drogi w KSeF — tę
prowadzą `test_ksef_certyfikaty.py` bez sieci i `test_ksef_certyfikaty_e2e.py`
na żywym api-test. Dowodem bramy jest atrapa, która RZUCA, gdyby doszła do
sieci: odmowa zatrzymuje polecenie, nie tylko drukuje ostrzeżenie.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import KsefError
from eliczydlo.ksef import certyfikaty
from tests.stare_fikstury import NIP_TESTOWY


def _repo(tmp_path: Path, *, srodowisko_domyslne: str) -> Path:
    (tmp_path / "config.toml").write_text(
        f"""[harmonogram]
system = "schtasks"

[firma]
nip = "{NIP_TESTOWY}"
nazwa = "Firma Testowa"

[sciezki]
baza_danych = "dane/eliczydlo.db"

[sekrety]
zrodlo = 'dpapi'
katalog = '{(tmp_path / "sekrety").as_posix()}'

[ksef]
srodowisko_domyslne = "{srodowisko_domyslne}"

[ksef.srodowiska.test]
base_url = "https://mock-ksef.test/api/v2"

[ksef.srodowiska.demo]
base_url = "https://mock-ksef-demo.test/api/v2"

[ksef.srodowiska.prod]
base_url = "https://mock-ksef.prod/api/v2"
""",
        encoding="utf-8",
    )
    return tmp_path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _repo(tmp_path, srodowisko_domyslne="test")


@pytest.fixture
def repo_prod(tmp_path: Path) -> Path:
    return _repo(tmp_path, srodowisko_domyslne="prod")


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), "ksef", *argv])


@pytest.fixture
def atrapa_sieci(monkeypatch: pytest.MonkeyPatch):
    """Zastępuje `certyfikaty.zloz_i_zapisz`: zwraca wynik albo rzuca, ale
    NIGDY nie milczy — wywołanie rejestruje, żeby testy odmowy udowodniły,
    że sieć nie była dotknięta."""
    wywolania: list[tuple[str, str]] = []

    def zapisz(cfg, srodowisko: str, typ: str, nazwa: str, **_kwargs):
        wywolania.append((srodowisko, typ))
        return certyfikaty.WynikWniosku(
            typ=typ,
            nazwa=nazwa or "licencja-test-1",
            numer_referencyjny="WN-1",
            numer_seryjny="5EF1A2B3",
            sciezka_p12=cfg.sekrety_katalog / certyfikaty.nazwa_pliku_p12(srodowisko, typ),
            wazne_do=datetime.now(timezone.utc) + timedelta(days=365),
        )

    monkeypatch.setattr(certyfikaty, "zloz_i_zapisz", zapisz)
    return wywolania


def test_domyślne_prod_odmawia_przed_siecią(repo_prod: Path, atrapa_sieci, capsys):
    """`[ksef] srodowisko_domyslne = "prod"` bez jawnego `--srodowisko`:
    odmowa zanim cokolwiek pójdzie w sieć, bo produkcja wymaga osobnej
    decyzji o pierwszej autoryzacji."""
    # `--nazwa` podane celowo: bez bramy polecenie doszłoby do atrapy, a nie zatrzymałoby się na brakach.
    assert (
        _uruchom(repo_prod, "certyfikat-wniosek", "--typ", "authentication", "--nazwa", "licencja-test-1")
        == 1
    )
    assert atrapa_sieci == []
    wyjscie = capsys.readouterr().out
    assert "ODMOWA" in wyjscie
    assert "prod" in wyjscie


def test_bez_nazwy_i_referencji_odmawia(repo: Path, atrapa_sieci, capsys):
    assert _uruchom(repo, "certyfikat-wniosek", "--typ", "authentication") == 1
    assert atrapa_sieci == []
    assert "ODMOWA: podaj --nazwa" in capsys.readouterr().out


def test_nazwa_z_referencja_odmawia(repo: Path, atrapa_sieci, capsys):
    """Kontynuacja używa wniosku już złożonego — nowa nazwa nie ma czego
    składać, więc obie opcje naraz to błąd wywołania."""
    assert (
        _uruchom(
            repo,
            "certyfikat-wniosek",
            "--typ",
            "authentication",
            "--nazwa",
            "licencja-test-1",
            "--referencja",
            "WN-1",
        )
        == 1
    )
    assert atrapa_sieci == []
    assert "--referencja i --nazwa nie idą razem" in capsys.readouterr().out


def test_demo_bez_potwierdzenia_odmawia(repo: Path, atrapa_sieci, capsys):
    """Jawne `--srodowisko` odbiegające od configu przechodzi przez TĘ SAMĄ
    bramę co `ksef pull` (`_wymus_potwierdzenie_srodowiska`)."""
    assert (
        _uruchom(
            repo,
            "certyfikat-wniosek",
            "--typ",
            "authentication",
            "--srodowisko",
            "demo",
            "--nazwa",
            "licencja-test-1",
        )
        == 1
    )
    assert atrapa_sieci == []
    wyjscie = capsys.readouterr().out
    assert "OSTRZEŻENIE" in wyjscie
    assert "--potwierdzam-srodowisko" in wyjscie


def test_demo_z_potwierdzeniem_dochodzi_do_wniosku(repo: Path, atrapa_sieci, capsys):
    assert (
        _uruchom(
            repo,
            "certyfikat-wniosek",
            "--typ",
            "offline",
            "--nazwa",
            "pieczec-offline-demo",
            "--srodowisko",
            "demo",
            "--potwierdzam-srodowisko",
        )
        == 0
    )
    assert atrapa_sieci == [("demo", "offline")]


def test_udany_bieg_wypisuje_metadane_bez_sekretow(repo: Path, atrapa_sieci, capsys):
    """Wyjście polecenia to metadane (plik, nazwa własna, numery, ważność) —
    ani klucz prywatny z katalogu sekretów, ani token sesji nie mają w nim
    drogę, bo domenna warstwa ich nie zwraca (pole `ostrzezenia` idzie
    jawnym kanałem)."""
    assert (
        _uruchom(repo, "certyfikat-wniosek", "--typ", "authentication", "--nazwa", "licencja-test-1")
        == 0
    )
    wyjscie = capsys.readouterr().out
    assert "wystawiony i zapisany" in wyjscie
    assert "licencja-test-1" in wyjscie
    assert "PRIVATE KEY" not in wyjscie
    assert "BEGIN" not in wyjscie


def test_ksef_error_konczy_komunikatem_bez_sladu_stosu(repo: Path, monkeypatch, capsys):
    """Odmowa z warstwy domenowej (np. limity, odrzucony wniosek) to zdanie
    dla człowieka z kodem przyczyny, nie traceback."""

    def odmowa(*_args, **_kwargs):
        raise KsefError("KSeF odmawia złożenia wniosku (limity).", kod="ksef.certyfikat_limit")

    monkeypatch.setattr(certyfikaty, "zloz_i_zapisz", odmowa)
    assert (
        _uruchom(repo, "certyfikat-wniosek", "--typ", "authentication", "--nazwa", "licencja-test-1")
        == 1
    )
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: KSeF odmawia")
    assert "Traceback" not in wyjscie
