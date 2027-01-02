"""Reguły ulg firmy: ulga WOT, ulga na robotyzację i doliczenie robotyzacji przy zbyciu.

Ulgi WOT i robotyzacji liczą się w zestawie A, czyli tylko na skali i liniowym. Doliczenie liczy się w zestawie B,
więc działa też na ryczałcie, a wtedy program dopisuje uwagę, bo ustawa nie mówi, w którym zeznaniu ją wykazać.
"""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_ulgi_firmy import DaneRobotyzacja, DaneWot, DaneZbyciaRobota, Wielkosc, Zolnierz
from eliczydlo.moduly.pit.podstawy import (
    PIT_26HE_1,
    PIT_26HE_2,
    PIT_26HE_3,
    PIT_26HE_4,
    PIT_26HE_5,
    PIT_26HE_6,
    PIT_26HE_7,
    PIT_52JB_1,
    PIT_52JB_2A,
    PIT_52JB_5,
    PIT_52JB_5A,
    PIT_52JB_6,
    PIT_52JB_8,
)
from eliczydlo.moduly.pit.reguly_ulgi_wspolne import doliczenia_roku, rozlicz, zestaw_a, zestaw_b
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Stan prawny z tekstu DU/2026/592 działa od 1.04.2026, tak jak w pozostałych ulgach firmy.
OD = date(2026, 4, 1)

_SKALA_LINIOWY = Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY))

# Od najdłuższej służby, bo kwota bierze pierwszy próg spełniony na dzień ustalenia.
_KODY_STAZU = ("5", "4", "3", "2", "1")

_UWAGA_RYCZALT = "Ustawa nie mówi, w którym zeznaniu ryczałtowiec wykazuje tę kwotę. Zapytaj doradcę."


def ulga_wot(r: Rachunek, d: DaneWot) -> Obliczenie:
    miesiace_roku = r.przepis("pit.wot_miesiace_roku")
    kwoty = tuple(_kwota_zolnierza(r, i, z, miesiace_roku) for i, z in enumerate(d.pozycje))
    suma = r.suma("suma_zolnierzy", "Suma kwot za żołnierzy", *kwoty, przepisy=(PIT_26HE_1,))
    mnoznik = _mnoznik_wielkosci(r, d.wielkosc)
    po_mnozniku = r.iloczyn(
        "suma_po_mnozniku", "Suma razy mnożnik wielkości firmy", suma, mnoznik, przepisy=(PIT_26HE_3, PIT_26HE_4)
    )
    licznik = r.dana("udzial_licznik", "Licznik udziału w spółce", Decimal(d.udzial_licznik), Jednostka.SZTUKI)
    mianownik = r.dana(
        "udzial_mianownik", "Mianownik udziału w spółce", Decimal(d.udzial_mianownik), Jednostka.SZTUKI
    )
    po_udziale = r.iloczyn("suma_po_udziale", "Kwota według udziału", po_mnozniku, licznik, przepisy=(PIT_26HE_1,))
    podatnika = r.iloraz(
        "kwota_podatnika", "Kwota przypadająca podatnikowi", po_udziale, mianownik, przepisy=(PIT_26HE_1,)
    )
    biezaca = r.zaokraglij(
        "kwota_roku.0", "Kwota ulgi z roku", podatnika, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_26HE_1,)
    )
    dochod_z = r.dana("dochod_z_dzialalnosci", "Dochód z działalności", d.dochod_z_dzialalnosci, Jednostka.ZL)
    dochod_dostepny = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    limit = r.mniejsza(
        "limit", "Limit odliczenia, mniejszy z dochodów", dochod_dostepny, dochod_z, przepisy=(PIT_26HE_5,)
    )
    lata = r.przepis("pit.wot_lata")
    odliczenie = rozlicz(r, d.reszty, (biezaca,), limit, lata, (PIT_26HE_5,))
    zapis = r.suma("do_zapisu.0", "Kwota ulgi powstała w tym roku", biezaca, przepisy=(PIT_26HE_5,))
    return r.wynik(odliczenie, zapis)


def _mnoznik_wielkosci(r: Rachunek, wielkosc: Wielkosc) -> Kwota:
    match wielkosc:
        case Wielkosc.MIKRO_LUB_MALY:
            return r.przepis("pit.wot_mnoznik_maly")
        case Wielkosc.CO_NAJMNIEJ_5_ETATOW:
            return r.przepis("pit.wot_mnoznik_5_etatow")
        case Wielkosc.INNA:
            return r.dana("mnoznik_wielkosci", "Mnożnik wielkości firmy bez podwyższenia", Decimal(1), Jednostka.ULAMEK)
        case _:
            assert_never(wielkosc)


def _kwota_zolnierza(r: Rachunek, i: int, z: Zolnierz, miesiace_roku: Kwota) -> Kwota:
    r.ustal(
        f"placa.{i}", "Płaca co najmniej minimalna", z.placa_co_najmniej_minimalna,
        "Miesięczna płaca z umowy o pracę nie jest niższa od minimalnej, art. 26he ust. 7.", (PIT_26HE_7,),
    )
    r.ustal(
        f"wspolnik.{i}", "Żołnierz jest wspólnikiem spółki", z.wspolnik_spolki,
        "Wspólnika spółki nie uważa się za zatrudnionego, art. 26he ust. 7.", (PIT_26HE_7,),
    )
    if not z.placa_co_najmniej_minimalna or z.wspolnik_spolki:
        return r.zero(
            f"kwota_zolnierza.{i}", "Kwota za żołnierza",
            "Płaca poniżej minimalnej albo wspólnik spółki, więc ulgi nie ma.", (PIT_26HE_7,),
        )
    dzien = _dzien_ustalenia(r, i, z)
    if z.sluzba_do is not None and not r.porownaj_dni(
        f"sluzba_trwa.{i}", "Służba trwa w dniu ustalenia", z.sluzba_do, Relacja.NIE_MNIEJSZE, dzien, (PIT_26HE_2,)
    ):
        return r.zero(
            f"kwota_zolnierza.{i}", "Kwota za żołnierza",
            "Służba skończyła się przed dniem ustalenia, więc ulgi nie ma.", (PIT_26HE_2,),
        )
    kwota = _kwota_za_staz(r, i, z, dzien)
    if kwota is None:
        return r.zero(
            f"kwota_zolnierza.{i}", "Kwota za żołnierza",
            "Staż służby nie sięga najniższego progu.", (PIT_26HE_1,),
        )
    miesiace = r.dana(
        f"pelne_miesiace.{i}", "Pełne miesiące zatrudnienia w roku",
        Decimal(_pelne_miesiace(r.dzien.year, z)), Jednostka.MIESIACE,
    )
    return r.proporcja(
        f"kwota_zolnierza.{i}", "Kwota za żołnierza w pełnych miesiącach", kwota, miesiace, miesiace_roku,
        (PIT_26HE_6,),
    )


def _dzien_ustalenia(r: Rachunek, i: int, z: Zolnierz) -> date:
    koniec = date(r.dzien.year, 12, 31)
    dzien = koniec if z.zatrudniony_do is None or z.zatrudniony_do >= koniec else z.zatrudniony_do
    r.ustal(
        f"dzien_ustalenia.{i}", "Dzień ustalenia warunków żołnierza", dzien,
        "Ostatni dzień zatrudnienia w roku albo 31 grudnia, art. 26he ust. 2.", (PIT_26HE_2,),
    )
    return dzien


def _kwota_za_staz(r: Rachunek, i: int, z: Zolnierz, dzien: date) -> Kwota | None:
    for kod in _KODY_STAZU:
        wiersz = r.wiersz_tabeli("pit.ulga_wot", kod=kod, jako=f"staz.{i}.{kod}")
        koniec = r.przesun(
            f"koniec_stazu.{i}.{kod}", "Dzień, w którym służba sięga progu", z.sluzba_od, wiersz.kwota("lata"),
            (PIT_26HE_1,),
        )
        if r.porownaj_dni(
            f"staz.{i}.{kod}.spelnia", "Służba sięga progu w dniu ustalenia", koniec, Relacja.NIE_WIEKSZE, dzien,
            (PIT_26HE_1,),
        ):
            return wiersz.kwota("kwota")
    return None


def _pelne_miesiace(rok: int, z: Zolnierz) -> int:
    # Miesiąc liczy się, gdy zatrudnienie obejmuje go od pierwszego do ostatniego dnia.
    liczba = 0
    for miesiac in range(1, 13):
        pierwszy = date(rok, miesiac, 1)
        ostatni = date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
        if z.zatrudniony_od <= pierwszy and (z.zatrudniony_do is None or z.zatrudniony_do >= ostatni):
            liczba += 1
    return liczba


def ulga_robotyzacja_z_wylaczeniami(r: Rachunek, d: DaneRobotyzacja) -> Obliczenie:
    wylaczone = r.dana("koszty_wylaczone", "Koszty bez prawa do ulgi, ust. 5a", d.koszty_wylaczone, Jednostka.ZL)
    return _ulga_robotyzacja(r, d, (wylaczone,), (PIT_52JB_5A,))


def ulga_robotyzacja(r: Rachunek, d: DaneRobotyzacja) -> Obliczenie:
    # Od 2027 r. ust. 5a jest uchylony, więc koszty wyłączone nie istnieją. Usługa nie przyjmuje ich wartości.
    return _ulga_robotyzacja(r, d, (), (PIT_52JB_2A,))


def _ulga_robotyzacja(
    r: Rachunek, d: DaneRobotyzacja, wylaczone: tuple[Kwota, ...], podstawy: tuple[Podstawa, ...]
) -> Obliczenie:
    # Gdy przepis nie obowiązuje, bieżąca kwota jest zerem, ale reszty z lat wcześniejszych liczą się dalej.
    if r.obowiazuje("pit.robotyzacja"):
        biezaca = _kwota_roku_robotyzacji(r, d, wylaczone, podstawy)
    else:
        biezaca = r.zero(
            "kwota_roku.0", "Kwota ulgi z roku", "Przepis o ulgi na robotyzację nie obowiązuje w tym roku.",
            (PIT_52JB_5,),
        )
    dochod_z = r.dana("dochod_z_dzialalnosci", "Dochód z działalności", d.dochod_z_dzialalnosci, Jednostka.ZL)
    dochod_dostepny = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    limit = r.mniejsza(
        "limit", "Limit odliczenia, mniejszy z dochodów", dochod_dostepny, dochod_z, przepisy=(PIT_52JB_1,)
    )
    lata = r.przepis("pit.robotyzacja_lata")
    odliczenie = rozlicz(r, d.reszty, (biezaca,), limit, lata, (PIT_52JB_8,))
    zapis = r.suma("do_zapisu.0", "Kwota ulgi powstała w tym roku", biezaca, przepisy=(PIT_52JB_1,))
    _termin_informacji(r)
    return r.wynik(odliczenie, zapis)


def _kwota_roku_robotyzacji(
    r: Rachunek, d: DaneRobotyzacja, wylaczone: tuple[Kwota, ...], podstawy: tuple[Podstawa, ...]
) -> Kwota:
    koszty = r.dana("koszty", "Koszty robotyzacji w roku", d.koszty, Jednostka.ZL)
    zwrocone = r.dana(
        "zwrocone_lub_odliczone", "Koszty zwrócone albo odliczone", d.zwrocone_lub_odliczone, Jednostka.ZL
    )
    zwolnione = r.dana(
        "w_dochodzie_zwolnionym", "Koszty w dochodzie zwolnionym", d.w_dochodzie_zwolnionym, Jednostka.ZL
    )
    do_ulgi = r.roznica(
        "koszty_do_ulgi", "Koszty po wyłączeniach", koszty, *wylaczone, zwrocone, zwolnione, przepisy=podstawy
    )
    licznik = r.dana("udzial_licznik", "Licznik udziału w spółce", Decimal(d.udzial_licznik), Jednostka.SZTUKI)
    mianownik = r.dana(
        "udzial_mianownik", "Mianownik udziału w spółce", Decimal(d.udzial_mianownik), Jednostka.SZTUKI
    )
    po_udziale = r.iloczyn("koszty_udzial", "Koszty według udziału", do_ulgi, licznik, przepisy=(PIT_52JB_1,))
    podatnika = r.iloraz(
        "koszty_podatnika", "Koszty przypadające podatnikowi", po_udziale, mianownik, przepisy=(PIT_52JB_1,)
    )
    stawka = r.przepis("pit.robotyzacja_stawka")
    surowa = r.iloczyn("kwota_surowa", "Kwota ulgi przed zaokrągleniem", podatnika, stawka, przepisy=(PIT_52JB_1,))
    return r.zaokraglij("kwota_roku.0", "Kwota ulgi z roku", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_52JB_1,))


def _termin_informacji(r: Rachunek) -> None:
    # Informację o kosztach składa się w zeznaniu za rok (art. 52jb ust. 7), więc termin jak przy sponsoringu.
    klucz = "pit.zeznanie_liniowe" if r.cechy.opodatkowanie is Opodatkowanie.LINIOWY else "pit.zeznanie_skala_termin"
    r.termin(klucz, r.dzien, wersja_na=date(r.dzien.year + 1, 4, 30))


def doliczenie_robotyzacja(r: Rachunek, d: DaneZbyciaRobota) -> Obliczenie:
    wklady: list[Kwota] = []
    for j, pozycja in enumerate(d.pozycje):
        odliczono = r.dana(
            f"odliczono.{j}", "Ulga odliczona od składnika", pozycja.odliczono_od_skladnika, Jednostka.ZL
        )
        przed_koncem = r.porownaj_dni(
            f"zbycie_przed_koncem.{j}", "Zbycie przed końcem amortyzacji", pozycja.dzien_zbycia, Relacja.MNIEJSZE,
            pozycja.koniec_amortyzacji, (PIT_52JB_6,),
        )
        if przed_koncem:
            wklady.append(odliczono)
        else:
            wklady.append(
                r.zero(
                    f"po_koncu_amortyzacji.{j}", "Zbycie w końcu amortyzacji albo po nim",
                    "Składnik zbyto w końcu amortyzacji albo później, więc nic nie wraca.", (PIT_52JB_6,),
                )
            )
    doliczenie = r.suma("doliczenie", "Ulga doliczona do podstawy obliczenia", *wklady, przepisy=(PIT_52JB_6,))
    if r.cechy.opodatkowanie is Opodatkowanie.RYCZALT:
        r.ustal("uwaga_ryczalt", "Zeznanie ryczałtowca", True, _UWAGA_RYCZALT, (PIT_52JB_6,))
    # Wkład wraca w roku odliczenia z pozycji zbycia, więc wkłady grupuje się po tym roku.
    roku: dict[int, list[Kwota]] = {}
    for pozycja, wklad in zip(d.pozycje, wklady, strict=True):
        roku.setdefault(pozycja.rok_odliczenia, []).append(wklad)
    return r.wynik(doliczenie, *doliczenia_roku(r, roku, "zwrot", (PIT_52JB_6,)))


ULGA_WOT = Wybor[DaneWot](
    klucz="pit.ulga_wot",
    od=OD,
    wiersze=zestaw_a(OD, ulga_wot),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

ULGA_ROBOTYZACJA = Wybor[DaneRobotyzacja](
    klucz="pit.ulga_robotyzacja",
    od=OD,
    wiersze=(
        Wiersz(_SKALA_LINIOWY, ulga_robotyzacja_z_wylaczeniami, Okno(OD, date(2026, 12, 31))),
        Wiersz(_SKALA_LINIOWY, ulga_robotyzacja, Okno(date(2027, 1, 1), None)),
        # Pierwszy wiersz zestawu A to skala i liniowy, a dwa wiersze powyżej już je zastępują. Reszta odmów zostaje.
        *zestaw_a(OD, ulga_robotyzacja)[1:],
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

DOLICZENIE_ROBOTYZACJA = Wybor[DaneZbyciaRobota](
    klucz="pit.doliczenie_robotyzacja",
    od=OD,
    wiersze=zestaw_b(OD, doliczenie_robotyzacja),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneWot] | Wybor[DaneRobotyzacja] | Wybor[DaneZbyciaRobota], ...] = (
    ULGA_WOT,
    ULGA_ROBOTYZACJA,
    DOLICZENIE_ROBOTYZACJA,
)
