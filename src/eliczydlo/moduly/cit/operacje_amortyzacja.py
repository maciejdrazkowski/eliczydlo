"""Operacje stawek amortyzacyjnych CIT: odczyt Wykazu po symbolu i sprawdzenie stawki. Nic nie zapisują."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Never

from eliczydlo.moduly.cit import usluga_amortyzacja
from eliczydlo.moduly.cit.dane_amortyzacja import DaneStawkiWykazu, PrzyczynaWspolczynnika
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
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


def _sprawdz(k: Kontekst, p: PolecenieSprawdzStawke) -> Obliczenie:
    return usluga_amortyzacja.stawka_wykazu(
        k,
        DaneStawkiWykazu(
            kod_wiersza=p.kod_wiersza,
            przyczyna=PrzyczynaWspolczynnika[p.przyczyna],
            wspolczynnik=p.wspolczynnik,
            stawka_obnizona=p.stawka_obnizona,
        ),
        p.wprowadzono,
    )


def _zdanie_wykazu(wiersze: tuple[WierszTabeli, ...]) -> str:
    if not wiersze:
        return "Brak wiersza Wykazu dla tego symbolu."
    return "; ".join(f"{w.kod}: {w.nazwa}" for w in wiersze)


def _zdanie_stawki(wynik: Obliczenie) -> str:
    return "Stawka z Wykazu po sprawdzeniu, wynik: " + ", ".join(wynik.wyniki) + "."


type OperacjaAmortyzacja = (
    Operacja[PolecenieWykazu, tuple[WierszTabeli, ...], Never, Never]
    | Operacja[PolecenieSprawdzStawke, Obliczenie, Never, Never]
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
            PoleWejscia("kod_wiersza", "Kod wiersza Wykazu, np. 05_20_506"),
            PoleWejscia("przyczyna", "Przyczyna współczynnika: BRAK, POGORSZONE, ZLE, INTENSYWNE, POSTEP albo OBNIZENIE"),
            PoleWejscia("wspolczynnik", "Współczynnik podwyższenia, np. 1,2", nieobowiazkowe=True),
            PoleWejscia("stawka_obnizona", "Stawka obniżona, np. 0,1", nieobowiazkowe=True),
            PoleWejscia("wprowadzono", "Dzień wprowadzenia środka do ewidencji"),
        ),
        wynik=WynikKarta(_zdanie_stawki),
    ),
)
