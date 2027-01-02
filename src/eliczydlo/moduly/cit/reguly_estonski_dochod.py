"""Dochód opodatkowany ryczałtem od dochodów spółek, art. 28m ust. 1 ustawy o CIT.

Każda reguła liczy jedną kategorię z tabeli danych. Brzmienie od roku 2027 czyta się z okresu
`cit.estonski_nowe_brzmienie` na pierwszy dzień roku podatkowego. Zmienia ono podstawę w śladzie, a wynik zostaje ten sam.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.cit.dane_estonski import (
    CelWydatku,
    DaneNieujawnionych,
    DanePodzialu,
    DaneSkladnika,
    DaneSwiadczenia,
    DaneWydatku,
    DaneWynagrodzeniaWspolnika,
    DaneZmianyWartosci,
    Swiadczenie,
    Uzycie,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_28H_2,
    CIT_28M_1_1,
    CIT_28M_1_1_A,
    CIT_28M_1_1_B,
    CIT_28M_1_3,
    CIT_28M_1_4,
    CIT_28M_1_6,
    CIT_28M_2,
    CIT_28M_3,
    CIT_28M_3_NOWE,
    CIT_28M_3_PKT_1,
    CIT_28M_3_PKT_2,
    CIT_28M_3_PKT_3,
    CIT_28M_3_PKT_4,
    CIT_28M_3_PKT_5,
    CIT_28M_3_PKT_6,
    CIT_28M_3_PKT_7,
    CIT_28M_3_PKT_8,
    CIT_28M_3_PKT_9,
    CIT_28M_3_PKT_10,
    CIT_28M_3_PKT_11,
    CIT_28M_3_PKT_12,
    CIT_28M_3A_NOWE,
    CIT_28M_4_1,
    CIT_28M_4_2A,
    CIT_28M_4_2B,
    CIT_28M_4_3,
    CIT_28M_4A_2,
    CIT_28M_6,
    CIT_28M_7,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Regula, Wiersz, Wybor

KLUCZ_NOWE_BRZMIENIE = "cit.estonski_nowe_brzmienie"
KLUCZ_KROTNOSC = "cit.estonski_krotnosc_wynagrodzenia"
KLUCZ_UDZIAL = "cit.estonski_udzial_mieszany"
KLUCZ_PRZECIETNE = "cit.przecietne_wynagrodzenie_iii_kwartalu"

_OKNO = Okno(OD_ROKU_PODATKOWEGO, None)

KODY_ODMOW: tuple[str, ...] = (
    "cit.estonski_podzial_ponad_zysk",
    "cit.estonski_zaliczka_straty",
)


def _nowe_brzmienie(r: Rachunek, rok_od: date) -> bool:
    # Rok zaczęty przed 1.01.2027 ma do końca stare zasady, więc czyta się dzień początku roku, a nie dzień liczenia.
    return r.obowiazuje(KLUCZ_NOWE_BRZMIENIE, rok_od, jako="nowe_brzmienie")


def _warunek(r: Rachunek, klucz: str, nazwa: str, spelniony: bool, przepisy: tuple[Podstawa, ...]) -> bool:
    opis = "Warunek jest spełniony." if spelniony else "Warunek nie jest spełniony."
    r.ustal(klucz, nazwa, spelniony, opis, przepisy)
    return spelniony


def _nie_mniej_niz_zero(r: Rachunek, klucz: str, nazwa: str, kwota: Kwota, przepisy: tuple[Podstawa, ...]) -> Kwota:
    # Różnica ujemna nie jest dochodem, więc zamiast niej bierze się zero w tej samej jednostce.
    zero = r.zero(f"{klucz}.zero", "Zero", "Różnica nie jest dodatnia, więc dochodu nie ma.", przepisy)
    return r.wieksza(klucz, nazwa, kwota, zero, przepisy=przepisy)


def _wylaczony(r: Rachunek, powod: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    return r.wynik(r.zero("dochod", "Dochód z ukrytego zysku", powod, przepisy))


def podzial_ryczaltu(r: Rachunek, d: DanePodzialu) -> Obliczenie:
    """Dochód z podziału zysku i z pokrycia strat sprzed ryczałtu. Poza zaliczką zysk netto ogranicza sumę."""
    przepisy = (CIT_28M_1_1,)
    # Pole tylko pokazuje, że działy specjalne i ryczałt nie zmniejszają dochodu.
    r.dana("w_tym_z_rolnictwa_i_lasow", "W tym z działalności rolniczej i leśnej", d.w_tym_z_rolnictwa_i_lasow, Jednostka.ZL)
    podzielony = r.dana("dochod_podzielony", "Wypłata z podziału zysku", d.do_wyplaty, Jednostka.ZL)
    na_straty = r.dana("dochod_na_straty", "Zysk na pokrycie strat sprzed ryczałtu", d.na_straty_sprzed_ryczaltu, Jednostka.ZL)
    # Dochód to suma dwóch części z osobnymi literami art. 28m ust. 1 pkt 1, więc ślad ma obie litery.
    dochod = r.suma(
        "dochod", "Dochód z podziału zysku", podzielony, na_straty,
        przepisy=(CIT_28M_1_1, CIT_28M_1_1_A, CIT_28M_1_1_B),
    )
    if d.zaliczka:
        # Przy zaliczce zysk roku nie jest jeszcze znany, więc limitu nie sprawdza się. Zaliczka nie pokrywa strat.
        if d.na_straty_sprzed_ryczaltu != 0:
            raise Odmowa(
                "cit.estonski_zaliczka_straty",
                "Zaliczka na poczet dywidendy nie może pokrywać strat sprzed ryczałtu.",
                "Wpisz zero w polu strat albo pokryj straty uchwałą o podziale zysku.",
                pole="na_straty_sprzed_ryczaltu",
                przepisy=(CIT_28M_2,),
            )
        r.ustal("zaliczka", "Wypłata zaliczki na poczet dywidendy", True, "Limitu zysku nie sprawdza się przed uchwałą.", (CIT_28M_2,))
        return r.wynik(dochod)
    juz = r.dana("juz_podzielone", "Już podzielony zysk roku", d.juz_podzielone, Jednostka.ZL)
    zysk = r.dana("zysk_netto", "Zysk netto roku", d.zysk_netto, Jednostka.ZL)
    razem = r.suma("podzial_razem", "Podział razem z wcześniejszymi", juz, dochod, przepisy=przepisy)
    if not r.porownaj("miesci_sie_w_zysku", "Podział mieści się w zysku netto", razem, Relacja.NIE_WIEKSZE, zysk, przepisy=przepisy):
        raise Odmowa(
            "cit.estonski_podzial_ponad_zysk",
            "Wypłata i pokrycie strat przekraczają zysk netto roku.",
            "Zmniejsz wypłatę albo kwotę na pokrycie strat.",
            pole="do_wyplaty",
            przepisy=przepisy,
        )
    return r.wynik(dochod)


def _punkt_ust_3(rodzaj: Swiadczenie) -> Podstawa | None:
    # Każdy rodzaj świadczenia ma punkt z wyliczenia ust. 3. Ogólne „inne” punktu nie ma, bo to sama definicja.
    match rodzaj:
        case Swiadczenie.POZYCZKA_UDZIELONA | Swiadczenie.ODSETKI_I_OPLATY_OD_POZYCZKI:
            return CIT_28M_3_PKT_1
        case Swiadczenie.FUNDACJA_LUB_TRUST:
            return CIT_28M_3_PKT_2
        case Swiadczenie.NADWYZKA_CENY:
            return CIT_28M_3_PKT_3
        case Swiadczenie.ZWROT_DOPLATY:
            return CIT_28M_3_PKT_4
        case Swiadczenie.UMORZENIE_LUB_WYSTAPIENIE:
            return CIT_28M_3_PKT_5
        case Swiadczenie.PODWYZSZENIE_KAPITALU:
            return CIT_28M_3_PKT_6
        case Swiadczenie.DAROWIZNA:
            return CIT_28M_3_PKT_7
        case Swiadczenie.REPREZENTACJA:
            return CIT_28M_3_PKT_8
        case Swiadczenie.DOPLATA_PRZY_POLACZENIU:
            return CIT_28M_3_PKT_9
        case Swiadczenie.ODSETKI_OD_UDZIALU:
            return CIT_28M_3_PKT_10
        case Swiadczenie.UZUPELNIENIE_UDZIALU:
            return CIT_28M_3_PKT_11
        case Swiadczenie.ZMNIEJSZENIE_UDZIALU:
            return CIT_28M_3_PKT_12
        case Swiadczenie.ZWROT_KAPITALU_POZYCZKI:
            # Ten rodzaj wychodzi z ukrytych zysków przez ust. 4 pkt 3, zanim liczy się punkt z ust. 3.
            return CIT_28M_4_3
        case Swiadczenie.INNE:
            return None
        case _:
            assert_never(rodzaj)


def ukryte_zyski(r: Rachunek, d: DaneSwiadczenia) -> Obliczenie:
    """Dochód z ukrytego zysku: świadczenie na rzecz wspólnika w związku z prawem do zysku, poza wypłatą z podziału."""
    ust_3 = CIT_28M_3_NOWE if _nowe_brzmienie(r, d.rok_od) else CIT_28M_3
    if d.rodzaj is Swiadczenie.ZWROT_KAPITALU_POZYCZKI:
        return _wylaczony(r, "Zwrot kapitału pożyczki nie jest ukrytym zyskiem.", (CIT_28M_4_3,))
    if not _warunek(
        r, "beneficjent", "Beneficjent jest wspólnikiem albo podmiotem powiązanym",
        d.beneficjent_wspolnik_lub_powiazany, (ust_3,),
    ):
        return _wylaczony(r, "Beneficjent nie jest wspólnikiem ani podmiotem powiązanym.", (ust_3,))
    if not _warunek(
        r, "zwiazek", "Świadczenie jest związane z prawem do udziału w zysku",
        d.zwiazane_z_prawem_do_zysku, (ust_3,),
    ):
        return _wylaczony(r, "Świadczenie nie jest związane z prawem do udziału w zysku.", (ust_3,))
    if _warunek(r, "z_podzialu", "Wypłata pochodzi z podziału zysku", d.wyplata_z_podzialu_zysku, (ust_3,)):
        return _wylaczony(r, "Wypłata z podziału zysku nie jest ukrytym zyskiem.", (ust_3,))
    punkt = _punkt_ust_3(d.rodzaj)
    przepisy = (ust_3,) if punkt is None else (ust_3, punkt)
    if d.rodzaj is Swiadczenie.NADWYZKA_CENY:
        if d.wartosc_rynkowa is None:
            raise ValueError("Nadwyżka ceny wymaga wartości rynkowej według art. 11c.")
        rynkowa = r.dana("wartosc_rynkowa", "Wartość rynkowa według art. 11c", d.wartosc_rynkowa, Jednostka.ZL)
        cena = r.dana("cena_ustalona", "Ustalona cena transakcji", d.kwota, Jednostka.ZL)
        roznica = r.roznica("nadwyzka", "Nadwyżka wartości rynkowej nad ceną", rynkowa, cena, przepisy=przepisy)
        return r.wynik(_nie_mniej_niz_zero(r, "dochod", "Dochód z nadwyżki ceny", roznica, przepisy))
    if d.rodzaj is Swiadczenie.ZWROT_DOPLATY:
        if d.kwota_wniesiona is None:
            raise ValueError("Zwrot dopłaty wymaga kwoty wniesionej w złotych.")
        zwrot = r.dana("kwota_zwrotu", "Zwrócona kwota dopłaty", d.kwota, Jednostka.ZL)
        wniesiona = r.dana("kwota_wniesiona", "Dopłata wniesiona do spółki", d.kwota_wniesiona, Jednostka.ZL)
        roznica = r.roznica("nadwyzka", "Nadwyżka zwrotu nad wniesioną dopłatą", zwrot, wniesiona, przepisy=przepisy)
        return r.wynik(_nie_mniej_niz_zero(r, "dochod", "Dochód ze zwrotu dopłaty", roznica, przepisy))
    kwota = r.dana("swiadczenie", "Wartość świadczenia", d.kwota, Jednostka.ZL)
    return r.wynik(r.suma("dochod", "Dochód z ukrytego zysku", kwota, przepisy=przepisy))


def wynagrodzenie_ponad_limit(r: Rachunek, d: DaneWynagrodzeniaWspolnika) -> Obliczenie:
    """Dochód z wynagrodzenia wspólnika ponad limit: pięciokrotność średniej w firmie albo w sektorze, mniejsza z nich."""
    przepisy = (CIT_28M_4_1,)
    if d.srednie_u_podatnika == 0:
        raise Odmowa(
            "cit.brak_odpowiedzi",
            "Brakuje średniego wynagrodzenia w firmie za miesiąc poprzedni.",
            "Wpisz średnie wynagrodzenie albo uzupełnij listy płac za ten miesiąc.",
            pole="srednie_u_podatnika",
            przepisy=przepisy,
        )
    wyplacono = r.dana("wyplacono", "Wynagrodzenia i zasiłki w miesiącu", d.wyplacono, Jednostka.ZL)
    srednie = r.dana("srednie_u_podatnika", "Średnie miesięczne wynagrodzenie w firmie", d.srednie_u_podatnika, Jednostka.ZL)
    krotnosc = r.przepis(KLUCZ_KROTNOSC, jako="krotnosc_wynagrodzenia")
    przecietne = r.przepis(KLUCZ_PRZECIETNE, d.rok_od)
    limit_firmy = r.iloczyn("limit_z_sredniego", "Pięciokrotność średniego wynagrodzenia w firmie", srednie, krotnosc, przepisy=przepisy)
    limit_sektora = r.iloczyn("limit_z_przecietnego", "Pięciokrotność przeciętnego wynagrodzenia w sektorze", przecietne, krotnosc, przepisy=przepisy)
    limit = r.mniejsza("limit", "Limit wynagrodzenia wspólnika", limit_firmy, limit_sektora, przepisy=przepisy)
    nadwyzka = r.roznica("wynagrodzenie_ponad_limit", "Wynagrodzenie ponad limit", wyplacono, limit, przepisy=przepisy)
    return r.wynik(_nie_mniej_niz_zero(r, "dochod", "Dochód z wynagrodzenia ponad limit", nadwyzka, przepisy))


def skladnik_majatku(r: Rachunek, d: DaneSkladnika) -> Obliczenie:
    """Dochód z wydatków na składnik majątku. Przy używaniu wyłącznie w firmie dochodu nie ma, przy mieszanym jest połowa."""
    wydatki = r.dana("wydatki_i_odpisy", "Wydatki i odpisy od składnika", d.wydatki_i_odpisy, Jednostka.ZL)
    if d.uzycie is Uzycie.WYLACZNIE_FIRMOWE:
        zero = r.zero(
            "skladnik_majatku", "Dochód ze składnika majątku",
            "Składnik używany wyłącznie na cele firmy nie daje dochodu.", (CIT_28M_4_2A,),
        )
        return r.wynik(zero)
    if d.uzycie is not Uzycie.MIESZANE:
        assert_never(d.uzycie)
    udzial = r.przepis(KLUCZ_UDZIAL, jako="udzial_mieszany")
    wylaczone = r.iloczyn(
        "wylaczone", "Część wydatków wyłączona z ukrytego zysku", wydatki, udzial,
        przepisy=(CIT_28M_4_2B, CIT_28M_4A_2),
    )
    dochod = r.roznica("skladnik_majatku", "Dochód ze składnika majątku", wydatki, wylaczone, przepisy=(CIT_28M_4_2B,))
    return r.wynik(dochod)


def wydatek_niezwiazany(r: Rachunek, d: DaneWydatku) -> Obliczenie:
    """Dochód z wydatku niezwiązanego z działalnością. Wydatek na przychód nie daje dochodu, pozostałe w całości."""
    nowe = _nowe_brzmienie(r, d.rok_od)
    przepis = CIT_28M_3A_NOWE if nowe else CIT_28M_1_3
    if d.cel is CelWydatku.PRZYCHOD_LUB_ZRODLO:
        zero = r.zero(
            "wydatek_niezwiazany", "Wydatek niezwiązany z działalnością",
            "Wydatek na przychód albo zachowanie źródła nie jest dochodem.", (przepis,),
        )
        return r.wynik(zero)
    if d.cel is CelWydatku.SANKCJA_PUBLICZNA and not nowe:
        # Stare brzmienie nie definiuje sankcji, więc przy odczycie ostrożnym kara jest dochodem.
        r.ustal(
            "sankcja_stare_brzmienie", "Kara publiczna w starym brzmieniu", True,
            "Stare brzmienie nie definiuje sankcji, więc kara liczy się jako dochód.", (CIT_28M_1_3,),
        )
    kwota = r.dana("wydatek", "Wydatek niezwiązany z działalnością", d.kwota, Jednostka.ZL)
    return r.wynik(r.suma("wydatek_niezwiazany", "Wydatek niezwiązany z działalnością", kwota, przepisy=(przepis,)))


def zmiana_wartosci(r: Rachunek, d: DaneZmianyWartosci) -> Obliczenie:
    """Dchód z przejęcia albo wniesienia składników: suma dodatnich nadwyżek wartości rynkowej nad podatkową."""
    przepisy = (CIT_28M_1_4, CIT_28M_6, CIT_28M_7)
    dodatnie: list[Kwota] = []
    jest_ujemna = False
    for n, skladnik in enumerate(d.skladniki):
        rynkowa = r.dana(f"skladniki.{n}.rynkowa", f"Wartość rynkowa składnika {n + 1}", skladnik.rynkowa, Jednostka.ZL)
        podatkowa = r.dana(f"skladniki.{n}.podatkowa", f"Wartość podatkowa składnika {n + 1}", skladnik.podatkowa, Jednostka.ZL)
        nadwyzka = r.roznica(
            f"skladniki.{n}.nadwyzka", f"Nadwyżka wartości rynkowej składnika {n + 1}", rynkowa, podatkowa,
            przepisy=(CIT_28M_6, CIT_28M_7),
        )
        if r.porownaj(
            f"skladniki.{n}.ujemna", f"Wartość rynkowa składnika {n + 1} niższa od podatkowej",
            rynkowa, Relacja.MNIEJSZE, podatkowa, (CIT_28M_6, CIT_28M_7),
        ):
            jest_ujemna = True
        dodatnie.append(_nie_mniej_niz_zero(r, f"skladniki.{n}.dochod", f"Dochód ze składnika {n + 1}", nadwyzka, przepisy))
    if jest_ujemna:
        # Odczyt po składniku i odczyt łączny różnią się, gdy jeden składnik ma niższą wartość rynkową (art. 28m ust. 1 pkt 4).
        r.ustal(
            "uwaga", "Uwaga",
            "Jeden ze składników ma wartość podatkową wyższą od rynkowej. "
            "Dochód liczy się po składniku, a odczyt łączny po wszystkich składnikach może dać niższy wynik. "
            "Wybór odczytu należy do właściciela.",
            "Dwa odczyty dochodu ze zmiany wartości składników.", przepisy,
        )
    return r.wynik(r.suma("dochod", "Dochód ze zmiany wartości składników", *dodatnie, przepisy=przepisy))


def nieujawnione_operacje(r: Rachunek, d: DaneNieujawnionych) -> Obliczenie:
    """Dochód z nieujawnionych operacji: przychody, koszty i kwoty z rozdziału 3a dodaje się do siebie."""
    przepisy = (CIT_28M_1_6, CIT_28H_2)
    przychody = r.dana("przychody", "Przychody nieujawnione w zysku", d.przychody, Jednostka.ZL)
    koszty = r.dana("koszty", "Koszty nieujawnione w zysku", d.koszty, Jednostka.ZL)
    z_rozdzialu_3a = r.dana("kwoty_z_rozdzialu_3a", "Kwoty z rozdziału 3a", d.kwoty_z_rozdzialu_3a, Jednostka.ZL)
    dochod = r.suma("dochod", "Dochód z nieujawnionych operacji", przychody, koszty, z_rozdzialu_3a, przepisy=przepisy)
    return r.wynik(dochod)


def _wybor[D](klucz: str, regula: Regula[D]) -> Wybor[D]:
    return Wybor(
        klucz=klucz,
        od=OD_ROKU_PODATKOWEGO,
        wiersze=(Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=regula, okno=_OKNO), BRAK_FORMA),
    )


WYBOR_PODZIAL: Wybor[DanePodzialu] = _wybor("cit.estonski_podzial", podzial_ryczaltu)
WYBOR_UKRYTE_ZYSKI: Wybor[DaneSwiadczenia] = _wybor("cit.estonski_ukryty_zysk", ukryte_zyski)
WYBOR_WYNAGRODZENIE: Wybor[DaneWynagrodzeniaWspolnika] = _wybor(
    "cit.estonski_wynagrodzenie_wspolnika", wynagrodzenie_ponad_limit,
)
WYBOR_SKLADNIK: Wybor[DaneSkladnika] = _wybor("cit.estonski_skladnik_majatku", skladnik_majatku)
WYBOR_WYDATEK: Wybor[DaneWydatku] = _wybor("cit.estonski_wydatek", wydatek_niezwiazany)
WYBOR_ZMIANA: Wybor[DaneZmianyWartosci] = _wybor("cit.estonski_zmiana_wartosci", zmiana_wartosci)
WYBOR_NIEUJAWNIONE: Wybor[DaneNieujawnionych] = _wybor("cit.estonski_nieujawnione", nieujawnione_operacje)

WYBORY: tuple[
    Wybor[DanePodzialu]
    | Wybor[DaneSwiadczenia]
    | Wybor[DaneWynagrodzeniaWspolnika]
    | Wybor[DaneSkladnika]
    | Wybor[DaneWydatku]
    | Wybor[DaneZmianyWartosci]
    | Wybor[DaneNieujawnionych],
    ...,
] = (
    WYBOR_PODZIAL,
    WYBOR_UKRYTE_ZYSKI,
    WYBOR_WYNAGRODZENIE,
    WYBOR_SKLADNIK,
    WYBOR_WYDATEK,
    WYBOR_ZMIANA,
    WYBOR_NIEUJAWNIONE,
)
