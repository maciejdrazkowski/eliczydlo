"""`ksiegi likwidacja otworz` w wierszu poleceń: ta sama usługa co okno i strona.

Testy jadą przez `main(argv)`, czyli drogą, którą uruchamia właściciel. Sprawdzają
skutek w bazie (granice okresów, wiersz likwidacji), a nie tylko kod wyjścia.
CLI nie przyjmuje dnia dzisiejszego, więc daty testów leżą w przeszłości (rok 2026),
a datę z przyszłości sprawdza osobny test.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)


@pytest.fixture
def spolka(tmp_path: Path) -> inicjacja.WynikZalozenia:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa spółka CLI",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn: sqlite3.Connection = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY)
    uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    # Zamknięcie okresu wymaga polityki rachunkowości, bez niej odmowa `ksiegi.polityka_nieustalona`.
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    conn.close()
    return wynik


def _zapytaj(sciezka_bazy: Path, zapytanie: str) -> list[tuple[object, ...]]:
    conn: sqlite3.Connection = db.polacz(sciezka_bazy)
    try:
        return [tuple(w) for w in conn.execute(zapytanie).fetchall()]
    finally:
        conn.close()


def test_cli_otwiera_likwidacje_i_skraca_okres_dniem_przed(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    """Otwarcie 30.09.2026: okres 2026 kończy się 29.09.2026 i zostaje skrócony, ale nadal otwarty;
    wiersz likwidacji niesie podstawę. Wydruk nazywa oba okresy i wskazuje polecenie zamknięcia."""
    kod = main([
        "--config", str(spolka.plik_config),
        "ksiegi", "likwidacja", "otworz",
        "--data", "2026-09-30", "--podstawa", "uchwała 1/2026",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 0
    assert "Likwidacja otwarta 2026-09-30" in wydruk
    assert "Okres „2026” kończy się 2026-09-29 i jest nadal otwarty: zamknij go poleceniem `ksiegi zamknij --okres " in wydruk
    assert "--zatwierdzono <data zatwierdzenia>` albo, bez daty, `--bez-zatwierdzenia`" in wydruk
    assert _zapytaj(spolka.sciezka_bazy, "SELECT data_do, status FROM okres_obrotowy WHERE nazwa = '2026'") == [
        ("2026-09-29", "otwarty")
    ]
    assert _zapytaj(spolka.sciezka_bazy, "SELECT data_otwarcia, podstawa FROM likwidacja") == [
        ("2026-09-30", "uchwała 1/2026")
    ]


def test_cli_druga_likwidacja_odmawia_bez_zapisu(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    """Drugie otwarcie kończy się kodem 1 z komunikatem BŁĄD, bez drugiego wiersza i bez śladu stosu."""
    main([
        "--config", str(spolka.plik_config),
        "ksiegi", "likwidacja", "otworz", "--data", "2026-09-30", "--podstawa", "uchwała 1/2026",
    ])
    capsys.readouterr()

    kod = main([
        "--config", str(spolka.plik_config),
        "ksiegi", "likwidacja", "otworz", "--data", "2026-10-15", "--podstawa", "uchwała 2/2026",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wydruk
    assert "Traceback" not in wydruk
    assert _zapytaj(spolka.sciezka_bazy, "SELECT COUNT(*) FROM likwidacja") == [(1,)]


def test_cli_otwarcie_z_przyszlosci_odmawia_bez_zapisu(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    """Data 2099-01-01 jest po dzisiejszym dniu: BŁĄD z prośbą o wpis w dniu uchwały albo później,
    okres 2026 zostaje otwarty, a wiersz likwidacji nie powstaje."""
    kod = main([
        "--config", str(spolka.plik_config),
        "ksiegi", "likwidacja", "otworz",
        "--data", "2099-01-01", "--podstawa", "uchwała 1/2099",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wydruk
    assert "wpisz otwarcie w dniu uchwały albo później" in wydruk
    assert _zapytaj(spolka.sciezka_bazy, "SELECT data_do, status FROM okres_obrotowy WHERE nazwa = '2026'") == [
        ("2026-12-31", "otwarty")
    ]
    assert _zapytaj(spolka.sciezka_bazy, "SELECT COUNT(*) FROM likwidacja") == [(0,)]


def test_cli_ogloszenie_wpisuje_date_i_podzial(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    """Ogłoszenie 15.10.2026 po otwarciu 30.09.2026: termin sześciu miesięcy kończy się 15.04.2027
    (art. 112 KC), więc podział wolno od 16.04.2027 (KSH art. 286 § 1). Data idzie do wiersza likwidacji."""
    main([
        "--config", str(spolka.plik_config),
        "ksiegi", "likwidacja", "otworz", "--data", "2026-09-30", "--podstawa", "uchwała 1/2026",
    ])
    capsys.readouterr()

    kod = main([
        "--config", str(spolka.plik_config),
        "ksiegi", "likwidacja", "ogloszenie", "--data", "2026-10-15",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 0
    assert "Najwcześniejszy podział majątku: 2027-04-16" in wydruk
    assert _zapytaj(spolka.sciezka_bazy, "SELECT data_ogloszenia FROM likwidacja") == [("2026-10-15",)]


def test_cli_ogloszenie_bez_otwarcia_odmawia_bez_zapisu(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    kod = main([
        "--config", str(spolka.plik_config),
        "ksiegi", "likwidacja", "ogloszenie", "--data", "2026-10-15",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk
    assert "Traceback" not in wydruk
    assert _zapytaj(spolka.sciezka_bazy, "SELECT COUNT(*) FROM likwidacja") == [(0,)]


def test_cli_skrzynka_po_otwarciu_pokazuje_obowiazki_bez_terminu(
    spolka, capsys: pytest.CaptureFixture[str]
) -> None:
    """Po otwarciu 30.09.2026 `rozliczenie skrzynka` pokazuje bilans otwarcia bez terminu (KSH art. 281 § 1),
    ten sam wiersz co na stronie i w oknie, bo wszystkie klienty wołają jedną funkcję `uslugi`."""
    kod = main([
        "--config", str(spolka.plik_config),
        "ksiegi", "likwidacja", "otworz", "--data", "2026-09-30", "--podstawa", "uchwała 1/2026",
    ])
    assert kod == 0
    capsys.readouterr()

    kod = main(["--config", str(spolka.plik_config), "rozliczenie", "skrzynka"])
    wydruk = capsys.readouterr().out
    assert kod == 0
    assert "Bilans otwarcia likwidacji do zatwierdzenia (art. 281 § 1 KSH)" in wydruk
    assert "Traceback" not in wydruk


def test_cli_dywidenda_w_likwidacji_odmawia_bez_wiersza(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    """Likwidacja otwarta 30.09.2026, dywidenda z wypłatą 1.12.2026: odmowa z cytatem KSH art. 275 § 2."""
    main([
        "--config", str(spolka.plik_config),
        "ksiegi", "likwidacja", "otworz", "--data", "2026-09-30", "--podstawa", "uchwała 1/2026",
    ])
    capsys.readouterr()

    kod = main([
        "--config", str(spolka.plik_config),
        "place", "dywidenda",
        "--rodzaj", "dywidenda", "--wspolnik", "Wspólnik Pierwszy", "--rok-obrotowy", "2025",
        "--uchwala", "2026-09-01", "--dzien-dywidendy", "2026-09-10",
        "--kwota", "10000", "--wyplata", "2026-12-01",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "art. 275 § 2" in wydruk
    assert "Traceback" not in wydruk
    assert _zapytaj(spolka.sciezka_bazy, "SELECT COUNT(*) FROM dywidenda") == [(0,)]
