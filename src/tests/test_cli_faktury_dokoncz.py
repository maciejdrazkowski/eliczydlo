"""`faktury dokoncz-ksiegowanie` z wiersza poleceń (uwaga C139#7 z recenzji).

Przed poprawką CLI przekazywało `gtu=` i `tp=` do `uslugi.faktury.dokoncz_ksiegowanie`
oraz `uslugi.ksiegi_dokumenty.dokoncz_dekretacje`, a żadna z tych funkcji tych parametrów
nie ma. Każde wywołanie kończyło się `TypeError`, zanim usługa sprawdziła fakturę.
GTU i TP usługa czyta z zapisanej faktury (`rejestr_vat.model.gtu_i_tp_faktury`).

Test jest czerwony bez poprawki: `main` rzuca `TypeError`, a nie zwraca odmowy.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.stare_fikstury import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_dokoncz_faktury_bez_braku_odmawia_komunikatem(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    kod = main(["--config", str(repo / "config.toml"), "faktury", "dokoncz-ksiegowanie", "--faktura", "999"])

    assert kod == 1
    assert "nie ma niedokończonego księgowania" in capsys.readouterr().out
