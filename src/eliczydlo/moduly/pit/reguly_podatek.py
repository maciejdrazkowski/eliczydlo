"""Podatek roczny z dochodu: skala podatkowa i podatek liniowy, liczone tą samą drogą dla zaliczki, zeznania i doradcy."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.podstawy import PIT_8_1A, PIT_9_1A, PIT_9_2, PIT_27_1, PIT_30C_1
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie, WierszSladu


def podatek_skala(r: Rachunek, d: DanePodatku) -> Obliczenie:
    podstawa = _podstawa(r, d)
    wiersz = r.wiersz_tabeli("pit.skala", kwota=podstawa)
    surowy = _podatek_z_wiersza(r, wiersz, podstawa)
    podatek = r.zaokraglij("podatek", "Podatek", surowy, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))
    return r.wynik(podstawa, podatek)


def podatek_liniowy(r: Rachunek, d: DanePodatku) -> Obliczenie:
    # Dochód opodatkowany liniowo nie łączy się z dochodami na skali, więc odmowa przychodzi przed liczeniem.
    if d.inne_dochody > 0:
        raise _liniowy_nie_laczy()
    podstawa = _podstawa(r, d)
    stawka = r.przepis("pit.liniowy_stawka")
    surowy = r.iloczyn(
        "podatek_przed_zaokragleniem", "Podatek przed zaokrągleniem", podstawa, stawka, przepisy=(PIT_30C_1,)
    )
    podatek = r.zaokraglij("podatek", "Podatek", surowy, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))
    return r.wynik(podstawa, podatek)


def _podstawa(r: Rachunek, d: DanePodatku) -> Kwota:
    dochod = r.dana("dochod", "Dochód z działalności", d.dochod, Jednostka.ZL)
    inne = r.dana("inne_dochody", "Dochody z innych źródeł", d.inne_dochody, Jednostka.ZL)
    odliczenia = r.dana("odliczenia", "Odliczenia po limitach", d.odliczenia, Jednostka.ZL)
    suma = r.suma("suma_dochodow", "Suma dochodów", dochod, inne, przepisy=(PIT_9_1A,))
    po_odliczeniach = r.roznica("po_odliczeniach", "Dochód po odliczeniach", suma, odliczenia)
    zero = r.zero("zero_dochodu", "Zero", "dochód nie może być ujemny", (PIT_9_2,))
    dochod_do_opodatkowania = r.wieksza(
        "dochod_do_opodatkowania", "Dochód do opodatkowania", po_odliczeniach, zero, przepisy=(PIT_9_2,)
    )
    # Podstawę zaokrągla się do złotych, a próg skali porównuje się już z tą zaokrągloną kwotą.
    return r.zaokraglij(
        "podstawa", "Podstawa obliczenia podatku", dochod_do_opodatkowania, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,)
    )


def _podatek_z_wiersza(r: Rachunek, wiersz: WierszSladu, podstawa: Kwota) -> Kwota:
    stawka = wiersz.kwota("stawka")
    match wiersz.kod:
        case "1":
            # Pierwszy przedział: podstawa razy stawka, minus kwota zmniejszająca, ale nie poniżej zera.
            od_podstawy = r.iloczyn(
                "podatek_od_podstawy", "Podatek od podstawy", podstawa, stawka, przepisy=(PIT_27_1,)
            )
            po_zmniejszeniu = r.roznica(
                "podatek_po_zmniejszeniu",
                "Podatek po zmniejszeniu",
                od_podstawy,
                wiersz.kwota("zmniejszenie"),
                przepisy=(PIT_27_1,),
            )
            zero = r.zero("zero_podatku", "Zero", "podatek nie może być ujemny", (PIT_27_1,))
            return r.wieksza(
                "podatek_przed_zaokragleniem",
                "Podatek przed zaokrągleniem",
                po_zmniejszeniu,
                zero,
                przepisy=(PIT_27_1,),
            )
        case "2":
            # Drugi przedział: stała kwota od granicy przedziału i stawka od nadwyżki ponad tę granicę.
            nadwyzka = r.roznica(
                "nadwyzka_ponad_granice",
                "Nadwyżka ponad granicę przedziału",
                podstawa,
                wiersz.kwota("ponad"),
                przepisy=(PIT_27_1,),
            )
            od_nadwyzki = r.iloczyn(
                "podatek_od_nadwyzki", "Podatek od nadwyżki", nadwyzka, stawka, przepisy=(PIT_27_1,)
            )
            return r.suma(
                "podatek_przed_zaokragleniem",
                "Podatek przed zaokrągleniem",
                wiersz.kwota("stala"),
                od_nadwyzki,
                przepisy=(PIT_27_1,),
            )
        case _:
            raise ValueError(f"Tabela pit.skala ma wiersz {wiersz.kod}, którego reguła nie zna.")


def _liniowy_nie_laczy() -> Odmowa:
    return Odmowa(
        "pit.liniowy_nie_laczy",
        "Dochodu opodatkowanego liniowo nie łączy się z dochodami na skali.",
        "Rozlicz pozostałe dochody w osobnym zeznaniu PIT-36 albo PIT-37.",
        pole="inne_dochody",
        przepisy=(PIT_8_1A,),
    )
