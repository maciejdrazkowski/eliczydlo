"""CLI `estonski`: ta sama usługa co okno i strona. Odmowa to `ODMOWA:` i kod wyjścia 1, bez zapisu.

Ścieżka szczęśliwa: oświadczenia, ZAW-RD w terminie, podział z pomniejszeniem PIT na dywidendzie.
"""

from __future__ import annotations

from pathlib import Path

from eliczydlo.__main__ import main
from tests.estonski_pomocnicze import otworz_baze, plik_konfiguracji, spolka_pozostala_do_2025

WARUNKI = (
    "przychody_pasywne_ponizej_50",
    "zatrudnienie_lub_wydatki",
    "wspolnicy_osoby_fizyczne",
    "brak_udzialow_w_innych_podmiotach",
    "brak_sprawozdan_msr",
    "brak_wylaczen_art_28k",
)


def _argv(plik: Path, *reszta: str) -> list[str]:
    return ["--config", str(plik), "estonski", *reszta]


def _status_roku(plik: Path, rok: int, stawka: str = "maly") -> int:
    return main(_argv(plik, "status", "--rok", str(rok), "--stawka", stawka))


def _przygotuj(tmp_path: Path) -> Path:
    plik = plik_konfiguracji(tmp_path)
    conn = otworz_baze(tmp_path)
    try:
        spolka_pozostala_do_2025(conn)
    finally:
        conn.close()
    return plik


def test_oswiadczenia_i_zawiadomienie_zapisuja_ryczalt(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)

    kod = main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", *WARUNKI))
    assert kod == 0, capsys.readouterr().out
    capsys.readouterr()

    kod = main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20",
                     "--stawka", "maly"))

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "Zawiadomienie ZAW-RD zapisane" in wyjscie
    assert "kartoteka CIT: ryczałt" in wyjscie


def test_zawiadomienie_bez_oswiadczen_odmawia_i_nie_zapisuje(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)

    kod = main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20",
                     "--stawka", "maly"))

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert wyjscie.startswith("ODMOWA: Brak oświadczenia o warunkach wejścia")
    conn = otworz_baze(tmp_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM estonski_zawiadomienie").fetchone()[0] == 0
    finally:
        conn.close()


def test_oswiadczenie_tak_i_nie_naraz_odmawia(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)

    kod = main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", "brak_sprawozdan_msr",
                     "--nie", "brak_sprawozdan_msr"))

    assert kod == 1
    assert "podany i jako tak, i jako nie" in capsys.readouterr().out


def test_podstawa_podzialu_i_zestawienie(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)
    main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", *WARUNKI))
    main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20", "--stawka", "maly"))
    assert _status_roku(plik, 2027) == 0
    capsys.readouterr()

    kod = main(_argv(plik, "podstawa", "dodaj", "--rodzaj", "podzielony_zysk", "--data", "2027-06-30",
                     "--kwota", "100000", "--rok-zysku", "2026", "--opis", "Uchwała nr 1/2027"))

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "ryczałt 10000.00 zł" in wyjscie
    assert "wpłata do 31.03.2028" in wyjscie

    kod = main(_argv(plik, "zestawienie", "--rok", "2026"))
    assert kod == 0
    assert "Status stawki za 2026 rok: „maly”" in capsys.readouterr().out


def test_wplata_nadplaty_odmawia(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)
    main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", *WARUNKI))
    main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20", "--stawka", "maly"))
    assert _status_roku(plik, 2027) == 0
    main(_argv(plik, "podstawa", "dodaj", "--rodzaj", "ukryte_zyski", "--data", "2027-03-15",
               "--kwota", "5000", "--opis", "wypłata"))
    capsys.readouterr()

    kod = main(_argv(plik, "podstawa", "zaplac", "--id", "1", "--kwota", "501"))

    assert kod == 1
    assert "przekroczyłyby należny ryczałt" in capsys.readouterr().out


def test_cofniecie_wplaty_odmawia_ponad_wplacone(tmp_path: Path, capsys) -> None:
    # Ukryte zyski 5 000 zł: ryczałt 500 zł. Wpłata 10 zł, cofnięcie 11 zł odmawia, 10 zł przechodzi.
    plik = _przygotuj(tmp_path)
    main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", *WARUNKI))
    main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20", "--stawka", "maly"))
    assert _status_roku(plik, 2027) == 0
    main(_argv(plik, "podstawa", "dodaj", "--rodzaj", "ukryte_zyski", "--data", "2027-03-15",
               "--kwota", "5000", "--opis", "wypłata"))
    assert main(_argv(plik, "podstawa", "zaplac", "--id", "1", "--kwota", "10")) == 0
    capsys.readouterr()

    assert main(_argv(plik, "podstawa", "cofnij-wplate", "--id", "1", "--kwota", "11")) == 1
    assert "Nie cofa się więcej" in capsys.readouterr().out

    assert main(_argv(plik, "podstawa", "cofnij-wplate", "--id", "1", "--kwota", "10")) == 0
    assert "ma zapłacone 0.00 zł z 500.00 zł" in capsys.readouterr().out


def test_cit8e_za_rok_2026_odmawia_z_numerem_wzoru(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)
    main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", *WARUNKI))
    main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20", "--stawka", "maly"))
    capsys.readouterr()

    kod = main(_argv(plik, "cit8e", "--rok", "2026", "--imie", "Jan", "--nazwisko", "Kowalski",
                     "--data-wypelnienia", "2027-02-01"))

    assert kod == 1
    assert "rozpoczętego po 31.12.2026" in capsys.readouterr().out


def test_dywidenda_z_podzialem_pokazuje_pomniejszenie(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)
    main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", *WARUNKI))
    main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20", "--stawka", "maly"))
    assert _status_roku(plik, 2027) == 0
    main(_argv(plik, "podstawa", "dodaj", "--rodzaj", "podzielony_zysk", "--data", "2027-06-30",
               "--kwota", "100000", "--rok-zysku", "2026", "--opis", "Uchwała nr 1/2027"))
    capsys.readouterr()

    kod = main(
        ["--config", str(plik), "place", "dywidenda", "--rodzaj", "dywidenda", "--wspolnik", "Wspólnik Pierwszy",
         "--rok-obrotowy", "2026", "--uchwala", "2027-06-30", "--dzien-dywidendy", "2027-07-01",
         "--kwota", "100000", "--wyplata", "2027-07-15", "--podzial", "1", "--udzial", "100"]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "podatek 19 % 19000 zł, pomniejszony o 9000 zł (art. 30a ust. 19 PIT) do 10000 zł" in wyjscie


def test_podstawa_w_roku_bez_statusu_odmawia(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)
    main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", *WARUNKI))
    main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20", "--stawka", "maly"))
    capsys.readouterr()

    kod = main(_argv(plik, "podstawa", "dodaj", "--rodzaj", "ukryte_zyski", "--data", "2027-03-15",
                     "--kwota", "5000", "--opis", "wypłata"))

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert wyjscie.startswith("ODMOWA: Nie ma statusu stawki ryczałtu za 2027 rok")


def test_zestawienie_wypisuje_oswiadczenia_przy_zawiadomieniu(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)
    main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", *WARUNKI))
    main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20", "--stawka", "maly"))
    capsys.readouterr()

    kod = main(_argv(plik, "zestawienie", "--rok", "2026"))

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "ZAW-RD od 2026-01-01: złożone 2026-01-20." in wyjscie
    for warunek in WARUNKI:
        assert f"  {warunek}: tak" in wyjscie


def test_zestawienie_w_kolejnym_roku_widzi_zawiadomienie_a_przed_nim_nie(tmp_path: Path, capsys) -> None:
    plik = _przygotuj(tmp_path)
    main(_argv(plik, "oswiadczenia", "--od", "2026-01-01", "--tak", *WARUNKI))
    main(_argv(plik, "zawiadomienie", "--od", "2026-01-01", "--data-zlozenia", "2026-01-20", "--stawka", "maly"))
    capsys.readouterr()

    assert main(_argv(plik, "zestawienie", "--rok", "2027")) == 0
    wyjscie = capsys.readouterr().out
    assert "ZAW-RD od 2026-01-01: złożone 2026-01-20." in wyjscie
    assert "Brak zawiadomienia ZAW-RD" not in wyjscie

    assert main(_argv(plik, "zestawienie", "--rok", "2025")) == 0
    assert "Brak zawiadomienia ZAW-RD za 2025 rok." in capsys.readouterr().out
