"""Reguły podatku od wypłaty: rodzaj podatku, ryczałt 12 % i zaliczka na PIT według skali z progiem."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane import RodzajPodatku
from eliczydlo.moduly.place.dane_podatek import DaneRodzaju, DaneRyczaltu, DaneZaliczki, WspolneRozliczenie
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.podstawy import (
    OP_63_1,
    PIT_13_7,
    PIT_13_8,
    PIT_18,
    PIT_30_1_5A,
    PIT_31B_1,
    PIT_31B_3,
    PIT_31C_2,
    PIT_31C_3,
    PIT_32_2_1,
    PIT_32_3,
    PIT_41_1,
    PIT_41_2,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie, WierszSladu
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny od początku 2026 roku, tak jak w pozostałych wyborach płac.
OD = date(2026, 1, 1)

_PODSTAWY_RODZAJU: tuple[Podstawa, ...] = (PIT_13_7, PIT_13_8, PIT_18, PIT_30_1_5A)
_ZLECENIE_LUB_DZIELO = (RodzajUmowy.UMOWA_ZLECENIA, RodzajUmowy.UMOWA_O_DZIELO)
_POWOD_W_RAMACH = "Zlecenie albo dzieło z oświadczeniem o działalności nie ma zaliczki."
_POWOD_WNIOSEK = "Wniosek o niepobieranie zaliczek, dochód w roku nie przekracza limitu."
_PIERWSZA_STAWKA = "Podatek od dochodu według pierwszej stawki"


def rodzaj_podatku(r: Rachunek, d: DaneRodzaju) -> Obliczenie:
    rodzaj = _rodzaj(r, d)
    opis = (
        "Należność mieści się w limicie, więc podatek liczy się ryczałtem 12 %."
        if rodzaj is RodzajPodatku.RYCZALT_ART_30
        else "Podatek od wypłaty liczy się zaliczką według skali."
    )
    r.ustal("rodzaj_podatku", "Rodzaj podatku od wypłaty", rodzaj.name, opis, _PODSTAWY_RODZAJU)
    return r.wynik()


def _rodzaj(r: Rachunek, d: DaneRodzaju) -> RodzajPodatku:
    if d.rodzaj is RodzajUmowy.UMOWA_O_PRACE:
        return RodzajPodatku.ZALICZKA
    if d.prawa_autorskie or d.pracownik_platnika:
        return RodzajPodatku.ZALICZKA
    if d.rodzaj in _ZLECENIE_LUB_DZIELO and d.w_ramach_dzialalnosci:
        return RodzajPodatku.ZALICZKA
    if d.naleznosc_nieokreslona:
        if d.naleznosc_umowy is not None:
            raise ValueError("Należność nie może być podana i jednocześnie oznaczona jako nieokreślona.")
        return RodzajPodatku.ZALICZKA
    if d.naleznosc_umowy is None:
        raise Odmowa(
            kod="place.brak_naleznosci_umowy",
            komunikat="Nie wiadomo, jaka należność jest zapisana w umowie.",
            co_dalej="Wpisz ją w umowie albo zaznacz, że umowa jej nie określa.",
            pole="umowa_id",
            przepisy=_PODSTAWY_RODZAJU,
        )
    naleznosc = r.dana("naleznosc_umowy", "Należność zapisana w umowie", d.naleznosc_umowy, Jednostka.ZL)
    limit = r.przepis("place.ryczalt_12_limit")
    miesci = r.porownaj(
        "do_200", "Należność nie więcej niż limit ryczałtu", naleznosc, Relacja.NIE_WIEKSZE, limit,
        (PIT_30_1_5A,),
    )
    return RodzajPodatku.RYCZALT_ART_30 if miesci else RodzajPodatku.ZALICZKA


def ryczalt_12(r: Rachunek, d: DaneRyczaltu) -> Obliczenie:
    przychod = r.dana("przychod", "Przychód z umowy", d.przychod, Jednostka.ZL)
    # Podstawa i podatek zaokrąglają się do pełnych złotych zgodnie z zaokrągleniem z Ordynacji.
    podstawa = r.zaokraglij(
        "podstawa_ryczaltu", "Podstawa ryczałtu do pełnych złotych", przychod, Zaokraglenie.ZLOTY_OD_50_GR,
        (OP_63_1,),
    )
    stawka = r.przepis("place.ryczalt_12_stawka")
    surowy = r.iloczyn("ryczalt_surowy", "Ryczałt przed zaokrągleniem", podstawa, stawka, przepisy=(PIT_30_1_5A,))
    podatek = r.zaokraglij(
        "ryczalt", "Ryczałt do pełnych złotych", surowy, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,),
    )
    return r.wynik(podatek)


def zaliczka(r: Rachunek, d: DaneZaliczki) -> Obliczenie:
    dochod = _dochod(r, d)
    if d.w_ramach_dzialalnosci and d.rodzaj in _ZLECENIE_LUB_DZIELO:
        pomniejszenie = r.zero("pomniejszenie", "Pomniejszenie", _POWOD_W_RAMACH, (PIT_41_2,))
        podatek = r.zero(
            "podatek", "Podatek, zlecenie albo dzieło w ramach działalności", _POWOD_W_RAMACH, (PIT_41_2,),
        )
        return r.wynik(dochod, pomniejszenie, podatek)
    if d.wniosek_31c and not _ponad_limit_31c(r, d, dochod):
        pomniejszenie = r.zero("pomniejszenie", "Pomniejszenie", _POWOD_WNIOSEK, (PIT_31C_2,))
        podatek = r.zero("podatek", "Podatek, wniosek o niepobieranie zaliczek", _POWOD_WNIOSEK, (PIT_31C_2,))
        return r.wynik(dochod, pomniejszenie, podatek)
    skala = r.wiersz_tabeli("pit.skala", kod="1")
    przed = _podatek_przed_pomniejszeniem(r, d, dochod, skala)
    if d.wniosek_31c:
        # Dochód ponad limit wniosku liczy się bez pomniejszenia z kwoty zmniejszającej.
        pomniejszenie = r.zero(
            "pomniejszenie", "Pomniejszenie przy wniosku ponad limit",
            "Przy dochodzie ponad limit wniosku zaliczka liczy się bez pomniejszenia.", (PIT_31C_3,),
        )
    else:
        pomniejszenie = _pomniejszenie(r, d, skala, przed)
    po_pomniejszeniu = r.roznica(
        "podatek_po_pomniejszeniu", "Podatek po pomniejszeniu", przed, pomniejszenie, przepisy=(PIT_31B_1,),
    )
    podatek = r.zaokraglij(
        "podatek", "Podatek do pełnych złotych", po_pomniejszeniu, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,),
    )
    return r.wynik(dochod, pomniejszenie, podatek)


def _dochod(r: Rachunek, d: DaneZaliczki) -> Kwota:
    przychod = r.dana("przychod_opodatkowany", "Przychód opodatkowany", d.przychod_opodatkowany, Jednostka.ZL)
    koszty = r.dana("koszty", "Koszty uzyskania przychodów", d.koszty, Jednostka.ZL)
    skladki = r.dana("skladki_opodatkowane", "Składki opodatkowane", d.skladki_opodatkowane, Jednostka.ZL)
    netto = r.roznica("dochod_netto", "Przychód minus koszty i składki", przychod, koszty, skladki)
    zero = r.zero("zero_dochodu", "Zero", "Dochód nie jest ujemny, więc koszty wyższe od przychodu dają zero.", ())
    nieujemny = r.wieksza("dochod_nieujemny", "Dochód, nie mniej niż zero", netto, zero)
    return r.zaokraglij("dochod", "Dochód do pełnych złotych", nieujemny, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))


def _ponad_limit_31c(r: Rachunek, d: DaneZaliczki, dochod: Kwota) -> bool:
    w_roku = r.dana(
        "dochod_31c_w_roku", "Dochód ze wszystkich umów z zaliczką w roku", d.dochod_31c_w_roku, Jednostka.ZL,
    )
    limit = r.przepis("place.wniosek_31c_limit")
    razem = r.suma("dochod_31c_razem", "Dochód w roku z tą wypłatą", w_roku, dochod, przepisy=(PIT_31C_2,))
    return r.porownaj(
        "ponad_30000", "Dochód w roku z tą wypłatą ponad limit wniosku", razem, Relacja.WIEKSZE, limit,
        (PIT_31C_2,),
    )


def _podatek_przed_pomniejszeniem(r: Rachunek, d: DaneZaliczki, dochod: Kwota, skala: WierszSladu) -> Kwota:
    stawka = skala.kwota("stawka")
    if d.rodzaj is not RodzajUmowy.UMOWA_O_PRACE:
        return r.iloczyn("podatek_od_dochodu", _PIERWSZA_STAWKA, dochod, stawka, przepisy=(PIT_41_1,))
    if d.wspolne is not WspolneRozliczenie.BRAK:
        return r.iloczyn("podatek_od_dochodu", _PIERWSZA_STAWKA, dochod, stawka, przepisy=(PIT_32_3,))
    return _skala_z_progiem(r, d, dochod, skala.kwota("do"), stawka)


def _skala_z_progiem(r: Rachunek, d: DaneZaliczki, dochod: Kwota, prog: Kwota, stawka: Kwota) -> Kwota:
    w_roku = r.dana(
        "dochod_w_roku", "Dochód etatu i zasiłków z wcześniejszych wypłat roku", d.dochod_w_roku, Jednostka.ZL,
    )
    zero = r.zero("zero_progu", "Zero", "Wolny próg nie jest ujemny.", (PIT_32_2_1,))
    pozostalo = r.roznica("prog_pozostaly", "Próg minus dochód z roku", prog, w_roku, przepisy=(PIT_32_2_1,))
    wolny = r.wieksza("prog_wolny", "Wolny próg, nie mniej niż zero", pozostalo, zero, przepisy=(PIT_32_2_1,))
    r.porownaj("przekroczono_prog", "Dochód przekracza wolny próg", dochod, Relacja.WIEKSZE, wolny, (PIT_32_2_1,))
    w_progu = r.mniejsza("dochod_w_progu", "Część dochodu w wolnym progu", dochod, wolny, przepisy=(PIT_32_2_1,))
    nadwyzka = r.roznica("dochod_nadwyzka", "Nadwyżka ponad próg", dochod, w_progu, przepisy=(PIT_32_2_1,))
    stawka_druga = r.wiersz_tabeli("pit.skala", kod="2").kwota("stawka")
    podatek_progu = r.iloczyn(
        "podatek_w_progu", "Podatek od części w progu", w_progu, stawka, przepisy=(PIT_32_2_1,),
    )
    podatek_nadwyzki = r.iloczyn(
        "podatek_nadwyzki", "Podatek od nadwyżki ponad próg", nadwyzka, stawka_druga, przepisy=(PIT_32_2_1,),
    )
    return r.suma(
        "podatek_przed_pomniejszeniem", "Podatek przed pomniejszeniem", podatek_progu, podatek_nadwyzki,
        przepisy=(PIT_32_2_1,),
    )


def _pomniejszenie(r: Rachunek, d: DaneZaliczki, skala: WierszSladu, przed: Kwota) -> Kwota:
    zmniejszenie = skala.kwota("zmniejszenie")
    if d.platnikow_pit2 is None:
        miesieczne = r.zero(
            "pomniejszenie_bez_oswiadczenia", "Pomniejszenie bez oświadczenia PIT-2",
            "Bez oświadczenia PIT-2 zaliczka nie jest pomniejszana.", (PIT_31B_1,),
        )
    else:
        _sprawdz_platnikow(r, d.platnikow_pit2)
        mianownik = r.wiersz_tabeli(
            "place.pomniejszenie_mianownik", kod=str(d.platnikow_pit2),
        ).kwota("mianownik")
        miesieczne = r.iloraz(
            "pomniejszenie_miesieczne", "Kwota zmniejszająca podzielona przez liczbę płatników", zmniejszenie,
            mianownik, przepisy=(PIT_31B_1, PIT_31B_3),
        )
    if d.wspolne is WspolneRozliczenie.DO_PROGU:
        miesiecy = r.dana("miesiecy_w_roku", "Miesięcy w roku", Decimal(12), Jednostka.MIESIACE)
        dodatek = r.iloraz(
            "pomniejszenie_do_progu", "Jedna dwunasta kwoty zmniejszającej przy wspólnym rozliczeniu do progu",
            zmniejszenie, miesiecy, przepisy=(PIT_32_3,),
        )
    else:
        dodatek = r.zero(
            "pomniejszenie_bez_progu", "Brak dodatku przy wspólnym rozliczeniu",
            "Dodatek dotyczy tylko wspólnego rozliczenia do progu.", (PIT_32_3,),
        )
    razem = r.suma("pomniejszenie_miesiaca", "Pomniejszenie za miesiąc", miesieczne, dodatek, przepisy=(PIT_31B_1,))
    zastosowane = r.dana(
        "pomniejszenie_w_miesiacu", "Pomniejszenie już zastosowane w miesiącu", d.pomniejszenie_w_miesiacu,
        Jednostka.ZL,
    )
    pozostalo = r.roznica(
        "pomniejszenie_dostepne", "Pomniejszenie dostępne w miesiącu", razem, zastosowane, przepisy=(PIT_31B_1,),
    )
    zero = r.zero("zero_pomniejszenia", "Zero", "Pomniejszenie nie jest ujemne.", (PIT_31B_1,))
    dostepne = r.wieksza(
        "pomniejszenie_dostepne_nieujemne", "Dostępne, nie mniej niż zero", pozostalo, zero, przepisy=(PIT_31B_1,),
    )
    return r.mniejsza(
        "pomniejszenie", "Pomniejszenie, nie więcej niż podatek", dostepne, przed, przepisy=(PIT_31B_1,),
    )


def _sprawdz_platnikow(r: Rachunek, platnikow: int) -> None:
    kody = {wiersz.kod for wiersz in r.tabela("place.pomniejszenie_mianownik").wiersze}
    if str(platnikow) not in kody:
        raise Odmowa(
            kod="place.platnikow_pit2",
            komunikat="Oświadczenie PIT-2 składa się najwyżej u trzech płatników.",
            co_dalej="Wpisz liczbę płatników od 1 do 3 albo zostaw pole puste.",
            pole="platnikow_pit2",
            przepisy=(PIT_31B_3,),
        )


WYBOR_RODZAJU_PODATKU: Wybor[DaneRodzaju] = Wybor(
    klucz="place.rodzaj_podatku",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=rodzaj_podatku, okno=Okno(OD, None)),),
)

WYBOR_RYCZALTU_12: Wybor[DaneRyczaltu] = Wybor(
    klucz="place.ryczalt_12",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=ryczalt_12, okno=Okno(OD, None)),),
)

WYBOR_ZALICZKI: Wybor[DaneZaliczki] = Wybor(
    klucz="place.zaliczka",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=zaliczka, okno=Okno(OD, None)),),
)
