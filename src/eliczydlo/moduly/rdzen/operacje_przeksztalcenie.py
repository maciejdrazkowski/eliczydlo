"""Operacje przekształcenia JDG w spółkę z o.o.: zapis, poprawa i cofnięcie zapisu oraz NIP działalności w spółce."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_przeksztalcenie
from eliczydlo.moduly.rdzen.dane_przeksztalcenie import (
    CofnijPrzeksztalcenie,
    Pochodzenie,
    PoprawPrzeksztalcenie,
    Przeksztalc,
    WynikPrzeksztalcenia,
    ZapiszPochodzenie,
)
from eliczydlo.operacje.deklaracja import CofaOperacja, KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst

EKRAN_PRZEKSZTALCENIA = "/firma/przeksztalcenie"


def _podstaw_zapisu(k: Kontekst) -> str:
    # Zapis czynny podaje się z ekranu, więc jego numer wypełnia formularz poprawy i cofnięcia.
    zapis = usluga_przeksztalcenie.zapisane_przeksztalcenie(k)
    return "" if zapis is None else str(zapis.zdarzenie_id)


def _pytanie_zapisu(w: WynikPrzeksztalcenia) -> str:
    return " ".join(
        (
            f"Przekształcić działalność w spółkę z dniem {w.pierwszy_dzien_spolki:%d.%m.%Y}?",
            *w.uwagi,
        )
    )


def _pytanie_poprawy(w: WynikPrzeksztalcenia) -> str:
    return " ".join(
        (
            f"Zmienić dzień wpisu na {w.pierwszy_dzien_spolki:%d.%m.%Y}?",
            *w.uwagi,
        )
    )


def _zdanie_zapisu(w: WynikPrzeksztalcenia) -> str:
    return (
        f"Przekształcono w spółkę. Ostatni dzień JDG: {w.ostatni_dzien_jdg:%d.%m.%Y}, "
        f"pierwszy dzień spółki: {w.pierwszy_dzien_spolki:%d.%m.%Y}."
    )


def _zdanie_poprawy(w: WynikPrzeksztalcenia) -> str:
    return (
        f"Dzień wpisu poprawiono. Ostatni dzień JDG: {w.ostatni_dzien_jdg:%d.%m.%Y}, "
        f"pierwszy dzień spółki: {w.pierwszy_dzien_spolki:%d.%m.%Y}."
    )


OperacjaPrzeksztalcenia = (
    Operacja[Przeksztalc, WynikPrzeksztalcenia, Never, WynikPrzeksztalcenia]
    | Operacja[PoprawPrzeksztalcenie, WynikPrzeksztalcenia, Never, WynikPrzeksztalcenia]
    | Operacja[CofnijPrzeksztalcenie, None, Never, Never]
    | Operacja[ZapiszPochodzenie, Pochodzenie, Never, Never]
)

OPERACJE_PRZEKSZTALCENIA: tuple[OperacjaPrzeksztalcenia, ...] = (
    Operacja(
        klucz="rdzen.przeksztalcenie_zapisz",
        nazwa="Przekształć w spółkę",
        opis="Zapisuje przekształcenie jednoosobowej działalności w spółkę z o.o. Ostatni dzień JDG to dzień przed wpisem spółki do KRS.",
        skutek=Skutek.ZAPIS,
        polecenie=Przeksztalc,
        wykonaj=usluga_przeksztalcenie.przeksztalc,
        pola=(
            PoleWejscia("dzien_wpisu", "Dzień wpisu spółki do KRS"),
            PoleWejscia(
                "kontynuacja_dozwolona",
                "Prawo da się kontynuować w spółce",
                "Tak: prawo działalności przechodzi na spółkę. Nie: nie przechodzi.",
            ),
            PoleWejscia(
                "nip_spolki",
                "NIP spółki",
                "Puste, gdy spółki nie ma jeszcze w programie.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(_zdanie_zapisu),
        cofniecie="Cofnij przekształcenie.",
        cofa_operacja=CofaOperacja("rdzen.przeksztalcenie_cofnij", "zdarzenie_id", "zdarzenie_id"),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_przeksztalcenie.podglad_przeksztalc,
            pytanie=_pytanie_zapisu,
            dane=(
                KolumnaWyniku("ostatni_dzien_jdg", "Ostatni dzień JDG"),
                KolumnaWyniku("pierwszy_dzien_spolki", "Pierwszy dzień spółki"),
            ),
            przycisk="Przekształć",
        ),
        dzien=lambda p: p.dzien_wpisu,
        ekran=EKRAN_PRZEKSZTALCENIA,
    ),
    Operacja(
        klucz="rdzen.przeksztalcenie_popraw",
        nazwa="Popraw dzień wpisu",
        opis="Zmienia dzień wpisu zapisanego przekształcenia. Poprzedni zapis zostaje cofnięty z powodem.",
        skutek=Skutek.ZAPIS,
        polecenie=PoprawPrzeksztalcenie,
        wykonaj=usluga_przeksztalcenie.popraw_przeksztalcenie,
        pola=(
            PoleWejscia("zdarzenie_id", "Zapis", ukryte=True, podstaw=_podstaw_zapisu),
            PoleWejscia("dzien_wpisu", "Nowy dzień wpisu spółki do KRS"),
            PoleWejscia(
                "kontynuacja_dozwolona",
                "Prawo da się kontynuować w spółce",
                "Tak: prawo działalności przechodzi na spółkę. Nie: nie przechodzi.",
            ),
            PoleWejscia("powod", "Powód poprawy"),
        ),
        wynik=WynikKarta(_zdanie_poprawy),
        cofniecie="Popraw dzień wpisu jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_przeksztalcenie.podglad_popraw_przeksztalcenie,
            pytanie=_pytanie_poprawy,
            dane=(
                KolumnaWyniku("ostatni_dzien_jdg", "Ostatni dzień JDG"),
                KolumnaWyniku("pierwszy_dzien_spolki", "Pierwszy dzień spółki"),
            ),
            przycisk="Popraw",
        ),
        dzien=lambda p: p.dzien_wpisu,
        ekran=EKRAN_PRZEKSZTALCENIA,
    ),
    Operacja(
        klucz="rdzen.przeksztalcenie_cofnij",
        nazwa="Cofnij przekształcenie",
        opis="Kasuje zapisane przekształcenie: działalność znów trwa, a NIP spółki przestaje być przypisany. Powód zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijPrzeksztalcenie,
        wykonaj=usluga_przeksztalcenie.cofnij_przeksztalcenie,
        pola=(
            PoleWejscia("zdarzenie_id", "Zapis", ukryte=True, podstaw=_podstaw_zapisu),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(lambda _wynik: "Przekształcenie cofnięto. Działalność znów trwa."),
        cofniecie="Zapisz przekształcenie jeszcze raz.",
        ekran=EKRAN_PRZEKSZTALCENIA,
    ),
    Operacja(
        klucz="rdzen.pochodzenie_zapisz",
        nazwa="Działalność, z której powstała spółka",
        opis="Zapisuje NIP jednoosobowej działalności, z której powstała spółka z o.o.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPochodzenie,
        wykonaj=usluga_przeksztalcenie.zapisz_pochodzenie,
        pola=(PoleWejscia("nip_jdg", "NIP działalności", "Bez kresek i spacji."),),
        wynik=WynikKarta(lambda w: f"Spółka powstała z działalności o NIP {w.nip_jdg}."),
        cofniecie="Wpisz właściwy NIP jeszcze raz.",
        ekran=EKRAN_PRZEKSZTALCENIA,
    ),
)
