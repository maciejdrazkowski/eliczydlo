"""Fundusz Pracy i FS właściciela za miesiąc: próg miesięczny, wiek, zwolnienie i stawki z przepisów."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.zus.dane_fundusze import DaneFunduszy, Plec
from eliczydlo.moduly.zus.podstawy import (
    FGSP_9,
    FGSP_10,
    FS_4_1A,
    FS_5_2,
    RPZ_259_1,
    RPZ_259_1_PKT4_LIT_O,
    RPZ_259_2,
    RPZ_261,
    RPZ_265_1,
    SUS_32_2,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny od 1.01.2026, tak jak pozostałe wybory składek za miesiąc.
OD = date(2026, 1, 1)


def fundusze_wlasciciela(r: Rachunek, d: DaneFunduszy) -> Obliczenie:
    # Właściciel nie jest pracownikiem, więc FGŚP za niego nie wchodzi w rachunek.
    fgsp = r.zero(
        "fgsp", "Składka na FGŚP za właściciela", "Właściciel nie jest pracownikiem.", (FGSP_9, FGSP_10),
    )
    if not d.er_obowiazkowe:
        fp_fs = r.zero(
            "fp_fs", "Fundusz Pracy i FS", "Brak obowiązkowych emerytalnego i rentowego: bez FP i FS.", (RPZ_265_1,),
        )
        return r.wynik(fp_fs, fgsp)
    if d.dni_podstawy == 0:
        fp_fs = r.zero(
            "fp_fs", "Fundusz Pracy i FS", "Za ten miesiąc nie ma dni obowiązkowych E i R.", (RPZ_265_1, RPZ_259_1),
        )
        return r.wynik(fp_fs, fgsp)
    if d.zwolniony:
        fp_fs = r.zero(
            "fp_fs", "Fundusz Pracy i FS", "Miesiąc zwolniony z opłacania składek.",
            (RPZ_259_1_PKT4_LIT_O, FS_4_1A, SUS_32_2),
        )
        return r.wynik(fp_fs, fgsp)

    if d.plec is None or d.data_urodzenia is None:
        # Bez płci albo daty urodzenia nie znamy wieku, więc rachunek idzie dalej, a ustalenie mówi, że zwolnienia wiekiem nie sprawdzono.
        r.ustal(
            "wiek_nieznany", "Wiek nieznany", True,
            "Brak płci albo daty urodzenia: zwolnienia wiekiem nie sprawdzono.", (RPZ_261,),
        )
    else:
        wiek = r.przepis(_klucz_wieku(d.plec))
        dzien_wieku = r.przesun(
            "wiek_osiagniety", "Dzień osiągnięcia wieku", d.data_urodzenia, wiek, (RPZ_261,),
        )
        # Wiek osiągnięty najpóźniej pierwszego dnia miesiąca zwalnia z funduszy cały miesiąc.
        if r.porownaj_dni(
            "bez_fp_ze_wzgledu_na_wiek", "Wiek osiągnięty do pierwszego dnia miesiąca", dzien_wieku,
            Relacja.NIE_WIEKSZE, d.miesiac.od, (RPZ_261,),
        ):
            fp_fs = r.zero(
                "fp_fs", "Fundusz Pracy i FS", "Wiek zwalnia z Funduszu Pracy i FS.", (RPZ_261,),
            )
            return r.wynik(fp_fs, fgsp)

    dni_miesiaca = (d.miesiac.do - d.miesiac.od).days + 1
    minimalne = r.przepis("rdzen.minimalne_wynagrodzenie")
    dni_podstawy = r.dana("dni_podstawy", "Dni obowiązkowych E i R", Decimal(d.dni_podstawy), Jednostka.DNI)
    dni_w_miesiacu = r.dana("dni_miesiaca", "Dni w miesiącu", Decimal(dni_miesiaca), Jednostka.DNI)
    prog_surowy = r.proporcja(
        "prog_miesiaca_surowy", "Próg przeliczony na dni podstawy", minimalne, dni_podstawy, dni_w_miesiacu,
        (RPZ_259_1,),
    )
    # Próg zaokrąglony do grosza, bo tak liczy tabela F opisu (F-08: 1550,3226 daje 1550,32, równo z podstawą).
    # Bez tego podstawa 1550,32 byłaby poniżej progu i wynik zero. Wątpliwość zapisana w opis.toml.
    prog = r.zaokraglij(
        "prog_miesiaca", "Próg miesięczny Funduszu Pracy", prog_surowy, Zaokraglenie.GROSZ_OD_POLOWY, (),
    )

    podstawa_er = r.dana("podstawa_er", "Podstawa emerytalnej i rentowej", d.podstawa_er, Jednostka.ZL)
    inne = r.dana("inne_podstawy", "Podstawy E i R z innych tytułów w miesiącu", d.inne_podstawy, Jednostka.ZL)
    podstawa_laczna = r.suma(
        "podstawa_laczna", "Podstawa E i R razem z innymi tytułami", podstawa_er, inne, przepisy=(RPZ_259_1,),
    )
    if r.porownaj(
        "podstawa_ponizej_minimum", "Podstawa razem poniżej progu", podstawa_laczna, Relacja.MNIEJSZE, prog,
        (RPZ_259_2,),
    ):
        fp_fs = r.zero(
            "fp_fs", "Fundusz Pracy i FS", "Podstawa razem jest poniżej progu minimalnego wynagrodzenia.",
            (RPZ_259_2,),
        )
        return r.wynik(fp_fs, fgsp)

    fp = r.przepis("rdzen.fp_stawka")
    fs = r.przepis("rdzen.fs_stawka")
    stopa = r.suma(
        "stopa_laczna", "Stawka FP i FS razem", fp, fs, przepisy=(FS_5_2,), jednostka=Jednostka.ULAMEK,
    )
    surowa = r.iloczyn("fp_fs_surowy", "FP i FS przed zaokrągleniem", podstawa_er, stopa, przepisy=(FS_5_2,))
    # Jedno zaokrąglenie na końcu, bo FS art. 5 ust. 2 liczy składkę od całej podstawy.
    fp_fs = r.zaokraglij("fp_fs", "Fundusz Pracy i FS", surowa, Zaokraglenie.GROSZ_OD_POLOWY, ())
    return r.wynik(fp_fs, fgsp)


def _klucz_wieku(plec: Plec) -> str:
    match plec:
        case Plec.KOBIETA:
            return "rdzen.fp_wiek_kobiety"
        case Plec.MEZCZYZNA:
            return "rdzen.fp_wiek_mezczyzny"
        case _:
            assert_never(plec)


WYBOR_FUNDUSZE_WLASCICIELA: Wybor[DaneFunduszy] = Wybor(
    klucz="zus.fundusze_wlasciciela",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=fundusze_wlasciciela, okno=Okno(OD, None)),),
)
