"""Ulga na dzieci: wybór formy, kolejność dzieci, podział miesięcy, próg dochodu, odmowy i zwrot ze składek.

Oczekiwane kwoty są policzone ręcznie z art. 27f ustawy o PIT, a nie z kodu reguły.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_dzieci import DaneUlgiNaDzieci, DniMiesiaca, DzieckoUlgi, StanRodziny
from eliczydlo.moduly.pit.podstawy import PIT_27F_2, PIT_27F_2B
from eliczydlo.moduly.pit.reguly_dzieci import ULGA_NA_DZIECI
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

# Ulga jest w tekście od 1.04.2026, a rachunki liczy się na koniec roku.
DZIEN = date(2026, 12, 31)
WSZYSTKIE_MIESIACE = tuple(range(1, 13))
JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dziecko(
    *,
    data: date = date(2019, 1, 1),
    miesiace: tuple[int, ...] = WSZYSTKIE_MIESIACE,
    dni: tuple[DniMiesiaca, ...] = (),
    udzial: str = "1",
    orzeczenie: bool | None = None,
) -> DzieckoUlgi:
    return DzieckoUlgi(
        data_urodzenia=data, miesiace=miesiace, dni=dni, udzial=Decimal(udzial), orzeczenie=orzeczenie
    )


def _dane(
    *dzieci: DzieckoUlgi,
    stan: StanRodziny | None = StanRodziny.INNY,
    dochod: str = "50000",
    dochod_malzonka: str | None = None,
    podatek: str = "100000",
    skladki: str = "0",
) -> DaneUlgiNaDzieci:
    return DaneUlgiNaDzieci(
        dzieci=dzieci,
        stan=stan,
        dochod=Decimal(dochod),
        dochod_malzonka=None if dochod_malzonka is None else Decimal(dochod_malzonka),
        podatek=Decimal(podatek),
        skladki=Decimal(skladki),
    )


def _policz(przepisy: Przepisy, dane: DaneUlgiNaDzieci, cechy: Cechy = JDG_SKALA) -> Obliczenie:
    return policz(ULGA_NA_DZIECI, dane, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


# Poza skalą reguła nie liczy, a odmowa z Brak niesie kod tej formy.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        (Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY), "pit.dzieci_tylko_skala"),
        (
            Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY),
            "pit.dzieci_tylko_skala",
        ),
        (
            Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY),
            "pit.licz_dla_wspolnika",
        ),
        (
            Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY),
            "pit.podatnik_nie_osoba",
        ),
    ],
)
def test_forma_poza_skala_dostaje_odmowe_z_kodem(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(_dziecko()), cechy)
    assert blad.value.kod == kod


def test_skala_liczy_dwa_dzieci_bez_progu(przepisy: Przepisy) -> None:
    # Dwoje dzieci z prawem to kwoty z art. 27f ust. 2 pkt 2, bez progu, więc stan rodziny nie jest potrzebny.
    wynik = _policz(przepisy, _dane(_dziecko(), _dziecko(), stan=None))
    assert wynik.kwota("przysluguje").wartosc == Decimal("2224.08")


def test_dzieci_numeruje_sie_od_najstarszego_a_kod_od_kolejnosci_w_miesiacu(przepisy: Przepisy) -> None:
    # Trzy dzieci z tą samą datą: kolejność listy rozstrzyga, więc trzecie dostaje kod 3 (166,67 zł).
    wynik = _policz(przepisy, _dane(_dziecko(), _dziecko(), _dziecko()))
    assert wynik.kwota("dziecko.1").wartosc == Decimal("1112.04")
    assert wynik.kwota("dziecko.2").wartosc == Decimal("1112.04")
    assert wynik.kwota("dziecko.3").wartosc == Decimal("2000.04")
    assert wynik.kwota("przysluguje").wartosc == Decimal("4224.12")


def test_najmlodsze_dziecko_z_poczatku_listy_dostaje_kod_trzeci(przepisy: Przepisy) -> None:
    # Pierwsze na liście jest najmłodsze, więc numer 3 od najstarszego, a kwota 166,67 zł na miesiąc.
    najmlodsze = _dziecko(data=date(2023, 5, 1))
    wynik = _policz(
        przepisy,
        _dane(najmlodsze, _dziecko(data=date(2019, 1, 1)), _dziecko(data=date(2021, 3, 1))),
    )
    assert wynik.kwota("dziecko.3").wartosc == Decimal("2000.04")
    assert wynik.kwota("dziecko.1").wartosc == Decimal("1112.04")


def test_piate_dziecko_w_miesiacu_dostaje_kod_czwarty(przepisy: Przepisy) -> None:
    # Pięcioro dzieci z prawem w styczniu: 92,67 + 92,67 + 166,67 + 225 + 225 = 802,01 zł.
    dzieci = tuple(_dziecko(miesiace=(1,)) for _ in range(5))
    wynik = _policz(przepisy, _dane(*dzieci))
    assert wynik.kwota("przysluguje").wartosc == Decimal("802.01")
    assert wynik.kwota("dziecko.5").wartosc == Decimal("225")


def test_miesiac_dzielony_liczy_dni_przez_30(przepisy: Przepisy) -> None:
    # 11 pełnych miesięcy po 92,67 zł i czerwiec z 15 dniami: 92,67 × 15 ÷ 30 = 46,335 zł.
    # Razem 1 019,37 + 46,335 = 1 065,705 zł. Art. 27f ust. 3 nie przewiduje zaokrąglenia do groszy.
    dziecko = _dziecko(
        miesiace=tuple(m for m in WSZYSTKIE_MIESIACE if m != 6), dni=(DniMiesiaca(miesiac=6, dni=15),)
    )
    wynik = _policz(przepisy, _dane(dziecko))
    assert wynik.kwota("dziecko.1").wartosc == Decimal("1065.705")


def test_udzial_mnozy_miesiace_a_nie_dni(przepisy: Przepisy) -> None:
    # Udział 0,5 dzieli pełne miesiące: 509,685 zł. Dni z art. 27f ust. 3 idą każdemu wprost: 46,335 zł.
    # Razem 556,02 zł. Gdyby udział mnożył też dni, wyszłoby 532,85 zł.
    dziecko = _dziecko(
        miesiace=tuple(m for m in WSZYSTKIE_MIESIACE if m != 6),
        dni=(DniMiesiaca(miesiac=6, dni=15),),
        udzial="0.5",
    )
    wynik = _policz(przepisy, _dane(dziecko))
    assert wynik.kwota("dziecko.1").wartosc == Decimal("556.02")


def test_udzial_bez_dni_dzieli_cala_kwote(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _dane(_dziecko(udzial="0.5")))
    assert wynik.kwota("przysluguje").wartosc == Decimal("556.02")


# Dni w maju bez pełnych miesięcy: 92,67 × dni ÷ 30, bez zaokrąglenia do grosza (art. 27f ust. 3).
@pytest.mark.parametrize(("dni", "kwota"), [(6, "18.534"), (5, "15.445")])
def test_dni_pieczy_nie_zaokragla_do_grosza(przepisy: Przepisy, dni: int, kwota: str) -> None:
    wynik = _policz(przepisy, _dane(_dziecko(miesiace=(), dni=(DniMiesiaca(miesiac=5, dni=dni),))))
    assert wynik.kwota("przysluguje").wartosc == Decimal(kwota)
    assert wynik.kwota("odliczenie").wartosc == Decimal(kwota)


# Dwoje dzieci bez wspólnego dnia: pierwsze ma tylko styczeń do marca, drugie cały kwiecień do grudnia.
# Ulga jest w pkt 1, więc próg 56 000 zł ma zastosowanie. Bez orzeczenia przy żadnym dziecku
# dochodu 60 000 zł nie przechodzi.
@pytest.mark.parametrize(
    ("orzeczenie_pierwszego", "przysluguje"),
    [
        (False, "0"),
        # Orzeczenie przy jednym dziecku znosi próg (art. 27f ust. 2e): 278,01 + 834,03 = 1 112,04 zł.
        (True, "1112.04"),
    ],
)
def test_dwoje_dzieci_bez_wspolnego_dnia_podlega_progowi(
    przepisy: Przepisy, orzeczenie_pierwszego: bool, przysluguje: str
) -> None:
    pierwsze = _dziecko(miesiace=(1, 2, 3), orzeczenie=orzeczenie_pierwszego)
    drugie = _dziecko(miesiace=tuple(range(4, 13)), orzeczenie=False)
    wynik = _policz(przepisy, _dane(pierwsze, drugie, dochod="60000"))
    assert wynik.kwota("przysluguje").wartosc == Decimal(przysluguje)


# Wspólny dzień w listopadzie i grudniu daje kwoty z pkt 2 bez progu:
# 12 × 92,67 + 3 × 92,67 = 1 390,05 zł.
def test_dwoje_dzieci_ze_wspolnym_dniem_nie_ma_progu(przepisy: Przepisy) -> None:
    starsze = _dziecko()
    mlodsze = _dziecko(miesiace=(10, 11, 12))
    wynik = _policz(przepisy, _dane(starsze, mlodsze, dochod="60000"))
    assert wynik.kwota("przysluguje").wartosc == Decimal("1390.05")


# Dwoje dzieci z dniami w tym samym miesiącu: dni nie mówią, czy wypadają tego samego dnia,
# więc próg nie ma rozstrzygnięcia.
def test_dni_dwojga_dzieci_w_tym_samym_miesiacu_odmawia_gdy_prog_odbiera_ulge(przepisy: Przepisy) -> None:
    pierwsze = _dziecko(miesiace=(), dni=(DniMiesiaca(miesiac=6, dni=15),), orzeczenie=False)
    drugie = _dziecko(miesiace=(), dni=(DniMiesiaca(miesiac=6, dni=10),), orzeczenie=False)
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(pierwsze, drugie, dochod="60000"))
    assert blad.value.kod == "pit.dzieci_brak_dnia_wspolnego"
    assert blad.value.pole == "dzieci.0.dni"
    # Wspólny dzień to art. 27f ust. 2b, a nie sam miesiąc z ust. 2: dwoje dzieci w jednym miesiącu nie wystarcza.
    assert blad.value.przepisy == (PIT_27F_2, PIT_27F_2B)


# Ten sam układ przy dochodzie w progu: 92,67 × 15 ÷ 30 = 46,335 zł i 92,67 × 10 ÷ 30 = 30,89 zł,
# razem 77,225 zł.
def test_dni_dwojga_dzieci_w_tym_samym_miesiacu_w_progu_liczy_kwoty(przepisy: Przepisy) -> None:
    pierwsze = _dziecko(miesiace=(), dni=(DniMiesiaca(miesiac=6, dni=15),), orzeczenie=False)
    drugie = _dziecko(miesiace=(), dni=(DniMiesiaca(miesiac=6, dni=10),), orzeczenie=False)
    wynik = _policz(przepisy, _dane(pierwsze, drugie, dochod="50000"))
    assert wynik.kwota("przysluguje").wartosc == Decimal("77.225")


@pytest.mark.parametrize(
    ("stan", "dochod", "malzonka", "orzeczenie", "przysluguje"),
    [
        # Próg jest włącznie: 56 000 zł przechodzi, a złotówkę ponad próg już nie.
        (StanRodziny.INNY, "56000", None, None, "1112.04"),
        (StanRodziny.INNY, "56000.01", None, False, "0"),
        (StanRodziny.INNY, "56000.01", None, True, "1112.04"),
        (StanRodziny.SAMOTNY_RODZIC, "112000", None, None, "1112.04"),
        (StanRodziny.SAMOTNY_RODZIC, "112000.01", None, False, "0"),
        # Małżonkowie sumują dochody, a próg to 112 000 zł.
        (StanRodziny.MALZENSTWO_CALY_ROK, "60000", "50000", None, "1112.04"),
        (StanRodziny.MALZENSTWO_CALY_ROK, "70000", "50000", False, "0"),
        # Samotność nieustalona: 50 000 zł przechodzi oba progi, 60 000 zł rozstrzyga odmowa, a 120 000 zł nie.
        (StanRodziny.SAMOTNOSC_NIEUSTALONA, "50000", None, None, "1112.04"),
        (StanRodziny.SAMOTNOSC_NIEUSTALONA, "120000", None, False, "0"),
    ],
)
def test_prog_dochodu_odbiera_albo_przepuszcza_ulge(
    przepisy: Przepisy,
    stan: StanRodziny,
    dochod: str,
    malzonka: str | None,
    orzeczenie: bool | None,
    przysluguje: str,
) -> None:
    dane = _dane(_dziecko(orzeczenie=orzeczenie), stan=stan, dochod=dochod, dochod_malzonka=malzonka)
    wynik = _policz(przepisy, dane)
    assert wynik.kwota("przysluguje").wartosc == Decimal(przysluguje)
    if przysluguje == "0":
        # Gdy próg odebrał ulgę, nie ma kwot dla poszczególnych dzieci.
        with pytest.raises(KeyError):
            wynik.kwota("dziecko.1")


def test_orzeczenie_znosi_prog_nawet_bez_stanu(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _dane(_dziecko(orzeczenie=True), stan=None, dochod="500000"))
    assert wynik.kwota("przysluguje").wartosc == Decimal("1112.04")


def test_dochod_powyzej_progu_bez_odpowiedzi_o_orzeczenie_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(_dziecko(orzeczenie=None), dochod="60000"))
    assert blad.value.kod == "pit.dzieci_brak_orzeczenia"
    assert blad.value.pole == "dzieci.0.orzeczenie"


def test_brak_stanu_odmawia_gdy_prog_moze_odebrac_ulge(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(_dziecko(), stan=None))
    assert blad.value.kod == "pit.dzieci_brak_stanu"
    assert blad.value.pole == "stan"


def test_malzenstwo_bez_dochodu_malzonka_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(_dziecko(), stan=StanRodziny.MALZENSTWO_CALY_ROK, dochod_malzonka=None))
    assert blad.value.kod == "pit.dzieci_brak_dochodu_malzonka"
    assert blad.value.pole == "dochod_malzonka"


def test_samotnosc_nieustalona_odmawia_gdy_progi_daja_inny_wynik(przepisy: Przepisy) -> None:
    # 60 000 zł mieści się w progu 112 000 zł dla samotnego rodzica, a nie mieści w progu 56 000 zł dla innych.
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(_dziecko(), stan=StanRodziny.SAMOTNOSC_NIEUSTALONA, dochod="60000"))
    assert blad.value.kod == "pit.dzieci_brak_samotnosci"
    assert blad.value.pole == "stan"


@pytest.mark.parametrize(
    ("dzieci", "pole"),
    [
        # Miesiąc spoza 1 do 12.
        ((_dziecko(miesiace=(13,)),), "dzieci.0.miesiace"),
        # Miesiąc powtórzony w `miesiace`.
        ((_dziecko(miesiace=(1, 1)),), "dzieci.0.miesiace"),
        # Ten sam miesiąc w `miesiace` i w `dni`.
        ((_dziecko(miesiace=(6,), dni=(DniMiesiaca(miesiac=6, dni=10),)),), "dzieci.0.miesiace"),
        # Dni spoza 1 do 30.
        ((_dziecko(miesiace=tuple(m for m in WSZYSTKIE_MIESIACE if m != 6), dni=(DniMiesiaca(6, 31),)),),
         "dzieci.0.miesiace"),
        # Udział spoza 0 do 1.
        ((_dziecko(udzial="1.5"),), "dzieci.0.miesiace"),
        ((_dziecko(udzial="-0.1"),), "dzieci.0.miesiace"),
        # Pole wskazuje dziecko, w którym jest błąd, także gdy to nie pierwsze na liście.
        ((_dziecko(), _dziecko(miesiace=(13,))), "dzieci.1.miesiace"),
    ],
)
def test_zly_okres_dziecka_odmawia_z_polem(
    przepisy: Przepisy, dzieci: tuple[DzieckoUlgi, ...], pole: str
) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(*dzieci))
    assert blad.value.kod == "pit.dzieci_zly_okres"
    assert blad.value.pole == pole


def test_lista_pusta_daje_zero(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _dane())
    assert wynik.kwota("przysluguje").wartosc == Decimal(0)
    assert wynik.kwota("odliczenie").wartosc == Decimal(0)
    assert wynik.kwota("zwrot").wartosc == Decimal(0)


@pytest.mark.parametrize(
    ("podatek", "skladki", "odliczenie", "zwrot"),
    [
        # Podatek wystarcza na ulgę, więc składki nie są potrzebne do zwrotu.
        ("5000", "500", "2224.08", "0"),
        # Podatek 1 000 zł: resztę ulgi 1 224,08 zł zwraca się ze składek, gdy składki są mniejsze.
        ("1000", "500", "1000", "500"),
        ("1000", "5000", "1000", "1224.08"),
        # Bez składek zwrotu nie ma.
        ("1000", "0", "1000", "0"),
    ],
)
def test_zwrot_ogranicza_sie_do_skladek(
    przepisy: Przepisy, podatek: str, skladki: str, odliczenie: str, zwrot: str
) -> None:
    dane = _dane(_dziecko(), _dziecko(), podatek=podatek, skladki=skladki)
    wynik = _policz(przepisy, dane)
    assert wynik.kwota("odliczenie").wartosc == Decimal(odliczenie)
    assert wynik.kwota("zwrot").wartosc == Decimal(zwrot)
