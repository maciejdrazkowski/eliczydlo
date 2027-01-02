"""Sprawozdanie okresu na prawdziwej bazie: przykłady 3.1 do 3.17 z opisu kroku N08-3-3.

Wartości oczekiwane przepisano z przykładów. Kod ich nie liczy. Dane są fikcyjne.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga, usluga_uklad
from eliczydlo.moduly.ksiegi.dane_dekret import PozycjaDekretu, RodzajDowodu, Strona, ZapiszDekret
from eliczydlo.moduly.ksiegi.dane_konto import DodajKonto, RodzajKonta, TypSalda, WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.dane_polityka import MetodaZapasow, UstalPolityke, WariantRzis, ZalacznikSprawozdania
from eliczydlo.moduly.ksiegi.dane_pozycje import POZA, PrzypiszKonto, StronaPrzypisania, Uklad
from eliczydlo.moduly.ksiegi.dane_rozrachunki import OtworzRozrachunek
from eliczydlo.moduly.ksiegi.dane_uklad import KwotaPorownawcza, Sprawozdanie, WierszSprawozdania, ZapiszPorownawcze
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)


def _firma(od: date = date(2026, 1, 1)) -> Firma:
    return Firma(id="firma-testowa", nazwa="Firma testowa", okresy=(OkresCech(okno=Okno(od, None), cechy=SPOLKA_ZOO),))


def _kontekst(conn: sqlite3.Connection, lata: tuple[int, ...], firma: Firma) -> Kontekst:
    k = dataclasses.replace(kontekst_testowy(conn), firma=firma, przepisy=PRZEPISY)
    for rok in lata:
        usluga.otworz_okres(
            k, OtworzOkres(str(rok), date(rok, 1, 1), date(rok, 12, 31), RodzajOkresu.ZWYKLY, None, None)
        )
    usluga.wczytaj_plan_wzorcowy(k, WczytajPlanWzorcowy())
    # Polityka od początku roku, z zał. 1 i wariantem porównawczym. Dane są fikcyjne.
    usluga.ustal_polityke(
        k,
        UstalPolityke(
            od=date(2026, 1, 1),
            uchwala_data=date(2025, 12, 15),
            uchwala_oznaczenie="Uchwała testowa 1/2025",
            zalacznik_sprawozdania=ZalacznikSprawozdania.ZAL_1,
            wariant_rzis=WariantRzis.POROWNAWCZY,
            odroczony_podatek=False,
            amortyzacja_podatkowa=False,
            prog_rmk=Decimal("1000.00"),
            leasing_podatkowy=False,
            rachunek_przeplywow=False,
            bez_sprawozdania_z_dzialalnosci=False,
            konto_emerytalne=None,
            metoda_wyceny="Wycena według wartości godziwej",
            metoda_zapasow=MetodaZapasow.WARTOSCIOWA,
            rezygnacja_z_ostroznosci=False,
            eksploatacja_od=date(2026, 7, 14),
            ochrona_danych="Dane chronione zgodnie z zasadami testowymi",
        ),
    )
    return k


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        yield _kontekst(conn, (2026, 2027), _firma())
    finally:
        conn.close()


def _poz(konto: str, strona: Strona, kwota: str) -> PozycjaDekretu:
    return PozycjaDekretu(konto=konto, strona=strona, kwota=Decimal(kwota))


def _dekret(k: Kontekst, dzien: str, pozycje: tuple[PozycjaDekretu, ...], numer: str) -> int:
    ujecie = date.fromisoformat(dzien)
    return usluga.zapisz_dekret(
        k,
        ZapiszDekret(
            data_operacji=ujecie,
            data_ujecia=ujecie,
            rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_WLASNY,
            numer_dowodu=numer,
            data_dowodu=None,
            opis=f"Dekret {numer}",
            osoba_odpowiedzialna="Anna",
            pozycje=pozycje,
        ),
    ).id


def _zapis(k: Kontekst, dekret_id: int, konto: str) -> int:
    wiersz = k.conn.execute(
        "SELECT z.id FROM zapis AS z JOIN konto AS kk ON kk.id = z.konto_id WHERE z.dekret_id = ? AND kk.numer = ?",
        (dekret_id, konto),
    ).fetchone()
    return int(wiersz[0])


def _otworz(k: Kontekst, zapis_id: int, termin: date | None = None) -> int:
    return usluga.otworz_rozrachunek(k, OtworzRozrachunek(zapis_id=zapis_id, kontrahent_id=None, termin=termin))


def _analityczne(k: Kontekst, symbol: str, nazwa: str) -> None:
    with transakcja(k.conn):
        usluga.konto_analityczne_w_transakcji(k, "200", symbol, nazwa)


def _okres_id(k: Kontekst, rok: int) -> int:
    return next(o.id for o in usluga.okresy_obrotowe(k) if o.okres.od.year == rok)


def _zamknij_rok(k: Kontekst, rok: int) -> None:
    # Zamknięcie ksiąg wpisuje rdzeń. Tu wystarczy wiersz, bo usługa czyta tylko księgę i daty.
    k.conn.execute(
        'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (\'handlowe\', ?, ?, \'2027-12-31T00:00:00.000Z\')',
        (date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
    )
    k.conn.commit()


def _konto_pomijane(numer: str) -> DodajKonto:
    # Konto wynikowe spoza planu wzorcowego, z obiema stronami, żeby przyjęło dekret.
    return DodajKonto(
        numer=numer,
        nazwa=f"Konto pomijane {numer}",
        rodzaj=RodzajKonta.WYNIKOWE,
        typ_salda=TypSalda.DWUSTRONNE,
        w_dniu=False,
    )


def _wiersz(s: Sprawozdanie, kod: str) -> WierszSprawozdania:
    return next(w for w in (*s.aktywa, *s.pasywa, *s.rzis) if w.kod == kod)


def _z(k: Kontekst) -> None:
    # Zestaw Z z opisu: w 2026 bilans na 31.12 i RZiS, wynik 5 000 − 1 500 = 3 500.
    _dekret(
        k,
        "2026-03-01",
        (
            _poz("130", Strona.WN, "8000.00"),
            _poz("200", Strona.WN, "1230.00"),
            _poz("222", Strona.WN, "115.00"),
            _poz("402", Strona.WN, "1500.00"),
            _poz("210", Strona.MA, "615.00"),
            _poz("221", Strona.MA, "230.00"),
            _poz("800", Strona.MA, "5000.00"),
            _poz("700", Strona.MA, "5000.00"),
        ),
        "Z",
    )


def _zapis_2027(k: Kontekst) -> None:
    # Rok 2027 musi mieć zapis, inaczej usługa odmawia, zanim policzy cokolwiek.
    _dekret(k, "2027-02-01", (_poz("130", Strona.WN, "100.00"), _poz("800", Strona.MA, "100.00")), "2027")


def _wpisz_porownawcze(k: Kontekst, okres_id: int) -> None:
    usluga.zapisz_porownawcze(
        k,
        ZapiszPorownawcze(
            okres_id,
            (
                KwotaPorownawcza("AKT.B.III.1.c.1", Decimal("100.00")),
                KwotaPorownawcza("PAS.A.I", Decimal("100.00")),
            ),
        ),
    )


def test_3_1_rok_2027_z_zamknietym_2026(k: Kontekst) -> None:
    # Bilans 31.12.2027 i 31.12.2026, RZiS 2027 i 2026. Poprzedni rok zamknięty.
    # Oczekiwane: 130 poprzedni 8 000,00 i POR.A.I poprzedni 5 000,00, bieżący bilans 100,00.
    _z(k)
    _zapis_2027(k)
    _zamknij_rok(k, 2026)
    s = usluga.sprawozdanie_finansowe(k, _okres_id(k, 2027))
    assert s.dzien == date(2027, 12, 31)
    assert _wiersz(s, "akt_b_iii_1_c_1").biezacy == Decimal("100.00")
    assert _wiersz(s, "akt_b_iii_1_c_1").poprzedni == Decimal("8000.00")
    assert _wiersz(s, "por_a_i").poprzedni == Decimal("5000.00")
    assert s.uwagi == ()


def test_3_2_dzien_30_06_2027(k: Kontekst) -> None:
    # Dzień 30.06.2027: bilans 31.12.2026, RZiS 1.01 do 30.06.2026. Wrzesień 2026 (700 Ma 100) jest po 30.06,
    # więc RZiS poprzedni zostaje 5 000,00, a bilans 31.12.2026 ma 8 100,00.
    _z(k)
    _dekret(k, "2026-09-01", (_poz("130", Strona.WN, "100.00"), _poz("700", Strona.MA, "100.00")), "WRZ")
    _zapis_2027(k)
    s = usluga.sprawozdanie_finansowe(k, _okres_id(k, 2027), date(2027, 6, 30))
    assert s.dzien == date(2027, 6, 30)
    assert _wiersz(s, "por_a_i").poprzedni == Decimal("5000.00")
    assert _wiersz(s, "akt_b_iii_1_c_1").poprzedni == Decimal("8100.00")


def test_3_3_dzien_29_02_2028(k: Kontekst) -> None:
    # Dzień 29.02.2028: RZiS poprzedni 1.01 do 28.02.2027. Marcowy dekret 2027 (700 Ma 50) nie wchodzi.
    usluga.otworz_okres(k, OtworzOkres("2028", date(2028, 1, 1), date(2028, 12, 31), RodzajOkresu.ZWYKLY, None, None))
    _dekret(k, "2027-02-01", (_poz("130", Strona.WN, "100.00"), _poz("700", Strona.MA, "100.00")), "LUT")
    _dekret(k, "2027-03-01", (_poz("130", Strona.WN, "50.00"), _poz("700", Strona.MA, "50.00")), "MAR")
    _dekret(k, "2028-01-10", (_poz("130", Strona.WN, "10.00"), _poz("800", Strona.MA, "10.00")), "2028")
    s = usluga.sprawozdanie_finansowe(k, _okres_id(k, 2028), date(2028, 2, 29))
    assert _wiersz(s, "por_a_i").poprzedni == Decimal("100.00")


def test_3_4_zestaw_z_przed_i_po_zamknieciu(k: Kontekst) -> None:
    # Zestaw Z przed zamknięciem i po zamknięciu roku: ten sam wynik 3 500,00 i suma 9 345,00.
    _z(k)
    id_2026 = _okres_id(k, 2026)
    przed = usluga.sprawozdanie_finansowe(k, id_2026)
    suma_przed = usluga.wielkosci_bilansowe(k, id_2026).suma_aktywow
    _zamknij_rok(k, 2026)
    po = usluga.sprawozdanie_finansowe(k, id_2026)
    assert _wiersz(przed, "pas_a_vi").biezacy == Decimal("3500.00")
    assert _wiersz(po, "pas_a_vi").biezacy == Decimal("3500.00")
    assert suma_przed == Decimal("9345.00")
    assert usluga.wielkosci_bilansowe(k, id_2026).suma_aktywow == Decimal("9345.00")


def test_3_5_konto_200_dwie_strony(k: Kontekst) -> None:
    # Konto 200: kontrahent A Wn 500, kontrahent B Ma 200. Należności 500,00 i zobowiązania 200,00.
    _analityczne(k, "A", "Kontrahent A")
    _analityczne(k, "B", "Kontrahent B")
    _dekret(k, "2026-01-05", (_poz("200.A", Strona.WN, "500.00"), _poz("700", Strona.MA, "500.00")), "FV 1")
    _dekret(k, "2026-01-06", (_poz("401", Strona.WN, "200.00"), _poz("200.B", Strona.MA, "200.00")), "FV 2")
    s = usluga.sprawozdanie_finansowe(k, _okres_id(k, 2026))
    assert _wiersz(s, "akt_b_ii_3_a_1").biezacy == Decimal("500.00")
    assert _wiersz(s, "pas_b_iii_3_i").biezacy == Decimal("200.00")


def test_3_6_rozrachunki_299_przy_saldzie_300(k: Kontekst) -> None:
    # Rozrachunki 299 przy saldzie 300: ksiegi.rozrachunki_niezgodne, różnica 1,00.
    _analityczne(k, "A", "Kontrahent A")
    pozycje = (_poz("200.A", Strona.WN, "299.00"), _poz("700", Strona.MA, "299.00"))
    _otworz(k, _zapis(k, _dekret(k, "2026-01-05", pozycje, "FV 1"), "200.A"))
    _dekret(k, "2026-01-06", (_poz("200.A", Strona.WN, "1.00"), _poz("700", Strona.MA, "1.00")), "FV 2")
    with pytest.raises(Odmowa) as blad:
        usluga.sprawozdanie_finansowe(k, _okres_id(k, 2026))
    assert blad.value.kod == "ksiegi.rozrachunki_niezgodne"
    assert "1,00" in blad.value.komunikat


def test_3_6_rozrachunki_301_przy_saldzie_300(k: Kontekst) -> None:
    # Rozrachunki 301 przy saldzie 300: ksiegi.rozrachunki_niezgodne, różnica 1,00.
    _analityczne(k, "A", "Kontrahent A")
    pozycje = (_poz("200.A", Strona.WN, "301.00"), _poz("700", Strona.MA, "301.00"))
    _otworz(k, _zapis(k, _dekret(k, "2026-01-05", pozycje, "FV 1"), "200.A"))
    _dekret(k, "2026-01-06", (_poz("130", Strona.WN, "1.00"), _poz("200.A", Strona.MA, "1.00")), "WP 2")
    with pytest.raises(Odmowa) as blad:
        usluga.sprawozdanie_finansowe(k, _okres_id(k, 2026))
    assert blad.value.kod == "ksiegi.rozrachunki_niezgodne"
    assert "1,00" in blad.value.komunikat


def test_3_7_brak_zapisow_w_roku(k: Kontekst) -> None:
    # 2027 bez zapisów: odmowa, a nie zero.
    with pytest.raises(Odmowa) as blad:
        usluga.sprawozdanie_finansowe(k, _okres_id(k, 2027))
    assert blad.value.kod == "ksiegi.brak_zapisow_okresu"


def test_3_8_niezamkniety_poprzedni_rok(k: Kontekst) -> None:
    # 2026 niezamknięty: sprawozdanie na 30.06.2027 powstaje z uwagą. Po zamknięciu 2026 uwagi nie ma.
    _z(k)
    _zapis_2027(k)
    przed = usluga.sprawozdanie_finansowe(k, _okres_id(k, 2027), date(2027, 6, 30))
    assert przed.uwagi == ("Poprzedni rok nie jest zamknięty, kwoty mogą się zmienić.",)
    _zamknij_rok(k, 2026)
    po = usluga.sprawozdanie_finansowe(k, _okres_id(k, 2027), date(2027, 6, 30))
    assert po.uwagi == ()


def test_3_9_konto_bez_pozycji(k: Kontekst) -> None:
    # Konto 840 Ma 50 bez pozycji w układzie: ksiegi.konto_bez_pozycji z tym kontem na liście.
    _dekret(k, "2026-01-05", (_poz("130", Strona.WN, "50.00"), _poz("840", Strona.MA, "50.00")), "RZ 1")
    with pytest.raises(Odmowa) as blad:
        usluga.sprawozdanie_finansowe(k, _okres_id(k, 2026))
    assert blad.value.kod == "ksiegi.konto_bez_pozycji"
    assert "840" in blad.value.komunikat


def test_3_10_pierwszy_okres_bez_kolumny_poprzedniej(k: Kontekst) -> None:
    # Początek DZIALALNOSC: kolumny poprzedniej nie ma. Początek KSIEGI (KPiR przed rokiem) też jej nie daje.
    _z(k)
    s = usluga.sprawozdanie_finansowe(k, _okres_id(k, 2026))
    assert _wiersz(s, "akt_b_iii_1_c_1").poprzedni is None
    firma_kpir = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(date(2020, 1, 1), date(2025, 12, 31)), cechy=KPIR),
            OkresCech(okno=Okno(date(2026, 1, 1), None), cechy=SPOLKA_ZOO),
        ),
    )
    kpir = dataclasses.replace(k, firma=firma_kpir)
    s_kpir = usluga.sprawozdanie_finansowe(kpir, _okres_id(kpir, 2026))
    assert _wiersz(s_kpir, "akt_b_iii_1_c_1").poprzedni is None


def test_3_11_poczatek_brak(k: Kontekst) -> None:
    # Początek BRAK: bez wpisanych kwot odmowa, a z wpisanymi kolumna z sumą 100,00.
    bez_poprzedniego = dataclasses.replace(k, firma=_firma(date(2020, 1, 1)))
    _z(bez_poprzedniego)
    with pytest.raises(Odmowa) as blad:
        usluga.sprawozdanie_finansowe(bez_poprzedniego, _okres_id(bez_poprzedniego, 2026))
    assert blad.value.kod == "ksiegi.brak_roku_poprzedniego"
    _wpisz_porownawcze(bez_poprzedniego, _okres_id(bez_poprzedniego, 2026))
    s = usluga.sprawozdanie_finansowe(bez_poprzedniego, _okres_id(bez_poprzedniego, 2026))
    assert _wiersz(s, "akt_b").poprzedni == Decimal("100.00")


def test_3_12_brak_analogicznego_okresu(k: Kontekst) -> None:
    # Jak 3.11 z kwotami, dzień 30.06: RZiS za te same dni poprzedniego roku nie da się wyliczyć z danych rocznych.
    bez_poprzedniego = dataclasses.replace(k, firma=_firma(date(2020, 1, 1)))
    _z(bez_poprzedniego)
    _wpisz_porownawcze(bez_poprzedniego, _okres_id(bez_poprzedniego, 2026))
    with pytest.raises(Odmowa) as blad:
        usluga.sprawozdanie_finansowe(bez_poprzedniego, _okres_id(bez_poprzedniego, 2026), date(2026, 6, 30))
    assert blad.value.kod == "ksiegi.brak_analogicznego_okresu"


def test_3_13_wpis_gdy_poprzedni_rok_w_programie(tmp_path: Path) -> None:
    # Poprzedni rok jest w programie, więc wpis porównawczy jest zbędny.
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        k = _kontekst(conn, (2025, 2026), _firma(date(2020, 1, 1)))
        with pytest.raises(Odmowa) as blad:
            _wpisz_porownawcze(k, _okres_id(k, 2026))
        assert blad.value.kod == "ksiegi.porownawcze_zbedne"
    finally:
        conn.close()


def test_3_14_dzien_poza_okresem(k: Kontekst) -> None:
    # Dzień 1.01.2028 dla roku 2027: odmowa z polem dzien.
    _zapis_2027(k)
    with pytest.raises(Odmowa) as blad:
        usluga.sprawozdanie_finansowe(k, _okres_id(k, 2027), date(2028, 1, 1))
    assert blad.value.kod == "ksiegi.dzien_poza_okresem"
    assert blad.value.pole == "dzien"


def test_3_15_wielkosci_bilansowe(k: Kontekst) -> None:
    # Dla Z: aktywa 9 345,00 i przychody 5 000,00.
    _z(k)
    wielkosci = usluga.wielkosci_bilansowe(k, _okres_id(k, 2026))
    assert wielkosci.suma_aktywow == Decimal("9345.00")
    assert wielkosci.przychody_netto == Decimal("5000.00")


def test_3_16_konto_poza_w_wariancie_porownawczym(k: Kontekst) -> None:
    # Konta 550 i 490 nie są w planie wzorcowym, więc dodaje się je i przypisuje do POZA. Nie ma odmowy o braku pozycji.
    _z(k)
    wn = usluga.dodaj_konto(k, _konto_pomijane("550"))
    ma = usluga.dodaj_konto(k, _konto_pomijane("490"))
    usluga.przypisz_konto(k, PrzypiszKonto(wn.id, Uklad.RZIS_POR, StronaPrzypisania.WN, POZA, None, False))
    usluga.przypisz_konto(k, PrzypiszKonto(ma.id, Uklad.RZIS_POR, StronaPrzypisania.MA, POZA, None, False))
    _dekret(k, "2026-04-01", (_poz("550", Strona.WN, "100.00"), _poz("490", Strona.MA, "100.00")), "POZ")
    s = usluga.sprawozdanie_finansowe(k, _okres_id(k, 2026))
    assert _wiersz(s, "por_a_i").biezacy == Decimal("5000.00")


def test_3_17_dwa_rozrachunki_bez_terminu(k: Kontekst) -> None:
    # Dwa rozrachunki bez terminu: uwaga z liczbą 2, a kwoty idą do 12 miesięcy.
    _analityczne(k, "A", "Kontrahent A")
    for nr, (dzien, kwota) in enumerate((("2026-01-05", "500.00"), ("2026-01-06", "300.00")), start=1):
        pozycje = (_poz("200.A", Strona.WN, kwota), _poz("700", Strona.MA, kwota))
        _otworz(k, _zapis(k, _dekret(k, dzien, pozycje, f"FV {nr}"), "200.A"))
    s = usluga.sprawozdanie_finansowe(k, _okres_id(k, 2026))
    assert s.uwagi == ("2 rozrachunków nie ma terminu; pokazano je jako płatne do 12 miesięcy.",)
    assert _wiersz(s, "akt_b_ii_3_a_1").biezacy == Decimal("800.00")


def test_usluga_uklad_nie_importuje_kategorii_ani_sprawozdania() -> None:
    # Test importu z opisu: moduł sprawozdania nie sięga po kategorię ani po starą usługę sprawozdania.
    zrodlo = Path(usluga_uklad.__file__).read_text(encoding="utf-8")
    assert "usluga_kategoria" not in zrodlo
    assert "usluga_sprawozdanie" not in zrodlo
