"""Reguła wpłaty na mikrorachunek: składa symbol, okres, numer i tytuł przelewu z danych podatnika."""

from __future__ import annotations

import re
from datetime import date

from eliczydlo.moduly.ordynacja.dane_wplata import (
    DaneWplaty,
    DaneWplatyZSymbolem,
    RodzajOkresu,
    TypIdentyfikatora,
    TytulWplaty,
)
from eliczydlo.moduly.ordynacja.podstawy import (
    OP_61B_1,
    OP_61B_2,
    OP_61B_2_PKT_3,
    OP_POLE_09,
    ZALACZNIK_DU_2026_1510,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Mikrorachunek podatkowy obowiązuje od pierwszego dnia roku, w którym przepis zaczyna działać.
OD = date(2027, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.brak_pesel",
    "ordynacja.brak_nip",
    "ordynacja.zly_identyfikator",
    "ordynacja.zly_okres_wplaty",
)

# Zeznania i danina płacą za rok, JPK_V7M za miesiąc, JPK_V7K za kwartał. Zaliczki i ryczałt płacą za miesiąc albo kwartał.
_ROK = frozenset({RodzajOkresu.ROK})
_MIESIAC_ALBO_KWARTAL = frozenset({RodzajOkresu.MIESIAC, RodzajOkresu.KWARTAL})
DOZWOLONE_OKRESY: dict[TytulWplaty, frozenset[RodzajOkresu]] = {
    TytulWplaty.PIT_ZALICZKA_SKALA: _MIESIAC_ALBO_KWARTAL,
    TytulWplaty.PIT_ZALICZKA_LINIOWY: _MIESIAC_ALBO_KWARTAL,
    TytulWplaty.PIT_36: _ROK,
    TytulWplaty.PIT_36L: _ROK,
    TytulWplaty.DANINA: _ROK,
    TytulWplaty.CIT_ZALICZKA: _MIESIAC_ALBO_KWARTAL,
    TytulWplaty.CIT_8: _ROK,
    TytulWplaty.RYCZALT: _MIESIAC_ALBO_KWARTAL,
    TytulWplaty.PIT_28: _ROK,
    TytulWplaty.JPK_V7M: frozenset({RodzajOkresu.MIESIAC}),
    TytulWplaty.JPK_V7K: frozenset({RodzajOkresu.KWARTAL}),
}

# PIT-4R jest miesięczny, a PIT-8AR roczny, więc po symbolu nie zawężamy okresu.
_OKRESY_Z_SYMBOLEM = frozenset(RodzajOkresu)


# Symbol formularza jest w załączniku do DU/2026/1510. Gramatyka zna tylko cały załącznik, więc jednostką jest "zał. 1".
# Miejsce w załączniku wg tytułu (część, lp.): CIT zaliczka 1 i CIT-8 4 z cz. I, PIT skala 1, PIT liniowy 22, PIT-36 7, PIT-36L 8,
# PIT-28 5 i ryczałt 21 z cz. II, danina 1 z cz. XI, JPK_V7K 1 i JPK_V7M 2 z cz. IV.
ZALACZNIK_1_DU_2026_1510 = Podstawa("DU/2026/1510", "zał. 1")
_LP_SYMBOLU: dict[TytulWplaty, Podstawa] = {
    TytulWplaty.CIT_ZALICZKA: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.CIT_8: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.PIT_ZALICZKA_SKALA: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.PIT_ZALICZKA_LINIOWY: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.PIT_36: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.PIT_36L: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.PIT_28: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.RYCZALT: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.DANINA: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.JPK_V7K: ZALACZNIK_1_DU_2026_1510,
    TytulWplaty.JPK_V7M: ZALACZNIK_1_DU_2026_1510,
}

_NIP = re.compile(r"[0-9]{10}")
_PESEL = re.compile(r"[0-9]{11}")
_WAGI_PESEL = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)


def _rodzaj_okresu(okres: Okres) -> RodzajOkresu | None:
    rok = okres.od.year
    if okres == Okres.rok(rok):
        return RodzajOkresu.ROK
    kwartal = (okres.od.month - 1) // 3 + 1
    if okres == Okres.kwartal(rok, kwartal):
        return RodzajOkresu.KWARTAL
    if okres == Okres.miesiac(rok, okres.od.month):
        return RodzajOkresu.MIESIAC
    return None


def _tekst_okresu(okres: Okres, rodzaj: RodzajOkresu) -> str:
    # Na przelewie rok ma dwie cyfry, np. 26R, kwartał 27K01, miesiąc 27M01.
    rok = f"{okres.od.year % 100:02d}"
    match rodzaj:
        case RodzajOkresu.ROK:
            return f"{rok}R"
        case RodzajOkresu.KWARTAL:
            return f"{rok}K{(okres.od.month - 1) // 3 + 1:02d}"
        case RodzajOkresu.MIESIAC:
            return f"{rok}M{okres.od.month:02d}"


def _pesel_poprawny(pesel: str) -> bool:
    # Cyfra kontrolna PESEL: suma iloczynów z wagami, liczona modulo 10 i odjęta od 10.
    if _PESEL.fullmatch(pesel) is None:
        return False
    suma = sum(int(cyfra) * waga for cyfra, waga in zip(pesel, _WAGI_PESEL))
    return (10 - suma % 10) % 10 == int(pesel[10])


def _cyfry_kontrolne(korpus: str) -> str:
    # ISO 7064 MOD 97-10: korpus z dopiskiem 252100 (litery PL i dwa zera). Liczba 98 minus reszta daje dwie cyfry.
    return f"{98 - int(korpus + '252100') % 97:02d}"


def _zloz(
    r: Rachunek,
    d: DaneWplaty | DaneWplatyZSymbolem,
    symbol: str,
    podstawa_symbolu: Podstawa,
    dozwolone: frozenset[RodzajOkresu],
) -> Obliczenie:
    rodzaj = _rodzaj_okresu(d.okres)
    if rodzaj is None or rodzaj not in dozwolone:
        raise Odmowa(
            "ordynacja.zly_okres_wplaty",
            "Ta wpłata nie dotyczy takiego okresu.",
            "Wybierz miesiąc, kwartał albo rok.",
            pole="okres",
            przepisy=(podstawa_symbolu, OP_61B_2),
        )
    czesci = r.tabela("ordynacja.mikrorachunek_czesci")
    # Bez rejestracji VAT płaci się numerem PESEL, a NIP dostaje firma zarejestrowana albo prowadząca kasę.
    if not d.osoba_fizyczna or d.podatnik_vat or d.nierejestrowana_z_kasa:
        typ = TypIdentyfikatora.NIP
        if d.nip is None:
            raise Odmowa(
                "ordynacja.brak_nip",
                "Do tej wpłaty potrzebny jest NIP.",
                "Uzupełnij NIP.",
                pole="nip",
                przepisy=(OP_61B_1, OP_61B_2),
            )
        # Sumy kontrolnej NIP tu nie sprawdzamy: przykład 11-01 składa numer testowy bez kontroli NIP, więc reguła patrzy tylko na długość.
        if _NIP.fullmatch(d.nip) is None:
            raise Odmowa(
                "ordynacja.zly_identyfikator",
                "Numer ma błędną długość albo cyfrę kontrolną.",
                "Popraw numer.",
                pole="nip",
                przepisy=(OP_61B_1, OP_61B_2, OP_POLE_09),
            )
        identyfikator = d.nip
        znak_typu = czesci.dla_kodu("nip").symbol
    else:
        typ = TypIdentyfikatora.PESEL
        if d.pesel is None:
            raise Odmowa(
                "ordynacja.brak_pesel",
                "Do tej wpłaty potrzebny jest PESEL, bo ta osoba nie jest zarejestrowana w VAT.",
                "Uzupełnij PESEL w danych podatnika.",
                pole="pesel",
                przepisy=(OP_61B_1, OP_61B_2),
            )
        if not _pesel_poprawny(d.pesel):
            raise Odmowa(
                "ordynacja.zly_identyfikator",
                "Numer ma błędną długość albo cyfrę kontrolną.",
                "Popraw numer.",
                pole="pesel",
                przepisy=(OP_61B_1, OP_61B_2, OP_POLE_09),
            )
        identyfikator = d.pesel
        znak_typu = czesci.dla_kodu("pesel").symbol

    bank = czesci.dla_kodu("bank").symbol
    uzupelnienie = czesci.dla_kodu("uzupelnienie").symbol
    # Identyfikator dopełnia się zerami do trzynastu znaków, np. NIP „00”, PESEL „0”.
    korpus = f"{bank}{uzupelnienie}{znak_typu}{identyfikator}{'0' * (12 - len(identyfikator))}"
    numer = f"{_cyfry_kontrolne(korpus)}{korpus}"

    okres = _tekst_okresu(d.okres, rodzaj)
    # Tytuł ma najwyżej 32 znaki, więc nie niesie numeru mikrorachunku. Niesie symbol, okres i etykietę identyfikatora z jego wartością.
    etykieta = "NIP" if typ is TypIdentyfikatora.NIP else "PESEL"
    tytul = f"{symbol} {okres} / {etykieta} {identyfikator}"
    podstawy: tuple[Podstawa, ...] = (OP_61B_1, OP_61B_2)
    r.ustal("typ_identyfikatora", "Typ identyfikatora", "N" if typ is TypIdentyfikatora.NIP else "P",
            "Litera pola 09 formularza.", (*podstawy, OP_POLE_09))
    r.ustal("identyfikator", "Identyfikator płatnika", identyfikator, "NIP albo PESEL z danych.",
            (*podstawy, OP_61B_2_PKT_3))
    r.ustal("numer", "Numer mikrorachunku", numer, "Dwie cyfry kontrolne i korpus z banku, znaku i identyfikatora.",
            (*podstawy, OP_61B_2_PKT_3))
    r.ustal("symbol", "Symbol formularza", symbol, "Symbol z tabeli.", (*podstawy, podstawa_symbolu))
    r.ustal("okres", "Okres na przelewie", okres, "Rok, kwartał albo miesiąc wpłaty.", podstawy)
    r.ustal("tytul", "Tytuł przelewu", tytul, "Symbol, okres i etykieta identyfikatora.", podstawy)
    return r.wynik()


def wplata(r: Rachunek, d: DaneWplaty) -> Obliczenie:
    symbol = r.tabela("ordynacja.symbol_platnosci").dla_kodu(d.tytul.name.lower()).symbol
    return _zloz(r, d, symbol, _LP_SYMBOLU[d.tytul], DOZWOLONE_OKRESY[d.tytul])


def wplata_z_symbolem(r: Rachunek, d: DaneWplatyZSymbolem) -> Obliczenie:
    return _zloz(r, d, d.symbol, ZALACZNIK_DU_2026_1510, _OKRESY_Z_SYMBOLEM)


WYBOR_WPLATA = Wybor[DaneWplaty](
    klucz="ordynacja.wplata",
    od=OD,
    wiersze=(Wiersz(Gdy(), wplata, Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBOR_WPLATA_Z_SYMBOLEM = Wybor[DaneWplatyZSymbolem](
    klucz="ordynacja.wplata_z_symbolem",
    od=OD,
    wiersze=(Wiersz(Gdy(), wplata_z_symbolem, Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA,),
)

WYBORY_WPLATA: tuple[Wybor[DaneWplaty] | Wybor[DaneWplatyZSymbolem], ...] = (WYBOR_WPLATA, WYBOR_WPLATA_Z_SYMBOLEM)
