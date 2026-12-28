"""Polecenia `straty` przez `main(argv)` na prawdziwej bazie: odmowa i sukces
odliczenia, którą widać w wyniku kodu wyjścia i komunikacie (ten sam kod co
okno i strona, bo wszystkie idą przez `uslugi.straty`)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from tests.conftest import NIP_TESTOWY, zasiej_zbieg_tytulow


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n'
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n\n'
        '[podatnik]\nimie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zasiej_rok_2026_z_dochodem(repo: Path, dochod: str) -> None:
    """Rok 2026 z dochodem `dochod` zł: przychód w styczniu, remanenty, zamknięte miesiące."""
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    zasiej_zbieg_tytulow(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    from eliczydlo.kpir import zamkniecie, zamkniecie_roku
    from eliczydlo.kpir import model as model_kpir

    model_kpir.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=D("0"))
    model_kpir.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-01",
        data_zdarzenia=date(2026, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura 1",
        kwota_netto=D(dochod),
        nip_pracodawcow=[],
    )
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=D("0"))
    conn.commit()
    conn.close()


def _dodaj_strate_2025(repo: Path, kwota: str = "100000") -> None:
    assert _uruchom(
        repo, "straty", "dodaj", "--rok-powstania", "2025", "--kwota", kwota, "--odliczono-przed", "0",
        "--jednorazowe-przed-programem", "nie",
    ) == 0


def test_cli_odliczenie_ponad_polowe_odmowa_z_kodem_1_i_przepisem(repo, capsys):
    _zasiej_rok_2026_z_dochodem(repo, "80000.00")
    _dodaj_strate_2025(repo)
    capsys.readouterr()
    kod = _uruchom(repo, "straty", "odlicz", "--strata", "1", "--rok", "2026", "--kwota", "60000")
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wyjscie
    assert "50000,00 zł" in wyjscie
    assert "art. 9 ust. 3" in wyjscie


def test_cli_odliczenie_w_granicy_zapisuje_i_maks_pokazuje_pozostale(repo, capsys):
    _zasiej_rok_2026_z_dochodem(repo, "80000.00")
    _dodaj_strate_2025(repo)
    capsys.readouterr()
    assert _uruchom(repo, "straty", "maks", "--strata", "1", "--rok", "2026") == 0
    assert "50000" in capsys.readouterr().out
    assert _uruchom(repo, "straty", "odlicz", "--strata", "1", "--rok", "2026", "--kwota", "50000") == 0
    capsys.readouterr()
    assert _uruchom(repo, "straty", "lista") == 0
    assert "50000" in capsys.readouterr().out


def test_cli_odliczenie_za_rok_otwarty_w_granicy_zapisuje_sie(repo, capsys):
    """Strata 100 000 zł z 2025 r., rok 2027 bez remanentów i zamkniętych miesięcy (rok otwarty).
    Ręcznie: limit 50 % straty to 50 000 zł (art. 9 ust. 3 pkt 1), więc odliczenie 50 000 zł
    przechodzi, a dochód 2027 roku sprawdzi zeznanie. Przed poprawką `odlicz` wołał
    `odliczone_w_roku` i odmawiał kodem `kpir.rok_niekompletny`, więc zaliczki 2027 nie
    widziały straty."""
    _zasiej_rok_2026_z_dochodem(repo, "80000.00")
    _dodaj_strate_2025(repo)
    capsys.readouterr()

    assert _uruchom(repo, "straty", "odlicz", "--strata", "1", "--rok", "2027", "--kwota", "50000") == 0

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT rok, kwota FROM strata_odliczenie").fetchall() == [(2027, "50000.00")]
    finally:
        conn.close()


def test_cli_odliczenie_za_rok_otwarty_ponad_polowe_nadal_odmowa(repo, capsys):
    """Ten sam rok otwarty: 50 000,01 zł przekracza 50 000,00 zł (50 % z 100 000 zł), więc
    kontrola art. 9 ust. 3 działa też przy niezamkniętym roku."""
    _zasiej_rok_2026_z_dochodem(repo, "80000.00")
    _dodaj_strate_2025(repo)
    capsys.readouterr()

    kod = _uruchom(repo, "straty", "odlicz", "--strata", "1", "--rok", "2027", "--kwota", "50000,01")
    wyjscie = capsys.readouterr().out

    assert kod == 1
    assert "50000,00 zł" in wyjscie
    assert "art. 9 ust. 3" in wyjscie


def test_cli_z_ksiag_roku_dodatniego_dochodu_odmowa(repo, capsys):
    _zasiej_rok_2026_z_dochodem(repo, "80000.00")
    capsys.readouterr()
    kod = _uruchom(
        repo, "straty", "z-ksiag", "--rok-powstania", "2026", "--odliczono-przed", "0",
        "--jednorazowe-przed-programem", "nie",
    )
    assert kod == 1
    assert "nie ma straty" in capsys.readouterr().out


@pytest.mark.parametrize("rok", [date.today().year, 2052])
def test_cli_strata_z_biezacego_albo_przyszlego_roku_odmowa_bez_wpisu(repo, capsys, rok):
    """Strata za rok bieżący albo przyszły nie trafia do listy: zeznanie za ten rok jeszcze nie jest
    złożone, więc program odmawia kodem 1 i nie zapisuje wiersza."""
    assert _uruchom(repo, "straty", "lista") == 0
    przed = capsys.readouterr().out
    kod = _uruchom(
        repo, "straty", "dodaj", "--rok-powstania", str(rok), "--kwota", "100000", "--odliczono-przed", "0",
        "--jednorazowe-przed-programem", "nie",
    )
    assert kod == 1
    capsys.readouterr()
    assert _uruchom(repo, "straty", "lista") == 0
    assert capsys.readouterr().out == przed


def _dodaj_strate(repo: Path, rok: int, kwota: str = "100000") -> None:
    assert _uruchom(
        repo, "straty", "dodaj", "--rok-powstania", str(rok), "--kwota", kwota, "--odliczono-przed", "0",
        "--jednorazowe-przed-programem", "nie",
    ) == 0


def test_cli_maks_drugiej_straty_po_odliczeniu_pierwszej_w_tym_roku(repo, capsys):
    """Straty 100 000 z 2024 i 2025, dochód 2026 = 80 000 zł. Po odliczeniu 50 000 zł z
    straty nr 1 za 2026 druga strata obniży dochód tylko o 80 000 - 50 000 = 30 000 zł
    (art. 9 ust. 3: obniżyć dochód roku, nie poniżej zera). Przed poprawką `maks` liczył
    dochód bez tego odliczenia i pokazywał 50 000 zł, którego `odlicz` potem nie przyjmował."""
    _zasiej_rok_2026_z_dochodem(repo, "80000.00")
    _dodaj_strate(repo, 2024)
    _dodaj_strate(repo, 2025)
    assert _uruchom(repo, "straty", "odlicz", "--strata", "1", "--rok", "2026", "--kwota", "50000") == 0
    capsys.readouterr()

    assert _uruchom(repo, "straty", "maks", "--strata", "2", "--rok", "2026") == 0
    wyjscie = capsys.readouterr().out
    assert "30000,00" in wyjscie
    assert "50000" not in wyjscie

    kod = _uruchom(repo, "straty", "odlicz", "--strata", "2", "--rok", "2026", "--kwota", "30000,01")
    assert kod == 1
    assert "przekraczają dochód roku" in capsys.readouterr().out


def _dodaj_strate_z_jednorazowym(repo: Path, rok: int, przed: str, jednorazowe: str) -> None:
    assert _uruchom(
        repo, "straty", "dodaj", "--rok-powstania", str(rok), "--kwota", "100000",
        "--odliczono-przed", przed, "--jednorazowe-przed-programem", jednorazowe,
    ) == 0


def test_cli_jednorazowe_po_jednorazowym_przed_programem_odmowa_a_do_udzialu_zostaje(repo, capsys):
    """Strata 2022 = 100 000 zł, przed programem odliczono jednorazowo 20 000 zł (odpowiedź „tak”).
    Jednorazowo wolno raz, więc `odlicz --jednorazowe` na 80 000 zł w 2026 odmawia. Odliczenie do
    udziału zostaje: 50 % z 100 000 zł to 50 000 zł, a 20 000 + 50 000 <= 100 000. Przed poprawką
    program nie zna jednorazowego sprzed programu i przyjmował min(5 000 000, 100 000 - 20 000) = 80 000 zł."""
    _dodaj_strate_z_jednorazowym(repo, 2022, "20000", "tak")
    capsys.readouterr()
    kod = _uruchom(repo, "straty", "odlicz", "--strata", "1", "--rok", "2026", "--kwota", "80000", "--jednorazowe")
    assert kod == 1
    assert "art. 9 ust. 3 pkt 2 wykorzystane" in capsys.readouterr().out
    assert _uruchom(repo, "straty", "odlicz", "--strata", "1", "--rok", "2026", "--kwota", "50000") == 0


def test_cli_jednorazowe_przed_programem_nie_blokuje_jednorazowego(repo, capsys):
    """Ta sama strata z odpowiedzią „nie”: jednorazowe 80 000 zł przechodzi, bo
    min(5 000 000, 100 000 - 20 000) = 80 000 zł. Strażnik, że odmowa dotyczy tylko odpowiedzi „tak”."""
    _dodaj_strate_z_jednorazowym(repo, 2022, "20000", "nie")
    capsys.readouterr()
    assert _uruchom(
        repo, "straty", "odlicz", "--strata", "1", "--rok", "2026", "--kwota", "80000", "--jednorazowe"
    ) == 0


def test_cli_odpowiedz_inna_niz_tak_albo_nie_odmowa_bez_zapisu(repo, capsys):
    kod = _uruchom(
        repo, "straty", "dodaj", "--rok-powstania", "2022", "--kwota", "100000",
        "--odliczono-przed", "0", "--jednorazowe-przed-programem", "moze",
    )
    assert kod == 1
    assert "„tak” albo „nie”" in capsys.readouterr().out
    assert _uruchom(repo, "straty", "lista") == 0
    assert "jest pusta" in capsys.readouterr().out


def test_cli_strata_sprzed_migracji_bez_odpowiedzi_nie_zgaduje_jednorazowego(repo, capsys):
    """Wiersz z NULL zamiast odpowiedzi (jak wiersz sprzed migracji 0356; NULL ustawiony tu ręcznie).
    Strata 100 000 zł z 2025, dochód 2026 = 80 000 zł. Bez odpowiedzi program nie wie, czy
    jednorazowe było użyte, więc `maks --jednorazowe` i `odlicz --jednorazowe` odmawiają (kod 1).
    Przed poprawką maks podawał min(5 000 000, 100 000, 80 000) = 80 000 zł."""
    _zasiej_rok_2026_z_dochodem(repo, "80000.00")
    _dodaj_strate_z_jednorazowym(repo, 2025, "0", "nie")
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute("UPDATE strata_z_lat SET jednorazowe_przed_programem = NULL")
        conn.commit()
    finally:
        conn.close()
    capsys.readouterr()

    assert _uruchom(repo, "straty", "maks", "--strata", "1", "--rok", "2026", "--jednorazowe") == 1
    assert "Nie wiadomo" in capsys.readouterr().out
    assert _uruchom(
        repo, "straty", "odlicz", "--strata", "1", "--rok", "2026", "--kwota", "80000", "--jednorazowe"
    ) == 1
    assert "Nie wiadomo" in capsys.readouterr().out
