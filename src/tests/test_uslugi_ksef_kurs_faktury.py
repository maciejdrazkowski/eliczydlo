"""Kurs NBP faktury KSeF, która przyszła bez kursu: `uslugi.ksef.uzupelnij_kurs_faktury`
i `uslugi.ksef.propozycja_kursu_faktury`.

Liczby policzone ręcznie: 100,00 EUR × 4,3100 = 431,00 zł (art. 11a ust. 2 PIT). Kurs bierze się
z 7.09.2026, czyli z dnia roboczego przed wystawieniem faktury 8.09.2026. Test sprawdza wiersz
w bazie, wpis w dzienniku i to, czy KPiR po uzupełnieniu liczy koszt, a nie samą odpowiedź funkcji."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import httpx
import pytest

from eliczydlo.bledy import KsefError
from eliczydlo.core import config, db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_ksef_pull import CONFIG_TOML
from tests.test_ksef_zakup_kurs_okres import _TABELA_NBP_7_09, _transport_nbp

_DZIEN_KURSU = "2026-09-07"


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "config.toml").write_text(CONFIG_TOML, encoding="utf-8")
    return config.wczytaj(tmp_path)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def _faktura(
    conn: sqlite3.Connection,
    *,
    nr: str = "EUR1",
    waluta: str = "EUR",
    netto: str = "100.00",
    zrodlo: str = "ksef",
    kurs_nbp: str | None = None,
    tabela_nbp: str | None = None,
    netto_pln: str | None = None,
    status: str = "niezaksiegowana",
    data_wystawienia: str = "2026-09-08",
) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, zrodlo,
            netto_pln, kurs_nbp, tabela_nbp, status_ksiegowania
        ) VALUES (?, ?, '1112223344', 'Dostawca Testowy', '1122003017', ?, ?, ?, ?, ?, '0.00', ?,
                  ?, 'zakup.xml', ?, ?, ?, ?, ?)
        """,
        (
            nr,
            f"FV/{nr}",
            data_wystawienia,
            f"{data_wystawienia}T10:00:00+00:00",
            f"{data_wystawienia}T10:00:05+00:00",
            f"{data_wystawienia}T10:00:05+00:00",
            netto,
            netto,
            waluta,
            zrodlo,
            netto_pln,
            kurs_nbp,
            tabela_nbp,
            status,
        ),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _wiersz(conn: sqlite3.Connection, faktura_id: int) -> tuple:
    # Usługa ustawia `row_factory` na Row, więc wynik zamieniamy na krotkę do porównania.
    return tuple(
        conn.execute(
            "SELECT kurs_nbp, tabela_nbp, netto_pln FROM faktura_zakupu WHERE id = ?", (faktura_id,)
        ).fetchone()
    )


def _uzupelnij(cfg, conn, faktura_id: int, kurs: str = "4,3100", tabela: str = "170/A/NBP/2026"):
    return uslugi_ksef.uzupelnij_kurs_faktury(
        cfg, conn, faktura_id, kurs=kurs, tabela=tabela, kontekst=kontekst_testowy()
    )


# --- zapis kursu ------------------------------------------------------------


def test_zapisuje_kurs_tabele_i_netto_pln_z_tym_samym_przeliczeniem_co_odbior(cfg, conn):
    f = _faktura(conn)

    netto_pln = _uzupelnij(cfg, conn, f)

    assert netto_pln == Decimal("431.00")
    assert _wiersz(conn, f) == ("4,3100", "170/A/NBP/2026", "431.00")


def test_zapis_kursu_zostaje_w_dzienniku(cfg, conn):
    f = _faktura(conn)

    _uzupelnij(cfg, conn, f)

    wpisy = conn.execute(
        "SELECT encja_id FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_kurs_uzupelniony'"
    ).fetchall()
    assert [w[0] for w in wpisy] == [f]


def test_po_uzupelnieniu_kpir_liczy_koszt_431_i_wpis_jest_w_miesiacu_wystawienia(cfg, conn):
    f = _faktura(conn)
    _uzupelnij(cfg, conn, f)

    wynik = kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-09", kolumna_kosztu="15")

    kol15 = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)
    ).fetchone()[0]
    assert Decimal(kol15) == Decimal("431.00")


def test_kurs_w_innym_zapisie_niz_w_tabeli_nbp_zostaje_czterema_miejscami(cfg, conn):
    f = _faktura(conn)

    _uzupelnij(cfg, conn, f, kurs="4.31")

    assert _wiersz(conn, f) == ("4,3100", "170/A/NBP/2026", "431.00")


# --- odmowy -----------------------------------------------------------------


@pytest.mark.parametrize("kurs", ["4,31000", "0", "-4,31", "abc", "4e3", ""])
def test_zly_kurs_odmawia_bez_zapisu(cfg, conn, kurs):
    f = _faktura(conn)

    with pytest.raises(KsefError) as blad:
        _uzupelnij(cfg, conn, f, kurs=kurs)

    assert blad.value.kod == "ksef.kurs_nieprawidlowy"
    assert _wiersz(conn, f) == (None, None, None)


@pytest.mark.parametrize("tabela", ["170/A/NBP/26", "", "170/B/NBP/2026", "NBP 170"])
def test_zla_tabela_odmawia_bez_zapisu(cfg, conn, tabela):
    f = _faktura(conn)

    with pytest.raises(KsefError) as blad:
        _uzupelnij(cfg, conn, f, tabela=tabela)

    assert blad.value.kod == "ksef.tabela_nbp_nieprawidlowa"
    assert _wiersz(conn, f) == (None, None, None)


def test_faktura_z_kursem_nie_dostaje_nowego(cfg, conn):
    f = _faktura(conn, kurs_nbp="4,3000", tabela_nbp="169/A/NBP/2026", netto_pln="430.00")

    with pytest.raises(KsefError) as blad:
        _uzupelnij(cfg, conn, f)

    assert blad.value.kod == "ksef.kurs_juz_jest"
    assert _wiersz(conn, f) == ("4,3000", "169/A/NBP/2026", "430.00")


@pytest.mark.parametrize(
    ("waluta", "zrodlo"),
    [("PLN", "ksef"), ("EUR", "poza_ksef")],
    ids=["faktura_w_pln", "zakup_spoza_ksef"],
)
def test_kurs_nie_dotyczy_faktury_w_pln_ani_zakupu_spoza_ksef(cfg, conn, waluta, zrodlo):
    f = _faktura(conn, waluta=waluta, zrodlo=zrodlo)

    with pytest.raises(KsefError) as blad:
        _uzupelnij(cfg, conn, f)

    assert blad.value.kod == "ksef.kurs_niepotrzebny"
    assert _wiersz(conn, f) == (None, None, None)


def test_zaksiegowana_faktura_nie_zmienia_sie(cfg, conn):
    f = _faktura(conn, status="zaksiegowana")

    with pytest.raises(KsefError) as blad:
        _uzupelnij(cfg, conn, f)

    assert blad.value.kod == "ksef.faktura_zaksiegowana"
    assert _wiersz(conn, f) == (None, None, None)


def test_brak_faktury_odmawia(cfg, conn):
    with pytest.raises(KsefError) as blad:
        _uzupelnij(cfg, conn, 999)

    assert blad.value.kod == "ksef.brak_faktury_zakupu"


# --- propozycja z NBP ---------------------------------------------------------


def test_propozycja_pyta_nbp_o_dzien_przed_wystawieniem_i_nic_nie_zapisuje(conn):
    f = _faktura(conn)
    zapytania: list[str] = []

    propozycja = uslugi_ksef.propozycja_kursu_faktury(
        conn, f, client=httpx.Client(transport=_transport_nbp({_DZIEN_KURSU: _TABELA_NBP_7_09}, zapytania))
    )

    assert [u.split("/tables/A/")[1].split("/")[0] for u in zapytania] == [_DZIEN_KURSU]
    assert propozycja.blad is None
    assert propozycja.kurs_do_wpisania == "4,3100"
    assert propozycja.tabela == "170/A/NBP/2026"
    assert _wiersz(conn, f) == (None, None, None)


def test_propozycja_bez_tabeli_w_nbp_zwraca_blad_i_nic_nie_zapisuje(conn):
    f = _faktura(conn)

    propozycja = uslugi_ksef.propozycja_kursu_faktury(
        conn, f, client=httpx.Client(transport=_transport_nbp({}, []))
    )

    assert propozycja.kurs is None
    assert propozycja.blad is not None
    assert _wiersz(conn, f) == (None, None, None)


# --- KPiR: miesiąc wpisu i polecenie przy braku kursu ----------------------------


def test_kpir_przyjmuje_wpis_w_pozniejszym_miesiacu_tego_samego_roku(cfg, conn):
    f = _faktura(conn)
    _uzupelnij(cfg, conn, f)

    wynik = kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-10", kolumna_kosztu="15")

    # 100,00 EUR x 4,3100 = 431,00 zl (koszt uproszczony, art. 22 ust. 4 PIT).
    assert wynik.koszt_w_kpir == Decimal("431.00")
    assert tuple(conn.execute("SELECT miesiac, rok FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()) == (
        "2026-10",
        2026,
    )


def test_kpir_odmawia_wpisu_w_roku_innym_niz_wystawienie(cfg, conn):
    f = _faktura(conn)
    _uzupelnij(cfg, conn, f)

    with pytest.raises(kpir_model.KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2027-01", kolumna_kosztu="15")

    assert blad.value.kod == "kpir.rok_inny_niz_wystawienia"
    assert "art. 22 ust. 4" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0


def test_kpir_odmawia_wpisu_przed_miesiacem_wystawienia(cfg, conn):
    f = _faktura(conn)
    _uzupelnij(cfg, conn, f)

    with pytest.raises(kpir_model.KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-08", kolumna_kosztu="15")

    assert blad.value.kod == "kpir.miesiac_przed_wystawieniem"
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0


def test_kpir_bez_kursu_odmawia_z_poleceniem_uzupelnienia(conn):
    f = _faktura(conn)

    with pytest.raises(kpir_model.KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-09", kolumna_kosztu="15")

    assert blad.value.kod == "kpir.brak_kursu_nbp"
    assert f"ksef uzupelnij-kurs --faktura-id {f}" in str(blad.value)
