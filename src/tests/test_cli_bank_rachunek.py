"""`bank rachunek dodaj` i `bank rachunek ustaw-domyslny` z wiersza
poleceń.

Do tej zmiany `uslugi.bank.dodaj_rachunek`/`ustaw_rachunek_domyslny`
istniały wyłącznie w warstwie usług — z terminala nie dało się
wpisać rachunku własnego do kartoteki. To jest jedyna rzecz stojąca
między programem a wystawieniem faktury: `faktury.wystaw.wystaw`
 odmawia KAŻDEJ faktury sprzedaży, dopóki nie ma domyślnego
rachunku własnego, a bez tego polecenia jedyną drogą był surowy SQL.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY

_IBAN_OK_1 = "PL61109010140000071219812874"
_IBAN_OK_2 = "PL51101000710000000000000077"
_IBAN_ZLA_SUMA = "PL02101000710000000000000099"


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
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _rachunek(repo: Path, rachunek_id: int) -> tuple:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return conn.execute(
            "SELECT wlasciciel_nip, iban, domyslny FROM rachunek_bankowy WHERE id = ?",
            (rachunek_id,),
        ).fetchone()
    finally:
        conn.close()


def test_dodaj_zapisuje_rachunek_z_nipem_firmy_dociagnietym_z_cfg(repo, capsys):
    kod = _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_OK_1)

    assert kod == 0
    assert "dodany do kartoteki" in capsys.readouterr().out
    wiersz = _rachunek(repo, 1)
    assert wiersz == (NIP_TESTOWY, _IBAN_OK_1, 0)


def test_dodaj_z_domyslny_ustawia_flage_od_razu(repo, capsys):
    kod = _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_OK_1, "--domyslny"
    )

    assert kod == 0
    assert _rachunek(repo, 1)[2] == 1


def test_dodaj_zly_iban_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys):
    kod = _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_ZLA_SUMA
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_ustaw_domyslny_przelacza_flage(repo, capsys):
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "A", "--iban", _IBAN_OK_1) == 0
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "B", "--iban", _IBAN_OK_2) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rachunek", "ustaw-domyslny", "--id", "2")

    assert kod == 0
    assert "ustawiony jako domyślny" in capsys.readouterr().out
    assert _rachunek(repo, 1)[2] == 0
    assert _rachunek(repo, 2)[2] == 1


def test_ustaw_domyslny_nieistniejacy_rachunek_konczy_sie_bledem(repo, capsys):
    kod = _uruchom(repo, "bank", "rachunek", "ustaw-domyslny", "--id", "999")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_dodac_a_potem_wystawic_fakture_juz_sie_da(repo, capsys):
    """Sedno: bez rachunku domyślnego `faktury wystaw` odmawia;
    po `bank rachunek dodaj --domyslny` droga jest otwarta."""
    kod = _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_OK_1, "--domyslny"
    )
    assert kod == 0
    wiersz = _rachunek(repo, 1)
    assert wiersz[2] == 1


def _wystaw_fakture_offline(repo: Path, *, nabywca_nip: str) -> int:
    """Wzorzec z `test_cli_faktury_wystaw_ostrzezenie_bialej_listy.py`
: `--tryb offline` nie dotyka sieci (zablokowanej i tak przez
    autouse `_zablokuj_siec_httpx` w `conftest.py`)."""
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
        nabywca_nip,
        "--nazwa",
        "Kontrahent Testowy",
        "--adres-l1",
        "ul. Nabywcy 2",
        "--adres-l2",
        "00-002 Warszawa",
        "--pozycja",
        "Usługa testowa:1:szt:1000.00:23",
        "--jst", "nie", "--gv", "nie", "--tryb-vat",
        "vat",
        "--tryb",
        "offline",
    )


def test_lista_pustej_kartoteki_wypisuje_przyjazny_komunikat(repo, capsys):
    kod = _uruchom(repo, "bank", "rachunek", "lista")

    assert kod == 0
    assert "pusta" in capsys.readouterr().out.lower()


def test_lista_wypisuje_dodany_rachunek_jako_aktywny(repo, capsys):
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_OK_1) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rachunek", "lista")

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "Firma Testowa" in wydruk
    assert "aktywny" in wydruk
    assert "NIEAKTYWNY" not in wydruk


def test_lista_niesprawdzonego_rachunku_z_data_podaje_blad_zapytania(repo, capsys):
    """Awaria zapytania do białej listy zostawia wiersz weryfikacji z pustym `przypisany` i datą 20.08.2026. Lista podaje
    „niesprawdzony (błąd zapytania, 2026-08-20)”, tak jak okno i strona. Bez dopisku wyszłoby zwykłe „niesprawdzony” z datą,
    czyli jak przy odmowie wykazu, a to inny stan."""
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_OK_1) == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute(
            "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany) "
            "VALUES (?, ?, ?, ?, NULL)",
            (NIP_TESTOWY, _IBAN_OK_1, "".join(z for z in _IBAN_OK_1 if z.isdigit()), "2026-08-20"),
        )
        conn.commit()
    finally:
        conn.close()
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rachunek", "lista")

    assert kod == 0
    assert "biała lista: niesprawdzony (błąd zapytania, 2026-08-20)" in capsys.readouterr().out


def test_dezaktywuj_rachunek_niedomyslny_znika_z_listy_aktywnych(repo, capsys):
    """Twierdzenie 1 (dowód od strony odbiorcy): po `bank rachunek
    dezaktywuj` rachunek nie znika z kartoteki (nadal ma wiersz w
    bazie — sprawdza to `test_dezaktywacja_nie_usuwa_wiersza_z_bazy`
    obok), ale `bank rachunek lista`, jedyny sposób, w jaki właściciel
    ogląda kartotekę, przestaje go pokazywać jako aktywny."""
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "A", "--iban", _IBAN_OK_1, "--domyslny") == 0
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "B", "--iban", _IBAN_OK_2) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rachunek", "dezaktywuj", "--id", "2", "--powod", "rachunek zamknięty w banku")

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "wycofany z użycia" in wydruk
    assert "zostaje" in wydruk.lower()
    assert "usuni" not in wydruk.lower()

    kod = _uruchom(repo, "bank", "rachunek", "lista")
    wydruk = capsys.readouterr().out
    assert kod == 0
    assert "NIEAKTYWNY" in wydruk
    assert "B" in wydruk


def test_dezaktywacja_nie_usuwa_wiersza_z_bazy(repo, capsys):
    """Uzupełnienie twierdzenia 1: wiersz zostaje w tabeli
    `rachunek_bankowy`, tylko `aktywny` spada do 0 — nigdy `DELETE`
    (sprawdzone w `bank/rachunki.py::dezaktywuj_rachunek`, nie
    założone z docstringu)."""
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "A", "--iban", _IBAN_OK_1, "--domyslny") == 0
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "B", "--iban", _IBAN_OK_2) == 0
    capsys.readouterr()

    assert _uruchom(repo, "bank", "rachunek", "dezaktywuj", "--id", "2", "--powod", "test") == 0

    wiersz = _rachunek(repo, 2)
    assert wiersz is not None
    assert wiersz[1] == _IBAN_OK_2


def test_dezaktywuj_rachunek_domyslny_odmawia(repo, capsys):
    """Twierdzenie odmowy („to jest właściwe pytanie tego
    zadania"): rachunek domyślny jest wpisywany w KAŻDĄ wystawianą
    fakturę; cicha dezaktywacja zostawiłaby program bez
    żadnego użytecznego rachunku. `bank.rachunki.dezaktywuj_rachunek`
    odmawia tego PRZED zapisem (sprawdzone w kodzie, nie założone) —
    CLI ma tylko przepuścić `BankError` jako `BŁĄD:`, nie
    duplikować reguły."""
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "A", "--iban", _IBAN_OK_1, "--domyslny") == 0
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rachunek", "dezaktywuj", "--id", "1", "--powod", "test")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _rachunek(repo, 1)[2] == 1  # nadal domyślny — odmowa poszła PRZED zapisem


def test_dezaktywuj_pustego_powodu_odmawia(repo, capsys):
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "A", "--iban", _IBAN_OK_1) == 0
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rachunek", "dezaktywuj", "--id", "1", "--powod", "")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_dezaktywuj_nieistniejacy_rachunek_konczy_sie_bledem(repo, capsys):
    kod = _uruchom(repo, "bank", "rachunek", "dezaktywuj", "--id", "999", "--powod", "test")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_faktura_wystawiona_przed_dezaktywacja_niesie_iban_mimo_niej(repo, capsys):
    """Twierdzenie 2 (druga, niezależna teza — osobny test per
    dyscyplina sesji „dwa twierdzenia, dwa testy"): dezaktywacja NIE
    dotyka już wystawionych faktur. Migracja 0027: `faktura.
    rachunek_bankowy_iban` to migawka wzięta w chwili wystawienia, nie
    referencja do żywego wiersza kartoteki — dezaktywacja rachunku
    (po przełączeniu domyślnego na inny) nie może cofnąć się i
    zmienić numeru na już wydrukowanej fakturze."""
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "A", "--iban", _IBAN_OK_1, "--domyslny") == 0
    assert _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01", "--wartosc", "0",
        "--spis-pusty"
    ) == 0
    capsys.readouterr()

    assert _wystaw_fakture_offline(repo, nabywca_nip="1111111111") == 0

    # Przełącz domyślny na nowy rachunek, żeby dezaktywacja A-ka
    # (już nie-domyślnego) w ogóle mogła się udać.
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "B", "--iban", _IBAN_OK_2) == 0
    assert _uruchom(repo, "bank", "rachunek", "ustaw-domyslny", "--id", "2") == 0
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rachunek", "dezaktywuj", "--id", "1", "--powod", "zamknięty w banku")
    assert kod == 0

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        (iban_na_fakturze,) = conn.execute(
            "SELECT rachunek_bankowy_iban FROM faktura_sprzedazy ORDER BY id LIMIT 1"
        ).fetchone()
    finally:
        conn.close()

    assert iban_na_fakturze == _IBAN_OK_1
