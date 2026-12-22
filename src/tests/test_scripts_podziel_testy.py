"""Testy podziału testów na części (`scripts/podziel_testy.py`).

Job `testy` w `tests.yml` biegnie w kilku równoległych częściach liczonych
z pełnego zbioru zebranych testów, więc błąd w podziale daje części nachodzące
na siebie (test biegnie dwa razy) albo wypadający (test nigdy nie biegnie).
Tę logikę sprawdzają testy poniżej na danych fikcyjnych; zupełność na prawdziwym
zbiorze pilnuje osobno job `testy-podsumowanie` w CI (`--sprawdz`).

Liczby w asercjach policzone ręcznie według przepisu podziału z `podziel()`:
pliki od największego (liczba testów malejąco, potem ścieżka), każdy do części
o najmniejszym dotychczasowym obciążeniu, przy remisie do części o najniższym
numerze.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _zaladuj(nazwa: str) -> ModuleType:
    """`scripts/` nie jest pakietem; skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location(nazwa, SCIEZKA_SCRIPTS / f"{nazwa}.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules[nazwa] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


podziel_testy = _zaladuj("podziel_testy")


def test_podziel_dwa_czesci_dokladny_podzial():
    """Przepis ręczny: sort: a(10), b(6), c(4), d(1). a -> część 1 (10);
    b -> część 2 (6); c -> część 2 lżejsza (10); d -> remis 10 i 10, więc
    część 1 (11). Oczekiwane: część 1 = [a, d], część 2 = [b, c]."""
    pliki = [("tests/test_a.py", 10), ("tests/test_b.py", 6), ("tests/test_c.py", 4), ("tests/test_d.py", 1)]
    czesci = podziel_testy.podziel(pliki, 2)
    assert czesci == [
        ["tests/test_a.py", "tests/test_d.py"],
        ["tests/test_b.py", "tests/test_c.py"],
    ]


def test_podziel_trzy_czesci_dokladny_podzial():
    """Przepis ręczny: sort: p(9), q(6), r(6), s(3), t(3), u(3). p -> 1 (9);
    q -> 2 (6); r -> 3 (6); s -> 2 (9); t -> 3 (9); u -> remis 9/9/9, więc 1 (12).
    Oczekiwane: 1 = [p, u] (12), 2 = [q, s] (9), 3 = [r, t] (9)."""
    pliki = [
        ("tests/test_p.py", 9),
        ("tests/test_q.py", 6),
        ("tests/test_r.py", 6),
        ("tests/test_s.py", 3),
        ("tests/test_t.py", 3),
        ("tests/test_u.py", 3),
    ]
    czesci = podziel_testy.podziel(pliki, 3)
    assert czesci == [
        ["tests/test_p.py", "tests/test_u.py"],
        ["tests/test_q.py", "tests/test_s.py"],
        ["tests/test_r.py", "tests/test_t.py"],
    ]


def test_podziel_jest_deterministyczny_i_pokrywa_caly_wybor():
    """Ten sam wykaz plików musi dawać identyczny podział, a każdy plik
    ma wypaść dokładnie raz — inaczej części nachodzą na siebie albo
    jakiś plik nigdy nie biegnie."""
    pliki = [
        ("tests/test_bank_reguly.py", 71),
        ("tests/test_wykonawca_zdalny.py", 68),
        ("tests/test_uslugi_zaleglosci.py", 65),
        ("tests/test_edeklaracje_bramka.py", 59),
        ("tests/test_architektura.py", 56),
        ("tests/test_kartoteka.py", 49),
        ("tests/web/test_web_faktury_zakup.py", 28),
        ("tests/golden_pole/test_golden_pole_pazdziernik_2026.py", 3),
    ]
    pierwsze = podziel_testy.podziel(pliki, 6)
    drugie = podziel_testy.podziel(pliki, 6)
    assert pierwsze == drugie
    rozlozone = [plik for czesc in pierwsze for plik in czesc]
    assert sorted(rozlozone) == sorted(plik for plik, _ in pliki)
    assert all(czesc for czesc in pierwsze)


def test_podziel_odrzuca_mniej_niz_jedna_czesc():
    with pytest.raises(SystemExit):
        podziel_testy.podziel([("tests/test_a.py", 1)], 0)


def test_identifikatory_z_wyjscia_zbiera_tylko_testy():
    """Próbka wyjścia `pytest --collect-only -q`: identyfikatory, powtórzony
    identyfikator w sekcji ostrzeżeń (zbiór go zlewa), ostrzeżenie w formacie
    plik:linia bez `::` (nie jest identyfikatorem) i wiersz podsumowania."""
    wyjscie = (
        "tests/test_b.py::test_zwykly\n"
        "tests/test_b.py::test_param[1]\n"
        "tests/test_b.py::test_param[2]\n"
        "tests/test_b.py::TestKlasa::test_w_klasie\n"
        "tests/test_c.py::test_c_1\n"
        "warnings summary\n"
        "tests/test_b.py::test_zwykly\n"
        "  UserWarning: coś\n"
        "tests/test_b.py:7: UserWarning: coś\n"
        "5/4 tests collected in 0.01s\n"
    )
    assert podziel_testy._identyfikatory_z_wyjscia(wyjscie) == [
        "tests/test_b.py::TestKlasa::test_w_klasie",
        "tests/test_b.py::test_param[1]",
        "tests/test_b.py::test_param[2]",
        "tests/test_b.py::test_zwykly",
        "tests/test_c.py::test_c_1",
    ]


def test_pliki_z_liczbami_liczy_recznie():
    """Ręcznie: test_b.py daje 4 (zwykły, dwie parametryzacje, klasa),
    test_c.py daje 1. Posortowane po ścieżce."""
    identyfikatory = [
        "tests/test_b.py::test_zwykly",
        "tests/test_b.py::test_param[1]",
        "tests/test_b.py::test_param[2]",
        "tests/test_b.py::TestKlasa::test_w_klasie",
        "tests/test_c.py::test_c_1",
    ]
    assert podziel_testy._pliki_z_liczbami(identyfikatory) == [
        ("tests/test_b.py", 4),
        ("tests/test_c.py", 1),
    ]


def test_pliki_z_liczbami_odrzuca_spacje_i_pliki_bez_py():
    with pytest.raises(SystemExit):
        podziel_testy._pliki_z_liczbami(["tests/test ze spacja.py::test_a"])
    with pytest.raises(SystemExit):
        podziel_testy._pliki_z_liczbami(["tests/notatnik.md::cos"])


def test_czesc_zapisuje_liste_i_wypisuje_pliki(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """Przepis ręczny: dwa pliki (4 i 1 test) na dwie części: test_b.py (4)
    do części 1 (pierwsza pusta), test_c.py (1) do lżejszej części 2. Lista
    testów części idzie do pliku dla `--sprawdz`, pliki na stdout dla pytest
    w workflow."""
    # W CI lista identyfikatorów przychodzi posortowana (`_zbierz_testy`),
    # w tej kolejności trafia też do pliku.
    identyfikatory = sorted([
        "tests/test_b.py::test_zwykly",
        "tests/test_b.py::test_param[1]",
        "tests/test_b.py::test_param[2]",
        "tests/test_b.py::TestKlasa::test_w_klasie",
        "tests/test_c.py::test_c_1",
    ])
    lista = tmp_path / "artefakty" / "czesc-1-testy.txt"
    podziel_testy._czesc(identyfikatory, 2, 1, lista, False)
    assert lista.read_text(encoding="utf-8") == (
        "tests/test_b.py::TestKlasa::test_w_klasie\n"
        "tests/test_b.py::test_param[1]\n"
        "tests/test_b.py::test_param[2]\n"
        "tests/test_b.py::test_zwykly\n"
    )
    assert capsys.readouterr().out == "tests/test_b.py\n"


def test_czesc_poza_zakresem_i_pusta_czesc():
    identyfikatory = ["tests/test_b.py::test_zwykly"]
    with pytest.raises(SystemExit):
        podziel_testy._czesc(identyfikatory, 2, 3, None, False)
    # Dwa pliki na trzy części: część 3 zostaje pusta, co jest błędem
    # konfiguracji, nie pustym biegiem.
    with pytest.raises(SystemExit):
        podziel_testy._czesc(
            ["tests/test_b.py::test_zwykly", "tests/test_c.py::test_c_1"], 3, 3, None, False
        )


def test_odrzuc_flagi_dotyczy_tylko_plikow_poza_czescia():
    """Część biegnie po pełnym zebraniu z odznaczeniem reszty, więc flagi
    muszą objąć dokładnie pliki spoza niej — żaden jej plik nie może wypaść,
    żaden cudzy nie może zostać."""
    pliki = [("tests/test_a.py", 4), ("tests/test_b.py", 1), ("tests/web/test_c.py", 2)]
    assert podziel_testy._odrzuc_flagi(pliki, ["tests/test_a.py"]) == [
        "--deselect tests/test_b.py",
        "--deselect tests/web/test_c.py",
    ]
    assert podziel_testy._odrzuc_flagi(pliki, ["tests/test_a.py", "tests/test_b.py", "tests/web/test_c.py"]) == []


def test_zbierz_testy_dodaje_marker_tylko_gdy_podany(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Bez markera polecenie zbierania nie ma `-m`, bo nadpisałoby `addopts`.
    Z markerem wyrażenie idzie jako ostatnie dwa argumenty `-m WYRAZENIE`, a wynik
    to tylko wiersze identyfikatorów, bez podsumowania zbierania."""
    wywolania: list[list[str]] = []

    def falszywy_pytest(polecenie: list[str], **_: object) -> SimpleNamespace:
        wywolania.append(polecenie)
        return SimpleNamespace(
            returncode=0,
            stdout="tests/test_b.py::test_a\n1 test collected in 0.01s\n",
            stderr="",
        )

    monkeypatch.setattr(podziel_testy.subprocess, "run", falszywy_pytest)
    assert podziel_testy._zbierz_testy(tmp_path) == ["tests/test_b.py::test_a"]
    bazowe = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"]
    assert wywolania[0] == bazowe
    assert podziel_testy._zbierz_testy(tmp_path, "gui and not ksef_test") == ["tests/test_b.py::test_a"]
    assert wywolania[1] == [*bazowe, "-m", "gui and not ksef_test"]


def test_lista_zebrana_raz_daje_czesciom_ten_sam_podzial_bez_ponownego_zbierania(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    """Ręcznie: plik a ma 2 testy, plik b 1 test, dwie części, więc część 1 to a, a część 2 to b. Część bierze listę
    z pliku i nie uruchamia zbierania. Pusty plik odmawia, bo część bez testów byłaby zielona."""
    pelne = ["tests/test_a.py::test_1", "tests/test_a.py::test_2", "tests/test_b.py::test_1"]
    zbior = tmp_path / "zbior" / "zbior-testow.txt"
    monkeypatch.setattr(podziel_testy, "_zbierz_testy", lambda katalog, marker=None: list(pelne))
    assert podziel_testy.main(["--zbierz", str(zbior)]) == 0
    assert zbior.read_text(encoding="utf-8").splitlines() == pelne

    def nie_zbieraj(*_: object, **__: object) -> list[str]:
        raise AssertionError("część z gotową listą nie zbiera testów")

    monkeypatch.setattr(podziel_testy, "_zbierz_testy", nie_zbieraj)
    lista = tmp_path / "czesc-2-testy.txt"
    capsys.readouterr()
    assert podziel_testy.main(
        ["--z", "2", "--czesc", "2", "--odrzuc", "--zebrane", str(zbior), "--lista", str(lista)]
    ) == 0
    assert capsys.readouterr().out.strip() == "--deselect tests/test_a.py"
    assert lista.read_text(encoding="utf-8").splitlines() == ["tests/test_b.py::test_1"]

    zbior.write_text("\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="nie ma żadnego testu"):
        podziel_testy.main(["--z", "2", "--czesc", "1", "--zebrane", str(zbior)])


def test_czesc_z_odrzuc_wypisuje_deselect_reszty_i_zapisuje_tylko_swoje_testy(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """Przepis ręczny: te same dwa pliki co w teście wyżej, test_b.py (4 testy) do części 1, test_c.py (1) do części 2.
    Z `odrzuc=True` część 1 wypisuje `--deselect` dla pliku części 2 i zapisuje tylko własne cztery identyfikatory."""
    identyfikatory = sorted([
        "tests/test_b.py::test_zwykly",
        "tests/test_b.py::test_param[1]",
        "tests/test_b.py::test_param[2]",
        "tests/test_b.py::TestKlasa::test_w_klasie",
        "tests/test_c.py::test_c_1",
    ])
    lista = tmp_path / "czesc-1-testy.txt"
    podziel_testy._czesc(identyfikatory, 2, 1, lista, True)
    assert capsys.readouterr().out == "--deselect tests/test_c.py\n"
    assert lista.read_text(encoding="utf-8") == (
        "tests/test_b.py::TestKlasa::test_w_klasie\n"
        "tests/test_b.py::test_param[1]\n"
        "tests/test_b.py::test_param[2]\n"
        "tests/test_b.py::test_zwykly\n"
    )


PELNY_ZBIOR_SPRAWDZ = ["tests/test_a.py::test_1", "tests/test_a.py::test_2", "tests/test_b.py::test_3"]


def _listy_czesci(katalog: Path, czesci: dict[int, list[str]]) -> None:
    for numer, wiersze in czesci.items():
        (katalog / f"czesc-{numer}-testy.txt").write_text("\n".join(wiersze) + "\n", encoding="utf-8")


def test_sprawdz_zgodny_podzial_daje_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    monkeypatch.setattr(podziel_testy, "_zbierz_testy", lambda katalog, marker=None: list(PELNY_ZBIOR_SPRAWDZ))
    _listy_czesci(tmp_path, {1: [PELNY_ZBIOR_SPRAWDZ[0], PELNY_ZBIOR_SPRAWDZ[1]], 2: [PELNY_ZBIOR_SPRAWDZ[2]]})
    assert podziel_testy._sprawdz(tmp_path, tmp_path, None) == 0
    assert "suma 2 części = pełny zbiór: 3 testów, bez powtórek" in capsys.readouterr().out


def test_sprawdz_brakujacy_test_daje_jedynke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    """Test_3 nie trafił do żadnej części: czerwono, a nie zielona suma."""
    monkeypatch.setattr(podziel_testy, "_zbierz_testy", lambda katalog, marker=None: list(PELNY_ZBIOR_SPRAWDZ))
    _listy_czesci(tmp_path, {1: [PELNY_ZBIOR_SPRAWDZ[0], PELNY_ZBIOR_SPRAWDZ[1]]})
    assert podziel_testy._sprawdz(tmp_path, tmp_path, None) == 1
    wyjscie = capsys.readouterr().out
    assert "testy poza wszystkimi częściami: 1" in wyjscie
    assert "suma części 2 różni się od pełnego zbioru 3" in wyjscie


def test_sprawdz_powtorka_daje_jedynke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    """test_2 biegnie w obu częściach: części nachodzą na siebie."""
    monkeypatch.setattr(podziel_testy, "_zbierz_testy", lambda katalog, marker=None: list(PELNY_ZBIOR_SPRAWDZ))
    _listy_czesci(tmp_path, {1: [PELNY_ZBIOR_SPRAWDZ[0], PELNY_ZBIOR_SPRAWDZ[1]], 2: [PELNY_ZBIOR_SPRAWDZ[1], PELNY_ZBIOR_SPRAWDZ[2]]})
    assert podziel_testy._sprawdz(tmp_path, tmp_path, None) == 1
    wyjscie = capsys.readouterr().out
    assert "testy w więcej niż jednej części: 1" in wyjscie
    assert "suma części 4 różni się od pełnego zbioru 3" in wyjscie


def test_sprawdz_nadmiarowy_test_daje_jedynke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    """Test, którego nie ma w pełnym zbiorze (usunięty plik), w części nie może przejść."""
    monkeypatch.setattr(podziel_testy, "_zbierz_testy", lambda katalog, marker=None: list(PELNY_ZBIOR_SPRAWDZ))
    _listy_czesci(tmp_path, {1: [PELNY_ZBIOR_SPRAWDZ[0], PELNY_ZBIOR_SPRAWDZ[1]], 2: [PELNY_ZBIOR_SPRAWDZ[2], "tests/test_c.py::test_x"]})
    assert podziel_testy._sprawdz(tmp_path, tmp_path, None) == 1
    wyjscie = capsys.readouterr().out
    assert "testy w częściach, których nie ma w pełnym zbiorze: 1" in wyjscie


def test_sprawdz_bez_list_to_odmowa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(podziel_testy, "_zbierz_testy", lambda katalog, marker=None: list(PELNY_ZBIOR_SPRAWDZ))
    with pytest.raises(SystemExit, match="nie ma żadnej listy"):
        podziel_testy._sprawdz(tmp_path, tmp_path, None)
