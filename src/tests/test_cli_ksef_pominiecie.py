"""`ksef pomin` / `ksef cofnij-pominiecie` z wiersza poleceń.

Test OD STRONY ODBIORCY, nie od strony kontraktu własnej funkcji:
dowodzi, że po `ksef pomin` polecenie `rozliczenie status --okres
2026-08` przestaje zwracać kod błędu — czyli że blokadę widzi zdjętą
ten, kto ją widział postawioną. Sprawdzenie samej usługi mieszka
w `test_uslugi_ksef_pominiecie.py`.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow

_OKRES = "2026-08"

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
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    zasiej_zbieg_tytulow(conn)
    oznacz_podmiot(conn)
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_wykonania, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd, status_ksiegowania
        ) VALUES (1, 'KSEF-ZAKUP-1', 'FV/1/2026', '1112223344', 'Dostawca Testowy',
                  ?, '2026-08-14', '2026-08-14', '2026-08-14', '2026-08-14', '2026-08-14',
                  '1000.00', '230.00', '1230.00', 'PLN', 'x.xml', 'ok',
                  'niezaksiegowana')
        """,
        (NIP_TESTOWY,),
    )
    conn.commit()
    conn.close()
    return tmp_path

def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])

def _polaczenie(repo: Path) -> sqlite3.Connection:
    return db.polacz(repo / "dane" / "k.db")

def test_pomin_bez_powodu_konczy_sie_kodem_2_z_argparse(repo):
    """Reguła 5: brak wymaganego pola to zatrzymanie, nie wartość
    domyślna. Argparse odmawia PRZED dotknięciem bazy — dowód: tabela
    pominięć zostaje pusta."""
    with pytest.raises(SystemExit) as wyjscie:
        _uruchom(repo, "ksef", "pomin", "--faktura-id", "1")
    assert wyjscie.value.code == 2

    conn = _polaczenie(repo)
    assert (
        conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 0
    )
    conn.close()

def test_pomin_zdejmuje_blokade_widoczna_w_rozliczenie_status(repo, capsys):
    """Trzy kody wyjścia po kolei: 1 (blokada), 0 (pominięcie zapisane),
    0 (blokady już nie ma). Kod `rozliczenie status` to sygnał dla tego,
    kto blokadę widzi — i on ma się zmienić, nie tylko treść na ekranie.

    Po zdjęciu blokady miesiąc NIE staje się cichy: `rozliczenie status`
    ma nadal mówić o decyzji, bo czysty ekran bez ani jednego zdania
    o niej byłby ukryciem decyzji przed tym, kto ją podjął
   ."""
    assert _uruchom(repo, "rozliczenie", "status", "--okres", _OKRES) == 1
    przed = capsys.readouterr().out
    # Konsola pokazuje `opis` I `rozwiazanie`: gotowe polecenie do
    # zaksięgowania mieszka w `rozwiazanie` (konwencja modułu
    # `uslugi/rozliczenie.py`), więc bez drugiej linii patrzący na blokadę
    # z konsoli nie miałby drogi wyjścia.
    assert "FV/1/2026" in przed
    assert "kpir zaksieguj zakup --faktura-id 1" in przed

    assert (
        _uruchom(
            repo,
            "ksef",
            "pomin",
            "--faktura-id",
            "1",
            "--powod",
            "decyzja użytkownika",
        )
        == 0
    )

    capsys.readouterr()
    assert _uruchom(repo, "rozliczenie", "status", "--okres", _OKRES) == 0
    wyjscie = capsys.readouterr().out
    assert "Pominięte (nieblokujące): 1" in wyjscie
    assert "FV/1/2026" in wyjscie
    assert "decyzja użytkownika" in wyjscie

    # Niezależny ślad w bazie, nie napis z ekranu.
    conn = _polaczenie(repo)
    wiersz = conn.execute(
        "SELECT faktura_zakupu_id, powod FROM pominiecie_faktury_zakupu"
    ).fetchone()
    conn.close()
    assert wiersz is not None
    assert wiersz[0] == 1
    assert wiersz[1] == "decyzja użytkownika"

def test_cofniecie_przywraca_kod_bledu(repo):
    _uruchom(repo, "ksef", "pomin", "--faktura-id", "1", "--powod", "pomyłka")
    assert _uruchom(repo, "rozliczenie", "status", "--okres", _OKRES) == 0

    assert _uruchom(repo, "ksef", "cofnij-pominiecie", "--faktura-id", "1") == 0

    assert _uruchom(repo, "rozliczenie", "status", "--okres", _OKRES) == 1

def test_ksiegowanie_pominietej_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys):
    """Odmowa ma DOJŚĆ do właściciela, nie wylecieć z `main` jako
    ślad stosu. Jej treść niesie drogę wyjścia — to jest zdanie, które
    ma przeczytać, a nie coś, co ma odszyfrować z tracebacka."""
    _uruchom(repo, "ksef", "pomin", "--faktura-id", "1", "--powod", "wydatek prywatny")
    capsys.readouterr()

    # Kolumna i odliczenie są podane, więc odmowa idzie z pominięcia, a nie z braku wyboru (ten brak
    # program zgłasza osobno, zanim sięgnie do bazy).
    kod = _uruchom(
        repo,
        "kpir",
        "zaksieguj",
        "zakup",
        "--faktura-id",
        "1",
        "--miesiac",
        _OKRES,
        "--kolumna",
        "15",
        "--odliczenie",
        "pelne",
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert wyjscie.startswith("BŁĄD:")
    assert "wydatek prywatny" in wyjscie
    assert "ksef cofnij-pominiecie --faktura-id 1" in wyjscie

    conn = _polaczenie(repo)
    zaksiegowane = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    conn.close()
    assert zaksiegowane == 0

def test_kwarantanna_xsd_konczy_sie_bledem_i_nie_ksieguje_do_kpir(repo, capsys):
    """Faktura z KSeF z błędem XSD FA(3) nie wchodzi do KPiR z wiersza poleceń: odmowa wychodzi jako
    BŁĄD z kodem 1, bez wpisu KPiR i bez wiersza rejestru VAT."""
    conn = _polaczenie(repo)
    conn.execute("UPDATE faktura_zakupu SET status_walidacji_xsd = 'blad' WHERE id = 1")
    conn.commit()
    conn.close()
    capsys.readouterr()

    kod = _uruchom(
        repo, "kpir", "zaksieguj", "zakup", "--faktura-id", "1", "--miesiac", _OKRES,
        "--kolumna", "15", "--odliczenie", "pelne",
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert wyjscie.startswith("BŁĄD (rejestr VAT):") and "walidacji XSD" in wyjscie

    conn = _polaczenie(repo)
    zaksiegowane = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    rejestr = conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0]
    conn.close()
    assert zaksiegowane == 0 and rejestr == 0


def test_pomin_nieistniejacej_faktury_konczy_sie_kodem_1(repo, capsys):
    assert (
        _uruchom(repo, "ksef", "pomin", "--faktura-id", "999", "--powod", "cokolwiek")
        == 1
    )
    assert "BŁĄD" in capsys.readouterr().out

@pytest.mark.parametrize(
    "argv",
    [
        ("ksef", "pomin", "--faktura-id", "1", "--powod", "wydatek prywatny"),
        ("ksef", "cofnij-pominiecie", "--faktura-id", "1"),
    ],
)
def test_niespodziewany_blad_zamyka_polaczenie(repo, monkeypatch, argv):
    """ `conn.close` na KAŻDEJ drodze wyjścia, nie tylko na dwóch
    przewidzianych.

    Dotąd zamknięcie stało dwa razy w ciele handlera — po udanym
    wywołaniu i w gałęzi odmowy `ksef.pominiecie_faktury_zakupu`. Wyjątek
    spoza tej klasy (np. `sqlite3.OperationalError` z migracji albo
    `httpx` z niższej warstwy) wychodził OBOK obu i zostawiał otwarte
    połączenie; na Windowsie plik `.db` zostaje wtedy zajęty do końca
    procesu, a `backup zrzut` z zadania nocnego trafia na uchwyt.

    Dowód jest po stronie OBIEKTU, nie napisu: po wyjątku z `main`
    to samo połączenie odmawia zapytania jako zamknięte."""
    from eliczydlo import __main__ as cli
    from eliczydlo.uslugi import ksef as uslugi_ksef

    otwarte: list[sqlite3.Connection] = []
    prawdziwe_otwarcie = cli._otworz_baze

    def zapamietaj(args):
        cfg, conn = prawdziwe_otwarcie(args)
        otwarte.append(conn)
        return cfg, conn

    def wybuch(*a, **kw):
        raise RuntimeError("awaria spoza odmowy pominiecia zakupu")

    monkeypatch.setattr(cli, "_otworz_baze", zapamietaj)
    monkeypatch.setattr(uslugi_ksef, "pomin_fakture_zakupu", wybuch)
    monkeypatch.setattr(uslugi_ksef, "cofnij_pominiecie", wybuch)

    with pytest.raises(RuntimeError):
        _uruchom(repo, *argv)

    assert len(otwarte) == 1
    with pytest.raises(sqlite3.ProgrammingError):
        otwarte[0].execute("SELECT 1")

def test_nieudany_eksport_konczy_sie_kodem_1_a_nie_tracebackiem(repo, monkeypatch, capsys):
    """Rozjazd „decyzja w bazie, CSV sprzed
    decyzji" ma DOJŚĆ do właściciela jako zdanie i kod 1 — dopóki
    wychodził gołym `OSError`-em, handler go nie łapał, a zadanie
    wołające CLI widziało traceback."""
    def wybuch(*_argumenty, **_slowa):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr("eliczydlo.core.pliki.os.replace", wybuch)

    kod = _uruchom(
        repo, "ksef", "pomin", "--faktura-id", "1", "--powod", "wydatek prywatny"
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert wyjscie.startswith("BŁĄD:")
    assert "NIE został zapisany" in wyjscie

    # Decyzja ZOSTAŁA w bazie — komunikat mówi prawdę, a nie „nic się nie stało".
    conn = _polaczenie(repo)
    zapisane = conn.execute(
        "SELECT COUNT(*) FROM pominiecie_faktury_zakupu"
    ).fetchone()[0]
    slad = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen "
        "WHERE operacja = 'faktura_zakupu_pominieta'"
    ).fetchone()[0]
    conn.close()
    assert zapisane == 1
    assert slad == 1
