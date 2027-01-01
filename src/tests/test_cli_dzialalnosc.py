"""Zakończenie działalności z wiersza poleceń: `dzialalnosc zakonczenie|spis|wykaz`.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel. Sprawdzany jest kod wyjścia
i to, co program wypisuje. Remanent początkowy roku zakończenia wpisuje test wprost przez
`kpir.model`, bo spis na dzień zakończenia bez początku roku odmawia."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

KONIEC_2026 = "2026-12-31"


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


def _wklej_zakonczenie(repo: Path, data: str) -> None:
    """Ręczne wklejenie bloku z wyniku `dzialalnosc zakonczenie` do configu."""
    plik = repo / "config.toml"
    tekst = plik.read_text(encoding="utf-8")
    assert "[dzialalnosc]\n" in tekst
    plik.write_text(tekst.replace("[dzialalnosc]\n", f"[dzialalnosc]\ndata_zakonczenia = {data}\n", 1), encoding="utf-8")


def _zasiej_remanent_poczatkowy(repo: Path, rok: int) -> None:
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=rok,
        data_spisu=date(rok, 7, 14),
        wartosc=Decimal("0"),
        pozycje=[],
    )
    conn.close()


def test_zakonczenie_wypisuje_blok_do_wklejenia_i_drugi_zapis_to_odmowa(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 0
    wyjscie = capsys.readouterr().out
    assert "\ndata_zakonczenia = 2026-12-31\n" in wyjscie
    assert "[dzialalnosc]\ndata_zakonczenia" not in wyjscie
    assert "ZWUA" in wyjscie

    _wklej_zakonczenie(repo, KONIEC_2026)
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 1
    assert "już data_zakonczenia" in capsys.readouterr().out


def test_zakonczenie_zle_zapisana_data_to_kod_1(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", "31.12.2026") == 1
    assert "RRRR-MM-DD" in capsys.readouterr().out


def test_spis_bez_daty_zakonczenia_to_odmowa_z_podpowiedzia(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "spis", "--spis-pusty") == 1
    assert "data_zakonczenia" in capsys.readouterr().out


def test_spis_z_pozycjami_liczy_wartosc_i_vat(repo, capsys):
    _zasiej_remanent_poczatkowy(repo, 2026)
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 0
    _wklej_zakonczenie(repo, KONIEC_2026)
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "dzialalnosc",
        "spis",
        "--pozycja",
        "Towar A:1:szt:4000:23:oba",
        "--pozycja",
        "Towar B:2:szt:500:8:oba",
    )

    # 4 000 zł × 23 % = 920 zł; 1 000 zł × 8 % = 80 zł; razem 5 000 zł i 1 000 zł VAT.
    assert kod == 0, capsys.readouterr().out
    wyjscie = capsys.readouterr().out
    # Ręcznie: 4 000 zł + 1 000 zł to wartość 5 000 zł; VAT 920 zł + 80 zł to 1 000 zł. Sama kwota „1000,00 zł”
    # pasuje też do wiersza „Towar B”, więc sprawdzane jest całe zdanie podsumowania.
    assert "Spis z natury na 2026-12-31 zapisany: wartość 5000,00 zł, podatek należny VAT 1000,00 zł." in wyjscie


def test_spis_bez_pozycji_i_bez_zgody_to_kod_1(repo, capsys):
    _zasiej_remanent_poczatkowy(repo, 2026)
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 0
    _wklej_zakonczenie(repo, KONIEC_2026)
    capsys.readouterr()

    assert _uruchom(repo, "dzialalnosc", "spis") == 1
    assert "zaznacz spis bez towarów" in capsys.readouterr().out


def test_wykaz_bez_daty_to_odmowa_a_z_data_ma_naglowek_csv(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "wykaz") == 1
    capsys.readouterr()

    _zasiej_remanent_poczatkowy(repo, 2026)
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 0
    _wklej_zakonczenie(repo, KONIEC_2026)
    capsys.readouterr()

    assert _uruchom(repo, "dzialalnosc", "wykaz") == 0
    naglowek = capsys.readouterr().out.splitlines()[0]
    assert naglowek == "lp;nazwa;data_nabycia;wydatki;zaliczone_do_kosztow;wartosc_poczatkowa;metoda_amortyzacji;suma_odpisow"


def test_stan_bez_daty_mowi_ze_dzialalnosc_trwa_a_z_data_podaje_skutki(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "stan") == 0
    assert "Działalność trwa" in capsys.readouterr().out

    _wklej_zakonczenie(repo, KONIEC_2026)
    capsys.readouterr()

    assert _uruchom(repo, "dzialalnosc", "stan") == 0
    wyjscie = capsys.readouterr().out
    assert "kończy się 2026-12-31" in wyjscie
    assert "Spis z natury na dzień 2026-12-31" in wyjscie


def _zaloz_spolke(tmp_path: Path, zakonczenie: str | None) -> Path:
    """Spółka cywilna z minimalnym configiem. Datę zakończenia wpisuje właściciel ręcznie, więc test
    dopisuje ją do configu tak samo jak właściciel. Początek roku spisu wpisuje test przez `kpir.model`."""
    (tmp_path / "dane").mkdir()
    linia_zakonczenia = f"data_zakonczenia = {zakonczenie}\n" if zakonczenie else ""
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\n'
        'nazwa = "Testowa spółka"\nforma_prawna = "sp_cywilna"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2027-01-01\n" + linia_zakonczenia +
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"), pozycje=[]
    )
    conn.close()
    return tmp_path


def test_spolka_cywilna_spis_zapisuje_remanent_przez_cli(tmp_path, capsys):
    repo = _zaloz_spolke(tmp_path, "2027-09-30")

    kod = _uruchom(
        repo,
        "dzialalnosc",
        "spis",
        "--pozycja",
        "Towar:1:szt:1000:23:oba",
        "--pozycja",
        "Narzedzie:1:szt:300:-:remanent",
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    # Ręcznie: towar 1 000 zł przy 23 % daje VAT 230 zł; narzędzie 300 zł bez VAT wchodzi tylko do
    # remanentu. Remanent 1 000 + 300 = 1 300 zł.
    assert "Spis z natury na 2027-09-30 zapisany: wartość 1300,00 zł, podatek należny VAT 230,00 zł." in wyjscie
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = conn.execute("SELECT data, wartosc FROM remanent WHERE typ = 'koncowy'").fetchone()
        stawki = [
            r[0]
            for r in conn.execute(
                "SELECT p.stawka_vat FROM pozycja_remanentu p JOIN remanent r ON r.id = p.remanent_id "
                "WHERE r.typ = 'koncowy' ORDER BY p.id"
            )
        ]
    finally:
        conn.close()
    assert wiersz[0] == "2027-09-30"
    assert Decimal(wiersz[1]) == Decimal("1300")
    assert stawki == ["23", None]


@pytest.mark.parametrize("argv", [("zakonczenie", "--data", "2027-09-30"), ("stan",)])
def test_spolka_cywilna_dalej_odmawia_zakonczenia_i_stanu(tmp_path, capsys, argv):
    """Tylko spis i wykaz otwierają się dla spółki cywilnej. Zakończenie i stan są PIT-owe."""
    repo = _zaloz_spolke(tmp_path, "2027-09-30")

    assert _uruchom(repo, "dzialalnosc", *argv) == 1
    assert "sp_cywilna" in capsys.readouterr().out


def test_wykaz_spolki_cywilnej_wymaga_kwoty_wyplaconej_wspolnikom(tmp_path, capsys):
    """Wykaz spółki cywilnej (art. 24 ust. 3a PIT) niesie kwotę wypłaconą wspólnikom. Program jej nie zna,
    więc bez `--wyplacone-wspolnikom` odmawia, a z kwotą 1 wiersz CSV kończy `wyplacone_wspolnikom;250.5`."""
    repo = _zaloz_spolke(tmp_path, "2027-09-30")

    assert _uruchom(repo, "dzialalnosc", "wykaz") == 1
    assert "--wyplacone-wspolnikom" in capsys.readouterr().out

    assert _uruchom(repo, "dzialalnosc", "wykaz", "--wyplacone-wspolnikom", "250,50") == 0
    ostatnia = capsys.readouterr().out.splitlines()[-1]
    assert ostatnia.startswith("wyplacone_wspolnikom;")
    assert float(ostatnia.split(";")[1]) == 250.5


def test_spolka_cywilna_bez_daty_w_configu_wskazuje_wpis_reczny(tmp_path, capsys):
    repo = _zaloz_spolke(tmp_path, None)

    assert _uruchom(repo, "dzialalnosc", "spis", "--spis-pusty") == 1
    wyjscie = capsys.readouterr().out
    assert "wpisuje datę zakończenia do configu ręcznie" in wyjscie
    assert "dzialalnosc zakonczenie" not in wyjscie


def test_wykaz_wiersz_z_srednikiem_w_nazwie_zostaje_jednym_polem(repo, capsys):
    """Średnik w nazwie składnika nie rozsuwa kolumn wykazu: CLI pisze CSV modułem `csv`, więc pole jest
    cytowane. Ręcznie: środek przyjęty 2026-07-14 (nabycie 2026-07-10) za 6 000 zł, stawka 30 %, bez wpisów
    odpisów w 2026, więc suma odpisów 0 i koszt w KPiR 0; metoda domyślna liniowa."""
    _zasiej_remanent_poczatkowy(repo, 2026)
    conn = db.polacz(repo / "dane" / "k.db")
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_nabycia, data_przyjecia, wartosc_poczatkowa, wydatki_nabycia, "
        "stawka_amortyzacji_roczna) "
        "VALUES ('Maszyna; duża', '491', '2026-07-10', '2026-07-14', '6000', '6000', '0.30')"
    )
    conn.close()
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 0
    _wklej_zakonczenie(repo, KONIEC_2026)
    capsys.readouterr()

    assert _uruchom(repo, "dzialalnosc", "wykaz") == 0
    wiersze = list(csv.reader(io.StringIO(capsys.readouterr().out), delimiter=";"))

    assert wiersze[1] == ["1", "Maszyna; duża", "2026-07-10", "6000", "0", "6000", "liniowa", "0"]
