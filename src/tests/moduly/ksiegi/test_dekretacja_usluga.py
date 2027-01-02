"""Dekretacja dokumentów na prawdziwej bazie: przykłady 15.1 do 15.15 z opisu kroku N08-1-15.

Wartości oczekiwane przepisano z opisu kroku i z tabeli przykładów. Kod nie jest używany do ich wyliczenia.
Kwoty w groszach w bazie, w testach w złotych przez `Decimal`.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_dekret import PozycjaDekretu, RodzajDowodu, Strona, ZapiszDekret
from eliczydlo.moduly.ksiegi.dane_dekretacja import DekretListyPlac, DekretSprzedazy, DekretZaliczki, KwotaKonta
from eliczydlo.moduly.ksiegi.dane_konto import WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.dane_polityka import MetodaZapasow, UstalPolityke, WariantRzis, ZalacznikSprawozdania
from eliczydlo.moduly.ksiegi.dane_rozrachunki import OtwartyRozrachunek, RozliczRozrachunek
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.zapis import dopnij
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.faktury import fabryka_faktur as fab

PRZEPISY = wczytaj()
NIP = "1234563218"
KONTO_KONTRAHENTA = f"200.{NIP}"
KONTO_ZALICZEK = f"201.{NIP}"
_DZIEN = date(2027, 3, 10)
_TERMIN = date(2027, 4, 9)
_SPOLKA = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        firma = Firma(
            id="firma-testowa",
            nazwa="Firma testowa",
            okresy=(OkresCech(okno=Okno(date(2026, 1, 1), None), cechy=_SPOLKA),),
        )
        kontekst = dataclasses.replace(kontekst_testowy(conn), firma=firma, przepisy=PRZEPISY)
        usluga.otworz_okres(
            kontekst,
            OtworzOkres("2027", date(2027, 1, 1), date(2027, 12, 31), RodzajOkresu.ZWYKLY, None, None),
        )
        usluga.wczytaj_plan_wzorcowy(kontekst, WczytajPlanWzorcowy())
        yield kontekst
    finally:
        conn.close()


def _kontrahent(k: Kontekst) -> int:
    kursor = k.conn.execute(
        "INSERT INTO kontrahent (nip, identyfikator, nazwa, adres, utworzono) VALUES (?, ?, ?, ?, ?)",
        (NIP, f"PL{NIP}", "Kontrahent Próbny", "ul. Testowa 1", "2026-12-30T09:00:00.000Z"),
    )
    return int(kursor.lastrowid or 0)


def _faktura(
    k: Kontekst,
    numer: str,
    nr: int,
    *,
    seria: str = "FV",
    rodzaj: str = "VAT",
    koryguje_id: int | None = None,
) -> int:
    return fab.faktura(
        k.conn,
        numer=numer,
        nr=nr,
        data_wystawienia=_DZIEN,
        sposob="KSEF",
        seria=seria,
        rodzaj=rodzaj,
        koryguje_id=koryguje_id,
    )


def _sprzedaz(
    faktura_id: int,
    kontrahent_id: int,
    *,
    przychody: tuple[KwotaKonta, ...],
    vat: Decimal,
    termin: date | None = _TERMIN,
    zaliczki: tuple[int, ...] = (),
    koryguje: int | None = None,
) -> DekretSprzedazy:
    return DekretSprzedazy(
        faktura_id=faktura_id,
        dokument_id=None,
        numer=f"FV {faktura_id}",
        data_operacji=_DZIEN,
        data_ujecia=_DZIEN,
        data_dowodu=_DZIEN,
        opis="Sprzedaż usług",
        osoba_odpowiedzialna="Anna",
        kontrahent_id=kontrahent_id,
        termin=termin,
        przychody=przychody,
        vat=vat,
        brutto_waluty=None,
        kurs=None,
        zaliczki=zaliczki,
        koryguje_faktura_id=koryguje,
    )


def _zaliczka(
    faktura_id: int, kontrahent_id: int, brutto: Decimal, vat: Decimal, konta: tuple[KwotaKonta, ...]
) -> DekretZaliczki:
    return DekretZaliczki(
        faktura_id=faktura_id,
        dokument_id=None,
        numer=f"ZAL {faktura_id}",
        data_operacji=_DZIEN,
        data_ujecia=_DZIEN,
        data_dowodu=_DZIEN,
        opis="Zaliczka",
        osoba_odpowiedzialna="Anna",
        kontrahent_id=kontrahent_id,
        brutto=brutto,
        vat=vat,
        konta_srodkow=konta,
    )


def _zapisy(k: Kontekst, dekret_id: int) -> list[tuple[str, str, int]]:
    wiersze = k.conn.execute(
        "SELECT konto.numer, zapis.strona, zapis.kwota_gr FROM zapis JOIN konto ON konto.id = zapis.konto_id "
        "WHERE zapis.dekret_id = ?",
        (dekret_id,),
    ).fetchall()
    return sorted((numer, strona, kwota) for numer, strona, kwota in wiersze)


def _saldo_ma(k: Kontekst, numer: str) -> int:
    # Saldo Ma minus Wn w groszach, po wszystkich zapisach konta.
    wiersz = k.conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN zapis.strona = 'MA' THEN zapis.kwota_gr ELSE -zapis.kwota_gr END), 0) "
        "FROM zapis JOIN konto ON konto.id = zapis.konto_id WHERE konto.numer = ?",
        (numer,),
    ).fetchone()
    return int(wiersz[0])


def _dekret_faktury(k: Kontekst, faktura_id: int) -> int:
    pary = usluga.dekrety_sprzedazy(k, (faktura_id,))
    assert len(pary) == 1
    return pary[0][1]


def _otwarte(k: Kontekst, konto: str) -> list[OtwartyRozrachunek]:
    return [o for o in usluga.otwarte_rozrachunki(k, date(2027, 12, 31)) if o.konto == konto]


def _zaplac(k: Kontekst, kontrahent_id: int, faktura_id: int, kwota: Decimal) -> None:
    # Przelew jako zwykły dekret: Wn 130, Ma 200 kontrahenta. Jego zapis Ma rozlicza rozrachunek faktury.
    wynik = usluga.zapisz_dekret(
        k,
        ZapiszDekret(
            data_operacji=_DZIEN,
            data_ujecia=_DZIEN,
            rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_OBCY,
            numer_dowodu="PRZ 1",
            data_dowodu=None,
            opis="Przelew od kontrahenta",
            osoba_odpowiedzialna="Anna",
            pozycje=(
                PozycjaDekretu(konto="130", strona=Strona.WN, kwota=kwota),
                PozycjaDekretu(konto=KONTO_KONTRAHENTA, strona=Strona.MA, kwota=kwota),
            ),
        ),
    )
    zapis_ma = k.conn.execute(
        "SELECT zapis.id FROM zapis JOIN konto ON konto.id = zapis.konto_id WHERE zapis.dekret_id = ? AND konto.numer = ?",
        (wynik.id, KONTO_KONTRAHENTA),
    ).fetchone()
    rozrachunek = k.conn.execute(
        "SELECT rozrachunek.id FROM rozrachunek JOIN zapis ON zapis.id = rozrachunek.zapis_id WHERE zapis.dekret_id = ?",
        (_dekret_faktury(k, faktura_id),),
    ).fetchone()
    usluga.rozlicz_rozrachunek(
        k,
        RozliczRozrachunek(rozrachunek_id=rozrachunek[0], zapis_id=zapis_ma[0], dzien=_DZIEN, kwota=kwota),
    )


def _lista(k: Kontekst, **zmiany: Decimal) -> DekretListyPlac:
    kursor = k.conn.execute(
        "INSERT INTO lista_plac (miesiac_naleznosci, data_wyplaty, nieobecnosci, dodatkowa, utworzono) "
        "VALUES ('2027-03', '2027-03-10', 'brak', 0, '2027-03-10T00:00:00.000Z')"
    )
    wartosci: dict[str, Decimal] = {
        "brutto": Decimal("10000.00"),
        "skladki_ubezpieczonych": Decimal("1371.00"),
        "skladki_platnika": Decimal("2048.00"),
        "w_tym_emerytalne_platnika": Decimal("976.00"),
        "zaliczka_pit": Decimal("800.00"),
        "inne_potracenia": Decimal("100.00"),
        "zasilki": Decimal("0.00"),
        "ppk_pracodawcy": Decimal("0.00"),
    }
    wartosci.update(zmiany)
    return DekretListyPlac(
        lista_plac_id=int(kursor.lastrowid or 0),
        dzien=_DZIEN,
        osoba_odpowiedzialna="Anna",
        **wartosci,
    )


def _ustal_polityke(k: Kontekst, konto_emerytalne: str | None) -> None:
    # Dane fikcyjne. Jedyne pole czytane w testach listy to konto emerytalne.
    usluga.ustal_polityke(
        k,
        UstalPolityke(
            od=date(2027, 1, 1),
            uchwala_data=date(2026, 12, 15),
            uchwala_oznaczenie="Uchwała testowa 1/2026",
            zalacznik_sprawozdania=ZalacznikSprawozdania.ZAL_1,
            wariant_rzis=WariantRzis.POROWNAWCZY,
            odroczony_podatek=False,
            amortyzacja_podatkowa=False,
            prog_rmk=Decimal("1000.00"),
            leasing_podatkowy=False,
            rachunek_przeplywow=False,
            bez_sprawozdania_z_dzialalnosci=False,
            konto_emerytalne=konto_emerytalne,
            metoda_wyceny="Wycena według wartości godziwej",
            metoda_zapasow=MetodaZapasow.WARTOSCIOWA,
            rezygnacja_z_ostroznosci=False,
            eksploatacja_od=date(2026, 7, 14),
            ochrona_danych="Dane chronione zgodnie z zasadami testowymi",
        ),
    )


def _zaliczka_z_faktura(k: Kontekst, kontrahent: int) -> int:
    # Zaliczka 1230,00 brutto z VAT 230,00, wpłacona na konto 130, tak jak w przykładzie 15.3.
    zal = _faktura(k, "ZAL 1", 1, seria="ZAL", rodzaj="ZAL")
    usluga.zadekretuj_zaliczke(
        k,
        _zaliczka(zal, kontrahent, Decimal("1230.00"), Decimal("230.00"), (KwotaKonta("130", Decimal("1230.00")),)),
    )
    return zal


# Przykład 15.1: przychód 700 na 1000,00, VAT 230,00. Wn 200 1230 = 1000 + 230, rozrachunek 1230,00.
def test_15_1_sprzedaz_otwiera_rozrachunek_1230(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    faktura = _faktura(k, "FV 1", 1)
    wynik = usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(faktura, kontrahent, przychody=(KwotaKonta("700", Decimal("1000.00")),), vat=Decimal("230.00")),
    )
    assert _zapisy(k, wynik.dekret_id) == sorted(
        [(KONTO_KONTRAHENTA, "WN", 123000), ("700", "MA", 100000), ("221", "MA", 23000)]
    )
    otwarte = _otwarte(k, KONTO_KONTRAHENTA)
    assert [o.kwota for o in otwarte] == [Decimal("1230.00")]


# Przykład 15.2: firma zwolniona z VAT, przychód 1000,00, VAT 0. Wn 200 1000, bez pozycji na 221.
def test_15_2_bez_vat_nie_ma_pozycji_221(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    faktura = _faktura(k, "FV 1", 1)
    wynik = usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(faktura, kontrahent, przychody=(KwotaKonta("700", Decimal("1000.00")),), vat=Decimal("0")),
    )
    zapisy = _zapisy(k, wynik.dekret_id)
    assert (KONTO_KONTRAHENTA, "WN", 100000) in zapisy
    assert all(numer != "221" for numer, _, _ in zapisy)


# Przykład 15.3: zaliczka brutto 1230,00, VAT 230,00, na 130. Główny Wn 201 230, Ma 221 230; wpłata Wn 130 1230,
# Ma 201 1230. Saldo 201 Ma 1000,00.
def test_15_3_zaliczka_z_vat_i_wplata(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    zal = _faktura(k, "ZAL 1", 1, seria="ZAL", rodzaj="ZAL")
    wynik = usluga.zadekretuj_zaliczke(
        k,
        _zaliczka(zal, kontrahent, Decimal("1230.00"), Decimal("230.00"), (KwotaKonta("130", Decimal("1230.00")),)),
    )
    assert wynik.dekret_id is not None
    assert wynik.rozrachunek_id is None
    assert _zapisy(k, wynik.dekret_id) == sorted([(KONTO_ZALICZEK, "WN", 23000), ("221", "MA", 23000)])
    assert len(wynik.pomocnicze) == 1
    assert _zapisy(k, wynik.pomocnicze[0]) == sorted([("130", "WN", 123000), (KONTO_ZALICZEK, "MA", 123000)])
    assert _saldo_ma(k, KONTO_ZALICZEK) == 100000


# Przykład 15.4: faktura końcowa po 15.3, przychód 10 000,00, VAT 2070,00. Wn 200 12 070; Ma 700 10 000, Ma 221 2070;
# Wn 201 1000, Ma 200 1000. Zostaje 12 070 − 1000 = 11 070,00; 201 zero.
def test_15_4_faktura_koncowa_rozlicza_zaliczke(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    zal = _zaliczka_z_faktura(k, kontrahent)
    koncowa = _faktura(k, "FV 2", 2)
    wynik = usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(
            koncowa,
            kontrahent,
            przychody=(KwotaKonta("700", Decimal("10000.00")),),
            vat=Decimal("2070.00"),
            zaliczki=(zal,),
        ),
    )
    assert _zapisy(k, wynik.dekret_id) == sorted(
        [(KONTO_KONTRAHENTA, "WN", 1207000), ("700", "MA", 1000000), ("221", "MA", 207000)]
    )
    assert len(wynik.pomocnicze) == 1
    assert _zapisy(k, wynik.pomocnicze[0]) == sorted([(KONTO_ZALICZEK, "WN", 100000), (KONTO_KONTRAHENTA, "MA", 100000)])
    assert _saldo_ma(k, KONTO_ZALICZEK) == 0
    assert [o.kwota for o in _otwarte(k, KONTO_KONTRAHENTA)] == [Decimal("11070.00")]


# Przykład 15.5: faktura końcowa, gdy zaliczka nie ma dekretu.
def test_15_5_zaliczka_bez_dekretu_odmawia(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    zal = _faktura(k, "ZAL 1", 1, seria="ZAL", rodzaj="ZAL")
    koncowa = _faktura(k, "FV 2", 2)
    with pytest.raises(Odmowa) as blad:
        usluga.zadekretuj_sprzedaz(
            k,
            _sprzedaz(
                koncowa,
                kontrahent,
                przychody=(KwotaKonta("700", Decimal("10000.00")),),
                vat=Decimal("2070.00"),
                zaliczki=(zal,),
            ),
        )
    assert blad.value.kod == "ksiegi.zaliczka_bez_dekretu"


# Przykład 15.6: korekta −200,00 i VAT −46,00 do 15.1, niezapłaconej. Zostaje 1230 − 246 = 984,00.
def test_15_6_korekta_niezaplaconej_zmniejsza_rozrachunek(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    fv1 = _faktura(k, "FV 1", 1)
    usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(fv1, kontrahent, przychody=(KwotaKonta("700", Decimal("1000.00")),), vat=Decimal("230.00")),
    )
    kor = _faktura(k, "KOR 1", 2, rodzaj="KOR", koryguje_id=fv1)
    usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(
            kor,
            kontrahent,
            przychody=(KwotaKonta("700", Decimal("-200.00")),),
            vat=Decimal("-46.00"),
            koryguje=fv1,
        ),
    )
    assert [o.kwota for o in _otwarte(k, KONTO_KONTRAHENTA)] == [Decimal("984.00")]


# Przykład 15.7: jak 15.6, ale 15.1 zapłacona w całości. Reszta 0, rozrachunek zwrotu Ma 246,00.
def test_15_7_korekta_po_zaplacie_otwiera_zwrot(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    fv1 = _faktura(k, "FV 1", 1)
    usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(fv1, kontrahent, przychody=(KwotaKonta("700", Decimal("1000.00")),), vat=Decimal("230.00")),
    )
    _zaplac(k, kontrahent, fv1, Decimal("1230.00"))
    kor = _faktura(k, "KOR 1", 2, rodzaj="KOR", koryguje_id=fv1)
    usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(
            kor,
            kontrahent,
            przychody=(KwotaKonta("700", Decimal("-200.00")),),
            vat=Decimal("-46.00"),
            koryguje=fv1,
        ),
    )
    zwroty = [o for o in _otwarte(k, KONTO_KONTRAHENTA) if o.strona is Strona.MA]
    assert [o.kwota for o in zwroty] == [Decimal("246.00")]


# Przykład 15.8: drugi raz 15.1 odmawia, a po cofnięciu przechodzi.
def test_15_8_drugi_raz_odmawia_po_cofnieciu_przechodzi(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    fv1 = _faktura(k, "FV 1", 1)
    polecenie = _sprzedaz(fv1, kontrahent, przychody=(KwotaKonta("700", Decimal("1000.00")),), vat=Decimal("230.00"))
    usluga.zadekretuj_sprzedaz(k, polecenie)
    with pytest.raises(Odmowa) as blad:
        usluga.zadekretuj_sprzedaz(k, polecenie)
    assert blad.value.kod == "ksiegi.dokument_ma_dekret"
    usluga.cofnij_dekret_sprzedazy(k, fv1, _DZIEN, "Pomyłka w kwocie")
    wynik = usluga.zadekretuj_sprzedaz(k, polecenie)
    assert wynik.dekret_id is not None


# Przykład 15.9: brak konta przychodu i brak terminu to dwie odmowy.
def test_15_9_brak_konta_i_brak_terminu(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    fv1 = _faktura(k, "FV 1", 1)
    with pytest.raises(Odmowa) as brak_konta:
        usluga.zadekretuj_sprzedaz(
            k,
            _sprzedaz(fv1, kontrahent, przychody=(KwotaKonta("", Decimal("1000.00")),), vat=Decimal("230.00")),
        )
    assert brak_konta.value.kod == "ksiegi.brak_konta_dokumentu"
    with pytest.raises(Odmowa) as brak_terminu:
        usluga.zadekretuj_sprzedaz(
            k,
            _sprzedaz(
                fv1,
                kontrahent,
                przychody=(KwotaKonta("700", Decimal("1000.00")),),
                vat=Decimal("230.00"),
                termin=None,
            ),
        )
    assert brak_terminu.value.kod == "ksiegi.brak_terminu"


# Przykład 15.9 z dodatkiem: po odmowie nie zostaje żaden dekret.
def test_odmowa_nie_zostawia_dekretu(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    fv1 = _faktura(k, "FV 1", 1)
    przed = k.conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
    with pytest.raises(Odmowa):
        usluga.zadekretuj_sprzedaz(
            k,
            _sprzedaz(
                fv1,
                kontrahent,
                przychody=(KwotaKonta("700", Decimal("1000.00")),),
                vat=Decimal("230.00"),
                termin=None,
            ),
        )
    assert k.conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == przed


# Przykład 15.10: konta środków 1000,00 przy brutto 1230,00.
def test_15_10_suma_srodkow_odmawia(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    zal = _faktura(k, "ZAL 1", 1, seria="ZAL", rodzaj="ZAL")
    with pytest.raises(Odmowa) as blad:
        usluga.zadekretuj_zaliczke(
            k,
            _zaliczka(zal, kontrahent, Decimal("1230.00"), Decimal("230.00"), (KwotaKonta("130", Decimal("1000.00")),)),
        )
    assert blad.value.kod == "ksiegi.suma_srodkow"


# Przykład 15.11: lista brutto 10 000,00, składki ubezpieczonych 1371,00, płatnika 2048,00, PIT 800,00, inne 100,00.
# Wn 404 10 000, Wn 405 2048; Ma 230 7729, Ma 225 3419, Ma 224 800, Ma 240 100.
def test_15_11_lista_dzieli_potracenia(k: Kontekst) -> None:
    _ustal_polityke(k, None)
    p = _lista(k)
    with transakcja(k.conn):
        wynik = usluga.zadekretuj_liste_plac_w_transakcji(k, p)
    assert _zapisy(k, wynik.id) == sorted(
        [
            ("404", "WN", 1000000),
            ("405", "WN", 204800),
            ("230", "MA", 772900),
            ("225", "MA", 341900),
            ("224", "MA", 80000),
            ("240", "MA", 10000),
        ]
    )
    dekret_listy = k.conn.execute("SELECT dekret_id FROM lista_plac WHERE id = ?", (p.lista_plac_id,)).fetchone()
    assert dekret_listy[0] == wynik.id


# Przykład 15.12: jak 15.11, konto emerytalne 405.E. Wn 405.E 976,00, Wn 405 1072,00.
def test_15_12_konto_emerytalne_dostaje_osobna_kwote(k: Kontekst) -> None:
    with transakcja(k.conn):
        usluga.konto_analityczne_w_transakcji(k, "405", "E", "Emerytalne")
    _ustal_polityke(k, "405.E")
    p = _lista(k)
    with transakcja(k.conn):
        wynik = usluga.zadekretuj_liste_plac_w_transakcji(k, p)
    zapisy = _zapisy(k, wynik.id)
    assert ("405.E", "WN", 97600) in zapisy
    assert ("405", "WN", 107200) in zapisy


# Przykład 15.13: lista 15.11 z zasiłkiem 1000,00 i PPK pracodawcy 150,00. Wn 225 1000; Wn 405 2048 i 150;
# Ma 230 8729, Ma 240 250.
def test_15_13_zasilek_i_ppk(k: Kontekst) -> None:
    _ustal_polityke(k, None)
    p = _lista(k, zasilki=Decimal("1000.00"), ppk_pracodawcy=Decimal("150.00"))
    with transakcja(k.conn):
        wynik = usluga.zadekretuj_liste_plac_w_transakcji(k, p)
    assert _zapisy(k, wynik.id) == sorted(
        [
            ("404", "WN", 1000000),
            ("405", "WN", 204800),
            ("405", "WN", 15000),
            ("225", "WN", 100000),
            ("230", "MA", 872900),
            ("225", "MA", 341900),
            ("224", "MA", 80000),
            ("240", "MA", 25000),
        ]
    )


# Przykład 15.14: KOR_ZAL brutto −123,00, VAT −23,00, na 130. Wn 201 −23, Ma 221 −23; Wn 130 −123, Ma 201 −123.
def test_15_14_kor_zal_ma_kwoty_ujemne_po_tych_samych_stronach(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    zal = _faktura(k, "ZAL 1", 1, seria="ZAL", rodzaj="ZAL")
    kor = _faktura(k, "KOR ZAL 1", 2, seria="ZAL", rodzaj="KOR_ZAL", koryguje_id=zal)
    wynik = usluga.zadekretuj_zaliczke(
        k,
        _zaliczka(kor, kontrahent, Decimal("-123.00"), Decimal("-23.00"), (KwotaKonta("130", Decimal("-123.00")),)),
    )
    assert wynik.dekret_id is not None
    assert _zapisy(k, wynik.dekret_id) == sorted([(KONTO_ZALICZEK, "WN", -2300), ("221", "MA", -2300)])
    assert _zapisy(k, wynik.pomocnicze[0]) == sorted([("130", "WN", -12300), (KONTO_ZALICZEK, "MA", -12300)])


# Przykład 15.15: ZAL z VAT 0 i pustą krotką kont. Żadnej kwoty do ksiąg, bez odmowy.
def test_15_15_zal_bez_vat_i_kont_nie_ksieguje(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    zal = _faktura(k, "ZAL 1", 1, seria="ZAL", rodzaj="ZAL")
    wynik = usluga.zadekretuj_zaliczke(
        k,
        _zaliczka(zal, kontrahent, Decimal("0"), Decimal("0"), ()),
    )
    assert wynik.dekret_id is None
    assert wynik.pomocnicze == ()
    assert wynik.uwagi == ("Zapis powstanie po przypisaniu przelewu.",)


def test_dekret_zerowy_odmawia(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    fv1 = _faktura(k, "FV 1", 1)
    with pytest.raises(Odmowa) as blad:
        usluga.zadekretuj_sprzedaz(
            k,
            _sprzedaz(fv1, kontrahent, przychody=(KwotaKonta("700", Decimal("0")),), vat=Decimal("0")),
        )
    assert blad.value.kod == "ksiegi.dekret_zerowy"


def test_kwoty_listy_potracenia_ponad_brutto_odmawiaja(k: Kontekst) -> None:
    _ustal_polityke(k, None)
    p = _lista(k, zaliczka_pit=Decimal("20000.00"))
    with pytest.raises(Odmowa) as blad:
        with transakcja(k.conn):
            usluga.zadekretuj_liste_plac_w_transakcji(k, p)
    assert blad.value.kod == "ksiegi.kwoty_listy"


def test_cofniecie_zaliczki_rozliczonej_odmawia(k: Kontekst) -> None:
    # Cofnięcie 15.3 po 15.4: zaliczka rozliczona fakturą końcową.
    kontrahent = _kontrahent(k)
    zal = _zaliczka_z_faktura(k, kontrahent)
    koncowa = _faktura(k, "FV 2", 2)
    usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(
            koncowa,
            kontrahent,
            przychody=(KwotaKonta("700", Decimal("10000.00")),),
            vat=Decimal("2070.00"),
            zaliczki=(zal,),
        ),
    )
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_dekret_sprzedazy(k, zal, _DZIEN, "Pomyłka")
    assert blad.value.kod == "ksiegi.zaliczka_rozliczona"


def test_dekrety_sprzedazy_oddaje_pare_tylko_dla_zaksiegowanej(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    fv1 = _faktura(k, "FV 1", 1)
    fv2 = _faktura(k, "FV 2", 2)
    wynik = usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(fv1, kontrahent, przychody=(KwotaKonta("700", Decimal("1000.00")),), vat=Decimal("230.00")),
    )
    assert usluga.dekrety_sprzedazy(k, (fv1, fv2)) == ((fv1, wynik.dekret_id),)


def test_cofnieta_sprzedaz_nie_jest_czynna(k: Kontekst) -> None:
    kontrahent = _kontrahent(k)
    fv1 = _faktura(k, "FV 1", 1)
    usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(fv1, kontrahent, przychody=(KwotaKonta("700", Decimal("1000.00")),), vat=Decimal("230.00")),
    )
    usluga.cofnij_dekret_sprzedazy(k, fv1, _DZIEN, "Pomyłka w kwocie")
    assert usluga.dekrety_sprzedazy(k, (fv1,)) == ()


def test_lista_cofnieta_zaksiegowana_ponownie(k: Kontekst) -> None:
    # Po storno dekret listy nie jest czynny, więc lista księguje się od nowa i dostaje nowy dekret.
    _ustal_polityke(k, None)
    p = _lista(k)
    with transakcja(k.conn):
        pierwszy = usluga.zadekretuj_liste_plac_w_transakcji(k, p)
    usluga.cofnij_dekret_listy_plac(k, p.lista_plac_id, _DZIEN, "Pomyłka w kwocie")
    with transakcja(k.conn):
        drugi = usluga.zadekretuj_liste_plac_w_transakcji(k, p)
    assert drugi.id != pierwszy.id
    dekret_listy = k.conn.execute("SELECT dekret_id FROM lista_plac WHERE id = ?", (p.lista_plac_id,)).fetchone()
    assert dekret_listy[0] == drugi.id
    assert _zapisy(k, drugi.id) == sorted(
        [
            ("404", "WN", 1000000),
            ("405", "WN", 204800),
            ("230", "MA", 772900),
            ("225", "MA", 341900),
            ("224", "MA", 80000),
            ("240", "MA", 10000),
        ]
    )
    storno = k.conn.execute(
        "SELECT COUNT(*) FROM dekret WHERE koryguje_id = ? AND rodzaj_zapisu = 'storno'", (pierwszy.id,)
    ).fetchone()
    assert storno[0] == 1


def test_lista_z_czynnym_dekretem_nie_zmienia_dekretu(k: Kontekst) -> None:
    _ustal_polityke(k, None)
    kontrahent = _kontrahent(k)
    p = _lista(k)
    with transakcja(k.conn):
        wynik = usluga.zadekretuj_liste_plac_w_transakcji(k, p)
    with pytest.raises(Odmowa) as ponownie:
        with transakcja(k.conn):
            usluga.zadekretuj_liste_plac_w_transakcji(k, p)
    assert ponownie.value.kod == "ksiegi.dokument_ma_dekret"
    # Dekret innej faktury, żeby zmiana wskazania była zmianą na inną wartość, a nie na tę samą.
    inny = usluga.zadekretuj_sprzedaz(
        k,
        _sprzedaz(_faktura(k, "FV 1", 1), kontrahent, przychody=(KwotaKonta("700", Decimal("1000.00")),), vat=Decimal("0")),
    ).dekret_id
    assert inny is not None and inny != wynik.id
    with pytest.raises(Odmowa) as zmiana:
        with transakcja(k.conn):
            dopnij(k.conn, "lista_plac", p.lista_plac_id, {"dekret_id": inny})
    assert zmiana.value.kod == "baza.zapis_niezmienny"
