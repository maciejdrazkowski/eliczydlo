"""Zawieszenie działalności spółki wpisywane do KRS (`okres_zawieszenia`, rejestr `krs`).

Spółka zawiesza działalność w KRS, nie w CEIDG: okres ma koniec i trwa od 30 dni
do 24 miesięcy (ustawa Prawo przedsiębiorców, art. 23 ust. 2). Wartości liczone
ręcznie z przepisu, w komentarzach przy testach.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy

_START = date(2027, 1, 1)


def _zaloz(tmp_path: Path, forma: str, nip: str):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / forma,
        kontekst=kontekst_testowy("założenie podmiotu", nip=nip),
        nip=nip,
        nazwa="Testowy podmiot zawieszenia",
        data_rozpoczecia=_START,
        forma_prawna=forma,
    )
    cfg: Konfiguracja = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn: sqlite3.Connection = db.polacz(wynik.sciezka_bazy)
    return cfg, conn


@pytest.fixture
def spolka(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "sp_zoo", NIP_TESTOWY_SPOLKA)
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "jdg", NIP_TESTOWY)
    yield cfg, conn
    conn.close()


def _kontekst():
    return kontekst_testowy("zawieszenie działalności", nip=NIP_TESTOWY_SPOLKA)


def _wiersze(conn: sqlite3.Connection) -> list[tuple[str, str | None, str]]:
    return [
        (str(w[0]), None if w[1] is None else str(w[1]), str(w[2]))
        for w in conn.execute("SELECT od, do, rejestr FROM okres_zawieszenia ORDER BY od")
    ]


def test_zawieszenie_spolki_bez_konca_odmawia_bez_zapisu(spolka):
    """KRS nie zna zawieszenia bezterminowego: brak daty końca to odmowa, a wiersz nie powstaje."""
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError, match="ma koniec"):
        uslugi_zawieszenie.dodaj(
            cfg, conn, _kontekst(), od_tekst="2027-02-01", do_tekst=None, podstawa="wpis KRS 1/2027"
        )
    assert _wiersze(conn) == []


def test_zawieszenie_spolki_do_24_miesiecy_wlacznie(spolka):
    """Od 1.02.2027 najdalej 24 miesiące: koniec 31.01.2029 (1.02.2029 minus dzień) przechodzi,
    1.02.2029 odmawia. Wiersz dostaje rejestr `krs`."""
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError, match="24 miesięcy"):
        uslugi_zawieszenie.dodaj(
            cfg, conn, _kontekst(), od_tekst="2027-02-01", do_tekst="2029-02-01", podstawa="wpis KRS 1/2027"
        )
    assert _wiersze(conn) == []

    uslugi_zawieszenie.dodaj(
        cfg, conn, _kontekst(), od_tekst="2027-02-01", do_tekst="2029-01-31", podstawa="wpis KRS 1/2027"
    )
    assert _wiersze(conn) == [("2027-02-01", "2029-01-31", "krs")]


def test_zawieszenie_spolki_co_najmniej_30_dni(spolka):
    """Od 2.02.2027 do 28.02.2027 to 27 dni włącznie: odmowa (art. 23 ust. 2, 30 dni)."""
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError, match="27 dni"):
        uslugi_zawieszenie.dodaj(
            cfg, conn, _kontekst(), od_tekst="2027-02-02", do_tekst="2027-02-28", podstawa="wpis KRS 1/2027"
        )
    assert _wiersze(conn) == []


def test_zawieszenie_spolki_pelny_luty_przechodzi(spolka):
    """Art. 23 ust. 3 (wyłącznie pełny luty) obowiązuje też dla spółki w KRS: 1.02.2027 do 28.02.2027 przechodzi."""
    cfg, conn = spolka
    uslugi_zawieszenie.dodaj(
        cfg, conn, _kontekst(), od_tekst="2027-02-01", do_tekst="2027-02-28", podstawa="wpis KRS 1/2027"
    )
    assert _wiersze(conn) == [("2027-02-01", "2027-02-28", "krs")]


def test_zawieszenie_spolki_wylacza_dzien_dla_skutkow_w_programie(spolka):
    """Zawieszenie 1.02 do 31.03.2027 (59 dni): w jego dniu `czy_zawieszona` mówi tak,
    a za dzień po końcu nie. Tej funkcji używa wystawianie faktury (art. 25 ust. 1)."""
    cfg, conn = spolka
    uslugi_zawieszenie.dodaj(
        cfg, conn, _kontekst(), od_tekst="2027-02-01", do_tekst="2027-03-31", podstawa="wpis KRS 1/2027"
    )
    assert podatki_profil.czy_zawieszona(conn, date(2027, 2, 10)) is True
    assert podatki_profil.czy_zawieszona(conn, date(2027, 4, 1)) is False


def test_vat_nie_dotyczy_spolki_wymienia_zawieszenie_w_krs(spolka):
    """Spółka czynna z zawieszeniem wpisanym do KRS na cały luty 2027, bez zdarzeń VAT. Tekst „VAT nie dotyczy”
    ma podać zawieszenie jako przyczynę, a nie tylko zwolnienie albo brak rejestracji z kartoteki statusu VAT."""
    cfg, conn = spolka
    uslugi_zawieszenie.dodaj(
        cfg, conn, _kontekst(), od_tekst="2027-02-01", do_tekst="2027-02-28", podstawa="wpis KRS 1/2027"
    )
    tekst = uslugi_ksiegi_dokumenty.tekst_vat_nie_dotyczy(cfg)
    assert "zawieszona" in tekst
    assert "KRS" in tekst


def test_zawieszenie_jdg_bez_konca_dalej_dziala(jdg):
    """Jednoosobowa działalność nadal wpisuje zawieszenie bezterminowe do CEIDG (rejestr `ceidg`)."""
    cfg, conn = jdg
    uslugi_zawieszenie.dodaj(cfg, conn, kontekst_testowy("zawieszenie JDG", nip=NIP_TESTOWY), od_tekst="2027-02-01", do_tekst=None, podstawa="wniosek CEIDG 1/2027")
    assert _wiersze(conn) == [("2027-02-01", None, "ceidg")]
