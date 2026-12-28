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


_ZMIANY = [
    (['kpir', 'remanent-miesieczny-wycofaj'], '--miesiac', '2026-13'),
    (['kpir', 'remanent'], '--data', '2026-9-1'),
    (['kpir', 'remanent-koncowy'], '--data', '2026-9-1'),
    (['ksiegi', 'konto', 'zasiej'], '--od', '2026-9-1'),
    (['ksiegi', 'konto', 'lista'], '--na-dzien', '2026-9-1'),
    (['ksiegi', 'konto', 'dodaj'], '--od', '2026-9-1'),
    (['ksiegi', 'konto', 'zamknij'], '--do', '2026-9-1'),
    (['ksiegi', 'dekret', 'ksieguj'], '--data-operacji', '2026-9-1'),
    (['ksiegi', 'dekret', 'ksieguj'], '--data-ksiegowania', '2026-9-1'),
    (['ksiegi', 'dekret', 'sprzedaz'], '--termin', '2026-9-1'),
    (['ksiegi', 'dekret', 'zakup'], '--termin', '2026-9-1'),
    (['ksiegi', 'dekret', 'storno'], '--data-ksiegowania', '2026-9-1'),
    (['ksiegi', 'rozrachunki', 'domknij'], '--od', '2026-9-1'),
    (['ksiegi', 'rozrachunki', 'domknij'], '--do', '2026-9-1'),
    (['ksiegi', 'rozrachunki', 'lista'], '--na-dzien', '2026-9-1'),
    (['ksiegi', 'rozrachunki', 'wiekowanie'], '--na-dzien', '2026-9-1'),
    (['ksiegi', 'polityka', 'ustal'], '--od', '2026-9-1'),
    (['ksiegi', 'polityka', 'ustal'], '--uchwala-data', '2026-9-1'),
    (['ksiegi', 'polityka', 'dokumentacja'], '--na-dzien', '2026-9-1'),
    (['ksiegi', 'polityka', 'pokaz'], '--na-dzien', '2026-9-1'),
    (['ksiegi', 'wynik-rozlicz'], '--data', '2026-9-1'),
    (['ksiegi', 'zatrudnienie'], '--dzien', '2026-9-1'),
    (['ksiegi', 'status-roku'], '--dzien', '2026-9-1'),
    (['ksiegi', 'podpis'], '--dzien', '2026-9-1'),
    (['ksiegi', 'obroty'], '--na-dzien', '2026-9-1'),
    (['ksiegi', 'ksiega'], '--na-dzien', '2026-9-1'),
    (['ksiegi', 'osoba', 'ustal'], '--od', '2026-9-1'),
    (['ksiegi', 'wydruk-dziennika'], '--data-sporzadzenia', '2026-9-1'),
    (['cit', 'profil', 'pokaz'], '--na-dzien', '2026-9-1'),
    (['cit', 'zle-dlugi', 'kandydaci'], '--na-dzien', '2026-9-1'),
    (['cit', 'zle-dlugi', 'ujmij'], '--na-dzien', '2026-9-1'),
    (['monitoring', 'stan'], '--na-dzien', '2026-9-1'),
    (['podatki', 'skladka-roczna'], '--na-dzien', '2026-9-1'),
    (['dokumenty', 'ustaw-date'], '--data', '2026-9-1'),
    (['kontrahenci', 'zaw-nr'], '--data', '2026-9-1'),
    (['kontrahenci', 'zaplata-bez-rachunku'], '--data', '2026-9-1'),
    (['bank', 'propozycje', 'decyzje'], '--okres', '2026-13'),
]


@pytest.mark.parametrize("polecenie, opcja, zla", _ZMIANY)
def test_zla_wartosc_argumentu_daje_kod_2_z_nazwa_argumentu(capsys, polecenie, opcja, zla):
    """Zły zapis daty albo miesiąca w argumencie kończy się kodem 2 i zdaniem z nazwą argumentu, bez śladu wyjątku.
    Odmowę wydaje argparse przy składni, zanim polecenie dotknie bazy. Przed zmianą argument nie miał typu:
    data szła do handlera, który rzucał `ValueError` (ślad stosu), a `2026-13` w miesiącu przechodziło dalej."""
    with pytest.raises(SystemExit) as koniec:
        main([*polecenie, opcja, zla])
    assert koniec.value.code == 2
    blad = capsys.readouterr().err
    assert opcja in blad
    assert zla in blad
    assert "Traceback" not in blad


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
