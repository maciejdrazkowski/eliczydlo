"""Zwolnienie SME z wiersza poleceń (art. 113b ustawy o VAT): `sme ustaw|pokaz|kurs|informacja`
i odmowa `faktury wystaw --zwolnienie-sme` bez numeru EX oraz po przekroczeniu limitu.

Tu idzie przez `main(argv)`, czyli tę samą drogę co właściciel. Liczby: kurs EBC 4,2500 na 2027 r.,
faktura 4 250,00 zł = 1 000,00 euro. Limit obrotu UE 100 000 euro (art. 113a ust. 1 pkt 1).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy
from tests.test_sme import _zapisz_xml_sme

_IBAN_WLASNY = "PL61109010140000071219812874"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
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


def _wystaw_sme(repo: Path, kraj: str = "DE") -> int:
    return _uruchom(
        repo,
        "faktury",
        "wystaw",
        "--rok",
        "2027",
        "--data",
        "2027-06-15",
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
        "Usługa testowa:1:szt:4250.00:zw",
        "--jst", "nie", "--gv", "nie", "--tryb-vat",
        "zwolniony_113",
        "--zwolnienie-sme",
        kraj,
        "--nabywca-kraj",
        kraj,
        "--nabywca-rodzaj-id",
        "vat_ue",
        "--tryb",
        "offline",
    )


def _przygotuj_firme(repo: Path) -> None:
    _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_WLASNY, "--domyslny")
    _uruchom(repo, "kpir", "remanent", "--rok", "2027", "--data", "2027-01-01", "--wartosc", "0", "--spis-pusty")


def _zasil_sprzedaz_ue(repo: Path, netto: str) -> None:
    """Jedna faktura sprzedaży do DE w euro: obrót UE roku bez kursu, bo euro idzie wprost.
    Rejestru VAT nie zasilam: obrotowi SME nie jest potrzebny. Zwolnienie SME idzie z XML (P_19C), więc faktura dostaje XML."""
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        db.migruj(conn)
        faktura_id = _dodaj_fakture_sprzedazy(
            conn, numer="FV/2027/1", data="2027-05-31", nr_ksef=None, pozycje=(("zw", netto, "0.00"),)
        )
        conn.execute(
            "UPDATE faktura_sprzedazy SET netto = ?, nabywca_kod_kraju = 'DE', waluta = 'EUR' WHERE id = ?",
            (netto, faktura_id),
        )
        conn.commit()
        _zapisz_xml_sme(
            conn, faktura_id, numer="FV/2027/1", dzien=date(2027, 5, 31), kraj="DE", netto=netto, waluta="EUR"
        )
    finally:
        conn.close()


def _liczba_faktur_sprzedazy(repo: Path) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]
    finally:
        conn.close()


def test_cli_ustaw_pokaz_kurs_i_informacja_kwartalna(repo, capsys):
    assert _uruchom(repo, "sme", "ustaw", "--ex", "PL123456EX", "--panstwa", "DE,CZ", "--od", "2027-01-01") == 0
    assert _uruchom(repo, "sme", "pokaz") == 0
    wyjscie = capsys.readouterr().out
    assert "Numer EX: PL123456EX" in wyjscie
    assert "Państwa: CZ, DE" in wyjscie

    assert _uruchom(repo, "sme", "kurs", "--rok", "2027", "--kurs", "4,2500", "--dzien", "2027-01-04",
                    "--zrodlo", "kurs EBC EUR/PLN z 4.01.2027") == 0
    # Limit 100 000 euro (art. 113a ust. 1 pkt 1); obrót bez sprzedaży to 0,00 euro, a kurs ma źródło.
    assert _uruchom(repo, "sme", "pokaz", "--rok", "2027") == 0
    stan = capsys.readouterr().out
    assert "Limit obrotu UE w 2027: 100000,00 euro" in stan
    assert "Kurs euro EBC na rok 2027: 4,2500 z 2027-01-04, źródło: kurs EBC EUR/PLN z 4.01.2027" in stan
    assert "Obrót UE w roku: 0,00 euro" in stan

    assert _uruchom(repo, "sme", "informacja", "--rok", "2027", "--kwartal", "2") == 0
    sciezka = repo / "dane" / "eksport" / "sme-informacja-2027-kw2.txt"
    tekst = sciezka.read_text(encoding="utf-8")
    # 31.07.2027 to sobota: termin upływa tego dnia, bez przesunięcia (art. 113b ust. 14 pkt 1).
    assert "Termin złożenia: 31.07.2027" in tekst
    assert "Numer identyfikacyjny EX: PL123456EX" in tekst


def test_cli_kurs_waluty_zapisuje_raz_i_odmawia_powtorki(repo, capsys):
    # Kurs EBC SEK na 2027 r. tą samą funkcją co okno i strona. Drugi zapis tego roku odmawia.
    assert _uruchom(repo, "sme", "kurs-waluty", "--rok", "2027", "--waluta", "SEK", "--kurs", "11,2345",
                    "--dzien", "2027-01-04", "--zrodlo", "kurs EBC SEK z 4.01.2027") == 0
    assert "Zapisano kurs EBC SEK 11,2345 na rok 2027 (dzień kursu 2027-01-04)." in capsys.readouterr().out

    assert _uruchom(repo, "sme", "kurs-waluty", "--rok", "2027", "--waluta", "SEK", "--kurs", "11,0000",
                    "--dzien", "2027-01-04", "--zrodlo", "kurs EBC SEK z 4.01.2027") == 1
    assert "już jest" in capsys.readouterr().out


def test_cli_pokaz_roku_2025_ma_limit_z_rejestru(repo, capsys):
    """Limit 2025 r. jest w rejestrze od 1.01.2025: `sme pokaz --rok 2025` pokazuje limit i brak kursu, bez błędu."""
    assert _uruchom(repo, "sme", "ustaw", "--ex", "PL123456EX", "--panstwa", "DE", "--od", "2026-01-01") == 0
    capsys.readouterr()

    assert _uruchom(repo, "sme", "pokaz", "--rok", "2025") == 0

    wyjscie = capsys.readouterr().out
    assert "Limit obrotu UE w 2025: 100000,00 euro" in wyjscie
    assert "Kurs euro EBC na rok 2025: brak, wpisz go poleceniem `sme kurs`." in wyjscie


def test_cli_zlozenie_odnotowuje_informacje_i_drugi_raz_to_blad(repo, capsys):
    assert _uruchom(repo, "sme", "ustaw", "--ex", "PL123456EX", "--panstwa", "DE", "--od", "2026-01-01") == 0
    capsys.readouterr()

    assert _uruchom(repo, "sme", "zlozenie", "--rok", "2026", "--kwartal", "1", "--data", "2026-05-04") == 0
    assert (
        "Odnotowano złożenie informacji kwartalnej za 1. kwartał 2026 r. z dnia 2026-05-04."
        in capsys.readouterr().out
    )

    assert _uruchom(repo, "sme", "zlozenie", "--rok", "2026", "--kwartal", "1", "--data", "2026-05-05") == 1
    assert "już odnotowane z dnia 04.05.2026" in capsys.readouterr().out


def test_cli_zly_numer_ex_to_blad_bez_zapisu(repo, capsys):
    kod = _uruchom(repo, "sme", "ustaw", "--ex", "DE123EX", "--panstwa", "DE", "--od", "2027-01-01")

    assert kod == 1
    assert "BŁĄD: Numer EX" in capsys.readouterr().out


def test_cli_faktura_sme_bez_numeru_ex_odmawia(repo, capsys):
    _przygotuj_firme(repo)
    capsys.readouterr()

    kod = _wystaw_sme(repo)

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD:" in wydruk and "sme ustaw" in wydruk
    assert "Wystawiono fakturę" not in wydruk
    # Odmowa idzie przed zapisem faktury (tryb offline zapisuje ją od razu): w bazie nie ma żadnego wiersza.
    assert _liczba_faktur_sprzedazy(repo) == 0


def test_cli_faktura_sme_po_przekroczeniu_limitu_odmawia(repo, capsys):
    _przygotuj_firme(repo)
    _uruchom(repo, "sme", "ustaw", "--ex", "PL123456EX", "--panstwa", "DE", "--od", "2027-01-01")
    _uruchom(repo, "sme", "kurs", "--rok", "2027", "--kurs", "4,2500", "--dzien", "2027-01-04",
             "--zrodlo", "kurs EBC EUR/PLN z 4.01.2027")
    # Ręcznie: 99 500,00 euro z faktury sprzedaży UE, a wystawiana 4 250,00 zł = 1 000,00 euro:
    # razem 100 500,00 euro, ponad limit 100 000 euro (art. 113a ust. 7 w zw. z art. 113b ust. 1).
    _zasil_sprzedaz_ue(repo, "99500.00")
    capsys.readouterr()

    kod = _wystaw_sme(repo)

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "limit obrotu UE" in wydruk
    assert "Wystawiono fakturę" not in wydruk
    # Zostaje tylko faktura z `_zasil_sprzedaz_ue`: odmowa nie dopisała wiersza ani nie zajęła numeru.
    assert _liczba_faktur_sprzedazy(repo) == 1
