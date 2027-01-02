"""Termin i urząd zeznania rocznego PIT: przykłady 1-01 do 1-19 z planu, na bazie SQLite i prawdziwych przepisach."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_zeznanie_termin as usluga
from eliczydlo.moduly.pit.dane_termin import Rezydencja, WyjazdPodatnika
from eliczydlo.moduly.pit.podstawy import PIT_45_7A
from eliczydlo.moduly.pit.usluga import termin_platnosci
from eliczydlo.moduly.rdzen import baza, usluga_kody
from eliczydlo.moduly.rdzen.dane_firma import ZmienUrzad
from eliczydlo.moduly.rdzen.dane_kody import WykazUrzedow
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_firma import zmien_urzad
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, zapisz_osobe
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zobowiazanie import PodatekPrzedawnienia
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP = "1234567890"
ROZPOCZECIE = date(2024, 1, 10)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "termin_zeznania.sqlite")
    # Firma od 2000 roku, żeby lata 2024 i 2025 miały cechy, a reguła sama odmówi 2024.
    yield replace(kontekst_testowy(conn), przepisy=przepisy, firma=_firma(JDG))
    conn.close()


def _firma(cechy: Cechy, wspolnicy: tuple[Wspolnik, ...] = ()) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
        wspolnicy=wspolnicy,
    )


def _podmiot(k: Kontekst) -> None:
    # Zapis urzędu idzie w transakcji i wymaga podmiotu, jak w testach firmy.
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP, ROZPOCZECIE, k.zegar.teraz())


def _urzedy() -> tuple[str, ...]:
    return tuple(urzad.kod for urzad in usluga_kody.urzedy(WykazUrzedow.PELNY))


def _osoba(k: Kontekst, imie: str, pesel: str, kod: str | None) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=kod,
        ),
    )


def _spolka(k: Kontekst, kody: tuple[str | None, str | None]) -> tuple[Kontekst, str]:
    """Spółka cywilna z dwoma wspólnikami. Zwraca kontekst z tą firmą i id pierwszego wspólnika (Anna).

    Dwóch, bo spółka z jednym wspólnikiem nie przechodzi walidacji składu.
    """
    k_spolki = replace(k, firma=_firma(SPOLKA_CYWILNA))
    anna = _osoba(k_spolki, "Anna", "85030700009", kody[0])
    beata = _osoba(k_spolki, "Beata", "44051401458", kody[1])
    ustaw_wspolnikow(
        k_spolki,
        UstawWspolnikow(
            od=date(2026, 1, 1),
            wspolnicy=(
                UdzialWspolnika(osoba_id=anna, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA),
                UdzialWspolnika(osoba_id=beata, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA),
            ),
        ),
    )
    wiersze = k.conn.execute("SELECT id, osoba_id FROM wspolnik ORDER BY id").fetchall()
    imiona = ("Anna", "Beata")
    wspolnicy = tuple(
        Wspolnik(
            id=str(wiersz[0]),
            nazwa=imie,
            udzial_licznik=1,
            udzial_mianownik=2,
            opodatkowanie=Opodatkowanie.SKALA,
            okno=Okno(od=date(2026, 1, 1), do=None),
        )
        for wiersz, imie in zip(wiersze, imiona, strict=True)
    )
    return replace(k, firma=_firma(SPOLKA_CYWILNA, wspolnicy)), str(wiersze[0][0])


def _wartosc(obliczenie: Obliczenie, klucz: str) -> object:
    return obliczenie.ustalenie(klucz).wartosc


# 1-01: złożenie przed początkiem terminu uznaje się za złożone w jego pierwszym dniu.
def test_1_01_zlozono_przed_poczatkiem_uznane_za_pierwszy_dzien(k: Kontekst) -> None:
    obliczenie = usluga.termin(k, 2026, None, date(2027, 2, 14), Rezydencja.POLSKA)
    assert _wartosc(obliczenie, "uznane_za_zlozone") == date(2027, 2, 15)
    assert _wartosc(obliczenie, "w_terminie") is True


# 1-02: pierwszy dzień terminu.
def test_1_02_zlozono_w_pierwszym_dniu_terminu(k: Kontekst) -> None:
    obliczenie = usluga.termin(k, 2026, None, date(2027, 2, 15), Rezydencja.POLSKA)
    assert _wartosc(obliczenie, "uznane_za_zlozone") == date(2027, 2, 15)


# 1-03: złożenie w okresie terminu.
def test_1_03_zlozono_w_okresie_terminu(k: Kontekst) -> None:
    obliczenie = usluga.termin(k, 2026, None, date(2027, 2, 16), Rezydencja.POLSKA)
    assert _wartosc(obliczenie, "uznane_za_zlozone") == date(2027, 2, 16)


# 1-04: ostatni dzień terminu, 30.04.2027 to piątek.
def test_1_04_zlozono_w_ostatnim_dniu_terminu(k: Kontekst) -> None:
    obliczenie = usluga.termin(k, 2026, None, date(2027, 4, 30), Rezydencja.POLSKA)
    assert _wartosc(obliczenie, "ostatni_dzien") == date(2027, 4, 30)
    assert _wartosc(obliczenie, "w_terminie") is True


# 1-05: dzień po terminie, 1.05.2027 to dzień ustawowo wolny.
def test_1_05_zlozono_dzien_po_terminie_jest_po_terminie(k: Kontekst) -> None:
    obliczenie = usluga.termin(k, 2026, None, date(2027, 5, 1), Rezydencja.POLSKA)
    assert _wartosc(obliczenie, "w_terminie") is False


# 1-06: 30.04.2028 to niedziela, a 1.05 to święto, więc ostatni dzień to 2.05.2028.
def test_1_06_bez_zlozenia_niedziela_i_swieto_przesuwaja_na_2_05_2028(k: Kontekst) -> None:
    obliczenie = usluga.termin(k, 2027, None, None, Rezydencja.POLSKA)
    assert _wartosc(obliczenie, "ostatni_dzien") == date(2028, 5, 2)


# 1-07: osoba z ograniczonym obowiązkiem wyjeżdżająca przed terminem składa zeznanie dzień wcześniej.
def test_1_07_ograniczony_wyjazd_przed_terminem_daje_dzien_wczesniej(k: Kontekst) -> None:
    usluga.zapisz_wyjazd(k, 2026, None, WyjazdPodatnika(dzien=date(2027, 3, 20), zwykly_termin_7a=False))
    obliczenie = usluga.termin(k, 2026, None, None, Rezydencja.OGRANICZONY)
    assert _wartosc(obliczenie, "ostatni_dzien") == date(2027, 3, 19)


# 1-07b: przepis dotyczy tylko osoby z art. 3 ust. 2a, więc wyjazd podatnika z Polski nie przesuwa terminu.
def test_1_07b_wyjechal_nie_dostaje_wczesniejszego_terminu(k: Kontekst) -> None:
    usluga.zapisz_wyjazd(k, 2026, None, WyjazdPodatnika(dzien=date(2027, 3, 20), zwykly_termin_7a=False))
    obliczenie = usluga.termin(k, 2026, None, date(2027, 4, 10), Rezydencja.WYJECHAL)
    assert _wartosc(obliczenie, "ostatni_dzien") == date(2027, 4, 30)
    assert _wartosc(obliczenie, "w_terminie") is True


# 1-07c: wybór z art. 6 ust. 3a albo 4g lub art. 29 ust. 4 (ust. 7a) przywraca zwykły termin.
def test_1_07c_wybor_zwyklego_terminu_przywraca_30_04(k: Kontekst) -> None:
    usluga.zapisz_wyjazd(k, 2026, None, WyjazdPodatnika(dzien=date(2027, 3, 20), zwykly_termin_7a=True))
    obliczenie = usluga.termin(k, 2026, None, None, Rezydencja.OGRANICZONY)
    assert _wartosc(obliczenie, "ostatni_dzien") == date(2027, 4, 30)
    assert PIT_45_7A in obliczenie.ustalenie("ostatni_dzien").przepisy


# 1-08: wyjazd po terminie nie przesuwa terminu.
def test_1_08_wyjazd_po_terminie_nie_przesuwa(k: Kontekst) -> None:
    usluga.zapisz_wyjazd(k, 2026, None, WyjazdPodatnika(dzien=date(2027, 5, 10), zwykly_termin_7a=False))
    obliczenie = usluga.termin(k, 2026, None, None, Rezydencja.OGRANICZONY)
    assert _wartosc(obliczenie, "ostatni_dzien") == date(2027, 4, 30)


# 1-09: zeznanie z 31.12 roku podatkowego nie jest odmowa; przed terminem uznaje się je za złożone 15.02 (art. 45 ust. 1).
def test_1_09_zlozone_przed_terminem_uznane_za_zlozone_15_lutego(k: Kontekst) -> None:
    obliczenie = usluga.termin(k, 2026, None, date(2026, 12, 31), Rezydencja.POLSKA)
    assert _wartosc(obliczenie, "uznane_za_zlozone") == date(2027, 2, 15)
    assert _wartosc(obliczenie, "w_terminie") is True


# 1-10: przy POLSKA liczy się urząd z dnia złożenia, nie z 31 grudnia.
def test_1_10_polska_urzad_z_dnia_zlozenia_a_nie_z_31_grudnia(k: Kontekst) -> None:
    urzedy = _urzedy()
    a, b = urzedy[0], urzedy[1]
    _podmiot(k)
    zmien_urzad(k, ZmienUrzad(od=date(2026, 1, 1), kod=b))
    zmien_urzad(k, ZmienUrzad(od=date(2027, 2, 1), kod=a))
    assert usluga.urzad(k, 2026, None, date(2027, 3, 1), Rezydencja.POLSKA, None) == a
    assert usluga.urzad(k, 2026, None, date(2026, 12, 31), Rezydencja.POLSKA, None) == b


# 1-11: bez urzędu w dniu złożenia program nie zgaduje.
def test_1_11_polska_bez_urzedu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.urzad(k, 2026, None, date(2027, 3, 1), Rezydencja.POLSKA, None)
    assert blad.value.kod == "pit.zeznanie_brak_urzedu"
    assert blad.value.pole == "urzad_w_dniu"


# 1-12: WYJECHAL składa zeznanie do urzędu z ostatniego miejsca w Polsce, czyli dnia przed wyjazdem.
def test_1_12_wyjechal_urzad_z_ostatniego_miejsca_w_polsce(k: Kontekst) -> None:
    urzedy = _urzedy()
    c, d = urzedy[0], urzedy[1]
    _podmiot(k)
    zmien_urzad(k, ZmienUrzad(od=date(2026, 1, 1), kod=c))
    zmien_urzad(k, ZmienUrzad(od=date(2027, 3, 20), kod=d))
    usluga.zapisz_wyjazd(k, 2026, None, WyjazdPodatnika(dzien=date(2027, 3, 20), zwykly_termin_7a=False))
    assert usluga.urzad(k, 2026, None, date(2027, 4, 10), Rezydencja.WYJECHAL, None) == c


# 1-13: osoba z ograniczonym obowiązkiem składa zeznanie do urzędu dla osób zagranicznych, art. 45 ust. 1c.
def test_1_13_ograniczony_urzad_zagraniczny(k: Kontekst) -> None:
    kod = _urzedy()[3]
    assert usluga.urzad(k, 2026, None, date(2027, 4, 10), Rezydencja.OGRANICZONY, kod) == kod


# 1-14: brak kodu urzędu dla osoby z ograniczonym obowiązkiem odmawia z własnym kodem.
def test_1_14_ograniczony_bez_kodu_urzedu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.urzad(k, 2026, None, date(2027, 4, 10), Rezydencja.OGRANICZONY, None)
    assert blad.value.kod == "pit.zeznanie_brak_urzedu_zagranicznego"
    assert blad.value.pole == "urzad_zagraniczny"


# 1-15: rok 2025 ma regułę od 30.04.2026, bo jej początek to 1.04.2026.
def test_1_15_rok_2025_liczy_sie_na_30_04_2026(k: Kontekst) -> None:
    obliczenie = usluga.termin(k, 2025, None, date(2026, 4, 30), Rezydencja.POLSKA)
    assert _wartosc(obliczenie, "ostatni_dzien") == date(2026, 4, 30)
    assert _wartosc(obliczenie, "w_terminie") is True


# 1-16: rok 2024 ma termin 30.04.2025, sprzed początku reguły, więc brak reguły.
def test_1_16_rok_2024_bez_reguly(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.termin(k, 2024, None, None, Rezydencja.POLSKA)
    assert blad.value.kod == "przepisy.brak_reguly"


# 1-17: dla wspólnika liczy się osoba wspólnika, nie urząd spółki.
def test_1_17_wspolnik_liczy_sie_osoba_a_nie_spolka(k: Kontekst) -> None:
    urzedy = _urzedy()
    spolka, wspolnik_urzad = urzedy[0], urzedy[1]
    _podmiot(k)
    zmien_urzad(k, ZmienUrzad(od=date(2026, 1, 1), kod=spolka))
    k_wspolnika, anna_id = _spolka(k, (wspolnik_urzad, urzedy[2]))
    assert usluga.urzad(k_wspolnika, 2026, anna_id, date(2027, 3, 1), Rezydencja.POLSKA, None) == wspolnik_urzad


# 1-18: wspólnik bez kodu urzędu odmawia, bo nie wiemy, gdzie złożyć zeznanie.
def test_1_18_wspolnik_bez_kodu_urzedu_odmawia(k: Kontekst) -> None:
    k_wspolnika, anna_id = _spolka(k, (None, _urzedy()[2]))
    with pytest.raises(Odmowa) as blad:
        usluga.urzad(k_wspolnika, 2026, anna_id, date(2027, 3, 1), Rezydencja.POLSKA, None)
    assert blad.value.kod == "pit.zeznanie_brak_urzedu"
    assert blad.value.pole == "urzad_w_dniu"


# 1-19: termin płatności rocznego PIT to ostatni dzień zeznania, a VAT takiego terminu z zeznania nie ma.
def test_1_19_termin_platnosci_roczny_pit_i_vat(k: Kontekst) -> None:
    assert termin_platnosci(k, PodatekPrzedawnienia.ROCZNY_PIT, Okres.rok(2026)) == date(2027, 4, 30)
    assert termin_platnosci(k, PodatekPrzedawnienia.VAT, Okres.rok(2026)) is None


# Zapis wyjazdu nadpisuje poprzedni: odczyt bierze tylko czynny wpis za rok.
def test_drugi_zapis_wyjazdu_zastepuje_pierwszy(k: Kontekst) -> None:
    usluga.zapisz_wyjazd(k, 2026, None, WyjazdPodatnika(dzien=date(2027, 3, 20), zwykly_termin_7a=False))
    usluga.zapisz_wyjazd(k, 2026, None, WyjazdPodatnika(dzien=date(2027, 3, 25), zwykly_termin_7a=False))
    assert usluga.wyjazd_zeznania(k, 2026, None) == WyjazdPodatnika(dzien=date(2027, 3, 25), zwykly_termin_7a=False)


# R039 W1 i R042 W1: spółka cywilna ma termin przez wspólnika, więc bramka go nie odmawia.
def test_r039_w1_spolka_cywilna_ma_termin_przez_wspolnika(k: Kontekst) -> None:
    urzedy = _urzedy()
    k_wspolnika, _anna_id = _spolka(k, (urzedy[0], urzedy[1]))
    assert usluga.dostepnosc_terminu(k_wspolnika, date(2027, 4, 30)).stan is Stan.LICZY


# R039 W4: wyjazd przed terminem i złożenie przed 15 lutego: zeznanie jest w terminie, a data nie przesuwa się na 15 lutego.
def test_r039_w4_wyjazd_przed_terminem_zlozenie_przed_15_lutego_w_terminie(k: Kontekst) -> None:
    usluga.zapisz_wyjazd(k, 2026, None, WyjazdPodatnika(dzien=date(2027, 1, 31), zwykly_termin_7a=False))
    obliczenie = usluga.termin(k, 2026, None, date(2027, 1, 20), Rezydencja.OGRANICZONY)
    assert _wartosc(obliczenie, "ostatni_dzien") == date(2027, 1, 30)
    assert _wartosc(obliczenie, "uznane_za_zlozone") == date(2027, 1, 20)
    assert _wartosc(obliczenie, "w_terminie") is True


# R039 W4: wyjazd 1.03.2026 daje ostatni dzień 28.02.2026, a korekta z 1,5 % czyta miesiące z dnia zwykłego terminu.
def test_r039_w4_wyjazd_1_marca_2026_nie_odrzuca_korekty_opp(k: Kontekst) -> None:
    usluga.zapisz_wyjazd(k, 2026, None, WyjazdPodatnika(dzien=date(2026, 3, 1), zwykly_termin_7a=False))
    obliczenie = usluga.termin(k, 2026, None, None, Rezydencja.OGRANICZONY)
    assert _wartosc(obliczenie, "ostatni_dzien") == date(2026, 2, 28)
    # 28.03.2026 to sobota, więc termin korekty przypada na poniedziałek 30.03.2026.
    assert _wartosc(obliczenie, "termin_korekty_opp") == date(2026, 3, 30)


# R042 W2: przejście na ryczałt od 1.01.2027 nie blokuje terminu za 2026 r., bo cechy bierze się z roku rozliczenia.
def test_r042_w2_przejscie_na_ryczalt_nie_blokuje_terminu_za_poprzedni_rok(k: Kontekst) -> None:
    ryczalt = Cechy(
        forma=Forma.JDG,
        ksiega=Ksiega.EWIDENCJA_RYCZALTU,
        opodatkowanie=Opodatkowanie.RYCZALT,
        vat=StatusVat.CZYNNY,
    )
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(od=date(2000, 1, 1), do=date(2026, 12, 31)), cechy=JDG),
            OkresCech(okno=Okno(od=date(2027, 1, 1), do=None), cechy=ryczalt),
        ),
        wspolnicy=(),
    )
    k_przejscie = replace(k, firma=firma)
    # Dzień operacji to 30.04.2027, kiedy firma już jest na ryczałcie, ale termin za 2026 r. liczy się z cech 2026 r.
    assert k_przejscie.firma.na_dzien(date(2027, 4, 30)).opodatkowanie is Opodatkowanie.RYCZALT
    assert usluga.dostepnosc_terminu(k_przejscie, date(2027, 4, 30)).stan is Stan.LICZY
