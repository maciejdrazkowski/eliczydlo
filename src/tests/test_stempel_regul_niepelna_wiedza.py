"""Stempel reguł ma nie kłamać o tym, czego program nie wiedział.

`wersja_regul` odpowiada na pytanie „czym to policzono", a odpowiedź
ląduje w bazie przy zamknięciu miesiąca i ma tam przeleżeć pięć lat do
ewentualnej kontroli. Wcześniej odpowiadała nieuczciwie: skrót
liczony był z reguł, które akurat się znalazły, a milczenie o
brakujących wyglądało dokładnie jak komplet. 15 lutego 2028 r. —
pierwszy dzień, którego program NIE umie policzyć — dostawał stempel
nieodróżnialny formą od stempla dnia w pełni znanego.

Ten plik pilnuje trzech rzeczy naraz, bo każda z osobna daje się
spełnić rozwiązaniem fałszywym:

1. dzień z nieznanymi przepisami ma stempel WIDOCZNIE niepełny;
2. dzień pełny ma stempel DOKŁADNIE taki jak przed zmianą — inaczej
   stemple leżące już w bazie przestałyby się odtwarzać i każde
   porównanie po latach wszczynałoby fałszywy alarm;
3. brak, który jest decyzją, a nie niewiedzą, NIE podważa stempla.

Trzeci punkt jest tym, o który najłatwiej się rozbić. W rejestrze są
legalne stany częściowe: 15 stycznia 2026 r. nie ma
`podstawa_minimalna_skladki_zdrowotnej`, bo rok składkowy 2025/2026
program bierze gotową kwotą minimum prosto z komunikatu ZUS i podstawy
do niczego nie potrzebuje. Rozwiązanie, które oznaczałoby ten dzień jako
niepełny, byłoby równie fałszywe co poprzednie milczenie — tyle że w
drugą stronę."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie
from eliczydlo.podatki import rejestr_regul

#: Dzień w pełni znany — środek roku składkowego 2026/2027.
DZIEN_PELNY = date(2026, 7, 1)

#: Pierwszy dzień, którego program nie umie policzyć: kwoty ZUS na rok
#: składkowy 2028/2029 nie są ogłoszone.
DZIEN_ZA_HORYZONTEM = date(2028, 2, 15)

#: Styczeń 2026 należy do sezonu 2025/2026: podstawa 3499,50 zł z art. 4 ustawy z 6.12.2024 (Dz.U. 2024 poz. 1915)
#: jest w rejestrze, więc dzień jest w pełni znany.
DZIEN_STYCZNIOWY_2026 = date(2026, 1, 15)


def test_stempel_dnia_bez_przepisow_jest_widocznie_inny_niz_stempel_dnia_pelnego():
    """Sedno całej sprawy — jedno zdanie, jeden test.

    Nie chodzi o to, żeby skróty się różniły (różniły się i wcześniej,
    bo zestawy reguł są inne). Chodzi o to, żeby po samym stemplu dało
    się powiedzieć, że wiedza była niepełna — bez rejestru pod ręką,
    bez daty, bez tego pliku."""
    pelny = rejestr_regul.wersja_regul(DZIEN_PELNY)
    niepelny = rejestr_regul.wersja_regul(DZIEN_ZA_HORYZONTEM)

    assert rejestr_regul.czy_stempel_niepelny(pelny) is False
    assert rejestr_regul.czy_stempel_niepelny(niepelny) is True
    assert niepelny.startswith("niepelne-"), (
        "znacznik ma być czytelny dla człowieka, który po latach ogląda "
        "wydruk z bazy i nie ma dostępu do kodu"
    )


def test_nieznajomosc_przepisow_wchodzi_do_skrotu_a_nie_tylko_na_jego_poczatek():
    """Sam przedrostek nie wystarcza.

    Gdyby braki tylko doklejały napis, dwa dni różniące się WYŁĄCZNIE
    tym, których przepisów nie znamy, dostawałyby ten sam skrót — a to
    znaczy inne wyliczenie pod tą samą pieczęcią."""
    # Treść jak w `_stempel` dla zakresu miesięcznego, bez dopisku o nieznanych przepisach. Wtedy jedyną
    # różnicą między stemplem a golym skrótem jest ten dopisek i tylko on ma ją robić.
    goly_skrot = sha256(
        "|".join(
            f"{r.klucz}={r.wartosc}@{r.obowiazuje_od.isoformat()}"
            for r in rejestr_regul.obowiazujace(DZIEN_ZA_HORYZONTEM)
            if r.zakres == rejestr_regul.ZAKRES_MIESIECZNY
        ).encode("utf-8")
    ).hexdigest()[:16]

    stempel = rejestr_regul.wersja_regul(DZIEN_ZA_HORYZONTEM)
    assert stempel.removeprefix("niepelne-") != goly_skrot, (
        "zestaw nieznanych przepisów ma być częścią treści skrótu, nie "
        "ozdobą doklejoną z przodu"
    )


def test_stemple_juz_lezace_w_bazie_daja_sie_nadal_odtworzyc():
    """Zgodność wstecz, i to nie deklarowana, tylko przybita liczbami.

    Te dwa skróty program wypisywał wcześniej i tyle samo mogą
    leżeć w kolumnie `zamkniecie_miesiaca.wersja_regul` u właściciela.
    Stempel, którego nie da się odtworzyć, nie jest już stemplem —
    każde porównanie po latach kończy się alarmem bez powodu.

    Jeżeli ten test kiedyś padnie, to NIE znaczy „popraw oczekiwaną
    wartość". Znaczy: ktoś ruszył reguły obowiązujące w tych dniach, a
    więc wynik policzony wtedy różni się od tego, co program policzyłby
    dziś — i dokładnie po to ten skrót istnieje, żeby to było widać.

    ZAKTUALIZOWANO (świadomie, nie przepisaniem tego, co
    wypluł przebieg): dołożył do rejestru cztery reguły skali
    podatkowej (`PIT_SKALA_STAWKA_I`, `PIT_SKALA_STAWKA_II`,
    `PIT_SKALA_PROG`, `PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA`,
    `obowiazuje_od` 2022-01-01), a dołożył
    `ULGA_NA_START_LIMIT_MIESIECY` (`obowiazuje_od` 2018-04-30). Obie
    daty testowe (2026-07-01 i 2026-01-15) są PO obu tych progach — więc
    zestaw reguł obowiązujących na nie realnie się powiększył, a stare
    skróty przestały się zgadzać. To nie jest cofnięcie wstecznej
    zgodności KODU (kod liczy dziś dokładnie to, czego reguły
    wymagają) — to nowa TREŚĆ rejestru, którą ten test ma właśnie
    wychwycić (patrz docstring pliku, pkt 2). Nowe wartości policzone
    wprost `rejestr_regul.wersja_regul` na tym stosie, nie
    przepisane z czerwonego przebiegu bez sprawdzenia przyczyny. Kolejna
    zmiana (składki pełne, druga część): do rejestru doszły `fp_stawka` 1,0% i
    `fs_stawka` 1,45% na 2026 (art. 25 i art. 26 ustawy budżetowej,
    Dz.U. 2026 poz. 62 — rozbiłem złączoną regułę `fp_fs_stawka` 2,45%
    na stawki art. 25 i art. 26 ustawy budżetowej) i `zus_mzp_limit_rocznej_bazy`
    120 000 zł (`obowiazuje_od` 2021-11-01). Potem `minimalne_wynagrodzenie`
    wyszło z zakresu informacyjnego (liczy się z niego próg FP i dolne
    granice podstaw preferencyjnej i MZP), a prognoza i kwota ograniczenia
    rocznej podstawy ZUS dostały koniec okien 31.12.2027; obie daty
    testowe są w ich
    oknach, więc skróty znów się zmieniły (nowe wartości policzone
    wprost `wersja_regul` na tym stosie). Najnowsza zmiana (płace E2a):
    do rejestru doszły klucze płacowe — udziały E/R w składkach
    (`zus_udzial_emerytalny_*`, `zus_udzial_rentowy_*`, art. 16 u.s.u.s.,
    bezterminowe), KUP (`kup_podstawowe` 250 zł, `kup_podwyzszone` 300 zł,
    `kup_procent_zlecenia` 20%, art. 22 ustawy o PIT, bezterminowe) i
    `fgsp_stawka` 0,10% tylko na 2026 r. (art. 27 ustawy budżetowej na
    podstawie art. 29 ust. 2 ustawy o ochronie roszczeń pracowniczych,
    Dz.U. 2026 poz. 62 i poz. 186). Obie daty testowe są w oknach
    nowych reguł, więc skrót znów się zmienił (wartość policzona
    wprost `wersja_regul` na tym stosie). Dwie stawki wpłat PPK (od 1.01.2019) należą do
    miesięcznego stempla, a limity samochodu i metody degresywna i jednorazowa (art. 23 ust. 1
    pkt 4, art. 22k) to zakres miesięczny, więc skrót zmienił się po raz kolejny; wykaz stawek nie
    jest regułą i do skrótu nie wchodzi. Zwolnienia z art. 21 ust. 1 pkt 152–154 i odpłatność za
    samochód służbowy (art. 12 ust. 2c) dołożyły reguły do zakresu miesięcznego, więc skrót znów się
    zmienił (wartości policzone wprost `wersja_regul` na tym stosie).

    Najnowsza zmiana (limit lit. c dla samochodu wprowadzonego przed 1.01.2026): dołożyła się reguła
    `SAMOCHOD_LIMIT_KAT_C_PRZED_2026` (art. 30 ustawy z 2.12.2021), zakres miesięczny, bo zmienia odpis
    w KPiR, obowiązuje od 1.01.2026. Obie daty testowe są po tym progu, więc skrót obu dni zmienił
    się. W tym samym diffie nie zmieniono wartości ani dat żadnej istniejącej reguły (tylko dodania); reguła
    CIT tego samego przepisu ma zakres CIT i do stempla miesiąca nie wchodzi. Nowe skróty obu dni (2026-07-01 i 2026-01-15)
    policzone przez `wersja_regul` na tym stosie reguł."""
    # Skróty zmieniła reguła PIT_ZRYCZALT_30A_STAWKA (art. 30a ust. 1 pkt 1–4 ustawy o PIT, od 2024 r.).
    # Bez niej przypięte wartości z poprzedniej wersji zgadzają się co do znaku.
    assert rejestr_regul.wersja_regul(DZIEN_PELNY) == "dd0ee08bc5f40f96"
    # Od 1.01.2026 wchodzi do skrótu reguła SAMOCHOD_LIMIT_KAT_C_PRZED_2026 (zakres
    # miesięczny, obowiązuje od 1.01.2026). Dzień 15.01.2026 jest więc po jej progu
    # i skrót zmienia się względem wcześniejszego fc26c562c9dbe80e.
    assert rejestr_regul.wersja_regul(DZIEN_STYCZNIOWY_2026) == "a5f8978635a56467"


def test_styczen_2026_jest_w_pelni_znany():
    """Podstawa minimalna na sezon 2025/2026 (3499,50 zł) jest w rejestrze od 1.02.2025 do 31.01.2026,
    więc styczeń 2026 nie ma braku ani niewiedzy. Wcześniej brak tej reguly odmawiał rozliczenia rocznego
    za rok 2025, a `brakujace` pokazywało styczeń jako zamierzony brak, co już nie jest prawdą."""
    assert rejestr_regul.brakujace(DZIEN_STYCZNIOWY_2026) == ()
    assert rejestr_regul.nieznane_przepisy(DZIEN_STYCZNIOWY_2026) == ()
    assert (
        rejestr_regul.czy_stempel_niepelny(
            rejestr_regul.wersja_regul(DZIEN_STYCZNIOWY_2026)
        )
        is False
    )

    # A za horyzontem odwrotnie: każdy brak jest brakiem wiedzy.
    assert set(rejestr_regul.nieznane_przepisy(DZIEN_ZA_HORYZONTEM)) == set(
        rejestr_regul.brakujace(DZIEN_ZA_HORYZONTEM)
    )


def test_nieznane_przepisy_sa_zawsze_podzbiorem_brakow():
    """Bezpiecznik na przyszłe zmiany rejestru.

    Klucz „nieznany", a jednocześnie policzalny, byłby sprzecznością:
    stempel wołałby o braki, a wyliczenie szłoby gładko."""
    for rok in range(2024, 2031):
        for miesiac in (1, 2, 7, 12):
            dzien = date(rok, miesiac, 15)
            assert set(rejestr_regul.nieznane_przepisy(dzien)) <= set(
                rejestr_regul.brakujace(dzien)
            ), dzien


def test_stempel_jest_niepelny_dokladnie_wtedy_gdy_czegos_nie_znamy():
    """Znacznik ma być funkcją stanu wiedzy, a nie ozdobą stawianą
    przy wybranych datach. Przemiatanie kilkunastu lat kosztuje
    milisekundy, a wyłapie każdą przyszłą rozbieżność między tym, co
    stempel obiecuje, a tym, co rejestr wie."""
    for rok in range(2020, 2036):
        for miesiac in range(1, 13):
            dzien = date(rok, miesiac, 1)
            stempel = rejestr_regul.wersja_regul(dzien)
            assert rejestr_regul.czy_stempel_niepelny(stempel) is bool(
                rejestr_regul.nieznane_przepisy(dzien)
            ), dzien


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def _stempel_zamkniecia(conn: sqlite3.Connection, okres: str) -> str | None:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT wersja_regul FROM zamkniecie_miesiaca WHERE okres = ?", (okres,)
    ).fetchone()
    assert wiersz is not None, f"miesiąc {okres} nie został zamknięty"
    wartosc: str | None = wiersz["wersja_regul"]
    return wartosc


def test_zamkniecie_miesiaca_bez_przepisow_stempluje_niepelna_wiedze(
    conn: sqlite3.Connection,
):
    """Miejsce, w którym kłamstwo trafiało do danych na pięć lat.

    Stała tu kiedyś obsługa odmowy `podatki.brak_reguly`, która nie mogła się
    odpalić nigdy, bo `wersja_regul` łykało brak w środku. Miesiąc poza
    horyzontem zamykał się więc stemplem wyglądającym na porządny.

    Zamknięcie ma nadal przechodzić — zamknięcie księgi to czynność
    księgowa i nie ma powodu wstrzymywać jej dlatego, że ZUS nie ogłosił
    jeszcze kwot — ale stempel ma mówić prawdę."""
    zamkniecie.zamknij_miesiac(conn, "2028-03")

    stempel = _stempel_zamkniecia(conn, "2028-03")
    assert stempel is not None, (
        "brak stempla byłby cofnięciem się do NULL-a: zapisem, z którego "
        "nie wynika, czy nie było czego stemplować, czy ktoś zapomniał"
    )
    assert rejestr_regul.czy_stempel_niepelny(stempel) is True
    assert stempel == rejestr_regul.wersja_regul(date(2028, 3, 1))


def test_zamkniecie_miesiaca_znanego_stempluje_bez_znacznika(conn: sqlite3.Connection):
    """Druga połowa tej samej pary. Gdyby znacznik pojawiał się zawsze,
    przestałby cokolwiek znaczyć.

    Wartość zaktualizowana z tego samego powodu i tym samym
    trybem co w `test_stemple_juz_lezace_w_bazie_daja_sie_nadal_odtworzyc`
    wyżej — patrz tamten komentarz (dołożyły reguły skali i limit
    ulgi na start do rejestru, oba progi wcześniejsze niż 2026-07; potem
    fp_stawka 1,0% i fs_stawka 1,45% oraz zus_mzp_limit_rocznej_bazy; teraz
    klucze płacowe E2a — udziały E/R, KUP i fgsp_stawka, patrz wyżej)."""
    zamkniecie.zamknij_miesiac(conn, "2026-07")

    stempel = _stempel_zamkniecia(conn, "2026-07")
    assert stempel == "dd0ee08bc5f40f96"
    assert rejestr_regul.czy_stempel_niepelny(stempel) is False
