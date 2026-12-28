"""Ewidencja przychodów ryczałtowca i JPK_EWP(4) z wiersza poleceń.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel. Pilnują kodu wyjścia
i komunikatu: odmowa domeny ma być zdaniem i kodem 1, a nie śladem stosu. Czas
wytworzenia JPK_EWP sprawdzamy w strefie Europe/Warsaw, bo tylko wtedy naiwny
czas lokalny różni się od UTC (w CI strefa to UTC, więc bez tego błąd by umknął).
"""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.podatki import profil as podatki_profil
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zus_wlasciciela

_NS = "http://jpk.mf.gov.pl/wzor/2024/10/30/10301/"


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
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    # Ryczałt wymaga profilu z formą `ryczalt` (bez niego usługa odmawia). Bazê tworzymy
    # z góry, żeby profil był na miejscu przed pierwszym poleceniem.
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    conn.close()
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zasiej_zus(repo: Path, *, pominiete_miesiace: tuple[int, ...] = ()) -> None:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        zasiej_zus_wlasciciela(conn, rok=2026, pominiete_miesiace=pominiete_miesiace)
    finally:
        conn.close()


def _dodaj_przychod(repo: Path, punkt: str, dowod: str) -> int:
    return _uruchom(
        repo,
        "ryczalt",
        "przychod",
        "dodaj",
        "--data",
        "2026-03-01",
        "--kwota",
        "1000,50",
        "--punkt",
        punkt,
        "--dowod",
        dowod,
        *(["--najem-prywatny", "tak"] if punkt == "4" else []),
    )


def _wiersze_w_bazie(repo: Path) -> int:
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        return int(polaczenie.execute("SELECT count(*) FROM ryczalt_przychod").fetchone()[0])
    finally:
        polaczenie.close()


def test_przychod_dodaj_i_ewidencja_roku(repo, capsys):
    assert _dodaj_przychod(repo, "1", "FV/1") == 0
    assert "stawka 17%" in capsys.readouterr().out
    assert _uruchom(repo, "ryczalt", "ewidencja", "--rok", "2026") == 0
    wyjscie = capsys.readouterr().out
    assert "17%" in wyjscie and "FV/1" in wyjscie
    assert "Suma przychodów: 1000.50" in wyjscie


def test_korekta_z_cli_pomniejsza_sume_roku(repo, capsys):
    assert _dodaj_przychod(repo, "1", "FV/1") == 0
    capsys.readouterr()
    assert (
        _uruchom(
            repo,
            "ryczalt",
            "przychod",
            "skoryguj",
            "--id",
            "1",
            "--kwota",
            "250,50",
            "--data",
            "2026-03-05",
            "--dowod",
            "KFV/1",
        )
        == 0
    )
    assert "Zapisano korektę" in capsys.readouterr().out
    assert _uruchom(repo, "ryczalt", "ewidencja", "--rok", "2026") == 0
    assert "Suma przychodów: 750.00" in capsys.readouterr().out


def test_data_wpisu_z_przyszlosci_z_cli_odmawia(repo, capsys):
    argv = ["ryczalt", "przychod", "dodaj", "--data", "2026-03-01", "--data-wpisu", "2099-01-01"]
    assert _uruchom(repo, *argv, "--kwota", "10", "--punkt", "1", "--dowod", "FV/1") == 1
    assert "późniejsza niż dziś" in capsys.readouterr().out
    assert _wiersze_w_bazie(repo) == 0


def test_korekta_z_cli_odmawia_okres_czesciowy_bez_pliku(repo, capsys):
    assert _dodaj_przychod(repo, "1", "FV/1") == 0
    capsys.readouterr()
    argv = ["ryczalt", "jpk-ewp", "--od", "2026-01-01", "--do", "2026-03-31", "--korekta"]
    assert _uruchom(repo, *argv) == 1
    assert "obejmuje cały rok podatkowy" in capsys.readouterr().out
    assert not list((repo / "biezace").rglob("JPK_EWP_*"))


def test_pierwsze_zlozenie_z_cli_odmawia_okres_czesciowy(repo, capsys):
    assert _dodaj_przychod(repo, "1", "FV/1") == 0
    capsys.readouterr()
    argv = ["ryczalt", "jpk-ewp", "--od", "2026-01-01", "--do", "2026-03-31", "--pierwsze-zlozenie"]
    assert _uruchom(repo, *argv) == 1
    assert "obejmuje cały rok podatkowy" in capsys.readouterr().out
    assert not list((repo / "biezace").rglob("JPK_EWP_*"))


def test_zaliczka_kwartalna_z_cli_przy_profilu_miesiecznym_odmawia(repo, capsys):
    assert _uruchom(repo, "ryczalt", "zaliczka-kwartalna", "--rok", "2026", "--kwartal", "1") == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "wpłaty ryczałtu miesięczne" in wyjscie


def test_zaliczka_miesieczna_z_cli_przy_profilu_kwartalnym_odmawia(repo, capsys):
    # Profil z testu `repo` jest miesięczny; kwartalny zakłada się zaplanowaniem zmiany od 2027.
    conn = db.polacz(repo / "dane" / "k.db")
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu="kwartalna",
    )
    conn.close()
    assert _uruchom(repo, "ryczalt", "zaliczka", "--miesiac", "2027-02") == 1
    wyjscie = capsys.readouterr().out
    assert "zaliczka-kwartalna" in wyjscie


def test_punkt_1b_bez_flagi_odmawia_zdaniem_i_nie_zapisuje(repo, capsys):
    assert _dodaj_przychod(repo, "1b", "FV/1b") == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "Zaznacz flagę podmiotu powiązanego" in wyjscie
    assert "wpisz w punkcie 4" in wyjscie
    assert _wiersze_w_bazie(repo) == 0


def test_punkt_4_zapisuje_stawke_z_progu(repo, capsys):
    assert _dodaj_przychod(repo, "4", "FV/4") == 0
    assert "stawka 8.5%" in capsys.readouterr().out
    assert _wiersze_w_bazie(repo) == 1


def test_jpk_ewp_bez_wpisow_odmawia_bez_pliku(repo, capsys):
    assert _uruchom(repo, "ryczalt", "jpk-ewp", "--od", "2026-01-01", "--do", "2026-12-31") == 1
    assert "nie ma żadnego wpisu ewidencji" in capsys.readouterr().out
    assert not list((repo / "biezace").rglob("JPK_EWP_*"))


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="zmienna TZ działa tylko na systemach uniksowych")
def test_jpk_ewp_z_cli_niesie_czas_utc_przy_strefie_warszawskiej(repo, monkeypatch):
    assert _dodaj_przychod(repo, "1", "FV/1") == 0
    # Od 1.01.2026 kolumny 5-7 wpisu są wymagane, a program nie zgaduje kontrahenta.
    assert (
        _uruchom(
            repo, "ryczalt", "przychod", "kontrahent", "--id", "1", "--kraj", "PL", "--identyfikator", NIP_TESTOWY
        )
        == 0
    )
    monkeypatch.setenv("TZ", "Europe/Warsaw")
    time.tzset()
    try:
        przed = datetime.now(UTC).replace(microsecond=0)
        assert _uruchom(repo, "ryczalt", "jpk-ewp", "--od", "2026-01-01", "--do", "2026-12-31") == 0
        po = datetime.now(UTC)
    finally:
        monkeypatch.undo()
        time.tzset()
    plik = next((repo / "biezace").rglob("JPK_EWP_*.xml"))
    tekst = etree.parse(str(plik)).getroot().findtext(f"{{{_NS}}}Naglowek/{{{_NS}}}DataWytworzeniaJPK")
    wytworzono = datetime.strptime(tekst, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert przed <= wytworzono <= po


def test_zla_data_wpisu_daje_zdanie_zamiast_sladu_stosu(repo, capsys):
    assert (
        _uruchom(
            repo,
            "ryczalt",
            "przychod",
            "dodaj",
            "--data",
            "2026-02-30",
            "--kwota",
            "10",
            "--punkt",
            "1",
            "--dowod",
            "FV/1",
        )
        == 1
    )
    assert "nie jest datą w zapisie RRRR-MM-DD" in capsys.readouterr().out


def test_zla_kwota_odmawia_zdaniem_i_nie_zapisuje(repo, capsys):
    assert (
        _uruchom(
            repo,
            "ryczalt",
            "przychod",
            "dodaj",
            "--data",
            "2026-03-01",
            "--kwota",
            "dużo",
            "--punkt",
            "1",
            "--dowod",
            "FV/1",
        )
        == 1
    )
    assert "BŁĄD:" in capsys.readouterr().out
    assert _wiersze_w_bazie(repo) == 0


def test_ewidencja_odmawia_roku_spoza_zakresu(repo, capsys):
    assert _uruchom(repo, "ryczalt", "ewidencja", "--rok", "0") == 1
    assert "poza zakresem 1-9999" in capsys.readouterr().out


def test_jpk_ewp_zla_data_odmawia_bez_pliku(repo, capsys):
    assert _uruchom(repo, "ryczalt", "jpk-ewp", "--od", "2026-01-01", "--do", "31.12.2026") == 1
    assert "nie jest datą w zapisie RRRR-MM-DD" in capsys.readouterr().out
    assert not list((repo / "biezace").rglob("JPK_EWP_*"))


@pytest.mark.parametrize("kwota", ["NaN", "Infinity", "1e30"])
def test_kwota_nieliczbowa_lub_za_duza_odmawia_zdaniem(repo, capsys, kwota):
    argv = ["ryczalt", "przychod", "dodaj", "--data", "2026-03-01", "--kwota", kwota, "--punkt", "1", "--dowod", "FV/1"]
    assert _uruchom(repo, *argv) == 1
    assert "BŁĄD:" in capsys.readouterr().out
    assert _wiersze_w_bazie(repo) == 0


@pytest.mark.parametrize("punkt", ["8"])
def test_punkt_poza_wersja_odmawia_zdaniem_i_nie_zapisuje(repo, capsys, punkt):
    assert _dodaj_przychod(repo, punkt, f"FV/{punkt}") == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "art. 12 ust. 1" in wyjscie
    assert "Wpis nie został zapisany." in wyjscie
    assert _wiersze_w_bazie(repo) == 0


def test_zaliczka_z_cli_pokazuje_ryczalt_z_ewidencji(repo, capsys):
    assert _uruchom(repo, "ryczalt", "przychod", "dodaj", "--data", "2026-03-01", "--kwota", "10000", "--punkt", "2b", "--dowod", "FV/1") == 0
    capsys.readouterr()
    # Bez wpłaty składki nie ma czego odliczyć: 10 000 zł × 12 % = 1 200,00 zł.
    assert _uruchom(repo, "ryczalt", "zaliczka", "--miesiac", "2026-03") == 0
    wyjscie = capsys.readouterr().out
    assert "Zaliczka ryczałtu (art. 21 ust. 1): 1200,00 zł" in wyjscie
    assert "Odliczenie 50 % składki zdrowotnej (art. 11 ust. 1a): " in wyjscie


def test_zaliczka_z_cli_czyta_udzial_odliczenia_z_rejestru(repo, capsys, monkeypatch):
    """Procent w wydruku idzie z rejestru: zmieniony wpis zmienia tekst, a nie tylko kwotę."""
    from dataclasses import replace

    from eliczydlo.podatki import rejestr_regul

    zmienione = tuple(
        replace(r, wartosc=Decimal("0.4")) if r.klucz == rejestr_regul.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)
    assert _uruchom(repo, "ryczalt", "przychod", "dodaj", "--data", "2026-03-01", "--kwota", "10000", "--punkt", "2b", "--dowod", "FV/1") == 0
    capsys.readouterr()
    assert _uruchom(repo, "ryczalt", "zaliczka", "--miesiac", "2026-03") == 0
    assert "Odliczenie 40 % składki zdrowotnej (art. 11 ust. 1a): " in capsys.readouterr().out


def test_zdrowotna_miesieczna_z_cli_liczy_od_przychodu_narastajaco(repo, capsys):
    assert _uruchom(repo, "ryczalt", "przychod", "dodaj", "--data", "2026-07-01", "--kwota", "80000", "--punkt", "2b", "--dowod", "FV/7") == 0
    capsys.readouterr()
    # 80 000 zł narastająco to przedział 100 % przeciętnego wynagrodzenia: 830,58 zł.
    assert _uruchom(repo, "ryczalt", "zdrowotna", "--miesiac", "2026-07") == 0
    wyjscie = capsys.readouterr().out
    assert "Składka zdrowotna za 2026-07: 830,58 zł" in wyjscie


def test_zdrowotna_z_cli_za_miesiac_zawieszony_w_calosci_pokazuje_powod(repo, capsys):
    assert _uruchom(repo, "ryczalt", "przychod", "dodaj", "--data", "2026-07-01", "--kwota", "80000", "--punkt", "2b", "--dowod", "FV/7") == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute(
            "INSERT INTO okres_zawieszenia (od, do, podstawa, rejestr) VALUES ('2026-07-01', '2026-07-31', 'test', 'ceidg')"
        )
        conn.commit()
    finally:
        conn.close()
    capsys.readouterr()
    assert _uruchom(repo, "ryczalt", "zdrowotna", "--miesiac", "2026-07") == 0
    wyjscie = capsys.readouterr().out
    assert "Składka zdrowotna za 2026-07: 0,00 zł" in wyjscie
    assert "działalność zawieszona cały miesiąc" in wyjscie


def test_zdrowotna_roczna_z_cli_odmawia_2027_zdaniem(repo, capsys):
    assert _uruchom(repo, "ryczalt", "zdrowotna-roczna", "--rok", "2027", "--miesiace", "12") == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "przeciętnego wynagrodzenia" in wyjscie


def test_zdrowotna_roczna_z_cli_odmawia_miesiace_spoza_zakresu(repo, capsys):
    assert _uruchom(repo, "ryczalt", "zdrowotna-roczna", "--rok", "2026", "--miesiace", "13") == 1
    assert "poza zakresem 1-12" in capsys.readouterr().out


def test_pit28_z_cli_drukuje_sumy_z_ewidencji(repo, capsys):
    assert _uruchom(repo, "ryczalt", "przychod", "dodaj", "--data", "2026-03-01", "--kwota", "10000", "--punkt", "2b", "--dowod", "FV/1") == 0
    capsys.readouterr()
    _zasiej_zus(repo)
    # Jedyny przychód to 10 000 zł × 12 % = 1 200,00 zł zaliczki. Składki społeczne 12 × 1 788,29 zł idą do poz. 98,
    # a składki zdrowotnej nie ma, więc jej odliczenie to zero.
    assert _uruchom(repo, "ryczalt", "pit28", "--rok", "2026") == 0
    wyjscie = capsys.readouterr().out
    assert "PIT-28 (ryczałt) za 2026: wydruk z ewidencji, nie zeznanie." in wyjscie
    assert "Przychód roku: 10000,00 zł" in wyjscie
    assert "suma 12 miesięcy: 1200,00 zł" in wyjscie
    assert "art. 11 ust. 1a): 0,00 zł" in wyjscie
    assert "art. 11 ust. 1): 21459,48 zł" in wyjscie
    assert "Symbol wpłaty zaliczki ryczałtu w mikrorachunku: PPE." in wyjscie


def test_pit28_z_cli_odmawia_bez_wplaty_skladki(repo, capsys):
    _zasiej_zus(repo, pominiete_miesiace=(3,))
    assert _uruchom(repo, "ryczalt", "pit28", "--rok", "2026") == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "2026-03" in wyjscie
    assert "podatki wplata dodaj" in wyjscie


def test_pit28_xml_z_cli_odmawia_roku_bez_wzoru(repo, capsys):
    assert _uruchom(repo, "ryczalt", "pit28", "--rok", "2027", "--xml") == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "Wzór PIT-28(28) obowiązuje za 2026" in wyjscie


def test_pit28_z_cli_odmawia_rok_spoza_zakresu(repo, capsys):
    assert _uruchom(repo, "ryczalt", "pit28", "--rok", "0") == 1
    assert "poza zakresem 1-9999" in capsys.readouterr().out
