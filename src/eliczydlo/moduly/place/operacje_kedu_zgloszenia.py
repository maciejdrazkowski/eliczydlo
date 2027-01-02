"""Operacje zgłoszeń KEDU: plik ZUA, ZZA albo ZWUA z umowy i zapis danych osoby potrzebnych do ZUS."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Never

from eliczydlo.moduly.place import usluga_zgloszenia as usluga
from eliczydlo.moduly.place.dane_kedu_zgloszenia import (
    AdresZgloszenia,
    Inicjatywa,
    PrzyczynaWyrejestrowania,
    PrzygotujZgloszenie,
    RodzajZgloszenia,
    UstanieStosunkuPracy,
    ZapiszDaneDoZus,
)
from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta, WynikPlik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik

_ETYKIETY_RODZAJU = {
    RodzajZgloszenia.ZUA: "ZUA, zgłoszenie do ubezpieczeń",
    RodzajZgloszenia.ZZA: "ZZA, zgłoszenie zmiany danych",
    RodzajZgloszenia.ZWUA: "ZWUA, wyrejestrowanie",
}
_ETYKIETY_PRZYCZYNY = {
    PrzyczynaWyrejestrowania.USTANIE_TYTULU: "ustanie tytułu do ubezpieczeń",
    PrzyczynaWyrejestrowania.ZGON: "zgon osoby ubezpieczonej",
    PrzyczynaWyrejestrowania.INNA: "inna przyczyna wyrejestrowania",
    PrzyczynaWyrejestrowania.ZAWIESZENIE_DZIALALNOSCI: "zawieszenie działalności gospodarczej",
    PrzyczynaWyrejestrowania.ZAWIESZENIE_MARYNARZA: "zawieszenie statusu marynarza",
    PrzyczynaWyrejestrowania.PRZEJSCIE_ZAKLADU: "wyrejestrowanie pracownika przy przejściu zakładu",
}
_ETYKIETY_INICJATYWY = {Inicjatywa.PRACOWNIK: "pracownik", Inicjatywa.PRACODAWCA: "pracodawca"}


@dataclass(frozen=True, slots=True)
class FormaPrzygotuj:
    """Płaski formularz zgłoszenia: ustanie stosunku pracy ma pola osobno, bo formularz nie zagnieżdża dataklas."""

    umowa_id: int
    rodzaj: RodzajZgloszenia
    przyczyna: PrzyczynaWyrejestrowania | None
    ustanie_ostatni_dzien: date | None
    ustanie_kod_trybu: str | None
    ustanie_kod_podstawy: str | None
    ustanie_podstawa_opis: str | None
    ustanie_inicjatywa: Inicjatywa | None


@dataclass(frozen=True, slots=True)
class FormaZapisuDanychZus:
    """Płaski formularz danych ZUS osoby; adresy mają pola osobno z tego samego powodu co ustanie."""

    osoba_id: int
    nazwisko_rodowe: str
    obywatelstwo: str
    kod_zawodu: str
    kod_nfz: str
    zameldowanie_kod_pocztowy: str
    zameldowanie_miejscowosc: str
    zameldowanie_gmina: str | None
    zameldowanie_ulica: str | None
    zameldowanie_numer_domu: str
    zameldowanie_numer_lokalu: str | None
    zameldowanie_telefon: str | None
    korespondencja_kod_pocztowy: str | None
    korespondencja_miejscowosc: str | None
    korespondencja_ulica: str | None
    korespondencja_numer_domu: str | None
    korespondencja_numer_lokalu: str | None
    korespondencja_telefon: str | None


def _wybory_osob(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple((str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None))


def _ustanie(f: FormaPrzygotuj) -> UstanieStosunkuPracy | None:
    pola = (f.ustanie_ostatni_dzien, f.ustanie_kod_trybu, f.ustanie_kod_podstawy, f.ustanie_inicjatywa)
    if all(pole is None for pole in pola):
        # Brak danych końca umowy sprawdza usługa, bo zależy od tego, czy to pracownik.
        return None
    if (
        f.ustanie_ostatni_dzien is None
        or f.ustanie_kod_trybu is None
        or f.ustanie_kod_podstawy is None
        or f.ustanie_inicjatywa is None
    ):
        raise _brak_ustania()
    return UstanieStosunkuPracy(
        ostatni_dzien=f.ustanie_ostatni_dzien,
        kod_trybu=f.ustanie_kod_trybu,
        kod_podstawy=f.ustanie_kod_podstawy,
        podstawa_opis=f.ustanie_podstawa_opis,
        inicjatywa=f.ustanie_inicjatywa,
    )


def _brak_ustania() -> Odmowa:
    return Odmowa(
        "place.zgloszenie_brak_ustania",
        "Wyrejestrowanie pracownika wymaga danych o końcu umowy.",
        "Wpisz tryb, podstawę i kto zakończył umowę.",
        pole="ustanie",
    )


def _przygotuj(k: Kontekst, f: FormaPrzygotuj) -> Plik:
    tresc = usluga.przygotuj_zgloszenie(
        k,
        PrzygotujZgloszenie(
            umowa_id=f.umowa_id,
            rodzaj=f.rodzaj,
            przyczyna=f.przyczyna,
            ustanie=_ustanie(f),
        ),
    )
    zdarzenie = usluga.zdarzenie_zgloszenia(k, f.umowa_id, f.rodzaj)
    return Plik(
        nazwa=f"{f.rodzaj.value}-{f.umowa_id}-{zdarzenie.isoformat()}.xml",
        typ_mime="application/xml",
        tresc=tresc,
    )


def _adres_korespondencji(f: FormaZapisuDanychZus) -> AdresZgloszenia | None:
    # Adres korespondencyjny jest opcjonalny, ale gdy zaczęto go wpisywać, kod, miejscowość i dom są wymagane.
    if f.korespondencja_kod_pocztowy is None:
        return None
    if f.korespondencja_miejscowosc is None:
        raise _brak_adresu("korespondencja_miejscowosc")
    if f.korespondencja_numer_domu is None:
        raise _brak_adresu("korespondencja_numer_domu")
    return AdresZgloszenia(
        kod_pocztowy=f.korespondencja_kod_pocztowy,
        miejscowosc=f.korespondencja_miejscowosc,
        gmina=None,
        ulica=f.korespondencja_ulica,
        numer_domu=f.korespondencja_numer_domu,
        numer_lokalu=f.korespondencja_numer_lokalu,
        telefon=f.korespondencja_telefon,
    )


def _brak_adresu(pole: str) -> Odmowa:
    return Odmowa(
        "place.zgloszenie_brak_danych",
        f"W karcie osoby brakuje: {pole}.",
        "Uzupełnij dane osoby do ZUS.",
        pole=pole,
    )


def _zapisz_dane(k: Kontekst, f: FormaZapisuDanychZus) -> int:
    zameldowanie = AdresZgloszenia(
        kod_pocztowy=f.zameldowanie_kod_pocztowy,
        miejscowosc=f.zameldowanie_miejscowosc,
        gmina=f.zameldowanie_gmina,
        ulica=f.zameldowanie_ulica,
        numer_domu=f.zameldowanie_numer_domu,
        numer_lokalu=f.zameldowanie_numer_lokalu,
        telefon=f.zameldowanie_telefon,
    )
    return usluga.zapisz_dane_do_zus(
        k,
        ZapiszDaneDoZus(
            osoba_id=f.osoba_id,
            nazwisko_rodowe=f.nazwisko_rodowe,
            obywatelstwo=f.obywatelstwo,
            kod_zawodu=f.kod_zawodu,
            kod_nfz=f.kod_nfz,
            zameldowanie=zameldowanie,
            korespondencja=_adres_korespondencji(f),
        ),
    )


def _zdanie_zapisu(osoba_id: int) -> str:
    return "Zapisano dane osoby do ZUS."


type OperacjaKedu = Operacja[FormaPrzygotuj, Plik, Never, Never] | Operacja[FormaZapisuDanychZus, int, Never, Never]

OPERACJE_KEDU_ZGLOSZENIA: tuple[OperacjaKedu, ...] = (
    Operacja(
        klucz="place.przygotuj_zgloszenie",
        nazwa="Plik zgłoszenia ZUA, ZZA albo ZWUA z umowy",
        opis="Składa plik zgłoszenia dla umowy płacowej. Program pliku nie wysyła i nie odnotowuje złożenia.",
        skutek=Skutek.ODCZYT,
        polecenie=FormaPrzygotuj,
        wykonaj=_przygotuj,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj", nazwy=tuple(_ETYKIETY_RODZAJU.items())),
            PoleWejscia(
                nazwa="przyczyna",
                etykieta="Przyczyna wyrejestrowania",
                nazwy=tuple(_ETYKIETY_PRZYCZYNY.items()),
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="ustanie_ostatni_dzien",
                etykieta="Ostatni dzień umowy pracownika",
                podpowiedz="Tylko dla ZWUA pracownika przy przyczynie 100 albo 500.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="ustanie_kod_trybu", etykieta="Kod trybu ustania, np. 22R", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="ustanie_kod_podstawy",
                etykieta="Kod podstawy prawnej, 400 do 463 albo 550",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="ustanie_podstawa_opis",
                etykieta="Przepis przy kodzie 550",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="ustanie_inicjatywa",
                etykieta="Kto zaproponował zakończenie",
                nazwy=tuple(_ETYKIETY_INICJATYWY.items()),
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikPlik(limit_bajtow=1_000_000),
    ),
    Operacja(
        klucz="place.osoba_dane_zus",
        nazwa="Dane osoby do ZUS",
        opis="Zapisuje zawód, kod NFZ, obywatelstwo, nazwisko rodowe, zameldowanie i korespondencję wskazanej osoby.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaZapisuDanychZus,
        wykonaj=_zapisz_dane,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="nazwisko_rodowe", etykieta="Nazwisko rodowe"),
            PoleWejscia(nazwa="obywatelstwo", etykieta="Obywatelstwo"),
            PoleWejscia(nazwa="kod_zawodu", etykieta="Kod zawodu wykonywanego"),
            PoleWejscia(nazwa="kod_nfz", etykieta="Kod oddziału NFZ"),
            PoleWejscia(nazwa="zameldowanie_kod_pocztowy", etykieta="Zameldowanie: kod pocztowy"),
            PoleWejscia(nazwa="zameldowanie_miejscowosc", etykieta="Zameldowanie: miejscowość"),
            PoleWejscia(nazwa="zameldowanie_gmina", etykieta="Zameldowanie: gmina", nieobowiazkowe=True),
            PoleWejscia(nazwa="zameldowanie_ulica", etykieta="Zameldowanie: ulica", nieobowiazkowe=True),
            PoleWejscia(nazwa="zameldowanie_numer_domu", etykieta="Zameldowanie: numer domu"),
            PoleWejscia(nazwa="zameldowanie_numer_lokalu", etykieta="Zameldowanie: numer lokalu", nieobowiazkowe=True),
            PoleWejscia(nazwa="zameldowanie_telefon", etykieta="Zameldowanie: telefon", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="korespondencja_kod_pocztowy",
                etykieta="Korespondencja: kod pocztowy",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="korespondencja_miejscowosc",
                etykieta="Korespondencja: miejscowość",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="korespondencja_ulica", etykieta="Korespondencja: ulica", nieobowiazkowe=True),
            PoleWejscia(nazwa="korespondencja_numer_domu", etykieta="Korespondencja: numer domu", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="korespondencja_numer_lokalu",
                etykieta="Korespondencja: numer lokalu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="korespondencja_telefon", etykieta="Korespondencja: telefon", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz poprzednie dane osoby, które były w karcie przed zmianą.",
    ),
)
