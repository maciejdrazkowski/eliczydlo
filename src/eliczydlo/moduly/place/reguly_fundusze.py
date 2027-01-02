"""Fundusze od wypłaty: Fundusz Pracy, FS i FGŚP, zwolnienia z wieku i czasowe, próg miesięczny i stawki z przepisów."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place.dane import Plec
from eliczydlo.moduly.place.dane_fundusze import DaneFunduszy
from eliczydlo.moduly.place.dane_umowa import ZwolnienieFp
from eliczydlo.moduly.place.podstawy import (
    FGSP_9,
    FGSP_9B_2,
    FGSP_10,
    FS_5_2,
    RPZ_2_28,
    RPZ_259_1,
    RPZ_259_2,
    RPZ_259_3,
    RPZ_261,
    RPZ_262_1,
    RPZ_262_2,
    RPZ_263,
    RPZ_265_1,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Stan prawny od początku 2026 roku, tak jak w pozostałych wyborach płac.
OD = date(2026, 1, 1)
OKNO = Okno(OD, None)


def fundusze_osoby_fizycznej(r: Rachunek, d: DaneFunduszy) -> Obliczenie:
    # Osoba fizyczna płaci fundusze jako pracodawca, a pracodawcą jest dopiero ta, która zatrudnia pracownika.
    r.ustal(
        "zatrudnia_pracownika", "Zatrudnia co najmniej jednego pracownika", d.zatrudnia_pracownika,
        "Osoba fizyczna jest pracodawcą, gdy zatrudnia co najmniej jednego pracownika.", (RPZ_2_28,),
    )
    return licz_fundusze(r, d, d.zatrudnia_pracownika)


def fundusze(r: Rachunek, d: DaneFunduszy) -> Obliczenie:
    # Spółka jest jednostką organizacyjną, więc płaci fundusze bez względu na zatrudnienie.
    return licz_fundusze(r, d, True)


def licz_fundusze(r: Rachunek, d: DaneFunduszy, fp_mozliwy: bool) -> Obliczenie:
    if not d.obowiazkowe_er:
        # Powołanie, uczeń i dzieło nie mają obowiązkowych emerytalnego i rentowego, więc nie ma też progu.
        powod = "Brak obowiązkowych ubezpieczeń emerytalnego i rentowego: bez funduszy."
        fp_fs = r.zero("fp_fs", "Fundusz Pracy i FS", powod, (RPZ_265_1,))
        fgsp = r.zero("fgsp", "Fundusz Gwarantowanych Świadczeń Pracowniczych", powod, (FGSP_10,))
        podstawa_do_progu = r.zero("podstawa_do_progu", "Podstawa do progu", powod, (RPZ_265_1,))
        return r.wynik(fp_fs, fgsp, podstawa_do_progu)

    # Miesiąc wypłaty liczy się od pierwszego dnia, więc wiek osiągnięty w jego trakcie zwalnia od następnego miesiąca.
    pierwszy = date(r.dzien.year, r.dzien.month, 1)
    wiek = r.przepis(_klucz_wieku(d.plec))
    dzien_wieku = r.przesun(
        "dzien_osiagniecia_wieku", "Dzień osiągnięcia wieku zwolnienia", d.data_urodzenia, wiek, (RPZ_261, FGSP_9B_2),
    )
    zwolniony_wiekiem = r.porownaj_dni(
        "zwolniony_wiekiem", "Wiek zwalnia z funduszy w miesiącu wypłaty", dzien_wieku, Relacja.NIE_WIEKSZE, pierwszy,
        (RPZ_261, FGSP_9B_2),
    )
    przepisy_zwolnienia = None if d.zwolnienie is None else _zwolnienie_czasowe(r, d, d.zwolnienie, pierwszy)

    # Podstawa do progu liczy się także przy zwolnieniu, bo następna wypłata miesiąca potrzebuje jej do progu.
    podstawa = r.dana("podstawa", "Podstawa wypłaty", d.podstawa, Jednostka.ZL)
    dni = _dni_przeliczenia(r, d)
    podstawa_do_progu = _podstawa_do_progu(r, podstawa, dni)

    if zwolniony_wiekiem:
        return _wynik_bez_funduszy(
            r, podstawa_do_progu, "Wiek zwalnia z funduszy w miesiącu wypłaty.", (RPZ_261, FGSP_9B_2),
        )
    if przepisy_zwolnienia is not None:
        return _wynik_bez_funduszy(
            r, podstawa_do_progu, "Zwolnienie czasowe trwa w miesiącu wypłaty.", przepisy_zwolnienia,
        )

    podstawa_wczesniej = r.dana(
        "podstawa_wczesniej", "Podstawa z innych wypłat miesiąca", d.podstawa_wczesniej, Jednostka.ZL,
    )
    fp_fs_wczesniej = r.dana("fp_fs_wczesniej", "Fundusz Pracy i FS z innych wypłat miesiąca", d.fp_fs_wczesniej, Jednostka.ZL)
    fgsp_wczesniej = r.dana("fgsp_wczesniej", "FGŚP z innych wypłat miesiąca", d.fgsp_wczesniej, Jednostka.ZL)
    fp_fs = _fp_fs(r, d, podstawa, podstawa_wczesniej, fp_fs_wczesniej, dni, fp_mozliwy)
    fgsp = _fgsp(r, podstawa, podstawa_wczesniej, fgsp_wczesniej)
    return r.wynik(fp_fs, fgsp, podstawa_do_progu)


def _klucz_wieku(plec: Plec) -> str:
    match plec:
        case Plec.KOBIETA:
            return "rdzen.fp_wiek_kobiety"
        case Plec.MEZCZYZNA:
            return "rdzen.fp_wiek_mezczyzny"
        case _:
            assert_never(plec)


def _kod_zwolnienia(zwolnienie: ZwolnienieFp) -> str:
    match zwolnienie:
        case ZwolnienieFp.POWROT_Z_URLOPU:
            return "powrot_z_urlopu"
        case ZwolnienieFp.BEZROBOTNY_50:
            return "bezrobotny_50"
        case ZwolnienieFp.BEZROBOTNY_DO_30:
            return "bezrobotny_do_30"
        case _:
            assert_never(zwolnienie)


def _podstawy_zwolnienia(zwolnienie: ZwolnienieFp) -> tuple[Podstawa, ...]:
    match zwolnienie:
        case ZwolnienieFp.POWROT_Z_URLOPU:
            return (RPZ_263,)
        case ZwolnienieFp.BEZROBOTNY_50:
            return (RPZ_262_1,)
        case ZwolnienieFp.BEZROBOTNY_DO_30:
            return (RPZ_262_2,)
        case _:
            assert_never(zwolnienie)


def _zwolnienie_czasowe(
    r: Rachunek, d: DaneFunduszy, zwolnienie: ZwolnienieFp, pierwszy: date,
) -> tuple[Podstawa, ...] | None:
    # Zwolnienie liczy się od pierwszego dnia miesiąca po zdarzeniu, więc bez daty nie ma z czego go policzyć.
    przepisy = _podstawy_zwolnienia(zwolnienie)
    if d.zwolnienie_data is None:
        raise Odmowa(
            "place.zwolnienie_fp_bez_daty",
            "Zwolnienie z Funduszu Pracy nie ma daty zdarzenia.",
            "Wpisz w umowie datę powrotu z urlopu albo zawarcia umowy.",
            pole="zwolnienie_data",
            przepisy=przepisy,
        )
    zdarzenie = d.zwolnienie_data
    poczatek = r.poczatek_nastepnego_miesiaca(
        "zwolnienie_poczatek", "Pierwszy dzień miesiąca po zdarzeniu", zdarzenie, przepisy,
    )
    wiersz = r.wiersz_tabeli("place.zwolnienie_fp_okres", kod=_kod_zwolnienia(zwolnienie))
    koniec = r.przesun(
        "zwolnienie_koniec", "Koniec zwolnienia z Funduszu Pracy", poczatek, wiersz.kwota("miesiace"), przepisy,
    )
    trwa_od = r.porownaj_dni(
        "zwolnienie_trwa_od", "Zwolnienie zaczęło się przed miesiącem wypłaty albo w nim", poczatek,
        Relacja.NIE_WIEKSZE, pierwszy, przepisy,
    )
    przed_koncem = r.porownaj_dni(
        "zwolnienie_przed_koncem", "Miesiąc wypłaty jest przed końcem zwolnienia", pierwszy, Relacja.MNIEJSZE, koniec,
        przepisy,
    )
    if trwa_od and przed_koncem:
        return przepisy
    return None


def _dni_przeliczenia(r: Rachunek, d: DaneFunduszy) -> tuple[Kwota, Kwota] | None:
    # Przeliczenie na dni dotyczy tylko stawki miesięcznej, której tytuł trwał część miesiąca.
    dni_tytulu_dane = d.dni_tytulu
    if not d.stawka_miesieczna or dni_tytulu_dane is None:
        return None
    dni_miesiaca = r.dana("dni_miesiaca", "Dni w miesiącu", Decimal(d.dni_miesiaca), Jednostka.DNI)
    dni_tytulu = r.dana("dni_tytulu", "Dni tytułu w miesiącu", Decimal(dni_tytulu_dane), Jednostka.DNI)
    return dni_miesiaca, dni_tytulu


def _podstawa_do_progu(r: Rachunek, podstawa: Kwota, dni: tuple[Kwota, Kwota] | None) -> Kwota:
    if dni is None:
        return r.suma("podstawa_do_progu", "Podstawa do progu", podstawa)
    dni_miesiaca, dni_tytulu = dni
    surowa = r.proporcja(
        "podstawa_do_progu_surowa", "Podstawa przeliczona na dni miesiąca", podstawa, dni_miesiaca, dni_tytulu,
        (RPZ_259_2,),
    )
    return r.zaokraglij("podstawa_do_progu", "Podstawa do progu", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (RPZ_259_2,))


def _wynik_bez_funduszy(
    r: Rachunek, podstawa_do_progu: Kwota, powod: str, przepisy: tuple[Podstawa, ...],
) -> Obliczenie:
    fp_fs = r.zero("fp_fs", "Fundusz Pracy i FS", powod, przepisy)
    fgsp = r.zero("fgsp", "Fundusz Gwarantowanych Świadczeń Pracowniczych", powod, przepisy)
    return r.wynik(fp_fs, fgsp, podstawa_do_progu)


def _prog_fp(r: Rachunek, d: DaneFunduszy, dni: tuple[Kwota, Kwota] | None) -> Kwota:
    minimalne = r.przepis("rdzen.minimalne_wynagrodzenie")
    wczesniej = r.dana("do_progu_wczesniej", "Do progu wcześniej w miesiącu", d.do_progu_wczesniej, Jednostka.ZL)
    zero = r.dana("zero", "Zero", Decimal(0), Jednostka.ZL)
    odjemniki: tuple[Kwota, ...]
    if d.podstawa_inni_platnicy is None:
        przepisy_progu: tuple[Podstawa, ...] = (RPZ_259_2,)
        odjemniki = (wczesniej,)
    else:
        inni = r.dana(
            "podstawa_inni_platnicy", "Podstawa u innych płatników w miesiącu", d.podstawa_inni_platnicy, Jednostka.ZL,
        )
        przepisy_progu = (RPZ_259_2, RPZ_259_3)
        odjemniki = (wczesniej, inni)
    surowy = r.roznica(
        "brakuje_do_progu_surowy", "Minimalne wynagrodzenie minus wypłaty i oświadczenie", minimalne, *odjemniki,
        przepisy=przepisy_progu,
    )
    brakuje = r.wieksza("brakuje_do_progu", "Brakuje do progu, nie mniej niż zero", surowy, zero, przepisy=przepisy_progu)
    if dni is None:
        return brakuje
    dni_miesiaca, dni_tytulu = dni
    surowy_prog = r.proporcja(
        "prog_fp_surowy", "Próg przeliczony na dni tytułu", brakuje, dni_tytulu, dni_miesiaca, (RPZ_259_2,),
    )
    return r.zaokraglij("prog_fp", "Próg FP w tej wypłacie", surowy_prog, Zaokraglenie.GROSZ_OD_POLOWY, (RPZ_259_2,))


def _fp_fs(
    r: Rachunek,
    d: DaneFunduszy,
    podstawa: Kwota,
    podstawa_wczesniej: Kwota,
    fp_fs_wczesniej: Kwota,
    dni: tuple[Kwota, Kwota] | None,
    fp_mozliwy: bool,
) -> Kwota:
    if not fp_mozliwy:
        return r.zero(
            "fp_fs", "Fundusz Pracy i FS", "Osoba fizyczna bez pracowników nie jest pracodawcą, więc bez FP i FS.",
            (RPZ_2_28, RPZ_259_1),
        )
    prog = _prog_fp(r, d, dni)
    osiaga = r.porownaj(
        "podstawa_osiaga_prog", "Podstawa wypłaty osiąga próg", podstawa, Relacja.NIE_MNIEJSZE, prog, (RPZ_259_2,),
    )
    if not osiaga:
        return r.zero(
            "fp_fs", "Fundusz Pracy i FS", "Podstawa nie osiąga progu minimalnego wynagrodzenia.", (RPZ_259_2,),
        )
    # Stawki czyta się dopiero tutaj, gdy składka jest należna, więc zwolnienie nie wymaga stawki na dany rok.
    fp = r.przepis("rdzen.fp_stawka")
    fs = r.przepis("rdzen.fs_stawka")
    stawki = r.suma("stawki_fp_fs", "Stawki FP i FS razem", fp, fs, przepisy=(FS_5_2,))
    razem = r.suma("podstawa_fp_fs", "Podstawa z tej i wcześniejszych wypłat", podstawa, podstawa_wczesniej, przepisy=(RPZ_265_1,))
    surowa = r.iloczyn("fp_fs_surowy", "FP i FS przed zaokrągleniem", razem, stawki, przepisy=(RPZ_265_1, FS_5_2))
    zaokraglona = r.zaokraglij(
        "fp_fs_miesiac", "FP i FS w miesiącu", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (RPZ_265_1, FS_5_2),
    )
    return r.roznica("fp_fs", "Fundusz Pracy i FS", zaokraglona, fp_fs_wczesniej, przepisy=(RPZ_265_1, FS_5_2))


def _fgsp(r: Rachunek, podstawa: Kwota, podstawa_wczesniej: Kwota, fgsp_wczesniej: Kwota) -> Kwota:
    # FGŚP nie ma progu miesięcznego ani warunku zatrudnienia pracownika, bo art. 10 obejmuje zleceniobiorców z obowiązkowymi E i R.
    stawka = r.przepis("rdzen.fgsp_stawka")
    razem = r.suma(
        "podstawa_fgsp", "Podstawa FGŚP z tej i wcześniejszych wypłat", podstawa, podstawa_wczesniej, przepisy=(FGSP_9,),
    )
    surowa = r.iloczyn("fgsp_surowy", "FGŚP przed zaokrągleniem", razem, stawka, przepisy=(FGSP_9, FGSP_10))
    zaokraglona = r.zaokraglij(
        "fgsp_miesiac", "FGŚP w miesiącu", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (FGSP_9, FGSP_10),
    )
    return r.roznica("fgsp", "FGŚP", zaokraglona, fgsp_wczesniej, przepisy=(FGSP_9, FGSP_10))


WYBOR_FUNDUSZY: Wybor[DaneFunduszy] = Wybor(
    klucz="place.fundusze",
    od=OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG,)), fundusze_osoby_fizycznej, OKNO),
        Wiersz(Gdy(forma=(Forma.SPOLKA_CYWILNA, Forma.SPOLKA_ZOO)), fundusze, OKNO),
    ),
    dotyczy=(Podmiot.FIRMA,),
)
