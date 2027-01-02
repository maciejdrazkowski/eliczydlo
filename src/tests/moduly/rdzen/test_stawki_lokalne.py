"""Stawki, obowiązek i terminy podatków lokalnych: reguły bez bazy.

Oczekiwane wartości są przepisane ręcznie z tekstu ustawy o podatkach i opłatach lokalnych (DU/1991/31) i z obwieszczeń
o górnych granicach stawek na 2026 rok (MP/2025/726). Nie liczy ich funkcja testowana.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.rdzen.dane_podatek_lokalny import PodatekLokalny
from eliczydlo.moduly.rdzen.dane_stawki_lokalne import (
    DaneMasy,
    DaneObowiazku,
    DanePrzedmiotu,
    DaneRokuLokalnego,
    DaneTargowej,
    Kategoria,
    KwotaPrzedmiotu,
    Sklada,
    ZdarzenieLokalne,
)
from eliczydlo.moduly.rdzen.reguly_stawki_lokalne import (
    KATEGORIA_CIEZAROWEGO,
    KWOTA_LOKALNA,
    OBOWIAZEK_LOKALNY,
    OPLATA_TARGOWA,
    PODATEK_LOKALNY_ROKU,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

PRZEPISY = wczytaj()

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _obowiazek(
    podatek: PodatekLokalny,
    zdarzenie: ZdarzenieLokalne,
    dzien: date,
    sklada: Sklada,
    cechy: Cechy = JDG,
):
    return policz(
        OBOWIAZEK_LOKALNY,
        DaneObowiazku(podatek, zdarzenie, sklada),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )


def _kwota(kategoria: Kategoria, podstawa: str, stawka: str, miesiace: int, dzien: date = date(2026, 12, 31)):
    return policz(
        KWOTA_LOKALNA,
        DanePrzedmiotu(kategoria, Decimal(podstawa), Decimal(stawka), miesiace, 12),
        cechy=JDG,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )


def _podatek_roku(podatek: PodatekLokalny, kwoty: tuple[str, ...]):
    return policz(
        PODATEK_LOKALNY_ROKU,
        DaneRokuLokalnego(podatek, tuple(KwotaPrzedmiotu(Decimal(kwota)) for kwota in kwoty)),
        cechy=JDG,
        na_dzien=date(2026, 12, 31),
        przepisy=PRZEPISY,
    )


def _masa(masa: str):
    return policz(
        KATEGORIA_CIEZAROWEGO,
        DaneMasy(Decimal(masa)),
        cechy=JDG,
        na_dzien=date(2026, 12, 31),
        przepisy=PRZEPISY,
    )


def _targowa(stawka: str, dni: int, dzien: date = date(2026, 6, 1)):
    return policz(
        OPLATA_TARGOWA,
        DaneTargowej(Decimal(stawka), dni),
        cechy=JDG,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )


# Obowiązek: termin informacji i deklaracji.


def test_powstanie_nieruchomosci_informacja_w_14_dni() -> None:
    wynik = _obowiazek(PodatekLokalny.NIERUCHOMOSCI, ZdarzenieLokalne.POWSTANIE, date(2026, 3, 10), Sklada.INFORMACJE)
    assert wynik.ustalenie("zloz_do").wartosc == date(2026, 3, 24)


def test_zakonczenie_budowy_informacja_liczy_sie_od_zakonczenia() -> None:
    # Budowa zakończona 20.05.2026 daje obowiązek od 1.01.2027. Przyjęto odczyt A: IN-1 w 14 dni od zakończenia.
    wynik = _obowiazek(
        PodatekLokalny.NIERUCHOMOSCI, ZdarzenieLokalne.ZAKONCZENIE_BUDOWY, date(2026, 5, 20), Sklada.INFORMACJE
    )
    assert wynik.ustalenie("zloz_do").wartosc == date(2026, 6, 3)


def test_zakonczenie_budowy_deklaracja_po_terminie_rocznym_liczy_korekte() -> None:
    # Obowiązek od 1.01.2027 powstał przed 31.01.2027, więc DN-1 idzie w terminie rocznym. 31.01.2027 to niedziela,
    # więc termin przechodzi na 1.02.2027 (art. 12 § 5 Ordynacji).
    wynik = _obowiazek(
        PodatekLokalny.NIERUCHOMOSCI, ZdarzenieLokalne.ZAKONCZENIE_BUDOWY, date(2026, 5, 20), Sklada.DEKLARACJE
    )
    assert wynik.ustalenie("zloz_do").wartosc == date(2027, 2, 1)
    assert wynik.ustalenie("po_terminie_rocznym").wartosc is False


def test_transport_powstanie_po_15_lutego_daje_korekte_w_14_dni() -> None:
    # Obowiązek od 1.04.2026 powstał po 15.02.2026, więc DT-1 idzie w 14 dni od 10.03.2026 (art. 9 ust. 6 pkt 1).
    wynik = _obowiazek(PodatekLokalny.SRODKI_TRANSPORTOWE, ZdarzenieLokalne.POWSTANIE, date(2026, 3, 10), Sklada.DEKLARACJE)
    assert wynik.ustalenie("zloz_do").wartosc == date(2026, 3, 24)
    assert wynik.ustalenie("po_terminie_rocznym").wartosc is True


def test_transport_zakonczenie_budowy_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _obowiazek(
            PodatekLokalny.SRODKI_TRANSPORTOWE, ZdarzenieLokalne.ZAKONCZENIE_BUDOWY, date(2026, 5, 20), Sklada.DEKLARACJE
        )
    assert blad.value.kod == "rdzen.zdarzenie_nie_dotyczy"


def test_transport_informacja_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _obowiazek(PodatekLokalny.SRODKI_TRANSPORTOWE, ZdarzenieLokalne.POWSTANIE, date(2026, 3, 10), Sklada.INFORMACJE)
    assert blad.value.kod == "rdzen.transport_deklaracja"


def test_spolka_zoo_nie_sklada_informacji_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _obowiazek(
            PodatekLokalny.NIERUCHOMOSCI,
            ZdarzenieLokalne.POWSTANIE,
            date(2026, 3, 10),
            Sklada.INFORMACJE,
            cechy=SPOLKA_ZOO,
        )
    assert blad.value.kod == "rdzen.spolka_deklaracja"


# Kwota za pozycję: granica stawki i proporcja miesięcy.


def test_kwota_grunt_caly_rok_jest_iloczynem_stawki_i_powierzchni() -> None:
    # 2026, grunty związane z działalnością: granica 1,45 zł za m², stawka równa granicy. 1,45 × 100 = 145,00 zł.
    wynik = _kwota(Kategoria.GRUNTY_DZIALALNOSC, "100", "1.45", 12)
    assert wynik.kwota("kwota").wartosc == Decimal("145.00")


def test_kwota_proporcja_trzech_miesiecy() -> None:
    # 1,45 × 100 = 145,00 zł rocznie, za 3 z 12 miesięcy 36,25 zł.
    wynik = _kwota(Kategoria.GRUNTY_DZIALALNOSC, "100", "1.45", 3)
    assert wynik.kwota("kwota").wartosc == Decimal("36.25")


def test_kwota_stawka_ponad_granice_odmowa() -> None:
    # Granica 2026 dla gruntów związanych z działalnością to 1,45 zł, więc 1,46 zł przekracza ustawę.
    with pytest.raises(Odmowa) as blad:
        _kwota(Kategoria.GRUNTY_DZIALALNOSC, "100", "1.46", 12)
    assert blad.value.kod == "rdzen.stawka_ponad_granice"


def test_kwota_ciagnik_do_36_ponad_granice_dopuszczona_z_uwaga() -> None:
    # Ciągnik do 36 t: granica 2026 to 3717,57 zł. Art. 10 ust. 3 wyłącza granicę, gdy jest niższa od stawki minimalnej,
    # więc stawka 4000 zł nie odmawia, tylko zostawia ustalenie z uwagą.
    wynik = policz(
        KWOTA_LOKALNA,
        DanePrzedmiotu(Kategoria.CIAGNIK_DO_36, Decimal("1"), Decimal("4000"), 12, 12),
        cechy=JDG,
        na_dzien=date(2026, 12, 31),
        przepisy=PRZEPISY,
    )
    assert wynik.ustalenie("ponad_granice").wartosc is True


def test_kwota_samochod_ciezarowy_ponad_granice_odmowa() -> None:
    # Samochód ciężarowy powyżej 3,5 t do 5,5 t: granica 2026 to 1259,09 zł, a art. 10 ust. 3 tu nie wyłącza granicy.
    with pytest.raises(Odmowa) as blad:
        policz(
            KWOTA_LOKALNA,
            DanePrzedmiotu(Kategoria.CIEZAROWY_DO_5_5, Decimal("1"), Decimal("1300"), 12, 12),
            cechy=JDG,
            na_dzien=date(2026, 12, 31),
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "rdzen.stawka_ponad_granice"


def test_kwota_miesiace_poza_rokiem_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _kwota(Kategoria.GRUNTY_DZIALALNOSC, "100", "1.45", 13)
    assert blad.value.kod == "rdzen.miesiace_zakres"


# Podatek za rok: suma pozycji, zaokrąglenie raz i próg 100 zł dla nieruchomości.


def test_podatek_roku_sumuje_pozycje_i_zaokragla_do_zlotych() -> None:
    # 145,00 + 36,25 = 181,25 zł. Końcówka poniżej 50 groszy idzie w dół, więc podatek to 181 zł (art. 63 § 1 Ordynacji).
    wynik = _podatek_roku(PodatekLokalny.NIERUCHOMOSCI, ("145.00", "36.25"))
    assert wynik.kwota("podatek").wartosc == Decimal("181")


def test_podatek_roku_do_100_zl_jednorazowo() -> None:
    # 100,49 zł zaokrągla się do 100 zł, więc mieści się w progu art. 6 ust. 11a i płaci się w terminie pierwszej raty.
    wynik = _podatek_roku(PodatekLokalny.NIERUCHOMOSCI, ("100.49",))
    assert wynik.kwota("podatek").wartosc == Decimal("100")
    assert wynik.ustalenie("jednorazowo").wartosc is True


def test_podatek_roku_powyzej_100_zl_nie_jest_jednorazowy() -> None:
    # 100,50 zł zaokrągla się do 101 zł, więc próg jest przekroczony.
    wynik = _podatek_roku(PodatekLokalny.NIERUCHOMOSCI, ("100.50",))
    assert wynik.kwota("podatek").wartosc == Decimal("101")
    assert wynik.ustalenie("jednorazowo").wartosc is False


def test_podatek_roku_transport_nie_ma_progu_100_zl() -> None:
    # Art. 6 ust. 11a dotyczy tylko podatku od nieruchomości, więc pojazd nie dostaje ustalenia jednorazowości.
    wynik = _podatek_roku(PodatekLokalny.SRODKI_TRANSPORTOWE, ("80.00",))
    assert wynik.kwota("podatek").wartosc == Decimal("80")
    assert not any(ustalenie.klucz == "jednorazowo" for ustalenie in wynik.ustalenia)


def test_podatek_roku_bez_pozycji_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _podatek_roku(PodatekLokalny.NIERUCHOMOSCI, ())
    assert blad.value.kod == "rdzen.brak_przedmiotow"


# Kategoria samochodu ciężarowego: granice masy z art. 8 pkt 1 i 2 oraz art. 10 ust. 1 pkt 1.


@pytest.mark.parametrize(
    ("masa", "kod"),
    [
        ("3.5", "bez_podatku"),
        ("3.6", "ciezarowy_do_5_5"),
        ("5.5", "ciezarowy_do_5_5"),
        ("5.6", "ciezarowy_do_9"),
        ("9", "ciezarowy_do_9"),
        ("9.01", "ciezarowy_ponizej_12"),
        ("11.99", "ciezarowy_ponizej_12"),
        ("12", "ciezarowy_od_12"),
    ],
)
def test_kategoria_ciezarowego_granice_masy(masa: str, kod: str) -> None:
    wynik = _masa(masa)
    assert wynik.ustalenie("kategoria").wartosc == kod


def test_kategoria_ciezarowego_do_3_5_t_nie_podlega_podatkowi() -> None:
    wynik = _masa("3.5")
    assert wynik.ustalenie("opodatkowany").wartosc is False


def test_kategoria_ciezarowego_masa_dodatnia_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _masa("0")
    assert blad.value.kod == "rdzen.masa_dodatnia"


# Opłata targowa: stawka dzienna z granicy 2026 (1176,67 zł), bez zaokrąglenia.


def test_oplata_targowa_iloczyn_stawki_i_dni() -> None:
    # 100 zł dziennie przez 3 dni = 300 zł.
    wynik = _targowa("100", 3)
    assert wynik.kwota("oplata").wartosc == Decimal("300")


def test_oplata_targowa_stawka_ponad_granice_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _targowa("1200", 1)
    assert blad.value.kod == "rdzen.stawka_ponad_granice"


def test_oplata_targowa_dni_dodatnie_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _targowa("100", 0)
    assert blad.value.kod == "rdzen.dni_dodatnie"
