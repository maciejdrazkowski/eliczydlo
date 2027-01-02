"""Reguły wyceny spisu z natury: cena pozycji, wskaźnik kosztów ubocznych i wartość spisu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.kpir.dane_wycena import DaneWartosciSpisu, DaneWskaznika, DaneWycenyPozycji, RodzajSkladnika
from eliczydlo.moduly.kpir.podstawy import OBJ_21, R_21_2, R_21_3, R_22_1, R_22_2, R_22_3, R_22_4, R_22_5, R_22_8
from eliczydlo.moduly.kpir.reguly_wspolne import KPIR, wylaczenia
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Wiersz, Wybor

OD_WYCENY = date(2026, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "kpir.brak_ceny",
    "kpir.brak_zakupow",
    "kpir.cena_zbedna",
    "kpir.pomniejszenie_ponad_spis",
)


def _dana(
    r: Rachunek, pole: str, nazwa: str, wartosc: Decimal | None, jednostka: Jednostka = Jednostka.ZL,
) -> Kwota:
    # Brak wymaganej danej to odmowa, a nie zero: zero wyceniłoby pozycję, której nie znamy.
    if wartosc is None:
        raise Odmowa(
            "kpir.brak_ceny",
            f"Tej pozycji nie da się wycenić, bo brakuje danej: {nazwa}.",
            "Uzupełnij pozycję spisu.",
            pole=pole,
        )
    return r.dana(pole, nazwa, wartosc, jednostka)


def _wlasciciel(wlasciciel: str | None) -> str:
    if wlasciciel is None:
        raise Odmowa(
            "kpir.brak_ceny",
            "Tej pozycji nie da się wycenić, bo brakuje danej: właściciel towaru.",
            "Uzupełnij pozycję spisu.",
            pole="wlasciciel",
        )
    return wlasciciel


def _podstawa_rodzaju(rodzaj: RodzajSkladnika) -> Podstawa:
    match rodzaj:
        case RodzajSkladnika.TOWAR | RodzajSkladnika.MATERIAL | RodzajSkladnika.WYROB | RodzajSkladnika.ODPAD:
            return R_22_1
        case RodzajSkladnika.PRODUKCJA_USLUG:
            return R_22_3
        case RodzajSkladnika.WARTOSC_DEWIZOWA:
            return R_22_2
        case RodzajSkladnika.ZWIERZE:
            return R_22_4
        case RodzajSkladnika.OBCY:
            raise ValueError("Towar obcy nie ma podstawy wyceny, bo się go nie wycenia: błąd programu.")
        case _:
            assert_never(rodzaj)


def _cena_nabycia(r: Rachunek, cena: Kwota, wskaznik: Decimal) -> Kwota:
    wskaznik_kwota = r.dana("wskaznik_ubocznych", "Wskaźnik kosztów ubocznych", wskaznik, Jednostka.ULAMEK)
    doplata = r.iloczyn("doplata", "Koszty uboczne na jednostkę", cena, wskaznik_kwota, przepisy=(OBJ_21,))
    surowa = r.suma("cena_nabycia_dokladna", "Cena nabycia przed zaokrągleniem", cena, doplata, przepisy=(OBJ_21,))
    # Od połowy grosza w górę: przepis wymaga groszy, ale nie mówi, w którą stronę zaokrąglać.
    return r.zaokraglij("cena_nabycia", "Cena nabycia", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (R_21_2,))


def _obniz(r: Rachunek, biezaca: Decimal, cena: Kwota, przepisy: tuple[Podstawa, ...]) -> Kwota:
    rynkowa = r.dana("cena_biezaca", "Cena bieżąca", biezaca, Jednostka.ZL)
    przyjeta = r.mniejsza("cena_przyjeta", "Cena przyjęta", cena, rynkowa, przepisy=przepisy)
    r.porownaj(
        "wycena_obnizona", "Trzeba pokazać cenę zakupu albo koszt wytworzenia",
        przyjeta, Relacja.MNIEJSZE, cena, przepisy,
    )
    return przyjeta


def wycena_pozycji(r: Rachunek, d: DaneWycenyPozycji) -> Obliczenie:
    match d.rodzaj:
        case RodzajSkladnika.OBCY:
            wlasciciel = _wlasciciel(d.wlasciciel)
            r.ustal("wlasciciel", "Właściciel towaru", wlasciciel, "towar obcy", (R_21_3,))
            return r.wynik(r.zero("wartosc", "Wartość pozycji", "towaru obcego się nie wycenia", (R_21_3,)))
        case RodzajSkladnika.TOWAR | RodzajSkladnika.MATERIAL:
            cena = _dana(r, "cena_pierwotna", "cena zakupu", d.cena_pierwotna)
            if d.wskaznik_ubocznych is not None:
                cena = _cena_nabycia(r, cena, d.wskaznik_ubocznych)
            if d.cena_biezaca is not None:
                cena = _obniz(r, d.cena_biezaca, cena, (R_22_1,))
        case RodzajSkladnika.WYROB:
            cena = _dana(r, "cena_pierwotna", "koszt wytworzenia", d.cena_pierwotna)
            if d.cena_biezaca is not None:
                cena = _obniz(r, d.cena_biezaca, cena, (R_22_8,))
        case RodzajSkladnika.ODPAD:
            cena = _dana(r, "cena_biezaca", "oszacowanie wartości odpadu", d.cena_biezaca)
        case RodzajSkladnika.PRODUKCJA_USLUG:
            if d.cena_biezaca is not None:
                raise Odmowa(
                    "kpir.cena_zbedna",
                    "Usług w toku nie wycenia się po cenie bieżącej.",
                    "Usuń tę cenę.",
                    pole="cena_biezaca",
                    przepisy=(R_22_3,),
                )
            koszt = _dana(r, "cena_pierwotna", "koszt wytworzenia", d.cena_pierwotna)
            materialy = _dana(r, "materialy_bezposrednie", "materiały bezpośrednie", d.materialy_bezposrednie)
            # Koszt materiałów bezpośrednich jest dolną granicą wyceny produkcji niezakończonej.
            cena = r.wieksza("cena_przyjeta", "Cena przyjęta", koszt, materialy, przepisy=(R_22_3,))
        case RodzajSkladnika.WARTOSC_DEWIZOWA:
            cena = _dana(r, "cena_pierwotna", "cena zakupu waluty", d.cena_pierwotna, Jednostka.ZL_ZA_WALUTE)
            if d.koniec_roku:
                kurs = _dana(r, "kurs_sredni", "kurs średni NBP", d.kurs_sredni, Jednostka.ZL_ZA_WALUTE)
                cena = r.mniejsza("cena_przyjeta", "Cena przyjęta", cena, kurs, przepisy=(R_22_2,))
        case RodzajSkladnika.ZWIERZE:
            cena = _dana(r, "cena_biezaca", "cena rynkowa zwierzęcia", d.cena_biezaca)
        case _:
            assert_never(d.rodzaj)
    podstawa = _podstawa_rodzaju(d.rodzaj)
    if d.rodzaj is RodzajSkladnika.WARTOSC_DEWIZOWA:
        # Cena waluty jest w złotych za jednostkę, więc mnoży się ją przez liczbę jednostek kursem, nie iloczynem.
        ilosc = r.dana("ilosc", "Liczba jednostek waluty", d.ilosc, Jednostka.WALUTA)
        surowa = r.przelicz("wartosc_dokladna", "Wartość przed zaokrągleniem", ilosc, cena, (podstawa,))
    else:
        ilosc = r.dana("ilosc", "Ilość", d.ilosc, Jednostka.SZTUKI)
        surowa = r.iloczyn("wartosc_dokladna", "Wartość przed zaokrągleniem", cena, ilosc, przepisy=(podstawa,))
    return r.wynik(r.zaokraglij("wartosc", "Wartość pozycji", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (R_21_2,)))


def wskaznik_ubocznych(r: Rachunek, d: DaneWskaznika) -> Obliczenie:
    if d.zakup_towarow <= 0:
        raise Odmowa(
            "kpir.brak_zakupow",
            "Nie ma zakupów towarów, więc wskaźnika kosztów ubocznych nie da się policzyć.",
            "Wyceń spis po cenach zakupu.",
            pole="zakup_towarow",
            przepisy=(OBJ_21,),
        )
    zakup = r.dana("zakup_towarow", "Zakup towarów i materiałów", d.zakup_towarow, Jednostka.ZL)
    koszty = r.dana("koszty_uboczne", "Koszty uboczne zakupu", d.koszty_uboczne, Jednostka.ZL)
    # Wskaźnika nie zaokrągla się, bo zaokrąglenie przesunęłoby cenę nabycia każdej pozycji.
    return r.wynik(r.iloraz("wskaznik", "Wskaźnik kosztów ubocznych", koszty, zakup, (OBJ_21,)))


def wartosc_spisu(r: Rachunek, d: DaneWartosciSpisu) -> Obliczenie:
    pozycje = tuple(
        r.dana(f"pozycja.{i}", f"Pozycja {i + 1}", wartosc, Jednostka.ZL) for i, wartosc in enumerate(d.wartosci)
    )
    suma = r.suma("suma_pozycji", "Suma pozycji", *pozycje, przepisy=(R_21_2,))
    pomniejszenie = r.dana("pomniejszenie_22p", "Pomniejszenie z art. 22p", d.pomniejszenie_22p, Jednostka.ZL)
    niezaplacone = r.dana(
        "pomniejszenie_niezaplacone", "Koszty niezapłaconych zakupów", d.pomniejszenie_niezaplacone, Jednostka.ZL,
    )
    wartosc = r.roznica("wartosc_spisu", "Wartość spisu", suma, pomniejszenie, niezaplacone, przepisy=(R_22_5,))
    if wartosc.wartosc < 0:
        raise Odmowa(
            "kpir.pomniejszenie_ponad_spis",
            "Pomniejszenia są większe niż wartość spisu.",
            "Wpisz tylko część, która dotyczy towarów z tego spisu.",
            pole="pomniejszenie_22p",
            przepisy=(R_22_5,),
        )
    return r.wynik(wartosc)


WYBOR_WYCENY_POZYCJI = Wybor[DaneWycenyPozycji](
    klucz="kpir.wycena_pozycji",
    od=OD_WYCENY,
    wiersze=(Wiersz(gdy=KPIR, regula=wycena_pozycji, okno=Okno(OD_WYCENY, None)), *wylaczenia(OD_WYCENY)),
)

WYBOR_WSKAZNIKA_UBOCZNYCH = Wybor[DaneWskaznika](
    klucz="kpir.wskaznik_ubocznych",
    od=OD_WYCENY,
    wiersze=(Wiersz(gdy=KPIR, regula=wskaznik_ubocznych, okno=Okno(OD_WYCENY, None)), *wylaczenia(OD_WYCENY)),
)

WYBOR_WARTOSCI_SPISU = Wybor[DaneWartosciSpisu](
    klucz="kpir.wartosc_spisu",
    od=OD_WYCENY,
    wiersze=(Wiersz(gdy=KPIR, regula=wartosc_spisu, okno=Okno(OD_WYCENY, None)), *wylaczenia(OD_WYCENY)),
)
