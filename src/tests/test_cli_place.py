"""CLI kartoteki płacowej: `place umowa dodaj|lista|skoryguj|zakoncz` i
`place stopa-wypadkowa dodaj|lista|skoryguj|zakoncz`.

Test od strony właściciela: polecenie przez `main(argv)`, asercja na WIERSZ w bazie
albo wpis w `dziennik_zdarzen`. PESEL idzie wyłącznie przez wejście standardowe i nie
wraca na konsolę ani do dziennika.

Dane fikcyjne: PESEL-e z poprawną sumą kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

from fractions import Fraction

import pytest

from eliczydlo.__main__ import main
from tests.conftest import NIP_TESTOWY
from tests.dane_zgloszenia import argumenty_cli

PESEL_ANNA = "90010100009"  # 1990-01-01, pracownik
PESEL_STUDENTKA = "05261500209"  # 2005-06-15, student do 26 lat (granica 2031-06-15)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "biezace").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa Spółka"\nforma_prawna = "sp_zoo"\n'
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


def _dodaj_umowe(repo, monkeypatch, pesel, *argv):
    # Wybory PIT-2 i art. 31c są wymagane w CLI: testy, które ich nie badają, podają neutralne (`nie`, jeden płatnik).
    monkeypatch.setattr("sys.stdin", io.StringIO(pesel + "\n"))
    return _uruchom(
        repo, "place", "umowa", "dodaj", "--pit2-platnikow", "1", "--wniosek-31c", "nie", *argv
    )


def _osoba_umowy(repo: Path, umowa_id: int) -> int:
    return int(_zapytaj(repo, "SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", umowa_id)[0][0])


def test_umowa_dodaj_zapisuje_wiersz_zakres_i_dziennik(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "tak", "--ppk", "nie_uczestniczy",
    ) == 0
    wiersze = _zapytaj(repo, "SELECT rodzaj, obowiazuje_od, obowiazuje_do, kod_tytulu FROM umowa_placowa")
    assert [tuple(w) for w in wiersze] == [("umowa_o_prace", "2026-01-01", None, "011000")]
    skladki = sorted(w[0] for w in _zapytaj(repo, "SELECT skladka FROM zakres_skladek_umowy"))
    assert skladki == ["chorobowe", "emerytalne", "rentowe", "wypadkowe", "zdrowotne"]
    assert len(_dziennik(repo, "umowa_placowa_zapisana")) == 1
    # PESEL nie wraca na konsolę ani do dziennika.
    assert PESEL_ANNA not in capsys.readouterr().out
    assert all(PESEL_ANNA not in (w["dane_po"] or "") for w in _dziennik(repo, "umowa_placowa_zapisana"))


def test_umowa_dodaj_bez_peselu_na_wejsciu_odmawia_bez_zapisu(repo, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert _uruchom(
        repo, "place", "umowa", "dodaj",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--wniosek-31c", "nie", "--ppk", "nie_uczestniczy",
    ) == 1
    # Odmowa przed otwarciem bazy: plik się nie tworzy, więc nie ma czego zapisywać.
    assert not (repo / "dane" / "k.db").exists()


def test_umowa_dodaj_zly_kod_odmawia_komunikatem(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 1
    assert "nie pasuje do rodzaju" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT COUNT(*) FROM umowa_placowa")[0][0] == 0


def test_student_z_oswiadczeniem_bez_kodu_i_zakresu(repo, monkeypatch):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--do", "2026-06-30", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
        "--oswiadczenie", "student_do_26", "--oswiadczenie-data", "2026-01-01",
    ) == 0
    # Student do 26 lat bez kodu tytułu i bez zakresu: w kartotece nie ma żadnego wiersza składki.
    assert [tuple(w) for w in _zapytaj(repo, "SELECT skladka FROM zakres_skladek_umowy")] == []
    assert [tuple(w) for w in _zapytaj(repo, "SELECT kod_tytulu FROM umowa_placowa")] == [(None,)]


def test_student_bez_daty_konca_odmawia(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
        "--oswiadczenie", "student_do_26", "--oswiadczenie-data", "2026-01-01",
    ) == 1
    assert "przed jego 26. urodzinami" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT COUNT(*) FROM umowa_placowa")[0][0] == 0


def test_umowa_zakoncz_i_lista_przez_cli(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    umowa_id = _zapytaj(repo, "SELECT id FROM umowa_placowa")[0][0]
    assert _uruchom(repo, "place", "umowa", "zakoncz", "--id", str(umowa_id), "--do", "2026-06-30") == 0
    assert _zapytaj(repo, "SELECT obowiazuje_do FROM umowa_placowa")[0][0] == "2026-06-30"
    assert len(_dziennik(repo, "umowa_placowa_zakonczona")) == 1
    capsys.readouterr()
    assert _uruchom(repo, "place", "umowa", "lista") == 0
    wyjscie = capsys.readouterr().out
    # Maska zostawia sześć cyfr daty urodzenia (`900101`) i kropki za resztę: pełny
    # numer nie wychodzi, a maska jest.
    assert PESEL_ANNA not in wyjscie
    assert "900101•••••" in wyjscie


def test_umowa_skoryguj_przez_cli_zmienia_wiersz(repo, monkeypatch):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    umowa_id = _zapytaj(repo, "SELECT id FROM umowa_placowa")[0][0]
    assert _uruchom(
        repo, "place", "umowa", "skoryguj",
        "--id", str(umowa_id), "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1", "--od", "2026-01-01",
        "--do", "2026-06-30", "--kod", "011000", "--kup", "podwyzszone",
        "--pit2", "tak", "--pit2-platnikow", "1", "--ppk", "nie_uczestniczy",
    ) == 0
    assert [tuple(w) for w in _zapytaj(repo, "SELECT kup, pit2, obowiazuje_do FROM umowa_placowa")] == [
        ("podwyzszone", 1, "2026-06-30")
    ]
    assert len(_dziennik(repo, "umowa_placowa_skorygowana")) == 1


def test_umowa_skoryguj_bez_opcji_zostawia_reszte_pol(repo, monkeypatch):
    """Zapis zastępuje całą umowę, więc pole bez opcji bierze obecną wartość, a nie domyślną."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/2",
        "--od", "2026-01-01", "--do", "2026-12-31", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "tak", "--pit2-platnikow", "3", "--ppk", "nie_uczestniczy",
    ) == 0
    sql = "SELECT obowiazuje_do, wymiar_etatu, pit2, pit2_platnikow, kod_tytulu, kup FROM umowa_placowa"
    assert _uruchom(repo, "place", "umowa", "skoryguj", "--id", "1", "--kup", "podwyzszone") == 0
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [("2026-12-31", "1/2", 1, 3, "011000", "podwyzszone")]
    assert _uruchom(repo, "place", "umowa", "skoryguj", "--id", "1", "--do", "trwa") == 0
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [(None, "1/2", 1, 3, "011000", "podwyzszone")]


def test_skoryguj_naleznosc_nieokreslona_przez_cli_czysci_kwote(repo, monkeypatch):
    """Zlecenie z kwotą należności 600,00 w umowie. Korekta bez flag należności zostawia kwotę, a
    `--naleznosc-nieokreslona` zastępuje ją odpowiedzią „nieokreślona”: kod 0 i wiersz z (None, 1).
    Okno i strona wołają tę samą usługę."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy", "--naleznosc", "600,00",
    ) == 0
    sql = "SELECT CAST(naleznosc_umowy AS REAL), naleznosc_nieokreslona FROM umowa_placowa"
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [(600.0, 0)]
    assert _uruchom(repo, "place", "umowa", "skoryguj", "--id", "1", "--kup", "brak") == 0
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [(600.0, 0)]

    assert _uruchom(repo, "place", "umowa", "skoryguj", "--id", "1", "--naleznosc-nieokreslona") == 0
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [(None, 1)]


def test_umowa_skoryguj_nieokreslona_kasuje_stara_kwote_a_bez_flagi_ja_zostawia(repo, monkeypatch):
    """Umowa zlecenia z kwotą 200,00. Flaga `--naleznosc-nieokreslona` mówi, że umowa kwoty nie ma, więc stara
    kwota nie idzie dalej (inaczej usługa odmówiłaby: kwota i „nieokreślona” naraz). Bez flagi kwota zostaje."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy", "--naleznosc", "200,00",
    ) == 0
    sql = "SELECT naleznosc_umowy, naleznosc_nieokreslona, kup FROM umowa_placowa"
    assert _uruchom(repo, "place", "umowa", "skoryguj", "--id", "1", "--kup", "brak") == 0
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [("200.00", 0, "brak")]
    assert _uruchom(repo, "place", "umowa", "skoryguj", "--id", "1", "--naleznosc-nieokreslona") == 0
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [(None, 1, "brak")]


def test_stopa_dodaj_lista_zakoncz_skoryguj_przez_cli(repo, capsys):
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    stopa_id = _zapytaj(repo, "SELECT id FROM stopa_wypadkowa_platnika")[0][0]
    assert _uruchom(repo, "place", "stopa-wypadkowa", "zakoncz", "--id", str(stopa_id), "--do", "2026-06-30") == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "skoryguj",
        "--id", str(stopa_id), "--od", "2026-01-01", "--do", "2026-06-30",
        "--stopa", "1,80", "--podstawa", "informacja ZUS 2026",
    ) == 0
    assert [tuple(w) for w in _zapytaj(repo, "SELECT stopa, obowiazuje_do FROM stopa_wypadkowa_platnika")] == [
        ("1.80", "2026-06-30")
    ]
    assert len(_dziennik(repo, "stopa_wypadkowa_zakonczona")) == 1
    assert len(_dziennik(repo, "stopa_wypadkowa_skorygowana")) == 1
    capsys.readouterr()
    assert _uruchom(repo, "place", "stopa-wypadkowa", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "1.80" in wyjscie and "informacja ZUS 2026" in wyjscie


def test_stopa_skoryguj_bez_do_odmawia_i_nie_kasuje_konca(repo, capsys):
    """Korekta bez `--do` to błąd argumentu, a pusty `--do` odmowa. Wcześniej puste `--do` zapisywało NULL,
    czyli stopę bez końca, bez pytania. Słowo `trwa` zapisuje ten brak końca świadomie."""
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    stopa_id = _zapytaj(repo, "SELECT id FROM stopa_wypadkowa_platnika")[0][0]
    assert _uruchom(repo, "place", "stopa-wypadkowa", "zakoncz", "--id", str(stopa_id), "--do", "2026-06-30") == 0
    capsys.readouterr()
    sql = "SELECT stopa, obowiazuje_do FROM stopa_wypadkowa_platnika"

    with pytest.raises(SystemExit) as blad:
        _uruchom(
            repo, "place", "stopa-wypadkowa", "skoryguj",
            "--id", str(stopa_id), "--od", "2026-01-01",
            "--stopa", "1,80", "--podstawa", "informacja ZUS 2026",
        )
    assert blad.value.code == 2
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [("1.67", "2026-06-30")]

    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "skoryguj",
        "--id", str(stopa_id), "--od", "2026-01-01", "--do", "",
        "--stopa", "1,80", "--podstawa", "informacja ZUS 2026",
    ) == 1
    assert "ODMOWA: Podaj datę końca (RRRR-MM-DD) albo słowo trwa, gdy nie ma końca." in capsys.readouterr().out
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [("1.67", "2026-06-30")]

    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "skoryguj",
        "--id", str(stopa_id), "--od", "2026-01-01", "--do", "trwa",
        "--stopa", "1,80", "--podstawa", "informacja ZUS 2026",
    ) == 0
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [("1.80", None)]


def test_ppk_rezygnacja_zapisuje_date_w_umowie(repo, monkeypatch):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "tak", "--ppk", "nie_uczestniczy", "--ppk-rezygnacja", "2026-06-30",
    ) == 0
    assert [tuple(w) for w in _zapytaj(repo, "SELECT ppk, ppk_rezygnacja FROM umowa_placowa")] == [
        ("nie_uczestniczy", "2026-06-30")
    ]


def test_ppk_rezygnacja_przy_uczestniczy_odmawia_bez_wiersza(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "tak", "--ppk", "uczestniczy", "--ppk-rezygnacja", "2026-06-30",
    ) == 1
    assert "wyłącznie umowy bez uczestnictwa" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT COUNT(*) FROM umowa_placowa")[0][0] == 0


def test_stopa_bez_zrodla_odmawia(repo, capsys):
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67", "--podstawa", "   ",
    ) == 1
    assert "Podaj źródło stopy" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT COUNT(*) FROM stopa_wypadkowa_platnika")[0][0] == 0


def test_lista_plac_utworz_pozycja_zatwierdz_wydruk_przez_cli(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "tak", "--ppk", "nie_uczestniczy",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1",
        "--brutto", "6000,00",
    ) == 0
    assert _uruchom(repo, "place", "lista", "zatwierdz", "--lista", "1") == 0
    # Druga zatwierdzka to odmowa (kod 1), nie cichy sukces.
    assert _uruchom(repo, "place", "lista", "zatwierdz", "--lista", "1") == 1
    assert _uruchom(repo, "place", "lista", "wydruk", "--lista", "1") == 0
    wyjscie = capsys.readouterr().out
    # Kwoty z przepisu (E2a.1, PIT-2): netto i koszt pracodawcy na wydruku.
    assert "4420,43" in wyjscie and "7228,80" in wyjscie
    assert "zatwierdzona" in wyjscie
    assert tuple(_zapytaj(
        repo, "SELECT brutto, netto, koszt_pracodawcy FROM pozycja_listy_plac"
    )[0]) == ("6000.00", "4420.43", "7228.80")
    assert len(_dziennik(repo, "lista_plac_zatwierdzona")) == 1


def test_zlecenie_w_liscie_bez_godzin_odmawia_przez_cli(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy", "--naleznosc", "3000,00",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "3000,00",
    ) == 1
    assert "wymaga liczby godzin" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT COUNT(*) FROM pozycja_listy_plac")[0][0] == 0


def test_zlecenie_bez_kwoty_naleznosci_odmawia_pozycji_z_podaniem_flag(repo, monkeypatch, capsys):
    # Zlecenie bez `--naleznosc` i bez `--naleznosc-nieokreslona`: program nie wybiera stawki ryczałtu ani skali.
    # Odmowa pozycji wskazuje, co wpisać (`place umowa skoryguj`), i nie zapisuje wiersza.
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1",
        "--brutto", "3000,00", "--godziny", "90",
    ) == 1
    wyjscie = capsys.readouterr().out
    assert "nie ma kwoty należności" in wyjscie
    assert "--naleznosc KWOTA" in wyjscie and "--naleznosc-nieokreslona" in wyjscie
    assert _zapytaj(repo, "SELECT COUNT(*) FROM pozycja_listy_plac")[0][0] == 0


def test_zlecenie_w_zbiegu_z_etatem_czyta_podstawe_z_kartoteki_przez_cli(repo, monkeypatch):
    # Zbieg (art. 9 ust. 1a): zlecenie 3000 zł za 90 godz. (33,33 zł za godz. ≥ 31,40 zł z 2026 r.)
    # i podstawa z etatu 4806 zł (minimum 2026) z kartoteki podstaw tej osoby. Zakres tylko
    # zdrowotny: 9 % x 3000 = 270,00 zł. Pozycja nie ma własnego pola podstawy.
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
        "--oswiadczenie", "zbieg_z_etatem", "--oswiadczenie-data", "2026-01-01",
        "--naleznosc", "3000,00",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(_osoba_umowy(repo, 1)),
        "--od", "2026-11", "--kwota", "4806,00",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "3000,00",
        "--godziny", "90",
    ) == 0
    assert tuple(_zapytaj(
        repo,
        "SELECT godziny, emerytalne_ubezpieczonego, zdrowotna FROM pozycja_listy_plac",
    )[0]) == ("90.00", "0.00", "270.00")


def test_zbieg_z_podstawa_ponizej_minimum_odmawia_przez_cli(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
        "--oswiadczenie", "zbieg_z_etatem", "--oswiadczenie-data", "2026-01-01",
        "--naleznosc", "3000,00",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "podatki", "podstawa-etatu", "--ubezpieczony", str(_osoba_umowy(repo, 1)),
        "--od", "2026-11", "--kwota", "4000,00",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "3000,00",
        "--godziny", "90",
    ) == 1
    assert "niższa niż minimalne wynagrodzenie" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT COUNT(*) FROM pozycja_listy_plac")[0][0] == 0


def test_zbieg_bez_podstawy_w_kartotece_odmawia_z_poleceniem_przez_cli(repo, monkeypatch, capsys):
    # Pozycja nie ma pola podstawy z etatu, więc brak wpisu w kartotece to odmowa z poleceniem,
    # które ten wpis dodaje. Flaga `--podstawa-etatu` została usunięta z CLI.
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
        "--oswiadczenie", "zbieg_z_etatem", "--oswiadczenie-data", "2026-01-01",
        "--naleznosc", "3000,00",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "3000,00",
        "--godziny", "90",
    ) == 1
    wyjscie = capsys.readouterr().out
    assert "podatki podstawa-etatu --ubezpieczony 1 --od 2026-11 --kwota KWOTA" in wyjscie
    assert _zapytaj(repo, "SELECT COUNT(*) FROM pozycja_listy_plac")[0][0] == 0
    with pytest.raises(SystemExit):
        _uruchom(
            repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "3000,00",
            "--podstawa-etatu", "4806,00",
        )


def test_dzielo_z_kup_tworcy_bez_skladek_przez_cli(repo, monkeypatch):
    """Umowa o dzieło (art. 13 pkt 8) nie niesie składek ZUS, więc zakres jest pusty i nie ma kodu tytułu."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_dzielo",
        "--od", "2027-01-01", "--kup", "tworca", "--pit2", "nie", "--ppk", "nie_uczestniczy",
        "--dzielo-na-rzecz-pracodawcy", "nie",
    ) == 0
    assert [tuple(w) for w in _zapytaj(repo, "SELECT rodzaj, kup, kod_tytulu FROM umowa_placowa")] == [
        ("umowa_o_dzielo", "tworca", None)
    ]
    assert _zapytaj(repo, "SELECT COUNT(*) FROM zakres_skladek_umowy")[0][0] == 0


def test_dzielo_bez_odpowiedzi_o_pracodawce_odmawia_przez_cli(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_dzielo",
        "--od", "2027-01-01", "--kup", "tworca", "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 1
    assert "na rzecz własnego pracodawcy" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT COUNT(*) FROM umowa_placowa")[0][0] == 0


def test_skoryguj_dzielo_ustawia_odpowiedz_o_pracodawce_przez_cli(repo, monkeypatch):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_dzielo",
        "--od", "2027-01-01", "--kup", "tworca", "--pit2", "nie", "--ppk", "nie_uczestniczy",
        "--dzielo-na-rzecz-pracodawcy", "nie",
    ) == 0
    assert _uruchom(
        repo, "place", "umowa", "skoryguj", "--id", "1", "--rodzaj", "umowa_o_dzielo",
        "--od", "2027-01-01", "--kup", "tworca", "--pit2", "nie", "--ppk", "nie_uczestniczy",
        "--dzielo-na-rzecz-pracodawcy", "tak",
    ) == 0
    assert [tuple(w) for w in _zapytaj(repo, "SELECT dzielo_na_rzecz_pracodawcy FROM umowa_placowa")] == [(1,)]


def test_pit2_platnikow_bez_oswiadczenia_odmawia(repo, monkeypatch, capsys):
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--pit2-platnikow", "2", "--ppk", "nie_uczestniczy",
    ) == 1
    assert "oświadczenia PIT-2" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT COUNT(*) FROM umowa_placowa")[0][0] == 0


def test_skoryguj_pit2_tak_bez_platnikow_odmawia_przed_zapisem(repo, monkeypatch, capsys):
    """Umowa bez PIT-2 ma w zapisie 1 płatnika jako wartość domyślną. Włączenie PIT-2 bez `--pit2-platnikow`
    odmawia tym samym komunikatem co `place umowa dodaj` i nie zmienia wiersza, bo zapis po cichu dawałby 1/12."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    sql = "SELECT pit2, pit2_platnikow FROM umowa_placowa"
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [(0, 1)]

    assert _uruchom(repo, "place", "umowa", "skoryguj", "--id", "1", "--pit2", "tak") == 1
    assert "BŁĄD: przy --pit2 tak podaj --pit2-platnikow 1, 2 albo 3" in capsys.readouterr().out
    assert [tuple(w) for w in _zapytaj(repo, sql)] == [(0, 1)]


def test_pomoc_numeru_umowy_odsyla_do_istniejacego_polecenia(repo, capsys):
    # Pomoc ma wskazywać polecenie, które istnieje: listę umów to `place umowa lista`, a `place umowy` nie ma.
    for argv in (
        ("place", "fep", "ustaw"),
        ("place", "fep", "zakoncz"),
        ("place", "zasilek-zus", "wniosek-wyrownania"),
    ):
        with pytest.raises(SystemExit):
            _uruchom(repo, *argv, "--help")
        wyjscie = " ".join(capsys.readouterr().out.split())
        assert "place umowa lista" in wyjscie, argv
        assert "place umowy" not in wyjscie, argv


def test_natura_samochod_i_autorskie_na_pozycji_przez_cli(repo, monkeypatch, capsys):
    """Natura 300 zł i samochód do 60 kW przez 10 dni (250 × 10 / 30 = 83,33), udział autorski 1000 zł."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "tworca",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "6000,00",
        "--natura", "300,00", "--samochod", "do_60kw", "--samochod-dni", "10", "--autorskie", "1000,00",
    ) == 0
    natura, autorskie = _zapytaj(repo, "SELECT natura, kup_autorski FROM pozycja_listy_plac")[0]
    assert natura == "383.33"
    # Ręcznie: składki E + R + C od brutto 6000 = 6000 × (9,76 % + 1,5 % + 2,45 %) = 822,60. Część autorska 1000 niesie
    # 822,60 × 1000 / 6000 = 137,10 składek, więc KUP twórcy 50 % z (1000 − 137,10) = 431,45. Od całego brutto byłoby 3000,00.
    assert autorskie == "431.45"
def test_zlecenie_ponizej_minimalnej_stawki_godzinowej_odmawia_przez_cli(repo, monkeypatch, capsys):
    # 3000 zł / 100 godz. = 30,00 zł < 31,40 zł (minimalna stawka godzinowa 2026, art. 8a ust. 1).
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy", "--naleznosc", "3000,00",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "3000,00",
        "--godziny", "100",
    ) == 1
    wyjscie = capsys.readouterr().out
    assert "30,00 zł" in wyjscie and "31,40 zł" in wyjscie
    assert _zapytaj(repo, "SELECT COUNT(*) FROM pozycja_listy_plac")[0][0] == 0


def test_zatrudnienie_od_15_dnia_przez_cli_liczy_minimum_proporcjonalne(repo, monkeypatch, capsys):
    """Pracownik od 15 listopada 2026: 88 z 160 godzin listopada daje minimum 2643,30 zł (4806 × 88/160).
    Wynagrodzenie 2600 zł odmawia z kwotą minimum, 2650 zł przechodzi, a dni zapisują się w pozycji."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-11-15", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "2600,00",
        "--dni-przepracowane", "16",
    ) == 1
    assert "2643,30 zł" in capsys.readouterr().out
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "2650,00",
        "--dni-przepracowane", "16",
    ) == 0
    assert _zapytaj(repo, "SELECT dni_przepracowane FROM pozycja_listy_plac")[0][0] == 16
    assert _zapytaj(repo, "SELECT COUNT(*) FROM pozycja_listy_plac")[0][0] == 1


def test_status_osoby_przez_cli_zapisuje_karte(repo, monkeypatch, capsys):
    """`place osoba status` ustawia prawo do renty i stopień z orzeczenia na karcie osoby z umową."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_ANNA + "\n"))
    assert _uruchom(
        repo, "place", "osoba", "status",
        "--prawo", "renta", "--stopien", "1", "--od", "2026-01-01",
    ) == 0
    assert "Zapisano status osoby" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony")[0][:] == ("2", "1")


def test_dane_osoby_przez_cli_zapisuja_nazwisko_rodowe_i_obywatelstwo(repo, monkeypatch, capsys):
    """`place osoba dane` wpisuje nazwisko rodowe i obywatelstwo na karcie osoby z umową; pusta wartość to odmowa."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_ANNA + "\n"))
    assert _uruchom(repo, "place", "osoba", "dane", *argumenty_cli()) == 0
    assert "Zapisano dane do zgłoszenia ZUA i ZZA" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT nazwisko_rodowe, obywatelstwo FROM ubezpieczony")[0][:] == ("Testowa", "polskie")
    assert _zapytaj(
        repo, "SELECT kod_zawodu, kod_oddzialu_nfz, zameldowanie_kod FROM ubezpieczony"
    )[0][:] == ("214301", "07R", "00001")

    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_ANNA + "\n"))
    assert _uruchom(
        repo, "place", "osoba", "dane",
        "--nazwisko-rodowe", " ", "--obywatelstwo", "polskie",
    ) == 1
    assert "ODMOWA" in capsys.readouterr().out

    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_ANNA + "\n"))
    # Pominięte pole zostaje z kartoteki, więc brak kodu zawodu wpisuje się jawnie jako pusty tekst (wyczyszczenie).
    assert _uruchom(repo, "place", "osoba", "dane", *argumenty_cli(bez=("kod_zawodu",)), "--kod-zawodu", "") == 1
    wyjscie = capsys.readouterr().out
    assert "Brak: Kod wykonywanego zawodu" in wyjscie
    assert "place osoba dane" in wyjscie


def test_kod_nfz_przez_cli_odmawia_kodu_spoza_listy_bez_zapisu(repo, monkeypatch, capsys):
    """Kod oddziału NFZ to 01R–16R. Dawny kod trzycyfrowy (101) odmawia z nazwą pola, zanim powstanie wpis.
    Poprawny kod w tym samym wywołaniu zapisuje się (argparse: ostatnia wartość opcji wygrywa)."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_ANNA + "\n"))
    assert _uruchom(repo, "place", "osoba", "dane", *argumenty_cli(), "--kod-oddzialu-nfz", "101") == 1
    wyjscie = capsys.readouterr().out
    assert "ODMOWA" in wyjscie
    assert "Kod oddziału NFZ '101'" in wyjscie
    assert _zapytaj(repo, "SELECT kod_oddzialu_nfz FROM ubezpieczony")[0][0] is None

    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_ANNA + "\n"))
    assert _uruchom(repo, "place", "osoba", "dane", *argumenty_cli(), "--kod-oddzialu-nfz", "16R") == 0
    assert _zapytaj(repo, "SELECT kod_oddzialu_nfz FROM ubezpieczony")[0][0] == "16R"


def test_potwierdzenie_ciaglosci_iwa_przez_cli(repo, capsys):
    """`place iwa potwierdz` zapisuje rok; drugie potwierdzenie tego roku to odmowa z kodem 1."""
    assert _uruchom(repo, "place", "iwa", "potwierdz", "--rok", "2027") == 0
    assert "Potwierdzono ciągłość" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT rok FROM iwa_ciaglosc_zgloszenia")[0][0] == 2027
    assert _uruchom(repo, "place", "iwa", "potwierdz", "--rok", "2027") == 1
    assert "już potwierdzona" in capsys.readouterr().out


def test_lista_stop_przy_dziewieciu_bez_wpisu_podaje_stope_z_rozporzadzenia(repo, monkeypatch, capsys):
    """Przy do dziewięciu ubezpieczonych `place stopa-wypadkowa lista` nie pisze „Brak wpisanej stopy”,
    podaje 1,67 % z rozporządzenia i zakres stopy z rejestru, tak jak okno i strona."""
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka,
        "liczba_ubezpieczonych_do_stopy",
        lambda conn, dzien, *, dolicz_wlasciciela: Fraction(9 + dolicz_wlasciciela),
    )
    assert _uruchom(repo, "place", "stopa-wypadkowa", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "1,67 %" in wyjscie
    assert "Brak wpisanej stopy" not in wyjscie
    assert "od 0,40 do 8,12 %" in wyjscie


def test_zwolnienie_art21_152_154_przez_cli_zapisuje_i_kasuje(repo, monkeypatch, capsys):
    """`place umowa zwolnienie`: pkt 152 z rokiem z oświadczenia, odmowa pkt 153 przy trojgu dzieci,
    kasowanie bez `--rodzaj`. Zwolnienie idzie do osobnej tabeli, więc wiersz umowy się nie zmienia."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    umowa_id = _zapytaj(repo, "SELECT id FROM umowa_placowa")[0][0]
    assert _uruchom(
        repo, "place", "umowa", "zwolnienie", "--id", str(umowa_id), "--rodzaj", "powrot_152",
        "--data", "2026-01-05", "--rok-od", "2026",
    ) == 0
    assert [tuple(w) for w in _zapytaj(
        repo, "SELECT rodzaj, data_oswiadczenia, rok_od, dzieci FROM umowa_zwolnienie_art21"
    )] == [("powrot_152", "2026-01-05", 2026, None)]
    assert _uruchom(
        repo, "place", "umowa", "zwolnienie", "--id", str(umowa_id), "--rodzaj", "rodzina_153",
        "--data", "2026-01-05", "--dzieci", "3",
    ) == 1
    assert "co najmniej 4" in capsys.readouterr().out
    assert _uruchom(repo, "place", "umowa", "zwolnienie", "--id", str(umowa_id)) == 1
    assert _uruchom(repo, "place", "umowa", "zwolnienie", "--id", str(umowa_id), "--skasuj") == 0
    assert _zapytaj(repo, "SELECT COUNT(*) FROM umowa_zwolnienie_art21")[0][0] == 0


def test_przekazanie_ppk_listy_przez_cli_odmawia_przed_zatwierdzeniem_i_w_miesiacu_wyplaty(
    repo, monkeypatch, capsys
):
    """Dzień przekazania PPK idzie przez to samo polecenie co okno i strona. Na roboczej liście odmowa,
    przekazanie w miesiącu wypłaty to odmowa (przychód wpadłby do policzonej listy), dzień w miesiącu
    po wypłacie zapisuje się w bazie."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "tak", "--ppk", "uczestniczy",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67", "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-12", "--data-wyplaty", "2026-12-31", "--numer", "12/2026",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "10000,00",
    ) == 0
    assert _uruchom(repo, "place", "lista", "przekazanie-ppk", "--lista", "1", "--data", "2027-01-10") == 1
    assert "nie jest zatwierdzona" in capsys.readouterr().out
    assert _uruchom(repo, "place", "lista", "zatwierdz", "--lista", "1") == 0
    assert _uruchom(repo, "place", "lista", "przekazanie-ppk", "--lista", "1", "--data", "2026-12-20") == 1
    assert "miesiącu wypłaty" in capsys.readouterr().out
    assert _uruchom(repo, "place", "lista", "przekazanie-ppk", "--lista", "1", "--data", "2027-01-10") == 0
    assert _zapytaj(repo, "SELECT data_przekazania_ppk FROM lista_plac")[0][0] == "2027-01-10"


def test_samochod_odplatnosc_na_pozycji_przez_cli_zmniejsza_nature(repo, monkeypatch, capsys):
    """Samochód powyżej 60 kW (400 zł), odpłatność pracownika 150 zł: natura 400 − 150 = 250 zł."""
    from decimal import Decimal

    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_ANNA,
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 0
    assert _uruchom(
        repo, "place", "stopa-wypadkowa", "dodaj",
        "--od", "2026-01-01", "--stopa", "1,67",
        "--podstawa", "art. 28 ust. 1 ustawy wypadkowej",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "utworz",
        "--miesiac", "2026-11", "--data-wyplaty", "2026-12-10", "--numer", "11/2026",
    ) == 0
    assert _uruchom(
        repo, "place", "lista", "pozycja", "--lista", "1", "--umowa", "1", "--brutto", "6000,00",
        "--samochod", "powyzej_60kw", "--samochod-odplatnosc", "150,00",
    ) == 0
    natura = _zapytaj(repo, "SELECT natura FROM pozycja_listy_plac")[0][0]
    assert Decimal(natura) == Decimal("250")


def _pracownicy(repo, monkeypatch, liczba: int) -> None:
    from tests.test_zus_kedu_platnika import _pesel_nr

    for nr in range(1, liczba + 1):
        assert _dodaj_umowe(
            repo, monkeypatch, _pesel_nr(nr),
            "--imie", f"Pracownik{nr}", "--nazwisko", "Testowy", "--rodzaj", "umowa_o_prace",
            "--wymiar-etatu", "1/1", "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
            "--pit2", "nie", "--ppk", "nie_uczestniczy",
        ) == 0


def test_znacznik_przez_cli_zapisuje_wiersz(repo, monkeypatch, capsys):
    """`place znacznik ustaw` zapisuje orzeczenie z oknem i podstawą; wiersz trafia do tabeli i do dziennika."""
    _pracownicy(repo, monkeypatch, 1)
    monkeypatch.setattr("sys.stdin", io.StringIO(_pesel_nr_pierwszego() + "\n"))
    assert _uruchom(
        repo, "place", "znacznik", "ustaw",
        "--stopien", "umiarkowany", "--od", "2026-01-01", "--podstawa", "orzeczenie testowe nr 1",
    ) == 0
    assert "Zapisano znacznik niepełnosprawności" in capsys.readouterr().out
    wiersze = _zapytaj(repo, "SELECT stopien, od, do, podstawa FROM znacznik_niepelnosprawnosci")
    assert [tuple(w) for w in wiersze] == [("umiarkowany", "2026-01-01", None, "orzeczenie testowe nr 1")]
    assert len(_dziennik(repo, "znacznik_niepelnosprawnosci_zapisany")) == 1


def test_znacznik_bez_podstawy_przez_cli_odmawia(repo, monkeypatch, capsys):
    """Znacznik bez podstawy nie trafia do wskaźnika: CLI zwraca kod 2 i nie zapisuje wiersza."""
    _pracownicy(repo, monkeypatch, 1)
    monkeypatch.setattr("sys.stdin", io.StringIO(_pesel_nr_pierwszego() + "\n"))
    assert _uruchom(
        repo, "place", "znacznik", "ustaw",
        "--stopien", "lekki", "--od", "2026-01-01", "--podstawa", "   ",
    ) == 2
    assert "podstawę" in capsys.readouterr().err
    assert _zapytaj(repo, "SELECT COUNT(*) FROM znacznik_niepelnosprawnosci")[0][0] == 0


def test_pfron_zestawienie_przez_cli_30_etatow(repo, monkeypatch, capsys):
    """30 etatów, jeden niepełnosprawny: brakuje 0,8 etatu, wpłata 9317,01 x 40,65 % x 0,8 = 3029,89 zł, zaokrąglona
    do pełnych złotych jak w DEK-I-0 (art. 49 ust. 1 i art. 63 § 1 OP): 3030 zł (grudzień 2026)."""
    _pracownicy(repo, monkeypatch, 30)
    monkeypatch.setattr("sys.stdin", io.StringIO(_pesel_nr_pierwszego() + "\n"))
    assert _uruchom(
        repo, "place", "znacznik", "ustaw",
        "--stopien", "umiarkowany", "--od", "2026-01-01", "--podstawa", "orzeczenie testowe nr 1",
    ) == 0
    capsys.readouterr()
    # Stan 30 sięga progu, więc CLI wymaga liczby etatów wyłączonych; tu nikogo nie wyłączono.
    assert _uruchom(
        repo, "place", "pfron", "zestawienie", "--okres", "2026-12", "--wylaczone-etaty", "0"
    ) == 0
    wyjscie = capsys.readouterr().out
    assert "Brakujące etaty do 6 %: 0.80" in wyjscie
    assert "Kwota wpłaty (DEK-I-0): 3030 zł" in wyjscie
    assert "Zastrzeżenie: program liczy wskaźnik 6 %" in wyjscie


def test_pfron_zestawienie_przez_cli_24_etaty_bez_obowiazku(repo, monkeypatch, capsys):
    _pracownicy(repo, monkeypatch, 24)
    assert _uruchom(repo, "place", "pfron", "zestawienie", "--okres", "2026-12") == 0
    assert "Brak obowiązku wpłaty" in capsys.readouterr().out


def test_zfss_dobrowolny_i_odpis_przez_cli(repo, monkeypatch, capsys):
    """Fundusz na wniosek przy jednym etacie: odpis za 2026 r. to 7848,60 x 37,5 % = 2943,23 zł
    (podstawa wyższa z II półrocza 2025). Fundusz na wniosek poniżej 50 etatów nie ma terminów rat (art. 6 ust. 2a),
    więc program pokazuje kwotę bez dat do 31 maja i 30 września."""
    _pracownicy(repo, monkeypatch, 1)
    assert _uruchom(repo, "place", "zfss", "dobrowolny", "--wlacz") == 0
    assert "włączony" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT dobrowolny FROM zfss_fundusz")[0][0] == 1
    assert _uruchom(repo, "place", "zfss", "zestawienie", "--rok", "2026") == 0
    wyjscie = capsys.readouterr().out
    assert "Odpis razem: 2943.23 zł" in wyjscie
    assert "Do 31 maja" not in wyjscie
    assert "Raty bez terminów ustawowych" in wyjscie


def test_zfss_bez_obowiazku_i_bez_wyboru_brak_odpisu_przez_cli(repo, monkeypatch, capsys):
    _pracownicy(repo, monkeypatch, 1)
    assert _uruchom(repo, "place", "zfss", "zestawienie", "--rok", "2026") == 0
    assert "Brak odpisu" in capsys.readouterr().out


def _pesel_nr_pierwszego() -> str:
    from tests.test_zus_kedu_platnika import _pesel_nr

    return _pesel_nr(1)


def test_ift1r_zestawienie_przez_cli_listuje_wyplaty_roku(repo, monkeypatch, capsys):
    """`place ift1r zestawienie --rok` listuje wypłaty wspólników z roku i nie zgaduje rezydencji."""
    _pracownicy(repo, monkeypatch, 1)
    baza = sqlite3.connect(repo / "dane" / "k.db")
    try:
        baza.execute(
            "INSERT INTO odsetki_wspolnika (wspolnik, kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty) "
            "VALUES ('Jan Nierezydent', 1000000, '2026-03-10', 190000, '2026-03-10')"
        )
        baza.commit()
    finally:
        baza.close()
    capsys.readouterr()
    assert _uruchom(repo, "place", "ift1r", "zestawienie", "--rok", "2026") == 0
    wyjscie = capsys.readouterr().out
    assert "Jan Nierezydent" in wyjscie
    assert "kwota 10000 zł" in wyjscie
    assert "podatek 1900 zł" in wyjscie


def test_rezydencja_nierezydenta_przez_cli_daje_ift1r_z_certyfikatem(repo, monkeypatch, capsys):
    """`place rezydencja ustaw` zapisuje kraj i certyfikat; zestawienie IFT-1R pokazuje wypłatę nierezydenta z
    kwotą 10 000 zł i podatkiem 1 900 zł (19 % z odsetek). Odmowa kraju spoza listy nie zapisuje wiersza."""
    _pracownicy(repo, monkeypatch, 1)
    capsys.readouterr()
    assert _uruchom(repo, "place", "rezydencja", "ustaw", "--odbiorca", "Jan Nierezydent", "--osoba", "fizyczna",
                    "--kraj", "XX") == 1
    assert "ODMOWA" in capsys.readouterr().out
    assert _uruchom(
        repo, "place", "rezydencja", "ustaw", "--odbiorca", "Jan Nierezydent", "--osoba", "fizyczna",
        "--kraj", "DE", "--certyfikat-data", "2026-01-10", "--certyfikat-wazny-do", "2027-01-09",
    ) == 0
    capsys.readouterr()
    # Odsetki idą poleceniem, nie surowym INSERT-em: rezydencja trafia na wiersz wypłaty przy zapisie.
    assert _uruchom(
        repo, "place", "odsetki-wspolnika", "--wspolnik", "Jan Nierezydent", "--kwota", "10000",
        "--wyplata", "2026-03-10",
    ) == 0
    capsys.readouterr()
    assert _uruchom(repo, "place", "ift1r", "zestawienie", "--rok", "2026") == 0
    wyjscie = capsys.readouterr().out
    assert "IFT-1R za 2026 r." in wyjscie
    assert "Jan Nierezydent  kraj DE  kwota 10000 zł  podatek 1900 zł" in wyjscie
    assert "certyfikat od 2026-01-10 do 2027-01-09" in wyjscie
    assert "bez wpisanej rezydencji" not in wyjscie
    assert _uruchom(repo, "place", "rezydencja", "lista") == 0
    assert "Jan Nierezydent  osoba fizyczna  kraj DE" in capsys.readouterr().out


def test_rezydencja_z_numerem_kartoteki_przez_cli(repo, monkeypatch, capsys):
    """`place rezydencja ustaw --ubezpieczony` wiąże wpis z osobą z kartoteki, bo nazwa nie jest jednoznaczna.
    Numer, którego nie ma w kartotece, to odmowa bez zapisu."""
    _pracownicy(repo, monkeypatch, 1)
    capsys.readouterr()
    assert _uruchom(
        repo, "place", "rezydencja", "ustaw", "--odbiorca", "Pracownik1 Testowy", "--osoba", "fizyczna",
        "--kraj", "DE", "--ubezpieczony", "99",
    ) == 1
    assert "ODMOWA" in capsys.readouterr().out
    assert _uruchom(
        repo, "place", "rezydencja", "ustaw", "--odbiorca", "Pracownik1 Testowy", "--osoba", "fizyczna",
        "--kraj", "DE", "--ubezpieczony", "1",
    ) == 0
    assert "powiązana z osobą nr 1" in capsys.readouterr().out
    assert _uruchom(repo, "place", "rezydencja", "lista") == 0
    assert "kartoteka nr 1" in capsys.readouterr().out


def test_znacznik_zamknij_i_usun_przez_cli(repo, monkeypatch, capsys):
    """`place znacznik zamknij` ucina okres (30.06.2026), a `place znacznik usun` usuwa wpis z powodem w dzienniku."""
    _pracownicy(repo, monkeypatch, 1)
    monkeypatch.setattr("sys.stdin", io.StringIO(_pesel_nr_pierwszego() + "\n"))
    assert _uruchom(
        repo, "place", "znacznik", "ustaw",
        "--stopien", "umiarkowany", "--od", "2026-01-01", "--podstawa", "orzeczenie testowe nr 1",
    ) == 0
    capsys.readouterr()
    assert _uruchom(repo, "place", "znacznik", "zamknij", "--id", "1", "--do", "2026-06-30") == 0
    assert "Zamknięto znacznik niepełnosprawności nr 1 (do 2026-06-30)." in capsys.readouterr().out
    assert [tuple(w) for w in _zapytaj(repo, "SELECT do FROM znacznik_niepelnosprawnosci")] == [("2026-06-30",)]
    assert _uruchom(repo, "place", "znacznik", "usun", "--id", "1", "--powod", "pomyłka w dacie") == 0
    assert "Usunięto znacznik niepełnosprawności nr 1." in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT COUNT(*) FROM znacznik_niepelnosprawnosci")[0][0] == 0
    assert len(_dziennik(repo, "znacznik_niepelnosprawnosci_usuniety")) == 1


def test_umowa_dodaj_pit2_tak_bez_liczby_platnikow_odmawia_przed_zapisem(repo, monkeypatch, capsys):
    """Przy PIT-2 tak bez `--pit2-platnikow` program nie wpisuje po cichu 1/12: odmowa przed otwarciem bazy.
    Bez `--wniosek-31c` odmowa jest taka sama (art. 31c nie jest wartością domyślną „nie”)."""
    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_ANNA + "\n"))
    assert _uruchom(
        repo, "place", "umowa", "dodaj",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "tak", "--wniosek-31c", "nie", "--ppk", "nie_uczestniczy",
    ) == 1
    assert "--pit2-platnikow" in capsys.readouterr().out
    assert not (repo / "dane" / "k.db").exists()

    monkeypatch.setattr("sys.stdin", io.StringIO(PESEL_ANNA + "\n"))
    assert _uruchom(
        repo, "place", "umowa", "dodaj",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rodzaj", "umowa_o_prace", "--wymiar-etatu", "1/1",
        "--od", "2026-01-01", "--kod", "011000", "--kup", "podstawowe",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
    ) == 1
    assert "--wniosek-31c" in capsys.readouterr().out
    assert not (repo / "dane" / "k.db").exists()


def test_skoryguj_pusty_kod_czysci_kod_tytulu_przez_cli(repo, monkeypatch):
    """Zlecenie ze zbiegiem z etatem ma kod 041100. Skorygowanie na studenta do 26 lat z `--kod ''` czyści kod:
    student do 26 lat nie podlega ubezpieczeniom, więc kod ma zostać pusty (NULL), a polecenie kończy się kodem 0.
    Umowa studenta musi mieć koniec przed 26. urodzinami (15.06.2031), więc korekta podaje `--do 2026-12-31`;
    bez niego program odmawia zgodnie z regułą zakresu i to nie jest błąd tego testu.
    Przed poprawką pusty napis jest traktowany jak brak flagi, zostaje stary kod 041100 i odmowa „Ta umowa nie ma
    kodu tytułu”, więc asercja kodu wyjścia pada."""
    assert _dodaj_umowe(
        repo, monkeypatch, PESEL_STUDENTKA,
        "--imie", "Ewa", "--nazwisko", "Testowa", "--rodzaj", "umowa_zlecenia",
        "--od", "2026-01-01", "--kod", "041100", "--kup", "procent20",
        "--pit2", "nie", "--ppk", "nie_uczestniczy",
        "--oswiadczenie", "zbieg_z_etatem", "--oswiadczenie-data", "2026-01-01",
        "--naleznosc", "3000,00",
    ) == 0

    assert _uruchom(
        repo, "place", "umowa", "skoryguj", "--id", "1",
        "--oswiadczenie", "student_do_26", "--oswiadczenie-data", "2026-01-01", "--do", "2026-12-31", "--kod", "",
    ) == 0
    assert _zapytaj(repo, "SELECT kod_tytulu FROM umowa_placowa WHERE id = 1")[0][0] is None
