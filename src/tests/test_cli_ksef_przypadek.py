"""`ksef przypadek` przez `main(argv)` na prawdziwej bazie spółki: deklaracja awarii i odmowy.

CLI woła `uslugi.ksef.zadeklaruj_przypadek_offline`, tę samą funkcję co okno i strona. Dane jak
w `test_uslugi_ksef_przypadek.py`. „Dziś” zamrożone na 29.08.2026, bo CLI czyta `date.today()`,
a termin dosyłki i odmowa daty z przyszłości zależą od tego dnia."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

import eliczydlo.__main__ as cli_modul
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy


class _DataStala(date):
    @classmethod
    def today(cls) -> "_DataStala":
        return cls(2026, 8, 29)


@pytest.fixture
def dzisiaj(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_modul, "date", _DataStala)


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    return tmp_path / "spolka"


def _uruchom(katalog: Path, *argv: str) -> int:
    return main(["--config", str(katalog / "config.toml"), *argv])


def _faktura(katalog: Path, *, status: str = "offline") -> int:
    """Faktura z tym samym zestawem kolumn co w `test_uslugi_ksef_przypadek.py`."""
    conn = db.polacz(core_config.wczytaj(katalog).sciezka("baza_danych"))
    try:
        kursor = conn.execute(
            "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, "
            "nabywca_nip, nabywca_nazwa, status, tryb_wystawienia, offline_przypadek, "
            "offline_przypadek_zakonczono) VALUES ('FV/2026/1', 2026, 1, '2026-08-24', "
            "'1111111111', 'Gmina Testowa', ?, 'offline', NULL, NULL)",
            (status,),
        )
        conn.commit()
        assert kursor.lastrowid is not None
        return int(kursor.lastrowid)
    finally:
        conn.close()


def _zapytaj(katalog: Path, sql: str, *parametry: object) -> list[tuple]:
    conn = db.polacz(core_config.wczytaj(katalog).sciezka("baza_danych"))
    try:
        return [tuple(w) for w in conn.execute(sql, parametry).fetchall()]
    finally:
        conn.close()


def test_awaria_zapisuje_kolumny_dziennik_i_termin_dosylki(spolka, dzisiaj, capsys):
    faktura = _faktura(spolka)

    kod = _uruchom(
        spolka, "ksef", "przypadek", "--faktura", str(faktura),
        "--awaria", "awaria", "--zakonczono", "2026-08-27",
    )

    wydruk = capsys.readouterr().out
    assert kod == 0
    assert "Faktura FV/2026/1" in wydruk and "przypadek awaria." in wydruk
    assert "zakończenie przyczyny z komunikatu MF: 2026-08-27" in wydruk
    # Termin dosyłki liczony ręcznie: art. 106nf ust. 4 ustawy o VAT, 7 dni roboczych od 27.08.2026 (czwartek).
    # Dni: 28.08 pt (1), 31.08 pn (2), 01.09 wt (3), 02.09 śr (4), 03.09 czw (5), 04.09 pt (6), 07.09 pn (7).
    # Żadnego święta w tym przedziale, więc graniczny dzień to 07.09.2026.
    assert "termin dosyłki: 2026-09-07" in wydruk

    assert _zapytaj(
        spolka, "SELECT offline_przypadek, offline_przypadek_zakonczono FROM faktura_sprzedazy WHERE id = ?", faktura
    ) == [("awaria", "2026-08-27")]
    wpisy = _zapytaj(
        spolka, "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = ?", "faktura_offline_przypadek"
    )
    assert len(wpisy) == 1
    assert json.loads(wpisy[0][0])["offline_przypadek"] is None
    assert json.loads(wpisy[0][1])["offline_przypadek"] == "awaria"


def test_faktura_nie_offline_odmawia_bez_zapisu(spolka, dzisiaj, capsys):
    faktura = _faktura(spolka, status="przyjeta")

    kod = _uruchom(
        spolka, "ksef", "przypadek", "--faktura", str(faktura),
        "--awaria", "awaria", "--zakonczono", "2026-08-27",
    )

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wydruk
    assert "wyłącznie faktur czekających na dosyłkę" in wydruk
    assert "Traceback" not in wydruk
    assert _zapytaj(
        spolka, "SELECT offline_przypadek, offline_przypadek_zakonczono FROM faktura_sprzedazy WHERE id = ?", faktura
    ) == [(None, None)]
    assert _zapytaj(
        spolka, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", "faktura_offline_przypadek"
    ) == [(0,)]


def test_data_z_przyszlosci_odmawia_bez_zapisu(spolka, dzisiaj, capsys):
    # Komunikat MF podaje dzień miniony (art. 106ne ust. 1 i 4), więc 30.08 przy „dziś” 29.08 to literówka.
    faktura = _faktura(spolka)

    kod = _uruchom(
        spolka, "ksef", "przypadek", "--faktura", str(faktura),
        "--awaria", "awaria", "--zakonczono", "2026-08-30",
    )

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wydruk
    assert "przyszłości" in wydruk
    assert _zapytaj(
        spolka, "SELECT offline_przypadek_zakonczono FROM faktura_sprzedazy WHERE id = ?", faktura
    ) == [(None,)]


def test_srodowisko_offline_z_cli_zapisuje_i_poprawia_dopoki_offline(spolka, capsys):
    """`ksef srodowisko-offline` na fakturze bez środowiska (wiersz sprzed migracji 0277) zapisuje je
    i wypisuje potwierdzenie. Drugie wywołanie z innym środowiskiem, dopóki faktura czeka na dosyłkę,
    poprawia zapis (kod 0). Wcześniej odmawiało, więc błędny wpis został na zawsze."""
    faktura = _faktura(spolka)

    kod = _uruchom(spolka, "ksef", "srodowisko-offline", "--faktura-id", str(faktura), "--srodowisko", "prod")
    assert kod == 0
    assert "Zapisano środowisko prod" in capsys.readouterr().out
    assert _zapytaj(
        spolka, "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", faktura
    ) == [("prod",)]

    # Zmiana zapisanego środowiska (prod -> test) bez `--potwierdzam` jest odmową: nic nie zmienia, a komunikat
    # podaje stare i nowe środowisko.
    kod = _uruchom(spolka, "ksef", "srodowisko-offline", "--faktura-id", str(faktura), "--srodowisko", "test")
    assert kod == 1
    odmowa = capsys.readouterr().out
    assert "stare środowisko 'prod' -> nowe 'test'" in odmowa and "--potwierdzam" in odmowa
    assert _zapytaj(
        spolka, "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", faktura
    ) == [("prod",)]

    kod = _uruchom(
        spolka, "ksef", "srodowisko-offline", "--faktura-id", str(faktura), "--srodowisko", "test", "--potwierdzam"
    )
    assert kod == 0
    assert "Zapisano środowisko test" in capsys.readouterr().out
    assert _zapytaj(
        spolka, "SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", faktura
    ) == [("test",)]
