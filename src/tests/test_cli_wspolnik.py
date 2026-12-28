"""CLI wspólnika jednoosobowej spółki z o.o.: `podatki wspolnik-okres`, `podatki wspolnik-zamknij`,
`podatki wspolnik-skladka` i `zus zgloszenie-wspolnika`, uruchomione przez `main(argv)`.

Asercje idą na wiersz w `okres_wspolnika`, wpis w `dziennik_zdarzen` i plik w `dane/eksport`, nie tylko
na napis w konsoli. Liczby: składka za marzec 2027 przy fikstury 9 000,00 zł to 810,00 zł (9 % z 100 %);
ZUA od 1.03.2027 ma termin 8.03.2027; ZWUA z ostatnim dniem 30.06.2027 ma termin 7.07.2027.
"""

from __future__ import annotations

import io
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.conftest import NIP_TESTOWY
from tests.dane_zgloszenia import argumenty_cli

PESEL_WLASCICIELA = "75031500005"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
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
    return _zapytaj(repo, "SELECT * FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id", operacja)


def _wlasciciel_z_jdg(repo: Path, monkeypatch) -> None:
    """Właściciel z okresem działalności 05 10 00 od 14.07.2026, jak w gotowej firmie."""
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PESEL_WLASCICIELA}\n"))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Jan", "--nazwisko", "Testowy", "--rola", "wlasciciel",
    ) == 0
    osoba = _zapytaj(repo, "SELECT id FROM ubezpieczony")[0]["id"]
    assert _uruchom(
        repo, "podatki", "okres-ubezpieczenia",
        "--ubezpieczony", str(osoba), "--kod-tytulu", "05 10 00", "--od", "2026-07-14",
        "--zakres", "zdrowotne", "--podstawa-zdrowotnej", "dochod",
    ) == 0


def test_wpis_wspolnika_i_zua_przez_cli(repo, monkeypatch, capsys):
    _wlasciciel_z_jdg(repo, monkeypatch)
    capsys.readouterr()

    assert _uruchom(repo, "podatki", "wspolnik-okres", "--od", "2027-03-01") == 0

    wiersze = _zapytaj(repo, "SELECT obowiazuje_od, obowiazuje_do FROM okres_wspolnika")
    assert [tuple(w) for w in wiersze] == [("2027-03-01", None)]
    assert len(_dziennik(repo, "okres_wspolnika_zapisany")) == 1

    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_WLASCICIELA + "\n"))
    assert _uruchom(repo, "place", "osoba", "dane", *argumenty_cli()) == 0
    capsys.readouterr()

    # Zbieg z JDG bez wybranego tytułu składek: ZUA odmawia z poleceniem i pliku nie zapisuje.
    assert _uruchom(repo, "zus", "zgloszenie-wspolnika", "--rodzaj", "ZUA") == 1
    assert "--tytul-skladek" in capsys.readouterr().out
    assert not (repo / "dane" / "eksport" / "ZUA-wspolnik-2027-03-01-054300.xml").exists()

    assert _uruchom(repo, "podatki", "wspolnik-okres", "--tytul-skladek", "wspolnik") == 0
    assert _uruchom(repo, "podatki", "wspolnik-okres", "--chorobowa", "nie") == 0
    capsys.readouterr()

    assert _uruchom(repo, "zus", "zgloszenie-wspolnika", "--rodzaj", "ZUA") == 0
    plik = repo / "dane" / "eksport" / "ZUA-wspolnik-2027-03-01-054300.xml"
    assert plik.is_file()
    tekst = capsys.readouterr().out
    assert "kod tytułu 05 43 00" in tekst
    assert "termin zgłoszenia: 2027-03-08" in tekst


def test_tytul_skladek_przez_cli_przy_wpisie_i_bez_wpisu(repo, monkeypatch, capsys):
    """`--tytul-skladek` ustawia wybór przy wpisie, a bez `--od` zmienia tytuł w najnowszym okresie."""
    _wlasciciel_z_jdg(repo, monkeypatch)
    capsys.readouterr()
    assert _uruchom(repo, "podatki", "wspolnik-okres", "--od", "2027-03-01") == 0
    assert _uruchom(repo, "podatki", "wspolnik-okres", "--tytul-skladek", "wspolnik") == 0

    assert [tuple(w) for w in _zapytaj(repo, "SELECT tytul_skladek FROM wspolnik_tytul_skladek")] == [("wspolnik",)]
    assert len(_dziennik(repo, "okres_wspolnika_tytul_skladek")) == 1
    assert "Zapisano tytuł składek w okresie wspólnika" in capsys.readouterr().out

    assert _uruchom(repo, "podatki", "wspolnik-zamknij", "--do", "2027-08-31") == 0
    assert _uruchom(repo, "podatki", "wspolnik-okres", "--od", "2027-09-01", "--tytul-skladek", "jdg") == 0
    assert [tuple(w) for w in _zapytaj(repo, "SELECT tytul_skladek FROM wspolnik_tytul_skladek ORDER BY id")] == [
        ("wspolnik",),
        ("jdg",),
    ]


def test_wspolnik_okres_bez_od_i_bez_tytulu_odmawia(repo, monkeypatch, capsys):
    _wlasciciel_z_jdg(repo, monkeypatch)
    capsys.readouterr()
    assert _uruchom(repo, "podatki", "wspolnik-okres") == 1
    assert "podaj --od" in capsys.readouterr().out


def test_skladka_wspolnika_przez_cli_i_brak_okresu(repo, monkeypatch, capsys, przecietne_iv_kw):
    _wlasciciel_z_jdg(repo, monkeypatch)
    przecietne_iv_kw(2027, Decimal("9000"))
    assert _uruchom(repo, "podatki", "wspolnik-okres", "--od", "2027-03-01") == 0
    capsys.readouterr()

    assert _uruchom(repo, "podatki", "wspolnik-skladka", "--miesiac", "2027-03") == 0
    tekst = capsys.readouterr().out
    assert "Składka zdrowotna wspólnika za 2027-03: 810,00 zł" in tekst
    assert "Odrębnie od składki JDG" in tekst

    assert _uruchom(repo, "podatki", "wspolnik-skladka", "--miesiac", "2027-02") == 0
    assert "brak okresu wspólnika" in capsys.readouterr().out


def test_chorobowa_wspolnika_przez_cli_w_najnowszym_okresie(repo, monkeypatch, capsys):
    """C065#10: `podatki wspolnik-okres --chorobowa tak` zapisuje odpowiedź w najnowszym okresie i wpis w dzienniku.
    Odpowiedź z `--od` to błąd, bo ustawia ją istniejący okres."""
    _wlasciciel_z_jdg(repo, monkeypatch)
    assert _uruchom(repo, "podatki", "wspolnik-okres", "--od", "2027-03-01") == 0
    capsys.readouterr()

    assert _uruchom(repo, "podatki", "wspolnik-okres", "--chorobowa", "tak") == 0
    assert _zapytaj(repo, "SELECT chorobowa FROM okres_wspolnika")[0]["chorobowa"] == 1
    assert len(_dziennik(repo, "okres_wspolnika_chorobowa")) == 1
    capsys.readouterr()

    assert _uruchom(repo, "podatki", "wspolnik-okres", "--od", "2027-09-01", "--chorobowa", "nie") == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_zwua_po_zamknieciu_przez_cli(repo, monkeypatch, capsys):
    _wlasciciel_z_jdg(repo, monkeypatch)
    assert _uruchom(repo, "podatki", "wspolnik-okres", "--od", "2027-03-01") == 0
    assert _uruchom(repo, "podatki", "wspolnik-zamknij", "--do", "2027-06-30") == 0
    assert _zapytaj(repo, "SELECT obowiazuje_do FROM okres_wspolnika")[0]["obowiazuje_do"] == "2027-06-30"
    assert len(_dziennik(repo, "okres_wspolnika_zamkniety")) == 1
    capsys.readouterr()

    assert _uruchom(repo, "zus", "zgloszenie-wspolnika", "--rodzaj", "ZWUA", "--przyczyna", "100") == 0
    assert (repo / "dane" / "eksport" / "ZWUA-wspolnik-2027-07-01-054300.xml").is_file()
    assert "termin zgłoszenia: 2027-07-07" in capsys.readouterr().out


def test_wspolnik_popraw_bez_do_odmawia_a_trwa_zapisuje_brak_wykreslenia(repo, monkeypatch, capsys):
    """Poprawka okresu bez `--do` to błąd argumentu, pusty `--do` to odmowa, a `--do trwa` zapisuje okres bez
    wykreślenia. Wcześniej brak `--do` zapisywał NULL po cichu."""
    _wlasciciel_z_jdg(repo, monkeypatch)
    assert _uruchom(repo, "podatki", "wspolnik-okres", "--od", "2027-03-01") == 0
    assert _uruchom(repo, "podatki", "wspolnik-zamknij", "--do", "2027-06-30") == 0
    numer = _zapytaj(repo, "SELECT id FROM okres_wspolnika")[0]["id"]
    capsys.readouterr()
    sql = "SELECT obowiazuje_do FROM okres_wspolnika"

    with pytest.raises(SystemExit) as blad:
        _uruchom(repo, "podatki", "wspolnik-popraw", "--id", str(numer), "--od", "2027-03-01")
    assert blad.value.code == 2
    assert _zapytaj(repo, sql)[0]["obowiazuje_do"] == "2027-06-30"

    assert _uruchom(repo, "podatki", "wspolnik-popraw", "--id", str(numer), "--od", "2027-03-01", "--do", "") == 1
    assert "BŁĄD: Podaj datę końca (RRRR-MM-DD) albo słowo trwa, gdy nie ma końca." in capsys.readouterr().out
    assert _zapytaj(repo, sql)[0]["obowiazuje_do"] == "2027-06-30"

    assert _uruchom(repo, "podatki", "wspolnik-popraw", "--id", str(numer), "--od", "2027-03-01", "--do", "trwa") == 0
    assert _zapytaj(repo, sql)[0]["obowiazuje_do"] is None


def test_wspolnik_bez_jdg_odmawia_przez_cli(repo, monkeypatch, capsys):
    """Kartoteka bez okresu działalności: odmowa z komunikatem i kodem wyjścia 1, bez wiersza w bazie."""
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PESEL_WLASCICIELA}\n"))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Jan", "--nazwisko", "Testowy", "--rola", "wlasciciel",
    ) == 0
    capsys.readouterr()

    assert _uruchom(repo, "podatki", "wspolnik-okres", "--od", "2027-03-01") == 1

    assert "BŁĄD" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT id FROM okres_wspolnika") == []
