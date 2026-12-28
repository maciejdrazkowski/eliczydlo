"""Warstwa usług ksiąg i droga z wiersza poleceń.

Trzy rzeczy, których nie sprawdzają testy modułów domenowych:

* koperta kontekstu — `uslugi.ksiegi` wchodzi przez
  `uslugi.wejscie.operacja`, więc praca na CUDZEJ bazie kończy się
  odmową, a każda mutacja zostawia ślad w dzienniku zdarzeń ze wspólnym
  `command_id`;
* znacznik podmiotu — nowe tabele ksiąg mają dostać `entity_id` z
  wyzwalacza, bez udziału kodu aplikacji (to samo, czego pilnuje
  `test_core_podmiot.test_kazda_tabela_biznesowa_ma_znacznik_podmiotu`,
  tu sprawdzone na konkretnych wierszach);
* CLI — właściciel przechodzi tę samą drogę: `ksiegi okres`,
  `ksiegi konto`, `ksiegi dekret`.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import BazaError, KsiegiError, NieprawidloweDaneError
from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_place_wplaty import _SKLADKI_IX_02, _zaplac, spolka  # noqa: F401 (fixture spółki)

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_OPERACJA = date(2027, 3, 1)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def gotowa(conn: sqlite3.Connection) -> sqlite3.Connection:
    kontekst = kontekst_testowy("przygotowanie")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    return conn


def _sprzedaz() -> list[PozycjaDekretu]:
    return [
        PozycjaDekretu("200", "Wn", Decimal("1230.00")),
        PozycjaDekretu("700", "Ma", Decimal("1000.00")),
        PozycjaDekretu("221", "Ma", Decimal("230.00")),
    ]


# --- koperta kontekstu ---


def test_ksiegowanie_na_cudzej_bazie_odmawia(gotowa: sqlite3.Connection):
    """`uslugi.wejscie.operacja` sprawdza podmiot ZANIM cokolwiek
    zapisze."""
    obcy = kontekst_testowy("cudza baza", nip="1111111111")
    with pytest.raises(BazaError):
        uslugi_ksiegi.zaksieguj_dekret(
            gotowa,
            kontekst=obcy,
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis="nie ta baza",
            pozycje=_sprzedaz(),
        )
    assert gotowa.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_mutacja_zostawia_slad_w_dzienniku_zdarzen(gotowa: sqlite3.Connection):
    kontekst = kontekst_testowy("ksiegowanie FV 1/2027")
    uslugi_ksiegi.zaksieguj_dekret(
        gotowa,
        kontekst=kontekst,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="FV 1/2027",
        pozycje=_sprzedaz(),
    )
    gotowa.row_factory = sqlite3.Row
    wpisy = gotowa.execute(
        "SELECT operacja, command_id, reason FROM dziennik_zdarzen"
        " WHERE encja = 'dekret' ORDER BY id"
    ).fetchall()
    assert [w["operacja"] for w in wpisy] == [
        "utworzenie_dekretu",
        "zatwierdzenie_dekretu",
    ]
    assert {w["command_id"] for w in wpisy} == {kontekst.command_id}, (
        "jedno polecenie użytkownika to jeden command_id — bez tego dziennik "
        "rozpada się na nieporównywalne kawałki"
    )
    assert all(w["reason"] == "ksiegowanie FV 1/2027" for w in wpisy)


def test_odmowa_niezbilansowana_nie_zostawia_sladu_zmiany(gotowa: sqlite3.Connection):
    """Ślad o zdarzeniu, do którego NIE DOSZŁO, byłby gorszy niż brak
    śladu — cała transakcja się wycofuje."""
    przed = gotowa.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.zaksieguj_dekret(
            gotowa,
            kontekst=kontekst_testowy(),
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis="niezbilansowany",
            pozycje=[
                PozycjaDekretu("200", "Wn", Decimal("100.00")),
                PozycjaDekretu("700", "Ma", Decimal("90.00")),
            ],
        )
    assert exc.value.kod == "ksiegi.dekret_niezbilansowany"
    assert gotowa.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == przed


def test_wiersze_ksiag_dostaja_znacznik_podmiotu_z_wyzwalacza(
    gotowa: sqlite3.Connection,
):
    """Kod aplikacji nie wymienia `entity_id` w żadnym INSERT-cie ksiąg."""
    uslugi_ksiegi.zaksieguj_dekret(
        gotowa,
        kontekst=kontekst_testowy(),
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="FV 1/2027",
        pozycje=_sprzedaz(),
    )
    for tabela in ("okres_obrotowy", "konto", "dekret", "zapis"):
        znaczniki = {
            w[0] for w in gotowa.execute(f"SELECT DISTINCT entity_id FROM {tabela}")
        }
        assert znaczniki == {NIP_TESTOWY}, f"tabela {tabela} bez znacznika podmiotu"


def test_storno_przez_warstwe_uslug(gotowa: sqlite3.Connection):
    kontekst = kontekst_testowy()
    dekret_id = uslugi_ksiegi.zaksieguj_dekret(
        gotowa,
        kontekst=kontekst,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="FV 1/2027",
        pozycje=_sprzedaz(),
    )
    storno_id = uslugi_ksiegi.stornuj_dekret(
        gotowa,
        kontekst=kontekst_testowy("storno"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 4, 1),
        opis="storno FV 1/2027",
    )
    pozycje = ksiegi_dziennik.pozycje_dekretu(gotowa, storno_id)
    assert [p.kwota for p in pozycje] == [
        Decimal("-1230.00"),
        Decimal("-1000.00"),
        Decimal("-230.00"),
    ]


# --- droga z wiersza poleceń ---


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "sp_zoo"\n'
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


def _baza(repo: Path) -> sqlite3.Connection:
    conn = db.polacz(repo / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    return conn


def test_cli_zaklada_okres_plan_kont_i_ksieguje(repo: Path, capsys):
    assert (
        _uruchom(
            repo, "ksiegi", "okres", "otworz", "--nazwa", "2027",
            "--od", "2027-01-01", "--do", "2027-12-31",
        )
        == 0
    )
    _uruchom(repo, "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2027-01-01")
    assert _uruchom(repo, "ksiegi", "konto", "zasiej", "--od", "2027-01-01") == 0
    capsys.readouterr()

    assert (
        _uruchom(
            repo, "ksiegi", "dekret", "ksieguj",
            "--data-operacji", "2027-03-01",
            "--data-ksiegowania", "2027-03-02",
            "--opis", "FV 1/2027",
            "--pozycja", "200:Wn:1 230,00:odbiorca",
            "--pozycja", "700:Ma:1000.00",
            "--pozycja", "221:Ma:230,00",
        )
        == 0
    )
    assert "zaksięgowany" in capsys.readouterr().out

    conn = _baza(repo)
    try:
        wiersz = conn.execute("SELECT * FROM dekret").fetchone()
        assert wiersz["status"] == "zatwierdzony"
        assert wiersz["numer"] == 1
        kwoty = [
            w["kwota_grosze"]
            for w in conn.execute("SELECT kwota_grosze FROM zapis ORDER BY lp")
        ]
        assert kwoty == [123000, 100000, 23000]
    finally:
        conn.close()


def test_cli_odmawia_dekretu_niezbilansowanego(repo: Path, capsys):
    _uruchom(
        repo, "ksiegi", "okres", "otworz", "--nazwa", "2027",
        "--od", "2027-01-01", "--do", "2027-12-31",
    )
    _uruchom(repo, "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2027-01-01")
    _uruchom(repo, "ksiegi", "konto", "zasiej", "--od", "2027-01-01")
    capsys.readouterr()

    assert _uruchom(
        repo, "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-01",
        "--data-ksiegowania", "2027-03-01",
        "--opis", "zła",
        "--pozycja", "200:Wn:100,00",
        "--pozycja", "700:Ma:90,00",
    ) == 1
    wydruk = capsys.readouterr().out
    assert wydruk.startswith("BŁĄD: ")
    assert "Traceback" not in wydruk
    conn = _baza(repo)
    try:
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    finally:
        conn.close()


def test_cli_odmawia_pozycji_o_nieznanej_stronie(repo: Path, capsys):
    """Strona inna niż Wn i Ma to odmowa domenowa: kod wyjścia 1 i komunikat, bez śladu stosu. Dekret nie powstaje."""
    _uruchom(
        repo, "ksiegi", "okres", "otworz", "--nazwa", "2027",
        "--od", "2027-01-01", "--do", "2027-12-31",
    )
    _uruchom(repo, "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2027-01-01")
    _uruchom(repo, "ksiegi", "konto", "zasiej", "--od", "2027-01-01")
    capsys.readouterr()

    assert _uruchom(
        repo, "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-01",
        "--data-ksiegowania", "2027-03-01",
        "--opis", "zła strona",
        "--pozycja", "200:Debet:100,00",
        "--pozycja", "700:Ma:100,00",
    ) == 1
    assert "stronę" in capsys.readouterr().out
    conn = _baza(repo)
    try:
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    finally:
        conn.close()


def test_cli_storno_i_lista(repo: Path, capsys):
    _uruchom(
        repo, "ksiegi", "okres", "otworz", "--nazwa", "2027",
        "--od", "2027-01-01", "--do", "2027-12-31",
    )
    _uruchom(repo, "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2027-01-01")
    _uruchom(repo, "ksiegi", "konto", "zasiej", "--od", "2027-01-01")
    _uruchom(
        repo, "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-01",
        "--data-ksiegowania", "2027-03-01",
        "--opis", "FV 1/2027",
        "--pozycja", "200:Wn:1230,00",
        "--pozycja", "700:Ma:1000,00",
        "--pozycja", "221:Ma:230,00",
    )
    capsys.readouterr()

    assert (
        _uruchom(
            repo, "ksiegi", "dekret", "storno",
            "--dekret", "1", "--data-ksiegowania", "2027-04-01",
            "--opis", "storno FV 1/2027",
        )
        == 0
    )
    assert "Storno czerwone" in capsys.readouterr().out

    assert _uruchom(repo, "ksiegi", "dekret", "lista", "--okres", "1") == 0
    wyjscie = capsys.readouterr().out
    assert "stornowany" in wyjscie
    assert "storno FV 1/2027" in wyjscie


def test_cli_konto_lista_pokazuje_zasiany_plan(repo: Path, capsys):
    _uruchom(repo, "ksiegi", "konto", "zasiej", "--od", "2027-01-01")
    capsys.readouterr()
    assert _uruchom(repo, "ksiegi", "konto", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "Kasa" in wyjscie
    assert "Przychody ze sprzedaży usług" in wyjscie


def test_cli_okres_dluzszy_niz_rok_z_podstawa_jest_dopuszczalny(repo: Path, capsys):
    """Okres ponad 12 miesięcy przechodzi tylko z podstawą (art. 3 ust. 1 pkt 9 UoR, odmowa bez niej
    w `test_ksiegi_okres.py`). Podstawa idzie do dziennika, a program jej nie sprawdza."""
    assert (
        _uruchom(
            repo, "ksiegi", "okres", "otworz",
            "--nazwa", "pierwszy",
            "--od", "2026-07-14", "--do", "2027-12-31",
            "--podstawa-dluzszego-okresu", "pierwszy okres spółki od 14.07.2026",
        )
        == 0
    )
    _uruchom(repo, "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2026-07-14")
    wyjscie = capsys.readouterr().out
    assert "536 dni" in wyjscie
    assert "Podstawa zapisana w dzienniku: pierwszy okres spółki od 14.07.2026" in wyjscie


# ---------------------------------------------------------------------
# Rozrachunki przez warstwę usług
#
# Moduł domenowy ma własny plik testów (`test_ksiegi_rozrachunki.py`).
# Tutaj sprawdzane jest wyłącznie to, czego tamten nie widzi: koperta
# kontekstu i znacznik podmiotu na nowych tabelach.
# ---------------------------------------------------------------------


def _zapis_faktury(conn: sqlite3.Connection, kontekst) -> tuple[str, int]:
    """Faktura sprzedaży na koncie analitycznym kontrahenta. Zwraca parę
    (numer konta, id zapisu rozrachunkowego)."""
    konto = uslugi_ksiegi.konto_rozrachunkowe_kontrahenta(
        conn, kontekst=kontekst, nip="1111111111", obowiazuje_od=_START
    )
    dekret_id = uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="FV 1/2027",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal("1230.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
            PozycjaDekretu("221", "Ma", Decimal("230.00")),
        ],
    )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
        (dekret_id, konto),
    ).fetchone()
    return konto, int(wiersz["id"])


def test_storno_faktury_przez_uslugi_domyka_rozrachunek(gotowa: sqlite3.Connection):
    """Faktura 1230 zł, storno dekretu przez `uslugi.ksiegi.stornuj_dekret` (ta sama droga co CLI,
    okno i strona). Rozrachunek zostaje zamknięty zapisem storna: pozostało 0,00 zł, a suma
    otwartych rozrachunków równa się saldu konta 200 (0,00 zł). Przed poprawką storno zostawiało
    rozrachunek otwarty na 1230,00 zł i różnicę -1230,00 zł."""
    kontekst = kontekst_testowy("faktura")
    _, zapis_faktury = _zapis_faktury(gotowa, kontekst)
    rozrachunek_id = uslugi_ksiegi.otworz_rozrachunek(
        gotowa, kontekst=kontekst, zapis_id=zapis_faktury, termin=date(2027, 3, 15)
    )
    dekret_faktury = int(
        gotowa.execute("SELECT dekret_id FROM zapis WHERE id = ?", (zapis_faktury,)).fetchone()[0]
    )

    uslugi_ksiegi.stornuj_dekret(
        gotowa,
        kontekst=kontekst_testowy("storno FV"),
        dekret_id=dekret_faktury,
        data_zaksiegowania=date(2027, 4, 1),
        opis="storno FV 1/2027",
    )

    assert uslugi_ksiegi.rozrachunek(gotowa, rozrachunek_id).pozostalo == Decimal("0.00")
    assert uslugi_ksiegi.rozliczenia_rozrachunku(gotowa, rozrachunek_id)[0].kwota == Decimal("1230.00")
    zgodnosc = uslugi_ksiegi.zgodnosc_rozrachunkow_z_ksiega(
        gotowa, na_dzien=date(2027, 4, 1), konto_syntetyczne="200"
    )
    assert zgodnosc.zgodne, zgodnosc.roznica


def test_storno_wplaty_przez_uslugi_cofa_rozliczenie_faktury(gotowa: sqlite3.Connection):
    """Wpłata 1230 zł rozlicza fakturę 1230 zł (pozostało 0,00). Storno wpłaty przez usługę
    usuwa powiązanie rozliczenia, więc faktura wraca do otwartych: pozostało 1230,00 zł, bez
    rozliczeń. Przed poprawką rozliczenie zostawało i faktura wyglądała na zapłaconą."""
    kontekst = kontekst_testowy("faktura i wpłata")
    konto, zapis_faktury = _zapis_faktury(gotowa, kontekst)
    rozrachunek_id = uslugi_ksiegi.otworz_rozrachunek(
        gotowa, kontekst=kontekst, zapis_id=zapis_faktury, termin=date(2027, 3, 15)
    )
    dekret_wplaty = uslugi_ksiegi.zaksieguj_dekret(
        gotowa,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 20),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Wpłata za FV 1/2027",
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal("1230.00")),
            PozycjaDekretu(konto, "Ma", Decimal("1230.00")),
        ],
    )
    zapis_wplaty = int(
        gotowa.execute(
            "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
            (dekret_wplaty, konto),
        ).fetchone()[0]
    )
    uslugi_ksiegi.rozlicz_rozrachunek(
        gotowa, kontekst=kontekst, rozrachunek_id=rozrachunek_id, zapis_id=zapis_wplaty
    )
    assert uslugi_ksiegi.rozrachunek(gotowa, rozrachunek_id).pozostalo == Decimal("0.00")

    uslugi_ksiegi.stornuj_dekret(
        gotowa,
        kontekst=kontekst_testowy("storno wpłaty"),
        dekret_id=dekret_wplaty,
        data_zaksiegowania=date(2027, 3, 25),
        opis="storno wpłaty",
    )

    assert uslugi_ksiegi.rozrachunek(gotowa, rozrachunek_id).pozostalo == Decimal("1230.00")
    assert uslugi_ksiegi.rozliczenia_rozrachunku(gotowa, rozrachunek_id) == []


def test_rozrachunek_na_cudzej_bazie_odmawia(gotowa: sqlite3.Connection):
    _, zapis_id = _zapis_faktury(gotowa, kontekst_testowy("przygotowanie"))
    obcy = kontekst_testowy("cudza baza", nip="1111111111")
    with pytest.raises(BazaError):
        uslugi_ksiegi.otworz_rozrachunek(
            gotowa, kontekst=obcy, zapis_id=zapis_id, termin=date(2027, 3, 15)
        )
    assert gotowa.execute("SELECT COUNT(*) FROM rozrachunek").fetchone()[0] == 0


def test_rozrachunek_i_rozliczenie_dostaja_znacznik_podmiotu(
    gotowa: sqlite3.Connection,
):
    """Nowe tabele stemplowane są wyzwalaczem, nie kodem —
    `uslugi.ksiegi` nie wymienia `entity_id` w żadnym INSERT-cie."""
    kontekst = kontekst_testowy("rozrachunki")
    konto, zapis_faktury = _zapis_faktury(gotowa, kontekst)
    rozrachunek_id = uslugi_ksiegi.otworz_rozrachunek(
        gotowa, kontekst=kontekst, zapis_id=zapis_faktury, termin=date(2027, 3, 15)
    )
    dekret_wplaty = uslugi_ksiegi.zaksieguj_dekret(
        gotowa,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 20),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Wpłata za FV 1/2027",
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal("500.00")),
            PozycjaDekretu(konto, "Ma", Decimal("500.00")),
        ],
    )
    gotowa.row_factory = sqlite3.Row
    zapis_wplaty = int(
        gotowa.execute(
            "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
            (dekret_wplaty, konto),
        ).fetchone()["id"]
    )
    uslugi_ksiegi.rozlicz_rozrachunek(
        gotowa,
        kontekst=kontekst,
        rozrachunek_id=rozrachunek_id,
        zapis_id=zapis_wplaty,
    )

    for tabela in ("rozrachunek", "rozliczenie_rozrachunku"):
        znaczniki = {
            w[0] for w in gotowa.execute(f"SELECT entity_id FROM {tabela}")
        }
        assert znaczniki == {NIP_TESTOWY}, tabela

    assert uslugi_ksiegi.rozrachunek(gotowa, rozrachunek_id).pozostalo == Decimal(
        "730.00"
    )


def test_rozliczenie_zostawia_slad_w_dzienniku_zdarzen(gotowa: sqlite3.Connection):
    """Rozliczenie wpłaty z rozrachunkiem zostawia wpis `rozliczenie_rozrachunku` z powodem i `command_id`
    polecenia. Bez zapisu w `rozlicz_rozrachunek` zapłata domykała fakturę bez śladu, a test tego nie widział."""
    kontekst = kontekst_testowy("otwarcie rozrachunku")
    konto, zapis_id = _zapis_faktury(gotowa, kontekst)
    rozrachunek_id = uslugi_ksiegi.otworz_rozrachunek(
        gotowa, kontekst=kontekst, zapis_id=zapis_id, termin=date(2027, 3, 15)
    )
    gotowa.row_factory = sqlite3.Row
    wpisy = gotowa.execute(
        "SELECT operacja, reason FROM dziennik_zdarzen WHERE encja = 'rozrachunek'"
    ).fetchall()
    assert [w["operacja"] for w in wpisy] == ["otwarcie_rozrachunku"]
    assert wpisy[0]["reason"] == "otwarcie rozrachunku"

    kontekst_wplaty = kontekst_testowy("wpłata za FV 1/2027")
    dekret_wplaty = uslugi_ksiegi.zaksieguj_dekret(
        gotowa,
        kontekst=kontekst_wplaty,
        data_operacji=date(2027, 3, 20),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Wpłata za FV 1/2027",
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal("1230.00")),
            PozycjaDekretu(konto, "Ma", Decimal("1230.00")),
        ],
    )
    zapis_wplaty = int(
        gotowa.execute(
            "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
            (dekret_wplaty, konto),
        ).fetchone()[0]
    )
    uslugi_ksiegi.rozlicz_rozrachunek(
        gotowa, kontekst=kontekst_wplaty, rozrachunek_id=rozrachunek_id, zapis_id=zapis_wplaty
    )

    wpisy = gotowa.execute(
        "SELECT operacja, reason, command_id FROM dziennik_zdarzen WHERE encja = 'rozliczenie_rozrachunku'"
    ).fetchall()
    assert [tuple(w) for w in wpisy] == [
        ("rozliczenie_rozrachunku", "wpłata za FV 1/2027", kontekst_wplaty.command_id)
    ]


def test_kotwica_rozrachunkow_dostepna_przez_uslugi(gotowa: sqlite3.Connection):
    kontekst = kontekst_testowy("kotwica")
    _, zapis_id = _zapis_faktury(gotowa, kontekst)
    uslugi_ksiegi.otworz_rozrachunek(
        gotowa, kontekst=kontekst, zapis_id=zapis_id, termin=date(2027, 3, 15)
    )
    wynik = uslugi_ksiegi.zgodnosc_rozrachunkow_z_ksiega(
        gotowa, na_dzien=_KONIEC, konto_syntetyczne="200"
    )
    wynik.sprawdz()
    assert wynik.suma_rozrachunkow == Decimal("1230.00")

    wiek = uslugi_ksiegi.wiekowanie(
        gotowa, na_dzien=date(2027, 4, 30), rodzaj="naleznosc"
    )
    assert wiek.po_terminie == Decimal("1230.00")


@pytest.mark.parametrize("data_do", [date(2028, 11, 30), date(2028, 12, 31)])
def test_okres_dluzszy_niz_23_miesiace_odmawia_bez_zapisu(conn: sqlite3.Connection, data_do: date):
    """Od 1.01.2027 do 30.11.2028 to 12 + 11 = 23 miesiące: przechodzi. Do 31.12.2028 to 24 miesiące: odmowa,
    bez wiersza. Liczby policzone ręcznie: (2028-2027)*12 + 11 - 1 + 1 = 23; (2028-2027)*12 + 12 - 1 + 1 = 24.
    """
    kontekst = kontekst_testowy("okres długi")
    if data_do == date(2028, 11, 30):
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa="2027-2028", data_od=_START, data_do=data_do,
            podstawa="okres po zmianie roku obrotowego (test)", pierwszy_po_zmianie_roku=True,
        )
        assert conn.execute("SELECT COUNT(*) FROM okres_obrotowy").fetchone()[0] == 1
        return
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa="2027-2028", data_od=_START, data_do=data_do
        )
    assert blad.value.kod == "ksiegi.okres_za_dlugi"
    assert conn.execute("SELECT COUNT(*) FROM okres_obrotowy").fetchone()[0] == 0


# =====================================================================
# Storno dekretu wpłaty: wpłatę zdejmuje się przez jej usunięcie, a storno sam dekret nie zdejmuje wpłaty
# =====================================================================


def _dekret_ostatniej_wplaty(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT dekret_id FROM wplata ORDER BY id DESC LIMIT 1").fetchone()[0])


def test_storno_dekretu_wplaty_skladek_bez_pliku_odmawia_przed_zapisem(spolka):
    """Wpłata składek 3815,67 zł (15.12.2026) zaksięgowana dekretem, bez pliku. Saldo konta 130 to Ma 3815,67 zł,
    czyli -381567 gr. Storno tego dekretu odmawia kodem `ksiegi.dekret_wplaty`, bo wpłatę usuwa się przez rejestr
    wpłat, a storno dekretu zostawiłoby ją z zapisem bez dekretu. Po odmowie saldo i dekret zostają bez zmian."""
    cfg, conn = spolka
    _zaplac(cfg, conn, data_tekst="2026-12-15", kwota_tekst=_SKLADKI_IX_02)
    dekret_id = _dekret_ostatniej_wplaty(conn)
    saldo_przed = conn.execute(
        "SELECT SUM(CASE strona WHEN 'Wn' THEN kwota_grosze ELSE -kwota_grosze END) FROM zapis WHERE konto_numer = '130'"
    ).fetchone()[0]
    assert saldo_przed == -381567

    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.stornuj_dekret(
            conn,
            kontekst=kontekst_testowy("storno wpłaty składek"),
            dekret_id=dekret_id,
            data_zaksiegowania=date(2026, 12, 16),
            opis="storno wpłaty składek",
        )
    assert exc.value.kod == "ksiegi.dekret_wplaty"
    assert "Usuń wpłatę" in str(exc.value)
    assert ksiegi_dziennik.dekret(conn, dekret_id)["status"] == "zatwierdzony"
    saldo_po = conn.execute(
        "SELECT SUM(CASE strona WHEN 'Wn' THEN kwota_grosze ELSE -kwota_grosze END) FROM zapis WHERE konto_numer = '130'"
    ).fetchone()[0]
    assert saldo_po == saldo_przed


def test_storno_dekretu_wplaty_z_wpisem_kpir_przechodzi_i_zostawia_wplate(spolka, monkeypatch):
    """Gdy wpłaty nie da się usunąć (tu: odmowa z `_sprawdz_usuniecie_wplaty`), storno przechodzi, a wpłata zostaje
    w rejestrze z dekretem stornowanym. Opis storna i dziennik zdarzeń mówią, że zapłatę trzeba zaksięgować ponownie."""
    cfg, conn = spolka
    _zaplac(cfg, conn, data_tekst="2026-12-15", kwota_tekst=_SKLADKI_IX_02)
    dekret_id = _dekret_ostatniej_wplaty(conn)
    wplata_id = int(conn.execute("SELECT id FROM wplata WHERE dekret_id = ?", (dekret_id,)).fetchone()[0])

    from eliczydlo.uslugi import podatki as uslugi_podatki

    def _wpis_kpir(conn_, wplata):
        raise NieprawidloweDaneError(
            "Wpłata ma wpis KPiR kol. 15. Program nie usuwa ani nie cofa tej wpłaty.", kod="podatki.wplata_wpis_kpir"
        )

    monkeypatch.setattr(uslugi_podatki, "_sprawdz_usuniecie_wplaty", _wpis_kpir)
    storno_id = uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno wpłaty z wpisem KPiR"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2026, 12, 16),
        opis="storno wpłaty z wpisem KPiR",
    )

    assert ksiegi_dziennik.dekret(conn, dekret_id)["status"] == "stornowany"
    assert ksiegi_dziennik.dekret(conn, storno_id)["opis"].endswith(
        f"Wpłata {wplata_id} zostaje w rejestrze i zapłatę trzeba zaksięgować ponownie."
    )
    assert conn.execute("SELECT dekret_id FROM wplata WHERE id = ?", (wplata_id,)).fetchone()[0] == dekret_id
    zdarzenia = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wplata_zostaje_po_stornie' AND encja_id = ?",
        (wplata_id,),
    ).fetchone()[0]
    assert zdarzenia == 1


def test_zdanie_o_wplacie_po_stornie_podaje_wplate_ktora_zostaje(spolka, monkeypatch):
    """Wpłata składek 3815,67 zł zaksięgowana dekretem, a jej usunięcie odmawia z powodu wpisu KPiR (odmowa
    `_sprawdz_usuniecie_wplaty` podmieniona; potwierdzenie przelewu nie blokuje usunięcia). Storno przechodzi, a wpłata dalej wskazuje stornowany dekret, więc odczyt
    po stornie zwraca zdanie z jej numerem: „Wpłata N zostaje w rejestrze i zapłatę trzeba zaksięgować ponownie.”
    Dla dekretu bez wpłaty, a także dla dekretu niestornowanego, odczyt zwraca None."""
    cfg, conn = spolka
    _zaplac(cfg, conn, data_tekst="2026-12-15", kwota_tekst=_SKLADKI_IX_02)
    dekret_id = _dekret_ostatniej_wplaty(conn)
    wplata_id = int(conn.execute("SELECT id FROM wplata WHERE dekret_id = ?", (dekret_id,)).fetchone()[0])

    from eliczydlo.uslugi import podatki as uslugi_podatki

    def _wpis_kpir(conn_, wplata):
        raise NieprawidloweDaneError(
            "Wpłata ma wpis KPiR kol. 15. Program nie usuwa ani nie cofa tej wpłaty.", kod="podatki.wplata_wpis_kpir"
        )

    monkeypatch.setattr(uslugi_podatki, "_sprawdz_usuniecie_wplaty", _wpis_kpir)
    assert uslugi_ksiegi.zdanie_o_wplacie_po_stornie(conn, dekret_id) is None
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno wpłaty z wpisem KPiR"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2026, 12, 16),
        opis="storno wpłaty z wpisem KPiR",
    )

    assert uslugi_ksiegi.zdanie_o_wplacie_po_stornie(conn, dekret_id) == (
        f"Wpłata {wplata_id} zostaje w rejestrze i zapłatę trzeba zaksięgować ponownie."
    )
    assert uslugi_ksiegi.zdanie_o_wplacie_po_stornie(conn, 999999) is None


def test_storno_dekretu_wynagrodzenia_dra_zostawia_pozycje_w_skrzynce(spolka):
    """Dekret wynagrodzenia płatnika DRA (V.02) stornowany: wiersz `wynagrodzenie_platnika_dra` przestaje wskazywać
    dekret i dostaje przyczynę braku „dekret N stornowany”, żeby Skrzynka pokazała pozycję. Przed poprawką `dekret_id`
    zostawał wskazany, a przyczyna była pusta. Wiersz wstawiony wprost, bo droga przez pełną listę płac nie jest tu
    przedmiotem testu."""
    cfg, conn = spolka
    dekret_id = ksiegi_dziennik.zaksieguj(
        conn,
        data_operacji=date(2026, 12, 15),
        data_zaksiegowania=date(2026, 12, 15),
        opis="DRA V.02",
        pozycje=[
            PozycjaDekretu("400", "Wn", Decimal("500.00")),
            PozycjaDekretu("225", "Ma", Decimal("500.00")),
        ],
    )
    zlozenie_id = int(
        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('zus_dra', 'ZUS DRA', '2026-12', '2027-01-10', 'przyjete', 'program')"
        ).lastrowid
        or 0
    )
    # Kwota i data zdarzenia są NOT NULL (migracja 0097); wartości jak w wierszu z przyjęcia V.02.
    conn.execute(
        "INSERT INTO wynagrodzenie_platnika_dra (okres, zlozenie_id, dekret_id, kwota, data_zdarzenia) "
        "VALUES ('2026-12', ?, ?, '500.00', '2027-01-10')",
        (zlozenie_id, dekret_id),
    )

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno wynagrodzenia DRA"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2026, 12, 16),
        opis="storno wynagrodzenia DRA",
    )

    wiersz = conn.execute(
        "SELECT dekret_id, przyczyna_braku FROM wynagrodzenie_platnika_dra WHERE okres = '2026-12'"
    ).fetchone()
    assert wiersz[0] is None
    assert wiersz[1] == f"dekret {dekret_id} stornowany"
    # Skrzynka pokazuje pozycję wynagrodzenia płatnika za 2026-12 z kwotą i przyczyną braku.
    (pozycja,) = uslugi_skrzynka._pozycje_wynagrodzenia_platnika_nieujetego(conn)
    assert pozycja.identyfikator == "kontrola:wynagrodzenie-platnika:2026-12"
    assert pozycja.tytul == "Wynagrodzenie płatnika 500.00 zł nie jest w księgach"
