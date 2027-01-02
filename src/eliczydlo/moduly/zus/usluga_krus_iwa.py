"""Usługa KRUS i ZUS-IWA: odczyty kontynuacji i obowiązku, potwierdzenie odpowiedzi firmy i zobowiązania ZUS-IWA."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.place import usluga_umowy as place_umowy
from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_tytul
from eliczydlo.moduly.zus.dane_krus_iwa import (
    CofnijPotwierdzenieIwa,
    DaneIwa,
    DaneKrus,
    PotwierdzIwa,
    SprawdzIwa,
    WynikIwa,
    WynikKrus,
)
from eliczydlo.moduly.zus.reguly_iwa import (
    KOD_IWA_BEZ_PYTANIA,
    KOD_IWA_BEZ_ZGLOSZEN,
    KOD_IWA_ROK_TRWA,
    OD_IWA,
    WYBOR_IWA,
)
from eliczydlo.moduly.zus.reguly_krus import WYBOR_KRUS
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

RODZAJ_IWA = "zus.iwa_zgloszenie"
KOD_CALY_ROK = "caly_rok"
KOD_STYCZEN = "styczen"
KLUCZ_ZOBOWIAZANIA_IWA = "zus.iwa"
# Ten sam kod co w `rdzen.usluga_zapisy`, żeby cofnięcie nieistniejącej odpowiedzi zgłaszało jedną odmowę.
KOD_BRAK_WPISU = "rdzen.wpisu_nie_ma"
TEKST_TERMIN_TRWA = "Termin jeszcze trwa."


def krus_sprawdz(k: Kontekst, d: DaneKrus) -> WynikKrus:
    obliczenie = policz(WYBOR_KRUS, d, cechy=k.firma.na_dzien(d.start), na_dzien=d.start, przepisy=k.przepisy)
    termin = obliczenie.termin("zus.termin_oswiadczenia_krus")
    if termin is None:
        raise ValueError("Reguła KRUS nie zapisała terminu oświadczenia, to błąd programu.")
    # Uwagę dopisuje usługa, bo zależy od dzisiejszego dnia, a nie od dnia startu.
    uwaga = TEKST_TERMIN_TRWA if d.oswiadczenie is None and k.zegar.dzis() <= termin.dzien else ""
    return WynikKrus(
        trwa=_logika(obliczenie, "krus_trwa"),
        powod=_tekst(obliczenie, "krus_powod"),
        zaswiadczenie_do=_data(obliczenie, "zaswiadczenie_do"),
        uwaga=uwaga,
    )


def iwa_sprawdz(k: Kontekst, p: SprawdzIwa) -> WynikIwa:
    obliczenie = _obliczenie_iwa(k, p.rok)
    obowiazek = _logika(obliczenie, "obowiazek")
    termin = obliczenie.termin("zus.termin_iwa")
    return WynikIwa(
        obowiazek=obowiazek,
        do_potwierdzenia=_logika(obliczenie, "do_potwierdzenia"),
        liczba=int(obliczenie.kwota("liczba").wartosc),
        termin=termin.dzien if obowiazek and termin is not None else None,
    )


def potwierdz_iwa(k: Kontekst, p: PotwierdzIwa) -> int:
    if k.zegar.dzis() <= date(p.rok, 12, 31):
        raise Odmowa(KOD_IWA_ROK_TRWA, "Ten rok jeszcze trwa.", "Wróć po 31 grudnia.", pole="rok")
    obliczenie = _obliczenie_iwa(k, p.rok)
    # Pytanie o odpowiedź ma sens tylko przy średniej co najmniej 10, bo poniżej progu obowiązku nie ma.
    if obliczenie.kwota("liczba").wartosc < obliczenie.kwota("zus.iwa_liczba_ubezpieczonych").wartosc:
        raise Odmowa(
            KOD_IWA_BEZ_PYTANIA,
            "Za ten rok ZUS-IWA nie jest potrzebna.",
            "Nie trzeba nic wpisywać.",
            pole="rok",
        )
    okres = Okres.rok(p.rok)
    dzis = k.zegar.dzis()
    with transakcja(k.conn):
        wpis = usluga_zapisy.zapisz_oswiadczenie(
            k, RODZAJ_IWA, KOD_CALY_ROK, okres, _tak_nie(p.caly_rok), dzis, None
        )
        usluga_zapisy.zapisz_oswiadczenie(k, RODZAJ_IWA, KOD_STYCZEN, okres, _tak_nie(p.w_styczniu), dzis, None)
    return wpis


def cofnij_potwierdzenie_iwa(k: Kontekst, p: CofnijPotwierdzenieIwa) -> None:
    okres = Okres.rok(p.rok)
    wpisy = [
        wpis
        for wpis in usluga_zapisy.oswiadczenia(k, RODZAJ_IWA, okres)
        if wpis.kod in (KOD_CALY_ROK, KOD_STYCZEN) and wpis.osoba_id is None
    ]
    if not wpisy:
        raise Odmowa(
            KOD_BRAK_WPISU,
            "Nie ma czynnej odpowiedzi ZUS-IWA za ten rok.",
            "Wybierz rok, za który firma odpowiedziała.",
            pole="rok",
        )
    with transakcja(k.conn):
        for wpis in wpisy:
            usluga_zapisy.cofnij_oswiadczenie(k, wpis.id, p.powod)


def zobowiazania_iwa(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    dzis = k.zegar.dzis()
    wynik: list[Zobowiazanie] = []
    # Termin ZUS-IWA wypada 31 stycznia roku następnego, więc lata sprawdza się o jeden wstecz.
    for rok in range(okres.od.year - 1, okres.do.year):
        koniec = date(rok, 12, 31)
        # Pytanie pojawia się dopiero od 1 stycznia następnego roku. Przed OD_IWA program nie zna przepisu, więc pozycji nie ma.
        if koniec < OD_IWA or dzis <= koniec:
            continue
        termin = k.przepisy.termin("zus.termin_iwa", koniec)
        if not okres.od <= termin.dzien <= okres.do:
            continue
        try:
            obliczenie = _obliczenie_iwa(k, rok)
        except Odmowa as odmowa:
            if odmowa.kod == KOD_IWA_BEZ_ZGLOSZEN:
                continue
            raise
        if not _logika(obliczenie, "obowiazek"):
            continue
        if _logika(obliczenie, "do_potwierdzenia"):
            nazwa = "ZUS-IWA: potwierdź, czy firma była zgłoszona cały rok i w styczniu"
        else:
            nazwa = f"ZUS-IWA za {rok}"
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZOBOWIAZANIA_IWA,
                nazwa=nazwa,
                kwota=None,
                termin=termin,
                encja="rok",
                encja_id=str(rok),
            )
        )
    return tuple(wynik)


def _obliczenie_iwa(k: Kontekst, rok: int) -> Obliczenie:
    koniec = date(rok, 12, 31)
    return policz(WYBOR_IWA, _dane_iwa(k, rok), cechy=k.firma.na_dzien(koniec), na_dzien=koniec, przepisy=k.przepisy)


def _dane_iwa(k: Kontekst, rok: int) -> DaneIwa:
    return DaneIwa(
        rok=rok,
        podlegajacy=_podlegajacy(k, rok),
        zgloszony_caly_rok=_odpowiedz(k, rok, KOD_CALY_ROK),
        zgloszony_w_styczniu=_odpowiedz(k, rok, KOD_STYCZEN),
    )


def _podlegajacy(k: Kontekst, rok: int) -> tuple[int, ...]:
    wynik: list[int] = []
    for miesiac in Okres.rok(rok).miesiace():
        liczba = place_umowy.zgloszeni_miesiaca(k, miesiac).wypadkowe
        # W JDG właściciel i osoba współpracująca nie mają umowy w płacach, więc liczy się ich okna podlegania.
        if k.firma.na_dzien(miesiac.do).forma is Forma.JDG:
            liczba += sum(1 for osoba_id in _osoby_bez_umowy(k) if _wypadkowe(k, osoba_id, miesiac))
        if liczba > 0:
            wynik.append(liczba)
    return tuple(wynik)


def _osoby_bez_umowy(k: Kontekst) -> tuple[int, ...]:
    return tuple(
        osoba.id
        for osoba in usluga_osoby.osoby(k, None)
        if osoba.rola in (Rola.WLASCICIEL, Rola.OSOBA_WSPOLPRACUJACA)
    )


def _wypadkowe(k: Kontekst, osoba_id: int, miesiac: Okres) -> bool:
    return any(okno.wypadkowe for okno in usluga_tytul.podleganie(k, osoba_id, miesiac))


def _odpowiedz(k: Kontekst, rok: int, kod: str) -> bool | None:
    wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_IWA, kod, Okres.rok(rok))
    if wpis is None:
        return None
    if wpis.wartosc not in ("tak", "nie"):
        raise ValueError(f"Odpowiedź ZUS-IWA {wpis.wartosc} nie jest tak ani nie, to błąd programu.")
    return wpis.wartosc == "tak"


def _tak_nie(wartosc: bool) -> str:
    return "tak" if wartosc else "nie"


def _logika(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest prawdą ani fałszem, to błąd programu.")
    return wartosc


def _data(obliczenie: Obliczenie, klucz: str) -> date:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą, to błąd programu.")
    return wartosc


def _tekst(obliczenie: Obliczenie, klucz: str) -> str:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, str):
        raise ValueError(f"Ustalenie {klucz} nie jest tekstem, to błąd programu.")
    return wartosc
