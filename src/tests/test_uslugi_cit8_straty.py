"""Straty CIT z lat ubiegłych w bazie: zapis, odliczenie i odmowy usługi (art. 7 ust. 5 ustawy o CIT).

Liczby ręcznie z przepisu: w roku najwyżej 50% straty (pkt 1), a jednorazowo do 5 000 000 zł raz dla
straty (pkt 2), obie drogi w dowolnej kolejności, a odliczenie w ciągu pięciu kolejnych lat po roku powstania. Odmowa idzie przed zapisem,
więc przy odmowie tabela `cit_odliczenie_straty` zostaje pusta.

Limit 50% nie zależy od dochodu roku odliczenia: dochód sprawdza generator zeznania
(`uslugi.cit8.eksport`), a ten test sprawdza tylko limity straty."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.uslugi import cit8 as uslugi_cit8
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy


@pytest.fixture
def spolka(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    yield conn, core_config.wczytaj(tmp_path / "spolka")
    conn.close()


def _zapisz(conn, cfg, rok_powstania: int, kwota: str) -> None:
    uslugi_cit8.zapisz_strate(
        cfg, conn, kontekst=kontekst_testowy("strata CIT"), rok_powstania=rok_powstania, kwota_tekst=kwota
    )


def _odlicz(conn, cfg, *, rok_powstania: int, rok: int, kwota: str, jednorazowe: bool = False) -> None:
    uslugi_cit8.odlicz_strate(
        cfg,
        conn,
        kontekst=kontekst_testowy("odliczenie straty CIT"),
        rok_powstania=rok_powstania,
        rok=rok,
        kwota_tekst=kwota,
        jednorazowe=jednorazowe,
    )


def _liczba_odliczen(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM cit_odliczenie_straty").fetchone()[0]


def test_strata_zapisana_w_bazie_z_kwota_w_groszach(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    assert conn.execute("SELECT rok_powstania, kwota_grosze, zrodlo FROM cit_strata").fetchall() == [
        (2026, 10000000, "wpis_czlowieka")
    ]


def test_odliczenie_do_polowy_straty_przechodzi(spolka):
    # Strata 100 000 zł: w 2027 r. wolno 50% = 50 000 zł.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="50000,00")
    assert conn.execute("SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty").fetchall() == [
        (2027, 5000000, 0)
    ]


def test_odliczenie_powyzej_polowy_odmowa_bez_zapisu(spolka):
    # 50 001 zł to o grosz ponad 50% straty 100 000 zł; odmowa nie zostawia wiersza.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="50001,00")
    assert blad.value.kod == "podatki.cit_strata_limit"
    assert "50000.00" in str(blad.value)
    assert _liczba_odliczen(conn) == 0


def test_drugie_odliczenie_tej_straty_za_ten_sam_rok_odmowa_przed_zapisem(spolka):
    # Powtórka formularza z inną kwotą nie może dodać drugiego odliczenia za ten sam rok: jedno na rok i statę.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="30000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="20000,00")
    assert blad.value.kod == "podatki.cit_strata_duplikat"
    assert conn.execute("SELECT rok, kwota_grosze FROM cit_odliczenie_straty").fetchall() == [(2027, 3000000)]


def test_jednorazowe_do_5_mln_zl_przechodzi(spolka):
    # Strata 6 000 000 zł: jednorazowo wolno 5 000 000 zł (art. 7 ust. 5 pkt 2), nie 50%.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "6000000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="5000000,00", jednorazowe=True)
    assert conn.execute("SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty").fetchall() == [
        (2027, 500000000, 1)
    ]


def test_jednorazowe_ponad_5_mln_zl_odmowa_bez_zapisu(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "6000000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="5000000,01", jednorazowe=True)
    assert blad.value.kod == "podatki.cit_strata_limit"
    assert _liczba_odliczen(conn) == 0


def test_po_jednorazowym_reszta_w_kolejnych_latach(spolka):
    # Strata 12 000 000 zł z 2026 r.: 2027 jednorazowo 5 000 000 zł (pkt 2), 2028 najwyżej 6 000 000 zł
    # (50% straty), 2029 reszta 1 000 000 zł. Odmowa cofa zapis, więc po niej zostaje poprzedni stan.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "12000000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="5000000,00", jednorazowe=True)
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2028, kwota="6000000,01")
    assert blad.value.kod == "podatki.cit_strata_limit"
    _odlicz(conn, cfg, rok_powstania=2026, rok=2028, kwota="6000000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2029, kwota="1000000,01")
    assert blad.value.kod == "podatki.cit_strata_limit"
    _odlicz(conn, cfg, rok_powstania=2026, rok=2029, kwota="1000000,00")
    assert conn.execute(
        "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty ORDER BY rok"
    ).fetchall() == [(2027, 500000000, 1), (2028, 600000000, 0), (2029, 100000000, 0)]


def test_jednorazowe_po_rocznym_przechodzi(spolka):
    # Odliczenie roczne 1 000 zł za 2027 r. nie wyklucza jednorazowego za 2028 r.: jednorazowe do 5 000 000 zł.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "12000000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="1000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2028, kwota="5000000,00", jednorazowe=True)
    assert conn.execute(
        "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty ORDER BY rok"
    ).fetchall() == [(2027, 100000, 0), (2028, 500000000, 1)]


def test_drugie_jednorazowe_odmowa_bez_zapisu(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "12000000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="5000000,00", jednorazowe=True)
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2028, kwota="5000000,00", jednorazowe=True)
    assert blad.value.kod == "podatki.cit_strata_jednorazowe_drugi_raz"
    assert _liczba_odliczen(conn) == 1


def test_roczne_za_wczesniejszy_rok_po_jednorazowym_przechodzi(spolka):
    # Strata 8 000 000 zł z 2025 r., jednorazowo 3 000 000 zł za 2028 r., potem roczne 1 000 000 zł
    # za 2026 r. (wpis w odwrotnej kolejności): 50% straty to 4 000 000 zł, więc mieści się.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2025, "8000000,00")
    _odlicz(conn, cfg, rok_powstania=2025, rok=2028, kwota="3000000,00", jednorazowe=True)
    _odlicz(conn, cfg, rok_powstania=2025, rok=2026, kwota="1000000,00")
    assert conn.execute(
        "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty ORDER BY rok"
    ).fetchall() == [(2026, 100000000, 0), (2028, 300000000, 1)]


def test_reszta_po_jednorazowym_w_pozniejszym_roku_przechodzi(spolka):
    # Ta sama strata: 2029 r. zwykle do 4 000 000 zł (50% straty), mniej niż reszta 5 000 000 zł.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2025, "8000000,00")
    _odlicz(conn, cfg, rok_powstania=2025, rok=2028, kwota="3000000,00", jednorazowe=True)
    _odlicz(conn, cfg, rok_powstania=2025, rok=2029, kwota="4000000,00")
    assert conn.execute(
        "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty ORDER BY rok"
    ).fetchall() == [(2028, 300000000, 1), (2029, 400000000, 0)]


def test_piaty_rok_po_powstaniu_przechodzi_szosty_odmowa(spolka):
    # Strata z 2026 r.: odliczenie możliwe w latach 2027 do 2031 (pięć lat), w 2032 r. już nie.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2031, kwota="1000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2032, kwota="1000,00")
    assert blad.value.kod == "podatki.cit_strata_poza_okresem"
    assert _liczba_odliczen(conn) == 1


def test_termin_cit8_za_2026_to_31_03_2027():
    # Art. 27 ust. 1 ustawy o CIT: CIT-8 do końca trzeciego miesiąca po zakończeniu roku podatkowego.
    assert uslugi_skrzynka.termin_cit8(date(2026, 12, 31)) == date(2027, 3, 31)
