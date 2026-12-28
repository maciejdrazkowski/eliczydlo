"""Korekta zakupu w KPiR: koszt w miesiącu otrzymania korekty (art. 22 ust. 7c
ustawy o PIT) i nadwyżka ponad koszty miesiąca jako przychód (art. 22 ust. 7d).

Oczekiwane wartości liczone ręcznie z przepisu: zakup 1000 zł netto w 12.2026,
korekta 300 zł netto otrzymana 10.03.2027 (KSeF, dzień w Polsce: 10.03.2027).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import model as bank_model
from eliczydlo.bledy import KpirError, KsiegiError, NieprawidloweDaneError
from eliczydlo.faktury.fa3 import _NS_MAIN
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import korekty_vat
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import kursy as uslugi_kursy
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_rejestr_vat_model import plik_xml_zakupu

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
    sciezka_xml: str | None = None,
) -> int:
    """Faktura zakupu z KSeF. VAT nie wchodzi do kosztu (prawo do odliczenia
    pełne w domyślnym wywołaniu), więc koszt równa się `netto`. Dzień nadania numeru KSeF
    domyślnie równa się dacie wystawienia; od niego zależy miesiąc korekty."""
    if sciezka_xml is None:
        # Zakup z KSeF ma plik FA(3) na dysku: bez niego zasilanie odmawia (`faktury.zakup_bez_xml`). P_16 = 2.
        sciezka_xml = plik_xml_zakupu(conn, f"zakup-{nr_ksef.replace('/', '_')}")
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
            sciezka_xml or "",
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


def _xml_korekty(tmp_path, nazwa: str, nr_ksef_oryginalu: str, *, z_rodzajem_kor: bool = False) -> str:
    """XML korekty z `DaneFaKorygowanej`: program czyta z niego numer KSeF faktury, którą korekta koryguje. Odczyt bierze
    `DaneFaKorygowanej` tylko z korekty, czyli z `RodzajFaktury` KOR (jak prawdziwy XML z KSeF), więc `z_rodzajem_kor`
    go dopisuje; bez niego plik nie wskazuje faktury pierwotnej."""
    sciezka = tmp_path / nazwa
    rodzaj = "<RodzajFaktury>KOR</RodzajFaktury>" if z_rodzajem_kor else ""
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Faktura xmlns="{_NS_MAIN}"><Fa>{rodzaj}'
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
    # Faktura pierwotna ma swój wpis, więc liczy się tylko wpis korekty.
    liczba = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0]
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
    conn: sqlite3.Connection,
    tmp_path,
    *,
    nr_ksef: str,
    korygowana: str,
    netto: str = "-300.00",
    data_nadania: str = "2027-03-10",
) -> int:
    """Korekta KSeF na minus 300 zł netto, przyjęta 10.03.2027 (albo `data_nadania`). XML FA(3) z DaneFaKorygowanej
    wskazuje fakturę `korygowana`: po tym numerze usługa wie, którą fakturę pierwotną koryguje."""
    korekta = _wstaw_fakture(
        conn, nr_ksef=nr_ksef, netto=netto, rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef=f"{data_nadania}T08:00:00+00:00",
        data_nadania=f"{data_nadania}T08:00:00+00:00",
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
    # Ręcznie: koszt zakupu 1000,00 zł minus poprawka -300,00 zł da 700,00 zł do dochodu roku 2026. Wpis 12.2026
    # zostaje 1000,00 zł, a poprawka liczy się do miesiąca pierwotnego jako 700,00 zł.
    assert kpir_model.suma_kosztow_do_dochodu(conn_uslugi, "2026-12") == Decimal("700.00")
    assert "zmniejsza koszt za 2026-12 o 300,00 zł" in wynik.opis_kosztu


def test_korekta_bledu_zwiekszajacej_przy_zamknietym_miesiacu_dodaje_do_poprawy(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Zakup 1000 zł netto w 12.2026, miesiąc zamknięty. Korekta błędu +300 zł przyjęta 10.03.2027 zwiększa koszt
    # 12.2026 w poprawie do PIT: wpis idzie w 2027-03 z kosztem zero, a +300,00 zł wraca do miesiąca pierwotnego.
    # Ręcznie: 1000 + 300 = 1300 zł.
    _pierwotna_w_kpir(conn_uslugi, cfg, kontekst)
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    kpir_zamkniecie.zamknij_miesiac(conn_uslugi, "2026-12")
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-BLAD-PLUS", korygowana="ZAK-PIER", netto="300.00")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    wpis = _kolumny(conn_uslugi, wynik.wpis_id)
    assert wpis["miesiac"] == "2027-03"
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == ZERO
    assert kpir_model.suma_kosztow_do_dochodu(conn_uslugi, "2026-12") == Decimal("1300.00")
    poprawy = conn_uslugi.execute("SELECT miesiac_pierwotny, kwota FROM poprawa_kosztu_zakupu").fetchall()
    assert [(m, Decimal(k)) for m, k in poprawy] == [("2026-12", Decimal("300.00"))]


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


def test_korekta_wskazujaca_fakture_spoza_programu_odmawia_bez_bledu_typu(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, monkeypatch
):
    # XML korekty wskazuje fakturę, której nie ma w bazie. Dawniej `int(None[0])` wywracał się wyjątkiem typu
    # TypeError zamiast odmowy; teraz odmowa KPiR przed zapisem. Ręcznie: korekta -300,00 zł, oryginał nieznany.
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 7, 14), wartosc=ZERO, kontekst=kontekst
    )
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BRAK-ORYG", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
    )
    monkeypatch.setattr(uslugi_kpir, "nr_ksef_korygowanych_zakupu", lambda _conn, _id: ["NIE-MA-W-PROGRAMIE"])

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_oryginal_spoza_programu"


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


def _xml_korekty_kor_obok_bazy(conn: sqlite3.Connection, nazwa: str, nr_ksef_oryginalu: str | None) -> str:
    """XML korekty z `RodzajFaktury` KOR zapisany obok bazy testowej. Z numerem KSeF korygowanej to
    `NrKSeFFaKorygowanej`; `None` to faktura pierwotna spoza KSeF (`NrKSeFN`), której program nie zna."""
    katalog = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    sciezka = katalog / f"{nazwa}.xml"
    wskazanie = (
        f"<NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej>"
        if nr_ksef_oryginalu is not None
        else "<NrKSeFN>1</NrKSeFN>"
    )
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS_MAIN}"><Fa><RodzajFaktury>KOR</RodzajFaktury>'
        f"<DaneFaKorygowanej>{wskazanie}</DaneFaKorygowanej>"
        "<Adnotacje><P_16>2</P_16></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _oryginal_eur_dla_korekty(
    conn: sqlite3.Connection, korekta: int, *, nr_ksef_oryginalu: str, tabela: str, kurs: str = "4.3000"
) -> None:
    """Faktura pierwotna w EUR z kursem NBP, a XML korekty wskazuje jej numer KSeF. Tak korekta w walucie dostaje
    kurs od oryginału, a nie od siebie."""
    _wstaw_fakture(
        conn, nr_ksef=nr_ksef_oryginalu, netto="1000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    oryginal = conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = ?", (nr_ksef_oryginalu,)).fetchone()[0]
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = ?, tabela_nbp = ? WHERE id = ?",
        (kurs, tabela, oryginal),
    )
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (_xml_korekty_kor_obok_bazy(conn, f"kor-{korekta}", nr_ksef_oryginalu), korekta),
    )
    conn.commit()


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
    _oryginal_eur_dla_korekty(
        conn_uslugi, korekta, nr_ksef_oryginalu="ZAK-OPIS-EUR", tabela="149/A/NBP/2026"
    )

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


@pytest.fixture
def cfg_od_stycznia(tmp_path) -> Konfiguracja:
    """Jak `cfg`, ale działalność od 1.01.2026, żeby zamknięty był marzec 2026."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _wiersze_miesiaca(conn: sqlite3.Connection, miesiac: str) -> list[tuple]:
    return [tuple(w) for w in conn.execute("SELECT * FROM kpir_wpis WHERE miesiac = ? ORDER BY id", (miesiac,))]


def test_korekta_bledu_do_zamknietego_marca_obniza_koszt_roku_i_zaliczek_raz(
    conn_uslugi: sqlite3.Connection, cfg_od_stycznia, kontekst, tmp_path
):
    # Zakup 2000 zł netto w 03.2026 (koszt marca 2000), marzec zamknięty. Korekta błędu -2000 zł przyjęta w 05.2026
    # wchodzi w 05.2026 z kosztem zero, a zmiana -2000 zł trafia do marca w tabeli poprawy. Ręcznie: koszt roku
    # 2000 - 2000 = 0, koszt marca w zaliczce 2000 - 2000 = 0. Wpis marca nie może się zmienić, a 2027 nie dostaje nic.
    cfg = cfg_od_stycznia
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    zakup = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-MAR", netto="2000.00",
        data_wystawienia="2026-03-10", data_przyjecia_ksef="2026-03-10T09:00:00+00:00",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, zakup, miesiac="2026-03", kolumna_kosztu="15", odliczenie="pelne", kontekst=kontekst
    )
    kpir_zamkniecie.zamknij_miesiac(conn_uslugi, "2026-03")
    wpisy_marca = _wiersze_miesiaca(conn_uslugi, "2026-03")
    assert kpir_zamkniecie_roku.suma_kosztow_rok(conn_uslugi, 2026) == Decimal("2000.00")
    assert kpir_model.suma_kosztow_do_dochodu(conn_uslugi, "2026-03") == Decimal("2000.00")

    korekta = _korekta_z_xml(
        conn_uslugi, tmp_path, nr_ksef="KOR-MAR", korygowana="ZAK-MAR", netto="-2000.00", data_nadania="2026-05-12"
    )
    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-05", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    assert wynik.opis_kosztu is not None
    assert "zmniejsza koszt za 2026-03 o 2000,00 zł" in wynik.opis_kosztu
    assert _wiersze_miesiaca(conn_uslugi, "2026-03") == wpisy_marca
    assert kpir_zamkniecie_roku.suma_kosztow_rok(conn_uslugi, 2026) == Decimal("0")
    assert kpir_model.suma_kosztow_do_dochodu(conn_uslugi, "2026-03") == Decimal("0")
    assert podatki_deklaracja._suma_kosztow_miesiaca(conn_uslugi, "2026-03") == Decimal("0")
    assert kpir_zamkniecie_roku.suma_kosztow_rok(conn_uslugi, 2027) == Decimal("0")
    assert _kolumny(conn_uslugi, wynik.wpis_id)["miesiac"] == "2026-05"
    assert Decimal(_kolumny(conn_uslugi, wynik.wpis_id)["kol15_pozostale_wydatki"]) == ZERO
    assert conn_uslugi.execute("SELECT miesiac_pierwotny, kwota FROM poprawa_kosztu_zakupu").fetchall() == [
        ("2026-03", "-2000.00")
    ]


def test_pieczec_zamknietego_roku_zostaje_zgodna_po_korekcie_z_nastepnego_roku(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Rok 2026 zamknięty z zakupem 1000 zł netto w 12.2026: dowód roku -1000 zł (0 - 1000 + 0). Potem w 05.2027 przychodzi
    # korekta błędu -300 zł do faktury z 12.2026. Koszt roku 2026 to 1000 - 300 = 700 zł, dowód 2026 to -700 zł.
    # Pieczęć 2026 z chwili zamknięcia zostaje zgodna z treścią księgi 2026, bo korekta siedzi w wpisie roku 2027.
    _pierwotna_w_kpir(conn_uslugi, cfg, kontekst)
    for miesiac_nr in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn_uslugi, f"2026-{miesiac_nr:02d}")
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(
        conn_uslugi, rok=2026, data_spisu=date(2026, 12, 31), wartosc=ZERO, dzis=date(2027, 1, 5)
    )
    pieczec = kpir_zamkniecie_roku.zamknij_rok(conn_uslugi, 2026).suma_kontrolna
    assert kpir_zamkniecie_roku.dochod_roczny(conn_uslugi, 2026) == Decimal("-1000.00")

    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    korekta = _korekta_z_xml(
        conn_uslugi, tmp_path, nr_ksef="KOR-PO-ZAMK", korygowana="ZAK-PIER", netto="-300.00", data_nadania="2027-05-12"
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-05", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    assert kpir_zamkniecie_roku.suma_kosztow_rok(conn_uslugi, 2026) == Decimal("700.00")
    assert kpir_zamkniecie_roku.dochod_roczny(conn_uslugi, 2026) == Decimal("-700.00")
    assert f"sha256={kpir_zamkniecie_roku.hash_tresci_roku(conn_uslugi, 2026)}" in pieczec
    zapisana = conn_uslugi.execute("SELECT suma_kontrolna FROM zamkniecie_roku WHERE rok = 2026").fetchone()[0]
    assert zapisana == pieczec


def test_korekta_bledu_przy_zlozonym_zeznaniu_mowi_o_korekcie_zeznania(
    conn_uslugi: sqlite3.Connection, cfg_od_stycznia, kontekst, tmp_path
):
    # Jak przy marcu 2026, ale zeznanie PIT-36 za 2026 zostało złożone 30.04.2027, a korekta przyjęta 12.05.2027. Poprawa
    # zmienia rozliczenie złożone, więc wynik nie mówi tylko o poprawie w PIT, tylko o korekcie zeznania.
    cfg = cfg_od_stycznia
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    zakup = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-MAR", netto="2000.00",
        data_wystawienia="2026-03-10", data_przyjecia_ksef="2026-03-10T09:00:00+00:00",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, zakup, miesiac="2026-03", kolumna_kosztu="15", odliczenie="pelne", kontekst=kontekst
    )
    kpir_zamkniecie.zamknij_miesiac(conn_uslugi, "2026-03")
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    zlozenia_model.zapisz(
        conn_uslugi, kanal="inny", rodzaj="PIT36", zlozono="2027-04-30", status="przyjete", zrodlo="recznie",
        okres="2026",
    )
    korekta = _korekta_z_xml(
        conn_uslugi, tmp_path, nr_ksef="KOR-ZEZ", korygowana="ZAK-MAR", netto="-2000.00", data_nadania="2027-05-12"
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-05", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    assert wynik.opis_kosztu is not None
    assert "Zeznanie PIT za 2026 jest złożone, więc potrzebna jest korekta zeznania" in wynik.opis_kosztu
    assert "Popraw koszt" not in wynik.opis_kosztu


def test_korekta_bledu_w_otwartym_miesiacu_przy_zlozonym_zeznaniu_mowi_o_korekcie_zeznania(
    conn_uslugi: sqlite3.Connection, cfg_od_stycznia, kontekst, tmp_path
):
    # Jak wyżej, ale marzec 2026 nie jest zamknięty, więc korekta wchodzi w niego bez poprawy. Zeznanie PIT-36 za 2026
    # jest już złożone, więc sam koszt w otwartym miesiącu też wymaga korekty zeznania.
    cfg = cfg_od_stycznia
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    zakup = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-MAR-OTW", netto="2000.00",
        data_wystawienia="2026-03-10", data_przyjecia_ksef="2026-03-10T09:00:00+00:00",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, zakup, miesiac="2026-03", kolumna_kosztu="15", odliczenie="pelne", kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    zlozenia_model.zapisz(
        conn_uslugi, kanal="inny", rodzaj="PIT36", zlozono="2027-04-30", status="przyjete", zrodlo="recznie",
        okres="2026",
    )
    korekta = _korekta_z_xml(
        conn_uslugi, tmp_path, nr_ksef="KOR-ZEZ-OTW", korygowana="ZAK-MAR-OTW", netto="-2000.00", data_nadania="2027-05-12"
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-03", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    assert wynik.opis_kosztu is not None
    assert "Zeznanie PIT za 2026 jest złożone, potrzebna korekta zeznania" in wynik.opis_kosztu
    assert "Popraw koszt" not in wynik.opis_kosztu


def test_korekta_bledu_bez_zmiany_kosztu_nie_mowi_o_korekcie_zeznania(
    conn_uslugi: sqlite3.Connection, cfg_od_stycznia, kontekst, tmp_path
):
    # Ten sam układ co wyżej, ale korekta ma kwotę netto zero: koszt w KPiR nie zmienia się, więc zdanie o korekcie
    # zeznania byłoby nieprawdą. Przed zmianą zdanie padało przy każdej korekcie przy złożonym zeznaniu.
    cfg = cfg_od_stycznia
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2026, data_spisu=date(2026, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    zakup = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-ZERO-OTW", netto="2000.00",
        data_wystawienia="2026-03-10", data_przyjecia_ksef="2026-03-10T09:00:00+00:00",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, zakup, miesiac="2026-03", kolumna_kosztu="15", odliczenie="pelne", kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn_uslugi, rok=2027, data_spisu=date(2027, 1, 1), wartosc=ZERO, kontekst=kontekst
    )
    zlozenia_model.zapisz(
        conn_uslugi, kanal="inny", rodzaj="PIT36", zlozono="2027-04-30", status="przyjete", zrodlo="recznie",
        okres="2026",
    )
    korekta = _korekta_z_xml(
        conn_uslugi, tmp_path, nr_ksef="KOR-ZERO-OTW", korygowana="ZAK-ZERO-OTW", netto="0.00", data_nadania="2027-05-12"
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-03", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    assert wynik.opis_kosztu is not None
    assert "korekta zeznania" not in wynik.opis_kosztu
    assert "Zeznanie PIT" not in wynik.opis_kosztu


@pytest.mark.parametrize(("rodzaj", "ulamek"), [("poza_majatkiem", "200.00"), ("uzywanie_mieszane", "750.00")])
def test_korekta_zakupu_z_limitem_samochodu_stosuje_ulamek_faktury_pierwotnej(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path, rodzaj, ulamek
):
    # Zakup 1000 zł netto samochodu w 12.2026 z limitem: 20 % (poza majątkiem, pkt 46) daje 200 zł, 75 % (użytek
    # mieszany, pkt 46a, 25 % poza kosztem) daje 750 zł. Korekta błędu +1000 zł daje ten sam ułamek, a -1000 zł
    # symetrycznie minus ten sam ułamek. Ręcznie: 1000 x 0,2 = 200; 1000 x 0,75 = 750.
    _pierwotna_w_kpir_z_limitem(conn_uslugi, cfg, kontekst, rodzaj)
    gora = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-GORA", korygowana="ZAK-PIER", netto="1000.00", data_nadania="2026-12-20")
    dol = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-DOL", korygowana="ZAK-PIER", netto="-1000.00", data_nadania="2026-12-21")

    wynik_gora = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, gora, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )
    wynik_dol = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, dol, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
    )

    # Pierwotny miesiąc jest otwarty, więc korekty idą w niego wprost (bez tabeli poprawy).
    assert Decimal(_kolumny(conn_uslugi, wynik_gora.wpis_id)["kol15_pozostale_wydatki"]) == Decimal(ulamek)
    assert Decimal(_kolumny(conn_uslugi, wynik_dol.wpis_id)["kol15_pozostale_wydatki"]) == -Decimal(ulamek)
    assert kpir_model.suma_kosztow_do_dochodu(conn_uslugi, "2026-12") == Decimal(ulamek)
    assert conn_uslugi.execute("SELECT COUNT(*) FROM poprawa_kosztu_zakupu").fetchone()[0] == 0


def _pierwotna_w_kpir_z_limitem(conn: sqlite3.Connection, cfg: Konfiguracja, kontekst, rodzaj: str) -> int:
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=ZERO, kontekst=kontekst
    )
    zakup = _wstaw_fakture(
        conn, nr_ksef="ZAK-PIER", netto="1000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, zakup, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj=rodzaj), kontekst=kontekst,
    )
    return zakup


def _pierwotna_bez_rodzaju_samochodu(conn: sqlite3.Connection, cfg: Konfiguracja, kontekst) -> int:
    """Zakup 1000 zł netto w 12.2026 z wpisem sprzed migracji 0473: rodzaj samochodu nie jest zapisany."""
    zakup = _pierwotna_w_kpir(conn, cfg, kontekst)
    conn.execute("UPDATE kpir_wpis SET samochod_rodzaj = NULL WHERE zrodlo_typ = 'faktura_zakupu'")
    conn.commit()
    return zakup


def test_korekta_z_limitem_bez_zapisanego_rodzaju_pierwotnej_odmawia_zamiast_100_procent(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Wpis pierwotny sprzed migracji 0473 nie ma rodzaju samochodu, a przy korekcie nie podano wyboru. Program nie wie,
    # czy limit go dotyczył, więc odmawia i mówi, co podać (`--samochod`), a nie księguje 500 zł w pełnej kwocie.
    _pierwotna_bez_rodzaju_samochodu(conn_uslugi, cfg, kontekst)
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-LEG", korygowana="ZAK-PIER", netto="500.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
        )
    assert blad.value.kod == "kpir.samochod_pierwotnej_nie_zapisany"
    assert "--samochod" in str(blad.value)
    assert conn_uslugi.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_id = ?", (korekta,)).fetchone()[0] == 0


@pytest.mark.parametrize(
    ("wybor", "kolumna_kwota"),
    [("bez_limitu", "500.00"), ("poza_majatkiem", "100.00")],
)
def test_korekta_bez_zapisanego_rodzaju_przyjmuje_wybor_przy_korekcie(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path, wybor, kolumna_kwota
):
    # Pierwotna 1000 zł bez zapisanego rodzaju (sprzed 0473). Wybór przy korekcie stosuje się na miesiąc pierwotny:
    # `bez_limitu` daje całe 500 zł (bez ograniczenia), a `poza_majatkiem` 20 % z 500 zł = 100 zł. Rodzaj zapisuje się
    # w nowym wpisie korekty.
    _pierwotna_bez_rodzaju_samochodu(conn_uslugi, cfg, kontekst)
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-WYB", korygowana="ZAK-PIER", netto="500.00")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
        samochod=uslugi_kpir.samochod_zakupu_z_pol(wybor, None),
    )

    assert Decimal(_kolumny(conn_uslugi, wynik.wpis_id)["kol15_pozostale_wydatki"]) == Decimal(kolumna_kwota)
    assert conn_uslugi.execute("SELECT samochod_rodzaj FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()[0] == wybor


def test_korekta_z_wyborem_przy_pierwotnej_z_rodzajem_odmawia(
    conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path
):
    # Pierwotna ma zapisany rodzaj (poza_majatkiem, 20 %). Wybór przy korekcie to drugi limit, więc odmowa kodem
    # `kpir.samochod_korekta_z_pierwotnej`, a wpis nie powstaje.
    _pierwotna_w_kpir_z_limitem(conn_uslugi, cfg, kontekst, "poza_majatkiem")
    korekta = _korekta_z_xml(conn_uslugi, tmp_path, nr_ksef="KOR-DWA", korygowana="ZAK-PIER", netto="500.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
            samochod=uslugi_kpir.samochod_zakupu_z_pol("bez_limitu", None),
        )
    assert blad.value.kod == "kpir.samochod_korekta_z_pierwotnej"


def test_opis_korekty_bledu_z_reprezentacja_i_vat_nieodliczonym_miesci_sie_w_limicie(conn_uslugi):
    # Reprezentacja: koszt zero, więc VAT nieodliczony nie jest kosztem i opis go nie podaje. Zmiana kosztu zero
    # nie ma miesiąca do poprawy, więc opis nie pisze "zmiana kosztu 0,00 zł".
    korekta = _korekta_bledu_do_modelu(conn_uslugi)
    conn_uslugi.execute("UPDATE faktura_zakupu SET reprezentacja = 1 WHERE id = ?", (korekta,))
    conn_uslugi.commit()

    wynik = _zaksieguj_korekte_przy_zamknietym(conn_uslugi, korekta, vat_nieodliczony=Decimal("-69.00"))

    opis = _opis_wpisu(conn_uslugi, wynik.wpis_id)
    assert len(opis) <= kpir_model.MAKS_OPIS_KPIR
    assert opis == (
        "Zakup — Dostawca Testowy, reprezentacja, nie jest kosztem (art. 23 ust. 1 pkt 23 ustawy o PIT), "
        "korekta błędu rachunkowego"
    )
    assert "VAT nieodliczony" not in opis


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
    _oryginal_eur_dla_korekty(conn_uslugi, korekta, nr_ksef_oryginalu="ZAK-OPIS-EUR", tabela="T" * 160)

    with pytest.raises(KpirError) as blad:
        _zaksieguj_korekte_przy_zamknietym(conn_uslugi, korekta)

    assert blad.value.kod == "kpir.opis_za_dlugi"
    liczba = conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0]
    assert liczba == 0


def _srodek_z_rejestrem(conn, cfg, kontekst, *, odliczenie: str = "pelne") -> int:
    """Środek trwały 20 000,00 zł netto i 4 600,00 zł VAT zaksięgowany w 12.2026 usługą, więc ma wiersz rejestru VAT.
    Ręcznie: 20 000,00 zł przekracza próg 10 000,00 zł, więc koszt w KPiR to 0; VAT 4 600,00 zł (23 %) idzie do rejestru."""
    _remanenty(conn)
    zakup = _wstaw_fakture(
        conn, nr_ksef="ZAK-SRODEK-VAT", netto="20000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    conn.execute("UPDATE faktura_zakupu SET vat = '4600.00', brutto = '24600.00' WHERE id = ?", (zakup,))
    conn.commit()
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, zakup, miesiac="2026-12", kolumna_kosztu="15", srodek_trwaly=True,
        odliczenie=odliczenie, kontekst=kontekst,
    )
    return zakup


def _korekta_srodka(
    conn, tmp_path, *, nr_ksef: str, netto: str, vat: str, brutto: str, z_rodzajem_kor: bool = False
) -> int:
    """Korekta KSeF (KOR) do `ZAK-SRODEK-VAT`, przyjęta 28.12.2026. `z_rodzajem_kor=True` zapisuje w XML
    `RodzajFaktury` KOR, tak jak KSeF podaje korektę. Bez tego znacznika odczyt XML nie wskazuje oryginału, więc korekta
    nie trafia do kwot wartości środka (`korekty_srodka_w_zlotych`)."""
    if z_rodzajem_kor:
        sciezka = _xml_korekty_kor_obok_bazy(conn, nr_ksef.lower(), "ZAK-SRODEK-VAT")
    else:
        sciezka = _xml_korekty(tmp_path, f"{nr_ksef}.xml", "ZAK-SRODEK-VAT")
    korekta = _wstaw_fakture(
        conn, nr_ksef=nr_ksef, netto=netto, rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=sciezka,
    )
    conn.execute("UPDATE faktura_zakupu SET vat = ?, brutto = ? WHERE id = ?", (vat, brutto, korekta))
    conn.commit()
    return korekta


def _ostatni_dziennik_tylko_vat(conn: sqlite3.Connection) -> dict:
    """Dane ostatniego wpisu `ksiegowanie_faktury_zakupu_tylko_vat` w dzienniku."""
    wiersz = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ksiegowanie_faktury_zakupu_tylko_vat' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return json.loads(wiersz[0])


def test_korekta_zerowego_kosztu_bez_flagi_srodka_odmowa(conn_uslugi: sqlite3.Connection, cfg, kontekst, tmp_path):
    """Oryginał 20 000 zł netto zaksięgowany z flagą środka w KPiR, ale bez wiersza rejestru VAT i bez
    `srodek_trwaly_bez_rejestru`, więc program go nie uznaje za środek. Jego koszt w KPiR to 0 (powyżej progu),
    a korekta -5 000 zł nie ma czego zmniejszyć. Bez kosztu korekta nie może iść jako przychód (art. 22 ust. 7c i
    7d ustawy o PIT): usługa odmawia przed zapisem."""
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


def test_korekta_srodka_powyzej_progu_idzie_tylko_w_vat(conn_uslugi, cfg, kontekst, tmp_path):
    """Środek 20 000,00 zł netto i 4 600,00 zł VAT (pełne odliczenie). Korekta -5 000,00 zł netto i -1 150,00 zł VAT,
    potem +2 000,00 zł i +460,00 zł, przyczyna `pozostale`. Ręcznie: 5 000 x 23 % = 1 150; 2 000 x 23 % = 460.
    Oczekiwane: brak wpisu KPiR, `opis_kosztu` = stała, rejestr K_40/K_41 = (-5 000, -1 150) i (2 000, 460),
    status zaksiegowana. Dziś: -5 000 to `kpir.korekta_oryginalu_bez_kosztu`, +2 000 daje koszt 2 000 zł w kol. 15."""
    _srodek_z_rejestrem(conn_uslugi, cfg, kontekst)
    minus = _korekta_srodka(conn_uslugi, tmp_path, nr_ksef="KOR-SRODEK-MINUS", netto="-5000.00", vat="-1150.00", brutto="-6150.00")
    plus = _korekta_srodka(conn_uslugi, tmp_path, nr_ksef="KOR-SRODEK-PLUS", netto="2000.00", vat="460.00", brutto="2460.00")

    for korekta, k_40, k_41 in ((minus, "-5000.00", "-1150.00"), (plus, "2000.00", "460.00")):
        wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale",
            kontekst=kontekst,
        )
        assert wynik.wpis_id is None
        assert wynik.opis_kosztu == uslugi_kpir.OPIS_KOREKTY_SRODKA_TRWALEGO
        rejestr = conn_uslugi.execute(
            "SELECT k_40, k_41 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
        ).fetchone()
        assert (Decimal(str(rejestr[0])), Decimal(str(rejestr[1]))) == (Decimal(k_40), Decimal(k_41))
        status = conn_uslugi.execute("SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (korekta,)).fetchone()
        assert status[0] == "zaksiegowana"


def test_korekta_oryginalu_oznaczonego_jako_nie_srodek_dalej_odmawia(conn_uslugi, cfg, kontekst, tmp_path):
    """Ten sam oryginał, ale decyzja „to nie środek”. Zakup nie jest środkiem, więc korekta -5 000,00 zł nie ma
    odpisów do zmniejszenia, a koszt oryginału w KPiR to 0. Oczekiwane: odmowa `kpir.korekta_oryginalu_bez_kosztu`."""
    zakup = _srodek_z_rejestrem(conn_uslugi, cfg, kontekst)
    uslugi_kpir.oznacz_zakup_jako_nie_srodek(
        conn_uslugi, kontekst=kontekst, faktura_zakupu_id=zakup, uzasadnienie="Towar, nie środek trwały."
    )
    korekta = _korekta_srodka(
        conn_uslugi, tmp_path, nr_ksef="KOR-NIE-SRODEK", netto="-5000.00", vat="-1150.00", brutto="-6150.00"
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale",
            kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_oryginalu_bez_kosztu"
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0] == 0


def test_korekta_plus_do_niezaksiegowanego_oryginalu_daje_koszt(conn_uslugi, cfg, kontekst, tmp_path):
    """Oryginał 20 000,00 zł netto jest w programie, ale bez wpisu KPiR, więc nie był kosztem. Korekta +2 000,00 zł
    daje koszt 2 000,00 zł w kol. 15 w 12.2026, jak dotąd. Ręcznie: nic nie zmniejsza kosztu, więc kol. 15 = 2 000,00."""
    _remanenty(conn_uslugi)
    _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-SRODEK-VAT", netto="20000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    korekta = _korekta_srodka(conn_uslugi, tmp_path, nr_ksef="KOR-NIEZAK", netto="2000.00", vat="460.00", brutto="2460.00")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    assert Decimal(str(_kolumny(conn_uslugi, wynik.wpis_id)["kol15_pozostale_wydatki"])) == Decimal("2000.00")


def test_korekta_plus_z_xml_bez_faktury_korygowanej_daje_koszt(conn_uslugi, cfg, kontekst, tmp_path):
    """Korekta +2 000,00 zł z XML bez `DaneFaKorygowanej` przechodzi i daje koszt 2 000,00 zł, bez odmowy.
    Ręcznie: korekta zwiększa koszt, więc nie ma czego zmniejszać; kol. 15 = 2 000,00."""
    _remanenty(conn_uslugi)
    sciezka = tmp_path / "kor-bez-danych.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS_MAIN}"><Fa>'
        "<Adnotacje><P_16>2</P_16></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BEZ-DANYCH", netto="2000.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00", sciezka_xml=str(sciezka),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale",
        kontekst=kontekst,
    )

    assert Decimal(str(_kolumny(conn_uslugi, wynik.wpis_id)["kol15_pozostale_wydatki"])) == Decimal("2000.00")


def test_korekta_srodka_bez_wiersza_rejestru_wraca_tylko_jako_opis(conn_uslugi, cfg, kontekst, tmp_path):
    """Środek 20 000,00 zł bez wiersza rejestru VAT (`srodek_trwaly_bez_rejestru = 1`, stan po migracji 0474).
    Korekta -5 000,00 zł netto. Ręcznie: nie ma wiersza rejestru, do którego wejdzie VAT, więc zostaje tylko opis.
    Oczekiwane: brak wpisu KPiR, brak wiersza rejestru, status zaksiegowana, `opis_kosztu` = stała, wpis w dzienniku."""
    _remanenty(conn_uslugi)
    _zaksieguj_oryginal(conn_uslugi, nr_ksef="ZAK-SRODEK-VAT", netto="20000.00", srodek_trwaly=True)
    conn_uslugi.execute("UPDATE faktura_zakupu SET srodek_trwaly_bez_rejestru = 1 WHERE nr_ksef = 'ZAK-SRODEK-VAT'")
    conn_uslugi.commit()
    korekta = _korekta_srodka(conn_uslugi, tmp_path, nr_ksef="KOR-BEZ-REJ", netto="-5000.00", vat="-1150.00", brutto="-6150.00")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale",
        kontekst=kontekst,
    )

    assert wynik.wpis_id is None
    assert wynik.rejestr_vat_id is None
    assert wynik.opis_kosztu == uslugi_kpir.OPIS_KOREKTY_SRODKA_TRWALEGO
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()[0] == 0
    assert conn_uslugi.execute("SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (korekta,)).fetchone()[0] == (
        "zaksiegowana"
    )
    assert _ostatni_dziennik_tylko_vat(conn_uslugi)["powod"] == uslugi_kpir.OPIS_KOREKTY_SRODKA_TRWALEGO


def _zapisz_config_cli(tmp_path) -> Konfiguracja:
    """Config JDG dla polecenia CLI (`config.toml` w `tmp_path`) i ten sam config wczytany do usług."""
    (tmp_path / "config.toml").write_text(
        "[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = \"schtasks\"\n\n"
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return core_config.wczytaj(tmp_path)


def test_cli_korekta_srodka_bez_wiersza_rejestru_pokazuje_stala(tmp_path, capsys):
    """To samo co wyżej przez CLI: wydruk ma stały opis korekty środka i nie mówi „Sprzedawca testowy”."""
    from eliczydlo.__main__ import main

    _zapisz_config_cli(tmp_path)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    wstaw_rachunek_wlasny_domyslny(conn)
    _remanenty(conn)
    _zaksieguj_oryginal(conn, nr_ksef="ZAK-SRODEK-VAT", netto="20000.00", srodek_trwaly=True)
    conn.execute("UPDATE faktura_zakupu SET srodek_trwaly_bez_rejestru = 1 WHERE nr_ksef = 'ZAK-SRODEK-VAT'")
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-CLI-REJ", netto="-5000.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-cli-rej.xml", "ZAK-SRODEK-VAT"),
    )
    conn.commit()
    conn.close()

    kod = main(
        ["--config", str(tmp_path / "config.toml"), "kpir", "zaksieguj", "zakup",
         "--faktura-id", str(korekta), "--miesiac", "2026-12", "--kolumna", "15", "--odliczenie", "przepis",
         "--przyczyna-korekty", "pozostale"]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "Zaksięgowano korektę bez wpisu KPiR i bez wiersza rejestru VAT." in wyjscie
    assert uslugi_kpir.OPIS_KOREKTY_SRODKA_TRWALEGO in wyjscie
    assert "sprzedawca testowy" not in wyjscie.lower()


def test_korekta_srodka_firmy_zwolnionej_ma_prawo_brak_i_puste_kolumny(conn_uslugi, cfg, kontekst, tmp_path):
    """Firma zwolniona z VAT: środek 20 000,00 zł netto i 4 600,00 zł VAT z prawem `brak`. Korekta -5 000,00 zł bez
    podanego prawa. Oczekiwane: brak wpisu KPiR, wiersz rejestru korekty z prawem `brak` i pustymi K_40 do K_43,
    status zaksiegowana. Prawo idzie z oryginału, a nie z domyślnego `pelne`."""
    _srodek_z_rejestrem(conn_uslugi, cfg, kontekst, odliczenie="brak")
    korekta = _korekta_srodka(conn_uslugi, tmp_path, nr_ksef="KOR-ZWOLNIONA", netto="-5000.00", vat="-1150.00", brutto="-6150.00")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale",
        kontekst=kontekst,
    )

    assert wynik.wpis_id is None
    assert wynik.opis_kosztu == uslugi_kpir.OPIS_KOREKTY_SRODKA_TRWALEGO
    rejestr = conn_uslugi.execute(
        "SELECT prawo_do_odliczenia, k_40, k_41, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (korekta,),
    ).fetchone()
    assert rejestr[0] == "brak"
    assert all(w is None or Decimal(str(w)) == 0 for w in rejestr[1:])
    assert conn_uslugi.execute("SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (korekta,)).fetchone()[0] == (
        "zaksiegowana"
    )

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


def test_korekta_walutowa_jdg_idzie_po_kursie_oryginalu(conn_uslugi, cfg, kontekst, tmp_path):
    """JDG na KPiR. Oryginał 100 EUR netto i 23 EUR VAT, wykonanie i obowiązek 3.12.2026, kurs NBP 4,3000 (koszt),
    kurs VAT 4,3100 (rejestr). Zaksięgowany w 12.2026 z prawem `pelne`: koszt 430,00 zł, K_42 431,00 zł, K_43 99,13 zł.
    Korekta do zera -100 EUR z 28.12.2026, kurs własny 4,5000, przyczyna `pozostale`, też `pelne`. Ręcznie:
    koszt korekty = -100,00 x 4,3000 = -430,00 zł (kurs oryginału); przychód korekty 0 (kosztów miesiąca wystarcza);
    K_42 = -100,00 x 4,3100 = -431,00 zł; K_43 = -23,00 x 4,3100 = -99,13 zł. Opis korekty podaje kurs 4,3000.
    Bez poprawki korekta idzie po 4,5000: koszt -450,00 zł i kurs 4.5000 w opisie."""
    _remanenty(conn_uslugi)
    zakup = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-EUR-JDG", netto="100.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    conn_uslugi.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '23.00', brutto = '123.00', netto_pln = '430.00', "
        "kurs_nbp = '4.3000', kurs_vat = '4.3100', tabela_nbp = '173/A/NBP/2026', "
        "data_wykonania = '2026-12-03', data_obowiazku = '2026-12-03' WHERE id = ?",
        (zakup,),
    )
    conn_uslugi.commit()
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, zakup, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne", kontekst=kontekst
    )
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-EUR-JDG", netto="-100.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty_kor_obok_bazy(conn_uslugi, "kor-eur-jdg", "ZAK-EUR-JDG"),
    )
    conn_uslugi.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '-23.00', brutto = '-123.00', netto_pln = '-450.00', "
        "kurs_nbp = '4.5000', tabela_nbp = '062/A/NBP/2026' WHERE id = ?",
        (korekta,),
    )
    conn_uslugi.commit()

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    kolumny = _kolumny(conn_uslugi, wynik.wpis_id)
    assert Decimal(str(kolumny["kol15_pozostale_wydatki"])) == Decimal("-430.00")
    assert Decimal(str(kolumny["kol11_razem_przychod"])) == Decimal("0")
    opis = _opis_wpisu(conn_uslugi, wynik.wpis_id)
    assert "4.3000" in opis and "4.5000" not in opis
    rejestr_korekty = conn_uslugi.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()
    assert (Decimal(str(rejestr_korekty[0])), Decimal(str(rejestr_korekty[1]))) == (Decimal("-431.00"), Decimal("-99.13"))
    rejestr_zakupu = conn_uslugi.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (zakup,)
    ).fetchone()
    assert (Decimal(str(rejestr_zakupu[0])), Decimal(str(rejestr_zakupu[1]))) == (Decimal("431.00"), Decimal("99.13"))


def test_korekta_walutowa_z_oryginalem_spoza_programu_odmawia_bez_wpisu(conn_uslugi, cfg, kontekst, tmp_path):
    """KOR w EUR, którego oryginał (`ZAK-NIEMA`) nie jest w programie, mimo `oryginal_spoza_programu=True`.
    Kursu korekty nie wolno użyć, a kursu oryginału nie ma. Oczekiwane: `ksiegi.korekta_waluta_bez_oryginalu`,
    brak wpisu KPiR i brak wiersza rejestru VAT zakupu."""
    _remanenty(conn_uslugi)
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-OBCY-EUR", netto="-100.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty_kor_obok_bazy(conn_uslugi, "kor-obcy-eur", "ZAK-NIEMA"),
    )
    conn_uslugi.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', netto_pln = '-450.00', kurs_nbp = '4.5000', "
        "tabela_nbp = '062/A/NBP/2026' WHERE id = ?",
        (korekta,),
    )
    conn_uslugi.commit()

    with pytest.raises(KsiegiError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="pozostale", oryginal_spoza_programu=True, kontekst=kontekst,
        )

    assert blad.value.kod == "ksiegi.korekta_waluta_bez_oryginalu"
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0] == 0
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()[0] == 0


def _korekta_eur_spoza_programu(conn: sqlite3.Connection) -> int:
    """KOR -100 EUR netto i -23 EUR VAT z oryginałem `ZAK-NIEMA` spoza programu, przyjęta 28.12.2026, bez księgowania."""
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-KURS-JDG", netto="-100.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty_kor_obok_bazy(conn, "kor-kurs-jdg", "ZAK-NIEMA"),
    )
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '-23.00', brutto = '-123.00', netto_pln = '-450.00', "
        "kurs_nbp = '4.5000', tabela_nbp = '062/A/NBP/2026' WHERE id = ?",
        (korekta,),
    )
    conn.commit()
    return korekta


def test_korekta_eur_oryginal_spoza_programu_ksieguje_po_kursie_wpisanym_przez_czlowieka(
    conn_uslugi, cfg, kontekst, tmp_path
):
    """JDG, KOR -100 EUR netto i -23 EUR VAT, oryginał spoza programu, przyczyna `blad_rachunkowy` w otwartym 2026-12.
    Kurs oryginału wpisany przez człowieka: PIT 4,3000 (173/A/NBP/2026), VAT 4,3100 (173/B/NBP/2026).
    Ręcznie: koszt KPiR -100 × 4,3000 = -430,00 zł; rejestr VAT K_42 = -100 × 4,3100 = -431,00 zł, K_43 = -23 × 4,3100
    = -99,13 zł. Przed wpisem odmowa `ksiegi.korekta_waluta_bez_oryginalu` bez wpisu KPiR i bez rejestru VAT."""
    _remanenty(conn_uslugi)
    korekta = _korekta_eur_spoza_programu(conn_uslugi)

    with pytest.raises(KsiegiError) as przed:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="blad_rachunkowy", oryginal_spoza_programu=True, kontekst=kontekst,
        )
    assert przed.value.kod == "ksiegi.korekta_waluta_bez_oryginalu"
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0] == 0

    uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn_uslugi, korekta, kontekst=kontekst, kurs_pit=Decimal("4.3000"), tabela_pit="173/A/NBP/2026",
        kurs_vat=Decimal("4.3100"), tabela_vat="173/B/NBP/2026", data_kursu=date(2026, 12, 23),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", oryginal_spoza_programu=True, kontekst=kontekst,
    )

    kolumny = _kolumny(conn_uslugi, wynik.wpis_id)
    assert Decimal(str(kolumny["kol15_pozostale_wydatki"])) == Decimal("-430.00")
    rejestr = conn_uslugi.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()
    assert (Decimal(str(rejestr[0])), Decimal(str(rejestr[1]))) == (Decimal("-431.00"), Decimal("-99.13"))
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_zapisany'"
    ).fetchone()[0] == 1


def test_kurs_oryginalu_drugi_wpis_zastepuje_pierwszy_i_odrzuca_zle_wartosci(conn_uslugi, cfg, kontekst, tmp_path):
    """Kurs zero albo ujemny i pusta tabela to odmowa `kurs.oryginal_korekty` bez zmiany. Dopóki korekta nie jest
    zaksięgowana, kolejny poprawny wpis zastępuje poprzedni, a poprzednia wartość idzie do dziennika w `dane_przed`."""
    _remanenty(conn_uslugi)
    korekta = _korekta_eur_spoza_programu(conn_uslugi)

    def zapisz(kurs_pit: str, tabela: str, kurs_vat: str = "4.3100") -> None:
        uslugi_kursy.zapisz_kurs_oryginalu_korekty(
            conn_uslugi, korekta, kontekst=kontekst, kurs_pit=Decimal(kurs_pit), tabela_pit=tabela,
            kurs_vat=Decimal(kurs_vat), tabela_vat="173/B/NBP/2026", data_kursu=date(2026, 12, 23),
        )

    for kurs_pit, tabela in (("0", "173/A/NBP/2026"), ("-4.3", "173/A/NBP/2026"), ("4.3", "  ")):
        with pytest.raises(NieprawidloweDaneError) as blad:
            zapisz(kurs_pit, tabela)
        assert blad.value.kod == "kurs.oryginal_korekty"
    assert conn_uslugi.execute(
        "SELECT oryginal_kurs_vat FROM faktura_zakupu WHERE id = ?", (korekta,)
    ).fetchone()[0] is None

    zapisz("4.3000", "173/A/NBP/2026")
    # Korekta nie jest zaksięgowana, więc drugi wpis zastępuje pierwszy. Dziennik ma poprzednią wartość w `dane_przed`.
    zapisz("4.2000", "173/A/NBP/2026")
    assert conn_uslugi.execute(
        "SELECT oryginal_kurs_pit FROM faktura_zakupu WHERE id = ?", (korekta,)
    ).fetchone()[0] == "4.2000"
    slady = conn_uslugi.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_zapisany' ORDER BY id"
    ).fetchall()
    assert len(slady) == 2
    assert json.loads(slady[1][0])["kurs_pit"] == "4.3000"


@pytest.mark.parametrize(
    ("kurs_pit", "tabela", "data_kursu"),
    [
        (Decimal("NaN"), "173/A/NBP/2026", date(2026, 12, 23)),
        (Decimal("Infinity"), "173/A/NBP/2026", date(2026, 12, 23)),
        (Decimal("1E+5"), "173/A/NBP/2026", date(2026, 12, 23)),
        (Decimal("4.123456789"), "173/A/NBP/2026", date(2026, 12, 23)),
        (Decimal("4.3000"), "173/A/NBP", date(2026, 12, 23)),
        (Decimal("4.3000"), "173/A/NBP/2026", date(2026, 12, 26)),
        (Decimal("4.3000"), "173/A/NBP/2026", date(2026, 12, 28)),
    ],
)
def test_kurs_oryginalu_odrzuca_nieprawidlowe_liczby_tabele_i_daty(
    conn_uslugi, cfg, kontekst, tmp_path, kurs_pit, tabela, data_kursu
):
    """Kurs NaN albo nieskończony psuje porównanie, 1E+5 i dziewięć miejsc po przecinku to zapis, którego potem nie
    da się poprawić, a numer tabeli bez roku i z literą spoza A-C to nie tabela NBP. Sobota 26.12.2026 nie jest dniem
    roboczym, a 28.12.2026 to dzień wystawienia korekty, więc tabela musi być wcześniejsza. Każdy przypadek: odmowa
    `kurs.oryginal_korekty` i zero zapisu."""
    _remanenty(conn_uslugi)
    korekta = _korekta_eur_spoza_programu(conn_uslugi)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.zapisz_kurs_oryginalu_korekty(
            conn_uslugi, korekta, kontekst=kontekst, kurs_pit=kurs_pit, tabela_pit=tabela,
            kurs_vat=Decimal("4.3100"), tabela_vat="173/B/NBP/2026", data_kursu=data_kursu,
        )
    assert blad.value.kod == "kurs.oryginal_korekty"
    assert conn_uslugi.execute(
        "SELECT oryginal_kurs_pit FROM faktura_zakupu WHERE id = ?", (korekta,)
    ).fetchone()[0] is None


def test_korekta_z_nrksefn_bez_wpisu_mowi_o_poleceniu_a_z_wpisem_ksieguje(conn_uslugi, cfg, kontekst, tmp_path):
    """Faktura pierwotna spoza KSeF, której XML korekty wskazuje `NrKSeFN`, nie ma numeru, więc program jej nie zna.
    Odmowa bez wpisu nazywa polecenie `kurs oryginal-korekty`. Z wpisem człowieka korekta KOR -100 EUR liczy się po
    kursie PIT 4,3000: 100 x 4,3000 = 430,00 zł koszt."""
    _remanenty(conn_uslugi)
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-NRKSEFN", netto="-100.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty_kor_obok_bazy(conn_uslugi, "kor-nrksefn", None),
    )
    conn_uslugi.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '-23.00', brutto = '-123.00', netto_pln = '-450.00', "
        "kurs_nbp = '4.5000', tabela_nbp = '062/A/NBP/2026' WHERE id = ?",
        (korekta,),
    )
    conn_uslugi.commit()

    with pytest.raises(KsiegiError) as przed:
        rv_model.oryginal_korekty_waluty(conn_uslugi, korekta)
    assert przed.value.kod == "ksiegi.korekta_waluta_bez_oryginalu"
    assert "kurs oryginal-korekty" in str(przed.value)

    uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn_uslugi, korekta, kontekst=kontekst, kurs_pit=Decimal("4.3000"), tabela_pit="173/A/NBP/2026",
        kurs_vat=Decimal("4.3100"), tabela_vat="173/B/NBP/2026", data_kursu=date(2026, 12, 23),
    )
    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="blad_rachunkowy", oryginal_spoza_programu=True, kontekst=kontekst,
    )
    assert Decimal(str(_kolumny(conn_uslugi, wynik.wpis_id)["kol15_pozostale_wydatki"])) == Decimal("-430.00")


def test_wpis_czlowieka_przy_doplacie_ma_netto_w_kpir_po_tym_samym_kursie(conn_uslugi, cfg, kontekst, tmp_path, monkeypatch):
    """Dopłata +100 EUR, oryginał `ZAK-EUR-PLUS` spoza programu, kurs PIT 4,3000 wpisany przez człowieka, a własny kurs
    korekty 4,5000. Koszt 100 x 4,3000 = 430,00 zł, a netto w złotych, kurs i tabela korekty idą tym samym kursem.
    Zapłata 100 EUR po 4,4000 (440,00 zł) daje różnicę kosztową +10,00 zł. Przed poprawką netto zostaje 450,00 zł i
    różnica wychodzi przychodem 10,00 zł."""
    _remanenty(conn_uslugi)
    monkeypatch.setattr(
        "eliczydlo.kursy.nbp.pobierz",
        lambda waluta, dzien, *args, **kwargs: SimpleNamespace(
            kurs=Decimal("4.4000"), tabela="173/A/NBP/2026", data_publikacji=date(2026, 12, 24), blad=None
        ),
    )
    korekta = _korekta_eur_plus(conn_uslugi, tmp_path, vat="0.00", brutto="100.00")
    uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn_uslugi, korekta, kontekst=kontekst, kurs_pit=Decimal("4.3000"), tabela_pit="173/A/NBP/2026",
        kurs_vat=Decimal("4.3000"), tabela_vat="173/A/NBP/2026", data_kursu=date(2026, 12, 23),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    assert Decimal(str(_kolumny(conn_uslugi, wynik.wpis_id)["kol15_pozostale_wydatki"])) == Decimal("430.00")
    netto_pln, kurs, tabela = conn_uslugi.execute(
        "SELECT netto_pln, kurs_nbp, tabela_nbp FROM faktura_zakupu WHERE id = ?", (korekta,)
    ).fetchone()
    assert (Decimal(str(netto_pln)), kurs, tabela) == (Decimal("430.00"), "4.3000", "173/A/NBP/2026")

    pozycja = _pozycja_wyciagu(conn_uslugi, kwota="-100.00", data="2026-12-28")
    dop.zatwierdz_dopasowanie(conn_uslugi, pozycja, faktura_id=korekta, typ="zakup", kurs_platnosci=Decimal("4.4000"))
    nbp_pln, platnosc_pln = conn_uslugi.execute(
        "SELECT wartosc_nbp_pln, wartosc_platnosci_pln FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja,)
    ).fetchone()
    assert (Decimal(nbp_pln), Decimal(platnosc_pln)) == (Decimal("430.00"), Decimal("440.00"))
    przychod, koszt = conn_uslugi.execute(
        "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'"
    ).fetchone()
    assert (Decimal(przychod), Decimal(koszt)) == (Decimal("0"), Decimal("10.00"))


def test_wpis_czlowieka_ustepuje_oryginalowi_z_programu_i_zostawia_slad(conn_uslugi, cfg, kontekst, tmp_path):
    """Człowiek wpisał PIT 4,2000 i VAT 4,2500, zanim oryginał `ZAK-EUR-PLUS` pojawił się w programie. Gdy oryginał jest
    zaksięgowany, korekta idzie po kursie z programu: 100 x 4,3000 = 430,00 zł koszt i 430,00 zł netto. Zdanie o
    rozbieżności wraca w informacji o księgowaniu i idzie do dziennika, a wpis człowieka nie wygrywa."""
    korekta = _korekta_eur_plus(conn_uslugi, tmp_path, vat="0.00", brutto="100.00")
    uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn_uslugi, korekta, kontekst=kontekst, kurs_pit=Decimal("4.2000"), tabela_pit="173/A/NBP/2026",
        kurs_vat=Decimal("4.2500"), tabela_vat="173/A/NBP/2026", data_kursu=date(2026, 12, 23),
    )
    _zakup_eur_100_zaksiegowany(conn_uslugi, cfg, kontekst)

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    assert Decimal(str(_kolumny(conn_uslugi, wynik.wpis_id)["kol15_pozostale_wydatki"])) == Decimal("430.00")
    netto_pln, oryginal_kurs_pit = conn_uslugi.execute(
        "SELECT netto_pln, oryginal_kurs_pit FROM faktura_zakupu WHERE id = ?", (korekta,)
    ).fetchone()
    assert (Decimal(str(netto_pln)), oryginal_kurs_pit) == (Decimal("430.00"), "4.3000")
    # Zdanie liczy się przed zapisem księgowania, bo po nim kolumny oryginału niosą już kurs z programu. Wynik i dziennik idą razem.
    zdanie = (
        "Wpisany ręcznie kurs faktury pierwotnej (PIT 4.2000, VAT 4.2500) różni się od kursu z programu "
        "(PIT 4.3000, VAT 4.3100). Zaksięgowano po kursie z programu."
    )
    assert zdanie in (wynik.informacja or "")
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_rozny_od_wpisu'"
    ).fetchone()[0] == 1


def _zakup_eur_pominiety(conn: sqlite3.Connection, cfg, kontekst) -> int:
    """Oryginał `ZAK-EUR-PLUS` w EUR: 100 EUR netto, 23 EUR VAT, kurs NBP 4,3000, kurs VAT 4,3100. Pomija go funkcja
    programu przed księgowaniem, tak jak robi to człowiek w produkcji, zamiast ręcznego wpisu do tabeli."""
    zakup = _wstaw_fakture(
        conn, nr_ksef="ZAK-EUR-PLUS", netto="100.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '23.00', brutto = '123.00', netto_pln = '430.00', "
        "kurs_nbp = '4.3000', kurs_vat = '4.3100', tabela_nbp = '173/A/NBP/2026', tabela_vat = '173/A/NBP/2026', "
        "data_wykonania = '2026-12-03', data_obowiazku = '2026-12-03' WHERE id = ?",
        (zakup,),
    )
    conn.commit()
    uslugi_ksef.pomin_fakture_zakupu(cfg, conn, zakup, powod="test: oryginal poza KPiR", kontekst=kontekst)
    return zakup


def _zakup_eur_reprezentacja_z_wierszem(conn: sqlite3.Connection, cfg, kontekst) -> int:
    """Oryginał `ZAK-EUR-PLUS` w EUR: 100 EUR netto, 23 EUR VAT, kurs NBP 4,3000, kurs VAT 4,3100. Nie jest kosztem
    w KPiR (reprezentacja), ale VAT naliczony jest odliczony: wiersz rejestru VAT z `zasilanie_zakup`, prawo pełne.
    Bez wiersza rejestru korekta zmniejszająca odmawia (`kpir.korekta_vat_bez_odliczenia_oryginalu`), więc wiersz
    musi istnieć, zanim korekta trafi do księgowania."""
    zakup = _wstaw_fakture(
        conn, nr_ksef="ZAK-EUR-PLUS", netto="100.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '23.00', brutto = '123.00', netto_pln = '430.00', "
        "kurs_nbp = '4.3000', kurs_vat = '4.3100', tabela_nbp = '173/A/NBP/2026', reprezentacja = 1, "
        "data_wykonania = '2026-12-03', data_obowiazku = '2026-12-03' WHERE id = ?",
        (zakup,),
    )
    conn.commit()
    rv_model.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="pelne")
    return zakup


def test_doplata_do_pominietego_oryginalu_odmawia_przed_zapisem(conn_uslugi, cfg, kontekst, tmp_path):
    """Dopłata +100 EUR do oryginału `ZAK-EUR-PLUS` pominiętego w KPiR. Podwyżka weszłaby do kosztu po cichu, a program jej
    nie zalicza, więc odmawia (`kpir.korekta_zwieksza_oryginal_nie_kosztem`) przed zapisem: nie ma wiersza KPiR ani wiersza
    rejestru VAT korekty. Gałąź tylko VAT dotyczy korekty zmniejszającej, nie dopłaty."""
    _remanenty(conn_uslugi)
    _zakup_eur_pominiety(conn_uslugi, cfg, kontekst)
    korekta = _korekta_eur_plus(conn_uslugi, tmp_path, vat="0.00", brutto="100.00")

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="pozostale", kontekst=kontekst,
        )
    assert blad.value.kod == "kpir.korekta_zwieksza_oryginal_nie_kosztem"
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0] == 0
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()[0] == 0


def test_rozbieznosc_w_galezi_tylko_vat_jest_w_wyniku_i_w_dzienniku(conn_uslugi, cfg, kontekst, tmp_path):
    """Wpis człowieka (PIT 4,2000, VAT 4,2500) zapisuje się, dopóki oryginał `ZAK-EUR-PLUS` nie jest w programie: znany
    oryginał odrzuca ręczny wpis (`kurs.oryginal_korekty`). Potem oryginał trafia do programu jako reprezentacja: nie był
    kosztem w KPiR, ale ma odliczony wiersz rejestru VAT. Korekta -100 EUR zmienia tylko VAT w rejestrze, bez wpisu KPiR.
    Przy księgowaniu rozbieżność z kursem programu (PIT 4,3000, VAT 4,3100) idzie do wyniku i do dziennika, jeden wpis.
    Rejestr VAT dostaje kurs programu 4,3100, nie wpis 4,2500.
    Ręcznie: netto w złotych -100,00 x 4,3000 = -430,00 zł (kurs PIT, jak koszt w KPiR); VAT korekty 0,00 EUR."""
    _remanenty(conn_uslugi)
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-EUR-MINUS", netto="-100.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty_kor_obok_bazy(conn_uslugi, "kor-eur-minus", "ZAK-EUR-PLUS"),
    )
    conn_uslugi.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '0.00', brutto = '-100.00', netto_pln = '-450.00', "
        "kurs_nbp = '4.5000', tabela_nbp = '062/A/NBP/2026' WHERE id = ?",
        (korekta,),
    )
    conn_uslugi.commit()
    uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn_uslugi, korekta, kontekst=kontekst, kurs_pit=Decimal("4.2000"), tabela_pit="173/A/NBP/2026",
        kurs_vat=Decimal("4.2500"), tabela_vat="173/A/NBP/2026", data_kursu=date(2026, 12, 23),
    )
    _zakup_eur_reprezentacja_z_wierszem(conn_uslugi, cfg, kontekst)

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    assert wynik.wpis_id is None
    assert wynik.informacja is not None and "Wpisany ręcznie kurs faktury pierwotnej (PIT 4.2000, VAT 4.2500)" in wynik.informacja
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_rozny_od_wpisu'"
    ).fetchone()[0] == 1
    netto_pln, kurs_vat = conn_uslugi.execute(
        "SELECT netto_pln, oryginal_kurs_vat FROM faktura_zakupu WHERE id = ?", (korekta,)
    ).fetchone()
    assert (Decimal(str(netto_pln)), kurs_vat) == (Decimal("-430.00"), "4.3100")


def test_kurs_vat_niezaksiegowanej_korekty_idzie_po_oryginale_z_programu(conn_uslugi, cfg, kontekst, tmp_path):
    """Wpis człowieka dla VAT 4,2500 nie wygrywa z oryginałem w programie (VAT 4,3100) przy odczycie kursu rejestru VAT.
    Korekta jeszcze nie ma wiersza rejestru, więc kurs idzie od oryginału: 4,3100, jak w rejestrze po zaksięgowaniu."""
    korekta = _korekta_eur_plus(conn_uslugi, tmp_path)
    uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn_uslugi, korekta, kontekst=kontekst, kurs_pit=Decimal("4.2000"), tabela_pit="173/A/NBP/2026",
        kurs_vat=Decimal("4.2500"), tabela_vat="173/A/NBP/2026", data_kursu=date(2026, 12, 23),
    )
    _zakup_eur_100_zaksiegowany(conn_uslugi, cfg, kontekst)

    kursor = conn_uslugi.execute("SELECT * FROM faktura_zakupu WHERE id = ?", (korekta,))
    faktura = dict(zip([opis[0] for opis in kursor.description], kursor.fetchone()))
    assert rv_model.kurs_vat_zakupu(conn_uslugi, faktura) == Decimal("4.3100")


def _oryginal_50_i_korekta(conn: sqlite3.Connection, cfg, kontekst, tmp_path) -> tuple[int, int]:
    """Oryginał 10 000,00 zł netto i 2 300,00 zł VAT z częściowym odliczeniem 0,5 (prewspółczynnik z art. 86 ust. 2a),
    zaksięgowany w 10.2026 z rejestrem VAT. Zwraca (id oryginału, id korekty). Korekta KOR -1 000,00 zł netto i
    -230,00 zł VAT, przyjęta 28.12.2026, jeszcze niezaksięgowana."""
    _remanenty(conn)
    zakup = _wstaw_fakture(
        conn, nr_ksef="ZAK-50", netto="10000.00",
        data_wystawienia="2026-10-12", data_przyjecia_ksef="2026-10-12T09:00:00+00:00",
    )
    conn.execute("UPDATE faktura_zakupu SET vat = '2300.00', brutto = '12300.00' WHERE id = ?", (zakup,))
    conn.commit()
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, zakup, miesiac="2026-10", kolumna_kosztu="15", odliczenie="czesciowe",
        proporcja=Decimal("0.5"), podstawa_czesciowego="prewspolczynnik_86_2a", kontekst=kontekst,
    )
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-50", netto="-1000.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-50.xml", "ZAK-50"),
    )
    conn.execute("UPDATE faktura_zakupu SET vat = '-230.00', brutto = '-1230.00' WHERE id = ?", (korekta,))
    conn.commit()
    return zakup, korekta


def _k_43_faktury(conn: sqlite3.Connection, faktura_id: int) -> Decimal:
    return Decimal(
        str(conn.execute("SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)).fetchone()[0])
    )


def test_korekta_z_kosztem_bierze_prawo_oryginalu_50_procent(conn_uslugi, cfg, kontekst, tmp_path):
    """Oryginał z `_oryginal_50_i_korekta`: odliczenie 0,5 z prewspółczynnika. Korekta bez wyboru prawa, przyczyna
    `pozostale`, w 12.2026. Ręcznie: VAT odliczony oryginału 2 300 x 0,5 = 1 150,00 zł, korekta -230 x 0,5 = -115,00 zł
    (K_43), razem K_43 = 1 150 - 115 = 1 035,00 zł. Nieodliczony VAT korekty -115,00 zł wchodzi w koszt razem z netto:
    -1 000 - 115 = -1 115,00 zł, czyli przychód 1 115,00 zł w kol. 10 i 11, kol. 15 = 0. Dziś: K_43 = -230,00 zł
    (prawo `pelne` z domyślnego wyboru), razem 920,00 zł, nadwyżka 1 000,00 zł."""
    zakup, korekta = _oryginal_50_i_korekta(conn_uslugi, cfg, kontekst, tmp_path)

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale",
        kontekst=kontekst,
    )

    kolumny = _kolumny(conn_uslugi, wynik.wpis_id)
    assert Decimal(str(kolumny["kol15_pozostale_wydatki"])) == ZERO
    assert Decimal(str(kolumny["kol10_pozostale_przychody"])) == Decimal("1115.00")
    assert Decimal(str(kolumny["kol11_razem_przychod"])) == Decimal("1115.00")
    assert _k_43_faktury(conn_uslugi, korekta) == Decimal("-115.00")
    assert _k_43_faktury(conn_uslugi, zakup) + _k_43_faktury(conn_uslugi, korekta) == Decimal("1035.00")


def test_korekta_z_kosztem_z_innym_prawem_niz_oryginal_odmawia_przed_zapisem(conn_uslugi, cfg, kontekst, tmp_path):
    """Ten sam układ, ale wybór `pelne` w korekcie zmienia prawo oryginału (50 %). Oczekiwane: odmowa
    `kpir.prawo_korekty_rozni_sie_od_oryginalu`, bez wpisu KPiR i bez wiersza rejestru dla korekty."""
    _, korekta = _oryginal_50_i_korekta(conn_uslugi, cfg, kontekst, tmp_path)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
            przyczyna_korekty="pozostale", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.prawo_korekty_rozni_sie_od_oryginalu"
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (korekta,)
    ).fetchone()[0] == 0
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()[0] == 0


def test_cli_korekta_z_kosztem_przepis_bierze_prawo_oryginalu(tmp_path, capsys):
    """`--odliczenie przepis` w CLI to brak wyboru: prawo idzie z oryginału, tak jak w usłudze. Ta sama liczba: K_43
    korekty -115,00 zł (230 x 0,5 = 115)."""
    from eliczydlo.__main__ import main

    cfg = _zapisz_config_cli(tmp_path)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    wstaw_rachunek_wlasny_domyslny(conn)
    _, korekta = _oryginal_50_i_korekta(conn, cfg, kontekst_testowy("zakup 50 %"), tmp_path)
    conn.close()

    kod = main(
        ["--config", str(tmp_path / "config.toml"), "kpir", "zaksieguj", "zakup",
         "--faktura-id", str(korekta), "--miesiac", "2026-12", "--kolumna", "15", "--odliczenie", "przepis",
         "--przyczyna-korekty", "pozostale"]
    )

    assert kod == 0
    conn = db.polacz(tmp_path / "dane" / "k.db")
    assert _k_43_faktury(conn, korekta) == Decimal("-115.00")
    conn.close()


def _zakup_eur_100_zaksiegowany(conn: sqlite3.Connection, cfg, kontekst) -> int:
    """Oryginał 100 EUR netto i 23 EUR VAT z 10.12.2026, kurs NBP 4,3000 (koszt), kurs VAT 4,3100, zaksięgowany w 12.2026
    z prawem `pelne`: koszt 430,00 zł."""
    _remanenty(conn)
    zakup = _wstaw_fakture(
        conn, nr_ksef="ZAK-EUR-PLUS", netto="100.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '23.00', brutto = '123.00', netto_pln = '430.00', "
        "kurs_nbp = '4.3000', kurs_vat = '4.3100', tabela_nbp = '173/A/NBP/2026', "
        "data_wykonania = '2026-12-03', data_obowiazku = '2026-12-03' WHERE id = ?",
        (zakup,),
    )
    conn.commit()
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, zakup, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne", kontekst=kontekst
    )
    return zakup


def _korekta_eur_plus(conn: sqlite3.Connection, tmp_path, *, vat: str = "23.00", brutto: str = "123.00") -> int:
    """Dopłata +100 EUR do oryginału `ZAK-EUR-PLUS`, z własnym kursem 4,5000 i netto w złotych 450,00 zł. Domyślnie
    z VAT 23 EUR; test różnicy podaje `vat=0`, bo zapłata idzie wtedy na całe brutto (netto = brutto)."""
    korekta = _wstaw_fakture(
        conn, nr_ksef="KOR-EUR-PLUS", netto="100.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty_kor_obok_bazy(conn, "kor-eur-plus", "ZAK-EUR-PLUS"),
    )
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = ?, brutto = ?, netto_pln = '450.00', "
        "kurs_nbp = '4.5000', tabela_nbp = '062/A/NBP/2026' WHERE id = ?",
        (vat, brutto, korekta),
    )
    conn.commit()
    return korekta


def _pozycja_wyciagu(conn: sqlite3.Connection, *, kwota: str, data: str) -> int:
    """Pozycja z rachunku `PL1` w euro (rachunek jest w kartotece, więc waluta kwoty jest znana)."""
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, waluta, "
        "zrodlo, aktywny, domyslny) VALUES ('wlasny', NULL, 'Testowa firma', 'PL1', NULL, 'EUR', 'recznie', 1, 0)"
    )
    conn.commit()
    pozycja = bank_model.PozycjaWyciagu(
        rachunek_wlasny="PL1", data_waluty=data, kwota=Decimal(kwota), opis="przelew", zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    return bank_model.importuj(conn, [pozycja]).zaimportowane[0]


def test_doplata_w_walucie_zaplacona_drozej_daje_koszt_nie_przychod(conn_uslugi, cfg, kontekst, tmp_path, monkeypatch):
    """Dopłata +100 EUR do faktury 100 EUR. Koszt korekty idzie po kursie oryginału: 100 x 4,3000 = 430,00 zł, a netto
    w złotych korekty ma tę samą kwotę. Zapłata 100 EUR po 4,4000 to 440,00 zł, więc różnica 10,00 zł jest kosztem:
    zapłacono więcej, niż zaksięgowano. Bez poprawki netto korekty wynosi 450,00 zł i różnica wychodzi przychodem."""
    # Rachunek w euro: program wymaga kursu z tabeli NBP z dnia roboczego przed zapłatą (4,4000), bez sieci.
    monkeypatch.setattr(
        "eliczydlo.kursy.nbp.pobierz",
        lambda waluta, dzien, *args, **kwargs: SimpleNamespace(
            kurs=Decimal("4.4000"), tabela="173/A/NBP/2026", data_publikacji=date(2026, 12, 24), blad=None
        ),
    )
    zakup = _zakup_eur_100_zaksiegowany(conn_uslugi, cfg, kontekst)
    korekta = _korekta_eur_plus(conn_uslugi, tmp_path, vat="0.00", brutto="100.00")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    assert Decimal(str(_kolumny(conn_uslugi, wynik.wpis_id)["kol15_pozostale_wydatki"])) == Decimal("430.00")
    netto_pln, kurs, tabela = conn_uslugi.execute(
        "SELECT netto_pln, kurs_nbp, tabela_nbp FROM faktura_zakupu WHERE id = ?", (korekta,)
    ).fetchone()
    assert (Decimal(str(netto_pln)), kurs, tabela) == (Decimal("430.00"), "4.3000", "173/A/NBP/2026")

    pozycja = _pozycja_wyciagu(conn_uslugi, kwota="-100.00", data="2026-12-28")
    dop.zatwierdz_dopasowanie(conn_uslugi, pozycja, faktura_id=korekta, typ="zakup", kurs_platnosci=Decimal("4.4000"))

    nbp_pln, platnosc_pln = conn_uslugi.execute(
        "SELECT wartosc_nbp_pln, wartosc_platnosci_pln FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja,)
    ).fetchone()
    assert (Decimal(nbp_pln), Decimal(platnosc_pln)) == (Decimal("430.00"), Decimal("440.00"))
    przychod, koszt = conn_uslugi.execute(
        "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'dowod_wewnetrzny'"
    ).fetchone()
    assert (Decimal(przychod), Decimal(koszt)) == (Decimal("0"), Decimal("10.00"))



def test_korekta_zaksiegowana_przed_migracja_liczy_sie_po_wlasnym_kursie(conn_uslugi, cfg, kontekst, tmp_path):
    """Korekta zaksięgowana przed migracją 0501 nie ma kolumn kursu oryginału, a ma wiersz rejestru VAT. Jej VAT liczy się
    po własnym kursie, jak przed zmianą, i nie szuka faktury pierwotnej: tu oryginał jest już pod innym numerem KSeF,
    więc wyszukanie by zawiodło, a przed poprawką korekta roczna i proporcja odmawiały."""
    zakup = _zakup_eur_100_zaksiegowany(conn_uslugi, cfg, kontekst)
    korekta = _korekta_eur_plus(conn_uslugi, tmp_path)
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", odliczenie="pelne",
        przyczyna_korekty="pozostale", kontekst=kontekst,
    )
    # Stan sprzed migracji: korekta ma własny kurs 4,5000 i netto 450,00 zł, bez kolumn kursu oryginału.
    conn_uslugi.execute(
        "UPDATE faktura_zakupu SET oryginal_kurs_pit = NULL, oryginal_tabela_pit = NULL, oryginal_kurs_vat = NULL, "
        "oryginal_tabela_vat = NULL, oryginal_data_kursu = NULL, netto_pln = '450.00', kurs_nbp = '4.5000', "
        "tabela_nbp = '062/A/NBP/2026' WHERE id = ?",
        (korekta,),
    )
    conn_uslugi.execute("UPDATE faktura_zakupu SET nr_ksef = 'ZAK-PRZENIESIONY' WHERE id = ?", (zakup,))
    conn_uslugi.commit()
    kolumny = ", ".join(rv_model._KOLUMNY_KURSU_VAT)
    faktura = dict(
        zip(
            rv_model._KOLUMNY_KURSU_VAT,
            conn_uslugi.execute(f"SELECT {kolumny} FROM faktura_zakupu WHERE id = ?", (korekta,)).fetchone(),
        )
    )

    assert rv_model.kurs_vat_zakupu(conn_uslugi, faktura) == Decimal("4.5000")


def test_korekta_bez_pliku_xml_ma_wlasna_przyczyne(conn_uslugi, tmp_path):
    """Korekta w EUR bez pliku XML: program nie wie, która faktura jest pierwotna. Przyczyna to brak pliku XML tej korekty,
    a nie brak faktury pierwotnej w programie (kod `ksiegi.korekta_waluta_bez_xml`)."""
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BEZ-XML", netto="-100.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00", sciezka_xml=str(tmp_path / "nie-ma-pliku.xml"),
    )
    conn_uslugi.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (korekta,))
    conn_uslugi.commit()

    with pytest.raises(KsiegiError) as blad:
        rv_model.oryginal_korekty_waluty(conn_uslugi, korekta)

    assert blad.value.kod == "ksiegi.korekta_waluta_bez_xml"


def test_korekta_w_innej_walucie_niz_oryginal_ma_wlasna_przyczyne(conn_uslugi, tmp_path):
    """Korekta w EUR wskazuje w XML fakturę pierwotną w złotych, która jest w programie. Program nie przelicza wtedy
    po kursie pierwotnej, więc przyczyną jest inna waluta (kod `ksiegi.korekta_waluta_inna_waluta`), a nie brak oryginału."""
    _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-PLN-PIERWOTNA", netto="100.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-INNA-WALUTA", netto="-100.00", rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty_kor_obok_bazy(conn_uslugi, "kor-inna-waluta", "ZAK-PLN-PIERWOTNA"),
    )
    conn_uslugi.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (korekta,))
    conn_uslugi.commit()

    with pytest.raises(KsiegiError) as blad:
        rv_model.oryginal_korekty_waluty(conn_uslugi, korekta)

    assert blad.value.kod == "ksiegi.korekta_waluta_inna_waluta"
    assert "FV/ZAK-PLN-PIERWOTNA" in str(blad.value)


def test_korekta_srodka_z_prawem_czesciowym_wchodzi_do_vat_oryginalu(conn_uslugi, cfg, kontekst, tmp_path):
    """Środek 20 000,00 zł netto i 4 600,00 zł VAT z prawem `pelne`. Korekta KOR -5 000,00 zł netto i -1 150,00 zł VAT
    zaksięgowana z tym samym znacznikiem środka. Ona nie jest osobnym środkiem: jej kwoty wchodzą do VAT oryginału,
    czyli 4 600,00 - 1 150,00 = 3 450,00 zł. Ta kwota daje korektę proporcji K_44 przy zmianie prawa o 0,1 w roku 5-letnim:
    0,1 x 3 450 / 5 = 69,00 zł. Przed poprawką VAT oryginału to 4 600,00 zł (korekta liczyła się jako osobny środek)."""
    zakup = _srodek_z_rejestrem(conn_uslugi, cfg, kontekst)
    korekta = _korekta_srodka(
        conn_uslugi, tmp_path, nr_ksef="KOR-SRODEK-CZESC", netto="-5000.00", vat="-1150.00", brutto="-6150.00",
        z_rodzajem_kor=True,
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    assert rv_model.korekty_srodka_w_zlotych(conn_uslugi, zakup) == (Decimal("-5000.00"), Decimal("-1150.00"))
    assert korekty_vat._vat_zakupu_pln(conn_uslugi, {"faktura_zakupu_id": zakup}) == Decimal("3450.00")


def test_minimum_wartosci_srodka_liczy_zaksiegowana_korekte(conn_uslugi, cfg, kontekst, tmp_path):
    """Środek 20 000,00 zł netto, VAT 4 600,00 zł z prawem `pelne`, korekta KOR -5 000,00 zł netto i -1 150,00 zł VAT
    zaksięgowana przed przyjęciem. Wartość w skrzynce i minimum to 20 000,00 - 5 000,00 = 15 000,00 zł (VAT nieodliczony 0).
    Przyjęcie za 14 999,00 zł odmawia, za 15 000,00 zł przechodzi. Przed poprawką minimum to 20 000,00 zł i 15 000,00 zł
    też odmawia (`kpir.wartosc_srodka_za_niska`)."""
    zakup = _srodek_z_rejestrem(conn_uslugi, cfg, kontekst)
    korekta = _korekta_srodka(
        conn_uslugi, tmp_path, nr_ksef="KOR-SRODEK-MIN", netto="-5000.00", vat="-1150.00", brutto="-6150.00",
        z_rodzajem_kor=True,
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst,
    )
    (pozycja,) = uslugi_kpir.zakupy_bez_przyjetego_srodka(conn_uslugi)
    assert pozycja.wartosc == Decimal("15000.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
            cfg, conn_uslugi, kontekst=kontekst, nazwa="Maszyna", kst="491", data_przyjecia=date(2026, 12, 28),
            wartosc_poczatkowa=Decimal("14999.00"), faktura_zakupu_id=zakup,
        )
    assert blad.value.kod == "kpir.wartosc_srodka_za_niska"

    uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg, conn_uslugi, kontekst=kontekst, nazwa="Maszyna", kst="491", data_przyjecia=date(2026, 12, 28),
        wartosc_poczatkowa=Decimal("15000.00"), faktura_zakupu_id=zakup,
    )


def _srodek_eur_z_rejestrem(conn: sqlite3.Connection, cfg, kontekst, *, nr_ksef: str = "ZAK-SRODEK-EUR") -> int:
    """Środek trwały 5 000 EUR netto i 1 150 EUR VAT z 10.12.2026, kurs 4,3000 dla PIT i VAT (dzień obowiązku 3.12),
    zaksięgowany w 12.2026 z prawem `pelne`. W złotych: 21 500,00 zł netto i 4 945,00 zł VAT. Koszt w KPiR to 0,
    bo wartość przekracza 10 000 zł, więc wszystko idzie do rejestru VAT."""
    _remanenty(conn)
    zakup = _wstaw_fakture(
        conn, nr_ksef=nr_ksef, netto="5000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = '1150.00', brutto = '6150.00', netto_pln = '21500.00', "
        "kurs_nbp = '4.3000', kurs_vat = '4.3000', tabela_nbp = '173/A/NBP/2026', tabela_vat = '173/A/NBP/2026', "
        "data_wykonania = '2026-12-03', data_obowiazku = '2026-12-03' WHERE id = ?",
        (zakup,),
    )
    conn.commit()
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, zakup, miesiac="2026-12", kolumna_kosztu="15", srodek_trwaly=True, odliczenie="pelne",
        kontekst=kontekst,
    )
    return zakup


def _korekta_srodka_eur(
    conn: sqlite3.Connection, tmp_path, *, nr_ksef: str, netto: str, vat: str, brutto: str,
    oryginal: str = "ZAK-SRODEK-EUR",
) -> int:
    """Korekta KOR w EUR do środka `ZAK-SRODEK-EUR`. Na korekcie zapisany jest własny kurs 4,5000, a do rejestru
    ma wejść kurs oryginału 4,3000."""
    korekta = _wstaw_fakture(
        conn, nr_ksef=nr_ksef, netto=netto, rodzaj_faktury="KOR",
        data_wystawienia="2026-12-28", data_przyjecia_ksef="2026-12-28T10:00:00+00:00",
        data_nadania="2026-12-28T10:00:00+00:00",
        sciezka_xml=_xml_korekty_kor_obok_bazy(conn, nr_ksef.lower(), oryginal),
    )
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', vat = ?, brutto = ?, netto_pln = ?, kurs_nbp = '4.5000', "
        "tabela_nbp = '062/A/NBP/2026' WHERE id = ?",
        (vat, brutto, str(Decimal(netto) * Decimal("4.5")), korekta),
    )
    conn.commit()
    return korekta


def test_korekta_srodka_w_walucie_idzie_po_kursie_oryginalu_przy_kazdym_odczycie(conn_uslugi, cfg, kontekst, tmp_path):
    """Środek 5 000 EUR netto i 1 150 EUR VAT po 4,3000 (21 500,00 zł netto, 4 945,00 zł VAT). Korekta -1 000 EUR
    i -230 EUR z własnym kursem 4,5000. Kurs korekty to kurs oryginału, więc w rejestrze -4 300,00 zł i -989,00 zł.
    Wartość początkowa 21 500 - 4 300 = 17 200,00 zł, VAT 4 945 - 989 = 3 956,00 zł. Przed poprawką wiersz korekty
    dostawał własny kurs (-4 500 i -1 035), a późniejszy odczyt wartości dawał 17 000,00 zł i VAT 3 910,00 zł."""
    zakup = _srodek_eur_z_rejestrem(conn_uslugi, cfg, kontekst)
    korekta = _korekta_srodka_eur(
        conn_uslugi, tmp_path, nr_ksef="KOR-SRODEK-EUR", netto="-1000.00", vat="-230.00", brutto="-1230.00",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale",
        kontekst=kontekst,
    )

    assert rv_model.kwoty_zakupu_pln(conn_uslugi, korekta) == (Decimal("-4300.00"), Decimal("-989.00"))
    assert kpir_srodki_trwale.wartosc_zakupu_jako_srodka(conn_uslugi, zakup) == Decimal("17200.00")
    assert korekty_vat._vat_zakupu_pln(conn_uslugi, {"faktura_zakupu_id": zakup}) == Decimal("3956.00")


def test_korekta_srodka_w_walucie_do_zera_zostawia_zero(conn_uslugi, cfg, kontekst, tmp_path):
    """Korekta -5 000 EUR i -1 150 EUR zeruje środek z testu wyżej. Wartość początkowa i VAT oryginału mają wyjść 0,00 zł.
    Przed poprawką korekta liczyła się po 4,5000 (-22 500 zł), więc wartość wychodziła -1 000 zł."""
    zakup = _srodek_eur_z_rejestrem(conn_uslugi, cfg, kontekst)
    korekta = _korekta_srodka_eur(
        conn_uslugi, tmp_path, nr_ksef="KOR-SRODEK-EUR-ZERO", netto="-5000.00", vat="-1150.00", brutto="-6150.00",
    )
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale",
        kontekst=kontekst,
    )

    assert kpir_srodki_trwale.wartosc_zakupu_jako_srodka(conn_uslugi, zakup) == Decimal("0")
    assert korekty_vat._vat_zakupu_pln(conn_uslugi, {"faktura_zakupu_id": zakup}) == Decimal("0")


def test_zasilanie_korekty_pojazdu_w_walucie_bierze_kurs_oryginalu(conn_uslugi, cfg, kontekst, tmp_path):
    """Korekta z proporcji (pojazd w `korekty_vat`) zapisuje wiersz przez `zasilanie_zakup` bez KPiR. Korekta -1 000 EUR
    i -230 EUR, prawo częściowe 0,5 (art. 90). Netto w rejestrze -4 300,00 zł (K_40, pełne), VAT -989 x 0,5 = -494,50 zł
    (K_41). Przed poprawką kurs korekty to 4,5000: K_40 -4 500,00 zł i K_41 -517,50 zł."""
    _srodek_eur_z_rejestrem(conn_uslugi, cfg, kontekst)
    korekta = _korekta_srodka_eur(
        conn_uslugi, tmp_path, nr_ksef="KOR-SRODEK-EUR-POJAZD", netto="-1000.00", vat="-230.00", brutto="-1230.00",
    )

    rv_model.zasilanie_zakup(
        conn_uslugi, korekta, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"),
        srodek_trwaly=True, podstawa_czesciowego="art90",
    )

    k_40, k_41 = conn_uslugi.execute(
        "SELECT k_40, k_41 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()
    assert (Decimal(str(k_40)), Decimal(str(k_41))) == (Decimal("-4300.00"), Decimal("-494.50"))


def test_korekta_srodka_bez_czynnego_wiersza_oryginalu_zapisuje_kurs_oryginalu(conn_uslugi, cfg, kontekst, tmp_path):
    """Środek 5 000 EUR netto z flagą środka w KPiR (koszt 0), ale jego wiersz rejestru VAT anulowany, więc oryginał nie
    ma VAT do zmiany i korekta nie trafia do rejestru. Korekta -1 000 EUR z własnym kursem 4,5000 dostaje kurs oryginału
    4,3000 i tabelę 173/A/NBP/2026: netto w złotych -4 300,00 zł (1 000 x 4,30), czyli ta sama kwota, którą liczą różnice
    kursowe. Przed poprawką zostaje -4 500,00 zł i kurs 4,5000."""
    zakup = _srodek_eur_z_rejestrem(conn_uslugi, cfg, kontekst, nr_ksef="ZAK-SRODEK-R8")
    conn_uslugi.execute(
        "UPDATE rejestr_vat_zakup SET anulowany_powod = 'test: brak czynnego wiersza' WHERE faktura_zakupu_id = ?",
        (zakup,),
    )
    conn_uslugi.commit()
    korekta = _korekta_srodka_eur(
        conn_uslugi, tmp_path, nr_ksef="KOR-SRODEK-R8", netto="-1000.00", vat="-230.00", brutto="-1230.00",
        oryginal="ZAK-SRODEK-R8",
    )

    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="pozostale",
        kontekst=kontekst,
    )

    netto_pln, kurs, tabela = conn_uslugi.execute(
        "SELECT netto_pln, kurs_nbp, tabela_nbp FROM faktura_zakupu WHERE id = ?", (korekta,)
    ).fetchone()
    assert (Decimal(str(netto_pln)), kurs, tabela) == (Decimal("-4300.00"), "4.3000", "173/A/NBP/2026")


def _korekta_srodka_z_wpisem_czlowieka(conn, cfg, kontekst, tmp_path, *, nr_ksef: str) -> int:
    """Korekta -1 000 EUR do środka w EUR, zanim jego oryginał trafi do programu, z wpisem człowieka PIT 4,2000 i VAT
    4,2500 (tabela 173/A/NBP/2026). Potem oryginał zostaje zaksięgowany, a jego wiersz rejestru VAT anulowany, więc nie
    ma czynnego wiersza. Wpis człowieka wygrywa tylko do chwili, gdy oryginał jest znany: wtedy korekta idzie po
    kursie z programu (PIT 4,3000, VAT 4,3100), a rozbieżność wraca do wyniku. Zwraca id korekty."""
    korekta = _korekta_srodka_eur(
        conn, tmp_path, nr_ksef=f"{nr_ksef}-KOR", netto="-1000.00", vat="-230.00", brutto="-1230.00",
        oryginal=f"{nr_ksef}-SRODEK",
    )
    uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn, korekta, kontekst=kontekst, kurs_pit=Decimal("4.2000"), tabela_pit="173/A/NBP/2026",
        kurs_vat=Decimal("4.2500"), tabela_vat="173/A/NBP/2026", data_kursu=date(2026, 12, 23),
    )
    zakup = _srodek_eur_z_rejestrem(conn, cfg, kontekst, nr_ksef=f"{nr_ksef}-SRODEK")
    conn.execute(
        "UPDATE rejestr_vat_zakup SET anulowany_powod = 'test: brak czynnego wiersza' WHERE faktura_zakupu_id = ?",
        (zakup,),
    )
    conn.commit()
    return korekta


def test_cli_korekta_srodka_bez_czynnego_wiersza_pokazuje_zdanie_o_rozbieznosci(tmp_path, capsys):
    """CLI `kpir zaksieguj zakup` dla korekty środka bez czynnego wiersza rejestru VAT oryginału, z wcześniejszym wpisem
    człowieka (PIT 4,2000, VAT 4,2500). Wynik niesie zdanie o rozbieżności i CLI ma je wypisać, bo człowiek musi wiedzieć,
    że jego wpis przegrał. Przed poprawką CLI wypisywało tylko opis kosztu.
    Ręcznie: korekta -1 000 EUR x 4,3000 = -4 300,00 zł netto (kurs PIT oryginału). Kurs VAT oryginału to 4,3000, bo
    dzień tabeli VAT (3.12) jest ten sam co dzień tabeli PIT, a oryginał ma `kurs_nbp` 4,3000.
    Gałąź bez czynnego wiersza nie wywołuje `zasilanie_zakup`, więc anulowany wiersz nie daje tu odmowy."""
    from eliczydlo.__main__ import main

    cfg = _zapisz_config_cli(tmp_path)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    wstaw_rachunek_wlasny_domyslny(conn)
    korekta = _korekta_srodka_z_wpisem_czlowieka(
        conn, cfg, kontekst_testowy("cli srodek"), tmp_path, nr_ksef="CLI-EUR",
    )
    conn.close()

    kod = main(
        ["--config", str(tmp_path / "config.toml"), "kpir", "zaksieguj", "zakup",
         "--faktura-id", str(korekta), "--miesiac", "2026-12", "--kolumna", "15", "--odliczenie", "pelne",
         "--przyczyna-korekty", "pozostale"]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "Zaksięgowano korektę bez wpisu KPiR i bez wiersza rejestru VAT." in wyjscie
    assert "Wpisany ręcznie kurs faktury pierwotnej (PIT 4.2000, VAT 4.2500)" in wyjscie
    assert "różni się od kursu z programu (PIT 4.3000, VAT 4.3000)" in wyjscie
