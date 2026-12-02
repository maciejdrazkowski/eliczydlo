"""`ksef dosylka` z wiersza poleceń — obsługa wyjątków domenowych.

Do tej zmiany `_polecenie_ksef_dosylka` nie łapał ŻADNEGO wyjątku z
`uslugi.ksef.dosylka_i_eksportuj` — `ksef.dosylka.DosylkaError`,
`ksef.proba.NierozstrzygnietaWysylkaError` i nowy `ksef.dosylka
.NumerKsefJuzNadanyError` dochodziły do właściciela firmy jako surowy
traceback zamiast czytelnego `BŁĄD: ...`. Zachowanie samej `dosylka
_i_eksportuj` jest już pokryte w `test_ksef_dosylka.py`; tu mierzymy
WYŁĄCZNIE CLI — że wołanie `main` łapie każdy z trzech wyjątków, drukuje
jego treść i zwraca kod 1, zamiast pozwolić mu wylecieć z `main`."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.ksef.dosylka import DosylkaError, NumerKsefJuzNadanyError
from eliczydlo.ksef.proba import NierozstrzygnietaWysylkaError
from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


@pytest.mark.parametrize(
    "wyjatek",
    [
        NumerKsefJuzNadanyError("faktura FV/2026/7 ma już numer KSeF 9999"),
        NierozstrzygnietaWysylkaError("próba wysyłki faktury FV/2026/7 nierozstrzygnięta"),
        DosylkaError("plik XML faktury FV/2026/7 nie istnieje na dysku"),
    ],
    ids=["NumerKsefJuzNadanyError", "NierozstrzygnietaWysylkaError", "DosylkaError"],
)
def test_wyjatek_domenowy_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys, monkeypatch, wyjatek):
    def _rzuc(*args, **kwargs):
        raise wyjatek

    monkeypatch.setattr(uslugi_ksef, "dosylka_i_eksportuj", _rzuc)

    kod = _uruchom(repo, "ksef", "dosylka")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert str(wyjatek) in wydruk


def test_brak_faktur_offline_dziala_jak_dotad(repo, capsys):
    """Regres na ścieżkę bez błędu — baza świeżo zmigrowana nie ma żadnej
    faktury offline czekającej na dosłanie."""
    assert _uruchom(repo, "ksef", "dosylka") == 0
    assert "Brak faktur w trybie offline" in capsys.readouterr().out
