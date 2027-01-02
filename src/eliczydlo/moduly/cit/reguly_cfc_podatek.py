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
KOD_ROK_POWSTANIA = "cit.cfc_rok_powstania"
# Kody `cit.cfc_udzial`, `cit.cfc_dni` i `cit.cfc_podatnicy` są już w `reguly_cfc` i `usluga_cfc`. Tu się tylko pojawiają.
KODY_ODMOW: tuple[str, ...] = (KOD_UDZIAL_DOWIEDZIONY, KOD_ROK_POWSTANIA)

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
    # Zdanie drugie ust. 6a wyłącza te 8 %, gdy dochód jednostki już wszedł do podstawy z pkt 1 do 3 albo 5.
    if d.punkt == 4 and d.dochod_uwzgledniony_wczesniej:
        r.ustal(
            "jednostka.ust_6a_wylaczone", "Dochód już w podstawie z pkt 1 do 3 albo 5, 8 % nie wchodzi", True,
            "Zdanie drugie ust. 6a wyłącza 8 %.", (CIT_24A_6A,),
        )
        dochod = r.dana("jednostka.dochod", "Dochód jednostki", d.dochod, Jednostka.ZL)
    elif d.punkt == 4:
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


def _odlicz(
    r: Rachunek, d: DanePodatkuCfc, dochod: Kwota,
) -> tuple[tuple[Kwota, ...], tuple[Kwota, ...], Kwota]:
    """Odlicza kwoty z lat ubiegłych, od najstarszej, a potem odliczenia bieżącego roku.

    Zwraca odliczone kwoty, reszty z lat ubiegłych (po jednej na rok powstania, tylko dla kwot w pięciu latach) i
    nieodliczoną część odliczeń bieżącego roku. Kwota, której piąty rok minął, nie wchodzi ani do odliczenia, ani do reszt.
    """
    rok = d.koniec_roku.year
    lata_prog = r.przepis("cit.cfc_lata")
    pozostalo = dochod
    odliczone: list[Kwota] = []
    reszty: list[Kwota] = []
    for stara in sorted(d.nieodliczone_z_lat, key=lambda kwota: kwota.rok_powstania):
        lat = r.dana(
            f"odliczenie.{stara.rok_powstania}.lat", f"Lat od roku {stara.rok_powstania}",
            Decimal(rok - stara.rok_powstania), Jednostka.LATA,
        )
        if not r.porownaj(
            f"odliczenie.{stara.rok_powstania}.w_terminie", f"Kwota z roku {stara.rok_powstania} w pięciu latach",
            lat, Relacja.NIE_WIEKSZE, lata_prog, przepisy=(CIT_24A_5,),
        ):
            continue
        kwota = r.dana(
            f"odliczenie.{stara.rok_powstania}", f"Nieodliczone z roku {stara.rok_powstania}", stara.kwota, Jednostka.ZL,
        )
        wziete = r.mniejsza(
            f"odliczenie.{stara.rok_powstania}.wziete", f"Odliczone z roku {stara.rok_powstania}",
            kwota, pozostalo, przepisy=(CIT_24A_5,),
        )
        reszty.append(
            r.roznica(
                f"nieodliczone.{stara.rok_powstania}", f"Reszta z roku {stara.rok_powstania} po odliczeniu",
                kwota, wziete, przepisy=(CIT_24A_5,),
            ),
        )
        pozostalo = r.roznica(
            f"pozostalo.{stara.rok_powstania}", "Dochód pozostały po odliczeniu z lat ubiegłych",
            pozostalo, wziete, przepisy=(CIT_24A_4,),
        )
        odliczone.append(wziete)
    # Odliczenia bieżącego roku, dywidenda i dochód ze zbycia, idą po kwotach z lat ubiegłych.
    dywidenda = r.dana("odliczenie.dywidenda", "Dywidenda od jednostki", d.dywidenda, Jednostka.ZL)
    zbycie = r.dana("odliczenie.zbycie", "Dochód ze zbycia jednostki", d.dochod_ze_zbycia, Jednostka.ZL)
    biezace = r.suma("odliczenie.biezace", "Odliczenia bieżącego roku", dywidenda, zbycie, przepisy=(CIT_24A_4,))
    wziete_biezace = r.mniejsza(
        "odliczenie.biezace.wziete", "Odliczone z bieżącego roku", biezace, pozostalo, przepisy=(CIT_24A_4,),
    )
    # Część odliczeń bieżącego roku bez pokrycia w dochodzie zostaje na kolejne lata, ust. 5.
    nieodliczone = r.roznica(
        "nieodliczone", "Odliczenia bieżącego roku bez pokrycia", biezace, wziete_biezace, przepisy=(CIT_24A_5,),
    )
    return (*odliczone, wziete_biezace), tuple(reszty), nieodliczone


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

    wziete, reszty, nieodliczone = _odlicz(r, d, dochod_podatnika)
    odliczone = r.suma("odliczenia", "Odliczone łącznie", *wziete, przepisy=(CIT_24A_4,))
    po_odliczeniach = r.roznica(
        "podatnik.po_odliczeniach", "Dochód podatnika po odliczeniach", dochod_podatnika, odliczone, przepisy=(CIT_24A_4,),
    )
    podstawa_przed = r.wieksza(
        "podstawa.nieujemna", "Podstawa nie mniej niż zero", po_odliczeniach, zero, przepisy=(CIT_24A_4,),
    )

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
    return r.wynik(podstawa, podatek, nieodliczone, *reszty)


WYBOR_PODATEK_CFC: Wybor[DanePodatkuCfc] = Wybor(
    klucz=KLUCZ_WYBORU_PODATKU,
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=podatek_cfc, okno=_OKNO_OD_ROKU),
        BRAK_FORMA,
    ),
)

WYBORY = (WYBOR_PODATEK_CFC,)
