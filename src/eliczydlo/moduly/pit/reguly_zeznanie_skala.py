"""Zeznanie PIT-36 na skali: ulgi od podatku, wpłaty, zwrot na dzieci i wynik do zapłaty albo nadpłaty."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pit.reguly import OD
from eliczydlo.moduly.pit.reguly_zeznanie_podstawa import f_skala
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

KODY_ODMOW: tuple[str, ...] = ("pit.dzieci_ponad_podatek",)


@dataclass(frozen=True, slots=True)
class DaneZeznaniaSkali:
    podstawa: Obliczenie  # wynik pit.zeznanie_skala_podstawa
    ulga_abolicyjna: Decimal
    ip_podatek_do_odliczenia: Decimal
    dzieci_odliczenie: Decimal
    dzieci_zwrot: Decimal
    podatek_ip: Decimal
    br_do_oddania: Decimal
    br_zwrot: Decimal
    zaliczki_nalezne: Decimal  # zaliczki z roku, z PIT-11 i zaliczka małżonka
    zaliczki_wplacone: Decimal  # wpłaty podatnika, zaliczki z PIT-11 i zaliczka małżonka
    podatek_po_utracie: Decimal  # grudzień i zaliczka z własnym terminem
    utrata_z_wlasnym_terminem: Decimal


def zeznanie_skala(r: Rachunek, d: DaneZeznaniaSkali) -> Obliczenie:
    zero = r.zero("zero", "Zero", "Wynik nie może być ujemny.", ())

    podatek = r.z_obliczenia("podatek", "Podatek z podstawy", d.podstawa, "podatek")
    ulga_abolicyjna = r.dana("ulga_abolicyjna", "Ulga abolicyjna", d.ulga_abolicyjna, Jednostka.ZL)
    ip_podatek = r.dana(
        "ip_podatek_do_odliczenia", "Podatek IP Box do odliczenia", d.ip_podatek_do_odliczenia, Jednostka.ZL
    )
    # Ulga na dzieci idzie na końcu, bo tylko ona ma zwrot niewykorzystanej części.
    przed_dziecmi_przed_zerem = r.roznica(
        "podatek_przed_dziecmi_przed_zerem",
        "Podatek przed ulgą na dzieci przed zerem",
        podatek,
        ulga_abolicyjna,
        ip_podatek,
    )
    podatek_przed_dziecmi = r.wieksza(
        "podatek_przed_dziecmi", "Podatek przed ulgą na dzieci", przed_dziecmi_przed_zerem, zero
    )

    dzieci_odliczenie = r.dana("dzieci_odliczenie", "Ulga na dzieci odliczona", d.dzieci_odliczenie, Jednostka.ZL)
    # Ulga na dzieci odlicza się tylko od podatku, który został po ulgach; nadwyżka to odmowa, nie zwrot.
    if dzieci_odliczenie.wartosc > podatek_przed_dziecmi.wartosc:
        raise Odmowa(
            "pit.dzieci_ponad_podatek",
            "Ulga na dzieci jest wyższa niż podatek.",
            "Policz ulgę jeszcze raz.",
            pole="dzieci_odliczenie",
        )
    podatek_po_ulgach = r.roznica(
        "podatek_po_ulgach", "Podatek po ulgach", podatek_przed_dziecmi, dzieci_odliczenie
    )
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
    zaliczki_nalezne = r.dana("zaliczki_nalezne", "Zaliczki należne", d.zaliczki_nalezne, Jednostka.ZL)
    zaliczki_wplacone = r.dana("zaliczki_wplacone", "Zaliczki wpłacone", d.zaliczki_wplacone, Jednostka.ZL)
    do_zaplaty_przed_zerem = r.roznica(
        "zobowiazanie_po_zaliczkach", "Zobowiązanie po zaliczkach", zobowiazanie, zaliczki_wplacone
    )
    do_zaplaty = r.wieksza("do_zaplaty", "Do zapłaty", do_zaplaty_przed_zerem, zero)
    nadplata_przed_zerem = r.roznica(
        "zaliczki_ponad_zobowiazanie", "Zaliczki ponad zobowiązanie", zaliczki_wplacone, zobowiazanie
    )
    nadplata = r.wieksza("nadplata", "Nadpłata", nadplata_przed_zerem, zero)

    # Zwrot na dzieci najpierw zmniejsza dopłatę, a reszta wraca do podatnika razem z nadpłatą.
    zwrot_dzieci = r.dana("zwrot_dzieci", "Zwrot z ulgi na dzieci", d.dzieci_zwrot, Jednostka.ZL)
    po_zwrocie_przed_zerem = r.roznica(
        "do_zaplaty_po_zwrocie_przed_zerem",
        "Do zapłaty po zwrocie przed zerem",
        do_zaplaty,
        zwrot_dzieci,
    )
    do_zaplaty_po_zwrocie = r.wieksza(
        "do_zaplaty_po_zwrocie", "Do zapłaty po zwrocie z ulgi na dzieci", po_zwrocie_przed_zerem, zero
    )
    zwrot_i_nadplata = r.suma("zwrot_i_nadplata", "Zwrot z ulgi na dzieci i nadpłata", zwrot_dzieci, nadplata)
    zwrot_laczny_przed_zerem = r.roznica(
        "zwrot_laczny_przed_zerem", "Zwrot łączny przed zerem", zwrot_i_nadplata, do_zaplaty
    )
    zwrot_laczny = r.wieksza("zwrot_laczny", "Zwrot łączny z urzędu", zwrot_laczny_przed_zerem, zero)

    # Część utraty z własnym terminem rozlicza saldo, ale nie zmienia kwoty do zapłaty z tego zeznania.
    utrata_z_terminem = r.dana(
        "utrata_z_wlasnym_terminem",
        "Utrata z własnym terminem",
        d.utrata_z_wlasnym_terminem,
        Jednostka.ZL,
    )
    saldo_surowe = r.roznica(
        "saldo_zeznania_surowe",
        "Saldo przed zaokrągleniem",
        do_zaplaty_po_zwrocie,
        zwrot_laczny,
        utrata_z_terminem,
    )
    saldo_zeznania = r.zaokraglij(
        "saldo_zeznania",
        "Saldo zeznania",
        saldo_surowe,
        Zaokraglenie.ZLOTY_OD_50_GR,
        (OP_63_1,),
    )
    br_zwrot = r.dana("br_zwrot", "Zwrot BR", d.br_zwrot, Jednostka.ZL)

    dochod_dzialalnosci = r.z_obliczenia(
        "dochod_dzialalnosci", "Dochód z działalności", d.podstawa, "dochod/dzialalnosc"
    )
    strata_do_odliczenia = r.z_obliczenia(
        "strata_do_odliczenia", "Strata do odliczenia w kolejnych latach", d.podstawa, "strata_do_odliczenia"
    )

    return r.wynik(
        dochod_dzialalnosci,
        strata_do_odliczenia,
        podatek_przed_dziecmi,
        podatek_po_ulgach,
        podatek_nalezny,
        utrata,
        zobowiazanie,
        zaliczki_nalezne,
        zaliczki_wplacone,
        do_zaplaty,
        nadplata,
        zwrot_dzieci,
        do_zaplaty_po_zwrocie,
        zwrot_laczny,
        utrata_z_terminem,
        saldo_zeznania,
        br_zwrot,
    )


ZEZNANIE_SKALA = Wybor[DaneZeznaniaSkali](
    klucz="pit.zeznanie_skala",
    od=OD,
    wiersze=f_skala(OD, zeznanie_skala),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneZeznaniaSkali], ...] = (ZEZNANIE_SKALA,)
