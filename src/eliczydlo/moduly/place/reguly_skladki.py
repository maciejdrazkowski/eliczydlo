"""Reguła składek społecznych wypłaty: limit roczny, chorobowa z limitem dobrowolnej, wypadkowa i FEP w miesiącu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane import Objecie
from eliczydlo.moduly.place.dane_skladki import DaneSkladek
from eliczydlo.moduly.place.podstawy import (
    DRA_5_2,
    FEP_36_2,
    FEP_36_3,
    SUS_16_3,
    SUS_19_1,
    SUS_19_5,
    SUS_20_2,
    SUS_20_3,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

OD = date(2026, 1, 1)


def skladki_spoleczne(r: Rachunek, d: DaneSkladek) -> Obliczenie:
    zero = r.dana("zero", "Zero", Decimal(0), Jednostka.ZL)
    podstawa = r.dana("podstawa", "Podstawa wypłaty", d.podstawa, Jednostka.ZL)

    # Roczny limit liczy się z podstaw już zużytych w roku, także z wcześniejszych wypłat tej listy.
    limit_roczny = r.przepis("rdzen.roczny_limit_podstawy")
    w_roku = r.dana("podstawa_er_w_roku", "Podstawa emerytalna i rentowa w roku", d.podstawa_er_w_roku, Jednostka.ZL)
    if d.podstawa_er_inni_platnicy is None:
        zuzyte = r.suma("zuzyte", "Podstawa w roku, razem", w_roku, przepisy=(SUS_19_1,))
    else:
        inni = r.dana(
            "podstawa_er_inni_platnicy", "Podstawa u innych płatników w roku", d.podstawa_er_inni_platnicy, Jednostka.ZL,
        )
        zuzyte = r.suma("zuzyte", "Podstawa w roku, razem", w_roku, inni, przepisy=(SUS_19_1,))
    pozostalo_surowo = r.roznica(
        "pozostalo_surowo", "Limit minus podstawa w roku", limit_roczny, zuzyte, przepisy=(SUS_19_1,),
    )
    pozostalo = r.wieksza("pozostalo", "Pozostało do limitu rocznego", pozostalo_surowo, zero, przepisy=(SUS_19_1,))
    r.porownaj(
        "przekroczono_limit", "Podstawa przekracza pozostały limit", podstawa, Relacja.WIEKSZE, pozostalo,
        (SUS_19_1, SUS_19_5),
    )

    if d.emerytalne_rentowe is Objecie.BRAK:
        podstawa_er = r.zero(
            "podstawa_er", "Podstawa emerytalna i rentowa", "Brak ubezpieczeń emerytalnego i rentowego.", (),
        )
    else:
        podstawa_er = r.mniejsza(
            "podstawa_er", "Podstawa emerytalna i rentowa", podstawa, pozostalo, przepisy=(SUS_19_1, SUS_19_5),
        )
    wczesniej = d.wczesniej
    wcz_podstawa_er = r.dana(
        "wczesniej_podstawa_er", "Podstawa emerytalna i rentowa wcześniej w miesiącu", wczesniej.podstawa_er,
        Jednostka.ZL,
    )
    podstawa_er_miesiaca = r.suma(
        "podstawa_er_miesiaca", "Podstawa emerytalna i rentowa w miesiącu", wcz_podstawa_er, podstawa_er,
        przepisy=(SUS_19_1,),
    )

    if d.emerytalne_rentowe is Objecie.BRAK:
        emerytalna_ub = r.zero(
            "emerytalna_ubezpieczony", "Składka emerytalna ubezpieczonego", "Brak ubezpieczenia emerytalnego.", (),
        )
        emerytalna_pl = r.zero(
            "emerytalna_platnik", "Składka emerytalna płatnika", "Brak ubezpieczenia emerytalnego.", (),
        )
        rentowa_ub = r.zero("rentowa_ubezpieczony", "Składka rentowa ubezpieczonego", "Brak ubezpieczenia rentowego.", ())
        rentowa_pl = r.zero("rentowa_platnik", "Składka rentowa płatnika", "Brak ubezpieczenia rentowego.", ())
    else:
        stawka_emerytalna = r.przepis("rdzen.stawka_emerytalna")
        udzial_emerytalny = r.przepis("place.emerytalna_udzial_ubezpieczonego")
        emerytalna_ub = _skladka(
            r, "emerytalna_ubezpieczony", "Składka emerytalna ubezpieczonego", podstawa_er_miesiaca,
            wczesniej.emerytalna_ubezpieczony, stawka_emerytalna, udzial_emerytalny,
        )
        emerytalna_pl = _skladka(
            r, "emerytalna_platnik", "Składka emerytalna płatnika", podstawa_er_miesiaca,
            wczesniej.emerytalna_platnik, stawka_emerytalna, udzial_emerytalny,
        )
        rentowa_ub = _skladka(
            r, "rentowa_ubezpieczony", "Składka rentowa ubezpieczonego", podstawa_er_miesiaca,
            wczesniej.rentowa_ubezpieczony, r.przepis("place.rentowa_ubezpieczony"),
        )
        rentowa_pl = _skladka(
            r, "rentowa_platnik", "Składka rentowa płatnika", podstawa_er_miesiaca,
            wczesniej.rentowa_platnik, r.przepis("place.rentowa_platnik"),
        )

    podstawa_chorobowa, chorobowa = _chorobowa(r, d, podstawa, zero)
    podstawa_wypadkowa, wypadkowa = _wypadkowa(r, d, podstawa)
    fep = _fep(r, d, podstawa_er_miesiaca)

    skladki_ubezpieczonego = r.suma(
        "skladki_ubezpieczonego", "Składki ubezpieczonego", emerytalna_ub, rentowa_ub, chorobowa,
    )
    skladki_platnika = r.suma(
        "skladki_platnika", "Składki płatnika", emerytalna_pl, rentowa_pl, wypadkowa, fep,
    )
    return r.wynik(
        podstawa_er, podstawa_chorobowa, podstawa_wypadkowa,
        emerytalna_ub, emerytalna_pl, rentowa_ub, rentowa_pl, chorobowa, wypadkowa, fep,
        skladki_ubezpieczonego, skladki_platnika,
    )


def _chorobowa(r: Rachunek, d: DaneSkladek, podstawa: Kwota, zero: Kwota) -> tuple[Kwota, Kwota]:
    if d.chorobowe is Objecie.BRAK:
        brak = "Brak ubezpieczenia chorobowego."
        return (
            r.zero("podstawa_chorobowa", "Podstawa chorobowa", brak, ()),
            r.zero("chorobowa", "Składka chorobowa", brak, ()),
        )
    wczesniej = d.wczesniej
    wcz_podstawa = r.dana(
        "wczesniej_podstawa_chorobowa", "Podstawa chorobowa wcześniej w miesiącu", wczesniej.podstawa_chorobowa,
        Jednostka.ZL,
    )
    if d.chorobowe is Objecie.DOBROWOLNE:
        # Dobrowolne chorobowe ma limit: 250 % prognozy minus to, co już użyto w miesiącu (art. 20 ust. 3).
        prognoza = r.przepis("rdzen.prognozowane_wynagrodzenie")
        krotnosc = r.przepis("rdzen.krotnosc_limitu_chorobowej")
        limit = r.iloczyn("limit_chorobowej", "Limit podstawy chorobowej dobrowolnej", prognoza, krotnosc, przepisy=(SUS_20_3,))
        wolny_surowy = r.roznica(
            "wolny_limit_chorobowej_surowy", "Limit chorobowej minus podstawa w miesiącu", limit, wcz_podstawa,
            przepisy=(SUS_20_3,),
        )
        wolny = r.wieksza("wolny_limit_chorobowej", "Wolny limit chorobowej", wolny_surowy, zero, przepisy=(SUS_20_3,))
        r.porownaj(
            "ponad_limit_chorobowej", "Podstawa przekracza wolny limit chorobowej", podstawa, Relacja.WIEKSZE, wolny,
            (SUS_20_3,),
        )
        podstawa_chorobowa = r.mniejsza(
            "podstawa_chorobowa", "Podstawa chorobowa w wypłacie", podstawa, wolny, przepisy=(SUS_20_3,),
        )
    else:
        # Dla obowiązkowego chorobowego nie ma limitu rocznego ani miesięcznego (art. 20 ust. 2).
        podstawa_chorobowa = r.suma("podstawa_chorobowa", "Podstawa chorobowa w wypłacie", podstawa, przepisy=(SUS_20_2,))
    podstawa_miesiaca = r.suma(
        "podstawa_chorobowa_miesiaca", "Podstawa chorobowa w miesiącu", wcz_podstawa, podstawa_chorobowa,
        przepisy=(SUS_20_2,),
    )
    stawka = r.przepis("rdzen.stawka_chorobowa")
    chorobowa = _skladka(
        r, "chorobowa", "Składka chorobowa", podstawa_miesiaca, wczesniej.chorobowa, stawka, przepisy=(SUS_20_2,),
    )
    return podstawa_chorobowa, chorobowa


def _wypadkowa(r: Rachunek, d: DaneSkladek, podstawa: Kwota) -> tuple[Kwota, Kwota]:
    if not d.wypadkowe:
        brak = "Brak ubezpieczenia wypadkowego."
        return r.zero("podstawa_wypadkowa", "Podstawa wypadkowa", brak, ()), r.zero("wypadkowa", "Składka wypadkowa", brak, ())
    if d.stopa_wypadkowa is None:
        # DaneSkladek odrzuca ten przypadek w __post_init__, więc tu to tylko zawężenie typu.
        raise ValueError("Składka wypadkowa wymaga stopy płatnika.")
    stopa = r.dana("stopa_wypadkowa", "Stopa składki wypadkowej płatnika", d.stopa_wypadkowa, Jednostka.ULAMEK)
    # Składka wypadkowa idzie w całości na płatnika i nie ma limitu rocznego (art. 16 ust. 3, art. 20 ust. 2).
    podstawa_wypadkowa = r.suma("podstawa_wypadkowa", "Podstawa wypadkowa w wypłacie", podstawa, przepisy=(SUS_16_3,))
    wcz_podstawa = r.dana(
        "wczesniej_podstawa_wypadkowa", "Podstawa wypadkowa wcześniej w miesiącu", d.wczesniej.podstawa_wypadkowa,
        Jednostka.ZL,
    )
    podstawa_miesiaca = r.suma(
        "podstawa_wypadkowa_miesiaca", "Podstawa wypadkowa w miesiącu", wcz_podstawa, podstawa_wypadkowa,
        przepisy=(SUS_16_3,),
    )
    wypadkowa = _skladka(
        r, "wypadkowa", "Składka wypadkowa płatnika", podstawa_miesiaca, d.wczesniej.wypadkowa, stopa,
        przepisy=(SUS_16_3,),
    )
    return podstawa_wypadkowa, wypadkowa


def _fep(r: Rachunek, d: DaneSkladek, podstawa_er_miesiaca: Kwota) -> Kwota:
    if not d.fep:
        return r.zero("fep", "Składka na FEP", "Brak składki na FEP.", ())
    stopa = r.przepis("place.fep_stopa")
    return _skladka(
        r, "fep", "Składka na FEP", podstawa_er_miesiaca, d.wczesniej.fep, stopa, przepisy=(FEP_36_2, FEP_36_3),
    )


def _skladka(
    r: Rachunek,
    klucz: str,
    nazwa: str,
    podstawa_miesiaca: Kwota,
    wczesniej: Decimal,
    *mnozniki: Kwota,
    przepisy: tuple[Podstawa, ...] = (),
) -> Kwota:
    # Składkę liczy się od podstawy całego miesiąca i zaokrągla, a od wyniku odejmuje to, co już wpisano w tym miesiącu.
    surowa = r.iloczyn(f"{klucz}_surowa", f"{nazwa} przed zaokrągleniem", podstawa_miesiaca, *mnozniki, przepisy=przepisy)
    zaokraglona = r.zaokraglij(
        f"{klucz}_miesiac", f"{nazwa} w miesiącu", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (DRA_5_2,),
    )
    wczesniej_kwota = r.dana(f"{klucz}_wczesniej", f"{nazwa} wcześniej w miesiącu", wczesniej, Jednostka.ZL)
    return r.roznica(klucz, nazwa, zaokraglona, wczesniej_kwota, przepisy=(DRA_5_2,))


OKNO = Okno(OD, None)

SKLADKI_SPOLECZNE: Wybor[DaneSkladek] = Wybor(
    klucz="place.skladki_spoleczne",
    od=OD,
    wiersze=(Wiersz(Gdy(), skladki_spoleczne, OKNO),),
    dotyczy=(Podmiot.FIRMA,),
)
