"""Zaliczki uproszczone w PIT: wybór zeznania, podatek z jednej dwunastej, obniżka składką i odmowy.

Wartości oczekiwane liczone ręcznie z art. 44 ust. 6, bez użycia funkcji testowanych.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_uproszczona
from eliczydlo.moduly.pit.dane_uproszczone import DaneUproszczonej, ZapiszPodstaweUproszczonej, ZlozoneZeznanie
from eliczydlo.moduly.pit.dostepnosc import dostepnosc_osoby
from eliczydlo.moduly.pit.operacje_uproszczone import OPERACJE_UPROSZCZONE
from eliczydlo.moduly.pit.reguly_uproszczone import UPROSZCZONA
from eliczydlo.moduly.rdzen.dane_zlozenia import Deklaracja, KanalZlozenia, StatusZlozenia, Zlozenie, ZrodloZlozenia
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Zaliczka za styczeń 2026 r. liczona na koniec stycznia, jak pozostałe zaliczki miesięczne.
DZIEN = date(2026, 1, 31)
MIESIAC = Okres.miesiac(2026, 1)


def _cechy(opodatkowanie: Opodatkowanie) -> Cechy:
    return Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=opodatkowanie, vat=StatusVat.CZYNNY)


SKALA = _cechy(Opodatkowanie.SKALA)
LINIOWY = _cechy(Opodatkowanie.LINIOWY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dane(
    *,
    pierwszy_rok_dzialalnosci: int = 2020,
    # Domyślnie zeznanie za 2024 r. złożone w 2025 r. na 100 000 zł, bez składki zdrowotnej (skala).
    zlozone_rok_wczesniej: tuple[ZlozoneZeznanie, ...] = (ZlozoneZeznanie(2024, date(2025, 4, 30), Decimal("100000")),),
    zlozone_dwa_lata_wczesniej: tuple[ZlozoneZeznanie, ...] = (),
    zdrowotna_w_miesiacu: Decimal | None = None,
    zdrowotna_wykorzystana: Decimal | None = None,
    bez_zaliczki: bool = False,
) -> DaneUproszczonej:
    return DaneUproszczonej(
        MIESIAC,
        pierwszy_rok_dzialalnosci,
        zlozone_rok_wczesniej,
        zlozone_dwa_lata_wczesniej,
        zdrowotna_w_miesiacu,
        zdrowotna_wykorzystana,
        bez_zaliczki,
    )


def _policz(przepisy: Przepisy, d: DaneUproszczonej, cechy: Cechy = SKALA) -> Obliczenie:
    return policz(UPROSZCZONA, d, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


def test_skala_z_zeznania_poprzedniego_roku(przepisy: Przepisy) -> None:
    # Dochód 100 000 zł: 100 000 × 12 % − 3600 = 8400 zł podatku, a jedna dwunasta to 700 zł (ust. 6b).
    wynik = _policz(przepisy, _dane())
    assert wynik.kwota("zaliczka").wartosc == Decimal("700")
    assert wynik.kwota("podstawa").wartosc == Decimal("100000")


def test_liniowy_odejmuje_obnizke_skladka_zdrowotna(przepisy: Przepisy) -> None:
    # 100 000 × 19 % = 19 000 zł, jedna dwunasta to 1583,33 zł. Składka 400 zł obniża o 19 % (76 zł), wynik 1507,33 zł.
    d = _dane(zdrowotna_w_miesiacu=Decimal("400"), zdrowotna_wykorzystana=Decimal("0"))
    assert _policz(przepisy, d, LINIOWY).kwota("zaliczka").wartosc == Decimal("1507")


def test_obnizka_nie_przekracza_limitu_rocznego(przepisy: Przepisy) -> None:
    # Limit 2026 to 14 100 zł, z czego 14 000 zł wykorzystano. Zostaje 100 zł, więc obniżka to 19 % z 100 zł, czyli 19 zł.
    d = _dane(zdrowotna_w_miesiacu=Decimal("400"), zdrowotna_wykorzystana=Decimal("14000"))
    wynik = _policz(przepisy, d, LINIOWY)
    assert wynik.kwota("obnizka").wartosc == Decimal("19")
    assert wynik.kwota("zaliczka").wartosc == Decimal("1564")


def test_obnizka_nie_bierze_ujemnego_limitu(przepisy: Przepisy) -> None:
    # Wykorzystano więcej niż limit, więc pozostały limit jest ujemny i obniżka to zero, a nie minus.
    d = _dane(zdrowotna_w_miesiacu=Decimal("400"), zdrowotna_wykorzystana=Decimal("14200"))
    wynik = _policz(przepisy, d, LINIOWY)
    assert wynik.kwota("obnizka").wartosc == Decimal("0")
    assert wynik.kwota("zaliczka").wartosc == Decimal("1583")


def test_ostatnia_wersja_przed_miesiacem_wchodzi_do_podstawy(przepisy: Przepisy) -> None:
    # Korekta z września 2025 r. zastępuje pierwotne 100 000 zł: 60 000 × 12 % − 3600 = 3600 zł, czyli 300 zł.
    # Zeznanie złożone 15.01.2026 r., już w miesiącu zaliczki, nie wchodzi do podstawy.
    zeznania = (
        ZlozoneZeznanie(2024, date(2025, 4, 30), Decimal("100000")),
        ZlozoneZeznanie(2024, date(2025, 9, 30), Decimal("60000")),
        ZlozoneZeznanie(2024, date(2026, 1, 15), Decimal("999999")),
    )
    wynik = _policz(przepisy, _dane(zlozone_rok_wczesniej=zeznania))
    assert wynik.kwota("podstawa").wartosc == Decimal("60000")
    assert wynik.kwota("zaliczka").wartosc == Decimal("300")


def test_prog_obowiazku_wynosi_30_000_i_dochod_rowny_progowi_nie_wystarcza(przepisy: Przepisy) -> None:
    # Próg to 3600 zł ÷ 12 % = 30 000 zł. Dochód dokładnie 30 000 zł nie przekracza progu, więc bierze się drugie zeznanie.
    zeznania_rok_wczesniej = (ZlozoneZeznanie(2024, date(2025, 4, 30), Decimal("30000")),)
    zeznania_dwa_lata = (ZlozoneZeznanie(2022, date(2024, 4, 30), Decimal("60000")),)
    d = _dane(zlozone_rok_wczesniej=zeznania_rok_wczesniej, zlozone_dwa_lata_wczesniej=zeznania_dwa_lata)
    wynik = _policz(przepisy, d)
    assert wynik.kwota("prog_obowiazku").wartosc == Decimal("30000")
    assert wynik.kwota("podstawa").wartosc == Decimal("60000")
    assert wynik.kwota("zaliczka").wartosc == Decimal("300")


def test_bez_zaliczki_daje_zero_przed_sprawdzeniem_zeznan(przepisy: Przepisy) -> None:
    # Zawieszenie wyłącza miesiąc z zaliczki, więc nawet zbyt wczesny początek działalności nie odmawia.
    d = _dane(bez_zaliczki=True, pierwszy_rok_dzialalnosci=2026, zlozone_rok_wczesniej=())
    wynik = _policz(przepisy, d)
    assert wynik.kwota("podstawa").wartosc == Decimal("0")
    assert wynik.kwota("zaliczka").wartosc == Decimal("0")


def test_rozpoczecie_w_roku_poprzednim_odmawia(przepisy: Przepisy) -> None:
    # Działalność rozpoczęta w 2025 r. przy zaliczce za 2026 r. to rok następny, więc zaliczki uproszczonej nie ma.
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(pierwszy_rok_dzialalnosci=2025))
    assert blad.value.kod == "pit.uproszczone_za_wczesnie"
    assert blad.value.pole == "pierwszy_rok_dzialalnosci"


def test_rozpoczecie_dwa_lata_wczesniej_jeszcze_pozwala(przepisy: Przepisy) -> None:
    assert _policz(przepisy, _dane(pierwszy_rok_dzialalnosci=2024)).kwota("zaliczka").wartosc == Decimal("700")


def test_dwa_zeznania_ponizej_progu_odmawiaja(przepisy: Przepisy) -> None:
    d = _dane(
        zlozone_rok_wczesniej=(ZlozoneZeznanie(2024, date(2025, 4, 30), Decimal("20000")),),
        zlozone_dwa_lata_wczesniej=(ZlozoneZeznanie(2022, date(2024, 4, 30), Decimal("10000")),),
    )
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, d)
    assert blad.value.kod == "pit.uproszczone_brak_dochodu"
    assert wartosc_tekst(Decimal("30000"), Jednostka.ZL) in blad.value.komunikat


def test_brak_zeznania_z_roku_poprzedniego_odmawia_z_polem(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(zlozone_rok_wczesniej=()))
    assert blad.value.kod == "pit.uproszczone_brak_zeznania"
    assert blad.value.pole == "zlozone_rok_wczesniej"
    assert blad.value.komunikat == "Brakuje zeznania złożonego w 2025."


def test_brak_zeznania_z_dwoch_lat_odmawia_gdy_pierwsze_ponizej_progu(przepisy: Przepisy) -> None:
    d = _dane(zlozone_rok_wczesniej=(ZlozoneZeznanie(2024, date(2025, 4, 30), Decimal("20000")),))
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, d)
    assert blad.value.kod == "pit.uproszczone_brak_zeznania"
    assert blad.value.pole == "zlozone_dwa_lata_wczesniej"
    assert blad.value.komunikat == "Brakuje zeznania złożonego w 2024."


def test_liniowy_bez_skladki_zdrowotnej_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(zdrowotna_w_miesiacu=None, zdrowotna_wykorzystana=Decimal("0")), LINIOWY)
    assert blad.value.kod == "pit.brak_zdrowotnej"
    assert blad.value.pole == "zdrowotna_w_miesiacu"


def test_ryczalt_nie_ma_zaliczki_uproszczonej() -> None:
    cechy = Cechy(forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY)
    dostepnosc = UPROSZCZONA.dostepnosc(cechy, DZIEN)
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == "pit.przy_ryczalcie"


# R039 W1: spółka cywilna nie jest blokowana przez cechy spółki, bo zaliczkę liczy wspólnik.
def test_r039_w1_spolka_cywilna_nie_blokuje_zaliczki_uproszczonej() -> None:
    cechy = Cechy(
        forma=Forma.SPOLKA_CYWILNA,
        ksiega=Ksiega.KPIR,
        opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
        vat=StatusVat.CZYNNY,
    )
    assert dostepnosc_osoby(UPROSZCZONA, cechy, DZIEN).stan is Stan.LICZY


# R039 W2: zeznanie złożone w 2025 r. nie może odmawiać brakiem reguły, bo dzień operacji to co najmniej 1.01.2026.
def test_r039_w2_zeznanie_zlozone_w_2025_nie_odmawia_brakiem_reguly(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "uproszczona_dzien.sqlite")
    try:
        k = replace(
            kontekst_testowy(conn),
            firma=Firma(
                id="firma-testowa",
                nazwa="Firma testowa",
                okresy=(OkresCech(okno=Okno(od=date(2020, 1, 1), do=None), cechy=SKALA),),
                wspolnicy=(),
            ),
        )
        operacja = OPERACJE_UPROSZCZONE[0]
        assert operacja.dzien is not None
        assert operacja.dostepnosc is not None
        p = ZapiszPodstaweUproszczonej(
            rok_dochodu=2024,
            zlozono=date(2025, 4, 25),
            korekta=False,
            dochod=Decimal("150000"),
            wspolnik_id=None,
        )
        dzien = operacja.dzien(p)
        assert dzien == date(2026, 1, 1)
        assert operacja.dostepnosc(k, dzien).stan is Stan.LICZY
    finally:
        conn.close()


# R039 W3: pierwotne zeznanie roku to najwcześniej przyjęte złożenie, a nie deklaracja o najmniejszym numerze.
def test_r039_w3_pierwotne_to_najwczesniej_przyjete_nie_najmniejszy_numer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = baza_testowa(tmp_path / "uproszczona_pierwotne.sqlite")
    try:
        k = kontekst_testowy(conn)
        # Deklaracja 1 wydana przed złożeniem i zastąpiona deklaracją 2, którą złożono 20.04.2027.
        wydane = (
            Deklaracja(
                id=1,
                rodzaj="PIT-36",
                okres=Okres.rok(2026),
                osoba_id=None,
                numer_korekty=0,
                koryguje_id=None,
                powod_korekty=None,
                schemat=None,
                obliczenie_id=None,
                plik_id=None,
                zatwierdzono=None,
                zlozono=None,
            ),
            Deklaracja(
                id=2,
                rodzaj="PIT-36",
                okres=Okres.rok(2026),
                osoba_id=None,
                numer_korekty=0,
                koryguje_id=None,
                powod_korekty=None,
                schemat=None,
                obliczenie_id=None,
                plik_id=None,
                zatwierdzono=None,
                zlozono=date(2027, 4, 20),
            ),
        )
        zlozenia_pit36 = (
            Zlozenie(
                id=1,
                kanal=KanalZlozenia.URZAD,
                rodzaj="PIT-36",
                okres="2026",
                zlozono=datetime(2027, 4, 20, 10, 0),
                status=StatusZlozenia.PRZYJETE,
                zrodlo=ZrodloZlozenia.PROGRAM,
                identyfikator=None,
                numer_dokumentu=None,
                kwota=None,
                deklaracja_id=2,
                osoba_id=None,
                uwagi=None,
            ),
        )
        monkeypatch.setattr(
            usluga_uproszczona,
            "deklaracje",
            lambda _k, rodzaj, _okres, _osoba: tuple(d for d in wydane if d.rodzaj == rodzaj),
        )
        monkeypatch.setattr(
            usluga_uproszczona,
            "zlozenia",
            lambda _k, _kanal, rodzaj, _okres: tuple(z for z in zlozenia_pit36 if z.rodzaj == rodzaj),
        )
        monkeypatch.setattr(usluga_uproszczona, "_dochod_zeznania", lambda _k, _obliczenie_id: Decimal("100000"))
        rok_wczesniej, _ = usluga_uproszczona.zeznania_do_uproszczonej(k, Okres.miesiac(2028, 1), None)
        assert len(rok_wczesniej) == 1
        assert rok_wczesniej[0].rok_dochodu == 2026
        assert rok_wczesniej[0].zlozono == date(2027, 4, 20)
    finally:
        conn.close()


# Przypadek z uwagi: zaliczka na grudzień 2026 bierze zeznanie złożone w 2025 r. (za 2024), a nie złożone w 2026 r. (za 2025).
# Zeznanie złożone w roku zaliczki nie wchodzi do podstawy, bo art. 44 ust. 6b pkt 1 mówi o roku poprzedzającym.
def test_zaliczka_na_2026_bierze_zeznanie_zlozone_w_2025(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conn = baza_testowa(tmp_path / "uproszczona_rok_zlozenia.sqlite")
    try:
        k = kontekst_testowy(conn)
        wydane = (
            Deklaracja(
                id=1,
                rodzaj="PIT-36",
                okres=Okres.rok(2024),
                osoba_id=None,
                numer_korekty=0,
                koryguje_id=None,
                powod_korekty=None,
                schemat=None,
                obliczenie_id=None,
                plik_id=None,
                zatwierdzono=None,
                zlozono=date(2025, 4, 20),
            ),
            Deklaracja(
                id=2,
                rodzaj="PIT-36",
                okres=Okres.rok(2025),
                osoba_id=None,
                numer_korekty=0,
                koryguje_id=None,
                powod_korekty=None,
                schemat=None,
                obliczenie_id=None,
                plik_id=None,
                zatwierdzono=None,
                zlozono=date(2026, 4, 20),
            ),
        )
        zlozenia_pit36 = (
            Zlozenie(
                id=1,
                kanal=KanalZlozenia.URZAD,
                rodzaj="PIT-36",
                okres="2024",
                zlozono=datetime(2025, 4, 20, 10, 0),
                status=StatusZlozenia.PRZYJETE,
                zrodlo=ZrodloZlozenia.PROGRAM,
                identyfikator=None,
                numer_dokumentu=None,
                kwota=None,
                deklaracja_id=1,
                osoba_id=None,
                uwagi=None,
            ),
            Zlozenie(
                id=2,
                kanal=KanalZlozenia.URZAD,
                rodzaj="PIT-36",
                okres="2025",
                zlozono=datetime(2026, 4, 20, 10, 0),
                status=StatusZlozenia.PRZYJETE,
                zrodlo=ZrodloZlozenia.PROGRAM,
                identyfikator=None,
                numer_dokumentu=None,
                kwota=None,
                deklaracja_id=2,
                osoba_id=None,
                uwagi=None,
            ),
        )
        monkeypatch.setattr(
            usluga_uproszczona,
            "deklaracje",
            lambda _k, rodzaj, _okres, _osoba: tuple(d for d in wydane if d.rodzaj == rodzaj),
        )
        monkeypatch.setattr(
            usluga_uproszczona,
            "zlozenia",
            lambda _k, _kanal, rodzaj, _okres: tuple(z for z in zlozenia_pit36 if z.rodzaj == rodzaj),
        )
        monkeypatch.setattr(usluga_uproszczona, "_dochod_zeznania", lambda _k, _obliczenie_id: Decimal("120000"))
        rok_wczesniej, _ = usluga_uproszczona.zeznania_do_uproszczonej(k, Okres.miesiac(2026, 12), None)
        assert len(rok_wczesniej) == 1
        assert rok_wczesniej[0].rok_dochodu == 2024
        assert rok_wczesniej[0].zlozono == date(2025, 4, 20)
    finally:
        conn.close()
