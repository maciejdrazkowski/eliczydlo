"""Operacje profilu podatku: zmiana formy opodatkowania, księgi i zaliczek z podglądem skutku wstecz."""

from __future__ import annotations

from calendar import monthrange
from typing import Never

from eliczydlo.moduly.rdzen import usluga_profile
from eliczydlo.moduly.rdzen.usluga_profile import data_tekst
from eliczydlo.moduly.rdzen.dane_firma import TrybZaliczekPit
from eliczydlo.moduly.rdzen.dane_profile import PodgladProfilu, SkutekWstecz, WynikProfilu, ZmienPodatek
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Forma, Ksiega, Opodatkowanie
from eliczydlo.silnik.wybor import Gdy

_MIESIACE = (
    "styczeń",
    "luty",
    "marzec",
    "kwiecień",
    "maj",
    "czerwiec",
    "lipiec",
    "sierpień",
    "wrzesień",
    "październik",
    "listopad",
    "grudzień",
)

# Nazwy obejmują wszystkie wartości typu pola, bo pole ukrywa się przez `gdy`, a nie przez typ.
_NAZWY_FORMY = (
    (Opodatkowanie.SKALA, "Skala podatkowa"),
    (Opodatkowanie.LINIOWY, "Podatek liniowy"),
    (Opodatkowanie.RYCZALT, "Ryczałt ewidencjonowany"),
    (Opodatkowanie.CIT, "CIT"),
    (Opodatkowanie.CIT_ESTONSKI, "CIT estoński"),
    (Opodatkowanie.U_WSPOLNIKOW, "U wspólników"),
)
_NAZWY_KSIEGI = (
    (Ksiega.KPIR, "Księga przychodów i rozchodów"),
    (Ksiega.EWIDENCJA_RYCZALTU, "Ewidencja przychodów ryczałtu"),
    (Ksiega.KSIEGI_RACHUNKOWE, "Księgi rachunkowe"),
)
_NAZWY_ZALICZEK = (
    (TrybZaliczekPit.MIESIECZNE, "Miesięczne"),
    (TrybZaliczekPit.KWARTALNE, "Kwartalne"),
    (TrybZaliczekPit.UPROSZCZONE, "Uproszczone"),
)


def _zlozone_tekst(skutek: SkutekWstecz | None) -> list[str]:
    if skutek is None:
        return []
    czesci = [skutek.zdanie]
    if skutek.zlozone:
        czesci.append("Te miesiące mają złożony plik i wymagają korekty.")
        for zlozony in skutek.zlozone:
            okres = zlozony.okres
            jeden_miesiac = (
                okres.od.day == 1
                and okres.do.month == okres.od.month
                and okres.do.day == monthrange(okres.od.year, okres.od.month)[1]
            )
            if jeden_miesiac:
                opis = f"{_MIESIACE[okres.od.month - 1]} {okres.od.year}"
            else:
                opis = f"{data_tekst(okres.od)} do {data_tekst(okres.do)}"
            czesci.append(f"{opis}, {zlozony.rodzaj}")
    return czesci


def _zdanie_wyniku(w: WynikProfilu) -> str:
    return " ".join([f"Zapisano od {data_tekst(w.od)}.", *_zlozone_tekst(w.skutek)])


def _pytanie(p: PodgladProfilu) -> str:
    czesci = [f"Zmienić profil z „{p.bylo}” na „{p.bedzie}” od {data_tekst(p.od)}?"]
    czesci.extend(p.skutki)
    czesci.extend(_zlozone_tekst(p.skutek))
    return " ".join(czesci)


type OperacjaProfilu = Operacja[ZmienPodatek, WynikProfilu, Never, PodgladProfilu]

OPERACJE_PROFILU: tuple[OperacjaProfilu, ...] = (
    Operacja(
        klucz="rdzen.forma_zmien",
        nazwa="Zmień formę opodatkowania i księgę",
        opis=(
            "Zmienia formę opodatkowania JDG, księgę firmy i tryb zaliczek od wybranego dnia. "
            "Pokazuje, które złożone miesiące trzeba będzie skorygować."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZmienPodatek,
        wykonaj=usluga_profile.zmien_podatek,
        pola=(
            PoleWejscia("od", "Od dnia"),
            PoleWejscia("forma", "Forma opodatkowania", gdy=Gdy(forma=(Forma.JDG,)), nazwy=_NAZWY_FORMY),
            PoleWejscia("ksiega", "Księga", nazwy=_NAZWY_KSIEGI),
            PoleWejscia(
                "zaliczki",
                "Zaliczki",
                gdy=Gdy(forma=(Forma.JDG,)),
                nieobowiazkowe=True,
                nazwy=_NAZWY_ZALICZEK,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wyniku),
        cofniecie="Zapisz poprzedni profil od tego samego dnia.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_profile.podglad_zmien_podatek,
            pytanie=_pytanie,
            dane=(KolumnaWyniku("bylo", "Było"), KolumnaWyniku("bedzie", "Będzie")),
            przycisk="Zapisz zmianę",
        ),
        dzien=lambda polecenie: polecenie.od,
    ),
)
