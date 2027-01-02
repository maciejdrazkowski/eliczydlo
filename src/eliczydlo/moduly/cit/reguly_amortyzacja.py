"""Odpis podatkowy CIT za ratę: metoda liniowa, degresywna i jednorazowa z art. 16a do 16k.

Reguła niczego nie zapisuje. Zapis różnic i wywołania z ewidencji robi `usluga_amortyzacja`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit.dane_amortyzacja import DaneOdpisuCit, DzielnikSezonu, MetodaCit, PodstawaSkladnika
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_16_1_48,
    CIT_16A_1,
    CIT_16B_2_2_B,
    CIT_16D_1,
    CIT_16F_3,
    CIT_16H_1_1,
    CIT_16H_1_3,
    CIT_16I_1,
    CIT_16K_1,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Regula, Wiersz, Wybor

KLUCZ_PROG = "cit.niska_wartosc_prog"
KLUCZ_WSPOLCZYNNIK = "cit.degresywna_wspolczynnik"
KLUCZ_FIRMA_LEASING = "cit.wartosc_firmy_leasing"

# Najstarszy tekst, z którego program zna te fakty, to DU/2025/278, więc wybór obejmuje rata od tej daty.
OD_ODPISU = date(2025, 1, 17)
_OKNO = Okno(OD_ODPISU, None)
# Odmowy form z podstaw mają okno od 18.03.2026, a ten wybór musi pokryć całe okno od 17.01.2025, bez dziury.
_BRAK_RYCZALT = replace(BRAK_RYCZALT, okno=_OKNO)
_BRAK_FORMA = replace(BRAK_FORMA, okno=_OKNO)

KODY_ODMOW: tuple[str, ...] = (
    "cit.odpis_skladnik_nie_podlega",
    "cit.odpis_firma_z_leasingu",
    "cit.odpis_ponad_prog",
    "cit.odpis_miesiac",
    "cit.odpis_degresywna_niedozwolona",
    "cit.odpis_brak_stawki",
    "cit.odpis_brak_dzielnika",
    "cit.odpis_brak_sezonu",
)


def _sprawdz_skladnika(r: Rachunek, d: DaneOdpisuCit) -> None:
    # Bez własności albo uprawnienia i bez kompletu składnik nie jest środkiem trwałym, więc odpisu nie ma.
    if not d.wlasny_lub_uprawniony or not d.kompletny:
        raise Odmowa(
            kod="cit.odpis_skladnik_nie_podlega",
            komunikat="Ten składnik nie podlega amortyzacji podatkowej.",
            co_dalej="Sprawdź tytuł prawny i dzień przyjęcia.",
            pole="wlasny_lub_uprawniony" if not d.wlasny_lub_uprawniony else "kompletny",
            przepisy=(CIT_16A_1,),
        )
    # Uchylenie lit. b nie ma przepisu ochronnego w przeczytanym tekście, więc odpisy kończą się z końcem okresu.
    if d.podstawa is PodstawaSkladnika.FIRMA_Z_LEASINGU and not r.obowiazuje(
        KLUCZ_FIRMA_LEASING, d.poczatek_roku_podatkowego
    ):
        raise Odmowa(
            kod="cit.odpis_firma_z_leasingu",
            komunikat="Od lat rozpoczętych w 2027 r. nie amortyzuje się wartości firmy z leasingu przedsiębiorstwa.",
            co_dalej="Zakończ odpisy podatkowe.",
            pole="podstawa",
            przepisy=(CIT_16B_2_2_B,),
        )


def _odmowa_degresywnej() -> Odmowa:
    return Odmowa(
        kod="cit.odpis_degresywna_niedozwolona",
        komunikat="Tej metody nie wolno użyć dla tego składnika lub współczynnika.",
        co_dalej="Wybierz metodę liniową.",
        pole="metoda",
        przepisy=(CIT_16K_1,),
    )


def _odpis_jednorazowy(r: Rachunek, d: DaneOdpisuCit, wartosc: Kwota, suma: Kwota) -> Kwota:
    prog = r.przepis(KLUCZ_PROG)
    if not r.porownaj(
        "wartosc_nie_wyzsza_niz_prog",
        "Wartość początkowa nie wyższa niż próg",
        wartosc,
        Relacja.NIE_WIEKSZE,
        prog,
        (CIT_16D_1, CIT_16F_3),
    ):
        raise Odmowa(
            kod="cit.odpis_ponad_prog",
            komunikat="Jednorazowy odpis jest możliwy do 10 000 zł.",
            co_dalej="Wybierz metodę liniową albo degresywną.",
            pole="wartosc_poczatkowa",
            przepisy=(CIT_16D_1, CIT_16F_3),
        )
    # Odpis jednorazowy wolno ująć w miesiącu oddania albo w następnym, więc rata musi na to miesiąc nachodzić.
    miesiac_nastepny = r.poczatek_nastepnego_miesiaca(
        "miesiac_po_oddaniu", "Pierwszy dzień miesiąca po oddaniu", d.oddano, (CIT_16F_3,)
    )
    koniec_nastepnego = r.koniec_miesiaca(
        "koniec_miesiaca_po_oddaniu", "Ostatni dzień miesiąca po oddaniu", miesiac_nastepny, (CIT_16F_3,)
    )
    miesiac_oddania = d.oddano.replace(day=1)
    rata_od_przed_koncem = r.porownaj_dni(
        "rata_zaczyna_sie_do_konca",
        "Rata zaczyna się nie później niż w miesiącu po oddaniu",
        d.rata.od,
        Relacja.NIE_WIEKSZE,
        koniec_nastepnego,
        (CIT_16F_3,),
    )
    rata_konczy_po_oddaniu = r.porownaj_dni(
        "rata_konczy_sie_po_oddaniu",
        "Rata kończy się nie wcześniej niż w miesiącu oddania",
        miesiac_oddania,
        Relacja.NIE_WIEKSZE,
        d.rata.do,
        (CIT_16F_3,),
    )
    if not (rata_od_przed_koncem and rata_konczy_po_oddaniu):
        raise Odmowa(
            kod="cit.odpis_miesiac",
            komunikat="Jednorazowy odpis ujmuje się w miesiącu oddania albo następnym.",
            co_dalej="Wybierz właściwy miesiąc.",
            pole="rata",
            przepisy=(CIT_16F_3,),
        )
    return r.roznica("odpis", "Odpis jednorazowy", wartosc, suma, przepisy=(CIT_16D_1, CIT_16F_3))


def _wspolczynnik(r: Rachunek, d: DaneOdpisuCit) -> Kwota:
    if d.wspolczynnik is None:
        raise _odmowa_degresywnej()
    wspolczynnik = r.dana("wspolczynnik", "Współczynnik degresywny", d.wspolczynnik, Jednostka.ULAMEK)
    maksimum = r.przepis(KLUCZ_WSPOLCZYNNIK)
    jeden = r.dana("jeden", "Współczynnik nie niższy niż 1", Decimal(1), Jednostka.ULAMEK)
    nie_nizszy = r.porownaj(
        "nie_nizszy_niz_jeden",
        "Współczynnik nie niższy niż 1",
        jeden,
        Relacja.NIE_WIEKSZE,
        wspolczynnik,
        (CIT_16K_1,),
    )
    nie_wyzszy = r.porownaj(
        "nie_wyzszy_niz_maksimum",
        "Współczynnik nie wyższy niż w przepisie",
        wspolczynnik,
        Relacja.NIE_WIEKSZE,
        maksimum,
        (CIT_16K_1,),
    )
    if not (nie_nizszy and nie_wyzszy):
        raise _odmowa_degresywnej()
    return wspolczynnik


def _roczna_degresywna(
    r: Rachunek, d: DaneOdpisuCit, wartosc: Kwota, stawka: Kwota, start: date
) -> Kwota:
    if d.samochod_osobowy:
        raise _odmowa_degresywnej()
    wspolczynnik = _wspolczynnik(r, d)
    # Pierwszy rok używania to rok, w którym zaczynają się odpisy. Wtedy liczy się od pełnej wartości.
    if start >= d.poczatek_roku_podatkowego:
        pierwszy_rok = r.iloczyn(
            "roczna_pierwszy_rok",
            "Roczna kwota degresywna w pierwszym roku",
            wartosc,
            stawka,
            wspolczynnik,
            przepisy=(CIT_16K_1,),
        )
        return pierwszy_rok
    suma_na_poczatek = r.dana(
        "suma_odpisow_na_poczatek_roku",
        "Odpisy na początek roku",
        d.suma_odpisow_na_poczatek_roku,
        Jednostka.ZL,
    )
    baza = r.roznica(
        "baza_degresji", "Wartość po odpisach na początek roku", wartosc, suma_na_poczatek, przepisy=(CIT_16K_1,)
    )
    degresywna = r.iloczyn(
        "roczna_degresywna", "Roczna kwota degresywna", baza, stawka, wspolczynnik, przepisy=(CIT_16K_1,)
    )
    liniowa = r.iloczyn("roczna_liniowa_porownanie", "Roczna kwota liniowa", wartosc, stawka, przepisy=(CIT_16I_1,))
    # Gdy degresywna wychodzi niżej niż liniowa, obowiązuje liniowa, a przy równości zostaje degresywna.
    return r.wieksza(
        "roczna_degresywna_albo_liniowa", "Roczna kwota odpisu", degresywna, liniowa, przepisy=(CIT_16K_1,)
    )


def _w_sezonie(miesiac: int, od: int, do: int) -> bool:
    # Sezon może przechodzić przez koniec roku, np. od listopada do lutego.
    if od <= do:
        return od <= miesiac <= do
    return miesiac >= od or miesiac <= do


def _zawieszony(miesiac: Okres, okna: tuple[Okno, ...]) -> bool:
    # Miesiąc zawieszenia i miesiąc wznowienia mają odpis, więc zawieszenie musi zacząć się przed pierwszym dniem miesiąca.
    return any(okno.od < miesiac.od and (okno.do is None or okno.do >= miesiac.do) for okno in okna)


def _sezon(d: DaneOdpisuCit) -> tuple[int, int] | None:
    if d.sezon_od is None and d.sezon_do is None:
        return None
    if d.sezon_od is None or d.sezon_do is None:
        raise Odmowa(
            kod="cit.odpis_brak_sezonu",
            komunikat="Sezon podaje miesiąc początku i miesiąc końca.",
            co_dalej="Wpisz oba miesiące sezonu.",
            pole="sezon_od",
            przepisy=(CIT_16H_1_3,),
        )
    return d.sezon_od, d.sezon_do


def _miesiace_raty(r: Rachunek, d: DaneOdpisuCit, start: date) -> tuple[Kwota, Kwota]:
    """Liczba miesięcy raty z odpisem i dzielnik roczny. Zwraca je jako kwoty, żeby trafiły do śladu."""
    sezon = _sezon(d)
    if sezon is not None and d.dzielnik_sezonu is None:
        raise Odmowa(
            kod="cit.odpis_brak_dzielnika",
            komunikat="Trzeba wybrać sposób liczenia odpisu sezonowego.",
            co_dalej="Wybierz liczbę miesięcy sezonu albo 12.",
            pole="dzielnik_sezonu",
            przepisy=(CIT_16H_1_3,),
        )
    liczone = 0
    zawieszone = 0
    for miesiac in d.rata.miesiace():
        if miesiac.od < start or (d.zakonczono is not None and miesiac.od > d.zakonczono):
            continue
        if sezon is not None and not _w_sezonie(miesiac.od.month, sezon[0], sezon[1]):
            continue
        if _zawieszony(miesiac, d.zawieszenia):
            zawieszone += 1
        else:
            liczone += 1
    if sezon is not None and d.dzielnik_sezonu is DzielnikSezonu.MIESIACE_SEZONU:
        dzielnik = (sezon[1] - sezon[0]) % 12 + 1
    else:
        dzielnik = 12
    liczba_kwota = r.dana("miesiace_raty", "Miesiące z odpisem w racie", Decimal(liczone), Jednostka.MIESIACE)
    r.dana("miesiace_zawieszone", "Miesiące zawieszenia bez odpisu", Decimal(zawieszone), Jednostka.MIESIACE)
    dzielnik_kwota = r.dana("dzielnik", "Dzielnik odpisu rocznego", Decimal(dzielnik), Jednostka.MIESIACE)
    return liczba_kwota, dzielnik_kwota


def _odpis_okresowy(r: Rachunek, d: DaneOdpisuCit, wartosc: Kwota, suma: Kwota, start: date) -> Kwota:
    if d.stawka is None:
        raise Odmowa(
            kod="cit.odpis_brak_stawki",
            komunikat="Brakuje stawki amortyzacji.",
            co_dalej="Ustal stawkę w kartotece.",
            pole="stawka",
            przepisy=(CIT_16I_1,),
        )
    stawka = r.dana("stawka", "Stawka amortyzacji", d.stawka, Jednostka.ULAMEK)
    if d.metoda is MetodaCit.DEGRESYWNA:
        roczna = _roczna_degresywna(r, d, wartosc, stawka, start)
    else:
        roczna = r.iloczyn("roczna_liniowa", "Roczna kwota liniowa", wartosc, stawka, przepisy=(CIT_16I_1,))
    liczba, dzielnik = _miesiace_raty(r, d, start)
    rata = r.proporcja("rata", "Rata za okres", roczna, liczba, dzielnik, przepisy=(CIT_16H_1_3,))
    pozostalo = r.roznica("pozostalo", "Wartość do zamortyzowania", wartosc, suma, przepisy=(CIT_16H_1_1,))
    nie_wieksza = r.mniejsza("rata_nie_wieksza", "Rata nie większa niż pozostało", rata, pozostalo,
                             przepisy=(CIT_16H_1_1,))
    return r.zaokraglij("odpis", "Odpis podatkowy", nie_wieksza, Zaokraglenie.GROSZ_OD_POLOWY, (CIT_16H_1_1,))


def _nkup(r: Rachunek, d: DaneOdpisuCit, odpis: Kwota, wartosc: Kwota) -> Kwota:
    # Część sfinansowana z dochodów nie jest kosztem, więc odpis trzeba o nią pomniejszyć.
    czesc = r.dana("czesc_sfinansowana", "Część sfinansowana z dochodów", d.czesc_sfinansowana, Jednostka.ZL)
    surowy = r.proporcja("nkup_surowy", "Odpis sfinansowany przed zaokrągleniem", odpis, czesc, wartosc,
                         przepisy=(CIT_16_1_48,))
    return r.zaokraglij("nkup", "Odpis niepodatkowy", surowy, Zaokraglenie.GROSZ_OD_POLOWY, (CIT_16_1_48,))


def odpis_podatkowy(r: Rachunek, d: DaneOdpisuCit) -> Obliczenie:
    """Odpis podatkowy za ratę i jego część niepodatkowa, art. 16a do 16k. Wyniki: `odpis` i `nkup`."""
    _sprawdz_skladnika(r, d)
    start = r.poczatek_nastepnego_miesiaca(
        "poczatek_odpisow", "Pierwszy miesiąc odpisów", d.wprowadzono, (CIT_16H_1_1,)
    )
    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa", d.wartosc_poczatkowa, Jednostka.ZL)
    suma = r.dana("suma_odpisow", "Odpisy dotychczas", d.suma_odpisow, Jednostka.ZL)
    if d.metoda is MetodaCit.JEDNORAZOWA_NISKA_WARTOSC:
        odpis = _odpis_jednorazowy(r, d, wartosc, suma)
    else:
        odpis = _odpis_okresowy(r, d, wartosc, suma, start)
    nkup = _nkup(r, d, odpis, wartosc)
    return r.wynik(odpis, nkup)


def _wiersze[D](regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    return (
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,)),
            regula=regula,
            okno=_OKNO,
        ),
        _BRAK_RYCZALT,
        _BRAK_FORMA,
    )


WYBOR_ODPIS_PODATKOWY: Wybor[DaneOdpisuCit] = Wybor(
    klucz="cit.odpis_podatkowy", od=OD_ODPISU, wiersze=_wiersze(odpis_podatkowy)
)

WYBORY: tuple[Wybor[DaneOdpisuCit], ...] = (WYBOR_ODPIS_PODATKOWY,)
