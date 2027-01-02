"""Reguła składki zdrowotnej pracownika, zleceniobiorcy i osoby powołanej: obniżenie do zaliczki z 2021 r."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place.dane_zdrowotna import BezObnizenia, DaneSkladkiZdrowotnej, RodzajZaliczki, Zaliczka2021
from eliczydlo.moduly.place.podstawy import (
    OP_63_1,
    PIT_2021_27_1,
    PIT_2021_32_3,
    ROZ_SKLADEK_5_2,
    ZDR_79_1,
    ZDR_81_6,
    ZDR_81_8_11A,
    ZDR_83_1,
    ZDR_83_2,
    ZDR_83_2A,
    ZDR_83_2B,
    ZDR_83_3_PKT_4,
    ZDR_83_3_PKT_5,
    ZDR_83_3_PKT_6,
    ZDR_85_17A,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Ustawa zdrowotna w tekście DU/2025/1461 ma stan prawny 25.09.2025, od niego działa obniżenie do zaliczki.
OD = date(2025, 9, 25)
OKNO = Okno(OD, None)


def skladka_zdrowotna(r: Rachunek, d: DaneSkladkiZdrowotnej) -> Obliczenie:
    _sprawdz(d)
    zero = r.dana("zero", "Zero", Decimal(0), Jednostka.ZL)
    przychod = r.dana("przychod", "Przychód z tytułu w miesiącu", d.przychod, Jednostka.ZL)
    skladki = r.dana(
        "skladki_ubezpieczonego", "Składki społeczne ubezpieczonego w miesiącu", d.skladki_ubezpieczonego, Jednostka.ZL,
    )
    potracono = r.dana(
        "potracono_wczesniej", "Składka zdrowotna potrącona wcześniej w miesiącu", d.potracono_wczesniej, Jednostka.ZL,
    )

    # Osoba powołana ma podstawę pomniejszoną o składki tylko według art. 81 ust. 8 pkt 11a, nie według ust. 6.
    przepis_podstawy = ZDR_81_8_11A if d.zaliczka is BezObnizenia.POWOLANIE else ZDR_81_6
    podstawa = r.roznica(
        "podstawa_zdrowotna", "Podstawa składki zdrowotnej", przychod, skladki, przepisy=(przepis_podstawy,),
    )
    stawka = r.przepis("rdzen.zdrowotna_stawka")
    surowa = r.iloczyn("skladka_surowa", "Składka przed zaokrągleniem", podstawa, stawka, przepisy=(ZDR_79_1,))
    pelna = r.zaokraglij(
        "skladka_pelna", "Składka w pełnej wysokości", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (ROZ_SKLADEK_5_2,),
    )
    skladka = _po_obnizeniu(r, d.zaliczka, pelna, zero)
    do_potracenia = r.roznica(
        "zdrowotna_do_potracenia", "Składka zdrowotna do potrącenia", skladka, potracono,
    )
    return r.wynik(podstawa, skladka, do_potracenia)


def _po_obnizeniu(r: Rachunek, zaliczka: Zaliczka2021 | BezObnizenia, pelna: Kwota, zero: Kwota) -> Kwota:
    match zaliczka:
        case Zaliczka2021():
            zal = _zaliczka_2021(r, zaliczka, zero)
            nizsza = r.mniejsza(
                "skladka_nizsza", "Niższa z składki i zaliczki z 2021 r.", pelna, zal, przepisy=(ZDR_83_1, ZDR_83_2A),
            )
            return r.zaokraglij(
                "skladka_zdrowotna", "Składka zdrowotna", nizsza, Zaokraglenie.GROSZ_OD_POLOWY, (ROZ_SKLADEK_5_2,),
            )
        case BezObnizenia.POWOLANIE:
            return r.suma("skladka_zdrowotna", "Składka zdrowotna", pelna, przepisy=(ZDR_83_1, ZDR_85_17A))
        case BezObnizenia.RYCZALT:
            return r.suma("skladka_zdrowotna", "Składka zdrowotna", pelna, przepisy=(ZDR_83_3_PKT_6,))
        case BezObnizenia.UMOWA_MIEDZYNARODOWA:
            return r.suma("skladka_zdrowotna", "Składka zdrowotna", pelna, przepisy=(ZDR_83_3_PKT_4,))
        case BezObnizenia.WNIOSEK_ART_32_UST_6:
            return r.suma("skladka_zdrowotna", "Składka zdrowotna", pelna, przepisy=(ZDR_83_3_PKT_5,))
        case BezObnizenia.INNE_ZWOLNIENIE:
            return r.zero(
                "skladka_zdrowotna", "Składka zdrowotna", "przychód wolny od podatku, bez zaliczki", (ZDR_83_2,),
            )
        case _:
            assert_never(zaliczka)


def _zaliczka_2021(r: Rachunek, z: Zaliczka2021, zero: Kwota) -> Kwota:
    przychod = r.dana("zaliczka_przychod", "Przychód do zaliczki u tego płatnika", z.przychod, Jednostka.ZL)
    koszty = r.dana("zaliczka_koszty", "Koszty uzyskania przychodów do zaliczki", z.koszty, Jednostka.ZL)
    skladki = r.dana("zaliczka_skladki", "Składki odliczane od dochodu", z.skladki, Jednostka.ZL)
    przed = r.dana(
        "dochod_przed_miesiacem", "Dochód z wcześniejszych list roku", z.dochod_przed_miesiacem, Jednostka.ZL,
    )
    surowy = r.roznica(
        "dochod_surowy_2021", "Dochód przed zaokrągleniem", przychod, koszty, skladki, przepisy=(ZDR_83_2B,),
    )
    dochod = r.wieksza("dochod_2021", "Dochód, nie mniej niż zero", surowy, zero, przepisy=(ZDR_83_2B,))
    # Tekst ustawy zdrowotnej nie podaje zaokrąglenia podstawy zaliczki, więc stosuje się zasadę z Ordynacji.
    podstawa = r.zaokraglij(
        "podstawa_2021", "Podstawa zaliczki w pełnych złotych", dochod, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,),
    )
    match z.rodzaj:
        case RodzajZaliczki.ART_41:
            stawka = r.przepis("place.pit2021_stawka_i")
            return r.iloczyn("zaliczka_2021", "Zaliczka z 2021 r.", podstawa, stawka, przepisy=(PIT_2021_27_1,))
        case RodzajZaliczki.ART_32:
            return _zaliczka_art_32(r, z, podstawa, przed, zero)
        case _:
            assert_never(z.rodzaj)


def _zaliczka_art_32(r: Rachunek, z: Zaliczka2021, podstawa: Kwota, przed: Kwota, zero: Kwota) -> Kwota:
    stawka_i = r.przepis("place.pit2021_stawka_i")
    stawka_ii = r.przepis("place.pit2021_stawka_ii")
    prog = r.przepis("place.pit2021_prog")
    miejsce_surowe = r.roznica(
        "miejsce_w_progu_surowe", "Miejsce w progu przed zaokrągleniem", prog, przed, przepisy=(PIT_2021_27_1,),
    )
    miejsce = r.wieksza(
        "miejsce_w_progu", "Miejsce w progu, nie mniej niż zero", miejsce_surowe, zero, przepisy=(PIT_2021_27_1,),
    )
    w_progu = r.mniejsza("podstawa_w_progu", "Podstawa w pierwszym progu", podstawa, miejsce, przepisy=(PIT_2021_27_1,))
    ponad = r.roznica("podstawa_ponad_prog", "Podstawa ponad próg", podstawa, w_progu, przepisy=(PIT_2021_27_1,))
    podatek_w_progu = r.iloczyn(
        "podatek_w_progu", "Podatek od podstawy w progu", w_progu, stawka_i, przepisy=(PIT_2021_27_1,),
    )
    podatek_ponad = r.iloczyn(
        "podatek_ponad_prog", "Podatek od podstawy ponad próg", ponad, stawka_ii, przepisy=(PIT_2021_27_1,),
    )
    podatek = r.suma("podatek_2021", "Podatek z 2021 r.", podatek_w_progu, podatek_ponad, przepisy=(PIT_2021_27_1,))
    zaliczka = podatek
    if z.pit2 and r.porownaj(
        "pit2_dochod_ponizej_progu", "Dochód z wcześniejszych list poniżej progu", przed, Relacja.MNIEJSZE, prog,
        (PIT_2021_32_3,),
    ):
        kwota_zmniejszajaca = r.przepis("place.pit2021_kwota_zmniejszajaca")
        miesiace = r.przepis("place.miesiace_w_roku")
        miesieczna = r.iloraz(
            "pomniejszenie_miesieczne", "Kwota zmniejszająca w miesiącu", kwota_zmniejszajaca, miesiace,
            przepisy=(PIT_2021_32_3,),
        )
        zaliczka = r.roznica(
            "zaliczka_po_pomniejszeniu", "Zaliczka po pomniejszeniu", podatek, miesieczna, przepisy=(PIT_2021_32_3,),
        )
    return r.wieksza(
        "zaliczka_2021", "Zaliczka z 2021 r., nie mniej niż zero", zaliczka, zero, przepisy=(PIT_2021_32_3,),
    )


def _sprawdz(d: DaneSkladkiZdrowotnej) -> None:
    kwoty: list[tuple[str, Decimal]] = [
        ("przychod", d.przychod),
        ("skladki_ubezpieczonego", d.skladki_ubezpieczonego),
        ("potracono_wczesniej", d.potracono_wczesniej),
    ]
    if isinstance(d.zaliczka, Zaliczka2021):
        kwoty += [
            ("zaliczka.przychod", d.zaliczka.przychod),
            ("zaliczka.koszty", d.zaliczka.koszty),
            ("zaliczka.skladki", d.zaliczka.skladki),
            ("zaliczka.dochod_przed_miesiacem", d.zaliczka.dochod_przed_miesiacem),
        ]
    for pole, kwota in kwoty:
        if kwota < 0:
            raise Odmowa(
                "place.kwota_zdrowotnej_ujemna",
                "Kwoty do składki zdrowotnej nie mogą być ujemne.",
                "Popraw kwotę w pozycji listy.",
                pole=pole,
            )
    if d.zaliczka is BezObnizenia.POWOLANIE and d.skladki_ubezpieczonego != 0:
        raise Odmowa(
            "place.powolanie_ze_skladkami",
            "Osoba powołana nie ma składek społecznych z tego tytułu.",
            "Usuń składki społeczne z tej pozycji.",
            pole="skladki_ubezpieczonego",
        )
    if d.skladki_ubezpieczonego > d.przychod:
        raise Odmowa(
            "place.skladki_wieksze_od_przychodu",
            "Składki społeczne są większe niż przychód.",
            "Popraw składki albo przychód w pozycji listy.",
            pole="skladki_ubezpieczonego",
        )


WYBOR_SKLADKI_ZDROWOTNEJ: Wybor[DaneSkladkiZdrowotnej] = Wybor(
    klucz="place.skladka_zdrowotna",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=skladka_zdrowotna, okno=OKNO),),
)
