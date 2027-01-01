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
from eliczydlo.core import config as core_config
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import plik_xml_zakupu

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
    """Faktura zakupu bez żadnego zapisu w księgach: wiersz z KSeF i plik XML, bez którego dekret odmawia."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, ?, ?, ?, ?, '1000.00', '230.00', '1230.00',
                  'PLN', ?, 'ok')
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
            plik_xml_zakupu(conn, f"zakup-{numer.replace('/', '-')}"),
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


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z konfiguracją i otwartym okresem: dekret zakupu z wierszem rejestru VAT idzie tą samą drogą
    co okno i strona (`zadekretuj_fakture_zakupu`), a nie przez goły `dekretacja.zadekretuj`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    polaczenie = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(polaczenie, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC)
    osoba.ustal(polaczenie, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(polaczenie, kontekst=kontekst, obowiazuje_od=_START)
    yield cfg, polaczenie
    polaczenie.close()


def _zadekretuj_zwykla_droga(cfg, conn: sqlite3.Connection, faktura_id: int) -> int:
    """Dekret zakupu tak, jak robi to okno i strona: dekret i wiersz rejestru VAT w jednym wywołaniu."""
    return ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    ).dekret_id


def test_dwa_zapisy_blokuja_a_storno_jednego_bez_wycofania_wiersza_vat(spolka):
    """Dwie faktury zakupu zadekretowane zwykłą drogą (z wierszem rejestru VAT), dwa dokumenty o tym samym numerze
    i kontrahencie. Werdykt `duplikat` nie zdejmuje blokady, bo podwójny koszt jest w księdze. Storno jednego dekretu
    zostawia jego wiersz VAT, więc blokada zostaje. Dopiero wycofanie wiersza ją zdejmuje."""
    cfg, conn = spolka
    fa = _faktura_zakupu(conn, numer="FZ/2027/3")
    fb = _faktura_zakupu(conn, numer="FZ/2027/3-kopia")
    dok_a = _dokument_wskazujacy(conn, faktura_id=fa, hash_="hash-para-a", numer="FZ/2027/3")
    dok_b = _dokument_wskazujacy(conn, faktura_id=fb, hash_="hash-para-b", numer="FZ/2027/3")
    dekret_a = _zadekretuj_zwykla_droga(cfg, conn, fa)
    _zadekretuj_zwykla_droga(cfg, conn, fb)
    uslugi_dokumenty.oznacz_duplikat(conn, dok_a, dok_b, kontekst=kontekst_testowy())

    assert len(uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres="2027-03")) == 1

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno"),
        dekret_id=dekret_a,
        data_zaksiegowania=date(2027, 4, 1),
        opis="Storno FZ/2027/3",
    )

    assert len(uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres="2027-03")) == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fa,)
    ).fetchone()[0] == 1
    problemy = uslugi_rozliczenie._problemy_duplikatow(conn, "2027-03")
    assert len(problemy) == 1
    assert "python -m eliczydlo ksiegi dekret wycofaj-vat --dekret <id dekretu>" in problemy[0].rozwiazanie

    ksiegi_dokumenty.wycofaj_wiersz_vat_zakupu_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("wycofanie wiersza VAT"), dekret_id=dekret_a
    )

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


def test_odwiazanie_zdejmuje_powiazanie_i_zapisuje_wartosci_przed_i_po(spolka):
    """Błędne powiązanie bez zapisu w księgach da się cofnąć. Dziennik niesie wartości przed i po, więc widać,
    co było powiązane."""
    cfg, conn = spolka
    faktura = _faktura_zakupu(conn, numer="FZ/2027/6")
    dokument = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-odwiaz", numer="FZ/2027/6")

    uslugi_dokumenty.odwiaz(cfg, conn, dokument, kontekst=kontekst_testowy())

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


def test_odwiazanie_odmawia_gdy_faktura_ma_zapis_w_ksiegach(spolka):
    """Zapis w księgach oparty na dokumencie blokuje odwiązanie: najpierw storno, dopiero potem zdjęcie. Odmowa
    przed zmianą, więc powiązanie zostaje, a dziennik nie ma wpisu."""
    cfg, conn = spolka
    faktura = _faktura_zakupu(conn, numer="FZ/2027/7")
    dokument = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-odwiaz-zapis", numer="FZ/2027/7")
    _zadekretuj(conn, dokument_id=dokument, opis="Faktura zakupu FZ/2027/7")

    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.odwiaz(cfg, conn, dokument, kontekst=kontekst_testowy())

    assert blad.value.kod == "dokumenty.zapis_w_ksiegach"
    assert tuple(conn.execute("SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument,)).fetchone()) == (
        "faktura_zakupu",
        faktura,
    )
    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_odwiazany'").fetchone()[0] == 0

    dekretacja.stornuj_dokument(conn, dokument_id=dokument, data_zaksiegowania=date(2027, 4, 1), opis="Storno")
    uslugi_dokumenty.odwiaz(cfg, conn, dokument, kontekst=kontekst_testowy())
    assert conn.execute("SELECT encja_typ FROM dokument WHERE id = ?", (dokument,)).fetchone()[0] is None


def test_skan_dopiety_do_zaksiegowanej_faktury_odpina_sie_bez_storna(spolka):
    """G-2. Zapis w księgach stoi na dokumencie źródłowym (XML z KSeF, czynny dekret). Skan dopięty do tej samej faktury
    nie jest podstawą zapisu, więc odwiązanie go przechodzi, a źródło zostaje powiązane z fakturą i z zapisem.
    Dane fikcyjne."""
    cfg, conn = spolka
    faktura = _faktura_zakupu(conn, numer="FZ/2027/9")
    zrodlo = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-g2-zrodlo", numer="FZ/2027/9")
    _zadekretuj(conn, dokument_id=zrodlo, opis="Faktura zakupu FZ/2027/9")
    skan = conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, hash_sha256, sciezka, zrodlo,
                              encja_typ, encja_id)
        VALUES ('faktura_zakupu', 'FZ/2027/9', 'hash-g2-skan', 'skan.pdf', 'recznie',
                'faktura_zakupu', ?)
        """,
        (faktura,),
    ).lastrowid
    conn.commit()

    uslugi_dokumenty.odwiaz(cfg, conn, int(skan), kontekst=kontekst_testowy())

    assert tuple(conn.execute("SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (skan,)).fetchone()) == (
        None,
        None,
    )
    assert tuple(conn.execute("SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (zrodlo,)).fetchone()) == (
        "faktura_zakupu",
        faktura,
    )
    assert _predykat(conn, faktura) is True


def test_odwiazanie_zrodla_zaksiegowanej_faktury_podaje_dosłowne_kroki(spolka):
    """G-2. Odmowa może iść z dwóch powodów i każdy ma swój krok. Przy czynnym dekrecie na źródle kroki to storno.
    Po stornie zapis zostaje w wierszu rejestru VAT zakupu, więc źródło nadal blokuje, a krokiem jest wycofanie wiersza,
    bez kolejnego storna (dekretu już nie ma). Dane fikcyjne: netto 1000,00, VAT 230,00."""
    cfg, conn = spolka
    faktura = _faktura_zakupu(conn, numer="FZ/2027/10")
    zrodlo = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-g2-kroki", numer="FZ/2027/10")
    dekret = _zadekretuj_zwykla_droga(cfg, conn, faktura)

    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.odwiaz(cfg, conn, zrodlo, kontekst=kontekst_testowy())
    assert blad.value.kod == "dokumenty.zapis_w_ksiegach"
    komunikat = str(blad.value)
    assert "jego czynny dekret księguje tę encję" in komunikat
    assert "najpierw storno dekretu: `python -m eliczydlo ksiegi dekret storno --dekret <id dekretu>" in komunikat

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno"),
        dekret_id=dekret,
        data_zaksiegowania=date(2027, 4, 1),
        opis="Storno FZ/2027/10",
    )
    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.odwiaz(cfg, conn, zrodlo, kontekst=kontekst_testowy())
    komunikat = str(blad.value)
    assert "jest dokumentem źródłowym faktury" in komunikat
    assert "python -m eliczydlo ksiegi dekret wycofaj-vat --dekret <id dekretu>" in komunikat
    assert "storno dekretu" not in komunikat


@pytest.fixture
def jdg(tmp_path: Path):
    """JDG na KPiR: tor bez dekretów, więc odmowa `odwiaz` nie może podać polecenia storna ani wycofania VAT."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowy JDG",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    polaczenie = db.polacz(wynik.sciezka_bazy)
    yield cfg, polaczenie
    polaczenie.close()


def test_jdg_odmowa_odwiazania_mowi_gdzie_zapis_stoi_bez_polecen_dekretowych(jdg):
    """Zaksięgowana faktura zakupu w JDG: zapis stoi w KPiR, więc odmowa mówi to i że program go nie zdejmuje.
    Storna i wycofania VAT nie podaje, bo JDG nie ma dekretów, a polecenie `ksiegi dekret` nie dałoby się wykonać.
    Dane fikcyjne."""
    cfg, conn = jdg
    faktura = _faktura_zakupu(conn, numer="FZ/2027/11")
    zrodlo = _dokument_wskazujacy(conn, faktura_id=faktura, hash_="hash-jdg-kpir", numer="FZ/2027/11")
    conn.execute("UPDATE faktura_zakupu SET status_ksiegowania = 'zaksiegowana' WHERE id = ?", (faktura,))
    conn.commit()

    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.odwiaz(cfg, conn, zrodlo, kontekst=kontekst_testowy())

    assert blad.value.kod == "dokumenty.zapis_w_ksiegach"
    komunikat = str(blad.value)
    assert "Zapis stoi w KPiR i w rejestrze VAT, a program go nie zdejmuje." in komunikat
    assert "ksiegi dekret" not in komunikat
    assert "storno" not in komunikat
    assert conn.execute("SELECT encja_typ FROM dokument WHERE id = ?", (zrodlo,)).fetchone()[0] == "faktura_zakupu"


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
