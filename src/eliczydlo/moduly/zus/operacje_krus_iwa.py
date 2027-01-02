"""Operacje KRUS i ZUS-IWA: odczyty kontynuacji i obowiązku, potwierdzenie odpowiedzi firmy i jej cofnięcie."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.zus import usluga_krus_iwa
from eliczydlo.moduly.zus.dane_krus_iwa import (
    CofnijPotwierdzenieIwa,
    DaneKrus,
    PotwierdzIwa,
    SprawdzIwa,
    WynikIwa,
    WynikKrus,
)
from eliczydlo.moduly.zus.reguly_krus import OPIS_POWODU
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta


def _zdanie_krus(w: WynikKrus) -> str:
    if w.trwa:
        return f"KRUS trwa, następny dokument do {w.zaswiadczenie_do:%d.%m.%Y}. {w.uwaga}".rstrip()
    return f"KRUS nie trwa. {OPIS_POWODU[w.powod]}"


def _zdanie_iwa(w: WynikIwa) -> str:
    if not w.obowiazek:
        return "ZUS-IWA nie jest potrzebna."
    if w.do_potwierdzenia:
        return "ZUS-IWA jest potrzebna. Potwierdź odpowiedzi firmy."
    return f"ZUS-IWA jest potrzebna, termin {w.termin:%d.%m.%Y}." if w.termin is not None else "ZUS-IWA jest potrzebna."


def _zdanie_potwierdzenia(wpis: int) -> str:
    return f"Zapisano odpowiedź do ZUS-IWA (wpis {wpis})."


def _zdanie_cofniecia(_: None) -> str:
    return "Cofnięto odpowiedź do ZUS-IWA."


type OperacjaKrusIwa = (
    Operacja[DaneKrus, WynikKrus, Never, Never]
    | Operacja[SprawdzIwa, WynikIwa, Never, Never]
    | Operacja[PotwierdzIwa, int, Never, Never]
    | Operacja[CofnijPotwierdzenieIwa, None, Never, Never]
)

OPERACJE: tuple[OperacjaKrusIwa, ...] = (
    Operacja(
        klucz="zus.krus_sprawdz",
        nazwa="KRUS: kontynuacja ubezpieczenia",
        opis="Sprawdza, czy rolnik zachowuje ubezpieczenie KRUS przy pozarolniczej działalności, i podaje dzień zaświadczenia.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneKrus,
        wykonaj=usluga_krus_iwa.krus_sprawdz,
        pola=(
            PoleWejscia(nazwa="ubezpieczony_od", etykieta="Ubezpieczony w pełnym zakresie od"),
            PoleWejscia(nazwa="start", etykieta="Start działalności", podpowiedz="Także wznowienie po zawieszeniu i zmiana PKD."),
            PoleWejscia(
                nazwa="oswiadczenie",
                etykieta="Data oświadczenia do KRUS",
                podpowiedz="Oświadczenie składa się w ciągu 14 dni od startu.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="prowadzi_rolnictwo", etykieta="Prowadzi rolnictwo ponad 1 ha albo dział specjalny"),
            PoleWejscia(nazwa="pracownik", etykieta="Jest pracownikiem"),
            PoleWejscia(nazwa="emerytura_lub_renta", etykieta="Ma emeryturę albo rentę"),
            PoleWejscia(nazwa="dzialalnosc_wylaczona", etykieta="Działalność wyłączona z pozarolniczej"),
            PoleWejscia(
                nazwa="podatek_poprzedni",
                etykieta="Podatek za poprzedni rok",
                podpowiedz="Zostaw puste, gdy w poprzednim roku nie prowadziło się działalności.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_krus),
    ),
    Operacja(
        klucz="zus.iwa_sprawdz",
        nazwa="ZUS-IWA: obowiązek za rok",
        opis="Sprawdza, czy firma ma obowiązek złożenia ZUS-IWA za wskazany rok.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzIwa,
        wykonaj=usluga_krus_iwa.iwa_sprawdz,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok"),),
        wynik=WynikKarta(zdanie=_zdanie_iwa),
    ),
    Operacja(
        klucz="zus.iwa_potwierdz",
        nazwa="ZUS-IWA: potwierdzenie odpowiedzi",
        opis="Zapisuje, czy firma była zgłoszona cały rok i w styczniu, po zakończeniu roku.",
        skutek=Skutek.ZAPIS,
        polecenie=PotwierdzIwa,
        wykonaj=usluga_krus_iwa.potwierdz_iwa,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(nazwa="caly_rok", etykieta="Firma była zgłoszona cały rok"),
            PoleWejscia(nazwa="w_styczniu", etykieta="Firma była zgłoszona w styczniu"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_potwierdzenia),
        cofniecie="Cofnij odpowiedź z podaniem powodu.",
    ),
    Operacja(
        klucz="zus.iwa_potwierdzenie_cofnij",
        nazwa="ZUS-IWA: cofnięcie odpowiedzi",
        opis="Cofa obie odpowiedzi firmy za rok z podaniem powodu.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijPotwierdzenieIwa,
        wykonaj=usluga_krus_iwa.cofnij_potwierdzenie_iwa,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Odpowiedź można potwierdzić ponownie.",
    ),
)
