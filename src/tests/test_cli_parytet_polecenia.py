"""Podpolecenia parytetu z oknem.

Test od strony odbiorcy: polecenie uruchomione przez `main(argv)`, tą
samą drogą co właściciel, a asercja idzie na WIERSZ w bazie, wpis w
`dziennik_zdarzen` albo plik na dysku, nie na napis w konsoli (reguła 3).
"""

from __future__ import annotations

import io
import os
import sqlite3
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from tests.conftest import NIP_TESTOWY, zasiej_zbieg_tytulow_w_pliku


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _zbuduj_repo(tmp_path)


def _zbuduj_repo(tmp_path: Path) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "dane").mkdir()
    (tmp_path / "biezace").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n',
        encoding="utf-8",
        newline="\n",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zapytaj(repo: Path, sql: str, *parametry: object) -> list[sqlite3.Row]:
    conn = sqlite3.connect(repo / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, parametry).fetchall()
    finally:
        conn.close()


def _dziennik(repo: Path, operacja: str) -> list[sqlite3.Row]:
    return _zapytaj(
        repo, "SELECT * FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id", operacja
    )


def test_rozliczenie_kontrola_zakoncz_zapisuje_dziennik(repo):
    assert _uruchom(repo, "rozliczenie", "kontrola-zakoncz", "--okres", "2026-01") == 0
    wpisy = _dziennik(repo, "kontrola_miesiaca.zakonczona")
    assert len(wpisy) == 1
    assert '"2026-01"' in wpisy[0]["dane_po"]
    assert wpisy[0]["source"] == "cli"


def test_ubezpieczony_okres_i_ulga_przez_cli(repo, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("87010112349\n"))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rola", "wlasciciel",
    ) == 0
    osoby = _zapytaj(repo, "SELECT id FROM ubezpieczony")
    assert len(osoby) == 1
    # PESEL nie może wyjść na konsolę ani do dziennika.
    assert "87010112349" not in capsys.readouterr().out
    assert all(
        "87010112349" not in (w["dane_po"] or "") for w in _dziennik(repo, "ubezpieczony_zapisany")
    )

    assert _uruchom(
        repo, "podatki", "okres-ubezpieczenia",
        "--ubezpieczony", str(osoby[0]["id"]), "--kod-tytulu", "05 11 00",
        "--od", "2026-01-01", "--zakres", "emerytalne", "zdrowotne",
        "--podstawa-zdrowotnej", "dochod",
    ) == 0
    okresy = _zapytaj(repo, "SELECT id FROM okres_ubezpieczenia")
    assert len(okresy) == 1
    assert len(_dziennik(repo, "okres_ubezpieczenia_zapisany")) == 1

    assert _uruchom(
        repo, "podatki", "ulga-skladkowa",
        "--okres-ubezpieczenia", str(okresy[0]["id"]), "--rodzaj", "maly_zus_plus",
        "--od", "2026-01-01", "--do", "2026-12-31",
        "--podstawa-prawna", "art. 18c ustawy o systemie ubezpieczeń",
    ) == 0
    assert len(_zapytaj(repo, "SELECT id FROM ulga_skladkowa")) == 1


def test_wakacje_skladkowe_przez_cli_tylko_na_caly_miesiac(repo, monkeypatch):
    """Wakacje składkowe (art. 17a) wpisuje właściciel przez CLI na jeden pełny miesiąc:
    zapis od 2 do 31.12 jest odrzucony, zapis 1–31.12 przechodzi."""
    monkeypatch.setattr("sys.stdin", io.StringIO("87010112349\n"))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rola", "wlasciciel",
    ) == 0
    osoby = _zapytaj(repo, "SELECT id FROM ubezpieczony")
    assert _uruchom(
        repo, "podatki", "okres-ubezpieczenia",
        "--ubezpieczony", str(osoby[0]["id"]), "--kod-tytulu", "05 10 00",
        "--od", "2026-01-01", "--zakres", "emerytalne", "rentowe", "chorobowe",
        "wypadkowe", "zdrowotne", "--podstawa-zdrowotnej", "dochod",
    ) == 0
    okresy = _zapytaj(repo, "SELECT id FROM okres_ubezpieczenia")
    wspolne = [
        "podatki", "ulga-skladkowa",
        "--okres-ubezpieczenia", str(okresy[0]["id"]), "--rodzaj", "wakacje_skladkowe",
        "--podstawa-prawna", "art. 17a ustawy o systemie ubezpieczeń społecznych",
    ]
    assert _uruchom(repo, *wspolne, "--od", "2026-12-02", "--do", "2026-12-31") == 1
    assert _zapytaj(repo, "SELECT id FROM ulga_skladkowa") == []
    assert _uruchom(repo, *wspolne, "--od", "2026-12-01", "--do", "2026-12-31") == 0
    assert len(_zapytaj(repo, "SELECT id FROM ulga_skladkowa WHERE rodzaj = 'wakacje_skladkowe'")) == 1


def test_podstawa_etatu_z_polecenia_trafia_do_kartoteki_okien(repo, monkeypatch):
    """Zbieg tytułów (05 10, tylko zdrowotna): podstawa E i R z etatu idzie
    osobnym poleceniem `podatki podstawa-etatu` do kartoteki osoby, a okres
    ubezpieczenia jej nie przyjmuje."""
    monkeypatch.setattr("sys.stdin", io.StringIO("87010112349\n"))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rola", "wlasciciel",
    ) == 0
    osoba = _zapytaj(repo, "SELECT id FROM ubezpieczony")[0]["id"]

    assert _uruchom(
        repo, "podatki", "okres-ubezpieczenia",
        "--ubezpieczony", str(osoba), "--kod-tytulu", "05 10 00",
        "--od", "2026-01-01", "--zakres", "zdrowotne",
        "--podstawa-zdrowotnej", "dochod",
    ) == 0
    assert _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba),
        "--od", "2026-01", "--kwota", "5000",
    ) == 0
    okna = _zapytaj(repo, "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu")
    assert [tuple(w) for w in okna] == [("2026-01", None, "5000.00")]


def test_profil_ubezpieczonego_bez_peselu_odmawia(repo, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rola", "wlasciciel",
    ) == 1
    assert not (repo / "dane" / "k.db").exists()


def test_wydruk_skladki_zapisuje_plik(repo):
    zasiej_zbieg_tytulow_w_pliku(repo / "dane" / "k.db")
    # Wydruk składki liczy formę z profilu; bez niego odmawia (`podatki.brak_profilu`).
    assert _uruchom(
        repo, "podatki", "profil", "zapisz", "--od", "2026-01-01",
        "--forma-opodatkowania", "liniowy", "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna", "--kod-urzedu-skarbowego", "0202",
        "--nazwa-urzedu", "Urząd Skarbowy Testowy", "--adres-urzedu", "ul. Testowa 1, 00-001 Warszawa",
    ) == 0
    assert _uruchom(repo, "podatki", "wydruk-skladki", "--miesiac", "2026-03") == 0
    pliki = list((repo / "biezace").rglob("*-skladka-zdrowotna-podglad.md"))
    assert len(pliki) == 1


def test_ustawienia_firma_zapisuje_config_i_dziennik(repo, capsys):
    przed = (repo / "config.toml").read_bytes()
    assert _uruchom(
        repo, "ustawienia", "firma", "--zmien", "firma.nazwa=Nowa Nazwa", "--od", "2026-02-01"
    ) == 0
    # Program zapisuje plik sam: zmienia się tylko wiersz nazwy, a poprzednia treść zostaje w `.poprzedni`.
    po = (repo / "config.toml").read_bytes()
    assert [w for w in po.splitlines() if w not in przed.splitlines()] == [b'nazwa = "Nowa Nazwa"']
    assert len(po.splitlines()) == len(przed.splitlines())
    assert (repo / "config.toml.poprzedni").read_bytes() == przed
    wpisy = _dziennik(repo, "ustawienia_zapisz_dane_firmy")
    assert len(wpisy) == 1
    assert "Nowa Nazwa" in wpisy[0]["dane_po"]
    assert '"z_wartosci": "Testowa"' in wpisy[0]["dane_po"]
    assert 'Zapisano w ' in capsys.readouterr().out


def test_ustawienia_firma_nieznany_klucz_odmawia(repo):
    assert _uruchom(
        repo, "ustawienia", "firma", "--zmien", "firma.cokolwiek=x", "--od", "2026-02-01"
    ) == 1
    assert not (repo / "dane" / "k.db").exists()


def test_ustawienia_srodowisko_ksef_wymaga_potwierdzenia(repo):
    assert _uruchom(repo, "ustawienia", "srodowisko-ksef", "--na", "prod") == 1
    assert _dziennik(repo, "ksef_zmiana_srodowiska") == []

    assert _uruchom(
        repo, "ustawienia", "srodowisko-ksef", "--na", "prod", "--potwierdzam-srodowisko"
    ) == 0
    wpisy = _dziennik(repo, "ksef_zmiana_srodowiska")
    assert len(wpisy) == 1
    assert '"prod"' in wpisy[0]["dane_po"]
    assert '"test"' in wpisy[0]["dane_przed"]


def _dwa_dokumenty(repo: Path) -> tuple[int, int]:
    for nazwa, tresc in (("a.pdf", b"%PDF a"), ("b.pdf", b"%PDF b")):
        plik = repo / nazwa
        plik.write_bytes(tresc)
        assert _uruchom(
            repo, "dokumenty", "dodaj", str(plik), "--rodzaj", "faktura_zakupu",
            "--numer", "FV 1/2026", "--nip", "5250001009",
        ) == 0
    ids = [int(w["id"]) for w in _zapytaj(repo, "SELECT id FROM dokument ORDER BY id")]
    return ids[0], ids[1]


def test_dokumenty_duplikat_zapisuje_rozstrzygniecie(repo):
    a, b = _dwa_dokumenty(repo)
    assert _uruchom(repo, "dokumenty", "duplikat", "--dokument", str(b), "--duplikat-z", str(a)) == 0
    assert [w["rozstrzygniecie"] for w in _zapytaj(repo, "SELECT * FROM rozstrzygniecie_duplikatu")] == [
        "duplikat"
    ]
    assert len(_dziennik(repo, "duplikat_dokumentu_oznaczony")) == 1
    assert len(_zapytaj(repo, "SELECT id FROM dokument")) == 2


def test_dokumenty_nie_duplikat_zapisuje_rozstrzygniecie(repo):
    a, b = _dwa_dokumenty(repo)
    assert _uruchom(
        repo, "dokumenty", "nie-duplikat", "--dokument", str(a), "--porownany-z", str(b)
    ) == 0
    assert [w["rozstrzygniecie"] for w in _zapytaj(repo, "SELECT * FROM rozstrzygniecie_duplikatu")] == [
        "nie_duplikat"
    ]
    assert len(_dziennik(repo, "duplikat_dokumentu_odrzucony")) == 1


def test_diagnostyka_stan_wypisuje_obszary(repo, capsys):
    assert _uruchom(repo, "diagnostyka", "stan") == 0
    wyjscie = capsys.readouterr().out
    assert "Migracje" in wyjscie
    assert "Zdarzenia z ostatniej doby" in wyjscie


def _remanent_poczatkowy_2026(repo: Path) -> None:
    """Pierwszy wpis księgi 2026 (pozycja 1 z remanentu początkowego), bez którego eksport roku jest pusty."""
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        db.migruj(conn)
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
        conn.commit()
    finally:
        conn.close()


def test_kpir_eksportuj_ksiega_pisze_ten_sam_plik_co_okno(repo):
    _remanent_poczatkowy_2026(repo)
    assert _uruchom(repo, "kpir", "eksportuj", "ksiega", "--rok", "2026") == 0
    assert (repo / "dane" / "eksport" / "kpir-2026.csv").is_file()


def test_kpir_eksportuj_ksiega_pustego_roku_mowi_i_nie_tworzy_pliku(repo, capsys):
    """Rok bez wpisów: komunikat, kod 0 i brak pliku z samym nagłówkiem."""
    _remanent_poczatkowy_2026(repo)
    capsys.readouterr()

    assert _uruchom(repo, "kpir", "eksportuj", "ksiega", "--rok", "2025") == 0

    assert "Brak wpisów w księdze za rok 2025, plik nie powstał" in capsys.readouterr().out
    assert not (repo / "dane" / "eksport" / "kpir-2025.csv").exists()


def test_backup_integralnosc_zapisuje_dziennik(repo):
    assert _uruchom(repo, "backup", "integralnosc") == 0
    wpisy = _dziennik(repo, "backup_sprawdz_integralnosc")
    assert len(wpisy) == 1
    assert '"ok"' in wpisy[0]["dane_po"]


# --- kalendarz publikacji: `monitoring stan` i `monitoring potwierdz` ---------

_ID_ROZPORZADZENIA_2027 = "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2027"


def _slad_kalendarza(repo: Path) -> tuple[list[str], list[str]]:
    """Potwierdzenia i wpisy dziennika przeglądu. `reason`, `source` i
    `command_id` pomijam: zależą od tego, kto wywołał, a porównanie ma dowodzić
    tego samego skutku."""
    potwierdzenia = [
        w["identyfikator"]
        for w in _zapytaj(repo, "SELECT identyfikator FROM monitoring_potwierdzenia ORDER BY id")
    ]
    wpisy = [
        f"{w['operacja']}|{w['encja']}|{w['encja_id']}|{w['dane_po']}"
        for w in _dziennik(repo, "monitoring_potwierdzony")
    ]
    return potwierdzenia, wpisy


def test_monitoring_stan_pokazuje_brak_i_nic_nie_zapisuje(repo, rejestr_do_konca_2027, capsys):
    rejestr_do_konca_2027()
    assert _uruchom(repo, "monitoring", "stan", "--na-dzien", "2027-09-16") == 0
    wyjscie = capsys.readouterr().out
    assert "[brak]" in wyjscie
    assert f"monitoring potwierdz --pozycja {_ID_ROZPORZADZENIA_2027}" in wyjscie
    assert _slad_kalendarza(repo) == ([], [])


def test_monitoring_stan_bez_na_dzien_bierze_dzien_z_zegara_uslugi(
    repo, rejestr_do_konca_2027, monkeypatch, capsys
):
    """Bez `--na-dzien` dzień bierze się z tego samego zegara co potwierdzenie
    (`uslugi.monitoring._dzis`), więc podmiana zegara obejmuje obie komendy."""
    rejestr_do_konca_2027()
    monkeypatch.setattr("eliczydlo.uslugi.monitoring._dzis", lambda: date(2027, 9, 16))
    assert _uruchom(repo, "monitoring", "stan") == 0
    wyjscie = capsys.readouterr().out
    assert "Kalendarz publikacji na dzień 2027-09-16" in wyjscie
    assert "[brak]" in wyjscie


def test_monitoring_potwierdz_zapisuje_slad_w_dzienniku(repo, rejestr_do_konca_2027, monkeypatch):
    rejestr_do_konca_2027()
    monkeypatch.setattr("eliczydlo.uslugi.monitoring._dzis", lambda: date(2027, 9, 16))
    assert _uruchom(repo, "monitoring", "potwierdz", "--pozycja", _ID_ROZPORZADZENIA_2027) == 0
    potwierdzenia, wpisy = _slad_kalendarza(repo)
    assert potwierdzenia == [_ID_ROZPORZADZENIA_2027]
    assert len(wpisy) == 1


def test_monitoring_potwierdz_odmawia_z_kodem_i_bez_zapisu(
    repo, rejestr_do_konca_2027, monkeypatch, capsys
):
    """Rok bez okna nie jest pozycją skrzynki: CLI wypisuje odmowę i zwraca 1,
    zamiast rzucać wyjątek przez `main`."""
    rejestr_do_konca_2027()
    monkeypatch.setattr("eliczydlo.uslugi.monitoring._dzis", lambda: date(2027, 9, 16))
    assert _uruchom(
        repo, "monitoring", "potwierdz", "--pozycja",
        "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2016",
    ) == 1
    assert "BŁĄD (kalendarz publikacji)" in capsys.readouterr().out
    assert _slad_kalendarza(repo) == ([], [])


def test_potwierdzenie_z_cli_i_z_polecenia_zapisuje_ten_sam_slad(
    tmp_path, rejestr_do_konca_2027, monkeypatch
):
    """Parytet: CLI i adapter klienta (`klienci.polecenia.potwierdz_monitoring`,
    także okno i strona) na dwóch bliźnięczych bazach zostawiają ten sam
    wiersz potwierdzenia i ten sam wpis dziennika."""
    from eliczydlo.core import config as core_config
    from eliczydlo.core import db
    from eliczydlo.klienci import polecenia
    from tests.conftest import kontekst_testowy

    rejestr_do_konca_2027()
    monkeypatch.setattr("eliczydlo.uslugi.monitoring._dzis", lambda: date(2027, 9, 16))
    cli = _zbuduj_repo(tmp_path / "cli")
    klient = _zbuduj_repo(tmp_path / "klient")

    assert _uruchom(cli, "monitoring", "potwierdz", "--pozycja", _ID_ROZPORZADZENIA_2027) == 0

    # Baza klienta powstaje i migruje się tym samym poleceniem `stan`.
    assert _uruchom(klient, "monitoring", "stan", "--na-dzien", "2027-09-16") == 0
    cfg = core_config.wczytaj(sciezka_config=klient / "config.toml")
    conn = db.polacz(klient / "dane" / "k.db")
    try:
        polecenia.potwierdz_monitoring(
            cfg, conn, _ID_ROZPORZADZENIA_2027,
            kontekst=kontekst_testowy("potwierdzenie przeglądu kalendarza"),
        )
    finally:
        conn.close()

    potwierdzenia_cli, wpisy_cli = _slad_kalendarza(cli)
    assert potwierdzenia_cli == [_ID_ROZPORZADZENIA_2027]
    assert len(wpisy_cli) == 1
    assert _slad_kalendarza(klient) == (potwierdzenia_cli, wpisy_cli)


def test_potwierdz_brak_wyplat_nie_obiecuje_zlozenia_dra(repo, capsys, monkeypatch):
    """Po potwierdzeniu braku wypłat wydruk mówi o pliku DRA i ePłatniku, a nie o tym, że program
    sam złoży DRA. Usługę potwierdzenia podmieniam na atrapę: test sprawdza tekst polecenia, a nie
    cały układ umowy i listy potrzebny do DRA. Przed poprawką wydruk zawierał „złoży DRA”."""
    from eliczydlo.uslugi import zus as uslugi_zus

    wywolania: list[str] = []
    monkeypatch.setattr(
        uslugi_zus,
        "potwierdz_brak_wyplat",
        lambda cfg, conn, okres, *, kontekst: wywolania.append(okres),
    )

    assert _uruchom(repo, "zus", "potwierdz-brak-wyplat", "--okres", "2026-12") == 0
    assert wywolania == ["2026-12"]
    wyjscie = capsys.readouterr().out
    assert "ePłatnik" in wyjscie
    assert "złoży DRA" not in wyjscie


def test_podstawa_etatu_popraw_z_cli_zmienia_miesiace_i_kwote(repo, monkeypatch, capsys):
    """Uwaga z recenzji 5: `podatki podstawa-etatu-popraw --od --do --kwota` poprawia zakres i kwotę okna. Rachunek:
    okno od 2026-01 bez końca z kwotą 5000 zostaje poprawione na 2026-02..2026-12 z kwotą 5100. W bazie jest
    jedno okno z tym zakresem i kwotą 5100,00; sam miesiąc początku (2026-01) nie zostaje."""
    monkeypatch.setattr("sys.stdin", io.StringIO("87010112349\n"))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rola", "wlasciciel",
    ) == 0
    osoba = _zapytaj(repo, "SELECT id FROM ubezpieczony")[0]["id"]
    assert _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(osoba),
        "--od", "2026-01", "--kwota", "5000",
    ) == 0
    okno = _zapytaj(repo, "SELECT id FROM podstawa_etatu")[0]["id"]
    capsys.readouterr()

    assert _uruchom(
        repo, "podatki", "podstawa-etatu-popraw", "--okno", str(okno),
        "--od", "2026-02", "--do", "2026-12", "--kwota", "5100",
    ) == 0

    okna = _zapytaj(repo, "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu")
    assert [tuple(w) for w in okna] == [("2026-02", "2026-12", "5100.00")]
    assert "Poprawiono podstawę z etatu" in capsys.readouterr().out


def test_okres_usun_jest_w_spisie_podatkow_z_potwierdzeniem_korekty(monkeypatch, capsys):
    """Uwaga z recenzji 15: opis polecenia `okres-usun` w spisie `podatki --help` mówi o wyjątku dla rozliczonych
    miesięcy, a nie o zakazie. argparse zawija wiersze także na myślnikach, więc szerokość terminala ustawiamy
    tak, by opis `okres-usun` był w jednym wierszu i `--potwierdzam-korekte-dra` nie został rozcięty."""
    monkeypatch.setenv("COLUMNS", "400")
    with pytest.raises(SystemExit):
        main(["podatki", "--help"])

    spis = " ".join(capsys.readouterr().out.split())
    assert "okres-usun" in spis
    assert "rozliczone miesiące tylko z --potwierdzam-korekte-dra" in spis


def test_polecenie_wersja_nie_laduje_bibliotek_pdf_i_podpisu():
    """Budowa parsera, także przy `--version`, nie ładuje reportlab, segno ani signxml: każde polecenie startuje
    lekko. Osobny proces, bo w pytestowym procesie inne testy mogły już załadować te biblioteki.
    Na starym kodzie budowa parsera ciągnie `uslugi.ksiegi_dokumenty` i lista nie jest pusta."""
    kod = (
        "import sys\n"
        "from eliczydlo.__main__ import main\n"
        "main(['--version'])\n"
        "print('ZALADOWANE', [m for m in ('reportlab', 'segno', 'signxml') if m in sys.modules])\n"
    )
    srodowisko = {**os.environ, "PYTHONPATH": str(Path(eliczydlo.__file__).resolve().parents[1])}
    wynik = subprocess.run(
        [sys.executable, "-c", kod], capture_output=True, text=True, check=True, env=srodowisko
    )
    assert wynik.stdout.splitlines()[-1] == "ZALADOWANE []"
