"""`bank rozstrzygnij` z wiersza poleceń.

`bank dopasuj --help` mówi „niepewne zostają do ręcznego przejrzenia",
ale do tej zmiany nie było żadnego polecenia kończącego to przejrzenie —
program wykrywał niepewność, nazywał ją i nie dawał sposobu jej zdjęcia.
`bank.dopasowanie.zatwierdz_dopasowanie`/`oznacz_bez_dopasowania` (warstwa
domenowa) i `uslugi.bank.zatwierdz_dopasowanie`/`oznacz_bez_dopasowania`
(warstwa usług, z eksportem/bez) mają własne testy niżej w drzewie
(`test_bank_dopasowanie.py`) — ten plik sprawdza tylko drut od CLI do
tamtych funkcji, tą samą drogą co właściciel: przez `main(argv)`."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from decimal import Decimal

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje

_IBAN = "PL61109010140000071219812874"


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


def _przygotuj_pozycje_niepewna(repo: Path) -> tuple[int, int]:
    """Bootstrapuje bazę tą samą drogą co CLI (`bank rachunek dodaj` —
    dowolne polecenie `_otworz_baze` wystarczy), a potem wstawia fakturę
    sprzedaży i niepewną pozycję wyciągu przez te same helpery co
    `test_bank_dopasowanie.py` — `bank import-mt940`/`import-csv`
    testują parsowanie plików, nie to tutaj. Zwraca (faktura_id,
    pozycja_id)."""
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN) == 0

    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
        # Rachunek z kartoteki: bez jego waluty program nie wie, w czym jest kwota wyciągu, i odmawia przypisania.
        pozycja_id = _dodaj_pozycje(
            conn, rachunek_wlasny=_IBAN, kwota=Decimal("1230.00"), opis="wplata bez tytulu"
        )
    finally:
        conn.close()
    return faktura_id, pozycja_id


def _wiersz_pozycji(repo: Path, pozycja_id: int) -> dict:
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
        return dict(wiersz)
    finally:
        conn.close()


def test_rozstrzygnij_faktura_sprzedaz_dopasowuje_pewnie(repo, capsys):
    faktura_id, pozycja_id = _przygotuj_pozycje_niepewna(repo)
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "bank",
        "rozstrzygnij",
        "--pozycja",
        str(pozycja_id),
        "--faktura-sprzedaz",
        str(faktura_id),
    )

    assert kod == 0
    assert "dopasowana ręcznie" in capsys.readouterr().out
    wiersz = _wiersz_pozycji(repo, pozycja_id)
    assert wiersz["faktura_sprzedazy_id"] == faktura_id
    assert wiersz["pewnosc_dopasowania"] == "pewne"


def test_rozstrzygnij_brak_dopasowania_zapisuje_rozstrzygniecie(repo, capsys):
    _, pozycja_id = _przygotuj_pozycje_niepewna(repo)
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rozstrzygnij", "--pozycja", str(pozycja_id), "--brak-dopasowania")

    assert kod == 0
    assert "brak dopasowania" in capsys.readouterr().out
    wiersz = _wiersz_pozycji(repo, pozycja_id)
    assert wiersz["faktura_sprzedazy_id"] is None
    assert wiersz["faktura_zakupu_id"] is None

    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wpis = conn.execute(
            "SELECT 1 FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
        ).fetchone()
        assert wpis is not None
    finally:
        conn.close()


def test_rozstrzygnij_nieznana_pozycja_konczy_sie_bledem(repo, capsys):
    _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN)
    capsys.readouterr()

    kod = _uruchom(
        repo, "bank", "rozstrzygnij", "--pozycja", "999999", "--faktura-sprzedaz", "1"
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_rozstrzygnij_zagraniczna_zaplata_kurs_spoza_nbp_odmawia_a_kurs_z_nbp_zapisuje_roznice(repo, capsys, monkeypatch):
    """Zapłata z rachunku w walucie faktury bierze kurs NBP z tabeli (art. 24c ust. 4). Podany kurs spoza tabeli
    (4,3500 przy tabeli 4,2500) jest odmową bez przypisania. Kurs 4,2500 z tabeli przypisuje i zapisuje różnicę:
    180,00 EUR x 4,2500 = 765,00 zł, koszt NBP 775,80 zł, przychód 10,80 zł. Tabelę NBP stub daje bez sieci."""
    from types import SimpleNamespace

    monkeypatch.setattr(
        "eliczydlo.kursy.nbp.pobierz",
        lambda waluta, dzien, *a, **k: SimpleNamespace(
            kurs=Decimal("4.2500"), tabela="173/A/NBP/2026", data_publikacji=dzien, blad=None
        ),
    )
    from eliczydlo.kpir import model as kpir_model
    from tests.test_bank_roznice_kursowe import _faktura_zakupu_zagraniczna, _pozycja

    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN) == 0
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        conn.execute("UPDATE rachunek_bankowy SET waluta = 'EUR'")
        conn.commit()
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
        )
        faktura_id = _faktura_zakupu_zagraniczna(conn)
        pozycja_id = _pozycja(conn, kwota="-180.00", data="2026-10-12", rachunek=_IBAN)
    finally:
        conn.close()
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "bank",
        "rozstrzygnij",
        "--pozycja",
        str(pozycja_id),
        "--faktura-zakup",
        str(faktura_id),
        "--kurs",
        "4,3500",
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersz_pozycji(repo, pozycja_id)["faktura_zakupu_id"] is None

    kod = _uruchom(
        repo,
        "bank",
        "rozstrzygnij",
        "--pozycja",
        str(pozycja_id),
        "--faktura-zakup",
        str(faktura_id),
        "--kurs",
        "4,2500",
    )

    assert kod == 0
    assert _wiersz_pozycji(repo, pozycja_id)["faktura_zakupu_id"] == faktura_id
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wpisy = conn.execute(
            "SELECT kol10_pozostale_przychody FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'"
        ).fetchall()
    finally:
        conn.close()
    assert wpisy == [("10.80",)]


def test_rozstrzygnij_wymaga_dokladnie_jednej_opcji(repo, capsys):
    """`--faktura-sprzedaz`/`--faktura-zakup`/`--brak-dopasowania` to
    grupa wzajemnie wykluczająca się (argparse) — bez żadnej z nich
    argparse ma odmówić, zanim polecenie w ogóle dotknie bazy."""
    with pytest.raises(SystemExit):
        _uruchom(repo, "bank", "rozstrzygnij", "--pozycja", "1")


def test_rozstrzygnij_zakup_z_mpp_bez_odpowiedzi_odmawia_a_z_odpowiedzia_zapisuje(repo, capsys, tmp_path):
    """Faktura zakupu z P_18A = 1 powyżej progu: bez `--mpp` program odmawia, nie zgaduje.
    Z `--mpp nie` zapisuje znacznik 0, który rodzi pozycję skrzynki (art. 108a ust. 7 VAT)."""
    from tests.test_bank_zaplata_mpp import _zakup

    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN) == 0
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        faktura_id = _zakup(conn, tmp_path, numer="FZ-CLI", data="2027-01-04")
        pozycja_id = _dodaj_pozycje(
            conn, rachunek_wlasny=_IBAN, data_waluty="2027-01-05", kwota=Decimal("-24600.00"), opis="PRZELEW ZA FV"
        )
    finally:
        conn.close()
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rozstrzygnij", "--pozycja", str(pozycja_id), "--faktura-zakup", str(faktura_id))

    assert kod == 1
    assert "--mpp" in capsys.readouterr().out
    assert _wiersz_pozycji(repo, pozycja_id)["faktura_zakupu_id"] is None

    kod = _uruchom(
        repo,
        "bank",
        "rozstrzygnij",
        "--pozycja",
        str(pozycja_id),
        "--faktura-zakup",
        str(faktura_id),
        "--mpp",
        "nie",
    )

    assert kod == 0
    wiersz = _wiersz_pozycji(repo, pozycja_id)
    assert wiersz["faktura_zakupu_id"] == faktura_id
    assert wiersz["zaplata_mpp"] == 0


def test_rozstrzygnij_mpp_przy_fakturze_sprzedazy_odmawia(repo, capsys):
    faktura_id, pozycja_id = _przygotuj_pozycje_niepewna(repo)
    capsys.readouterr()

    kod = _uruchom(
        repo, "bank", "rozstrzygnij", "--pozycja", str(pozycja_id), "--faktura-sprzedaz", str(faktura_id), "--mpp", "tak"
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersz_pozycji(repo, pozycja_id)["faktura_sprzedazy_id"] is None


def test_rozstrzygnij_zaplata_z_rachunku_pln_bierze_kwote_waluty_z_cli(repo, capsys):
    """`--kwota-waluty` idzie do usługi. Bez niej zapłata z rachunku w złotych za fakturę w euro jest
    odmową. Z `90,00` pokrywa 90 z 180 EUR: koszt NBP tej części 775,80 x 90 / 180 = 387,90 zł, zapłata
    391,50 zł, koszt 391,50 - 387,90 = 3,60 zł."""
    from eliczydlo.kpir import model as kpir_model
    from tests.test_bank_roznice_kursowe import _faktura_zakupu_zagraniczna, _pozycja

    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN) == 0
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN'")
        conn.commit()
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
        faktura_id = _faktura_zakupu_zagraniczna(conn)
        pozycja_id = _pozycja(conn, kwota="-391.50", data="2026-10-12", rachunek=_IBAN)
    finally:
        conn.close()
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rozstrzygnij", "--pozycja", str(pozycja_id), "--faktura-zakup", str(faktura_id))

    assert kod == 1
    assert "--kwota-waluty" in capsys.readouterr().out
    assert _wiersz_pozycji(repo, pozycja_id)["faktura_zakupu_id"] is None

    kod = _uruchom(
        repo,
        "bank",
        "rozstrzygnij",
        "--pozycja",
        str(pozycja_id),
        "--faktura-zakup",
        str(faktura_id),
        "--kwota-waluty",
        "90,00",
    )

    assert kod == 0
    assert _wiersz_pozycji(repo, pozycja_id)["faktura_zakupu_id"] == faktura_id
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        kwota = conn.execute("SELECT kwota_waluty FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)).fetchone()
        wpisy = conn.execute(
            "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'"
        ).fetchall()
    finally:
        conn.close()
    assert kwota == ("90.00",)
    assert [Decimal(w[0]) for w in wpisy] == [Decimal("3.60")]


def test_cofnij_brak_wraca_do_przejrzenia_i_odmawia_drugi_raz(repo, capsys):
    """C015#6: `bank rozstrzygnij --brak-dopasowania`, potem `bank cofnij-brak --pozycja` zdejmuje wpis
    (kod 0, pozycja nie ma wpisu w `wyciag_pozycja_bez_dopasowania`). Drugie cofnięcie to BŁĄD (kod 1)."""
    _, pozycja_id = _przygotuj_pozycje_niepewna(repo)
    assert _uruchom(repo, "bank", "rozstrzygnij", "--pozycja", str(pozycja_id), "--brak-dopasowania") == 0
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "cofnij-brak", "--pozycja", str(pozycja_id))

    assert kod == 0
    assert "cofnięto" in capsys.readouterr().out
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wpis = conn.execute(
            "SELECT 1 FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
        ).fetchone()
    finally:
        conn.close()
    assert wpis is None

    kod = _uruchom(repo, "bank", "cofnij-brak", "--pozycja", str(pozycja_id))

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_bez_daty_zlecenia_wypisuje_zaplate_a_ustaw_zlecenie_ja_zdejmuje(repo, capsys, tmp_path):
    """`bank bez-daty-zlecenia` wypisuje zapłatę za fakturę zakupu dopasowaną bez daty zlecenia. Po
    `bank zlecenie` lista jest pusta. Ten sam odczyt i ta sama usługa co okno i strona."""
    from tests.test_bank_zaplata_mpp import _zakup

    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN) == 0
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        faktura_id = _zakup(conn, tmp_path, numer="FZ-BEZ", data="2027-01-04")
        pozycja_id = _dodaj_pozycje(
            conn, rachunek_wlasny=_IBAN, data_waluty="2027-01-05", kwota=Decimal("-24600.00"), opis="PRZELEW ZA FV"
        )
    finally:
        conn.close()
    assert _uruchom(repo, "bank", "rozstrzygnij", "--pozycja", str(pozycja_id), "--faktura-zakup", str(faktura_id), "--mpp", "nie") == 0
    capsys.readouterr()

    assert _uruchom(repo, "bank", "bez-daty-zlecenia") == 0

    wyjscie = capsys.readouterr().out
    assert f"pozycja #{pozycja_id} z 2027-01-05" in wyjscie
    assert f"faktura zakupu #{faktura_id}" in wyjscie
    assert "bank zlecenie --pozycja N --data RRRR-MM-DD" in wyjscie

    assert _uruchom(repo, "bank", "zlecenie", "--pozycja", str(pozycja_id), "--data", "2027-01-04") == 0
    capsys.readouterr()

    assert _uruchom(repo, "bank", "bez-daty-zlecenia") == 0
    assert capsys.readouterr().out.startswith("Brak zapłat za faktury zakupu bez daty zlecenia przelewu.")
