"""Operacje zgromadzenia wspólników spółki z o.o.: sprawdzenia zwołania, pełnomocnika, dokumentów, porządku obrad i straty kapitału."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen.dane_spolka import WynikRejestru
from eliczydlo.moduly.rdzen.dane_zgromadzenie import (
    FormaZgody,
    SposobZawiadomienia,
    SprawdzPelnomocnika,
    SprawdzPorzadek,
    SprawdzStrate,
    SprawdzTerminDokumentow,
    SprawdzZwolanie,
)
from eliczydlo.moduly.rdzen.operacje_uchwaly import _NAZWY_RODZAJU as _NAZWY_UCHWAL
from eliczydlo.moduly.rdzen.usluga_spolka import dostepnosc
from eliczydlo.moduly.rdzen.usluga_zgromadzenie import (
    dokumenty_termin,
    sprawdz_pelnomocnika,
    sprawdz_porzadek,
    sprawdz_strate,
    sprawdz_zwolanie,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_SPOSOBU: tuple[tuple[SposobZawiadomienia, str], ...] = (
    (SposobZawiadomienia.LIST_POLECONY, "List polecony"),
    (SposobZawiadomienia.KURIER, "Przesyłka kurierska"),
    (SposobZawiadomienia.E_DORECZENIA, "Adres do doręczeń elektronicznych"),
    (SposobZawiadomienia.EMAIL, "E-mail"),
)

_NAZWY_FORMY_ZGODY: tuple[tuple[FormaZgody, str], ...] = (
    (FormaZgody.BRAK, "Brak zgody"),
    (FormaZgody.DOKUMENTOWA, "Forma dokumentowa"),
    (FormaZgody.PISEMNA, "Forma pisemna"),
)

_POZYCJE_ZAWIADOMIEN = (
    PoleWejscia(nazwa="udzialowiec_id", etykieta="Numer wspólnika z księgi udziałów"),
    PoleWejscia(nazwa="sposob", etykieta="Sposób zawiadomienia", nazwy=_NAZWY_SPOSOBU),
    PoleWejscia(nazwa="wyslano", etykieta="Dzień wysłania"),
    PoleWejscia(nazwa="forma_zgody", etykieta="Forma zgody na zawiadomienia elektroniczne", nazwy=_NAZWY_FORMY_ZGODY),
    PoleWejscia(nazwa="dzien_zgody", etykieta="Dzień zgody, puste gdy zgody nie ma", nieobowiazkowe=True),
)

_POZYCJE_PUNKTOW = (
    PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj uchwały w porządku obrad", nazwy=_NAZWY_UCHWAL),
)

type OperacjaZgromadzenia = (
    Operacja[SprawdzZwolanie, WynikRejestru, Never, Never]
    | Operacja[SprawdzPelnomocnika, WynikRejestru, Never, Never]
    | Operacja[SprawdzTerminDokumentow, WynikRejestru, Never, Never]
    | Operacja[SprawdzPorzadek, WynikRejestru, Never, Never]
    | Operacja[SprawdzStrate, WynikRejestru, Never, Never]
)

OPERACJE_ZGROMADZENIA: tuple[OperacjaZgromadzenia, ...] = (
    Operacja(
        klucz="rdzen.zwolanie_sprawdz",
        nazwa="Zwołanie zgromadzenia",
        opis="Czy zawiadomienia wspólników wysłano na czas i zgodną formą, i kiedy najpóźniej je wysłać.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzZwolanie,
        wykonaj=sprawdz_zwolanie,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień zgromadzenia"),
            PoleWejscia(nazwa="umowa_wymaga_pisemnej", etykieta="Umowa spółki wymaga formy pisemnej"),
            PoleWejscia(nazwa="zawiadomienia", etykieta="Zawiadomienia wspólników", pozycje=_POZYCJE_ZAWIADOMIEN),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.pelnomocnik_sprawdz",
        nazwa="Pełnomocnik na zgromadzenie",
        opis="Czy pełnomocnictwo na zgromadzenie ma wymaganą formę i czy pełnomocnik może go reprezentować.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzPelnomocnika,
        wykonaj=sprawdz_pelnomocnika,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień pełnomocnictwa"),
            PoleWejscia(nazwa="forma", etykieta="Forma pełnomocnictwa", nazwy=_NAZWY_FORMY_ZGODY),
            PoleWejscia(nazwa="umowa_wymaga_pisemnej", etykieta="Umowa spółki wymaga formy pisemnej"),
            PoleWejscia(
                nazwa="czlonek_zarzadu_lub_pracownik",
                etykieta="Pełnomocnik jest członkiem zarządu albo pracownikiem spółki",
            ),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.dokumenty_termin",
        nazwa="Wydanie dokumentów wspólnikowi",
        opis="Do kiedy wydać wspólnikowi dokumenty na żądanie, licząc dni powszednie od dnia żądania.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzTerminDokumentow,
        wykonaj=dokumenty_termin,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień żądania"),),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.porzadek_sprawdz",
        nazwa="Porządek zwyczajnego zgromadzenia",
        opis="Których uchwał brakuje w porządku obrad zwyczajnego zgromadzenia przy podanym wyniku roku.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzPorzadek,
        wykonaj=sprawdz_porzadek,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień zgromadzenia"),
            PoleWejscia(nazwa="punkty", etykieta="Uchwały w porządku obrad", pozycje=_POZYCJE_PUNKTOW),
            PoleWejscia(nazwa="wynik_roku", etykieta="Wynik roku w złotych, ujemny przy stracie"),
            PoleWejscia(
                nazwa="podzial_poza_zgromadzeniem",
                etykieta="Umowa wyłącza podział zysku i stratę spod kompetencji zgromadzenia",
            ),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.strata_sprawdz",
        nazwa="Strata a kapitał zakładowy",
        opis="Czy strata bilansowa przewyższa kapitały zapasowy, rezerwowe i połowę kapitału zakładowego.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzStrate,
        wykonaj=sprawdz_strate,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień bilansowy"),
            PoleWejscia(nazwa="strata_roku", etykieta="Strata roku w złotych, 0 gdy zysk"),
            PoleWejscia(nazwa="straty_ubiegle", etykieta="Niepokryte straty z lat ubiegłych w złotych"),
            PoleWejscia(nazwa="kapital_zapasowy", etykieta="Kapitał zapasowy w złotych"),
            PoleWejscia(nazwa="kapitaly_rezerwowe", etykieta="Kapitały rezerwowe w złotych"),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
)
