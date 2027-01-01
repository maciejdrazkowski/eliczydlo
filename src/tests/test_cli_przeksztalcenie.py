"""Przekształcenie JDG w spółkę z wiersza poleceń: `przeksztalcenie zapisz|stan|spis|wykaz`.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel. Sprawdzany jest kod wyjścia, to, co
program wypisuje, i skutek w bazie (wiersz tabeli `przeksztalcenie`, remanent, odmowa bez zapisu)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zasiej_remanent_poczatkowy(repo: Path) -> None:
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=2027,
        data_spisu=date(2027, 1, 1),
        wartosc=Decimal("10000"),
        pozycje=[kpir_model.PozycjaRemanentu("Towar startowy", Decimal("1"), "szt", Decimal("10000"), "remanent")],
    )
    conn.close()


def _liczba_wpisow(repo: Path) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    wynik = conn.execute("SELECT count(*) FROM przeksztalcenie").fetchone()[0]
    conn.close()
    return wynik


def test_zapis_wpisu_wypisuje_skutki_jdg_i_drugi_zapis_to_odmowa(repo, capsys):
    assert _uruchom(repo, "przeksztalcenie", "zapisz", "--data", "2027-07-01") == 0
    wyjscie = capsys.readouterr().out
    assert "Wpis przekształcenia 2027-07-01 zapisany" in wyjscie
    assert "Ostatni dzień KPiR JDG: 2027-06-30" in wyjscie
    assert _liczba_wpisow(repo) == 1

    assert _uruchom(repo, "przeksztalcenie", "zapisz", "--data", "2027-08-01") == 1
    assert "przekształcenia jest już w bazie" in capsys.readouterr().out
    assert _liczba_wpisow(repo) == 1


def test_zla_data_wpisu_to_bledne_wyjscie_bez_zapisu(repo, capsys):
    assert _uruchom(repo, "przeksztalcenie", "zapisz", "--data", "01.07.2027") == 1
    assert "RRRR-MM-DD" in capsys.readouterr().out
    assert _liczba_wpisow(repo) == 0


def test_stan_bez_wpisu_mowi_zdaniem(repo, capsys):
    assert _uruchom(repo, "przeksztalcenie", "stan") == 0
    assert "Brak wpisu przekształcenia" in capsys.readouterr().out


def test_spis_i_wykaz_na_dzien_wpisu(repo, capsys):
    _zasiej_remanent_poczatkowy(repo)
    assert _uruchom(repo, "przeksztalcenie", "zapisz", "--data", "2027-07-01") == 0
    capsys.readouterr()

    assert _uruchom(repo, "przeksztalcenie", "spis", "--pozycja", "Towar:1:szt:4000:23:oba") == 0
    wyjscie = capsys.readouterr().out
    assert "Spis z natury na 2027-07-01 zapisany: wartość 4000,00 zł, podatek należny VAT 920,00 zł." in wyjscie
    # Zbiór pozycji pisze ten sam odczyt co okno i strona: towar 23 % w remanencie KPiR i w VAT.
    assert "  1. Towar: 4000,00 zł, zbiór: KPiR i VAT" in wyjscie

    assert _uruchom(repo, "przeksztalcenie", "wykaz") == 0
    wyjscie = capsys.readouterr().out
    assert wyjscie.splitlines()[0] == "lp;nazwa;data_nabycia;wydatki;zaliczone_do_kosztow;wartosc_poczatkowa;metoda_amortyzacji;suma_odpisow"


def test_spis_bez_wpisu_to_odmowa_bez_remanentu(repo, capsys):
    _zasiej_remanent_poczatkowy(repo)

    assert _uruchom(repo, "przeksztalcenie", "spis", "--pozycja", "Towar:1:szt:4000:23:oba") == 1
    assert "przeksztalcenie zapisz" in capsys.readouterr().out


def _data_wpisu(repo: Path) -> str:
    conn = db.polacz(repo / "dane" / "k.db")
    wynik = conn.execute("SELECT data_wpisu_krs FROM przeksztalcenie").fetchone()[0]
    conn.close()
    return wynik


def test_korekta_wymaga_frazy_i_poprawia_date(repo, capsys):
    assert _uruchom(repo, "przeksztalcenie", "zapisz", "--data", "2027-07-01") == 0
    capsys.readouterr()

    assert _uruchom(repo, "przeksztalcenie", "korekta", "--data", "2027-06-15") == 1
    assert "wymaga potwierdzenia" in capsys.readouterr().out
    assert _data_wpisu(repo) == "2027-07-01"

    fraza = "KORYGUJ WPIS PRZEKSZTAŁCENIA"
    assert _uruchom(repo, "przeksztalcenie", "korekta", "--data", "2027-06-15", "--potwierdz", fraza) == 0
    wyjscie = capsys.readouterr().out
    assert "poprawiony z 2027-07-01 na 2027-06-15" in wyjscie
    assert "Ostatni dzień KPiR JDG: 2027-06-14" in wyjscie
    assert _data_wpisu(repo) == "2027-06-15"


def test_drugi_spis_tego_samego_roku_to_odmowa_z_komunikatem_a_nie_sladem_stosu(repo, capsys):
    """C159#4: drugi `przeksztalcenie spis` za ten rok to `ValueError` z `kpir.zamkniecie_roku`. Ma wyjść kodem 1 z
    komunikatem `BŁĄD`, a nie wyjątkiem; pierwszy spis zostaje w bazie bez zmian."""
    _zasiej_remanent_poczatkowy(repo)
    assert _uruchom(repo, "przeksztalcenie", "zapisz", "--data", "2027-07-01") == 0
    assert _uruchom(repo, "przeksztalcenie", "spis", "--pozycja", "Towar:1:szt:4000:23:oba") == 0
    capsys.readouterr()

    assert _uruchom(repo, "przeksztalcenie", "spis", "--pozycja", "Towar:1:szt:4000:23:oba") == 1
    assert "BŁĄD: Remanent końcowy dla roku 2027 już istnieje." in capsys.readouterr().out


def _zasiej_srodki_trwale(repo: Path) -> None:
    _zasiej_remanent_poczatkowy(repo)
    conn = db.polacz(repo / "dane" / "k.db")
    laptop = kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 9, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        data_nabycia=date(2026, 9, 10),
    )
    drukarka = kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Drukarka",
        kst="491",
        data_przyjecia=date(2027, 7, 1),
        wartosc_poczatkowa=Decimal("3000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        data_nabycia=date(2027, 6, 25),
    )
    kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Skaner",
        kst="491",
        data_przyjecia=date(2027, 7, 2),
        wartosc_poczatkowa=Decimal("800"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        data_nabycia=date(2027, 7, 2),
    )
    # Wykaz bierze wydatki na nabycie z osobnego pola, a nie z wartości początkowej. Kupione składniki mają obie kwoty równe.
    kpir_srodki_trwale.uzupelnij_dane_jpk_st(conn, laptop, wydatki_nabycia=Decimal("12000"))
    kpir_srodki_trwale.uzupelnij_dane_jpk_st(conn, drukarka, wydatki_nabycia=Decimal("3000"))
    conn.close()


def test_wykaz_na_dzien_wpisu_wypisuje_caly_wiersz_dla_skladnikow_do_dnia_wpisu(repo, capsys):
    """Wykaz na dzień wpisu 1.07.2027. Laptop przyjęty 15.09.2026 (nabycie 10.09.2026) za 12 000 zł wchodzi.
    Drukarka przyjęta w dniu wpisu (nabycie 25.06.2027) za 3 000 zł wchodzi. Skaner przyjęty 2.07.2027 nie wchodzi.
    Bez odpisów zaliczone do kosztów i suma odpisów to zero."""
    _zasiej_srodki_trwale(repo)
    assert _uruchom(repo, "przeksztalcenie", "zapisz", "--data", "2027-07-01") == 0
    capsys.readouterr()

    assert _uruchom(repo, "przeksztalcenie", "wykaz") == 0

    assert capsys.readouterr().out.splitlines() == [
        "lp;nazwa;data_nabycia;wydatki;zaliczone_do_kosztow;wartosc_poczatkowa;metoda_amortyzacji;suma_odpisow",
        "1;Laptop roboczy;2026-09-10;12000;0;12000;liniowa;0",
        "2;Drukarka;2027-06-25;3000;0;3000;liniowa;0",
    ]
