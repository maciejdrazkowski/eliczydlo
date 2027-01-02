"""Usługa podstawy wymiaru zasiłku: składa miesiące z list płac i wpisów użytkownika w dane reguły. Niczego nie zapisuje."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place import baza_nieobecnosci, baza_umowa
from eliczydlo.moduly.place.dane_nieobecnosci import KodNieobecnosci
from eliczydlo.moduly.place.dane_odczyty import WynagrodzenieMiesiaca
from eliczydlo.moduly.place.dane_podstawa_zasilku import (
    DanePodstawyZasilku,
    MiesiacPodstawy,
    PoprzedniZasilek,
    TytulZasilku,
    UzupelnienieMiesiaca,
    UzupelnieniePodstawy,
)
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.reguly_podstawa_zasilku import WYBOR_PODSTAWY_ZASILKU
from eliczydlo.moduly.place.usluga_odczyty import nieobecnosci_331, wynagrodzenia_do_podstawy
from eliczydlo.moduly.place.usluga_umowy import umowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def podstawa_dla(k: Kontekst, umowa_id: int, od: date, u: UzupelnieniePodstawy) -> Obliczenie:
    wybrana = umowa(k, umowa_id, od)
    tytul = _tytul(wybrana.rodzaj)
    pelny_etat = _pelny_etat(wybrana.wymiar_licznik, wybrana.wymiar_mianownik, tytul)
    poczatek = _poczatek_liczenia(k, umowa_id, od)
    # Najwyżej dwanaście pełnych miesięcy przed miesiącem niezdolności.
    okres = Okres(_przesun_miesiac(od, -_liczba_miesiecy(k, od)), _przesun_miesiac(od, 0) - timedelta(days=1))
    uzupelnienia = {wpis.miesiac: wpis for wpis in u.miesiace}
    miesiace: list[MiesiacPodstawy] = []
    for m in wynagrodzenia_do_podstawy(k, umowa_id, okres):
        # Miesiąc sprzed początku liczenia nie jest pełnym miesiącem tego okresu, więc go pomija się.
        if m.miesiac.od < poczatek:
            continue
        miesiace.append(_miesiac(k, umowa_id, tytul, m, uzupelnienia.get(m.miesiac), len(miesiace)))
    if tytul is TytulZasilku.PRACOWNIK:
        kwartalne = _wpisana(u.kwartalne, "kwartalne", "kwartalne")
        roczne = _wpisana(u.roczne, "roczne", "roczne")
        minimalne = (
            _wpisana(u.minimalne_ma_zastosowanie, "minimalne_ma_zastosowanie", "minimalne_ma_zastosowanie")
            if pelny_etat
            else False
        )
    else:
        # U niepracownika składniki kwartalne i roczne nie są wymagane, więc brak wpisu to zero.
        kwartalne = Decimal(0) if u.kwartalne is None else u.kwartalne
        roczne = Decimal(0) if u.roczne is None else u.roczne
        minimalne = False
    poprzednia = baza_nieobecnosci.poprzednia_podstawa(k.conn, umowa_id, od)
    poprzedni = None if poprzednia is None else PoprzedniZasilek(koniec=poprzednia.koniec, podstawa=poprzednia.podstawa)
    dane = DanePodstawyZasilku(
        tytul=tytul,
        miesiace=tuple(miesiace),
        kwartalne=kwartalne,
        roczne=roczne,
        wynagrodzenie_pelnego_miesiaca=u.wynagrodzenie_pelnego_miesiaca,
        pelny_etat=pelny_etat,
        minimalne_ma_zastosowanie=minimalne,
        poprzedni=poprzedni,
    )
    return policz(WYBOR_PODSTAWY_ZASILKU, dane, cechy=k.firma.na_dzien(od), na_dzien=od, przepisy=k.przepisy)


def _miesiac(
    k: Kontekst,
    umowa_id: int,
    tytul: TytulZasilku,
    m: WynagrodzenieMiesiaca,
    uz: UzupelnienieMiesiaca | None,
    nr: int,
) -> MiesiacPodstawy:
    nazwa = f"{m.miesiac.od:%m.%Y}"

    def pole(nazwa_pola: str) -> str:
        return f"podstawa.miesiace.{nr}.{nazwa_pola}"

    zmienne = _wartosc(m.zmienne, None if uz is None else uz.zmienne, f"zmienne za {nazwa}", pole("zmienne"))
    stale, zmienne_po_skladkach = _po_skladkach(m.stale, zmienne, m.skladki)
    godziny_obowiazujace = _wartosc(
        m.godziny_obowiazujace, None if uz is None else uz.godziny_obowiazujace,
        f"godziny obowiązujące za {nazwa}", pole("godziny_obowiazujace"),
    )
    dni_obowiazujace = _wartosc(
        m.dni_obowiazujace, None if uz is None else uz.dni_obowiazujace,
        f"dni obowiązujące za {nazwa}", pole("dni_obowiazujace"),
    )
    # Niepracownik nie ma czasu pracy do oceny, a pracownik bez nieobecności ma miesiąc pełny.
    if tytul is TytulZasilku.NIEPRACOWNIK:
        stale_umowne = stale
        godziny_przepracowane = godziny_obowiazujace
        dni_przepracowane = dni_obowiazujace
    else:
        # Pensja stała z umowy nie ma pola w liście płac, więc brak wpisu to odmowa.
        stale_umowne = _wpisana(
            None if uz is None else uz.stale_umowne, f"pensja stała z umowy za {nazwa}", pole("stale_umowne"),
        )
        if _ma_nieobecnosc(k, umowa_id, m.miesiac):
            godziny_przepracowane = _wpisana(
                None if uz is None else uz.godziny_przepracowane,
                f"godziny przepracowane za {nazwa}", pole("godziny_przepracowane"),
            )
            dni_przepracowane = _wpisana(
                None if uz is None else uz.dni_przepracowane,
                f"dni przepracowane za {nazwa}", pole("dni_przepracowane"),
            )
        else:
            godziny_przepracowane = godziny_obowiazujace
            dni_przepracowane = dni_obowiazujace
    return MiesiacPodstawy(
        miesiac=m.miesiac,
        stale=stale,
        zmienne=zmienne_po_skladkach,
        stale_umowne=stale_umowne,
        godziny_przepracowane=godziny_przepracowane,
        godziny_obowiazujace=godziny_obowiazujace,
        dni_przepracowane=dni_przepracowane,
        dni_obowiazujace=dni_obowiazujace,
        zmienne_podobnych=None if uz is None else uz.zmienne_podobnych,
    )


def _po_skladkach(stale: Decimal, zmienne: Decimal, skladki: Decimal) -> tuple[Decimal, Decimal]:
    # Składki ubezpieczonego odejmuje się od obu składników proporcjonalnie do ich udziału.
    razem = stale + zmienne
    if razem == 0:
        return stale, zmienne
    return stale - skladki * stale / razem, zmienne - skladki * zmienne / razem


def _ma_nieobecnosc(k: Kontekst, umowa_id: int, miesiac: Okres) -> bool:
    if baza_nieobecnosci.czynne(k.conn, umowa_id, miesiac, tuple(KodNieobecnosci)):
        return True
    # Nieobecność 331 wypada w liście wypłaconej później, więc szukamy po wypłatach z dwóch następnych miesięcy.
    wyplaty = Okres(miesiac.od, _przesun_miesiac(miesiac.od, 2) - timedelta(days=1))
    return any(
        n.umowa_placowa_id == umowa_id and n.okres.od <= miesiac.do and miesiac.od <= n.okres.do
        for n in nieobecnosci_331(k, wyplaty)
    )


def _wartosc[T](lista: T | None, wpis: T | None, nazwa: str, pole: str) -> T:
    # Wartość z listy płac ma pierwszeństwo, a wpis użytkownika wypełnia tylko pole, którego lista nie ma.
    wybrana = lista if lista is not None else wpis
    if wybrana is None:
        raise Odmowa(
            "place.brak_danych_podstawy",
            f"Do podstawy zasiłku brakuje danych: {nazwa}.",
            "Wpisz wartość, także 0, jeśli nic nie było.",
            pole=pole,
        )
    return wybrana


def _wpisana[T](wpis: T | None, nazwa: str, pole: str) -> T:
    return _wartosc(None, wpis, nazwa, pole)


def _tytul(rodzaj: RodzajUmowy) -> TytulZasilku:
    match rodzaj:
        case RodzajUmowy.UMOWA_O_PRACE:
            return TytulZasilku.PRACOWNIK
        case RodzajUmowy.UMOWA_ZLECENIA | RodzajUmowy.UMOWA_O_DZIELO | RodzajUmowy.POWOLANIE:
            return TytulZasilku.NIEPRACOWNIK
        case _:
            assert_never(rodzaj)


def _pelny_etat(licznik: int | None, mianownik: int | None, tytul: TytulZasilku) -> bool:
    # Minimum dotyczy tylko pracownika, więc niepracownik nie potrzebuje wymiaru.
    if tytul is TytulZasilku.NIEPRACOWNIK:
        return False
    if licznik is None or mianownik is None:
        raise Odmowa(
            "place.brak_wymiaru",
            "Umowa o pracę nie ma wymiaru czasu pracy, więc nie wiadomo, ile etatu liczyć.",
            "Wpisz wymiar umowy.",
            pole="wymiar_licznik",
        )
    return licznik == mianownik


def _liczba_miesiecy(k: Kontekst, od: date) -> int:
    return int(k.przepisy.wartosc("place.zasilek_miesiecy_podstawy", od).wartosc)


def _poczatek_liczenia(k: Kontekst, umowa_id: int, od: date) -> date:
    # Liczenie zaczyna się od początku umowy i od ostatniej zmiany wymiaru przed niezdolnością (art. 40).
    # Nieprzerwanego ubezpieczenia ponad umowę program nie widzi, więc początek umowy jest jego przybliżeniem.
    okna = baza_umowa.okna(k.conn, umowa_id)
    poczatek = date.fromisoformat(okna[0].od)
    for poprzednie, kolejne in zip(okna, okna[1:], strict=False):
        zmiana = date.fromisoformat(kolejne.od)
        zmieniono_etat = (poprzednie.wymiar_licznik, poprzednie.wymiar_mianownik) != (
            kolejne.wymiar_licznik,
            kolejne.wymiar_mianownik,
        )
        if zmiana <= od and zmieniono_etat:
            poczatek = max(poczatek, zmiana)
    return poczatek


def _przesun_miesiac(dzien: date, ile: int) -> date:
    # Pierwszy dzień miesiąca przesuniętego o `ile` miesięcy.
    rok, miesiac = divmod(dzien.year * 12 + dzien.month - 1 + ile, 12)
    return date(rok, miesiac + 1, 1)
