"""Podatek od dochodu zagranicznej jednostki kontrolowanej CIT, art. 24a ust. 1 do 12 i art. 27 ust. 2a ustawy o CIT.

Stawki i lata są w `przepisy/dane/cit.toml`. Kwota podatku zaokrąglana jest do pełnych złotych od 50 groszy.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.cit.dane_cfc import PanstwoCfc
from eliczydlo.moduly.cit.dane_cfc_podatek import DanePodatkuCfc
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_24A_1,
    CIT_24A_4,
    CIT_24A_5,
    CIT_24A_6A,
    CIT_24A_8,
    CIT_24A_9,
    CIT_24A_11,
    CIT_24A_12,
    OD_ROKU_PODATKOWEGO,
    OP_63_1,
)
from eliczydlo.moduly.cit.reguly_cfc import KOD_UDZIAL
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KLUCZ_WYBORU_PODATKU = "cit.podatek_cfc"
KLUCZ_TERMINU_ZEZNANIA = "cit.cfc_termin_zeznania"
KOD_DNI = "cit.cfc_dni"
KOD_PODATNICY = "cit.cfc_podatnicy"
KOD_UDZIAL_DOWIEDZIONY = "cit.cfc_udzial_dowiedziony"
# Kody `cit.cfc_udzial`, `cit.cfc_dni` i `cit.cfc_podatnicy` są już w `reguly_cfc` i `usluga_cfc`. Tu się tylko pojawiają.
KODY_ODMOW: tuple[str, ...] = (KOD_UDZIAL_DOWIEDZIONY,)

_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)
_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI))


def _sprawdz(d: DanePodatkuCfc) -> None:
    if not Decimal(0) <= d.udzial_w_zysku <= Decimal(1):
        raise Odmowa(
            kod=KOD_UDZIAL,
            komunikat="Udział musi być ułamkiem od 0 do 1.",
            co_dalej="Popraw udział.",
            pole="udzial_w_zysku",
        )
    if d.dni_kontroli > d.dni_roku:
        raise Odmowa(
            kod=KOD_DNI,
            komunikat="Dni kontroli przekraczają dni roku jednostki.",
            co_dalej="Popraw liczbę dni.",
            pole="dni_kontroli",
        )
    if d.liczba_podatnikow < 1:
        raise Odmowa(
            kod=KOD_PODATNICY,
            komunikat="Liczba podatników musi wynosić co najmniej 1.",
            co_dalej="Wpisz liczbę polskich podatników razem ze spółką.",
            pole="liczba_podatnikow",
        )
    if d.udzial_dowiedziony is not None and not Decimal(0) <= d.udzial_dowiedziony <= Decimal(1):
        raise Odmowa(
            kod=KOD_UDZIAL_DOWIEDZIONY,
            komunikat="Udział musi być ułamkiem od 0 do 1.",
            co_dalej="Popraw udział albo zostaw pole puste.",
            pole="udzial_dowiedziony",
        )


def _dochod_jednostki(r: Rachunek, d: DanePodatkuCfc, zero: Kwota) -> Kwota:
    # Przy punkcie 4 podstawą jest 8 % aktywów pasywnych, ust. 6a, a nie dochód. Ujemny dochód to zero.
    if d.punkt == 4:
        aktywa = r.dana("jednostka.aktywa_pasywne", "Aktywa pasywne jednostki", d.aktywa_pasywne, Jednostka.ZL)
        dochod = r.iloczyn(
            "jednostka.dochod_z_aktywow", "Dochód z aktywów pasywnych, 8 %",
            aktywa, r.przepis("cit.cfc_dochod_z_aktywow"), przepisy=(CIT_24A_6A,),
        )
    else:
        dochod = r.dana("jednostka.dochod", "Dochód jednostki", d.dochod, Jednostka.ZL)
    return r.wieksza("jednostka.dochod_nieujemny", "Dochód jednostki nie mniej niż zero", dochod, zero, przepisy=(CIT_24A_1,))


def _udzial_i_dni(r: Rachunek, d: DanePodatkuCfc) -> tuple[Kwota, Kwota]:
    # Państwo pozostałe i bez wymiany z wykazanym udziałem liczą się z udziału w zysku i dni kontroli.
    if d.panstwo is PanstwoCfc.POZOSTALE or (d.panstwo is PanstwoCfc.BEZ_WYMIANY_INFORMACJI and d.udzial_wykazany):
        udzial = r.dana("udzial.przyjety", "Udział w zysku jednostki", d.udzial_w_zysku, Jednostka.ULAMEK)
        dni = r.dana("dni.przyjete", "Dni kontroli", Decimal(d.dni_kontroli), Jednostka.DNI)
        return udzial, dni
    # Państwo szkodliwe i bez wymiany bez wykazanego udziału liczą się za cały rok, ust. 8 albo 9.
    dni = r.dana("dni.przyjete", "Cały rok jednostki", Decimal(d.dni_roku), Jednostka.DNI)
    if d.udzial_dowiedziony is not None:
        udzial = r.dana("udzial.przyjety", "Udział dowiedziony", d.udzial_dowiedziony, Jednostka.ULAMEK)
        return udzial, dni
    # Bez dowodu udział to jeden przez liczbę polskich podatników.
    przepisy = (CIT_24A_9,) if d.panstwo is PanstwoCfc.BEZ_WYMIANY_INFORMACJI else (CIT_24A_8,)
    jeden = r.dana("udzial.jeden", "Jeden podatnik w całości", Decimal(1), Jednostka.SZTUKI)
    liczba = r.dana("udzial.liczba_podatnikow", "Liczba polskich podatników", Decimal(d.liczba_podatnikow), Jednostka.SZTUKI)
    udzial = r.iloraz("udzial.przyjety", "Udział bez dowodu: jeden przez liczbę podatników", jeden, liczba, przepisy=przepisy)
    return udzial, dni


def _odliczenia(r: Rachunek, d: DanePodatkuCfc) -> Kwota:
    skladniki: list[Kwota] = [
        r.dana("odliczenie.dywidenda", "Dywidenda od jednostki", d.dywidenda, Jednostka.ZL),
        r.dana("odliczenie.zbycie", "Dochód ze zbycia jednostki", d.dochod_ze_zbycia, Jednostka.ZL),
    ]
    lata_prog = r.przepis("cit.cfc_lata")
    for numer, kwota in enumerate(d.nieodliczone_z_lat):
        # Kwota odlicza się tylko w pięciu kolejnych latach od powstania, ust. 5.
        lat = r.dana(
            f"odliczenie.lata.{numer}.wiek", f"Lat od roku {kwota.rok_powstania_do.year}",
            Decimal(kwota.lat_minelo), Jednostka.LATA,
        )
        if r.porownaj(
            f"odliczenie.lata.{numer}.w_terminie", "Kwota z lat w okresie odliczenia",
            lat, Relacja.NIE_WIEKSZE, lata_prog, przepisy=(CIT_24A_5,),
        ):
            skladniki.append(
                r.dana(f"odliczenie.lata.{numer}", f"Nieodliczone z roku {kwota.rok_powstania_do.year}", kwota.kwota, Jednostka.ZL),
            )
    return r.suma("odliczenia", "Odliczenia: dywidenda, zbycie i kwoty z lat", *skladniki, przepisy=(CIT_24A_4,))


def podatek_cfc(r: Rachunek, d: DanePodatkuCfc) -> Obliczenie:
    """Podatek od dochodu zagranicznej jednostki kontrolowanej i termin zeznania, art. 24a ust. 1 do 12 i art. 27 ust. 2a."""
    _sprawdz(d)
    zero = r.zero("zero", "Zero, gdy nie ma czego odliczać", "Wynik nie może być ujemny.", przepisy=(CIT_24A_4,))
    dochod_jednostki = _dochod_jednostki(r, d, zero)
    udzial, dni = _udzial_i_dni(r, d)
    # Dochód podatnika: dochód jednostki razy udział, za dni przypadające na udział. Mnożenie przed dzieleniem.
    przed = r.iloczyn("podatnik.dochod_udzialu", "Dochód jednostki razy udział", dochod_jednostki, udzial, przepisy=(CIT_24A_8,))
    dni_roku = r.dana("dni.roku", "Dni roku jednostki", Decimal(d.dni_roku), Jednostka.DNI)
    dochod_podatnika = r.proporcja(
        "podatnik.dochod", "Dochód podatnika za dni udziału", przed, dni, dni_roku, przepisy=(CIT_24A_8,),
    )

    odliczenia = _odliczenia(r, d)
    po_odliczeniach = r.roznica(
        "podatnik.po_odliczeniach", "Dochód podatnika po odliczeniach", dochod_podatnika, odliczenia, przepisy=(CIT_24A_4,),
    )
    podstawa_przed = r.wieksza(
        "podstawa.nieujemna", "Podstawa nie mniej niż zero", po_odliczeniach, zero, przepisy=(CIT_24A_4,),
    )
    # Odliczenia bez pokrycia w dochodzie podatnika, ust. 5: zostają na kolejne lata.
    bez_pokrycia = r.roznica(
        "nieodliczone.surowe", "Odliczenia ponad dochód podatnika", odliczenia, dochod_podatnika, przepisy=(CIT_24A_5,),
    )
    nieodliczone = r.wieksza("nieodliczone", "Odliczenia bez pokrycia", bez_pokrycia, zero, przepisy=(CIT_24A_5,))

    podstawa = r.zaokraglij(
        "podstawa", "Podstawa opodatkowania", podstawa_przed, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,),
    )
    stawka = r.przepis("cit.cfc_stawka")
    podatek_surowy = r.iloczyn("podatek_surowy", "Podatek 19 % od podstawy", podstawa, stawka, przepisy=(CIT_24A_1,))

    # Podatek zagraniczny i podatek jednostki zależnej odejmuje się, ust. 11 i 12. Zagraniczny w proporcji dochodu podatnika.
    zagraniczny = r.dana("podatek.zagraniczny", "Podatek zagraniczny jednostki", d.podatek_zagraniczny, Jednostka.ZL)
    if dochod_jednostki.wartosc == 0:
        # Bez dochodu jednostki nie ma proporcji, więc podatek zagraniczny nie zmniejsza podatku podatnika.
        udzial_zagraniczny = r.zero(
            "podatek.zagraniczny_podatnika", "Podatek zagraniczny w proporcji, brak dochodu jednostki",
            "Jednostka nie ma dochodu.", przepisy=(CIT_24A_12,),
        )
    else:
        udzial_zagraniczny = r.proporcja(
            "podatek.zagraniczny_podatnika", "Podatek zagraniczny w proporcji dochodu podatnika do dochodu jednostki",
            zagraniczny, dochod_podatnika, dochod_jednostki, przepisy=(CIT_24A_12,),
        )
    jednostka_zalezna = r.dana(
        "podatek.jednostki_zaleznej", "Podatek jednostki zależnej", d.podatek_jednostki_zaleznej, Jednostka.ZL,
    )
    odliczone_podatki = r.suma(
        "podatek.odliczone", "Podatek zagraniczny i podatek jednostki zależnej",
        udzial_zagraniczny, jednostka_zalezna, przepisy=(CIT_24A_11, CIT_24A_12),
    )
    netto = r.roznica(
        "podatek.netto", "Podatek po odliczeniu podatków zagranicznych", podatek_surowy, odliczone_podatki,
        przepisy=(CIT_24A_11, CIT_24A_12),
    )
    nieujemny = r.wieksza(
        "podatek.nieujemny", "Podatek nie mniej niż zero", netto, zero, przepisy=(CIT_24A_11, CIT_24A_12),
    )
    podatek = r.zaokraglij("podatek", "Podatek", nieujemny, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))

    r.termin(KLUCZ_TERMINU_ZEZNANIA, d.koniec_roku)
    return r.wynik(podstawa, podatek, nieodliczone)


WYBOR_PODATEK_CFC: Wybor[DanePodatkuCfc] = Wybor(
    klucz=KLUCZ_WYBORU_PODATKU,
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=podatek_cfc, okno=_OKNO_OD_ROKU),
        BRAK_FORMA,
    ),
)

WYBORY = (WYBOR_PODATEK_CFC,)
