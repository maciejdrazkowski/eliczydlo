"""Reguła dochodów zagranicznych ryczałtu: wyłączenie z art. 27 ust. 8, odliczenie z ust. 9 i ulga z art. 27g.

Reguła nic nie zapisuje i nie czyta bazy. Dane wchodzą jako `DaneZagranicy`, a przepisy czyta przez `Rachunek`.
Klucze kwot: `doliczenie` to wyłączenie, `odliczenie.<kraj>.<źródło>` to odliczenie z kraju, `abolicja` to ulga.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_zagranica import DaneZagranicy, MetodaZagraniczna, PrzychodZagraniczny, litera_zrodla
from eliczydlo.moduly.ryczalt.podstawy import PIT_27G_1, PIT_27G_2, PIT_27_8, PIT_27_9
from eliczydlo.moduly.ryczalt.reguly_wspolne import OD, formy_ryczaltu_i_najmu
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

KODY_ODMOW: tuple[str, ...] = ("ryczalt.zagranica_brak_kraju", "ryczalt.zagranica_powiazany")

_POWOD_ZERA = "Zero jako dolna granica, żeby wynik nie był ujemny."
_POWOD_BRAK_WYLACZENIA = "Bez przychodu z punktu 4 objętego wyłączeniem nie ma doliczenia."
_POWOD_BEZ_PRZYCHODU = "Przychód razem to zero, więc ryczałt nie dzieli się na kraje."
_POWOD_BRAK_ODLICZENIA = "Żaden kraj nie ma metody odliczenia, więc nie ma czego odliczyć."
_POWOD_BRAK_ROZNICY = "Żaden kraj z działalności nie daje różnicy do ulgi."


def dochody_zagraniczne(r: Rachunek, d: DaneZagranicy) -> Obliczenie:
    powiazanie = r.obowiazuje("ryczalt.punkt4_powiazany")
    _sprawdz_kraje(d, powiazanie)
    zero = r.zero("zero", "Zero", _POWOD_ZERA, ())
    ryczalt = r.dana("ryczalt", "Ryczałt przed doliczeniami", d.ryczalt, Jednostka.ZL)
    razem = r.dana("przychod_razem", "Przychód razem po zatorach", d.przychod_razem, Jednostka.ZL)
    doliczenie_dzialalnosci = _wylaczenie(r, d, ZrodloPrzychodu.DZIALALNOSC)
    doliczenie_najmu = _wylaczenie(r, d, ZrodloPrzychodu.NAJEM_PRYWATNY)
    doliczenie = r.suma("doliczenie", "Doliczenie z wyłączenia", doliczenie_dzialalnosci, doliczenie_najmu)
    odliczenia: list[Kwota] = []
    roznice: list[Kwota] = []
    for kraj in d.kraje:
        if kraj.metoda is not MetodaZagraniczna.ODLICZENIE:
            continue
        odliczenie, roznica = _odliczenie(r, kraj, ryczalt, razem)
        odliczenia.append(odliczenie)
        if roznica is not None:
            roznice.append(roznica)
    if odliczenia:
        odliczenie_zagraniczne = r.suma(
            "odliczenie_zagraniczne", "Odliczenie podatku zapłaconego za granicą", *odliczenia
        )
    else:
        odliczenie_zagraniczne = r.zero(
            "odliczenie_zagraniczne", "Odliczenie podatku zapłaconego za granicą", _POWOD_BRAK_ODLICZENIA, (PIT_27_9,)
        )
    # Art. 27g ust. 2 liczy jedną różnicę z całego dochodu, więc doliczenie odejmuje się raz od sumy krajów.
    if roznice:
        suma_roznic = r.suma("suma_roznic", "Suma różnic z krajów przed doliczeniem", *roznice)
    else:
        suma_roznic = r.zero("suma_roznic", "Suma różnic z krajów przed doliczeniem", _POWOD_BRAK_ROZNICY, (PIT_27G_2,))
    roznica_do_ulgi = r.roznica(
        "roznica_do_ulgi",
        "Różnica do ulgi po doliczeniu z wyłączenia",
        suma_roznic,
        doliczenie_dzialalnosci,
        przepisy=(PIT_27G_1,),
    )
    nieujemna = r.wieksza("roznica_nieujemna", "Różnica do ulgi, nie mniej niż zero", roznica_do_ulgi, zero)
    limit = r.przepis("pit.ulga_abolicyjna_limit")
    abolicja = r.mniejsza("abolicja", "Ulga abolicyjna", nieujemna, limit, przepisy=(PIT_27G_2,))
    return r.wynik(doliczenie, odliczenie_zagraniczne, abolicja)


def _sprawdz_kraje(d: DaneZagranicy, powiazanie: bool) -> None:
    pary: set[tuple[str, ZrodloPrzychodu]] = set()
    for indeks, kraj in enumerate(d.kraje):
        # Kod wpisu to kraj i źródło, więc dwa wpisy o tej samej parze nie mają własnych kluczy kwot.
        if (kraj.kraj, kraj.zrodlo) in pary:
            raise ValueError(f"Kraj {kraj.kraj} ma dwa wpisy dla tego samego źródła, to błąd programu.")
        pary.add((kraj.kraj, kraj.zrodlo))
        if kraj.metoda is MetodaZagraniczna.ODLICZENIE:
            if kraj.raj is None:
                raise Odmowa(
                    "ryczalt.zagranica_brak_kraju",
                    "Nie wiadomo, czy kraj stosuje szkodliwą konkurencję podatkową.",
                    "Sprawdź kraj w rozporządzeniu i odpowiedz.",
                    pole=f"kraje.{indeks}.raj",
                )
            if kraj.przychod > d.przychod_razem:
                raise ValueError(f"Przychód kraju {kraj.kraj} jest większy niż przychód razem, to błąd programu.")
        elif powiazanie and kraj.punkt4 > 0 and kraj.punkt4_powiazany is not False:
            # Od 2027 r. nadwyżka punktu 4 od podmiotu powiązanego ma własną stawkę, a reguła jej nie dzieli.
            raise Odmowa(
                "ryczalt.zagranica_powiazany",
                "Program nie liczy stopy dla przychodu od podmiotu powiązanego.",
                "Policz ten przychód z doradcą albo zaznacz, że płatnik nie jest powiązany.",
                pole=f"kraje.{indeks}.punkt4_powiazany",
            )


def _wylaczenie(r: Rachunek, d: DaneZagranicy, zrodlo: ZrodloPrzychodu) -> Kwota:
    # Wyłączenie liczy się osobno dla działalności i najmu, bo każde źródło ma własny udział w punkcie 4.
    litera = litera_zrodla(zrodlo)
    krajowy = d.punkt4_dzialalnosci if zrodlo is ZrodloPrzychodu.DZIALALNOSC else d.punkt4_najmu
    zagraniczny = sum(
        (kraj.punkt4 for kraj in d.kraje if kraj.metoda is MetodaZagraniczna.WYLACZENIE and kraj.zrodlo is zrodlo),
        Decimal(0),
    )
    limit = _limit(r, zrodlo, d.limit_malzonkow, litera)
    stawka = r.przepis("ryczalt.punkt4_stawka", jako=f"stawka.{litera}")
    stawka_nadwyzki = r.przepis("ryczalt.punkt4_stawka_nadwyzki", jako=f"stawka_nadwyzki.{litera}")
    krajowy_kwota = r.dana(f"punkt4_krajowy.{litera}", f"Punkt 4 krajowy: {litera}", krajowy, Jednostka.ZL)
    zagraniczny_kwota = r.dana(
        f"punkt4_zagraniczny.{litera}", f"Punkt 4 z wyłączeniem: {litera}", zagraniczny, Jednostka.ZL
    )
    razem = r.suma(f"punkt4_razem.{litera}", f"Punkt 4 razem: {litera}", krajowy_kwota, zagraniczny_kwota)
    if razem.wartosc == 0:
        return r.zero(f"doliczenie.{litera}", f"Doliczenie z wyłączenia: {litera}", _POWOD_BRAK_WYLACZENIA, (PIT_27_8,))
    podatek_razem = _podatek_punkt4(r, f"podatek_razem.{litera}", razem, limit, stawka, stawka_nadwyzki)
    podatek_krajowy = _podatek_punkt4(r, f"podatek_krajowy.{litera}", krajowy_kwota, limit, stawka, stawka_nadwyzki)
    stopa = r.iloraz(f"stopa.{litera}", f"Średnia stawka punktu 4: {litera}", podatek_razem, razem)
    krajowy_po_stopie = r.iloczyn(
        f"krajowy_po_stopie.{litera}", f"Krajowy punkt 4 po średniej stawce: {litera}", krajowy_kwota, stopa
    )
    return r.roznica(
        f"doliczenie.{litera}",
        f"Doliczenie z wyłączenia: {litera}",
        krajowy_po_stopie,
        podatek_krajowy,
        przepisy=(PIT_27_8,),
    )


def _limit(r: Rachunek, zrodlo: ZrodloPrzychodu, limit_malzonkow: bool, litera: str) -> Kwota:
    # Limit małżonków dotyczy tylko najmu prywatnego, a działalność zawsze ma limit ogólny.
    if zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY and limit_malzonkow:
        return r.przepis("ryczalt.punkt4_limit_malzonkow", jako=f"limit.{litera}")
    return r.przepis("ryczalt.punkt4_limit", jako=f"limit.{litera}")


def _podatek_punkt4(
    r: Rachunek, klucz: str, przychod: Kwota, limit: Kwota, stawka: Kwota, stawka_nadwyzki: Kwota
) -> Kwota:
    # Punkt 4 płaci stawkę do limitu i wyższą stawkę od nadwyżki, więc podatek liczy się z obu części.
    zero = r.zero(f"{klucz}.zero", f"Zero: {klucz}", _POWOD_ZERA, ())
    do_limitu = r.mniejsza(f"{klucz}.do_limitu", f"Punkt 4 do limitu: {klucz}", przychod, limit)
    nadwyzka = r.roznica(f"{klucz}.nadwyzka", f"Punkt 4 ponad limit: {klucz}", przychod, limit)
    ponad_limit = r.wieksza(f"{klucz}.ponad_limit", f"Punkt 4 ponad limit, nie mniej niż zero: {klucz}", nadwyzka, zero)
    podstawowy = r.iloczyn(f"{klucz}.podstawowy", f"Podatek od części do limitu: {klucz}", do_limitu, stawka)
    nadwyzkowy = r.iloczyn(f"{klucz}.nadwyzkowy", f"Podatek od nadwyżki: {klucz}", ponad_limit, stawka_nadwyzki)
    return r.suma(klucz, f"Podatek z punktu 4: {klucz}", podstawowy, nadwyzkowy)


def _odliczenie(
    r: Rachunek,
    kraj: PrzychodZagraniczny,
    ryczalt: Kwota,
    razem: Kwota,
) -> tuple[Kwota, Kwota | None]:
    klucz = f"{kraj.kraj}.{litera_zrodla(kraj.zrodlo)}"
    przychod = r.dana(f"przychod.{klucz}", f"Przychód z kraju {kraj.kraj}", kraj.przychod, Jednostka.ZL)
    granica = _granica(r, klucz, kraj.kraj, ryczalt, przychod, razem)
    podatek = r.dana(
        f"podatek.{klucz}", f"Podatek zapłacony w kraju {kraj.kraj}", kraj.podatek_zaplacony, Jednostka.ZL
    )
    odliczenie = r.mniejsza(
        f"odliczenie.{klucz}", f"Odliczenie z kraju {kraj.kraj}", podatek, granica, przepisy=(PIT_27_9,)
    )
    # Ulga abolicyjna dotyczy tylko działalności z odliczeniem, gdy kraj nie jest na liście ze szkodliwą konkurencją.
    # Odliczenie to najwyżej granica, więc różnica jest nieujemna bez dolnej granicy dla każdego kraju.
    if kraj.zrodlo is not ZrodloPrzychodu.DZIALALNOSC or kraj.raj is not False:
        return odliczenie, None
    roznica = r.roznica(f"roznica.{klucz}", f"Różnica do ulgi z kraju {kraj.kraj}", granica, odliczenie)
    return odliczenie, roznica


def _granica(
    r: Rachunek, klucz: str, kraj: str, ryczalt: Kwota, przychod: Kwota, razem: Kwota
) -> Kwota:
    # Granica to ta część ryczałtu, która przypada na przychód kraju w całym przychodzie.
    if razem.wartosc == 0:
        return r.zero(f"granica.{klucz}", f"Granica odliczenia z kraju {kraj}", _POWOD_BEZ_PRZYCHODU, ())
    udzial = r.iloraz(f"udzial.{klucz}", f"Udział przychodu kraju {kraj}", przychod, razem)
    return r.iloczyn(f"granica.{klucz}", f"Granica odliczenia z kraju {kraj}", ryczalt, udzial)


ZAGRANICA = Wybor[DaneZagranicy](
    klucz="ryczalt.zagranica",
    od=OD,
    wiersze=formy_ryczaltu_i_najmu(dochody_zagraniczne),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)
