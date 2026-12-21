"""Rachunek VAT: art. 108b (wniosek i termin postanowienia), art. 108c ust. 2 (udział MPP), art. 108d
(obniżenie za zapłatę z rachunku VAT przed terminem) i art. 108e (rachunek rozliczeniowy).

Liczby oczekiwane policzono ręcznie z przepisu, w komentarzach przy każdym teście. Test sprawdza
skutek: wiersz w bazie, pozycję skrzynki, komunikat odmowy, pole deklaracji."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk.podglad import PodgladJPK
from eliczydlo.podatki import rachunek_vat as pr
from eliczydlo.uslugi import rachunek_vat as ur
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat
from tests.test_jpk_v7m import _zapisz_config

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
    # 95 % z 1000 zł to 950 zł: równo spełnia, 949 zł nie.
    assert pr.spelnia_prog_udzialu_mpp(Decimal("1000"), Decimal("950"), date(2027, 1, 1)) is True
    assert pr.spelnia_prog_udzialu_mpp(Decimal("1000"), Decimal("949"), date(2027, 1, 1)) is False
    assert pr.spelnia_prog_udzialu_mpp(Decimal("0"), Decimal("0"), date(2027, 1, 1)) is None
    assert pr.udzial_mpp_procent(Decimal("1000"), Decimal("949")) == Decimal("94.90")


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
            cfg, conn, kontekst=kontekst, wniosek_id=wid, data_postanowienia="2027-03-02", wynik="odmowa",
        )


# --- zapłata z rachunku VAT (art. 108d) przez usługę ------------------------------------------


def _obnizenie(conn, cfg, kontekst, **zmiany) -> int:
    # Termin zapłaty za styczeń 2027 to 25.02.2027 (czwartek, art. 103 ust. 1 ustawy o VAT).
    parametry = dict(
        okres="2027-01",
        zobowiazanie="10000",
        data_zaplaty="2027-02-15",
        stopa_procent="5,75",
        zrodlo_stopy="stopa wpisana w teście, źródło: komunikat NBP z dnia wpisu",
    )
    parametry.update(zmiany)
    return ur.dodaj_obnizenie(cfg, conn, kontekst=kontekst, **parametry)


def test_zaplata_z_rachunku_vat_10_dni_przed_terminem_liczy_obnizenie(conn, cfg, kontekst):
    _obnizenie(conn, cfg, kontekst)
    [wpis] = ur.obnizenia(conn)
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
    assert ur.obnizenia(conn) == ()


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
    assert len(ur.obnizenia(conn)) == 1


def test_obnizenie_odmawia_miesiaca_spoza_zakresu(conn, cfg, kontekst):
    for okres in ("2027-13", "2027-00"):
        with pytest.raises(NieprawidloweDaneError, match="01-12"):
            _obnizenie(conn, cfg, kontekst, okres=okres)
    assert ur.obnizenia(conn) == ()


def test_obnizenie_odmawia_zaplaty_sprzed_poczatku_okresu(conn, cfg, kontekst):
    with pytest.raises(NieprawidloweDaneError, match="przed początkiem okresu"):
        _obnizenie(conn, cfg, kontekst, data_zaplaty="2026-02-15")
    assert ur.obnizenia(conn) == ()


def test_usuniecie_obnizenia_pozwala_wpisac_poprawiony(conn, cfg, kontekst):
    wid = _obnizenie(conn, cfg, kontekst, zobowiazanie="10000")
    ur.usun_obnizenie(cfg, conn, kontekst=kontekst, obnizenie_id=wid)
    assert ur.obnizenia(conn) == ()
    # 20 000 x 5,75 % x 10 / 360 = 31,94 zł, zaokrąglone do 32 zł.
    _obnizenie(conn, cfg, kontekst, zobowiazanie="20000")
    [wpis] = ur.obnizenia(conn)
    assert wpis.zobowiazanie == Decimal("20000")
    assert wpis.obnizenie == Decimal("32")


def test_naleznosc_po_obnizeniu_odejmuje_s_i_nie_schodzi_ponizej_zera(conn, cfg, kontekst):
    # 100 000 x 5,75 % x 11 / 360 = 175,69 zł -> 176 zł; 100 000 - 176 = 99 824 zł.
    _obnizenie(conn, cfg, kontekst, zobowiazanie="100000", data_zaplaty="2027-02-14")
    assert jpk_dane.nalezny_vat_po_obnizeniu(conn, "2027-01", Decimal("100000")) == Decimal("99824")
    assert jpk_dane.nalezny_vat_po_obnizeniu(conn, "2027-02", Decimal("100000")) == Decimal("100000")
    assert jpk_dane.nalezny_vat_po_obnizeniu(conn, "2027-01", Decimal("50")) == Decimal("0")


def test_kwartalnik_wpis_ma_koniec_kwartalu_i_termin_od_jego_konca(conn, cfg, kontekst):
    conn.execute("UPDATE profil_podatkowy SET czestotliwosc_jpk = 'kwartalna', metoda_kasowa = 0")
    conn.commit()
    # Za I kwartał wpisany jako 2027-01, zapłata 15.04.2027. Termin: 25.04.2027 to niedziela, więc 26.04.2027.
    # n = 11 dni (16.04-26.04). 10 000 x 5,75 % x 11 / 360 = 17,57 zł -> 18 zł.
    _obnizenie(conn, cfg, kontekst, okres="2027-01", zobowiazanie="10000", data_zaplaty="2027-04-15")
    [wpis] = ur.obnizenia(conn)
    assert wpis.okres == "2027-03"
    assert wpis.termin == date(2027, 4, 26)
    assert wpis.dni == 11
    assert wpis.obnizenie == Decimal("18")
    assert jpk_dane.zbierz_kwartal(conn, "2027-03").kwartal_dane.obnizenie_108d is True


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
        bfk=False,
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
            spelniony=None,
            nierozstrzygniete=(7,),
        )
    )
    assert "nie da się orzec" in tekst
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


def test_opis_udzialu_108c_bez_naliczonego_i_bez_danych_okresu():
    assert "bez podatku naliczonego" in ur.opis_udzialu_108c(_udzial("0", "0", None, None))
    assert "nie da się policzyć" in ur.opis_udzialu_108c(None)


def test_podglad_jpk_niesie_udzial_tylko_gdy_jest_zwrot_na_rachunek_vat():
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
    assert "Zwrot na rachunek VAT" not in zwykly.tekst()
    ze_zwrotem = PodgladJPK(
        **pusty,
        udzial_108c=ur.opis_udzialu_108c(_udzial("1000", "949", "94.90", False)),
    )
    assert any(w.startswith("Zwrot na rachunek VAT (art. 108c ust. 2)") for w in ze_zwrotem.tekst().splitlines())


def test_zwrot_na_rachunek_vat_ponizej_95_procent_daje_pozycje_skrzynki(conn, monkeypatch):
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia, zwrot_termin) "
        "VALUES ('2027-01', 'JPK_V7M_2027-01.xml', '0', '0', '1000', '0', '1000', '0', 'vat-25')"
    )
    conn.commit()
    monkeypatch.setattr(ur, "udzial_mpp_okresu", lambda _conn, _okres: _udzial("1000", "949", "94.90", False))
    zwrot = [
        p
        for p in skrzynka._pozycje_rachunku_vat(conn, date(2027, 1, 10))
        if p.identyfikator == "rachunek-vat-zwrot-108c:2027-01"
    ]
    assert len(zwrot) == 1
    assert "94,90 %" in zwrot[0].zdanie
    assert zwrot[0].waga == "Średni"

    monkeypatch.setattr(ur, "udzial_mpp_okresu", lambda _conn, _okres: _udzial("1000", "950", "95.00", True))
    assert not [
        p for p in skrzynka._pozycje_rachunku_vat(conn, date(2027, 1, 10))
        if p.identyfikator == "rachunek-vat-zwrot-108c:2027-01"
    ]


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


def test_cli_obnizenie_odmawia_zaplaty_po_terminie(sciezka, capsys):
    assert _cli(
        sciezka, "obnizenie-dodaj", "--okres", "2027-01", "--zobowiazanie", "10000",
        "--data-zaplaty", "2027-02-26", "--stopa-procent", "5,75",
        "--zrodlo-stopy", "test",
    ) == 1
    assert "przed terminem" in capsys.readouterr().out
