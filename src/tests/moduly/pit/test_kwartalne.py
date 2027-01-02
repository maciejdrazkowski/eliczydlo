"""Zaliczki PIT za okres i kwartalne: terminy, wpłata z progiem 1000 zł i prawo do zaliczek kwartalnych.

Oczekiwane wartości przepisane z opisu kroku N01-1-5 (przykłady 5-01 do 5-23), bez użycia funkcji testowanych.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_kwartalne
from eliczydlo.moduly.pit.dane_wplata import DaneKwartalnych, DaneWplaty, TrybZaliczek, ZapiszDaneKwartalnych
from eliczydlo.moduly.pit.reguly_wplata import WPLATA_ZALICZKI, ZALICZKI_KWARTALNE
from eliczydlo.moduly.pit.usluga_kwartalne import dzien_kursu, termin_zaliczki
from eliczydlo.moduly.rdzen import baza
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
# Dzień zapłaty za okres styczeń 2026 r. liczony na koniec okresu, jak zaliczki miesięczne.
DZIEN_WPLATY = date(2026, 1, 31)
# Zaliczki kwartalne liczy się na 31 grudnia roku, bo prawo dotyczy całego roku.
DZIEN_KWARTALNYCH = date(2026, 12, 31)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _wplata(
    przepisy: Przepisy,
    *,
    tryb: TrybZaliczek = TrybZaliczek.MIESIECZNE,
    zaliczka: str = "0",
    podatek: str | None = None,
    wczesniej: str = "0",
    do_terminu: str = "0",
    razem: str = "0",
    bez: bool = False,
) -> Obliczenie:
    dane = DaneWplaty(
        tryb=tryb,
        zaliczka=Decimal(zaliczka),
        podatek_od_poczatku_roku=None if podatek is None else Decimal(podatek),
        wymagane_wczesniej=Decimal(wczesniej),
        wplacone_do_terminu=Decimal(do_terminu),
        wplacone_razem=Decimal(razem),
        bez_zaliczki=bez,
    )
    return policz(WPLATA_ZALICZKI, dane, cechy=SKALA, na_dzien=DZIEN_WPLATY, przepisy=przepisy)


def _kwartalne(
    przepisy: Przepisy,
    *,
    rozpoczecie: date,
    wczesniejsza: bool | None = False,
    sprzedaz: str | None = None,
    kurs: str | None = None,
) -> Obliczenie:
    dane = DaneKwartalnych(
        rok=2026,
        rozpoczecie=rozpoczecie,
        wczesniejsza_dzialalnosc=wczesniejsza,
        sprzedaz_brutto_poprzedni_rok=None if sprzedaz is None else Decimal(sprzedaz),
        kurs_euro=None if kurs is None else Decimal(kurs),
    )
    return policz(ZALICZKI_KWARTALNE, dane, cechy=SKALA, na_dzien=DZIEN_KWARTALNYCH, przepisy=przepisy)


# Terminy: 5-01 do 5-05 z tabeli „Terminy” opisu. Data zapłaty po przesunięciu na dzień roboczy.
@pytest.mark.parametrize(
    ("okres", "tryb", "termin"),
    [
        (Okres.miesiac(2026, 1), TrybZaliczek.MIESIECZNE, date(2026, 2, 20)),
        (Okres.miesiac(2026, 5), TrybZaliczek.MIESIECZNE, date(2026, 6, 22)),
        (Okres.miesiac(2026, 12), TrybZaliczek.MIESIECZNE, date(2027, 1, 20)),
        (Okres.kwartal(2026, 1), TrybZaliczek.KWARTALNE, date(2026, 4, 20)),
        (Okres.kwartal(2026, 3), TrybZaliczek.KWARTALNE, date(2026, 10, 20)),
    ],
)
def test_termin_zaliczki_z_tabeli(przepisy: Przepisy, okres: Okres, tryb: TrybZaliczek, termin: date) -> None:
    assert termin_zaliczki(przepisy, tryb, okres) == termin


def test_termin_pazdziernik_2026_miesieczne_i_kwartalne(przepisy: Przepisy) -> None:
    # Październik 2026: przy miesięcznych zaliczka do 20.11.2026, a przy kwartalnych cały kwartał do 20.01.2027.
    assert termin_zaliczki(przepisy, TrybZaliczek.MIESIECZNE, Okres.miesiac(2026, 10)) == date(2026, 11, 20)
    assert termin_zaliczki(przepisy, TrybZaliczek.KWARTALNE, Okres.miesiac(2026, 10)) == date(2027, 1, 20)


def test_kurs_do_limitu_na_2026_rok_to_1_pazdziernika_2025(przepisy: Przepisy) -> None:
    # Przykład 5-23: dzień kursu na 2026 r. to 1.10.2025, środa.
    assert dzien_kursu(przepisy, 2026) == date(2025, 10, 1)


# Wpłata za okres (N01-1-5, tabela „Wpłata”, przykłady 5-06 do 5-22).
def test_roznica_do_1000_zl_nie_trzeba_wplacac(przepisy: Przepisy) -> None:
    # 5-06: P 1 999, W 1 000, T 1 000, R 1 000. Różnica 999 zł nie przekracza 1000 zł, więc wymagane tyle co wcześniej.
    wynik = _wplata(przepisy, podatek="1999", wczesniej="1000", do_terminu="1000", razem="1000")
    assert wynik.kwota("wymagane").wartosc == Decimal("1000")
    assert wynik.kwota("nalezna_za_okres").wartosc == Decimal("0")
    assert wynik.kwota("dobrowolna").wartosc == Decimal("999")


def test_roznica_rowna_1000_zl_nie_trzeba_wplacac(przepisy: Przepisy) -> None:
    # 5-07: P 2 000, T 1 000. Różnica dokładnie 1000 zł nie przekracza progu.
    wynik = _wplata(przepisy, podatek="2000", wczesniej="1000", do_terminu="1000", razem="1000")
    assert wynik.kwota("wymagane").wartosc == Decimal("1000")
    assert wynik.kwota("dobrowolna").wartosc == Decimal("1000")


def test_roznica_ponad_1000_zl_wplacana_cala(przepisy: Przepisy) -> None:
    # 5-08: P 2 001, T 1 000. Różnica 1001 zł przekracza próg, więc wymagane to podatek 2001 zł.
    wynik = _wplata(przepisy, podatek="2001", wczesniej="1000", do_terminu="1000", razem="1000")
    assert wynik.kwota("wymagane").wartosc == Decimal("2001")
    assert wynik.kwota("nalezna_za_okres").wartosc == Decimal("1001")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("1001")
    assert wynik.kwota("dobrowolna").wartosc == Decimal("0")


def test_wymagane_wczesniej_nie_maleje(przepisy: Przepisy) -> None:
    # 5-10: P 1 000, W 1 500, T i R 1 500. Wymagane zostaje 1 500, bo wcześniejsza zaliczka się nie zmniejsza.
    wynik = _wplata(przepisy, podatek="1000", wczesniej="1500", do_terminu="1500", razem="1500")
    assert wynik.kwota("wymagane").wartosc == Decimal("1500")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("0")
    assert wynik.kwota("dobrowolna").wartosc == Decimal("0")


def test_do_zaplaty_po_czesciowej_wplacie(przepisy: Przepisy) -> None:
    # 5-18: P 1 400, W 0, T 0, R 500. Za okres 1 400, do zapłaty 900 zł po wpłacie 500 zł.
    wynik = _wplata(przepisy, podatek="1400", wczesniej="0", do_terminu="0", razem="500")
    assert wynik.kwota("nalezna_za_okres").wartosc == Decimal("1400")
    assert wynik.kwota("zalegla_wczesniejsza").wartosc == Decimal("0")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("900")
    assert wynik.kwota("dobrowolna").wartosc == Decimal("0")


def test_zaleglosc_z_poprzedniego_okresu_bez_nowej_zaliczki(przepisy: Przepisy) -> None:
    # 5-19: P 800, W 2 000, T 0, R 0. Różnica 800 zł jest w progu, więc zostaje zaległość 2 000 zł.
    wynik = _wplata(przepisy, podatek="800", wczesniej="2000", do_terminu="0", razem="0")
    assert wynik.kwota("wymagane").wartosc == Decimal("2000")
    assert wynik.kwota("nalezna_za_okres").wartosc == Decimal("0")
    assert wynik.kwota("zalegla_wczesniejsza").wartosc == Decimal("2000")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("2000")
    assert wynik.kwota("dobrowolna").wartosc == Decimal("0")


def test_zaliczka_za_okres_i_zaleglosc_razem(przepisy: Przepisy) -> None:
    # 5-20: P 5 000, W 3 000, T 0, R 0. Wymagane 5 000 zł, za okres 2 000 zł, zaległe 3 000 zł.
    wynik = _wplata(przepisy, podatek="5000", wczesniej="3000", do_terminu="0", razem="0")
    assert wynik.kwota("wymagane").wartosc == Decimal("5000")
    assert wynik.kwota("nalezna_za_okres").wartosc == Decimal("2000")
    assert wynik.kwota("zalegla_wczesniejsza").wartosc == Decimal("3000")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("5000")
    assert wynik.kwota("dobrowolna").wartosc == Decimal("0")


def test_uproszczona_wymagane_to_wczesniej_plus_zaliczka(przepisy: Przepisy) -> None:
    # 5-09: uproszczone, zaliczka 300, W 600, T i R po 600. Wymagane 900 zł, za okres 300 zł, do zapłaty 300 zł.
    wynik = _wplata(
        przepisy, tryb=TrybZaliczek.UPROSZCZONE, zaliczka="300", wczesniej="600", do_terminu="600", razem="600"
    )
    assert wynik.kwota("wymagane").wartosc == Decimal("900")
    assert wynik.kwota("nalezna_za_okres").wartosc == Decimal("300")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("300")
    assert wynik.kwota("dobrowolna").wartosc == Decimal("0")


def test_bez_zaliczki_nie_sprawdza_progu(przepisy: Przepisy) -> None:
    # 5-17: bez zaliczki, W 1 615, T i R po 1 615. Cały okres zawieszony, więc do zapłaty 0 zł.
    wynik = _wplata(przepisy, podatek="5130", wczesniej="1615", do_terminu="1615", razem="1615", bez=True)
    assert wynik.kwota("wymagane").wartosc == Decimal("1615")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("0")


def test_bez_zaliczki_zaleglosc_z_wczesniejszych(przepisy: Przepisy) -> None:
    # 5-22: bez zaliczki, W 1 615, R 1 000. Zaległe 615 zł, do zapłaty 615 zł.
    wynik = _wplata(przepisy, wczesniej="1615", razem="1000", bez=True)
    assert wynik.kwota("zalegla_wczesniejsza").wartosc == Decimal("615")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("615")


# Zaliczki kwartalne (N01-1-5, przykłady 5-11 do 5-16, 5-21). Kwota 2 000 000 euro przeliczana kursem, w zaokrągleniu do 1000 zł.
def test_maly_podatnik_sprzedaz_na_granicy_limitu_wolno(przepisy: Przepisy) -> None:
    # 5-11: kurs 4,2587, limit 8 517 400 zł zaokrąglony do 8 517 000 zł, sprzedaż 8 517 000 zł.
    wynik = _kwartalne(przepisy, rozpoczecie=date(2020, 1, 10), sprzedaz="8517000", kurs="4.2587")
    assert wynik.ustalenie("kwartalne_dozwolone").wartosc is True
    assert wynik.ustalenie("wykazac_w_zeznaniu").wartosc is True


def test_maly_podatnik_sprzedaz_ponad_limit_odmowa(przepisy: Przepisy) -> None:
    # 5-12: jak wyżej, sprzedaż 8 517 001 zł przekracza limit 8 517 000 zł.
    with pytest.raises(Odmowa) as blad:
        _kwartalne(przepisy, rozpoczecie=date(2020, 1, 10), sprzedaz="8517001", kurs="4.2587")
    assert blad.value.kod == "pit.kwartalne_niedozwolone"


def test_maly_podatnik_limit_zaokraglony_w_gore(przepisy: Przepisy) -> None:
    # 5-13: kurs 4,2588, limit 8 517 600 zł zaokrąglony do 8 518 000 zł, sprzedaż 8 518 000 zł mieści się.
    wynik = _kwartalne(przepisy, rozpoczecie=date(2020, 1, 10), sprzedaz="8518000", kurs="4.2588")
    assert wynik.ustalenie("kwartalne_dozwolone").wartosc is True


def test_maly_podatnik_sprzedaz_tuz_pod_limitem(przepisy: Przepisy) -> None:
    # 5-21: kurs 4,2587, sprzedaż 8 516 999 zł jest pod limitem 8 517 000 zł.
    wynik = _kwartalne(przepisy, rozpoczecie=date(2020, 1, 10), sprzedaz="8516999", kurs="4.2587")
    assert wynik.ustalenie("kwartalne_dozwolone").wartosc is True


def test_rozpoczynajacy_bez_wczesniejszej_dzialalnosci_wolno(przepisy: Przepisy) -> None:
    # 5-14: start 1.04.2026 bez wcześniejszej działalności, sprzedaży i kursu nie trzeba.
    wynik = _kwartalne(przepisy, rozpoczecie=date(2026, 4, 1), wczesniejsza=False)
    assert wynik.ustalenie("kwartalne_dozwolone").wartosc is True


def test_rozpoczynajacy_bez_odpowiedzi_o_wczesniejszej_dzialalnosci(przepisy: Przepisy) -> None:
    # 5-15: start 1.04.2026, odpowiedź o wcześniejszej działalności nie została podana.
    with pytest.raises(Odmowa) as blad:
        _kwartalne(przepisy, rozpoczecie=date(2026, 4, 1), wczesniejsza=None)
    assert blad.value.kod == "pit.brak_odpowiedzi_dzialalnosc"


def test_maly_podatnik_bez_sprzedazy_poprzedniego_roku(przepisy: Przepisy) -> None:
    # 5-16: start w 2020 r., sprzedaż poprzedniego roku nie podana.
    with pytest.raises(Odmowa) as blad:
        _kwartalne(przepisy, rozpoczecie=date(2020, 1, 10), sprzedaz=None, kurs="4.2587")
    assert blad.value.kod == "pit.brak_sprzedazy_poprzedniego_roku"


def test_wplata_bez_podatku_przy_zwyklej_zaliczce_to_blad_programu(przepisy: Przepisy) -> None:
    # Moduł zawsze podaje podatek poza uproszczoną, więc brak go to błąd programu.
    with pytest.raises(ValueError):
        _wplata(przepisy, podatek=None, wczesniej="0", do_terminu="0", razem="0")


# Usługa zapisu sprzedaży i odpowiedzi (N01-1-5, przykłady 5-24, 5-25, 5-29) na bazie testowej.
NIP = "1234567890"
POCZATEK = date(2020, 1, 10)
TERAZ = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def kontekst(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "kwartalne.sqlite")
    k = replace(kontekst_testowy(conn), zegar=Zegar(TERAZ), przepisy=przepisy)
    with transakcja(conn):
        baza.wstaw_podmiot(conn, NIP, POCZATEK, k.zegar.teraz())
    yield k
    conn.close()


def _zapisz(k: Kontekst, sprzedaz: str | None) -> Decimal | None:
    wynik = usluga_kwartalne.zapisz_dane_kwartalnych(
        k,
        ZapiszDaneKwartalnych(
            rok=2026,
            wspolnik_id=None,
            wczesniejsza_dzialalnosc=None,
            sprzedaz_brutto=None if sprzedaz is None else Decimal(sprzedaz),
        ),
    )
    return wynik.sprzedaz_brutto


def test_sprzedaz_pusta_zostawia_zapisana_kwote(kontekst: Kontekst) -> None:
    # 5-24: zapis sprzedaży 100, potem puste pole: zostaje 100.
    assert _zapisz(kontekst, "100") == Decimal("100")
    assert _zapisz(kontekst, None) == Decimal("100")


def test_sprzedaz_zero_obowiazuje(kontekst: Kontekst) -> None:
    # 5-25: zapis 0 obowiązuje, więc wpisane zero zastępuje 100.
    assert _zapisz(kontekst, "100") == Decimal("100")
    assert _zapisz(kontekst, "0") == Decimal("0")


def test_zmiana_sprzedazy_zastepuje_wpis(kontekst: Kontekst) -> None:
    # Zmiana kwoty cofa stary wpis i zapisuje nowy, więc wynik pokazuje tylko nową kwotę.
    assert _zapisz(kontekst, "100") == Decimal("100")
    assert _zapisz(kontekst, "250") == Decimal("250")


def test_sprzedaz_ujemna_odmowa(kontekst: Kontekst) -> None:
    # 5-29: sprzedaż −1 zł to odmowa pit.sprzedaz_ujemna.
    with pytest.raises(Odmowa) as blad:
        _zapisz(kontekst, "-1")
    assert blad.value.kod == "pit.sprzedaz_ujemna"
