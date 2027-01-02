"""Operacje wyciągów: wgranie pliku, salda, rozjazdy i ich wyjaśnienia. Bez reguł, SQL i sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.bank import usluga_salda, usluga_wyciag
from eliczydlo.moduly.bank.dane_wyciag import (
    LIMIT_PLIKU_WYCIAGU_BAJTOW,
    CofnijWyjasnienie,
    ListaRozjazdow,
    ListaSald,
    PokazRozjazdy,
    PokazSalda,
    Rozjazd,
    SaldoBanku,
    WgrajWyciag,
    WynikWgrania,
    WyjasnijRozjazd,
    ZapisanaDecyzja,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)


def _zdanie_wgrania(wynik: WynikWgrania) -> str:
    return wynik.zdanie


def _zdanie_rozjazdu(wynik: ZapisanaDecyzja) -> str:
    return f"Zapisano wyjaśnienie rozjazdu {wynik.id}."


def _zdanie_cofniecia(wynik: ZapisanaDecyzja) -> str:
    return f"Zapisano cofnięcie wyjaśnienia {wynik.id}."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaWyciagu = (
    Operacja[WgrajWyciag, WynikWgrania, Never, Never]
    | Operacja[PokazSalda, ListaSald, SaldoBanku, Never]
    | Operacja[PokazRozjazdy, ListaRozjazdow, Rozjazd, Never]
    | Operacja[WyjasnijRozjazd, ZapisanaDecyzja, Never, Never]
    | Operacja[CofnijWyjasnienie, ZapisanaDecyzja, Never, Never]
)

OPERACJE_WYCIAG: tuple[OperacjaWyciagu, ...] = (
    Operacja(
        klucz="bank.wyciag_wgraj",
        nazwa="Wgraj wyciąg",
        opis="Plik wyciągu z banku: MT940 albo CSV. Powtórne wgranie tego samego pliku nic nie dopisuje",
        skutek=Skutek.ZAPIS,
        polecenie=WgrajWyciag,
        wykonaj=usluga_wyciag.wgraj_wyciag,
        pola=(
            PoleWejscia(nazwa="plik", etykieta="Plik wyciągu", limit_bajtow=LIMIT_PLIKU_WYCIAGU_BAJTOW),
            PoleWejscia(nazwa="profil", etykieta="Profil banku, gdy plik to CSV", nieobowiazkowe=True),
            PoleWejscia(nazwa="rachunek_id", etykieta="Rachunek", nieobowiazkowe=True),
            PoleWejscia(nazwa="powod_rozjazdu", etykieta="Powód różnicy salda", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wgrania, pola=()),
        cofniecie="Wyciąg zostaje jako dowód. Przypisania możesz cofnąć osobno.",
    ),
    Operacja(
        klucz="bank.salda",
        nazwa="Salda rachunków",
        opis="Saldo każdego czynnego rachunku firmy na podany dzień i operacje po nim",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSalda,
        wykonaj=usluga_salda.lista_sald,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Na dzień"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="nazwa", naglowek="Rachunek"),
                KolumnaWyniku(nazwa="saldo", naglowek="Saldo"),
                KolumnaWyniku(nazwa="operacje_po_saldzie", naglowek="Operacje po saldzie"),
                KolumnaWyniku(nazwa="stan_na", naglowek="Stan na"),
            ),
            pusto="Nie ma rachunków firmy.",
        ),
    ),
    Operacja(
        klucz="bank.rozjazdy",
        nazwa="Rozjazdy sald",
        opis="Wyciągi, których saldo nie zgadza się z operacjami albo z poprzednim wyciągiem",
        skutek=Skutek.ODCZYT,
        polecenie=PokazRozjazdy,
        wykonaj=usluga_wyciag.rozjazdy,
        pola=(PoleWejscia(nazwa="okres", etykieta="Okres"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="rachunek", naglowek="Rachunek"),
                KolumnaWyniku(nazwa="dzien", naglowek="Dzień"),
                KolumnaWyniku(nazwa="oczekiwane", naglowek="Oczekiwane"),
                KolumnaWyniku(nazwa="jest", naglowek="Jest"),
                KolumnaWyniku(nazwa="roznica", naglowek="Różnica"),
                KolumnaWyniku(nazwa="powod", naglowek="Powód"),
            ),
            pusto="Nie ma rozjazdów.",
        ),
    ),
    Operacja(
        klucz="bank.rozjazd_wyjasnij",
        nazwa="Wyjaśnij rozjazd",
        opis="Powód różnicy salda między wyciągami. Bez tego rozjazd zostaje na liście",
        skutek=Skutek.ZAPIS,
        polecenie=WyjasnijRozjazd,
        wykonaj=usluga_wyciag.wyjasnij_rozjazd,
        pola=(
            PoleWejscia(nazwa="wyciag_id", etykieta="Wyciąg"),
            PoleWejscia(nazwa="poprzedni_id", etykieta="Poprzedni wyciąg", nieobowiazkowe=True),
            PoleWejscia(nazwa="powod", etykieta="Powód różnicy"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_rozjazdu, pola=()),
        cofa_operacja=CofaOperacja(operacja="bank.rozjazd_cofnij", pole_polecenia="decyzja_id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="bank.rozjazd_cofnij",
        nazwa="Cofnij wyjaśnienie rozjazdu",
        opis="Zdejmuje wyjaśnienie rozjazdu. Stary wpis zostaje jako dowód",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijWyjasnienie,
        wykonaj=usluga_wyciag.cofnij_wyjasnienie,
        pola=(
            PoleWejscia(nazwa="decyzja_id", etykieta="Wyjaśnienie"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia, pola=()),
        cofniecie="Na liście rozjazdów możesz wyjaśnić ten rozjazd ponownie.",
    ),
)
