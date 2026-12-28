"""Testy `uslugi.bank_miesiac`: jedna lista przelewów miesiąca dla okna, strony i CLI.

Kwoty liczone ręcznie: wpłata 1 230,00 zł na dwie faktury po 1 230,00 zł, zakup 430,00 zł, zakup 100,00 EUR, ZUS 314,96 zł.
Każdy test podaje, na jakiej asercji padłby kod sprzed zmiany.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.kpir import model as kpir_model
from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import bank_miesiac as bm
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje, _rachunek_wlasny
from tests.test_bank_roznice_kursowe import _faktura_zakupu_zagraniczna
from tests.test_bank_reguly import NRS_CYFRY, _pozycja, cfg  # noqa: F401  (fixture: JDG z rachunkiem ZUS)
from tests.test_bank_reszta_zero import _zaplata_gotowka_w_calosci
from tests.test_korekty_spolka import _korekta_do_615, _wstaw_pozycje_wyciagu, _wystaw_zal, ksef, spolka  # noqa: F401
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def jdg_kpir(tmp_path):
    """JDG z remanentem: zaksięgowanie różnicy kursowej zakupu zapisuje wiersz KPiR, więc potrzeba remanentu."""
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
    yield polaczenie
    polaczenie.close()


def _pozycja_wyciagu(conn, *, kwota: str, opis: str, data: str) -> int:
    return _dodaj_pozycje(conn, kwota=Decimal(kwota), opis=opis, data_waluty=data)


def _wiersz(miesiac: bm.MiesiacBanku, pozycja_id: int) -> bm.WierszPrzelewu:
    return next(w for w in miesiac.wiersze if w.pozycja_id == pozycja_id)


def _zakup(conn, *, numer: str, sufiks: str, netto: str, vat: str, waluta: str = "PLN") -> int:
    """Faktura zakupu o podanym numerze dostawcy i walucie. Każda w teście ma inny numer i numer KSeF."""
    faktura_id = _dodaj_fakture_zakupu(
        conn, nr_ksef=f"9999999999-20260905-ABCDEF123456-{sufiks}", netto=netto, vat=vat
    )
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = ?, waluta = ? WHERE id = ?", (numer, waluta, faktura_id))
    conn.commit()
    return faktura_id


def _faktury_sprzedazy_po_1230(conn) -> tuple[int, int]:
    """Dwie przyjęte faktury po 1 230,00 zł: FV/2026/1 z 01.11.2026 i FV/2026/2 z 05.11.2026."""
    f1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-11-01", pozycje=(("23", "1000.00", "230.00"),))
    f2 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-11-05", pozycje=(("23", "1000.00", "230.00"),))
    return f1, f2


def test_kandydaci_wplaty_od_najnowszej_faktury_i_zgodna_kwota(cfg, conn):
    # Oczekiwane: FV/2026/2 (05.11) przed FV/2026/1 (01.11), obie zgodne co do kwoty, żadna nie jest w tytule.
    # Przed zmianą funkcji nie było, więc brak `kandydaci_pozycji` padał na importie.
    _faktury_sprzedazy_po_1230(conn)
    wplata = _pozycja_wyciagu(conn, kwota="1230.00", opis="zapłata za usługę", data="2026-11-10")

    kandydaci = bm.kandydaci_pozycji(cfg, conn, wplata)

    assert [k.numer for k in kandydaci] == ["FV/2026/2", "FV/2026/1"]
    assert all(k.zgodna_kwota for k in kandydaci)
    assert not any(k.numer_w_tytule for k in kandydaci)
    assert kandydaci[0].reszta_tekst == "1 230,00 zł"


def test_numer_faktury_w_tytule_idzie_pierwszy(cfg, conn):
    # Tytuł „FV/2026/1” wskazuje pierwszą fakturę, więc ona wyprzedza nowszą FV/2026/2.
    # Bez tego kryterium kolejność byłaby taka jak w poprzednim teście.
    _faktury_sprzedazy_po_1230(conn)
    wplata = _pozycja_wyciagu(conn, kwota="1230.00", opis="FV/2026/1 za usługę", data="2026-11-11")

    kandydaci = bm.kandydaci_pozycji(cfg, conn, wplata)

    assert kandydaci[0].numer == "FV/2026/1"
    assert kandydaci[0].numer_w_tytule is True


def test_kandydaci_nieistniejacej_pozycji_daja_odmowe(cfg, conn):
    with pytest.raises(BankError) as blad:
        bm.kandydaci_pozycji(cfg, conn, 999_999)
    assert blad.value.kod == "bank.nieznana_pozycja_wyciagu"


def test_stany_miesiaca_i_odczyt_nic_nie_zapisuje(cfg, conn):
    # Trzy przelewy listopada: przypisany do faktury, oznaczony bez faktury, nietknięty.
    # Liczniki: wszystkie 3, do wyjaśnienia 1, przypisane 1. Przed zmianą nie było stanu „bez_faktury”.
    f1, _ = _faktury_sprzedazy_po_1230(conn)
    przypisany = _pozycja_wyciagu(conn, kwota="1230.00", opis="zapłata", data="2026-11-10")
    dop.zatwierdz_dopasowanie(conn, przypisany, faktura_id=f1, typ="sprzedaz")
    bez_faktury = _pozycja_wyciagu(conn, kwota="50.00", opis="odsetki", data="2026-11-11")
    dop.oznacz_bez_dopasowania(conn, bez_faktury)
    nietkniety = _pozycja_wyciagu(conn, kwota="-10.00", opis="przelew wychodzący", data="2026-11-12")
    dziennik_przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]

    miesiac = bm.pozycje_miesiaca(cfg, conn, "2026-11")

    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == dziennik_przed
    assert [w.stan for w in miesiac.wiersze] == ["przypisany", "bez_faktury", "do_wyjasnienia"]
    assert dict(miesiac.liczniki) == {"wszystkie": 3, "do_wyjasnienia": 1, "przypisane": 1}
    assert "przypisz" in _wiersz(miesiac, nietkniety).czynnosci
    assert _wiersz(miesiac, bez_faktury).czynnosci == ("cofnij",)


def test_okres_w_zlym_formacie_odmawia(cfg, conn):
    with pytest.raises(NieprawidloweDaneError):
        bm.pozycje_miesiaca(cfg, conn, "2026-13")


def test_odrzucona_propozycja_wraca_do_wyjasnienia_i_cofniecie_odblokowuje_przypisanie(cfg, conn):
    # Przelew na rachunek ZUS: propozycja, odrzucona przez właściciela. Stan „do wyjaśnienia” z jednym kluczem
    # cofnięcia. Po cofnięciu przelew znów da się przypisać. Przed zmianą odrzucona propozycja nie miała stanu.
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-1774.00"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    uslugi_bank.odrzuc_propozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("odrzucenie propozycji"))

    wiersz = _wiersz(bm.pozycje_miesiaca(cfg, conn, "2026-12"), pozycja_id)
    assert (wiersz.stan, wiersz.czynnosci) == ("do_wyjasnienia", ("cofnij",))
    assert wiersz.stan_tekst == "Odrzucono propozycję. Cofnij, żeby wskazać fakturę."

    tekst = bm.cofnij_pozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("cofniecie odrzucenia"))

    assert tekst.startswith("Cofnięto. Przelew wrócił do wyjaśnienia.")
    wiersz = _wiersz(bm.pozycje_miesiaca(cfg, conn, "2026-12"), pozycja_id)
    assert "przypisz" in wiersz.czynnosci
    assert "cofnij" not in wiersz.czynnosci


def test_propozycja_zus_ma_przyjmij_i_to_nie_to_a_zatwierdzenie_zdejmuje_oba(cfg, conn):
    # Przelew 314,96 zł na rachunek składkowy ZUS: propozycja z rodzajem „zus” i rodzajami wpłaty z formy JDG.
    # Zwykły przelew bez propozycji nie dostaje żadnego z tych kluczy. Po zatwierdzeniu stan „wpis” bez obu kluczy.
    zus = _pozycja(
        conn, kwota=Decimal("-1774.00"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    zwykly = _pozycja_wyciagu(conn, kwota="-200.00", opis="przelew do kontrahenta", data="2026-12-08")

    miesiac = bm.pozycje_miesiaca(cfg, conn, "2026-12")
    propozycja = _wiersz(miesiac, zus)
    assert propozycja.propozycja is not None and propozycja.propozycja.rodzaj == "zus"
    assert ("skladka_zdrowotna", "Składka zdrowotna") in propozycja.rodzaje_wplaty
    assert {"przyjmij_wpis", "to_nie_to"} <= set(propozycja.czynnosci)
    assert _wiersz(miesiac, zwykly).propozycja is None
    assert not {"przyjmij_wpis", "to_nie_to"} & set(_wiersz(miesiac, zwykly).czynnosci)

    uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        zus,
        kontekst=kontekst_testowy("zatwierdzenie zdrowotnej"),
        okres="2026-11",
        podzial={"skladka_zdrowotna": "1774,00"},
    )

    po = _wiersz(bm.pozycje_miesiaca(cfg, conn, "2026-12"), zus)
    assert po.stan == "wpis"
    assert po.propozycja is None
    assert not {"przyjmij_wpis", "to_nie_to"} & set(po.czynnosci)


def test_faktura_korygujaca_i_korekta_zakupu_maja_wartosc_bez_znaku_a_wycofany_zakup_znika(cfg, conn):
    # FV 738,00 zł i FK do niej na -369,00 zł. Wydatek 369,00 zł daje kandydata FK z 369,00 zł do zwrotu.
    # Korekta zakupu -123,00 zł daje kandydata przy wpływie 123,00 zł. Wycofany zakup 1 230,00 zł nie wchodzi na listę.
    # Przed zmianą kandydaci nie brali znaku korekty, więc FK nie pojawiała się przy wydatku.
    fv = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/7", pozycje=(("23", "600.00", "138.00"),))
    fk = _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", pozycje=(("23", "-300.00", "-69.00"),), koryguje=fv
    )
    zwrot = _pozycja_wyciagu(conn, kwota="-369.00", opis="zwrot", data="2026-11-10")
    korekta_zakupu = _zakup(conn, numer="FZK/1", sufiks="K1", netto="-100.00", vat="-23.00")
    wplyw = _pozycja_wyciagu(conn, kwota="123.00", opis="wplyw", data="2026-11-11")
    wycofany = _zakup(conn, numer="FZ/W1", sufiks="W1", netto="1000.00", vat="230.00")
    conn.execute("UPDATE faktura_zakupu SET anulowany_powod = 'wycofana w teście' WHERE id = ?", (wycofany,))
    conn.commit()

    kandydaci_zwrotu = bm.kandydaci_pozycji(cfg, conn, zwrot)
    assert [(k.typ, k.numer, k.reszta_tekst) for k in kandydaci_zwrotu] == [
        ("sprzedaz", "FK/2026/1", "369,00 zł do zwrotu")
    ]

    zakupy_wplywu = [k for k in bm.kandydaci_pozycji(cfg, conn, wplyw) if k.typ == "zakup"]
    assert [(k.numer, k.reszta_tekst) for k in zakupy_wplywu] == [("FZK/1", "123,00 zł do zwrotu")]


def test_zakup_w_euro_na_rachunku_pln_w_jdg_wymaga_kwoty_w_walucie(cfg, conn):
    # Wydatek 430,00 zł z rachunku w złotych i zakup na 100,00 EUR. JDG na KPiR: zakup jest na liście,
    # waluta EUR, kwotę w walucie trzeba podać, zgodności z kwotą w złotych nie ma. Przed zmianą nie było listy.
    faktura_id = _zakup(conn, numer="EUR/1", sufiks="E1", netto="81.30", vat="18.70", waluta="EUR")
    wydatek = _pozycja_wyciagu(conn, kwota="-430.00", opis="przelew za dostawę", data="2026-11-10")

    kandydaci = bm.kandydaci_pozycji(cfg, conn, wydatek)

    assert [(k.typ, k.waluta, k.wymaga_kwoty_waluty, k.zgodna_kwota) for k in kandydaci] == [
        ("zakup", "EUR", True, False)
    ]


def test_jdg_zakup_w_euro_zaplacony_w_zlotych_po_czesci_zostaje_60_eur_i_przypisanie_60_zamyka_fakture(cfg, jdg_kpir):
    # Zakup 100,00 EUR (kurs NBP 4,3100, netto 431,00 zł). Pierwsza zapłata 172,00 zł z rachunku w złotych pokrywa
    # 40,00 EUR (kwota w walucie zapisana w różnicy kursowej), więc zostaje 60,00 EUR. Druga zapłata 258,00 zł
    # przypisana z kwotą 60,00 EUR zamyka fakturę, która znika z listy kandydatów. Ręcznie: 100,00 - 40,00 = 60,00.
    # Przed zmianą saldo w walucie obcej z zapłatą dawało None, czyli „nie wiadomo, ile zostało” zamiast 60,00 EUR.
    faktura_id = _faktura_zakupu_zagraniczna(
        jdg_kpir, numer="DA-60", netto="100.00", netto_pln="431.00", kurs="4.3100", data="2026-09-08"
    )
    pierwsza = _pozycja_wyciagu(jdg_kpir, kwota="-172.00", opis="zaplata 1", data="2026-11-10")
    uslugi_bank.zatwierdz_dopasowanie(
        cfg, jdg_kpir, pierwsza, faktura_id=faktura_id, typ="zakup",
        kontekst=kontekst_testowy("zaplata 40 EUR"), kwota_waluty=Decimal("40.00"),
    )
    druga = _pozycja_wyciagu(jdg_kpir, kwota="-258.00", opis="zaplata 2", data="2026-11-12")

    kandydaci = [k for k in bm.kandydaci_pozycji(cfg, jdg_kpir, druga) if k.faktura_id == faktura_id]
    assert [(k.reszta_tekst, k.wymaga_kwoty_waluty, k.zgodna_kwota) for k in kandydaci] == [("60,00 EUR", True, False)]

    uslugi_bank.zatwierdz_dopasowanie(
        cfg, jdg_kpir, druga, faktura_id=faktura_id, typ="zakup",
        kontekst=kontekst_testowy("zaplata 60 EUR"), kwota_waluty=Decimal("60.00"),
    )
    assert _wiersz(bm.pozycje_miesiaca(cfg, jdg_kpir, "2026-11"), druga).stan == "przypisany"
    trzecia = _pozycja_wyciagu(jdg_kpir, kwota="-1.00", opis="inny przelew", data="2026-11-13")
    assert faktura_id not in [k.faktura_id for k in bm.kandydaci_pozycji(cfg, jdg_kpir, trzecia)]


def test_przypisanie_fk_i_korekty_zakupu_przez_usluge_zapisuje_oba(cfg, conn):
    # FV 738,00 zł, FK do niej na -369,00 zł: wydatek 369,00 zł przypisany do FK. Korekta zakupu -123,00 zł
    # (netto -100,00, VAT -23,00) i wpływ 123,00 zł. Każde przypisanie idzie usługą `zatwierdz_dopasowanie`,
    # czyli tą samą, którą woła [Przypisz]. Test sprawdza zapis obu przypisań i stany pozycji.
    fv = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/7", pozycje=(("23", "600.00", "138.00"),))
    fk = _dodaj_fakture_sprzedazy(conn, numer="FK/2026/1", pozycje=(("23", "-300.00", "-69.00"),), koryguje=fv)
    wydatek = _pozycja_wyciagu(conn, kwota="-369.00", opis="zwrot", data="2026-11-10")
    korekta_zakupu = _zakup(conn, numer="FZK/1", sufiks="K1", netto="-100.00", vat="-23.00")
    wplyw = _pozycja_wyciagu(conn, kwota="123.00", opis="wplyw", data="2026-11-11")

    uslugi_bank.zatwierdz_dopasowanie(
        cfg, conn, wydatek, faktura_id=fk, typ="sprzedaz", kontekst=kontekst_testowy("zwrot do FK")
    )
    uslugi_bank.zatwierdz_dopasowanie(
        cfg, conn, wplyw, faktura_id=korekta_zakupu, typ="zakup", kontekst=kontekst_testowy("wplyw do korekty")
    )

    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wydatek,)).fetchone()[0] == fk
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (wplyw,)).fetchone()[0] == korekta_zakupu
    stany = {w.pozycja_id: w.stan for w in bm.pozycje_miesiaca(cfg, conn, "2026-11").wiersze}
    assert stany == {wydatek: "przypisany", wplyw: "przypisany"}


def test_zakup_w_euro_w_spolce_nie_wymaga_kwoty_i_po_przypisaniu_bez_kluczy_roznicy(spolka):
    # Ta sama para w sp. z o.o.: różnicę kursową liczy domknięcie rozrachunków, więc kwoty w walucie nie ma.
    # Po przypisaniu czynności nie mają uzupelnij_walute ani popraw_roznice.
    cfg, conn = spolka
    faktura_id = _zakup(conn, numer="EUR/2", sufiks="E2", netto="81.30", vat="18.70", waluta="EUR")
    wydatek = _wstaw_pozycje_wyciagu(
        conn, kwota="-430.00", data=date(2026, 11, 10), hash_pozycji="zakup-eur-spolka", waluta="PLN"
    )

    kandydaci = [k for k in bm.kandydaci_pozycji(cfg, conn, wydatek) if k.faktura_id == faktura_id]
    assert [(k.waluta, k.wymaga_kwoty_waluty, k.zgodna_kwota) for k in kandydaci] == [("EUR", False, False)]

    uslugi_bank.zatwierdz_dopasowanie(
        cfg, conn, wydatek, faktura_id=faktura_id, typ="zakup", kontekst=kontekst_testowy("przypisanie w spolce")
    )
    czynnosci = _wiersz(bm.pozycje_miesiaca(cfg, conn, "2026-11"), wydatek).czynnosci
    assert "uzupelnij_walute" not in czynnosci
    assert "popraw_roznice" not in czynnosci


def test_zakup_czesciowo_zaplacony_poza_wyciagiem_pokazuje_nie_wiadomo_a_oplacony_znika(cfg, conn):
    # Zakup w euro z zapłatą gotówką: program nie przelicza, ile pokryła, więc „nie wiadomo, ile zostało”, nigdy 0,00.
    # Zakup w złotych zapłacony gotówką w całości: reszta zero, nie wchodzi na listę.
    w_euro = _zakup(conn, numer="EUR/3", sufiks="E3", netto="81.30", vat="18.70", waluta="EUR")
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, ?, ?)",
        (w_euro, "2026-09-12", "172.00"),
    )
    conn.commit()
    zaplacony = _zakup(conn, numer="FZ/4", sufiks="E4", netto="1000.00", vat="230.00")
    _zaplata_gotowka_w_calosci(conn, zaplacony)
    wydatek = _pozycja_wyciagu(conn, kwota="-1230.00", opis="przelew", data="2026-11-10")

    kandydaci = bm.kandydaci_pozycji(cfg, conn, wydatek)

    assert len(kandydaci) == 1
    assert kandydaci[0].faktura_id == w_euro
    assert kandydaci[0].reszta_tekst == "nie wiadomo, ile zostało"
    assert "0,00" not in kandydaci[0].reszta_tekst


def test_cofnij_pozycje_kolejno_przypisanie_rozdzial_bez_faktury_propozycje_i_nietkniety(cfg, conn):
    # Przypisanie, rozdział zakupu, bez faktury i zatwierdzona propozycja wracają do „do wyjaśnienia”.
    # Nietknięty przelew daje odmowę bank.nie_ma_czego_cofnac.
    f1, _ = _faktury_sprzedazy_po_1230(conn)
    przypisany = _pozycja_wyciagu(conn, kwota="1230.00", opis="zapłata", data="2026-11-10")
    dop.zatwierdz_dopasowanie(conn, przypisany, faktura_id=f1, typ="sprzedaz")

    zakup_a = _zakup(conn, numer="FZ/R1", sufiks="R1", netto="1000.00", vat="230.00")
    zakup_b = _zakup(conn, numer="FZ/R2", sufiks="R2", netto="200.00", vat="30.00")
    rozdzielony = _pozycja_wyciagu(conn, kwota="-1230.00", opis="rozdział", data="2026-11-11")
    uslugi_bank.rozdziel_zaplate_zakupu(
        cfg,
        conn,
        rozdzielony,
        przydzialy=[(zakup_a, Decimal("1000.00")), (zakup_b, Decimal("230.00"))],
        kontekst=kontekst_testowy("rozdział zakupu"),
    )

    bez_faktury = _pozycja_wyciagu(conn, kwota="50.00", opis="odsetki", data="2026-11-12")
    dop.oznacz_bez_dopasowania(conn, bez_faktury)

    zus = _pozycja(
        conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-11-13"
    )
    uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        zus,
        kontekst=kontekst_testowy("zatwierdzenie zdrowotnej"),
        okres="2026-11",
        podzial={"skladka_zdrowotna": "314,96"},
    )
    nietkniety = _pozycja_wyciagu(conn, kwota="-10.00", opis="przelew wychodzący", data="2026-11-14")

    for pozycja_id in (przypisany, rozdzielony, bez_faktury, zus):
        bm.cofnij_pozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("cofnięcie"))
        assert _wiersz(bm.pozycje_miesiaca(cfg, conn, "2026-11"), pozycja_id).stan == "do_wyjasnienia"

    with pytest.raises(BankError) as blad:
        bm.cofnij_pozycje(cfg, conn, nietkniety, kontekst=kontekst_testowy("cofnięcie nietkniętego"))
    assert blad.value.kod == "bank.nie_ma_czego_cofnac"


def test_cofniecie_przypisania_z_bledem_eksportu_zostaje_ostrzezeniem(cfg, conn, monkeypatch):
    # Przelew przypisany do faktury, eksport wyciągów rzuca PermissionError. Cofnięcie się udaje, a tekst
    # zawiera ostrzeżenie „bank eksportuj”. Przed zmianą błąd eksportu wracał jako wyjątek.
    from eliczydlo.bank import eksport as bank_eksport

    f1, _ = _faktury_sprzedazy_po_1230(conn)
    przypisany = _pozycja_wyciagu(conn, kwota="1230.00", opis="zapłata", data="2026-11-10")
    dop.zatwierdz_dopasowanie(conn, przypisany, faktura_id=f1, typ="sprzedaz")

    def _zablokowany(*_args, **_kwargs):
        raise PermissionError("plik wyciągu zablokowany")

    monkeypatch.setattr(bank_eksport, "eksportuj_wyciagi", _zablokowany)

    tekst = bm.cofnij_pozycje(cfg, conn, przypisany, kontekst=kontekst_testowy("cofnięcie przy blokadzie pliku"))

    assert tekst.startswith("Cofnięto.")
    assert "bank eksportuj" in tekst
    assert _wiersz(bm.pozycje_miesiaca(cfg, conn, "2026-11"), przypisany).stan == "do_wyjasnienia"


def test_zwrot_zaliczki_z_wyciagu_to_wpis_bez_cofnij_i_cofniecie_odmawia(spolka, ksef):
    # Ruch zaliczki zapisany w księgach: stan „wpis”, bez klucza cofnięcia. Cofnięcie odmawia i wskazuje storno.
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    _korekta_do_615(cfg, conn, ksef, zal)
    pozycja_id = _wstaw_pozycje_wyciagu(
        conn, kwota="-615.00", data=date(2027, 4, 12), hash_pozycji="zwrot-zaliczki-miesiac", waluta="PLN"
    )
    ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zwrot zaliczki z wyciągu"),
        pozycja_id=pozycja_id,
        faktura_id=zal.wystawienie.faktura_id,
    )

    wiersz = _wiersz(bm.pozycje_miesiaca(cfg, conn, "2027-04"), pozycja_id)
    assert wiersz.stan == "wpis"
    assert wiersz.stan_tekst == "Zwrot albo dopłata zaliczki. Cofniesz to stornem dekretu."
    assert "cofnij" not in wiersz.czynnosci

    with pytest.raises(BankError) as blad:
        bm.cofnij_pozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("cofnięcie zwrotu zaliczki"))
    assert blad.value.kod == "bank.cofniecie_zaliczki"


def test_zakup_zaplacony_gotowka_nie_jest_kandydatem_dla_przelewu_z_nip(cfg, conn):
    # Sanity dla pozostałych kluczy: faktura zakupu w złotych bez reszty nie wchodzi na listę kandydatów.
    faktura_id = _zakup(conn, numer="FZ/5", sufiks="E5", netto="1000.00", vat="230.00")
    _zaplata_gotowka_w_calosci(conn, faktura_id)
    wydatek = _pozycja_wyciagu(conn, kwota="-1230.00", opis="przelew", data="2026-11-10")

    assert bm.kandydaci_pozycji(cfg, conn, wydatek) == ()
