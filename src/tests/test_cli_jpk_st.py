"""Ewidencja środków trwałych i JPK_ST(1) z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel. Pilnowany jest przede wszystkim KOD WYJŚCIA: `jpk st`
kończące się zerem mimo braku danych oznaczałoby, że skrypt składający
deklaracje po terminie uzna brak za sukces.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db, dziennik
from tests.stare_fikstury import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _przyjmij(repo: Path, *dodatkowe: str) -> int:
    return _uruchom(
        repo,
        "kpir",
        "srodek-trwaly",
        "przyjmij",
        "--nazwa",
        "Laptop roboczy",
        "--kst",
        "487",
        "--data",
        "2026-07-20",
        "--wartosc",
        "6000.00",
        "--stawka",
        "0.30",
        *dodatkowe,
    )


def test_przyjecie_bez_danych_jpk_st_przechodzi_ale_ostrzega(repo, capsys):
    """Środek ma dać się przyjąć, gdy dokument nabycia jest jeszcze w
    drodze — ale właściciel ma się o brakach dowiedzieć od razu, a nie
    rok później, przy generowaniu deklaracji."""
    assert _przyjmij(repo) == 0

    wyjscie = capsys.readouterr().out
    assert "UWAGA" in wyjscie
    assert "--data-nabycia" in wyjscie
    assert "--sposob-nabycia" in wyjscie
    assert "--rodzaj" in wyjscie


def test_przyjecie_z_kompletem_danych_nie_ostrzega(repo, capsys):
    kod = _przyjmij(
        repo,
        "--rodzaj", "srodek_trwaly",
        "--data-nabycia", "2026-07-15",
        "--sposob-nabycia", "F",
        "--dokument", "OT/1/2026",
    )

    assert kod == 0
    assert "UWAGA" not in capsys.readouterr().out


def test_jpk_st_odmawia_gdy_brakuje_danych(repo, capsys):
    _przyjmij(repo)
    capsys.readouterr()

    kod = _uruchom(repo, "jpk", "st", "--rok", "2026")

    assert kod == 1, (
        "zero przy braku danych znaczyłoby, że skrypt składający "
        "deklaracje uznał brak za sukces"
    )
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie
    assert "uzupelnij" in wyjscie


def test_uzupelnienie_odblokowuje_generowanie(repo, capsys):
    _przyjmij(repo)
    capsys.readouterr()

    assert (
        _uruchom(
            repo,
            "kpir", "srodek-trwaly", "uzupelnij",
            "--id", "1",
            "--rodzaj", "srodek_trwaly",
            "--data-nabycia", "2026-07-15",
            "--sposob-nabycia", "F",
            "--rok-eksportu", "2026",
        )
        == 0
    )
    capsys.readouterr()

    _zaksieguj_plan_do_grudnia_2026(repo)
    assert _uruchom(repo, "jpk", "st", "--rok", "2026") == 0
    wyjscie = capsys.readouterr().out
    assert "JPK_ST_2026.xml" in wyjscie
    assert (repo / "biezace" / "2026" / "jpk" / "JPK_ST_2026.xml").is_file()


def test_uzupelnienie_bez_zadnej_danej_konczy_sie_bledem(repo, capsys):
    _przyjmij(repo)
    capsys.readouterr()

    kod = _uruchom(
        repo, "kpir", "srodek-trwaly", "uzupelnij", "--id", "1", "--rok-eksportu", "2026"
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_podglad_nie_zapisuje_pliku(repo, capsys):
    _przyjmij(
        repo,
        "--rodzaj", "srodek_trwaly",
        "--data-nabycia", "2026-07-15",
        "--sposob-nabycia", "F",
    )
    capsys.readouterr()

    assert _uruchom(repo, "jpk", "st", "--rok", "2026", "--podglad") == 0

    assert "Laptop roboczy" in capsys.readouterr().out
    assert not (repo / "biezace" / "2026" / "jpk" / "JPK_ST_2026.xml").exists()


def test_podglad_odmawia_jak_generacja_gdy_rata_w_otwartym_miesiacu_bez_odpisu(repo, capsys):
    """Podgląd i generacja idą tą samą kontrolą (`jpk_st.przygotuj`). Luka w otwartym miesiącu z remanentem
    blokuje oba, więc podgląd nie może kończyć się zerem, a generacja odmawia. Przed poprawką podgląd zbierał dane
    i kończył się kodem 0."""
    from datetime import date
    from decimal import Decimal

    from eliczydlo.kpir import model as kpir_model

    _przyjmij(repo)
    assert (
        _uruchom(
            repo,
            "kpir", "srodek-trwaly", "uzupelnij",
            "--id", "1",
            "--rodzaj", "srodek_trwaly",
            "--data-nabycia", "2026-07-15",
            "--sposob-nabycia", "F",
            "--rok-eksportu", "2026",
        )
        == 0
    )
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        kpir_model.zapisz_remanent_poczatkowy(
            polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
        )
        polaczenie.commit()
    finally:
        polaczenie.close()
    capsys.readouterr()

    kod = _uruchom(repo, "jpk", "st", "--podglad", "--rok", "2026")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def _zaksieguj_plan_do_grudnia_2026(repo: Path) -> None:
    """Odpisy planu do grudnia 2026 dla środka id=1 w bazie CLI. Bez nich `jpk st` odmawia
    (G_14/G_15 idą tylko z zaksięgowanych odpisów). Helper jak w `test_jpk_st`: wstawia wiersze
    wprost, bo `kpir srodek odpis` wymaga remanentu roku, którego te testy nie przygotowują."""
    from tests.test_jpk_st import _dopisz_plan_do_grudnia

    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        _dopisz_plan_do_grudnia(polaczenie, 1, 2026)
    finally:
        polaczenie.close()


def _dziennik(repo: Path) -> list[sqlite3.Row]:
    """Otwiera bazę zostawioną przez CLI (`dane/k.db`, patrz `[sciezki]`
    w fixturze `repo`) i czyta wpisy dziennika dla `jpk_st`."""
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        return list(dziennik.wpisy(polaczenie, encja="jpk_st"))
    finally:
        polaczenie.close()


def test_generacja_st_z_terminala_zostawia_wpis_w_dzienniku(repo: Path, capsys):
    """Trzecie drzwi tej samej klasy luki, co przy JPK_PKPiR
    (`test_cli_jpk_pkpir_dziennik.py`): `jpk st --rok` wołało
    `jpk.st.generuj` wprost, z pominięciem `uslugi/`, więc plik XML —
    idący razem z zeznaniem rocznym do urzędu skarbowego — powstawał bez
    ani jednego wiersza mówiącego, że powstał. Test sprawdza SKUTEK w
    bazie, nie fakt wywołania funkcji: `jpk.st.generuj` nie dotyka bazy w
    ogóle (pisze wyłącznie plik), więc reguła 1 testu architektury
    (rozpoznaje mutację po bloku `core.transakcja.transakcja`) tej
    luki nie widziała."""
    _przyjmij(
        repo,
        "--rodzaj", "srodek_trwaly",
        "--data-nabycia", "2026-07-15",
        "--sposob-nabycia", "F",
    )
    capsys.readouterr()

    _zaksieguj_plan_do_grudnia_2026(repo)
    assert _uruchom(repo, "jpk", "st", "--rok", "2026") == 0

    wpisy = _dziennik(repo)
    assert len(wpisy) == 1, (
        "Plik JPK_ST powstał z terminala, a dziennik zdarzeń o nim nie wie "
        "— po latach nie da się odtworzyć, co poszło do urzędu."
    )
    wpis = wpisy[0]
    assert wpis["operacja"] == "generacja_jpk_st"

    # Podmiot: wpis ma należeć do firmy, w której imieniu działano — ta
    # sama kontrola, co przy JPK_PKPiR.
    assert wpis["entity_id"] == NIP_TESTOWY

    # Źródło i powód: cały ślad intencji. `source` odróżnia terminal od
    # okna, `reason` mówi po polsku, co człowiek kazał zrobić (nie jest
    # identyfikatorem technicznym).
    assert wpis["source"] == "cli"
    assert wpis["reason"] == "jpk st generuj za rok 2026"

    dane_po = json.loads(wpis["dane_po"])
    assert dane_po["rok"] == 2026
    assert Path(dane_po["plik_wynikowy"]["sciezka"]).is_file(), (
        "wpis ma opisywać plik, który NAPRAWDĘ powstał — inaczej dziennik "
        "kłamie w drugą stronę"
    )

    assert "JPK_ST za 2026 zapisany" in capsys.readouterr().out


def test_podglad_nie_jest_zdarzeniem(repo: Path):
    """Podgląd nie zapisuje pliku i niczego nie wysyła — liczy pozycje
    ewidencji na ekran. Sam odczyt nie jest zdarzeniem: wpis do dziennika
    przy każdym zerknięciu zasypałby ślad tym, co się nie wydarzyło (ten
    sam wybór, co przy JPK_PKPiR)."""
    _przyjmij(
        repo,
        "--rodzaj", "srodek_trwaly",
        "--data-nabycia", "2026-07-15",
        "--sposob-nabycia", "F",
    )

    assert _uruchom(repo, "jpk", "st", "--rok", "2026", "--podglad") == 0

    assert _dziennik(repo) == []


def test_pomoc_jpk_st_mowi_ze_za_2026_2028_obowiazku_nie_ma(capsys):
    with pytest.raises(SystemExit) as wyjscie:
        main(["jpk", "st", "--help"])
    assert wyjscie.value.code == 0
    pomoc = " ".join(capsys.readouterr().out.split())
    assert "Za 2026–2028 obowiązku nie ma" in pomoc
    assert "DU/2026/1695 § 1 pkt 2" in pomoc
    assert "dobrowolnie" in pomoc


def test_ostrzezenie_o_braku_danych_st_mowi_o_zwolnieniu_za_2026_2028(capsys):
    import argparse

    from eliczydlo.__main__ import _ostrzez_o_brakach_jpk_st

    _ostrzez_o_brakach_jpk_st(argparse.Namespace(rodzaj=None, data_nabycia=None, sposob_nabycia=None))
    ostrzezenie = " ".join(capsys.readouterr().out.split())
    assert "--rodzaj" in ostrzezenie
    assert "Za 2026–2028 JDG tego obowiązku nie ma (DU/2026/1695 § 1 pkt 2)" in ostrzezenie
