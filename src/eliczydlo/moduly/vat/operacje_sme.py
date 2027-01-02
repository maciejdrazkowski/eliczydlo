"""Operacje procedury SME: stan, numer EX, informacje kwartalne, kursy EBC i obroty w UE.

Żadnych reguł ani SQL, tylko deklaracja.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_sme
from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.moduly.vat.dane_sme import (
    CofnijKursSme,
    OdnotujInformacje,
    PokazSme,
    RodzajObrotu,
    StanSme,
    ZakonczSme,
    ZapisanyKurs,
    ZapiszKursSme,
    ZapiszObrotSme,
    ZapiszSme,
)
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_RODZAJU: Nazwy = (
    (RodzajObrotu.W_UE, "Dostawa albo usługa w UE, także zwolniona albo eksport"),
    (RodzajObrotu.SRODEK_TRWALY, "Środek trwały"),
    (RodzajObrotu.PRZEMIESZCZENIE_DO_UE, "Przemieszczenie własnych towarów do UE"),
    (RodzajObrotu.POZA_UE, "Sprzedaż poza UE, nie wlicza się do limitu"),
)
_COFNIECIE_KURSU = "Kurs cofniesz operacją „Cofnij kurs EBC”."
_COFNIECIE_WPISU = "Wpis cofniesz przyciskiem „Cofnij wpis”."

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaSme = (
    Operacja[PokazSme, StanSme, Never, Never]
    | Operacja[ZapiszSme, Zapisane, Never, Never]
    | Operacja[ZakonczSme, Zapisane, Never, Never]
    | Operacja[OdnotujInformacje, Zapisane, Never, Never]
    | Operacja[ZapiszKursSme, ZapisanyKurs, Never, Never]
    | Operacja[CofnijKursSme, ZapisanyKurs, Never, Never]
    | Operacja[ZapiszObrotSme, Zapisane, Never, Never]
)


def _zdanie_stanu(stan: StanSme) -> str:
    return f"Informacji kwartalnych SME: {len(stan.informacje)}."


def _zdanie_kursu_zapisano(kurs: ZapisanyKurs) -> str:
    return f"Zapisano kurs EBC: {kurs.waluta}, {kurs.rok}."


def _zdanie_kursu_cofnieto(kurs: ZapisanyKurs) -> str:
    return f"Cofnięto kurs EBC: {kurs.waluta}, {kurs.rok}."


OPERACJE: tuple[OperacjaSme, ...] = (
    Operacja(
        klucz="vat.sme_stan",
        nazwa="Stan procedury SME",
        opis="Obrót w UE w roku, informacje kwartalne i ich terminy",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSme,
        wykonaj=usluga_sme.stan_sme,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok"),),
        wynik=WynikKarta(zdanie=_zdanie_stanu),
    ),
    Operacja(
        klucz="vat.sme_rejestracja_zapisz",
        nazwa="Zapisz numer EX i państwa SME",
        opis="Numer EX, dzień uprzedniego powiadomienia, dzień nadania numeru i państwa, w których działa zwolnienie",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszSme,
        wykonaj=usluga_sme.zapisz_rejestracje,
        pola=(
            PoleWejscia(nazwa="numer", etykieta="Numer EX"),
            PoleWejscia(nazwa="powiadomienie", etykieta="Dzień uprzedniego powiadomienia"),
            PoleWejscia(nazwa="od", etykieta="Dzień nadania numeru EX"),
            PoleWejscia(
                nazwa="panstwa",
                etykieta="Państwa",
                pozycje=(
                    PoleWejscia(nazwa="kod", etykieta="Kod państwa"),
                    PoleWejscia(nazwa="od", etykieta="Pierwszy dzień w tym państwie"),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano numer EX i państwa SME."),
        cofniecie="Zakończ okno rejestracji z tym samym dniem.",
    ),
    Operacja(
        klucz="vat.sme_zakoncz",
        nazwa="Zakończ rejestrację SME",
        opis="Ostatni dzień zwolnienia SME; kończy też okna państw",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczSme,
        wykonaj=usluga_sme.zakoncz_rejestracje,
        pola=(PoleWejscia(nazwa="ostatni_dzien", etykieta="Ostatni dzień zwolnienia"),),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zakończono rejestrację SME."),
        cofniecie="Zapisz rejestrację ponownie od następnego dnia.",
    ),
    Operacja(
        klucz="vat.sme_informacja_odnotuj",
        nazwa="Odnotuj złożenie informacji SME",
        opis="Informacja kwartalna złożona w urzędzie, zapisana z dniem złożenia",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujInformacje,
        wykonaj=usluga_sme.odnotuj_informacje,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(nazwa="kwartal", etykieta="Kwartał (1 do 4)"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień złożenia"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Odnotowano informację SME."),
        cofniecie="Odnotowanie cofniesz na liście złożeń.",
    ),
    Operacja(
        klucz="vat.sme_kurs_zapisz",
        nazwa="Zapisz kurs EBC do SME",
        opis="Kurs euro z pierwszego dnia roku, potrzebny do limitu obrotu w innej walucie albo w złotych",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszKursSme,
        wykonaj=usluga_sme.zapisz_kurs,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok kursu"),
            PoleWejscia(
                nazwa="waluta",
                etykieta="Waluta",
                podpowiedz="PLN: ile złotych kosztuje 1 euro; inna waluta: ile jednostek tej waluty kosztuje 1 euro",
            ),
            PoleWejscia(nazwa="data_kursu", etykieta="Dzień tabeli EBC"),
            PoleWejscia(nazwa="kurs", etykieta="Kurs"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_kursu_zapisano),
        cofniecie=_COFNIECIE_KURSU,
    ),
    Operacja(
        klucz="vat.sme_kurs_cofnij",
        nazwa="Cofnij kurs EBC do SME",
        opis="Cofnięcie zapisanego kursu; powód zostaje w dzienniku",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijKursSme,
        wykonaj=usluga_sme.cofnij_kurs,
        pola=(
            PoleWejscia(nazwa="kurs_id", etykieta="Numer kursu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_kursu_cofnieto),
        cofniecie="Wpisz kurs jeszcze raz.",
    ),
    Operacja(
        klucz="vat.sme_obrot_zapisz",
        nazwa="Zapisz sprzedaż w innym państwie UE",
        opis="Kwota sprzedaży albo przemieszczenia w innym państwie UE, w walucie, w której była",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszObrotSme,
        wykonaj=usluga_sme.zapisz_obrot,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień sprzedaży"),
            PoleWejscia(nazwa="panstwo", etykieta="Kod państwa"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="waluta", etykieta="Waluta"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota w tej walucie"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano sprzedaż w innym państwie UE."),
        cofniecie=_COFNIECIE_WPISU,
    ),
)
