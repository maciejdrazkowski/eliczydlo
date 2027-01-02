"""Odpis liniowy, jednorazowy do progu i suma raty (art. 22f ust. 3, art. 22h ust. 1 do 4 ustawy o PIT)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.kpir.dane_srodki import (
    DaneOdpisu,
    DaneOdpisuDoProgu,
    DaneRaty,
    PodzialSezonu,
)
from eliczydlo.moduly.kpir.podstawy import (
    PIT_22C_5,
    PIT_22D_1,
    PIT_22F_3,
    PIT_22H_1_1,
    PIT_22H_1_3,
    PIT_22H_1_4,
)
from eliczydlo.moduly.kpir.reguly_srodki_wspolne import odpisy_pit
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Wybor

# Pierwszy dzień, od którego program zna brzmienie art. 22f i 22h, na których opierają się odpisy.
OD_ODPISOW = date(2025, 1, 9)

KODY_ODMOW: tuple[str, ...] = (
    "kpir.odpisy_ponad_wartosc",
    "kpir.odpis_ponad_prog",
    "kpir.odpis_poza_miesiacem",
)


def _zawieszony(miesiac: Okres, okno: Okno) -> bool:
    # Zawieszenie wyłącza miesiąc tylko wtedy, gdy zaczęło się przed nim i trwa co najmniej do jego końca.
    # Miesiąc, w którym zawieszono, jeszcze się liczy, bo przepis zaczyna od miesiąca następnego.
    return okno.od < miesiac.od and (okno.do is None or okno.do >= miesiac.do)


def _w_sezonie(sezon_od: int, sezon_do: int, miesiac: int) -> bool:
    if sezon_od <= sezon_do:
        return sezon_od <= miesiac <= sezon_do
    # Sezon przechodzący przez grudzień, np. od listopada do marca.
    return miesiac >= sezon_od or miesiac <= sezon_do


def _liczba_miesiecy_sezonu(sezon_od: int, sezon_do: int) -> int:
    return (sezon_do - sezon_od) % 12 + 1


def miesiace_i_dzielnik(r: Rachunek, d: DaneOdpisu) -> tuple[Kwota, Kwota]:
    """Liczba miesięcy odpisu i dzielnik roczny, wspólne dla odpisu liniowego i degresywnego."""
    poczatek = r.poczatek_nastepnego_miesiaca(
        "poczatek_odpisow", "Pierwszy dzień następnego miesiąca po wprowadzeniu", d.data_wprowadzenia,
        (PIT_22H_1_1, PIT_22H_1_4),
    )
    liczba = 0
    for miesiac in d.okres.miesiace():
        etykieta = f"{miesiac.od.year}-{miesiac.od.month:02d}"
        if not r.porownaj_dni(
            f"rozpoczety.{etykieta}", "Miesiąc przypada od początku odpisu", miesiac.od, Relacja.NIE_MNIEJSZE,
            poczatek, (PIT_22H_1_1,),
        ):
            continue
        if d.koniec is not None and not r.porownaj_dni(
            f"przed_koncem.{etykieta}", "Miesiąc zdarzenia jeszcze się liczy", miesiac.od, Relacja.NIE_WIEKSZE,
            d.koniec, (PIT_22H_1_1,),
        ):
            continue
        if d.sezon_od is not None and d.sezon_do is not None and not _w_sezonie(
            d.sezon_od, d.sezon_do, miesiac.od.month,
        ):
            continue
        zawieszone = [okno for okno in d.zawieszenia if _zawieszony(miesiac, okno)]
        if zawieszone:
            r.ustal(
                f"zawieszony.{etykieta}", "Miesiąc objęty zawieszeniem działalności", True,
                "Składnik nie jest używany w tym miesiącu", (PIT_22C_5,),
            )
            continue
        liczba += 1
    miesiace = r.dana("miesiace_odpisu", "Miesiące odpisu", Decimal(liczba), Jednostka.MIESIACE)
    if d.podzial_sezonu is PodzialSezonu.MIESIACE_SEZONU:
        if d.sezon_od is None or d.sezon_do is None:
            raise ValueError("Odpis sezonowy bez miesięcy sezonu to błąd programu.")
        liczba_sezonu = _liczba_miesiecy_sezonu(d.sezon_od, d.sezon_do)
        r.ustal(
            "sezon", "Miesiące sezonu według numerów miesięcy", f"{d.sezon_od}-{d.sezon_do}",
            f"Sezon liczy {liczba_sezonu} miesięcy", (PIT_22H_1_3,),
        )
        dzielnik = r.dana("miesiace_sezonu", "Miesiące sezonu", Decimal(liczba_sezonu), Jednostka.MIESIACE)
    else:
        dzielnik = r.przepis("kpir.miesiace_w_roku", jako="dzielnik")
    return miesiace, dzielnik


def odpis_liniowy(r: Rachunek, d: DaneOdpisu) -> Obliczenie:
    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa", d.wartosc_poczatkowa, Jednostka.ZL)
    suma = r.dana("suma_odpisow", "Suma odpisów przed okresem", d.suma_odpisow, Jednostka.ZL)
    if not r.porownaj(
        "suma_nie_wieksza", "Suma odpisów nie przekracza wartości początkowej", suma, Relacja.NIE_WIEKSZE, wartosc,
        (PIT_22H_1_1,),
    ):
        raise Odmowa(
            "kpir.odpisy_ponad_wartosc",
            "Suma odpisów jest większa niż wartość początkowa.",
            "Popraw odpisy sprzed programu albo wystornuj błędny odpis.",
            pole="suma_odpisow",
            przepisy=(PIT_22H_1_1,),
        )
    miesiace, dzielnik = miesiace_i_dzielnik(r, d)
    if miesiace.wartosc == 0:
        return r.wynik(r.zero("odpis", "Odpis za okres", "Żaden miesiąc okresu nie wchodzi do odpisu.", (PIT_22H_1_1,)))
    stawka = r.dana("stawka", "Stawka roczna", d.stawka, Jednostka.ULAMEK)
    wspolczynnik = r.dana("wspolczynnik", "Współczynnik podwyższenia", d.wspolczynnik, Jednostka.ULAMEK)
    roczny = r.iloczyn("odpis_roczny", "Odpis roczny", wartosc, stawka, wspolczynnik, przepisy=(PIT_22H_1_1,))
    za_miesiace = r.iloczyn("odpis_za_miesiace", "Roczny odpis razy miesiące", roczny, miesiace, przepisy=(PIT_22H_1_1,))
    surowy = r.iloraz("odpis_surowy", "Odpis przed zaokrągleniem", za_miesiace, dzielnik, przepisy=(PIT_22H_1_1,))
    rata = r.zaokraglij("rata", "Rata zaokrąglona do groszy", surowy, Zaokraglenie.GROSZ_OD_POLOWY, ())
    pozostalo = r.roznica("pozostalo", "Pozostało do odpisania", wartosc, suma, przepisy=(PIT_22H_1_1,))
    odpis = r.mniejsza("odpis", "Odpis, nie więcej niż pozostało", rata, pozostalo, przepisy=(PIT_22H_1_1,))
    return r.wynik(odpis)


def odpis_do_progu(r: Rachunek, d: DaneOdpisuDoProgu) -> Obliczenie:
    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa", d.wartosc_poczatkowa, Jednostka.ZL)
    prog = r.przepis("kpir.prog_amortyzacji", jako="prog")
    if not r.porownaj(
        "do_progu", "Wartość nie przekracza progu", wartosc, Relacja.NIE_WIEKSZE, prog, (PIT_22D_1, PIT_22F_3),
    ):
        raise Odmowa(
            "kpir.odpis_ponad_prog",
            "Jednorazowy odpis dotyczy składników do progu z ustawy.",
            "Wybierz inną metodę amortyzacji.",
            pole="wartosc_poczatkowa",
            przepisy=(PIT_22F_3,),
        )
    pierwszy = date(d.data_przyjecia.year, d.data_przyjecia.month, 1)
    nastepny = r.poczatek_nastepnego_miesiaca(
        "nastepny_miesiac", "Pierwszy dzień następnego miesiąca", d.data_przyjecia, (PIT_22F_3,),
    )
    # Jednorazowo wolno w miesiącu oddania do używania albo w następnym, nie w innym.
    dozwolony = d.okres.od in (pierwszy, nastepny)
    r.ustal("miesiac", "Okres jest miesiącem oddania albo następnym", dozwolony, "Miesiąc odpisu wg przepisu", (PIT_22F_3,))
    if not dozwolony:
        raise Odmowa(
            "kpir.odpis_poza_miesiacem",
            "Jednorazowy odpis jest możliwy tylko w miesiącu oddania do używania albo w następnym.",
            "Wybierz jeden z tych miesięcy.",
            pole="miesiac",
            przepisy=(PIT_22F_3,),
        )
    suma = r.dana("suma_odpisow", "Suma odpisów przed okresem", d.suma_odpisow, Jednostka.ZL)
    odpis = r.roznica("odpis", "Odpis jednorazowy", wartosc, suma, przepisy=(PIT_22F_3,))
    return r.wynik(odpis)


def odpis_raty(r: Rachunek, d: DaneRaty) -> Obliczenie:
    if not d.czesci:
        raise ValueError("Rata bez części to błąd programu.")
    kwoty = [
        r.z_obliczenia(f"czesc.{numer}", f"Odpis części {numer + 1}", czesc.obliczenie, "odpis")
        for numer, czesc in enumerate(d.czesci)
    ]
    odpis = r.suma("odpis", "Odpis raty", *kwoty, przepisy=(PIT_22H_1_1,))
    return r.wynik(odpis)


WYBOR_ODPISU_LINIOWEGO = Wybor[DaneOdpisu](
    klucz="kpir.odpis_liniowy",
    od=OD_ODPISOW,
    wiersze=odpisy_pit(odpis_liniowy, Okno(OD_ODPISOW, None)),
)
WYBOR_ODPISU_DO_PROGU = Wybor[DaneOdpisuDoProgu](
    klucz="kpir.odpis_do_progu",
    od=OD_ODPISOW,
    wiersze=odpisy_pit(odpis_do_progu, Okno(OD_ODPISOW, None)),
)
WYBOR_ODPISU_RATY = Wybor[DaneRaty](
    klucz="kpir.odpis_raty",
    od=OD_ODPISOW,
    wiersze=odpisy_pit(odpis_raty, Okno(OD_ODPISOW, None)),
)
