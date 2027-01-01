"""Straty CIT-8 przez `main(argv)` na prawdziwej bazie spółki: wpis, odliczenie i odmowa.

CLI woła te same funkcje co okno i strona (`klienci.polecenia`), więc liczby i odmowy są jak w
`test_uslugi_cit8_straty.py`; tu sprawdzamy kod wyjścia, komunikat i wiersz w bazie."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy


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


def _wiersze(katalog: Path, sql: str) -> list[tuple]:
    conn = db.polacz(core_config.wczytaj(katalog).sciezka("baza_danych"))
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_cli_strata_i_odliczenie_zapisuja_sie_w_bazie(spolka, capsys):
    assert _uruchom(spolka, "cit", "cit8", "strata", "dodaj", "--rok-powstania", "2026", "--kwota", "100000,00") == 0
    assert _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2027", "--kwota", "50000,00"
    ) == 0
    assert _wiersze(spolka, "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty") == [(2027, 5000000, 0)]
    assert "zapisane" in capsys.readouterr().out


def test_cli_odliczenie_ponad_polowe_odmowa_z_kodem_1_bez_zapisu(spolka, capsys):
    _uruchom(spolka, "cit", "cit8", "strata", "dodaj", "--rok-powstania", "2026", "--kwota", "100000,00")
    capsys.readouterr()
    kod = _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2027", "--kwota", "50001,00"
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wyjscie
    assert "50000.00 zł" in wyjscie
    assert _wiersze(spolka, "SELECT COUNT(*) FROM cit_odliczenie_straty") == [(0,)]


def test_cli_jednorazowe_po_rocznym_przechodzi(spolka, capsys):
    # Roczne 1 000 zł za 2027 r. nie wyklucza jednorazowego za 2028 r.
    _uruchom(spolka, "cit", "cit8", "strata", "dodaj", "--rok-powstania", "2026", "--kwota", "12000000,00")
    _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2027", "--kwota", "1000,00"
    )
    capsys.readouterr()
    kod = _uruchom(
        spolka,
        "cit",
        "cit8",
        "strata",
        "odlicz",
        "--rok-powstania",
        "2026",
        "--rok",
        "2028",
        "--kwota",
        "5000000,00",
        "--jednorazowe",
    )
    assert kod == 0
    assert "zapisane (jednorazowe)." in capsys.readouterr().out
    assert _wiersze(spolka, "SELECT rok, jednorazowe FROM cit_odliczenie_straty ORDER BY rok") == [(2027, 0), (2028, 1)]


def test_cli_drugie_jednorazowe_odmowa_z_kodem_1_bez_zapisu(spolka, capsys):
    _uruchom(spolka, "cit", "cit8", "strata", "dodaj", "--rok-powstania", "2026", "--kwota", "12000000,00")
    _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2027", "--kwota", "5000000,00",
        "--jednorazowe",
    )
    capsys.readouterr()
    kod = _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2028", "--kwota", "5000000,00",
        "--jednorazowe",
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "raz dla jednej straty" in wyjscie
    assert _wiersze(spolka, "SELECT COUNT(*) FROM cit_odliczenie_straty") == [(1,)]


def test_cli_strata_bez_podpolecenia_nie_odlicza(spolka):
    # Bez `dodaj` ani `odlicz` polecenie nie może wejść w odliczenie z brakującymi argumentami.
    with pytest.raises(SystemExit, match="brak podpolecenia"):
        _uruchom(spolka, "cit", "cit8", "strata")
    assert _wiersze(spolka, "SELECT COUNT(*) FROM cit_odliczenie_straty") == [(0,)]


def test_cli_odliczenie_w_roku_podaje_udzial_z_rejestru(spolka, capsys, monkeypatch):
    from dataclasses import replace
    from decimal import Decimal

    from eliczydlo.podatki import rejestr_regul

    nowe = tuple(
        replace(r, wartosc=Decimal("0.4")) if r.klucz == rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)
    assert _uruchom(spolka, "cit", "cit8", "strata", "dodaj", "--rok-powstania", "2026", "--kwota", "100000,00") == 0
    capsys.readouterr()

    # Odliczenie w roku zapisane przy udziale 40% z rejestru, a nie przy 50% wpisanych w tekście.
    assert _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2027", "--kwota", "30000,00"
    ) == 0
    assert "zapisane (do 40% straty)." in capsys.readouterr().out


def test_cli_usun_odliczenie_zdejmuje_tylko_wskazany_rok(spolka, capsys):
    # Liczby ręcznie: strata 100 000 zł z 2026 r., odliczenia 50 000 zł za 2027 r. i 20 000 zł za 2028 r.
    # Usunięcie za 2027 r. zostawia stratę 100 000 zł i odliczenie za 2028 r.
    _uruchom(spolka, "cit", "cit8", "strata", "dodaj", "--rok-powstania", "2026", "--kwota", "100000,00")
    _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2027", "--kwota", "50000,00"
    )
    _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2028", "--kwota", "20000,00"
    )
    capsys.readouterr()

    kod = _uruchom(
        spolka, "cit", "cit8", "strata", "usun-odliczenie", "--rok-powstania", "2026", "--rok", "2027"
    )
    assert kod == 0
    assert "Odliczenie straty z 2026 za 2027 usunięte." in capsys.readouterr().out
    assert _wiersze(spolka, "SELECT rok, kwota_grosze FROM cit_odliczenie_straty ORDER BY rok") == [(2028, 2000000)]
    assert _wiersze(spolka, "SELECT rok_powstania, kwota_grosze FROM cit_strata") == [(2026, 10000000)]


def test_cli_usun_odliczenie_bez_takiego_roku_odmowa_z_kodem_1(spolka, capsys):
    # Zamiana `--rok` z `--rok-powstania` szukałaby straty za 2027 r., której nie ma: odmowa, nic nie znika.
    _uruchom(spolka, "cit", "cit8", "strata", "dodaj", "--rok-powstania", "2026", "--kwota", "100000,00")
    _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2027", "--kwota", "50000,00"
    )
    capsys.readouterr()

    kod = _uruchom(
        spolka, "cit", "cit8", "strata", "usun-odliczenie", "--rok-powstania", "2027", "--rok", "2026"
    )
    assert kod == 1
    assert "Brak straty za 2027." in capsys.readouterr().out
    assert _wiersze(spolka, "SELECT rok, kwota_grosze FROM cit_odliczenie_straty") == [(2027, 5000000)]


def test_cli_usun_strate_zdejmuje_wpis_bez_odliczen(spolka, capsys):
    # Strata 100 000 zł z 2026 r. bez odliczeń: `strata usun` zdejmuje wiersz i zostawia zapis w dzienniku.
    _uruchom(spolka, "cit", "cit8", "strata", "dodaj", "--rok-powstania", "2026", "--kwota", "100000,00")
    capsys.readouterr()

    kod = _uruchom(spolka, "cit", "cit8", "strata", "usun", "--rok-powstania", "2026")
    assert kod == 0
    assert "Strata z 2026 usunięta." in capsys.readouterr().out
    assert _wiersze(spolka, "SELECT COUNT(*) FROM cit_strata") == [(0,)]
    assert _wiersze(spolka, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_usunieta'") == [(1,)]


def test_cli_usun_strate_z_odliczeniem_odmowa_z_kodem_1_bez_zmiany(spolka, capsys):
    # Strata 100 000 zł i odliczenie 50 000 zł za 2027 r.: odmowa wskazuje usunięcie odliczenia, nic nie znika.
    _uruchom(spolka, "cit", "cit8", "strata", "dodaj", "--rok-powstania", "2026", "--kwota", "100000,00")
    _uruchom(
        spolka, "cit", "cit8", "strata", "odlicz", "--rok-powstania", "2026", "--rok", "2027", "--kwota", "50000,00"
    )
    capsys.readouterr()

    kod = _uruchom(spolka, "cit", "cit8", "strata", "usun", "--rok-powstania", "2026")
    assert kod == 1
    assert "cit cit8 strata usun-odliczenie --rok-powstania 2026 --rok 2027" in capsys.readouterr().out
    assert _wiersze(spolka, "SELECT rok_powstania, kwota_grosze FROM cit_strata") == [(2026, 10000000)]
    assert _wiersze(spolka, "SELECT rok, kwota_grosze FROM cit_odliczenie_straty") == [(2027, 5000000)]
