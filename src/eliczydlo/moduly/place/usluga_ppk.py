"""Usługa PPK: zdarzenia umowy o prowadzenie, stan wpłat na dzień wypłaty i wpłaty za miesiąc.

Zapis idzie w jednej transakcji z dziennikiem. Dane do reguł składa się tu, a reguły z `reguly_ppk` nic nie czytają.
"""

from __future__ import annotations

import calendar
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place import baza_ppk as baza
from eliczydlo.moduly.place import baza_umowa
from eliczydlo.moduly.place import usluga_lista
from eliczydlo.moduly.place import usluga_umowy
from eliczydlo.moduly.place.dane_ppk import (
    CofnijZdarzeniePpk,
    DaneStanuPpk,
    DaneUmowyPpk,
    DaneWplatPpk,
    DodajZdarzeniePpk,
    PokazPpk,
    RodzajZdarzeniaPpk,
    StanPpk,
    ZapisanoZdarzenie,
)
from eliczydlo.moduly.place.dane_umowa import InnyTytul, RodzajUmowy, UmowaPlacowa
from eliczydlo.moduly.place.reguly_ppk import WYBOR_STANU_PPK, WYBOR_UMOWY_PPK, WYBOR_WPLAT_PPK
from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_przed
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "ppk_zdarzenie"
_UWAGA_ZWROT = "Wpłaty pobrane w tym miesiącu zwróć uczestnikowi."


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`, a obcy błąd idzie dalej bez zmiany."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _odejmij_miesiace(dzien: date, ile: int) -> date:
    miesiace = dzien.year * 12 + (dzien.month - 1) - ile
    rok, miesiac0 = divmod(miesiace, 12)
    miesiac = miesiac0 + 1
    return date(rok, miesiac, min(dzien.day, calendar.monthrange(rok, miesiac)[1]))


def _dodaj_lata(dzien: date, lata: int) -> date:
    rok = dzien.year + lata
    return date(rok, dzien.month, min(dzien.day, calendar.monthrange(rok, dzien.month)[1]))


def _poczatek_nastepnego_miesiaca(dzien: date) -> date:
    rok = dzien.year + (dzien.month // 12)
    return date(rok, dzien.month % 12 + 1, 1)


def _koniec_miesiaca(dzien: date) -> date:
    return date(dzien.year, dzien.month, calendar.monthrange(dzien.year, dzien.month)[1])


def osoba_zatrudniona(
    rodzaj: RodzajUmowy,
    inny_tytul: InnyTytul | None,
    skladki: tuple[Skladka, ...],
    data_urodzenia: date,
    wiek_od: int,
    dzien: date,
) -> bool:
    """Osoba zatrudniona z art. 2 ust. 1 pkt 18: wiek, składki E i R oraz obowiązek z rodzaju umowy."""
    if dzien < _dodaj_lata(data_urodzenia, wiek_od):
        return False
    if Skladka.EMERYTALNE not in skladki or Skladka.RENTOWE not in skladki:
        return False
    match rodzaj:
        case RodzajUmowy.UMOWA_O_PRACE | RodzajUmowy.POWOLANIE:
            return True
        case RodzajUmowy.UMOWA_ZLECENIA:
            # Zlecenie z innym tytułem (student, zbieg z etatem) ma składki dobrowolne, więc nie jest osobą zatrudnioną.
            return inny_tytul is None
        case RodzajUmowy.UMOWA_O_DZIELO:
            return False
        case _:
            assert_never(rodzaj)


def poczatek_liczenia(start: date, dni_wczesniej: int) -> date:
    """Początek umowy cofnięty o dni zatrudnienia w firmie z poprzednich 12 miesięcy (art. 16 ust. 2)."""
    return date.fromordinal(start.toordinal() - dni_wczesniej)


def dni_zatrudnienia(start: date, okresy: tuple[Okres, ...]) -> int:
    """Dni z okresów zatrudnienia w 12 miesiącach przed początkiem umowy. Okresy innych umów tej samej osoby."""
    okno_od = _odejmij_miesiace(start, 12)
    okno_do = dzien_przed(start)
    dni = 0
    for okres in okresy:
        od = max(okres.od, okno_od)
        do = min(okres.do, okno_do)
        if od <= do:
            dni += (do - od).days + 1
    return dni


def poczatek_cyklu(wyplata: date, rok_bazowy: int, cykl: int) -> date | None:
    """Ostatni 1 kwietnia cyklu nie późniejszy niż wypłata. `None`, gdy żaden cykl jeszcze się nie zaczął."""
    if wyplata.year < rok_bazowy:
        return None
    rok = rok_bazowy + ((wyplata.year - rok_bazowy) // cykl) * cykl
    if date(rok, 4, 1) > wyplata:
        rok -= cykl
        if rok < rok_bazowy:
            return None
    return date(rok, 4, 1)


def wysokosc_na(
    zdarzenia: tuple[baza.WierszZdarzenia, ...], dzien: date, domyslna: Decimal
) -> tuple[Decimal, Decimal, Decimal]:
    """Wysokość wpłat obowiązująca w dniu: ostatnie zdarzenie wysokości, którego następny miesiąc już się zaczął."""
    wysokosci = [
        z
        for z in zdarzenia
        if z.rodzaj is RodzajZdarzeniaPpk.WYSOKOSC and _poczatek_nastepnego_miesiaca(z.dzien) <= dzien
    ]
    if not wysokosci:
        return (domyslna, Decimal("0"), Decimal("0"))
    ostatnie = wysokosci[-1]
    if ostatnie.podstawowa is None or ostatnie.dodatkowa_uczestnika is None or ostatnie.dodatkowa_pracodawcy is None:
        raise ValueError("Zdarzenie wysokości ma puste ułamki, a baza tego nie dopuszcza.")
    return (ostatnie.podstawowa, ostatnie.dodatkowa_uczestnika, ostatnie.dodatkowa_pracodawcy)


def brak_umowy_o_prowadzenie(zdarzenia: tuple[baza.WierszZdarzenia, ...], dzien: date) -> bool:
    return not any(z.rodzaj is RodzajZdarzeniaPpk.UMOWA_O_PROWADZENIE and z.dzien <= dzien for z in zdarzenia)


def odmowa_wysokosci(pole: str, wartosc: Decimal, najmniej: Decimal, najwiecej: Decimal) -> Odmowa | None:
    if najmniej <= wartosc <= najwiecej:
        return None
    return Odmowa(
        "place.ppk_wysokosc",
        f"Wpłata wynosi {wartosc_tekst(wartosc, Jednostka.ULAMEK)}, "
        f"a wolno od {wartosc_tekst(najmniej, Jednostka.ULAMEK)} do {wartosc_tekst(najwiecej, Jednostka.ULAMEK)}.",
        "Wpisz wartość z tego przedziału.",
        pole=pole,
    )


def uwagi_stanu(rezygnacja: date | None, wyplata: date) -> tuple[str, ...]:
    """Rezygnacja z miesiąca wypłaty, złożona po niej, każe zwrócić wpłaty pobrane w tym miesiącu (art. 23 ust. 4)."""
    if rezygnacja is None or rezygnacja <= wyplata:
        return ()
    if (rezygnacja.year, rezygnacja.month) != (wyplata.year, wyplata.month):
        return ()
    return (_UWAGA_ZWROT,)


def _wplacac(obliczenie: Obliczenie) -> bool:
    return obliczenie.ustalenie("wplacac").wartosc is True


def _okresy_innych_umow(k: Kontekst, umowa: UmowaPlacowa, start: date) -> tuple[Okres, ...]:
    okres = Okres(_odejmij_miesiace(start, 12), dzien_przed(start))
    okresy: list[Okres] = []
    for inna in usluga_umowy.umowy(k, okres):
        if inna.osoba_id != umowa.osoba_id or inna.id == umowa.id:
            continue
        okresy.append(Okres(inna.okno.od, date.max if inna.okno.do is None else inna.okno.do))
    return tuple(okresy)


def _skladki_na(k: Kontekst, umowa: UmowaPlacowa, dzien: date) -> tuple[Skladka, ...]:
    okna = baza_umowa.okna(k.conn, umowa.id)
    wybrane = baza_umowa.okno_na_dzien(k.conn, umowa.id, dzien) or okna[-1]
    return baza_umowa.zakres_okna(k.conn, wybrane.id)


def _najpozniejszy(zdarzenia: tuple[baza.WierszZdarzenia, ...], rodzaj: RodzajZdarzeniaPpk, dzien: date) -> date | None:
    dni = [z.dzien for z in zdarzenia if z.rodzaj is rodzaj and z.dzien <= dzien]
    return max(dni) if dni else None


def _dane_umowy(
    k: Kontekst, umowa_id: int, dzien: date, mikro_wszyscy_zrezygnowali: bool
) -> DaneUmowyPpk:
    umowa = usluga_umowy.umowa(k, umowa_id, dzien)
    osoba = rdzen_osoby.osoba(k, umowa.osoba_id)
    start = umowa.okno.od
    zdarzenia = baza.czynne(k.conn, umowa_id)
    wiek_od = int(k.przepisy.wartosc("place.ppk_wiek_od", dzien).wartosc)
    dni = dni_zatrudnienia(start, _okresy_innych_umow(k, umowa, start))
    return DaneUmowyPpk(
        poczatek_liczenia=poczatek_liczenia(start, dni),
        dzien_zatrudnienia=start,
        data_urodzenia=osoba.data_urodzenia,
        osoba_zatrudniona=osoba_zatrudniona(
            umowa.rodzaj, umowa.inny_tytul, _skladki_na(k, umowa, dzien), osoba.data_urodzenia, wiek_od, dzien
        ),
        wniosek=_najpozniejszy(zdarzenia, RodzajZdarzeniaPpk.WNIOSEK, dzien) is not None,
        rezygnacja=_najpozniejszy(zdarzenia, RodzajZdarzeniaPpk.REZYGNACJA, dzien) is not None,
        mikro_wszyscy_zrezygnowali=mikro_wszyscy_zrezygnowali,
    )


def _poczatek_cyklu_dla(k: Kontekst, wyplata: date) -> date:
    # Ponowne wpłaty obowiązują od pierwszego cyklu, czyli od roku wejścia w życie art. 23 ust. 5 i 6.
    stosowanie = k.przepisy.obowiazuje("place.ppk_ponowny_zapis", wyplata)
    cykl = int(k.przepisy.wartosc("place.ppk_cykl", wyplata).wartosc)
    poczatek = None if stosowanie.okno is None else poczatek_cyklu(wyplata, stosowanie.okno.od.year, cykl)
    if not stosowanie.obowiazuje or poczatek is None:
        raise Odmowa(
            "przepisy.brak_reguly",
            f"Nie znamy cyklu ponownych wpłat na dzień {wyplata:%d.%m.%Y}.",
            "Wybierz dzień wypłaty z okresu obowiązywania przepisów.",
        )
    return poczatek


def _dane_stanu(k: Kontekst, umowa_id: int, wyplata: date, data_urodzenia: date) -> DaneStanuPpk:
    zdarzenia = baza.czynne(k.conn, umowa_id)
    koniec = _koniec_miesiaca(wyplata)
    umowy = [z.dzien for z in zdarzenia if z.rodzaj is RodzajZdarzeniaPpk.UMOWA_O_PROWADZENIE]
    return DaneStanuPpk(
        data_urodzenia=data_urodzenia,
        umowa_od=min(umowy) if umowy else None,
        # Wpłaty ustają od miesiąca rezygnacji, więc liczy się zdarzenie z całego miesiąca wypłaty.
        rezygnacja=_najpozniejszy(zdarzenia, RodzajZdarzeniaPpk.REZYGNACJA, koniec),
        wniosek=_najpozniejszy(zdarzenia, RodzajZdarzeniaPpk.WNIOSEK, koniec),
        poczatek_cyklu=_poczatek_cyklu_dla(k, wyplata),
    )


def _wynagrodzenie_wczesniejsze(k: Kontekst, umowa_id: int, wyplata: date) -> Decimal:
    if wyplata.day == 1:
        return Decimal("0")
    pozycje = usluga_lista.pozycje_zatwierdzone(k, Okres(wyplata.replace(day=1), dzien_przed(wyplata)))
    suma = Decimal("0")
    for pozycja in pozycje:
        if pozycja.umowa_id != umowa_id:
            continue
        if pozycja.podstawa_skladek is None:
            raise Odmowa(
                "place.ppk_brak_podstawy",
                f"Lista płac nr {pozycja.lista_id} nie ma podstawy składek, a PPK liczy od niej wpłaty.",
                "Uzupełnij podstawę składek na tej liście płac, a potem powtórz.",
                pole="lista_id",
            )
        suma += pozycja.podstawa_skladek
    return suma


def ppk_stan(k: Kontekst, p: PokazPpk) -> StanPpk:
    """Stan PPK na dzień wypłaty: czy wpłacać do PPK. Niczego nie zapisuje."""
    umowa = usluga_umowy.umowa(k, p.umowa_id, p.wyplata)
    osoba = rdzen_osoby.osoba(k, umowa.osoba_id)
    dane = _dane_stanu(k, p.umowa_id, p.wyplata, osoba.data_urodzenia)
    obliczenie = policz(WYBOR_STANU_PPK, dane, cechy=k.firma.na_dzien(p.wyplata), na_dzien=p.wyplata, przepisy=k.przepisy)
    return StanPpk(obliczenie, uwagi_stanu(dane.rezygnacja, p.wyplata))


def ppk_umowa_za(k: Kontekst, umowa_id: int, dzien: date, mikro_wszyscy_zrezygnowali: bool) -> Obliczenie:
    """Czy umowa o prowadzenie PPK jest wymagana na dzień sprawdzenia, i jej terminy. Niczego nie zapisuje."""
    dane = _dane_umowy(k, umowa_id, dzien, mikro_wszyscy_zrezygnowali)
    return policz(WYBOR_UMOWY_PPK, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def ppk_wplaty_za(k: Kontekst, umowa_id: int, wyplata: date, wynagrodzenie: Decimal) -> Obliczenie | None:
    """Wpłaty PPK za wypłatę: uczestnika i pracodawcy. `None`, gdy nie ma umowy albo wpłat."""
    zdarzenia = baza.czynne(k.conn, umowa_id)
    if brak_umowy_o_prowadzenie(zdarzenia, wyplata):
        return None
    if not _wplacac(ppk_stan(k, PokazPpk(umowa_id, wyplata)).obliczenie):
        return None
    podstawowa, dodatkowa_uczestnika, dodatkowa_pracodawcy = wysokosc_na(
        zdarzenia, wyplata, k.przepisy.wartosc("place.ppk_wplata_uczestnika", wyplata).wartosc
    )
    dane = DaneWplatPpk(
        wynagrodzenie=wynagrodzenie,
        wynagrodzenie_wczesniejsze=_wynagrodzenie_wczesniejsze(k, umowa_id, wyplata),
        podstawowa=podstawowa,
        dodatkowa_uczestnika=dodatkowa_uczestnika,
        dodatkowa_pracodawcy=dodatkowa_pracodawcy,
    )
    return policz(WYBOR_WPLAT_PPK, dane, cechy=k.firma.na_dzien(wyplata), na_dzien=wyplata, przepisy=k.przepisy)


def _sprawdz_wysokosci(k: Kontekst, dzien: date, p: DodajZdarzeniePpk, domyslne: tuple[Decimal, Decimal, Decimal]) -> None:
    podstawowa = domyslne[0] if p.podstawowa is None else p.podstawowa
    dodatkowa_uczestnika = domyslne[1] if p.dodatkowa_uczestnika is None else p.dodatkowa_uczestnika
    dodatkowa_pracodawcy = domyslne[2] if p.dodatkowa_pracodawcy is None else p.dodatkowa_pracodawcy
    zero = Decimal("0")
    najmniej_podstawowa = k.przepisy.wartosc("place.ppk_wplata_uczestnika_min", dzien).wartosc
    najwiecej_podstawowa = k.przepisy.wartosc("place.ppk_wplata_uczestnika", dzien).wartosc
    najwiecej_uczestnika = k.przepisy.wartosc("place.ppk_dodatkowa_uczestnika_maks", dzien).wartosc
    najwiecej_pracodawcy = k.przepisy.wartosc("place.ppk_dodatkowa_pracodawcy_maks", dzien).wartosc
    for pole, wartosc, najmniej, najwiecej in (
        ("podstawowa", podstawowa, najmniej_podstawowa, najwiecej_podstawowa),
        ("dodatkowa_uczestnika", dodatkowa_uczestnika, zero, najwiecej_uczestnika),
        ("dodatkowa_pracodawcy", dodatkowa_pracodawcy, zero, najwiecej_pracodawcy),
    ):
        odmowa = odmowa_wysokosci(pole, wartosc, najmniej, najwiecej)
        if odmowa is not None:
            raise odmowa


def _naglowek(k: Kontekst, p: DodajZdarzeniePpk, zdarzenia: tuple[baza.WierszZdarzenia, ...]) -> dict[str, str | int | None]:
    if p.rodzaj is not RodzajZdarzeniaPpk.WYSOKOSC:
        # Ułamki należą tylko do wysokości, a pozostałe zdarzenia ich nie mają w bazie.
        return {
            "umowa_placowa_id": p.umowa_id,
            "rodzaj": p.rodzaj.value,
            "dzien": p.dzien.isoformat(),
            "podstawowa": None,
            "dodatkowa_uczestnika": None,
            "dodatkowa_pracodawcy": None,
        }
    domyslne = wysokosc_na(zdarzenia, p.dzien, k.przepisy.wartosc("place.ppk_wplata_uczestnika", p.dzien).wartosc)
    _sprawdz_wysokosci(k, p.dzien, p, domyslne)
    # Zdarzenie wysokości ma wszystkie trzy ułamki, bo baza nie przyjmuje części z nich, a brakujące bierze z obowiązującej wysokości.
    podstawowa = domyslne[0] if p.podstawowa is None else p.podstawowa
    dodatkowa_uczestnika = domyslne[1] if p.dodatkowa_uczestnika is None else p.dodatkowa_uczestnika
    dodatkowa_pracodawcy = domyslne[2] if p.dodatkowa_pracodawcy is None else p.dodatkowa_pracodawcy
    return {
        "umowa_placowa_id": p.umowa_id,
        "rodzaj": p.rodzaj.value,
        "dzien": p.dzien.isoformat(),
        "podstawowa": str(podstawowa),
        "dodatkowa_uczestnika": str(dodatkowa_uczestnika),
        "dodatkowa_pracodawcy": str(dodatkowa_pracodawcy),
    }


def ppk_zdarzenie_dodaj(k: Kontekst, p: DodajZdarzeniePpk) -> ZapisanoZdarzenie:
    usluga_umowy.umowa(k, p.umowa_id, p.dzien)
    zdarzenia = baza.czynne(k.conn, p.umowa_id)
    if p.rodzaj is not RodzajZdarzeniaPpk.UMOWA_O_PROWADZENIE and brak_umowy_o_prowadzenie(zdarzenia, p.dzien):
        # Rezygnacja przed umową jest dozwolona (art. 16 ust. 1), a wniosek i wysokość bez umowy nie.
        if p.rodzaj is not RodzajZdarzeniaPpk.REZYGNACJA:
            raise Odmowa(
                "place.ppk_bez_umowy",
                "Najpierw wpisz zawarcie umowy o prowadzenie PPK.",
                "Dodaj zdarzenie zawarcia umowy.",
                pole="rodzaj",
            )
    naglowek = _naglowek(k, p, zdarzenia)
    teraz = k.zegar.teraz()
    with _zapis(k):
        zdarzenie_id = zapis.dodaj_zapis(k.conn, _TABELA, naglowek, teraz=teraz)
        dziennik.zapisz(k, "place.ppk_zdarzenie_dodaj", _TABELA, zdarzenie_id, None, naglowek)
    return ZapisanoZdarzenie(zdarzenie_id)


def ppk_zdarzenie_cofnij(k: Kontekst, p: CofnijZdarzeniePpk) -> ZapisanoZdarzenie:
    wiersz = baza.wczytaj(k.conn, p.zdarzenie_id)
    if wiersz is None:
        raise Odmowa(
            "place.ppk_brak_zdarzenia",
            "Nie ma zdarzenia PPK o tym numerze.",
            "Wybierz zdarzenie z listy.",
            pole="zdarzenie_id",
        )
    if wiersz.cofa_id is not None or baza.ma_cofniecie(k.conn, p.zdarzenie_id):
        raise Odmowa(
            "place.ppk_cofniete",
            "To zdarzenie PPK jest już cofnięte.",
            "Dodaj zdarzenie jeszcze raz, jeśli trzeba.",
            pole="zdarzenie_id",
        )
    przed = {
        "umowa_placowa_id": wiersz.umowa_id,
        "rodzaj": wiersz.rodzaj.value,
        "dzien": wiersz.dzien.isoformat(),
    }
    teraz = k.zegar.teraz()
    with _zapis(k):
        cofniecie_id = zapis.cofnij(k.conn, _TABELA, p.zdarzenie_id, powod=p.powod, teraz=teraz)
        dziennik.zapisz(k, "place.ppk_zdarzenie_cofnij", _TABELA, cofniecie_id, przed, None, powod=p.powod)
    return ZapisanoZdarzenie(cofniecie_id)
