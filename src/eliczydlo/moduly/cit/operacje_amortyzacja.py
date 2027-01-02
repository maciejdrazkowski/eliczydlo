"""Operacje stawek amortyzacyjnych CIT: odczyt Wykazu po symbolu i sprawdzenie stawki. Nic nie zapisują."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Never

from eliczydlo.moduly.cit import usluga_amortyzacja, usluga_rok
from eliczydlo.moduly.cit.dane import PokazRok
from eliczydlo.moduly.cit.dane_amortyzacja import DaneStawkiWykazu, PrzyczynaWspolczynnika
from eliczydlo.moduly.cit.dane_wartosc_poczatkowa import (
    DaneKwalifikacjiCit,
    DanePrzyjeciaCit,
    DaneWartosciCit,
    SposobNabyciaCit,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import wartosc_tekst
from eliczydlo.silnik.podstawa import WierszTabeli
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class PolecenieWykazu:
    symbol: str


@dataclass(frozen=True, slots=True)
class PolecenieSprawdzStawke:
    kod_wiersza: str
    # Nazwa członka PrzyczynaWspolczynnika, np. POGORSZONE; formularz wpisuje tekst, nie wybór z Enum.
    przyczyna: str
    wspolczynnik: Decimal | None
    stawka_obnizona: Decimal | None
    wprowadzono: date


def _wykaz(k: Kontekst, p: PolecenieWykazu) -> tuple[WierszTabeli, ...]:
    return usluga_amortyzacja.wiersze_wykazu(k.przepisy.tabela("cit.wykaz_stawek", k.zegar.dzis()), p.symbol)


def _przyczyna(tekst: str) -> PrzyczynaWspolczynnika:
    if tekst not in PrzyczynaWspolczynnika.__members__:
        raise ValueError(f"Nieznana przyczyna współczynnika: {tekst!r}.")
    return PrzyczynaWspolczynnika[tekst]


def _sprawdz(k: Kontekst, p: PolecenieSprawdzStawke) -> Obliczenie:
    # Stawka obowiązuje na koniec roku podatkowego, w którym składnik wprowadzono, więc rok ustala usługa roku.
    rok = usluga_rok.pokaz_rok(k, PokazRok(dzien=p.wprowadzono)).okres
    return usluga_amortyzacja.stawka_wykazu(
        k,
        DaneStawkiWykazu(
            kod_wiersza=p.kod_wiersza,
            przyczyna=_przyczyna(p.przyczyna),
            wspolczynnik=p.wspolczynnik,
            stawka_obnizona=p.stawka_obnizona,
        ),
        rok.do,
    )


def _zdanie_wykazu(wiersze: tuple[WierszTabeli, ...]) -> str:
    if not wiersze:
        return "Brak wiersza Wykazu dla tego symbolu."
    return "; ".join(f"{w.kod}: {w.nazwa}" for w in wiersze)


def _zdanie_stawki(wynik: Obliczenie) -> str:
    return "Stawka z Wykazu po sprawdzeniu: " + ", ".join(wynik.wyniki) + "."


@dataclass(frozen=True, slots=True)
class PolecenieWartosciPoczatkowej:
    # Płaska postać formularza: operacje nie czytają zagnieżdżonej dataklasy, więc pola obu części idą obok siebie.
    sposob: SposobNabyciaCit
    cena_nabycia: Decimal
    vat_nieodliczony: Decimal
    koszty_zakupu: Decimal
    roznice_kursowe: Decimal
    montaz: Decimal
    koszt_wytworzenia: Decimal | None
    wartosc_rynkowa: Decimal | None
    wartosc_z_umowy: Decimal | None
    wartosc_ustalona: Decimal | None
    przychod_czesciowy: Decimal | None
    grunt_lub_mieszkanie_lub_sztuka: bool
    okres_uzywania_miesiecy: int
    bez_wzgledu_na_okres: bool
    nabyte_od_innego: bool | None
    data_przyjecia: date
    data_wprowadzenia: date | None
    koszt_od_razu: bool | None


_NAZWY_SPOSOBU: tuple[tuple[SposobNabyciaCit, str], ...] = (
    (SposobNabyciaCit.KUPNO, "Kupno"),
    (SposobNabyciaCit.CZESCIOWO_ODPLATNIE, "Częściowo odpłatne nabycie"),
    (SposobNabyciaCit.WYTWORZENIE, "Wytworzenie we własnym zakresie"),
    (SposobNabyciaCit.SPADEK_DAROWIZNA, "Spadek albo darowizna"),
    (SposobNabyciaCit.WKLAD, "Wkład niepieniężny"),
    (SposobNabyciaCit.LIKWIDACJA, "Otrzymanie w likwidacji"),
    (SposobNabyciaCit.KONTYNUACJA, "Kontynuacja po poprzedniku"),
)


def _przyjecie(p: PolecenieWartosciPoczatkowej) -> DanePrzyjeciaCit:
    # Pole wartości początkowej w kwalifikacji nie jest podawane w formularzu, więc dostaje zero, które usługa pomija.
    return DanePrzyjeciaCit(
        wartosc=DaneWartosciCit(
            sposob=p.sposob,
            cena_nabycia=p.cena_nabycia,
            vat_nieodliczony=p.vat_nieodliczony,
            koszty_zakupu=p.koszty_zakupu,
            roznice_kursowe=p.roznice_kursowe,
            montaz=p.montaz,
            koszt_wytworzenia=p.koszt_wytworzenia,
            wartosc_rynkowa=p.wartosc_rynkowa,
            wartosc_z_umowy=p.wartosc_z_umowy,
            wartosc_ustalona=p.wartosc_ustalona,
            przychod_czesciowy=p.przychod_czesciowy,
        ),
        kwalifikacja=DaneKwalifikacjiCit(
            grunt_lub_mieszkanie_lub_sztuka=p.grunt_lub_mieszkanie_lub_sztuka,
            wartosc_poczatkowa=Decimal(0),
            okres_uzywania_miesiecy=p.okres_uzywania_miesiecy,
            bez_wzgledu_na_okres=p.bez_wzgledu_na_okres,
            nabyte_od_innego=p.nabyte_od_innego,
            data_przyjecia=p.data_przyjecia,
            data_wprowadzenia=p.data_wprowadzenia,
            koszt_od_razu=p.koszt_od_razu,
        ),
    )


def _wartosc_sprawdz(k: Kontekst, p: PolecenieWartosciPoczatkowej) -> tuple[Obliczenie, Obliczenie]:
    return usluga_amortyzacja.wartosc_i_kwalifikacja(k, _przyjecie(p))


def _tryb_tekst(tryb: str) -> str:
    match tryb:
        case "bez_amortyzacji":
            return "bez amortyzacji"
        case "koszt_od_razu":
            return "koszt od razu"
        case "koszt_do_roku":
            return "koszt w roku oddania"
        case "amortyzacja":
            return "amortyzacja"
        case _:
            raise ValueError(f"Nieznany tryb ujęcia: {tryb!r}.")


def _zdanie_wartosci(wynik: tuple[Obliczenie, Obliczenie]) -> str:
    wartosc, kwalifikacja = wynik
    kwota = wartosc.kwota("wartosc_poczatkowa")
    tryb = kwalifikacja.ustalenie("tryb").wartosc
    if not isinstance(tryb, str):
        raise ValueError("Ustalenie tryb ma być tekstem.")
    return f"Wartość początkowa: {wartosc_tekst(kwota.wartosc, kwota.jednostka)}. Sposób ujęcia: {_tryb_tekst(tryb)}."


type OperacjaAmortyzacja = (
    Operacja[PolecenieWykazu, tuple[WierszTabeli, ...], Never, Never]
    | Operacja[PolecenieSprawdzStawke, Obliczenie, Never, Never]
    | Operacja[PolecenieWartosciPoczatkowej, tuple[Obliczenie, Obliczenie], Never, Never]
)

OPERACJE_AMORTYZACJA: tuple[OperacjaAmortyzacja, ...] = (
    Operacja(
        klucz="cit.wykaz_stawek",
        nazwa="Wykaz stawek amortyzacyjnych",
        opis="Wiersze Wykazu dla symbolu KŚT, z najdłuższym pasującym przedrostkiem. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PolecenieWykazu,
        wykonaj=_wykaz,
        pola=(PoleWejscia("symbol", "Symbol KŚT, np. 506"),),
        wynik=WynikKarta(_zdanie_wykazu),
    ),
    Operacja(
        klucz="cit.stawka_sprawdz",
        nazwa="Stawka z Wykazu",
        opis="Sprawdza stawkę wiersza Wykazu z podwyższeniem albo obniżeniem. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PolecenieSprawdzStawke,
        wykonaj=_sprawdz,
        pola=(
            PoleWejscia("kod_wiersza", "Kod wiersza Wykazu, np. 07_20_741"),
            PoleWejscia("przyczyna", "Przyczyna współczynnika: BRAK, POGORSZONE, ZLE, INTENSYWNE, POSTEP albo OBNIZENIE"),
            PoleWejscia("wspolczynnik", "Współczynnik podwyższenia, np. 1,2", nieobowiazkowe=True),
            PoleWejscia("stawka_obnizona", "Stawka obniżona, np. 0,1", nieobowiazkowe=True),
            PoleWejscia("wprowadzono", "Dzień wprowadzenia składnika do ewidencji"),
        ),
        wynik=WynikKarta(_zdanie_stawki),
    ),
    Operacja(
        klucz="cit.wartosc_poczatkowa_sprawdz",
        nazwa="Wartość początkowa i kwalifikacja składnika",
        opis="Liczy wartość początkową składnika i sprawdza, czy ujmuje się go w kosztach albo amortyzuje. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PolecenieWartosciPoczatkowej,
        wykonaj=_wartosc_sprawdz,
        pola=(
            PoleWejscia("sposob", "Sposób nabycia", nazwy=_NAZWY_SPOSOBU),
            PoleWejscia("cena_nabycia", "Cena nabycia bez VAT, np. 20 000"),
            PoleWejscia("vat_nieodliczony", "VAT nieodliczony, 0 gdy odliczony"),
            PoleWejscia("koszty_zakupu", "Koszty zakupu, np. cło i transport"),
            PoleWejscia("roznice_kursowe", "Różnice kursowe ze znakiem, np. -100"),
            PoleWejscia("montaz", "Montaż, 0 gdy brak"),
            PoleWejscia("koszt_wytworzenia", "Koszt wytworzenia", nieobowiazkowe=True),
            PoleWejscia("wartosc_rynkowa", "Wartość rynkowa", nieobowiazkowe=True),
            PoleWejscia("wartosc_z_umowy", "Wartość określona w umowie", nieobowiazkowe=True),
            PoleWejscia("wartosc_ustalona", "Wartość ustalona przez podatnika", nieobowiazkowe=True),
            PoleWejscia("przychod_czesciowy", "Przychód z części nieodpłatnej", nieobowiazkowe=True),
            PoleWejscia("grunt_lub_mieszkanie_lub_sztuka", "Czy grunt, mieszkanie albo sztuka"),
            PoleWejscia("okres_uzywania_miesiecy", "Przewidywany okres używania w miesiącach, np. 24"),
            PoleWejscia("bez_wzgledu_na_okres", "Czy składnik podlega amortyzacji bez względu na okres"),
            PoleWejscia("nabyte_od_innego", "Czy nabyte od innego podmiotu (dotyczy praw)", nieobowiazkowe=True),
            PoleWejscia("data_przyjecia", "Dzień przyjęcia do używania"),
            PoleWejscia("data_wprowadzenia", "Dzień wprowadzenia do ewidencji", nieobowiazkowe=True),
            PoleWejscia(
                "koszt_od_razu",
                "Czy zaliczyć od razu do kosztów (składnik do 10 000 zł)",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(_zdanie_wartosci),
    ),
)
