"""Reguły konta kosztu zakupu dla spółki z o.o. (`ksiegi/reguly_konta.py`).

Dane fikcyjne. Dwie faktury zakupu od dostawcy 1111111111, dekretowane na konto 402 z prawem pełnym:
netto 1000,00 i 400,00 zł. Druga faktura stornowana wypada z historii.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.ksiegi import reguly_konta
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_rejestr_vat_model import plik_xml_zakupu
from tests.test_wycena_zobowiazan import spolka  # noqa: F401  (fixtura spółki 2027)

_NIP_DOSTAWCY = "1111111111"
_NIP_DRUGI = "5555555555"
_TERMIN = date(2027, 3, 24)
_WYSTAWIENIE = date(2027, 3, 10)
_STORNO = date(2027, 3, 11)


def _faktura(conn: sqlite3.Connection, numer: str, netto: str) -> int:
    """Faktura zakupu od dostawcy w PLN, VAT 23 %, z dokumentem w kartotece (jak przy imporcie z KSeF)."""
    sciezka_xml = plik_xml_zakupu(conn, f"zakup-{numer.replace('/', '-')}")
    kwota = Decimal(netto)
    vat = (kwota * Decimal("0.23")).quantize(Decimal("0.01"))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, hash_sha256_ksef,
            status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca sp. j.', ?, ?, ?, ?, ?, ?, ?, ?, 'PLN', ?, ?, 'ok')
        """,
        (
            f"KSEF-{numer}", numer, _NIP_DOSTAWCY, NIP_TESTOWY,
            _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(),
            _WYSTAWIENIE.isoformat(), float(kwota), float(vat), float(kwota + vat), sciezka_xml,
            f"hash-{numer}",
        ),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_zakupu', ?, ?, 'ksef', 'faktura_zakupu', ?)
        """,
        (numer, sciezka_xml, faktura_id),
    )
    conn.commit()
    return faktura_id


def _zakup(cfg, conn: sqlite3.Connection, faktura_id: int) -> int:
    """Dekretuje zakup na konto 402 z prawem pełnym; zwraca id dekretu zakupu."""
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zakup na koncie 402"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        kursy_client=None,
    )
    return wynik.dekret_id


def _liczba_regul(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM regula_konta_zakupu").fetchone()[0])


def test_historia_jednego_dostawcy(spolka):
    cfg, conn = spolka
    _zakup(cfg, conn, _faktura(conn, "FZ-HIST/1", "1000.00"))
    _zakup(cfg, conn, _faktura(conn, "FZ-HIST/2", "400.00"))

    historia = reguly_konta.historia_sprzedawcow(conn)[_NIP_DOSTAWCY]

    assert historia.decyzje == frozenset({("402", "pelne", None, None)})
    assert historia.najwyzsze_netto == Decimal("1000.00")
    assert historia.liczba == 2


def test_storno_wypada_z_historii(spolka):
    cfg, conn = spolka
    _zakup(cfg, conn, _faktura(conn, "FZ-STO/1", "1000.00"))
    dekret_drugiej = _zakup(cfg, conn, _faktura(conn, "FZ-STO/2", "400.00"))
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno drugiej faktury"),
        dekret_id=dekret_drugiej,
        data_zaksiegowania=_STORNO,
        opis="Storno drugiej faktury",
    )

    historia = reguly_konta.historia_sprzedawcow(conn)[_NIP_DOSTAWCY]

    assert historia.liczba == 1
    assert historia.najwyzsze_netto == Decimal("1000.00")


@pytest.mark.parametrize("konto", ["222", "130", "700", "640"])
def test_konto_nie_na_koszt_odmawia(spolka, konto):
    _cfg, conn = spolka

    with pytest.raises(KsiegiError) as blad:
        reguly_konta.wstaw(
            conn,
            sprzedawca_nip=_NIP_DOSTAWCY,
            konto_numer=konto,
            prawo="pelne",
            proporcja=None,
            podstawa=None,
            dzien=_TERMIN,
        )

    assert blad.value.kod == "ksiegi.regula_konto"
    assert _liczba_regul(conn) == 0


def test_konto_kosztu_przechodzi_do_zapisu(spolka):
    _cfg, conn = spolka

    reguly_konta.wstaw(
        conn, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="402", prawo="pelne",
        proporcja=None, podstawa=None, dzien=_TERMIN,
    )
    reguly_konta.wstaw(
        conn, sprzedawca_nip=_NIP_DRUGI, konto_numer="765", prawo="pelne",
        proporcja=None, podstawa=None, dzien=_TERMIN,
    )

    assert sorted(reguly_konta.reguly(conn)) == [_NIP_DOSTAWCY, _NIP_DRUGI]


def test_dodaj_i_usun_zapisuja_dziennik(spolka, monkeypatch):
    cfg, conn = spolka
    kontekst = kontekst_testowy("reguła konta kosztu")
    # Usługa bierze dzień z zegara, a konto 402 obowiązuje od 2027: dzień ustawia się jak w innych testach ksiąg.
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: _TERMIN)

    regula_id = uslugi_ksiegi.dodaj_regule_konta(
        cfg, conn, kontekst=kontekst, sprzedawca_nip=_NIP_DOSTAWCY, konto_numer="402", prawo="pelne"
    )
    assert [r.konto_numer for r in uslugi_ksiegi.pobierz_reguly_konta(cfg, conn)] == ["402"]

    uslugi_ksiegi.usun_regule_konta(cfg, conn, kontekst=kontekst, regula_id=regula_id)
    assert uslugi_ksiegi.pobierz_reguly_konta(cfg, conn) == []

    operacje = [
        r[0]
        for r in conn.execute(
            "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'regula_konta_zakupu' ORDER BY id"
        ).fetchall()
    ]
    assert operacje == ["regula_konta_zakupu_dodana", "regula_konta_zakupu_usunieta"]
