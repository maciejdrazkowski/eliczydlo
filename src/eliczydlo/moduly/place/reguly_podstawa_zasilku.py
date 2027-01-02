"""Reguła podstawy wymiaru zasiłku: średnia z miesięcy, przypadki pracownika i niepracownika, minimum i poprzedni zasiłek."""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_podstawa_zasilku import (
    DanePodstawyZasilku,
    MiesiacPodstawy,
    TytulZasilku,
)
from eliczydlo.moduly.place.podstawy import (
    ZAS_3_4,
    ZAS_37_1,
    ZAS_37_2_1,
    ZAS_37_2_2,
    ZAS_37_2_3,
    ZAS_38_1,
    ZAS_38_2_2,
    ZAS_38_3,
    ZAS_42_2,
    ZAS_42_3,
    ZAS_43,
    ZAS_45_1,
    ZAS_45_2,
)
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Każda reguła ma swój dzień początku zgodny z tekstem aktu, z którego czyta wartości.
OD_PODSTAWA = date(2026, 6, 17)

# Klasy miesiąca ustala się po godzinach. Zwykły napis wystarcza, bo klasy nie trafiają do śladu.
_PELNY = "pelny"
_POLOWA = "polowa"
_PONIZEJ = "ponizej"


def _podstawa(r: Rachunek, d: DanePodstawyZasilku) -> Obliczenie:
    _sprawdz_liczbe_miesiecy(r, d)
    _sprawdz_czas_pracy(d)
    if d.poprzedni is not None and not _pelny_miesiac_przed_nowym(r, d.poprzedni.koniec):
        # Między zasiłkami nie ma pełnego miesiąca, więc art. 43 zachowuje podstawę poprzedniego zasiłku.
        poprzednia = r.dana("podstawa_poprzedniego_zasilku", "Podstawa poprzedniego zasiłku", d.poprzedni.podstawa, Jednostka.ZL)
        przed_minimum = r.suma("podstawa_przed_minimum", "Podstawa przed minimum", poprzednia, przepisy=(ZAS_43,))
    else:
        przed_minimum = _przed_minimum(r, d, _srednia(r, d))
    return r.wynik(_podstawa_wymiaru(r, d, przed_minimum))


def _sprawdz_liczbe_miesiecy(r: Rachunek, d: DanePodstawyZasilku) -> None:
    najwyzej = r.przepis("place.zasilek_miesiecy_podstawy")
    if len(d.miesiace) > int(najwyzej.wartosc):
        raise Odmowa(
            "place.za_duzo_miesiecy",
            "Podstawę liczy się z najwyżej 12 miesięcy.",
            "Usuń starsze miesiące.",
            pole="miesiace",
        )


def _sprawdz_czas_pracy(d: DanePodstawyZasilku) -> None:
    # Nadgodziny są dozwolone, więc godzin ponad obowiązujące nie sprawdza się.
    for nr, m in enumerate(d.miesiace):
        if m.dni_przepracowane < 0 or m.dni_przepracowane > m.dni_obowiazujace:
            raise _czas_pracy(f"podstawa.miesiace.{nr}.dni_przepracowane")
        if m.godziny_przepracowane < 0:
            raise _czas_pracy(f"podstawa.miesiace.{nr}.godziny_przepracowane")


def _czas_pracy(pole: str) -> Odmowa:
    return Odmowa(
        "place.czas_pracy_niezgodny",
        "Dni są ujemne albo większe niż obowiązujące, albo godziny są ujemne.",
        "Popraw czas pracy.",
        pole=pole,
    )


def _pelny_miesiac_przed_nowym(r: Rachunek, koniec: date) -> bool:
    # Pierwszy pełny miesiąc po końcu poprzedniego zasiłku zawsze zaczyna się w miesiącu następnym po `koniec`.
    start = _pierwszy_dzien_nastepnego_miesiaca(koniec)
    ostatni = date(start.year, start.month, calendar.monthrange(start.year, start.month)[1])
    return r.porownaj_dni(
        "pelny_miesiac_przed_zasilkiem",
        "Pełny miesiąc między zasiłkami",
        ostatni,
        Relacja.MNIEJSZE,
        r.dzien,
        (ZAS_43,),
    )


def _pierwszy_dzien_nastepnego_miesiaca(dzien: date) -> date:
    rok, miesiac = divmod(dzien.year * 12 + dzien.month, 12)
    return date(rok, miesiac + 1, 1)


def _srednia(r: Rachunek, d: DanePodstawyZasilku) -> Kwota:
    if not d.miesiace:
        return _bez_miesiecy(r, d)
    if d.tytul is TytulZasilku.NIEPRACOWNIK:
        srednia = _srednia_z_miesiecy(r, tuple(_za_miesiac_niepracownika(r, m) for m in d.miesiace))
        # Art. 3 pkt 4: u niepracownika podstawę pomniejsza się o odliczenie od przychodu.
        return r.iloczyn(
            "srednia_po_odliczeniu", "Średnia po odliczeniu", srednia, _wspolczynnik_odliczenia(r), przepisy=(ZAS_3_4,),
        )
    return _srednia_z_miesiecy(r, _miesiace_pracownika(r, d.miesiace))


def _bez_miesiecy(r: Rachunek, d: DanePodstawyZasilku) -> Kwota:
    if d.tytul is TytulZasilku.NIEPRACOWNIK:
        raise Odmowa(
            "place.brak_pelnego_miesiaca_zlecenie",
            "Zleceniobiorca nie ma pełnego miesiąca ubezpieczenia, a program nie liczy podstawy w tym przypadku.",
            "Ustal podstawę z ZUS.",
            pole="umowa_id",
        )
    if d.wynagrodzenie_pelnego_miesiaca is None:
        raise Odmowa(
            "place.brak_pelnego_miesiaca",
            "Choroba zaczęła się przed końcem pierwszego pełnego miesiąca ubezpieczenia, więc nie ma średniej.",
            "Wpisz wynagrodzenie, jakie pracownik dostałby za cały miesiąc.",
            pole="podstawa.wynagrodzenie_pelnego_miesiaca",
        )
    wpisany = r.dana(
        "wynagrodzenie_pelnego_miesiaca", "Wynagrodzenie za pełny miesiąc", d.wynagrodzenie_pelnego_miesiaca, Jednostka.ZL,
    )
    return r.suma("srednia", "Średnia podstawa miesięczna", wpisany, przepisy=(ZAS_37_1,))


def _za_miesiac_niepracownika(r: Rachunek, m: MiesiacPodstawy) -> tuple[str, Kwota]:
    # Niepracownik nie ma godzin do oceny: czas przepracowany równa się obowiązującemu, więc miesiąc liczy się w całości.
    klucz = _klucz(m.miesiac)
    stale = r.dana(f"stale.{klucz}", "Wynagrodzenie stałe", m.stale, Jednostka.ZL)
    zmienne = r.dana(f"zmienne.{klucz}", "Wynagrodzenie zmienne", m.zmienne, Jednostka.ZL)
    return klucz, r.suma(f"wynagrodzenie.{klucz}", "Wynagrodzenie za miesiąc", stale, zmienne, przepisy=(ZAS_38_1,))


def _miesiace_pracownika(r: Rachunek, miesiace: tuple[MiesiacPodstawy, ...]) -> tuple[tuple[str, Kwota], ...]:
    klasy = _klasy_miesiecy(r, miesiace)
    # Gdy każdy miesiąc jest poniżej połowy, liczą się wszystkie (art. 38 ust. 3). Inaczej poniżej połowy wypada.
    wszystkie_ponizej = all(klasa == _PONIZEJ for klasa in klasy)
    wynik: list[tuple[str, Kwota]] = []
    for nr, (m, klasa) in enumerate(zip(miesiace, klasy, strict=True)):
        if klasa == _PONIZEJ and not wszystkie_ponizej:
            continue
        klucz = _klucz(m.miesiac)
        stale = r.dana(f"stale.{klucz}", "Wynagrodzenie stałe", m.stale, Jednostka.ZL)
        zmienne = r.dana(f"zmienne.{klucz}", "Wynagrodzenie zmienne", m.zmienne, Jednostka.ZL)
        if klasa == _PELNY:
            wynagrodzenie = r.suma(f"wynagrodzenie.{klucz}", "Wynagrodzenie za miesiąc", stale, zmienne, przepisy=(ZAS_38_1,))
        else:
            stale_umowne = r.dana(f"stale_umowne.{klucz}", "Pensja stała z umowy", m.stale_umowne, Jednostka.ZL)
            czesc = _czesc_zmienna(r, nr, m, klucz, zmienne)
            przepisy = (ZAS_38_3,) if wszystkie_ponizej else (ZAS_38_2_2,)
            wynagrodzenie = r.suma(f"wynagrodzenie.{klucz}", "Wynagrodzenie za miesiąc", stale_umowne, czesc, przepisy=przepisy)
        wynik.append((klucz, wynagrodzenie))
    return tuple(wynik)


def _klasy_miesiecy(r: Rachunek, miesiace: tuple[MiesiacPodstawy, ...]) -> tuple[str, ...]:
    klasy: list[str] = []
    for m in miesiace:
        klucz = _klucz(m.miesiac)
        przepracowane = r.dana(
            f"godziny_przepracowane.{klucz}", "Godziny przepracowane", m.godziny_przepracowane, Jednostka.GODZINY,
        )
        obowiazujace = r.dana(
            f"godziny_obowiazujace.{klucz}", "Godziny obowiązujące", m.godziny_obowiazujace, Jednostka.GODZINY,
        )
        if r.porownaj(
            f"pelny.{klucz}", "Przepracowano cały czas obowiązujący", przepracowane, Relacja.NIE_MNIEJSZE, obowiazujace,
            (ZAS_38_1,),
        ):
            klasy.append(_PELNY)
            continue
        dwa = r.dana(f"dwa.{klucz}", "Dwa", Decimal(2), Jednostka.ULAMEK)
        dwukrotnie = r.iloczyn(f"godziny_razy_2.{klucz}", "Godziny przepracowane razy 2", przepracowane, dwa)
        polowa = r.porownaj(
            f"polowa.{klucz}", "Przepracowano co najmniej połowę czasu", dwukrotnie, Relacja.NIE_MNIEJSZE, obowiazujace,
            (ZAS_38_2_2,),
        )
        klasy.append(_POLOWA if polowa else _PONIZEJ)
    return tuple(klasy)


def _czesc_zmienna(r: Rachunek, nr: int, m: MiesiacPodstawy, klucz: str, zmienne: Kwota) -> Kwota:
    # Bez dni pracy nie ma proporcji, więc zmienne składniki bierze się od podobnych pracowników.
    if m.dni_przepracowane == 0:
        if m.zmienne_podobnych is None:
            raise Odmowa(
                "place.brak_zmiennych_podobnych",
                "Pracownik nie przepracował w tym miesiącu ani jednego dnia.",
                "Wpisz średnie zmienne składniki pracowników na podobnym stanowisku albo 0.",
                pole=f"podstawa.miesiace.{nr}.zmienne_podobnych",
            )
        podobni = r.dana(
            f"zmienne_podobnych_dane.{klucz}", "Średnie zmienne składniki podobnych pracowników",
            m.zmienne_podobnych, Jednostka.ZL,
        )
        return r.suma(f"zmienne_podobnych.{klucz}", "Zmienne składniki podobnych pracowników", podobni, przepisy=(ZAS_37_2_3,))
    dni_przepracowane = r.dana(
        f"dni_przepracowane.{klucz}", "Dni przepracowane", Decimal(m.dni_przepracowane), Jednostka.DNI,
    )
    dni_obowiazujace = r.dana(
        f"dni_obowiazujace.{klucz}", "Dni obowiązujące", Decimal(m.dni_obowiazujace), Jednostka.DNI,
    )
    return r.proporcja(
        f"zmienne_czesc.{klucz}", "Zmienne za dni obowiązujące", zmienne, dni_obowiazujace, dni_przepracowane,
        (ZAS_37_2_1, ZAS_37_2_2),
    )


def _srednia_z_miesiecy(r: Rachunek, miesiace: tuple[tuple[str, Kwota], ...]) -> Kwota:
    # Miesiąc bez wynagrodzenia nie wchodzi do dzielnika, więc dzielnik to liczba miesięcy z kwotą większą od zera.
    zero = r.zero("zero_miesiaca", "Zero", "Miesiąc bez wynagrodzenia nie wchodzi do średniej.", (ZAS_38_1,))
    liczba = 0
    for klucz, kwota in miesiace:
        if r.porownaj(f"dodatnie.{klucz}", "Wynagrodzenie za miesiąc większe od zera", kwota, Relacja.WIEKSZE, zero, (ZAS_38_1,)):
            liczba += 1
    suma = r.suma("suma_wynagrodzen", "Suma wynagrodzeń za miesiące", *(kwota for _, kwota in miesiace), przepisy=(ZAS_38_1,))
    if liczba == 0:
        return r.zero("srednia", "Średnia podstawa miesięczna", "Żaden miesiąc nie ma wynagrodzenia większego od zera.", (ZAS_38_1,))
    dzielnik = r.dana("liczba_miesiecy", "Liczba miesięcy z wynagrodzeniem", Decimal(liczba), Jednostka.MIESIACE)
    return r.iloraz("srednia", "Średnia podstawa miesięczna", suma, dzielnik, (ZAS_38_1,))


def _przed_minimum(r: Rachunek, d: DanePodstawyZasilku, srednia: Kwota) -> Kwota:
    dwanascie = r.dana("miesiace_w_roku", "Miesiące w roku", Decimal(12), Jednostka.MIESIACE)
    kwartalne = r.iloraz(
        "kwartalne_na_miesiac", "Kwartalne na miesiąc", r.dana("kwartalne", "Suma z czterech kwartałów", d.kwartalne, Jednostka.ZL),
        dwanascie, (ZAS_42_2,),
    )
    roczne = r.iloraz(
        "roczne_na_miesiac", "Roczne na miesiąc", r.dana("roczne", "Kwota z roku", d.roczne, Jednostka.ZL), dwanascie,
        (ZAS_42_3,),
    )
    return r.suma("podstawa_przed_minimum", "Podstawa przed minimum", srednia, kwartalne, roczne, przepisy=(ZAS_42_2, ZAS_42_3))


def _podstawa_wymiaru(r: Rachunek, d: DanePodstawyZasilku, przed_minimum: Kwota) -> Kwota:
    if d.tytul is TytulZasilku.PRACOWNIK and d.pelny_etat and d.minimalne_ma_zastosowanie:
        # Art. 45: pracownik na pełnym etacie nie schodzi poniżej płacy minimalnej pomniejszonej o odliczenie.
        minimalne = r.przepis("rdzen.minimalne_wynagrodzenie")
        minimum = r.iloczyn("minimum", "Minimum po odliczeniu", minimalne, _wspolczynnik_odliczenia(r), przepisy=(ZAS_45_1,))
        return r.wieksza("podstawa_wymiaru", "Podstawa wymiaru", przed_minimum, minimum, przepisy=(ZAS_45_1,))
    return r.suma("podstawa_wymiaru", "Podstawa wymiaru", przed_minimum, przepisy=(ZAS_45_1, ZAS_45_2))


def _wspolczynnik_odliczenia(r: Rachunek) -> Kwota:
    odliczenie = r.przepis("place.zasilek_odliczenie_od_przychodu")
    jeden = r.dana("jeden", "Jeden", Decimal(1), Jednostka.ULAMEK)
    return r.roznica("wspolczynnik_odliczenia", "Współczynnik po odliczeniu", jeden, odliczenie, przepisy=(ZAS_3_4, ZAS_45_1))


def _klucz(okres: Okres) -> str:
    return f"{okres.od:%Y-%m}"


WYBOR_PODSTAWY_ZASILKU: Wybor[DanePodstawyZasilku] = Wybor(
    klucz="place.podstawa_zasilku",
    od=OD_PODSTAWA,
    wiersze=(Wiersz(gdy=Gdy(), regula=_podstawa, okno=Okno(OD_PODSTAWA, None)),),
)
