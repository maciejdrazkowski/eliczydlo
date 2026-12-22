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

from eliczydlo.bledy import KpirError, NieprawidloweDaneError
from eliczydlo.faktury.fa3 import _NS_MAIN
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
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


def _xml_korekty(tmp_path, nazwa: str, nr_ksef_oryginalu: str) -> str:
    """XML korekty z `DaneFaKorygowanej`: program czyta z niego numer KSeF faktury, którą korekta koryguje."""
    sciezka = tmp_path / nazwa
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Faktura xmlns="{_NS_MAIN}"><Fa>'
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
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst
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
        cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst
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
         "--faktura-id", str(korekta), "--miesiac", "2026-12", "--kolumna", "15", "--odliczenie", "pelne",
         "--przyczyna-korekty", "pozostale"]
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
            cfg, conn_uslugi, korekta, miesiac="2026-11", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst
        )
    assert blad.value.kod == "kpir.korekta_poza_miesiacem_otrzymania"
    assert "2026-12" in str(blad.value)

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty="pozostale", kontekst=kontekst
    )
    assert wynik.wpis_id is not None
    miesiac = conn_uslugi.execute(
        "SELECT miesiac FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)
    ).fetchone()[0]
    assert miesiac == "2026-12"


def _pierwotna_w_kpir(conn: sqlite3.Connection, cfg: Konfiguracja, kontekst) -> int:
    """Zakup KSeF 1000 zł netto z 10.12.2026, zaksięgowany w 12.2026 (koszt pierwotny, numer ZAK-PIER)."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=ZERO, kontekst=kontekst
    )
    zakup = _wstaw_fakture(
        conn, nr_ksef="ZAK-PIER", netto="1000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, zakup, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne", kontekst=kontekst
    )
    return zakup


def _korekta_z_xml(
    conn: sqlite3.Connection, tmp_path, *, nr_ksef: str, korygowana: str, netto: str = "-300.00"
) -> int:
    """Korekta KSeF na minus 300 zł netto, przyjęta 10.03.2027. XML FA(3) z DaneFaKorygowanej wskazuje
    fakturę `korygowana`: po tym numerze usługa wie, którą fakturę pierwotną koryguje."""
    korekta = _wstaw_fakture(
        conn, nr_ksef=nr_ksef, netto=netto, rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
    )
    sciezka = tmp_path / f"{nr_ksef}.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS_MAIN}"><Fa>'
        "<RodzajFaktury>KOR</RodzajFaktury>"
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{korygowana}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "</Fa></Faktura>",
        encoding="utf-8",
    )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), korekta))
    conn.commit()
    return korekta


def test_korekta_bledu_ksiegowana_w_miesiacu_pierwotnym_zmniejsza_koszt(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Błąd rachunkowy: zakup 1000 zł w 12.2026, korekta -300 zł przyjęta 10.03.2027. Art. 22 ust. 7c nie obejmuje
    # błędu, więc korekta wchodzi w 12.2026 i koszt tego miesiąca liczy się 1000 - 300 = 700 zł. Przed poprawką
    # program odmawiał każdego miesiąca innego niż 2027-03 i nie znał przyczyny.
    _pierwotna_w_kpir(conn_uslugi, cfg, kontekst)
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-BLAD", korygowana="ZAK-PIER")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    wpis = _kolumny(conn_uslugi, wynik.wpis_id)
    assert wpis["miesiac"] == "2026-12"
    assert wpis["rok"] == 2026
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("-300.00")
    assert Decimal(wpis["kol10_pozostale_przychody"]) == ZERO
    assert kpir_model.suma_kosztow_do_dochodu(conn_uslugi, "2026-12") == Decimal("700.00")
    # Opis wpisu (kol. 8) mówi, że to korekta błędu, a nie korekta z art. 22 ust. 7c.
    assert "błędu rachunkowego" in wpis["kol8_opis"]


def test_korekta_bledu_w_miesiacu_otrzymania_odmowa_z_miesiacem_pierwotnym(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    _pierwotna_w_kpir(conn_uslugi, cfg, kontekst)
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-BLAD", korygowana="ZAK-PIER")

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_bledu_poza_miesiacem_pierwotnym"
    assert "2026-12" in str(blad.value)
    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0]
    assert liczba == 0


def test_korekta_bledu_przy_zamknietym_miesiacu_pierwotnym_wchodzi_w_otrzymania_z_zerem(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Zakup 1000 zł netto w 12.2026, miesiąc zamknięty. Korekta błędu -300 zł przyjęta 10.03.2027: program nie zmienia
    # zamkniętego 12.2026, więc wpis idzie w 2027-03 z kosztem zero, a wynik mówi, że koszt 12.2026 zmniejsza się
    # o 300,00 zł do poprawy w PIT. Wpis w 2026-12 jest odmową, nie cichą zmianą zamkniętego miesiąca.
    _pierwotna_w_kpir(conn_uslugi, cfg, kontekst)
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    kpir_zamkniecie.zamknij_miesiac(conn_uslugi, "2026-12")
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-BLAD", korygowana="ZAK-PIER")

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
        )
    assert blad.value.kod == "kpir.korekta_bledu_pierwotny_zamkniety"
    assert "2027-03" in str(blad.value)

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    wpis = _kolumny(conn_uslugi, wynik.wpis_id)
    assert wpis["miesiac"] == "2027-03"
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == ZERO
    assert Decimal(wpis["kol10_pozostale_przychody"]) == ZERO
    assert kpir_model.suma_kosztow_do_dochodu(conn_uslugi, "2026-12") == Decimal("1000.00")
    assert "zmniejsza koszt za 2026-12 o 300,00 zł" in wynik.opis_kosztu


def test_korekta_bledu_z_poprzedniego_roku_odswieza_eksport_roku_otrzymania(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Zakup 12.2026 zaksięgowany, korekta błędu -300 zł przyjęta 10.03.2027 i wpisana w 12.2026 (miesiąc otwarty).
    # Rejestr VAT korekty leży w 2027 (dzień otrzymania), więc eksport 2027 ma się odświeżyć razem z 2026.
    _pierwotna_w_kpir(conn_uslugi, cfg, kontekst)
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-BLAD", korygowana="ZAK-PIER")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    assert any(p.name.endswith("2026.csv") for p in wynik.eksport)
    assert any("2027" in p.name for p in wynik.eksport)


def test_korekta_bledu_bez_przychodu_z_ustepu_7d(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Zakup 1000 zł netto w 12.2026, korekta błędu -1500 zł przyjęta 10.03.2027. Art. 22 ust. 7d dotyczy tylko
    # korekty z ust. 7c, więc błąd nie daje przychodu: zmniejszenie wchodzi w pełnej kwocie (-1500 zł), a koszt 12.2026
    # wychodzi 1000 - 1500 = -500 zł. Przed poprawką program zmniejszał koszt do 1000 zł i dopisywał przychód 500 zł.
    _pierwotna_w_kpir(conn_uslugi, cfg, kontekst)
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-DUZA", korygowana="ZAK-PIER", netto="-1500.00")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    wpis = _kolumny(conn_uslugi, wynik.wpis_id)
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("-1500.00")
    assert Decimal(wpis["kol10_pozostale_przychody"]) == ZERO
    assert Decimal(wpis["kol11_razem_przychod"]) == ZERO
    assert kpir_model.suma_kosztow_do_dochodu(conn_uslugi, "2026-12") == Decimal("-500.00")


def test_korekta_bez_przyczyny_odmowa_bez_wpisu(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Program nie zgaduje przyczyny: korekta KSeF bez wyboru nie wchodzi ani w miesiąc otrzymania, ani pierwotny.
    _pierwotna_w_kpir(conn_uslugi, cfg, kontekst)
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-BEZ", korygowana="ZAK-PIER")

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", odliczenie="pelne",
            kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_bez_przyczyny"
    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0]
    assert liczba == 0


def test_przyczyna_przy_zwyklej_fakturze_odmowa(conn_uslugi: sqlite3.Connection, cfg, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 7, 14), wartosc=ZERO, kontekst=kontekst
    )
    zakup = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-ZWYK", netto="1000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, zakup, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="pozostale", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.przyczyna_bez_korekty"
    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (zakup,)
    ).fetchone()[0]
    assert liczba == 0


def test_korekta_bledu_bez_zaksiegowanej_pierwotnej_odmowa(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 7, 14), wartosc=ZERO, kontekst=kontekst
    )
    _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-NIEZAK", netto="1000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-NIEZAK", korygowana="ZAK-NIEZAK")

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_oryginalu_bez_kosztu"


def test_korekta_bledu_bez_xml_wskazujacego_fakture_odmowa(
    conn_uslugi: sqlite3.Connection, cfg, kontekst
):
    # Korekta bez czytelnego XML nie mówi, którą fakturę koryguje: program nie zgaduje miesiąca.
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 7, 14), wartosc=ZERO, kontekst=kontekst
    )
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BEZXML", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_bez_oryginalu"


def test_cli_korekta_wymaga_przyczyny_i_zna_flage(tmp_path, capsys):
    """CLI: korekta KSeF bez `--przyczyna-korekty` odmawia kodem 1 i pokazuje przyczynę. Z flagą `blad_rachunkowy`
    dochodzi do usługi, która odmawia, bo pierwotnej faktury nie ma w programie (nic nie zapisuje)."""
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
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-CLI2", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
    )
    sciezka = tmp_path / "KOR-CLI2.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS_MAIN}"><Fa><RodzajFaktury>KOR</RodzajFaktury>'
        "<DaneFaKorygowanej><NrKSeFFaKorygowanej>ZAK-CLI-NIE</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "</Fa></Faktura>",
        encoding="utf-8",
    )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), korekta))
    conn.commit()
    conn.close()
    config = str(tmp_path / "config.toml")

    kod = main(
        ["--config", config, "kpir", "zaksieguj", "zakup", "--faktura-id", str(korekta), "--miesiac", "2026-12",
         "--kolumna", "15", "--odliczenie", "pelne"]
    )

    assert kod == 1
    assert "wymaga przyczyny korekty" in capsys.readouterr().out

    kod = main(
        ["--config", config, "kpir", "zaksieguj", "zakup", "--faktura-id", str(korekta), "--miesiac", "2026-12",
         "--kolumna", "15", "--odliczenie", "pelne", "--przyczyna-korekty", "blad_rachunkowy"]
    )

    assert kod == 1
    assert "której program nie ma w bazie" in capsys.readouterr().out
    conn = db.polacz(tmp_path / "dane" / "k.db")
    liczba = conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0]
    conn.close()
    assert liczba == 0


def _korekta_bledu_do_modelu(conn: sqlite3.Connection, *, netto: str = "-300.00") -> int:
    """Korekta KSeF (KOR) przyjęta 10.03.2027, zapisana wprost w tabeli. Opis liczy sam model, bez XML."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO)
    return _wstaw_fakture(
        conn, nr_ksef="KOR-OPIS", netto=netto, rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
    )


def _zaksieguj_korekte_przy_zamknietym(conn: sqlite3.Connection, korekta: int, **kwargs) -> kpir_model.WynikKsiegowaniaFaktury:
    return kpir_model.zaksieguj_fakture_zakupu(
        conn, korekta, miesiac="2027-03", kolumna_kosztu="15",
        korekta_bledu=True, miesiac_pierwotny_zamkniety="2026-12", **kwargs,
    )


def _opis_wpisu(conn: sqlite3.Connection, wpis_id: int) -> str:
    return conn.execute("SELECT kol8_opis FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()[0]


def test_opis_korekty_przy_zamknietym_miesiacu_z_vat_nieodliczonym_miesci_sie_w_limicie(conn_uslugi):
    # Netto -300,00 zł i VAT nieodliczony -69,00 zł, razem -369,00 zł do poprawy w PIT za 2026-12 (miesiąc zamknięty).
    # Dawny opis miał dwa zdania o miesiącu kosztu pierwotnego i przekraczał 256 znaków, limit pola K_6 w JPK_PKPiR.
    korekta = _korekta_bledu_do_modelu(conn_uslugi)

    wynik = _zaksieguj_korekte_przy_zamknietym(conn_uslugi, korekta, vat_nieodliczony=Decimal("-69.00"))

    opis = _opis_wpisu(conn_uslugi, wynik.wpis_id)
    assert len(opis) <= kpir_model.MAKS_OPIS_KPIR
    assert opis == (
        "Zakup — Dostawca Testowy, w tym VAT nieodliczony -69,00 zł, "
        "korekta błędu, zmiana kosztu -369,00 zł do poprawy w PIT za 2026-12"
    )


def test_opis_korekty_przy_zamknietym_miesiacu_w_walucie_miesci_sie_w_limicie(conn_uslugi):
    # Korekta -300,00 EUR po kursie 4,3000 to -1 290,00 zł (300 × 4,3). Przeliczenie kursu zostaje w opisie.
    korekta = _korekta_bledu_do_modelu(conn_uslugi)
    conn_uslugi.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', netto_pln = '-1290.00', kurs_nbp = '4.3000', "
        "tabela_nbp = '149/A/NBP/2026' WHERE id = ?",
        (korekta,),
    )
    conn_uslugi.commit()

    wynik = _zaksieguj_korekte_przy_zamknietym(conn_uslugi, korekta)

    opis = _opis_wpisu(conn_uslugi, wynik.wpis_id)
    assert len(opis) <= kpir_model.MAKS_OPIS_KPIR
    assert opis == (
        "Zakup — Dostawca Testowy, -300.00 EUR × 4.3000 (tabela 149/A/NBP/2026), "
        "korekta błędu, zmiana kosztu -1290,00 zł do poprawy w PIT za 2026-12"
    )


def test_opis_korekty_przy_zamknietym_miesiacu_z_dluga_nazwa_zostawia_poczatek_nazwy(conn_uslugi):
    # Nazwa sprzedawcy 420 znaków. Ogon ", korekta błędu, zmiana kosztu -300,00 zł do poprawy w PIT za 2026-12" ma
    # 69 znaków, prefiks "Zakup — " 8. Na nazwę zostaje 256 - 8 - 69 = 179 znaków: 178 liter i „…”.
    korekta = _korekta_bledu_do_modelu(conn_uslugi)
    conn_uslugi.execute("UPDATE faktura_zakupu SET sprzedawca_nazwa = ? WHERE id = ?", ("Spółka " * 60, korekta))
    conn_uslugi.commit()

    wynik = _zaksieguj_korekte_przy_zamknietym(conn_uslugi, korekta)

    opis = _opis_wpisu(conn_uslugi, wynik.wpis_id)
    assert len(opis) == 256
    assert opis == (
        "Zakup — " + "Spółka " * 25 + "Spó…"
        + ", korekta błędu, zmiana kosztu -300,00 zł do poprawy w PIT za 2026-12"
    )


def test_korekta_bledu_oba_miesiace_zamkniete_odmawia_bez_odsylania_do_zamknietego(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Zakup 1000 zł w 12.2026, korekta błędu -300 zł przyjęta 10.03.2027, a oba miesiące zamknięte. Każda próba zapisu
    # odmawia kodem `kpir.korekta_bledu_oba_zamkniete`: oba są zamknięte i program nie zapisze korekty. Odmowa nie wskazuje
    # zamkniętego miesiąca jako miejsca zapisu, a KPiR nie dostaje wpisu.
    _pierwotna_w_kpir(conn_uslugi, cfg, kontekst)
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    kpir_zamkniecie.zamknij_miesiac(conn_uslugi, "2026-12")
    kpir_zamkniecie.zamknij_miesiac(conn_uslugi, "2027-03")
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-BLAD", korygowana="ZAK-PIER")

    for miesiac in ("2026-12", "2027-03"):
        with pytest.raises(KpirError) as blad:
            uslugi_kpir.zaksieguj_zakup_i_eksportuj(
                cfg, conn_uslugi, korekta, miesiac=miesiac, kolumna_kosztu="15", odliczenie="pelne",
                przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
            )
        assert blad.value.kod == "kpir.korekta_bledu_oba_zamkniete"
        assert "2026-12" in str(blad.value)
        assert "2027-03" in str(blad.value)
        assert "zaksięguj" not in str(blad.value)

    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0]
    assert liczba == 0


def test_opis_ponad_limit_nawet_bez_nazwy_odmawia_przed_zapisem(conn_uslugi):
    # Tabela NBP o 160 znakach (sztucznie długa, żeby przekroczyć limit): sam prefiks i dopiski mają ponad 256 znaków.
    # Program nie skraca dopisków, więc odmawia kodem przed zapisem wpisu i nic nie zostaje w KPiR.
    korekta = _korekta_bledu_do_modelu(conn_uslugi)
    conn_uslugi.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', netto_pln = '-1290.00', kurs_nbp = '4.3000', "
        "tabela_nbp = ? WHERE id = ?",
        ("T" * 160, korekta),
    )
    conn_uslugi.commit()

    with pytest.raises(KpirError) as blad:
        _zaksieguj_korekte_przy_zamknietym(conn_uslugi, korekta)

    assert blad.value.kod == "kpir.opis_za_dlugi"
    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0]
    assert liczba == 0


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
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst
        )

    assert blad.value.kod == "kpir.korekta_oryginalu_bez_kosztu"
    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (korekta,),
    ).fetchone()[0]
    assert liczba == 0


def test_korekta_oryginalu_nieznanego_w_programie_odmowa(conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path):
    """Korekta wskazuje ZAK-BRAK, którego program nie ma: koszt idzie tylko z potwierdzeniem, więc bez niego odmowa."""
    _remanenty(conn_uslugi)
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BRAK", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-brak.xml", "ZAK-BRAK"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst
        )

    assert blad.value.kod == "kpir.korekta_oryginal_spoza_programu"
