"""Rachunek VAT: art. 108b (wniosek i termin postanowienia), art. 108c ust. 2 (udział MPP), art. 108d
(obniżenie za zapłatę z rachunku VAT przed terminem) i art. 108e (rachunek rozliczeniowy).

Liczby oczekiwane policzono ręcznie z przepisu, w komentarzach przy każdym teście. Test sprawdza
skutek: wiersz w bazie, pozycję skrzynki, komunikat odmowy, pole deklaracji."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.__main__ import main
from eliczydlo.bank import rachunki as bank_rachunki
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7k, v7m
from eliczydlo.jpk.podglad import PodgladJPK
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rachunek_vat as pr
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ile_odlozyc as uslugi_ile_odlozyc
from eliczydlo.uslugi import nadplaty as uslugi_nadplaty
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import rachunek_vat as ur
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat
from tests.test_decyzje_organu import _nadplata_vat
from tests.test_jpk_v7m import _zapisz_config
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu

RACHUNEK_VAT = "PL61109010140000071219812874"
RACHUNEK_ROZLICZENIOWY = "PL27114020040000300201355387"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()


@pytest.fixture(autouse=True)
def dzis_marzec_2027(monkeypatch):
    """Wniosek i postanowienie nie mogą mieć daty z przyszłości. Testy tej części pracują w 2027 roku, więc
    ustawiają dzień zamiast zegara."""
    monkeypatch.setattr(ur, "_dzis", lambda: date(2027, 3, 1))


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {"kod_urzedu_skarbowego": "2213", "nip_pracodawcow": ["9999999999"]},
            "jpk": {"kwota_przychodu_2024": "1000"},
            "sciezki": {"baza_danych": "dane/k.db", "eksport": "dane/eksport", "biezace": "biezace"},
        },
    )


# --- art. 108d: wzór S = Z x r x n / 360 ------------------------------------------------------


def test_obnizenie_10000_zl_10_dni_przy_stopie_5_75_zaokraglone_do_zlotych():
    # 10 000 x 0,0575 x 10 / 360 = 15,972 zł; art. 108d ust. 2 i art. 63 § 1 OP: 16 zł.
    assert pr.obnizenie(Decimal("10000"), Decimal("5.75"), 10, date(2027, 1, 15)) == Decimal("16")


def test_obnizenie_zaokragla_w_dol_ponizej_piecdziesieciu_groszy():
    # 1000 x 0,05 x 17 / 360 = 2,361 zł: końcówka poniżej 50 gr idzie w dół, 2 zł.
    assert pr.obnizenie(Decimal("1000"), Decimal("5"), 17, date(2027, 1, 15)) == Decimal("2")


def test_dni_do_terminu_bez_dnia_obciazenia_z_terminem_wlacznie():
    # Obciążenie 5.01, termin 15.01: od 6.01 do 15.01 włącznie to 10 dni.
    assert pr.dni_do_terminu(date(2027, 1, 5), date(2027, 1, 15)) == 10


# --- art. 108b ust. 3: termin postanowienia 60 dni i art. 12 OP ----------------------------


def test_termin_postanowienia_to_60_dni_od_zlozenia_bez_dnia_zlozenia():
    # 15.01.2027 + 60 dni = 16.03.2027 (wtorek), bez przesunięcia.
    assert pr.termin_postanowienia(date(2027, 1, 15)) == date(2027, 3, 16)


def test_termin_postanowienia_przesuwa_sie_z_soboty_na_dzien_roboczy():
    # 12.01.2027 + 60 dni = 13.03.2027 (sobota); art. 12 § 5 OP: najbliższy dzień roboczy to 15.03.2027.
    assert pr.termin_postanowienia(date(2027, 1, 12)) == date(2027, 3, 15)


# --- art. 108c ust. 2: próg 95 % ----------------------------------------------------------------


def test_prog_95_procent_granica_i_brak_naliczonego():
    # 95 % z 1000 zł to 950 zł: równo spełnia, 949 zł nie (licznik pewny = licznik najwyższy).
    assert pr.ocen_prog_udzialu_mpp(Decimal("1000"), Decimal("950"), Decimal("950"), date(2027, 1, 1)) is True
    assert pr.ocen_prog_udzialu_mpp(Decimal("1000"), Decimal("949"), Decimal("949"), date(2027, 1, 1)) is False
    assert pr.ocen_prog_udzialu_mpp(Decimal("0"), Decimal("0"), Decimal("0"), date(2027, 1, 1)) is None
    assert pr.udzial_mpp_procent(Decimal("1000"), Decimal("949")) == Decimal("94.90")


def test_prog_95_procent_nie_da_sie_orzec_gdy_zaplata_bez_znacznika_moze_zmienic_wynik():
    # Dolnie 900 zł (90 %), górnie 1000 zł (100 %): od zapłaty bez znacznika zależy, po której stronie progu wyjdzie.
    assert pr.ocen_prog_udzialu_mpp(Decimal("1000"), Decimal("900"), Decimal("1000"), date(2027, 1, 1)) is None
    # Dolnie już 950 zł: spełniony bez względu na zapłaty bez znacznika.
    assert pr.ocen_prog_udzialu_mpp(Decimal("1000"), Decimal("950"), Decimal("1000"), date(2027, 1, 1)) is True
    # Górnie 900 zł: nie dojdzie do progu nawet przy wszystkich zapłatach bez znacznika jako MPP.
    assert pr.ocen_prog_udzialu_mpp(Decimal("1000"), Decimal("800"), Decimal("900"), date(2027, 1, 1)) is False


# --- rejestr wniosków (art. 108b) przez usługę ---------------------------------------------------


def _wniosek(conn, cfg, kontekst, *, kwota: str = "5000", data: str = "2027-01-15") -> int:
    return ur.dodaj_wniosek(
        cfg,
        conn,
        kontekst=kontekst,
        rachunek_vat=RACHUNEK_VAT,
        rachunek_docelowy=RACHUNEK_ROZLICZENIOWY,
        kwota=kwota,
        data_zlozenia=data,
    )


def test_wniosek_z_rachunkiem_vat_rownym_domyslnemu_albo_docelowemu_odmawia(conn, cfg, kontekst):
    """Pola zamienione miejscami: jako rachunek VAT podano domyślny rachunek własny firmy (ten, którym płaci i na
    który przyjmuje), a także ten sam numer w obu polach. Odmowa przed zapisem, zero wierszy. Przed zmianą wniosek
    się zapisywał, więc `pytest.raises` nie widział wyjątku."""
    bank_rachunki.wstaw_rachunek(
        conn,
        wlasciciel_typ="wlasny",
        wlasciciel_nip=NIP_TESTOWY,
        wlasciciel_nazwa="Testowa",
        iban=RACHUNEK_ROZLICZENIOWY,
        nazwa_banku="mBank",
        waluta="PLN",
        zrodlo="recznie",
        domyslny=True,
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as domyslny:
        ur.dodaj_wniosek(
            cfg,
            conn,
            kontekst=kontekst,
            rachunek_vat=RACHUNEK_ROZLICZENIOWY,
            rachunek_docelowy=RACHUNEK_VAT,
            kwota="5000",
            data_zlozenia="2027-01-15",
        )
    assert domyslny.value.kod == "rachunek_vat.rachunek"

    with pytest.raises(NieprawidloweDaneError) as ten_sam:
        ur.dodaj_wniosek(
            cfg,
            conn,
            kontekst=kontekst,
            rachunek_vat=RACHUNEK_VAT,
            rachunek_docelowy=RACHUNEK_VAT,
            kwota="5000",
            data_zlozenia="2027-01-15",
        )
    assert ten_sam.value.kod == "rachunek_vat.rachunek"
    assert conn.execute("SELECT COUNT(*) FROM wniosek_rachunek_vat").fetchone()[0] == 0


def test_usun_wniosek_po_terminie_zdejmuje_pozycje_i_wraca_konto_130(conn, cfg, kontekst):
    """Wniosek z 15.01.2027 bez postanowienia po terminie (60 dni, art. 108b ust. 3) to pozycja skrzynki. Usunięty
    (np. z błędnym rachunkiem) znika z listy, a rachunek wraca na konto 130, bo żaden wniosek go już nie wskazuje.
    Przed zmianą nie było `usun_wniosek`, więc test padłby na wywołaniu."""
    wniosek_id = _wniosek(conn, cfg, kontekst)
    assert len(ur.otwarte_wnioski(conn, date(2027, 4, 1))) == 1
    assert uslugi_ksiegi_dokumenty._konto_srodkow_wyciagu(conn, RACHUNEK_VAT) == "131"

    ur.usun_wniosek(cfg, conn, kontekst=kontekst, wniosek_id=wniosek_id)

    assert ur.otwarte_wnioski(conn, date(2027, 4, 1)) == ()
    assert uslugi_ksiegi_dokumenty._konto_srodkow_wyciagu(conn, RACHUNEK_VAT) == "130"


def test_usun_wniosek_ze_zgoda_wymaga_potwierdzenia_i_zapisuje_dane_przed(conn, cfg, kontekst):
    """Jedyny wniosek ze zgodą dla rachunku VAT: bez `potwierdzam_nie_rachunek_vat` odmowa przed zapisem, a wiersz
    zostaje. Z flagą wiersz znika, a dziennik niesie dawną treść w `dane_przed` (kwota 5000 zł z wniosku). Przed zmianą
    funkcja nie istniała, więc test padłby na wywołaniu."""
    wniosek_id = _wniosek(conn, cfg, kontekst)
    ur.zapisz_postanowienie(
        cfg,
        conn,
        kontekst=kontekst,
        wniosek_id=wniosek_id,
        data_postanowienia="2027-02-10",
        wynik="zgoda",
        kwota_przekazana="5000",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        ur.usun_wniosek(cfg, conn, kontekst=kontekst, wniosek_id=wniosek_id)
    assert blad.value.kod == "rachunek_vat.wniosek_ze_zgoda"
    assert conn.execute("SELECT COUNT(*) FROM wniosek_rachunek_vat").fetchone()[0] == 1

    ur.usun_wniosek(cfg, conn, kontekst=kontekst, wniosek_id=wniosek_id, potwierdzam_nie_rachunek_vat=True)

    assert conn.execute("SELECT COUNT(*) FROM wniosek_rachunek_vat").fetchone()[0] == 0
    (dane_przed,) = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'wniosek_rachunek_vat_usuniety'"
    ).fetchone()
    assert RACHUNEK_VAT in dane_przed
    assert "5000" in dane_przed


def test_wniosek_z_data_zlozenia_z_przyszlosci_jest_odmawiany(conn, cfg, kontekst):
    """Dziś to 01.03.2027 (`dzis_marzec_2027`), a wniosek ma datę 15.01.2028, czyli 10 miesięcy po dniu dzisiejszym.
    Odmowa to `rachunek_vat.data` przed zapisem: zero wierszy. Przed poprawką wniosek się zapisywał."""
    with pytest.raises(NieprawidloweDaneError, match="z przyszłości") as blad:
        _wniosek(conn, cfg, kontekst, data="2028-01-15")

    assert blad.value.kod == "rachunek_vat.data"
    assert ur.wnioski(conn) == ()


def test_postanowienie_z_data_z_przyszlosci_jest_odmawiane(conn, cfg, kontekst):
    """Postanowienie datowane 15.01.2028, przy dziś 01.03.2027: odmowa `rachunek_vat.data`, wniosek zostaje bez wyniku.
    Przed poprawką postanowienie się zapisywało."""
    wid = _wniosek(conn, cfg, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="z przyszłości") as blad:
        ur.zapisz_postanowienie(
            cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2028-01-15", wynik="odmowa",
        )

    assert blad.value.kod == "rachunek_vat.data"
    assert [w.wynik for w in ur.wnioski(conn)] == [None]


def test_wniosek_bez_postanowienia_jest_pozycja_skrzynki_od_dnia_terminu(conn, cfg, kontekst):
    wid = _wniosek(conn, cfg, kontekst)
    [wniosek] = ur.wnioski(conn)
    assert wniosek.termin == date(2027, 3, 16)

    assert ur.otwarte_wnioski(conn, date(2027, 3, 15)) == ()
    assert [w.id for w in ur.otwarte_wnioski(conn, date(2027, 3, 16))] == [wid]

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 3, 16))
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == f"rachunek-vat-postanowienie:{wid}")
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.termin == date(2027, 3, 16)
    assert "art. 108b ust. 3" in pozycja.zdanie


def test_postanowienie_zgoda_nie_moze_przekroczyc_wniosku(conn, cfg, kontekst):
    wid = _wniosek(conn, cfg, kontekst, kwota="5000")
    with pytest.raises(NieprawidloweDaneError, match="wniosek dotyczy"):
        ur.zapisz_postanowienie(
            cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-03-01",
            wynik="zgoda", kwota_przekazana="5001",
        )
    ur.zapisz_postanowienie(
        cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-03-01",
        wynik="zgoda", kwota_przekazana="4000",
    )
    [wniosek] = ur.wnioski(conn)
    assert wniosek.wynik == "zgoda"
    assert wniosek.kwota_przekazana == Decimal("4000")
    assert ur.otwarte_wnioski(conn, date(2027, 3, 16)) == ()


def test_odmowa_nie_ma_kwoty_i_drugie_postanowienie_jest_odmawiane(conn, cfg, kontekst):
    wid = _wniosek(conn, cfg, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="Odmowa nie ma kwoty"):
        ur.zapisz_postanowienie(
            cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-03-01",
            wynik="odmowa", kwota_przekazana="100",
        )
    ur.zapisz_postanowienie(
        cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-03-01", wynik="odmowa",
    )
    with pytest.raises(NieprawidloweDaneError, match="już postanowienie"):
        ur.zapisz_postanowienie(
            cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-03-01", wynik="odmowa",
        )


# --- zapłata z rachunku VAT (art. 108d) przez usługę ------------------------------------------


def _obnizenie(conn, cfg, kontekst, **zmiany) -> int:
    # Termin zapłaty za styczeń 2027 to 25.02.2027 (czwartek, art. 103 ust. 1 ustawy o VAT).
    parametry = dict(
        w_calosci_z_rachunku_vat=True,
        okres="2027-01",
        zobowiazanie="10000",
        data_zaplaty="2027-02-15",
        stopa_procent="5,75",
        zrodlo_stopy="stopa wpisana w teście, źródło: komunikat NBP z 11.02.2027 (dwa dni robocze przed zapłatą 15.02.2027)",
    )
    parametry.update(zmiany)
    return ur.dodaj_obnizenie(cfg, conn, kontekst=kontekst, **parametry)


def test_obnizenie_z_zobowiazania_innego_niz_p51_deklaracji_odmawia(conn, cfg, kontekst):
    # Deklaracja za 01.2027 ma P_51 = 10 000 zł. Z = 100 000 zł dałoby S = 100000 x 5,75 % x 20 / 360 = 319,44 zł,
    # czyli 319 zł (zapłata 05.02.2027, termin 25.02.2027, n = 20). Program odmawia i nic nie zapisuje. Gdy P_51 to 0,
    # każde Z jest odmową, bo w deklaracji nie ma czego obniżyć.
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2027-01', 'jpk.xml', '0', '0', '0', '10000', '0', '0')"
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError, match="P_51"):
        _obnizenie(conn, cfg, kontekst, zobowiazanie="100000", data_zaplaty="2027-02-05")
    assert ur.obnizenia(cfg, conn) == ()

    _obnizenie(conn, cfg, kontekst, zobowiazanie="10000", data_zaplaty="2027-02-15")
    assert [o.obnizenie for o in ur.obnizenia(cfg, conn)] == [Decimal("16")]

    conn.execute("DELETE FROM obnizenie_zobowiazania_vat")
    conn.execute("UPDATE jpk_v7m_deklaracja SET p_51_do_zaplaty = '0' WHERE okres = '2027-01'")
    conn.commit()
    with pytest.raises(NieprawidloweDaneError, match="P_51"):
        _obnizenie(conn, cfg, kontekst, zobowiazanie="10000", data_zaplaty="2027-02-15")


def test_zaplata_z_rachunku_vat_10_dni_przed_terminem_liczy_obnizenie(conn, cfg, kontekst):
    _obnizenie(conn, cfg, kontekst)
    [wpis] = ur.obnizenia(cfg, conn)
    assert wpis.termin == date(2027, 2, 25)
    assert wpis.dni == 10
    assert wpis.obnizenie == Decimal("16")
    assert wpis.stopa_procent == Decimal("5.75")


def test_zaplata_w_dniu_terminu_lub_po_nim_jest_odmawiana(conn, cfg, kontekst):
    with pytest.raises(NieprawidloweDaneError, match="przed terminem"):
        _obnizenie(conn, cfg, kontekst, data_zaplaty="2027-02-25")


def test_obnizenie_bez_zrodla_stopy_nie_zostaje_zapisane(conn, cfg, kontekst):
    with pytest.raises(NieprawidloweDaneError, match="źródło stopy"):
        _obnizenie(conn, cfg, kontekst, zrodlo_stopy="  ")
    assert ur.obnizenia(cfg, conn) == ()


def test_odmowa_bez_zrodla_stopy_podaje_date_jej_obowiazywania(conn, cfg, kontekst):
    # Zapłata 15.02.2027 to poniedziałek. Stopa ma obowiązywać na dwa dni robocze przed nią: piątek 12.02 to pierwszy
    # dzień wstecz, czwartek 11.02.2027 drugi. Odmowa podaje tę datę, żeby nie zgadywać dnia komunikatu NBP.
    with pytest.raises(NieprawidloweDaneError, match="11.02.2027"):
        _obnizenie(conn, cfg, kontekst, zrodlo_stopy="  ")
    assert ur.obnizenia(cfg, conn) == ()


def test_obnizenie_zaokraglone_do_zera_jest_odmawiane(conn, cfg, kontekst):
    # 100 x 0,01 x 1 / 360 = 0,0028 zł: po zaokrągleniu 0 zł, nie ma czego wpisywać.
    with pytest.raises(NieprawidloweDaneError, match="0 zł"):
        _obnizenie(conn, cfg, kontekst, zobowiazanie="100", stopa_procent="1", data_zaplaty="2027-02-14")


def test_obnizenie_zapisuje_sie_w_jpk_jako_p_67(conn, cfg, kontekst):
    _obnizenie(conn, cfg, kontekst)
    dane = jpk_dane.zbierz(conn, "2027-01")
    assert dane.obnizenie_108d is True
    assert jpk_dane.zbierz(conn, "2027-02").obnizenie_108d is False


def _tagi_z_p67(deklaracja) -> list[str]:
    return [el.text for el in deklaracja.iter() if el.tag.endswith("P_67")]


def test_p_67_stoi_w_pozycjach_deklaracji_tylko_przy_obnizeniu():
    from eliczydlo.jpk import v7m

    bez = jpk_dane.DaneOkresuJPK(okres="2027-01", sprzedaz=(), zakup=(), p_39_nadwyzka_z_poprzedniej=Decimal("0"))
    deklaracja = v7m.etree.Element("Deklaracja")
    v7m.pozycje_szczegolowe(deklaracja, bez)
    assert _tagi_z_p67(deklaracja) == []

    z_obnizeniem = jpk_dane.DaneOkresuJPK(
        okres="2027-01", sprzedaz=(), zakup=(), p_39_nadwyzka_z_poprzedniej=Decimal("0"), obnizenie_108d=True
    )
    deklaracja = v7m.etree.Element("Deklaracja")
    v7m.pozycje_szczegolowe(deklaracja, z_obnizeniem)
    assert _tagi_z_p67(deklaracja) == ["1"]


def test_obnizenie_odmawia_drugiego_wpisu_za_ten_sam_okres(conn, cfg, kontekst):
    _obnizenie(conn, cfg, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="już wpis"):
        _obnizenie(conn, cfg, kontekst, data_zaplaty="2027-02-15")
    assert len(ur.obnizenia(cfg, conn)) == 1


def test_obnizenie_odmawia_miesiaca_spoza_zakresu(conn, cfg, kontekst):
    for okres in ("2027-13", "2027-00"):
        with pytest.raises(NieprawidloweDaneError, match="01-12"):
            _obnizenie(conn, cfg, kontekst, okres=okres)
    assert ur.obnizenia(cfg, conn) == ()


def test_obnizenie_odmawia_zaplaty_sprzed_poczatku_okresu(conn, cfg, kontekst):
    with pytest.raises(NieprawidloweDaneError, match="przed początkiem okresu"):
        _obnizenie(conn, cfg, kontekst, data_zaplaty="2026-02-15")
    assert ur.obnizenia(cfg, conn) == ()


def _deklaracja_p51_10000(conn) -> None:
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2027-01', 'jpk.xml', '0', '0', '0', '10000', '0', '0')"
    )
    conn.commit()


def test_obnizenie_po_przyjetym_jpk_niesie_uwage_o_korekcie(conn, cfg, kontekst):
    """JPK za 01.2027 przyjęty przez urząd (złożenie 20.02.2027), P_51 deklaracji 10 000 zł. Obniżenie z Z = 10 000 zł
    zgodnym z P_51 zapisuje się (16 zł, jak wyżej), a wynik niesie zdanie o korekcie: ten JPK jest już u urzędu, więc P_67
    trafi do korekty deklaracji. Przed poprawką wynik to sam numer wpisu, bez żadnej uwagi.

    MUTACJA-DOWÓD: bez poprawki `dodaj_obnizenie` zwraca `int`, więc `.uwaga` nie istnieje i test pada na atrybucie."""
    _deklaracja_p51_10000(conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2027-01', '2027-02-20', 'przyjete', 'recznie')"
    )
    conn.commit()

    wynik = _obnizenie(conn, cfg, kontekst, zobowiazanie="10000", data_zaplaty="2027-02-15")

    assert wynik.uwaga.startswith("JPK za 2027-01 jest już przyjęty")
    assert "w korekcie deklaracji (P_67)" in wynik.uwaga
    assert [o.obnizenie for o in ur.obnizenia(cfg, conn)] == [Decimal("16")]


def test_obnizenie_bez_przyjetego_jpk_nie_ma_uwagi(conn, cfg, kontekst):
    """Ten sam wpis, ale JPK za 01.2027 nie jest w rejestrze złożeń: uwaga pusta, zapis bez zmian.
    Przed poprawką nie było uwagi ani w wyniku, ani w ogóle."""
    _deklaracja_p51_10000(conn)

    wynik = _obnizenie(conn, cfg, kontekst, zobowiazanie="10000", data_zaplaty="2027-02-15")

    assert wynik.uwaga == ""
    assert [o.obnizenie for o in ur.obnizenia(cfg, conn)] == [Decimal("16")]


def test_usuniecie_obnizenia_pozwala_wpisac_poprawiony(conn, cfg, kontekst):
    wid = _obnizenie(conn, cfg, kontekst, zobowiazanie="10000").id
    ur.usun_obnizenie(cfg, conn, kontekst=kontekst, obnizenie_id=wid)
    assert ur.obnizenia(cfg, conn) == ()
    # 20 000 x 5,75 % x 10 / 360 = 31,94 zł, zaokrąglone do 32 zł.
    _obnizenie(conn, cfg, kontekst, zobowiazanie="20000")
    [wpis] = ur.obnizenia(cfg, conn)
    assert wpis.zobowiazanie == Decimal("20000")
    assert wpis.obnizenie == Decimal("32")


def test_naleznosc_po_obnizeniu_odejmuje_s_i_nie_schodzi_ponizej_zera(conn, cfg, kontekst):
    # 100 000 x 5,75 % x 11 / 360 = 175,69 zł -> 176 zł; 100 000 - 176 = 99 824 zł.
    _obnizenie(conn, cfg, kontekst, zobowiazanie="100000", data_zaplaty="2027-02-14")
    assert jpk_dane.nalezny_vat_po_obnizeniu(conn, "2027-01", Decimal("100000")) == Decimal("99824")
    assert jpk_dane.nalezny_vat_po_obnizeniu(conn, "2027-02", Decimal("100000")) == Decimal("100000")
    # Z = 100 000 zł przy P_51 = 50 zł: wpis nie pasuje do bieżącego P_51, więc nie wolno go wziąć po cichu.
    with pytest.raises(NieprawidloweDaneError, match="do przeliczenia"):
        jpk_dane.nalezny_vat_po_obnizeniu(conn, "2027-01", Decimal("50"))


def test_kwartalnik_wpis_ma_koniec_kwartalu_i_termin_od_jego_konca(conn_czynny, cfg, kontekst):
    # Metoda kwartalna liczy się tylko z dni czynnych. Fixture `conn` ma profil niezarejestrowany, więc metody nie
    # da się ustalić i wpis szedł jak miesięczny (termin 25.02.2027); dlatego test jest na profilu czynnym.
    conn_czynny.execute("UPDATE profil_podatkowy SET czestotliwosc_jpk = 'kwartalna', metoda_kasowa = 0")
    conn_czynny.commit()
    # Za I kwartał wpisany jako 2027-01, zapłata 15.04.2027. Termin: 25.04.2027 to niedziela, więc 26.04.2027.
    # n = 11 dni (16.04-26.04). 10 000 x 5,75 % x 11 / 360 = 17,57 zł -> 18 zł.
    _obnizenie(conn_czynny, cfg, kontekst, okres="2027-01", zobowiazanie="10000", data_zaplaty="2027-04-15")
    [wpis] = ur.obnizenia(cfg, conn_czynny)
    assert wpis.okres == "2027-03"
    assert wpis.termin == date(2027, 4, 26)
    assert wpis.dni == 11
    assert wpis.obnizenie == Decimal("18")
    assert jpk_dane.zbierz_kwartal(conn_czynny, "2027-03").kwartal_dane.obnizenie_108d is True


def test_wniosek_sprzed_wejscia_art_108b_jest_odmawiany(conn, cfg, kontekst):
    with pytest.raises(NieprawidloweDaneError, match="przed wejściem"):
        _wniosek(conn, cfg, kontekst, data="2002-01-15")
    assert ur.wnioski(conn) == ()


def _zakup(faktura_id: int, k_41: Decimal) -> jpk_dane.WierszZakupu:
    return jpk_dane.WierszZakupu(
        lp=1,
        nr_dostawcy="1234567890",
        nazwa_dostawcy="Dostawca",
        dowod_zakupu="FZ/1",
        data_zakupu="2027-01-05",
        data_wplywu=None,
        nr_ksef=None,
        dokument_zakupu=None,
        imp=False,
        srodek_trwaly=False,
        kwoty={"k_41": k_41},
        kod_kraju_tin=None,
        faktura_zakupu_id=faktura_id,
    )


def _dane_z_zakupem(zakup, zaplacone=(), bez_znacznika=()) -> jpk_dane.DaneOkresuJPK:
    return jpk_dane.DaneOkresuJPK(
        okres="2027-01",
        sprzedaz=(),
        zakup=tuple(zakup),
        p_39_nadwyzka_z_poprzedniej=Decimal("0"),
        zaplacone_mpp=tuple(zaplacone),
        zakupy_bez_znacznika_mpp=tuple(bez_znacznika),
    )


def test_licznik_mpp_liczy_tylko_vat_zaplacony_w_mpp():
    # Faktura 12 300 zł, VAT 2 300 zł: 100 zł zapłacone w MPP, reszta zwykłym przelewem. Do licznika wchodzi
    # 100 / 2 300 = 1/23 VAT, czyli 100 zł, a nie całe 2 300 zł.
    czesc = _dane_z_zakupem(
        [_zakup(7, Decimal("2300"))],
        [jpk_dane.ZaplataMpp(7, Decimal("100"), Decimal("2300"))],
    )
    assert czesc.vat_naliczony_zaplacony_mpp == Decimal("100")
    # Cały VAT w MPP: wszystko wchodzi. Nadpłata MPP ponad VAT nie podnosi udziału ponad 100 %.
    cala = _dane_z_zakupem([_zakup(7, Decimal("2300"))], [jpk_dane.ZaplataMpp(7, Decimal("2300"), Decimal("2300"))])
    assert cala.vat_naliczony_zaplacony_mpp == Decimal("2300")
    nadplata = _dane_z_zakupem([_zakup(7, Decimal("2300"))], [jpk_dane.ZaplataMpp(7, Decimal("2500"), Decimal("2300"))])
    assert nadplata.vat_naliczony_zaplacony_mpp == Decimal("2300")
    # Faktura bez wpisu MPP nie wchodzi do licznika.
    assert _dane_z_zakupem([_zakup(8, Decimal("2300"))]).vat_naliczony_zaplacony_mpp == Decimal("0")


def test_zaplata_bez_znacznika_mpp_zostawia_prog_nierozstrzygniety():
    dane = _dane_z_zakupem([_zakup(7, Decimal("2300"))], bez_znacznika=(7,))
    assert dane.faktury_mpp_nierozstrzygniete == (7,)
    tekst = ur.opis_udzialu_108c(
        ur.UdzialMpp(
            okres="2027-01",
            naliczony=Decimal("2300"),
            z_mpp=Decimal("0"),
            procent=Decimal("0.00"),
            z_mpp_najwyzej=Decimal("2300"),
            spelniony=None,
            nierozstrzygniete=(7,),
        )
    )
    assert "Nie da się orzec" in tekst
    assert "od 0,00 % do 100,00 %" in tekst
    assert "nie spełniony" not in tekst


# --- art. 108e: rachunek rozliczeniowy przy towarach z załącznika nr 15 -----------------------


def test_brak_wlasnego_rachunku_daje_pozycje_przy_fakturze_z_zalacznikiem_15(conn, cfg, kontekst):
    cur = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, status) "
        "VALUES ('FV/2027/1', 2027, 1, '2027-01-04', 'robocza')"
    )
    faktura_id = cur.lastrowid
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
        "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15) "
        "VALUES (?, 1, 'Części', '1', 'szt', '1000.00', '1000.00', '23', '230.00', '1230.00', 1)",
        (faktura_id,),
    )
    conn.commit()
    assert ur.brak_wlasnego_rachunku(conn) is True

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 10))
    pozycje = [p for p in wynik.pozycje if p.identyfikator == f"rachunek-vat-108e:{faktura_id}"]
    assert len(pozycje) == 1
    assert pozycje[0].kategoria == "Do decyzji"
    assert "art. 108e" in pozycje[0].zdanie
    assert pozycje[0].cel_nawigacji == "Rachunki bankowe"

    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', ?, NULL, 'PLN', 'recznie', 1, 0)",
        (RACHUNEK_ROZLICZENIOWY,),
    )
    conn.commit()
    assert ur.brak_wlasnego_rachunku(conn) is False
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 10))
    assert not [p for p in wynik.pozycje if p.identyfikator == f"rachunek-vat-108e:{faktura_id}"]


def test_rachunek_bez_waluty_prosi_o_walute_zamiast_twierdzic_ze_brak(conn, cfg, kontekst):
    # Aktywny rachunek własny bez waluty (wiersz z migracji 0026): program nie zgaduje, że to PLN, więc komunikat
    # mówi, że trzeba uzupełnić walutę, a nie że rachunku nie ma.
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', ?, NULL, NULL, 'recznie', 1, 0)",
        (RACHUNEK_ROZLICZENIOWY,),
    )
    cur = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, status) "
        "VALUES ('FV/2027/2', 2027, 2, '2027-01-05', 'robocza')"
    )
    faktura_id = cur.lastrowid
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
        "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15) "
        "VALUES (?, 1, 'Części', '1', 'szt', '1000.00', '1000.00', '23', '230.00', '1230.00', 1)",
        (faktura_id,),
    )
    conn.commit()
    assert ur.brak_wlasnego_rachunku(conn) is True
    assert ur.wlasny_rachunek_bez_waluty(conn) is True

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 10))
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == f"rachunek-vat-108e:{faktura_id}")
    assert "uzupełnij walutę rachunku" in pozycja.zdanie
    assert "Podmiot nie ma" not in pozycja.zdanie


def test_drugi_zapis_postanowienia_po_sprawdzeniu_nie_nadpisuje_pierwszego(conn, cfg, kontekst, monkeypatch):
    # Okno i strona zapisują postanowienie do tego samego wniosku. Drugi zapis przechodzi wstępne sprawdzenie,
    # zanim pierwszy się zatwierdzi: tu symulowane przez zapis wykonany w chwili odczytu daty, czyli po sprawdzeniu.
    # Warunek `wynik IS NULL` w UPDATE odmawia, a pierwszy wynik zostaje.
    wid = _wniosek(conn, cfg, kontekst)
    oryginalna_data = ur._data

    def wyscig(tekst, pole):
        conn.execute(
            "UPDATE wniosek_rachunek_vat SET wynik = 'odmowa', data_postanowienia = '2027-03-01' WHERE id = ?",
            (wid,),
        )
        conn.commit()
        return oryginalna_data(tekst, pole)

    monkeypatch.setattr(ur, "_data", wyscig)
    with pytest.raises(NieprawidloweDaneError, match="ma już postanowienie"):
        ur.zapisz_postanowienie(
            cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-03-01",
            wynik="zgoda", kwota_przekazana="100",
        )
    [wniosek] = ur.wnioski(conn)
    assert wniosek.wynik == "odmowa"
    assert wniosek.kwota_przekazana is None


def test_wniosek_z_data_z_przyszlosci_przyjmuje_postanowienie_do_dzis(conn, cfg, kontekst, monkeypatch):
    """Wniosek złożony przed poprawką, z literówką w roku (złożenie 2028-01-15), nie ma dolnej granicy z datą złożenia,
    bo ta leży w przyszłości. Dziś jest 2027-03-01: postanowienie z 2027-02-28 przechodzi, a z 2027-03-02 odmawia się jako
    z przyszłości. Przed poprawką dolną granicą była data złożenia, więc 2027-02-28 padało na „wcześniejsze niż złożenie”."""
    monkeypatch.setattr(ur, "_dzis", lambda: date(2028, 2, 1))
    wid = _wniosek(conn, cfg, kontekst, data="2028-01-15")
    monkeypatch.setattr(ur, "_dzis", lambda: date(2027, 3, 1))

    with pytest.raises(NieprawidloweDaneError, match="z przyszłości"):
        ur.zapisz_postanowienie(
            cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-03-02", wynik="odmowa",
        )
    ur.zapisz_postanowienie(
        cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-02-28", wynik="odmowa",
    )
    [wniosek] = ur.wnioski(conn)
    assert wniosek.wynik == "odmowa"


def test_postanowienie_przed_zlozeniem_normalnego_wniosku_jest_odmawiane(conn, cfg, kontekst):
    """Wniosek złożony 2027-01-15, dziś 2027-03-01: data złożenia nadal jest dolną granicą. Postanowienie z 2027-01-14
    odmawia się jako wcześniejsze niż złożenie; z 2027-01-15 przechodzi. Ta granica działa bez zmian po poprawce."""
    wid = _wniosek(conn, cfg, kontekst)

    with pytest.raises(NieprawidloweDaneError, match="wcześniejsze niż złożenie"):
        ur.zapisz_postanowienie(
            cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-01-14", wynik="odmowa",
        )
    ur.zapisz_postanowienie(
        cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-01-15", wynik="odmowa",
    )
    [wniosek] = ur.wnioski(conn)
    assert wniosek.wynik == "odmowa"


def test_rachunek_w_walucie_obcej_nie_spelnia_art_108e(conn):
    # Art. 108e: rachunek rozliczeniowy prowadzony w walucie polskiej. Rachunek w EUR go nie zastępuje.
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', ?, NULL, 'EUR', 'recznie', 1, 0)",
        (RACHUNEK_ROZLICZENIOWY,),
    )
    conn.commit()
    assert ur.brak_wlasnego_rachunku(conn) is True


# --- art. 108c ust. 2: wynik progu 95 % przy zwrocie na rachunek VAT ------------------------


def _udzial(naliczony: str, z_mpp: str, procent: str | None, spelniony: bool | None) -> ur.UdzialMpp:
    return ur.UdzialMpp(
        okres="2027-01",
        naliczony=Decimal(naliczony),
        z_mpp=Decimal(z_mpp),
        z_mpp_najwyzej=Decimal(z_mpp),
        procent=None if procent is None else Decimal(procent),
        spelniony=spelniony,
    )


def test_opis_udzialu_108c_ponizej_progu_wylacza_56b_za_okres():
    # 949 zł z MPP przy 1000 zł naliczonego: 94,90 % < 95 %, więc wyłączenie z art. 56b OP nie działa.
    tekst = ur.opis_udzialu_108c(_udzial("1000", "949", "94.90", False))
    assert "94,90 %" in tekst
    assert "próg 95 % nie spełniony" in tekst
    assert "nie działa za ten okres" in tekst


def test_opis_udzialu_108c_na_granicy_95_procent_spelnia_prog():
    # 950 zł z MPP przy 1000 zł naliczonego: dokładnie 95,00 %, a art. 108c ust. 2 wymaga co najmniej 95 %.
    tekst = ur.opis_udzialu_108c(_udzial("1000", "950", "95.00", True))
    assert "95,00 %" in tekst
    assert "próg 95 % spełniony" in tekst
    assert "nie działa" not in tekst


def test_opis_udzialu_108c_spelniony_podaje_granice_ust_4_i_wzmianke_o_ust_3():
    # Ręcznie: 950 zł z MPP przy 1 000 zł naliczonego to 95 %, więc próg jest spełniony. Art. 108c ust. 4: zaległość
    # przekraczająca dwukrotność naliczonego, czyli 2 × 1 000 zł = 2 000 zł, nie ma wyłączenia. Ust. 3 wyłącza je, gdy
    # podatnik wiedział o wadliwości faktury.
    from eliczydlo.core.kwoty import formatuj_kwote

    tekst = ur.opis_udzialu_108c(_udzial("1000", "950", "95.00", True))
    assert f"do zaległości {formatuj_kwote(Decimal('2000'))} zł" in tekst
    assert "art. 108c ust. 4" in tekst
    assert "art. 108c ust. 3" in tekst


def test_opis_udzialu_108c_bez_naliczonego_i_bez_danych_okresu():
    assert "bez podatku naliczonego" in ur.opis_udzialu_108c(_udzial("0", "0", None, None))
    assert "nie da się policzyć" in ur.opis_udzialu_108c(None)


def test_podglad_jpk_niesie_udzial_tylko_gdy_jest_udzial():
    pusty = dict(
        naglowek=(),
        podmiot=(),
        deklaracja=(),
        sumy_kontrolne=(),
        sumy_k=(),
        liczba_wierszy_sprzedazy=0,
        liczba_wierszy_zakupow=0,
        liczba_fp=0,
        suma_netto_sprzedazy=Decimal("0"),
        suma_netto_zakupu=Decimal("0"),
        rozbieznosci=(),
    )
    zwykly = PodgladJPK(**pusty)
    assert "Udział zapłat MPP" not in zwykly.tekst()
    z_udzialem = PodgladJPK(
        **pusty,
        udzial_108c=ur.opis_udzialu_108c(_udzial("1000", "949", "94.90", False)),
    )
    assert any(
        w.startswith("Udział zapłat MPP (art. 108c ust. 2 ustawy o VAT)") for w in z_udzialem.tekst().splitlines()
    )


# --- art. 108c ust. 2 na bazie: udział z zakupów, zapłat i deklaracji, bez atrap ----------------


@pytest.fixture
def conn_czynny(tmp_path: Path):
    """Baza z profilem VAT czynnym (domyślny `oznacz_profil_vat`), bo progu nie liczy się bez VAT."""
    polaczenie = db.polacz(tmp_path / "vat.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zakup_z_platnoscia(conn, *, nr: int, vat: str, data: str, mpp: int | None) -> int:
    """Faktura zakupu netto 1000 zł z VAT `vat`, zapłacona przelewem z wyciągu. `mpp` to znacznik z
    wyciągu: 1 (MPP), 0 (zwykły przelew), None (bez oznaczenia). Wyciąg zapisuje wydatek ujemnie. Przelew MPP
    niesie podpole `/VAT/` z kwotą VAT, tak jak komunikat banku; bez niego zapłata nie rozstrzyga progu."""
    faktura = _dodaj_fakture_zakupu(
        conn,
        # NIP dostawcy z poprawną sumą kontrolną (inny niż firmy testowej) i pełny numer KSeF: XSD wymaga 12 znaków
        # szesnastkowych w dwóch blokach po 6 i 2 znaki kontrolne.
        nr_ksef=f"1234563218-20270104-{nr:06d}-{nr:06d}-A1",
        netto="1000.00",
        vat=vat,
        data=data,
        przyjecie_ksef=data,
    )
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    opis = f"Zapłata /VAT/{vat}" if mpp == 1 else "Zapłata"
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, faktura_zakupu_id, zaplata_mpp) VALUES (?, ?, ?, ?, 'test.csv', 'csv', ?, ?, ?)",
        (RACHUNEK_VAT, data, f"-{vat}", opis, f"hash-zakup-{nr}", faktura, mpp),
    )
    conn.commit()
    return faktura


def _zasiej_p39_zero(cfg, conn, kontekst, okres: str) -> None:
    """P_39 za `okres` wpisane przez człowieka jako 0. Firma działa od 2026 r., a deklaracji za poprzedni miesiąc
    (kwartał) w programie nie ma, więc program nie zgaduje nadwyżki i bez tego wpisu udziału ani zaległości VAT nie liczy."""
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, okres, "0", kontekst=kontekst)


def _zero_sprzedaz_2026(conn) -> None:
    """Ewidencja sprzedaży za 2026 r. z zerową sprzedażą. Działalność sprzed 2027 r. bez ewidencji za 2026 r.
    odmawia JPK_V7K (`maly_podatnik`), a zero bez wiersza nie jest pewne, więc potrzebny jest wiersz zerowy."""
    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-06-10", pozycje=(("23", "0.00", "0.00"),))
    rv.zasilanie_sprzedaz(conn, faktura)


def test_udzial_na_bazie_granica_95_procent(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Naliczony 1000 zł = 950 zł (MPP, znacznik 1) + 50 zł (zwykły przelew, znacznik 0). 950 zł to dokładnie
    # 95,00 %, a art. 108c ust. 2 wymaga co najmniej 95 %: próg spełniony.
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-01-04", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="50.00", data="2027-01-05", mpp=0)
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial is not None
    assert udzial.naliczony == Decimal("1000")
    assert udzial.z_mpp == Decimal("950")
    assert udzial.procent == Decimal("95.00")
    assert udzial.spelniony is True

    # 949 zł z 1000 zł: 94,90 %, próg nie spełniony.
    conn_czynny.execute(
        "UPDATE wyciag_pozycja SET kwota = '-949.00', opis = 'Zapłata /VAT/949.00' WHERE hash_pozycji = 'hash-zakup-1'"
    )
    conn_czynny.execute("UPDATE faktura_zakupu SET vat = '949.00' WHERE nr_ksef LIKE '%000001-A1'")
    conn_czynny.execute("UPDATE rejestr_vat_zakup SET k_43 = '949.00' WHERE faktura_zakupu_id = 1")
    conn_czynny.execute("UPDATE rejestr_vat_zakup SET k_43 = '51.00' WHERE faktura_zakupu_id = 2")
    conn_czynny.commit()
    niespelniony = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert niespelniony.z_mpp == Decimal("949")
    assert niespelniony.naliczony == Decimal("1000")
    assert niespelniony.procent == Decimal("94.90")
    assert niespelniony.spelniony is False


def test_ujemna_korekta_w_p48_nie_daje_orzeczenia_o_progu(conn_czynny, cfg, monkeypatch):
    # Faktury okresu: VAT 1000 zł, z tego 500 zł zapłacone w MPP, 500 zł zwykłym przelewem. Korekta K_46 o -500 zł
    # zmniejsza P_48 do 500 zł. Licznik 500 przez P_48 500 dałby 100 %, a udział z faktur okresu to 50 %: program
    # nie orzeka i nie podaje procentu. Dane okresu są fikcyjne, bo korekty K_46 mają własny generator.
    class _DaneOkresu:
        # P_39 znane (pusty powód): sprawdzany jest tylko próg z P_48 i korekty K_46.
        p_39_powod = ""
        p_48_podatek_naliczony = Decimal("500")
        k_46 = Decimal("-500")
        vat_naliczony_zaplacony_mpp = Decimal("500")
        vat_naliczony_zaplacony_mpp_najwyzej = Decimal("500")
        faktury_mpp_nierozstrzygniete = ()

    monkeypatch.setattr(jpk_dane, "zbierz", lambda *_args, **_kwargs: _DaneOkresu())
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")

    assert udzial is not None
    assert udzial.spelniony is None
    assert udzial.procent is None
    assert "nie orzeka" in ur.opis_udzialu_108c(udzial)


def test_zaplata_bez_znacznika_daje_nie_da_sie_orzec_tylko_gdy_moze_zmienic_wynik(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Naliczony 1000 zł: 900 zł oznaczone MPP, 100 zł bez znacznika. Dolnie 90 %, górnie 100 %: wynik zależy
    # od znacznika, więc program nie orzeka.
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="900.00", data="2027-01-04", mpp=1)
    bez_znacznika = _zakup_z_platnoscia(conn_czynny, nr=2, vat="100.00", data="2027-01-05", mpp=None)
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial is not None
    assert udzial.spelniony is None
    assert udzial.procent == Decimal("90.00")
    assert udzial.procent_najwyzej == Decimal("100.00")
    assert udzial.nierozstrzygniete == (bez_znacznika,)
    assert "od 90,00 % do 100,00 %" in ur.opis_udzialu_108c(udzial)



def test_zaplata_bez_znacznika_nie_psuje_progu_gdy_dolnie_juz_spelniony(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Naliczony 1000 zł: 950 zł oznaczone MPP, 50 zł bez znacznika. Dolnie 95,00 % już spełnia próg,
    # więc program podaje wynik mimo zapłaty bez znacznika (decyzja 4).
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-01-04", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="50.00", data="2027-01-05", mpp=None)
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial.spelniony is True
    assert udzial.nierozstrzygniete != ()


def test_zaplata_bez_znacznika_nie_moze_podniesc_udzialu_ponad_prog(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # 800 zł oznaczone MPP, 100 zł bez znacznika: najwyżej 900 zł (90 %), więc próg na pewno nie spełniony.
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="800.00", data="2027-01-04", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="100.00", data="2027-01-05", mpp=None)
    # Zwykły zakup 1000 zł VAT: naliczony 1900 zł, więc 900 zł to pod 50 %, nie tylko pod 95 %.
    _zakup_z_platnoscia(conn_czynny, nr=3, vat="1000.00", data="2027-01-06", mpp=0)
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial.naliczony == Decimal("1900")
    assert udzial.spelniony is False


def _deklaracja_v7m(conn, *, p_48: str, p_51: str = "0") -> None:
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2027-01', 'JPK_V7M_2027-01.xml', '0', '0', ?, ?, '0', '0')",
        (p_48, p_51),
    )
    conn.commit()
    conn.commit()


def test_mianownik_to_p48_deklaracji_gdy_zgadza_sie_z_danymi(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Naliczony 1000 zł = 950 zł (MPP) + 50 zł (zwykły przelew). Deklaracja za 2027-01 wykazuje P_48 = 1000 zł,
    # czyli tyle co dane: mianownik z deklaracji, licznik z tych samych faktur. 950 / 1000 = 95,00 %, próg spełniony.
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-01-04", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="50.00", data="2027-01-05", mpp=0)
    _deklaracja_v7m(conn_czynny, p_48="1000")
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial is not None
    assert udzial.naliczony == Decimal("1000")
    assert udzial.z_mpp == Decimal("950")
    assert udzial.procent == Decimal("95.00")
    assert udzial.spelniony is True
    assert udzial.p48_z_danych is None


def _xml_faktury_walutowej(*, vat_pln: str | None) -> str:
    """Minimalny XML FA(3) faktury w EUR z jedną stawką 23 %: VAT 230 EUR i, gdy podano, ten sam VAT w złotych
    (`P_14_1W`). `vat_pln` None: pola w złotych nie ma, więc program nie ma z czego wziąć VAT w złotych."""
    pln = "" if vat_pln is None else f"<P_14_1W>{vat_pln}</P_14_1W>"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/"><Fa>'
        f"<P_13_1>1000.00</P_13_1><P_14_1>230.00</P_14_1>{pln}<P_15>1230.00</P_15>"
        "</Fa></Faktura>"
    )


def _zakup_w_euro(conn, tmp_path: Path, *, nr: int, xml: str) -> int:
    """Faktura zakupu w EUR: netto 1000 EUR, VAT 230 EUR, pełne odliczenie. Rejestr zasilony złotymi z dekretu (kurs 4,00:
    netto 4000 zł, VAT 920 zł), a plik XML faktury niesie `xml`."""
    faktura = _dodaj_fakture_zakupu(
        conn,
        nr_ksef=f"1234563218-20270104-{nr:06d}-{nr:06d}-A1",
        netto="1000.00",
        vat="230.00",
        data="2027-01-04",
        przyjecie_ksef="2027-01-04",
    )
    plik = tmp_path / f"faktura-eur-{nr}.xml"
    plik.write_text(xml, encoding="utf-8")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR', sciezka_xml = ? WHERE id = ?", (str(plik), faktura))
    conn.commit()
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="pelne", kwoty_pln=(Decimal("4000.00"), Decimal("920.00"))
    )
    return faktura


def _wyciag_mpp(conn, faktura: int, *, hash_pozycji: str, opis: str, kwota: str, data: str = "2027-01-04") -> None:
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, faktura_zakupu_id, zaplata_mpp) VALUES (?, ?, ?, ?, 'test.csv', 'csv', ?, ?, 1)",
        (RACHUNEK_VAT, data, kwota, opis, hash_pozycji, faktura),
    )
    conn.commit()


def test_zaplata_mpp_faktury_w_euro_porownuje_vat_w_zlotych(conn_czynny, cfg, tmp_path, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Faktura w EUR: VAT 230 EUR, czyli 920 zł według XML (P_14_1W). Przelew MPP 4920 zł z /VAT/460,00 to połowa VAT
    # faktury: 460 / 920 = 50 %. Druga faktura w PLN, zwykły przelew, VAT 80 zł. Naliczony 920 + 80 = 1000 zł, z MPP
    # 460 zł: 46,00 %, próg niespełniony. Przed poprawką porównanie szło 460 zł z 230 (EUR): 100 % z 920 zł, czyli 92 %.
    faktura = _zakup_w_euro(conn_czynny, tmp_path, nr=1, xml=_xml_faktury_walutowej(vat_pln="920.00"))
    _wyciag_mpp(conn_czynny, faktura, hash_pozycji="hash-eur-1", opis="Zapłata /VAT/460,00", kwota="-4920.00")
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="80.00", data="2027-01-05", mpp=0)
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial is not None
    assert udzial.naliczony == Decimal("1000")
    assert udzial.z_mpp == Decimal("460")
    assert udzial.procent == Decimal("46.00")
    assert udzial.spelniony is False
    assert udzial.nierozstrzygniete == ()


def test_zaplata_mpp_faktury_w_euro_bez_vat_w_zlotych_nie_zgaduje_kursu(conn_czynny, cfg, tmp_path, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Faktura w EUR bez P_14_1W: program nie przelicza kursem (kurs dekretu nie jest kursem VAT z art. 31a). Zapłata MPP
    # nie ma więc z czym się porównać: dolna granica 0 zł, górna 920 zł (cały VAT z rejestru). 920 / 1000 = 92 % < 95 %,
    # więc „nie spełniony” jest pewny nawet przy górnej granicy, a faktura trafia do nierozstrzygniętych.
    faktura = _zakup_w_euro(conn_czynny, tmp_path, nr=1, xml=_xml_faktury_walutowej(vat_pln=None))
    _wyciag_mpp(conn_czynny, faktura, hash_pozycji="hash-eur-1", opis="Zapłata /VAT/460,00", kwota="-4920.00")
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="80.00", data="2027-01-05", mpp=0)
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial is not None
    assert udzial.naliczony == Decimal("1000")
    assert udzial.z_mpp == Decimal("0")
    assert udzial.z_mpp_najwyzej == Decimal("920")
    assert udzial.nierozstrzygniete == (faktura,)
    assert udzial.spelniony is False


def test_deklaracja_rozni_sie_od_danych_nie_daje_udzialu_w_zadnym_kierunku(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Kierunek 1: deklaracja wykazuje P_48 = 1200 zł, a dane dają 1000 zł (950 zł MPP). 950 / 1200 = 79,17 % byłoby
    # z innego zbioru niż licznik, więc program nie orzeka i podaje, co zrobić.
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-01-04", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="50.00", data="2027-01-05", mpp=0)
    _deklaracja_v7m(conn_czynny, p_48="1200")
    nizszy = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert nizszy.naliczony == Decimal("1200")
    assert nizszy.p48_z_danych == Decimal("1000")
    assert nizszy.procent is None
    assert nizszy.spelniony is None
    assert nizszy.procent_najwyzej is None
    assert "Udziału nie liczę" in ur.opis_udzialu_108c(nizszy)

    # Kierunek 2: deklaracja wykazała 1000 zł, a potem dopisano fakturę zakupu 100 zł zwykłym przelewem. Dane dają
    # 1100 zł, mianownik zostaje z deklaracji, więc licznik z dopisanej faktury nie może podnieść udziału.
    conn_czynny.execute("DELETE FROM jpk_v7m_deklaracja WHERE okres = '2027-01'")
    conn_czynny.commit()
    _deklaracja_v7m(conn_czynny, p_48="1000")
    _zakup_z_platnoscia(conn_czynny, nr=3, vat="100.00", data="2027-01-06", mpp=0)
    dopisana = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert dopisana.naliczony == Decimal("1000")
    assert dopisana.p48_z_danych == Decimal("1100")
    assert dopisana.spelniony is None
    assert dopisana.procent is None


def test_zaplata_czesciowa_liczy_vat_z_komunikatu_a_nie_kwote_przelewu(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Faktura z VAT 2300 zł. Rata 6150 zł w MPP z /VAT/1150,00 i druga rata 6150 zł zwykłym przelewem. Licznik to
    # VAT z komunikatu: 1150 zł, a nie 6150 zł brutto. 1150 / 2300 = 50,00 %, próg niespełniony (gdyby brutto
    # liczyło się jako VAT, wyszłoby 100 %).
    fid = _zakup_z_platnoscia(conn_czynny, nr=1, vat="2300.00", data="2027-01-04", mpp=1)
    conn_czynny.execute(
        "UPDATE wyciag_pozycja SET kwota = '-6150.00', opis = 'Zapłata /VAT/1150,00' WHERE hash_pozycji = 'hash-zakup-1'"
    )
    conn_czynny.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, faktura_zakupu_id, zaplata_mpp) VALUES (?, '2027-02-10', '-6150.00', 'Zapłata druga rata', "
        "'test.csv', 'csv', 'hash-zakup-1-druga', ?, 0)",
        (RACHUNEK_VAT, fid),
    )
    conn_czynny.commit()
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial is not None
    assert udzial.naliczony == Decimal("2300")
    assert udzial.z_mpp == Decimal("1150")
    assert udzial.z_mpp_najwyzej == Decimal("1150")
    assert udzial.procent == Decimal("50.00")
    assert udzial.spelniony is False


def test_zaplata_mpp_bez_kwoty_vat_w_opisie_nie_rozstrzyga_progu(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Naliczony 950 zł, zapłata oznaczona MPP, ale bez podpola /VAT/: nie wiadomo, ile VAT poszło w MPP. Dolna
    # granica to 0 zł (0 %), górna to cały VAT faktury (100 %), więc wynik zależy od kwoty: program nie orzeka.
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-01-04", mpp=1)
    conn_czynny.execute("UPDATE wyciag_pozycja SET opis = 'Zapłata' WHERE hash_pozycji = 'hash-zakup-1'")
    conn_czynny.commit()
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial is not None
    assert udzial.z_mpp == Decimal("0")
    assert udzial.z_mpp_najwyzej == Decimal("950")
    assert udzial.nierozstrzygniete == (1,)
    assert udzial.spelniony is None


def test_podglad_v7k_niesie_udzial_tylko_za_miesiac_z_deklaracja(conn_czynny, cfg):
    _zero_sprzedaz_2026(conn_czynny)
    # Kwartalnik: udział za I kwartał liczy się z kwartału. Luty: 950 zł MPP, marzec: 50 zł zwykłym przelewem,
    # razem 1000 zł naliczonego, 95,00 %, próg spełniony. Plik za marzec niesie deklarację i udział, za styczeń nie.
    conn_czynny.execute("UPDATE profil_podatkowy SET czestotliwosc_jpk = 'kwartalna', metoda_kasowa = 0")
    conn_czynny.commit()
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-02-10", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="50.00", data="2027-03-04", mpp=0)
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-01", Decimal("0"))
    v7k.generuj(conn_czynny, cfg, "2027-01", data_wytworzenia=datetime(2027, 4, 20, 8, 0, 0))
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-03", Decimal("0"))
    v7k.generuj(conn_czynny, cfg, "2027-03", data_wytworzenia=datetime(2027, 4, 20, 8, 0, 0))

    za_marzec = uslugi_jpk.podglad_v7k_wygenerowanego(cfg, conn_czynny, "2027-03")
    assert za_marzec.udzial_108c is not None
    assert "95,00 %" in za_marzec.udzial_108c
    assert "próg 95 % spełniony" in za_marzec.udzial_108c

    za_styczen = uslugi_jpk.podglad_v7k_wygenerowanego(cfg, conn_czynny, "2027-01")
    assert za_styczen.udzial_108c is None


def test_adapter_usuwa_wpis_obnizenia_z_bazy(conn, cfg, kontekst):
    _obnizenie(conn, cfg, kontekst)
    [wpis] = ur.obnizenia(cfg, conn)
    polecenia.usun_obnizenie_zobowiazania_vat(cfg, conn, obnizenie_id=wpis.id, kontekst=kontekst)
    assert ur.obnizenia(cfg, conn) == ()


def test_kwartalnik_udzial_liczy_sie_z_kwartalu_bez_zwrotu(conn_czynny, cfg, kontekst):
    # Kwartał liczy P_39 po kluczu jego ostatniego miesiąca, więc wpis zasiewa się za 2027-03.
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-03")
    # Kwartalnik: udział za I kwartał (okres 2027-01) liczy się z kwartału, bez zwrotu na rachunek VAT.
    # Zakupy z lutego i marca: 950 zł MPP + 50 zł zwykłym przelewem = 1000 zł naliczonego, 95,00 %.
    conn_czynny.execute("UPDATE profil_podatkowy SET czestotliwosc_jpk = 'kwartalna', metoda_kasowa = 0")
    conn_czynny.commit()
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-02-10", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="50.00", data="2027-03-04", mpp=0)
    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")
    assert udzial is not None
    assert udzial.okres == "2027-01"
    assert udzial.naliczony == Decimal("1000")
    assert udzial.procent == Decimal("95.00")
    assert udzial.spelniony is True


# --- metoda JPK nieznana u czynnego podatnika: program nie liczy jednego miesiąca po cichu ---------------------


def _utnij_profil(conn, *, do: str) -> None:
    """Profil kończy się w połowie okresu, a następnego nie ma: podatnik jest czynny, metoda okresu nieznana."""
    conn.execute("UPDATE profil_podatkowy SET obowiazuje_do = ?", (do,))
    conn.commit()


@pytest.mark.parametrize("zmiana_metody", [False, True], ids=["brak_profilu", "zmiana_od_kwartalu"])
def test_udzial_przy_nieznanej_metodzie_podaje_powod_zamiast_miesiaca(conn_czynny, cfg, kontekst, zmiana_metody):
    # Zakupy stycznia: 950 zł w MPP i 50 zł zwykłym przelewem. Sam styczeń dałby 95,00 % i próg spełniony, ale
    # kwartalnik liczy cały kwartał, więc bez metody udziału nie ma.
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-01-04", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="50.00", data="2027-01-05", mpp=0)
    _utnij_profil(conn_czynny, do="2027-01-15")
    if zmiana_metody:
        # Zmiana metody wchodzi tylko od pierwszego dnia kwartału (art. 99 ust. 3 ustawy o VAT), więc nowy profil
        # startuje 1.04.2027. Od 16.01 do 31.03 profilu nadal nie ma, więc metoda za styczeń 2027 jest nieznana.
        oznacz_profil_vat(conn_czynny, czestotliwosc_jpk="kwartalna", obowiazuje_od=date(2027, 4, 1))

    udzial = ur.udzial_mpp_okresu(cfg, conn_czynny, "2027-01")

    assert udzial is not None
    assert udzial.naliczony is None
    assert udzial.procent is None
    assert udzial.procent_najwyzej is None
    assert udzial.spelniony is None
    opis = ur.opis_udzialu_108c(udzial)
    assert "nie zna metody JPK za 2027-01" in opis
    assert "95,00" not in opis


def test_udzial_bez_dnia_czynnego_nie_dostaje_powodu_o_metodzie(conn, cfg, kontekst):
    # Profil „niezarejestrowany” przez cały okres: metody nie ma, bo nie ma JPK. Udział liczy się jak dotąd z miesiąca,
    # 950 / 1000 = 95,00 %, bez zdania o nieznanej metodzie.
    _zasiej_p39_zero(cfg, conn, kontekst, "2027-01")
    _zakup_z_platnoscia(conn, nr=1, vat="950.00", data="2027-01-04", mpp=1)
    _zakup_z_platnoscia(conn, nr=2, vat="50.00", data="2027-01-05", mpp=0)

    udzial = ur.udzial_mpp_okresu(cfg, conn, "2027-01")

    assert udzial is not None
    assert udzial.powod_braku is None
    assert udzial.naliczony == Decimal("1000")
    assert udzial.procent == Decimal("95.00")


def test_podglad_v7m_przy_nieznanej_metodzie_podaje_powod(conn_czynny, cfg):
    # Plik powstał przy metodzie miesięcznej, potem profil skrócono do 15.01.2027. Podgląd pliku działa i mówi, czego brakuje.
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-01-04", mpp=1)
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-01", Decimal("0"))
    v7m.generuj(conn_czynny, cfg, "2027-01", data_wytworzenia=datetime(2027, 2, 20, 8, 0, 0))
    _utnij_profil(conn_czynny, do="2027-01-15")

    podglad = uslugi_jpk.podglad_v7m_wygenerowanego(cfg, conn_czynny, "2027-01")

    assert podglad.udzial_108c is not None
    assert "nie zna metody JPK za 2027-01" in podglad.udzial_108c
    assert "nie zna metody JPK za 2027-01" in podglad.tekst()


def test_podglad_v7k_przy_nieznanej_metodzie_podaje_powod(conn_czynny, cfg):
    # Plik kwartału powstał przy metodzie kwartalnej, potem profil skrócono do 15.03.2027. Sam marzec (50 zł zwykłym
    # przelewem) dałby 0,00 %, a cały kwartał 95,00 %: bez metody nie wychodzi żadna z tych liczb.
    _zero_sprzedaz_2026(conn_czynny)
    conn_czynny.execute("UPDATE profil_podatkowy SET czestotliwosc_jpk = 'kwartalna', metoda_kasowa = 0")
    conn_czynny.commit()
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-02-10", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="50.00", data="2027-03-04", mpp=0)
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-03", Decimal("0"))
    v7k.generuj(conn_czynny, cfg, "2027-03", data_wytworzenia=datetime(2027, 4, 20, 8, 0, 0))
    _utnij_profil(conn_czynny, do="2027-03-15")

    podglad = uslugi_jpk.podglad_v7k_wygenerowanego(cfg, conn_czynny, "2027-03")

    assert podglad.udzial_108c is not None
    assert "nie zna metody JPK za 2027-03" in podglad.udzial_108c
    assert "0,00 %" not in podglad.udzial_108c


def test_skrzynka_znosi_udzial_bez_metody(conn_czynny, cfg, monkeypatch):
    # Okres zaległości podany wprost, bo przy nieznanej metodzie lista zaległości liczy go osobno. Skrzynka nie orzeka
    # o progu i nie przewraca się na braku kwoty.
    _utnij_profil(conn_czynny, do="2027-01-15")
    monkeypatch.setattr(skrzynka, "_okresy_vat_z_zaleglascia", lambda _cfg, _conn, _dzisiaj: ("2027-01",))

    pozycje = skrzynka._pozycje_rachunku_vat(cfg, conn_czynny, date(2027, 3, 10))

    assert not [p for p in pozycje if p.identyfikator == "rachunek-vat-108c:2027-01"]


def test_obnizenie_przy_nieznanej_metodzie_odmawia_bez_wpisu(conn_czynny, cfg, kontekst):
    # Z = 10 000 zł, zapłata 15.02.2027. Miesięcznie termin to 25.02.2027: 10 dni i S = 10000 x 5,75 % x 10 / 360 =
    # 15,97 zł, czyli 16 zł. Kwartalnie termin to 26.04.2027 (25.04 to niedziela): 70 dni i 111,81 zł, czyli 112 zł.
    # Bez metody nie wiadomo, która kwota jest dobra.
    _utnij_profil(conn_czynny, do="2027-01-15")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _obnizenie(conn_czynny, cfg, kontekst)

    assert blad.value.kod == "rachunek_vat.brak_metody_jpk"
    assert "nie zna metody JPK za 2027-01" in str(blad.value)
    assert conn_czynny.execute("SELECT COUNT(*) FROM obnizenie_zobowiazania_vat").fetchone()[0] == 0


def test_lista_obnizen_przy_nieznanej_metodzie_porownuje_tylko_z_deklaracja(conn_czynny, cfg, kontekst):
    # Wpis Z = 10 000 zł powstał przy metodzie miesięcznej, potem profil skrócono. P_51 z ewidencji nie liczy się wcale
    # (pusty styczeń dałby 0 zł i fałszywe „do przeliczenia”). Zapisana deklaracja z P_51 = 12 000 zł dalej mówi, że Z się
    # nie zgadza.
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    _obnizenie(conn_czynny, cfg, kontekst)
    _utnij_profil(conn_czynny, do="2027-01-15")

    [wpis] = ur.obnizenia(cfg, conn_czynny)
    assert wpis.p_51_deklaracji is None
    assert wpis.p_51_z_danych is None
    assert wpis.nieaktualne is False

    _deklaracja_v7m(conn_czynny, p_48="0", p_51="12000")
    [wpis] = ur.obnizenia(cfg, conn_czynny)
    assert wpis.p_51_niezgodny == Decimal("12000")
    assert wpis.nieaktualne is True


def test_obnizenie_kwartalnika_od_startu_w_srodku_miesiaca_idzie_na_koniec_kwartalu(conn_czynny, cfg, kontekst):
    # Działalność i profil kwartalny od 14.07.2026. Dni przed startem nie wymagają profilu, więc metoda lipca jest znana:
    # wpis za 2026-09, termin 26.10.2026 (25.10 to niedziela), zapłata 16.10.2026 to 10 dni i 16 zł.
    cfg.dane_surowe["dzialalnosc"]["data_rozpoczecia"] = date(2026, 7, 14)
    conn_czynny.execute(
        "UPDATE profil_podatkowy SET obowiazuje_od = '2026-07-14', czestotliwosc_jpk = 'kwartalna', metoda_kasowa = 0"
    )
    conn_czynny.commit()

    _obnizenie(conn_czynny, cfg, kontekst, okres="2026-07", data_zaplaty="2026-10-16")

    [wpis] = ur.obnizenia(cfg, conn_czynny)
    assert (wpis.okres, wpis.termin, wpis.dni) == ("2026-09", date(2026, 10, 26), 10)
    assert wpis.obnizenie == Decimal("16")


def test_pozycja_skrzynki_108c_tylko_za_okres_z_zaleglym_vat_bez_zwrotu(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Sprzedaż 2000 zł netto, VAT 460 zł; zakup 1000 zł netto, VAT 230 zł zapłacony zwykłym przelewem.
    # P_51 = 460 - 230 = 230 zł, termin wpłaty 25.02.2027. Brak jakiejkolwiek deklaracji zwrotu.
    sprzedaz = _dodaj_fakture_sprzedazy(
        conn_czynny, numer="FV/2027/1", data="2027-01-10", pozycje=(("23", "2000.00", "460.00"),)
    )
    rv.zasilanie_sprzedaz(conn_czynny, sprzedaz)
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="230.00", data="2027-01-04", mpp=0)

    przed_terminem = skrzynka._pozycje_rachunku_vat(cfg, conn_czynny, date(2027, 2, 20))
    assert not [p for p in przed_terminem if p.identyfikator == "rachunek-vat-108c:2027-01"]

    po_terminie = skrzynka._pozycje_rachunku_vat(cfg, conn_czynny, date(2027, 3, 10))
    pozycje = [p for p in po_terminie if p.identyfikator == "rachunek-vat-108c:2027-01"]
    assert len(pozycje) == 1
    assert "0,00 %" in pozycje[0].zdanie
    assert pozycje[0].waga == "Średni"
    assert not conn_czynny.execute("SELECT 1 FROM jpk_v7m_deklaracja").fetchall()


def test_pozycja_skrzynki_108c_niezgodna_deklaracja_nie_znika_po_cichu(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Zaległość jak w teście wyżej: VAT 460 - 230 = 230 zł za 2027-01. Deklaracja wykazuje P_48 = 230, a potem dopisano
    # zakup 100 zł zwykłym przelewem: dane dają 130 + 230 = 330 zł naliczonego, więc udziału nie ma. Pozycja zostaje.
    sprzedaz = _dodaj_fakture_sprzedazy(
        conn_czynny, numer="FV/2027/1", data="2027-01-10", pozycje=(("23", "2000.00", "460.00"),)
    )
    rv.zasilanie_sprzedaz(conn_czynny, sprzedaz)
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="230.00", data="2027-01-04", mpp=0)
    _deklaracja_v7m(conn_czynny, p_48="230")
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="100.00", data="2027-01-06", mpp=0)

    po_terminie = skrzynka._pozycje_rachunku_vat(cfg, conn_czynny, date(2027, 3, 10))
    pozycje = [p for p in po_terminie if p.identyfikator == "rachunek-vat-108c:2027-01"]
    assert len(pozycje) == 1
    assert "deklaracja nie zgadza się z danymi" in pozycje[0].tytul
    assert "330,00 zł" in pozycje[0].zdanie
    assert pozycje[0].waga == "Średni"


def test_pozycja_skrzynki_108c_nie_znika_po_roku(conn_czynny, cfg, kontekst):
    _zasiej_p39_zero(cfg, conn_czynny, kontekst, "2027-01")
    # Ta sama zaległość za 2027-01 z udziałem poniżej 95 %: dwa lata później (2029) nadal jest w Skrzynce.
    sprzedaz = _dodaj_fakture_sprzedazy(
        conn_czynny, numer="FV/2027/1", data="2027-01-10", pozycje=(("23", "2000.00", "460.00"),)
    )
    rv.zasilanie_sprzedaz(conn_czynny, sprzedaz)
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="230.00", data="2027-01-04", mpp=0)

    pozycje = [
        p for p in skrzynka._pozycje_rachunku_vat(cfg, conn_czynny, date(2029, 3, 10))
        if p.identyfikator == "rachunek-vat-108c:2027-01"
    ]
    assert len(pozycje) == 1
    assert "0,00 %" in pozycje[0].zdanie


def test_podglad_wygenerowanego_v7m_niesie_udzial_bez_zwrotu(conn_czynny, cfg):
    # Deklaracja za 2027-01 bez zwrotu: udział 95,00 % (950 z 1000 zł) idzie do podglądu pliku, a wynik progu
    # spełniony.
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="950.00", data="2027-01-04", mpp=1)
    _zakup_z_platnoscia(conn_czynny, nr=2, vat="50.00", data="2027-01-05", mpp=0)
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-01", Decimal("0"))
    v7m.generuj(conn_czynny, cfg, "2027-01", data_wytworzenia=datetime(2027, 2, 20, 8, 0, 0))

    podglad = uslugi_jpk.podglad_v7m_wygenerowanego(cfg, conn_czynny, "2027-01")
    assert podglad.udzial_108c is not None
    assert "95,00 %" in podglad.udzial_108c
    assert "próg 95 % spełniony" in podglad.udzial_108c
    assert "Udział zapłat MPP" in podglad.tekst()


# --- klient CLI: `podatki rachunek-vat` idzie przez te same usługi ----------------------------


@pytest.fixture
def sciezka(tmp_path):
    plik = _zapisz_config(tmp_path)
    polaczenie = db.polacz(core_config.wczytaj(sciezka_config=plik).sciezka("baza_danych"))
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    polaczenie.close()
    return plik


def _cli(sciezka, *argumenty: str) -> int:
    return main(["--config", str(sciezka), "podatki", "rachunek-vat", *argumenty])


def test_cli_wniosek_postanowienie_i_lista(sciezka, capsys):
    assert _cli(
        sciezka, "wniosek-dodaj", "--rachunek-vat", RACHUNEK_VAT, "--na-rachunek", RACHUNEK_ROZLICZENIOWY,
        "--kwota", "5000", "--data-zlozenia", "2027-01-15",
    ) == 0
    assert _cli(sciezka, "wniosek-postanowienie", "--id", "1", "--data", "2027-03-01", "--wynik", "zgoda",
                "--kwota", "4000") == 0
    assert _cli(sciezka, "wniosek-lista") == 0
    wyjscie = capsys.readouterr().out
    assert "Wniosek nr 1: 5000 zł" in wyjscie
    assert "przekazano 4000 zł" in wyjscie


def test_cli_wniosek_usun_zdejmuje_wniosek_z_listy(sciezka, capsys):
    """Wniosek bez postanowienia nie wymaga flagi potwierdzenia, więc `wniosek-usun --id 1` idzie do końca: zwraca 0,
    wypisuje numer, a lista jest pusta. Przed zmianą podpolecenia nie było, więc `_cli` kończył się błędem parsera."""
    assert _cli(
        sciezka, "wniosek-dodaj", "--rachunek-vat", RACHUNEK_VAT, "--na-rachunek", RACHUNEK_ROZLICZENIOWY,
        "--kwota", "5000", "--data-zlozenia", "2027-01-15",
    ) == 0
    assert _cli(sciezka, "wniosek-usun", "--id", "1") == 0
    assert "Usunięto wniosek nr 1." in capsys.readouterr().out
    assert _cli(sciezka, "wniosek-lista") == 0
    assert "Brak wniosków o przekazanie środków z rachunku VAT." in capsys.readouterr().out


def test_cli_obnizenie_lista_wypisuje_numer_wpisu_do_usuniecia(sciezka, capsys, monkeypatch):
    # `obnizenie-usun --id` bierze numer z tej listy. Wpis jest atrapą, bo test sprawdza wiersz wyjścia, nie wyliczenie S.
    from eliczydlo.uslugi import rachunek_vat as uslugi_rachunek_vat

    wpis = SimpleNamespace(
        id=7,
        okres="2027-01",
        zobowiazanie=Decimal("10000"),
        data_zaplaty=date(2027, 2, 15),
        termin=date(2027, 2, 25),
        dni=10,
        stopa_procent=Decimal("5.75"),
        zrodlo_stopy="test",
        obnizenie=Decimal("16.00"),
        nieaktualne=False,
        p_51_deklaracji=None,
    )
    monkeypatch.setattr(uslugi_rachunek_vat, "obnizenia", lambda _cfg, _conn: (wpis,))
    assert _cli(sciezka, "obnizenie-lista") == 0
    assert "Wpis nr 7: okres 2027-01" in capsys.readouterr().out


def test_cli_obnizenie_odmawia_zaplaty_po_terminie(sciezka, capsys):
    assert _cli(
        sciezka, "obnizenie-dodaj", "--okres", "2027-01", "--zobowiazanie", "10000",
        "--data-zaplaty", "2027-02-26", "--stopa-procent", "5,75",
        "--zrodlo-stopy", "test", "--w-calosci-z-rachunku-vat",
    ) == 1
    assert "przed terminem" in capsys.readouterr().out


def test_obnizenie_bez_potwierdzenia_calej_zaplaty_z_rachunku_odmawia(conn, cfg, kontekst):
    # Podatnik płaci 10 000 zł VAT: 4 000 zł z rachunku VAT, 6 000 zł zwykłym przelewem. Gdyby wpisać Z = 10 000 bez
    # potwierdzenia, wyszłoby S = 10000 x 5,75 % x 10 / 360 = 15,97 zł, czyli 16 zł. Obniżenie przysługuje tylko przy
    # całej zapłacie z rachunku VAT, więc program odmawia i nic nie zapisuje.
    with pytest.raises(NieprawidloweDaneError, match="gdy całe zobowiązanie zapłacono"):
        _obnizenie(conn, cfg, kontekst, w_calosci_z_rachunku_vat=False)
    assert ur.obnizenia(cfg, conn) == ()


def test_zmiana_p51_po_korekcie_czyni_obnizenie_do_przeliczenia(conn, cfg, kontekst):
    # Deklaracja za 01.2027 ma P_51 = 10 000 zł, zapłata 15.02.2027 z Z = 10 000 zł daje S = 16 zł (15,97 zł).
    # Korekta zmienia P_51 na 12 000 zł. Należność nie może wyjść jako 12 000 - 16 = 11 984 zł po cichu.
    _deklaracja_v7m(conn, p_48="0", p_51="10000")
    _obnizenie(conn, cfg, kontekst)
    conn.execute("UPDATE jpk_v7m_deklaracja SET p_51_do_zaplaty = '12000' WHERE okres = '2027-01'")
    conn.commit()
    [wpis] = ur.obnizenia(cfg, conn)
    assert wpis.nieaktualne is True
    assert wpis.p_51_deklaracji == Decimal("12000")
    with pytest.raises(NieprawidloweDaneError, match="do przeliczenia"):
        jpk_dane.nalezny_vat_po_obnizeniu(conn, "2027-01", Decimal("12000"))


def test_dopisany_zakup_zmienia_p51_z_danych_i_czyni_obnizenie_do_przeliczenia(conn_czynny, cfg, kontekst):
    # Deklaracji za 01.2027 nie ma w bazie. Sprzedaż VAT 23 000 zł i zakup VAT 230 zł: P_51 = 22 770 zł, więc Z = 22 770 zł
    # jest aktualne. Dopisany zakup VAT 100 zł daje P_51 z danych 22 670 zł. Rejestr ma oznaczyć wpis jako do przeliczenia,
    # a należność ma odmówić, zanim policzy zaległość z różnicą.
    sprzedaz = _dodaj_fakture_sprzedazy(
        conn_czynny, numer="FV/2027/1", data="2027-01-10", pozycje=(("23", "100000.00", "23000.00"),)
    )
    rv.zasilanie_sprzedaz(conn_czynny, sprzedaz)
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="230.00", data="2027-01-04", mpp=0)
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-01", Decimal("0"))
    _obnizenie(conn_czynny, cfg, kontekst, zobowiazanie="22770")

    [wpis] = ur.obnizenia(cfg, conn_czynny)
    assert wpis.p_51_deklaracji is None
    assert wpis.p_51_z_danych == Decimal("22770")
    assert wpis.nieaktualne is False

    _zakup_z_platnoscia(conn_czynny, nr=2, vat="100.00", data="2027-01-05", mpp=0)
    [wpis] = ur.obnizenia(cfg, conn_czynny)
    assert wpis.p_51_z_danych == Decimal("22670")
    assert wpis.p_51_niezgodny == Decimal("22670")
    assert wpis.nieaktualne is True
    with pytest.raises(NieprawidloweDaneError, match="do przeliczenia"):
        jpk_dane.nalezny_vat_po_obnizeniu(conn_czynny, "2027-01", Decimal("22670"))


def test_obnizenie_zmniejsza_zaleglosc_i_zobowiazanie_do_zaplaty(conn_czynny, cfg, kontekst):
    # Sprzedaż 100 000 zł netto, VAT 23 000 zł; zakup 1000 zł netto, VAT 230 zł zapłacony przelewem: P_51 = 22 770 zł.
    # S = 22 770 x 5,75 % x 10 / 360 = 36,37 zł, czyli 36 zł (zapłata 15.02.2027, termin 25.02.2027, n = 10).
    # Do zapłaty za 01.2027 zostaje 22 770 - 36 = 22 734 zł: tyle wynosi zaległość po terminie i tyle płatności miesiąca.
    # Gdyby zaległość liczyła gołe P_51, wyszłoby 22 770 zł.
    sprzedaz = _dodaj_fakture_sprzedazy(
        conn_czynny, numer="FV/2027/1", data="2027-01-10", pozycje=(("23", "100000.00", "23000.00"),)
    )
    rv.zasilanie_sprzedaz(conn_czynny, sprzedaz)
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="230.00", data="2027-01-04", mpp=0)
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-01", Decimal("0"))
    _obnizenie(conn_czynny, cfg, kontekst, zobowiazanie="22770")

    (zaleglosc,) = [
        z
        for z in uslugi_zaleglosci.zaleglosci(cfg, conn_czynny, dzisiaj=date(2027, 3, 10)).pozycje
        if z.obowiazek == "VAT" and z.czego_brak == "wpłata"
    ]
    assert zaleglosc.okres == "2027-01"
    assert zaleglosc.brakuje == Decimal("22734")

    platnosci = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn_czynny, "2027-01", dzisiaj=date(2027, 3, 10))
    (vat,) = [p for p in platnosci.pozycje if p.rodzaj == wplaty.RODZAJ_VAT]
    assert vat.kwota == Decimal("22734")


def test_obnizenie_zmniejsza_nadplate_z_korekty(conn, cfg, kontekst):
    # Deklaracja po korekcie ma P_51 = 10 000 zł, wpłacono 10 000 zł. Obniżenie za zapłatę 15.02.2027 z Z = 10 000 zł
    # daje S = 16 zł (15,97 zł). Należność to 10 000 - 16 = 9 984 zł, więc nadpłata 10 000 - 9 984 = 16 zł.
    # Bez S nadpłaty nie byłoby wcale (10 000 - 10 000 = 0), więc kwota 16 zł dowodzi, że S wchodzi do należności.
    _nadplata_vat(
        conn, pierwotna="2027-01-25", korekta="2027-02-10", wplacono="10000", nalezne="10000", okres="2027-01"
    )
    _obnizenie(conn, cfg, kontekst, zobowiazanie="10000")

    (pozycja,) = uslugi_nadplaty.pozycje(conn)
    assert pozycja.okres == "2027-01"
    assert pozycja.kwota == Decimal("16")


def test_obnizenie_wchodzi_do_zestawienia_ile_odlozyc(conn_czynny, cfg, kontekst):
    # Ten sam scenariusz co wyżej: należny VAT za 2027 do marca to P_51 za styczeń po obniżeniu, czyli 22 734 zł.
    # Luty i marzec bez rejestrów to zero należnego.
    sprzedaz = _dodaj_fakture_sprzedazy(
        conn_czynny, numer="FV/2027/1", data="2027-01-10", pozycje=(("23", "100000.00", "23000.00"),)
    )
    rv.zasilanie_sprzedaz(conn_czynny, sprzedaz)
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="230.00", data="2027-01-04", mpp=0)
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-01", Decimal("0"))
    # Luty i marzec: deklaracji za poprzedni miesiąc w programie nie ma, więc P_39 wpisuje człowiek (zero).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn_czynny, "2027-02", "0", kontekst=kontekst)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn_czynny, "2027-03", "0", kontekst=kontekst)
    _obnizenie(conn_czynny, cfg, kontekst, zobowiazanie="22770")

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn_czynny, 2027, dzisiaj=date(2027, 3, 25))
    assert dane.wiersze[0].nalezne.kwota == Decimal("22734")


def test_pozycja_skrzynki_108c_nie_powstaje_przy_udziale_100_procent_i_zaleglym_vat(conn_czynny, cfg):
    # Sprzedaż 2000 zł netto, VAT 460 zł; zakup 1000 zł netto, VAT 230 zł zapłacony w MPP. Udział MPP 230 z 230 zł
    # naliczonego to 100,00 %, więc próg 95 % jest spełniony i pozycji nie ma. Zaległość 230 zł po terminie istnieje
    # (asercja niżej), więc brak pozycji wynika z progu, a nie z braku zaległości.
    sprzedaz = _dodaj_fakture_sprzedazy(
        conn_czynny, numer="FV/2027/1", data="2027-01-10", pozycje=(("23", "2000.00", "460.00"),)
    )
    rv.zasilanie_sprzedaz(conn_czynny, sprzedaz)
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="230.00", data="2027-01-04", mpp=1)
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-01", Decimal("0"))

    zalegle = [
        z
        for z in uslugi_zaleglosci.zaleglosci(cfg, conn_czynny, dzisiaj=date(2027, 3, 10)).pozycje
        if z.okres == "2027-01" and z.czego_brak == "wpłata"
    ]
    assert len(zalegle) == 1

    po_terminie = skrzynka._pozycje_rachunku_vat(cfg, conn_czynny, date(2027, 3, 10))
    assert not [p for p in po_terminie if p.identyfikator == "rachunek-vat-108c:2027-01"]


def test_pozycja_skrzynki_108c_nie_powstaje_gdy_vat_zaplacony_mimo_udzialu_0_procent(conn_czynny, cfg):
    # Sprzedaż 2000 zł netto, VAT 460 zł; zakup 1000 zł netto, VAT 230 zł zwykłym przelewem: udział MPP 0,00 %.
    # VAT za 01.2027 zapłacono jednak 230 zł 20.02.2027, przed terminem 25.02.2027. Zaległości nie ma, więc okres
    # nie wchodzi do skrzynki, mimo udziału poniżej 95 %.
    sprzedaz = _dodaj_fakture_sprzedazy(
        conn_czynny, numer="FV/2027/1", data="2027-01-10", pozycje=(("23", "2000.00", "460.00"),)
    )
    rv.zasilanie_sprzedaz(conn_czynny, sprzedaz)
    _zakup_z_platnoscia(conn_czynny, nr=1, vat="230.00", data="2027-01-04", mpp=0)
    _zapisz_nadwyzke_otwarcia_testu(conn_czynny, "2027-01", Decimal("0"))
    # Przed wpłatą 230 zł za 01.2027 jest zaległością. Bez tej asercji pusta lista skrzynki niczego by nie dowodziła.
    zalegle = [
        z
        for z in uslugi_zaleglosci.zaleglosci(cfg, conn_czynny, dzisiaj=date(2027, 3, 10)).pozycje
        if z.obowiazek == "VAT" and z.okres == "2027-01" and z.czego_brak == "wpłata"
    ]
    assert len(zalegle) == 1
    wplaty.zapisz(
        conn_czynny,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2027, 2, 20),
        okres="2027-01",
        kwota=Decimal("230"),
        uwagi=None,
        dokument_id=None,
        dekret_id=None,
        kpir_wpis_id=None,
    )

    po_terminie = skrzynka._pozycje_rachunku_vat(cfg, conn_czynny, date(2027, 3, 10))
    assert not [p for p in po_terminie if p.identyfikator == "rachunek-vat-108c:2027-01"]


# --- okres z zaległością, za który program nie orzeka o progu: pozycja z powodem, a nie ciche pominięcie ---


def _pozycje_bez_orzeczenia(monkeypatch, cfg, conn, udzial):
    monkeypatch.setattr(skrzynka, "_okresy_vat_z_zaleglascia", lambda _cfg, _conn, _dzisiaj: ("2027-01",))
    monkeypatch.setattr(ur, "udzial_mpp_okresu", lambda _cfg, _conn, _okres: udzial)
    return [
        p for p in skrzynka._pozycje_rachunku_vat(cfg, conn, date(2027, 3, 10))
        if p.identyfikator.startswith("rachunek-vat-108c")
    ]


def test_nieznana_metoda_jpk_daje_pozycje_z_powodem_i_droga_naprawy(monkeypatch, conn_czynny, cfg):
    """Czynny podatnik bez metody JPK za 2027-01: udział nie ma naliczonego ani procentu, a powód niesie silnik.
    Pozycja ma ten sam powód i tę samą drogę naprawy co odmowa zapisu obniżenia. Kwoty nie ma: program jej nie zna,
    a zero zł zamiast nieznanej byłoby zgadywaniem. Liczby: jeden okres, jedna pozycja.

    MUTACJA-DOWÓD: bez nowej gałęzi w `_pozycje_rachunku_vat` lista jest pusta i asercja długości czerwieni się."""
    powod = ur._powod_nieznanej_metody("2027-01")
    udzial = ur.UdzialMpp(
        okres="2027-01", naliczony=None, z_mpp=Decimal("0"), z_mpp_najwyzej=Decimal("0"),
        procent=None, spelniony=None, powod_braku=powod,
    )

    pozycje = _pozycje_bez_orzeczenia(monkeypatch, cfg, conn_czynny, udzial)

    assert len(pozycje) == 1
    (pozycja,) = pozycje
    assert pozycja.identyfikator == "rachunek-vat-108c-brak:2027-01"
    assert powod in pozycja.zdanie
    assert pozycja.naprawa == "Uzupełnij profil podatkowy, a w spółce kartotekę statusu VAT."
    assert "zł" not in pozycja.zdanie


def test_nieznana_nadwyzka_p39_daje_pozycje_z_poleceniem_z_powodu(monkeypatch, conn_czynny, cfg):
    """Brak P_39 za 2027-01 (nie ma deklaracji za grudzień w programie): pozycja niesie polecenie `jpk nadwyzka-otwarcia`
    z powodu, a nie kwotę. Droga naprawy to odesłanie do treści powodu, bo odmowa zapisu go nie zgłasza.

    MUTACJA-DOWÓD: bez nowej gałęzi pozycja nie powstaje i asercja `len == 1` czerwieni się."""
    powod = (
        "W programie nie ma deklaracji za 2026-12, więc nadwyżka do przeniesienia (P_39) za 2027-01 nie jest znana. "
        "Wpisz ją z deklaracji złożonej poza programem: jpk nadwyzka-otwarcia --okres 2027-01 --kwota KWOTA "
        "(0, gdy nie ma nadwyżki)."
    )
    udzial = ur.UdzialMpp(
        okres="2027-01", naliczony=None, z_mpp=Decimal("0"), z_mpp_najwyzej=Decimal("0"),
        procent=None, spelniony=None, powod_braku=powod,
    )

    pozycje = _pozycje_bez_orzeczenia(monkeypatch, cfg, conn_czynny, udzial)

    assert len(pozycje) == 1
    assert "jpk nadwyzka-otwarcia --okres 2027-01" in pozycje[0].zdanie
    assert pozycje[0].naprawa == "Usuń przyczynę podaną w powodzie, a próg program policzy sam."


def test_ujemne_korekty_k46_daja_pozycje_bez_zgadywanej_kwoty(monkeypatch, conn_czynny, cfg):
    """Naliczony jest znany (-50,00 zł), ale K_46 ujemne: mianownik nie jest podatkiem z faktur okresu, więc progu nie
    ma. Dotąd ta gałąź pomijała okres bez słowa (`procent` jest `None`). Pozycja nie pokazuje kwoty -50,00 zł.

    MUTACJA-DOWÓD: wrócenie warunku `if udzial.procent is None or ...: continue` bez nowej gałęzi gubi pozycję."""
    powod = (
        "w podatku naliczonym są ujemne korekty (K_46), więc mianownik nie jest podatkiem z faktur okresu. "
        "Program nie orzeka o progu 95 %; sprawdź korekty okresu."
    )
    udzial = ur.UdzialMpp(
        okres="2027-01", naliczony=Decimal("-50.00"), z_mpp=Decimal("0"), z_mpp_najwyzej=Decimal("0"),
        procent=None, spelniony=None, powod_braku=powod,
    )

    pozycje = _pozycje_bez_orzeczenia(monkeypatch, cfg, conn_czynny, udzial)

    assert len(pozycje) == 1
    assert powod in pozycje[0].zdanie
    assert "-50" not in pozycje[0].zdanie


def test_okres_z_orzeczeniem_o_progu_nie_daje_pozycji_z_powodem(monkeypatch, conn_czynny, cfg):
    """Udział 100 % z naliczonym 230,00 zł i spełnionym progiem: próg orzeczony, bez powodu braku, więc nowa gałąź
    nie daje pozycji. Liczby: 230 / 230 = 100 %, próg 95 % spełniony."""
    udzial = ur.UdzialMpp(
        okres="2027-01", naliczony=Decimal("230.00"), z_mpp=Decimal("230.00"), z_mpp_najwyzej=Decimal("230.00"),
        procent=Decimal("100"), spelniony=True, powod_braku=None,
    )

    assert _pozycje_bez_orzeczenia(monkeypatch, cfg, conn_czynny, udzial) == []


def test_wiersz_tylko_z_k44_nie_trafia_na_liste_nierozstrzygnietych_mpp():
    """Faktura zakupu obecna w okresie tylko jako wiersz korekty K_44 (bez K_41 i K_43) wnosi 0 zł do MPP, więc
    bez zapłaty z oznaczeniem MPP nie zwiększa licznika nierozstrzygniętych. Przed poprawką wiersz K_44 był na liście
    (licznik zawyżony), a wartość udziału i progu zostawała bez zmian."""
    wiersz_k44 = jpk_dane.WierszZakupu(
        lp=2,
        nr_dostawcy="1234567890",
        nazwa_dostawcy="Dostawca",
        dowod_zakupu="FZ/K44",
        data_zakupu="2027-01-05",
        data_wplywu=None,
        nr_ksef=None,
        dokument_zakupu=None,
        imp=False,
        srodek_trwaly=True,
        kwoty={"k_44": Decimal("69.00")},
        faktura_zakupu_id=9,
    )
    dane = _dane_z_zakupem([wiersz_k44], bez_znacznika=(9,))
    assert dane.faktury_mpp_nierozstrzygniete == ()
