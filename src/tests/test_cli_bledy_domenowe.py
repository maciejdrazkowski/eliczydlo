"""Odmowa domenowa z polecenia, które nie łapie swoich odmów, wychodzi jako `BŁĄD:` z kodem 1.

`ksiegi amortyzacja ksieguj` nie ma własnego `try`, więc wyjątek domenowy
dochodził do `main` i kończył się śladem stosu. Test wstrzykuje odmowę w usługę,
którą to polecenie woła, i sprawdza wyjście CLI, a nie logikę usługi. Zwykły
wyjątek programu nie jest odmową i ma dalej wyjść z tracebackiem.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel."""

from __future__ import annotations

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import PodatkiError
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


def test_blad_programu_nie_bedacy_odmowa_zostaje_wyjatkiem(spolka, capsys, monkeypatch):
    def _awaria(*_args, **_kwargs):
        raise RuntimeError("awaria programu w zapisie odpisu")

    monkeypatch.setattr(uslugi_ksiegi, "zaksieguj_odpis_amortyzacyjny", _awaria)
    capsys.readouterr()

    with pytest.raises(RuntimeError, match="awaria programu w zapisie odpisu"):
        main(["--config", str(spolka), *_POLECENIE])
    assert "BŁĄD" not in capsys.readouterr().out


_ZLE_DATY = [
    (["ksef", "pull", "--od-daty", "2026-9-1"], "2026-9-1"),
    (["zdarzenia", "dodaj", "--data", "1.03.2027"], "1.03.2027"),
    (["podatki", "reguly", "--na-dzien", "01.07.2026"], "01.07.2026"),
    (["bank", "rozrachunki", "--dzien", "31.12.2026"], "31.12.2026"),
    (["kontrahenci", "sprawdz", "5260250274", "--data", "15.01.2027"], "15.01.2027"),
]

_ZLE_MIESIACE = [
    (["podatki", "wydruk-skladki", "--miesiac", "2026-13"], "2026-13"),
    (["cit", "zaliczka", "--okres", "2026", "--miesiac", "2026-13"], "2026-13"),
    (["jpk", "v7m", "--okres", "2026-13"], "2026-13"),
    (["jpk", "v7k", "--okres", "2026-13"], "2026-13"),
    (["jpk", "wyslij", "--okres", "2026-13"], "2026-13"),
    (["jpk", "wyslij-v7k", "--okres", "2026-13"], "2026-13"),
]


@pytest.mark.parametrize("argv, wartosc", _ZLE_DATY + _ZLE_MIESIACE)
def test_zla_data_albo_miesiac_w_argumencie_odmawia_komunikatem_i_kodem_1(tmp_path, capsys, argv, wartosc):
    """Zły zapis daty albo miesiąca odmawia zdaniem z wartością, kodem 1 i bez śladu stosu. Odmowa zapada
    przy parsowaniu argumentów, więc config nie jest czytany (podawany jest brakujący plik). Przed poprawką
    daty szły do handlera, który rzucał `ValueError`, a `2026-13` w wydruku składki przechodziło dalej."""
    assert main(["--config", str(tmp_path / "brak.toml"), *argv]) == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert wartosc in wyjscie


def test_okres_z_koncem_przed_poczatkiem_odmawia_bez_sladu_stosu(spolka, capsys):
    """Koniec okresu przed jego początkiem to odmowa z komunikatem i kodem 1, a nie wyjątek z `main()`.
    Przed poprawką `otworz_okres` rzucał gołe `ValueError`, które wychodziło ze śladem stosu."""
    kod = main([
        "--config", str(spolka), "ksiegi", "okres", "otworz",
        "--nazwa", "Test", "--od", "2027-05-01", "--do", "2027-01-01",
    ])
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wyjscie
    assert "kończy się" in wyjscie
