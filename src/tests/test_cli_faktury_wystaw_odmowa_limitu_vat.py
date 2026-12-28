"""`faktury wystaw` z wiersza poleceń — odmowa wystawienia zwolnionej faktury po
przekroczeniu limitu zwolnienia z VAT (art. 113 ust. 5 ustawy o VAT) dociera do
TERMINALU jako BŁĄD, a numer faktury nie zostaje zarezerwowany.

Tu idzie przez `main(argv)` — tę samą drogę co właściciel; wzorzec z
`test_cli_faktury_wystaw_ostrzezenie_bialej_listy.py`. Liczby: rejestr ma
239 000,00 zł netto, wystawiana faktura 2 000,00 zł, razem 241 000,00 zł
ponad limitem 240 000,00 zł. Tryb offline nie dotyka sieci
(zablokowanej i tak przez autouse `_zablokuj_siec_httpx` w `conftest.py`).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rv
from tests.conftest import NIP_TESTOWY
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

_IBAN_WLASNY = "PL61109010140000071219812874"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        # Start 1 stycznia: pełny limit 240 000 zł roku (art. 113 ust. 9 pomniejsza
        # go proporcją dopiero dla startu w trakcie roku), więc zasiew 239 000,00 zł
        # sam jeszcze nie przekracza limitu i przekroczenie robi dopiero wystawiana
        # faktura 2 000,00 zł.
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zasil_limit(repo: Path, netto: str = "239000.00") -> None:
    """Rejestr VAT tuż pod limitem (239 000,00 zł z 240 000,00 zł): każda
    wystawiana faktura zwolniona z netto 2 000,00 zł sama przekracza limit
    (art. 113 ust. 5), więc program jej nie wystawia jako zwolnionej."""
    conn: sqlite3.Connection = db.polacz(repo / "dane" / "k.db")
    try:
        db.migruj(conn)
        faktura_id = _dodaj_fakture_sprzedazy(
            conn,
            numer="FV/2026/1",
            data="2026-08-05",
            pozycje=(("23", netto, "0.00"),),
        )
        rv.zasilanie_sprzedaz(conn, faktura_id)
    finally:
        conn.close()


def _wystaw_fakture_offline(repo: Path, netto: str = "2000.00", *dodatkowe: str) -> int:
    return _uruchom(
        repo,
        "faktury",
        "wystaw",
        "--rok",
        "2026",
        "--data",
        "2026-12-20",
        "--miejsce",
        "Warszawa",
        "--sprzedawca-adres-l1",
        "ul. Testowa 1",
        "--sprzedawca-adres-l2",
        "00-001 Warszawa",
        "--nip",
        "1111111111",
        "--nazwa",
        "Kontrahent Testowy",
        "--adres-l1",
        "ul. Nabywcy 2",
        "--adres-l2",
        "00-002 Warszawa",
        "--pozycja",
        f"Usługa testowa:1:szt:{netto}:zw",
        "--jst", "nie", "--gv", "nie", "--tryb-vat",
        "zwolniony_113",
        "--tryb",
        "offline",
        *dodatkowe,
    )


def test_odmowa_limitu_vat_trafia_na_terminal_i_nie_rezerwuje_numeru(repo, capsys):
    _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa",
        "--iban", _IBAN_WLASNY, "--domyslny",
    )
    # Księgowanie przychodu z faktury wymaga remanentu początkowego jako
    # pozycji nr 1 księgi (`kpir/model.py::_wymagaj_remanent`).
    _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
        "--wartosc", "0", "--spis-pusty",
    )
    _zasil_limit(repo)
    capsys.readouterr()

    kod = _wystaw_fakture_offline(repo)

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD: Ta sprzedaż przekroczyłaby limit zwolnienia z VAT" in wydruk
    assert "241000,00 z 240000,00 zł" in wydruk
    assert "Wystawiono fakturę" not in wydruk
    conn: sqlite3.Connection = db.polacz(repo / "dane" / "k.db")
    try:
        # Tylko faktura zasiewu: odmowa padła przed rezerwacją numeru i wysyłką.
        assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 1
    finally:
        conn.close()


def test_zbycie_wlasnego_srodka_z_flaga_nie_wlicza_sie_do_limitu(repo, capsys):
    """Ręcznie: zwolniony, sprzedaż 230 000,00 zł (FV/2026/1). Zbycie własnego auta 30 000,00 zł z flagą dostawy
    środka (jedna pozycja) wchodzi bez wpływu na limit: 230 000,00 zł zostaje. Potem zwykła sprzedaż 5 000,00 zł
    (235 000,00 zł, mieści się) i zwykła 30 000,00 zł: 265 000,00 zł > 240 000,00 zł, więc odmowa.
    Bez flagi zbycie 30 000,00 zł samo dałoby 260 000,00 zł i padłoby już przy pierwszej fakturze."""
    _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa",
        "--iban", _IBAN_WLASNY, "--domyslny",
    )
    _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
        "--wartosc", "0", "--spis-pusty",
    )
    _zasil_limit(repo, netto="230000.00")
    capsys.readouterr()

    assert _wystaw_fakture_offline(repo, "30000.00", "--dostawa-srodka-trwalego", "tak") == 0
    assert _wystaw_fakture_offline(repo, "5000.00") == 0
    capsys.readouterr()
    assert _wystaw_fakture_offline(repo, "30000.00") == 1
    wydruk = capsys.readouterr().out
    assert "265000,00 z 240000,00 zł" in wydruk


def test_cli_licznik_pokazuje_czesc_bez_faktury_osobno(repo, capsys):
    """Ręcznie: zwolniony, 239 000,00 zł z faktury FV/2026/1 (z zasiewu) i 5 000,00 zł przychodu KPiR bez faktury
    (remanent 1.01, zapis w KPiR w sierpniu). Suma 244 000,00 zł z limitu 240 000,00 zł, w tym 5 000,00 zł bez faktury.
    Wydruk licznika musi pokazać obie wartości i zdanie o części bez faktury."""
    _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa",
        "--iban", _IBAN_WLASNY, "--domyslny",
    )
    _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
        "--wartosc", "0", "--spis-pusty",
    )
    _zasil_limit(repo)
    # Bez `--dowod` (albo `--faktura-id`) program odmawia i nic nie księguje: kod wyjścia trzeba sprawdzić.
    assert _uruchom(
        repo, "kpir", "zaksieguj", "przychod", "--rok", "2026", "--miesiac", "2026-08", "--data", "2026-08-20",
        "--nip", "1111111111", "--nazwa", "Klient bez faktury", "--opis", "Sprzedaż bez faktury",
        "--kwota", "5000.00", "--dowod", "PAR/2026/8",
    ) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "profil", "licznik", "--rok", "2026")

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "244000,00" in wydruk
    assert "5000,00" in wydruk
    assert "bez faktury" in wydruk
