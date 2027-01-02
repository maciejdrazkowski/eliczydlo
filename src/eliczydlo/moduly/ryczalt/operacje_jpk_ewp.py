"""Operacja przygotowania pliku JPK_EWP: podgląd i zapis z potwierdzeniem. Bez reguł i SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ryczalt import usluga_jpk_ewp
from eliczydlo.moduly.ryczalt.dane_jpk_ewp import CelJpk, MiejsceUrzedu, PodgladJpkEwp, PrzygotujJpkEwp, WydanyJpkEwp
from eliczydlo.moduly.ryczalt.dane_zamkniecie import okres_tekst
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_CELU = (
    (CelJpk.NA_ZADANIE, "Na żądanie"),
    (CelJpk.PIERWSZE, "Pierwszy plik"),
    (CelJpk.KOREKTA, "Korekta"),
)
_NAZWY_URZEDU = (
    (MiejsceUrzedu.ZAMIESZKANIE, "Urząd miejsca zamieszkania"),
    (MiejsceUrzedu.MIEJSCE_PROWADZENIA, "Urząd miejsca prowadzenia ewidencji"),
    (MiejsceUrzedu.SIEDZIBA, "Urząd siedziby spółki"),
    (MiejsceUrzedu.ZAMIESZKANIE_WSPOLNIKA, "Urząd miejsca zamieszkania wspólnika"),
)

_DANE_PODGLADU: tuple[KolumnaWyniku[PodgladJpkEwp], ...] = (
    KolumnaWyniku("cel", "Cel złożenia", nazwy=_NAZWY_CELU),
    KolumnaWyniku("wiersze", "Liczba wierszy"),
    KolumnaWyniku("suma", "Suma przychodów"),
    KolumnaWyniku("urzad", "Urząd", nazwy=_NAZWY_URZEDU),
    KolumnaWyniku("termin", "Termin przesłania"),
)


def _zdanie(wynik: WydanyJpkEwp) -> str:
    return f"Wydano plik {wynik.nazwa}: {wynik.wiersze} wierszy, suma {wynik.suma} zł. Program go nie wysłał."


def _pytanie(p: PodgladJpkEwp) -> str:
    return (
        f"Wydać plik JPK_EWP za {okres_tekst(p.okres)}: {p.wiersze} wierszy, suma {p.suma} zł? "
        "Plik zostaje w dokumentach firmy, a wysyłkę wykonujesz osobno."
    )


type OperacjaJpkEwp = Operacja[PrzygotujJpkEwp, WydanyJpkEwp, Never, PodgladJpkEwp]

OPERACJE_JPK_EWP: tuple[OperacjaJpkEwp, ...] = (
    Operacja(
        klucz="ryczalt.jpk_ewp_przygotuj",
        nazwa="Przygotuj JPK_EWP",
        opis="Wydaje plik JPK_EWP za rok ze wpisów ewidencji ryczałtu. Plik nie jest wysyłany do urzędu.",
        skutek=Skutek.ZAPIS,
        polecenie=PrzygotujJpkEwp,
        wykonaj=usluga_jpk_ewp.jpk_ewp_przygotuj,
        pola=(
            PoleWejscia("okres", "Rok", podpowiedz="Rok RRRR, cały rok kalendarzowy."),
            PoleWejscia("cel", "Cel złożenia", podpowiedz="Na żądanie, pierwszy plik albo korekta.", nazwy=_NAZWY_CELU),
            PoleWejscia("kasowy_pit", "Metoda kasowa", podpowiedz="Tak, gdy podatek płacisz metodą kasową."),
            PoleWejscia("kod_urzedu", "Kod urzędu", podpowiedz="Kod urzędu skarbowego wskazany przez program."),
            PoleWejscia("email", "Adres e-mail", podpowiedz="Nieobowiązkowy.", nieobowiazkowe=True),
            PoleWejscia("miejsca", "Liczba miejsc prowadzenia", podpowiedz="Tylko spółka.", nieobowiazkowe=True),
            PoleWejscia(
                "miejsce_ustalone",
                "Miejsce ustalone",
                podpowiedz="Tylko spółka: czy pierwsze zdanie ustępu 13 wskazuje urząd.",
                nieobowiazkowe=True,
            ),
            PoleWejscia("powod_korekty", "Powód korekty", podpowiedz="Wymagany, gdy plik zastępuje złożony.", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Korekta zastąpi wydany plik.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_jpk_ewp.podglad_jpk_ewp_przygotuj,
            pytanie=_pytanie,
            dane=_DANE_PODGLADU,
            przycisk="Wydaj plik",
        ),
        dzien=lambda p: p.okres.do,
        dostepnosc=usluga_jpk_ewp.dostepnosc_jpk_ewp,
    ),
)
