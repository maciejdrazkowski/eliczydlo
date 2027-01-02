"""Zwolnienie z zaliczek dla rozpoczynających działalność, jego utrata i doliczenie po zwolnieniu."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_FLOOR, Decimal

from eliczydlo.moduly.pit.dane_zwolnienie import DaneDoliczenia, DaneUtraty, DaneZwolnieniaZZaliczek, SkutekUtraty
from eliczydlo.moduly.pit.podstawy import (
    PIT_44_7A,
    PIT_44_7B,
    PIT_44_7C_1,
    PIT_44_7C_2,
    PIT_44_7C_4,
    PIT_44_7C_5,
    PIT_44_7D,
    PIT_44_7F,
    PIT_44_7G_1,
    PIT_44_7G_2,
    PIT_44_7G_3,
    PIT_44_7G_4,
    PIT_44_7I_1,
    PIT_44_7I_2,
    PIT_44_7I_3,
    PIT_44_7I_4,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_ryczalt, brak_spolka, f_osoba
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Stan prawny z tekstu DU/2026/592 działa od 2026 r.; rok 2025 i wcześniej zostaje bez reguły.
OD = date(2026, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.zwolnienie_tylko_skala",
    "pit.zwolnienie_brak_miesiecy",
    "pit.zwolnienie_brak_etatow",
    "pit.etaty_zero",
)

_OPIS_SKUTKU = "Skutek wybrany według dnia utraty i terminów zeznań za rok zwolnienia."


def zwolnienie_z_zaliczek(r: Rachunek, d: DaneZwolnieniaZZaliczek) -> Obliczenie:
    if d.miesiace < 1:
        raise _odmowa_miesiecy(PIT_44_7C_1)
    if not d.etaty:
        # Pusta lista nie mówi, czy etaty spełniły próg, więc nie wolno uznać jej za spełnienie warunku.
        raise Odmowa(
            "pit.zwolnienie_brak_etatow",
            "Podaj zatrudnienie w każdym miesiącu okresu przed rokiem.",
            "Wpisz liczbę etatów za każdy miesiąc.",
            pole="etaty",
            przepisy=(PIT_44_7C_2,),
        )
    rok_ok = _rok_zwolnienia(r, d)
    r.ustal(
        "pierwszy_raz", "Pierwszy raz w działalności", d.pierwszy_raz,
        "Działalność nie była prowadzona w roku rozpoczęcia ani w trzech latach wcześniej.", (PIT_44_7B,),
    )
    przychod_ok = _przychod_wystarcza(r, d)
    r.ustal(
        "maly_przedsiebiorca", "Mały przedsiębiorca przed rokiem zwolnienia", d.maly_przedsiebiorca,
        "Mały przedsiębiorca od rozpoczęcia działalności do 1 stycznia roku zwolnienia.", (PIT_44_7C_2,),
    )
    etaty_ok = _etaty_wystarczaja(r, d.etaty)
    majatek_ok = _majatek_w_granicy(r, d)
    oswiadczenie_ok = _oswiadczenie_w_terminie(r, d)
    warunki = (
        (rok_ok, "rok zwolnienia nie wynika z dnia rozpoczęcia"),
        (d.pierwszy_raz, "działalność była prowadzona wcześniej"),
        (przychod_ok, "średni przychód poniżej 1000 euro miesięcznie"),
        (d.maly_przedsiebiorca, "podatnik nie jest małym przedsiębiorcą"),
        (etaty_ok, "w którymś miesiącu mniej niż 5 etatów"),
        (majatek_ok, "majątek rodziny co najmniej 10 000 euro"),
        (oswiadczenie_ok, "oświadczenie nie złożone w terminie"),
    )
    niespelnione = [opis for spelnia, opis in warunki if not spelnia]
    zwolniony = not niespelnione
    opis = "Wszystkie warunki spełnione." if zwolniony else "Niespełnione: " + "; ".join(niespelnione) + "."
    r.ustal(
        "zwolniony", "Zwolnienie z zaliczek", zwolniony, opis,
        (PIT_44_7C_1, PIT_44_7C_2, PIT_44_7C_4, PIT_44_7D),
    )
    return r.wynik()


def utrata_zwolnienia(r: Rachunek, d: DaneUtraty) -> Obliczenie:
    najwyzsze = _pelne_etaty(d.etaty_najwyzsze)
    if najwyzsze < 1:
        raise Odmowa(
            "pit.etaty_zero",
            "Podaj najwyższe zatrudnienie w poprzednim roku.",
            "Wpisz liczbę etatów, co najmniej 1.",
            pole="etaty_najwyzsze",
            przepisy=(PIT_44_7G_3,),
        )
    przychod_mniejszy = _przychod_ponizej_progu(r, d)
    spadek = _spadek_powyzej_progu(r, d, najwyzsze)
    r.ustal(
        "likwidacja_lub_upadlosc", "Likwidacja albo upadłość działalności", d.likwidacja_lub_upadlosc,
        "Działalność zlikwidowano albo ogłoszono upadłość.", (PIT_44_7G_1,),
    )
    r.ustal(
        "zaleglosc", "Zaległość z podatków, ceł i składek", d.zaleglosc,
        "Zaległość nieuregulowana w 14 dni od doręczenia decyzji ostatecznej.", (PIT_44_7G_4,),
    )
    powody = [
        opis
        for spelnia, opis in (
            (d.likwidacja_lub_upadlosc, "likwidacja albo upadłość"),
            (przychod_mniejszy, "przychód średnio poniżej 1000 euro miesięcznie"),
            (spadek, "spadek zatrudnienia powyżej 10 %"),
            (d.zaleglosc, "zaległość w podatkach, cłach i składkach"),
        )
        if spelnia
    ]
    traci = bool(powody)
    r.ustal(
        "traci", "Utrata prawa do zwolnienia", traci,
        "Prawo utracone: " + "; ".join(powody) + "." if traci else "Prawo do zwolnienia nie zostało utracone.",
        (PIT_44_7G_1, PIT_44_7G_2, PIT_44_7G_3, PIT_44_7G_4),
    )
    if traci:
        skutek = _skutek_utraty(r, d)
        r.ustal("skutek", "Skutek utraty prawa do zwolnienia", skutek, _OPIS_SKUTKU, (PIT_44_7I_1,))
    return r.wynik()


def doliczenie_po_zwolnieniu(r: Rachunek, d: DaneDoliczenia) -> Obliczenie:
    lata = r.przepis("pit.zwolnienie_lata")
    stawka = r.przepis("pit.zwolnienie_doliczenie")
    po_roku = d.rok - d.rok_zwolnienia
    # Doliczenie dotyczy lat po roku zwolnienia, a sam rok zwolnienia nie jest objęty.
    w_okresie = 1 <= po_roku and Decimal(po_roku) <= lata.wartosc
    r.ustal(
        "w_okresie_doliczenia", "Rok w okresie doliczenia", w_okresie,
        "Doliczenie dotyczy pięciu lat po roku zwolnienia.", (PIT_44_7F,),
    )
    dochod = r.dana("dochod_roku_zwolnienia", "Dochód z roku zwolnienia", d.dochod_roku_zwolnienia, Jednostka.ZL)
    if w_okresie:
        doliczenie = r.iloczyn(
            "doliczenie", "Doliczenie dochodu z roku bez zaliczek", dochod, stawka, przepisy=(PIT_44_7F,),
        )
    else:
        doliczenie = r.zero(
            "doliczenie", "Doliczenie dochodu z roku bez zaliczek",
            "Poza pięcioma latami po roku zwolnienia doliczenia nie ma.", (PIT_44_7F,),
        )
    return r.wynik(doliczenie)


def _rok_zwolnienia(r: Rachunek, d: DaneZwolnieniaZZaliczek) -> bool:
    # Pełne miesiące działalności w roku rozpoczęcia dają zwolnienie w następnym roku, a gdy skończą się później, w kolejnym.
    koniec = r.przesun(
        "koniec_pelnych_miesiecy", "Koniec pełnych miesięcy działalności", d.rozpoczecie,
        r.przepis("pit.zwolnienie_miesiace"), (PIT_44_7A,),
    )
    w_nastepnym = r.porownaj_dni(
        "koniec_do_1_stycznia", "Pełne miesiące kończą się nie później niż 1 stycznia następnego roku",
        koniec, Relacja.NIE_WIEKSZE, date(d.rozpoczecie.year + 1, 1, 1), (PIT_44_7A,),
    )
    rok_zwolnienia = d.rozpoczecie.year + (1 if w_nastepnym else 2)
    rok_ok = d.rok == rok_zwolnienia
    r.ustal(
        "rok_zwolnienia", "Rok zwolnienia wynika z dnia rozpoczęcia", rok_ok,
        f"Zwolnienie działa w roku {rok_zwolnienia}.", (PIT_44_7A,),
    )
    return rok_ok


def _przychod_wystarcza(r: Rachunek, d: DaneZwolnieniaZZaliczek) -> bool:
    przychod = r.dana("przychod", "Przychód za okres przed rokiem", d.przychod, Jednostka.ZL)
    miesiace = r.dana("miesiace_przed_rokiem", "Miesiące okresu przed rokiem", Decimal(d.miesiace), Jednostka.MIESIACE)
    srednia = r.iloraz("przychod_sredni", "Przychód średnio miesięcznie", przychod, miesiace, (PIT_44_7C_1,))
    kurs = r.dana(
        "kurs_przychodu", "Kurs euro z ostatniego dnia roku przed rozpoczęciem", d.kurs_przychodu, Jednostka.ZL_ZA_EUR,
    )
    srednia_eur = r.na_euro("przychod_sredni_euro", "Przychód średnio miesięcznie w euro", srednia, kurs, (PIT_44_7C_1,))
    prog = r.przepis("pit.zwolnienie_przychod")
    return r.porownaj(
        "przychod_wystarcza", "Średni przychód co najmniej próg w euro", srednia_eur, Relacja.NIE_MNIEJSZE, prog,
        (PIT_44_7C_1,),
    )


def _etaty_wystarczaja(r: Rachunek, etaty: tuple[Decimal, ...]) -> bool:
    prog = r.przepis("pit.zwolnienie_etaty")
    wyniki: list[bool] = []
    for numer, etat in enumerate(etaty, start=1):
        pelne = r.dana(
            f"etaty_miesiac_{numer}", f"Etaty w miesiącu {numer} w pełnych etatach", _pelne_etaty(etat), Jednostka.SZTUKI,
        )
        wyniki.append(
            r.porownaj(
                f"etaty_miesiac_{numer}_wystarcza", f"Etaty w miesiącu {numer} co najmniej próg", pelne,
                Relacja.NIE_MNIEJSZE, prog, (PIT_44_7C_2,),
            )
        )
    wystarczaja = all(wyniki)
    r.ustal(
        "etaty_wystarczaja", "Zatrudnienie co najmniej progu w każdym miesiącu", wystarczaja,
        "Każdy miesiąc okresu ma co najmniej próg etatów.", (PIT_44_7C_2,),
    )
    return wystarczaja


def _majatek_w_granicy(r: Rachunek, d: DaneZwolnieniaZZaliczek) -> bool:
    majatek = r.dana("majatek_rodziny", "Wartość majątku rodziny w złotych", d.majatek_rodziny, Jednostka.ZL)
    kurs = r.dana(
        "kurs_majatku", "Kurs euro z ostatniego dnia roku przed rokiem zwolnienia", d.kurs_majatku, Jednostka.ZL_ZA_EUR,
    )
    majatek_eur = r.na_euro("majatek_euro", "Majątek w euro", majatek, kurs, (PIT_44_7D,))
    prog = r.przepis("pit.zwolnienie_majatek")
    return r.porownaj(
        "majatek_w_granicy", "Majątek poniżej progu w euro", majatek_eur, Relacja.MNIEJSZE, prog, (PIT_44_7D,),
    )


def _oswiadczenie_w_terminie(r: Rachunek, d: DaneZwolnieniaZZaliczek) -> bool:
    if d.oswiadczenie is None:
        r.ustal(
            "oswiadczenie_w_terminie", "Oświadczenie złożone w terminie", False,
            "Oświadczenia nie złożono.", (PIT_44_7C_4,),
        )
        return False
    termin = r.termin("pit.zwolnienie_oswiadczenie", date(d.rok, 12, 31), wersja_na=date(d.rok, 12, 31))
    return r.porownaj_dni(
        "oswiadczenie_w_terminie", "Oświadczenie złożone w terminie", d.oswiadczenie, Relacja.NIE_WIEKSZE,
        termin.dzien, (PIT_44_7C_4,),
    )


def _przychod_ponizej_progu(r: Rachunek, d: DaneUtraty) -> bool:
    # Przychód i miesiące znane są po zamknięciu roku; bez nich ten powód nie zmienia wyniku.
    if d.przychod is None or d.miesiace is None or d.kurs is None:
        r.ustal(
            "przychod_znany", "Przychód za rok znany", False,
            "Przychodu za rok jeszcze nie ma, więc ten powód nie działa.", (PIT_44_7G_2,),
        )
        return False
    if d.miesiace < 1:
        raise _odmowa_miesiecy(PIT_44_7G_2)
    przychod = r.dana("przychod_roku", "Przychód z działalności w roku zwolnienia", d.przychod, Jednostka.ZL)
    miesiace = r.dana("miesiace_roku", "Miesiące działalności w roku zwolnienia", Decimal(d.miesiace), Jednostka.MIESIACE)
    srednia = r.iloraz("przychod_sredni_roku", "Przychód średnio miesięcznie w roku", przychod, miesiace, (PIT_44_7G_2,))
    kurs = r.dana("kurs_roku_poprzedniego", "Kurs euro z ostatniego dnia roku poprzedniego", d.kurs, Jednostka.ZL_ZA_EUR)
    srednia_eur = r.na_euro("przychod_sredni_roku_euro", "Przychód średnio miesięcznie w euro", srednia, kurs, (PIT_44_7G_2,))
    prog = r.przepis("pit.zwolnienie_przychod")
    return r.porownaj(
        "przychod_ponizej_progu", "Średni przychód poniżej progu w euro", srednia_eur, Relacja.MNIEJSZE, prog,
        (PIT_44_7G_2,),
    )


def _spadek_powyzej_progu(r: Rachunek, d: DaneUtraty, najwyzsze: Decimal) -> bool:
    najwyzsze_kwota = r.dana(
        "etaty_najwyzsze", "Najwyższe zatrudnienie w poprzednim roku", najwyzsze, Jednostka.SZTUKI,
    )
    biezace = r.dana(
        "etaty_biezace", "Zatrudnienie w roku zwolnienia w pełnych etatach", _pelne_etaty(d.etaty), Jednostka.SZTUKI,
    )
    spadek = r.roznica("spadek_etatow", "Spadek zatrudnienia", najwyzsze_kwota, biezace, przepisy=(PIT_44_7G_3,))
    udzial = r.iloraz("udzial_spadku_etatow", "Udział spadku w najwyższym zatrudnieniu", spadek, najwyzsze_kwota, (PIT_44_7G_3,))
    prog = r.przepis("pit.zwolnienie_spadek_etatow")
    return r.porownaj(
        "spadek_powyzej_progu", "Spadek zatrudnienia powyżej progu", udzial, Relacja.WIEKSZE, prog, (PIT_44_7G_3,),
    )


def _skutek_utraty(r: Rachunek, d: DaneUtraty) -> SkutekUtraty:
    if r.porownaj_dni(
        "utrata_w_roku_zwolnienia", "Utrata w roku zwolnienia", d.dzien_utraty, Relacja.NIE_WIEKSZE,
        date(d.rok_zwolnienia, 12, 31), (PIT_44_7I_1,),
    ):
        r.termin("pit.zwolnienie_utrata", d.dzien_utraty, wersja_na=date(d.dzien_utraty.year, 12, 31))
        return SkutekUtraty.ZALICZKI
    if r.porownaj_dni(
        "utrata_do_zeznania_roku", "Utrata do terminu zeznania za rok zwolnienia", d.dzien_utraty,
        Relacja.NIE_WIEKSZE, d.termin_zeznania_roku, (PIT_44_7I_2,),
    ):
        return SkutekUtraty.ZEZNANIE
    if r.porownaj_dni(
        "utrata_do_zeznania_nastepnego", "Utrata do terminu zeznania za pierwszy rok następny", d.dzien_utraty,
        Relacja.NIE_WIEKSZE, d.termin_zeznania_nastepnego, (PIT_44_7I_3,),
    ):
        return SkutekUtraty.KOREKTA
    if r.porownaj_dni(
        "utrata_do_konca_piatego_roku", "Utrata do końca piątego roku po roku zwolnienia", d.dzien_utraty,
        Relacja.NIE_WIEKSZE, date(d.rok_zwolnienia + 5, 12, 31), (PIT_44_7I_4,),
    ):
        return SkutekUtraty.KOREKTY_LAT
    return SkutekUtraty.BEZ_SKUTKU


def _pelne_etaty(etaty: Decimal) -> Decimal:
    # Liczby po przecinku pomija się. Zatrudnienie mniejsze od jedności, ale większe od zera, liczy się jako jeden etat.
    if etaty < 0:
        raise ValueError("Zatrudnienie nie może być ujemne.")
    if etaty == 0:
        return Decimal(0)
    if etaty < 1:
        return Decimal(1)
    return etaty.to_integral_value(rounding=ROUND_FLOOR)


def _odmowa_miesiecy(przepis: Podstawa) -> Odmowa:
    return Odmowa(
        "pit.zwolnienie_brak_miesiecy",
        "Okres działalności przed tym rokiem musi mieć co najmniej jeden miesiąc.",
        "Popraw dzień rozpoczęcia.",
        pole="miesiace",
        przepisy=(przepis,),
    )


def brak_liniowy_zwolnienia(od: date) -> Brak:
    # Ze zwolnienia korzysta się tylko na skali, bo liniowy płaci zaliczki według własnych zasad.
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.zwolnienie_tylko_skala",
        komunikat="Ze zwolnienia korzysta się tylko na skali podatkowej.",
        co_dalej="Płać zaliczki liniowe.",
        okno=Okno(od, None),
        przepisy=(PIT_44_7C_5,),
    )


ZWOLNIENIE_Z_ZALICZEK = Wybor[DaneZwolnieniaZZaliczek](
    klucz="pit.zwolnienie_z_zaliczek",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), zwolnienie_z_zaliczek, Okno(OD, None)),
        brak_liniowy_zwolnienia(OD),
        brak_ryczalt(OD),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

UTRATA_ZWOLNIENIA = Wybor[DaneUtraty](
    klucz="pit.utrata_zwolnienia",
    od=OD,
    wiersze=f_osoba(OD, utrata_zwolnienia, utrata_zwolnienia, None),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

DOLICZENIE_PO_ZWOLNIENIU = Wybor[DaneDoliczenia](
    klucz="pit.doliczenie_po_zwolnieniu",
    od=OD,
    wiersze=f_osoba(OD, doliczenie_po_zwolnieniu, doliczenie_po_zwolnieniu, None),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneZwolnieniaZZaliczek] | Wybor[DaneUtraty] | Wybor[DaneDoliczenia], ...] = (
    ZWOLNIENIE_Z_ZALICZEK,
    UTRATA_ZWOLNIENIA,
    DOLICZENIE_PO_ZWOLNIENIU,
)
