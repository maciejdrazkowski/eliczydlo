"""Reguła wynagrodzenia i zasiłku chorobowego za jeden miesiąc: wyczekiwanie, limit, okres zasiłkowy i stawki."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place.dane_choroba import Chorobowe, DaneChoroby
from eliczydlo.moduly.place.dane_nieobecnosci import PrzyczynaChoroby
from eliczydlo.moduly.place.dane_podstawa_zasilku import TytulZasilku
from eliczydlo.moduly.place.podstawy import (
    KP_92_1_1,
    KP_92_1_2,
    KP_92_1_3,
    KP_92_2,
    KP_92_3_2,
    KP_92_5,
    WYP_9_1,
    ZAS_4_1_1,
    ZAS_4_1_2,
    ZAS_4_3,
    ZAS_8_1,
    ZAS_9_1,
    ZAS_9_3,
    ZAS_11_1,
    ZAS_11_2,
    ZAS_16,
    ZAS_17,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

OD_SWIADCZENIE = date(2026, 8, 27)


def _swiadczenie(r: Rachunek, d: DaneChoroby) -> Obliczenie:
    _sprawdz_dane(d)
    if d.chorobowe is Chorobowe.BRAK:
        raise Odmowa(
            "place.chorobowe_bez_skladki",
            "Umowa nie ma składki chorobowej, więc zasiłek chorobowy nie przysługuje.",
            "Dodaj dobrowolne chorobowe do umowy albo zostaw zasiłek.",
            pole="umowa_id",
        )
    zero = r.zero("zero_dni", "Zero dni", "Brak dni do odjęcia.", (), jednostka=Jednostka.DNI)
    dni_choroby = r.dni("dni_choroby", "Dni niezdolności do pracy", d.okres, (KP_92_2,))
    wyczekiwanie = _wyczekiwanie(r, d)

    bez_prawa = r.dana("dni_bez_prawa", "Dni bez prawa do zasiłku", Decimal(d.dni_bez_prawa), Jednostka.DNI)
    utrata_surowa = r.roznica("dni_bez_prawa_po_wyczekiwaniu", "Dni bez prawa po wyczekiwaniu", bez_prawa, wyczekiwanie)
    utrata_od_zera = r.wieksza("dni_bez_prawa_od_zera", "Dni bez prawa nie mniej niż zero", utrata_surowa, zero)
    reszta = r.roznica("dni_choroby_po_wyczekiwaniu", "Dni choroby po wyczekiwaniu", dni_choroby, wyczekiwanie)
    dni_utraty = r.mniejsza("dni_utraty", "Dni utraty prawa", utrata_od_zera, reszta, przepisy=(ZAS_16, ZAS_17))
    dni_z_prawem = r.roznica("dni_z_prawem", "Dni z prawem do zasiłku", dni_choroby, wyczekiwanie, dni_utraty)

    wiek = r.przepis("place.wynagrodzenie_chorobowe_wiek")
    lata = r.dana(
        "lata_od_urodzenia", "Różnica lat kalendarzowych od urodzenia",
        Decimal(r.dzien.year - d.data_urodzenia.year), Jednostka.LATA,
    )
    po_50 = r.porownaj(
        "ukonczyl_50", "Rok dnia większy od roku urodzenia o więcej niż wiek z przepisu",
        lata, Relacja.WIEKSZE, wiek, (KP_92_5,),
    )
    limit = r.przepis("place.chorobowe_limit_dni_po_50" if po_50 else "place.chorobowe_limit_dni")

    stawka_wyn = _stawka_wynagrodzenia(r, d)
    stawka_zas = _stawka_zasilku(r, d.przyczyna)

    if _bez_wynagrodzenia(d):
        dni_wynagrodzenia = r.zero(
            "dni_wynagrodzenia", "Dni wynagrodzenia chorobowego", _powod_bez_wynagrodzenia(d), (KP_92_1_1,),
            jednostka=Jednostka.DNI,
        )
    else:
        w_roku = r.dana(
            "dni_wynagrodzenia_w_roku", "Dni wynagrodzenia chorobowego w roku przed okresem",
            Decimal(d.dni_wynagrodzenia_w_roku), Jednostka.DNI,
        )
        zostalo = r.roznica("dni_limitu_zostalo", "Dni limitu wynagrodzenia do wykorzystania", limit, w_roku, przepisy=(KP_92_1_1,))
        zostalo_od_zera = r.wieksza("dni_limitu_od_zera", "Dni limitu nie mniej niż zero", zostalo, zero, przepisy=(KP_92_1_1,))
        dni_wynagrodzenia = r.mniejsza(
            "dni_wynagrodzenia", "Dni wynagrodzenia chorobowego", dni_z_prawem, zostalo_od_zera, przepisy=(KP_92_1_1,),
        )

    okres_zasilkowy = r.przepis(_klucz_okresu(d.przyczyna))
    wykorzystany = r.dana(
        "dni_okresu_zasilkowego", "Dni wykorzystanego okresu zasiłkowego", Decimal(d.dni_okresu_zasilkowego), Jednostka.DNI,
    )
    # Dni wynagrodzenia i dni z art. 16 i 17 zużywają okres zasiłkowy, bo wlicza się wszystkie okresy niezdolności.
    zostalo_okresu = r.roznica(
        "dni_okresu_zostalo", "Dni okresu zasiłkowego do wykorzystania", okres_zasilkowy, wykorzystany, dni_utraty, dni_wynagrodzenia,
        przepisy=(ZAS_8_1,),
    )
    zostalo_okresu_od_zera = r.wieksza("dni_okresu_od_zera", "Dni okresu nie mniej niż zero", zostalo_okresu, zero, przepisy=(ZAS_8_1,))
    po_wynagrodzeniu = r.roznica("dni_z_prawem_po_wynagrodzeniu", "Dni z prawem po wynagrodzeniu", dni_z_prawem, dni_wynagrodzenia)
    dni_zasilku = r.mniejsza("dni_zasilku", "Dni zasiłku chorobowego", po_wynagrodzeniu, zostalo_okresu_od_zera, przepisy=(ZAS_9_1,))
    r.roznica("dni_ponad_okres", "Dni z prawem ponad okres zasiłkowy", po_wynagrodzeniu, dni_zasilku)

    podstawa = r.dana("podstawa_wymiaru", "Podstawa wymiaru zasiłku", d.podstawa, Jednostka.ZL)
    dni_miesiaca_wyn = r.dana("dni_miesiaca_wynagrodzenia", "Dni miesiąca przy wynagrodzeniu", Decimal(30), Jednostka.DNI)
    dni_miesiaca_zas = r.przepis("place.dni_miesiaca_zasilkowego")
    wynagrodzenie = _za_dni(
        r, "wynagrodzenie_chorobowe", "Wynagrodzenie chorobowe", podstawa, stawka_wyn, dni_wynagrodzenia, dni_miesiaca_wyn,
        (KP_92_1_1, KP_92_1_2, KP_92_1_3),
    )
    zasilek = _za_dni(
        r, "zasilek_chorobowy", "Zasiłek chorobowy", podstawa, stawka_zas, dni_zasilku, dni_miesiaca_zas,
        _przepisy_zasilku(d.przyczyna),
    )
    if d.przyczyna is PrzyczynaChoroby.WYPADEK_PRZY_PRACY:
        r.ustal("kod_zasilku", "Kod zasiłku w RSA", "314", "Wypadek przy pracy daje kod 314.", (WYP_9_1,))
    else:
        r.ustal("kod_zasilku", "Kod zasiłku w RSA", "313", "Pozostałe przyczyny dają kod 313.", (ZAS_11_1,))
    return r.wynik(wynagrodzenie, zasilek)


def _sprawdz_dane(d: DaneChoroby) -> None:
    if d.okres.od.year != d.okres.do.year or d.okres.od.month != d.okres.do.month:
        raise Odmowa(
            "place.okres_poza_miesiacem",
            "Okres musi mieścić się w jednym miesiącu.",
            "Podziel okres.",
            pole="okres",
        )
    for pole, wartosc in (
        ("dni_wynagrodzenia_w_roku", d.dni_wynagrodzenia_w_roku),
        ("dni_okresu_zasilkowego", d.dni_okresu_zasilkowego),
        ("dni_bez_prawa", d.dni_bez_prawa),
    ):
        if wartosc < 0:
            raise Odmowa("place.dni_ujemne", "Liczba dni nie może być ujemna.", "Popraw liczbę dni.", pole=pole)


def _wyczekiwanie(r: Rachunek, d: DaneChoroby) -> Kwota:
    # Wypadek w drodze i przy pracy nie mają wyczekiwania, tak samo jak wpis bez wyczekiwania.
    if d.bez_wyczekiwania or d.przyczyna in (PrzyczynaChoroby.WYPADEK_W_DRODZE, PrzyczynaChoroby.WYPADEK_PRZY_PRACY):
        return r.zero(
            "dni_wyczekiwania", "Dni wyczekiwania", "Przy tym przypadku nie ma wyczekiwania.", (ZAS_4_3,),
            jednostka=Jednostka.DNI,
        )
    klucz = "place.wyczekiwanie_obowiazkowe" if d.chorobowe is Chorobowe.OBOWIAZKOWE else "place.wyczekiwanie_dobrowolne"
    ile = r.przepis(klucz)
    pierwszy = r.przesun(
        "pierwszy_dzien_prawa", "Pierwszy dzień prawa do zasiłku", d.poczatek_ubezpieczenia, ile, (ZAS_4_1_1, ZAS_4_1_2),
    )
    koniec = min(d.okres.do, pierwszy - timedelta(days=1))
    if koniec < d.okres.od:
        return r.zero(
            "dni_wyczekiwania", "Dni wyczekiwania", "Prawo do zasiłku zaczyna się przed tym miesiącem.", (ZAS_4_1_1,),
            jednostka=Jednostka.DNI,
        )
    return r.dni("dni_wyczekiwania", "Dni wyczekiwania", Okres(d.okres.od, koniec), (KP_92_3_2, ZAS_9_3))


def _stawka_wynagrodzenia(r: Rachunek, d: DaneChoroby) -> Kwota:
    ustawowa = _ustawowa_stawka_wynagrodzenia(r, d.przyczyna)
    if d.stawka_zakladowa is None:
        return ustawowa
    zakladowa = r.dana("stawka_zakladowa", "Stawka z przepisów zakładowych", d.stawka_zakladowa, Jednostka.ULAMEK)
    if not r.porownaj(
        "stawka_zakladowa_nie_nizsza", "Stawka zakładowa nie niższa niż ustawowa",
        zakladowa, Relacja.NIE_MNIEJSZE, ustawowa, (KP_92_1_1,),
    ):
        raise Odmowa(
            "place.stawka_zakladowa_za_niska",
            "Stawka z przepisów zakładowych jest niższa niż ustawowa.",
            "Wpisz wyższą albo zostaw puste.",
            pole="stawka_zakladowa",
        )
    return zakladowa


def _ustawowa_stawka_wynagrodzenia(r: Rachunek, przyczyna: PrzyczynaChoroby) -> Kwota:
    match przyczyna:
        case PrzyczynaChoroby.CHOROBA | PrzyczynaChoroby.GRUZLICA:
            return r.przepis("place.wynagrodzenie_chorobowe_stawka")
        case (
            PrzyczynaChoroby.CIAZA
            | PrzyczynaChoroby.DAWCA
            | PrzyczynaChoroby.WYPADEK_W_DRODZE
            | PrzyczynaChoroby.WYPADEK_PRZY_PRACY
        ):
            return r.przepis("place.wynagrodzenie_chorobowe_stawka_pelna")
        case _:
            assert_never(przyczyna)


def _stawka_zasilku(r: Rachunek, przyczyna: PrzyczynaChoroby) -> Kwota:
    match przyczyna:
        case PrzyczynaChoroby.CHOROBA | PrzyczynaChoroby.GRUZLICA:
            return r.przepis("place.zasilek_chorobowy_stopa")
        case PrzyczynaChoroby.CIAZA | PrzyczynaChoroby.DAWCA | PrzyczynaChoroby.WYPADEK_W_DRODZE:
            return r.przepis("place.zasilek_chorobowy_stopa_100")
        case PrzyczynaChoroby.WYPADEK_PRZY_PRACY:
            return r.przepis("place.zasilek_wypadkowy_stopa")
        case _:
            assert_never(przyczyna)


def _przepisy_zasilku(przyczyna: PrzyczynaChoroby) -> tuple[Podstawa, ...]:
    match przyczyna:
        case PrzyczynaChoroby.WYPADEK_PRZY_PRACY:
            return (WYP_9_1,)
        case _:
            return (ZAS_11_1, ZAS_11_2)


def _klucz_okresu(przyczyna: PrzyczynaChoroby) -> str:
    match przyczyna:
        case PrzyczynaChoroby.CIAZA | PrzyczynaChoroby.GRUZLICA:
            return "place.okres_zasilkowy_dluzszy"
        case (
            PrzyczynaChoroby.CHOROBA
            | PrzyczynaChoroby.DAWCA
            | PrzyczynaChoroby.WYPADEK_W_DRODZE
            | PrzyczynaChoroby.WYPADEK_PRZY_PRACY
        ):
            return "place.okres_zasilkowy"
        case _:
            assert_never(przyczyna)


def _bez_wynagrodzenia(d: DaneChoroby) -> bool:
    return (
        d.tytul is TytulZasilku.NIEPRACOWNIK
        or d.przyczyna is PrzyczynaChoroby.WYPADEK_PRZY_PRACY
        or d.zasilek_trwa_z_poprzedniego_roku is True
    )


def _powod_bez_wynagrodzenia(d: DaneChoroby) -> str:
    if d.tytul is TytulZasilku.NIEPRACOWNIK:
        return "Zleceniobiorca nie dostaje wynagrodzenia chorobowego od płatnika."
    if d.przyczyna is PrzyczynaChoroby.WYPADEK_PRZY_PRACY:
        return "Za wypadek przy pracy wynagrodzenie chorobowe nie przysługuje, przysługuje zasiłek wypadkowy."
    return "Zasiłek trwa z poprzedniego roku, więc wynagrodzenia w tym roku nie ma."


def _za_dni(
    r: Rachunek,
    klucz: str,
    nazwa: str,
    podstawa: Kwota,
    stawka: Kwota,
    dni: Kwota,
    dni_miesiaca: Kwota,
    przepisy: tuple[Podstawa, ...],
) -> Kwota:
    # Mnożenie przed dzieleniem przez dni miesiąca, a zaokrąglenie dopiero na końcu, bo tak liczy się kwota do wypłaty.
    iloczyn = r.iloczyn(f"{klucz}_podstawa_stawka", f"{nazwa}: podstawa razy stawka", podstawa, stawka, przepisy=przepisy)
    za_dni = r.proporcja(f"{klucz}_za_dni", f"{nazwa} za dni przed zaokrągleniem", iloczyn, dni, dni_miesiaca, przepisy)
    return r.zaokraglij(klucz, nazwa, za_dni, Zaokraglenie.GROSZ_OD_POLOWY, przepisy)


WYBOR_SWIADCZENIA_CHOROBOWEGO: Wybor[DaneChoroby] = Wybor(
    klucz="place.swiadczenie_chorobowe",
    od=OD_SWIADCZENIE,
    wiersze=(Wiersz(gdy=Gdy(), regula=_swiadczenie, okno=Okno(OD_SWIADCZENIE, None)),),
)
