"""Procedura OSS (art. 22a, 28k, 130a-130c ustawy o VAT): próg, odmowa przed wystawieniem,
deklaracja VIU-DO, termin i skrzynka. Wartości oczekiwane policzono ręcznie z przepisów;
kursy w testach są fikcyjne (test nie zna prawdziwego kursu EBC)."""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.bledy import OssError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, KursNbp, Podmiot, PozycjaFaktury
from eliczydlo.klienci import polecenia
from eliczydlo.oss import model as oss_model
from eliczydlo.oss import sprzedaz
from eliczydlo.oss.model import OssPozycja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import model as rejestr_vat
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import oss as uslugi_oss
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config

NIP_SPRZEDAWCY = "1122003017"


@pytest.fixture
def cfg_i_baza(tmp_path):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _sprzedaz(
    conn,
    nr: int,
    *,
    data: str,
    netto: str,
    stawka_vat: str = "np I",
    oss_rodzaj: str | None = "wsto",
    stawka_panstwa: str | None = "19",
    zrodlo: str | None = "test: DE 19 %",
    waluta: str = "PLN",
    kurs_nbp: str | None = None,
    kod: str = "DE",
    status: str = "przyjeta",
) -> int:
    """Faktura sprzedaży zapisana jak w `faktury.wystaw` (jedna pozycja)."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef,
            nabywca_kod_kraju, nabywca_rodzaj_id, waluta, kurs_nbp
        ) VALUES (?, ?, ?, ?, ?, ?, '', 'Klient', 'ul. Testowa 1', 'vat', '0', '0', '0',
                  ?, ?, ?, 'brak_id', ?, ?)
        """,
        (
            f"FV/{data[:4]}/{nr}",
            int(data[:4]),
            nr,
            data,
            data,
            NIP_SPRZEDAWCY,
            status,
            f"KSEF-{data[:4]}-{nr}",
            kod,
            waluta,
            kurs_nbp,
        ),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto, oss_rodzaj, oss_stawka_panstwa, oss_zrodlo_stawki
        ) VALUES (?, 1, 'Towar', '1', 'szt', ?, ?, ?, '0', ?, ?, ?, ?)
        """,
        (faktura_id, netto, netto, stawka_vat, netto, oss_rodzaj, stawka_panstwa, zrodlo),
    )
    conn.commit()
    return faktura_id


def _kontekst():
    return kontekst_testowy(reason="test oss")


# --- model bez bazy -----------------------------------------------------------------------


def test_prog_w_zlotych_z_rejestru_to_42000_w_obu_latach():
    # art. 22a ust. 1 pkt 3 w brzmieniu z 2026 i z 2027: 10 000 euro = 42 000 zł dla podatnika z siedzibą w kraju.
    assert rejestr_regul.wartosc(rejestr_regul.OSS_PROG_SPRZEDAZY_PLN, date(2026, 12, 17)) == Decimal("42000")
    assert rejestr_regul.wartosc(rejestr_regul.OSS_PROG_SPRZEDAZY_PLN, date(2027, 3, 15)) == Decimal("42000")


def test_cel_zagraniczny_tylko_gdy_prog_w_roku_albo_rejestracja():
    prog = Decimal("42000")
    dzien = date(2027, 3, 15)
    # Poprzedni rok 34 400 zł i bieżący 12 900 zł: próg nieprzekroczony, bez rejestracji sprzedaż krajowa.
    assert not oss_model.cel_zagraniczny(
        prog_pln=prog,
        suma_poprzedni_rok=Decimal("34400"),
        suma_biezacy_do_dostawy=Decimal("12900"),
        rejestracja=None,
        data_sprzedazy=dzien,
    )
    # Bieżący rok przekroczony w tej dostawie: 38 700 + 4 300 = 43 000 zł > 42 000 zł.
    assert oss_model.cel_zagraniczny(
        prog_pln=prog,
        suma_poprzedni_rok=Decimal("34400"),
        suma_biezacy_do_dostawy=Decimal("43000"),
        rejestracja=None,
        data_sprzedazy=dzien,
    )
    # Poprzedni rok 42 001 zł: wszystkie dostawy roku są zagraniczne od pierwszej.
    assert oss_model.cel_zagraniczny(
        prog_pln=prog,
        suma_poprzedni_rok=Decimal("42001"),
        suma_biezacy_do_dostawy=Decimal("100"),
        rejestracja=None,
        data_sprzedazy=dzien,
    )
    # Zarejestrowany wybiera (art. 22a ust. 3a): od dnia rejestracji każda dostawa zagraniczna.
    assert oss_model.cel_zagraniczny(
        prog_pln=prog,
        suma_poprzedni_rok=Decimal("0"),
        suma_biezacy_do_dostawy=Decimal("100"),
        rejestracja=date(2027, 3, 1),
        data_sprzedazy=dzien,
    )
    # Rejestracja po dacie sprzedaży jeszcze nie działa.
    assert not oss_model.cel_zagraniczny(
        prog_pln=prog,
        suma_poprzedni_rok=Decimal("0"),
        suma_biezacy_do_dostawy=Decimal("100"),
        rejestracja=date(2027, 3, 20),
        data_sprzedazy=dzien,
    )


def test_w_euro_pln_po_kursie_ebc_eur_bez_zmian_inna_waluta_odmowa():
    assert oss_model.w_euro(Decimal("8500.00"), "PLN", Decimal("4.25")) == Decimal("2000")
    assert oss_model.w_euro(Decimal("1000"), "EUR", None) == Decimal("1000")
    with pytest.raises(ValueError):
        oss_model.w_euro(Decimal("1"), "PLN", None)
    with pytest.raises(ValueError):
        oss_model.w_euro(Decimal("1"), "USD", Decimal("4"))


def test_termin_viu_do_koniec_miesiaca_po_kwartale_bez_przesuniecia():
    # Q1 2027: 30.04.2027 to piątek, bez przesunięcia.
    assert terminarz_model.termin_viu_do(2027, 1).data == date(2027, 4, 30)
    # Q4 2026: 31.01.2027 to niedziela. Art. 130c ust. 3 mówi, że termin upływa również wtedy,
    # więc termin zostaje 31.01.2027 (bez przesunięcia na poniedziałek 1.02).
    termin = terminarz_model.termin_viu_do(2026, 4)
    assert termin.data_ustawowa == date(2027, 1, 31)
    assert termin.data == date(2027, 1, 31)


def test_oss_pozycja_odmawia_zlego_rodzaju_stawki_i_zrodla():
    with pytest.raises(ValueError):
        OssPozycja("towar")
    with pytest.raises(ValueError):
        OssPozycja("wsto", Decimal("0"), "źródło")
    with pytest.raises(ValueError):
        OssPozycja("wsto", Decimal("19"), "  ")


# --- baza: deklaracja i termin -----------------------------------------------------------


def test_deklaracja_q1_2027_per_panstwo_i_stawka_w_euro(cfg_i_baza):
    """Ręczny rachunek: kurs EBC 31.03.2027 = 4,25 zł/EUR (fikcyjny do testu).
    DE 19 %: 8 500,00 zł / 4,25 = 2 000,00 EUR, VAT 380,00 EUR; 1 000 EUR, VAT 190,00 EUR.
    Razem DE: netto 3 000,00 EUR, VAT 570,00 EUR.
    FR 20 %: 4 250,00 zł / 4,25 = 1 000,00 EUR, VAT 200,00 EUR. Razem VAT 770,00 EUR.
    Pozycja PL 23 % nie wchodzi do deklaracji."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    _sprzedaz(conn, 1, data="2027-02-10", netto="8500.00")
    _sprzedaz(conn, 2, data="2027-03-05", netto="1000.00", waluta="EUR", kurs_nbp="4.2000")
    _sprzedaz(conn, 3, data="2027-03-20", netto="4250.00", stawka_vat="np I", stawka_panstwa="20",
              kod="FR")
    _sprzedaz(conn, 4, data="2027-03-21", netto="500.00", stawka_vat="23", oss_rodzaj=None,
              stawka_panstwa=None, zrodlo=None)
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2027, 3, 31), kurs_pln=Decimal("4.25"), zrodlo="test"
    )
    dekl = uslugi_oss.deklaracja(conn, 2027, 1)
    assert [(w.kraj, w.stawka, w.netto_eur, w.vat_eur) for w in dekl.wiersze] == [
        ("DE", Decimal("19"), Decimal("3000.00"), Decimal("570.00")),
        ("FR", Decimal("20"), Decimal("1000.00"), Decimal("200.00")),
    ]
    assert dekl.vat_ogolem == Decimal("770.00")
    assert dekl.kurs_ebc_pln == Decimal("4.25")


def test_deklaracja_pusty_kwartal_to_deklaracja_zerowa_z_terminem(cfg_i_baza):
    cfg, conn = cfg_i_baza
    dekl = uslugi_oss.deklaracja(conn, 2027, 2)
    assert dekl.wiersze == ()
    assert dekl.vat_ogolem == Decimal("0")
    tekst = polecenia.wydruk_viu_do(cfg, conn, rok=2027, kwartal=2, kontekst=_kontekst())
    assert "Brak sprzedaży" in tekst
    # 31.07.2027 to sobota. Art. 130c ust. 3 ustawy o VAT: termin upływa również w sobotę, więc nie
    # przesuwa się na poniedziałek; program podaje datę z tekstu ustawy.
    assert "2027-07-31" in tekst
    assert "2027-08-02" not in tekst


def test_deklaracja_pln_bez_kursu_ebc_odmawia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    _sprzedaz(conn, 1, data="2027-02-10", netto="8500.00")
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja(conn, 2027, 1)
    assert blad.value.kod == "oss.brak_kursu_ebc"


def test_kurs_ebc_z_nastepnego_dnia_nie_zastepuje_kursu_z_dnia_publikacji_konca_kwartalu(cfg_i_baza):
    """Art. 130c ust. 7: 31.03.2027 to środa, dzień publikacji EBC. Kurs z 1.04 nie zastępuje kursu z 31.03,
    więc bez wpisu z 31.03 deklaracja odmawia, a z 1.04 też."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    _sprzedaz(conn, 1, data="2027-02-10", netto="8500.00")
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2027, 4, 1), kurs_pln=Decimal("4.30"), zrodlo="test"
    )
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja(conn, 2027, 1)
    assert blad.value.kod == "oss.brak_kursu_ebc"
    assert "2027-03-31" in str(blad.value)
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2027, 3, 31), kurs_pln=Decimal("4.25"), zrodlo="test"
    )
    dekl = uslugi_oss.deklaracja(conn, 2027, 1)
    # Kurs z 31.03 (4,25), nie z 1.04 (4,30): 8 500 zł / 4,25 = 2 000 EUR.
    assert dekl.kurs_ebc_dzien == date(2027, 3, 31)
    assert dekl.kurs_ebc_pln == Decimal("4.25")


def test_kurs_ebc_koniec_kwartalu_w_sobote_bierze_poniedzialek(cfg_i_baza):
    """30.09.2028 to sobota: EBC nie publikuje, więc kurs z 2.10.2028 (poniedziałek) liczy się za III kwartał.
    Ręcznie: 8 500 zł / 4,25 = 2 000 EUR netto, VAT 19 % = 380 EUR."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    _sprzedaz(conn, 1, data="2028-08-10", netto="8500.00")
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2028, 10, 2), kurs_pln=Decimal("4.25"), zrodlo="test"
    )
    dekl = uslugi_oss.deklaracja(conn, 2028, 3)
    assert dekl.kurs_ebc_dzien == date(2028, 10, 2)
    assert dekl.wiersze == (sprzedaz.WierszDeklaracji("DE", Decimal("19"), Decimal("2000.00"), Decimal("380.00")),)


def test_kurs_ebc_dwa_dni_po_koncu_kwartalu_to_brak_kursu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    _sprzedaz(conn, 1, data="2027-02-10", netto="8500.00")
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2027, 4, 2), kurs_pln=Decimal("4.25"), zrodlo="test"
    )
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja(conn, 2027, 1)
    assert blad.value.kod == "oss.brak_kursu_ebc"


def test_deklaracja_liczy_dostawy_od_rejestracji(cfg_i_baza):
    """Rejestracja 1.06.2027. Sprzedaż z kwietnia i maja rozliczona poza OSS nie wchodzi do VIU-DO za II kwartał.
    Ręcznie: DE 19 %, 300 EUR netto, VAT 57,00 EUR. Bez poprawki wyszłoby 1 800 EUR i VAT 342,00 EUR."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 6, 1))
    _sprzedaz(conn, 1, data="2027-04-10", netto="1000.00", waluta="EUR")
    _sprzedaz(conn, 2, data="2027-05-10", netto="500.00", waluta="EUR")
    _sprzedaz(conn, 3, data="2027-06-10", netto="300.00", waluta="EUR")
    dekl = uslugi_oss.deklaracja(conn, 2027, 2)
    assert dekl.wiersze == (sprzedaz.WierszDeklaracji("DE", Decimal("19"), Decimal("300.00"), Decimal("57.00")),)
    assert dekl.vat_ogolem == Decimal("57.00")


def test_deklaracja_ze_sprzedaza_oss_bez_zgloszenia_odmawia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2027-04-10", netto="1000.00", waluta="EUR")
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja(conn, 2027, 2)
    assert blad.value.kod == "oss.brak_rejestracji"


def test_dostawa_z_wczesniejsza_data_nie_przesuwa_progu_po_cichu(cfg_i_baza):
    """Próg 42 000 zł w 2027 (bez rejestracji). Wystawiono krajowo dostawę z 31.03 na 40 000 zł (pod progiem).
    Teraz faktura z 1.03 na 5 000 zł: suma do 31.03 to 45 000 zł > 42 000 zł, więc dostawa z 31.03 miała iść
    w kraju konsumenta. Program odmawia. Kontrola: 1 000 zł daje 41 000 zł, próg nieprzekroczony, przechodzi."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2027-03-31", netto="40000.00", stawka_vat="23", oss_rodzaj="wsto",
              stawka_panstwa=None, zrodlo=None)
    dostawa = _dane(pozycje=(_pozycja("23", oss=OssPozycja("wsto")),), nabywca_kod="DE",
                    data=date(2027, 3, 1), cena=Decimal("5000"))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dostawa)
    assert blad.value.kod == "oss.prog_przesuniety"
    assert "FV/2027/1" in str(blad.value)
    mala = _dane(pozycje=(_pozycja("23", oss=OssPozycja("wsto")),), nabywca_kod="DE",
                 data=date(2027, 3, 1), cena=Decimal("1000"))
    sprzedaz.sprawdz_sprzedaz(conn, mala)


def test_prog_przesuniety_wymaga_potwierdzenia_i_po_nim_zapisuje_dostawe(cfg_i_baza):
    """Krajowo 31.03 na 40 000 zł (pod progiem), potem dostawa z 1.03 na 5 000 zł: suma do 31.03 to 45 000 zł.
    Bez potwierdzenia odmowa wymienia fakturę z 31.03. Po potwierdzeniu dostawa zapisuje się i zostaje krajowa;
    sprzedaż z 1.04 za 1 000 zł widzi przekroczony próg: 40 000 + 5 000 + 1 000 = 46 000 zł (art. 22a ust. 2).
    Bez poprawki odmowa nie wymienia faktury z 31.03 i nie ma potwierdzenia."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2027-03-31", netto="40000.00", stawka_vat="23", oss_rodzaj="wsto",
              stawka_panstwa=None, zrodlo=None)
    dostawa = _dane(pozycje=(_pozycja("23", oss=OssPozycja("wsto")),), nabywca_kod="DE",
                    data=date(2027, 3, 1), cena=Decimal("5000"))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dostawa)
    assert blad.value.kod == "oss.prog_przesuniety"
    assert "1 z 2027-03-31" in str(blad.value)
    # Komunikat podaje fakt i numery; sposób potwierdzenia dopisuje klient (CLI, strona, okno).
    assert "--potwierdzam" not in str(blad.value)
    assert "Korektę tych faktur wystawia się poza programem" in str(blad.value)
    sprzedaz.sprawdz_sprzedaz(conn, dostawa, potwierdzono_przesuniecie=True)
    _sprzedaz(conn, 2, data="2027-03-01", netto="5000.00", stawka_vat="23", oss_rodzaj="wsto",
              stawka_panstwa=None, zrodlo=None)
    _sprzedaz(conn, 3, data="2027-04-01", netto="1000.00", stawka_vat="np I", oss_rodzaj="wsto",
              stawka_panstwa="19", zrodlo="test: DE 19 %")
    stan = uslugi_oss.stan(conn, date(2027, 4, 1))
    assert stan.suma_biezacy_rok == Decimal("46000")
    assert stan.przekroczony


def test_zaliczka_i_rozliczenie_licza_sie_raz_w_progu(cfg_i_baza):
    """Zamówienie 25 000 zł (WSTO, DE): ZAL na 10 000 zł i ROZ na 15 000 zł reszty. Próg liczy 25 000 zł.
    Ta sama dostawa nie wchodzi dwa razy, a pozycje zamówienia są na obu fakturach. Ręcznie: 10 000 + 15 000 = 25 000.
    Bez poprawki wyszłoby 50 000 zł."""
    cfg, conn = cfg_i_baza
    zal = _sprzedaz(conn, 1, data="2027-02-10", netto="25000.00", stawka_vat="23", oss_rodzaj="wsto",
                    stawka_panstwa=None, zrodlo=None)
    conn.execute("UPDATE faktura_sprzedazy SET seria = 'ZAL', netto = '10000.00' WHERE id = ?", (zal,))
    roz = _sprzedaz(conn, 2, data="2027-03-10", netto="25000.00", stawka_vat="23", oss_rodzaj="wsto",
                    stawka_panstwa=None, zrodlo=None)
    conn.execute("UPDATE faktura_sprzedazy SET seria = 'ROZ', netto = '15000.00' WHERE id = ?", (roz,))
    conn.commit()
    assert uslugi_oss.stan(conn, date(2027, 3, 31)).suma_biezacy_rok == Decimal("25000")


def test_zaliczka_wchodzi_do_progu_udzialem_pozycji_wsto(cfg_i_baza):
    """Zamówienie: towar WSTO 1 000 zł i usługa poza_oss 45 000 zł, razem 46 000 zł. ZAL na 46 000 zł netto.
    Do progu wchodzi udział WSTO: 46 000 x 1 000 / 46 000 = 1 000 zł, próg 42 000 zł nieprzekroczony.
    Bez poprawki liczyłoby się całe netto faktury, 46 000 zł, i próg byłby przekroczony."""
    cfg, conn = cfg_i_baza
    zal = _sprzedaz(conn, 1, data="2027-02-10", netto="46000.00", stawka_vat="23", oss_rodzaj="wsto",
                    stawka_panstwa=None, zrodlo=None)
    conn.execute("UPDATE faktura_sprzedazy SET seria = 'ZAL', netto = '46000.00' WHERE id = ?", (zal,))
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET cena_netto = '1000.00', wartosc_netto = '1000.00' "
        "WHERE faktura_id = ?",
        (zal,),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
        "stawka_vat, kwota_vat, wartosc_brutto, oss_rodzaj) "
        "VALUES (?, 2, 'Usługa', '1', 'szt', '45000.00', '45000.00', '23', '0', '45000.00', 'poza_oss')",
        (zal,),
    )
    conn.commit()
    stan = uslugi_oss.stan(conn, date(2027, 3, 31))
    assert stan.suma_biezacy_rok == Decimal("1000")
    assert not stan.przekroczony


def test_zaliczka_z_pozycja_poza_oss_przechodzi_prog_udzialem_wsto(cfg_i_baza):
    """To samo zamówienie na nowej fakturze ZAL: 56 580 zł brutto przy stawce 23 % to 46 000 zł netto
    (56 580 x 100 / 123). Udział WSTO to 1 000 zł, więc próg nie jest przekroczony i faktura idzie krajowo.
    Bez poprawki próg liczyłby 46 000 zł, dostawa wyszłaby za granicę i odmowa `oss.brak_stawki_panstwa`."""
    cfg, conn = cfg_i_baza
    pozycje = (
        PozycjaFaktury(nazwa="Towar", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000"),
                       stawka_vat="np I", oss=OssPozycja("wsto")),
        PozycjaFaktury(nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("45000"),
                       stawka_vat="23", oss=OssPozycja("poza_oss")),
    )
    zal = dataclasses.replace(
        _dane(pozycje=pozycje, nabywca_kod="DE", data=date(2027, 2, 10)),
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("56580.00"), stawka="23", data_otrzymania=date(2027, 2, 10)),
    )
    assert zal.netto == Decimal("46000.00")
    sprzedaz.sprawdz_sprzedaz(conn, zal)


def test_konsument_z_ue_z_identyfikatorem_nr_id_to_konsument(cfg_i_baza):
    """Nabywca z UE bez numeru VAT UE z identyfikatorem spoza UE (`nr_id`) to konsument (art. 22a i 28k).
    Pozycja bez oznaczenia OSS to odmowa, tak jak przy `brak_id`."""
    cfg, conn = cfg_i_baza
    dane = _dane(pozycje=(_pozycja("23", oss=None),), nabywca_kod="DE", data=date(2027, 3, 15),
                 rodzaj_id="nr_id", nip="1234567890")
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.pozycja_bez_oznaczenia"


def test_wydruk_deklaracji_ma_kwoty_termin_i_kurs(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    _sprzedaz(conn, 1, data="2027-02-10", netto="8500.00")
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2027, 3, 31), kurs_pln=Decimal("4.25"), zrodlo="test"
    )
    tekst = polecenia.wydruk_viu_do(cfg, conn, rok=2027, kwartal=1, kontekst=_kontekst())
    assert "2027-04-30" in tekst
    assert "DE, stawka 19%: netto 2000.00 EUR, VAT 380.00 EUR" in tekst
    assert "Kwota podatku należnego ogółem: 380.00 EUR." in tekst


# --- baza: rejestracja i próg -------------------------------------------------------------


def test_rejestracja_jest_jedna(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 2, 1))
    assert blad.value.kod == "oss.juz_zarejestrowany"


def test_prog_w_roku_2027_przekroczony_dostawa_z_15_03(cfg_i_baza):
    """WSTO do DE: w 2026 r. 8 000 euro (poprzedni rok, pod progiem), w 2027 r. 3 000 euro do 31.03.
    Dostawa 15.03.2027 na 8 000 euro: suma roku bieżącego 11 000 euro > 10 000 euro, czyli
    47 300 zł > 42 000 zł po kursie 4,30 z faktury. Próg liczy się osobno dla każdego roku
    (art. 22a ust. 1 pkt 3), więc 2026 (34 400 zł) go nie uruchamia, a 2027 uruchamia dopiero 15.03."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2026-06-10", netto="8000.00", waluta="EUR", kurs_nbp="4.30")
    _sprzedaz(conn, 2, data="2027-02-10", netto="3000.00", waluta="EUR", kurs_nbp="4.30")
    stan_przed = uslugi_oss.stan(conn, date(2027, 3, 14))
    assert stan_przed.suma_poprzedni_rok == Decimal("34400.00")
    assert stan_przed.suma_biezacy_rok == Decimal("12900.00")
    assert not stan_przed.przekroczony
    assert uslugi_oss.stan(conn, date(2027, 3, 15)).przekroczony is False  # bez dostawy 15.03 jeszcze nic
    dostawa = _dane(
        pozycje=(_pozycja("np I", oss=OssPozycja("wsto", Decimal("19"), "DE: 19 % art. 12 DU 2026/1263")),),
        nabywca_kod="DE",
        data=date(2027, 3, 15),
        waluta="EUR",
        kurs=Decimal("4.30"),
        cena=Decimal("8000"),
    )
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    sprzedaz.sprawdz_sprzedaz(conn, dostawa)  # stawka DE wpisana ręcznie: przechodzi


def test_bez_stawki_panstwa_po_progu_odmowa_przed_ksef(cfg_i_baza):
    """Ta sama dostawa 15.03.2027 bez stawki państwa to odmowa przed numerem faktury."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2026-06-10", netto="8000.00", waluta="EUR", kurs_nbp="4.30")
    _sprzedaz(conn, 2, data="2027-02-10", netto="3000.00", waluta="EUR", kurs_nbp="4.30")
    dostawa = _dane(
        pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),),
        nabywca_kod="DE",
        data=date(2027, 3, 15),
        waluta="EUR",
        kurs=Decimal("4.30"),
        cena=Decimal("8000"),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dostawa)
    assert blad.value.kod == "oss.brak_stawki_panstwa"


def test_przed_progiem_bez_rejestracji_sprzedaz_krajowa_przechodzi(cfg_i_baza):
    """Pod progiem i bez wyboru faktura idzie jak dziś: stawka PL, bez stawki państwa.
    Stawka państwa przy takiej sprzedaży to odmowa, bo podatek należy się w Polsce."""
    cfg, conn = cfg_i_baza
    dane = _dane(
        pozycje=(_pozycja("23", oss=OssPozycja("wsto")),), nabywca_kod="DE", data=date(2027, 3, 15)
    )
    sprzedaz.sprawdz_sprzedaz(conn, dane)
    z_stawka = _dane(
        pozycje=(_pozycja("23", oss=OssPozycja("wsto", Decimal("19"), "test")),),
        nabywca_kod="DE",
        data=date(2027, 3, 15),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, z_stawka)
    assert blad.value.kod == "oss.stawka_przy_sprzedazy_krajowej"


def test_po_progu_bez_stawki_panstwa_odmowa(cfg_i_baza):
    """Sprzedaż po progu bez stawki państwa to odmowa przed KSeF."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    dane = _dane(pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),), nabywca_kod="DE", data=date(2027, 3, 15))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.brak_stawki_panstwa"


def test_po_progu_bez_zgloszenia_stawka_wystarcza_brak_zgloszenia_nie_blokuje(cfg_i_baza):
    """Brak zgłoszenia OSS nie blokuje faktury (art. 130b ust. 1 ustawy o VAT: zgłoszenie jest
    dobrowolne, a po progu sprzedaż idzie w kraju konsumenta). Blokuje tylko brak stawki."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2027-01-10", netto="10000.00", waluta="EUR", kurs_nbp="4.30")
    bez_stawki = _dane(
        pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),),
        nabywca_kod="DE",
        data=date(2027, 3, 15),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, bez_stawki)
    assert blad.value.kod == "oss.brak_stawki_panstwa"
    ze_stawka = _dane(
        pozycje=(_pozycja("np I", oss=OssPozycja("wsto", Decimal("19"), "DE: 19 %")),),
        nabywca_kod="DE",
        data=date(2027, 3, 15),
    )
    sprzedaz.sprawdz_sprzedaz(conn, ze_stawka)  # bez rejestracji, ze stawką: przechodzi


def test_po_progu_z_rejestracja_i_stawka_przechodzi_a_pl_stawka_odmawia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    _sprzedaz(conn, 1, data="2027-01-10", netto="10000.00", waluta="EUR", kurs_nbp="4.30")
    dobra = _dane(
        pozycje=(_pozycja("np I", oss=OssPozycja("wsto", Decimal("19"), "DE: § 12 UStG")),),
        nabywca_kod="DE",
        data=date(2027, 3, 15),
    )
    sprzedaz.sprawdz_sprzedaz(conn, dobra)
    zla = _dane(
        pozycje=(_pozycja("23", oss=OssPozycja("wsto", Decimal("19"), "DE: § 12 UStG")),),
        nabywca_kod="DE",
        data=date(2027, 3, 15),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, zla)
    assert blad.value.kod == "oss.stawka_vat_pl"


def test_konsument_z_ue_bez_oznaczenia_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    dane = _dane(pozycje=(_pozycja("23", oss=None),), nabywca_kod="DE", data=date(2027, 3, 15))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.pozycja_bez_oznaczenia"


# --- skrzynka i złożenie ------------------------------------------------------------------


def test_skrzynka_oss_wymienia_niezlozone_kwartaly_i_zdejmuje_zlozony(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    dzisiaj = date(2027, 5, 10)
    identyfikatory = {p.identyfikator for p in uslugi_skrzynka._pozycje_oss(conn, dzisiaj)}
    assert identyfikatory == {"viu-do:2026-K4", "viu-do:2027-K1"}
    uslugi_oss.zloz_deklaracje(
        conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), identyfikator=None
    )
    pozostale = uslugi_skrzynka._pozycje_oss(conn, dzisiaj)
    assert [p.identyfikator for p in pozostale] == ["viu-do:2026-K4"]
    # 31.01.2027 to niedziela; art. 130c ust. 3 VAT: termin nie przesuwa się na poniedziałek.
    assert pozostale[0].termin == date(2027, 1, 31)


def test_skrzynka_oss_bez_zgloszenia_nie_ma_pozycji_vat_ue_oss(cfg_i_baza):
    """Bez zgłoszenia OSS nie ma obowiązku VIU-DO, więc skrzynka nie pokazuje pozycji."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2026-06-10", netto="10000.00", waluta="EUR", kurs_nbp="4.30")
    assert uslugi_skrzynka._pozycje_oss(conn, date(2027, 1, 15)) == ()


def test_polecenia_adaptery_oss_zapisuja_i_czytaja(cfg_i_baza):
    cfg, conn = cfg_i_baza
    polecenia.zarejestruj_oss(cfg, conn, data_rejestracji="2026-12-01", kontekst=_kontekst())
    polecenia.ustaw_kurs_ebc_oss(
        cfg, conn, dzien="2027-03-31", kurs="4,25", zrodlo="test", kontekst=_kontekst()
    )
    _sprzedaz(conn, 1, data="2027-02-10", netto="8500.00")
    tekst = polecenia.wydruk_viu_do(cfg, conn, rok=2027, kwartal=1, kontekst=_kontekst())
    assert "DE, stawka 19%: netto 2000.00 EUR, VAT 380.00 EUR" in tekst
    stan = polecenia.stan_oss(cfg, conn, na_dzien="2027-03-31", kontekst=_kontekst())
    assert "Rejestracja OSS: 2026-12-01" in stan
    assert "Próg przekroczony: nie" in stan
    polecenia.zloz_viu_do(
        cfg, conn, rok=2027, kwartal=1, zlozono="2027-04-20", identyfikator=None, kontekst=_kontekst()
    )
    assert not [p for p in uslugi_skrzynka._pozycje_oss(conn, date(2027, 5, 10)) if p.identyfikator == "viu-do:2027-K1"]


def test_adapter_odrzuca_zla_date_i_kurs(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(ValueError):
        polecenia.zarejestruj_oss(cfg, conn, data_rejestracji="01.12.2026", kontekst=_kontekst())
    with pytest.raises(ValueError):
        polecenia.ustaw_kurs_ebc_oss(cfg, conn, dzien="2027-03-31", kurs="cztery", zrodlo="x", kontekst=_kontekst())


def test_okres_viu_do_to_ostatni_miesiac_kwartalu():
    assert sprzedaz.okres_viu_do(2027, 1) == "2027-03"
    assert sprzedaz.okres_viu_do(2026, 4) == "2026-12"


# --- pomocnicze: dane faktury w pamięci ---------------------------------------------------


def _pozycja(stawka_vat: str, *, oss: OssPozycja | None):
    return PozycjaFaktury(
        nazwa="Towar",
        ilosc=Decimal("1"),
        jm="szt",
        cena_netto=Decimal("1000"),
        stawka_vat=stawka_vat,
        oss=oss,
    )


def _dane(*, pozycje, nabywca_kod: str, data: date, waluta: str = "PLN",
          kurs: Decimal | None = None, cena: Decimal | None = None,
          rodzaj_id: str = "brak_id", nip: str = "") -> DaneFaktury:
    """Dane faktury w pamięci: `cena` zastępuje cenę netto pozycji (wartość sprzedaży w `waluta`)."""
    if cena is not None:
        pozycje = tuple(
            PozycjaFaktury(
                nazwa=p.nazwa, ilosc=p.ilosc, jm=p.jm, cena_netto=cena, stawka_vat=p.stawka_vat, oss=p.oss
            )
            for p in pozycje
        )
    nabywca = Podmiot(
        nip=nip,
        nazwa="Konsument",
        adres_l1="ul. Testowa 1",
        adres_l2="10-000 Berlin",
        kod_kraju=nabywca_kod,
        rodzaj_id=rodzaj_id,
    )
    sprzedawca = Podmiot(
        nip=NIP_SPRZEDAWCY,
        nazwa="Sprzedawca",
        adres_l1="ul. Testowa 2",
        adres_l2="00-001 Warszawa",
    )
    kurs_nbp = None
    if kurs is not None:
        # Kurs z ostatniego dnia roboczego przed wystawieniem (art. 31a ust. 1 i 2 ustawy o VAT).
        # Pomijane są soboty i niedziele; w datach tych testów nie wypada święto.
        ostatni_roboczy = data - timedelta(days=1)
        while ostatni_roboczy.weekday() >= 5:
            ostatni_roboczy -= timedelta(days=1)
        kurs_nbp = KursNbp(waluta=waluta, kurs=kurs, tabela="1/A/NBP/2027", data_publikacji=ostatni_roboczy)
    return DaneFaktury(
        numer="FV/2027/1",
        data_wystawienia=data,
        data_sprzedazy=data,
        miejsce_wystawienia="Warszawa",
        sprzedawca=sprzedawca,
        nabywca=nabywca,
        tryb_vat="vat",
        pozycje=tuple(pozycje),
        waluta=waluta,
        kurs=kurs_nbp,
        kurs_pit=kurs_nbp,
        nabywca_rozlicza_podatek=False if any(p.stawka_vat == "np I" for p in pozycje) else None,
    )




# --- wejście pozycji: formularz i wiersz poleceń --------------------------------------------


def test_wiersz_formularza_niesie_oznaczenie_oss_i_stawke_panstwa():
    """Ta sama ścieżka dla CLI (JSON), okna i strony: `klienci.formularze_faktury`."""
    from eliczydlo.klienci import formularze_faktury

    wiersz = formularze_faktury.WierszPozycji(
        nazwa="Towar",
        ilosc="1",
        jm="szt",
        cena_netto="8000",
        stawka_vat="np I",
        oss_rodzaj="wsto",
        oss_stawka_panstwa="19",
        oss_zrodlo_stawki="DE: 19 %",
    )
    (pozycja,) = formularze_faktury.pozycje_z_wierszy((wiersz,))
    assert pozycja.oss == OssPozycja("wsto", Decimal("19"), "DE: 19 %")


def test_stawka_panstwa_bez_rodzaju_oss_to_odmowa():
    from eliczydlo.bledy import BladFormularzaFakturyError
    from eliczydlo.klienci import formularze_faktury

    wiersz = formularze_faktury.WierszPozycji(
        nazwa="Towar", ilosc="1", jm="szt", cena_netto="100", stawka_vat="23", oss_stawka_panstwa="19"
    )
    with pytest.raises(BladFormularzaFakturyError):
        formularze_faktury.pozycje_z_wierszy((wiersz,))


def test_wiersz_poleceniowy_przyjmuje_pola_oss_a_nieznane_pole_odmawia():
    from eliczydlo.bledy import BladFormularzaFakturyError
    from eliczydlo.klienci import polecenia

    wiersze = polecenia._wiersze_pozycji_z_formularza(
        [{"nazwa": "Towar", "ilosc": "1", "jm": "szt", "cena_netto": "8000", "stawka_vat": "np I",
          "oss_rodzaj": "wsto", "oss_stawka_panstwa": "19", "oss_zrodlo_stawki": "DE: 19 %"}]
    )
    assert wiersze[0].oss_rodzaj == "wsto"
    with pytest.raises(BladFormularzaFakturyError):
        polecenia._wiersze_pozycji_z_formularza(
            [{"nazwa": "Towar", "ilosc": "1", "jm": "szt", "cena_netto": "8000", "stawka_vat": "np I",
              "oss_nieznane": "x"}]
        )


def test_wiersz_z_samym_oss_bez_nazwy_i_ceny_to_odmowa_a_nie_pominiecie():
    """Pusty wiersz jest pomijany, ale wiersz z rodzajem OSS bez nazwy i ceny to odmowa: inaczej
    sprzedaż WSTO zniknęłaby z faktury po cichu."""
    from eliczydlo.bledy import BladFormularzaFakturyError
    from eliczydlo.klienci import formularze_faktury

    wiersze = polecenia._wiersze_pozycji_z_formularza(
        [
            {"nazwa": "Towar", "ilosc": "1", "jm": "szt", "cena_netto": "8000", "stawka_vat": "np I",
             "oss_rodzaj": "wsto", "oss_stawka_panstwa": "19", "oss_zrodlo_stawki": "DE: 19 %"},
            {"nazwa": "", "ilosc": "1", "jm": "szt", "cena_netto": "", "stawka_vat": "np I",
             "oss_rodzaj": "wsto", "oss_stawka_panstwa": "", "oss_zrodlo_stawki": ""},
        ]
    )
    with pytest.raises(BladFormularzaFakturyError):
        formularze_faktury.pozycje_z_wierszy(wiersze, pomijaj_puste=True)


def test_pozycja_wsto_idzie_w_k_11_rejestru_vat(cfg_i_baza):
    """Sprzedaż WSTO w kraju konsumenta to dostawa towarów poza terytorium kraju (§ 10 ust. 1 pkt 2
    lit. b rozporządzenia MF z 19.12.2019, DU/2019/1988), a w JPK_V7M to pole K_11. Pozycja niesie
    `np I`, więc 1000,00 zł netto wpada w K_11 i nie wpada w K_10 ani K_19. Oczekiwane wartości
    liczone ręcznie: netto 1000,00 zł, podstawa w K_11, zero w kolumnach stawek."""
    cfg, conn = cfg_i_baza
    faktura_id = _sprzedaz(
        conn, 1, data="2027-02-10", netto="1000.00", waluta="PLN", kod="DE",
        stawka_panstwa="19", zrodlo="DE: 19 %",
    )
    rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
    k_10, k_11, k_13, k_19 = conn.execute(
        "SELECT k_10, k_11, k_13, k_19 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    ).fetchone()
    assert Decimal(k_11) == Decimal("1000.00")
    assert Decimal(k_10 or "0") == 0
    assert Decimal(k_13 or "0") == 0
    assert Decimal(k_19 or "0") == 0


def _faktura_wsto() -> DaneFaktury:
    # 100,00 netto x 19 % (Niemcy) = 19,00; 50,00 netto x 7 % = 3,50. Razem netto 150,00, podatek 22,50, brutto 172,50.
    def towar(nazwa: str, cena: str, stawka: str) -> PozycjaFaktury:
        return PozycjaFaktury(
            nazwa=nazwa,
            ilosc=Decimal("1"),
            jm="szt",
            cena_netto=Decimal(cena),
            stawka_vat="np I",
            oss=OssPozycja("wsto", Decimal(stawka), f"DE: {stawka} %"),
        )

    return _dane(
        pozycje=(towar("Towar A", "100.00", "19"), towar("Towar B", "50.00", "7")),
        nabywca_kod="DE",
        data=date(2027, 3, 1),
    )


def test_podatek_panstwa_konsumenta_wchodzi_do_naleznosci_a_nie_do_polskiego_vat():
    dane = _faktura_wsto()
    assert (dane.netto, dane.vat, dane.vat_panstwa, dane.brutto) == (
        Decimal("150.00"), Decimal("0.00"), Decimal("22.50"), Decimal("172.50"),
    )


def test_xml_faktury_oss_niesie_pola_procedury_unijnej():
    from lxml import etree

    from eliczydlo.faktury.fa3 import _NS_MAIN, buduj_fa3

    xml = buduj_fa3(_faktura_wsto())
    fa = etree.fromstring(xml).find(f"{{{_NS_MAIN}}}Fa")
    ns = {"f": _NS_MAIN}
    assert fa.findtext("f:P_13_5", namespaces=ns) == "150.00"
    assert fa.findtext("f:P_14_5", namespaces=ns) == "22.50"
    assert fa.find("f:P_13_8", ns) is None
    assert fa.findtext("f:P_15", namespaces=ns) == "172.50"
    assert [w.text for w in fa.findall("f:FaWiersz/f:P_12_XII", ns)] == ["19", "7"]


def test_dekret_faktury_oss_ksieguje_podatek_panstwa_na_osobnym_koncie():
    from eliczydlo.ksiegi import dekretacja

    dane = _faktura_wsto()
    pozycje = dekretacja.zbuduj_pozycje(
        dekretacja.schemat("sprzedaz_krajowa"),
        dekretacja.KwotyDokumentu(
            netto=dane.netto, vat=dane.vat, brutto=dane.brutto, vat_panstwa=dane.vat_panstwa
        ),
        nip="5260250274",
    )
    assert [(p.strona, p.kwota) for p in pozycje] == [
        ("Wn", Decimal("172.50")), ("Ma", Decimal("150.00")), ("Ma", Decimal("22.50")),
    ]
    # Podatek państwa konsumenta idzie na 220 (rozrachunki publicznoprawne), nie na 225 (ZUS).
    # Ręcznie: 19 % z 100,00 = 19,00 i 7 % z 50,00 = 3,50, razem 22,50.
    assert [(p.konto_numer, p.strona, p.kwota) for p in pozycje if p.opis == "vat_panstwa_konsumenta"] == [
        ("220", "Ma", Decimal("22.50")),
    ]
