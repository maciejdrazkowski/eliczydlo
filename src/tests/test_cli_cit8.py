"""`cit cit8 odpowiedz` i `cit cit8 eksport` przez `main(argv)` na prawdziwej bazie spółki.

CLI woła te same funkcje co okno i strona (`klienci.polecenia`), więc zasady eksportu są jak w
`test_uslugi_cit8.py` i `test_uslugi_cit8_eksport.py`. Tu sprawdzamy kod wyjścia, wydruk i to,
co zostaje w bazie i na dysku: wiersz odpowiedzi, wpis w dzienniku, plik XML i jego skrót."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi import osoba
from eliczydlo.podatki import cit8_odpowiedzi
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.ksiegi import PozycjaBilansuOtwarcia, PozycjaDekretu
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, potwierdz_stawke_cit_testowo

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_ADRES = {
    "siedziba_wojewodztwo": "mazowieckie",
    "siedziba_powiat": "warszawski",
    "siedziba_gmina": "Warszawa",
    "siedziba_miejscowosc": "Warszawa",
    "siedziba_kod_pocztowy": "00-001",
    "siedziba_nr_domu": "1",
    "siedziba_ulica": "Przykładowa",
}
# Te same odpowiedzi, którymi eksport 2026 r. przechodzi w `test_uslugi_cit8_eksport.py`.
_ODPOWIEDZI_NIE = {pole: "2" for pole in cit8_odpowiedzi.POLA_WYMAGANE_DO_EKSPORTU}
_ODPOWIEDZI_NIE.update({"blok_wolne": "1", "blok_doliczenia": "1", "blok_1994": "1"})


def _uruchom(katalog: Path, *argv: str) -> int:
    return main(["--config", str(katalog / "config.toml"), *argv])


def _zapytaj(katalog: Path, sql: str, *parametry: object) -> list[tuple]:
    conn = db.polacz(core_config.wczytaj(katalog).sciezka("baza_danych"))
    try:
        return [tuple(w) for w in conn.execute(sql, parametry).fetchall()]
    finally:
        conn.close()


def _uzupelnij_config(katalog: Path) -> None:
    # Szablon podmiotu zostawia adres i kod urzędu puste, bo program ich nie zgaduje.
    # Test wpisuje fikcyjne wartości tak, jak zrobiłby to właściciel w pliku config.toml.
    plik = katalog / "config.toml"
    tekst = plik.read_bytes().decode("utf-8")
    for klucz, wartosc in {**_ADRES, "kod_urzedu_skarbowego": "1471"}.items():
        pusto = f'{klucz} = ""'
        assert pusto in tekst, f"szablon config.toml nie ma pustego pola {klucz}"
        tekst = tekst.replace(pusto, f'{klucz} = "{wartosc}"', 1)
    plik.write_bytes(tekst.encode("utf-8"))


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    return tmp_path / "spolka"


@pytest.fixture
def spolka_2026(tmp_path: Path) -> Path:
    """Spółka z zaksięgowanym rokiem 2026: sprzedaż 100 000 zł netto, koszt 60 000 zł netto."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    _uzupelnij_config(wynik.plik_config.parent)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("20000.00")),
            PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("20000.00")),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2026, 3, 10),
        data_zaksiegowania=date(2026, 3, 10),
        opis="Sprzedaż usługi netto 100 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("123000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100000.00")),
            PozycjaDekretu(konto_numer="221", strona="Ma", kwota=Decimal("23000.00")),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2026, 4, 5),
        data_zaksiegowania=date(2026, 4, 5),
        opis="Koszt usługi obcej netto 60 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("60000.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("60000.00")),
        ],
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=_START,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 poniżej limitu — protokół ZW nr 3/2026",
    )
    potwierdz_stawke_cit_testowo(conn, okres_id)
    conn.close()
    for pole, wartosc in _ODPOWIEDZI_NIE.items():
        assert _uruchom(
            tmp_path / "spolka", "cit", "cit8", "odpowiedz",
            "--rok", "2026", "--pole", pole, "--wartosc", wartosc,
        ) == 0
    return tmp_path / "spolka"


def test_cli_odpowiedz_zapisuje_wiersz_i_dziennik(spolka, capsys):
    assert _uruchom(spolka, "cit", "cit8", "odpowiedz", "--rok", "2026", "--pole", "P_20", "--wartosc", "2") == 0
    assert "CIT-8 2026: P_20 = 2 (zapisano)" in capsys.readouterr().out

    assert _zapytaj(spolka, "SELECT rok, pole, wartosc FROM cit8_odpowiedz") == [(2026, "P_20", "2")]
    wpisy = _zapytaj(
        spolka, "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = ?", "cit8_odpowiedz_zapisana"
    )
    assert len(wpisy) == 1
    assert wpisy[0][0] is None  # pierwsza odpowiedź: nie było poprzedniej wartości
    assert json.loads(wpisy[0][1]) == {"rok": 2026, "pole": "P_20", "wartosc": "2"}


def test_cli_korekta_odpowiedzi_nadpisuje_wiersz_i_zostawia_poprzednia_wartosc(spolka, capsys):
    _uruchom(spolka, "cit", "cit8", "odpowiedz", "--rok", "2026", "--pole", "P_20", "--wartosc", "2")
    capsys.readouterr()
    assert _uruchom(spolka, "cit", "cit8", "odpowiedz", "--rok", "2026", "--pole", "P_20", "--wartosc", "1") == 0

    assert _zapytaj(spolka, "SELECT wartosc FROM cit8_odpowiedz WHERE rok = 2026 AND pole = 'P_20'") == [("1",)]
    wpisy = _zapytaj(
        spolka,
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id",
        "cit8_odpowiedz_zapisana",
    )
    assert len(wpisy) == 2
    assert json.loads(wpisy[1][0]) == {"wartosc": "2"}


def test_cli_eksport_roku_bez_wzoru_odmawia_bez_pliku(spolka, capsys):
    # Dane jak w `test_uslugi_cit8.py`: 2025 r. nie ma wzoru CIT-8 w rejestrze.
    kod = _uruchom(spolka, "cit", "cit8", "eksport", "--rok", "2025")

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wyjscie
    assert "Program nie zna wzoru zeznania CIT-8 za rok 2025" in wyjscie
    assert "Traceback" not in wyjscie
    assert not list((spolka / "dane" / "eksport").glob("*.xml"))


def test_cli_eksport_roku_ze_wzorem_zapisuje_plik_i_drukuje_wydruk_kontrolny(spolka_2026, capsys):
    kod = _uruchom(spolka_2026, "cit", "cit8", "eksport", "--rok", "2026")

    wyjscie = capsys.readouterr().out
    plik = spolka_2026 / "dane" / "eksport" / "2026-cit8.xml"
    assert kod == 0
    assert plik.is_file()
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    assert f"Zeznanie CIT-8 za 2026: {plik}" in wyjscie
    assert f"SHA-256: {sha}" in wyjscie
    assert "Termin złożenia: 2027-03-31" in wyjscie
    # Dochód 40 000 zł (100 000 - 60 000), stawka 9%: 3 600 zł. Te same liczby co w XML.
    podatek = [linia for linia in wyjscie.splitlines() if linia.split()[:1] == ["PODATEK"]]
    assert len(podatek) == 1 and podatek[0].endswith(": 3600.00")
    assert _zapytaj(
        spolka_2026, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", "cit8_eksport"
    ) == [(1,)]


def test_cli_ponowny_eksport_odmawia_bez_nadpisz_i_z_nadpisz_zastepuje_plik(spolka_2026, capsys):
    plik = spolka_2026 / "dane" / "eksport" / "2026-cit8.xml"
    assert _uruchom(spolka_2026, "cit", "cit8", "eksport", "--rok", "2026") == 0
    bajty_przed = plik.read_bytes()
    capsys.readouterr()

    kod = _uruchom(spolka_2026, "cit", "cit8", "eksport", "--rok", "2026")

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wyjscie
    assert "już istnieje" in wyjscie
    assert plik.read_bytes() == bajty_przed

    assert _uruchom(spolka_2026, "cit", "cit8", "eksport", "--rok", "2026", "--nadpisz") == 0
    wpisy = _zapytaj(
        spolka_2026,
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id",
        "cit8_eksport",
    )
    assert ["\"nadpisano\": false" in w[0] for w in wpisy] == [True, False]
    assert "\"nadpisano\": true" in wpisy[-1][0]
