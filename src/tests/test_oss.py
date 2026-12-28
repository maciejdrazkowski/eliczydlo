"""Procedura OSS (art. 22a, 28k, 130a-130c ustawy o VAT): próg, odmowa przed wystawieniem,
deklaracja VIU-DO, termin i skrzynka. Wartości oczekiwane policzono ręcznie z przepisów;
kursy w testach są fikcyjne (test nie zna prawdziwego kursu EBC)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from eliczydlo.bledy import OssError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.core import zegar
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, DaneKorekty, DaneZaliczki, KursNbp, Podmiot, PozycjaFaktury
from eliczydlo.klienci import formularze_faktury, polecenia
from eliczydlo.oss import model as oss_model
from eliczydlo.oss import sprzedaz
from eliczydlo.oss.model import OssPozycja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import model as rejestr_vat
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import oss as uslugi_oss
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat, wstaw_rachunek_wlasny_domyslny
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


def test_kurs_ebc_z_nastepnego_dnia_publikacji(cfg_i_baza):
    """Art. 130c ust. 7: koniec kwartału 30.06.2024 to niedziela, dzień bez publikacji EBC, więc liczy się kurs
    z 1.07.2024 (poniedziałek). Sprzedaż 8500,00 zł / kurs 4,25 = 2000,00 EUR."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2024, 1, 1))
    _sprzedaz(conn, 1, data="2024-05-10", netto="8500.00")
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2024, 7, 1), kurs_pln=Decimal("4.25"), zrodlo="test"
    )
    dekl = uslugi_oss.deklaracja(conn, 2024, 2)
    assert dekl.kurs_ebc_dzien == date(2024, 7, 1)
    assert dekl.kurs_ebc_pln == Decimal("4.25")
    assert [(w.kraj, w.netto_eur) for w in dekl.wiersze] == [("DE", Decimal("2000.00"))]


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


def test_przesuniecie_progu_po_zakonczeniu_rejestracji_liczy_rejestracje_z_dnia_faktury(cfg_i_baza):
    """Rejestracja od 1.01.2027 zakończona 1.02.2027, bez sprzedaży w procedurze, więc bez wiążącego wyboru.
    Krajowo 31.03 na 40 000 zł, potem dostawa z 1.03 na 5 000 zł: suma do 31.03 to 45 000 zł > 42 000 zł.
    Faktura z 31.03 nie jest w rejestracji, więc to próg ją przesuwa i program odmawia. Początek zakończonego
    okresu uznany za trwającą rejestrację przepuściłby tę dostawę bez słowa."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 2, 1))
    _sprzedaz(conn, 1, data="2027-03-31", netto="40000.00", stawka_vat="23", oss_rodzaj="wsto",
              stawka_panstwa=None, zrodlo=None)
    dostawa = _dane(pozycje=(_pozycja("23", oss=OssPozycja("wsto")),), nabywca_kod="DE",
                    data=date(2027, 3, 1), cena=Decimal("5000"))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dostawa)
    assert blad.value.kod == "oss.prog_przesuniety"
    assert "FV/2027/1 z 2027-03-31" in str(blad.value)


def test_pozycja_z_cli_dochodzi_do_progu_bez_flagi_odmawia_z_flaga_wystawia(cfg_i_baza):
    """Pozycja z `--pozycja` w składni OSS (te same pola co w oknie) niesie oznaczenie WSTO i przechodzi do kontroli
    progu, zamiast odmawiać `oss.pozycja_bez_oznaczenia`. Ręcznie: krajowo 31.03 za 40 000 zł, dostawa WSTO z 1.03
    za 5 000 zł do konsumenta z DE: 40 000 + 5 000 = 45 000 zł > 42 000 zł, więc bez potwierdzenia odmowa z fakturą
    z 31.03; z potwierdzeniem dostawa przechodzi. Do 1.03 suma to 5 000 zł, pod progiem, więc sama dostawa jest krajowa:
    stawka 23 %, bez stawki państwa i źródła (puste człony). Bez obsługi oznaczenia w parserze ta pozycja nie miałaby OSS i test padłby."""
    from eliczydlo.__main__ import _parsuj_pozycje

    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2027-03-31", netto="40000.00", stawka_vat="23", oss_rodzaj="wsto",
              stawka_panstwa=None, zrodlo=None)
    pozycje = _parsuj_pozycje(["nazwa=Ebook ilosc=1 jm=szt cena=5000.00 vat=23 zalacznik15=nie oss-rodzaj=wsto oss-stawka= oss-zrodlo="])
    assert pozycje[0].oss == OssPozycja("wsto")
    dostawa = _dane(pozycje=pozycje, nabywca_kod="DE", data=date(2027, 3, 1))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dostawa)
    assert blad.value.kod == "oss.prog_przesuniety"
    assert "1 z 2027-03-31" in str(blad.value)
    sprzedaz.sprawdz_sprzedaz(conn, dostawa, potwierdzono_przesuniecie=True)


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


def test_przesuniecie_progu_wymaga_potwierdzenia_i_zwraca_numer_faktury(cfg_i_baza):
    """Krajowo 31.03 na 40 000 zł, potem dostawa z 1.03 na 5 000 zł: suma do 31.03 to 45 000 zł, więc próg przesuwa
    fakturę FV/2027/1 z 31.03. Bez potwierdzenia `sprawdz_sprzedaz` odmawia `oss.prog_przesuniety`. Z potwierdzeniem
    zwraca krotkę z numerem FV/2027/1 (to ona idzie do dziennika przy wystawieniu). Liczba na liście: jedna faktura.
    Przed poprawką funkcja nie zwraca numerów, więc asercja na krotkę pada."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2027-03-31", netto="40000.00", stawka_vat="23", oss_rodzaj="wsto",
              stawka_panstwa=None, zrodlo=None)
    dostawa = _dane(pozycje=(_pozycja("23", oss=OssPozycja("wsto")),), nabywca_kod="DE",
                    data=date(2027, 3, 1), cena=Decimal("5000"))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dostawa)
    assert blad.value.kod == "oss.prog_przesuniety"
    assert sprzedaz.sprawdz_sprzedaz(conn, dostawa, potwierdzono_przesuniecie=True) == ("FV/2027/1",)


def test_potwierdz_korekte_progu_zdejmuje_pozycje_a_numer_spoza_listy_odmawia(cfg_i_baza):
    """Ta sama sytuacja co wyżej. `potwierdz_korekte_progu` dla FV/2027/1 zapisuje wpis `oss.korekta_potwierdzona`, a
    pozycja Skrzynki znika (wpis jest powódem, nie sprawdzenie korekty w programie). Numer FV/2027/99, którego nie ma na
    liście, daje `OssError` z kodem `oss.nie_przesuniety` i zero nowych wpisów w dzienniku. Liczby: 40 000 + 5 000 = 45 000 zł
    > 42 000 zł. Dziś funkcja `potwierdz_korekte_progu` nie istnieje."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    _sprzedaz(conn, 1, data="2027-03-31", netto="40000.00", stawka_vat="23", oss_rodzaj="wsto",
              stawka_panstwa=None, zrodlo=None)
    dostawa = _dane(pozycje=(_pozycja("23", oss=OssPozycja("wsto")),), nabywca_kod="DE",
                    data=date(2027, 3, 1), cena=Decimal("5000"))
    with pytest.raises(OssError):
        sprzedaz.sprawdz_sprzedaz(conn, dostawa)
    # Lista przesuniętych powstaje przy wystawieniu z potwierdzeniem: ten sam wpis, jaki zapisuje wystawienie.
    dziennik.zapisz(
        conn, operacja="faktura_potwierdzenie_prog_oss", encja="faktura_sprzedazy", dane_po={"numery": ["FV/2027/1"]}
    )
    conn.commit()
    pozycje = [p for p in uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 4, 1)).pozycje
               if p.identyfikator.startswith("oss-korekta:")]
    assert [p.identyfikator for p in pozycje] == ["oss-korekta:FV/2027/1"]
    # Karta mówi o dostawie z WCZEŚNIEJSZĄ datą: to ona przesuwa próg na fakturę wystawioną wcześniej krajowo.
    assert "dostawa z wcześniejszą datą" in pozycje[0].zdanie
    assert "dostawa z późniejszą datą" not in pozycje[0].zdanie
    assert pozycje[0].cel_nawigacji == "OSS"

    uslugi_oss.potwierdz_korekte_progu(conn, numer="FV/2027/1", kontekst=_kontekst())
    pozycje = [p for p in uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 4, 1)).pozycje
               if p.identyfikator.startswith("oss-korekta:")]
    assert pozycje == []
    wpisy = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'oss.korekta_potwierdzona'"
    ).fetchall()
    assert len(wpisy) == 1
    assert "FV/2027/1" in wpisy[0][0]

    with pytest.raises(OssError) as blad:
        uslugi_oss.potwierdz_korekte_progu(conn, numer="FV/2027/99", kontekst=_kontekst())
    assert blad.value.kod == "oss.nie_przesuniety"
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'oss.korekta_potwierdzona'"
    ).fetchone()[0] == 1


def test_wystawienie_z_potwierdzeniem_zapisuje_przesuniety_numer_w_dzienniku(cfg_i_baza, zegar_2027):
    """Krajowo 31.03.2027 na 40 000 zł (FV/2027/1), potem sprzedaż do konsumenta z DE z 1.03 na 5 000 zł stawką krajową 23 %.
    Sprzedaż z 1.03 jest krajowa w dniu sprzedaży (suma do 1.03 to 5 000 zł), więc nie ma stawki państwa ani źródła:
    reguła odmawia stawki państwa przy sprzedaży opodatkowanej w Polsce (oss.stawka_przy_sprzedazy_krajowej).
    Suma do 31.03 to 45 000 zł > 42 000 zł, więc próg przesuwa FV/2027/1. Bez potwierdzenia `wystaw` odmawia
    `oss.prog_przesuniety` przed rezerwacją numeru: w bazie zostaje jedna faktura. Z potwierdzeniem wystawienie zapisuje
    w dzienniku `faktura_potwierdzenie_prog_oss` z numerem FV/2027/1 i Skrzynka pokazuje pozycję `oss-korekta:FV/2027/1`.
    Przed poprawką `dane_po` nie ma listy numerów, więc `przesuniete_z_dziennika` zwraca pustą krotkę."""
    cfg, conn = cfg_i_baza
    # `wystaw` odmawia bez domyślnego rachunku własnego i bez profilu VAT (metoda kasowa), więc oba zasiewam.
    wstaw_rachunek_wlasny_domyslny(conn)
    oznacz_profil_vat(conn)
    _sprzedaz(conn, 1, data="2027-03-31", netto="40000.00", stawka_vat="23", oss_rodzaj="wsto",
              stawka_panstwa=None, zrodlo=None)

    def zbuduj(numer: str) -> DaneFaktury:
        pozycja = _pozycja("23", oss=OssPozycja("wsto"))
        return replace(
            _dane(pozycje=(pozycja,), nabywca_kod="DE", data=date(2027, 3, 1), cena=Decimal("5000")),
            numer=numer,
        )

    wystawienie = dict(rok=2027, nabywca_nip="", tryb="offline", offline_przypadek="niedostepnosc")
    with pytest.raises(OssError) as blad:
        faktury_wystaw.wystaw(cfg, conn, zbuduj_dane=zbuduj, **wystawienie)
    assert blad.value.kod == "oss.prog_przesuniety"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy WHERE rok = 2027").fetchone()[0] == 1

    wynik = faktury_wystaw.wystaw(
        cfg, conn, zbuduj_dane=zbuduj, potwierdzono_przesuniecie_progu_oss=True, **wystawienie
    )
    assert wynik.numer == "FV/2027/2"
    assert sprzedaz.przesuniete_z_dziennika(conn) == ("FV/2027/1",)
    pozycje = [
        p.identyfikator
        for p in uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 4, 1)).pozycje
        if p.identyfikator.startswith("oss-korekta:")
    ]
    assert pozycje == ["oss-korekta:FV/2027/1"]


def test_korekta_ze_stawka_krajowa_nie_zdejmuje_pozycji_z_listy(cfg_i_baza, zegar_2027):
    """FV/2027/1 (krajowo 40 000 zł, 31.03.2027) przesunięta progiem i potwierdzona w dzienniku. Korekta tej faktury
    ze stawką krajową 23 % (nabywca z Polski, bez stawki państwa) przechodzi kontrolę OSS bez wyjątku i nie
    zdejmuje pozycji: zdjęcie wymaga wpisu `oss.korekta_potwierdzona`, a nie samej korekty. Ręcznie: podstawa po korekcie
    30 000 zł, kwota przed korektą 40 000 zł * 1,23 = 49 200 zł. Dziś ten test nie ma czego sprawdzać, bo
    `przesuniete_z_dziennika` i `oss-korekta` nie istnieją przed zmianą."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2027-03-31", netto="40000.00", stawka_vat="23", oss_rodzaj="wsto",
              stawka_panstwa=None, zrodlo=None)
    dziennik.zapisz(
        conn, operacja="faktura_potwierdzenie_prog_oss", encja="faktura_sprzedazy", dane_po={"numery": ["FV/2027/1"]}
    )
    conn.commit()
    # Korekta ze stawką krajową 23 %, nabywca z Polski: wiersz po (30 000 zł) i przed (40 000 zł) jak w FA(3) StanPrzed.
    po = _pozycja("23", oss=None)
    przed = replace(po, cena_netto=Decimal("40000"), stan_przed=True)
    korekta = replace(
        _dane(pozycje=(po,), nabywca_kod="PL", data=date(2027, 4, 2), cena=Decimal("30000")),
        pozycje=(replace(po, cena_netto=Decimal("30000")), przed),
        korekta=DaneKorekty(
            przyczyna="Obniżenie ceny", typ=1, data_wystawienia_korygowanej=date(2027, 3, 31),
            numer_korygowanej="FV/2027/1", nr_ksef_korygowanej="KSEF-2027-1",
            kwota_przed=Decimal("49200.00"),
        ),
    )

    assert sprzedaz.sprawdz_sprzedaz(conn, korekta) == ()
    assert sprzedaz.przesuniete_z_dziennika(conn) == ("FV/2027/1",)
    pozycje = [
        p.identyfikator
        for p in uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 4, 1)).pozycje
        if p.identyfikator.startswith("oss-korekta:")
    ]
    assert pozycje == ["oss-korekta:FV/2027/1"]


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
    zal = replace(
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
    # Bez rejestracji: dostawa przechodzi wyłącznie dlatego, że próg (47 300 zł > 42 000 zł) czyni ją zagraniczną.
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
        conn,
        kontekst=_kontekst(),
        rok=2027,
        kwartal=1,
        zlozono=date(2027, 4, 20),
        dzisiaj=date(2027, 4, 25),
        identyfikator=None,
    )
    pozostale = uslugi_skrzynka._pozycje_oss(conn, dzisiaj)
    assert [p.identyfikator for p in pozostale] == ["viu-do:2026-K4"]
    # 31.01.2027 to niedziela; art. 130c ust. 3 VAT: termin nie przesuwa się na poniedziałek.
    assert pozostale[0].termin == date(2027, 1, 31)


def test_skrzynka_oss_pokazuje_viu_do_z_kazdego_okresu_rejestracji(cfg_i_baza):
    """Dwa okresy: od 1.01.2026 do 1.04.2026 (zakończenie), potem od 1.07.2026, trwa. Dziś 10.05.2027.
    Zakończone kwartały: 2026-K1 w pierwszym okresie (zaczyna się przed 1.04.2026), 2026-K2 nie (zaczyna się
    1.04.2026, a to dzień bez rejestracji), 2026-K3, 2026-K4 i 2027-K1 w drugim. Stary kod patrzył tylko na ostatni
    okres i gubił 2026-K1."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 1, 1))
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2026, 4, 1))
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 7, 1))
    identyfikatory = [p.identyfikator for p in uslugi_skrzynka._pozycje_oss(conn, date(2027, 5, 10))]
    assert identyfikatory == ["viu-do:2026-K1", "viu-do:2026-K3", "viu-do:2026-K4", "viu-do:2027-K1"]


def test_skrzynka_oss_bez_zgloszenia_nie_ma_pozycji_vat_ue_oss(cfg_i_baza):
    """Bez zgłoszenia OSS nie ma obowiązku VIU-DO, więc skrzynka nie pokazuje pozycji."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2026-06-10", netto="10000.00", waluta="EUR", kurs_nbp="4.30")
    assert uslugi_skrzynka._pozycje_oss(conn, date(2027, 1, 15)) == ()


def test_polecenia_adaptery_oss_zapisuja_i_czytaja(cfg_i_baza, monkeypatch):
    # Składane 20.04.2027 za I kwartał 2027: adapter bierze dzisiaj z zegara, a test ustawia go na 25.04.2027,
    # więc złożenie nie jest z przyszłości. Podane `dzisiaj=` ma ten sam skutek, niezależnie od źródła zegara.
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2027, 4, 25, 9, 0))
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
        cfg, conn, rok=2027, kwartal=1, zlozono="2027-04-20", identyfikator=None, kontekst=_kontekst(),
        dzisiaj=date(2027, 4, 25),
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
        jst=False, gv=False,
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

    wiersze = formularze_faktury.wiersze_pozycji_z_formularza(
        [{"nazwa": "Towar", "ilosc": "1", "jm": "szt", "cena_netto": "8000", "stawka_vat": "np I",
          "oss_rodzaj": "wsto", "oss_stawka_panstwa": "19", "oss_zrodlo_stawki": "DE: 19 %"}]
    )
    assert wiersze[0].oss_rodzaj == "wsto"
    with pytest.raises(BladFormularzaFakturyError):
        formularze_faktury.wiersze_pozycji_z_formularza(
            [{"nazwa": "Towar", "ilosc": "1", "jm": "szt", "cena_netto": "8000", "stawka_vat": "np I",
              "oss_nieznane": "x"}]
        )


def test_wiersz_z_samym_oss_bez_nazwy_i_ceny_to_odmowa_a_nie_pominiecie():
    """Pusty wiersz jest pomijany, ale wiersz z rodzajem OSS bez nazwy i ceny to odmowa: inaczej
    sprzedaż WSTO zniknęłaby z faktury po cichu."""
    from eliczydlo.bledy import BladFormularzaFakturyError
    from eliczydlo.klienci import formularze_faktury

    wiersze = formularze_faktury.wiersze_pozycji_z_formularza(
        [
            {"nazwa": "Towar", "ilosc": "1", "jm": "szt", "cena_netto": "8000", "stawka_vat": "np I",
             "oss_rodzaj": "wsto", "oss_stawka_panstwa": "19", "oss_zrodlo_stawki": "DE: 19 %"},
            {"nazwa": "", "ilosc": "1", "jm": "szt", "cena_netto": "", "stawka_vat": "np I",
             "oss_rodzaj": "wsto", "oss_stawka_panstwa": "", "oss_zrodlo_stawki": ""},
        ]
    )
    with pytest.raises(BladFormularzaFakturyError):
        formularze_faktury.pozycje_z_wierszy(wiersze, pomijaj_puste=True)


def _wiersz_rejestru(conn, faktura_id: int):
    return conn.execute(
        "SELECT k_10, k_11, k_13, k_19, oss_procedura, wsto_ee FROM rejestr_vat_sprzedaz "
        "WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    ).fetchone()


def test_pozycja_wsto_w_procedurze_oss_nie_wchodzi_do_k_11(cfg_i_baza):
    """Od 1.01.2022 czynności z procedur szczególnych z działu XII rozdziału 6a (OSS) nie wchodzą do K_11:
    § 10 ust. 1 pkt 3 rozporządzenia MF z 19.12.2019 (DU 2019 poz. 1988) w brzmieniu DU 2021 poz. 2382.
    Podatnik zarejestrowany od 1.01.2027 sprzedaje 10.02.2027 konsumentowi z DE 1000,00 zł netto (`np I`, 19 %).
    Oczekiwane wartości liczone ręcznie: K_11 puste (zero), K_10, K_13 i K_19 puste, wiersz oznaczony jako OSS."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz(
        conn, 1, data="2027-02-10", netto="1000.00", kod="DE", stawka_panstwa="19", zrodlo="DE: 19 %",
    )
    rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert Decimal(k_11 or "0") == 0
    assert (k_10, k_13, k_19) == (None, None, None)
    assert (oss, wsto_ee) == (1, 0)


def test_sprzedaz_w_kraju_konsumenta_poza_oss_zostaje_w_k_11(cfg_i_baza):
    """Sprzedaż bez procedury OSS (oznaczenie `poza_oss`, bez stawki państwa) idzie do K_11 jak dotychczas:
    1000,00 zł netto, `np I`. Oczekiwane: K_11 = 1000,00, bez flag OSS."""
    cfg, conn = cfg_i_baza
    faktura_id = _sprzedaz(
        conn, 2, data="2027-02-10", netto="1000.00", kod="FR", oss_rodzaj="poza_oss",
        stawka_panstwa=None, zrodlo=None,
    )
    rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert Decimal(k_11) == Decimal("1000.00")
    assert (oss, wsto_ee) == (0, 0)


def test_sprzedaz_przed_rejestracja_i_po_zakonczeniu_idzie_do_k_11(cfg_i_baza):
    """Rejestracja od 1.02.2027, zakończenie 1.03.2027. Sprzedaż 10.01.2027 (przed rejestracją) i 2.03.2027 (po
    zakończeniu) nie jest w procedurze OSS: K_11 = 250 EUR x 4,30 = 1075,00 zł (`np I`), bez flag OSS. VIU-DO za
    I kwartał bierze tylko 10.02.2027: 100 EUR netto, VAT 19 % = 19,00 EUR."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 2, 1))
    przed = _sprzedaz(conn, 1, data="2027-01-10", netto="250.00", waluta="EUR", kurs_nbp="4.30")
    w_procedurze = _sprzedaz(conn, 2, data="2027-02-10", netto="100.00", waluta="EUR", kurs_nbp="4.30")
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 3, 1))
    po = _sprzedaz(conn, 3, data="2027-03-02", netto="250.00", waluta="EUR", kurs_nbp="4.30")
    for faktura_id in (przed, po):
        rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
        _k_10, k_11, _k_13, _k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
        assert Decimal(k_11) == Decimal("1075.00")
        assert (oss, wsto_ee) == (0, 0)
    rejestr_vat.zasilanie_sprzedaz(conn, w_procedurze)
    assert _wiersz_rejestru(conn, w_procedurze)[4] == 1
    dekl = sprzedaz.deklaracja(conn, 2027, 1)
    assert dekl.wiersze == (
        sprzedaz.WierszDeklaracji(
            kraj="DE", stawka=Decimal("19"), netto_eur=Decimal("100.00"), vat_eur=Decimal("19.00")
        ),
    )


def test_wsto_ponizej_progu_zostaje_w_k_19_z_oznaczeniem_wsto_ee(cfg_i_baza):
    """WSTO bez rejestracji, poniżej progu: podatek w Polsce po stawce 23 %, wiersz w ewidencji. Procedura
    wymaga oznaczenia WSTO_EE (§ 10 ust. 4 pkt 2a rozporządzenia). Oczekiwane: K_19 = 1000,00 zł netto,
    K_11 puste, wsto_ee = 1."""
    cfg, conn = cfg_i_baza
    faktura_id = _sprzedaz(
        conn, 3, data="2027-02-10", netto="1000.00", stawka_vat="23", kod="DE",
        stawka_panstwa=None, zrodlo=None,
    )
    rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert Decimal(k_19) == Decimal("1000.00")
    assert k_11 is None
    assert (oss, wsto_ee) == (0, 1)


def test_wiersz_jpk_niesie_wsto_ee_przed_tp():
    """WSTO_EE stoi w schemie JPK_V7M przed TP (sekwencja procedur, § 10 ust. 4). Bez flagi elementu nie ma."""
    from lxml import etree

    from eliczydlo.jpk import v7m
    from eliczydlo.jpk.dane import WierszSprzedazy

    def wiersz(wsto_ee: bool) -> WierszSprzedazy:
        return WierszSprzedazy(
            lp=1, nr_kontrahenta="BRAK", nazwa_kontrahenta="Klient", dowod_sprzedazy="FV/2027/3",
            data_wystawienia="2027-02-10", data_sprzedazy=None, nr_ksef="KSEF-2027-3", typ_dokumentu=None,
            gtu=(), tp=True, kwoty={"k_19": Decimal("1000.00")}, wsto_ee=wsto_ee,
        )

    z_flaga = etree.Element("Ewidencja")
    v7m.wiersz_sprzedazy(z_flaga, wiersz(True))
    tagi = [etree.QName(c).localname for c in z_flaga[0]]
    assert tagi.index("WSTO_EE") + 1 == tagi.index("TP")
    assert tagi.index("TP") < tagi.index("K_19")

    bez_flagi = etree.Element("Ewidencja")
    v7m.wiersz_sprzedazy(bez_flagi, wiersz(False))
    assert "WSTO_EE" not in [etree.QName(c).localname for c in bez_flagi[0]]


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
        nip="1111111111",
    )
    # Ręcznie: brutto 172,50 na należność kontrahenta (200 z NIP-em), netto 150,00 na 700, podatek państwa
    # 22,50 na 220 (rozrachunki publicznoprawne), nie na 225 (ZUS). Zerowy VAT krajowy wypada. Bez konta podatek
    # państwa mógłby pójść na 221 i test by przeszedł.
    assert [(p.konto_numer, p.strona, p.kwota) for p in pozycje] == [
        ("200.1111111111", "Wn", Decimal("172.50")),
        ("700", "Ma", Decimal("150.00")),
        ("220", "Ma", Decimal("22.50")),
    ]
    # Podatek państwa konsumenta idzie na 220 (rozrachunki publicznoprawne), nie na 225 (ZUS).
    # Ręcznie: 19 % z 100,00 = 19,00 i 7 % z 50,00 = 3,50, razem 22,50.
    assert [(p.konto_numer, p.strona, p.kwota) for p in pozycje if p.opis == "vat_panstwa_konsumenta"] == [
        ("220", "Ma", Decimal("22.50")),
    ]
    assert [p.konto_numer for p in pozycje if p.opis == "vat_panstwa_konsumenta"] == ["220"]


def test_zlozenie_viu_do_zanim_okres_sie_skonczyl_odmawia(cfg_i_baza):
    """Zegar 31.03.2027 to ostatni dzień I kwartału: okres się nie skończył, więc złożenia nie odnotowuje się.
    Wpis za okres, który trwa, zabrałby pozycję „nie złożony” w skrzynce. Oczekiwany kod liczony ręcznie: 31.03 nie jest po końcu."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje(
            conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 1), dzisiaj=date(2027, 3, 31)
        )
    assert blad.value.kod == "oss.okres_nieskonczony"
    assert conn.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


def test_zlozenie_viu_do_z_przyszlosci_odmawia(cfg_i_baza):
    """Okres za I kwartał 2027 się skończył (31.03), ale zegar programu to 10.04.2027, a złożenie ma datę 20.04.2027.
    Data z formularza nie jest dowodem, więc odmowa i brak wiersza."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje(
            conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 10)
        )
    assert blad.value.kod == "oss.zlozenie_z_przyszlosci"
    assert conn.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


def test_rejestracja_oss_zostaje_w_dzienniku(cfg_i_baza):
    import json

    from eliczydlo.core import dziennik

    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    wpisy = dziennik.wpisy(conn, "oss_rejestracja")
    assert [w["operacja"] for w in wpisy] == ["oss_rejestracja_zapisana"]
    assert json.loads(wpisy[0]["dane_po"]) == {"data_rejestracji": "2027-01-01"}


def test_zmiana_kursu_ebc_zostaje_w_dzienniku_z_wartoscia_przed_i_po(cfg_i_baza):
    import json

    from eliczydlo.core import dziennik

    cfg, conn = cfg_i_baza
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2027, 3, 31), kurs_pln=Decimal("4.25"), zrodlo="EBC 1"
    )
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2027, 3, 31), kurs_pln=Decimal("4.30"), zrodlo="EBC 2"
    )
    wpisy = dziennik.wpisy(conn, "oss_kurs_ebc")
    assert [w["operacja"] for w in wpisy] == ["oss_kurs_ebc_zapisany", "oss_kurs_ebc_skorygowany"]
    assert json.loads(wpisy[1]["dane_przed"])["kurs_pln"] == "4.25"
    assert json.loads(wpisy[1]["dane_po"])["kurs_pln"] == "4.30"


def test_korekta_rejestracji_zmienia_date_i_zostaje_w_dzienniku(cfg_i_baza):
    import json

    from eliczydlo.core import dziennik

    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 1, 1))
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    assert sprzedaz.rejestracja(conn) == date(2027, 1, 1)
    wpisy = dziennik.wpisy(conn, "oss_rejestracja")
    assert [w["operacja"] for w in wpisy] == ["oss_rejestracja_zapisana", "oss_rejestracja_skorygowana"]
    assert json.loads(wpisy[1]["dane_przed"]) == {"data_rejestracji": "2026-01-01", "data_zakonczenia": None}
    assert json.loads(wpisy[1]["dane_po"]) == {"data_rejestracji": "2027-01-01", "data_zakonczenia": None}


def test_zakonczenie_wylacza_procedure_od_swojego_dnia(cfg_i_baza):
    """Zakończenie to pierwszy dzień bez rejestracji: 1.03.2027 sprzedaż już nie idzie w OSS, 28.02 jeszcze tak."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 3, 1))
    assert sprzedaz.rejestracja_na(conn, date(2027, 2, 28)) == date(2027, 1, 1)
    assert sprzedaz.rejestracja_na(conn, date(2027, 3, 1)) is None
    assert sprzedaz.stan(conn, date(2027, 4, 1)).zakonczenie == date(2027, 3, 1)
    assert sprzedaz.rejestracja_na(conn, date(2026, 12, 31)) is None


def test_wybor_po_zakonczeniu_wiaze_do_dnia_przed_druga_rocznica_pierwszej_dostawy(cfg_i_baza):
    """Pierwsza dostawa w procedurze 10.02.2027, rejestracja zakończona 1.03.2027. Wybór wiąże dwa lata od
    10.02.2027 (art. 22a ust. 5, art. 28k ust. 5 ustawy o VAT, art. 12 § 4 Ordynacji): ostatni dzień wiązania
    10.02.2029, pierwszy wolny 11.02.2029. Sprzedaż 1000 zł netto, pod progiem, po zakończeniu: 10.02.2029 idzie
    w kraju konsumenta (stawka państwa przechodzi), 11.02.2029 jest krajowa, więc stawka państwa to odmowa."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    _sprzedaz(conn, 1, data="2027-02-10", netto="1000.00", waluta="EUR", kurs_nbp="4.25")
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 3, 1))
    stawka = OssPozycja("wsto", Decimal("19"), "test: DE 19 %")
    ostatni_dzien = _dane(pozycje=(_pozycja("np I", oss=stawka),), nabywca_kod="DE", data=date(2029, 2, 10))
    sprzedaz.sprawdz_sprzedaz(conn, ostatni_dzien)
    pierwszy_wolny = _dane(pozycje=(_pozycja("np I", oss=stawka),), nabywca_kod="DE", data=date(2029, 2, 11))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, pierwszy_wolny)
    assert blad.value.kod == "oss.stawka_przy_sprzedazy_krajowej"


def test_koniec_wiazania_dwa_lata_a_29_lutego_na_28():
    assert sprzedaz._koniec_wiazania(date(2027, 2, 10)) == date(2029, 2, 11)
    assert sprzedaz._koniec_wiazania(date(2028, 2, 29)) == date(2030, 3, 1)


def test_drugi_wybor_po_uplywie_pierwszego_wiaze_od_swojej_pierwszej_dostawy(cfg_i_baza):
    """Pierwszy wybór: rejestracja od 1.01.2027, pierwsza dostawa 10.02.2027, zakończenie 1.03.2027. Wiąże do
    10.02.2029 (ostatni dzień), pierwszy wolny 11.02.2029. Przerwa, nowa rejestracja od 1.05.2029 z pierwszą dostawą
    10.05.2029 i zakończeniem 1.06.2029. Drugi wybór wiąże do 10.05.2031 (ostatni dzień), pierwszy wolny 11.05.2031.
    Sprzedaż do DE z stawką państwa 19 %, 1000 zł netto, pod progiem: z stawką przechodzi, bez niej odmowa
    z kodem sprzedaży krajowej. Stara reguła liczyła wiążanie od 10.02.2027 na zawsze i 2.06.2029 odmawiała."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    _sprzedaz(conn, 1, data="2027-02-10", netto="1000.00")
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 3, 1))
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2029, 5, 1))
    _sprzedaz(conn, 2, data="2029-05-10", netto="1000.00")
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2029, 6, 1))
    stawka = OssPozycja("wsto", Decimal("19"), "test: DE 19 %")

    def dane(data: date) -> DaneFaktury:
        return _dane(pozycje=(_pozycja("np I", oss=stawka),), nabywca_kod="DE", data=data)

    sprzedaz.sprawdz_sprzedaz(conn, dane(date(2029, 2, 10)))
    with pytest.raises(OssError) as pierwsza_przerwa:
        sprzedaz.sprawdz_sprzedaz(conn, dane(date(2029, 2, 11)))
    assert pierwsza_przerwa.value.kod == "oss.stawka_przy_sprzedazy_krajowej"
    sprzedaz.sprawdz_sprzedaz(conn, dane(date(2029, 6, 2)))
    sprzedaz.sprawdz_sprzedaz(conn, dane(date(2031, 5, 10)))
    with pytest.raises(OssError) as drugi_wolny:
        sprzedaz.sprawdz_sprzedaz(conn, dane(date(2031, 5, 11)))
    assert drugi_wolny.value.kod == "oss.stawka_przy_sprzedazy_krajowej"


def test_zakonczenie_przed_rejestracja_to_odmowa_bez_zapisu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 1, 1))
    assert blad.value.kod == "oss.zakonczenie_przed_rejestracja"
    assert conn.execute("SELECT data_zakonczenia FROM oss_rejestracja").fetchone()[0] is None


def test_kwartal_po_zakonczeniu_nie_trafia_do_skrzynki_viu_do(cfg_i_baza):
    """Rejestracja 1.01.2027, zakończenie 1.04.2027: kwartał od 1.04 nie ma VIU-DO. Dzisiaj 1.08.2027,
    więc bez zakończenia byłyby dwa kwartały (Q1 i Q2), a z zakończeniem tylko Q1."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    assert uslugi_skrzynka._kwartaly_viu_do_niezlozone(conn, date(2027, 8, 1)) == [(2027, 1), (2027, 2)]
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 4, 1))
    assert uslugi_skrzynka._kwartaly_viu_do_niezlozone(conn, date(2027, 8, 1)) == [(2027, 1)]


# --- złożenie VIU-DO: rejestracja, kwartał i data (art. 130c) ---------------------------------


def test_zlozenie_viu_do_bez_rejestracji_odmawia_i_nic_nie_zapisuje(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje(
            conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 25)
        )
    assert blad.value.kod == "oss.brak_rejestracji"
    assert conn.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


def test_zlozenie_viu_do_za_kwartal_przed_rejestracja_odmawia(cfg_i_baza):
    """Rejestracja 1.05.2027: I kwartał kończy się 31.03.2027, przed rejestracją, więc nie ma za niego VIU-DO."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 5, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje(
            conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 6, 10), dzisiaj=date(2027, 7, 1)
        )
    assert blad.value.kod == "oss.kwartal_przed_rejestracja"
    assert conn.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


def test_zlozenie_viu_do_przed_koncem_kwartalu_odmawia_i_nic_nie_zapisuje(cfg_i_baza):
    """Scenariusz z recenzji: 10.04.2027 składa się I kwartał, a wybrano II. Koniec II kwartału to 30.06.2027,
    więc złożenie z 10.04.2027 nie jest po nim i odmowa nie zostawia wpisu."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje(
            conn, kontekst=_kontekst(), rok=2027, kwartal=2, zlozono=date(2027, 4, 10), dzisiaj=date(2027, 7, 1)
        )
    assert blad.value.kod == "oss.zlozenie_przed_koncem_kwartalu"
    assert conn.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


def test_zlozenie_viu_do_dzien_po_koncu_kwartalu_przechodzi(cfg_i_baza):
    """Granica: 1.04.2027 to pierwszy dzień po końcu I kwartału 2027 (31.03), więc złożenie jest przyjęte."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    wpis_id = uslugi_oss.zloz_deklaracje(
        conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 1), dzisiaj=date(2027, 4, 25)
    )
    assert wpis_id > 0
    assert conn.execute("SELECT okres FROM zlozenie WHERE id = ?", (wpis_id,)).fetchone()[0] == "2027-03"


def test_viu_do_za_kwartal_w_przerwie_miedzy_okresami_odmawia_z_lista(cfg_i_baza):
    """Okres od 01.01.2026 z zakończeniem 01.02.2026, potem ponownie od 01.07.2026 (trwa). Kwartał II/2026 zaczyna się
    01.04.2026, czyli w przerwie, więc VIU-DO za niego nie ma. Dawniej to był AttributeError (zakończenie ostatniego
    okresu to None). Teraz odmowa z listą okresów."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 1, 1))
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2026, 2, 1))
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 7, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje(
            conn, kontekst=_kontekst(), rok=2026, kwartal=2, zlozono=date(2026, 8, 1), dzisiaj=date(2026, 8, 1)
        )
    assert blad.value.kod == "oss.kwartal_po_zakonczeniu"
    assert "od 01.01.2026, zakończenie 01.02.2026; od 01.07.2026, trwa" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


# --- próg: granica i dostawa tuż pod progiem (bez rejestracji) ----------------------------


def test_dostawa_tuz_pod_progiem_ze_stawka_panstwa_odmawia(cfg_i_baza):
    """Próg to suma powyżej 42 000 zł. Przed dostawą 2027 r.: 9 700 EUR x 4,30 = 41 710 zł. Dostawa 10 EUR
    (43,00 zł) daje 41 753 zł, czyli pod progiem: sprzedaż krajowa, więc stawka państwa to odmowa. Dostawa
    100 EUR (430,00 zł) daje 42 140 zł, czyli próg przekroczony: ta sama stawka przechodzi."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2026-06-10", netto="8000.00", waluta="EUR", kurs_nbp="4.30")
    _sprzedaz(conn, 2, data="2027-02-10", netto="9700.00", waluta="EUR", kurs_nbp="4.30")
    stawka = OssPozycja("wsto", Decimal("19"), "DE: 19 %")
    pod_progiem = _dane(
        pozycje=(_pozycja("np I", oss=stawka),), nabywca_kod="DE", data=date(2027, 3, 15),
        waluta="EUR", kurs=Decimal("4.30"), cena=Decimal("10"),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, pod_progiem)
    assert blad.value.kod == "oss.stawka_przy_sprzedazy_krajowej"
    ponad_progiem = _dane(
        pozycje=(_pozycja("np I", oss=stawka),), nabywca_kod="DE", data=date(2027, 3, 15),
        waluta="EUR", kurs=Decimal("4.30"), cena=Decimal("100"),
    )
    sprzedaz.sprawdz_sprzedaz(conn, ponad_progiem)


# --- odmowy OSS, których kody nie miały testu ----------------------------------------------


def test_korekta_faktury_w_oss_odmawia_przed_ksef(cfg_i_baza):
    """Korekta na stawkę państwa to odmowa `oss.korekta`. Bez niej VIU-DO liczy wiersz przed korektą razem z wierszem
    po niej: `deklaracja` nie odejmuje wiersza z `stan_przed`."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    pozycja = _pozycja("23", oss=OssPozycja("wsto", Decimal("19"), "DE: 19 %"))
    dane = _dane(pozycje=(pozycja,), nabywca_kod="DE", data=date(2027, 3, 15))
    # Wiersz „stan przed korektą” wolno mieć tylko w fakturze korygującej, więc pozycja i korekta idą razem.
    dane = replace(
        dane,
        pozycje=(pozycja, replace(pozycja, stan_przed=True)),
        korekta=DaneKorekty(
            przyczyna="Obniżenie ceny", typ=1, data_wystawienia_korygowanej=date(2027, 2, 10),
            numer_korygowanej="FV/2027/1", nr_ksef_korygowanej="KSEF-2027-1",
            # Brutto pozycji: 1000,00 zł netto + 230,00 zł VAT (23 %) + 190,00 zł podatku państwa (19 %).
            kwota_przed=Decimal("1420.00"),
        ),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.korekta"


def _korekta_w_bazie(conn, nr: int, *, data: str, korygowana: int, netto_przed: str, netto_po: str) -> int:
    """Korekta FK (typ 1) do faktury `korygowana`, zapisana jak `faktury.korekta`: wiersz po (stan_przed 0) i przed
    (stan_przed 1), netto faktury to różnica po minus przed. WSTO do DE bez stawki państwa, 23 %."""
    roznica = Decimal(netto_po) - Decimal(netto_przed)
    kor = _sprzedaz(conn, nr, data=data, netto=netto_po, stawka_vat="23", stawka_panstwa=None, zrodlo=None)
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
        "stawka_vat, kwota_vat, wartosc_brutto, oss_rodzaj, stan_przed) "
        "VALUES (?, 2, 'Towar', '1', 'szt', ?, ?, '23', '0', ?, 'wsto', 1)",
        (kor, netto_przed, netto_przed, netto_przed),
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', koryguje_fakture_id = ?, typ_korekty = 1, netto = ? WHERE id = ?",
        (korygowana, str(roznica), kor),
    )
    conn.commit()
    return kor


def _dane_korekty_wsto(*, netto_przed: str, netto_po: str, data: date) -> DaneFaktury:
    """Korekta w pamięci do `sprawdz_sprzedaz`: wiersz po i wiersz przed, jak w `_korekta_w_bazie`."""
    pozycja = _pozycja("23", oss=OssPozycja("wsto"))
    po = replace(pozycja, cena_netto=Decimal(netto_po))
    przed = replace(pozycja, cena_netto=Decimal(netto_przed), stan_przed=True)
    # Wiersz „przed” wolno tylko w fakturze korygującej, więc korekta idzie do konstrukcji razem z pozycjami.
    return replace(
        _dane(pozycje=(po,), nabywca_kod="DE", data=data),
        pozycje=(po, przed),
        korekta=DaneKorekty(
            przyczyna="Obniżenie ceny", typ=1, data_wystawienia_korygowanej=date(2027, 2, 10),
            numer_korygowanej="FV/2027/1", nr_ksef_korygowanej="KSEF-2027-1",
            kwota_przed=Decimal(netto_przed) * Decimal("1.23"),
        ),
    )


def test_korekta_w_dol_do_konsumenta_z_ue_bez_stawki_panstwa_przechodzi(cfg_i_baza):
    """Sprzedaż 1000,00 zł netto do konsumenta z DE, 23 %, bez rejestracji i bez stawki państwa. Korekta do 600,00 zł
    przechodzi (dziś odmowa `oss.korekta`). Po zapisaniu suma progu to 600,00 zł: 1000 + 600 - 1000, bo wiersz przed
    korektą się odejmuje."""
    cfg, conn = cfg_i_baza
    sprzedaz_id = _sprzedaz(conn, 1, data="2027-02-10", netto="1000.00", stawka_vat="23", stawka_panstwa=None,
                            zrodlo=None)
    sprzedaz.sprawdz_sprzedaz(conn, _dane_korekty_wsto(netto_przed="1000", netto_po="600", data=date(2027, 2, 20)))
    _korekta_w_bazie(conn, 2, data="2027-02-20", korygowana=sprzedaz_id, netto_przed="1000.00", netto_po="600.00")
    assert uslugi_oss.stan(conn, date(2027, 3, 31)).suma_biezacy_rok == Decimal("600")


def test_korekta_w_gore_do_progu_przechodzi_a_kolejna_sprzedaz_bez_stawki_odmawia(cfg_i_baza):
    """Sprzedaż WSTO do DE z 10.02.2027 na 41 900 zł, bez stawki państwa i bez rejestracji. Korekta do 42 100 zł
    (data korekty 20.02.2027 to przyjęty w teście dzień) przechodzi. Suma progu po jej zapisaniu: 42 100 zł.
    Następna sprzedaż WSTO do DE z 1.03.2027 na 100 zł bez stawki państwa odmawia `oss.brak_stawki_panstwa`."""
    cfg, conn = cfg_i_baza
    sprzedaz_id = _sprzedaz(conn, 1, data="2027-02-10", netto="41900.00", stawka_vat="23", stawka_panstwa=None,
                            zrodlo=None)
    sprzedaz.sprawdz_sprzedaz(conn, _dane_korekty_wsto(netto_przed="41900", netto_po="42100", data=date(2027, 2, 20)))
    _korekta_w_bazie(conn, 2, data="2027-02-20", korygowana=sprzedaz_id, netto_przed="41900.00",
                     netto_po="42100.00")
    assert uslugi_oss.stan(conn, date(2027, 3, 31)).suma_biezacy_rok == Decimal("42100")
    dalej = _dane(pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),), nabywca_kod="DE", data=date(2027, 3, 1),
                  cena=Decimal("100"))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dalej)
    assert blad.value.kod == "oss.brak_stawki_panstwa"


def test_korekta_zaliczki_zmniejsza_udzial_w_progu(cfg_i_baza):
    """Zamówienie WSTO 25 000 zł netto: ZAL na 10 000 zł. Korekta zaliczki z netto -4 000 zł (różnica po minus przed)
    i parą wierszy zamówienia po 25 000 zł. Próg: 10 000 - 4 000 = 6 000 zł. Gdyby wiersze korekty weszły do sumy
    jak zwykła sprzedaż, wyszłoby 60 000 zł."""
    cfg, conn = cfg_i_baza
    zal = _sprzedaz(conn, 1, data="2027-02-10", netto="25000.00", stawka_vat="23", stawka_panstwa=None, zrodlo=None)
    conn.execute("UPDATE faktura_sprzedazy SET seria = 'ZAL', netto = '10000.00' WHERE id = ?", (zal,))
    kor = _sprzedaz(conn, 2, data="2027-02-20", netto="25000.00", stawka_vat="23", stawka_panstwa=None, zrodlo=None)
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
        "stawka_vat, kwota_vat, wartosc_brutto, oss_rodzaj, stan_przed) "
        "VALUES (?, 2, 'Towar', '1', 'szt', '25000.00', '25000.00', '23', '0', '25000.00', 'wsto', 1)",
        (kor,),
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', koryguje_fakture_id = ?, typ_korekty = 1, netto = '-4000.00' "
        "WHERE id = ?",
        (zal, kor),
    )
    conn.commit()
    assert uslugi_oss.stan(conn, date(2027, 3, 31)).suma_biezacy_rok == Decimal("6000")


@pytest.fixture
def zegar_2027(monkeypatch):
    """Zegar programu na 31.03.2027. Usługa kwot spoza faktur bierze dzisiejszy dzień z `zegar.teraz()`."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2027, 3, 31, 10, 0, tzinfo=UTC))


def _wpisy_kwot(conn) -> list[tuple]:
    return conn.execute("SELECT rok, do_dnia, kwota FROM oss_kwota_spoza_faktur ORDER BY do_dnia").fetchall()


def _zapisz_kwote(conn, rok: int, kwota: str, do_dnia: date) -> None:
    uslugi_oss.zapisz_kwote_spoza_faktur(conn, kontekst=_kontekst(), rok=rok, kwota=kwota, do_dnia=do_dnia)


def test_kwota_spoza_faktur_wchodzi_do_progu_od_swojej_daty(cfg_i_baza, zegar_2027):
    """Paragony spoza programu: 41 000 zł do 28.02.2027. Faktura 2 000 zł do konsumenta z DE z 10.03.2027, bez stawki
    państwa: 41 000 + 2 000 = 43 000 zł przekracza próg 42 000 zł, więc odmowa żąda stawki państwa. Dziś program
    widzi 2 000 zł i wystawia krajowo. Kwota liczy się od dnia `do_dnia`: sprzedaż z 27.02.2027 jej nie widzi."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zapisz_kwote_spoza_faktur(
        conn, kontekst=_kontekst(), rok=2027, kwota="41000.00", do_dnia=date(2027, 2, 28)
    )
    assert uslugi_oss.stan(conn, date(2027, 2, 27)).suma_biezacy_rok == Decimal("0")
    dane = _dane(pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),), nabywca_kod="DE", data=date(2027, 3, 10),
                 cena=Decimal("2000"))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.brak_stawki_panstwa"
    assert uslugi_oss.stan(conn, date(2027, 3, 31)).suma_biezacy_rok == Decimal("41000")


def test_kwota_spoza_faktur_odmawia_zlej_daty_i_ujemnej_kwoty(cfg_i_baza, zegar_2027):
    cfg, conn = cfg_i_baza
    with pytest.raises(OssError) as blad:
        uslugi_oss.zapisz_kwote_spoza_faktur(
            conn, kontekst=_kontekst(), rok=2027, kwota="41000.00", do_dnia=date(2026, 12, 31)
        )
    assert blad.value.kod == "oss.kwota_spoza_faktur_data"
    with pytest.raises(OssError) as blad:
        uslugi_oss.zapisz_kwote_spoza_faktur(
            conn, kontekst=_kontekst(), rok=2027, kwota="-1", do_dnia=date(2027, 2, 28)
        )
    assert blad.value.kod == "oss.kwota_spoza_faktur"
    assert conn.execute("SELECT COUNT(*) FROM oss_kwota_spoza_faktur").fetchone()[0] == 0


def test_kwota_spoza_faktur_odmawia_dnia_z_przyszlosci(cfg_i_baza, zegar_2027):
    """Kwota obejmuje sprzedaż do dnia, który już minął. Dzień po dzisiejszym to odmowa i nic się nie zapisuje."""
    cfg, conn = cfg_i_baza
    with pytest.raises(OssError) as blad:
        _zapisz_kwote(conn, 2027, "41000.00", date(2027, 12, 31))
    assert blad.value.kod == "oss.kwota_spoza_faktur_przyszla"
    assert _wpisy_kwot(conn) == []


def test_kazdy_wpis_kwoty_ma_swoj_dzien_i_narasta(cfg_i_baza, zegar_2027):
    """Kwota narasta od 1 stycznia: wpis do 28.02 i wpis do 31.03 to dwa wpisy, a nie nadpisanie pierwszego."""
    cfg, conn = cfg_i_baza
    _zapisz_kwote(conn, 2027, "41000.00", date(2027, 2, 28))
    _zapisz_kwote(conn, 2027, "41500.00", date(2027, 3, 31))
    assert _wpisy_kwot(conn) == [(2027, "2027-02-28", "41000.00"), (2027, "2027-03-31", "41500.00")]


def test_kwota_spoza_faktur_narasta_i_odmawia_spadku(cfg_i_baza, zegar_2027):
    """Późniejszy wpis z kwotą niższą niż wcześniejszy to odmowa. Wpis wcześniejszy z kwotą wyższą niż późniejszy też."""
    cfg, conn = cfg_i_baza
    _zapisz_kwote(conn, 2027, "41000.00", date(2027, 2, 28))
    with pytest.raises(OssError) as blad:
        _zapisz_kwote(conn, 2027, "40000.00", date(2027, 3, 31))
    assert blad.value.kod == "oss.kwota_spoza_faktur_narasta"
    with pytest.raises(OssError) as blad:
        _zapisz_kwote(conn, 2027, "41600.00", date(2027, 1, 15))
    assert blad.value.kod == "oss.kwota_spoza_faktur_narasta"
    assert _wpisy_kwot(conn) == [(2027, "2027-02-28", "41000.00")]


def test_sprzedaz_na_dzien_z_pozniejszym_wpisem_idzie_za_granice(cfg_i_baza, zegar_2027):
    """Wpisy: 41 000 zł do 28.02 i 41 500 zł do 31.03. Faktura 2 000 zł do konsumenta z DE z 30.03.2027, bez stawki
    państwa. Kwota na 30.03 wynosi co najmniej 41 000 zł, więc suma co najmniej 43 000 zł przekracza próg: odmowa
    żąda stawki państwa. Późniejszy wpis 41 500 zł nie może sprawić, że sprzedaż wyjdzie krajowa."""
    cfg, conn = cfg_i_baza
    _zapisz_kwote(conn, 2027, "41000.00", date(2027, 2, 28))
    _zapisz_kwote(conn, 2027, "41500.00", date(2027, 3, 31))
    dane = _dane(pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),), nabywca_kod="DE", data=date(2027, 3, 30),
                 cena=Decimal("2000"))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.brak_stawki_panstwa"


def test_sprzedaz_bez_wpisu_na_swoj_dzien_pyta_o_kwote(cfg_i_baza, zegar_2027):
    """Wpisy: 41 000 zł do 28.02 i 41 500 zł do 31.03. Sprzedaż 1 000 zł do konsumenta z DE z 10.03.2027, bez stawki.
    Kwota na 10.03 leży między 41 000 zł a 41 500 zł. Przy dolnej granicy suma 42 000 zł mieści się w progu, przy
    górnej 42 500 zł nie. Program nie zgaduje: odmawia i prosi o wpis na 10.03."""
    cfg, conn = cfg_i_baza
    _zapisz_kwote(conn, 2027, "41000.00", date(2027, 2, 28))
    _zapisz_kwote(conn, 2027, "41500.00", date(2027, 3, 31))
    dane = _dane(pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),), nabywca_kod="DE", data=date(2027, 3, 10),
                 cena=Decimal("1000"))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.kwota_spoza_na_dzien"
    assert "do 2027-03-10" in str(blad.value)


def test_sprzedaz_po_wpisie_na_swoj_dzien_jest_krajowa(cfg_i_baza, zegar_2027):
    """Ten sam układ co wyżej, a wpis do 10.03 (41 000 zł) rozstrzyga: suma 42 000 zł mieści się w progu."""
    cfg, conn = cfg_i_baza
    _zapisz_kwote(conn, 2027, "41000.00", date(2027, 2, 28))
    _zapisz_kwote(conn, 2027, "41000.00", date(2027, 3, 10))
    _zapisz_kwote(conn, 2027, "41500.00", date(2027, 3, 31))
    dane = _dane(pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),), nabywca_kod="DE", data=date(2027, 3, 10),
                 cena=Decimal("1000"))
    # Pusta krotka: dostawa nie przesuwa żadnej faktury. Krajowość wynika z tego, że suma 42 000 zł nie przekracza progu
    # (`cel_zagraniczny` daje False), więc `przesuniete_faktury` nie dodaje numeru i odmowy progu nie ma.
    assert sprzedaz.sprawdz_sprzedaz(conn, dane) == ()


def test_usun_kwote_cofa_wpis_za_dzien(cfg_i_baza, zegar_2027):
    """Omyłkowy wpis cofa się usunięciem wpisu za ten dzień. Dziennik zostaje ze wszystkimi trzema zdarzeniami."""
    cfg, conn = cfg_i_baza
    _zapisz_kwote(conn, 2027, "41000.00", date(2027, 2, 28))
    _zapisz_kwote(conn, 2027, "41500.00", date(2027, 3, 31))
    uslugi_oss.usun_kwote_spoza_faktur(conn, kontekst=_kontekst(), rok=2027, do_dnia=date(2027, 3, 31))
    assert _wpisy_kwot(conn) == [(2027, "2027-02-28", "41000.00")]
    operacje = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'oss_kwota_spoza_faktur' ORDER BY rowid"
    ).fetchall()
    assert [o[0] for o in operacje] == [
        "oss_kwota_spoza_faktur_zapisana",
        "oss_kwota_spoza_faktur_zapisana",
        "oss_kwota_spoza_faktur_usunieta",
    ]


def test_usun_kwote_bez_wpisu_odmawia(cfg_i_baza, zegar_2027):
    cfg, conn = cfg_i_baza
    with pytest.raises(OssError) as blad:
        uslugi_oss.usun_kwote_spoza_faktur(conn, kontekst=_kontekst(), rok=2027, do_dnia=date(2027, 3, 31))
    assert blad.value.kod == "oss.kwota_spoza_faktur_brak"


def test_lista_kwot_obejmuje_rok_biezacy_i_poprzedni(cfg_i_baza, zegar_2027):
    """Stan (CLI, okno i strona) pokazuje wpisy za rok bieżący i poprzedni, żeby przed nadpisaniem było widać poprzednią
    kwotę i dzień, do którego obejmuje sprzedaż."""
    cfg, conn = cfg_i_baza
    _zapisz_kwote(conn, 2026, "40000.00", date(2026, 12, 31))
    _zapisz_kwote(conn, 2027, "41000.00", date(2027, 2, 28))
    _zapisz_kwote(conn, 2027, "41500.00", date(2027, 3, 31))
    wpisy = uslugi_oss.lista_kwot_spoza_faktur(conn, rok=2027)
    assert [(w.rok, w.do_dnia, w.kwota) for w in wpisy] == [
        (2026, date(2026, 12, 31), Decimal("40000.00")),
        (2027, date(2027, 2, 28), Decimal("41000.00")),
        (2027, date(2027, 3, 31), Decimal("41500.00")),
    ]
    tekst = polecenia.stan_oss(cfg, conn, na_dzien="2027-03-31", kontekst=_kontekst())
    assert "Kwota spoza faktur za 2026: 40000.00 zł do 2026-12-31" in tekst
    assert "Kwota spoza faktur za 2027: 41500.00 zł do 2027-03-31" in tekst


def test_zaliczka_w_oss_odmawia_przed_ksef(cfg_i_baza):
    """Zaliczka z pozycją OSS z stawką państwa to odmowa `oss.zaliczka`: wzór z art. 106f liczy polski VAT."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    pozycja = _pozycja("23", oss=OssPozycja("wsto", Decimal("19"), "DE: 19 %"))
    dane = _dane(pozycje=(pozycja,), nabywca_kod="DE", data=date(2027, 3, 15))
    dane = replace(
        dane,
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2027, 3, 15)),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.zaliczka"


def test_oznaczenie_oss_dla_nabywcy_z_polski_odmawia(cfg_i_baza):
    """Oznaczenie WSTO dotyczy wyłącznie konsumenta z innego państwa UE. Nabywca z Polski to odmowa."""
    cfg, conn = cfg_i_baza
    dane = _dane(
        pozycje=(_pozycja("23", oss=OssPozycja("wsto", Decimal("19"), "DE: 19 %")),),
        nabywca_kod="PL",
        data=date(2027, 3, 15),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.nabywca_nie_konsument"


def test_stawka_panstwa_bez_zrodla_odmawia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    dane = _dane(
        pozycje=(_pozycja("np I", oss=OssPozycja("wsto", Decimal("19"))),), nabywca_kod="DE", data=date(2027, 3, 15)
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.brak_zrodla_stawki"


def test_stawka_panstwa_przy_poza_oss_odmawia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    dane = _dane(
        pozycje=(_pozycja("np I", oss=OssPozycja("poza_oss", Decimal("19"), "DE: 19 %")),),
        nabywca_kod="DE",
        data=date(2027, 3, 15),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.stawka_przy_poza_oss"


def test_waluta_spoza_pln_i_eur_odmawia_przed_progiem(cfg_i_baza):
    """Próg liczy się w złotych albo euro. Faktura w USD bez przelicznika to odmowa `oss.waluta`, a nie zgadywanie."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    dane = _dane(
        pozycje=(_pozycja("np I", oss=OssPozycja("wsto", Decimal("19"), "DE: 19 %")),),
        nabywca_kod="DE",
        data=date(2027, 3, 15),
        waluta="USD",
        kurs=Decimal("4.00"),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "oss.waluta"


# --- status faktury w deklaracji i w progu -----------------------------------------------------


def test_robocza_i_odrzucona_nie_wchodza_do_deklaracji_ani_progu(cfg_i_baza):
    """Szkic (`robocza`) i odrzucona faktura nie są sprzedażą (`STATUSY_WYSTAWIONE`): nie idą do VIU-DO ani do
    sumy progowej. Liczy się tylko przyjęta faktura 8 500 zł: 8 500,00 zł / 4,25 = 2 000,00 EUR, VAT 380,00 EUR."""
    cfg, conn = cfg_i_baza
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2027, 3, 31), kurs_pln=Decimal("4.25"), zrodlo="test"
    )
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    _sprzedaz(conn, 1, data="2027-02-10", netto="8500.00")
    _sprzedaz(conn, 2, data="2027-02-11", netto="30000.00", status="robocza")
    _sprzedaz(conn, 3, data="2027-02-12", netto="30000.00", status="odrzucona")
    dekl = uslugi_oss.deklaracja(conn, 2027, 1)
    assert [(w.kraj, w.stawka, w.netto_eur, w.vat_eur) for w in dekl.wiersze] == [
        ("DE", Decimal("19"), Decimal("2000.00"), Decimal("380.00"))
    ]
    assert uslugi_oss.stan(conn, date(2027, 3, 15)).suma_biezacy_rok == Decimal("8500.00")


def test_prog_z_poprzedniego_roku_liczy_tylko_wystawione_faktury(cfg_i_baza):
    """Szkic i odrzucona z 2026 r. (po 30 000 zł) nie podnoszą sumy: 0 zł. Przyjęta sprzedaż 10 000 EUR po 4,30
    (43 000 zł) przekracza próg i czyni dostawy 2027 zagranicznymi, więc stawka państwa jest wymagana."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2026-06-10", netto="30000.00", status="robocza")
    _sprzedaz(conn, 2, data="2026-07-10", netto="30000.00", status="odrzucona")
    assert uslugi_oss.stan(conn, date(2027, 3, 15)).suma_poprzedni_rok == Decimal("0")
    _sprzedaz(conn, 3, data="2026-08-10", netto="10000.00", waluta="EUR", kurs_nbp="4.30")
    assert uslugi_oss.stan(conn, date(2027, 3, 15)).suma_poprzedni_rok == Decimal("43000.00")
    dostawa = _dane(pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),), nabywca_kod="DE", data=date(2027, 3, 15))
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dostawa)
    assert blad.value.kod == "oss.brak_stawki_panstwa"


def test_prog_rowny_42000_nie_przekracza_a_grosz_ponad_tak(cfg_i_baza):
    """Przekroczenie to suma powyżej 42 000 zł: równo 42 000,00 zł z poprzedniego roku zostawia dostawę krajową,
    a 0,01 zł więcej (42 000,01 zł) czyni dostawy roku zagranicznymi."""
    cfg, conn = cfg_i_baza
    _sprzedaz(conn, 1, data="2026-06-10", netto="42000.00")
    dostawa = _dane(pozycje=(_pozycja("np I", oss=OssPozycja("wsto")),), nabywca_kod="DE", data=date(2027, 3, 15))
    sprzedaz.sprawdz_sprzedaz(conn, dostawa)  # bez stawki przechodzi: sprzedaż krajowa
    _sprzedaz(conn, 2, data="2026-07-10", netto="0.01")
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dostawa)
    assert blad.value.kod == "oss.brak_stawki_panstwa"


def test_deklaracja_zaokragla_raz_na_grupe_panstwo_stawka(cfg_i_baza):
    """Dwie faktury DE 19 % po 1 000,00 zł przy kursie 4,25: po 235,294117... EUR każda. Grupa ma netto
    470,588235... EUR, czyli 470,59, i VAT 89,411764... EUR, czyli 89,41. Zaokrąglenie na pozycję dałoby
    netto 470,58 i VAT 89,42 (2 x 44,71). Oczekiwane wyłącznie z ręcznego rachunku."""
    cfg, conn = cfg_i_baza
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2027, 3, 31), kurs_pln=Decimal("4.25"), zrodlo="test"
    )
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    _sprzedaz(conn, 1, data="2027-02-10", netto="1000.00")
    _sprzedaz(conn, 2, data="2027-03-05", netto="1000.00")
    dekl = uslugi_oss.deklaracja(conn, 2027, 1)
    assert [(w.kraj, w.stawka, w.netto_eur, w.vat_eur) for w in dekl.wiersze] == [
        ("DE", Decimal("19"), Decimal("470.59"), Decimal("89.41"))
    ]
    assert dekl.vat_ogolem == Decimal("89.41")


def _sprzedaz_z_wierszem(conn, *, data: str = "2027-02-10") -> int:
    """Faktura WSTO do DE na 1000,00 zł z wierszem rejestru VAT, zapisanym jak przy wystawieniu. GTU i TP są zapisane
    (puste i nie), bo przeliczenie wiersza nie zgaduje oznaczeń, których nie ma na fakturze."""
    faktura_id = _sprzedaz(conn, 1, data=data, netto="1000.00", kod="DE", stawka_panstwa="19", zrodlo="DE: 19 %")
    conn.execute("UPDATE faktura_sprzedazy SET gtu = '', tp = 0 WHERE id = ?", (faktura_id,))
    rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
    return faktura_id


def test_korekta_zakonczenia_bez_zamknietego_okresu_przelicza_wiersz_do_k_11(cfg_i_baza):
    """Rejestracja od 1.01.2027, sprzedaż 10.02.2027 w procedurze (K_11 puste). Zakończenie 1.02.2027 wypycha ją
    z procedury: wiersz zasila się od nowa jako `np I`, czyli K_11 = 1000,00 zł, bez flagi OSS. Okres nie był złożony."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz_z_wierszem(conn)
    assert _wiersz_rejestru(conn, faktura_id)[4] == 1
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 2, 1))
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert Decimal(k_11) == Decimal("1000.00")
    assert oss == 0


def test_korekta_zmieniajaca_procedure_w_zlozonym_viu_do_odmawia_z_lista(cfg_i_baza):
    """VIU-DO za I kwartał już złożono. Zakończenie 1.02.2027 wypycha sprzedaż z 10.02.2027 z procedury, więc jej
    wiersz musiałby się zmienić w złożonym okresie. Program odmawia z listą: data zakończenia zostaje pusta."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz_z_wierszem(conn)
    uslugi_oss.zloz_deklaracje(
        conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 25)
    )
    with pytest.raises(OssError) as blad:
        uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 2, 1))
    assert blad.value.kod == "oss.wiersze_w_zamknietym_okresie"
    assert "FV/2027/1" in str(blad.value)
    assert conn.execute("SELECT data_zakonczenia FROM oss_rejestracja").fetchone()[0] is None
    assert _wiersz_rejestru(conn, faktura_id)[4] == 1


def test_jpk_za_jeden_miesiac_zasila_tylko_wiersze_tego_miesiaca(cfg_i_baza, monkeypatch):
    """Dziesięć wierszy OSS, po jednym w każdym miesiącu 2027 (od stycznia do października). JPK za samą styczeń
    sprawdza tylko wiersz stycznia: licznik zasilenia `_wynik_wiersza` idzie raz, a nie dziesięć razy. Przed poprawką
    każdy wiersz przechodził przez zasilenie, a wynik JPK był ten sam."""
    from eliczydlo.uslugi import jpk as uslugi_jpk

    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    for nr, miesiac in enumerate(range(1, 11), start=1):
        faktura_id = _sprzedaz(
            conn, nr, data=f"2027-{miesiac:02d}-10", netto="1000.00", kod="DE", stawka_panstwa="19", zrodlo="DE: 19 %"
        )
        conn.execute("UPDATE faktura_sprzedazy SET gtu = '', tp = 0 WHERE id = ?", (faktura_id,))
        rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)

    wywolania: list[str] = []
    oryginalny_wynik = uslugi_oss._wynik_wiersza

    def licznik(polaczenie, wiersz):
        wywolania.append(wiersz["okres"])
        return oryginalny_wynik(polaczenie, wiersz)

    monkeypatch.setattr(uslugi_oss, "_wynik_wiersza", licznik)
    uslugi_jpk._wymagaj_przeliczonych_wierszy_oss(conn, "2027-01", ("2027-01",))

    assert wywolania == ["2027-01"]


def test_stary_wiersz_bez_flagi_oss_przelicza_sie_do_procedury(cfg_i_baza):
    """Wiersz zapisany przed migracją 0343 ma `oss_procedura` = 0 i 1000,00 zł w K_11, choć sprzedaż idzie w procedurze.
    `oss przelicz-wiersze` zasila go od nowa: K_11 puste, flaga OSS 1, bez pominiętych (okres nie był złożony)."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz_z_wierszem(conn)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET oss_procedura = 0, k_11 = '1000.00' WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    przeliczone, pominiete = uslugi_oss.przelicz_wiersze(conn, kontekst=_kontekst())
    assert [zmiana.numer for zmiana in przeliczone] == ["FV/2027/1"]
    assert pominiete == ()
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert Decimal(k_11 or "0") == 0
    assert oss == 1


def test_viu_do_zamyka_wiersz_wedlug_daty_sprzedazy_a_nie_okresu_wiersza(cfg_i_baza):
    """Sprzedaż 31.03.2027 (I kwartał), a wiersz rejestru ma okres 2027-04 (II kwartał). VIU-DO za I kwartał złożono,
    za II nie. Zakończenie 31.03.2027 wypycha sprzedaż z procedury, więc wiersz zmieniłby się w złożonym VIU-DO: korekta odmawia
    z listą i powodem VIU-DO. Kwartał z okresu wiersza dałby otwarty II kwartał i zmiana by przeszła."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz_z_wierszem(conn, data="2027-03-31")
    conn.execute("UPDATE rejestr_vat_sprzedaz SET okres = '2027-04' WHERE faktura_sprzedazy_id = ?", (faktura_id,))
    uslugi_oss.zloz_deklaracje(
        conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 25)
    )
    with pytest.raises(OssError) as blad:
        uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 3, 31))
    assert blad.value.kod == "oss.wiersze_w_zamknietym_okresie"
    assert "FV/2027/1" in str(blad.value)
    assert "VIU-DO" in str(blad.value)
    assert conn.execute("SELECT data_zakonczenia FROM oss_rejestracja").fetchone()[0] is None


def test_stary_wiersz_przelicza_sie_po_zlozonym_viu_do_gdy_jpk_niezlozony(cfg_i_baza):
    """Stary wiersz sprzed migracji 0343 (K_11 = 1000,00 zł, flaga OSS 0), VIU-DO za I kwartał złożono, JPK za luty 2027
    nie. VIU-DO liczy się z faktur i nie zależy od wiersza, więc przeliczenie wiersza go nie blokuje: zasila się od nowa
    (K_11 puste, flaga OSS 1) i nie trafia na listę pominiętych."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz_z_wierszem(conn)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET oss_procedura = 0, k_11 = '1000.00' WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    uslugi_oss.zloz_deklaracje(
        conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 25)
    )
    przeliczone, pominiete = uslugi_oss.przelicz_wiersze(conn, kontekst=_kontekst())
    assert [zmiana.numer for zmiana in przeliczone] == ["FV/2027/1"]
    assert pominiete == ()
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert Decimal(k_11 or "0") == 0
    assert oss == 1


def test_stary_wiersz_w_zlozonym_jpk_zostaje_na_liscie(cfg_i_baza):
    """Ten sam stary wiersz, ale JPK za luty 2027 złożono. Przeliczenie go nie rusza: zostaje z K_11 = 1000,00 zł
    i trafia na listę do korekty poza programem, z powodem złożonego JPK."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz_z_wierszem(conn)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET oss_procedura = 0, k_11 = '1000.00' WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    uslugi_zlozenia.odnotuj(
        conn, kontekst=_kontekst(), kanal="inny", rodzaj="JPK_V7M", okres="2027-02", zlozono="2027-03-25"
    )
    przeliczone, pominiete = uslugi_oss.przelicz_wiersze(conn, kontekst=_kontekst())
    assert przeliczone == ()
    assert [zmiana.numer for zmiana in pominiete] == ["FV/2027/1"]
    assert "złożono już JPK" in pominiete[0].zamkniety
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert (Decimal(k_11), oss) == (Decimal("1000.00"), 0)


def test_zakonczenie_usuwa_sie_i_zostaje_w_dzienniku(cfg_i_baza):
    """Zakończenie 1.03.2027 usuwa się poleceniem `usun_zakonczenie`: identyfikacja znów trwa. Oba kroki w dzienniku,
    z datą zakończenia przed i po."""
    import json

    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 3, 1))
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), usun_zakonczenie=True)
    assert [tuple(w) for w in conn.execute("SELECT data_rejestracji, data_zakonczenia FROM oss_rejestracja").fetchall()] == [
        ("2026-12-01", None)
    ]
    przed, po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'oss_rejestracja_skorygowana' "
        "ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    assert json.loads(przed)["data_zakonczenia"] == "2027-03-01"
    assert json.loads(po)["data_zakonczenia"] is None


def test_ponowna_rejestracja_to_osobny_okres_z_przerwa(cfg_i_baza):
    """Po zakończeniu 1.03.2027 podatnik zarejestruje się od 1.06.2027. Sprzedaż z lutego idzie w procedurze z pierwszego
    okresu, z kwietnia (przerwa) poza nią, z lipca z drugiego. Odmowy: otwarty okres i start przed końcem poprzedniego."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 6, 1))
    assert blad.value.kod == "oss.juz_zarejestrowany"
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 3, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 2, 1))
    assert blad.value.kod == "oss.rejestracja_przed_zakonczeniem"
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 6, 1))
    assert sprzedaz.okresy(conn) == ((date(2026, 12, 1), date(2027, 3, 1)), (date(2027, 6, 1), None))
    assert sprzedaz.rejestracja_na(conn, date(2027, 2, 10)) == date(2026, 12, 1)
    assert sprzedaz.rejestracja_na(conn, date(2027, 4, 1)) is None
    assert sprzedaz.rejestracja_na(conn, date(2027, 7, 1)) == date(2027, 6, 1)


def test_viu_do_za_kwartal_po_zakonczeniu_odmawia_a_kwartal_z_czescia_przechodzi(cfg_i_baza):
    """Rejestracja 1.10.2026, zakończenie 1.01.2027. Kwartał od 1.01.2027 nie leży w okresie (VIU-DO odmowa), a IV
    kwartał 2026 leży w nim (przechodzi)."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 10, 1))
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 1, 1))
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje(
            conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 25)
        )
    assert blad.value.kod == "oss.kwartal_po_zakonczeniu"
    uslugi_oss.zloz_deklaracje(
        conn, kontekst=_kontekst(), rok=2026, kwartal=4, zlozono=date(2027, 1, 20), dzisiaj=date(2027, 1, 25)
    )
    assert [tuple(w) for w in conn.execute("SELECT okres FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchall()] == [("2026-12",)]


# --- przeliczenie po zmianie dat: faktura mieszana, stare wiersze, GTU, potwierdzenie ------------------------


def _faktura_mieszana(conn, nr: int, *, data: str, netto_oss: str, netto_kraj: str) -> int:
    """Faktura z dwiema pozycjami, obie 23 %: WSTO do DE w procedurze OSS (`netto_oss`) i krajowa poza OSS (`netto_kraj`)."""
    faktura_id = _sprzedaz(
        conn, nr, data=data, netto=netto_oss, stawka_vat="23", kod="DE", stawka_panstwa="19", zrodlo="DE: 19 %"
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy ("
        "faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, "
        "oss_rodzaj, oss_stawka_panstwa, oss_zrodlo_stawki) "
        "VALUES (?, 2, 'Usluga krajowa', '1', 'szt', ?, ?, '23', '0', ?, NULL, NULL, NULL)",
        (faktura_id, netto_kraj, netto_kraj, netto_kraj),
    )
    conn.commit()
    return faktura_id


def _k19_oss_procedura(conn, faktura_id: int) -> tuple[Decimal, Decimal, int]:
    k_19, oss_netto, oss = conn.execute(
        "SELECT k_19, oss_netto, oss_procedura FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()
    return Decimal(k_19 or "0"), Decimal(oss_netto), oss


def test_faktura_mieszana_przesuniecie_dat_w_obie_strony(cfg_i_baza):
    """Rejestracja od 1.01.2027. Faktura 10.02.2027: WSTO do DE 1000,00 zł w procedurze OSS plus krajowa 500,00 zł, obie
    23 %. W procedurze K_19 = 500,00 (krajowa), `oss_netto` = 1000,00, a proporcja art. 90 widzi 1000,00 w 2027 r.
    Rejestracja od 1.03.2027 wyjmuje fakturę z procedury: K_19 = 1500,00, `oss_netto` = 0. Cofnięcie na 1.01.2027 wraca
    do K_19 = 500,00 i `oss_netto` = 1000,00. Stara reguła porównywała tylko flagę `oss_procedura`, która przy fakturze
    mieszanej zawsze wynosi 0, więc żadna z tych zmian nie przeliczała wiersza."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _faktura_mieszana(conn, 1, data="2027-02-10", netto_oss="1000.00", netto_kraj="500.00")
    rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
    assert _k19_oss_procedura(conn, faktura_id) == (Decimal("500.00"), Decimal("1000.00"), 0)
    assert rejestr_vat.netto_oss_w_procedurze_pln(conn, 2027) == Decimal("1000.00")
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 3, 1))
    assert _k19_oss_procedura(conn, faktura_id) == (Decimal("1500.00"), Decimal("0"), 0)
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    assert _k19_oss_procedura(conn, faktura_id) == (Decimal("500.00"), Decimal("1000.00"), 0)


def test_stary_wiersz_w_zlozonym_okresie_nie_blokuje_pozniejszej_daty_zakonczenia(cfg_i_baza):
    """Stary wiersz sprzed migracji 0343: `oss_procedura` = 0 i K_11 = 1000,00 zł, choć sprzedaż 10.02.2027 idzie w
    procedurze. VIU-DO za I kwartał złożono. Zakończenie 1.06.2027 nie zmienia wyniku zasilenia tego wiersza (przed
    i po zmianie wychodzi to samo: w procedurze, K_11 puste), więc wiersz nie jest na liście i korekta przechodzi. Stara
    reguła odmawiała, bo sama flaga 0 różniła się od reguły."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz_z_wierszem(conn)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET oss_procedura = 0, k_11 = '1000.00' WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    uslugi_oss.zloz_deklaracje(
        conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 25)
    )
    wynik = uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 6, 1))
    assert wynik.przeliczone == () and wynik.zostawione == ()
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert (k_11, oss) == ("1000.00", 0)


def test_potwierdzona_zmiana_dat_zostawia_wiersz_zlozonego_okresu(cfg_i_baza):
    """Rejestracja od 1.01.2027, WSTO 1000,00 zł z 10.02.2027 zasilone w procedurze (K_11 puste, `oss_procedura` 1).
    VIU-DO za I kwartał złożono. Zakończenie 1.02.2027 wypchnęłoby sprzedaż z procedury (K_11 = 1000,00), a wiersz
    jest w złożonym okresie: bez potwierdzenia odmowa z kodem i bez zapisu daty. Z potwierdzeniem daty zapisują się,
    wiersz zostaje jak był (K_11 puste, `oss_procedura` 1), a wynik i dziennik wymieniają go jako zostawiony."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz_z_wierszem(conn)
    uslugi_oss.zloz_deklaracje(
        conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 25)
    )
    with pytest.raises(OssError) as blad:
        uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 2, 1))
    assert blad.value.kod == "oss.wiersze_w_zamknietym_okresie"
    assert conn.execute("SELECT data_zakonczenia FROM oss_rejestracja").fetchone()[0] is None
    wynik = uslugi_oss.korekta_rejestracji(
        conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 2, 1), potwierdz_zamkniete=True
    )
    assert wynik.przeliczone == ()
    assert [zmiana.numer for zmiana in wynik.zostawione] == ["FV/2027/1"]
    assert conn.execute("SELECT data_zakonczenia FROM oss_rejestracja").fetchone()[0] == "2027-02-01"
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert (k_11, oss) == (None, 1)
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_sprzedaz_zostawiona_zamknieta'"
    ).fetchone()[0]
    assert wpisy == 1


def test_wiersz_bez_gtu_i_tp_przelicza_sie_z_zapisanego_wiersza(cfg_i_baza):
    """Faktura sprzed migracji 0316: GTU i TP NULL na fakturze, wiersz rejestru bez oznaczeń. Rejestracja od 1.01.2027,
    sprzedaż 10.02.2027 w procedurze (`oss_procedura` 1). Zakończenie 1.02.2027 daje K_11 = 1000,00 i `oss_procedura` 0.
    Okres jest otwarty, więc wiersz przelicza się sam. Stara reguła brała GTU i TP tylko z faktury, nie znajdowała ich
    i odmawiała z powodem „brak zapisanych oznaczeń GTU i TP”."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2027, 1, 1))
    faktura_id = _sprzedaz(conn, 1, data="2027-02-10", netto="1000.00", kod="DE", stawka_panstwa="19", zrodlo="DE: 19 %")
    rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
    assert _wiersz_rejestru(conn, faktura_id)[4] == 1
    uslugi_oss.korekta_rejestracji(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 2, 1))
    k_10, k_11, k_13, k_19, oss, wsto_ee = _wiersz_rejestru(conn, faktura_id)
    assert (Decimal(k_11), oss) == (Decimal("1000.00"), 0)


def test_druga_zloz_deklaracja_za_ten_sam_kwartal_odmawia_i_zostawia_jeden_wpis(cfg_i_baza):
    """VIU-DO za I kwartał 2027 odnotowane dwa razy. Drugie odnotowanie to odmowa, a w rejestrze zostaje jeden wiersz.
    Na starym kodzie drugie odnotowanie przechodzi (DID NOT RAISE) i powstają dwa wiersze."""
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj(conn, kontekst=_kontekst(), data_rejestracji=date(2026, 12, 1))
    uslugi_oss.zloz_deklaracje(
        conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 25)
    )
    with pytest.raises(OssError, match="odrzucone") as blad:
        uslugi_oss.zloz_deklaracje(
            conn, kontekst=_kontekst(), rok=2027, kwartal=1, zlozono=date(2027, 4, 21), dzisiaj=date(2027, 4, 25)
        )
    assert blad.value.kod == "oss.viu_do_zlozona"
    assert conn.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 1
