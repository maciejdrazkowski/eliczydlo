"""Korekta zakupu w KPiR: koszt w miesiącu otrzymania korekty (art. 22 ust. 7c
ustawy o PIT) i nadwyżka ponad koszty miesiąca jako przychód (art. 22 ust. 7d).

Oczekiwane wartości liczone ręcznie z przepisu: zakup 1000 zł netto w 12.2026,
korekta 300 zł netto otrzymana 10.03.2027 (KSeF, dzień w Polsce: 10.03.2027).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

ZERO = Decimal("0")


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def conn_uslugi(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _wstaw_fakture(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str,
    netto: str,
    data_wystawienia: str,
    data_przyjecia_ksef: str,
    rodzaj_faktury: str | None = None,
    data_nadania: str | None = None,
    sciezka_xml: str = "x.xml",
) -> int:
    """Faktura zakupu z KSeF. VAT nie wchodzi do kosztu (prawo do odliczenia
    pełne w domyślnym wywołaniu), więc koszt równa się `netto`. Dzień nadania numeru KSeF
    domyślnie równa się dacie wystawienia; od niego zależy miesiąc korekty."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, rodzaj_faktury, status_walidacji_xsd
        ) VALUES (?, ?, '1112223344', 'Dostawca Testowy', '1122003017',
                  ?, ?, ?, ?, ?, '0.00', ?, 'PLN', ?, ?, 'ok')
        """,
        (
            nr_ksef,
            f"FV/{nr_ksef}",
            data_wystawienia,
            data_przyjecia_ksef,
            data_nadania or data_wystawienia,
            data_wystawienia,
            netto,
            netto,
            sciezka_xml,
            rodzaj_faktury,
        ),
    )
    conn.commit()
    return cur.lastrowid


def _kolumny(conn: sqlite3.Connection, wpis_id: int) -> dict[str, str]:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    conn.row_factory = None
    return dict(wiersz)


def _remanenty(conn: sqlite3.Connection) -> None:
    for rok in (2026, 2027):
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=ZERO
        )


_NAMESPACE = "http://crd.gov.pl/wzor/2025/06/25/13775/"


def _xml_korekty(tmp_path, nazwa: str, nr_ksef_oryginalu: str) -> str:
    """XML korekty z `DaneFaKorygowanej`: program czyta z niego numer KSeF faktury, którą korekta koryguje."""
    sciezka = tmp_path / nazwa
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Faktura xmlns="{_NAMESPACE}"><Fa>'
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "</Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _zaksieguj_oryginal(
    conn: sqlite3.Connection, *, nr_ksef: str, netto: str = "1000.00", srodek_trwaly: bool = False
) -> int:
    """Zakup z KSeF ujęty w KPiR w 12.2026: ten koszt zmniejsza później korekta."""
    zakup = _wstaw_fakture(
        conn, nr_ksef=nr_ksef, netto=netto,
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    kpir_model.zaksieguj_fakture_zakupu(
        conn, zakup, miesiac="2026-12", kolumna_kosztu="15", srodek_trwaly=srodek_trwaly
    )
    return zakup


def test_korekta_bez_kosztow_w_miesiacu_otrzymania_idzie_do_przychodu(conn: sqlite3.Connection):
    _remanenty(conn)
    zakup = _wstaw_fakture(
        conn, nr_ksef="ZAK-1", netto="1000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    kpir_model.zaksieguj_fakture_zakupu(conn, zakup, miesiac="2026-12", kolumna_kosztu="15")
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-1", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
    )

    wynik = kpir_model.zaksieguj_fakture_zakupu(
        conn, korekta, miesiac="2027-03", kolumna_kosztu="15"
    )

    wpis = _kolumny(conn, wynik.wpis_id)
    # Rok wpisu to rok miesiąca otrzymania, nie rok wystawienia korekty.
    assert wpis["rok"] == 2027
    assert wpis["miesiac"] == "2027-03"
    # Marzec bez kosztów: koszt 0, a 300 zł zmniejszenia staje się przychodem (art. 22 ust. 7d).
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == ZERO
    assert Decimal(wpis["kol16_razem_wydatki"]) == ZERO
    assert Decimal(wpis["kol10_pozostale_przychody"]) == Decimal("300")
    assert Decimal(wpis["kol11_razem_przychod"]) == Decimal("300")
    assert wynik.przychod_w_kpir == Decimal("300")
    assert kpir_model.suma_przychodu(conn, "2027-03") == Decimal("300")
    assert kpir_model.suma_kosztow_do_dochodu(conn, "2027-03") == ZERO
    # Zakup z 12.2026 zostaje w swoim miesiącu, bez zmian.
    assert kpir_model.suma_kosztow_do_dochodu(conn, "2026-12") == Decimal("1000")


def test_korekta_obniza_koszty_miesiaca_gdy_sa_wystarczajace(conn: sqlite3.Connection):
    _remanenty(conn)
    zakup_marzec = _wstaw_fakture(
        conn, nr_ksef="ZAK-M", netto="500.00",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-05T08:00:00+00:00",
    )
    kpir_model.zaksieguj_fakture_zakupu(conn, zakup_marzec, miesiac="2027-03", kolumna_kosztu="15")
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-M", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-20", data_przyjecia_ksef="2027-03-20T08:00:00+00:00",
    )

    wynik = kpir_model.zaksieguj_fakture_zakupu(
        conn, korekta, miesiac="2027-03", kolumna_kosztu="15"
    )

    wpis = _kolumny(conn, wynik.wpis_id)
    # Koszty marca 500 zł pokrywają 300 zł zmniejszenia: wpis zmniejsza koszt, bez przychodu.
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("-300")
    assert Decimal(wpis["kol10_pozostale_przychody"]) == ZERO
    assert wynik.przychod_w_kpir == ZERO
    assert kpir_model.suma_kosztow_do_dochodu(conn, "2027-03") == Decimal("200")


def test_korekta_pokryta_czesciowo_daje_koszt_i_przychod(conn: sqlite3.Connection):
    _remanenty(conn)
    zakup_marzec = _wstaw_fakture(
        conn, nr_ksef="ZAK-C", netto="200.00",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-05T08:00:00+00:00",
    )
    kpir_model.zaksieguj_fakture_zakupu(conn, zakup_marzec, miesiac="2027-03", kolumna_kosztu="15")
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-C", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-20", data_przyjecia_ksef="2027-03-20T08:00:00+00:00",
    )

    wynik = kpir_model.zaksieguj_fakture_zakupu(
        conn, korekta, miesiac="2027-03", kolumna_kosztu="15"
    )

    wpis = _kolumny(conn, wynik.wpis_id)
    # 200 zł kosztów marca zostaje zmniejszone do zera, 100 zł nadwyżki idzie do przychodu.
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("-200")
    assert Decimal(wpis["kol10_pozostale_przychody"]) == Decimal("100")
    assert kpir_model.suma_kosztow_do_dochodu(conn, "2027-03") == ZERO
    assert kpir_model.suma_przychodu(conn, "2027-03") == Decimal("100")


def test_korekta_zwiekszajaca_koszt_ksiegowana_w_miesiacu_otrzymania(conn: sqlite3.Connection):
    _remanenty(conn)
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-UP", netto="100.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-20", data_przyjecia_ksef="2027-03-20T08:00:00+00:00",
    )

    wynik = kpir_model.zaksieguj_fakture_zakupu(
        conn, korekta, miesiac="2027-03", kolumna_kosztu="15"
    )

    wpis = _kolumny(conn, wynik.wpis_id)
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("100")
    assert Decimal(wpis["kol10_pozostale_przychody"]) == ZERO
    assert wynik.przychod_w_kpir == ZERO


def test_korekta_w_zlym_miesiacu_odmowa_bez_wpisu(conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path):
    """Usługa odmawia, gdy miesiąc nie jest miesiącem otrzymania korekty: koszt
    w miesiącu zakupu albo wystawienia byłby błędny (art. 22 ust. 7c)."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 7, 14), wartosc=ZERO, kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    _zaksieguj_oryginal(conn_uslugi, nr_ksef="ZAK-ZLY")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-ZLY", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-zly.xml", "ZAK-ZLY"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", kontekst=kontekst
        )

    assert blad.value.kod == "kpir.korekta_poza_miesiacem_otrzymania"
    assert "2027-03" in str(blad.value)
    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (korekta,),
    ).fetchone()[0]
    assert liczba == 0


def test_korekta_w_miesiacu_otrzymania_przez_usluge_pokazuje_przychod(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 7, 14), wartosc=ZERO, kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    _zaksieguj_oryginal(conn_uslugi, nr_ksef="ZAK-OK")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-OK", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-ok.xml", "ZAK-OK"),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", kontekst=kontekst
    )

    assert wynik.koszt_w_kpir == ZERO
    assert "300.00 zł" in wynik.opis_kosztu
    assert "art. 22 ust. 7d" in wynik.opis_kosztu
    wpis = conn_uslugi.execute(
        "SELECT miesiac, kol10_pozostale_przychody FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)
    ).fetchone()
    assert wpis[0] == "2027-03"
    assert Decimal(wpis[1]) == Decimal("300")


def test_cli_korekta_w_zlym_miesiacu_konczy_sie_bledem_bez_wpisu(tmp_path, capsys):
    """Polecenie `kpir zaksieguj zakup` odmawia kodem 1 i pokazuje miesiąc
    otrzymania; wpis KPiR nie powstaje."""
    from eliczydlo.__main__ import main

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
    oznacz_podmiot(conn)
    _remanenty(conn)
    _zaksieguj_oryginal(conn, nr_ksef="ZAK-CLI")
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-CLI", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-cli.xml", "ZAK-CLI"),
    )
    conn.close()

    kod = main(
        ["--config", str(tmp_path / "config.toml"), "kpir", "zaksieguj", "zakup",
         "--faktura-id", str(korekta), "--miesiac", "2026-12", "--kolumna", "15", "--odliczenie", "pelne"]
    )

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "2027-03" in wyjscie
    assert "art. 22 ust. 7c" in wyjscie
    conn = db.polacz(tmp_path / "dane" / "k.db")
    liczba = conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0]
    conn.close()
    assert liczba == 0


def test_korekta_miesiac_liczy_sie_od_nadania_numeru_ksef_nie_od_przyjecia(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Przyjęcie w KSeF 30.11.2026 (rano UTC), numer nadany 1.12.2026 (w nocy UTC, 1.12 w Polsce).
    # Rejestr VAT bierze dzień nadania numeru (art. 106na ust. 3), więc korekta wchodzi w 12.2026,
    # a 11.2026 jest odmową. Przed poprawką było odwrotnie: miesiąc liczył się z przyjęcia.
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 7, 14), wartosc=ZERO, kontekst=kontekst
    )
    _zaksieguj_oryginal(conn_uslugi, nr_ksef="ZAK-GRA")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-GRA", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-11-20", data_przyjecia_ksef="2026-11-30T10:00:00+00:00",
        data_nadania="2026-11-30T23:30:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-gra.xml", "ZAK-GRA"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-11", kolumna_kosztu="15", kontekst=kontekst
        )
    assert blad.value.kod == "kpir.korekta_poza_miesiacem_otrzymania"
    assert "2026-12" in str(blad.value)

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne", kontekst=kontekst
    )
    assert wynik.wpis_id is not None
    miesiac = conn_uslugi.execute(
        "SELECT miesiac FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)
    ).fetchone()[0]
    assert miesiac == "2026-12"


def test_korekta_srodka_powyzej_progu_bez_kosztu_odmowa(conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path):
    """Oryginał to 20 000 zł netto jako środek trwały: powyżej progu 10 000 zł koszt w KPiR wynosi 0
    (odpisy z ewidencji), więc korekta -5 000 zł nie ma czego zmniejszyć. Bez kosztu w KPiR korekta
    nie może iść jako przychód (art. 22 ust. 7c i 7d ustawy o PIT): usługa odmawia przed zapisem."""
    _remanenty(conn_uslugi)
    _zaksieguj_oryginal(conn_uslugi, nr_ksef="ZAK-SRODEK", netto="20000.00", srodek_trwaly=True)
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-SRODEK", netto="-5000.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-srodek.xml", "ZAK-SRODEK"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", kontekst=kontekst
        )

    assert blad.value.kod == "kpir.korekta_oryginalu_bez_kosztu"
    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (korekta,),
    ).fetchone()[0]
    assert liczba == 0


def test_korekta_oryginalu_nieznanego_w_programie_odmowa(conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path):
    """Korekta wskazuje ZAK-BRAK, którego program nie ma: nie wiadomo, czy koszt był w KPiR, więc odmowa."""
    _remanenty(conn_uslugi)
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BRAK", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-brak.xml", "ZAK-BRAK"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", kontekst=kontekst
        )

    assert blad.value.kod == "kpir.korekta_oryginal_nieznany"


def test_korekta_bledu_wchodzi_w_okres_oryginalu(conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path):
    """Oczywista omyłka w cenie: zakup 1000 zł netto w 12.2026, korekta -300 zł otrzymana w 03.2027.
    Z `korekta_bledu` koszt -300 zł idzie do 12.2026. Koszt tego miesiąca to 1000 zł, więc korekta
    mieści się w nim i przychodu nie ma (art. 22 ust. 7c ustawy o PIT)."""
    _remanenty(conn_uslugi)
    _zaksieguj_oryginal(conn_uslugi, nr_ksef="ZAK-BLAD", netto="1000.00")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BLAD", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-blad.xml", "ZAK-BLAD"),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", korekta_bledu=True,
        kontekst=kontekst,
    )

    wpis = conn_uslugi.execute(
        "SELECT miesiac, kol15_pozostale_wydatki, kol10_pozostale_przychody FROM kpir_wpis WHERE id = ?",
        (wynik.wpis_id,),
    ).fetchone()
    assert wpis[0] == "2026-12"
    assert Decimal(wpis[1]) == Decimal("-300")
    assert Decimal(wpis[2]) == ZERO


def test_korekta_bledu_poza_okresem_oryginalu_odmowa(conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path):
    """Flaga korekty błędu z miesiącem otrzymania (03.2027) zamiast okresu oryginału (12.2026): odmowa
    z podaniem właściwego miesiąca, wpis nie powstaje."""
    _remanenty(conn_uslugi)
    _zaksieguj_oryginal(conn_uslugi, nr_ksef="ZAK-BLAD2", netto="1000.00")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BLAD2", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-blad2.xml", "ZAK-BLAD2"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", korekta_bledu=True,
            kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_bledu_poza_okresem_oryginalu"
    assert "2026-12" in str(blad.value)
    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (korekta,),
    ).fetchone()[0]
    assert liczba == 0
