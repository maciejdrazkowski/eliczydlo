"""Reguły zagranicznej jednostki kontrolowanej CIT, art. 24a ustawy o CIT: status jednostki i termin rejestru.

Progi są w `przepisy/dane/cit.toml`. Porównania idą na kwotach w złotych i na ułamkach, bez zaokrągleń po drodze.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.cit.dane_cfc import DaneStatusuCfc, DaneTerminuRejestrowCfc, PanstwoCfc
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_24A_3_1,
    CIT_24A_3_2,
    CIT_24A_3_3A,
    CIT_24A_3_3B,
    CIT_24A_3_3C,
    CIT_24A_3_4A,
    CIT_24A_3_4B,
    CIT_24A_3_4C,
    CIT_24A_3_4D,
    CIT_24A_3_5A,
    CIT_24A_3_5B,
    CIT_24A_3_5C,
    CIT_24A_3_5D,
    CIT_24A_10,
    CIT_24A_13,
    CIT_24A_16,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KOD_UDZIAL = "cit.cfc_udzial"
KOD_PRZYCHODY_ZERO = "cit.cfc_przychody_zero"
KODY_ODMOW: tuple[str, ...] = (KOD_UDZIAL, KOD_PRZYCHODY_ZERO)

KLUCZ_WYBORU_STATUSU = "cit.cfc_status"
KLUCZ_WYBORU_TERMINU = "cit.cfc_rejestr_termin"
# Przepis terminu w danych przepisów. Liczy się od dnia otrzymania żądania, nie od końca roku.
KLUCZ_TERMINU = "cit.cfc_termin_rejestrow"
# Ustalenie, pod którym termin trafia do wyniku. Usługa czyta termin po tej nazwie.
KLUCZ_USTALENIA_TERMINU = "termin_rejestrow"

_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)
_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI))


def _sprawdz(d: DaneStatusuCfc) -> None:
    if not Decimal(0) <= d.udzial <= Decimal(1):
        raise Odmowa(
            kod=KOD_UDZIAL,
            komunikat="Udział musi być ułamkiem od 0 do 1.",
            co_dalej="Popraw udział.",
            pole="udzial",
        )
    if d.przychody <= 0:
        raise Odmowa(
            kod=KOD_PRZYCHODY_ZERO,
            komunikat="Bez przychodów nie da się policzyć udziałów.",
            co_dalej="Wpisz przychody jednostki albo oceń ją według aktywów.",
            pole="przychody",
        )


def _punkt(pkt1: bool, pkt2: bool, pkt3: bool, pkt5: bool, pkt4: bool) -> str:
    # Kolejność 1, 2, 3, 5, 4 wybiera punkt do wyniku, gdy pasuje więcej niż jeden. Pkt 5 przed 4 jak w ust. 6a.
    for nazwa, spelniony in (("pkt 1", pkt1), ("pkt 2", pkt2), ("pkt 3", pkt3), ("pkt 5", pkt5), ("pkt 4", pkt4)):
        if spelniony:
            return nazwa
    return ""


def cfc_status(r: Rachunek, d: DaneStatusuCfc) -> Obliczenie:
    """Czy zagraniczna jednostka jest kontrolowana, który punkt to przesądza i czy trzeba prowadzić rejestr."""
    _sprawdz(d)
    udzial = r.dana("udzial", "Udział w kapitale, głosach albo zysku", d.udzial, Jednostka.ULAMEK)
    udzial_ponad = r.porownaj(
        "kontrola.udzial", "Udział większy niż próg kontroli", udzial, Relacja.WIEKSZE,
        r.przepis("cit.cfc_kontrola"), przepisy=(CIT_24A_3_3A, CIT_24A_3_4A, CIT_24A_3_5A),
    )
    # Kontrola to udział ponad próg albo kontrola faktyczna. Pkt 3 lit. a, pkt 4 lit. a i pkt 5 lit. a to tę samą kontrolę.
    kontrola = udzial_ponad or d.kontrola_faktyczna
    r.ustal(
        "kontrola", "Kontrola nad jednostką", kontrola, "Udział większy niż próg albo kontrola faktyczna.",
        (CIT_24A_3_3A, CIT_24A_3_4A, CIT_24A_3_5A),
    )

    przychody = r.dana("przychody", "Przychody jednostki", d.przychody, Jednostka.ZL)
    przychody_pasywne = r.dana("przychody_pasywne", "Przychody pasywne jednostki", d.przychody_pasywne, Jednostka.ZL)
    prog_pasywnych = r.iloczyn(
        "pasywne.prog", "Próg przychodów pasywnych, część przychodów", przychody,
        r.przepis("cit.cfc_przychody_pasywne"), przepisy=(CIT_24A_3_3B,),
    )
    pasywne_pkt3 = r.porownaj(
        "pasywne.pkt3", "Przychody pasywne co najmniej próg", przychody_pasywne, Relacja.NIE_MNIEJSZE,
        prog_pasywnych, przepisy=(CIT_24A_3_3B,),
    )

    # Niski podatek: różnica między podatkiem hipotetycznym a zapłaconym ma być co najmniej progiem części hipotetycznego.
    hipotetyczny = r.dana(
        "podatek.hipotetyczny", "Podatek, gdyby płaciła polski CIT", d.podatek_polski_hipotetyczny, Jednostka.ZL,
    )
    zaplacony = r.dana("podatek.zaplacony", "Podatek faktycznie zapłacony", d.podatek_zaplacony, Jednostka.ZL)
    roznica = r.roznica(
        "podatek.roznica", "Różnica podatku hipotetycznego i zapłaconego", hipotetyczny, zaplacony,
        przepisy=(CIT_24A_3_3C,),
    )
    prog_podatku = r.iloczyn(
        "podatek.prog", "Próg różnicy podatkowej, część podatku hipotetycznego", hipotetyczny,
        r.przepis("cit.cfc_podatek_nizszy"), przepisy=(CIT_24A_3_3C, CIT_24A_3_4B, CIT_24A_3_5D),
    )
    niski = r.porownaj(
        "podatek.niski", "Różnica co najmniej próg podatku", roznica, Relacja.NIE_MNIEJSZE, prog_podatku,
        przepisy=(CIT_24A_3_3C, CIT_24A_3_4B, CIT_24A_3_5D),
    )

    aktywa = r.dana("aktywa", "Wartość bilansowa aktywów jednostki", d.aktywa, Jednostka.ZL)
    aktywa_pasywne = r.dana("aktywa_pasywne", "Aktywa pasywne jednostki", d.aktywa_pasywne, Jednostka.ZL)
    aktywa_do_proporcji = r.dana(
        "aktywa_do_proporcji", "Aktywa pasywne do proporcji", d.aktywa_do_proporcji, Jednostka.ZL,
    )
    prog_przychodow_aktywow = r.iloczyn(
        "pkt4.prog_przychodow", "Próg przychodów pasywnych od aktywów pasywnych", aktywa_pasywne,
        r.przepis("cit.cfc_przychody_do_aktywow"), przepisy=(CIT_24A_3_4C,),
    )
    pasywne_pkt4 = r.porownaj(
        "pkt4.przychody", "Przychody pasywne mniejsze niż próg od aktywów", przychody_pasywne, Relacja.MNIEJSZE,
        prog_przychodow_aktywow, przepisy=(CIT_24A_3_4C,),
    )
    prog_aktywow = r.iloczyn(
        "pkt4.prog_aktywow", "Próg udziału aktywów w aktywach jednostki", aktywa,
        r.przepis("cit.cfc_udzial_aktywow"), przepisy=(CIT_24A_3_4D,),
    )
    aktywa_pkt4 = r.porownaj(
        "pkt4.aktywa", "Aktywa do proporcji co najmniej próg udziału", aktywa_do_proporcji, Relacja.NIE_MNIEJSZE,
        prog_aktywow, przepisy=(CIT_24A_3_4D,),
    )

    dochod = r.dana("dochod", "Dochód jednostki", d.dochod, Jednostka.ZL)
    zatrudnienie = r.dana("koszty_zatrudnienia", "Roczne koszty zatrudnienia", d.koszty_zatrudnienia, Jednostka.ZL)
    umorzenie = r.dana("umorzenie", "Zakumulowane odpisy amortyzacyjne", d.umorzenie, Jednostka.ZL)
    podstawa_wzoru = r.suma(
        "pkt5.podstawa_wzoru", "Aktywa, koszty zatrudnienia i odpisy razem", aktywa, zatrudnienie, umorzenie,
        przepisy=(CIT_24A_3_5B,),
    )
    prog_dochodu = r.iloczyn(
        "pkt5.prog_dochodu", "Dochód według wzoru: podstawa razem przez procent", podstawa_wzoru,
        r.przepis("cit.cfc_dochod_wzor"), przepisy=(CIT_24A_3_5B,),
    )
    dochod_ponad = r.porownaj(
        "pkt5.dochod", "Dochód większy niż według wzoru", dochod, Relacja.WIEKSZE, prog_dochodu,
        przepisy=(CIT_24A_3_5B,),
    )
    niepowiazani = r.dana(
        "pkt5.niepowiazani", "Przychody od podmiotów niepowiązanych w tym państwie",
        d.przychody_od_niepowiazanych_w_panstwie, Jednostka.ZL,
    )
    prog_niepowiazanych = r.iloczyn(
        "pkt5.prog_niepowiazanych", "Próg przychodów od niepowiązanych, część przychodów", przychody,
        r.przepis("cit.cfc_niepowiazani"), przepisy=(CIT_24A_3_5C,),
    )
    niepowiazani_pkt5 = r.porownaj(
        "pkt5.niepowiazani_prog", "Przychody od niepowiązanych mniejsze niż próg", niepowiazani, Relacja.MNIEJSZE,
        prog_niepowiazanych, przepisy=(CIT_24A_3_5C,),
    )

    pkt1 = d.panstwo is PanstwoCfc.SZKODLIWE
    # Pkt 3 to trzy warunki naraz: kontrola, przychody pasywne i niski podatek.
    pkt3 = kontrola and pasywne_pkt3 and niski
    # Ust. 10: państwo bez wymiany informacji liczy się tylko wtedy, gdy spełnione są wszystkie warunki pkt 3.
    pkt2 = d.panstwo is PanstwoCfc.BEZ_WYMIANY_INFORMACJI and pkt3
    pkt5 = kontrola and dochod_ponad and niepowiazani_pkt5 and niski
    pkt4 = kontrola and niski and pasywne_pkt4 and aktywa_pkt4

    ue = d.istotna_dzialalnosc_ue
    r.ustal(
        "ue", "Istotna rzeczywista działalność w UE albo EOG", ue,
        "Przy takiej działalności przepisy ust. 1 nie stosują się.", (CIT_24A_16,),
    )
    if ue:
        jest = False
        punkt = "ust. 16"
        # Ust. 13 zdanie drugie: dla jednostek z siedzibą w UE albo EOG rejestr obejmuje tylko spełniające pkt 3.
        rejestr = pkt3
    else:
        punkt = _punkt(pkt1, pkt2, pkt3, pkt5, pkt4)
        jest = punkt != ""
        # Ust. 13 zdanie pierwsze: rejestr dla pkt 1 i 2 oraz pkt 3 lit. a, czyli dla kontroli. Ust. 10 odsyła do ust. 13.
        rejestr = pkt1 or d.panstwo is PanstwoCfc.BEZ_WYMIANY_INFORMACJI or kontrola

    r.ustal(
        "punkt", "Punkt art. 24a ust. 3, który przesądza o statusie", punkt,
        "Pierwszy spełniony punkt; „ust. 16”, gdy działalność w UE wyłącza przepisy; puste, gdy żaden.",
        (CIT_24A_3_1, CIT_24A_3_2, CIT_24A_10, CIT_24A_16),
    )
    r.ustal(
        "jest_cfc", "Zagraniczna jednostka kontrolowana", jest, "Jest, gdy pasuje punkt i nie ma działalności w UE.",
        (CIT_24A_3_1, CIT_24A_3_2, CIT_24A_16),
    )
    r.ustal(
        "rejestr_wymagany", "Rejestr zagranicznych jednostek", rejestr,
        "Pkt 1 i 2 oraz kontrola wymagają rejestru; w UE tylko dla jednostek spełniających pkt 3.",
        (CIT_24A_13,),
    )
    return r.wynik()


def termin_rejestrow(r: Rachunek, d: DaneTerminuRejestrowCfc) -> Obliczenie:
    """Termin udostępnienia rejestru po żądaniu urzędu, art. 24a ust. 14."""
    r.termin(KLUCZ_TERMINU, d.otrzymano, jako=KLUCZ_USTALENIA_TERMINU)
    return r.wynik()


WYBOR_CFC: Wybor[DaneStatusuCfc] = Wybor(
    klucz=KLUCZ_WYBORU_STATUSU,
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=cfc_status, okno=_OKNO_OD_ROKU),
        BRAK_FORMA,
    ),
)

WYBOR_TERMIN_REJESTROW: Wybor[DaneTerminuRejestrowCfc] = Wybor(
    klucz=KLUCZ_WYBORU_TERMINU,
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=termin_rejestrow, okno=_OKNO_OD_ROKU),
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneStatusuCfc] | Wybor[DaneTerminuRejestrowCfc], ...] = (
    WYBOR_CFC,
    WYBOR_TERMIN_REJESTROW,
)
