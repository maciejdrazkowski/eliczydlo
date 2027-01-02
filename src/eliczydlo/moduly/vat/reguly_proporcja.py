"""Reguła proporcji VAT (art. 90 i art. 86 ust. 2g): liczy proporcję z danych, niczego nie zapisuje."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat.dane_proporcja import CelProporcji, DaneProporcji, RodzajProporcji
from eliczydlo.moduly.vat.podstawy import (
    OD,
    VAT_86_2E,
    VAT_86_2G,
    VAT_88_4,
    VAT_90_4,
    VAT_90_8,
    VAT_90_9,
    VAT_90_10_1,
    VAT_90_10_2,
)
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "vat.proporcja_szacunkowa_brak",
    "vat.proporcja_bez_obrotu",
    "vat.nieodliczony_nieznany",
    "vat.proporcja_poza_zakresem",
)


def _podstawa(rodzaj: RodzajProporcji) -> Podstawa:
    match rodzaj:
        case RodzajProporcji.SPRZEDAZ:
            return VAT_90_4
        case RodzajProporcji.DZIALALNOSC:
            return VAT_86_2G
        case _:
            raise ValueError(f"Rodzaj proporcji {rodzaj.name} nie ma podstawy zaokrąglenia.")


def _jednostka_miary(rodzaj: RodzajProporcji) -> Jednostka:
    # Sprzedaż liczy się w złotych. Miara działalności z art. 86 ust. 2c to liczba osób, godzin, obrót albo powierzchnia,
    # więc nie ma jednej jednostki; liczba bez jednostki przyjmuje zarówno kwoty z groszami, jak i ułamki.
    match rodzaj:
        case RodzajProporcji.SPRZEDAZ:
            return Jednostka.ZL
        case RodzajProporcji.DZIALALNOSC:
            return Jednostka.LICZBA
        case _:
            raise ValueError(f"Rodzaj proporcji {rodzaj.name} nie ma jednostki miary.")


def _podstawy_szacunku(d: DaneProporcji) -> tuple[Podstawa, ...]:
    # Szacunek sprzedaży to art. 90 ust. 8 i 9, a działalności art. 86 ust. 2e, bo tam jest szacunek dla rozpoczynających.
    if d.rodzaj is RodzajProporcji.SPRZEDAZ:
        return (VAT_90_8, VAT_90_9)
    return (VAT_86_2E,)


def _bez_obrotu(d: DaneProporcji, podstawa: Podstawa) -> Odmowa:
    # Przy wstępnej zerowy mianownik znaczy brak danych roku poprzedniego, więc można podać szacunek zamiast danych.
    if d.cel is CelProporcji.WSTEPNA:
        co_dalej = "Podaj dane z poprzedniego roku albo proporcję szacunkową."
    else:
        co_dalej = "Podaj dane, z których liczy się proporcję."
    return Odmowa(
        kod="vat.proporcja_bez_obrotu",
        komunikat="Mianownik proporcji wynosi zero.",
        co_dalej=co_dalej,
        pole="mianownik",
        przepisy=(podstawa,),
    )


def _szacunkowa_brak() -> Odmowa:
    return Odmowa(
        kod="vat.proporcja_szacunkowa_brak",
        komunikat="Obrót jest za mały, żeby policzyć proporcję.",
        co_dalej="Podaj proporcję szacunkową i zawiadom urząd.",
        pole="szacunkowa",
        przepisy=(VAT_90_8,),
    )


def _przepisy_uproszczenia(d: DaneProporcji, *przepisy: Podstawa) -> tuple[Podstawa, ...]:
    # Przy działalności uproszczenie z art. 90 ust. 10 idzie przez art. 86 ust. 2g: dopisujemy go do podstaw.
    if d.rodzaj is RodzajProporcji.DZIALALNOSC:
        return (*przepisy, VAT_86_2G)
    return przepisy


def _nieodliczony_nieznany(d: DaneProporcji) -> Odmowa:
    return Odmowa(
        kod="vat.nieodliczony_nieznany",
        komunikat="Nie podano podatku nieodliczonego w skali roku.",
        co_dalej="Policz go albo wyłącz uproszczenie.",
        pole="nieodliczony_rok",
        przepisy=_przepisy_uproszczenia(d, VAT_90_10_1),
    )


def _poza_zakresem(pole: str, komunikat: str, co_dalej: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        kod="vat.proporcja_poza_zakresem", komunikat=komunikat, co_dalej=co_dalej, pole=pole, przepisy=przepisy,
    )


def _sprawdz_zakres(d: DaneProporcji, podstawa: Podstawa) -> None:
    # Licznik jest częścią mianownika, więc proporcja nie przekracza 100 %, a miary i szacunek nie są ujemne.
    if d.licznik < 0:
        raise _poza_zakresem(
            "licznik", "Licznik proporcji nie może być ujemny.", "Popraw dane obrotu albo miary.", (podstawa,),
        )
    if d.mianownik < 0:
        raise _poza_zakresem(
            "mianownik", "Mianownik proporcji nie może być ujemny.", "Popraw dane obrotu albo miary.", (podstawa,),
        )
    if d.mianownik > 0 and d.licznik > d.mianownik:
        raise _poza_zakresem(
            "licznik",
            "Licznik jest większy od mianownika, a proporcja nie może przekroczyć 100 %.",
            "Sprawdź, czy licznik jest częścią mianownika.",
            (podstawa,),
        )
    if d.szacunkowa is not None and not 0 <= d.szacunkowa <= 1:
        raise _poza_zakresem(
            "szacunkowa",
            "Proporcja szacunkowa jest ułamkiem od 0 do 1, np. 0,75.",
            "Podaj ułamek, np. 0,75 dla 75 %.",
            _podstawy_szacunku(d),
        )


def _szacunek(r: Rachunek, d: DaneProporcji, mianownik: Kwota) -> bool:
    # Za zakończony rok liczy się zawsze z rzeczywistych danych, bo art. 91 ust. 1 nie odsyła do ust. 8 i 9.
    if d.cel is CelProporcji.ZAKONCZONY_ROK:
        return False
    if d.rodzaj is RodzajProporcji.SPRZEDAZ:
        prog = r.przepis("vat.proporcja_obrot")
        ponizej = r.porownaj(
            "obrot_ponizej_progu", "Obrót poniżej progu proporcji szacunkowej", mianownik, Relacja.MNIEJSZE, prog,
            (VAT_90_8,),
        )
        return d.niereprezentatywna or ponizej
    # Brak danych roku poprzedniego, czyli mianownik zero, to rozpoczęcie działalności, więc też szacunek.
    return d.niereprezentatywna or mianownik.wartosc == 0


def _udzial_szacunkowy(r: Rachunek, d: DaneProporcji, mianownik: Kwota, podstawa: Podstawa) -> Kwota:
    if d.szacunkowa is None:
        # Zerowy mianownik to brak obrotu, więc zgłasza się go przed brakiem proporcji szacunkowej.
        if mianownik.wartosc == 0:
            raise _bez_obrotu(d, podstawa)
        raise _szacunkowa_brak()
    return r.dana("iloraz", "Udział przed zaokrągleniem", d.szacunkowa, Jednostka.ULAMEK)


def _termin_zawiadomienia(r: Rachunek, d: DaneProporcji, pierwsze: date) -> None:
    termin = r.termin("vat.proporcja_zawiadomienie", pierwsze)
    dzien = termin.dzien
    # Zawiadomienie nie może być późniejsze niż dzień przesłania ewidencji, więc wygrywa wcześniejsza data.
    if d.przeslanie_jpk is not None and d.przeslanie_jpk < dzien:
        dzien = d.przeslanie_jpk
    r.ustal(
        "termin_zawiadomienia", "Termin zawiadomienia urzędu", dzien,
        "Wcześniejszy z terminu zawiadomienia i dnia przesłania ewidencji.", _podstawy_szacunku(d),
    )


def _uproszczenie(r: Rachunek, d: DaneProporcji, zaokraglona: Kwota) -> Obliczenie:
    # Porównanie idzie po zaokrągleniu, bo art. 90 ust. 10 mówi o proporcji określonej zgodnie z ust. 2 do 8.
    gorny = r.przepis("vat.proporcja_gorny")
    if r.porownaj(
        "ponad_gorny", "Proporcja przekracza 98 %", zaokraglona, Relacja.WIEKSZE, gorny,
        _przepisy_uproszczenia(d, VAT_90_10_1),
    ):
        if d.nieodliczony_rok is None:
            raise _nieodliczony_nieznany(d)
        nieodliczony = r.dana(
            "nieodliczony_rok", "Podatek nieodliczony w skali roku", d.nieodliczony_rok, Jednostka.ZL,
        )
        prog = r.przepis("vat.proporcja_kwota")
        if r.porownaj(
            "nieodliczony_ponizej_progu", "Podatek nieodliczony poniżej progu", nieodliczony, Relacja.MNIEJSZE, prog,
            _przepisy_uproszczenia(d, VAT_90_10_1),
        ):
            return r.wynik(r.dana("proporcja", "Proporcja", Decimal(1), Jednostka.ULAMEK))
    dolny = r.przepis("vat.proporcja_dolny")
    if r.porownaj(
        "nie_wiecej_dolnego", "Proporcja nie większa niż 2 %", zaokraglona, Relacja.NIE_WIEKSZE, dolny,
        _przepisy_uproszczenia(d, VAT_90_10_2),
    ):
        return r.wynik(
            r.zero(
                "proporcja", "Proporcja", "Proporcja nie przekracza 2 %, więc przyjmuje się 0 %.",
                _przepisy_uproszczenia(d, VAT_90_10_2), (zaokraglona,), Jednostka.ULAMEK,
            )
        )
    return r.wynik(
        r.suma(
            "proporcja", "Proporcja", zaokraglona, przepisy=_przepisy_uproszczenia(d, VAT_90_10_1),
            jednostka=Jednostka.ULAMEK,
        )
    )


def proporcja(r: Rachunek, d: DaneProporcji) -> Obliczenie:
    podstawa = _podstawa(d.rodzaj)
    _sprawdz_zakres(d, podstawa)
    licznik = r.dana("licznik", "Licznik proporcji", d.licznik, _jednostka_miary(d.rodzaj))
    mianownik = r.dana("mianownik", "Mianownik proporcji", d.mianownik, _jednostka_miary(d.rodzaj))
    szacunek = _szacunek(r, d, mianownik)
    if szacunek:
        udzial = _udzial_szacunkowy(r, d, mianownik, podstawa)
    else:
        if mianownik.wartosc == 0:
            raise _bez_obrotu(d, podstawa)
        udzial = r.iloraz("iloraz", "Udział przed zaokrągleniem", licznik, mianownik, (podstawa,))
    zaokraglona = r.zaokraglij(
        "proporcja_zaokraglona", "Proporcja zaokrąglona w górę", udzial, Zaokraglenie.PROCENT_W_GORE, (podstawa,),
    )
    # Decyzja o szacunku zależy od tych samych przepisów, czy wychodzi szacunek, czy nie, więc cytujemy je zawsze.
    r.ustal(
        "szacunek", "Użyto proporcji szacunkowej", szacunek,
        "Proporcja z danych podanych przez podatnika." if szacunek else "Proporcja z rzeczywistych obrotów.",
        _podstawy_szacunku(d),
    )
    if szacunek and d.pierwsze_zastosowanie is not None:
        _termin_zawiadomienia(r, d, d.pierwsze_zastosowanie)
    if d.uproszczenie:
        return _uproszczenie(r, d, zaokraglona)
    return r.wynik(r.suma("proporcja", "Proporcja", zaokraglona, przepisy=(podstawa,), jednostka=Jednostka.ULAMEK))


# Firma zwolniona z VAT nie ma proporcji do odliczenia, więc odmowa idzie z tabeli, zanim ruszy jakikolwiek rachunek.
WYBOR_PROPORCJA = Wybor(
    klucz="vat.proporcja",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=proporcja, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.tylko_czynny",
            komunikat="Ta czynność dotyczy tylko czynnego podatnika VAT.",
            co_dalej="Sprawdź status VAT firmy na ten dzień.",
            okno=Okno(OD, None),
            przepisy=(VAT_88_4,),
        ),
    ),
)

WYBORY: tuple[Wybor[DaneProporcji], ...] = (WYBOR_PROPORCJA,)
