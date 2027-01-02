"""Operacje kursów walut: pobranie kursu z NBP, wpis ręczny, cofnięcie i lista kursów NBP."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_kurs
from eliczydlo.moduly.rdzen.dane_kurs import (
    CofnijKurs,
    ListaKursow,
    PobierzKurs,
    PokazKursy,
    WpiszKurs,
    ZapisanyKurs,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_KOLUMNY_KURSOW: tuple[KolumnaWyniku[ZapisanyKurs], ...] = (
    KolumnaWyniku("dzien", "Dzień"),
    KolumnaWyniku("waluta", "Waluta"),
    KolumnaWyniku("zrodlo", "Źródło"),
)

# Bez jawnego typu mypy nie wnioskuje typów operacji, których R albo P zostaje Never.
type OperacjaKursow = (
    Operacja[PobierzKurs, ZapisanyKurs, Never, Never]
    | Operacja[WpiszKurs, ZapisanyKurs, Never, Never]
    | Operacja[CofnijKurs, None, Never, Never]
    | Operacja[PokazKursy, ListaKursow, ZapisanyKurs, Never]
)

OPERACJE_KURS: tuple[OperacjaKursow, ...] = (
    Operacja(
        klucz="rdzen.kurs_pobierz",
        nazwa="Pobierz kurs z NBP",
        opis="Pobiera kurs średni NBP za dzień z tabeli A i zapisuje go w bazie.",
        skutek=Skutek.SIEC,
        polecenie=PobierzKurs,
        wykonaj=usluga_kurs.pobierz_kurs,
        pola=(
            PoleWejscia("waluta", "Waluta", podpowiedz="Trzy litery, na przykład EUR."),
            PoleWejscia("dzien", "Dzień kursu", podpowiedz="Dzień, na który program szuka tabeli NBP."),
        ),
        wynik=WynikKarta(zdanie=lambda w: f"Zapisano kurs {w.waluta} z tabeli {w.kurs.tabela}: {w.kurs.kurs}."),
        cofniecie="Kurs cofniesz na liście kursów.",
    ),
    Operacja(
        klucz="rdzen.kurs_wpisz",
        nazwa="Wpisz kurs ręcznie",
        opis="Zapisuje kurs średni przepisany z tabeli A NBP, bez sięgania do sieci.",
        skutek=Skutek.ZAPIS,
        polecenie=WpiszKurs,
        wykonaj=usluga_kurs.wpisz_kurs,
        pola=(
            PoleWejscia("waluta", "Waluta", podpowiedz="Trzy litery, na przykład EUR."),
            PoleWejscia("dzien", "Dzień kursu"),
            PoleWejscia(
                "jednostek",
                "Jednostek",
                podpowiedz="Liczba przy kodzie waluty w tabeli A, na przykład 1 przy EUR i 100 przy JPY.",
            ),
            PoleWejscia("kurs", "Kurs z tabeli A"),
            PoleWejscia("tabela", "Numer tabeli", podpowiedz="Na przykład 252/A/NBP/2026."),
            PoleWejscia("data", "Data tabeli"),
        ),
        wynik=WynikKarta(zdanie=lambda w: f"Zapisano kurs {w.waluta} z dnia {w.dzien}."),
        cofniecie="Cofnij kurs na liście kursów.",
        cofa_operacja=CofaOperacja("rdzen.kurs_cofnij", "kurs_id", "id"),
    ),
    Operacja(
        klucz="rdzen.kurs_cofnij",
        nazwa="Cofnij kurs NBP",
        opis="Cofa czynny kurs średni NBP z listy kursów, z powodem.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijKurs,
        wykonaj=usluga_kurs.cofnij_kurs_nbp,
        pola=(
            PoleWejscia("kurs_id", "Numer kursu"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Kurs został cofnięty."),
        cofniecie="Pobierz albo wpisz kurs ponownie.",
    ),
    Operacja(
        klucz="rdzen.kursy",
        nazwa="Kursy NBP",
        opis="Czynne kursy średnie NBP zapisane w wybranym okresie.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKursy,
        wykonaj=usluga_kurs.kursy,
        pola=(PoleWejscia("okres", "Okres"),),
        wynik=WynikLista(
            kolumny=_KOLUMNY_KURSOW,
            pusto="Nie ma jeszcze kursów NBP w tym okresie.",
            czynnosci=(
                CzynnoscWiersza("rdzen.kurs_cofnij", (("kurs_id", "id"),), lambda _kurs: ""),
            ),
        ),
        menu=Menu("Ustawienia", 60),
    ),
)
