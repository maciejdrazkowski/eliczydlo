"""`faktury wystaw` z wiersza poleceń — ostrzeżenie o limicie zwolnienia z VAT
dociera do TERMINALU: przy udanym wystawieniu i przy BŁĘDZIE wysyłki.

Do tej zmiany CLI wywoływało `uslugi.faktury` z gołym `zbuduj_dane`, więc
„OSTRZEŻENIE (limit zwolnienia z VAT)" mogła pokazać tylko strona i okno.
Tu idzie przez `main(argv)` — tę samą drogę co właściciel; wzorzec z
`test_cli_faktury_wystaw_ostrzezenie_bialej_listy.py`. Liczby: rejestr ma
239 000,00 zł netto, wystawiana faktura 2 000,00 zł, razem 241 000,00 zł
ponad limitem 240 000,00 zł (art. 113 ust. 1). Tryb offline nie dotyka sieci
(zablokowanej i tak przez autouse `_zablokuj_siec_httpx` w `conftest.py`).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import faktury as uslugi_faktury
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
    (art. 113 ust. 5), więc ostrzeżenie pada przy jej wystawieniu."""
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


def _wystaw_fakture_offline(repo: Path) -> int:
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
        "Usługa testowa:1:szt:2000.00:zw",
        "--tryb-vat",
        "zwolniony_113",
        "--tryb",
        "offline",
    )


def test_ostrzezenie_limitu_vat_trafia_na_terminal_przy_udanym_wystawieniu(repo, capsys):
    _uruchom(
        repo, "bank", "rachunek", "dodaj", "--nazwa", "Firma Testowa",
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

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE (limit zwolnienia z VAT):" in wydruk
    assert "241000,00 z 240000,00 zł" in wydruk


def test_ostrzezenie_limitu_vat_trafia_na_terminal_przy_bledzie_wysylki(
    repo, capsys, monkeypatch
):
    """`zbuduj_dane` biegnie (i zbiera ostrzeżenie) także wtedy, gdy wysyłka
    kończy się `FakturyError`: faktura o zmierzonej sprzedaży ponad limit już
    istnieje w tym przebiegu, więc CLI nie może uciszyć ostrzeżenia przez
    odmowę wysyłki."""

    def _odmowa_wysylki(cfg, conn, zbuduj_dane, **kwargs):
        zbuduj_dane("FV/2026/2")
        raise faktury_wystaw.FakturyError(
            "atrapa: wysyłka nie powiodła się", kod="faktury.wystaw_faktury",
        )

    monkeypatch.setattr(uslugi_faktury, "wystaw_i_zaksieguj", _odmowa_wysylki)
    _uruchom(
        repo, "bank", "rachunek", "dodaj", "--nazwa", "Firma Testowa",
        "--iban", _IBAN_WLASNY, "--domyslny",
    )
    _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
        "--wartosc", "0", "--spis-pusty",
    )
    _zasil_limit(repo)
    capsys.readouterr()

    kod = _wystaw_fakture_offline(repo)

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD: atrapa: wysyłka nie powiodła się" in wydruk
    assert "OSTRZEŻENIE (limit zwolnienia z VAT):" in wydruk
    assert "241000,00 z 240000,00 zł" in wydruk
