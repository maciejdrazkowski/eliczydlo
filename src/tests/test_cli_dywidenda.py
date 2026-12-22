"""CLI dywidendy i pożyczki wspólnika: `place dywidenda`, `place odsetki-wspolnika` i
`place pozyczka-wspolnika` przez `main(argv)`.

Test od strony właściciela: skutek w wierszu bazy i komunikat na wyjściu. Liczby jak w
`test_uslugi_dywidenda`: dywidenda 10 000 zł, wypłata 15.07.2027, PIT 1 900 zł, wpłata do 20.08.2027.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import NIP_TESTOWY, oznacz_podmiot


def _config_spolka(katalog: Path) -> Path:
    (katalog / "dane").mkdir(exist_ok=True)
    plik = katalog / "config.toml"
    plik.write_text(
        "[firma]\n"
        'nazwa = "Testowa Spółka"\n'
        f'nip = "{NIP_TESTOWY}"\n'
        'forma_prawna = "sp_zoo"\n'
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
    conn = db.polacz(katalog / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    return plik


def _argv(plik: Path, *reszta: str) -> list[str]:
    return ["--config", str(plik), "place", *reszta]


def test_cli_dywidenda_zapisuje_wiersz_i_podaje_podatek_i_termin(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    kod = main(
        _argv(
            plik, "dywidenda", "--rodzaj", "dywidenda", "--wspolnik", "Wspólnik Pierwszy",
            "--rok-obrotowy", "2026", "--uchwala", "2027-06-30", "--dzien-dywidendy", "2027-07-01",
            "--kwota", "10000", "--wyplata", "2027-07-15",
        )
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "podatek 19 % 1900 zł" in wyjscie
    assert "wpłata do 20.08.2027" in wyjscie
    assert "PIT-8AR do 31.01.2028" in wyjscie
    assert "UWAGA: Brak ksiąg za rok 2026" in wyjscie
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        wiersze = conn.execute("SELECT pit_grosze, termin_wplaty FROM dywidenda").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(190000, "2027-08-20")]


def test_cli_dywidenda_z_wyplaty_w_czerwcu_2026_podaje_pit8ar_w_dniu_roboczym(tmp_path: Path, capsys) -> None:
    # PIT-8AR za 2026 r. ma datę ustawową 31.01.2027 (niedziela), więc termin to 1.02.2027 (art. 12 § 5 Ordynacji).
    plik = _config_spolka(tmp_path)

    kod = main(
        _argv(
            plik, "dywidenda", "--rodzaj", "dywidenda", "--wspolnik", "Wspólnik Pierwszy",
            "--rok-obrotowy", "2026", "--uchwala", "2026-06-01", "--dzien-dywidendy", "2026-06-02",
            "--kwota", "10000", "--wyplata", "2026-06-15",
        )
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "PIT-8AR do 01.02.2027" in wyjscie


def test_cli_dywidenda_bez_wyplaty_odmawia_i_nic_nie_zapisuje(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    kod = main(
        _argv(
            plik, "dywidenda", "--rodzaj", "dywidenda", "--wspolnik", "Wspólnik Pierwszy",
            "--rok-obrotowy", "2026", "--uchwala", "2027-06-30", "--dzien-dywidendy", "2027-07-01",
            "--kwota", "10000",
        )
    )

    assert kod == 1
    assert "ODMOWA: Brak daty wypłaty" in capsys.readouterr().out
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM dywidenda").fetchone()[0] == 0
    finally:
        conn.close()


def _zapisz_dywidende_10000_zl(plik: Path, capsys) -> None:
    kod = main(
        _argv(
            plik, "dywidenda", "--rodzaj", "dywidenda", "--wspolnik", "Wspólnik Pierwszy",
            "--rok-obrotowy", "2026", "--uchwala", "2027-06-30", "--dzien-dywidendy", "2027-07-01",
            "--kwota", "10000", "--wyplata", "2027-07-15",
        )
    )
    assert kod == 0, capsys.readouterr().out
    capsys.readouterr()


def test_cli_cofnij_dywidende_kasuje_wpis_i_zapisuje_dziennik(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)
    _zapisz_dywidende_10000_zl(plik, capsys)

    kod = main(_argv(plik, "cofnij-dywidende", "--nr", "1"))

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "Cofnięto dywidendę nr 1" in wyjscie
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM dywidenda").fetchone()[0] == 0
        wpisy = conn.execute("SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'dywidenda_cofniecie'").fetchall()
    finally:
        conn.close()
    assert len(wpisy) == 1
    assert '"kwota_grosze": 1000000' in wpisy[0][0]
    assert '"pit_grosze": 190000' in wpisy[0][0]


def test_cli_cofnij_dywidende_w_zlozonym_pit8ar_odmawia_bez_zmiany(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)
    _zapisz_dywidende_10000_zl(plik, capsys)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        zlozenia_model.zapisz(
            conn, kanal="inny", rodzaj="PIT-8AR", okres="2027", zlozono="2028-01-20", status="przyjete"
        )
        conn.commit()
    finally:
        conn.close()

    kod = main(_argv(plik, "cofnij-dywidende", "--nr", "1"))

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "ODMOWA:" in wyjscie
    assert "złożonego PIT-8AR za 2027" in wyjscie
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM dywidenda").fetchone()[0] == 1
    finally:
        conn.close()


def test_cli_cofnij_nieistniejaca_dywidende_odmawia(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    kod = main(_argv(plik, "cofnij-dywidende", "--nr", "9"))

    assert kod == 1
    assert "ODMOWA: Brak dywidendy nr 9." in capsys.readouterr().out


def test_cli_odsetki_wspolnika_19_procent(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    kod = main(
        _argv(
            plik, "odsetki-wspolnika", "--wspolnik", "Wspólnik Pierwszy",
            "--kwota", "5000", "--wyplata", "2027-03-10",
        )
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "podatek 19 % 950.00 zł" in wyjscie
    assert "wpłata do 20.04.2027" in wyjscie


def test_cli_pozyczka_od_wspolnika_zwolniona_bez_pozycji(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    kod = main(
        _argv(
            plik, "pozyczka-wspolnika", "--kierunek", "od_wspolnika", "--wspolnik", "Wspólnik Pierwszy",
            "--data", "2027-03-10", "--kwota", "20000",
        )
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "zapisana (wpis 1)" in wyjscie
    assert "art. 9 pkt 10 lit. i" in wyjscie
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        wiersze = conn.execute("SELECT kierunek, kwota_grosze FROM pozyczka_wspolnika").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("od_wspolnika", 2000000)]


def test_cli_pozyczka_dla_wspolnika_mowi_ze_placi_wspolnik(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    kod = main(
        _argv(
            plik, "pozyczka-wspolnika", "--kierunek", "dla_wspolnika", "--wspolnik", "Wspólnik Pierwszy",
            "--data", "2027-03-10", "--kwota", "50000,50",
        )
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "spółka nie ma pozycji PCC" in wyjscie
    assert "płaci wspólnik (art. 4 pkt 7" in wyjscie


def test_cli_pozyczka_nieznany_kierunek_to_odmowa_bez_zapisu(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    with pytest.raises(SystemExit):
        main(
            _argv(
                plik, "pozyczka-wspolnika", "--kierunek", "kto_wie", "--wspolnik", "Wspólnik Pierwszy",
                "--data", "2027-03-10", "--kwota", "20000",
            )
        )

    assert "invalid choice" in capsys.readouterr().err
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM pozyczka_wspolnika").fetchone()[0] == 0
    finally:
        conn.close()


_POLECENIA_WSPOLNIKA = {
    "dywidenda": [
        "dywidenda", "--rodzaj", "dywidenda", "--wspolnik", "Wspólnik Pierwszy",
        "--rok-obrotowy", "2026", "--uchwala", "2027-06-30", "--dzien-dywidendy", "2027-07-01",
        "--kwota", "10000", "--wyplata", "2027-07-15",
    ],
    "odsetki-wspolnika": [
        "odsetki-wspolnika", "--wspolnik", "Wspólnik Pierwszy", "--kwota", "5000", "--wyplata", "2027-03-10",
    ],
    "pozyczka-wspolnika": [
        "pozyczka-wspolnika", "--kierunek", "od_wspolnika", "--wspolnik", "Wspólnik Pierwszy",
        "--data", "2027-03-10", "--kwota", "20000",
    ],
}


@pytest.mark.parametrize("polecenie", sorted(_POLECENIA_WSPOLNIKA))
def test_cli_wspolnik_u_jdg_to_odmowa_bez_zapisu(dwa_podmioty_jdg_i_spolka, capsys, polecenie) -> None:
    jdg = dwa_podmioty_jdg_i_spolka.jdg

    kod = main(_argv(jdg.plik_config, *_POLECENIA_WSPOLNIKA[polecenie]))

    wyjscie = capsys.readouterr().out
    assert kod == 1, wyjscie
    assert "ODMOWA: Dywidenda, odsetki od pożyczki wspólnika i pożyczka między spółką a wspólnikiem" in wyjscie
    assert "ekran Czynności cywilnoprawne" in wyjscie
    conn = db.polacz(jdg.sciezka_bazy)
    try:
        zapisane = [
            conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]
            for tabela in ("dywidenda", "odsetki_wspolnika", "pozyczka_wspolnika")
        ]
    finally:
        conn.close()
    assert zapisane == [0, 0, 0]
