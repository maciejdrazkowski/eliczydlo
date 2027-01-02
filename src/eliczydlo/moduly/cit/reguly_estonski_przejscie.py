"""Przejście na ryczałt od dochodów spółek w klasycznym CIT: podatek z ostatniego roku przed ryczałtem, termin zapłaty,
strata z lat przed ryczałtem i skutki wyjścia z ryczałtu.

Przepisy: art. 7 ust. 7 i 8, art. 7aa, art. 12 ust. 1 pkt 6c i 12 oraz art. 16 ust. 1 pkt 48c ustawy o CIT, tekst
DU/2026/554. Stawkę podstawową i lata czyta się z danych, a terminy z tabeli `[[termin]]`.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.cit.dane_estonski import (
    DanePoWyjsciu,
    DanePrzejscia,
    DaneStratyPrzedRyczaltem,
    DaneZaplatyPrzejscia,
    KwotyPrzejscia,
    Przeksztalcenie,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_7_7_1,
    CIT_7_7_2,
    CIT_7_8,
    CIT_7AA_2_1,
    CIT_7AA_2_2,
    CIT_7AA_2_3,
    CIT_7AA_4_1,
    CIT_7AA_4_2,
    CIT_7AA_5_1,
    CIT_7AA_5_2,
    CIT_7AA_9_4,
    CIT_12_1_6C,
    CIT_12_1_12,
    CIT_16_1_48C,
    CIT_19_1_1,
    OD_ROKU_PODATKOWEGO,
    OP_63_1,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Regula, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.estonski_skladniki_bez_przeksztalcenia",)

_OKNO = Okno(OD_ROKU_PODATKOWEGO, None)


def podatek_przejscia(r: Rachunek, d: DanePrzejscia) -> Obliczenie:
    """Dochód i podatek z ostatniego roku przed ryczałtem: źródła osobno, razem i dochód z przekształcenia osobno."""
    if d.przeksztalcenie is Przeksztalcenie.BRAK and d.skladniki:
        raise Odmowa(
            kod="cit.estonski_skladniki_bez_przeksztalcenia",
            komunikat="Składniki majątku podaje się tylko przy przekształceniu.",
            co_dalej="Usuń składniki albo wybierz rodzaj przekształcenia.",
            pole="skladniki",
            przepisy=(CIT_7AA_2_3,),
        )
    kapitalowe = _dochod_zrodla(r, "kapitalowe", "zysków kapitałowych", d.kapitalowe)
    inne = _dochod_zrodla(r, "inne", "innych źródeł", d.inne)
    dochod = r.suma(
        "dochod", "Dochód z przejścia na ryczałt", kapitalowe[-1], inne[-1], przepisy=(CIT_7AA_2_1, CIT_7AA_2_2)
    )
    stawka = r.przepis("cit.stawka_podstawowa")
    _, podatek = _podatek(r, dochod, stawka, "podstawa", "podatek", (CIT_7AA_4_1, CIT_19_1_1))
    dochod_przeksztalcenia = _dochod_przeksztalcenia(r, d)
    _, podatek_przeksztalcenia = _podatek(
        r,
        dochod_przeksztalcenia,
        stawka,
        "podstawa_z_przeksztalcenia",
        "podatek_od_przeksztalcenia",
        (CIT_7AA_4_2, CIT_19_1_1),
    )
    return r.wynik(*kapitalowe, *inne, dochod, podatek, dochod_przeksztalcenia, podatek_przeksztalcenia)


def zaplata_przejscia(r: Rachunek, d: DaneZaplatyPrzejscia) -> Obliczenie:
    """Czy zobowiązanie przy przejściu wygasa i do kiedy zapłacić podatek z przejścia albo z przekształcenia."""
    if d.w_czesciach and d.przeksztalcenie is Przeksztalcenie.BRAK:
        raise ValueError("Zapłata w częściach dotyczy przekształcenia, a podano brak przekształcenia.")
    lata = r.dana("lata_ryczaltu", "Lata stosowania ryczałtu", Decimal(d.lata_ryczaltu), Jednostka.LATA)
    wygasniecie = r.przepis("cit.estonski_lata_wygasniecia")
    wygasa = r.porownaj(
        "wygasa",
        "Zobowiązanie przy przejściu wygasa w całości",
        lata,
        Relacja.NIE_MNIEJSZE,
        wygasniecie,
        (CIT_7AA_5_1,),
    )
    # Ryczałt krótszy niż cztery lata, który już się skończył, daje termin zapłaty podatku z przejścia. Przy czterech
    # latach zobowiązanie wygasa, a przy trwającym ryczałcie termin jeszcze nie przypada.
    if not wygasa and d.ostatni_rok_do is not None:
        r.termin("cit.estonski_termin_podatku_przejscia", d.ostatni_rok_do, jako="termin")
    if d.przeksztalcenie is not Przeksztalcenie.BRAK:
        r.termin("cit.estonski_termin_przeksztalcenia", d.pierwszy_rok_od, jako="termin_calosci")
        if d.w_czesciach:
            raty = r.przepis("cit.estonski_raty_lat")
            r.przesun(
                "ostatni_dzien_czesci",
                "Ostatni dzień zapłaty w częściach",
                d.pierwszy_rok_do,
                raty,
                (CIT_7AA_5_2, CIT_7AA_9_4),
            )
    return r.wynik()


def strata_przed_ryczaltem(r: Rachunek, d: DaneStratyPrzedRyczaltem) -> Obliczenie:
    """Czy strata z lat przed ryczałtem zostaje do odliczenia: dwa lata wstecz, cztery lata ryczałtu i wygaśnięcie."""
    przepisy = (CIT_7_7_1,)
    pierwszy = d.pierwszy_rok_ryczaltu_od
    if pierwszy is None:
        r.ustal(
            "strata_sprzed_ryczaltu",
            "Strata z roku przed ryczałtem",
            False,
            "Ryczałtu nie ma, więc nie ma roku przed nim.",
            przepisy,
        )
        return _strata_bez_odliczenia(r)
    if not r.porownaj_dni(
        "strata_sprzed_ryczaltu",
        "Strata z roku przed ryczałtem",
        d.rok_straty_od,
        Relacja.MNIEJSZE,
        pierwszy,
        przepisy,
    ):
        return _strata_bez_odliczenia(r)
    r.porownaj_dni(
        "strata_wygasla",
        "Strata wygasła, rok odliczenia przypada w ryczałcie",
        d.rok_od,
        Relacja.NIE_MNIEJSZE,
        pierwszy,
        (CIT_7_7_2,),
    )
    numer_ok = _numer_w_dwoch_latach(r, d.numer_przed_ryczaltem, przepisy)
    krotko = _krocej_niz_cztery_lata(r, d.lata_ryczaltu_po_zakonczeniu, przepisy)
    utracone = numer_ok and krotko
    r.ustal(
        "prawo_utracone",
        "Prawo do odliczenia utracone, ryczałt krótszy niż cztery lata",
        utracone,
        "Ryczałt trwał krócej niż cztery lata, więc prawo do odliczenia przepadło."
        if utracone
        else "Prawa do odliczenia nie utracono.",
        (CIT_7_8,),
    )
    bez_polowy = numer_ok and not utracone
    r.ustal(
        "strata_bez_polowy",
        "Strata może obniżyć dochód bez limitu połowy",
        bez_polowy,
        "Nieodliczona strata obniża dochód bez limitu połowy." if bez_polowy else "Strata nie obniża dochodu.",
        przepisy,
    )
    return r.wynik()


def po_wyjsciu(r: Rachunek, d: DanePoWyjsciu) -> Obliczenie:
    """Skutki wyjścia z ryczałtu w klasycznym CIT: fundusz inwestycyjny, przychody spoza wyniku i koszty z ryczałtu."""
    przepisy_funduszu = (CIT_12_1_6C,)
    fundusz = r.dana(
        "fundusz_inwestycyjny_w_kosztach",
        "Fundusz inwestycyjny w kosztach",
        d.fundusz_inwestycyjny_w_kosztach,
        Jednostka.ZL,
    )
    if d.warunki_28j_2_do_6_spelnione:
        r.ustal(
            "warunki_spelnione",
            "Warunki ryczałtu spełnione",
            True,
            "Fundusz nie wchodzi do przychodu, bo warunki ryczałtu były spełnione.",
            przepisy_funduszu,
        )
        fundusz_do = r.zero(
            "fundusz_do_przychodu",
            "Fundusz doliczony do przychodu",
            "Warunki ryczałtu były spełnione, więc fundusz nie wchodzi do przychodu.",
            przepisy_funduszu,
        )
    else:
        r.ustal(
            "warunki_spelnione",
            "Warunki ryczałtu spełnione",
            False,
            "Warunki ryczałtu nie były spełnione, więc fundusz wchodzi do przychodu.",
            przepisy_funduszu,
        )
        fundusz_do = r.suma(
            "fundusz_do_przychodu", "Fundusz doliczony do przychodu", fundusz, przepisy=przepisy_funduszu
        )
    przychody = r.dana(
        "przychody_z_ryczaltu_poza_wynikiem",
        "Przychody z ryczałtu poza wynikiem",
        d.przychody_z_ryczaltu_poza_wynikiem,
        Jednostka.ZL,
    )
    doliczany = r.suma(
        "przychod_doliczany",
        "Przychód doliczany po wyjściu z ryczałtu",
        przychody,
        fundusz_do,
        przepisy=(CIT_12_1_12, CIT_12_1_6C),
    )
    koszty = r.dana(
        "koszty_z_ryczaltu_w_wyniku", "Koszty z ryczałtu w wyniku", d.koszty_z_ryczaltu_w_wyniku, Jednostka.ZL
    )
    wylaczony = r.suma("koszt_wylaczony", "Koszt wyłączony z kosztów", koszty, przepisy=(CIT_16_1_48C,))
    r.ustal(
        "zrodlo",
        "Źródło przychodów",
        "inne niż zyski kapitałowe",
        "Przychody po wyjściu z ryczałtu są przychodami innymi niż zyski kapitałowe.",
        (CIT_12_1_12,),
    )
    return r.wynik(fundusz_do, doliczany, wylaczony)


def _nie_mniej_niz_zero(
    r: Rachunek, klucz: str, nazwa: str, kwota: Kwota, przepisy: tuple[Podstawa, ...]
) -> Kwota:
    # Różnica ujemna nie jest dochodem, więc zamiast niej bierze się zero w tej samej jednostce.
    zero = r.zero(f"{klucz}.zero", "Zero", "Różnica nie jest dodatnia, więc dochodu nie ma.", przepisy)
    return r.wieksza(klucz, nazwa, kwota, zero, przepisy=przepisy)


def _dochod_zrodla(r: Rachunek, zrodlo: str, nazwa_zrodla: str, kwoty: KwotyPrzejscia) -> tuple[Kwota, ...]:
    """Cztery kwoty źródła i dochód z nich: dwie pierwsze pozycje minus dwie następne, nie mniej niż zero."""
    przepisy = (CIT_7AA_2_1, CIT_7AA_2_2)
    przychody_bilansowe = r.dana(
        f"przychody_bilansowe_{zrodlo}",
        f"Przychody bilansowe nieopodatkowane, {nazwa_zrodla}",
        kwoty.przychody_bilansowe_nieopodatkowane,
        Jednostka.ZL,
    )
    przychody_z_kosztow = r.dana(
        f"przychody_z_kosztow_{zrodlo}",
        f"Koszty podatkowe poza wynikiem, doliczane do przychodów, {nazwa_zrodla}",
        kwoty.koszty_podatkowe_poza_wynikiem,
        Jednostka.ZL,
    )
    koszty_z_przychodow = r.dana(
        f"koszty_z_przychodow_{zrodlo}",
        f"Przychody podatkowe poza wynikiem, odejmowane, {nazwa_zrodla}",
        kwoty.przychody_podatkowe_poza_wynikiem,
        Jednostka.ZL,
    )
    koszty_bilansowe = r.dana(
        f"koszty_bilansowe_{zrodlo}",
        f"Koszty bilansowe nierozliczone, odejmowane, {nazwa_zrodla}",
        kwoty.koszty_bilansowe_nierozliczone,
        Jednostka.ZL,
    )
    przychody = r.suma(
        f"przychody_razem_{zrodlo}", "Przychody razem", przychody_bilansowe, przychody_z_kosztow, przepisy=przepisy
    )
    koszty = r.suma(
        f"koszty_razem_{zrodlo}", "Koszty razem", koszty_z_przychodow, koszty_bilansowe, przepisy=przepisy
    )
    roznica = r.roznica(f"roznica_{zrodlo}", "Różnica przychodów i kosztów", przychody, koszty, przepisy=przepisy)
    dochod = _nie_mniej_niz_zero(r, f"dochod_{zrodlo}", f"Dochód z przejścia, {nazwa_zrodla}", roznica, przepisy)
    return (przychody_bilansowe, przychody_z_kosztow, koszty_z_przychodow, koszty_bilansowe, dochod)


def _dochod_przeksztalcenia(r: Rachunek, d: DanePrzejscia) -> Kwota:
    """Suma dodatnich nadwyżek wartości bilansowej nad podatkową, każdy składnik osobno. Ujemne różnice się pomija."""
    przepisy = (CIT_7AA_2_3,)
    dodatnie: list[Kwota] = []
    for numer, skladnik in enumerate(d.skladniki):
        bilansowa = r.dana(
            f"wartosc_bilansowa_{numer}", "Wartość bilansowa składnika", skladnik.wartosc_bilansowa, Jednostka.ZL
        )
        podatkowa = r.dana(
            f"wartosc_podatkowa_{numer}", "Wartość podatkowa składnika", skladnik.wartosc_podatkowa, Jednostka.ZL
        )
        nadwyzka = r.roznica(
            f"nadwyzka_{numer}", "Nadwyżka wartości bilansowej nad podatkową", bilansowa, podatkowa, przepisy=przepisy
        )
        dodatnie.append(
            _nie_mniej_niz_zero(r, f"nadwyzka_dodatnia_{numer}", "Dodatnia nadwyżka składnika", nadwyzka, przepisy)
        )
    return r.suma("dochod_z_przeksztalcenia", "Dochód z przekształcenia", *dodatnie, przepisy=przepisy)


def _podatek(
    r: Rachunek,
    dochod: Kwota,
    stawka: Kwota,
    klucz_podstawy: str,
    klucz_podatku: str,
    przepisy: tuple[Podstawa, ...],
) -> tuple[Kwota, Kwota]:
    # Podstawę i podatek zaokrągla się do pełnych złotych, a podatek liczy się od już zaokrąglonej podstawy.
    podstawa = r.zaokraglij(
        klucz_podstawy, "Podstawa opodatkowania", dochod, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, *przepisy)
    )
    przed_zaokragleniem = r.iloczyn(
        f"{klucz_podatku}.przed_zaokragleniem", "Podatek przed zaokrągleniem", podstawa, stawka, przepisy=przepisy
    )
    podatek = r.zaokraglij(
        klucz_podatku, "Podatek", przed_zaokragleniem, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, *przepisy)
    )
    return podstawa, podatek


def _strata_bez_odliczenia(r: Rachunek) -> Obliczenie:
    przepisy = (CIT_7_7_1, CIT_7_7_2, CIT_7_8)
    opis = "Strata z lat przed ryczałtem nie jest odliczana według tej reguły."
    r.ustal("strata_bez_polowy", "Strata może obniżyć dochód bez limitu połowy", False, opis, przepisy)
    r.ustal("strata_wygasla", "Strata wygasła, rok odliczenia przypada w ryczałcie", False, opis, przepisy)
    r.ustal("prawo_utracone", "Prawo do odliczenia utracone, ryczałt krótszy niż cztery lata", False, opis, przepisy)
    return r.wynik()


def _numer_w_dwoch_latach(r: Rachunek, numer: int | None, przepisy: tuple[Podstawa, ...]) -> bool:
    """Czy strata pochodzi z jednego z dwóch lat bezpośrednio przed ryczałtem. Numer 1 to rok tuż przed ryczałtem."""
    if numer is None:
        r.ustal(
            "numer_w_dwoch_latach",
            "Rok w dwóch latach przed ryczałtem",
            False,
            "Nie podano numeru roku przed ryczałtem.",
            przepisy,
        )
        return False
    if numer < 1:
        raise ValueError("Numer roku przed ryczałtem zaczyna się od 1, czyli od roku tuż przed ryczałtem.")
    wstecz = r.przepis("cit.estonski_strata_lat_wstecz")
    kwota = r.dana("numer_przed_ryczaltem", "Numer roku przed ryczałtem", Decimal(numer), Jednostka.LATA)
    return r.porownaj(
        "numer_w_dwoch_latach",
        "Rok w dwóch latach przed ryczałtem",
        kwota,
        Relacja.NIE_WIEKSZE,
        wstecz,
        przepisy,
    )


def _krocej_niz_cztery_lata(r: Rachunek, lata: int | None, przepisy: tuple[Podstawa, ...]) -> bool:
    """Czy ryczałt trwał krócej niż cztery lata po roku straty. Brak liczby lat znaczy, że ryczałt trwa, więc nie."""
    if lata is None:
        r.ustal(
            "krocej_niz_cztery_lata",
            "Ryczałt stosowany krócej niż cztery lata",
            False,
            "Ryczałt trwa albo dopiero się zacznie.",
            przepisy,
        )
        return False
    kwota = r.dana("lata_ryczaltu_po_zakonczeniu", "Lata ryczałtu po jego zakończeniu", Decimal(lata), Jednostka.LATA)
    progu = r.przepis("cit.estonski_strata_lat_ryczaltu")
    return r.porownaj(
        "krocej_niz_cztery_lata",
        "Ryczałt stosowany krócej niż cztery lata",
        kwota,
        Relacja.MNIEJSZE,
        progu,
        przepisy,
    )


def _wybor[D](klucz: str, regula: Regula[D]) -> Wybor[D]:
    # Przejście dotyczy spółki z o.o. na klasycznym CIT. Pozostałe formy dostają odmowę z BRAK_FORMA, jak w reszcie modułu.
    return Wybor(
        klucz=klucz,
        od=OD_ROKU_PODATKOWEGO,
        wiersze=(Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=regula, okno=_OKNO), BRAK_FORMA),
    )


WYBOR_PRZEJSCIE: Wybor[DanePrzejscia] = _wybor("cit.estonski_przejscie", podatek_przejscia)
WYBOR_ZAPLATA_PRZEJSCIA: Wybor[DaneZaplatyPrzejscia] = _wybor("cit.estonski_zaplata_przejscia", zaplata_przejscia)
WYBOR_STRATA_PRZED_RYCZALTEM: Wybor[DaneStratyPrzedRyczaltem] = _wybor("cit.estonski_strata", strata_przed_ryczaltem)
WYBOR_PO_WYJSCIU: Wybor[DanePoWyjsciu] = _wybor("cit.estonski_po_wyjsciu", po_wyjsciu)

WYBORY: tuple[
    Wybor[DanePrzejscia] | Wybor[DaneZaplatyPrzejscia] | Wybor[DaneStratyPrzedRyczaltem] | Wybor[DanePoWyjsciu],
    ...,
] = (WYBOR_PRZEJSCIE, WYBOR_ZAPLATA_PRZEJSCIA, WYBOR_STRATA_PRZED_RYCZALTEM, WYBOR_PO_WYJSCIU)
