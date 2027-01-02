"""Wspólne rozliczenie małżonków, samotnego rodzica i dochody dzieci (art. 6 i 7 ustawy o PIT)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.dane_wspolne import (
    DaneDzieci,
    DanePrawa,
    DaneWspolne,
    Dziecko,
    Nierezydent,
    RodzajDziecka,
    Sposob,
)
from eliczydlo.moduly.pit.podstawy import (
    PIT_6_2,
    PIT_6_2_2,
    PIT_6_3A,
    PIT_6_4C,
    PIT_6_4C_3,
    PIT_6_4E,
    PIT_6_4F,
    PIT_6_4G,
    PIT_6_6A,
    PIT_6_8_1,
    PIT_6_8_2,
    PIT_7_1,
    PIT_7_2,
    PIT_7_3,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_ryczalt, brak_spolka, f_osoba
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Stan prawny od 2026 r., tak jak w reguly.py. Rok 2025 i wcześniej nie ma reguły.
OD = date(2026, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.wspolne_przy_liniowym",
    "pit.wspolne_nie_przysluguje",
    "pit.wspolne_brak_daty",
    "pit.nierezydent_bez_przychodow",
    "pit.dzieci_separacja",
)


_OPIS_WSPOLNOSC = "Małżonkowie byli razem w roku rozliczenia."


def prawo_do_wspolnego(r: Rachunek, d: DanePrawa) -> Obliczenie:
    warunki: list[bool] = []
    match d.sposob:
        case Sposob.MALZONKOWIE:
            warunki.append(_wspolnosc_malzonkow(r, d))
        case Sposob.PO_SMIERCI_MALZONKA:
            warunki.append(_ustal(r, "wspolnosc", "Małżeństwo istniało w roku", d.wspolnosc, _OPIS_WSPOLNOSC, (PIT_6_2,)))
            warunki.append(_zgon_po_smierci(r, d))
        case Sposob.SAMOTNY_RODZIC:
            warunki.append(_samotny_rodzic(r, d))
        case _:
            assert_never(d.sposob)
    warunki.append(_bez_wylaczen(r, d))
    if d.nierezydent is not None:
        warunki.append(_nierezydent(r, d.nierezydent))
    przysluguje = all(warunki)
    opis = "Wszystkie warunki są spełnione." if przysluguje else "Jeden z warunków nie jest spełniony."
    r.ustal("przysluguje", "Prawo do wspólnego rozliczenia", przysluguje, opis, (PIT_6_2,))
    return r.wynik()


def podatek_wspolny_skala(r: Rachunek, d: DaneWspolne) -> Obliczenie:
    # Import jest w funkcji, bo reguly.py składa wybory z tego modułu i import na górze tworzyłby cykl.
    from eliczydlo.moduly.pit.reguly import PODATEK_ROCZNY

    osoba = _dochod_po_odliczeniach(r, "osoba", d.dochod, d.odliczenia)
    malzonek = _dochod_po_odliczeniach(r, "malzonek", d.dochod_malzonka, d.odliczenia_malzonka)
    suma = r.suma("suma_dochodow", "Suma dochodów małżonków", osoba, malzonek, przepisy=(PIT_6_2,))
    dwa = r.dana("dzielnik_polowy", "Dzielnik, połowa", Decimal(2), Jednostka.SZTUKI)
    polowa_surowa = r.iloraz("polowa_sumy", "Połowa sumy dochodów", suma, dwa, (PIT_6_2,))
    # Połowę zaokrągla się jak podstawę, a podatek liczy się od niej i dopiero po podwojeniu zaokrągla.
    polowa = r.zaokraglij(
        "polowa_sumy_zaokraglona",
        "Połowa sumy do pełnych złotych",
        polowa_surowa,
        Zaokraglenie.ZLOTY_OD_50_GR,
        (OP_63_1, PIT_6_2),
    )
    od_polowy = r.policz(
        PODATEK_ROCZNY, DanePodatku(dochod=polowa.wartosc, inne_dochody=Decimal(0), odliczenia=Decimal(0))
    )
    surowy = r.z_obliczenia(
        "podatek_od_polowy_przed_zaokragleniem",
        "Podatek od połowy przed zaokrągleniem",
        od_polowy,
        "podatek_przed_zaokragleniem",
    )
    podwojony = r.iloczyn(
        "podatek_przed_zaokragleniem", "Podatek od połowy razy dwa", surowy, dwa, przepisy=(PIT_6_2,)
    )
    podatek = r.zaokraglij(
        "podatek", "Podatek", podwojony, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, PIT_6_2)
    )
    return r.wynik(polowa, podatek)


def dochody_dzieci(r: Rachunek, d: DaneDzieci) -> Obliczenie:
    dochod = r.dana("dochod_dziecka", "Dochód dziecka", d.dochod_dzieci, Jednostka.ZL)
    if not d.prawo_pobierania_pozytkow:
        # Bez prawa pożytków nic się nie dolicza, a zero wiąże się z dochodem dziecka, który zostaje przy dziecku.
        doliczenie = r.zero(
            "doliczenie", "Dochód dziecka do doliczenia", "bez prawa pobierania pożytków", (PIT_7_1,),
            skladniki=(dochod,),
        )
    else:
        if d.rozliczenie_wspolne:
            doliczenie = r.suma("doliczenie", "Dochód dziecka do doliczenia", dochod, przepisy=(PIT_7_1,))
        elif d.jedyny_rodzic:
            # Jedyny rodzic dolicza cały dochód dziecka, bo drugiego rodzica w rozliczeniu nie ma (art. 7 ust. 1).
            doliczenie = r.suma("doliczenie", "Dochód dziecka do doliczenia", dochod, przepisy=(PIT_7_1,))
        else:
            if not d.rodzice_sa_malzonkami:
                # Połowa z art. 7 ust. 2 dotyczy tylko małżonków, więc przy dwójgu rodziców bez ślubu program nie dzieli dochodu sam.
                raise Odmowa(
                    "pit.dzieci_separacja",
                    "Przy rodzicach, którzy nie są małżonkami, dochodu dziecka nie dzieli się automatycznie po połowie.",
                    "Ustal, któremu z rodziców przysługuje dochód dziecka, i wpisz go u tej osoby.",
                    pole="rodzice_sa_malzonkami",
                    przepisy=(PIT_7_1, PIT_7_2),
                )
            if d.separacja:
                # Przy separacji przepis nie mówi, któremu z rodziców doliczyć dochód, więc program nie dzieli go sam.
                raise Odmowa(
                    "pit.dzieci_separacja",
                    "Przy separacji dochodu dziecka nie dzieli się automatycznie po połowie.",
                    "Ustal, któremu z rodziców przysługuje dochód dziecka, i wpisz go u tej osoby.",
                    pole="separacja",
                    przepisy=(PIT_7_1, PIT_7_3),
                )
            dwa = r.dana("dzielnik_polowy", "Dzielnik, połowa", Decimal(2), Jednostka.SZTUKI)
            doliczenie = r.iloraz("doliczenie", "Dochód dziecka do doliczenia", dochod, dwa, (PIT_7_2,))
    return r.wynik(doliczenie)


def wspolne_nie_przysluguje(warunki: str) -> Odmowa:
    # Odmowę rzuca usługa zeznania, gdy prawo do wspólnego rozliczenia nie przysługuje.
    return Odmowa(
        "pit.wspolne_nie_przysluguje",
        f"Wspólne rozliczenie nie przysługuje: {warunki}.",
        "Złóż zeznanie osobno.",
        pole="sposob",
        przepisy=(PIT_6_2,),
    )


def _wspolnosc_malzonkow(r: Rachunek, d: DanePrawa) -> bool:
    slub_w_roku = d.slub is not None and d.slub.year == d.rok
    _ustal(r, "slub_w_roku", "Ślub w roku rozliczenia", slub_w_roku, "Ślub zawarty w roku rozliczenia.", (PIT_6_2_2,))
    # Sam ślub w roku nie wystarcza: wspólność trwa od ślubu do końca roku, a pole wspólności to potwierdza (art. 6 ust. 2 pkt 2).
    return _ustal(r, "wspolnosc", "Małżeństwo istniało w roku", d.wspolnosc, _OPIS_WSPOLNOSC, (PIT_6_2,))


def _zgon_po_smierci(r: Rachunek, d: DanePrawa) -> bool:
    if d.zgon is None:
        raise _brak_daty("zgon", "Brakuje daty zgonu małżonka.", "Podaj datę zgonu małżonka.")
    if d.zeznanie is None:
        raise _brak_daty(
            "zeznanie", "Brakuje dnia złożenia zeznania.", "Podaj dzień złożenia zeznania."
        )
    # Zgon w roku albo po nim, a przed zeznaniem. Zgon przed rokiem rozliczenia nie daje prawa.
    w_roku_lub_pozniej = r.porownaj_dni(
        "zgon_od_poczatku_roku",
        "Zgon w roku albo po nim",
        d.zgon,
        Relacja.NIE_MNIEJSZE,
        date(d.rok, 1, 1),
        (PIT_6_6A,),
    )
    przed_zeznaniem = r.porownaj_dni(
        "zgon_przed_zeznaniem",
        "Zgon przed złożeniem zeznania",
        d.zgon,
        Relacja.MNIEJSZE,
        d.zeznanie,
        (PIT_6_6A,),
    )
    return w_roku_lub_pozniej and przed_zeznaniem


def _samotny_rodzic(r: Rachunek, d: DanePrawa) -> bool:
    stan = _ustal(
        r, "stan_samotny", "Stan samotnego wychowywania dziecka", d.stan_samotny,
        "Stan z art. 6 ust. 4c.", (PIT_6_4C,),
    )
    bez_wspolnego = _ustal(
        r, "bez_wspolnego_wychowania", "Brak wspólnego wychowania z drugim rodzicem",
        not d.wychowuje_z_drugim_rodzicem, "Drugi rodzic nie wychowuje dziecka wspólnie.", (PIT_6_4F,),
    )
    dziecko = _jest_dziecko_ust_4c(r, d)
    return stan and bez_wspolnego and dziecko


def _jest_dziecko_ust_4c(r: Rachunek, d: DanePrawa) -> bool:
    spelnia = [_dziecko_ust_4c(r, numer, dziecko, d.rok) for numer, dziecko in enumerate(d.dzieci, start=1)]
    return _ustal(
        r, "dziecko_ust_4c", "Co najmniej jedno dziecko spełnia ust. 4c", any(spelnia),
        "Dziecko spełnia warunki art. 6 ust. 4c.", (PIT_6_4C,),
    )


def _dziecko_ust_4c(r: Rachunek, numer: int, dziecko: Dziecko, rok: int) -> bool:
    if dziecko.rodzaj is not RodzajDziecka.UCZACE_SIE:
        # Małoletni i dziecko z zasiłkiem albo rentą nie mają limitu wieku ani dochodu.
        return True
    wiek = r.przepis("pit.wiek_uczacego", jako=f"wiek_uczacego_{numer}")
    dwudzieste_piate = r.przesun(
        f"dziecko{numer}_25_urodziny", "25. urodziny dziecka", dziecko.urodzone, wiek, (PIT_6_4C_3,)
    )
    # W wieku jest dziecko, którego 25. urodziny przypadają po 1 stycznia, bo przez jakiś dzień nie miało 25 lat.
    mlode = r.porownaj_dni(
        f"dziecko{numer}_mlode",
        "25. urodziny po 1 stycznia roku",
        dwudzieste_piate,
        Relacja.WIEKSZE,
        date(rok, 1, 1),
        (PIT_6_4C_3,),
    )
    if not mlode:
        return False
    # Limit dochodu sprawdza się tylko dla dziecka w wieku, więc dziecko po 25. roku nie wymaga renty.
    limit = _limit_dochodu_uczacego(r, rok, numer)
    dochod = r.dana(f"dziecko{numer}_dochod", "Dochód dziecka", dziecko.dochody, Jednostka.ZL)
    return r.porownaj(
        f"dziecko{numer}_dochod_w_limicie",
        "Dochód nie większy niż limit",
        dochod,
        Relacja.NIE_WIEKSZE,
        limit,
        (PIT_6_4E,),
    )


def _limit_dochodu_uczacego(r: Rachunek, rok: int, numer: int) -> Kwota:
    # Limit liczy się z renty z grudnia, bo przepis odnosi się do renty obowiązującej na koniec roku.
    renta = r.przepis("pit.renta_socjalna", dzien=date(rok, 12, 31), jako=f"renta_socjalna_{numer}")
    krotnosc = r.przepis("pit.renta_krotnosc", jako=f"renta_krotnosc_{numer}")
    return r.iloczyn(
        f"limit_dochodu_{numer}", "Limit dochodu dziecka uczącego się: 12 renty", renta, krotnosc,
        przepisy=(PIT_6_4E,),
    )


def _bez_wylaczen(r: Rachunek, d: DanePrawa) -> bool:
    liniowy = _ustal(
        r, "liniowy_lub_ryczalt", "Stosowanie liniowego albo ryczałtu", d.liniowy_lub_ryczalt,
        "Ktoś z małżonków albo dziecko ma w roku przychody, koszty, doliczenia albo odliczenia z art. 30c "
        "albo ustawy o ryczałcie.", (PIT_6_8_1,),
    )
    tonazowy = _ustal(
        r, "tonazowy_lub_okretowy", "Podatek tonażowy albo przemysł okrętowy", d.tonazowy_lub_okretowy,
        "Ktoś podlega ustawie o podatku tonażowym albo o przemyśle okrętowym.", (PIT_6_8_2,),
    )
    return not liniowy and not tonazowy


def _nierezydent(r: Rachunek, n: Nierezydent) -> bool:
    if n.przychody_calkowite <= 0:
        # Zero przychodów całkowitych to brak danych, a nie odpowiedź, bo udział liczy się do całości.
        raise Odmowa(
            "pit.nierezydent_bez_przychodow",
            "Podaj całkowite przychody większe od zera.",
            "Uzupełnij przychody z całego roku.",
            pole="nierezydent.przychody_calkowite",
            przepisy=(PIT_6_4G,),
        )
    udzial = r.przepis("pit.nierezydent_udzial")
    calosc = r.dana("nierezydent_przychody_calkowite", "Przychody całkowite", n.przychody_calkowite, Jednostka.ZL)
    w_polsce = r.dana("nierezydent_przychody_w_polsce", "Przychody w Polsce", n.przychody_w_polsce, Jednostka.ZL)
    prog = r.iloczyn(
        "nierezydent_prog_udzialu", "Próg przychodów w Polsce", calosc, udzial, przepisy=(PIT_6_3A, PIT_6_4G)
    )
    udzial_ok = r.porownaj(
        "nierezydent_udzial_spelniony",
        "Przychody w Polsce nie mniej niż próg",
        w_polsce,
        Relacja.NIE_MNIEJSZE,
        prog,
        (PIT_6_3A, PIT_6_4G),
    )
    certyfikat = _ustal(
        r, "nierezydent_certyfikat", "Certyfikat rezydencji", n.certyfikat,
        "Nierezydent ma certyfikat rezydencji.", (PIT_6_4G,),
    )
    wymiana = _ustal(
        r, "nierezydent_wymiana_informacji", "Wymiana informacji podatkowych", n.wymiana_informacji,
        "Kraj nierezydenta wymienia informacje podatkowe z Polską.", (PIT_6_4G,),
    )
    # Wspólne rozliczenie wymaga zamieszkania w UE, EOG albo Szwajcarii, a nie wystarcza sam udział w przychodach.
    panstwo = _ustal(
        r, "nierezydent_ue_eog_szwajcaria", "Zamieszkanie w UE, EOG albo Szwajcarii", n.ue_eog_szwajcaria,
        "Nierezydent mieszka w państwie UE, EOG albo w Szwajcarii.", (PIT_6_3A, PIT_6_4G),
    )
    return udzial_ok and panstwo and certyfikat and wymiana


def _dochod_po_odliczeniach(r: Rachunek, klucz: str, dochod: Decimal, odliczenia: Decimal) -> Kwota:
    wartosc = r.dana(f"{klucz}_dochod", "Dochód", dochod, Jednostka.ZL)
    odliczone = r.dana(f"{klucz}_odliczenia", "Odliczenia", odliczenia, Jednostka.ZL)
    po = r.roznica(f"{klucz}_po_odliczeniach", "Dochód po odliczeniach", wartosc, odliczone, przepisy=(PIT_6_2,))
    zero = r.zero(f"{klucz}_zero", "Zero", "dochód po odliczeniach nie może być ujemny", (PIT_6_2,))
    return r.wieksza(f"{klucz}_nie_mniej_niz_zero", "Dochód nie mniej niż zero", po, zero, przepisy=(PIT_6_2,))


def _ustal(
    r: Rachunek, klucz: str, nazwa: str, wartosc: bool, opis: str, przepisy: tuple[Podstawa, ...]
) -> bool:
    r.ustal(klucz, nazwa, wartosc, opis, przepisy)
    return wartosc


def _brak_daty(pole: str, komunikat: str, co_dalej: str) -> Odmowa:
    return Odmowa("pit.wspolne_brak_daty", komunikat, co_dalej, pole=pole, przepisy=(PIT_6_6A,))


def _brak_liniowy() -> Brak:
    # Przy liniowym nie ma wspólnego rozliczenia, bo przepis wyłącza je dla art. 30c.
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.wspolne_przy_liniowym",
        komunikat="Przy podatku liniowym nie ma wspólnego rozliczenia ani rozliczenia samotnego rodzica.",
        co_dalej="Każde z Was składa osobne zeznanie.",
        okno=Okno(OD, None),
        przepisy=(PIT_6_8_1,),
    )


PRAWO_DO_WSPOLNEGO = Wybor[DanePrawa](
    klucz="pit.prawo_do_wspolnego",
    od=OD,
    wiersze=f_osoba(OD, prawo_do_wspolnego, prawo_do_wspolnego, prawo_do_wspolnego),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

PODATEK_ROCZNY_WSPOLNY = Wybor[DaneWspolne](
    klucz="pit.podatek_roczny_wspolny",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), podatek_wspolny_skala, Okno(OD, None)),
        _brak_liniowy(),
        brak_ryczalt(OD),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

DOCHODY_DZIECI = Wybor[DaneDzieci](
    klucz="pit.dochody_dzieci",
    od=OD,
    wiersze=f_osoba(OD, dochody_dzieci, dochody_dzieci, None),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DanePrawa] | Wybor[DaneWspolne] | Wybor[DaneDzieci], ...] = (
    PRAWO_DO_WSPOLNEGO,
    PODATEK_ROCZNY_WSPOLNY,
    DOCHODY_DZIECI,
)
