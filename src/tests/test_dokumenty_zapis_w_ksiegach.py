"""Zapis w księgach a samo powiązanie dokumentu.

Dokument wskazujący encję (`encja_typ`/`encja_id`) to dopiero wskazanie: pobranie z KSeF wiąże go od razu, przed
księgowaniem. Podwójny koszt istnieje dopiero wtedy, gdy obie faktury mają zapis w księgach. Te testy pilnują
trzech rzeczy: predykat rozróżnia wskazanie od zapisu, dwa zapisy blokują, a storno jednego zdejmuje blokadę.
Zapisy są prawdziwe (dekretacja i storno z `ksiegi.dekretacja`), nie wpisane wprost w tabelach dokumentu.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import DokumentyError
from eliczydlo.core import db
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.ksiegi import dekretacja, model, osoba, plan_kont
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_WYSTAWIENIE = date(2027, 3, 10)
_TERMIN = date(2027, 3, 24)
_NIP_DOSTAWCY = "1111111111"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "zapis.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_TESTOWY)
    model.otworz_okres(polaczenie, nazwa="2027", data_od=_START, data_do=_KONIEC)
    osoba.ustal(polaczenie, nazwa="Anna Testowa", od=_START)
    plan_kont.zasiej_plan_kont(polaczenie, obowiazuje_od=_START)
    yield polaczenie
    polaczenie.close()


def _faktura_zakupu(conn: sqlite3.Connection, *, numer: str) -> int:
    """Faktura zakupu bez żadnego zapisu w księgach: sam wiersz z KSeF."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, ?, ?, ?, ?, '1000.00', '230.00', '1230.00',
                  'PLN', 'zakup.xml', 'ok')
        """,
        (
            f"9999999999-{numer}-ABCDEF123456-Z1",
            numer,
            _NIP_DOSTAWCY,
            NIP_TESTOWY,
            _WYSTAWIENIE.isoformat(),
            _WYSTAWIENIE.isoformat(),
            _WYSTAWIENIE.isoformat(),
            _WYSTAWIENIE.isoformat(),
        ),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def _dokument_wskazujacy(conn: sqlite3.Connection, *, faktura_id: int, hash_: str, numer: str) -> int:
    """Dokument (plik) wskazujący fakturę. Samo wskazanie, bez dekretu."""
    cur = conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, hash_sha256,
                              sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_zakupu', ?, ?, ?, ?, ?, 'ksef', 'faktura_zakupu', ?)
        """,
        (numer, _NIP_DOSTAWCY, _WYSTAWIENIE.isoformat(), hash_, f"{hash_}.xml", faktura_id),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def _zadekretuj(conn: sqlite3.Connection, *, dokument_id: int, opis: str) -> None:
    dekretacja.zadekretuj(
        conn,
        wzor=dekretacja.schemat("zakup_krajowy"),
        kwoty=dekretacja.KwotyDokumentu(
            netto=Decimal("1000.00"), vat=Decimal("230.00"), brutto=Decimal("1230.00")
        ),
        data_operacji=_WYSTAWIENIE,
        data_zaksiegowania=_WYSTAWIENIE,
        opis=opis,
        nip=_NIP_DOSTAWCY,
        nazwa_kontrahenta="Dostawca sp. z o.o.",
        dokument_id=dokument_id,
        termin=_TERMIN,
        konta={"koszt": "402"},
    )


def _predykat(conn: sqlite3.Connection, faktura_id: int) -> bool:
    return dokumenty_model.zapisany_w_ksiegach(conn, encja_typ="faktura_zakupu", encja_id=faktura_id)


def test_samo_powiazanie_nie_jest_zapisem_w_ksiegach(conn):
    """Faktura wskazana przez dokument, ale bez dekretu i bez wpisu KPiR, nie ma zapisu. Stąd pobranie z KSeF,
    które wiąże dokument od razu, nie daje fałszywego kosztu."""
    faktura = _faktura_zakupu(conn, numer="FZ/2027/1")
    _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-wskazanie", numer="FZ/2027/1")

    assert _predykat(conn, faktura) is False


def test_dekret_jest_zapisem_a_storno_go_zdejmuje(conn):
    """Prawdziwy dekret zakupu to zapis, a storno dekretu cofa go bez zmiany wiersza faktury i dokumentu."""
    faktura = _faktura_zakupu(conn, numer="FZ/2027/2")
    dokument = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-dekret", numer="FZ/2027/2")
    _zadekretuj(conn, dokument_id=dokument, opis="Faktura zakupu FZ/2027/2")
    assert _predykat(conn, faktura) is True

    dekretacja.stornuj_dokument(
        conn, dokument_id=dokument, data_zaksiegowania=date(2027, 4, 1), opis="Storno FZ/2027/2"
    )

    assert _predykat(conn, faktura) is False
    wskazanie = conn.execute("SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)).fetchone()
    assert tuple(wskazanie) == ("faktura_zakupu", faktura)


def test_dwa_zapisy_blokuja_a_storno_jednego_zdejmuje_blokade(conn):
    """Dwie faktury z prawdziwymi dekretami, dwa dokumenty o tym samym numerze i kontrahencie. Werdykt `duplikat`
    nie zdejmuje blokady, bo podwójny koszt już jest w księdze. Storno jednego go zdejmuje."""
    fa = _faktura_zakupu(conn, numer="FZ/2027/3")
    fb = _faktura_zakupu(conn, numer="FZ/2027/3-kopia")
    dok_a = _dokument_wskazujacy(conn, faktura_id=fa, hash_="hash-para-a", numer="FZ/2027/3")
    dok_b = _dokument_wskazujacy(conn, faktura_id=fb, hash_="hash-para-b", numer="FZ/2027/3")
    _zadekretuj(conn, dokument_id=dok_a, opis="Faktura zakupu FZ/2027/3")
    _zadekretuj(conn, dokument_id=dok_b, opis="Faktura zakupu FZ/2027/3 kopia")
    uslugi_dokumenty.oznacz_duplikat(conn, dok_a, dok_b, kontekst=kontekst_testowy())

    assert len(uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres="2027-03")) == 1

    dekretacja.stornuj_dokument(conn, dokument_id=dok_a, data_zaksiegowania=date(2027, 4, 1), opis="Storno")

    assert uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres="2027-03") == []


def test_powiazanie_bez_zapisu_z_werdyktem_duplikat_nie_blokuje(conn):
    """Dwa dokumenty powiązane z fakturami bez zapisu: werdykt `duplikat` nie tworzy podwójnego kosztu, więc para
    znika z listy rozstrzygnięć."""
    fa = _faktura_zakupu(conn, numer="FZ/2027/4")
    fb = _faktura_zakupu(conn, numer="FZ/2027/4-kopia")
    dok_a = _dokument_wskazujacy(conn, faktura_id=fa, hash_="hash-bez-a", numer="FZ/2027/4")
    dok_b = _dokument_wskazujacy(conn, faktura_id=fb, hash_="hash-bez-b", numer="FZ/2027/4")
    uslugi_dokumenty.oznacz_duplikat(conn, dok_a, dok_b, kontekst=kontekst_testowy())

    assert uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres="2027-03") == []


def test_odwiazanie_zdejmuje_powiazanie_i_zapisuje_wartosci_przed_i_po(conn):
    """Błędne powiązanie bez zapisu w księgach da się cofnąć. Dziennik niesie wartości przed i po, więc widać,
    co było powiązane."""
    faktura = _faktura_zakupu(conn, numer="FZ/2027/6")
    dokument = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-odwiaz", numer="FZ/2027/6")

    uslugi_dokumenty.odwiaz(conn, dokument, kontekst=kontekst_testowy())

    assert tuple(conn.execute("SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)).fetchone()) == (
        None,
        None,
    )
    dziennik = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'dokument_odwiazany'"
    ).fetchall()
    assert len(dziennik) == 1
    assert json.loads(dziennik[0][0]) == {"encja_typ": "faktura_zakupu", "encja_id": faktura}
    assert json.loads(dziennik[0][1])["encja_id"] is None


def test_odwiazanie_odmawia_gdy_faktura_ma_zapis_w_ksiegach(conn):
    """Zapis w księgach oparty na dokumencie blokuje odwiązanie: najpierw storno, dopiero potem zdjęcie. Odmowa
    przed zmianą, więc powiązanie zostaje, a dziennik nie ma wpisu."""
    faktura = _faktura_zakupu(conn, numer="FZ/2027/7")
    dokument = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-odwiaz-zapis", numer="FZ/2027/7")
    _zadekretuj(conn, dokument_id=dokument, opis="Faktura zakupu FZ/2027/7")

    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.odwiaz(conn, dokument, kontekst=kontekst_testowy())

    assert blad.value.kod == "dokumenty.zapis_w_ksiegach"
    assert tuple(conn.execute("SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)).fetchone()) == (
        "faktura_zakupu",
        faktura,
    )
    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_odwiazany'").fetchone()[0] == 0

    dekretacja.stornuj_dokument(conn, dokument_id=dokument, data_zaksiegowania=date(2027, 4, 1), opis="Storno")
    uslugi_dokumenty.odwiaz(conn, dokument, kontekst=kontekst_testowy())
    assert conn.execute("SELECT encja_typ FROM dokument WHERE id = ?", (dokument,)).fetchone()[0] is None


def test_dwa_dokumenty_jednej_faktury_to_jeden_koszt(conn):
    """XML i PDF tej samej faktury wskazują tę samą encję. To jeden koszt, więc para nie jest kandydatem na
    duplikat nawet bez werdyktu, zanim i po zapisie."""
    faktura = _faktura_zakupu(conn, numer="FZ/2027/5")
    dok_xml = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-xml", numer="FZ/2027/5")
    dok_pdf = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-pdf", numer="FZ/2027/5")
    _zadekretuj(conn, dokument_id=dok_xml, opis="Faktura zakupu FZ/2027/5")
    assert _predykat(conn, faktura) is True
    assert dok_pdf != dok_xml

    assert uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres="2027-03") == []
