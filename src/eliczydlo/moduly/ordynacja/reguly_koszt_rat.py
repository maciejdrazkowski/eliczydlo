"""Reguły kosztu rat: plan rat z równym podziałem i dzienny koszt odsetek bez progu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_koszt_rat import DaneDziennegoKosztu, PlanRat
from eliczydlo.moduly.ordynacja.podstawy import ODS_2_1, OP_49_1, OP_53_1, OP_63_1
from eliczydlo.moduly.ordynacja.podstawy_koszt_rat import OP_67A_1_PKT_1, OP_67A_1_PKT_2
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_przed
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Ordynacja w tym brzmieniu obowiązuje od 21.04.2026 (DU/2026/622).
OD = date(2026, 4, 21)

# Program nie prowadzi harmonogramu dłuższego niż 120 rat, więc liczba rat ma górną granicę.
MAKS_RAT = 120

KODY_ODMOW: tuple[str, ...] = ("ordynacja.plan_rat_zakres", "ordynacja.plan_rat_daty")

_PLAN_RAT_PRZEPISY: tuple[Podstawa, ...] = (OP_67A_1_PKT_1, OP_67A_1_PKT_2, OP_49_1)


def plan_rat(r: Rachunek, p: PlanRat) -> Obliczenie:
    if p.kwota < 0:
        raise Odmowa(
            "ordynacja.kwota_ujemna",
            "Kwota zaległości nie może być ujemna.",
            "Wpisz kwotę, której nie zapłacono w terminie.",
            pole="kwota",
        )
    # Każda rata ma mieć co najmniej 1 zł, więc kwota nie może być mniejsza od liczby rat.
    if not 1 <= p.liczba_rat <= MAKS_RAT or p.kwota < p.liczba_rat:
        raise Odmowa(
            "ordynacja.plan_rat_zakres",
            "Podaj od 1 do 120 rat, a na każdą ratę co najmniej 1 zł.",
            "Zmień liczbę rat albo kwotę.",
            pole="liczba_rat",
        )
    # Pierwsza rata musi być po terminie i po wniosku, bo odroczenie nie cofa się w czasie.
    if p.pierwsza_rata <= p.termin or p.pierwsza_rata <= p.wniosek:
        raise Odmowa(
            "ordynacja.plan_rat_daty",
            "Pierwsza rata musi być po terminie płatności i po dniu wniosku.",
            "Podaj późniejszy dzień pierwszej raty.",
            pole="pierwsza_rata",
        )
    kwota = r.dana("kwota", "Należność do rozłożenia", p.kwota, Jednostka.ZL)
    liczba = r.dana("liczba_rat", "Liczba rat", Decimal(p.liczba_rat), Jednostka.SZTUKI)
    surowa = r.iloraz("rata_surowa", "Równa rata przed zaokrągleniem", kwota, liczba, przepisy=(OP_49_1,))
    rata_rowna = r.zaokraglij(
        "rata_rowna", "Równa rata zaokrąglona do grosza", surowa, Zaokraglenie.GROSZ_OD_POLOWY, _PLAN_RAT_PRZEPISY,
    )
    raty: list[Kwota] = []
    for nr in range(1, p.liczba_rat + 1):
        # Ostatnia rata bierze resztę, żeby suma rat zawsze równała się należności.
        if nr < p.liczba_rat:
            rata = r.suma(f"rata.{nr}", f"Rata {nr}", rata_rowna, przepisy=_PLAN_RAT_PRZEPISY)
        else:
            rata = r.roznica(
                f"rata.{nr}", "Ostatnia rata, reszta należności", kwota, *raty, przepisy=_PLAN_RAT_PRZEPISY,
            )
        raty.append(rata)
        # Każda rata liczy się od pierwszej, bo przesunięcie z poprzedniej raty gubi koniec miesiąca.
        miesiace = r.dana(
            f"miesiace.{nr}", f"Miesiące od pierwszej raty do raty {nr}", Decimal(nr - 1), Jednostka.MIESIACE,
        )
        dzien = r.przesun(f"dzien.{nr}", f"Dzień raty {nr} przed przesunięciem", p.pierwsza_rata, miesiace, ())
        r.termin("ordynacja.dzien_nastepny_roboczy", dzien_przed(dzien), jako=f"rata.{nr}")
    return r.wynik(*raty)


def dzienny_koszt(r: Rachunek, d: DaneDziennegoKosztu) -> Obliczenie:
    if d.kwota < 0:
        raise Odmowa(
            "ordynacja.kwota_ujemna",
            "Kwota zaległości nie może być ujemna.",
            "Wpisz kwotę, której nie zapłacono w terminie.",
            pole="kwota",
        )
    kwota = r.dana("kwota", "Zaległość bez odsetek", d.kwota, Jednostka.ZL)
    stawka = r.przepis("rdzen.stawka_odsetek_zwloki")
    licznik = r.iloczyn("licznik", "Kwota razy stawka odsetek", kwota, stawka, przepisy=(OP_53_1,))
    dni_roku = r.przepis("rdzen.dni_roku_odsetek")
    surowy = r.iloraz("koszt_surowy", "Koszt dnia przed zaokrągleniem", licznik, dni_roku, przepisy=(ODS_2_1,))
    # Koszt dnia nie ma progu, bo pokazuje tylko, ile przybywa za każdy dzień zwłoki.
    koszt = r.zaokraglij(
        "koszt_dnia", "Koszt dnia zaokrąglony do grosza", surowy, Zaokraglenie.GROSZ_OD_POLOWY, (OP_63_1,),
    )
    return r.wynik(koszt)


PLAN_RAT = Wybor(
    klucz="ordynacja.plan_rat",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=plan_rat, okno=Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

DZIENNY_KOSZT = Wybor(
    klucz="ordynacja.dzienny_koszt",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=dzienny_koszt, okno=Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY_KOSZT_RAT = (PLAN_RAT, DZIENNY_KOSZT)
