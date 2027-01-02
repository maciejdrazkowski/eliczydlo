"""Reguły diet podróży, terminu rozliczenia i kilometrówki pracownika: rozporządzenie o należnościach z podróży (DU/2013/167)
i rozporządzenie o kilometrówce (DU/2002/271, zmiana DU/2023/5).

Progi, udziały i stawki czyta się z `dane/place.toml`. Stawki kilometrówki nie mają tekstu w zbiorze, opis jest w TOML.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place.dane_podroz import (
    DaneKilometrowkiPracownika,
    DanePodrozyKrajowej,
    DanePodrozyZagranicznej,
    DaneTerminuRozliczenia,
    Posilki,
    RodzajPojazduPracownika,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stawki diet z rozporządzenia obowiązują od 2.10.2023 według planu, przypis w tekście daje 1.01.2023 dla § 7.
OD_PODROZY = date(2023, 10, 2)
# Stawki kilometrówki od 17.01.2023 według planu.
OD_KILOMETROWKI = date(2023, 1, 17)

KLUCZ_TERMIN = "termin"
KLUCZ_LICZBA_DIET = "liczba_diet"
KLUCZ_ZWROT = "zwrot"


def _czas_godzin(wyjazd: datetime, powrot: datetime) -> Decimal:
    # Czas liczy się co do minuty, bo progi diety (8 i 12 godzin) zależą od minut.
    minuty = int((powrot - wyjazd).total_seconds() // 60)
    return Decimal(minuty) / Decimal(60)


def _sprawdz_podroz(wyjazd: datetime, powrot: datetime, posilki: Posilki) -> None:
    if powrot <= wyjazd:
        raise Odmowa(
            "place.powrot_przed_wyjazdem",
            "Powrót jest przed wyjazdem albo w tej samej chwili.",
            "Popraw godziny.",
            pole="powrot",
        )
    if min(posilki.sniadania, posilki.obiady, posilki.kolacje) < 0:
        raise Odmowa(
            "place.posilki_ujemne",
            "Liczba posiłków nie może być ujemna.",
            "Wpisz 0 albo więcej.",
            pole="posilki.sniadania",
        )


def _udzial_krajowy_do_doby(czas: Decimal, prog_dolny: Decimal, prog_gorny: Decimal, czesc: Decimal) -> Decimal:
    # Podróż nie dłużej niż doba: poniżej progu dolnego zero, do progu górnego połowa, powyżej cała (§ 7 ust. 2 pkt 1).
    if czas < prog_dolny:
        return Decimal(0)
    if czas <= prog_gorny:
        return czesc
    return Decimal(1)


def _udzial_krajowy(r: Rachunek, czas: Decimal) -> Decimal:
    doba = r.przepis("place.doba_godzin").wartosc
    prog_dolny = r.przepis("place.dieta_krajowa_prog_dolny").wartosc
    prog_gorny = r.przepis("place.dieta_krajowa_prog_gorny").wartosc
    prog_doby = r.przepis("place.dieta_krajowa_prog_doby").wartosc
    czesc = r.przepis("place.dieta_krajowa_czesc").wartosc
    if czas <= doba:
        return _udzial_krajowy_do_doby(czas, prog_dolny, prog_gorny, czesc)
    # Podróż dłuższa niż doba: każda pełna doba cała, a niepełna ma progi z pkt 2.
    pelne_doby = int(czas // doba)
    reszta = czas - pelne_doby * doba
    # Niepełna doba przy podróży dłuższej niż doba: do 8 godzin połowa, ponad 8 cała (§ 7 ust. 2 pkt 2).
    if reszta == 0:
        udzial_reszty = Decimal(0)
    elif reszta <= prog_doby:
        udzial_reszty = czesc
    else:
        udzial_reszty = Decimal(1)
    return Decimal(pelne_doby) + udzial_reszty


def _posilki_krajowe(r: Rachunek, p: Posilki) -> Decimal:
    sniadanie = r.przepis("place.dieta_krajowa_sniadanie").wartosc
    obiad = r.przepis("place.dieta_krajowa_obiad").wartosc
    kolacja = r.przepis("place.dieta_krajowa_kolacja").wartosc
    return sniadanie * p.sniadania + obiad * p.obiady + kolacja * p.kolacje


def _posilki_zagraniczne(r: Rachunek, p: Posilki) -> Decimal:
    sniadanie = r.przepis("place.dieta_zagraniczna_sniadanie").wartosc
    obiad = r.przepis("place.dieta_zagraniczna_obiad").wartosc
    kolacja = r.przepis("place.dieta_zagraniczna_kolacja").wartosc
    return sniadanie * p.sniadania + obiad * p.obiady + kolacja * p.kolacje


def _dieta_krajowa(r: Rachunek, d: DanePodrozyKrajowej) -> Obliczenie:
    _sprawdz_podroz(d.wyjazd, d.powrot, d.posilki)
    udzial = _udzial_krajowy(r, _czas_godzin(d.wyjazd, d.powrot))
    if d.posilki.calodzienne:
        # Całodzienne wyżywienie zeruje dietę, bo każdy posiłek zapewnił pracodawca (§ 7 ust. 3 pkt 2).
        netto = Decimal(0)
    else:
        # Posiłki odejmuje się od pełnej diety, a wynik nie schodzi poniżej zera (§ 7 ust. 4).
        netto = max(Decimal(0), udzial - _posilki_krajowe(r, d.posilki))
    udzial_kwota = r.dana("udzial_diety", "Udział diety po posiłkach", netto, Jednostka.ULAMEK)
    pelna = r.przepis("place.dieta_krajowa")
    return r.wynik(r.iloczyn("dieta", "Dieta za podróż", pelna, udzial_kwota))


def _dieta_zagraniczna(r: Rachunek, d: DanePodrozyZagranicznej) -> Obliczenie:
    _sprawdz_podroz(d.wyjazd, d.powrot, d.posilki)
    czas = _czas_godzin(d.wyjazd, d.powrot)
    doba = r.przepis("place.doba_godzin").wartosc
    prog_dolny = r.przepis("place.dieta_zagraniczna_prog_dolny").wartosc
    prog_gorny = r.przepis("place.dieta_zagraniczna_prog_gorny").wartosc
    czesc = r.przepis("place.dieta_zagraniczna_czesc").wartosc
    dzielnik = r.przepis("place.dieta_zagraniczna_dzielnik").wartosc
    pelne_doby = int(czas // doba)
    reszta = czas - pelne_doby * doba
    liczba = Decimal(pelne_doby) + _udzial_zagraniczny_reszty(reszta, prog_dolny, prog_gorny, czesc, dzielnik)
    if d.posilki.calodzienne:
        # Całodzienne wyżywienie: 25 % diety bez odejmowania posiłków (§ 14 ust. 1).
        wyzywienie = r.przepis("place.dieta_zagraniczna_wyzywienie").wartosc
        wynik = liczba * wyzywienie
    else:
        wynik = max(Decimal(0), liczba - _posilki_zagraniczne(r, d.posilki))
    return r.wynik(r.dana(KLUCZ_LICZBA_DIET, "Liczba diet za podróż", wynik, Jednostka.ULAMEK))


def _udzial_zagraniczny_reszty(reszta: Decimal, prog_dolny: Decimal, prog_gorny: Decimal, czesc: Decimal,
                               dzielnik: Decimal) -> Decimal:
    # Niepełna doba zagraniczna: do 8 godzin 1/3 diety, ponad 8 do 12 połowa, ponad 12 cała (§ 13 ust. 3 pkt 2).
    if reszta == 0:
        return Decimal(0)
    if reszta <= prog_dolny:
        return Decimal(1) / dzielnik
    if reszta <= prog_gorny:
        return czesc
    return Decimal(1)


def _termin_rozliczenia(r: Rachunek, _: DaneTerminuRozliczenia) -> Obliczenie:
    # Termin liczy się od dnia zakończenia, który podaje wołający jako dzień reguły.
    r.termin("place.termin_rozliczenia_podrozy", r.dzien, jako=KLUCZ_TERMIN)
    return r.wynik()


WYBOR_DIETA_KRAJOWA_PODROZ: Wybor[DanePodrozyKrajowej] = Wybor(
    klucz="place.dieta_krajowa_podroz",
    od=OD_PODROZY,
    wiersze=(Wiersz(gdy=Gdy(), regula=_dieta_krajowa, okno=Okno(OD_PODROZY, None)),),
)

WYBOR_DIETA_ZAGRANICZNA_PODROZ: Wybor[DanePodrozyZagranicznej] = Wybor(
    klucz="place.dieta_zagraniczna_podroz",
    od=OD_PODROZY,
    wiersze=(Wiersz(gdy=Gdy(), regula=_dieta_zagraniczna, okno=Okno(OD_PODROZY, None)),),
)

WYBOR_TERMIN_ROZLICZENIA_PODROZY: Wybor[DaneTerminuRozliczenia] = Wybor(
    klucz="place.termin_rozliczenia_podrozy",
    od=OD_PODROZY,
    wiersze=(Wiersz(gdy=Gdy(), regula=_termin_rozliczenia, okno=Okno(OD_PODROZY, None)),),
)


def _kilometrowka(r: Rachunek, d: DaneKilometrowkiPracownika) -> Obliczenie:
    if d.kilometry <= 0:
        raise Odmowa(
            "place.kilometry_bledne",
            "Liczba kilometrów i stawka muszą być większe od zera.",
            "Popraw kilometry albo stawkę.",
            pole="kilometry",
        )
    if d.stawka_umowna is not None and d.stawka_umowna <= 0:
        raise Odmowa(
            "place.kilometry_bledne",
            "Liczba kilometrów i stawka muszą być większe od zera.",
            "Popraw kilometry albo stawkę.",
            pole="stawka_umowna",
        )
    najwyzsza = r.przepis(_klucz_stawki(d.rodzaj))
    stawka = najwyzsza
    if d.stawka_umowna is not None:
        # Niższa stawka umowna wygrywa, wyższa nie zwiększa zwrotu ponad stawkę z rozporządzenia.
        umowna = r.dana("stawka_umowna", "Stawka umowna", d.stawka_umowna, Jednostka.ZL)
        stawka = r.mniejsza("stawka", "Stawka za kilometr", umowna, najwyzsza)
    kilometry = r.dana("kilometry", "Przejechane kilometry", d.kilometry, Jednostka.SZTUKI)
    surowy = r.iloczyn("zwrot_surowy", "Zwrot przed zaokrągleniem", stawka, kilometry)
    # Rozporządzenie o kilometrówce nie mówi o zaokrągleniu, przyjęto połowę grosza w górę jak przy pozostałych kwotach.
    return r.wynik(r.zaokraglij(KLUCZ_ZWROT, "Zwrot za kilometry", surowy, Zaokraglenie.GROSZ_OD_POLOWY, ()))


def _klucz_stawki(rodzaj: RodzajPojazduPracownika) -> str:
    match rodzaj:
        case RodzajPojazduPracownika.SAMOCHOD_DO_900:
            return "place.kilometrowka_samochod_do_900"
        case RodzajPojazduPracownika.SAMOCHOD_PONAD_900:
            return "place.kilometrowka_samochod_ponad_900"
        case RodzajPojazduPracownika.MOTOCYKL:
            return "place.kilometrowka_motocykl"
        case RodzajPojazduPracownika.MOTOROWER:
            return "place.kilometrowka_motorower"
        case _:
            assert_never(rodzaj)


WYBOR_KILOMETROWKA: Wybor[DaneKilometrowkiPracownika] = Wybor(
    klucz="place.kilometrowka",
    od=OD_KILOMETROWKI,
    wiersze=(Wiersz(gdy=Gdy(), regula=_kilometrowka, okno=Okno(OD_KILOMETROWKI, None)),),
)
