"""Operacje umów i polis: dodanie ze skanem, zmiana, zamknięcie, wycofanie, lista i przypomnienie.

Żadnych reguł i SQL. Operacje tylko wołają usługę.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_umowy
from eliczydlo.moduly.rdzen.dane_umowy import (
    DodajUmowe,
    ListaUmow,
    OtworzUmowe,
    PokazUmowy,
    PrzywrocUmowe,
    RodzajUmowy,
    Umowa,
    UstawOstrzezenieUmow,
    WycofajUmowe,
    ZamknijUmowe,
    ZmienUmowe,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_RODZAJU: tuple[tuple[RodzajUmowy, str], ...] = (
    (RodzajUmowy.UMOWA, "Umowa"),
    (RodzajUmowy.POLISA, "Polisa"),
)
_PODPOWIEDZ_NAZWY = "Umowy o pracę i zlecenia prowadzi płace."
_ROZSZERZENIA_SKANU: tuple[str, ...] = (".pdf", ".jpg", ".jpeg", ".png", ".xml")
_LIMIT_SKANU_BAJTOW = 20_000_000


def _zdanie_dodania(_id: int) -> str:
    return "Umowa została zapisana."


def _zdanie_zapisu(_nic: None) -> str:
    return "Zmiany w umowie zostały zapisane."


def _zdanie_ostrzezenia(_nic: None) -> str:
    return "Przypomnienie o końcu umów zostało zapisane."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaUmow = (
    Operacja[PokazUmowy, ListaUmow, Umowa, Never]
    | Operacja[DodajUmowe, int, Never, Never]
    | Operacja[ZmienUmowe, None, Never, Never]
    | Operacja[ZamknijUmowe, None, Never, Never]
    | Operacja[OtworzUmowe, None, Never, Never]
    | Operacja[WycofajUmowe, None, Never, Never]
    | Operacja[PrzywrocUmowe, None, Never, Never]
    | Operacja[UstawOstrzezenieUmow, None, Never, Never]
)

OPERACJE_UMOW: tuple[OperacjaUmow, ...] = (
    Operacja(
        klucz="rdzen.umowy",
        nazwa="Umowy i polisy",
        opis="Umowy i polisy, które nie są wycofane. Zamknięte pokazuje się na żądanie.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazUmowy,
        wykonaj=usluga_umowy.lista_umow,
        pola=(PoleWejscia("z_zamknietymi", "Pokaż zamknięte", "Tak: pokaż też zamknięte umowy."),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("nazwa", "Nazwa"),
                KolumnaWyniku("rodzaj", "Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku("kontrahent", "Kontrahent"),
                KolumnaWyniku("data_wygasniecia", "Wygasa", brak="Bezterminowa"),
                KolumnaWyniku("zamknieta_dnia", "Zamknięta", brak="Nie"),
                KolumnaWyniku("obowiazuje", "Obowiązuje"),
            ),
            pusto="Nie ma umów ani polis do pokazania.",
        ),
    ),
    Operacja(
        klucz="rdzen.umowa_dodaj",
        nazwa="Dodaj umowę albo polisę",
        opis=(
            "Zapisuje umowę albo polisę z datą końca albo jako bezterminową. "
            "Skan idzie do dokumentów i przypina się do umowy."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=DodajUmowe,
        wykonaj=usluga_umowy.dodaj_umowe,
        pola=(
            PoleWejscia("rodzaj", "Rodzaj", nazwy=_NAZWY_RODZAJU),
            PoleWejscia("nazwa", "Nazwa", _PODPOWIEDZ_NAZWY),
            PoleWejscia("kontrahent", "Kontrahent", nieobowiazkowe=True),
            PoleWejscia("numer", "Numer", nieobowiazkowe=True),
            PoleWejscia(
                "data_wygasniecia",
                "Data końca",
                "Dzień, w którym umowa wygasa. Przy umowie bezterminowej zostaw puste.",
                nieobowiazkowe=True,
            ),
            PoleWejscia("bezterminowa", "Bezterminowa", "Tak: umowa nie ma końca. Nie wpisuj wtedy daty."),
            PoleWejscia("uwagi", "Uwagi", nieobowiazkowe=True),
            PoleWejscia(
                "skan",
                "Skan",
                "PDF, JPG, PNG albo XML, najwyżej 20 MB.",
                nieobowiazkowe=True,
                limit_bajtow=_LIMIT_SKANU_BAJTOW,
                rozszerzenia=_ROZSZERZENIA_SKANU,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dodania),
        cofniecie="Wycofaj umowę na liście.",
    ),
    Operacja(
        klucz="rdzen.umowa_zmien",
        nazwa="Zmień umowę",
        opis=(
            "Zmienia dane umowy. Skanu nie rusza, bo skan zmienia się w dokumentach. "
            "Zamkniętej umowy nie zmienia się bez otwarcia."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZmienUmowe,
        wykonaj=usluga_umowy.zmien_umowe,
        pola=(
            PoleWejscia("id", "Numer umowy"),
            PoleWejscia("nazwa", "Nazwa", _PODPOWIEDZ_NAZWY),
            PoleWejscia("kontrahent", "Kontrahent", nieobowiazkowe=True),
            PoleWejscia("numer", "Numer", nieobowiazkowe=True),
            PoleWejscia(
                "data_wygasniecia",
                "Data końca",
                "Dzień, w którym umowa wygasa. Przy umowie bezterminowej zostaw puste.",
                nieobowiazkowe=True,
            ),
            PoleWejscia("bezterminowa", "Bezterminowa", "Tak: umowa nie ma końca. Nie wpisuj wtedy daty."),
            PoleWejscia("uwagi", "Uwagi", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz poprzednie dane.",
    ),
    Operacja(
        klucz="rdzen.umowa_zamknij",
        nazwa="Zamknij umowę",
        opis="Umowa jest odnowiona, wypowiedziana albo zakończona. Program przestaje o niej przypominać.",
        skutek=Skutek.ZAPIS,
        polecenie=ZamknijUmowe,
        wykonaj=usluga_umowy.zamknij_umowe,
        pola=(
            PoleWejscia("id", "Numer umowy"),
            PoleWejscia("dzien", "Dzień zamknięcia", "Dzień odnowienia, wypowiedzenia albo zakończenia."),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Otwórz umowę na liście.",
    ),
    Operacja(
        klucz="rdzen.umowa_otworz",
        nazwa="Otwórz umowę",
        opis="Otwiera zamkniętą umowę. Znów pokazuje się w przypomnieniach i daje się ją zmienić.",
        skutek=Skutek.ZAPIS,
        polecenie=OtworzUmowe,
        wykonaj=usluga_umowy.otworz_umowe,
        pola=(PoleWejscia("id", "Numer umowy"),),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zamknij umowę.",
    ),
    Operacja(
        klucz="rdzen.umowa_wycofaj",
        nazwa="Wycofaj umowę",
        opis=(
            "Wycofuje umowę wpisaną omyłkowo. Jej skan zostaje w dokumentach bez wpisu. "
            "Powód zapisuje się w dzienniku."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=WycofajUmowe,
        wykonaj=usluga_umowy.wycofaj_umowe,
        pola=(
            PoleWejscia("id", "Numer umowy"),
            PoleWejscia("powod", "Powód wycofania", "Np. wpisano zły termin."),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Przywróć umowę.",
    ),
    Operacja(
        klucz="rdzen.umowa_przywroc",
        nazwa="Przywróć umowę",
        opis="Przywraca wycofaną umowę. Wraca bez skanu, który odpięto przy wycofaniu.",
        skutek=Skutek.ZAPIS,
        polecenie=PrzywrocUmowe,
        wykonaj=usluga_umowy.przywroc_umowe,
        pola=(PoleWejscia("id", "Numer umowy"),),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wycofaj umowę.",
    ),
    Operacja(
        klucz="rdzen.umowy_ostrzezenie",
        nazwa="Przypomnienie o końcu umów",
        opis="Ile dni przed końcem program przypomina o umowie. Zmiana obowiązuje od dzisiaj.",
        skutek=Skutek.ZAPIS,
        polecenie=UstawOstrzezenieUmow,
        wykonaj=usluga_umowy.ustaw_ostrzezenie_umow,
        pola=(
            PoleWejscia("dni", "Dni przed końcem", "Ile dni wcześniej przypomnieć. Co najmniej jeden."),
        ),
        wynik=WynikKarta(zdanie=_zdanie_ostrzezenia),
        cofniecie="Ustaw poprzednią liczbę dni.",
    ),
)
