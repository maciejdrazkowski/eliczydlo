"""Daty zdarzeń podmiotu i potwierdzenie kodu PKD z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia właściciel.
Skutkiem jest wpis w dzienniku zdarzeń albo pozycja skrzynki, a nie tekst
wyjścia. Wartości oczekiwane liczone ręcznie z przepisu, w komentarzach przy
testach. Spółka syntetyczna, z numerem testowym.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY_SPOLKA, kontekst_testowy

_START = date(2027, 1, 1)


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka z o.o. świeżo założona, bez kodu PKD w `[firma]`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka zdarzeń",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    return wynik.plik_config


def _ustaw_pkd(plik: Path, kod: str) -> None:
    """Dopisuje `pkd` do sekcji `[firma]` configu, jak zrobiłby to właściciel."""
    tekst = plik.read_text(encoding="utf-8")
    nowy, liczba = re.subn(
        r"^\[firma\][ \t]*\r?$", f'[firma]\npkd = "{kod}"', tekst, count=1, flags=re.MULTILINE
    )
    assert liczba == 1, "w configu nie ma sekcji [firma]"
    plik.write_text(nowy, encoding="utf-8")


def _wpisy(plik: Path, operacja: str) -> list[dict]:
    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        wiersze = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id", (operacja,)
        ).fetchall()
    finally:
        conn.close()
    return [json.loads(str(dane)) for (dane,) in wiersze]


def test_wpis_krs_daje_termin_crbr_w_skrzynce(spolka: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Wpis do KRS 1.03.2027 (poniedziałek): CRBR 14 dni roboczych od dnia wpisu
    to 19.03.2027 (dni robocze: 2-5, 8-12 i 15-19 marca, bez dni wolnych). Termin ma być w skrzynce."""
    assert main(["--config", str(spolka), "zdarzenia", "dodaj",
                 "--rodzaj", "wpis_krs", "--data", "2027-03-01"]) == 0
    assert len(_wpisy(spolka, "podmiot.zdarzenie.wpis_krs")) == 1
    capsys.readouterr()

    assert main(["--config", str(spolka), "rozliczenie", "skrzynka", "--na-dzien", "2027-02-26"]) == 0
    wyjscie = capsys.readouterr().out
    assert "Zgłoszenie do CRBR" in wyjscie
    assert "19.03.2027" in wyjscie


def test_kapital_ponizej_5000_zl_odmawia_kodem_1(spolka: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Kapitał 4 000 zł to mniej niż 500 000 groszy minimum: kod wyjścia 1, bez wpisu."""
    kod = main(["--config", str(spolka), "zdarzenia", "dodaj", "--rodzaj", "umowa_spolki",
                "--data", "2027-02-20", "--forma", "notarialna", "--kapital", "4000", "--udzial", "100"])

    assert kod == 1
    assert "Kapitał zakładowy poniżej 5 000 zł" in capsys.readouterr().out
    assert _wpisy(spolka, "podmiot.zdarzenie.umowa_spolki") == []


def test_kapital_rowny_5000_zl_przechodzi(spolka: Path) -> None:
    """Granica: kapitał 5 000 zł (500 000 groszy) i udział 50 zł (5 000 groszy) mieszczą się
    w minimum z ustawy o spółkach handlowych, więc wpis zostaje."""
    assert main(["--config", str(spolka), "zdarzenia", "dodaj", "--rodzaj", "umowa_spolki",
                 "--data", "2027-02-20", "--forma", "notarialna", "--kapital", "5000", "--udzial", "50"]) == 0

    wpis = _wpisy(spolka, "podmiot.zdarzenie.umowa_spolki")[0]
    assert wpis["kapital_grosze"] == 500_000
    assert wpis["udzial_grosze"] == 5_000


def test_uchwala_bez_bilansu_odmawia_kodem_1(spolka: Path) -> None:
    kod = main(["--config", str(spolka), "zdarzenia", "dodaj",
                "--rodzaj", "uchwala_zatwierdzenia", "--data", "2027-06-30"])

    assert kod == 1
    assert _wpisy(spolka, "podmiot.zdarzenie.uchwala_zatwierdzenia") == []


def test_uchwala_z_bilansem_zapisuje_date_bilansu(spolka: Path) -> None:
    """`--bilans` to tekst RRRR-MM-DD, który usługa zamienia na datę: w dzienniku data, nie napis."""
    assert main(["--config", str(spolka), "zdarzenia", "dodaj",
                 "--rodzaj", "uchwala_zatwierdzenia", "--data", "2027-06-30", "--bilans", "2026-12-31"]) == 0

    assert _wpisy(spolka, "podmiot.zdarzenie.uchwala_zatwierdzenia")[0]["bilans"] == "2026-12-31"


def test_pkd_bez_kodu_w_konfiguracji_odmawia_kodem_1(spolka: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Config bez `[firma] pkd` nie ma czego potwierdzać: kod 1 i zero wpisów."""
    kod = main(["--config", str(spolka), "zdarzenia", "pkd-potwierdz"])

    assert kod == 1
    assert "pkd" in capsys.readouterr().out
    assert _wpisy(spolka, "podmiot.pkd.potwierdz") == []


def test_pkd_z_kodem_w_konfiguracji_zostawia_wpis(spolka: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _ustaw_pkd(spolka, "62.01.Z")

    assert main(["--config", str(spolka), "zdarzenia", "pkd-potwierdz"]) == 0

    assert "Kod PKD 62.01.Z potwierdzony" in capsys.readouterr().out
    assert _wpisy(spolka, "podmiot.pkd.potwierdz") == [{"pkd": "62.01.Z"}]


def test_cli_lista_i_wycofanie_zdarzenia(spolka, capsys):
    """`zdarzenia lista` podaje numer wpisu, `zdarzenia wycofaj --wpis` go wycofuje: w dzienniku zostaje
    wycofanie, a lista go już nie pokazuje. Drugie wycofanie to kod 1 i nowy wpis nie powstaje."""
    assert main(["--config", str(spolka), "zdarzenia", "dodaj", "--rodzaj", "wpis_krs", "--data", "2028-03-01"]) == 0
    capsys.readouterr()
    assert main(["--config", str(spolka), "zdarzenia", "lista"]) == 0
    numer = capsys.readouterr().out.split("\t")[0]
    assert main(["--config", str(spolka), "zdarzenia", "wycofaj", "--wpis", numer]) == 0
    assert main(["--config", str(spolka), "zdarzenia", "lista"]) == 0
    assert "wpis_krs" not in capsys.readouterr().out
    assert main(["--config", str(spolka), "zdarzenia", "wycofaj", "--wpis", numer]) == 1
    assert _wpisy(spolka, "podmiot.zdarzenie.wycofanie") == [{"wycofuje": int(numer)}]
