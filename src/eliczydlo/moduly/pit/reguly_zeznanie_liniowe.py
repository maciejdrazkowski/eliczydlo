"""Zeznanie liniowe PIT-36L: dochód po odliczeniach, długi, podatek 19 %, wpłaty do zapłaty i nadpłaty."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pit.dane_kwoty_zeznania import DaneDarowizny
from eliczydlo.moduly.pit.dane_zagranica import DanePodatkuZagranicy
from eliczydlo.moduly.pit.dane_zeznanie_liniowe import DaneZeznaniaLiniowego, RozliczenieDlugow
from eliczydlo.moduly.pit.podstawy import (
    PIT_26I_1,
    PIT_26I_2,
    PIT_26I_3,
    PIT_26I_4,
    PIT_26I_8,
    PIT_30C_1,
    PIT_30C_2_1,
    PIT_30C_2_2,
    PIT_30C_2_3,
    PIT_30C_2_4,
)
from eliczydlo.moduly.pit.reguly import OD
from eliczydlo.moduly.pit.reguly_kwoty_zeznania import DAROWIZNA_LINIOWEGO, DOLICZENIE_ZWROTOW
from eliczydlo.moduly.pit.reguly_wspolne import f_liniowy
from eliczydlo.moduly.pit.reguly_zagranica import PODATEK_Z_ZAGRANICY
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

KODY_ODMOW: tuple[str, ...] = ("pit.strata_ponad_dochod", "pit.odliczenie_ponad_dochod")

# Art. 26i ust. 1 do 4 i 8 opisują, jak długi zmieniają podstawę i stratę.
PRZEPISY_DLUGOW = (PIT_26I_1, PIT_26I_2, PIT_26I_3, PIT_26I_4, PIT_26I_8)


def zeznanie_liniowe(r: Rachunek, d: DaneZeznaniaLiniowego) -> Obliczenie:
    _sprawdz_nieujemne(d)
    zero = r.zero("zero", "Zero", "Wynik nie może być ujemny.", ())

    dochod_zrodla = r.dana("dochod_zrodla", "Dochód z działalności", d.dochod_zrodla, Jednostka.ZL)
    strata_zrodla = r.dana("strata_zrodla", "Strata z działalności", d.strata_zrodla, Jednostka.ZL)
    ip_wylaczony = r.dana("ip_wylaczony", "Dochód wyłączony do IP Box", d.ip_wylaczony, Jednostka.ZL)
    doliczenie = r.dana(
        "doliczenie_po_zwolnieniu", "Doliczenie po zwolnieniu", d.doliczenie_po_zwolnieniu, Jednostka.ZL
    )
    # Doliczenie po zwolnieniu łączy się ze stratą, więc saldo zna oba składniki naraz.
    suma = r.suma("suma_dochodu", "Dochód z doliczeniem po zwolnieniu", dochod_zrodla, doliczenie)
    saldo = r.roznica("saldo", "Saldo działalności", suma, strata_zrodla, ip_wylaczony)
    dochod = r.wieksza("dochod_dzialalnosci", "Dochód z działalności", saldo, zero)
    strata_przed_zerem = r.roznica("strata_przed_zerem", "Strata przed zerem", zero, saldo)
    strata = r.wieksza("strata", "Strata z działalności", strata_przed_zerem, zero)

    strata_z_lat = r.dana("strata_z_lat", "Odliczona strata z lat ubiegłych", d.strata_z_lat, Jednostka.ZL)
    po_stracie = r.roznica("po_stracie", "Dochód po odliczeniu straty z lat", dochod, strata_z_lat)
    if po_stracie.wartosc < 0:
        raise Odmowa(
            "pit.strata_ponad_dochod",
            "Odliczona strata z lat ubiegłych jest wyższa niż dochód roku.",
            "Zmniejsz odliczenie straty.",
            pole="strata_z_lat",
        )

    odliczenia, dochod_po_odliczeniach = _odliczenia(r, d, po_stracie)

    zwroty = r.policz(DOLICZENIE_ZWROTOW, d.zwroty)
    do_dochodu = r.z_obliczenia("do_dochodu", "Zwrot kwot odliczonych od dochodu", zwroty, "do_dochodu")
    do_podatku = r.z_obliczenia("do_podatku", "Zwrot kwot odliczonych od podatku", zwroty, "do_podatku")
    doliczenia = r.dana("doliczenia_ulg", "Doliczenia z ulg", d.doliczenia_ulg, Jednostka.ZL)
    ip_doliczenie = r.dana("ip_doliczenie_dochodu", "Doliczenie z IP Box", d.ip_doliczenie_dochodu, Jednostka.ZL)
    podstawa_po_ulgach = r.suma(
        "podstawa_po_ulgach",
        "Podstawa po ulgach",
        dochod_po_odliczeniach,
        do_dochodu,
        doliczenia,
        ip_doliczenie,
    )

    if d.dlugi is None:
        przed = r.suma("podstawa_przed_dlugami", "Podstawa przed długami", podstawa_po_ulgach)
        po_roku = r.suma("podstawa_po_dlugach_roku", "Podstawa po długach roku", przed)
        po_dlugach = r.suma("podstawa_po_dlugach", "Podstawa po długach", po_roku)
        strata_do_odliczenia = r.suma(
            "strata_do_odliczenia", "Strata do odliczenia w kolejnych latach", strata
        )
    else:
        przed, po_roku, po_dlugach, strata_do_odliczenia = _dlugi(
            r, d.dlugi, podstawa_po_ulgach, strata, zero
        )

    podstawa = r.zaokraglij(
        "podstawa",
        "Podstawa w pełnych złotych",
        po_dlugach,
        Zaokraglenie.ZLOTY_OD_50_GR,
        (OP_63_1,),
    )

    # Podatek z zagranicy dostaje podstawę przed zaokrągleniem, tak jak opisuje to reguła zagraniczna.
    zagranica = r.policz(
        PODATEK_Z_ZAGRANICY,
        DanePodatkuZagranicy(
            podstawa=po_dlugach.wartosc,
            na_polowe=False,
            dochod_laczny=dochod.wartosc,
            dochod_zwolniony=Decimal(0),
            kraje=d.kraje,
        ),
    )
    odliczenie_zagraniczne = r.z_obliczenia(
        "odliczenie_zagraniczne",
        "Podatek zapłacony za granicą do odliczenia",
        zagranica,
        "odliczenie_zagraniczne",
    )

    stawka = r.przepis("pit.liniowy_stawka")
    podatek_obliczony = r.iloczyn(
        "podatek_obliczony", "Podatek od podstawy po stawce liniowej", podstawa, stawka, przepisy=(PIT_30C_1,)
    )
    po_zwrotach = r.suma("podatek_po_zwrotach", "Podatek z doliczeniem zwrotów", podatek_obliczony, do_podatku)
    po_zagranicy = r.roznica(
        "podatek_po_zagranicy", "Podatek po odliczeniu zagranicznym", po_zwrotach, odliczenie_zagraniczne
    )
    podatek = r.wieksza("podatek", "Podatek po odliczeniach", po_zagranicy, zero)

    ulga_abolicyjna = r.dana("ulga_abolicyjna", "Ulga abolicyjna", d.ulga_abolicyjna, Jednostka.ZL)
    ip_podatek = r.dana(
        "ip_podatek_do_odliczenia", "Podatek IP Box do odliczenia", d.ip_podatek_do_odliczenia, Jednostka.ZL
    )
    po_ulgach_przed_zerem = r.roznica(
        "podatek_po_ulgach_przed_zerem", "Podatek po ulgach przed zerem", podatek, ulga_abolicyjna, ip_podatek
    )
    podatek_po_ulgach = r.wieksza("podatek_po_ulgach", "Podatek po ulgach", po_ulgach_przed_zerem, zero)
    podatek_nalezny = r.zaokraglij(
        "podatek_nalezny",
        "Podatek należny",
        podatek_po_ulgach,
        Zaokraglenie.ZLOTY_OD_50_GR,
        (OP_63_1,),
    )

    utrata_surowa = r.dana(
        "podatek_po_utracie_surowy",
        "Podatek po utracie zwolnienia przed zaokrągleniem",
        d.podatek_po_utracie,
        Jednostka.ZL,
    )
    utrata = r.zaokraglij(
        "podatek_po_utracie",
        "Podatek po utracie zwolnienia",
        utrata_surowa,
        Zaokraglenie.ZLOTY_OD_50_GR,
        (OP_63_1,),
    )
    podatek_ip = r.dana("podatek_ip", "Podatek IP Box", d.podatek_ip, Jednostka.ZL)
    br_do_oddania = r.dana("br_do_oddania", "Ulga BR do oddania", d.br_do_oddania, Jednostka.ZL)
    zobowiazanie = r.suma(
        "zobowiazanie", "Zobowiązanie", podatek_nalezny, podatek_ip, br_do_oddania, utrata
    )
    zaliczki_wplacone = r.dana("zaliczki_wplacone", "Zaliczki wpłacone", d.zaliczki_wplacone, Jednostka.ZL)
    zaliczki_nalezne = r.dana("zaliczki_nalezne", "Zaliczki należne", d.zaliczki_nalezne, Jednostka.ZL)
    do_zaplaty_przed_zerem = r.roznica(
        "zobowiazanie_po_zaliczkach", "Zobowiązanie po zaliczkach", zobowiazanie, zaliczki_wplacone
    )
    do_zaplaty = r.wieksza("do_zaplaty", "Do zapłaty", do_zaplaty_przed_zerem, zero)
    nadplata_przed_zerem = r.roznica(
        "zaliczki_ponad_zobowiazanie", "Zaliczki ponad zobowiązanie", zaliczki_wplacone, zobowiazanie
    )
    nadplata = r.wieksza("nadplata", "Nadpłata", nadplata_przed_zerem, zero)

    # Część utraty z własnym terminem rozlicza saldo, ale nie zmienia kwoty do zapłaty z tego zeznania.
    utrata_z_terminem = r.dana(
        "utrata_z_wlasnym_terminem",
        "Utrata z własnym terminem",
        d.utrata_z_wlasnym_terminem,
        Jednostka.ZL,
    )
    saldo_surowe = r.roznica(
        "saldo_zeznania_surowe", "Saldo przed zaokrągleniem", do_zaplaty, nadplata, utrata_z_terminem
    )
    saldo_zeznania = r.zaokraglij(
        "saldo_zeznania",
        "Saldo zeznania",
        saldo_surowe,
        Zaokraglenie.ZLOTY_OD_50_GR,
        (OP_63_1,),
    )
    br_zwrot = r.dana("br_zwrot", "Zwrot BR", d.br_zwrot, Jednostka.ZL)

    return r.wynik(
        dochod,
        strata,
        strata_do_odliczenia,
        po_stracie,
        *odliczenia,
        dochod_po_odliczeniach,
        podstawa_po_ulgach,
        przed,
        po_roku,
        po_dlugach,
        podstawa,
        podatek_obliczony,
        odliczenie_zagraniczne,
        podatek,
        podatek_po_ulgach,
        podatek_nalezny,
        utrata,
        zobowiazanie,
        zaliczki_nalezne,
        zaliczki_wplacone,
        do_zaplaty,
        nadplata,
        utrata_z_terminem,
        saldo_zeznania,
        br_zwrot,
    )


def _odliczenia(
    r: Rachunek, d: DaneZeznaniaLiniowego, po_stracie: Kwota
) -> tuple[tuple[Kwota, ...], Kwota]:
    # Każde odliczenie idzie tylko do tego, co zostało po wcześniejszych, więc nie zejdzie poniżej zera.
    spoleczne = r.dana("skladki_spoleczne", "Składki społeczne", d.spoleczne, Jednostka.ZL)
    odl_spoleczne = r.mniejsza(
        "odl_spoleczne", "Składki społeczne odliczone", spoleczne, po_stracie, przepisy=(PIT_30C_2_1,)
    )
    po_spolecznych = r.roznica("po_spolecznych", "Dochód po składkach społecznych", po_stracie, odl_spoleczne)

    zdrowotna = r.dana("skladka_zdrowotna", "Składka zdrowotna", d.zdrowotna, Jednostka.ZL)
    odl_zdrowotna = r.mniejsza(
        "odl_zdrowotna", "Składka zdrowotna odliczona", zdrowotna, po_spolecznych, przepisy=(PIT_30C_2_2,)
    )
    po_zdrowotnej = r.roznica("po_zdrowotnej", "Dochód po składce zdrowotnej", po_spolecznych, odl_zdrowotna)

    ikze = r.dana("ikze", "Wpłaty na IKZE", d.ikze, Jednostka.ZL)
    odl_ikze = r.mniejsza("odl_ikze", "Wpłaty na IKZE odliczone", ikze, po_zdrowotnej, przepisy=(PIT_30C_2_3,))
    po_ikze = r.roznica("po_ikze", "Dochód po IKZE", po_zdrowotnej, odl_ikze)

    # Limit darowizny liczy się od dochodu po stracie, przed składkami, więc kolejność odliczeń go nie zmienia.
    darowizna = r.policz(
        DAROWIZNA_LINIOWEGO,
        DaneDarowizny(kwota=d.darowizna, dochod_po_stracie=po_stracie.wartosc),
    )
    darowizna_po_limicie = r.z_obliczenia(
        "darowizna_po_limicie", "Darowizna po limicie", darowizna, "odliczenie"
    )
    odl_darowizna = r.mniejsza(
        "odl_darowizna", "Darowizna odliczona", darowizna_po_limicie, po_ikze, przepisy=(PIT_30C_2_4,)
    )
    po_darowiznie = r.roznica("po_darowiznie", "Dochód po darowiźnie", po_ikze, odl_darowizna)

    ulga_br = r.dana("ulga_br", "Ulga na badania i rozwój", d.ulga_br, Jednostka.ZL)
    odl_br = r.mniejsza("odl_br", "Ulga na badania i rozwój odliczona", ulga_br, po_darowiznie)
    po_br = r.roznica("po_br", "Dochód po uldze na badania i rozwój", po_darowiznie, odl_br)

    ulgi = tuple(
        r.dana(
            f"odl_ulgi/{ulga.rodzaj.value}",
            f"Ulga {ulga.rodzaj.value}",
            ulga.odliczenie,
            Jednostka.ZL,
        )
        for ulga in d.ulgi_firmowe
    )
    odl_ulgi = r.suma("odl_ulgi", "Ulgi odliczone razem", *ulgi)
    # Usługa ulg liczyła je z tego samego dochodu, więc większa suma oznacza sprzeczne dane, a nie resztę do dalszego liczenia.
    if odl_ulgi.wartosc > po_br.wartosc:
        raise Odmowa(
            "pit.odliczenie_ponad_dochod",
            "Ulgi są wyższe niż dochód, który został do odliczenia.",
            "Policz zeznanie jeszcze raz.",
            pole="ulgi_firmowe",
        )
    dochod_po_odliczeniach = r.roznica("dochod_po_odliczeniach", "Dochód po odliczeniach", po_br, odl_ulgi)

    return (odl_spoleczne, odl_zdrowotna, odl_ikze, odl_darowizna, odl_br, odl_ulgi, *ulgi), dochod_po_odliczeniach


def _dlugi(
    r: Rachunek, d: RozliczenieDlugow, podstawa: Kwota, strata: Kwota, zero: Kwota
) -> tuple[Kwota, Kwota, Kwota, Kwota]:
    zwiekszenie = r.dana("zwiekszenie_dlugow", "Zwiększenie z długów", d.zwiekszenie, Jednostka.ZL)
    zmniejszenie_roku = r.dana("zmniejszenie_roku", "Zmniejszenie z długów roku", d.zmniejszenie_roku, Jednostka.ZL)
    zmniejszenie_z_lat = r.dana(
        "zmniejszenie_z_lat", "Zmniejszenie z długów z lat", d.zmniejszenie_z_lat, Jednostka.ZL
    )
    strata_po = r.dana("strata_po", "Strata po długach", d.strata_po, Jednostka.ZL)

    if strata.wartosc > 0:
        # Przy stracie zwiększenie wchodzi do podstawy, a strata zostaje do odliczenia po długach.
        przed = r.suma(
            "podstawa_przed_dlugami", "Podstawa przed długami", podstawa, zwiekszenie, przepisy=PRZEPISY_DLUGOW
        )
        przed_zmniejszeniem = przed
        strata_do_odliczenia = r.suma(
            "strata_do_odliczenia", "Strata do odliczenia w kolejnych latach", strata_po
        )
    else:
        # Bez straty zwiększenie dodaje się dopiero do podstawy po odjęciu z lat, a straty do odliczenia nie ma.
        przed = r.suma("podstawa_przed_dlugami", "Podstawa przed długami", podstawa)
        przed_zmniejszeniem = r.suma(
            "podstawa_przed_zmniejszeniem",
            "Podstawa z długami przed zmniejszeniem",
            przed,
            zwiekszenie,
            przepisy=PRZEPISY_DLUGOW,
        )
        strata_do_odliczenia = r.zero(
            "strata_do_odliczenia",
            "Strata do odliczenia w kolejnych latach",
            "Bez straty nie ma straty do odliczenia.",
            (),
        )

    po_zmniejszeniu_roku = r.roznica(
        "podstawa_po_zmniejszeniu_roku",
        "Podstawa po zmniejszeniu roku",
        przed_zmniejszeniem,
        zmniejszenie_roku,
        przepisy=PRZEPISY_DLUGOW,
    )
    po_roku = r.wieksza(
        "podstawa_po_dlugach_roku",
        "Podstawa po długach roku",
        po_zmniejszeniu_roku,
        zero,
        przepisy=PRZEPISY_DLUGOW,
    )
    po_zmniejszeniu_z_lat = r.roznica(
        "podstawa_po_zmniejszeniu_z_lat",
        "Podstawa po zmniejszeniu z lat",
        po_roku,
        zmniejszenie_z_lat,
        przepisy=PRZEPISY_DLUGOW,
    )
    po_dlugach = r.wieksza(
        "podstawa_po_dlugach",
        "Podstawa po długach",
        po_zmniejszeniu_z_lat,
        zero,
        przepisy=PRZEPISY_DLUGOW,
    )
    return przed, po_roku, po_dlugach, strata_do_odliczenia


def _sprawdz_nieujemne(d: DaneZeznaniaLiniowego) -> None:
    # Dochód wyłączony do IP Box pomijamy celowo: ujemna wartość to korekta w górę, a nie błąd wpisu.
    pola: list[tuple[str, Decimal]] = [
        ("dochod_zrodla", d.dochod_zrodla),
        ("strata_zrodla", d.strata_zrodla),
        ("doliczenie_po_zwolnieniu", d.doliczenie_po_zwolnieniu),
        ("strata_z_lat", d.strata_z_lat),
        ("spoleczne", d.spoleczne),
        ("zdrowotna", d.zdrowotna),
        ("ikze", d.ikze),
        ("darowizna", d.darowizna),
        ("ulga_br", d.ulga_br),
        ("doliczenia_ulg", d.doliczenia_ulg),
        ("zwroty.od_dochodu", d.zwroty.od_dochodu),
        ("zwroty.od_podatku", d.zwroty.od_podatku),
        ("ip_doliczenie_dochodu", d.ip_doliczenie_dochodu),
        ("ip_podatek_do_odliczenia", d.ip_podatek_do_odliczenia),
        ("ulga_abolicyjna", d.ulga_abolicyjna),
        ("podatek_ip", d.podatek_ip),
        ("br_do_oddania", d.br_do_oddania),
        ("br_zwrot", d.br_zwrot),
        ("zaliczki_nalezne", d.zaliczki_nalezne),
        ("zaliczki_wplacone", d.zaliczki_wplacone),
        ("podatek_po_utracie", d.podatek_po_utracie),
        ("utrata_z_wlasnym_terminem", d.utrata_z_wlasnym_terminem),
    ]
    pola.extend((f"ulgi_firmowe.{i}.odliczenie", ulga.odliczenie) for i, ulga in enumerate(d.ulgi_firmowe))
    for i, kraj in enumerate(d.kraje):
        pola.append((f"kraje.{i}.dochod", kraj.dochod))
        pola.append((f"kraje.{i}.podatek", kraj.podatek))
    if d.dlugi is not None:
        pola.extend(
            [
                ("dlugi.zwiekszenie", d.dlugi.zwiekszenie),
                ("dlugi.zmniejszenie_roku", d.dlugi.zmniejszenie_roku),
                ("dlugi.zmniejszenie_z_lat", d.dlugi.zmniejszenie_z_lat),
                ("dlugi.strata_po", d.dlugi.strata_po),
            ]
        )
    for pole, wartosc in pola:
        if wartosc < 0:
            raise Odmowa(
                "pit.zeznanie_kwota_ujemna",
                "Kwota nie może być ujemna.",
                "Popraw kwotę.",
                pole=pole,
            )


ZEZNANIE_LINIOWY = Wybor[DaneZeznaniaLiniowego](
    klucz="pit.zeznanie_liniowy",
    od=OD,
    wiersze=f_liniowy(OD, zeznanie_liniowe),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneZeznaniaLiniowego], ...] = (ZEZNANIE_LINIOWY,)
