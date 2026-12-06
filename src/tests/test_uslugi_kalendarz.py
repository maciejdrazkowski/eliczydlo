"""Testy `uslugi.kalendarz`: eksport terminów podmiotu do .ics.

Sześć rzeczy:

1. **Zakres i kompletność** (`terminy_w_okresie`): dla JDG bez profilu
   podatkowego okres 2026-09-01 do 2026-12-31 daje DOKŁADNIE 14
   terminów policzonych ręcznie (poniżej), bez powtórek i bez terminu
   spoza okresu; baza nie jest mutowana.
2. **Pętla kończy pracę**: próbkowanie z `+ 1 dzień` za najbliższą
   datą jest jedyną rzeczą, która nie pozwala pętli stanąć na terminie,
   który w dniu swojej daty nadal jest „nieminiony”. Test biegnie w
   osobnym procesie z limitem czasu, bo pętla bez skoku nigdy nie
   wraca.
3. **Zgodność ze Skrzynką**: każdy termin `terminy_podmiotu` z datą w
   okresie jest w wyniku, dla trzech dni pomiaru.
4. **Zapis**: plik pod `sciezka_pliku`, `sha256` policzone z bajtów na
   dysku, liczba wydarzeń równa liczbie `VEVENT`.
5. **Odmowy** (`od` po `do`, zły napis daty) bez pliku.
6. **Spółka** nie dostaje DRA ani PIT-36L, dostaje JPK z zastrzeżeniem,
   bo profilu VAT nie ma; `opis_wyniku` ma okres, liczbę, ścieżkę
   i skrót.

Liczby w teście 1 są policzone RĘCZNIE i sprawdzane względem
`przesun_na_dzien_roboczy` i świąt z `terminarz.swieta` (Boże
Narodzenie 25.12.2026 to piątek), nie odgadnięte z wyniku.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
import textwrap
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import kalendarz as uslugi_kalendarz
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy, oznacz_podmiot

SRC = Path(__file__).resolve().parents[1]

_OD = date(2026, 9, 1)
_DO = date(2026, 12, 31)

_WYTWORZONE = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)

#: Trzynaście terminów okresu, po dacie EFEKTYWNEJ i USTAWOWEJ. Dni
#: 20. i 25. w 2026 r. oraz ich przesunięcia (weekend, Boże Narodzenie):
#:
#: - 20.09 niedziela -> 21.09 poniedziałek (DRA i zaliczka PIT-36L),
#: - 25.09 piątek (JPK_V7),
#: - 20.10 wtorek, 25.10 niedziela -> 26.10 poniedziałek,
#: - 20.11 piątek, 25.11 środa,
#: - 20.12 niedziela -> 21.12 poniedziałek, 25.12 piątek (pierwszy dzień
#:   Świąt) -> 28.12 poniedziałek (26.12 sobota, 27.12 niedziela),
#: - 31.12 czwartek: spis z natury, NIEPRZESUWANY (stan na dzień, nie
#:   termin podatkowy), oraz koniec wyjątku faktur poza KSeF (art. 145m
#:   ustawy o VAT, grudzień 2026, również nieprzesuwany). Pozostałe
#:   roczne terminy (PIT-36L 30.04.2027, DRA 20.05.2027, wycena
#:   14.01.2027, JPK_PKPiR 30.04.2027) leżą poza okresem. TPR: brak
#:   wiersza ze znacznikiem TP, więc go nie ma.
#:
#: Razem: 4 DRA + 4 zaliczki + 4 JPK + 1 spis + 1 koniec wyjątku KSeF
#: (wejście kar 1.01.2027 jest POZA okresem) = 14; osiem pozycji ma
#: datę ustawową 20., cztery 25., dwie 31.
_OCZEKIWANE_DATY: list[tuple[date, date]] = [
    (date(2026, 9, 21), date(2026, 9, 20)),
    (date(2026, 9, 21), date(2026, 9, 20)),
    (date(2026, 9, 25), date(2026, 9, 25)),
    (date(2026, 10, 20), date(2026, 10, 20)),
    (date(2026, 10, 20), date(2026, 10, 20)),
    (date(2026, 10, 26), date(2026, 10, 25)),
    (date(2026, 11, 20), date(2026, 11, 20)),
    (date(2026, 11, 20), date(2026, 11, 20)),
    (date(2026, 11, 25), date(2026, 11, 25)),
    (date(2026, 12, 21), date(2026, 12, 20)),
    (date(2026, 12, 21), date(2026, 12, 20)),
    (date(2026, 12, 28), date(2026, 12, 25)),
    (date(2026, 12, 31), date(2026, 12, 31)),
    (date(2026, 12, 31), date(2026, 12, 31)),
]


def _przygotuj(katalog: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Świeżo zmigrowana baza JDG i KOMPLETNA konfiguracja (jak w
    `test_uslugi_skrzynka.py`, z `sciezki.biezace`, bo eksport zapisuje
    plik). Używana przez fixture'y i przez proces z limitem czasu."""
    polaczenie = db.polacz(katalog / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    cfg = Konfiguracja(
        katalog_glowny=katalog,
        dane_surowe={
            "sciezki": {"biezace": "20_BIEZACE"},
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {
                "kod_urzedu_skarbowego": "2213",
                "nip_pracodawcow": ["9999999999"],
            },
            "jpk": {"kwota_przychodu_2024": "1000"},
        },
    )
    return cfg, polaczenie


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return _przygotuj(tmp_path)[0]


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = _przygotuj(tmp_path)[1]
    yield polaczenie
    polaczenie.close()


def test_jdg_cztery_miesiace_terminow_dokladnie_bez_powtorek(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> None:
    """Liczby z komentarza przy `_OCZEKIWANE_DATY`: 14 terminów, 8 z
    datą ustawową 20., 4 z 25., 1 spis, 1 koniec wyjątku offline24
    (KSeF); nic poza okresem, bez powtórek `(data_ustawowa, opis)`,
    baza nietykalna."""
    przed = conn.total_changes
    terminy = uslugi_kalendarz.terminy_w_okresie(cfg, conn, _OD, _DO)
    assert conn.total_changes == przed

    assert [(t.data, t.data_ustawowa) for t in terminy] == _OCZEKIWANE_DATY
    opisy = [t.opis for t in terminy]
    # Każdy miesiąc: DRA, zaliczka (ta sama data, porządek alfabetyczny
    # opisu), JPK; na końcu (po dacie i opisie) koniec wyjątku KSeF
    # i spis z natury.
    assert opisy[:3] == [
        terminarz_model.REGULA_DRA[1],
        terminarz_model.REGULA_ZALICZKA_PIT[1],
        terminarz_model.REGULA_JPK_VAT[1],
    ]
    assert opisy[3:12] == opisy[:3] * 3
    assert opisy[12].startswith("Koniec wyjątku faktur poza KSeF")
    assert opisy[13].startswith("Spis z natury")
    assert sum(1 for t in terminy if t.data_ustawowa.day == 20) == 8
    assert sum(1 for t in terminy if t.opis == terminarz_model.REGULA_JPK_VAT[1]) == 4
    assert all(_OD <= t.data <= _DO for t in terminy)
    assert len({(t.data_ustawowa, t.opis) for t in terminy}) == len(terminy) == 14
    assert [t.data for t in terminy] == sorted(t.data for t in terminy)


def test_petla_konczy_prace_gdy_termin_jest_najblizszy_w_dniu_swojej_daty(
    tmp_path: Path,
) -> None:
    """Bez `+ 1 dzień` pętla staje w miejscu na 21.09: DRA i zaliczka
    mają datę równą dniowi próbkowania i w tym dniu nadal są
    „nieminione”, więc ten sam terminarz wraca w nieskończoność. Proces
    z limitem czasu jest jedynym dowodem, że funkcja wraca."""
    kod = textwrap.dedent(
        """
        import sys
        from datetime import date
        from pathlib import Path
        from eliczydlo.uslugi import kalendarz
        from tests.test_uslugi_kalendarz import _przygotuj
        cfg, conn = _przygotuj(Path(sys.argv[1]))
        terminy = kalendarz.terminy_w_okresie(cfg, conn, date(2026, 9, 21), date(2026, 12, 31))
        print(len(terminy))
        """
    )
    wynik = subprocess.run(
        [sys.executable, "-c", kod, str(tmp_path)],
        env={**os.environ, "PYTHONPATH": str(SRC)},
        check=False,
        timeout=120,
        capture_output=True,
        text=True,
    )
    assert wynik.returncode == 0, wynik.stderr
    assert wynik.stdout.strip() == "14"


@pytest.mark.parametrize(
    "dzien_pomiaru",
    [date(2026, 9, 1), date(2026, 10, 21), date(2026, 12, 15)],
    ids=["pierwszy-dzien-miesiaca", "dzien-21", "srodek-miesiaca"],
)
def test_kazdy_termin_skrzynki_z_okresu_jest_w_wyniku(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzien_pomiaru: date
) -> None:
    """Ten sam wynik co Skrzynka: dla dnia X każdy termin z
    `terminy_podmiotu(cfg, conn, X)` o `data <= do` jest w
    `terminy_w_okresie(X, do)`, także ten, który wypada dokładnie w X
    albo na ostatni dzień okresu."""
    oczekiwane = [
        t
        for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzien_pomiaru)
        if t.data <= _DO
    ]
    assert oczekiwane
    wynik = uslugi_kalendarz.terminy_w_okresie(cfg, conn, dzien_pomiaru, _DO)
    assert all(t in wynik for t in oczekiwane), [t for t in oczekiwane if t not in wynik]
    assert all(dzien_pomiaru <= t.data <= _DO for t in wynik)


def test_zapisz_kalendarz_zapisuje_plik_i_liczy_skrot_z_jego_bajtow(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> None:
    wynik = uslugi_kalendarz.zapisz_kalendarz(
        cfg,
        conn,
        "2026-09-01",
        "2026-12-31",
        kontekst=kontekst_testowy(),
        wytworzone=_WYTWORZONE,
    )
    assert wynik.od == _OD and wynik.do == _DO
    assert wynik.sciezka == uslugi_kalendarz.sciezka_pliku(cfg, _OD, _DO)
    assert wynik.sciezka == (
        cfg.sciezka("biezace") / "2026" / "kalendarz" / "terminy-2026-09-01_2026-12-31.ics"
    )
    bajty = wynik.sciezka.read_bytes()
    assert bajty.startswith(b"BEGIN:VCALENDAR\r\n")
    assert hashlib.sha256(bajty).hexdigest() == wynik.sha256
    assert bajty.count(b"BEGIN:VEVENT\r\n") == wynik.liczba_wydarzen == 14
    assert len(wynik.uids) == len(set(wynik.uids)) == 14
    assert all(uid.endswith("@eliczydlo.pl") for uid in wynik.uids)
    # Jawny moment wytworzenia trafia do DTSTAMP, nie zegar z wnętrza.
    assert b"DTSTAMP:20261206T080000Z" in bajty
    assert not wynik.sciezka.with_name(wynik.sciezka.name + ".tmp").exists()


def test_zapisz_kalendarz_odmawia_bez_pliku(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> None:
    katalog_eksportu = cfg.sciezka("biezace")
    with pytest.raises(ValueError, match="późniejszy") as blad:
        uslugi_kalendarz.zapisz_kalendarz(
            cfg, conn, "2026-12-31", "2026-09-01", kontekst=kontekst_testowy()
        )
    assert "2026-12-31" in str(blad.value) and "2026-09-01" in str(blad.value)
    assert not katalog_eksportu.exists()

    with pytest.raises(ValueError, match="RRRR-MM-DD") as zly:
        uslugi_kalendarz.zapisz_kalendarz(
            cfg, conn, "2026-13-01", "2026-12-31", kontekst=kontekst_testowy()
        )
    assert "'2026-13-01'" in str(zly.value)
    assert not katalog_eksportu.exists()


def test_spolka_dostaje_jpk_bez_dra_ani_pit36l(tmp_path: Path) -> None:
    """Spółka założona procedurą startu (jak w
    `test_uslugi_skrzynka_spolka.py`): bez okresu obrotowego i bez
    kartoteki CIT, z JPK w zastrzeżeniem, bo profilu VAT nie ma."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    assert cfg.rodzaj_ksiegi == "ksiegi_handlowe"
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        terminy = uslugi_kalendarz.terminy_w_okresie(cfg, conn, _OD, _DO)
    finally:
        conn.close()
    assert [t.opis for t in terminy] == [
        terminarz_model.REGULA_JPK_VAT[1],
        terminarz_model.REGULA_JPK_VAT[1],
        terminarz_model.REGULA_JPK_VAT[1],
        terminarz_model.REGULA_JPK_VAT[1],
        "Koniec wyjątku faktur poza KSeF (art. 145m ustawy o VAT)",
    ]
    assert "czynnym podatnikiem VAT" in terminy[0].opis
    assert [t.data for t in terminy] == [
        date(2026, 9, 25),
        date(2026, 10, 26),
        date(2026, 11, 25),
        date(2026, 12, 28),
        date(2026, 12, 31),
    ]


def test_opis_wyniku_ma_okres_liczbe_sciezke_i_skrot() -> None:
    wynik = uslugi_kalendarz.KalendarzIcs(
        od=_OD,
        do=_DO,
        sciezka=Path("20_BIEZACE") / "2026" / "kalendarz" / "terminy-2026-09-01_2026-12-31.ics",
        sha256="abc123",
        liczba_wydarzen=13,
        uids=("termin-2026-09-20-9f8e7d6c5b4a3921@eliczydlo.pl",),
    )
    opis = uslugi_kalendarz.opis_wyniku(wynik)
    assert "2026-09-01 do 2026-12-31" in opis
    assert "13 wydarzeń" in opis
    assert str(wynik.sciezka) in opis
    assert "SHA-256: abc123" in opis
    assert "niczego nie wysyła" in opis
    assert not opis.endswith("\n")
    assert not opis.endswith("\n")