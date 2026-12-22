"""CLI `ksiegi sprawozdanie xml` i `ksiegi sprawozdanie tekst`: ten sam zapis i ta sama odmowa co
okno i strona. Po zapisie pliku CLI podaje polecenie `zlozenia dodaj` z KRS w uwagach.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.test_cli_ksiegi_sprawozdanie_werdykt import spolka  # noqa: F401  (fixture)
from tests.test_ksiegi_sprawozdanie_xml import _uzupelnij_config


@pytest.fixture(autouse=True)
def _rok_2027_juz_po_dniu_bilansowym(monkeypatch: pytest.MonkeyPatch) -> None:
    # Rok 2027 kończy się 31.12.2027; bez tego zegaru XML za ten rok jest odmową (art. 52 ust. 1).
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2028, 1, 10))


def test_xml_w_cli_odmawia_bez_tekstow_a_po_nich_podaje_wskazowke_zlozenia(spolka: Path, capsys) -> None:  # noqa: F811
    assert main([
        "--config", str(spolka), "ksiegi", "podpis", "--okres", "1",
        "--podpisal", "Testowy Prezes", "--dzien", "2027-03-15",
    ]) == 0
    capsys.readouterr()

    assert main(["--config", str(spolka), "ksiegi", "sprawozdanie", "xml", "--rok", "2027"]) == 1
    wydruk = capsys.readouterr().out
    assert wydruk.startswith("BŁĄD: ")
    assert "uproszczenia (P_4)" in wydruk
    assert "Traceback" not in wydruk

    assert main([
        "--config", str(spolka), "ksiegi", "sprawozdanie", "tekst", "--rok", "2027",
        "--uproszczenia", "Nie stosowano uproszczeń.", "--kontynuacja", "tak",
        "--zagrozenie", "nie", "--informacja-dodatkowa", "Brak zdarzeń po dniu bilansowym.",
    ]) == 0
    capsys.readouterr()

    # Adres siedziby z configu: bez kluczy `[firma] siedziba_*` odmowa nazywa je wszystkie.
    # Konfiguracja to odmowa `main` (kod 1 i „BŁĄD:”), nie wyjątek.
    assert main(["--config", str(spolka), "ksiegi", "sprawozdanie", "xml", "--rok", "2027"]) == 1
    assert "siedziba_nr_domu" in capsys.readouterr().out

    _uzupelnij_config(spolka, siedziba=True)
    assert main(["--config", str(spolka), "ksiegi", "sprawozdanie", "xml", "--rok", "2027"]) == 0
    wyjscie = capsys.readouterr().out
    assert "zlozenia dodaj --kanal inny" in wyjscie
    assert "--uwagi 'KRS 0000123456'" in wyjscie
    assert (spolka.parent / "dane" / "eksport" / "e-sprawozdanie-SFJMAZ-2027.xml").is_file()
