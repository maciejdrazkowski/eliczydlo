"""Składka roczna właściciela: rozliczenie roku na skali, podatku liniowym i ryczałcie oraz roczna składka wspólnika spółki z o.o."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.zus.dane_zdrowotna import (
    DaneRokuWspolnika,
    DaneRoczneDochodowe,
    DaneRoczneRyczaltu,
    MiesiacDochodu,
)
from eliczydlo.moduly.zus.podstawy import UZ_79_1
from eliczydlo.moduly.zus.podstawy_zdrowotna import (
    UZ_66_1,
    UZ_79A_1_PKT2,
    UZ_81_2B,
    UZ_81_2E,
    UZ_81_2F,
    UZ_81_2KA,
    UZ_81_2ZA,
    UZ_81_2ZD,
    UZ_81_2ZE,
    UZ_82_10_PKT2,
)
from eliczydlo.moduly.zus.reguly_zdrowotna import (
    ZDROWOTNA_BEZ_ZBYCIA,
    ZDROWOTNA_MINIMUM_UDZIAL,
    ZDROWOTNA_STAWKA_LINIOWA,
    _do_progow,
    _miesiac_po_wylaczeniach,
)
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

OD = date(2025, 1, 1)


def _dzien_odczytu(rok: int) -> date:
    # Minimalne wynagrodzenie, udział, stawkę i zbycie czyta się 1 lutego roku rozliczanego, jak przy składce miesięcznej.
    return date(rok, 2, 1)


def _minimum_roczne(r: Rachunek, dzien: date, miesiace_podlegania: int) -> Kwota:
    # Minimum roczne liczy się od miesięcy podlegania w roku kalendarzowym, bo art. 81 ust. 2b mówi o tym roku.
    wynagrodzenie = r.przepis("rdzen.minimalne_wynagrodzenie", dzien)
    udzial = r.przepis(ZDROWOTNA_MINIMUM_UDZIAL, dzien)
    miesiace = r.dana(
        "miesiace_podlegania", "Miesiące podlegania w roku kalendarzowym", Decimal(miesiace_podlegania), Jednostka.SZTUKI
    )
    return r.iloczyn(
        "minimum_roczne", "Minimalna podstawa roczna", wynagrodzenie, udzial, miesiace, przepisy=(UZ_81_2B, UZ_79A_1_PKT2)
    )


def _zbycie_miesiaca(r: Rachunek, m: MiesiacDochodu) -> Kwota:
    # Zbycie wchodzi do rocznej podstawy po odjęciu odpisów sprzed 2022 r., a wynik może być ujemny.
    k = f"{m.miesiac.od:%Y-%m}"
    przychody = r.dana(
        f"zbycie_przychody.{k}", "Przychody ze zbycia środków trwałych", m.przychody_zbycia, Jednostka.ZL
    )
    koszty = r.dana(f"zbycie_koszty.{k}", "Koszty zbycia środków trwałych", m.koszty_zbycia, Jednostka.ZL)
    odpisy = r.dana(
        f"zbycie_odpisy.{k}", "Odpisy zbytych środków sprzed 2022 r.", m.odpisy_sprzed_2022, Jednostka.ZL
    )
    return r.roznica(
        f"zbycie.{k}", "Zbycie miesiąca: przychody minus koszty i odpisy", przychody, koszty, odpisy, przepisy=(UZ_81_2ZE,)
    )


def _dochod_roku(r: Rachunek, d: DaneRoczneDochodowe, dzien: date) -> Kwota:
    aktywne = tuple(m for m in d.miesiace if not m.zwolniony)
    bez_zbycia = r.obowiazuje(ZDROWOTNA_BEZ_ZBYCIA, dzien)
    wiersze = tuple(_miesiac_po_wylaczeniach(r, m, bez_zbycia) for m in aktywne)
    przychody = r.suma("przychody_roku", "Przychody roku po wyłączeniach", *(w[0] for w in wiersze), przepisy=(UZ_81_2ZD,))
    koszty = r.suma("koszty_roku", "Koszty roku po wyłączeniach", *(w[1] for w in wiersze), przepisy=(UZ_81_2ZD,))
    remanent = r.suma("remanent_roku", "Różnica remanentu roku", *(w[2] for w in wiersze), przepisy=(UZ_81_2ZD,))
    skladki = r.suma("skladki_roku", "Składki roku nieujęte w kosztach", *(w[3] for w in wiersze), przepisy=(UZ_81_2ZD,))
    z_remanentem = r.suma("przychody_z_remanentem_roku", "Przychody roku z remanentem", przychody, remanent)
    dochod = r.roznica("dochod_roku", "Dochód roku bez zbycia", z_remanentem, koszty, skladki, przepisy=(UZ_81_2ZD,))
    if not (d.uwzglednij_zbycie and bez_zbycia):
        return dochod
    # Zbycie dolicza się do dochodu tylko z oświadczeniem, a suma obu kwot nie schodzi poniżej zera.
    zbycie = r.suma(
        "zbycie_doliczone", "Zbycie doliczone do rocznego dochodu", *(_zbycie_miesiaca(r, m) for m in aktywne),
        przepisy=(UZ_81_2ZE,),
    )
    razem = r.suma("dochod_ze_zbyciem", "Dochód roku z doliczonym zbyciem", dochod, zbycie, przepisy=(UZ_81_2ZE,))
    zero = r.dana("zero", "Zero", Decimal(0), Jednostka.ZL)
    return r.wieksza("dochod_roczny", "Dochód roczny, nie mniej niż zero", razem, zero, przepisy=(UZ_81_2ZE,))


def _podstawa_dochodowa(r: Rachunek, d: DaneRoczneDochodowe) -> tuple[Kwota, Kwota]:
    dzien = _dzien_odczytu(d.rok.od.year)
    dochod = _dochod_roku(r, d, dzien)
    minimum = _minimum_roczne(r, dzien, d.miesiace_podlegania)
    wieksza = r.wieksza(
        "podstawa_przed_zaokragleniem", "Podstawa roczna przed zaokrągleniem", dochod, minimum, przepisy=(UZ_81_2B,)
    )
    podstawa = r.zaokraglij(
        "podstawa_roczna", "Roczna podstawa składki zdrowotnej", wieksza, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_81_2B,)
    )
    return podstawa, minimum


def roczna_skala(r: Rachunek, d: DaneRoczneDochodowe) -> Obliczenie:
    dzien = _dzien_odczytu(d.rok.od.year)
    podstawa, _minimum = _podstawa_dochodowa(r, d)
    stawka = r.przepis("rdzen.zdrowotna_stawka", dzien)
    surowa = r.iloczyn("skladka_surowa", "Składka roczna przed zaokrągleniem", podstawa, stawka, przepisy=(UZ_79_1,))
    if d.limit_podatku is None:
        skladka = r.zaokraglij(
            "skladka_roczna", "Roczna składka zdrowotna", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_79_1,)
        )
    else:
        # Limit z art. 82 ust. 10 pkt 2 ogranicza składkę do podatku należnego za rok, więc liczy się go po zaokrągleniu.
        przed_limitem = r.zaokraglij(
            "skladka_roczna_przed_limitem", "Roczna składka zdrowotna przed limitem", surowa,
            Zaokraglenie.GROSZ_OD_POLOWY, (UZ_79_1,),
        )
        limit = r.dana("limit_podatku", "Podatek należny za rok", d.limit_podatku, Jednostka.ZL)
        skladka = r.mniejsza(
            "skladka_roczna", "Roczna składka zdrowotna po limicie", przed_limitem, limit, przepisy=(UZ_82_10_PKT2,)
        )
    return r.wynik(podstawa, skladka)


def roczna_liniowa(r: Rachunek, d: DaneRoczneDochodowe) -> Obliczenie:
    if d.limit_podatku is not None:
        # Limit podatku dotyczy tylko skali, więc podany przy liniowym to błąd wywołania, a nie dane użytkownika.
        raise ValueError("Limit podatku podano przy podatku liniowym, a ten podatek go nie ma.")
    dzien = _dzien_odczytu(d.rok.od.year)
    podstawa, minimum = _podstawa_dochodowa(r, d)
    stawka_liniowa = r.przepis(ZDROWOTNA_STAWKA_LINIOWA, dzien)
    wedlug_stawki = r.iloczyn(
        "skladka_wedlug_stawki", "Składka roczna według stawki 4,9 %", podstawa, stawka_liniowa, przepisy=(UZ_79A_1_PKT2,)
    )
    stawka = r.przepis("rdzen.zdrowotna_stawka", dzien)
    minimalna = r.iloczyn(
        "skladka_minimalna", "Składka roczna minimalna: 9 % minimum", minimum, stawka, przepisy=(UZ_79A_1_PKT2,)
    )
    surowa = r.wieksza(
        "skladka_przed_zaokragleniem", "Składka roczna przed zaokrągleniem", wedlug_stawki, minimalna,
        przepisy=(UZ_79A_1_PKT2,),
    )
    skladka = r.zaokraglij(
        "skladka_roczna", "Roczna składka zdrowotna", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_79A_1_PKT2,)
    )
    return r.wynik(podstawa, skladka)


def roczna_ryczalt(r: Rachunek, d: DaneRoczneRyczaltu) -> Obliczenie:
    dzien = _dzien_odczytu(d.rok.od.year)
    # Przychód do progów liczy się z tego roku, bo oświadczenie z art. 81 ust. 2h dotyczy tylko składki miesięcznej.
    do_progow = _do_progow(r, d.przychody)
    udzial = r.wiersz_tabeli("zus.zdrowotna_ryczalt_progi", kwota=do_progow).kwota("udzial")
    przecietne = r.przepis("rdzen.przecietne_iv_kwartal", dzien)
    miesiace = r.dana(
        "miesiace_podlegania", "Miesiące podlegania w roku kalendarzowym", Decimal(d.miesiace_podlegania), Jednostka.SZTUKI
    )
    surowa = r.iloczyn(
        "podstawa_surowa", "Roczna podstawa przed zaokrągleniem", przecietne, udzial, miesiace,
        przepisy=(UZ_81_2F, UZ_81_2KA),
    )
    podstawa = r.zaokraglij(
        "podstawa_roczna", "Roczna podstawa składki zdrowotnej", surowa, Zaokraglenie.GROSZ_OD_POLOWY,
        (UZ_81_2F, UZ_81_2KA),
    )
    stawka = r.przepis("rdzen.zdrowotna_stawka", dzien)
    skladka_surowa = r.iloczyn("skladka_surowa", "Składka roczna przed zaokrągleniem", podstawa, stawka, przepisy=(UZ_79_1,))
    skladka = r.zaokraglij(
        "skladka_roczna", "Roczna składka zdrowotna", skladka_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_79_1,)
    )
    return r.wynik(podstawa, skladka)


def skladka_roczna_wspolnika(r: Rachunek, d: DaneRokuWspolnika) -> Obliczenie:
    # Każda składka miesięczna wchodzi jako osobny składnik, żeby ślad pokazywał, z których miesięcy powstała suma.
    skladki = tuple(
        r.z_obliczenia(f"skladka.{m.dzien:%Y-%m}", f"Składka za {m.dzien:%m.%Y}", m, "skladka_zdrowotna")
        for m in d.miesiace
    )
    return r.wynik(r.suma("skladka_roczna", "Roczna składka zdrowotna wspólnika", *skladki, przepisy=(UZ_81_2ZA,)))


ZDROWOTNA_ROK = Wybor[DaneRoczneDochodowe](
    klucz="zus.zdrowotna_rok",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), regula=roczna_skala, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), regula=roczna_liniowa, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.zdrowotna_od_przychodu",
            komunikat="Składkę przy ryczałcie liczy się od progów przychodu.",
            co_dalej="Wybierz składkę zdrowotną ryczałtu.",
            okno=Okno(OD, None),
            przepisy=(UZ_81_2E,),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW, Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.zdrowotna_nie_firma",
            komunikat="Spółka nie płaci składki zdrowotnej, płacą ją jej wspólnicy.",
            co_dalej="Wybierz wspólnika.",
            okno=Okno(OD, None),
            przepisy=(UZ_66_1,),
        ),
    ),
)


ZDROWOTNA_ROK_RYCZALT = Wybor[DaneRoczneRyczaltu](
    klucz="zus.zdrowotna_rok_ryczalt",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), regula=roczna_ryczalt, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.zdrowotna_od_dochodu",
            komunikat="Składkę przy skali i podatku liniowym liczy się od dochodu.",
            co_dalej="Wybierz składkę zdrowotną od dochodu.",
            okno=Okno(OD, None),
            przepisy=(UZ_81_2E,),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW, Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.zdrowotna_nie_firma",
            komunikat="Spółka nie płaci składki zdrowotnej, płacą ją jej wspólnicy.",
            co_dalej="Wybierz wspólnika.",
            okno=Okno(OD, None),
            przepisy=(UZ_66_1,),
        ),
    ),
)


ZDROWOTNA_WSPOLNIKA_ROKU = Wybor[DaneRokuWspolnika](
    klucz="zus.zdrowotna_wspolnika_roku",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(Wiersz(gdy=Gdy(), regula=skladka_roczna_wspolnika, okno=Okno(OD, None)),),
)
