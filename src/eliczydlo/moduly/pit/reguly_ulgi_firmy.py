"""Reguły ulg firmy. Ta część ma ulgę na prototyp; kolejne ulgi dopisują się obok."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_ulgi_firmy import DanePrototyp
from eliczydlo.moduly.pit.podstawy import (
    PIT_26GA_1,
    PIT_26GA_3,
    PIT_26GA_4,
    PIT_26GA_5,
    PIT_26GA_9_2,
    PIT_26GA_10,
    PIT_26GA_11,
)
from eliczydlo.moduly.pit.reguly_ulgi_wspolne import kwota_odliczenia_roku, kwota_reszty_roku, rozlicz, zestaw_a
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Podmiot, Wiersz, Wybor

# Stan prawny z tekstu DU/2026/592 działa od 1.04.2026; wcześniejsze dni zostają bez reguły.
OD = date(2026, 4, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.ulga_nie_na_ryczalcie",
    "pit.ulga_u_wspolnika",
)


def ulga_prototyp(r: Rachunek, d: DanePrototyp) -> Obliczenie:
    r.ustal(
        "produkt_z_prac", "Produkt z prac badawczo-rozwojowych", d.produkt_z_prac_br,
        "Odliczenie przysługuje tylko za produkt powstały z prac badawczo-rozwojowych.",
        (PIT_26GA_3, PIT_26GA_4),
    )
    produkcja = r.dana("koszty_produkcji", "Koszty produkcji próbnej", d.koszty_produkcji, Jednostka.ZL)
    wprowadzenie = r.dana("koszty_wprowadzenia", "Koszty wprowadzenia na rynek", d.koszty_wprowadzenia, Jednostka.ZL)
    razem = r.suma("koszty_razem", "Koszty produkcji i wprowadzenia", produkcja, wprowadzenie,
                   przepisy=(PIT_26GA_1,))
    zwrocone = r.dana("zwrocone_lub_odliczone", "Koszty zwrócone albo odliczone", d.zwrocone_lub_odliczone,
                      Jednostka.ZL)
    zwolnione = r.dana("w_dochodzie_zwolnionym", "Koszty w dochodzie zwolnionym", d.w_dochodzie_zwolnionym,
                       Jednostka.ZL)
    do_ulgi = r.roznica("koszty_do_ulgi", "Koszty po wyłączeniach", razem, zwrocone, zwolnione,
                        przepisy=(PIT_26GA_9_2, PIT_26GA_10))
    licznik = r.dana("udzial_licznik", "Licznik udziału w spółce", Decimal(d.udzial_licznik), Jednostka.SZTUKI)
    mianownik = r.dana(
        "udzial_mianownik", "Mianownik udziału w spółce", Decimal(d.udzial_mianownik), Jednostka.SZTUKI
    )
    udzial_koszty = r.iloczyn("koszty_udzial", "Koszty według udziału w spółce", do_ulgi, licznik,
                              przepisy=(PIT_26GA_5,))
    koszty_podatnika = r.iloraz("koszty_podatnika", "Koszty przypadające podatnikowi", udzial_koszty, mianownik,
                                przepisy=(PIT_26GA_5,))
    stawka = r.przepis("pit.ulga_prototyp_stawka")
    kwota_surowa = r.iloczyn("kwota_surowa", "Kwota ulgi przed zaokrągleniem", koszty_podatnika, stawka,
                             przepisy=(PIT_26GA_1,))
    if d.produkt_z_prac_br:
        biezaca = r.zaokraglij("kwota_roku.0", "Kwota ulgi z roku", kwota_surowa, Zaokraglenie.GROSZ_OD_POLOWY,
                               (PIT_26GA_1,))
    else:
        biezaca = r.zero("kwota_roku.0", "Kwota ulgi z roku", "Produkt nie powstał z prac badawczo-rozwojowych.",
                         (PIT_26GA_3,))
    dochod_z = r.dana("dochod_z_dzialalnosci", "Dochód z działalności", d.dochod_z_dzialalnosci, Jednostka.ZL)
    dochod_dostepny = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    limit_stawka = r.przepis("pit.ulga_prototyp_limit")
    limit_surowy = r.iloczyn("limit_surowy", "Limit ulgi przed zaokrągleniem", dochod_z, limit_stawka,
                             przepisy=(PIT_26GA_1,))
    limit_procentowy = r.zaokraglij("limit_procentowy", "Limit ulgi zaokrąglony", limit_surowy,
                                    Zaokraglenie.GROSZ_OD_POLOWY, (PIT_26GA_1,))
    limit = r.mniejsza("limit", "Limit ulgi w roku", limit_procentowy, dochod_dostepny, przepisy=(PIT_26GA_1,))
    dochod_porownywany = r.mniejsza("dochod_porownywany", "Dochód do porównania z kwotą ulgi", dochod_dostepny,
                                    dochod_z, przepisy=(PIT_26GA_1,))
    nizszy = r.porownaj("dochod_nizszy", "Dochód niższy od kwoty ulgi", dochod_porownywany, Relacja.MNIEJSZE,
                        biezaca, (PIT_26GA_11,))
    lata = r.przepis("pit.ulga_prototyp_lata")
    reszty = d.reszty
    # Przepisy milczą o kolejności. Gdy dochód nie pokrywa kwoty roku, najpierw idzie reszta, bo wygasa pierwsza.
    odliczenie = rozlicz(r, reszty, (biezaca,), limit, lata, (PIT_26GA_11,), najpierw_biezace=not nizszy)
    odliczone_w_roku = kwota_odliczenia_roku(r, 0)
    if nizszy:
        przeniesienie = r.suma("do_przeniesienia.0", "Część ulgi przechodząca na kolejne lata",
                               kwota_reszty_roku(r, 0), przepisy=(PIT_26GA_11,))
    else:
        przeniesienie = r.zero(
            "do_przeniesienia.0", "Część ulgi przechodząca na kolejne lata",
            "Część ulgi przepada, bo dochód pokrywał całą kwotę.", (PIT_26GA_11,),
        )
    zapis = r.suma("do_zapisu.0", "Kwota ulgi powstała w tym roku", odliczone_w_roku, przeniesienie,
                   przepisy=(PIT_26GA_11,))
    return r.wynik(odliczenie, przeniesienie, zapis)


def _ulga_prototyp_wiersze() -> tuple[Wiersz[DanePrototyp] | Brak, ...]:
    return zestaw_a(OD, ulga_prototyp)


ULGA_PROTOTYP = Wybor[DanePrototyp](
    klucz="pit.ulga_prototyp",
    od=OD,
    wiersze=_ulga_prototyp_wiersze(),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DanePrototyp], ...] = (ULGA_PROTOTYP,)
