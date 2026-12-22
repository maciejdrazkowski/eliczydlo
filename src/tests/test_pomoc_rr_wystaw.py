"""Pomoc `rr wystaw` nie mówi, że wystawienie nic nie księguje: koszt netto idzie do KPiR od razu.

Usługa `uslugi.vat_rr.wystaw_fakture` wpisuje koszt netto w miesiącu wystawienia (art. 22 ust. 6b PIT),
a zwrot VAT rozstrzyga `rr zaplac`. Pomoc, która mówi „bez księgowania”, zachęca do wystawienia na próbę
i do ręcznego dopisania kosztu, który już jest w księdze.
"""

from __future__ import annotations

import pytest

from eliczydlo.__main__ import main


def _pomoc_rr_wystaw(capsys) -> str:
    """Lista poleceń `rr --help` (tam stoi opis `wystaw`) z pojedynczymi spacjami, żeby łamanie wiersza argparse nie psuło porównań."""
    with pytest.raises(SystemExit):
        main(["rr", "--help"])
    return " ".join(capsys.readouterr().out.split())


def test_pomoc_rr_wystaw_nie_obiecuje_braku_ksiegowania(capsys):
    tekst = _pomoc_rr_wystaw(capsys)

    assert "bez księgowania" not in tekst
    assert "księguje koszt netto w KPiR w miesiącu wystawienia" in tekst
    assert "zwrot VAT rozstrzyga `rr zaplac`" in tekst
