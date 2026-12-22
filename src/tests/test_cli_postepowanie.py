"""CLI `podatki postepowanie dodaj|zakoncz|doreczenie|lista` (art. 81b Ordynacji).

Skutek sprawdzany w bazie i w dzienniku zdarzeń, nie tylko w tekście wyjścia.
Polecenie woła tę samą usługę co okno i strona (`klienci.polecenia`).
"""

from __future__ import annotations

from pathlib import Path

from tests.test_cli_podatki_profil import _uruchom, _polacz, repo  # noqa: F401  (fixtura profilu JDG)

_DODAJ = (
    "podatki", "postepowanie", "dodaj",
    "--rodzaj", "kontrola",
    "--organ", "Urząd Skarbowy testowy",
    "--podatek", "VAT",
    "--okres-od", "2026-09",
    "--okres-do", "2026-09",
    "--data-wszczecia", "2027-03-01",
)


def _wiersze(repo: Path, zapytanie: str) -> list[tuple]:
    _cfg, conn = _polacz(repo)
    try:
        return conn.execute(zapytanie).fetchall()
    finally:
        conn.close()


def test_dodaj_zapisuje_wiersz_i_slad_w_dzienniku(repo, capsys):  # noqa: F811
    assert _uruchom(repo, *_DODAJ) == 0
    assert "Zapisano kontrolę albo postępowanie nr 1." in capsys.readouterr().out
    assert _wiersze(
        repo,
        "SELECT rodzaj, organ, podatek, okres_od, okres_do, data_wszczecia, data_zakonczenia, decyzja "
        "FROM postepowanie_podatkowe",
    ) == [("kontrola", "Urząd Skarbowy testowy", "VAT", "2026-09", "2026-09", "2027-03-01", None, 0)]
    assert _wiersze(
        repo, "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'postepowanie_podatkowe'"
    ) == [("postepowanie_dodane",)]


def test_zly_format_daty_odmawia_bez_wiersza(repo, capsys):  # noqa: F811
    zle = tuple("01.03.2027" if pole == "2027-03-01" else pole for pole in _DODAJ)
    assert _uruchom(repo, *zle) == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersze(repo, "SELECT COUNT(*) FROM postepowanie_podatkowe") == [(0,)]


def test_decyzja_przy_kontroli_odmawia(repo, capsys):  # noqa: F811
    assert _uruchom(repo, *_DODAJ) == 0
    capsys.readouterr()
    kod = _uruchom(
        repo, "podatki", "postepowanie", "zakoncz",
        "--id", "1", "--data-zakonczenia", "2027-04-30", "--decyzja", "tak",
    )
    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersze(repo, "SELECT data_zakonczenia FROM postepowanie_podatkowe") == [(None,)]


def test_zakoncz_i_lista_pokazuje_zakonczenie(repo, capsys):  # noqa: F811
    assert _uruchom(repo, *_DODAJ) == 0
    capsys.readouterr()
    assert _uruchom(
        repo, "podatki", "postepowanie", "zakoncz",
        "--id", "1", "--data-zakonczenia", "2027-04-30", "--decyzja", "nie",
    ) == 0
    assert "Zakończono wpis nr 1 z dnia 2027-04-30." in capsys.readouterr().out
    assert _wiersze(repo, "SELECT data_zakonczenia, decyzja FROM postepowanie_podatkowe") == [("2027-04-30", 0)]

    assert _uruchom(repo, "podatki", "postepowanie", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "zakończenie 2027-04-30" in wyjscie and "decyzja: nie" in wyjscie


def test_lista_pusta_bez_bledu(repo, capsys):  # noqa: F811
    assert _uruchom(repo, "podatki", "postepowanie", "lista") == 0
    assert capsys.readouterr().out == ""


def test_anuluj_zakonczenie_cofa_zakonczenie_i_zapisuje_powod(repo, capsys):  # noqa: F811
    assert _uruchom(repo, *_DODAJ) == 0
    assert _uruchom(
        repo, "podatki", "postepowanie", "anuluj-zakonczenie", "--id", "1", "--powod", "zły dzień",
    ) == 1
    assert "nie ma zakończenia, więc nie ma czego anulować" in capsys.readouterr().out
    assert _uruchom(
        repo, "podatki", "postepowanie", "zakoncz",
        "--id", "1", "--data-zakonczenia", "2027-04-30", "--decyzja", "nie",
    ) == 0
    capsys.readouterr()
    assert _uruchom(
        repo, "podatki", "postepowanie", "anuluj-zakonczenie", "--id", "1", "--powod", "zły dzień",
    ) == 0
    assert "Anulowano zakończenie wpisu nr 1. Wpis znów trwa." in capsys.readouterr().out
    assert _wiersze(repo, "SELECT data_zakonczenia, decyzja FROM postepowanie_podatkowe") == [(None, 0)]
    assert _wiersze(
        repo, "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'postepowanie_podatkowe' ORDER BY id"
    ) == [("postepowanie_dodane",), ("postepowanie_zakonczone",), ("postepowanie_zakonczenie_anulowane",)]


def test_doreczenie_119g_zapisuje_date_i_slad(repo, capsys):  # noqa: F811
    dodaj_119g = tuple("postepowanie_119g" if pole == "kontrola" else pole for pole in _DODAJ)
    assert _uruchom(repo, *dodaj_119g) == 0
    capsys.readouterr()
    assert _uruchom(
        repo, "podatki", "postepowanie", "doreczenie", "--id", "1", "--data", "2027-03-10",
    ) == 0
    assert "Zapisano doręczenie zawiadomienia dla wpisu nr 1 z dnia 2027-03-10." in capsys.readouterr().out
    assert _wiersze(
        repo, "SELECT rodzaj, data_doreczenia_zawiadomienia FROM postepowanie_podatkowe"
    ) == [("postepowanie_119g", "2027-03-10")]
    assert _wiersze(
        repo, "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'postepowanie_podatkowe' ORDER BY id"
    ) == [("postepowanie_dodane",), ("postepowanie_doreczenie",)]


def test_doreczenie_dla_kontroli_odmawia(repo, capsys):  # noqa: F811
    assert _uruchom(repo, *_DODAJ) == 0
    capsys.readouterr()
    assert _uruchom(
        repo, "podatki", "postepowanie", "doreczenie", "--id", "1", "--data", "2027-03-10",
    ) == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersze(repo, "SELECT data_doreczenia_zawiadomienia FROM postepowanie_podatkowe") == [(None,)]
