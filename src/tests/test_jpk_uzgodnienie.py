"""Testy `jpk.uzgodnienie` — stały test antyrozjazdowy KPIR<->JPK (
zadanie): suma netto sprzedaży w JPK_V7M = suma kolumny 9 KPIR za ten
sam okres, z tolerancją na tytuły niepodlegające VAT."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.jpk import uzgodnienie
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import oss as uslugi_oss
from tests.conftest import kontekst_testowy
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, zapisz_xml_sme

_OKRES = "2026-10"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def _zaksieguj_przychod_z_faktury(
    conn: sqlite3.Connection, faktura_id: int, kwota: str, miesiac: str = _OKRES
) -> int:
    conn.row_factory = sqlite3.Row
    faktura = conn.execute("SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=date.fromisoformat(faktura["data_wystawienia"]),
        kraj_kontrahenta=faktura["nabywca_kod_kraju"],
        nip_kontrahenta=faktura["nabywca_nip"],
        nazwa_kontrahenta=faktura["nabywca_nazwa"],
        opis=f"Faktura {faktura['numer']}",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
        nr_ksef=faktura["nr_ksef"],
        zrodlo_id=faktura_id,
    )


def _wdt_w_eur(conn: sqlite3.Connection, *, kwota_kpir: str, netto_pln_kpir: str) -> int:
    """WDT 1000 EUR: rejestr liczy podstawę po kursie VAT 4,2500 (4250,00 zł), KPiR po kursie PIT
    4,2600 (4260,00 zł) zapisanym na fakturze w `netto_pln_kpir`."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, data="2026-10-05", pozycje=(("0 WDT", "1000.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET waluta = 'EUR', kurs_nbp = '4.2500', netto_pln_kpir = ?, "
        "nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'vat_ue' WHERE id = ?",
        (netto_pln_kpir, faktura_id),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, kwota_kpir)
    return faktura_id


def test_wdt_w_eur_roznica_kursowa_wyjasniona_gdy_kpir_zgodny_z_kursem_pit(conn):
    _wdt_w_eur(conn, kwota_kpir="4260.00", netto_pln_kpir="4260.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("4260.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("4250.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("różnica kursowa 10.00" in linia for linia in raport.wyjasnienia)


def test_wdt_w_eur_kwota_kpir_spoza_kursu_pit_zostaje_niewyjasniona(conn):
    # KPiR 4000,00 przy kursie PIT z faktury 4260,00: to błąd zapisu, nie różnica kursowa.
    _wdt_w_eur(conn, kwota_kpir="4000.00", netto_pln_kpir="4260.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.zgodne is False
    assert raport.roznica_niewyjasniona == Decimal("-250.00")


def test_zgodne_gdy_kpir_i_jpk_sie_pokrywaja(conn):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.zgodne is True
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.wyjasnienia == ()


def test_sprzedaz_sme_bez_kwot_k_wyjasniona_w_uzgodnieniu(conn, tmp_path):
    # Ręcznie: KPiR ma 5 000,00 zł przychodu z faktury SME, a JPK nie ma jej w żadnej kolumnie K
    # (poza terytorium kraju bez prawa do odliczenia). Różnica to skutek zwolnienia, nie błąd.
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("zw", "5000.00", "0.00"),)
    )
    # Faktura w złotych zapisuje netto w złotych dla KPiR (`faktury.wystaw`), tak jak na produkcji.
    conn.execute("UPDATE faktura_sprzedazy SET netto_pln_kpir = '5000.00' WHERE id = ?", (faktura_id,))
    conn.commit()
    zapisz_xml_sme(conn, faktura_id, tmp_path, numer="FV/2026/1", dzien=date(2026, 10, 5), kwota="5000.00")
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "5000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("5000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("bez kwot w JPK" in linia for linia in raport.wyjasnienia)


def test_sprzedaz_sme_z_inna_kwota_w_kpir_zostaje_niewyjasniona(conn, tmp_path):
    # Ręcznie: faktura SME na 5 000,00 zł, a w KPiR zaksięgowano 50 000,00 zł. To błąd zapisu, nie skutek
    # zwolnienia, więc różnica zostaje niewyjaśniona.
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-10-06", pozycje=(("zw", "5000.00", "0.00"),)
    )
    conn.execute("UPDATE faktura_sprzedazy SET netto_pln_kpir = '5000.00' WHERE id = ?", (faktura_id,))
    conn.commit()
    zapisz_xml_sme(conn, faktura_id, tmp_path, numer="FV/2026/2", dzien=date(2026, 10, 6), kwota="5000.00")
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "50000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.roznica_niewyjasniona == Decimal("50000.00")
    assert raport.zgodne is False
    assert any("NIEWYJAŚNIONA" in linia for linia in raport.wyjasnienia)


def test_faktura_niezasilona_do_rejestru_vat_wyjasniona_a_nie_ukryta(conn):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    # Świadomie BRAK rv.zasilanie_sprzedaz — symulacja zaległości.
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.zgodne is False
    assert raport.roznica_niewyjasniona == Decimal("1000.00")
    assert len(raport.wyjasnienia) == 1
    assert "BRAK w rejestrze VAT" in raport.wyjasnienia[0]
    assert str(faktura_id) in raport.wyjasnienia[0]


def test_dowod_wewnetrzny_tolerowany_jako_nie_podlega_vat(conn):
    # Dowód wewnętrzny w kol.9 — tytuł niepodlegający VAT (:
    # dowody wewnętrzne poza ewidencją VAT sprzedaży). Wpisujemy WPROST do
    # kpir_wpis, bez modelu wysokopoziomowego (brak dedykowanej funkcji
    # księgującej dowody wewnętrzne w obecnym zakresie kodu).
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
            kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki,
            kol18_koszty_br, zrodlo_typ
        ) VALUES (2026, 2, ?, '2026-10-15', 'Dowód wewnętrzny testowy',
                  '500.00', '0', '500.00', '0', '0', '0', '0', '0', '0', 'dowod_wewnetrzny')
        """,
        (_OKRES,),
    )
    conn.commit()

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("500.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.zgodne is True  # w pełni wyjaśnione tolerancją
    assert len(raport.wyjasnienia) == 1
    assert "nie podlega VAT" in raport.wyjasnienia[0]


def test_okres_pusty_zgodny_bez_wyjasnien(conn):
    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.zgodne is True
    assert raport.suma_kpir_kol9 == Decimal("0")
    assert raport.wyjasnienia == ()


def test_tekst_raportu_zawiera_okres_i_wynik(conn):
    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    tekst = raport.tekst_raportu()
    assert _OKRES in tekst
    assert "zero niewyjaśnionych rozbieżności" in tekst


def _faktura_mieszana_oss(conn: sqlite3.Connection, *, pozycje: tuple[tuple[str, str, str], ...]) -> int:
    """Faktura z pozycją 2 w procedurze OSS (WSTO, stawka 19 %) z dnia w rejestracji od 1.01.2026."""
    uslugi_oss.zarejestruj(conn, kontekst=kontekst_testowy(reason="test uzgodnienia"), data_rejestracji=date(2026, 1, 1))
    faktura_id = _dodaj_fakture_sprzedazy(conn, data="2026-10-05", pozycje=pozycje)
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET oss_rodzaj = 'wsto', oss_stawka_panstwa = '19', "
        "oss_zrodlo_stawki = 'test: DE 19 %' WHERE faktura_id = ? AND lp = 2",
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def test_faktura_mieszana_pln_czesc_oss_wyjasniona_osobna_linia(conn):
    # Ręcznie: faktura 8000,00 zł netto = 5000,00 zł 23 % (JPK, K_19) + 3000,00 zł WSTO w procedurze OSS (poza JPK).
    # KPiR ma 8000,00 zł. Różnica 3000,00 zł to część OSS: osobna linia, zero niewyjaśnionych.
    faktura_id = _faktura_mieszana_oss(
        conn, pozycje=(("23", "5000.00", "1150.00"), ("np I", "3000.00", "0.00"))
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "8000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("5000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("3000.00 zł netto w procedurze OSS" in linia for linia in raport.wyjasnienia)


def test_faktura_mieszana_eur_czesc_oss_odjeta_przed_roznica_kursowa(conn):
    # Ręcznie: faktura 1000 EUR netto = 600 EUR 23 % (JPK po kursie VAT 4,2500 = 2550,00 zł) + 400 EUR OSS.
    # KPiR po kursie PIT 4,2600 ma 4260,00 zł. Część OSS po kursie PIT: 4260 x 400 / 1000 = 1704,00 zł.
    # KPiR bez OSS: 4260,00 - 1704,00 = 2556,00 zł. Różnica kursowa: 2556,00 - 2550,00 = 6,00 zł.
    # Razem 1704,00 + 6,00 = 1710,00 zł = 4260,00 - 2550,00.
    faktura_id = _faktura_mieszana_oss(
        conn, pozycje=(("23", "600.00", "138.00"), ("np I", "400.00", "0.00"))
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET waluta = 'EUR', kurs_nbp = '4.2500', netto_pln_kpir = '4260.00', "
        "nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'brak_id' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "4260.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("2550.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("część w procedurze OSS 1704.00 zł" in linia for linia in raport.wyjasnienia)
    assert any("różnica kursowa 6.00 zł" in linia for linia in raport.wyjasnienia)


def _raport_kasy_23(conn: sqlite3.Connection, *, okres: str, dowod: str, data: str, brutto: str) -> None:
    """Raport kasy (RO) 23 %: netto i podatek liczone ręcznie z brutto (brutto / 1,23)."""
    netto, podatek = {"1230.00": ("1000.00", "230.00")}[brutto]
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, "
        "brutto, netto, podatek, k_19, k_20) VALUES (?, ?, ?, '23', ?, ?, ?, ?, ?)",
        (okres, dowod, data, brutto, netto, podatek, netto, podatek),
    )
    conn.commit()


def _przychod_bez_faktury(conn: sqlite3.Connection, *, miesiac: str, kwota: str) -> None:
    """Ręczny przychód KPiR bez faktury: `zrodlo_id` pusty, jak w `kpir zaksieguj przychod` bez `--faktura-id`."""
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=date(2026, int(miesiac[5:]), 12),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Klient z kasy",
        opis="Sprzedaż z kasy",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def test_raport_kasy_zgodny_z_przychodem_bez_faktury_w_kpir(conn):
    # Ręcznie: RO brutto 1230,00 zł przy 23 % daje netto 1000,00 zł i VAT 230,00 zł. KPiR ma 1000,00 zł
    # przychodu bez faktury, więc JPK (netto z RO) i KPiR się zgadzają.
    _raport_kasy_23(conn, okres=_OKRES, dowod="RO/2026/0001", data="2026-10-12", brutto="1230.00")
    _przychod_bez_faktury(conn, miesiac=_OKRES, kwota="1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("zgodny z raportami kasy" in linia for linia in raport.wyjasnienia)


def test_raport_kasy_bez_wpisu_w_kpir_zostaje_niewyjasniony(conn):
    # Ręcznie: RO netto 1000,00 zł, KPiR 0 zł. JPK ma 1000,00 zł sprzedaży, KPiR 0 zł: różnica -1000,00 zł.
    _raport_kasy_23(conn, okres=_OKRES, dowod="RO/2026/0001", data="2026-10-12", brutto="1230.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == Decimal("-1000.00")
    assert raport.zgodne is False
    assert any("NIEWYJAŚNIONA" in linia for linia in raport.wyjasnienia)


def _faktura_w_rejestrze(
    conn: sqlite3.Connection,
    *,
    seria: str,
    nr: int,
    data: str,
    pozycje: tuple[tuple[str, str, str], ...],
    eur: bool = False,
    z_rejestrem: bool = True,
) -> int:
    """Faktura w rejestrze VAT, której seria jest ZAL albo ROZ. Kwoty idą z pozycji, jak u FV, a seria
    zmienia się po zasileniu, bo rejestr ZAL/ROZ bierze kwoty z XML, którego ten test nie buduje."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=f"FV/2026/{nr}", data=data, pozycje=pozycje
    )
    if eur:
        # Kurs VAT 4,2500 z testu WDT; netto w złotych po tym kursie (netto z pozycji × 4,25).
        netto_pln = (Decimal(pozycje[0][1]) * Decimal("4.25")).quantize(Decimal("0.01"))
        conn.execute(
            "UPDATE faktura_sprzedazy SET waluta = 'EUR', kurs_nbp = '4.2500', netto_pln_kpir = ?, "
            "nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'vat_ue' WHERE id = ?",
            (str(netto_pln), faktura_id),
        )
        conn.commit()
    if z_rejestrem:
        rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = ?, numer = ? WHERE id = ?",
        (seria, f"{seria}/2026/{nr}", faktura_id),
    )
    conn.commit()
    return faktura_id


def _rozlicz_zaliczke(conn: sqlite3.Connection, *, roz_id: int, zal_id: int) -> None:
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)", (roz_id, zal_id)
    )
    conn.commit()


def test_zaliczka_bez_wpisu_w_kpir_wyjasniona_w_miesiacu_wystawienia(conn):
    # Ręcznie: zaliczka netto 3000,00 zł (VAT 690,00 zł) w październiku. Zaliczka nie jest przychodem w KPiR,
    # więc JPK ma 3000,00 zł, KPiR 0 zł: różnica -3000,00 zł jest wyjaśniona zaliczką.
    _faktura_w_rejestrze(
        conn, seria="ZAL", nr=1, data="2026-10-05", pozycje=(("23", "3000.00", "690.00"),)
    )

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("3000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("zaliczka nie jest przychodem" in linia for linia in raport.wyjasnienia)


def test_rozliczenie_zaliczki_pln_wyjasnione_pelnym_netto_w_kpir(conn):
    # Ręcznie: zaliczka 3000,00 zł netto w październiku, rozliczona fakturą ROZ w listopadzie, na którą
    # KPiR bierze pełne netto zamówienia 10000,00 zł. JPK w listopadzie ma resztę 7000,00 zł.
    # 10000,00 - 7000,00 = 3000,00 zł = zaliczka, więc listopad zgodny.
    zal_id = _faktura_w_rejestrze(
        conn, seria="ZAL", nr=1, data="2026-10-05", pozycje=(("23", "3000.00", "690.00"),)
    )
    roz_id = _faktura_w_rejestrze(
        conn, seria="ROZ", nr=2, data="2026-11-05", pozycje=(("23", "7000.00", "1610.00"),)
    )
    _rozlicz_zaliczke(conn, roz_id=roz_id, zal_id=zal_id)
    _zaksieguj_przychod_z_faktury(conn, roz_id, "10000.00", miesiac="2026-11")

    listopad = uzgodnienie.uzgodnij(conn, "2026-11")
    assert listopad.suma_kpir_kol9 == Decimal("10000.00")
    assert listopad.suma_jpk_netto_sprzedaz == Decimal("7000.00")
    assert listopad.roznica_niewyjasniona == Decimal("0")
    assert listopad.zgodne is True

    pazdziernik = uzgodnienie.uzgodnij(conn, _OKRES)
    assert pazdziernik.roznica_niewyjasniona == Decimal("0")
    assert pazdziernik.zgodne is True


def test_rozliczenie_zaliczki_bez_wiersza_w_rejestrze_zostaje_niewyjasnione(conn):
    # Ręcznie: zaliczka 3000,00 zł rozliczona w ROZ, ale nigdy nie zasilona do rejestru. Listopad: KPiR
    # 10000,00 zł, JPK 7000,00 zł, a program nie zna zaliczki, więc różnica 3000,00 zł zostaje niewyjaśniona.
    zal_id = _faktura_w_rejestrze(
        conn, seria="ZAL", nr=1, data="2026-10-05", pozycje=(("23", "3000.00", "690.00"),),
        z_rejestrem=False,
    )
    roz_id = _faktura_w_rejestrze(
        conn, seria="ROZ", nr=2, data="2026-11-05", pozycje=(("23", "7000.00", "1610.00"),)
    )
    _rozlicz_zaliczke(conn, roz_id=roz_id, zal_id=zal_id)
    _zaksieguj_przychod_z_faktury(conn, roz_id, "10000.00", miesiac="2026-11")

    raport = uzgodnienie.uzgodnij(conn, "2026-11")
    assert raport.roznica_niewyjasniona == Decimal("3000.00")
    assert raport.zgodne is False


def test_rozliczenie_zaliczki_w_eur_roznica_kursowa_bez_zaliczki(conn):
    # Ręcznie: zaliczka 1000 EUR po kursie VAT 4,2500 = 4250,00 zł (październik, bez KPiR). ROZ 3000 EUR
    # po kursie PIT 4,2600 = 12780,00 zł w KPiR; w rejestrze reszta 2000 EUR po 4,2500 = 8500,00 zł.
    # Listopad: 12780,00 - 8500,00 - 4250,00 = 30,00 zł różnicy kursowej; zaliczka 4250,00 zł nie jest
    # różnicą kursową.
    zal_id = _faktura_w_rejestrze(
        conn, seria="ZAL", nr=1, data="2026-10-05", pozycje=(("0 WDT", "1000.00", "0.00"),), eur=True
    )
    roz_id = _faktura_w_rejestrze(
        conn, seria="ROZ", nr=2, data="2026-11-05", pozycje=(("0 WDT", "2000.00", "0.00"),), eur=True
    )
    conn.execute("UPDATE faktura_sprzedazy SET netto_pln_kpir = '12780.00' WHERE id = ?", (roz_id,))
    conn.commit()
    _rozlicz_zaliczke(conn, roz_id=roz_id, zal_id=zal_id)
    _zaksieguj_przychod_z_faktury(conn, roz_id, "12780.00", miesiac="2026-11")

    listopad = uzgodnienie.uzgodnij(conn, "2026-11")
    assert listopad.suma_jpk_netto_sprzedaz == Decimal("8500.00")
    assert any("różnica kursowa 30.00" in linia for linia in listopad.wyjasnienia)
    assert listopad.roznica_niewyjasniona == Decimal("0")
    assert listopad.zgodne is True
