"""Testy podatki.deklaracja: wyliczenie narastająco czytane wprost z
KPIR, z uwzględnieniem miesięcy BEZ żadnych wpisów (minimum składki
zdrowotnej należy się co miesiąc niezależnie od przychodu — 
scenariusz lipiec-sierpień 2026: sprzedaży nie
było). Oczekiwane kwoty policzone RĘCZNIE, nie testowaną funkcją."""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja, profil as podatki_profil, stawki, wplaty
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from tests.conftest import zasiej_koszt_kpir, zasiej_zbieg_tytulow


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil_liniowy(conn: sqlite3.Connection) -> None:
    """Profil liniowy od 1.01.2026 (jak firma na produkcji). Bez profilu program
    odmawia liczenia zaliczki i składki, więc każdy test liczący je go zakłada."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )


def test_zakres_miesiecy_obejmuje_granice_roku():
    assert deklaracja._zakres_miesiecy("2026-11", "2027-02") == [
        "2026-11",
        "2026-12",
        "2027-01",
        "2027-02",
    ]


def test_zakres_miesiecy_odwrocony_to_blad():
    with pytest.raises(ValueError):
        deklaracja._zakres_miesiecy("2026-08", "2026-07")


def test_lipiec_sierpien_bez_sprzedazy_zaliczka_zero_skladka_minimum(
    conn: sqlite3.Connection,
):
    _profil_liniowy(conn)
    # Scenariusz: remanent zerowy na 14.07.2026, ZERO wpisów
    # przychodowych/kosztowych w lipcu i sierpniu (sprzedaży nie było).
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )

    wynik_lipiec = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-07")
    # Ręcznie: dochód lipca = 0; składka = max(0, 432.54) = 432.54;
    # podstawa zaliczki = max(0 - min(432.54,14100), 0) = 0; zaliczka = 0.
    assert wynik_lipiec.przychod == Decimal("0")
    assert wynik_lipiec.dochod == Decimal("0")
    assert wynik_lipiec.skladka_zdrowotna == Decimal("432.54")
    assert wynik_lipiec.zaliczka_biezaca == Decimal("0")

    wynik_sierpien = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-08")
    # Ręcznie: sierpień to DRUGI miesiąc BEZ ŻADNEGO wpisu w KPIR (nie ma
    # nawet pustego wiersza — miesiąc nie istnieje w kpir_wpis w ogóle),
    # a mimo to składka minimum 432.54 MUSI się doliczyć (inaczej program
    # zaniżyłby zobowiązanie wobec ZUS o miesiąc bez ruchu w księdze).
    # dochód narastająco = 0 + 0 = 0
    # składka narastająco = 432.54 + 432.54 = 865.08
    # zaliczka narastająco = round(max(0 - min(865.08,14100),0)*0.19) = 0
    # zaliczka bieżąca (sierpień) = 0 - 0 (lipiec) = 0
    assert wynik_sierpien.dochod == Decimal("0")
    assert wynik_sierpien.skladka_zdrowotna == Decimal("432.54")
    assert wynik_sierpien.dochod_narastajaco == Decimal("0")
    assert wynik_sierpien.skladka_zdrowotna_narastajaco == Decimal("865.08")
    assert wynik_sierpien.zaliczka_narastajaco == Decimal("0")
    assert wynik_sierpien.zaliczka_biezaca == Decimal("0")


def test_narastajaco_z_przychodem_w_drugim_miesiacu(conn: sqlite3.Connection):
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    # Lipiec: brak przychodu (jak w rzeczywistości). Sierpień: przychód
    # 5000 zł netto, zero kosztów — dokładnie scenariusz B z
    # test_podatki_obliczenia.py, żeby wynik dało się zweryfikować
    # krzyżowo z już zweryfikowanymi tam liczbami.
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-08")

    # Ręcznie, przy PUSTEJ ewidencji wpłat (rejestr `podatki.wplaty` nic
    # nie zawiera, więc składka zapłacona = 0,00 zł):
    #   lipiec:   dochód=0, składka NALEŻNA=432.54, zaliczka narastająco=0
    #   sierpień: przychód=5000, koszty=0, dochód=5000,
    #             składka należna = max(5000*0.049, 432.54) = 432.54
    #             dochód narastająco = 0 + 5000 = 5000
    #             składka NALEŻNA narastająco = 432.54 + 432.54 = 865.08
    #             składka ZAPŁACONA narastająco = 0.00  <- nic nie wpłacono
    #             podstawa = 5000 - 0 = 5000
    #             zaliczka narastająco = round(5000 * 0.19) = 950
    #
    # Odliczyć wolno wyłącznie składkę faktycznie zapłaconą (art. 30c ust.
    # 2 ustawy o PIT). Wcześniej program odliczał tu 865,08 zł mimo
    # zerowych wpłat i wychodziło 786 zł — o 164 zł za mało do wpłaty.
    assert wynik.przychod == Decimal("5000")
    assert wynik.dochod == Decimal("5000")
    assert wynik.skladka_zdrowotna == Decimal("432.54")
    assert wynik.dochod_narastajaco == Decimal("5000")
    assert wynik.skladka_zdrowotna_narastajaco == Decimal("865.08")
    assert wynik.skladka_zdrowotna_zaplacona_narastajaco == Decimal("0")
    assert wynik.zaliczka_narastajaco == Decimal("950")
    assert wynik.zaliczka_biezaca == Decimal("950")
    # Lipiec był wymagalny (termin 20.08) i nieopłacony — 432,54 zł
    # zaległości. Sierpniowa składka jeszcze nie jest zaległa.
    assert wynik.zaleglosc_skladki_zdrowotnej == Decimal("432.54")
    assert wynik.zaleglosc_zaliczek == Decimal("0")


def test_wplacona_skladka_wchodzi_do_odliczenia_i_obniza_zaliczke(
    conn: sqlite3.Connection,
):
    """Ten sam scenariusz co wyżej, ale obie składki są zapłacone.

    Wynik ma wrócić do 786 zł — tej samej liczby, jaką program pokazywał
    PRZED wprowadzeniem ewidencji wpłat. To jest dowód, że ewidencja nie
    zmieniła reguły podatkowej, tylko przestała zakładać zapłatę: przy
    faktycznej zapłacie odliczenie jest identyczne jak dawniej."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )
    # Składka za lipiec zapłacona 20.08, za sierpień 15.09 — obie w tym
    # samym roku podatkowym, obie przed końcem miesiąca docelowego? NIE:
    # wrześniowy przelew jest PO sierpniu, więc kasowo do sierpniowego
    # wyliczenia wchodzi tylko lipcowa. Druga wpłata jest tu po to, żeby
    # test pilnował właśnie tego odcięcia.
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 8, 20),
        okres="2026-07",
        kwota=Decimal("432.54"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 15),
        okres="2026-08",
        kwota=Decimal("432.54"),
    )

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-08")

    # Kasowo do sierpnia weszła tylko wpłata z 20.08:
    #   podstawa = 5000 - 432.54 = 4567.46
    #   zaliczka = round(4567.46 * 0.19) = round(867.8174) = 868
    assert wynik.skladka_zdrowotna_zaplacona_narastajaco == Decimal("432.54")
    assert wynik.zaliczka_narastajaco == Decimal("868")
    # Lipiec opłacony w terminie — zero zaległości.
    assert wynik.zaleglosc_skladki_zdrowotnej == Decimal("0")

    # A za wrzesień, gdy druga wpłata jest już kasowo „w kasie",
    # odliczenie obejmuje obie składki i wynik wraca do dawnych 786 zł.
    wynik_wrzesien = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-09")
    assert wynik_wrzesien.skladka_zdrowotna_zaplacona_narastajaco == Decimal("865.08")
    assert wynik_wrzesien.zaliczka_narastajaco == Decimal("786")


def test_wylicz_narastajaco_rok_bez_stawek_rzuca_blad_czytelny(conn: sqlite3.Connection):
    _profil_liniowy(conn)
    # Defekt naprawiony: silnik NIE może po cichu policzyć
    # zaliczki roku 2028 stawkami 2027 — brak stawki_2028.py ma dawać
    # twardy, czytelny błąd, zanim cokolwiek się policzy.
    with pytest.raises(PodatkiError, match="2028"):
        deklaracja.wylicz_narastajaco(conn, "2028-01", "2028-01")


def test_generuj_wydruk_zawiera_kluczowe_kwoty(conn: sqlite3.Connection):
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    tresc = deklaracja.generuj_wydruk(
        conn,
        koniec_dzialalnosci=None,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-08",
        dzisiaj=date(2026, 8, 28),
        nip_firmy="1122003017",
    )
    assert "Zaliczka do zapłaty za 2026-08" in tresc
    assert "432.54 zł" in tresc
    assert "05 10" in tresc
    assert "1122003017" in tresc
    assert "nie wpłacasz i nie informujesz" in tresc


def test_wydruk_nie_nazywa_skladki_zaplacona_i_ostrzega_o_odliczeniu(
    conn: sqlite3.Connection,
):
    _profil_liniowy(conn)
    # Defekt: wydruk pisał "Zapłacona składka zdrowotna narastająco", choć
    # program NIE ma źródła danych o wpłatach do ZUS — liczy wyłącznie
    # składkę należną. Przy dodatnim dochodzie i niezapłaconej składce
    # zawyżało to odliczenie (art. 30c ust. 2 ustawy o PIT) i zaniżało
    # zaliczkę do wpłaty. Wydruk roczny miał na to zastrzeżenie od
    # początku, miesięczny nie miał żadnego.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    tresc = deklaracja.generuj_wydruk(
        conn,
        koniec_dzialalnosci=None,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-08",
        dzisiaj=date(2026, 8, 28),
        nip_firmy="1122003017",
    )
    assert "Zapłacona składka zdrowotna" not in tresc
    assert "Składka zdrowotna należna narastająco" in tresc
    # Wydruk łamie akapit na szerokość pliku (stała jest jednym
    # wierszem, bo trafia też do QLabel), więc porównujemy po
    # znormalizowaniu białych znaków — inaczej test przechodziłby albo
    # padał w zależności od tego, gdzie akurat wypadnie zawinięcie.
    def _plask(t: str) -> str:
        return " ".join(t.split())

    assert (
        _plask(deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA)
        in _plask(tresc)
    )
    # Ostrzeżenie ma nazywać oba skutki, nie tylko jeden — inaczej czytelnik
    # nie wie, w którą stronę pomyli się kwota do wpłaty. Po wprowadzeniu
    # ewidencji wpłat kierunek błędu się ODWRÓCIŁ i to jest celowe:
    # zapomniany wpis zaniża odliczenie i każe zapłacić za dużo (błąd
    # widoczny od razu), zamiast zawyżać odliczenie i po cichu zaniżać
    # zaliczkę (błąd wychodzący dopiero przy kontroli).
    assert "zaniża odliczenie" in deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA
    assert "zawyża zaliczkę" in deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA
    # Kasowy charakter odliczenia musi być powiedziany wprost — to jest
    # pułapka przełomu roku, nie szczegół redakcyjny.
    assert "w roku następnym" in deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA
    # Zdanie czyta się w oknie, na stronie i w CLI, więc nie niesie polecenia CLI (to było w oknie surowo).
    assert "podatki wplata" not in deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA
    assert "ewidencji wpłat" in deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA


def test_wydruk_nie_nazywa_zaliczek_zaplaconymi(conn: sqlite3.Connection):
    _profil_liniowy(conn)
    # Bliźniak defektu ze składką: rubryka "Zaliczka zapłacona w
    # poprzednich miesiącach" była wynikiem przeliczenia księgi, nie
    # odczytem wpłat na mikrorachunek (program nie zna jego stanu).
    # Niewpłacona wcześniejsza zaliczka zaniżała kwotę do zapłaty za
    # bieżący miesiąc.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    tresc = deklaracja.generuj_wydruk(
        conn,
        koniec_dzialalnosci=None,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-08",
        dzisiaj=date(2026, 8, 28),
        nip_firmy="1122003017",
    )

    def _plask(t: str) -> str:
        return " ".join(t.split())

    assert "Zaliczka zapłacona w poprzednich miesiącach" not in tresc
    assert "Zaliczka należna za poprzednie miesiące" in tresc
    assert (
        _plask(deklaracja.ZASTRZEZENIE_ZALICZKI_NALEZNE_NIE_ZAPLACONE)
        in _plask(tresc)
    )


def test_miesiac_poprzedni_przechodzi_przez_granice_roku():
    assert deklaracja._miesiac_poprzedni("2027-01") == "2026-12"
    assert deklaracja._miesiac_poprzedni("2026-09") == "2026-08"
    assert deklaracja._miesiac_poprzedni("2026-03") == "2026-02"


def _przychod(conn: sqlite3.Connection, miesiac: str, kwota: str, dzien: int = 15) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=int(miesiac[:4]),
        miesiac=miesiac,
        data_zdarzenia=date(int(miesiac[:4]), int(miesiac[5:7]), dzien),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def test_skladka_idzie_od_dochodu_miesiaca_poprzedniego(conn: sqlite3.Connection):
    """Art. 81 ust. 2c: podstawą składki za dany miesiąc jest dochód
    narastający ustalony za miesiąc BEZPOŚREDNIO POPRZEDZAJĄCY.
    Tu w każdym miesiącu przed wrześniem dochód wynosi 0, więc narastanie
    niczego nie zmienia i test sprawdza sam przesunięcie o miesiąc.

    Kwoty dobrane tak, żeby obie reguły dawały różne liczby — przy dochodzie
    poniżej progu minimum (poniżej 8 827,35 zł) jedna i druga wychodzą na to
    samo 432,54 zł i test niczego by nie dowodził."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    # Wrzesień z dużym przychodem, październik pusty.
    _przychod(conn, "2026-09", "40000")

    wynik_wrzesien = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-09")
    # Ręcznie: podstawą składki za wrzesień jest dochód SIERPNIA = 0 zł,
    # więc obowiązuje minimum. Dochód września (40 000 zł) do tej składki
    # NIE wchodzi — wejdzie do składki za październik.
    assert wynik_wrzesien.dochod == Decimal("40000")
    assert wynik_wrzesien.miesiac_podstawy_skladki == "2026-08"
    assert wynik_wrzesien.dochod_podstawy_skladki == Decimal("0")
    assert wynik_wrzesien.skladka_zdrowotna == Decimal("432.54")

    wynik_pazdziernik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-10")
    # Ręcznie: podstawą składki za październik jest dochód WRZEŚNIA
    # = 40 000 zł; 4,9% * 40 000 = 1 960,00 > 432,54, więc minimum nie gra.
    # Sam październik jest w księdze pusty — gdyby program liczył składkę od
    # dochodu tego samego miesiąca, wyszłoby minimum.
    assert wynik_pazdziernik.dochod == Decimal("0")
    assert wynik_pazdziernik.miesiac_podstawy_skladki == "2026-09"
    assert wynik_pazdziernik.dochod_podstawy_skladki == Decimal("40000")
    assert wynik_pazdziernik.skladka_zdrowotna == Decimal("1960.00")
    # Narastająco: lipiec–wrzesień po minimum + październik 1 960,00.
    assert wynik_pazdziernik.skladka_zdrowotna_narastajaco == Decimal("432.54") * 3 + Decimal(
        "1960.00"
    )


def test_pierwszy_miesiac_dzialalnosci_idzie_z_minimum(conn: sqlite3.Connection):
    """Poprzednika w księdze nie ma, bo działalności jeszcze nie było —
    podstawa zerowa, składka z minimum. Tak liczy to ZUS i tak samo wyjdzie
    tu nawet przy wysokim przychodzie pierwszego miesiąca."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _przychod(conn, "2026-07", "40000", dzien=20)

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-07")

    assert wynik.dochod == Decimal("40000")
    assert wynik.miesiac_podstawy_skladki == "2026-06"
    assert wynik.dochod_podstawy_skladki == Decimal("0")
    assert wynik.skladka_zdrowotna == Decimal("432.54")


def test_styczen_bierze_podstawe_z_grudnia_a_minimum_ze_swojego_roku_skladkowego(
    conn: sqlite3.Connection,
):
    """Dwie osie naraz i żadna nie może przykryć drugiej.

    Styczeń 2026 należy jeszcze do roku składkowego 2025/2026 (minimum
    314,96 zł), a podstawę bierze z grudnia 2025 — czyli z miesiąca, którego
    w tej księdze nie ma. Reguła minimum rozstrzyga się po miesiącu, ZA
    który składka jest należna, a nie po miesiącu, z którego pochodzi
    dochód."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    # Wysoki dochód SAMEGO stycznia — po to, żeby obie reguły dawały tu
    # różne liczby: liczenie od dochodu bieżącego miesiąca dałoby
    # 4,9% * 40 000 = 1 960,00 zł zamiast minimum.
    _przychod(conn, "2026-01", "40000", dzien=20)

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-01", rok=2026)

    assert wynik.dochod == Decimal("40000")
    assert wynik.miesiac_podstawy_skladki == "2025-12"
    assert wynik.dochod_podstawy_skladki == Decimal("0")
    assert wynik.skladka_zdrowotna == Decimal("314.96")


def test_wydruk_nazywa_miesiac_podstawy_skladki(conn: sqlite3.Connection):
    """Wydruk pokazywał „Dochód za {miesiąc} (podstawa naliczenia)" z
    dochodem miesiąca bieżącego — czytelnik dostawał kwotę składki, której
    nie dało się odtworzyć z żadnej liczby w tej samej tabeli."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _przychod(conn, "2026-09", "40000")

    tresc = deklaracja.generuj_wydruk(
        conn,
        koniec_dzialalnosci=None,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-10",
        dzisiaj=date(2026, 10, 28),
        nip_firmy="1122003017",
    )

    assert "| Dochód za 2026-09 (podstawa naliczenia) | 40000.00 zł |" in tresc
    assert "**Składka zdrowotna za 2026-10** | **1960.00 zł**" in tresc
    assert "art. 81 ust. 2c" in tresc


def test_styczen_liczy_sie_od_niezerowego_grudnia(conn: sqlite3.Connection):
    """Ścieżka, na której stoi rozliczenie roczne: rok składkowy przechodzi
    przez granicę roku kalendarzowego, więc składka za styczeń bierze
    podstawę z grudnia POPRZEDNIEGO roku.

    Test na niezerowej kwocie świadomie: przy pustym grudniu przechodzi
    także implementacja, która nigdy nie sięga do księgi wstecz i po prostu
    podstawia zero dla pierwszego miesiąca zakresu."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _przychod(conn, "2026-12", "40000")

    wynik = deklaracja.wylicz_narastajaco(conn, "2027-01", "2027-01", rok=2026)

    assert wynik.miesiac_podstawy_skladki == "2026-12"
    assert wynik.dochod_podstawy_skladki == Decimal("40000")
    # Ręcznie: 40 000 * 4,9% = 1 960,00 — a styczeń 2027 należy jeszcze do
    # roku składkowego 2026/2027, więc minimum wynosi tam 432,54 zł i nie
    # wiąże. Sam styczeń 2027 jest w księdze pusty.
    assert wynik.dochod == Decimal("0")
    assert wynik.skladka_zdrowotna == Decimal("1960.00")


def test_wydruk_bierze_minimum_z_miesiaca_a_nie_ze_stalej_roku(conn: sqlite3.Connection):
    """Styczeń należy do roku składkowego, który zaczął się rok wcześniej.

    Wydruk za 2026-01 pokazywał „nie mniej niż 432,54 zł" przy składce
    policzonej z minimum 314,96 zł — dwa odczyty tego samego przepisu w
    jednej tabeli."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )

    tresc = deklaracja.generuj_wydruk(
        conn,
        koniec_dzialalnosci=None,
        miesiac_startowy="2026-01",
        miesiac_docelowy="2026-01",
        dzisiaj=date(2026, 1, 28),
        nip_firmy="1122003017",
    )

    assert "nie mniej niż 314.96 zł" in tresc
    assert "432.54" not in tresc
    assert "**Składka zdrowotna za 2026-01** | **314.96 zł**" in tresc


def test_wydruk_nie_udaje_ze_miesiac_przed_startem_mial_zerowy_dochod(
    conn: sqlite3.Connection,
):
    """Czerwiec 2026 nie jest miesiącem o zerowym dochodzie, tylko
    miesiącem, w którym firmy nie było."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )

    tresc = deklaracja.generuj_wydruk(
        conn,
        koniec_dzialalnosci=None,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-07",
        dzisiaj=date(2026, 7, 28),
        nip_firmy="1122003017",
    )

    assert "Dochód za 2026-06" not in tresc
    assert "działalności jeszcze nie było" in tresc


def test_odmawia_gdy_forma_zmienia_sie_w_srodku_przebiegu(conn: sqlite3.Connection):
    """Forma wyżej jest rozstrzygana WYŁĄCZNIE na
    `miesiac_docelowy` — samą tą kontrolą nie wykryto by, że forma
    zmieniła się GDZIEŚ W ŚRODKU przebiegu, nie na jego końcu. Tu:
    profil 'skala' do 28.02, a od 1.03 'liniowy' — stan mieszany wstawiony wprost
    do bazy, bo program nie zmienia formy w trakcie roku. Cel = kwiecień ('liniowy')
    byłby sam w sobie zgodny ze starą kontrolą — dopiero sprawdzenie CAŁEGO
    zakresu łapie styczeń–luty jako 'skala'."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 2, 28),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 3, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )

    with pytest.raises(PodatkiError) as wyjatek:
        deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-04")
    assert "skala" in str(wyjatek.value)
    assert "liniowy" in str(wyjatek.value)


def test_liczy_normalnie_gdy_forma_jednolita_w_calym_przebiegu(conn: sqlite3.Connection):
    """Kontrapunkt do testu wyżej: bramka nie ma być bezwarunkowym
    `raise`. Profil zapisany WPROST jako jednolicie 'liniowy' (nie
    domyślny fallback bez profilu, którego używają inne testy w tym
    pliku) nadal liczy się normalnie — te same liczby co
    `test_narastajaco_z_przychodem_w_drugim_miesiacu` wyżej, bo forma
    rozstrzygnięta JAWNIE przez profil daje ten sam wynik co fallback,
    którego używała ta funkcja przed."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-08")

    assert wynik.dochod_narastajaco == Decimal("5000")
    assert wynik.zaliczka_narastajaco == Decimal("950")


def test_skladka_za_okres_na_ryczalcie_nie_wchodzi_do_odliczenia_liniowca(conn: sqlite3.Connection):
    """Grudzień 2025 był na ryczałcie, a od 1.01.2026 profil liniowy. Składka za grudzień 2025
    zapłacona 20.01.2026 (600 zł) należy do ryczałtu, więc nie obniża odliczenia liniowca w 2026
    (art. 30c ust. 2 ustawy o PIT: odlicza się składkę za okres liniowy zapłaconą w roku). Zapłacona
    składka za styczeń 2026 na liniowym (432,54 zł, 20.02) wchodzi, a grudniowa nie."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 1, 20),
        okres="2025-12",
        kwota=Decimal("600"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 2, 20),
        okres="2026-01",
        kwota=Decimal("432.54"),
    )

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-08")

    assert wynik.skladka_zdrowotna_zaplacona_narastajaco == Decimal("432.54")


def test_zaleglosc_pokazuje_sie_w_sekcji_dopiero_po_terminie(conn: sqlite3.Connection):
    """Wydruk za wrzesień 2026 przed terminem sierpniowych należności (20.09.2026 wypada w niedzielę,
    więc przesunięty na poniedziałek 21.09.2026) pokazuje je jako „do zapłaty do 21.09.2026” poza
    sekcją „Zaległości”. Po terminie ta sama kwota jest już zaległością.

    Ręcznie: lipiec bez przychodu, składka minimum 432,54 zł (4,9% dochodu jest mniejsze). Sierpień:
    przychód 5000 zł, składka należna max(245, 432,54) = 432,54 zł, składka lipcowa zapłacona 20.08,
    więc zaliczka narastająco round((5000 − 432,54) × 0,19) = round(867,82) = 868 zł.
    Należne za sierpień: składka 432,54 zł i zaliczka 868 zł, obie niezapłacone.

    Na starym kodzie wywołanie pada na nieznanym argumencie `dzisiaj`, a sekcja zawsze pisze zaległość
    za poprzedni miesiąc („wymagalne przed 2026-09”), więc asercja `"## Zaległości" not in przed` też by padła.
    """
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 8, 20),
        okres="2026-07",
        kwota=Decimal("432.54"),
    )

    przed = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-09",
        nip_firmy="1122003017",
        koniec_dzialalnosci=None,
        dzisiaj=date(2026, 9, 10),
    )
    assert "do zapłaty do 21.09.2026" in przed
    assert "## Zaległości" not in przed

    po = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-09",
        nip_firmy="1122003017",
        koniec_dzialalnosci=None,
        dzisiaj=date(2026, 9, 22),
    )
    assert "do zapłaty do" not in po
    assert "## Zaległości" in po
    assert "| Składka zdrowotna za okresy wymagalne | **432.54 zł** |" in po
    assert "| Zaliczki PIT-36L za okresy wymagalne | **868 zł** |" in po
    assert "wymagalne przed" not in po


def test_zdanie_o_skladce_podaje_podstawe_skladki_a_nie_dochod_miesiaca(conn: sqlite3.Connection):
    """Wydruk za luty 2026 mówi, ile dochodu wejdzie do składki marca. To jest podstawa składki
    liczona narastająco po stratach, a nie dochód samego lutego.

    Ręcznie: styczeń ma koszt 5000 zł i dochód −5000 zł, więc do składki wchodzi 0 zł. Luty ma
    przychód 8000 zł. Dochód narastająco to −5000 + 8000 = 3000 zł, a podstawa składki za luty
    to 3000,00 zł (pkt 4 odejmuje dochód stycznia, który wyszedł ujemny, czyli 0).

    Stary kod wstawiał dochód lutego (8000 zł) do zdania, więc asercja na „3000,00 zł” pada."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 14), wartosc=Decimal("0"))
    zasiej_koszt_kpir(conn, "2026-01", 5000)
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-02",
        data_zdarzenia=date(2026, 2, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal("8000"),
        nip_pracodawcow=[],
    )

    tresc = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2026-01",
        miesiac_docelowy="2026-02",
        nip_firmy="1122003017",
        koniec_dzialalnosci=None,
        dzisiaj=date(2026, 2, 28),
    )

    assert "Dochód za 2026-02 (3000,00 zł) wejdzie do" in tresc
    assert "(8000 zł)" not in tresc


def test_wydruk_za_miesiac_zakonczenia_nie_pokazuje_skladki_nastepnej(conn: sqlite3.Connection):
    """Działalność kończy się w środku miesiąca i okres ubezpieczenia zamyka się tego samego dnia. Wydruk za miesiąc
    zakończenia podaje składkę tego miesiąca, a zdania o składce następnego miesiąca nie ma, bo jej nie będzie.

    Ręcznie: składka sierpnia liczy się z dochodu lipca, czyli z 0 zł, więc stoi na minimum 432,54 zł. Przychód
    sierpnia 5000 zł wejdzie do składki wrześniowej: 4,9% z 5000 zł to 245 zł, czyli mniej niż minimum. Koniec działalności 15.08.2026, okres ubezpieczenia do 15.08.2026. Stary kod
    po policzeniu składki liczy podstawę składki sierpnia bez daty końca, więc okres ma się kończyć 31.08 i wydruk
    pada na `podatki.brak_okresu_ubezpieczenia`. Asercja na wywołanie `generuj_wydruk` nie przechodzi na starym kodzie."""
    _profil_liniowy(conn)
    okres_id = conn.execute("SELECT id FROM okres_ubezpieczenia").fetchone()[0]
    podatki_ubezpieczenie.zamknij_okres(conn, okres_id=okres_id, obowiazuje_do=date(2026, 8, 15))
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )

    tresc = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-08",
        nip_firmy="1122003017",
        koniec_dzialalnosci=date(2026, 8, 15),
        dzisiaj=date(2026, 8, 28),
    )

    assert "**Składka zdrowotna za 2026-08**" in tresc
    assert "wejdzie do składki" not in tresc


def test_naleznosci_z_terminem_w_przyszlosci_sa_do_zaplaty_nie_zaleglosci(conn: sqlite3.Connection):
    """Wydruk za maj 2026 zrobiony w kwietniu pokazuje należności marca i kwietnia jako „do zapłaty do” ich
    terminów, a nie jako zaległość. Dzień równy terminowi to jeszcze „w terminie”. Dzień po terminie marca
    zamienia marcową należność w zaległość.

    Ręcznie: przychód marca 5000 zł. Składka co miesiąc minimum 432,54 zł (4,9% z 5000 to 245 zł). Zaliczka marca
    round(5000 × 0,19) = 950 zł, zaliczka kwietnia 0 zł. Nic nie wpłacono. Termin marca to 20.04.2026 (poniedziałek),
    termin kwietnia 20.05.2026. Stary kod nie ma nagłówka „Do zapłaty w terminie” ani wiersza za marzec, więc
    asercja na nagłówek pada na nim. Wiersz kwietnia („do zapłaty do”) stary kod już miał, więc sam nie rozstrzyga."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 3, 14), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-03",
        data_zdarzenia=date(2026, 3, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )

    def wydruk(dzisiaj: date) -> str:
        return deklaracja.generuj_wydruk(
            conn,
            miesiac_startowy="2026-03",
            miesiac_docelowy="2026-05",
            nip_firmy="1122003017",
            koniec_dzialalnosci=None,
            dzisiaj=dzisiaj,
        )

    w_terminie = wydruk(date(2026, 4, 10))
    assert "## Do zapłaty w terminie" in w_terminie
    assert "| Składka zdrowotna za 2026-04, do zapłaty do 20.05.2026 | **432.54 zł** |" in w_terminie
    assert "| Składka zdrowotna za 2026-03, do zapłaty do 20.04.2026 | **432.54 zł** |" in w_terminie
    assert "| Zaliczka PIT-36L za 2026-03, do zapłaty do 20.04.2026 | **950 zł** |" in w_terminie
    assert "## Zaległości" not in w_terminie

    w_dniu_terminu = wydruk(date(2026, 4, 20))
    assert "| Zaliczka PIT-36L za 2026-03, do zapłaty do 20.04.2026 | **950 zł** |" in w_dniu_terminu
    assert "## Zaległości" not in w_dniu_terminu

    po_terminie = wydruk(date(2026, 4, 21))
    assert "do zapłaty do 20.04.2026" not in po_terminie
    assert "## Zaległości" in po_terminie
    assert "| Zaliczki PIT-36L za okresy wymagalne | **950 zł** |" in po_terminie
    assert "| Składka zdrowotna za okresy wymagalne | **432.54 zł** |" in po_terminie


def _wynik_marca_po_koncu_lutego(
    tmp_path, nazwa: str, *, data_wplaty_skladek: date | None, zdrowotna: Decimal | None = None
) -> "deklaracja.WynikMiesiaca":
    """Liniowy, zaliczki kwartalne, działalność kończy się 28.02.2026, więc marzec jest miesiącem 3 kwartału po końcu.
    Przychód stycznia 20 000 zł, bez kosztów. Opcjonalnie składki społeczne właściciela za luty: 1 000 zł (okres 2026-02).
    Właściciel ma pełny zakres składek (bez zbiegu z etatem), więc należna składka emerytalna za luty wynosi
    19,52 % × 5 652 zł = 1 103,27 zł i pokrywa odliczane 1 000 zł. Okres z `zasiej_zbieg_tytulow` ma zakres tylko
    zdrowotny, więc składka społeczna za luty byłaby należna 0 zł, a odliczenie (ograniczone do należnej za okres)
    również 0 zł. Dlatego helper nie używa tego okresu."""
    from eliczydlo.core import db
    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.podatki import deklaracja, wplaty
    from eliczydlo.podatki import profil as podatki_profil
    from eliczydlo.podatki import ubezpieczenie
    from tests.conftest import PESEL_WLASCICIELA_TESTOWY

    conn = db.polacz(tmp_path / f"{nazwa}.db")
    try:
        db.migruj(conn)
        uid = ubezpieczenie.zapisz_ubezpieczonego(
            conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA_TESTOWY, rola="wlasciciel"
        )
        ubezpieczenie.zapisz_okres(
            conn,
            ubezpieczony_id=uid,
            kod_tytulu="05 10 00",
            obowiazuje_od=date(2020, 1, 1),
            obowiazuje_do=None,
            podstawa_zdrowotnej="dochod",
            zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
            podstawa_deklarowana="5652.00",
        )
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=None,
            forma_opodatkowania="liniowy",
            status_vat="niezarejestrowany",
            czestotliwosc_jpk="miesieczna",
            zaliczki_sposob="kwartalne",
            wczesniejsza_dzialalnosc=False,
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
        )
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac="2026-01",
            data_zdarzenia=date(2026, 1, 10),
            kraj_kontrahenta="PL",
            nip_kontrahenta="9990001122",
            nazwa_kontrahenta="Kontrahent",
            opis="Faktura",
            kwota_netto=Decimal("20000"),
            nip_pracodawcow=[],
        )
        if data_wplaty_skladek is not None:
            wplaty.zapisz(
                conn,
                rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
                data_wplaty=data_wplaty_skladek,
                okres="2026-02",
                kwota=Decimal("1000"),
            )
        if zdrowotna is not None:
            wplaty.zapisz(
                conn,
                rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
                data_wplaty=date(2026, 3, 10),
                okres="2026-02",
                kwota=zdrowotna,
            )
        wynik = deklaracja.wylicz_miesiac_zaliczki(
            conn,
            "2026-01",
            "2026-03",
            od_dzialalnosci=date(2026, 1, 1),
            koniec_dzialalnosci=date(2026, 2, 28),
        )
        return wynik
    finally:
        conn.close()


def test_zaliczka_za_marzec_po_koncu_odlicza_skladke_zaplacona_w_marcu(tmp_path):
    """Ręcznie: przychód 20 000 zł, bez kosztów i bez składek zdrowotnych wpłat, więc zaliczka za I kwartał to
    19 % × 20 000 zł = 3 800 zł. Składki społeczne za luty 1 000 zł zapłacone 10.03 zmniejszają podstawę do 19 000 zł
    i zaliczkę do 19 % × 19 000 zł = 3 610 zł, dokładnie tak jak wpłata datowana 28.02 (zapłacona w czasie okresu).
    Przed poprawką wpłata z marca nie wchodziła do odliczenia, więc zaliczka z marcem wynosiła 3 800 zł i równość
    z wariantem 28.02 padała."""
    bez_wplaty = _wynik_marca_po_koncu_lutego(tmp_path, "bez", data_wplaty_skladek=None).zaliczka_biezaca
    z_marca = _wynik_marca_po_koncu_lutego(tmp_path, "marzec", data_wplaty_skladek=date(2026, 3, 10)).zaliczka_biezaca
    z_lutego = _wynik_marca_po_koncu_lutego(tmp_path, "luty", data_wplaty_skladek=date(2026, 2, 28)).zaliczka_biezaca

    assert bez_wplaty == Decimal("3800")
    assert z_marca == z_lutego
    assert z_marca < bez_wplaty


def test_zaleglosc_zdrowotnej_po_koncu_maleje_o_wplate_za_wczesniejszy_okres(tmp_path):
    """Test zależności, nie regresji. Działalność kończy się 28.02.2026, marzec jest po końcu. Wpłata składki
    zdrowotnej 1 000 zł za luty (okres 2026-02), zapłacona 10.03.2026, zmniejsza zaległość, bo zaległość liczy wpłaty
    po okresie (`wplaty.suma_zaplacona_za_okresy_do`), a nie po dacie przelewu. Oczekiwane: różnica zaległości z tą
    wpłatą i bez niej to dokładnie 1 000 zł. Asercja dotyczy różnicy, więc nie zależy od bezwzględnej składki należnej.
    Warunek: składka należna narastająco do lutego jest co najmniej 1 000 zł, żeby `max(…, 0)` nie uciął różnicy.
    Przy dochodzie stycznia 20 000 zł ta składka wynosi 9 % = 1 800 zł, ale tę wartość w tej wersji nie sprawdzono
    na biegu. Kod zaległości nie był zmieniany, więc test przechodzi także na kodzie sprzed tej serii."""
    bez = _wynik_marca_po_koncu_lutego(tmp_path, "zal_bez", data_wplaty_skladek=None)
    z_wplata = _wynik_marca_po_koncu_lutego(tmp_path, "zal_z", data_wplaty_skladek=None, zdrowotna=Decimal("1000"))

    assert bez.zaleglosc_skladki_zdrowotnej - z_wplata.zaleglosc_skladki_zdrowotnej == Decimal("1000")
