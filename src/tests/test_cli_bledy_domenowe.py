"""Odmowa domenowa z polecenia, które nie łapie swoich odmów, wychodzi jako `BŁĄD:` z kodem 1.

`ksiegi amortyzacja ksieguj` nie ma własnego `try`, więc wyjątek domenowy
dochodził do `main` i kończył się śladem stosu. Test wstrzykuje odmowę w usługę,
którą to polecenie woła, i sprawdza wyjście CLI, a nie logikę usługi. Zwykły
wyjątek programu nie jest odmową i ma dalej wyjść z tracebackiem.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.uslugi import backup as uslugi_backup
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.test_cli_ksiegi_amortyzacja import spolka  # noqa: F401  (fixture)

_POLECENIE = ["ksiegi", "amortyzacja", "ksieguj", "--srodek", "1", "--miesiac", "2027-02"]


def test_odmowa_domenowa_bez_try_wychodzi_komunikatem_i_kodem_1(spolka, capsys, monkeypatch):
    def _odmowa(*_args, **_kwargs):
        raise PodatkiError("brak stawki bilansowej na 2027-02")

    monkeypatch.setattr(uslugi_ksiegi, "zaksieguj_odpis_amortyzacyjny", _odmowa)
    capsys.readouterr()

    assert main(["--config", str(spolka), *_POLECENIE]) == 1
    captured = capsys.readouterr()
    assert captured.out == "BŁĄD: brak stawki bilansowej na 2027-02\n"
    assert captured.err == ""


def test_blad_migracji_w_sqlite_podaje_zrzut_sprzed_migracji(spolka, capsys, monkeypatch):
    """Migracja, która pada w sqlite, wychodzi jako `BŁĄD:` z kodem 1 i ścieżką zrzutu sprzed migracji, żeby
    właściciel wiedział, co przywrócić. Dziś `sqlite3.OperationalError` idzie surowo, a ścieżki zrzutu nie ma.
    Bazę cofamy o ostatnią migrację, żeby było co migrować; zrzut powstaje przed próbą, więc jego ścieżka jest znana."""
    cfg = core_config.wczytaj(sciezka_config=spolka)
    ostatnia = db.dostepne_migracje()[-1].stem
    polaczenie = sqlite3.connect(cfg.sciezka("baza_danych"))
    try:
        polaczenie.execute("DELETE FROM schema_migrations WHERE wersja = ?", (ostatnia,))
        polaczenie.commit()
    finally:
        polaczenie.close()
    zrzuty: list[Path] = []
    oryginalny_zrzut = uslugi_backup.zrzut_przed_migracja

    def zapamietaj_zrzut(cfg_):
        zrzut = oryginalny_zrzut(cfg_)
        zrzuty.append(zrzut)
        return zrzut

    def _pada(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(uslugi_backup, "zrzut_przed_migracja", zapamietaj_zrzut)
    monkeypatch.setattr(db, "migruj", _pada)
    capsys.readouterr()

    assert main(["--config", str(spolka), "serwis", "migruj"]) == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "database is locked" in wyjscie
    assert str(zrzuty[0]) in wyjscie


def test_blad_programu_nie_bedacy_odmowa_zostaje_wyjatkiem(spolka, capsys, monkeypatch):
    def _awaria(*_args, **_kwargs):
        raise RuntimeError("awaria programu w zapisie odpisu")

    monkeypatch.setattr(uslugi_ksiegi, "zaksieguj_odpis_amortyzacyjny", _awaria)
    capsys.readouterr()

    with pytest.raises(RuntimeError, match="awaria programu w zapisie odpisu"):
        main(["--config", str(spolka), *_POLECENIE])
    assert "BŁĄD" not in capsys.readouterr().out
