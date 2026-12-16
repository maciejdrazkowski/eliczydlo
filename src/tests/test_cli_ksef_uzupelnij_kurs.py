"""`ksef uzupelnij-kurs` z wiersza poleceń: propozycja z NBP bez zapisu, zapis kursu z tabeli
przepisanej przez człowieka i to, co z tego widzi `kpir zaksieguj zakup`.

Sieć jest zamieniona na atrapę `kursy.nbp.pobierz` (testy nie wychodzą do api.nbp.pl). Liczby:
100,00 EUR × 4,3100 = 431,00 zł, dzień kursu 7.09.2026 dla wystawienia 8.09.2026."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kursy import nbp
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow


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
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd, status_ksiegowania, zrodlo
        ) VALUES (1, 'KSEF-EUR-1', 'FV/EUR/09/2026', '1112223344', 'Dostawca Testowy',
                  ?, '2026-09-08', '2026-09-08', '2026-09-08', '2026-09-08',
                  '100.00', '0.00', '100.00', 'EUR', 'x.xml', 'ok', 'niezaksiegowana', 'ksef')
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


def _kurs_w_bazie(repo: Path) -> tuple:
    conn = _polaczenie(repo)
    try:
        return conn.execute(
            "SELECT kurs_nbp, tabela_nbp, netto_pln FROM faktura_zakupu WHERE id = 1"
        ).fetchone()
    finally:
        conn.close()


@pytest.fixture
def nbp_atrapa(monkeypatch):
    """Kurs NBP z dnia 7.09.2026 bez sieci. Zwraca listę dni, o które pytała usługa."""
    pytania: list[date] = []

    def pobierz(waluta, na_dzien, client=None, *, tylko_ten_dzien=False):
        pytania.append(na_dzien)
        return nbp.WynikKursu(
            waluta=waluta,
            na_dzien=na_dzien,
            kurs=Decimal("4.3100"),
            tabela="170/A/NBP/2026",
            data_publikacji=date(2026, 9, 7),
        )

    monkeypatch.setattr(nbp, "pobierz", pobierz)
    return pytania


def test_bez_kursu_pokazuje_propozycje_z_dnia_przed_wystawieniem_i_nic_nie_zapisuje(repo, nbp_atrapa, capsys):
    assert _uruchom(repo, "ksef", "uzupelnij-kurs", "--faktura-id", "1") == 0

    assert nbp_atrapa == [date(2026, 9, 8)]
    wyjscie = capsys.readouterr().out
    assert "kurs 4,3100 (tabela 170/A/NBP/2026 z dnia 2026-09-07)" in wyjscie
    assert "ksef uzupelnij-kurs --faktura-id 1 --kurs 4,3100 --tabela 170/A/NBP/2026" in wyjscie
    assert _kurs_w_bazie(repo) == (None, None, None)


def test_zapis_kursu_z_tabela_przelicza_netto_w_zlotych(repo, capsys):
    assert (
        _uruchom(
            repo, "ksef", "uzupelnij-kurs", "--faktura-id", "1", "--kurs", "4,3100", "--tabela", "170/A/NBP/2026"
        )
        == 0
    )

    assert _kurs_w_bazie(repo) == ("4,3100", "170/A/NBP/2026", "431.00")
    assert "431.00 zł" in capsys.readouterr().out


def test_kurs_bez_tabeli_konczy_sie_bledem_i_nic_nie_zapisuje(repo, capsys):
    assert _uruchom(repo, "ksef", "uzupelnij-kurs", "--faktura-id", "1", "--kurs", "4,3100") == 1

    assert "podaj --kurs i --tabela razem" in capsys.readouterr().out
    assert _kurs_w_bazie(repo) == (None, None, None)


def test_zla_tabela_konczy_sie_bledem_i_nic_nie_zapisuje(repo, capsys):
    assert (
        _uruchom(
            repo, "ksef", "uzupelnij-kurs", "--faktura-id", "1", "--kurs", "4,3100", "--tabela", "170/A/NBP/26"
        )
        == 1
    )

    assert "BŁĄD" in capsys.readouterr().out
    assert _kurs_w_bazie(repo) == (None, None, None)


def test_kpir_zaksieguje_koszt_431_po_uzupelnieniu_kursu_z_cli(repo):
    assert (
        _uruchom(
            repo, "ksef", "uzupelnij-kurs", "--faktura-id", "1", "--kurs", "4,3100", "--tabela", "170/A/NBP/2026"
        )
        == 0
    )

    assert _uruchom(repo, "kpir", "zaksieguj", "zakup", "--faktura-id", "1", "--miesiac", "2026-09") == 0

    conn = _polaczenie(repo)
    try:
        kol15 = conn.execute(
            "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = 1"
        ).fetchone()[0]
    finally:
        conn.close()
    assert Decimal(kol15) == Decimal("431.00")


def test_kpir_odmawia_wpisu_w_pazdzierniku_i_wskazuje_miesiac_wystawienia(repo, capsys):
    _uruchom(
        repo, "ksef", "uzupelnij-kurs", "--faktura-id", "1", "--kurs", "4,3100", "--tabela", "170/A/NBP/2026"
    )

    assert _uruchom(repo, "kpir", "zaksieguj", "zakup", "--faktura-id", "1", "--miesiac", "2026-10") == 1

    assert "art. 22 ust. 6b" in capsys.readouterr().out
