"""Operacje zgłoszeń VAT-R: termin VAT-R i zmiany danych, zdarzenie, status VAT i odnotowanie złożenia.

Żadnych reguł ani SQL, tylko deklaracja. Odczyty nic nie zapisują.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, StatusRejestracji
from eliczydlo.moduly.vat import usluga_rejestracja
from eliczydlo.moduly.vat.dane import (
    OdnotujZgloszenie,
    RodzajZgloszenia,
    SprawdzVatR,
    SprawdzZmianeDanych,
    WynikStatusu,
    ZapiszZdarzenie,
    ZdarzenieVatR,
    ZmianaStatusu,
    Zapisane,
)
from eliczydlo.moduly.vat.reguly_rejestracja import (
    KLUCZE_TERMINOW_VAT_R,
    KLUCZ_OBOWIAZEK,
    KLUCZ_RODZAJ,
    KLUCZ_TERMINU_ZMIANY,
)
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_ZDARZENIA: Nazwy = (
    (ZdarzenieVatR.PIERWSZA_SPRZEDAZ_OPODATKOWANA, "Pierwsza sprzedaż opodatkowana"),
    (ZdarzenieVatR.UTRATA_ZWOLNIENIA, "Utrata zwolnienia z VAT"),
    (ZdarzenieVatR.REZYGNACJA, "Rezygnacja ze zwolnienia"),
    (ZdarzenieVatR.REZYGNACJA_OD_PIERWSZEJ, "Rezygnacja ze zwolnienia od pierwszej czynności"),
    (ZdarzenieVatR.DOBROWOLNIE_ZWOLNIONY, "Dobrowolnie zwolniony podatnik"),
    (ZdarzenieVatR.ZAMIAR_SME, "Zamiar skorzystania ze zwolnienia SME"),
)
_NAZWY_STATUSU: Nazwy = (
    (StatusRejestracji.CZYNNY, "Czynny"),
    (StatusRejestracji.ZWOLNIONY, "Zwolniony"),
    (StatusRejestracji.NIEZAREJESTROWANY, "Niezarejestrowany"),
)
_NAZWY_CZESTOTLIWOSCI: Nazwy = (
    (Czestotliwosc.MIESIECZNA, "Co miesiąc"),
    (Czestotliwosc.KWARTALNA, "Co kwartał"),
)
_NAZWY_RODZAJU: Nazwy = (
    (RodzajZgloszenia.VAT_R, "VAT-R"),
    (RodzajZgloszenia.VAT_Z, "VAT-Z"),
)
_COFNIECIE_WPISU = "Wpis cofniesz przyciskiem „Cofnij wpis”."


def _zdarzenia_do_wyboru(k: Kontekst, _dzien: date) -> tuple[tuple[str, str], ...]:
    nazwy = {zdarzenie: nazwa for zdarzenie, nazwa in _NAZWY_ZDARZENIA}
    return tuple(
        (str(wpis.id), f"{nazwy[ZdarzenieVatR[wpis.kod]]}, od {wpis.od:%d.%m.%Y}")
        for wpis in usluga_rejestracja.zdarzenia_vat_r(k)
    )


def _zdanie_vat_r(o: Obliczenie) -> str:
    if o.ustalenie(KLUCZ_OBOWIAZEK).wartosc is not True:
        return "Zgłoszenie VAT-R nie jest potrzebne."
    rodzaj = o.ustalenie(KLUCZ_RODZAJ).wartosc
    for klucz in KLUCZE_TERMINOW_VAT_R.values():
        termin = o.termin(klucz)
        if termin is not None:
            return f"Trzeba złożyć: {rodzaj}, do {termin.dzien:%d.%m.%Y}."
    return f"Trzeba złożyć: {rodzaj}, bez terminu."


def _zdanie_zmiany(o: Obliczenie) -> str:
    if o.ustalenie(KLUCZ_OBOWIAZEK).wartosc is not True:
        return "Zmiany danych nie trzeba zgłaszać."
    termin = o.termin(KLUCZ_TERMINU_ZMIANY)
    if termin is None:
        return "Zgłoś zmianę danych VAT-R."
    return f"Zgłoś zmianę danych do {termin.dzien:%d.%m.%Y}."


def _zdanie_statusu(w: WynikStatusu) -> str:
    return f"Zapisano status VAT od {w.od:%d.%m.%Y}."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaRejestracji = (
    Operacja[SprawdzVatR, Obliczenie, Never, Never]
    | Operacja[SprawdzZmianeDanych, Obliczenie, Never, Never]
    | Operacja[ZapiszZdarzenie, Zapisane, Never, Never]
    | Operacja[ZmianaStatusu, WynikStatusu, Never, Never]
    | Operacja[OdnotujZgloszenie, Zapisane, Never, Never]
)

OPERACJE: tuple[OperacjaRejestracji, ...] = (
    Operacja(
        klucz="vat.vat_r_termin",
        nazwa="Sprawdź zgłoszenie VAT-R",
        opis="Czy po zdarzeniu trzeba złożyć VAT-R, w jakim rodzaju i do kiedy. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzVatR,
        wykonaj=usluga_rejestracja.sprawdz_vat_r,
        pola=(
            PoleWejscia(nazwa="zdarzenie", etykieta="Zdarzenie", nazwy=_NAZWY_ZDARZENIA),
            PoleWejscia(nazwa="dzien", etykieta="Dzień zdarzenia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_vat_r),
    ),
    Operacja(
        klucz="vat.zmiana_danych",
        nazwa="Sprawdź zmianę danych VAT",
        opis="Czy zmiana danych w zgłoszeniu VAT-R trzeba zgłosić i do kiedy. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzZmianeDanych,
        wykonaj=usluga_rejestracja.sprawdz_zmiane_danych,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień zmiany"),
            PoleWejscia(
                nazwa="tylko_dane_z_nip",
                etykieta="Zmiana dotyczy tylko danych z NIP",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zmiana_urzedu",
                etykieta="Firma przechodzi do innego urzędu skarbowego",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zmiany),
    ),
    Operacja(
        klucz="vat.zdarzenie_zapisz",
        nazwa="Zapisz zdarzenie VAT-R",
        opis="Utrata zwolnienia, rezygnacja albo pierwsza sprzedaż, od których zależy zgłoszenie VAT-R",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZdarzenie,
        wykonaj=usluga_rejestracja.zapisz_zdarzenie,
        pola=(
            PoleWejscia(nazwa="zdarzenie", etykieta="Zdarzenie", nazwy=_NAZWY_ZDARZENIA),
            PoleWejscia(nazwa="dzien", etykieta="Dzień zdarzenia"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Zapisano zdarzenie VAT-R."),
        cofniecie=_COFNIECIE_WPISU,
    ),
    Operacja(
        klucz="vat.status_zmien",
        nazwa="Zmień status VAT",
        opis="Status rejestracji VAT od dnia: czynny, zwolniony albo niezarejestrowany. Jedyna droga zmiany statusu",
        skutek=Skutek.ZAPIS,
        polecenie=ZmianaStatusu,
        wykonaj=usluga_rejestracja.zmien_status_vat,
        pola=(
            PoleWejscia(nazwa="status", etykieta="Status VAT", nazwy=_NAZWY_STATUSU),
            PoleWejscia(nazwa="od", etykieta="Status obowiązuje od dnia"),
            PoleWejscia(
                nazwa="czestotliwosc",
                etykieta="Rozliczenie VAT, dla czynnego",
                nazwy=_NAZWY_CZESTOTLIWOSCI,
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="podstawa", etykieta="Podstawa zmiany, np. zgłoszenie w urzędzie"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_statusu),
        cofniecie="Ustaw poprzedni status od tego samego dnia.",
    ),
    Operacja(
        klucz="vat.zgloszenie_odnotuj",
        nazwa="Odnotuj złożenie VAT-R albo VAT-Z",
        opis="Zgłoszenie złożone w urzędzie, które nie przeszło przez program. Zgłoszenia w urzędzie nie zmienia",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujZgloszenie,
        wykonaj=usluga_rejestracja.odnotuj_zgloszenie,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj zgłoszenia", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="dzien", etykieta="Dzień złożenia"),
            PoleWejscia(
                nazwa="zdarzenie_id",
                etykieta="Zdarzenie, którego dotyczy zgłoszenie",
                wybory=_zdarzenia_do_wyboru,
                nieobowiazkowe=True,
                podpowiedz="Dla VAT-R wybierz zdarzenie z listy. Dla VAT-Z puste znaczy, że zgłoszenia nie wiąże się ze zdarzeniem",
            ),
            PoleWejscia(nazwa="sposob", etykieta="Sposób wysłania, np. osobiście albo pocztą"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Odnotowano złożenie w urzędzie."),
        cofniecie="Odnotowanie cofniesz na liście złożeń. Zgłoszenia w urzędzie to nie zmienia.",
    ),
)
