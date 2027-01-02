"""Reguły składek społecznych za miesiąc: stopa wypadkowa, część miesiąca, podstawa i składki właściciela."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.zus.dane_spoleczne import (
    DaneCzesciMiesiaca,
    DanePodstawy,
    DaneSkladek,
    DaneStopyWypadkowej,
    Finansuje,
    RodzajPodstawy,
)
from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.moduly.zus.podstawy import (
    DU_2022_1771_5_2,
    RWYP_6_2,
    SUS_16_4,
    SUS_16_5A,
    SUS_18_8,
    SUS_18_8A,
    SUS_18_9,
    SUS_18A_1,
    SUS_18C_1,
    SUS_18C_8,
    SUS_18D,
    SUS_19_1,
    SUS_19_3,
    SUS_20_1,
    SUS_20_3,
    SUS_22_1_PKT1,
    SUS_22_1_PKT2,
    SUS_22_1_PKT3,
    SUS_22_1_PKT4,
    WYP_28_1,
    WYP_32_1,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie, kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Stan prawny od 1.01.2025, od tej daty obowiązują wszystkie wersje wag w tym module.
OD = date(2025, 1, 1)

_KLUCZE_ZERO: tuple[tuple[str, str], ...] = (
    ("podstawa_er", "Podstawa emerytalnej i rentowej"),
    ("podstawa_er_do_limitu", "Podstawa emerytalnej i rentowej do limitu rocznego"),
    ("podstawa_chorobowa", "Podstawa chorobowej"),
    ("podstawa_wypadkowa", "Podstawa wypadkowej"),
    ("najnizsza_podstawa", "Najniższa podstawa wymiaru składek"),
    ("emerytalna", "Składka emerytalna"),
    ("rentowa", "Składka rentowa"),
    ("chorobowa", "Składka chorobowa"),
    ("wypadkowa", "Składka wypadkowa"),
    ("razem", "Razem składki społeczne"),
)


def stopa_wypadkowa_platnika(r: Rachunek, d: DaneStopyWypadkowej) -> Obliczenie:
    if d.liczba_ubezpieczonych is not None:
        liczba = r.dana(
            "liczba_ubezpieczonych", "Liczba ubezpieczonych", Decimal(d.liczba_ubezpieczonych), Jednostka.SZTUKI,
        )
        limit = r.przepis("rdzen.wypadkowa_limit_ubezpieczonych")
        if r.porownaj(
            "maly_platnik", "Płatnik z co najwyżej tylu ubezpieczonymi", liczba, Relacja.NIE_WIEKSZE, limit,
            (WYP_28_1,),
        ):
            najwyzsza = r.przepis("rdzen.wypadkowa_najwyzsza_stopa_grup")
            udzial = r.przepis("rdzen.wypadkowa_udzial_malego_platnika")
            surowa = r.iloczyn("stopa_surowa", "Stopa przed zaokrągleniem", najwyzsza, udzial, przepisy=(WYP_28_1,))
            stopa = r.zaokraglij("stopa", "Stopa wypadkowa", surowa, Zaokraglenie.SETNA_PROCENTA_OD_POLOWY, (RWYP_6_2,))
            return r.wynik(stopa)
    return _stopa_z_zus(r, d)


def _stopa_z_zus(r: Rachunek, d: DaneStopyWypadkowej) -> Obliczenie:
    if d.stopa_z_zus is None:
        raise Odmowa(
            "zus.brak_stopy_wypadkowej",
            "Bez liczby ubezpieczonych albo przy co najmniej 10 osobach potrzebna jest stopa z ZUS.",
            "Podaj liczbę ubezpieczonych albo wpisz stopę z zawiadomienia ZUS.",
            pole="stopa_z_zus",
            przepisy=(WYP_28_1,),
        )
    stopa = r.dana("stopa_z_zus", "Stopa wypadkowa z zawiadomienia ZUS", d.stopa_z_zus, Jednostka.ULAMEK)
    minimum = r.przepis("zus.wypadkowa_stopa_min")
    maksimum = r.przepis("zus.wypadkowa_stopa_max")
    za_niska = not r.porownaj(
        "stopa_od_minimum", "Stopa nie niższa od minimum ustawy", stopa, Relacja.NIE_MNIEJSZE, minimum,
        (SUS_22_1_PKT4,),
    )
    za_wysoka = not r.porownaj(
        "stopa_do_maksimum", "Stopa nie wyższa od maksimum ustawy", stopa, Relacja.NIE_WIEKSZE, maksimum,
        (SUS_22_1_PKT4,),
    )
    if za_niska or za_wysoka:
        raise Odmowa(
            "zus.stopa_poza_zakresem",
            "Stopa jest poza zakresem ustawy.",
            "Sprawdź zawiadomienie ZUS.",
            pole="stopa_z_zus",
            przepisy=(SUS_22_1_PKT4,),
        )
    stopa_zus = r.suma(
        "stopa", "Stopa wypadkowa z zawiadomienia ZUS", stopa, przepisy=(SUS_22_1_PKT4,), jednostka=Jednostka.ULAMEK,
    )
    return r.wynik(stopa_zus)


def podstawa_czesci_miesiaca(r: Rachunek, d: DaneCzesciMiesiaca) -> Obliczenie:
    if d.dni_podstawy < 0 or d.dni_podstawy > d.dni_miesiaca:
        raise Odmowa(
            "zus.dni_poza_miesiacem",
            "Liczba dni nie mieści się w miesiącu.",
            "Sprawdź liczbę dni.",
            pole="dni_podstawy",
            przepisy=(SUS_18_9,),
        )
    podstawa = r.dana("podstawa", "Podstawa za cały miesiąc", d.podstawa, Jednostka.ZL)
    dni = r.dana("dni_podstawy", "Dni podstawy", Decimal(d.dni_podstawy), Jednostka.DNI)
    dni_w_miesiacu = r.dana("dni_miesiaca", "Dni w miesiącu", Decimal(d.dni_miesiaca), Jednostka.DNI)
    za_dni = r.iloczyn("podstawa_za_dni", "Podstawa razy dni podstawy", podstawa, dni, przepisy=(SUS_18_9,))
    przypadajaca = r.iloraz(
        "podstawa_czesci_surowa", "Podstawa przypadająca na dni podstawy", za_dni, dni_w_miesiacu,
        przepisy=(SUS_18_9,),
    )
    # Zaokrągla się dopiero wynik mnożenia i dzielenia, a ust. 9 nie podaje zasady zaokrąglenia, więc bez przepisu.
    czesc = r.zaokraglij(
        "podstawa_czesci", "Podstawa za część miesiąca", przypadajaca, Zaokraglenie.GROSZ_OD_POLOWY, (),
    )
    return r.wynik(czesc)


def podstawa_miesiaca(r: Rachunek, d: DanePodstawy) -> Obliczenie:
    najnizsza_pelna = _najnizsza_pelna(r, d)
    if d.zwolniony:
        r.ustal(
            "zwolniony", "Miesiąc zwolniony z opłacania składek", True,
            "Za miesiąc zwolniony podstawa to najniższa, bez zmniejszenia i bez kwoty zadeklarowanej.", (SUS_18D,),
        )
        najnizsza = r.suma(
            "najnizsza_podstawa", "Najniższa podstawa za miesiąc zwolniony", najnizsza_pelna, przepisy=(SUS_18D,),
        )
        podstawa = r.suma("podstawa_er", "Podstawa za miesiąc zwolniony", najnizsza_pelna, przepisy=(SUS_18D,))
        return r.wynik(podstawa, najnizsza)

    dni_miesiaca = (d.miesiac.do - d.miesiac.od).days + 1
    dni_podstawy = d.dni_podlegania - d.dni_niezdolnosci
    if dni_podstawy < dni_miesiaca:
        czesc = r.policz(
            WYBOR_CZESCI_MIESIACA,
            DaneCzesciMiesiaca(najnizsza_pelna.wartosc, dni_miesiaca, dni_podstawy),
        )
        najnizsza = r.z_obliczenia(
            "najnizsza_podstawa", "Najniższa podstawa za część miesiąca", czesc, "podstawa_czesci",
        )
    else:
        najnizsza = r.suma("najnizsza_podstawa", "Najniższa podstawa za cały miesiąc", najnizsza_pelna)

    if d.podstawa_zadeklarowana is None:
        podstawa = r.suma("podstawa_er", "Podstawa składek, najniższa", najnizsza)
        return r.wynik(podstawa, najnizsza)

    przepis = SUS_18C_8 if d.rodzaj is RodzajPodstawy.MZP else SUS_18_8A
    zadeklarowana = r.dana("podstawa_zadeklarowana", "Podstawa zadeklarowana", d.podstawa_zadeklarowana, Jednostka.ZL)
    if r.porownaj(
        "za_niska", "Zadeklarowana podstawa niższa od najniższej", zadeklarowana, Relacja.MNIEJSZE, najnizsza,
        (przepis,),
    ):
        minimum = kwota_tekst(najnizsza.wartosc)
        raise Odmowa(
            "zus.podstawa_ponizej_minimum",
            f"Podstawa {kwota_tekst(zadeklarowana.wartosc)} zł jest niższa od najniższej dozwolonej "
            f"w tym miesiącu ({minimum} zł).",
            f"Wpisz co najmniej {minimum} zł.",
            pole="podstawa_zadeklarowana",
            przepisy=(przepis,),
        )
    podstawa = r.suma("podstawa_er", "Podstawa zadeklarowana", zadeklarowana, przepisy=(przepis,))
    return r.wynik(podstawa, najnizsza)


def _najnizsza_pelna(r: Rachunek, d: DanePodstawy) -> Kwota:
    match d.rodzaj:
        case RodzajPodstawy.PELNA:
            prognoza = r.przepis("rdzen.prognozowane_wynagrodzenie")
            udzial = r.przepis("zus.pelna_podstawa_udzial")
            return r.iloczyn("najnizsza_pelna", "Najniższa podstawa pełna", prognoza, udzial, przepisy=(SUS_18_8,))
        case RodzajPodstawy.PREFERENCYJNA:
            minimalne = r.przepis("rdzen.minimalne_wynagrodzenie")
            udzial = r.przepis("zus.preferencyjna_podstawa_udzial")
            return r.iloczyn(
                "najnizsza_pelna", "Najniższa podstawa preferencyjna", minimalne, udzial, przepisy=(SUS_18A_1,),
            )
        case RodzajPodstawy.MZP:
            if d.podstawa_mzp is None:
                raise Odmowa(
                    "zus.brak_podstawy_mzp",
                    "Brakuje podstawy Małego ZUS Plus na ten rok.",
                    "Ustal podstawę na rok.",
                    pole="podstawa_mzp",
                    przepisy=(SUS_18C_1,),
                )
            mzp = r.dana("podstawa_mzp", "Podstawa Małego ZUS Plus za rok", d.podstawa_mzp, Jednostka.ZL)
            return r.suma("najnizsza_pelna", "Najniższa podstawa Małego ZUS Plus", mzp, przepisy=(SUS_18C_1,))


def skladki_miesiaca(r: Rachunek, d: DaneSkladek) -> Obliczenie:
    if not d.er:
        return r.wynik(
            *(
                r.zero(klucz, nazwa, "Za ten miesiąc nie ma emerytalnego i rentowego ubezpieczenia.", ())
                for klucz, nazwa in _KLUCZE_ZERO
            )
        )

    podstawa = r.policz(WYBOR_PODSTAWY_SPOLECZNE, d.podstawa)
    podstawa_er = r.z_obliczenia("podstawa_er", "Podstawa składek emerytalnej i rentowej", podstawa, "podstawa_er")
    najnizsza = r.z_obliczenia(
        "najnizsza_podstawa", "Najniższa podstawa wymiaru składek", podstawa, "najnizsza_podstawa",
    )
    stopa = r.z_obliczenia(
        "stopa", "Stopa wypadkowa", r.policz(WYBOR_STOPA_WYPADKOWEJ, d.stopa_wypadkowa), "stopa",
    )

    limit = r.przepis("rdzen.roczny_limit_podstawy")
    poprzednie = r.dana(
        "podstawy_er_od_poczatku_roku", "Podstawy składek roku przed tym miesiącem", d.podstawy_er_od_poczatku_roku,
        Jednostka.ZL,
    )
    r.porownaj(
        "limit_przekroczony", "Podstawy roku z tym miesiącem ponad limit",
        r.suma("suma_podstaw_roku", "Podstawy roku z tym miesiącem", poprzednie, podstawa_er),
        Relacja.WIEKSZE, limit, (SUS_19_1,),
    )
    pozostalo = r.roznica(
        "pozostalo_z_limitu", "Limit roczny minus podstawy roku przed tym miesiącem", limit, poprzednie,
        przepisy=(SUS_19_1,),
    )
    zero = r.zero("zero_limitu", "Zero", "Limit roczny jest wyczerpany.", (SUS_19_3,), skladniki=(pozostalo,))
    wolne = r.wieksza("wolne_z_limitu", "Wolna część limitu rocznego", zero, pozostalo, przepisy=(SUS_19_3,))
    podstawa_do_limitu = r.mniejsza(
        "podstawa_er_do_limitu", "Podstawa emerytalnej i rentowej do limitu rocznego", podstawa_er, wolne,
        przepisy=(SUS_19_3,),
    )

    prognoza = r.przepis("rdzen.prognozowane_wynagrodzenie")
    krotnosc = r.przepis("rdzen.krotnosc_limitu_chorobowej")
    limit_chorobowej = r.iloczyn(
        "limit_chorobowej", "Limit podstawy chorobowej", prognoza, krotnosc, przepisy=(SUS_20_3,),
    )
    if d.chorobowe:
        podstawa_chorobowa = r.mniejsza(
            "podstawa_chorobowa", "Podstawa chorobowej", podstawa_er, limit_chorobowej, przepisy=(SUS_20_1,),
        )
    else:
        podstawa_chorobowa = r.zero(
            "podstawa_chorobowa", "Podstawa chorobowej", "Za ten miesiąc nie ma chorobowego.", (SUS_20_1,),
        )
    if d.wypadkowe:
        podstawa_wypadkowa = r.suma("podstawa_wypadkowa", "Podstawa wypadkowej", podstawa_er, przepisy=(WYP_32_1,))
    else:
        podstawa_wypadkowa = r.zero(
            "podstawa_wypadkowa", "Podstawa wypadkowej", "Za ten miesiąc nie ma wypadkowego.", (WYP_32_1,),
        )

    # Każda składka zaokrąglana osobno, a klucze zaokrągleń zostają literałami, bo kontrola pokrycia je czyta.
    emerytalna_surowa = r.iloczyn(
        "emerytalna_surowa", "Składka emerytalna przed zaokrągleniem", podstawa_do_limitu,
        r.przepis("rdzen.stawka_emerytalna"), przepisy=(SUS_22_1_PKT1,),
    )
    emerytalna = r.zaokraglij(
        "emerytalna", "Składka emerytalna", emerytalna_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (DU_2022_1771_5_2,),
    )
    rentowa_surowa = r.iloczyn(
        "rentowa_surowa", "Składka rentowa przed zaokrągleniem", podstawa_do_limitu,
        r.przepis("rdzen.stawka_rentowa"), przepisy=(SUS_22_1_PKT2,),
    )
    rentowa = r.zaokraglij(
        "rentowa", "Składka rentowa", rentowa_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (DU_2022_1771_5_2,),
    )
    chorobowa_surowa = r.iloczyn(
        "chorobowa_surowa", "Składka chorobowa przed zaokrągleniem", podstawa_chorobowa,
        r.przepis("rdzen.stawka_chorobowa"), przepisy=(SUS_22_1_PKT3,),
    )
    chorobowa = r.zaokraglij(
        "chorobowa", "Składka chorobowa", chorobowa_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (DU_2022_1771_5_2,),
    )
    wypadkowa_surowa = r.iloczyn(
        "wypadkowa_surowa", "Składka wypadkowa przed zaokrągleniem", podstawa_wypadkowa, stopa,
        przepisy=(WYP_28_1,),
    )
    wypadkowa = r.zaokraglij(
        "wypadkowa", "Składka wypadkowa", wypadkowa_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (DU_2022_1771_5_2,),
    )

    if d.tytul is RodzajTytulu.OSOBA_WSPOLPRACUJACA:
        r.ustal(
            "finansuje", "Kto finansuje składki", Finansuje.PROWADZACY_DZIALALNOSC.value,
            "Składki osoby współpracującej finansuje prowadzący działalność.", (SUS_16_5A,),
        )
    else:
        r.ustal(
            "finansuje", "Kto finansuje składki", Finansuje.UBEZPIECZONY.value,
            "Składki finansuje sam ubezpieczony.", (SUS_16_4,),
        )

    razem = r.suma("razem", "Razem składki społeczne", emerytalna, rentowa, chorobowa, wypadkowa)
    return r.wynik(
        podstawa_er, podstawa_do_limitu, podstawa_chorobowa, podstawa_wypadkowa, najnizsza,
        emerytalna, rentowa, chorobowa, wypadkowa, razem,
    )


WYBOR_STOPA_WYPADKOWEJ: Wybor[DaneStopyWypadkowej] = Wybor(
    klucz="zus.stopa_wypadkowa",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(Wiersz(gdy=Gdy(), regula=stopa_wypadkowa_platnika, okno=Okno(OD, None)),),
)

WYBOR_CZESCI_MIESIACA: Wybor[DaneCzesciMiesiaca] = Wybor(
    klucz="zus.podstawa_czesci_miesiaca",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(Wiersz(gdy=Gdy(), regula=podstawa_czesci_miesiaca, okno=Okno(OD, None)),),
)

WYBOR_PODSTAWY_SPOLECZNE: Wybor[DanePodstawy] = Wybor(
    klucz="zus.podstawa_miesiaca",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(Wiersz(gdy=Gdy(), regula=podstawa_miesiaca, okno=Okno(OD, None)),),
)

WYBOR_SKLADKI_MIESIACA: Wybor[DaneSkladek] = Wybor(
    klucz="zus.skladki_miesiaca",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(Wiersz(gdy=Gdy(), regula=skladki_miesiaca, okno=Okno(OD, None)),),
)
