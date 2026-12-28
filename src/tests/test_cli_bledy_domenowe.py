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


_ZLE_WARTOSCI = [
    (["cit", "zle-dlugi", "ujmij", "--rozrachunek", "7", "--na-dzien", "31.03.2027", "--potwierdzam"], "31.03.2027"),
    (["cit", "samochod", "nkup", "--okres", "1", "--data", "31.12.2027", "--rodzaj", "leasing", "--kwota", "30000", "--opis", "rata"], "31.12.2027"),
    (["ksiegi", "podpis", "--okres", "1", "--podpisal", "Jan Testowy", "--dzien", "2027-03-31", "--dzialalnosc-dzien", "31.03.2027"], "31.03.2027"),
    (["bank", "propozycje", "lista", "--okres", "2026-7"], "2026-7"),
    (["bank", "propozycje", "lista", "--okres", "abc"], "abc"),
    (["jpk", "uzgodnij", "--okres", "2026-13"], "2026-13"),
    (["ksef", "pull", "--od-daty", "2026-9-1"], "2026-9-1"),
    (["zdarzenia", "dodaj", "--data", "1.03.2027"], "1.03.2027"),
    (["podatki", "reguly", "--na-dzien", "01.07.2026"], "01.07.2026"),
    (["bank", "rozrachunki", "--dzien", "31.12.2026"], "31.12.2026"),
    (["kontrahenci", "sprawdz", "5260250274", "--data", "15.01.2027"], "15.01.2027"),
    (["ksiegi", "sprawozdanie", "--na-dzien", "2026-13-01"], "2026-13-01"),
    (["sprawy", "lista", "--na-dzien", "2026-13-01"], "2026-13-01"),
    (["rozliczenie", "skrzynka", "--na-dzien", "2026-13-01"], "2026-13-01"),
    (["podatki", "wydruk-skladki", "--miesiac", "2026-13"], "2026-13"),
    (["cit", "zaliczka", "--okres", "2026", "--miesiac", "2026-13"], "2026-13"),
    (["jpk", "v7m", "--okres", "2026-13"], "2026-13"),
    (["jpk", "v7k", "--okres", "2026-13"], "2026-13"),
    (["jpk", "wyslij", "--okres", "2026-13"], "2026-13"),
    (["jpk", "wyslij-v7k", "--okres", "2026-13"], "2026-13"),
    (["bank", "propozycje", "decyzje", "--okres", "2026-13"], "2026-13"),
    (["kpir", "remanent-miesieczny-wycofaj", "--miesiac", "2026-13", "--potwierdzam"], "2026-13"),
    (
        ["ksiegi", "okres", "otworz", "--nazwa", "Test", "--od", "2027-05-01", "--do", "2027-01-01"],
        "kończy się",
    ),
]


@pytest.mark.parametrize("argv, fragment", _ZLE_WARTOSCI)
def test_zla_wartosc_argumentu_konczy_sie_bledem_i_kodem_1(spolka, capsys, argv, fragment):
    """Zła data albo miesiąc w argumencie oraz okres z końcem przed początkiem odmawiają zdaniem `BŁĄD:` z kodem 1.
    Odmowa idzie z `main`, więc jej treść nie ginie w argparse. Przed poprawką argparse kończył się kodem 2
    (wyjątek z typu argumentu), a wartość bez typu szła do handlera, który rzucał `ValueError` ze śladem stosu."""
    assert main(["--config", str(spolka), *argv]) == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert fragment in wyjscie
