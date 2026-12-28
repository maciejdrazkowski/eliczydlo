"""`podatki pit36-ulgi` z wiersza poleceń: ulgi zeznania PIT-36 za rok.

Test od strony właściciela: polecenie przez `main(argv)`, a asercje na wiersz w
`zeznanie_pit36_*` i wpis w `dziennik_zdarzen`, nie na napis w konsoli (reguła 3).
Te same trzy przypadki co w oknie i na stronie.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_cli_parytet_polecenia import _dziennik, _uruchom, _zapytaj, _zbuduj_repo


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _zbuduj_repo(tmp_path)


def test_dziecko_zapisuje_wiersz_i_wpis_w_dzienniku_bez_danych_osoby(repo, capsys):
    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "dziecko",
        "--imie", "Jan", "--nazwisko", "Testowy", "--data-urodzenia", "2015-05-01",
        "--miesiace", "12", "--odlicza", "podatnik",
    ) == 0

    assert [tuple(w) for w in _zapytaj(repo, "SELECT imie, miesiace, odlicza FROM zeznanie_pit36_dziecko")] == [
        ("Jan", 12, "podatnik")
    ]
    wpisy = _dziennik(repo, "ulga_pit36_dodana")
    assert len(wpisy) == 1
    assert wpisy[0]["source"] == "cli"
    assert wpisy[0]["encja"] == "zeznanie_pit36_ulga"
    dane_po = wpisy[0]["dane_po"]
    assert '"rodzaj": "dziecko"' in dane_po and '"rok": "2026"' in dane_po
    assert "Testowy" not in dane_po and "Jan" not in dane_po


def test_flagi_dziecka_sa_w_tabeli_a_nie_w_dzienniku(repo, capsys):
    # Samotne wychowywanie i orzeczenie to dane rodziny i niepełnosprawności dziecka: wiersz je ma, dziennik nie.
    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "dziecko",
        "--imie", "Jan", "--nazwisko", "Testowy", "--data-urodzenia", "2015-05-01",
        "--miesiace", "12", "--odlicza", "podatnik",
        "--samotnie-wychowuje", "tak", "--ma-orzeczenie", "nie",
    ) == 0

    assert [tuple(w) for w in _zapytaj(repo, "SELECT samotnie_wychowuje, ma_orzeczenie FROM zeznanie_pit36_dziecko")] == [
        (1, 0)
    ]
    wpisy = _dziennik(repo, "ulga_pit36_dodana")
    assert len(wpisy) == 1
    dane_po = wpisy[0]["dane_po"]
    assert "samotnie_wychowuje" not in dane_po and "ma_orzeczenie" not in dane_po


def test_ikze_ponad_limit_odmawia_bez_wiersza(repo, capsys):
    """Limit wpłat na IKZE w 2026 to 16 956 zł (art. 26 ust. 1 pkt 2b). 16 000,00 zł + 957,01 zł
    = 16 957,01 zł: druga wpłata odmawia, nie zostaje jej wiersz i nie ma jej w dzienniku."""
    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "ikze",
        "--data", "2026-03-01", "--kwota", "16000,00",
    ) == 0
    capsys.readouterr()

    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "ikze",
        "--data", "2026-09-01", "--kwota", "957,01",
    ) == 1
    assert "16956" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM zeznanie_pit36_ikze_wplata")) == 1
    assert len(_dziennik(repo, "ulga_pit36_dodana")) == 1


def test_usuniecie_wplaty_ikze_kasuje_wiersz_i_zostawia_wpis(repo, capsys):
    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "ikze",
        "--data", "2026-03-01", "--kwota", "16000,00",
    ) == 0
    (numer,) = _zapytaj(repo, "SELECT id FROM zeznanie_pit36_ikze_wplata")[0]

    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "usun", "--rok", "2026", "--rodzaj", "ikze", "--id", str(numer),
    ) == 0

    assert _zapytaj(repo, "SELECT id FROM zeznanie_pit36_ikze_wplata") == []
    wpisy = _dziennik(repo, "ulga_pit36_usunieta")
    assert len(wpisy) == 1
    assert wpisy[0]["encja_id"] == numer
    assert '"kwota": "16000.00"' in wpisy[0]["dane_przed"]


def test_dziecko_bez_odlicza_odmawia_bez_wiersza(repo, capsys):
    """Bez `--odlicza` program nie zgaduje, czyja jest ulga: 100% dla podatnika byłoby zgadnięciem.
    Odmowa idzie przed zapisem, więc tabela dzieci zostaje pusta."""
    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "dziecko",
        "--imie", "Jan", "--nazwisko", "Testowy", "--data-urodzenia", "2015-05-01",
        "--miesiace", "12",
    ) == 1
    assert "--odlicza" in capsys.readouterr().out
    assert [tuple(w) for w in _zapytaj(repo, "SELECT COUNT(*) FROM zeznanie_pit36_dziecko")] == [(0,)]


def test_darowizna_bez_kraju_odmawia_bez_wiersza(repo, capsys):
    """Bez `--kraj` darowizna nie dostaje domyślnego PL, bo trafiłby do P_D4 w XML PIT/O.
    Odmowa idzie przed zapisem, więc tabela darowizn zostaje pusta."""
    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "darowizna",
        "--rodzaj-darowizny", "pozytku", "--nazwa", "Fundacja Testowa", "--identyfikator", "1234567890",
        "--kwota", "100,00",
    ) == 1
    assert "--kraj" in capsys.readouterr().out
    assert [tuple(w) for w in _zapytaj(repo, "SELECT COUNT(*) FROM zeznanie_pit36_darowizna")] == [(0,)]


def test_pelnoletnie_odpowiedz_jest_w_tabeli_a_nie_w_dzienniku(repo, capsys):
    """Odpowiedź o pełnoletnie uczące się dziecko mówi o zasiłku pielęgnacyjnym albo o rencie socjalnej, czyli o
    niepełnosprawności, więc jak `ma_orzeczenie` idzie tylko do tabeli. Ręcznie: wiersz ma wartość 2 (pkt 2)."""
    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "dziecko",
        "--imie", "Jan", "--nazwisko", "Testowy", "--data-urodzenia", "2008-06-10",
        "--miesiace", "12", "--odlicza", "podatnik", "--pelnoletnie-ust6", "pkt2",
    ) == 0

    assert [tuple(w) for w in _zapytaj(repo, "SELECT pelnoletnie_ust6 FROM zeznanie_pit36_dziecko")] == [(2,)]
    dane_po = _dziennik(repo, "ulga_pit36_dodana")[0]["dane_po"]
    assert "pelnoletnie" not in dane_po


def test_pomoc_pelnoletniego_rozroznia_pkt2_i_pkt3(repo, capsys):
    """Pomoc `--pelnoletnie-ust6` mówi, co znaczy pkt 2 (zasiłek albo renta socjalna) i pkt 3 (nauka do 25. roku
    życia, z warunkiem z ust. 4e). Przed poprawką pomoc tego nie mówiła."""
    with pytest.raises(SystemExit):
        _uruchom(repo, "podatki", "pit36-ulgi", "dodaj", "--help")
    # argparse zawija długi tekst pomocy, więc spacje są normalizowane, zanim szukamy fraz.
    pomoc = " ".join(capsys.readouterr().out.split())
    assert "zasiłek" in pomoc and "renta socjalna" in pomoc
    assert "ust. 4e" in pomoc


def test_pokaz_ulg_wypisuje_odpowiedz_o_pelnoletnim(repo, capsys):
    """`pit36-ulgi pokaz` wypisuje przy dziecku odpowiedź o pełnoletnim, także gdy to pkt 3, żeby błędnie wybranego
    wpisu dało się zobaczyć przed złożeniem. Ręcznie: wiersz z pkt 3 ma w wyjściu „pełnoletnie: pkt 3”."""
    assert _uruchom(
        repo, "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "dziecko",
        "--imie", "Jan", "--nazwisko", "Testowy", "--data-urodzenia", "2008-06-10",
        "--miesiace", "12", "--odlicza", "podatnik", "--pelnoletnie-ust6", "pkt3",
    ) == 0
    capsys.readouterr()

    assert _uruchom(repo, "podatki", "pit36-ulgi", "pokaz", "--rok", "2026") == 0
    assert "pełnoletnie: pkt 3" in capsys.readouterr().out
