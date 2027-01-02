"""Reguły uchwał wspólników spółki z o.o.: odmowy przed głosami, tryby pisemne, większość z przepisu i z umowy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.rdzen.dane_uchwaly import DaneUchwaly, FormaProtokolu, RodzajUchwaly, TrybUchwaly, ZapiszUchwale
from eliczydlo.moduly.rdzen.podstawy import (
    BRAK_ZOO,
    KSH_227_2,
    KSH_231_6,
    KSH_233,
    KSH_240_1_1,
    KSH_240_1_2,
    KSH_244,
    KSH_245,
    KSH_246_1,
    KSH_246_2,
    KSH_246_3,
    KSH_248_1,
    KSH_248_3,
    KSH_257_1,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu KSH: DU/2000/1037 t.j. 2024 poz. 18, od 5.12.2023.
OD = date(2023, 12, 5)

_TYLKO_ZOO = Gdy(forma=(Forma.SPOLKA_ZOO,))

_BRAK_ZOO = Brak(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    stan=Stan.NIE_DOTYCZY,
    kod=BRAK_ZOO[0],
    komunikat=BRAK_ZOO[1],
    co_dalej=BRAK_ZOO[2],
    okno=Okno(OD, None),
)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.uchwala_glos_wylaczony",
    "rdzen.uchwala_glos_ujemny",
    "rdzen.uchwala_wiekszosc_umowy_zero",
    "rdzen.uchwala_rok_nie_zawieszony",
    "rdzen.uchwala_ksiegi_zamkniete",
    "rdzen.uchwala_bez_kwoty",
    "rdzen.uchwala_brak_odpowiedzi",
    "rdzen.uchwala_brak_zgody_na_tryb",
    "rdzen.uchwala_bez_wzorca",
    "rdzen.uchwala_bez_glosow",
    "rdzen.uchwala_wiekszosc_umowy",
    "rdzen.uchwala_bez_bilansu",
)

# Uchwały, których większość to zmiana umowy: art. 246 § 1 KSH, dwie trzecie głosów.
_RODZAJE_ZMIANY_UMOWY = (
    RodzajUchwaly.ZMIANA_UMOWY,
    RodzajUchwaly.OBNIZENIE_KAPITALU,
    RodzajUchwaly.ROZWIAZANIE_SPOLKI,
    RodzajUchwaly.ZBYCIE_PRZEDSIEBIORSTWA,
)

# Uchwały, które dotyczą roku obrotowego i bez dnia bilansu nie mają do czego się odnieść. Ta sama lista jest w CHECK migracji.
_RODZAJE_Z_BILANSEM = (
    RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA,
    RodzajUchwaly.ABSOLUTORIUM,
    RodzajUchwaly.PODZIAL_ZYSKU,
    RodzajUchwaly.POKRYCIE_STRATY,
    RodzajUchwaly.BEZ_ZGROMADZENIA_ZAWIESZENIE,
)


def uchwala(r: Rachunek, d: DaneUchwaly) -> Obliczenie:
    u = d.uchwala
    _sprawdz_przed_glosami(d)
    if u.tryb is TrybUchwaly.PISEMNA_ZGODA:
        # Zgoda wszystkich na piśmie zastępuje uchwałę, więc nie ma głosów ani wpisu do księgi.
        _ustal_podjeta(r, u.wszyscy_zgodzili is True, (KSH_227_2,))
        return r.wynik()
    if u.tryb is TrybUchwaly.GLOSOWANIE_PISEMNE and u.wszyscy_zgodzili is not True:
        raise Odmowa(
            "rdzen.uchwala_brak_zgody_na_tryb",
            "Na głosowanie pisemne muszą się zgodzić wszyscy wspólnicy na piśmie.",
            "Zbierz zgody albo zwołaj zgromadzenie.",
            pole="wszyscy_zgodzili",
        )
    if u.tryb is TrybUchwaly.WZORZEC_S24:
        if not d.umowa_z_wzorca:
            raise Odmowa(
                "rdzen.uchwala_bez_wzorca",
                "Wzorca uchwały może użyć tylko spółka z umową zawartą w S24.",
                "Wybierz inny tryb.",
                pole="tryb",
                przepisy=(KSH_240_1_1,),
            )
        if u.wszyscy_glosowali is not True:
            # Wzorzec bez głosowania wszystkich nie zapada, a głosów nie liczy się wcale.
            _ustal_podjeta(r, False, (KSH_240_1_2,))
            _ustal_ksiege(r, u)
            return r.wynik()
    za = r.dana("glosy_za", "Głosy za", Decimal(_liczba(u.glosy_za)), Jednostka.SZTUKI)
    przeciw = r.dana("glosy_przeciw", "Głosy przeciw", Decimal(_liczba(u.glosy_przeciw)), Jednostka.SZTUKI)
    wstrzymane = r.dana(
        "glosy_wstrzymane", "Głosy wstrzymane", Decimal(_liczba(u.glosy_wstrzymane)), Jednostka.SZTUKI
    )
    oddane = r.suma("oddane", "Głosy oddane", za, przeciw, wstrzymane, jednostka=Jednostka.SZTUKI)
    if oddane.wartosc == 0:
        raise Odmowa(
            "rdzen.uchwala_bez_glosow",
            "Nikt nie oddał ważnego głosu.",
            "Wpisz liczbę głosów.",
            pole="glosy_za",
        )
    kod = _kod_wiekszosci(u)
    przepisy = _przepisy_wiekszosci(u, kod)
    wiersz = r.wiersz_tabeli("rdzen.uchwala_wiekszosc", kod=kod)
    umowa = _wiekszosc_umowy(u)
    podjeta = _wiekszosc(r, kod, za, oddane, wiersz.kwota("licznik"), wiersz.kwota("mianownik"), umowa, przepisy)
    podjeta = _zgoda_dotyczonych(r, u) and podjeta
    _ustal_podjeta(r, podjeta, przepisy)
    _ustal_ksiege(r, u)
    return r.wynik(oddane)


def _sprawdz_przed_glosami(d: DaneUchwaly) -> None:
    u = d.uchwala
    # Kolumny liczb mają CHECK na zakres, więc ujemną liczbę odrzucamy tu, zanim baza zgłosi surowy błąd.
    for pole, glosy in (
        ("glosy_za", u.glosy_za),
        ("glosy_przeciw", u.glosy_przeciw),
        ("glosy_wstrzymane", u.glosy_wstrzymane),
        ("glosy_wylaczone", u.glosy_wylaczone),
    ):
        if glosy is not None and glosy < 0:
            raise Odmowa(
                "rdzen.uchwala_glos_ujemny",
                "Liczba głosów nie może być ujemna.",
                "Wpisz liczbę głosów od zera.",
                pole=pole,
            )
    for pole, liczba in (
        ("umowa_licznik", u.umowa_licznik),
        ("umowa_mianownik", u.umowa_mianownik),
    ):
        if liczba is not None and liczba <= 0:
            raise Odmowa(
                "rdzen.uchwala_wiekszosc_umowy_zero",
                "Większość z umowy wymaga liczb większych od zera, np. 3 i 4.",
                "Wpisz liczby większe od zera albo zostaw oba pola puste.",
                pole=pole,
                przepisy=(KSH_246_1,),
            )
    if u.glosy_wylaczone > 0:
        raise Odmowa(
            "rdzen.uchwala_glos_wylaczony",
            "Wspólnik nie głosuje w sprawie swojej odpowiedzialności wobec spółki.",
            "Odejmij jego głosy. Sprawozdanie można zatwierdzić osobną uchwałą.",
            pole="glosy_wylaczone",
            przepisy=(KSH_244,),
        )
    if u.rodzaj is RodzajUchwaly.BEZ_ZGROMADZENIA_ZAWIESZENIE:
        # Bez zgromadzenia uchwała zapada tylko, gdy działalność była zawieszona przez cały rok i księgi są otwarte.
        if d.rok_zawieszony is not True:
            raise Odmowa(
                "rdzen.uchwala_rok_nie_zawieszony",
                "Działalność nie była zawieszona przez cały rok obrotowy.",
                "Zwołaj zwyczajne zgromadzenie.",
                pole="bilans",
                przepisy=(KSH_231_6,),
            )
        if d.ksiegi_zamkniete is True:
            raise Odmowa(
                "rdzen.uchwala_ksiegi_zamkniete",
                "Księgi tego roku zostały zamknięte.",
                "Zwołaj zwyczajne zgromadzenie.",
                pole="bilans",
                przepisy=(KSH_231_6,),
            )
    if u.rodzaj in _RODZAJE_Z_BILANSEM and u.bilans is None:
        raise Odmowa(
            "rdzen.uchwala_bez_bilansu",
            "Ta uchwała dotyczy roku obrotowego, więc trzeba podać dzień bilansu.",
            "Wpisz dzień bilansu.",
            pole="bilans",
        )
    if u.rodzaj is RodzajUchwaly.PODZIAL_ZYSKU and (u.kwota is None or u.kwota <= 0):
        raise Odmowa(
            "rdzen.uchwala_bez_kwoty",
            "Uchwała o podziale zysku musi podać kwotę dla wspólników.",
            "Wpisz kwotę większą od zera.",
            pole="kwota",
        )
    if u.rodzaj is RodzajUchwaly.PODWYZSZENIE_KAPITALU and u.zmienia_umowe is None:
        raise Odmowa(
            "rdzen.uchwala_brak_odpowiedzi",
            "Nie wiadomo, czy podwyższenie zmienia umowę spółki.",
            "Odpowiedz tak albo nie.",
            pole="zmienia_umowe",
            przepisy=(KSH_257_1,),
        )


def _kod_wiekszosci(u: ZapiszUchwale) -> str:
    if u.rodzaj is RodzajUchwaly.ISTOTNA_ZMIANA_PRZEDMIOTU:
        return "zmiana_przedmiotu"
    # Rozwiązanie z powodu straty z art. 233 wymaga zwykłej bezwzględnej większości, art. 246 § 2.
    if u.rodzaj is RodzajUchwaly.ROZWIAZANIE_SPOLKI and u.strata_art_233:
        return "bezwzgledna"
    if u.rodzaj in _RODZAJE_ZMIANY_UMOWY or u.zmienia_umowe is True:
        return "zmiana_umowy"
    return "bezwzgledna"


def _przepisy_wiekszosci(u: ZapiszUchwale, kod: str) -> tuple[Podstawa, ...]:
    if u.rodzaj is RodzajUchwaly.ROZWIAZANIE_SPOLKI and u.strata_art_233:
        return (KSH_246_2, KSH_233)
    if kod == "bezwzgledna":
        return (KSH_245,)
    return (KSH_246_1,)


def _wiekszosc_umowy(u: ZapiszUchwale) -> tuple[int, int] | None:
    if u.umowa_licznik is None and u.umowa_mianownik is None:
        return None
    if u.umowa_licznik is None or u.umowa_mianownik is None:
        raise Odmowa(
            "rdzen.uchwala_wiekszosc_umowy",
            "Większość z umowy wymaga obu liczb, np. 3 i 4.",
            "Uzupełnij obie albo zostaw oba pola puste.",
            pole="umowa_mianownik",
            przepisy=(KSH_246_1,),
        )
    return u.umowa_licznik, u.umowa_mianownik


def _wiekszosc(
    r: Rachunek,
    kod: str,
    za: Kwota,
    oddane: Kwota,
    licznik: Kwota,
    mianownik: Kwota,
    umowa: tuple[int, int] | None,
    przepisy: tuple[Podstawa, ...],
) -> bool:
    # Bezwzględna większość to więcej niż połowa oddanych głosów, czyli za × 2 > oddane × 1.
    # Pozostałe większości są nie mniejsze niż ułamek, bo zapis „dwie trzecie” znaczy co najmniej dwie trzecie.
    relacja = Relacja.WIEKSZE if kod == "bezwzgledna" else Relacja.NIE_MNIEJSZE
    if umowa is None:
        return _porownaj_glosy(r, "ustawowa", "Większość ustawowa", za, oddane, licznik, mianownik, relacja, przepisy)
    lic_umowy = r.dana("umowa_licznik", "Licznik większości z umowy", Decimal(umowa[0]), Jednostka.SZTUKI)
    mia_umowy = r.dana("umowa_mianownik", "Mianownik większości z umowy", Decimal(umowa[1]), Jednostka.SZTUKI)
    umowna = _porownaj_glosy(
        r, "umowa", "Większość z umowy", za, oddane, lic_umowy, mia_umowy, Relacja.NIE_MNIEJSZE, przepisy
    )
    if kod == "bezwzgledna":
        # Większość z umowy zastępuje ustawową bezwzględną, bo umowa może ją tylko zaostrzyć.
        return umowna
    # Przy dwóch trzecich i trzech czwartych obie większości muszą być spełnione.
    ustawowa = _porownaj_glosy(r, "ustawowa", "Większość ustawowa", za, oddane, licznik, mianownik, relacja, przepisy)
    return ustawowa and umowna


def _porownaj_glosy(
    r: Rachunek,
    klucz: str,
    nazwa: str,
    za: Kwota,
    oddane: Kwota,
    licznik: Kwota,
    mianownik: Kwota,
    relacja: Relacja,
    przepisy: tuple[Podstawa, ...],
) -> bool:
    # Porównanie bez dzielenia: głosy za razy mianownik z głosami oddanymi razy licznik, żeby nie gubić ułamków.
    lewa = r.iloczyn(f"{klucz}_za_razy_mianownik", "Głosy za razy mianownik", za, mianownik, przepisy=przepisy)
    prawa = r.iloczyn(f"{klucz}_oddane_razy_licznik", "Głosy oddane razy licznik", oddane, licznik, przepisy=przepisy)
    return r.porownaj(klucz, nazwa, lewa, relacja, prawa, przepisy)


def _zgoda_dotyczonych(r: Rachunek, u: ZapiszUchwale) -> bool:
    # Zwiększenie świadczeń wspólnika wymaga jego zgody, więc bez niej uchwała nie zapada, art. 246 § 3.
    if not u.zwieksza_swiadczenia:
        return True
    zgoda = u.zgoda_dotyczonych is True
    r.ustal(
        "zgoda_dotyczonych",
        "Zgoda wspólników, których dotyczy zwiększenie świadczeń",
        zgoda,
        "Zwiększenie świadczeń wymaga zgody wspólników, których dotyczy.",
        (KSH_246_3,),
    )
    return zgoda


def _ustal_podjeta(r: Rachunek, podjeta: bool, przepisy: tuple[Podstawa, ...]) -> None:
    opis = (
        "Wymagana większość jest osiągnięta."
        if podjeta
        else "Wymagana większość nie jest osiągnięta."
    )
    r.ustal("podjeta", "Uchwała podjęta", podjeta, opis, przepisy)


def _ustal_ksiege(r: Rachunek, u: ZapiszUchwale) -> None:
    przepisy = (KSH_248_3,) if u.tryb is TrybUchwaly.WZORZEC_S24 else (KSH_248_1,)
    r.ustal(
        "ksiega_protokolow",
        "Księga protokołów",
        _tekst_ksiegi(u),
        "Wpis uchwały do księgi protokołów.",
        przepisy,
    )


def _tekst_ksiegi(u: ZapiszUchwale) -> str:
    match u.tryb:
        case TrybUchwaly.ZGROMADZENIE:
            if u.forma is FormaProtokolu.NOTARIALNA:
                return "Wpis przez przewodniczącego i protokolanta, przy notariuszu wypis."
            return "Wpis z podpisami obecnych albo przewodniczącego i protokolanta."
        case TrybUchwaly.GLOSOWANIE_PISEMNE:
            return "Wpis przez zarząd."
        case TrybUchwaly.WZORZEC_S24:
            return "Wydruk z podpisami zarządu."
        case TrybUchwaly.PISEMNA_ZGODA:
            # Zgoda na piśmie wraca wcześniej i nie ma księgi, więc tu takiej sytuacji być nie może.
            raise ValueError("Uchwała w trybie pisemnej zgody nie trafia do księgi protokołów, to błąd programu.")
        case _:
            assert_never(u.tryb)


def _liczba(liczba: int | None) -> int:
    # Brak głosu w trybie z głosami to zero, tak jak pusty wiersz w tabeli głosów.
    return 0 if liczba is None else liczba


W_UCHWALA: Wybor[DaneUchwaly] = Wybor(
    klucz="rdzen.uchwala",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=uchwala, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)
