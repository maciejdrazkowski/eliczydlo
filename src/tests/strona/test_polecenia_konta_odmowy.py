"""Polecenia konta: różne hasła przy zakładaniu konta to odmowa z kodem 1, bez konta i bez hasła na wyjściu.

Dane są fikcyjne. Hasło podaje funkcja zastępcza zamiast `getpass`.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.logowanie import polecenia

T0 = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
LOGIN = "jan.kowalski"
HASLO = "Fikcyjne-haslo-2027"
HASLO_INNE = "Inne-fikcyjne-haslo-2027"
CONFIG = '[strona]\nbaza_kont = "web.db"\norigin = "https://ksiegi.example"\nrp_id = "ksiegi.example"\n'


@pytest.fixture
def config(tmp_path: Path) -> Iterator[Path]:
    sciezka = tmp_path / "config.toml"
    sciezka.write_text(CONFIG, encoding="utf-8")
    yield sciezka


def test_rozne_hasla_przy_zakladaniu_konta_daja_odmowe_bez_konta(
    tmp_path: Path, config: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    odpowiedzi = iter([HASLO, HASLO_INNE])

    kod = polecenia.main(
        ["konto-zaloz", LOGIN, "--config", str(config)],
        czytaj_haslo=lambda _pytanie: next(odpowiedzi),
        zegar=Zegar(staly=T0),
    )

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD: Hasła się różnią." in wyjscie
    assert "Wpisz hasło jeszcze raz. Nic nie zmieniono." in wyjscie
    assert HASLO not in wyjscie
    assert HASLO_INNE not in wyjscie
    conn = konta.otworz(tmp_path / "web.db")
    try:
        assert konta.konto_po_loginie(conn, LOGIN) is None
    finally:
        conn.close()


def test_rozne_hasla_przy_zmianie_hasla_nie_zmieniaja_konta(
    tmp_path: Path, config: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Najpierw konto z jednym hasłem, potem zmiana z różnym powtórzeniem
    assert polecenia.main(
        ["konto-zaloz", LOGIN, "--config", str(config)],
        czytaj_haslo=lambda _pytanie: HASLO,
        zegar=Zegar(staly=T0),
    ) == 0
    conn = konta.otworz(tmp_path / "web.db")
    try:
        przed = konta.konto_po_loginie(conn, LOGIN)
    finally:
        conn.close()
    assert przed is not None
    capsys.readouterr()
    odpowiedzi = iter([HASLO_INNE, HASLO])

    kod = polecenia.main(
        ["konto-zmien-haslo", LOGIN, "--config", str(config)],
        czytaj_haslo=lambda _pytanie: next(odpowiedzi),
        zegar=Zegar(staly=T0),
    )

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD: Hasła się różnią." in wyjscie
    assert HASLO not in wyjscie
    assert HASLO_INNE not in wyjscie
    conn = konta.otworz(tmp_path / "web.db")
    try:
        po = konta.konto_po_loginie(conn, LOGIN)
    finally:
        conn.close()
    assert po is not None
    assert po.haslo_hash == przed.haslo_hash
