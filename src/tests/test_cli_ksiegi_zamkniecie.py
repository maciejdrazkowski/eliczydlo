"""Polityka, zamknięcie roku i sprawozdanie z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel. Powód jest ten sam, co przy `test_cli_ksiegi_amortyzacja.py`:
zamknięcie roku jest czynnością, którą właściciel wykonuje RAZ i której
nie da się cofnąć, więc polecenie ma pokazać, co dokładnie zrobiło —
pieczęć, wynik i zdanie o tym, że okres jest już zamknięty na zawsze.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_NIP_ODBIORCY = "1111111111"
_NIP_DOSTAWCY = "2222222222"


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka z okresem, planem kont, polityką i jednym rokiem obrotu —
    wszystko przez CLI, żeby ścieżka polecenia była pełna."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz",
                 "--nazwa", "2027", "--od", _START.isoformat(),
                 "--do", _KONIEC.isoformat()]) == 0
    main(["--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", _START.isoformat()])
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej",
                 "--od", _START.isoformat()]) == 0
    # Należność i zobowiązanie idą na podkonta kontrahentów, a kontrola zamknięcia wymaga, żeby każdy
    # taki zapis miał otwarty rozrachunek. Podkonta zakłada program przy pierwszym użyciu (tu przez usługę).
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("rozrachunki spółki testowej")
    konto_odbiorcy = uslugi_ksiegi.konto_rozrachunkowe_kontrahenta(
        conn, kontekst=kontekst, nip=_NIP_ODBIORCY, obowiazuje_od=_START
    )
    konto_dostawcy = uslugi_ksiegi.konto_rozrachunkowe_kontrahenta(
        conn, kontekst=kontekst, nip=_NIP_DOSTAWCY, obowiazuje_od=_START, konto_syntetyczne="210"
    )
    conn.close()
    assert main([
        "--config", str(plik), "ksiegi", "polityka", "ustal",
        "--od", _START.isoformat(),
        "--uchwala-data", "2026-12-15",
        "--uchwala", "Uchwała nr 1/2026 Zgromadzenia Wspólników",
        "--zalacznik", "5",
        "--wariant", "porownawczy",
        "--odroczony-podatek", "pominiety",
        "--amortyzacja-bilansowa", "wlasna",
        "--prog-istotnosci", "500,00",
        "--leasing", "podatkowy",
        "--przeplywy", "pominiety",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "zatrudnienie", "--okres", "1",
        "--etaty", "3", "--oswiadczyl", "Testowy Kierownik", "--dzien", "2027-01-20",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "bilans-otwarcia", "--okres", "1",
        "--pozycja", "130:Wn:5000,00", "--pozycja", "800:Ma:5000,00",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-10",
        "--data-ksiegowania", "2027-03-10", "--opis", "Faktura sprzedaży 1/2027",
        "--pozycja", f"{konto_odbiorcy}:Wn:1230,00",
        "--pozycja", "700:Ma:1000,00",
        "--pozycja", "221:Ma:230,00",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-04-05",
        "--data-ksiegowania", "2027-04-05", "--opis", "Faktura zakupu",
        "--pozycja", "402:Wn:400,00",
        "--pozycja", "222:Wn:92,00",
        "--pozycja", f"{konto_dostawcy}:Ma:492,00",
    ]) == 0
    conn = db.polacz(wynik.sciezka_bazy)
    for konto, opis, termin in (
        (konto_odbiorcy, "Faktura sprzedaży 1/2027", date(2027, 4, 10)),
        (konto_dostawcy, "Faktura zakupu", date(2027, 5, 5)),
    ):
        zapis_id = int(conn.execute(
            "SELECT z.id FROM zapis z JOIN dekret d ON d.id = z.dekret_id WHERE z.konto_numer = ? AND d.opis = ?",
            (konto, opis),
        ).fetchone()[0])
        uslugi_ksiegi.otworz_rozrachunek(conn, kontekst=kontekst, zapis_id=zapis_id, termin=termin)
    conn.close()
    return plik


def test_polityka_pokaz_wypisuje_uproszczenia(spolka: Path, capsys) -> None:
    """Właściciel ma zobaczyć, z jakiej informacji jednostka
    zrezygnowała — bo to jest jedyna treść tej tabeli, której nie widać
    nigdzie indziej."""
    assert main([
        "--config", str(spolka), "ksiegi", "polityka", "pokaz",
        "--na-dzien", "2027-06-01",
    ]) == 0
    wyjscie = capsys.readouterr().out
    assert "załącznik nr 5" in wyjscie
    assert "Uchwała nr 1/2026" in wyjscie
    assert "odroczonego podatku" in wyjscie


def test_polityka_pokaz_bez_polityki_konczy_sie_jedynka(
    tmp_path: Path, capsys
) -> None:
    """Brak polityki nie jest stanem neutralnym — polecenie mówi, czego
    brakuje, i kończy się kodem 1."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    assert main([
        "--config", str(wynik.plik_config), "ksiegi", "polityka", "pokaz",
        "--na-dzien", "2027-06-01",
    ]) == 1
    assert "nie ma ustalonej polityki" in capsys.readouterr().out


def test_zamknij_bez_zatwierdzono_odmawia_w_cli(spolka: Path, capsys) -> None:
    """Y14-21: data zatwierdzenia sprawozdania jest wymagana. Bez `--zatwierdzono` polecenie kończy się błędem
    składni, zanim dotknie bazy, więc okres dalej jest otwarty."""
    with pytest.raises(SystemExit) as blad:
        main(["--config", str(spolka), "ksiegi", "zamknij", "--okres", "1"])
    assert blad.value.code == 2
    assert "--zatwierdzono" in capsys.readouterr().err


def test_zamknij_bez_zatwierdzenia_na_zwyklym_okresie_odmawia_w_cli(spolka: Path, capsys) -> None:
    """Zamknięcie bez daty (`--bez-zatwierdzenia`) dotyczy tylko okresu przed likwidacją albo upadłością.
    Zwykły okres odmawia kodem 1 z komunikatem i zostaje otwarty."""
    assert main(["--config", str(spolka), "ksiegi", "zamknij", "--okres", "1", "--bez-zatwierdzenia"]) == 1
    assert "zatwierdzenia" in capsys.readouterr().out


def test_zamkniecie_roku_z_cli_wypisuje_pieczec(spolka: Path, capsys) -> None:
    """Pieczęć drukuje się zawsze. Suma kontrolna schowana w bazie jest
    pieczęcią, o której właściciel dowiaduje się dopiero przy kontroli."""
    assert main(["--config", str(spolka), "ksiegi", "zamknij", "--okres", "1", "--zatwierdzono", "2028-02-01"]) == 0
    wyjscie = capsys.readouterr().out
    assert "zamknięty" in wyjscie
    assert "Wynik finansowy: 600,00 (zysk)" in wyjscie
    assert "Pieczęć: sha256=" in wyjscie
    assert "nie powstanie już żaden dekret" in wyjscie


def test_sprawozdanie_z_cli_drukuje_kontrole_i_wydruk(
    spolka: Path, capsys
) -> None:
    """Kontrola „aktywa = pasywa" drukuje się także wtedy, gdy przechodzi
    — milczenie znaczy też, że nikt nie sprawdził."""
    assert main([
        "--config", str(spolka), "ksiegi", "sprawozdanie", "--okres", "1", "--wydruk",
    ]) == 0
    wyjscie = capsys.readouterr().out
    assert "załącznik nr 5" in wyjscie
    assert "Kontrola — aktywa 6322,00 / pasywa 6322,00 — zgadza się" in wyjscie
    assert "Wynik netto: 600,00" in wyjscie

    plik = (
        spolka.parent / "20_BIEZACE" / "2027" / "sprawozdanie"
        / "sprawozdanie-zal5-2027-01-01_2027-12-31.csv"
    )
    assert plik.is_file()
    assert f"Zapisano {plik}" in wyjscie


def test_rozliczenie_wyniku_z_cli_w_roku_nastepnym(spolka: Path, capsys) -> None:
    """Podział wyniku dzieje się pod datą uchwały, w okresie wtedy
    otwartym — więc najpierw musi powstać rok następny."""
    assert main(["--config", str(spolka), "ksiegi", "zamknij", "--okres", "1", "--zatwierdzono", "2028-02-01"]) == 0
    capsys.readouterr()
    assert main(["--config", str(spolka), "ksiegi", "okres", "otworz",
                 "--nazwa", "2028", "--od", "2028-01-01",
                 "--do", "2028-12-31"]) == 0
    main(["--config", str(spolka), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2028-01-01"])
    assert main([
        "--config", str(spolka), "ksiegi", "wynik-rozlicz",
        "--data", "2028-06-30", "--konto", "801",
        "--opis", "Uchwała nr 1/2028 — zysk na kapitał zapasowy",
    ]) == 0
    assert "przeniesiony z konta 860 na 801" in capsys.readouterr().out

    assert main(["--config", str(spolka), "ksiegi", "obroty", "--okres", "2"]) == 0
    obroty = capsys.readouterr().out
    assert "Kontrola — salda: Wn 6322,00 / Ma 6322,00 — zgadza się" in obroty
