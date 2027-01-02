"""Ulga na dzieci: odliczenie od podatku według skali, z progiem dochodu, podziałem miesięcy między rodziców i zwrotem ze składek."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_dzieci import DaneUlgiNaDzieci, DzieckoUlgi, StanRodziny
from eliczydlo.moduly.pit.podstawy import (
    PIT_27F_1,
    PIT_27F_2,
    PIT_27F_2B,
    PIT_27F_2_1A,
    PIT_27F_2_1B,
    PIT_27F_2E,
    PIT_27F_3,
    PIT_27F_4,
    PIT_27F_8,
    PIT_27F_9,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Kwoty i progi są w tekście DU/2026/592 od stanu 1.04.2026, wcześniej nie ma wartości.
OD = date(2026, 4, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.dzieci_zly_okres",
    "pit.dzieci_brak_stanu",
    "pit.dzieci_brak_samotnosci",
    "pit.dzieci_brak_dochodu_malzonka",
    "pit.dzieci_brak_orzeczenia",
    "pit.dzieci_brak_dnia_wspolnego",
)

MIESIACE: frozenset[int] = frozenset(range(1, 13))
# Od czwartego dziecka w miesiącu kwota się nie zmienia, więc kod tabeli nie idzie wyżej.
NAJWYZSZY_KOD = 4
DNI_W_MIESIACU_MAX = 30
ZERO_POWOD_PROG = "Dochód przekracza próg, więc ulgi nie ma."


def ulga_na_dzieci(r: Rachunek, d: DaneUlgiNaDzieci) -> Obliczenie:
    r.dana("liczba_dzieci", "Liczba dzieci", Decimal(len(d.dzieci)), Jednostka.SZTUKI)
    if not d.dzieci:
        return _zero(r, "Brak dzieci, więc ulgi nie ma.")
    _sprawdz_okresy(d)
    kolejnosc = _od_najstarszego(d.dzieci)
    z_prawem = [indeks for indeks in kolejnosc if _ma_prawo(d.dzieci[indeks])]
    wspolny = _wspolny_dzien(d)
    # Próg dochodu dotyczy reżimu jednego dziecka (ust. 2 pkt 1). Dwoje dzieci wspólnie co najmniej jednego dnia
    # daje kwoty bez progu (pkt 2 i 3), a orzeczenie przy jednym dziecku znosi próg (ust. 2e).
    if z_prawem and wspolny is not True and not any(d.dzieci[indeks].orzeczenie is True for indeks in z_prawem):
        if not _dochod_w_limicie(r, d):
            # Brak odpowiedzi o orzeczenie albo o wspólny dzień zmienia wynik, więc bez niej program nie zgaduje.
            if wspolny is None:
                pierwsze_z_dniami = next(indeks for indeks in z_prawem if d.dzieci[indeks].dni)
                raise Odmowa(
                    "pit.dzieci_brak_dnia_wspolnego",
                    "Dwoje dzieci ma dni pieczy w tym samym miesiącu, a nie wiadomo, czy wypadają tego samego dnia.",
                    "Od tego zależy próg dochodu, więc program ulgi nie policzy.",
                    pole=f"dzieci.{pierwsze_z_dniami}.dni",
                    przepisy=(PIT_27F_2, PIT_27F_2B),
                )
            brak_orzeczenia = [indeks for indeks in z_prawem if d.dzieci[indeks].orzeczenie is None]
            if brak_orzeczenia:
                raise Odmowa(
                    "pit.dzieci_brak_orzeczenia",
                    "Dochód przekracza próg, a nie wiadomo, czy dziecko ma orzeczenie.",
                    "Zaznacz tak albo nie.",
                    pole=f"dzieci.{brak_orzeczenia[0]}.orzeczenie",
                    przepisy=(PIT_27F_2E,),
                )
            return _zero(r, ZERO_POWOD_PROG)

    grupy = _grupy(d, kolejnosc)
    stawki: dict[int, Kwota] = {
        kod: r.wiersz_tabeli("pit.ulga_dziecko", kod=str(kod)).kwota("miesiecznie")
        for kod in sorted({grupa.kod for grupa in grupy})
    }
    dni_miesiaca = r.przepis("pit.ulga_dziecko_dni_miesiaca")

    dzieci_kwoty: list[Kwota] = []
    for indeks in kolejnosc:
        grupy_dziecka = [grupa for grupa in grupy if grupa.indeks == indeks]
        if not grupy_dziecka:
            continue
        numer = grupy_dziecka[0].numer
        udzial = r.dana(
            f"udzial.{numer}", "Udział w uldze dziecka", d.dzieci[indeks].udzial, Jednostka.ULAMEK
        )
        skladniki: list[Kwota] = []
        for grupa in grupy_dziecka:
            stawka = stawki[grupa.kod]
            if grupa.miesiace > 0:
                liczba = r.dana(
                    f"miesiace.{numer}.{grupa.kod}",
                    "Miesiące z prawem do ulgi",
                    Decimal(grupa.miesiace),
                    Jednostka.MIESIACE,
                )
                skladniki.append(
                    r.iloczyn(
                        f"za_miesiace.{numer}.{grupa.kod}",
                        "Ulga za pełne miesiące",
                        stawka,
                        liczba,
                        udzial,
                        przepisy=(PIT_27F_2, PIT_27F_4),
                    )
                )
            if grupa.dni > 0:
                dni = r.dana(
                    f"dni.{numer}.{grupa.kod}",
                    "Dni pieczy w miesiącach dzielonych",
                    Decimal(grupa.dni),
                    Jednostka.DNI,
                )
                # Dni dostaje każdy z rodziców wprost, więc udział tu się nie stosuje.
                za_dni_przed_dzieleniem = r.iloczyn(
                    f"stawka_za_dni.{numer}.{grupa.kod}",
                    "Ulga za dni przed podziałem na 30",
                    stawka,
                    dni,
                    przepisy=(PIT_27F_3,),
                )
                skladniki.append(
                    r.iloraz(
                        f"za_dni.{numer}.{grupa.kod}",
                        "Ulga za dni",
                        za_dni_przed_dzieleniem,
                        dni_miesiaca,
                        przepisy=(PIT_27F_3,),
                    )
                )
        # Art. 27f ust. 3 nie przewiduje zaokrąglenia, więc kwota dziecka zostaje w pełnej precyzji.
        dzieci_kwoty.append(r.suma(f"dziecko.{numer}", "Ulga na dziecko", *skladniki, przepisy=(PIT_27F_2,)))

    przysluguje = r.suma("przysluguje", "Ulga na dzieci przysługująca", *dzieci_kwoty, przepisy=(PIT_27F_2,))
    podatek = r.dana("podatek", "Podatek po wcześniejszych odliczeniach", d.podatek, Jednostka.ZL)
    odliczenie = r.mniejsza("odliczenie", "Odliczenie od podatku", przysluguje, podatek, przepisy=(PIT_27F_8,))
    nieodliczone = r.roznica("nieodliczone", "Ulga ponad podatek", przysluguje, odliczenie, przepisy=(PIT_27F_8,))
    skladki = r.dana("skladki", "Składki do zwrotu ulgi", d.skladki, Jednostka.ZL)
    zwrot = r.mniejsza("zwrot", "Zwrot ulgi ze składek", nieodliczone, skladki, przepisy=(PIT_27F_9,))
    return r.wynik(przysluguje, odliczenie, zwrot, *dzieci_kwoty)


def _zero(r: Rachunek, powod: str) -> Obliczenie:
    przysluguje = r.zero("przysluguje", "Ulga na dzieci przysługująca", powod, (PIT_27F_2,))
    odliczenie = r.zero("odliczenie", "Odliczenie od podatku", powod, (PIT_27F_8,))
    zwrot = r.zero("zwrot", "Zwrot ulgi ze składek", powod, (PIT_27F_9,))
    return r.wynik(przysluguje, odliczenie, zwrot)


def _dochod_w_limicie(r: Rachunek, d: DaneUlgiNaDzieci) -> bool:
    stan = d.stan
    if stan is None:
        raise Odmowa(
            "pit.dzieci_brak_stanu",
            "Brak stanu cywilnego, od którego zależy próg dochodu.",
            "Uzupełnij dane podatnika do zeznania.",
            pole="stan",
            przepisy=(PIT_27F_2_1A, PIT_27F_2_1B),
        )
    dochod = r.dana("dochod", "Dochód podatnika po składkach", d.dochod, Jednostka.ZL)
    match stan:
        case StanRodziny.MALZENSTWO_CALY_ROK:
            if d.dochod_malzonka is None:
                raise Odmowa(
                    "pit.dzieci_brak_dochodu_malzonka",
                    "Brak dochodu małżonka.",
                    "Wpisz dochód i składki małżonka.",
                    pole="dochod_malzonka",
                    przepisy=(PIT_27F_2_1A,),
                )
            malzonka = r.dana("dochod_malzonka", "Dochód małżonka po składkach", d.dochod_malzonka, Jednostka.ZL)
            razem = r.suma("dochod_razem", "Suma dochodów małżonków", dochod, malzonka, przepisy=(PIT_27F_2_1A,))
            prog = r.przepis("pit.ulga_dziecko_prog_malzenstwo")
            return r.porownaj(
                "dochod_w_limicie", "Suma dochodów w progu", razem, Relacja.NIE_WIEKSZE, prog, (PIT_27F_2_1A,)
            )
        case StanRodziny.SAMOTNY_RODZIC:
            # Ustawa każe stosować do samotnego rodzica kwotę z lit. a, więc próg jest ten sam co dla małżonków.
            prog = r.przepis("pit.ulga_dziecko_prog_malzenstwo")
            return r.porownaj(
                "dochod_w_limicie", "Dochód w progu", dochod, Relacja.NIE_WIEKSZE, prog, (PIT_27F_2_1A,)
            )
        case StanRodziny.INNY:
            prog = r.przepis("pit.ulga_dziecko_prog_inni")
            return r.porownaj(
                "dochod_w_limicie", "Dochód w progu", dochod, Relacja.NIE_WIEKSZE, prog, (PIT_27F_2_1B,)
            )
        case StanRodziny.SAMOTNOSC_NIEUSTALONA:
            samotny = r.porownaj(
                "dochod_w_limicie_samotny",
                "Dochód w progu dla samotnego rodzica",
                dochod,
                Relacja.NIE_WIEKSZE,
                r.przepis("pit.ulga_dziecko_prog_malzenstwo"),
                (PIT_27F_2_1A,),
            )
            inny = r.porownaj(
                "dochod_w_limicie_inny",
                "Dochód w progu dla innych",
                dochod,
                Relacja.NIE_WIEKSZE,
                r.przepis("pit.ulga_dziecko_prog_inni"),
                (PIT_27F_2_1B,),
            )
            if samotny != inny:
                raise Odmowa(
                    "pit.dzieci_brak_samotnosci",
                    "Nie wiadomo, czy samotnie wychowujesz dziecko, a od tego zależy ulga.",
                    "Wskaż, czy wychowujesz dziecko samotnie.",
                    pole="stan",
                    przepisy=(PIT_27F_2_1A, PIT_27F_2_1B),
                )
            return samotny
        case _:
            assert_never(stan)


def _sprawdz_okresy(d: DaneUlgiNaDzieci) -> None:
    for indeks, dziecko in enumerate(d.dzieci):
        miesiace = (*dziecko.miesiace, *(dzielony.miesiac for dzielony in dziecko.dni))
        zle_miesiace = any(miesiac not in MIESIACE for miesiac in miesiace) or len(set(miesiace)) != len(miesiace)
        zle_dni = any(not 1 <= dzielony.dni <= DNI_W_MIESIACU_MAX for dzielony in dziecko.dni)
        zly_udzial = not Decimal(0) <= dziecko.udzial <= Decimal(1)
        if zle_miesiace or zle_dni or zly_udzial:
            raise Odmowa(
                "pit.dzieci_zly_okres",
                "Miesiące, dni albo udział są poza zakresem.",
                "Popraw dane dziecka.",
                pole=f"dzieci.{indeks}.miesiace",
                przepisy=(PIT_27F_2, PIT_27F_3, PIT_27F_4),
            )


def _od_najstarszego(dzieci: tuple[DzieckoUlgi, ...]) -> tuple[int, ...]:
    # Przy tej samej dacie urodzenia kolejność zostaje z listy, żeby numer dziecka był jednoznaczny.
    return tuple(sorted(range(len(dzieci)), key=lambda indeks: (dzieci[indeks].data_urodzenia, indeks)))


def _ma_prawo(dziecko: DzieckoUlgi) -> bool:
    return bool(dziecko.miesiace) or bool(dziecko.dni)


def _ma_prawo_w(dziecko: DzieckoUlgi, miesiac: int) -> bool:
    return miesiac in dziecko.miesiace or any(dzielony.miesiac == miesiac for dzielony in dziecko.dni)


def _wspolny_dzien(d: DaneUlgiNaDzieci) -> bool | None:
    """Czy dwoje dzieci z prawem było razem co najmniej jeden dzień roku (art. 27f ust. 2b).

    Jeśli w miesiącu jedno dziecko ma cały miesiąc, każdy dzień drugiego dziecka z tego miesiąca jest wspólny.
    Gdy oba mają tylko dni pieczy, dni nie mówią, czy się pokrywają, więc wynik to `None`.
    """
    nieznany = False
    for miesiac in range(1, 13):
        z_prawem_w = [dziecko for dziecko in d.dzieci if _ma_prawo_w(dziecko, miesiac)]
        if len(z_prawem_w) < 2:
            continue
        if any(miesiac in dziecko.miesiace for dziecko in z_prawem_w):
            return True
        nieznany = True
    return None if nieznany else False


def _kody_miesiecy(d: DaneUlgiNaDzieci, kolejnosc: tuple[int, ...]) -> dict[int, dict[int, int]]:
    # Numer liczy się od najstarszego spośród dzieci z prawem w tym miesiącu, a nie z całej listy.
    kody: dict[int, dict[int, int]] = {}
    for miesiac in range(1, 13):
        z_prawem = [indeks for indeks in kolejnosc if _ma_prawo_w(d.dzieci[indeks], miesiac)]
        kody[miesiac] = {indeks: min(pozycja, NAJWYZSZY_KOD) for pozycja, indeks in enumerate(z_prawem, start=1)}
    return kody


@dataclass(frozen=True, slots=True)
class _Grupa:
    # Jedno dziecko i jeden kod wiersza tabeli: liczba pełnych miesięcy i dni z miesięcy dzielonych.
    indeks: int
    numer: int
    kod: int
    miesiace: int
    dni: int


def _grupy(d: DaneUlgiNaDzieci, kolejnosc: tuple[int, ...]) -> tuple[_Grupa, ...]:
    numery = {indeks: numer for numer, indeks in enumerate(kolejnosc, start=1)}
    kody = _kody_miesiecy(d, kolejnosc)
    wynik: list[_Grupa] = []
    for indeks in kolejnosc:
        dziecko = d.dzieci[indeks]
        zliczone: dict[int, tuple[int, int]] = {}
        for miesiac in dziecko.miesiace:
            kod = kody[miesiac][indeks]
            miesiace, dni = zliczone.get(kod, (0, 0))
            zliczone[kod] = (miesiace + 1, dni)
        for dzielony in dziecko.dni:
            kod = kody[dzielony.miesiac][indeks]
            miesiace, dni = zliczone.get(kod, (0, 0))
            zliczone[kod] = (miesiace, dni + dzielony.dni)
        for kod in sorted(zliczone):
            miesiace, dni = zliczone[kod]
            wynik.append(_Grupa(indeks, numery[indeks], kod, miesiace, dni))
    return tuple(wynik)


ULGA_NA_DZIECI = Wybor[DaneUlgiNaDzieci](
    klucz="pit.ulga_na_dzieci",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), ulga_na_dzieci, Okno(OD, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.LINIOWY, Opodatkowanie.RYCZALT)),
            stan=Stan.NIE_DOTYCZY,
            kod="pit.dzieci_tylko_skala",
            komunikat="Ulgę na dzieci odlicza się od podatku według skali.",
            co_dalej="Jeśli masz też dochody na skali, rozlicz ulgę w PIT-36 albo PIT-37.",
            okno=Okno(OD, None),
            przepisy=(PIT_27F_1,),
        ),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneUlgiNaDzieci], ...] = (ULGA_NA_DZIECI,)
