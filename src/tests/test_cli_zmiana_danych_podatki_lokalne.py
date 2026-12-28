"""Zmiana danych w CEIDG (`podmiot zmiana-danych`) i podatki lokalne (`podatki-lokalne`)
z wiersza poleceń.

Testy jadą przez `main(argv)`. Pilnowany jest kod wyjścia: odmowa kończy się jedynką,
a wpis w dzienniku powstaje tylko przy zielonym przebiegu.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db, dziennik
from eliczydlo.uslugi import zmiana_danych_podmiotu as uslugi_zmiana
from tests.conftest import NIP_TESTOWY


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
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _liczba_wpisow(repo: Path, operacja: str) -> int:
    baza = repo / "dane" / "k.db"
    if not baza.exists():
        return 0
    conn = db.polacz(baza)
    try:
        return len([w for w in dziennik.wpisy(conn) if w["operacja"] == operacja])
    finally:
        conn.close()


def test_pomoc_koniec_mowi_o_ostatnim_przedmiocie_i_roku_sprzedazy(capsys):
    """Pomoc `podatki-lokalne` i `koniec` mówi o sprzedaży ostatniego lokalu albo pojazdu tego rodzaju i podaje oba
    przypadki roku: sprzedaż przed 1 stycznia R daje R, sprzedaż w roku R daje R+1."""
    with pytest.raises(SystemExit) as wyjscie:
        main(["podatki-lokalne", "--help"])
    assert wyjscie.value.code == 0
    pomoc_grupy = " ".join(capsys.readouterr().out.split())
    assert "sprzedaż ostatniego lokalu albo pojazdu tego rodzaju" in pomoc_grupy

    with pytest.raises(SystemExit) as wyjscie:
        main(["podatki-lokalne", "koniec", "--help"])
    assert wyjscie.value.code == 0
    pomoc = " ".join(capsys.readouterr().out.split())
    assert "Sprzedaż przed 1.01.R daje R." in pomoc
    assert "Sprzedaż w roku R daje R+1" in pomoc


def test_stan_wypisuje_zapisane_ustanie(repo, capsys):
    """`podatki-lokalne stan` pokazuje zapisane ustanie obowiązku przed decyzjami, tak jak okno i strona."""
    assert _uruchom(repo, "podatki-lokalne", "koniec", "--podatek", "nieruchomosci", "--od-roku", "2027") == 0
    capsys.readouterr()

    assert _uruchom(repo, "podatki-lokalne", "stan", "--rok", "2026") == 0

    assert "podatek od nieruchomości: obowiązek ustał od 2027 r." in capsys.readouterr().out


def test_zmiana_danych_wpisuje_dzien_i_konczy_sie_zerem(repo, capsys, monkeypatch):
    monkeypatch.setattr(uslugi_zmiana, "_dzis", lambda: date(2027, 3, 4))
    kod = _uruchom(repo, "podmiot", "zmiana-danych", "--data", "2027-03-03")

    assert kod == 0
    assert "Termin 10.03.2027 jest w skrzynce pracy i na pulpicie." in capsys.readouterr().out
    assert _liczba_wpisow(repo, "podmiot.zmiana_danych") == 1


def test_zmiana_danych_ta_sama_data_drugi_raz_konczy_sie_jedynka(repo, capsys):
    _uruchom(repo, "podmiot", "zmiana-danych", "--data", "2027-03-03")
    capsys.readouterr()

    kod = _uruchom(repo, "podmiot", "zmiana-danych", "--data", "2027-03-03")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _liczba_wpisow(repo, "podmiot.zmiana_danych") == 1


def test_zmiana_danych_zla_postac_daty_konczy_sie_jedynka(repo, capsys):
    kod = _uruchom(repo, "podmiot", "zmiana-danych", "--data", "3.03.2027")

    assert kod == 1
    assert "RRRR-MM-DD" in capsys.readouterr().out
    assert _liczba_wpisow(repo, "podmiot.zmiana_danych") == 0


def test_podatki_lokalne_zapisz_wypisuje_raty_i_stan_je_pokazuje(repo, capsys):
    kod = _uruchom(
        repo,
        "podatki-lokalne",
        "zapisz",
        "--rok",
        "2027",
        "--podatek",
        "nieruchomosci",
        "--dokument",
        "decyzja",
        "--rata",
        "15.05.2027;1234,56",
        "--rata",
        "15.09.2027;1234,56",
    )
    wypisano = capsys.readouterr().out

    assert kod == 0
    assert "rata 15.05.2027: 1234,56 zł" in wypisano

    kod_stanu = _uruchom(repo, "podatki-lokalne", "stan", "--rok", "2027")
    stan = capsys.readouterr().out

    assert kod_stanu == 0
    assert "podatek od nieruchomości: decyzja gminy, rok 2027" in stan
    assert "rata 15.09.2027: 1234,56 zł" in stan


def test_podatki_lokalne_w_spolce_cywilnej_zapisuja_sie_jak_u_jdg(repo, capsys):
    """Spółka nieposiadająca osobowości prawnej jest podatnikiem podatków lokalnych (art. 3 ust. 1 i art. 9 ust. 1
    ustawy o podatkach i opłatach lokalnych): wpis z wiersza poleceń przechodzi tak jak u JDG."""
    konfig = repo / "config.toml"
    konfig.write_text(
        konfig.read_text(encoding="utf-8").replace(
            'forma_prawna = "jdg"\n', 'forma_prawna = "sp_cywilna"\n', 1
        ),
        encoding="utf-8",
    )

    kod = _uruchom(
        repo,
        "podatki-lokalne",
        "zapisz",
        "--rok",
        "2027",
        "--podatek",
        "nieruchomosci",
        "--dokument",
        "decyzja",
        "--rata",
        "15.05.2027;1234,56",
    )

    assert kod == 0
    assert "rata 15.05.2027: 1234,56 zł" in capsys.readouterr().out
    assert _liczba_wpisow(repo, "podatek_lokalny.zapisz_decyzje") == 1


def test_podatki_lokalne_zapisz_bez_kwoty_konczy_sie_jedynka_i_nie_zapisuje(repo, capsys):
    kod = _uruchom(
        repo,
        "podatki-lokalne",
        "zapisz",
        "--rok",
        "2027",
        "--podatek",
        "nieruchomosci",
        "--dokument",
        "decyzja",
        "--rata",
        "15.05.2027;0",
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _uruchom(repo, "podatki-lokalne", "stan", "--rok", "2027") == 0
    assert "nie ma wpisanej decyzji" in capsys.readouterr().out

def test_zmiana_danych_termin_w_komunikacie_z_rejestru(repo, capsys, monkeypatch):
    monkeypatch.setattr(uslugi_zmiana, "_dzis", lambda: date(2027, 3, 4))
    from dataclasses import replace
    from decimal import Decimal

    from eliczydlo.podatki import rejestr_regul

    nowe = tuple(
        replace(r, wartosc=Decimal("14")) if r.klucz == rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)

    kod = _uruchom(repo, "podmiot", "zmiana-danych", "--data", "2027-03-03")

    # Termin zgłoszenia zmiany danych w CEIDG liczy się od dnia zmiany; tekst idzie za rejestrem na ten dzień.
    assert kod == 0
    assert "Termin 17.03.2027 jest w skrzynce pracy i na pulpicie." in capsys.readouterr().out



def test_pomoc_zmiany_danych_wymienia_spolke_cywilna_i_nip2(repo, capsys):
    """Pomoc polecenia mówi o JDG i spółce cywilnej oraz o zgłoszeniu NIP-2 dla spółki. Przed poprawką mówiła tylko o JDG i CEIDG."""
    with pytest.raises(SystemExit) as koniec:
        main(["--config", str(repo / "config.toml"), "podmiot", "zmiana-danych", "--help"])

    assert koniec.value.code == 0
    pomoc = " ".join(capsys.readouterr().out.split())
    assert "spółki cywilnej" in pomoc
    assert "NIP-2" in pomoc
