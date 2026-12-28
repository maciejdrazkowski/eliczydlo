"""Czynności cywilnoprawne JDG z wiersza poleceń (`czynnosci-cywilnoprawne`).

Testy jadą przez `main(argv)`. Kod wyjścia: odmowa kończy się jedynką, a wpis w dzienniku
powstaje tylko przy zielonym przebiegu. Kwoty i terminy jak w `test_uslugi_czynnosci_cywilnoprawne`.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db, dziennik
from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _ustaw_forme(repo: Path, forma: str) -> None:
    konfig = repo / "config.toml"
    tekst = konfig.read_text(encoding="utf-8")
    konfig.write_text(
        tekst.replace('nazwa = "Testowa"\n', f'nazwa = "Testowa"\nforma_prawna = "{forma}"\n', 1),
        encoding="utf-8",
    )


def _ustaw_forme_spolki_cywilnej(repo: Path) -> None:
    _ustaw_forme(repo, "sp_cywilna")


def _liczba_wpisow(repo: Path) -> int:
    baza = repo / "dane" / "k.db"
    if not baza.exists():
        return 0
    conn = db.polacz(baza)
    try:
        return len([w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA])
    finally:
        conn.close()


def test_zakup_3500_wypisuje_pcc_70_zl_i_termin_24_03_2027(repo, capsys):
    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3500",
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "PCC: 70 zł, zapłata do 24.03.2027" in wyjscie
    assert _liczba_wpisow(repo) == 1


def test_zakup_3500_w_spolce_cywilnej_wypisuje_pcc_jak_u_jdg(repo, capsys):
    """Spółka cywilna prowadzi KPiR i płaci PCC od czynności jak JDG: ten sam wynik z wiersza poleceń."""
    _ustaw_forme_spolki_cywilnej(repo)

    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3500",
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "PCC: 70 zł, zapłata do 24.03.2027" in wyjscie
    assert _liczba_wpisow(repo) == 1


def test_zakup_3000_nie_ma_pozycji_podatku(repo, capsys):
    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3000",
    )

    assert kod == 0
    assert "brak do zapłaty" in capsys.readouterr().out


def test_pozyczka_20000_wypisuje_100_zl(repo, capsys):
    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "pozyczka_zaciagnieta",
        "--data", "2027-03-10",
        "--wartosc", "20000",
        "--pozyczkodawca", "inny",
    )

    assert kod == 0
    assert "PCC: 100 zł, zapłata do 24.03.2027" in capsys.readouterr().out


def test_pozyczka_od_osoby_z_i_grupy_konczy_sie_jedynka_bez_wpisu(repo, capsys):
    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "pozyczka_zaciagnieta",
        "--data", "2027-03-10",
        "--wartosc", "20000",
        "--pozyczkodawca", "i_grupa",
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _liczba_wpisow(repo) == 0


def test_pozyczka_wspolnika_w_jdg_konczy_sie_jedynka_bez_wpisu(repo, capsys):
    _ustaw_forme(repo, "jdg")
    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "pozyczka_zaciagnieta",
        "--data", "2027-03-10",
        "--wartosc", "1000",
        "--pozyczkodawca", "wspolnik",
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _liczba_wpisow(repo) == 0


def test_pozyczka_wspolnika_w_spolce_cywilnej_wypisuje_pcc_5_zl(repo, capsys):
    _ustaw_forme_spolki_cywilnej(repo)
    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "pozyczka_zaciagnieta",
        "--data", "2027-03-10",
        "--wartosc", "1000",
        "--pozyczkodawca", "wspolnik",
    )

    assert kod == 0
    assert "PCC: 5 zł, zapłata do 24.03.2027" in capsys.readouterr().out
    assert _liczba_wpisow(repo) == 1


def test_lista_pokazuje_wpisane_czynnosci(repo, capsys):
    _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3500",
    )
    capsys.readouterr()

    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "lista")

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "10.03.2027" in wyjscie
    assert "wartość 3500,00 zł, PCC 70 zł" in wyjscie


def test_lista_nazywa_pozyczke_od_wspolnika(repo, capsys):
    _ustaw_forme_spolki_cywilnej(repo)
    _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "pozyczka_zaciagnieta",
        "--data", "2027-03-10",
        "--wartosc", "1000",
        "--pozyczkodawca", "wspolnik",
    )
    capsys.readouterr()

    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "lista")

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "10.03.2027 pożyczka od wspólnika (zmiana umowy spółki): wartość 1000,00 zł, PCC 5 zł" in wyjscie


def test_wycofanie_z_potwierdzeniem_usuwa_czynnosc_i_zostawia_slad(repo, capsys):
    _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3500",
    )
    numer = uslugi_czynnosci_id(repo)
    capsys.readouterr()

    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "wycofaj", "--id", str(numer), "--potwierdzam")

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Wycofano: zakup rzeczy ruchomych od osoby prywatnej" in wyjscie
    assert "PCC 70 zł" in wyjscie
    assert _liczba_wiersze(repo) == 0
    assert _liczba_wpisow_wycofania(repo) == 1


def test_wycofanie_bez_potwierdzenia_odmawia_i_nie_rusza_wiersza(repo, capsys):
    _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3500",
    )
    numer = uslugi_czynnosci_id(repo)
    capsys.readouterr()

    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "wycofaj", "--id", str(numer))

    assert kod == 1
    assert "--potwierdzam" in capsys.readouterr().out
    assert _liczba_wiersze(repo) == 1


def test_wycofanie_nieistniejacego_numeru_odmawia_bez_wpisu(repo, capsys):
    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "wycofaj", "--id", "999", "--potwierdzam")

    assert kod == 1
    assert "Nie ma czynności o numerze 999" in capsys.readouterr().out
    assert _liczba_wpisow_wycofania(repo) == 0


def test_zapis_z_data_z_przyszlosci_odmawia_przez_cli(repo, capsys, monkeypatch):
    monkeypatch.setattr(uslugi_czynnosci, "dzisiaj", lambda: date(2026, 12, 22))

    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2026-12-23",
        "--wartosc", "3500",
    )

    assert kod == 1
    assert "jest po dniu dzisiejszym" in capsys.readouterr().out
    assert _liczba_wiersze(repo) == 0
    assert _liczba_wpisow(repo) == 0


def uslugi_czynnosci_id(repo: Path) -> int:
    baza = repo / "dane" / "k.db"
    conn = db.polacz(baza)
    try:
        return int(conn.execute("SELECT id FROM czynnosc_cywilnoprawna ORDER BY id").fetchone()[0])
    finally:
        conn.close()


def _liczba_wiersze(repo: Path) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return int(conn.execute("SELECT COUNT(*) FROM czynnosc_cywilnoprawna").fetchone()[0])
    finally:
        conn.close()


def _liczba_wpisow_wycofania(repo: Path) -> int:
    baza = repo / "dane" / "k.db"
    if not baza.exists():
        return 0
    conn = db.polacz(baza)
    try:
        return len([w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA_WYCOFANIA])
    finally:
        conn.close()


def _numer_z_wyjscia(wyjscie: str) -> int:
    """Numer czynności z wyjścia CLI: `nr N:` w linii zapisu albo listy."""
    dopasowanie = re.search(r"nr (\d+):", wyjscie)
    assert dopasowanie, wyjscie
    return int(dopasowanie.group(1))


def _zapisz_zakup_3500(repo: Path, capsys) -> int:
    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3500",
    )
    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    return _numer_z_wyjscia(wyjscie)


def _zaplacono(repo: Path, numer: int):
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return conn.execute("SELECT zaplacono FROM czynnosc_cywilnoprawna WHERE id = ?", (numer,)).fetchone()[0]
    finally:
        conn.close()


def test_zapis_podaje_numer_wpisu(repo, capsys):
    kod = _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3500",
    )
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Wpisano nr " in wyjscie


def test_lista_podaje_numer_i_dzien_zaplaty(repo, capsys):
    numer = _zapisz_zakup_3500(repo, capsys)

    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "lista")
    przed = capsys.readouterr().out
    assert kod == 0
    assert f"nr {numer}: 10.03.2027" in przed
    assert "zapłacono" not in przed

    _uruchom(repo, "czynnosci-cywilnoprawne", "zaplacone", "--id", str(numer), "--data", "2027-03-20")
    capsys.readouterr()
    _uruchom(repo, "czynnosci-cywilnoprawne", "lista")
    assert "zapłacono 20.03.2027" in capsys.readouterr().out


def test_zaplacone_z_numerem_z_listy_zapisuje_dzien_zaplaty(repo, capsys):
    numer = _zapisz_zakup_3500(repo, capsys)
    _uruchom(repo, "czynnosci-cywilnoprawne", "lista")
    numer_z_listy = _numer_z_wyjscia(capsys.readouterr().out)

    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "zaplacone", "--id", str(numer_z_listy), "--data", "2027-03-20")

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert f"Zapisano zapłatę PCC 20.03.2027 za czynność nr {numer}: 70 zł." in wyjscie
    assert _zaplacono(repo, numer) == "2027-03-20"


def test_zaplacone_przed_czynnoscia_odmawia_bez_zapisu(repo, capsys):
    numer = _zapisz_zakup_3500(repo, capsys)

    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "zaplacone", "--id", str(numer), "--data", "2027-03-01")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _zaplacono(repo, numer) is None


def test_zaplacone_zla_data_odmawia_komunikatem_bez_sladu_stosu(repo, capsys):
    numer = _zapisz_zakup_3500(repo, capsys)

    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "zaplacone", "--id", str(numer), "--data", "20.03.2027")

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wyjscie and "RRRR-MM-DD" in wyjscie
    assert _zaplacono(repo, numer) is None


def test_zaplacone_czynnosci_bez_pcc_odmawia(repo, capsys):
    """Pożyczka udzielona przez JDG nie ma PCC: zapłaty nie ma czego oznaczać, więc CLI odmawia i nie zapisuje."""
    _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "pozyczka_udzielona",
        "--data", "2027-03-10",
        "--wartosc", "5000",
    )
    _uruchom(repo, "czynnosci-cywilnoprawne", "lista")
    numer = _numer_z_wyjscia(capsys.readouterr().out)

    kod = _uruchom(repo, "czynnosci-cywilnoprawne", "zaplacone", "--id", str(numer), "--data", "2027-03-20")

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "nie ma PCC do zapłaty" in wyjscie
    assert _zaplacono(repo, numer) is None


def test_zapis_po_terminie_ostrzega_o_minietym_terminie(repo, capsys):
    """Zakup z 10.03.2027 ma termin 24.03.2027; zegar testów stoi na 31.12.2027, więc termin minął."""
    _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3500",
    )

    wyjscie = capsys.readouterr().out
    assert "Termin zapłaty minął 24.03.2027" in wyjscie


def test_zapis_w_terminie_nie_ostrzega(repo, capsys, monkeypatch):
    monkeypatch.setattr(uslugi_czynnosci, "dzisiaj", lambda: date(2027, 3, 15))

    _uruchom(
        repo,
        "czynnosci-cywilnoprawne", "zapisz",
        "--rodzaj", "zakup_od_osoby_prywatnej",
        "--data", "2027-03-10",
        "--wartosc", "3500",
    )

    assert "minął" not in capsys.readouterr().out
