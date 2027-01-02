"""Reguły walutowe PIT: przeliczenie kwoty w walucie na złote i różnica kursowa po zapłacie."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.pit.dane_waluty import (
    DanePrzeliczenia,
    DaneRoznicyKursowej,
    KursRoznicy,
    RodzajPrzeliczenia,
    RodzajRoznicy,
    ZrodloKursu,
)
from eliczydlo.moduly.pit.podstawy import (
    PIT_11A_1,
    PIT_11A_2,
    PIT_11A_3,
    PIT_24C_1,
    PIT_24C_2,
    PIT_24C_2_1,
    PIT_24C_2_2,
    PIT_24C_2_3,
    PIT_24C_2_4,
    PIT_24C_2_5,
    PIT_24C_3,
    PIT_24C_3_1,
    PIT_24C_3_2,
    PIT_24C_3_3,
    PIT_24C_3_4,
    PIT_24C_3_5,
    PIT_24C_5,
    PIT_24C_10,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu DU/2025/163, od którego działają art. 11a i 24c.
OD = date(2025, 1, 9)

_PLN = "PLN"
# Przepisy nie mówią o groszach w tych działaniach, więc zaokrąglenie do grosza to zasada programu bez podstawy.
_ZAOKRAGLENIE_GROSZY = Zaokraglenie.GROSZ_OD_POLOWY
_PRZEPISY_ROZNICY: tuple[Podstawa, ...] = (PIT_24C_1, PIT_24C_10)
# Znak różnicy wyznaczają ust. 2 i 3, a pkt wskazuje pozycję tych ustępów właściwą dla rodzaju zdarzenia.
_PRZEPISY_ZNAKU: dict[RodzajRoznicy, tuple[Podstawa, ...]] = {
    RodzajRoznicy.PRZYCHOD: (PIT_24C_2, PIT_24C_2_1, PIT_24C_3, PIT_24C_3_1),
    RodzajRoznicy.KOSZT: (PIT_24C_2, PIT_24C_2_2, PIT_24C_3, PIT_24C_3_2),
    RodzajRoznicy.SRODKI_WLASNE: (PIT_24C_2, PIT_24C_2_3, PIT_24C_3, PIT_24C_3_3),
    RodzajRoznicy.KREDYT_UDZIELONY: (PIT_24C_2, PIT_24C_2_4, PIT_24C_3, PIT_24C_3_4),
    RodzajRoznicy.KREDYT_OTRZYMANY: (PIT_24C_2, PIT_24C_2_5, PIT_24C_3, PIT_24C_3_5),
}

KODY_ODMOW: tuple[str, ...] = (
    "pit.kurs_zla_data",
    "pit.przeliczenie_waluta_pln",
    "pit.przeliczenie_kwota",
    "pit.przeliczenie_kurs",
    "pit.roznica_waluta_pln",
    "pit.roznica_kwota_niedodatnia",
    "pit.roznica_kurs_niedodatni",
    "pit.roznica_brak_tabeli_nbp",
    "pit.roznica_poczatkowy_nie_sredni",
    "pit.roznica_brak_sredniego",
)


def _podstawa_przeliczenia(rodzaj: RodzajPrzeliczenia) -> Podstawa:
    match rodzaj:
        case RodzajPrzeliczenia.PRZYCHOD:
            return PIT_11A_1
        case RodzajPrzeliczenia.KOSZT:
            return PIT_11A_2
        case RodzajPrzeliczenia.ODLICZENIE_LUB_WYDATEK:
            return PIT_11A_3
        case _:
            assert_never(rodzaj)


def _sprawdz_przeliczenie(d: DanePrzeliczenia, podstawa: Podstawa) -> None:
    if d.waluta == _PLN:
        raise Odmowa(
            "pit.przeliczenie_waluta_pln",
            "Kwoty w złotych się nie przelicza.",
            "Wpisz kwotę bez kursu.",
            pole="waluta",
            przepisy=(podstawa,),
        )
    if d.kwota_wal <= 0:
        raise Odmowa(
            "pit.przeliczenie_kwota",
            "Kwota w walucie musi być większa od zera.",
            "Popraw kwotę.",
            pole="kwota_wal",
            przepisy=(podstawa,),
        )
    if d.kurs <= 0:
        raise Odmowa(
            "pit.przeliczenie_kurs",
            "Kurs musi być większy od zera.",
            "Popraw kurs.",
            pole="kurs",
            przepisy=(podstawa,),
        )


def przelicz_walute(r: Rachunek, d: DanePrzeliczenia) -> Obliczenie:
    podstawa = _podstawa_przeliczenia(d.rodzaj)
    _sprawdz_przeliczenie(d, podstawa)
    # Kurs musi być z ostatniego dnia roboczego przed zdarzeniem, bo przepis nie zna innej daty.
    termin = r.termin("pit.kurs_dzien_przed", r.dzien)
    if not r.porownaj_dni(
        "kurs_z_wlasciwego_dnia",
        "Kurs z ostatniego dnia roboczego przed zdarzeniem",
        d.data_kursu,
        Relacja.ROWNE,
        termin.dzien,
        (podstawa,),
    ):
        raise Odmowa(
            "pit.kurs_zla_data",
            "Kurs nie pochodzi z ostatniego dnia roboczego przed zdarzeniem.",
            "Podaj kurs średni NBP z tamtego dnia.",
            pole="data_kursu",
            przepisy=(podstawa,),
        )
    r.ustal(
        "data_kursu",
        "Dzień kursu",
        d.data_kursu,
        "Dzień kursu zgodny z ostatnim dniem roboczym przed zdarzeniem.",
        (podstawa,),
    )
    kwota_waluta = r.dana("kwota_waluta", "Kwota w walucie", d.kwota_wal, Jednostka.WALUTA)
    kurs = r.dana("kurs", "Kurs średni NBP", d.kurs, Jednostka.ZL_ZA_WALUTE)
    surowa = r.przelicz("wartosc_surowa", "Wartość przed zaokrągleniem", kwota_waluta, kurs, (podstawa,))
    wartosc_zl = r.zaokraglij("wartosc_zl", "Wartość w złotych", surowa, _ZAOKRAGLENIE_GROSZY, ())
    return r.wynik(wartosc_zl)


def _sprawdz_kurs(kurs: KursRoznicy, pole: str) -> None:
    if kurs.kurs <= 0:
        raise Odmowa(
            "pit.roznica_kurs_niedodatni",
            "Kurs musi być większy od zera.",
            "Popraw kurs.",
            pole=f"{pole}.kurs",
            przepisy=_PRZEPISY_ROZNICY,
        )
    # Kurs średni musi mieć numer tabeli NBP, bo bez niego nie da się wskazać, skąd pochodzi.
    if kurs.zrodlo is ZrodloKursu.SREDNI_NBP and not kurs.tabela:
        raise Odmowa(
            "pit.roznica_brak_tabeli_nbp",
            "Kurs średni NBP nie ma numeru tabeli.",
            "Pobierz kurs jeszcze raz.",
            pole=f"{pole}.tabela",
            przepisy=_PRZEPISY_ROZNICY,
        )


def _sprawdz_roznice(d: DaneRoznicyKursowej) -> None:
    if d.waluta == _PLN:
        raise Odmowa(
            "pit.roznica_waluta_pln",
            "Przy złotych nie ma różnic kursowych.",
            "Nie licz różnicy dla tej zapłaty.",
            pole="waluta",
            przepisy=_PRZEPISY_ROZNICY,
        )
    if d.kwota_wal <= 0:
        raise Odmowa(
            "pit.roznica_kwota_niedodatnia",
            "Kwota w walucie musi być większa od zera.",
            "Popraw kwotę.",
            pole="kwota_wal",
            przepisy=_PRZEPISY_ROZNICY,
        )
    _sprawdz_kurs(d.kurs_poczatkowy, "kurs_poczatkowy")
    _sprawdz_kurs(d.kurs_zaplaty, "kurs_zaplaty")
    # Przychód i koszt ujmuje się po kursie średnim, więc kurs faktyczny przy nich nie pasuje do przepisu.
    przychod_lub_koszt = d.rodzaj in (RodzajRoznicy.PRZYCHOD, RodzajRoznicy.KOSZT)
    if przychod_lub_koszt and d.kurs_poczatkowy.zrodlo is not ZrodloKursu.SREDNI_NBP:
        raise Odmowa(
            "pit.roznica_poczatkowy_nie_sredni",
            "Przychód i koszt przelicza się najpierw po kursie średnim NBP.",
            "Podaj kurs, po którym ujęto dokument.",
            pole="kurs_poczatkowy.zrodlo",
            przepisy=_PRZEPISY_ROZNICY,
        )
    # Kurs faktyczny zapłaty porównuje się z kursem średnim, więc bez niego nie ma z czym.
    if d.kurs_zaplaty.zrodlo is ZrodloKursu.FAKTYCZNY and d.sredni_nbp_zaplaty is None:
        raise Odmowa(
            "pit.roznica_brak_sredniego",
            "Brakuje kursu średniego NBP do porównania.",
            "Pobierz kurs z dnia roboczego przed zapłatą.",
            pole="sredni_nbp_zaplaty",
            przepisy=_PRZEPISY_ROZNICY,
        )


def _wyzsza_nizsza(rodzaj: RodzajRoznicy, poczatkowa: Kwota, zaplata: Kwota) -> tuple[Kwota, Kwota]:
    # Wyższa wartość decyduje o znaku. Przy przychodzie, środkach i kredycie udzielonym różnica jest dodatnia,
    # gdy wyżej wypada wartość w dniu zapłaty, a przy koszcie i kredycie otrzymanym, gdy wyżej wypada wartość początkowa.
    # Tak stanowi art. 24c ust. 2 i 3.
    match rodzaj:
        case RodzajRoznicy.PRZYCHOD | RodzajRoznicy.SRODKI_WLASNE | RodzajRoznicy.KREDYT_UDZIELONY:
            return zaplata, poczatkowa
        case RodzajRoznicy.KOSZT | RodzajRoznicy.KREDYT_OTRZYMANY:
            return poczatkowa, zaplata
        case _:
            assert_never(rodzaj)


def roznica_kursowa(r: Rachunek, d: DaneRoznicyKursowej) -> Obliczenie:
    _sprawdz_roznice(d)
    przepisy = (*_PRZEPISY_ROZNICY, *_PRZEPISY_ZNAKU[d.rodzaj])
    kwota_waluta = r.dana("kwota_waluta", "Kwota w walucie", d.kwota_wal, Jednostka.WALUTA)
    kurs_poczatkowy = r.dana("kurs_poczatkowy", "Kurs początkowy", d.kurs_poczatkowy.kurs, Jednostka.ZL_ZA_WALUTE)
    kurs_zaplaty = r.dana("kurs_zaplaty", "Kurs zapłaty", d.kurs_zaplaty.kurs, Jednostka.ZL_ZA_WALUTE)
    # Każda wartość zaokrągla się do grosza osobno, żeby różnica była różnicą dwóch wartości z bazy.
    surowa_poczatkowa = r.przelicz(
        "wartosc_poczatkowa_surowa",
        "Wartość początkowa przed zaokrągleniem",
        kwota_waluta,
        kurs_poczatkowy,
        przepisy,
    )
    surowa_zaplaty = r.przelicz(
        "wartosc_zaplaty_surowa",
        "Wartość w dniu zapłaty przed zaokrągleniem",
        kwota_waluta,
        kurs_zaplaty,
        przepisy,
    )
    poczatkowa = r.zaokraglij(
        "wartosc_poczatkowa", "Wartość początkowa", surowa_poczatkowa, _ZAOKRAGLENIE_GROSZY, ()
    )
    zaplaty = r.zaokraglij(
        "wartosc_zaplaty", "Wartość w dniu zapłaty", surowa_zaplaty, _ZAOKRAGLENIE_GROSZY, ()
    )
    wyzsza, nizsza = _wyzsza_nizsza(d.rodzaj, poczatkowa, zaplaty)
    dodatnia = r.porownaj(
        "dodatnia", "Różnica jest dodatnia albo zerowa", wyzsza, Relacja.NIE_MNIEJSZE, nizsza, przepisy
    )
    if dodatnia:
        roznica_dodatnia = r.roznica(
            "roznica_dodatnia", "Dodatnia różnica kursowa", wyzsza, nizsza, przepisy=przepisy
        )
        roznica_ujemna = r.zero(
            "roznica_ujemna", "Ujemna różnica kursowa", "Różnica nie jest ujemna.", przepisy
        )
    else:
        roznica_dodatnia = r.zero(
            "roznica_dodatnia", "Dodatnia różnica kursowa", "Różnica nie jest dodatnia.", przepisy
        )
        roznica_ujemna = r.roznica(
            "roznica_ujemna", "Ujemna różnica kursowa", nizsza, wyzsza, przepisy=przepisy
        )
    # Odchylenie powyżej 5 % tylko ostrzega: art. 24c ust. 5 daje organowi prawo wezwania, a kwoty nie zmienia.
    if d.sredni_nbp_zaplaty is not None:
        sredni = r.dana("sredni_nbp", "Kurs średni NBP z dnia zapłaty", d.sredni_nbp_zaplaty, Jednostka.ZL_ZA_WALUTE)
        prog = r.przepis("pit.kurs_odchylenie_prog")
        odchylenie = r.iloczyn("odchylenie", "Dopuszczalne odchylenie", sredni, prog, przepisy=(PIT_24C_5,))
        gorna = r.suma(
            "gorna", "Górna granica", sredni, odchylenie, przepisy=(PIT_24C_5,), jednostka=Jednostka.ZL_ZA_WALUTE
        )
        dolna = r.roznica("dolna", "Dolna granica", sredni, odchylenie, przepisy=(PIT_24C_5,))
        r.porownaj(
            "kurs_za_wysoki",
            "Kurs wyższy od średniego o więcej niż 5 %",
            kurs_zaplaty,
            Relacja.WIEKSZE,
            gorna,
            (PIT_24C_5,),
        )
        r.porownaj(
            "kurs_za_niski",
            "Kurs niższy od średniego o więcej niż 5 %",
            kurs_zaplaty,
            Relacja.MNIEJSZE,
            dolna,
            (PIT_24C_5,),
        )
    return r.wynik(roznica_dodatnia, roznica_ujemna)


PRZELICZENIE_WALUTY = Wybor[DanePrzeliczenia](
    klucz="pit.przeliczenie_waluty",
    od=OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), przelicz_walute, Okno(OD, None)),
        brak_nie_osoba(OD),
    ),
)

ROZNICA_KURSOWA = Wybor[DaneRoznicyKursowej](
    klucz="pit.roznica_kursowa",
    od=OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), roznica_kursowa, Okno(OD, None)),
        brak_nie_osoba(OD),
    ),
)

WYBORY: tuple[Wybor[DanePrzeliczenia] | Wybor[DaneRoznicyKursowej], ...] = (PRZELICZENIE_WALUTY, ROZNICA_KURSOWA)
