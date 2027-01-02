"""Operacje obowiązków podatku u źródła: lista obowiązków, złożenia, cofnięcie złożenia, opinia i zwrot.

Żadnych reguł i SQL: to robi usługa.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_zrodlo_obowiazki as usluga
from eliczydlo.moduly.cit.dane_zrodlo_obowiazki import (
    CofnietoZlozenie,
    CofnijZlozenieZrodla,
    DaneOpinii,
    DaneZwrotu,
    ObowiazekZrodla,
    OdnotujObowiazek,
    PokazObowiazki,
    Wnioskodawca,
    WniosekOpinii,
    ZapiszOswiadczenieZrodla,
)
from eliczydlo.moduly.cit.reguly_zrodlo_obowiazki import KLUCZE_TERMINOW, KLUCZ_TERMINU_ZWROTU
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_OBOWIAZKU = (
    (ObowiazekZrodla.OSWIADCZENIE, "Oświadczenie płatnika, art. 26 ust. 7c"),
    (ObowiazekZrodla.OSWIADCZENIE_DALSZE, "Oświadczenie o dalszych wypłatach, art. 26 ust. 7g"),
    (ObowiazekZrodla.ZAWIADOMIENIE_ZAKLAD, "Zawiadomienie o wypłacie zakładowi, art. 26 ust. 3f"),
    (ObowiazekZrodla.IFT2R, "Informacja IFT-2R za rok, art. 26 ust. 3a"),
    (ObowiazekZrodla.IFT2R_WNIOSEK, "Informacja IFT-2R na wniosek, art. 26 ust. 3b"),
    (ObowiazekZrodla.CIT10Z, "Roczna deklaracja CIT-10Z, art. 26a ust. 1"),
)
_NAZWY_WNIOSKODAWCY = (
    (Wnioskodawca.PODATNIK, "Podatnik"),
    (Wnioskodawca.PLATNIK, "Płatnik z własnych środków"),
)


def _zdanie_obowiazkow(w: Obliczenie) -> str:
    # Pokazuje tylko obowiązki, których termin wypada, każdy z datą; gdy nie ma żadnego, mówi to wprost.
    pozycje = [
        f"{nazwa} do {termin.dzien:%d.%m.%Y}."
        for obowiazek, nazwa in _NAZWY_OBOWIAZKU
        if (termin := w.termin(KLUCZE_TERMINOW[obowiazek])) is not None
    ]
    if not pozycje:
        return "Za ten rok nie ma obowiązków podatku u źródła."
    return " ".join(pozycje)


def _zdanie_zlozenia(zlozenie_id: int) -> str:
    return f"Złożenie zapisano, numer {zlozenie_id}."


def _zdanie_cofniecia(w: CofnietoZlozenie) -> str:
    return f"Cofnięto złożenie {w.zlozenie_id}. Obowiązek znów czeka na złożenie."


def _zdanie_opinii(w: WniosekOpinii) -> str:
    return (
        f"Wniosek o opinię zapisano. Opłata {w.oplata} zł do {w.termin_oplaty:%d.%m.%Y}, "
        f"opinia do {w.termin_wydania:%d.%m.%Y}."
    )


def _zdanie_zwrotu(w: Obliczenie) -> str:
    zwrot = w.kwota("zwrot").wartosc
    nalezny = w.kwota("nalezny").wartosc
    termin = w.termin(KLUCZ_TERMINU_ZWROTU)
    koniec = "" if termin is None else f" Zwrot do {termin.dzien:%d.%m.%Y}."
    return f"Zwrot {zwrot} zł, podatek należny {nalezny} zł.{koniec}"


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaZrodlaObowiazki = (
    Operacja[PokazObowiazki, Obliczenie, Never, Never]
    | Operacja[DaneZwrotu, Obliczenie, Never, Never]
    | Operacja[OdnotujObowiazek, int, Never, Never]
    | Operacja[ZapiszOswiadczenieZrodla, int, Never, Never]
    | Operacja[CofnijZlozenieZrodla, CofnietoZlozenie, Never, Never]
    | Operacja[DaneOpinii, WniosekOpinii, Never, Never]
)

_POLA_OBOWIAZKU = (
    PoleWejscia(nazwa="obowiazek", etykieta="Obowiązek", nazwy=_NAZWY_OBOWIAZKU),
    PoleWejscia(nazwa="rok", etykieta="Rok, za który składasz"),
    PoleWejscia(nazwa="zlozono", etykieta="Dzień złożenia"),
    PoleWejscia(nazwa="identyfikator", etykieta="Numer potwierdzenia", nieobowiazkowe=True),
    PoleWejscia(nazwa="skladajacy", etykieta="Kto składa, przy oświadczeniu", nieobowiazkowe=True),
    PoleWejscia(nazwa="kierownik", etykieta="Składa kierownik jednostki albo wyznaczona osoba", nieobowiazkowe=True),
)

OPERACJE_ZRODLA_OBOWIAZKI: tuple[OperacjaZrodlaObowiazki, ...] = (
    Operacja(
        klucz="cit.zrodlo_obowiazki",
        nazwa="Obowiązki podatku u źródła",
        opis="Obowiązki roku: oświadczenie, zawiadomienie, IFT-2R i CIT-10Z, z terminami",
        skutek=Skutek.ODCZYT,
        polecenie=PokazObowiazki,
        wykonaj=usluga.pokaz_obowiazki,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok"),),
        wynik=WynikKarta(zdanie=_zdanie_obowiazkow),
    ),
    Operacja(
        klucz="cit.zrodlo_oswiadczenie_zapisz",
        nazwa="Zapisz oświadczenie płatnika",
        opis="Oświadczenie o przekroczeniu progu, art. 26 ust. 7a i 7c. Składa je kierownik, nie pełnomocnik",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszOswiadczenieZrodla,
        wykonaj=usluga.zapisz_oswiadczenie_zrodla,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(nazwa="zlozono", etykieta="Dzień złożenia"),
            PoleWejscia(nazwa="identyfikator", etykieta="Numer potwierdzenia", nieobowiazkowe=True),
            PoleWejscia(nazwa="skladajacy", etykieta="Imię i nazwisko kierownika albo wyznaczonej osoby"),
            PoleWejscia(nazwa="kierownik", etykieta="Składa kierownik jednostki albo wyznaczona osoba"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zlozenia),
        cofniecie="Cofnij złożenie operacją cofnięcia złożenia.",
    ),
    Operacja(
        klucz="cit.zrodlo_zlozono",
        nazwa="Odnotuj złożenie obowiązku podatku u źródła",
        opis="Zapisuje złożenie obowiązku wysłanego poza programem",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujObowiazek,
        wykonaj=usluga.odnotuj_obowiazek,
        pola=_POLA_OBOWIAZKU,
        wynik=WynikKarta(zdanie=_zdanie_zlozenia),
        cofniecie="Cofnij złożenie operacją cofnięcia złożenia.",
    ),
    Operacja(
        klucz="cit.zrodlo_zlozenie_cofnij",
        nazwa="Cofnij złożenie obowiązku podatku u źródła",
        opis="Cofa złożenie obowiązku; obowiązek znów czeka na złożenie",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZlozenieZrodla,
        wykonaj=usluga.cofnij_zlozenie_zrodla,
        pola=(
            PoleWejscia(nazwa="zlozenie_id", etykieta="Numer złożenia"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
    ),
    Operacja(
        klucz="cit.opinia_wniosek",
        nazwa="Złóż wniosek o opinię o stosowaniu preferencji",
        opis="Zapisuje wniosek i pokazuje opłatę oraz terminy opłaty i wydania opinii według przepisów",
        skutek=Skutek.ZAPIS,
        polecenie=DaneOpinii,
        wykonaj=usluga.wniosek_opinii,
        pola=(PoleWejscia(nazwa="dzien_wniosku", etykieta="Dzień wniosku"),),
        wynik=WynikKarta(zdanie=_zdanie_opinii),
    ),
    Operacja(
        klucz="cit.zwrot_zrodla_oblicz",
        nazwa="Oblicz zwrot podatku u źródła",
        opis="Zwrot to pobrany podatek ponad należny według umowy. Płatnik dostaje zwrot tylko z własnych środków",
        skutek=Skutek.ODCZYT,
        polecenie=DaneZwrotu,
        wykonaj=usluga.zwrot_zrodla_oblicz,
        pola=(
            PoleWejscia(nazwa="pobrany", etykieta="Pobrany podatek"),
            PoleWejscia(nazwa="podstawa", etykieta="Podstawa podatku"),
            PoleWejscia(nazwa="stawka_nalezna", etykieta="Stawka według umowy, ułamek"),
            PoleWejscia(nazwa="wnioskodawca", etykieta="Kto wnioskuje", nazwy=_NAZWY_WNIOSKODAWCY),
            PoleWejscia(nazwa="wlasne_srodki", etykieta="Płatnik zapłacił z własnych środków"),
            PoleWejscia(nazwa="dzien_wniosku", etykieta="Dzień wniosku"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zwrotu),
    ),
)
