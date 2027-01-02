"""Operacje kontroli celno-skarbowych: wpis, zakończenie, uzupełnienie, wycofanie i lista. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_kontrola_kas as usluga
from eliczydlo.moduly.ordynacja.dane_kontrola_kas import (
    KoniecKontroliKas,
    ListaKontroliKas,
    PokazKontroleKas,
    UzupelnijKontroleKas,
    WierszKontroliKas,
    WycofajKontroleKas,
    WynikKontroliKas,
    ZakonczKontroleKas,
    ZapiszKontroleKas,
)
from eliczydlo.moduly.ordynacja.dane_postepowania import PodatekPostepowania
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_PODATKU = (
    (PodatekPostepowania.VAT, "VAT"),
    (PodatekPostepowania.PIT, "PIT"),
    (PodatekPostepowania.CIT, "CIT"),
)
_NAZWY_KONIEC = (
    (KoniecKontroliKas.WYNIK, "Wynik kontroli"),
    (KoniecKontroliKas.ZAWIADOMIENIE, "Zawiadomienie o uwzględnieniu korekty"),
)


def _zdanie(w: WynikKontroliKas) -> str:
    return w.zdanie


def _dzien_dodania(p: ZapiszKontroleKas) -> date:
    return p.doreczono_upowaznienie


def _dzien_zakonczenia(p: ZakonczKontroleKas) -> date:
    return p.zakonczono


def _blokada_zakonczenia(w: WierszKontroliKas) -> str:
    return "" if w.zakonczono is None else "Ta kontrola jest już zakończona."


def _blokada_uzupelnienia(w: WierszKontroliKas) -> str:
    if w.zakonczono is None:
        return "Ta kontrola jeszcze trwa."
    if w.koniec is KoniecKontroliKas.WYNIK and w.nieprawidlowosci is True:
        return ""
    return "Korekta po wyniku dotyczy tylko kontroli z nieprawidłowościami."


def _bez_blokady(_: WierszKontroliKas) -> str:
    return ""


type OperacjaKontroliKas = (
    Operacja[ZapiszKontroleKas, WynikKontroliKas, Never, Never]
    | Operacja[ZakonczKontroleKas, WynikKontroliKas, Never, Never]
    | Operacja[UzupelnijKontroleKas, WynikKontroliKas, Never, Never]
    | Operacja[WycofajKontroleKas, WynikKontroliKas, Never, Never]
    | Operacja[PokazKontroleKas, ListaKontroliKas, WierszKontroliKas, Never]
)

OPERACJE_KONTROLI_KAS: tuple[OperacjaKontroliKas, ...] = (
    Operacja(
        klucz="ordynacja.kontrola_kas_dodaj",
        nazwa="Dodaj kontrolę celno-skarbową",
        opis="Zapisuje kontrolę celno-skarbową za okres, od dnia doręczenia upoważnienia.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszKontroleKas,
        wykonaj=usluga.zapisz,
        pola=(
            PoleWejscia(nazwa="podatek", etykieta="Podatek", nazwy=_NAZWY_PODATKU),
            PoleWejscia(nazwa="organ", etykieta="Organ prowadzący kontrolę"),
            PoleWejscia(nazwa="od_miesiaca", etykieta="Pierwszy miesiąc okresu", podpowiedz="RRRR-MM"),
            PoleWejscia(nazwa="do_miesiaca", etykieta="Ostatni miesiąc okresu", podpowiedz="RRRR-MM"),
            PoleWejscia(nazwa="doreczono_upowaznienie", etykieta="Dzień doręczenia upoważnienia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Błędny wpis wycofaj na liście kontroli.",
        cofa_operacja=CofaOperacja(
            operacja="ordynacja.kontrola_kas_wycofaj", pole_polecenia="kontrola_id", pole_wyniku="id"
        ),
        dzien=_dzien_dodania,
    ),
    Operacja(
        klucz="ordynacja.kontrola_kas_zakoncz",
        nazwa="Zakończ kontrolę",
        opis="Zapisuje dzień doręczenia wyniku albo zawiadomienia i to, czy wykazano nieprawidłowości.",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczKontroleKas,
        wykonaj=usluga.zakoncz,
        pola=(
            PoleWejscia(nazwa="kontrola_id", etykieta="Numer kontroli"),
            PoleWejscia(nazwa="zakonczono", etykieta="Dzień doręczenia wyniku albo zawiadomienia"),
            PoleWejscia(nazwa="koniec", etykieta="Jak zakończyła się kontrola", nazwy=_NAZWY_KONIEC),
            PoleWejscia(
                nazwa="nieprawidlowosci",
                etykieta="Czy wykazano nieprawidłowości, tylko przy wyniku",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zakończenia nie cofa się, wpis można jedynie wycofać i dodać na nowo.",
        dzien=_dzien_zakonczenia,
    ),
    Operacja(
        klucz="ordynacja.kontrola_kas_uzupelnij",
        nazwa="Uzupełnij kontrolę",
        opis="Zapisuje dzień uwzględnienia korekty albo przekształcenia w postępowanie.",
        skutek=Skutek.ZAPIS,
        polecenie=UzupelnijKontroleKas,
        wykonaj=usluga.uzupelnij,
        pola=(
            PoleWejscia(nazwa="kontrola_id", etykieta="Numer kontroli"),
            PoleWejscia(
                nazwa="uwzgledniono",
                etykieta="Dzień doręczenia zawiadomienia o uwzględnieniu korekty",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="przeksztalcono",
                etykieta="Dzień doręczenia postanowienia o przekształceniu",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Uzupełnienia nie cofa się, wpis można jedynie wycofać i dodać na nowo.",
    ),
    Operacja(
        klucz="ordynacja.kontrola_kas_wycofaj",
        nazwa="Wycofaj kontrolę",
        opis="Zdejmuje błędny wpis z listy. Zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajKontroleKas,
        wykonaj=usluga.wycofaj,
        pola=(
            PoleWejscia(nazwa="kontrola_id", etykieta="Numer kontroli"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Dodaj kontrolę jeszcze raz.",
    ),
    Operacja(
        klucz="ordynacja.kontrole_kas",
        nazwa="Kontrole celno-skarbowe",
        opis="Lista kontroli celno-skarbowych z ostatnim dniem na korektę, bez wycofanych wpisów.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKontroleKas,
        wykonaj=usluga.lista,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="podatek", naglowek="Podatek", nazwy=_NAZWY_PODATKU),
                KolumnaWyniku(nazwa="okres", naglowek="Okres"),
                KolumnaWyniku(nazwa="doreczono_upowaznienie", naglowek="Doręczono upoważnienie"),
                KolumnaWyniku(nazwa="zakonczono", naglowek="Zakończono", brak="w toku"),
                KolumnaWyniku(nazwa="korekta_do", naglowek="Korektę złóż do", brak="bez terminu"),
            ),
            panel=(
                KolumnaWyniku(nazwa="koniec", naglowek="Koniec kontroli", nazwy=_NAZWY_KONIEC),
                KolumnaWyniku(nazwa="nieprawidlowosci", naglowek="Nieprawidłowości"),
                KolumnaWyniku(nazwa="uwzgledniono", naglowek="Korekta uwzględniona"),
                KolumnaWyniku(nazwa="przeksztalcono", naglowek="Przekształcono w postępowanie"),
            ),
            pusto="Nie ma zapisanych kontroli celno-skarbowych.",
            dodaj="ordynacja.kontrola_kas_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="ordynacja.kontrola_kas_zakoncz",
                    z_wiersza=(("kontrola_id", "id"),),
                    blokada=_blokada_zakonczenia,
                ),
                CzynnoscWiersza(
                    operacja="ordynacja.kontrola_kas_uzupelnij",
                    z_wiersza=(("kontrola_id", "id"),),
                    blokada=_blokada_uzupelnienia,
                ),
                CzynnoscWiersza(
                    operacja="ordynacja.kontrola_kas_wycofaj",
                    z_wiersza=(("kontrola_id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
    ),
)
