"""Zestawienia ksiąg na prawdziwej bazie: przykłady 5.1 do 5.16 z opisu kroku N08-1-5 i stała liczba zapytań.

Wartości z opisu są w komentarzu nad testem. Przykłady 5.9, 5.10 i 5.12 sprawdzają samą regułę uzgodnienia
na podanych kwotach, bo w bazie nie da się ich ułożyć bez sztucznych dekretów.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga, usluga_dekret
from eliczydlo.moduly.ksiegi.dane_dekret import (
    PozycjaDekretu,
    RodzajDowodu,
    StornujDekret,
    Strona,
    WprowadzBilansOtwarcia,
    ZapiszDekret,
    ZrodloDekretu,
)
from eliczydlo.moduly.ksiegi.dane_konto import DodajKonto, WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.dane_zestawienie import (
    DaneUzgodnienia,
    FiltrDziennika,
    KontoZSaldem,
    PokazDziennik,
    WierszZestawienia,
    Zestawienie,
)
from eliczydlo.moduly.ksiegi.reguly_zestawienie import WYBOR_UZGODNIENIE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
_ZEGAR = datetime(2027, 3, 10, 12, 0, tzinfo=UTC)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _poz(konto: str, strona: Strona, kwota: str) -> PozycjaDekretu:
    return PozycjaDekretu(konto=konto, strona=strona, kwota=Decimal(kwota))


def _zapisz(k: Kontekst, data: date, numer: str, pozycje: tuple[PozycjaDekretu, ...]) -> int:
    p = ZapiszDekret(
        data_operacji=data,
        data_ujecia=data,
        rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_OBCY,
        numer_dowodu=numer,
        data_dowodu=None,
        opis=f"Dekret {numer}",
        osoba_odpowiedzialna="Anna",
        pozycje=pozycje,
    )
    return usluga.zapisz_dekret(k, p).id


def _okres_id(k: Kontekst, rok: int) -> int:
    return next(o.id for o in usluga.okresy_obrotowe(k) if o.okres.od.year == rok)


def _zamknij_rok(k: Kontekst, rok: int) -> None:
    # Zamknięcie ksiąg wpisuje rdzeń. Tu wystarczy wiersz, bo usługa czyta tylko księgę i daty.
    k.conn.execute(
        'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (\'handlowe\', ?, ?, \'2027-12-31T00:00:00.000Z\')',
        (date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
    )
    k.conn.commit()


def _dane_lutego(k: Kontekst) -> int:
    """Dane wspólne z przykładów: BO 130 i 800 po 5000, styczeń, luty. Zwraca id dekretu kosztu z lutego."""
    usluga.wprowadz_bilans_otwarcia(
        k,
        WprowadzBilansOtwarcia(
            okres_obrotowy_id=_okres_id(k, 2027),
            inwentarz_z_dnia=date(2026, 12, 31),
            osoba_odpowiedzialna="Anna",
            pozycje=(_poz("130", Strona.WN, "5000.00"), _poz("800", Strona.MA, "5000.00")),
        ),
    )
    _zapisz(
        k,
        date(2027, 1, 10),
        "FV 1",
        (_poz("200", Strona.WN, "2460.00"), _poz("700", Strona.MA, "2000.00"), _poz("221", Strona.MA, "460.00")),
    )
    _zapisz(k, date(2027, 2, 5), "FV 2", (_poz("130", Strona.WN, "2460.00"), _poz("200", Strona.MA, "2460.00")))
    return _zapisz(k, date(2027, 2, 6), "FV 3", (_poz("402", Strona.WN, "500.00"), _poz("130", Strona.MA, "500.00")))


def _wiersz(zest: Zestawienie, konto: str) -> WierszZestawienia:
    return next(w for w in zest.wiersze if w.konto == konto)


def _konto_z_saldem(wiersze: tuple[KontoZSaldem, ...], numer: str) -> KontoZSaldem:
    return next(w for w in wiersze if w.konto.numer == numer)


def _dane_uzgodnienia(**zmiany: object) -> DaneUzgodnienia:
    bazowe = DaneUzgodnienia(
        dziennik_wn=Decimal("5420.00"),
        dziennik_ma=Decimal("5420.00"),
        zestawienie_wn=Decimal("5420.00"),
        zestawienie_ma=Decimal("5420.00"),
        bo_wn=Decimal("5000.00"),
        bo_ma=Decimal("5000.00"),
        saldo_wn=Decimal("7460.00"),
        saldo_ma=Decimal("7460.00"),
        dekretow=4,
        luki_przeniesione=0,
        najwyzszy_numer=4,
        roboczych=0,
    )
    return dataclasses.replace(bazowe, **zmiany)


def _uzgodnij_regule(dane: DaneUzgodnienia) -> Obliczenie:
    return policz(WYBOR_UZGODNIENIE, dane, cechy=SPOLKA_ZOO, na_dzien=date(2027, 2, 28), przepisy=PRZEPISY)


@pytest.fixture
def firma(tmp_path: Path) -> Iterator[Callable[..., Kontekst]]:
    conn = baza_testowa(tmp_path / "firma.sqlite")

    def otworz(*lata: int, zegar: datetime = _ZEGAR) -> Kontekst:
        f = Firma(
            id="firma-zoo",
            nazwa="Spółka testowa",
            okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_ZOO),),
        )
        k = dataclasses.replace(kontekst_testowy(conn), firma=f, przepisy=PRZEPISY, zegar=Zegar(zegar))
        usluga.wczytaj_plan_wzorcowy(k, WczytajPlanWzorcowy())
        for rok in lata:
            usluga.otworz_okres(
                k, OtworzOkres(str(rok), date(rok, 1, 1), date(rok, 12, 31), RodzajOkresu.ZWYKLY, None, None)
            )
        return k

    yield otworz
    conn.close()


# --- Przykłady 5.1 do 5.16 ---


def test_5_1_saldo_konta_130_w_lutym(firma: Callable[..., Kontekst]) -> None:
    # 5000 + 2460 − 500 = saldo Wn 6960,00.
    k = firma(2027)
    _dane_lutego(k)
    assert _wiersz(usluga.zestawienie_obrotow_i_sald(k, Okres.miesiac(2027, 2)), "130").saldo_wn == Decimal("6960.00")


def test_5_2_konto_200_w_lutym_zero(firma: Callable[..., Kontekst]) -> None:
    # Obroty lutego Ma 2460; narastająco 2460 i 2460; saldo 0.
    k = firma(2027)
    _dane_lutego(k)
    w = _wiersz(usluga.zestawienie_obrotow_i_sald(k, Okres.miesiac(2027, 2)), "200")
    assert (w.obroty_ma, w.narastajaco_wn, w.narastajaco_ma) == (Decimal("2460"), Decimal("2460"), Decimal("2460"))
    assert (w.saldo_wn, w.saldo_ma) == (Decimal("0"), Decimal("0"))


def test_5_3_razem_sald_na_koniec_lutego_rowne(firma: Callable[..., Kontekst]) -> None:
    # Wn 6960 + 500 = 7460; Ma 5000 + 2000 + 460 = 7460.
    k = firma(2027)
    _dane_lutego(k)
    razem = usluga.zestawienie_obrotow_i_sald(k, Okres.miesiac(2027, 2)).razem
    assert (razem.saldo_wn, razem.saldo_ma) == (Decimal("7460"), Decimal("7460"))


def test_5_4_dziennik_lutego_narastajaco_i_bo_w_otwarciu(firma: Callable[..., Kontekst]) -> None:
    # Obroty lutego 2960 i 2960; narastająco 5420 na każdej stronie; BO 5000 tylko w `otwarcie`.
    k = firma(2027)
    _dane_lutego(k)
    d = usluga.dziennik(k, PokazDziennik(okres=Okres.miesiac(2027, 2)))
    assert (d.obroty_wn, d.obroty_ma, d.narastajaco_wn, d.narastajaco_ma) == (
        Decimal("2960"),
        Decimal("2960"),
        Decimal("5420"),
        Decimal("5420"),
    )
    assert len(d.otwarcie) == 2
    assert all(w.bilans_otwarcia for w in d.otwarcie)
    assert not any(w.bilans_otwarcia for w in d.wiersze)
    assert sum(w.wn for w in d.otwarcie) == Decimal("5000")


def test_5_5_storno_kosztu_w_lutym_obrot_402_zero(firma: Callable[..., Kontekst]) -> None:
    # Storno 500 w lutym: 500 − 500, obrót 402 Wn 0.
    k = firma(2027)
    id_kosztu = _dane_lutego(k)
    usluga.stornuj_dekret(k, StornujDekret(dekret_id=id_kosztu, data_ujecia=date(2027, 2, 20), powod="Pomyłka"))
    assert _wiersz(usluga.zestawienie_obrotow_i_sald(k, Okres.miesiac(2027, 2)), "402").obroty_wn == Decimal("0")


def test_5_6_rok_2028_przed_zamknieciem_2027_wynik_na_860(firma: Callable[..., Kontekst]) -> None:
    # Wynik 2000 − 500 = 1500: BO 860 Ma 1500, konta 700 i 402 zerem, bo_wstepny prawda.
    k = firma(2027, 2028)
    _dane_lutego(k)
    zest = usluga.zestawienie_obrotow_i_sald(k, Okres.miesiac(2028, 1))
    assert zest.bo_wstepny is True
    assert _wiersz(zest, "860").bo_ma == Decimal("1500.00")
    assert not [w for w in zest.wiersze if w.konto in ("700", "402") and (w.bo_wn or w.bo_ma)]


def test_5_7_rok_2028_po_zamknieciu_2027_te_same_kwoty(firma: Callable[..., Kontekst]) -> None:
    # Przeniesienie 1500 na 860 Ma (w tej samej wysokości); bo_wstepny fałsz, kwoty te same.
    k = firma(2027, 2028)
    _dane_lutego(k)
    with transakcja(k.conn):
        usluga_dekret.zapisz_dekret_w_transakcji(
            k,
            ZapiszDekret(
                data_operacji=date(2027, 12, 31),
                data_ujecia=date(2027, 12, 31),
                rodzaj_dowodu=RodzajDowodu.WEWNETRZNY,
                numer_dowodu="PW 2027",
                data_dowodu=None,
                opis="Przeniesienie wyniku",
                osoba_odpowiedzialna="Anna",
                pozycje=(_poz("700", Strona.WN, "2000.00"), _poz("402", Strona.MA, "500.00"), _poz("860", Strona.MA, "1500.00")),
            ),
            ZrodloDekretu.PRZENIESIENIE_WYNIKU,
        )
    _zamknij_rok(k, 2027)
    zest = usluga.zestawienie_obrotow_i_sald(k, Okres.miesiac(2028, 1))
    assert zest.bo_wstepny is False
    assert _wiersz(zest, "860").bo_ma == Decimal("1500.00")


def test_5_8_uzgodnienie_bezbledne(firma: Callable[..., Kontekst]) -> None:
    # 4 dekrety z BO, numer 4, luki 0, robocze 0; dziennik 5420 i zestawienie 5420: bezbledne prawda.
    k = firma(2027)
    _dane_lutego(k)
    obl = usluga.uzgodnij(k, Okres.miesiac(2027, 2))
    assert obl.kwota("najwyzszy_numer").wartosc == Decimal("4")
    assert obl.ustalenie("bezbledne").wartosc is True


def test_5_9_dziennik_wn_o_grosz_inny_nie_zgadza_sie() -> None:
    # Dziennik Wn 5420,01; zestawienie 5419,99: dziennik_zgodny_wn fałsz.
    obl = _uzgodnij_regule(
        _dane_uzgodnienia(dziennik_wn=Decimal("5420.01"), zestawienie_wn=Decimal("5419.99"))
    )
    assert obl.ustalenie("dziennik_zgodny_wn").wartosc is False


def test_5_10_numeracja_i_robocze_nie_zgadzaja_sie() -> None:
    # 4 dekrety, numer 5, luki 0; osobno 1 roboczy: numeracja_ciagla fałsz, bez_roboczych fałsz.
    obl = _uzgodnij_regule(_dane_uzgodnienia(najwyzszy_numer=5, roboczych=1))
    assert obl.ustalenie("numeracja_ciagla").wartosc is False
    assert obl.ustalenie("bez_roboczych").wartosc is False


def test_5_11_okres_przez_dwa_lata_odmowa(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    with pytest.raises(Odmowa) as blad:
        usluga.zestawienie_obrotow_i_sald(k, Okres(date(2027, 12, 1), date(2028, 1, 31)))
    assert blad.value.kod == "ksiegi.okres_poza_rokiem"


def test_5_12_luki_przenosza_numeracje_ciagla() -> None:
    # 4 dekrety, luki 1, numer 5: 4 + 1 = 5, numeracja ciągła prawda.
    obl = _uzgodnij_regule(_dane_uzgodnienia(luki_przeniesione=1, najwyzszy_numer=5))
    assert obl.ustalenie("numeracja_ciagla").wartosc is True


def test_5_13_razem_lutego_cztery_pary_rowne(firma: Callable[..., Kontekst]) -> None:
    # BO 5000 i 5000; obroty 2960 i 2960; narastająco 5420 i 5420; saldo 7460 i 7460.
    k = firma(2027)
    _dane_lutego(k)
    r = usluga.zestawienie_obrotow_i_sald(k, Okres.miesiac(2027, 2)).razem
    assert (r.bo_wn, r.bo_ma) == (Decimal("5000"), Decimal("5000"))
    assert (r.obroty_wn, r.obroty_ma) == (Decimal("2960"), Decimal("2960"))
    assert (r.narastajaco_wn, r.narastajaco_ma) == (Decimal("5420"), Decimal("5420"))
    assert (r.saldo_wn, r.saldo_ma) == (Decimal("7460"), Decimal("7460"))


def test_5_14_liczba_wpisow_po_stornie_i_poprawce(firma: Callable[..., Kontekst]) -> None:
    # Styczeń 1; luty po stornie kosztu 1 (zapłata zostaje); po poprawce 2. BO się nie liczy.
    k = firma(2027)
    id_kosztu = _dane_lutego(k)
    assert usluga.liczba_wpisow(k, Okres.miesiac(2027, 1)) == 1
    usluga.stornuj_dekret(k, StornujDekret(dekret_id=id_kosztu, data_ujecia=date(2027, 2, 20), powod="Pomyłka"))
    assert usluga.liczba_wpisow(k, Okres.miesiac(2027, 2)) == 1
    usluga.zapisz_dekret(
        k,
        ZapiszDekret(
            data_operacji=date(2027, 2, 21),
            data_ujecia=date(2027, 2, 21),
            rodzaj_dowodu=RodzajDowodu.KORYGUJACY,
            numer_dowodu="KOR 1",
            data_dowodu=None,
            opis="Poprawka kosztu",
            osoba_odpowiedzialna="Anna",
            pozycje=(_poz("402", Strona.WN, "500.00"), _poz("130", Strona.MA, "500.00")),
            koryguje_id=id_kosztu,
            powod_korekty="Pomyłka w opisie",
        ),
    )
    assert usluga.liczba_wpisow(k, Okres.miesiac(2027, 2)) == 2


def test_5_15_konta_z_saldami_na_28_02(firma: Callable[..., Kontekst]) -> None:
    # 130 jak w 5.1; konto 750 bez zapisów ma zera; 55 kont bez analityk.
    k = firma(2027)
    _dane_lutego(k)
    wiersze = usluga.konta_z_saldami(k, date(2027, 2, 28))
    assert len(wiersze) == 55
    assert _konto_z_saldem(wiersze, "130").saldo_wn == Decimal("6960")
    assert _konto_z_saldem(wiersze, "750").saldo_wn == Decimal("0")
    assert _konto_z_saldem(wiersze, "750").obroty_ma == Decimal("0")


def test_5_16_filtr_stornowane_pokazuje_zapisy_z_numerem_storna(firma: Callable[..., Kontekst]) -> None:
    # Po 5.5: jeden dekret wystornowany (dwa zapisy), sumy całego lutego: 2460 i 2460.
    k = firma(2027)
    id_kosztu = _dane_lutego(k)
    storno = usluga.stornuj_dekret(k, StornujDekret(dekret_id=id_kosztu, data_ujecia=date(2027, 2, 20), powod="Pomyłka"))
    d = usluga.dziennik(k, PokazDziennik(okres=Okres.miesiac(2027, 2), filtr=FiltrDziennika.STORNOWANE))
    assert len(d.wiersze) == 2
    assert {w.dekret_id for w in d.wiersze} == {id_kosztu}
    assert all(w.wystornowany_przez is not None and w.wystornowany_przez.numer == storno.numer for w in d.wiersze)
    assert d.ile_stornowanych == 1
    assert (d.obroty_wn, d.obroty_ma) == (Decimal("2460"), Decimal("2460"))
    assert d.uwagi == ("Sumy obejmują cały okres.",)


# --- Pozostałe punkty kroku: karta konta, salda pomocnicze, stała liczba zapytań ---


def test_karta_konta_130_saldo_poczatkowe_i_koncowe(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    _dane_lutego(k)
    karta = usluga.karta_konta(k, "130", Okres.miesiac(2027, 2))
    assert (karta.saldo_poczatkowe, karta.saldo_koncowe) == (Decimal("5000"), Decimal("6960"))
    assert len(karta.wiersze) == 2


def test_salda_pomocnicze_syntetyka_netto_rowna_saldu(firma: Callable[..., Kontekst]) -> None:
    # 200.A Wn 300, 200.B Ma 100: suma Wn 300, suma Ma 100, netto 200 to saldo syntetyki.
    k = firma(2027)
    usluga.dodaj_konto(k, DodajKonto(numer="200.A", nazwa="Kontrahent A", rodzaj=None, typ_salda=None, w_dniu=None))
    usluga.dodaj_konto(k, DodajKonto(numer="200.B", nazwa="Kontrahent B", rodzaj=None, typ_salda=None, w_dniu=None))
    _zapisz(
        k,
        date(2027, 3, 1),
        "FV 9",
        (_poz("200.A", Strona.WN, "300.00"), _poz("200.B", Strona.MA, "100.00"), _poz("210", Strona.MA, "200.00")),
    )
    grupa = next(g for g in usluga.salda_pomocnicze(k, date(2027, 3, 10)) if g.syntetyka == "200")
    assert (grupa.suma_wn, grupa.suma_ma) == (Decimal("300"), Decimal("100"))
    assert grupa.suma_wn - grupa.suma_ma == Decimal("200")


def _wstaw_dekrety(k: Kontekst, od: int, do: int) -> None:
    # Dekrety wpisuje się wprost do tabel, bo test mierzy zapytania odczytu, a nie zapis.
    okres_id = _okres_id(k, 2027)
    wn = usluga.konto(k, "130").id
    ma = usluga.konto(k, "200").id
    with transakcja(k.conn):
        for numer in range(od, do):
            kursor = k.conn.execute(
                "INSERT INTO dekret (okres_obrotowy_id, numer, data_operacji, data_ujecia, data_zaksiegowania, "
                "rodzaj_dowodu, numer_dowodu, opis, zrodlo, rodzaj_zapisu, zatwierdzono, utworzono) "
                "VALUES (?, ?, '2027-02-10', '2027-02-10', '2027-02-10', 'ZEWNETRZNY_OBCY', ?, 'Zakup', "
                "'RECZNY', 'pierwotny', '2027-02-10T12:00:00.000Z', '2027-02-10T12:00:00.000Z')",
                (okres_id, numer, f"FV {numer}"),
            )
            dekret_id = kursor.lastrowid
            k.conn.execute(
                "INSERT INTO zapis (dekret_id, lp, konto_id, strona, kwota_gr, utworzono) "
                "VALUES (?, 1, ?, 'WN', 10000, '2027-02-10T12:00:00.000Z')",
                (dekret_id, wn),
            )
            k.conn.execute(
                "INSERT INTO zapis (dekret_id, lp, konto_id, strona, kwota_gr, utworzono) "
                "VALUES (?, 2, ?, 'MA', 10000, '2027-02-10T12:00:00.000Z')",
                (dekret_id, ma),
            )


def _liczba_zapytan(k: Kontekst, wywolanie: Callable[[], object]) -> int:
    zapytania: list[str] = []
    k.conn.set_trace_callback(zapytania.append)
    try:
        wywolanie()
    finally:
        k.conn.set_trace_callback(None)
    return len(zapytania)


def test_dziennik_stala_liczba_zapytan_przy_10000_dekretow(firma: Callable[..., Kontekst]) -> None:
    # Liczba zapytań dziennika nie zależy od liczby dekretów: 100 i 10 000 dają tyle samo.
    k = firma(2027)
    _wstaw_dekrety(k, 100, 200)
    okres = Okres.miesiac(2027, 2)
    mala = _liczba_zapytan(k, lambda: usluga.dziennik(k, PokazDziennik(okres=okres)))
    _wstaw_dekrety(k, 200, 10000)
    duza = _liczba_zapytan(k, lambda: usluga.dziennik(k, PokazDziennik(okres=okres)))
    assert mala == duza
    # 9900 dekretów po dwa zapisy w lutym, bez filtra.
    assert len(usluga.dziennik(k, PokazDziennik(okres=okres)).wiersze) == 19800
