"""Usługa podatków szczególnych CIT: przerzucone dochody, zaliczka spółki nieruchomościowej, wydatek poza celem i informacja.

Każdy zapis idzie w transakcji i zostaje w dzienniku. Reguły są w `reguly_podatki_szczegolne`, SQL w `baza_podatki_szczegolne`.
Zaliczka liczy się dla każdej transakcji zbywcy z osobna, a wpłaty przydzielają się w kolejności terminów.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal

from eliczydlo.moduly.cit import baza_podatki_szczegolne as baza
from eliczydlo.moduly.cit.dane_podatki_szczegolne import (
    CofnijKosztPowiazany,
    CofnijZbycieUdzialow,
    DanePrzerzuconych,
    DaneZbyciaUdzialow,
    DodajKosztPowiazany,
    DodajZbycieUdzialow,
    OdnotujInformacjeNieruchomosciowa,
    PokazPrzerzucone,
    PokazZbycia,
    RodzajZbywcy,
    ZapiszStatusNieruchomosciowy,
    ZapiszWydatekPozaCelem,
    ZbycieZapisane,
    ZdaniePodatku,
    WynikPodatkuSzczegolnego,
)
from eliczydlo.moduly.cit.reguly_podatki_szczegolne import (
    KLUCZ_USTALENIA_TERMINU,
    KOD_INNY_RODZAJ,
    KOD_NIE_DOTYCZY,
    WYBOR_PRZERZUCONE,
    WYBOR_ZALICZKI,
    koniec_okna,
)
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy, sprawdz_podatnika
from eliczydlo.moduly.ordynacja import usluga_zaliczenie
from eliczydlo.moduly.ordynacja.dane_zaliczenie import WplataNaDlug
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen import usluga_zlozenia as rdzen_zlozenia
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajWplaty, RodzajZapisu
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

_TABELA_KOSZT = "cit_koszt_powiazany"
_TABELA_ZBYCIE = "cit_udzialy_zbycie"
_OP_KOSZT_DODAJ = "cit.koszt_powiazany_dodaj"
_OP_KOSZT_COFNIJ = "cit.koszt_powiazany_cofnij"
_OP_ZBYCIE_DODAJ = "cit.udzialy_zbycie_dodaj"
_OP_ZBYCIE_COFNIJ = "cit.udzialy_zbycie_cofnij"
_OP_POZA_CELEM = "cit.poza_celem_zapisz"
_OP_NIERUCHOMOSCIOWA = "cit.nieruchomosciowa_zapisz"
_OP_INFORMACJA = "cit.informacja_nieruchomosciowa_odnotuj"

RODZAJ_POZA_CELEM = "cit.podatek_poza_celem"
RODZAJ_NIERUCHOMOSCIOWA = "cit.nieruchomosciowa"
KOD_STATUS = "status"
RODZAJ_INFORMACJI = "cit.informacja_nieruchomosciowa"
ZRODLO_ZAPISU = "ręcznie"
KLUCZ_TERMINU_POZA_CELEM = "cit.dywidenda_poza_celem_termin"
KLUCZ_TERMINU_INFORMACJI = "cit.nieruchomosciowa_termin_informacji"
KLUCZ_OKNA = "cit.nieruchomosciowa_okno"
KLUCZ_ZOBOWIAZANIA_ZALICZKI = "cit.zaliczka_nieruchomosciowa"
KLUCZ_ZOBOWIAZANIA_POZA_CELEM = "cit.podatek_poza_celem"
KLUCZ_ZOBOWIAZANIA_INFORMACJI = "cit.informacja_nieruchomosciowa"
KOD_NIEZNANY = "cit.podatki_szczegolne_nieznany"
KOD_BEZ_POWODU = "cit.podatki_szczegolne_bez_powodu"
KODY_ODMOW: tuple[str, ...] = (KOD_NIEZNANY, KOD_BEZ_POWODU)


@dataclass(frozen=True, slots=True)
class _Zaliczka:
    zbycie_id: int
    zbywca: str
    rodzaj_zbywcy: RodzajZbywcy
    zbywca_zagraniczny: bool
    dzien: date
    termin: Termin | None
    podatek: Decimal | None
    odmowa: OpisOdmowy | None


def dodaj_koszt_powiazany(k: Kontekst, p: DodajKosztPowiazany) -> WynikPodatkuSzczegolnego:
    o = p.odbiorca
    naglowek: dict[str, int | str | None] = {
        "rok_od": p.rok.od.isoformat(),
        "rok_do": p.rok.do.isoformat(),
        "nazwa": o.nazwa.strip(),
        "koszty_gr": na_grosze(o.koszty),
        "stawka_zagraniczna": str(o.stawka_zagraniczna),
        "zwolniony": int(o.zwolniony),
        "udzial_przychodow_od_podatnika": None if o.udzial_przychodow_od_podatnika is None else str(o.udzial_przychodow_od_podatnika),
        "udzial_przekazany": str(o.udzial_przekazany),
        "dzialalnosc_w_ue": int(o.dzialalnosc_w_ue),
        "raj_lub_bez_wymiany": int(o.raj_lub_bez_wymiany),
        "podatek_u_zrodla_gr": na_grosze(p.podatek_u_zrodla),
    }
    with transakcja(k.conn):
        koszt_id = baza.dodaj_koszt(k.conn, naglowek, k.zegar.teraz())
        dziennik.zapisz(k, _OP_KOSZT_DODAJ, _TABELA_KOSZT, koszt_id, None, p)
    return WynikPodatkuSzczegolnego(koszt_id, f"Dodano koszt na rzecz {o.nazwa.strip()}: {kwota_tekst(o.koszty)} zł.")


def cofnij_koszt_powiazany(k: Kontekst, p: CofnijKosztPowiazany) -> WynikPodatkuSzczegolnego:
    if not baza.koszt_czynny(k.conn, p.koszt_id):
        raise Odmowa(
            kod=KOD_NIEZNANY,
            komunikat="Nie ma czynnego kosztu o tym numerze.",
            co_dalej="Wybierz koszt z listy.",
            pole="koszt_id",
        )
    powod = p.powod.strip()
    if not powod:
        raise Odmowa(
            kod=KOD_BEZ_POWODU,
            komunikat="Cofnięcie musi mieć powód.",
            co_dalej="Napisz, dlaczego cofasz koszt.",
            pole="powod",
        )
    with transakcja(k.conn):
        cofniecie_id = baza.cofnij_koszt(k.conn, p.koszt_id, powod, k.zegar.teraz())
        dziennik.zapisz(k, _OP_KOSZT_COFNIJ, _TABELA_KOSZT, cofniecie_id, None, p)
    return WynikPodatkuSzczegolnego(cofniecie_id, "Cofnięto koszt na rzecz podmiotu powiązanego.")


def dodaj_zbycie_udzialow(k: Kontekst, p: DodajZbycieUdzialow) -> WynikPodatkuSzczegolnego:
    t = p.transakcja
    zbywca = p.zbywca.strip()
    # Zaliczka zbywcy liczy się z jednego przepisu, więc transakcje jednego zbywcy nie mogą mieszać rodzajów.
    if any(z.zbywca == zbywca and z.rodzaj_zbywcy is not p.rodzaj_zbywcy for z in baza.czynne_zbycia(k.conn)):
        raise Odmowa(
            kod=KOD_INNY_RODZAJ,
            komunikat="Ten zbywca ma już transakcje innego rodzaju: podmiot albo osoba fizyczna.",
            co_dalej="Zapisz transakcje tego zbywcy z jego rodzajem.",
            pole="rodzaj_zbywcy",
        )
    naglowek: dict[str, int | str | None] = {
        "zbywca": zbywca,
        "rodzaj_zbywcy": p.rodzaj_zbywcy.value,
        "zbywca_zagraniczny": int(p.zbywca_zagraniczny),
        "dzien": t.dzien.isoformat(),
        "udzial": str(t.udzial),
        "dochod_gr": None if t.dochod is None else na_grosze(t.dochod),
        "wartosc_rynkowa_gr": None if t.wartosc_rynkowa is None else na_grosze(t.wartosc_rynkowa),
    }
    with transakcja(k.conn):
        zbycie_id = baza.dodaj_zbycie(k.conn, naglowek, k.zegar.teraz())
        dziennik.zapisz(k, _OP_ZBYCIE_DODAJ, _TABELA_ZBYCIE, zbycie_id, None, p)
    wynik = next((z for z in _zaliczki(k) if z.zbycie_id == zbycie_id), None)
    if wynik is None:
        raise ValueError("Właśnie dopisana transakcja nie jest czynna. To błąd programu.")
    return WynikPodatkuSzczegolnego(zbycie_id, _zdanie_zaliczki(wynik))


def cofnij_zbycie_udzialow(k: Kontekst, p: CofnijZbycieUdzialow) -> WynikPodatkuSzczegolnego:
    if not baza.zbycie_czynne(k.conn, p.zbycie_id):
        raise Odmowa(
            kod=KOD_NIEZNANY,
            komunikat="Nie ma czynnej transakcji o tym numerze.",
            co_dalej="Wybierz transakcję z listy.",
            pole="zbycie_id",
        )
    powod = p.powod.strip()
    if not powod:
        raise Odmowa(
            kod=KOD_BEZ_POWODU,
            komunikat="Cofnięcie musi mieć powód.",
            co_dalej="Napisz, dlaczego cofasz transakcję.",
            pole="powod",
        )
    with transakcja(k.conn):
        cofniecie_id = baza.cofnij_zbycie(k.conn, p.zbycie_id, powod, k.zegar.teraz())
        dziennik.zapisz(k, _OP_ZBYCIE_COFNIJ, _TABELA_ZBYCIE, cofniecie_id, None, p)
    return WynikPodatkuSzczegolnego(cofniecie_id, "Cofnięto transakcję zbycia udziałów.")


def pokaz_zbycia(k: Kontekst, p: PokazZbycia) -> ZdaniePodatku:
    zdania = tuple(_zdanie_zaliczki(z) for z in _zaliczki(k))
    return ZdaniePodatku("\n".join(zdania) if zdania else "Nie ma czynnych transakcji zbycia udziałów.")


def zapisz_wydatek_poza_celem(k: Kontekst, p: ZapiszWydatekPozaCelem) -> WynikPodatkuSzczegolnego:
    opis = p.opis.strip()
    with transakcja(k.conn):
        wpis_id = rdzen_zapisy.wpisz_kwote(
            k, RODZAJ_POZA_CELEM, opis, Okres(p.dzien_wydatku, p.dzien_wydatku), p.podatek, ZRODLO_ZAPISU,
        )
        dziennik.zapisz(k, _OP_POZA_CELEM, RODZAJ_POZA_CELEM, wpis_id, None, p)
    termin = k.przepisy.termin(KLUCZ_TERMINU_POZA_CELEM, p.dzien_wydatku)
    return WynikPodatkuSzczegolnego(
        wpis_id, f"Zapisano wydatek poza celem, podatek {kwota_tekst(p.podatek)} zł, termin {termin.dzien:%d.%m.%Y}.",
    )


def zapisz_status_nieruchomosciowy(k: Kontekst, p: ZapiszStatusNieruchomosciowy) -> WynikPodatkuSzczegolnego:
    wartosc = "tak" if p.spolka_nieruchomosciowa else "nie"
    with transakcja(k.conn):
        wpis_id = rdzen_zapisy.zapisz_oswiadczenie(
            k, RODZAJ_NIERUCHOMOSCIOWA, KOD_STATUS, p.rok, wartosc, k.zegar.dzis(),
        )
        dziennik.zapisz(k, _OP_NIERUCHOMOSCIOWA, RODZAJ_NIERUCHOMOSCIOWA, wpis_id, None, p)
    return WynikPodatkuSzczegolnego(
        wpis_id, f"Zapisano: spółka nieruchomościowa w roku {p.rok.do.year}: {wartosc}.",
    )


def spolka_nieruchomosciowa(k: Kontekst, rok: Okres) -> bool | None:
    """Czy spółka jest nieruchomościowa w roku. `None`, gdy firma nie odpowiedziała."""
    wpis = rdzen_zapisy.oswiadczenie(k, RODZAJ_NIERUCHOMOSCIOWA, KOD_STATUS, rok)
    if wpis is None:
        return None
    return wpis.wartosc == "tak"


def odnotuj_informacje_nieruchomosciowa(k: Kontekst, p: OdnotujInformacjeNieruchomosciowa) -> WynikPodatkuSzczegolnego:
    with transakcja(k.conn):
        zlozenie_id = rdzen_zlozenia.zapisz_zlozenie(
            k,
            NoweZlozenie(
                kanal=KanalZlozenia.URZAD,
                rodzaj=RODZAJ_INFORMACJI,
                okres=str(p.rok),
                zlozono=datetime.combine(p.dzien, time(0, 0), tzinfo=WARSZAWA),
                status=StatusZlozenia.WYSLANE,
                zrodlo=ZrodloZlozenia.RECZNIE,
                identyfikator=p.numer,
            ),
        )
        dziennik.zapisz(k, _OP_INFORMACJA, RODZAJ_INFORMACJI, zlozenie_id, None, p)
    return WynikPodatkuSzczegolnego(zlozenie_id, f"Odnotowano złożenie informacji o spółce nieruchomościowej za {p.rok}.")


def podatek_przerzucony_roku(k: Kontekst, rok: Okres, koszty_podatkowe_ogolem: Decimal) -> Obliczenie:
    """Podatek od przerzuconych dochodów za rok. Kwotę kosztów ogółem podaje wołający, bo nie ma jej w tej paczce."""
    sprawdz_podatnika(k, rok)
    koszty = baza.czynne_koszty(k.conn, rok)
    dane = DanePrzerzuconych(
        odbiorcy=tuple(kp.odbiorca for kp in koszty),
        koszty_podatkowe_ogolem=koszty_podatkowe_ogolem,
        podatek_u_zrodla=sum((kp.podatek_u_zrodla for kp in koszty), Decimal(0)),
        rok_od=rok.od,
    )
    return policz(WYBOR_PRZERZUCONE, dane, cechy=k.firma.na_dzien(rok.do), na_dzien=rok.do, przepisy=k.przepisy)


def przerzucone(k: Kontekst, p: PokazPrzerzucone) -> ZdaniePodatku:
    rok = rok_podatkowy(k, p.dzien)
    obliczenie = podatek_przerzucony_roku(k, rok, p.koszty_podatkowe_ogolem)
    return ZdaniePodatku(f"Podatek od przerzuconych dochodów za rok {rok.do.year}: {kwota_tekst(obliczenie.kwota('podatek').wartosc)} zł.")


def zobowiazania_szczegolne(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Zaliczki, podatki od wydatków poza celem i informacje z terminem w okresie. Kwoty i zalatwiono idą z wpłat."""
    return (*_zobowiazania_zaliczek(k, okres), *_zobowiazania_poza_celem(k, okres), *_zobowiazania_informacji(k, okres))


def _zaliczki(k: Kontekst) -> tuple[_Zaliczka, ...]:
    grupy: dict[str, list[ZbycieZapisane]] = {}
    for zbycie in baza.czynne_zbycia(k.conn):
        grupy.setdefault(zbycie.zbywca, []).append(zbycie)
    wynik: list[_Zaliczka] = []
    for grupa in grupy.values():
        for i in range(len(grupa)):
            wynik.append(_zaliczka(k, grupa, i))
    return tuple(wynik)


def _koniec_okna(k: Kontekst, pierwsza: date) -> date:
    # Okno czyta się na dzień pierwszej transakcji, bo to ona je otwiera (czytaj_na = dzien_zdarzenia).
    return koniec_okna(pierwsza, int(k.przepisy.wartosc(KLUCZ_OKNA, pierwsza).wartosc))


def _zaliczka(k: Kontekst, grupa: list[ZbycieZapisane], i: int) -> _Zaliczka:
    oceniana = grupa[i]
    dzien = oceniana.transakcja.dzien
    # Pierwsza transakcja okna to najstarsza, której okno obejmuje ocenianą. Poprzednie mają już swoją zaliczkę.
    pierwsza = next(j for j in range(i + 1) if dzien <= _koniec_okna(k, grupa[j].transakcja.dzien))
    dane = DaneZbyciaUdzialow(
        rodzaj_zbywcy=oceniana.rodzaj_zbywcy,
        zbywca_zagraniczny=oceniana.zbywca_zagraniczny,
        transakcje=tuple(z.transakcja for z in grupa[pierwsza : i + 1]),
    )
    try:
        obliczenie = policz(
            WYBOR_ZALICZKI, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy,
        )
    except Odmowa as blad:
        return _Zaliczka(
            oceniana.id, oceniana.zbywca, oceniana.rodzaj_zbywcy, oceniana.zbywca_zagraniczny, dzien, None, None, blad.opis(),
        )
    return _Zaliczka(
        oceniana.id,
        oceniana.zbywca,
        oceniana.rodzaj_zbywcy,
        oceniana.zbywca_zagraniczny,
        dzien,
        obliczenie.termin(KLUCZ_USTALENIA_TERMINU),
        obliczenie.kwota("podatek").wartosc,
        None,
    )


# Zbywca przekazuje kwotę przed terminem, więc spółka musi mu potwierdzić wpłatę po jej dokonaniu.
_UWAGA_OSOBY_FIZYCZNEJ = (
    "Zbywca przekazuje spółce kwotę zaliczki przed terminem, a spółka po wpłacie wysyła mu informację "
    "o wpłaconej zaliczce (art. 41 ust. 4i ustawy o PIT)."
)


def _zdanie_zaliczki(z: _Zaliczka) -> str:
    if z.podatek is not None and z.termin is not None:
        zdanie = f"Zaliczka {kwota_tekst(z.podatek)} zł, termin {z.termin.dzien:%d.%m.%Y}."
        if z.rodzaj_zbywcy is RodzajZbywcy.OSOBA_FIZYCZNA:
            return f"{zdanie} {_UWAGA_OSOBY_FIZYCZNEJ}"
        return zdanie
    if z.odmowa is not None and z.odmowa.kod == KOD_NIE_DOTYCZY:
        return "Progu nie osiągnięto albo zbywca krajowy: spółka nie pobiera zaliczki od tej transakcji."
    if z.odmowa is not None:
        return z.odmowa.komunikat
    raise ValueError("Zaliczka bez kwoty i bez odmowy to błąd programu.")


def _zobowiazania_zaliczek(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    dzis = k.zegar.dzis()
    pozycje = [
        z for z in _zaliczki(k)
        if z.podatek is not None and z.termin is not None and okres.od <= z.termin.dzien <= okres.do
    ]
    pozycje.sort(key=lambda z: (z.termin.dzien if z.termin is not None else date.min, z.zbycie_id))
    lata = {z.termin.dzien.year for z in pozycje if z.termin is not None}
    przydzial = _przydziel(
        _wplaty(k, RodzajWplaty.CIT_NIERUCHOMOSCIOWA, lata),
        tuple(z.podatek or Decimal(0) for z in pozycje),
    )
    wynik: list[Zobowiazanie] = []
    for z, wplaty_zaliczki in zip(pozycje, przydzial, strict=True):
        if z.podatek is None or z.termin is None:
            continue
        zostalo = usluga_zaliczenie.stan_dlugu(k, z.podatek, z.termin.dzien, wplaty_zaliczki, dzis).pozostalo
        zalatwiono = _dzien_pelnej_wplaty(z.podatek, wplaty_zaliczki) if zostalo == 0 else None
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZOBOWIAZANIA_ZALICZKI,
                nazwa=f"Zaliczka spółki nieruchomościowej od zbycia udziałów przez {z.zbywca}",
                kwota=z.podatek,
                termin=z.termin,
                encja="zbycie_udzialow",
                encja_id=str(z.zbycie_id),
                zostalo=zostalo,
                zalatwiono=zalatwiono,
            ),
        )
    return tuple(wynik)


def _zobowiazania_poza_celem(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Termin wypada dwudziestego dnia następnego miesiąca, więc wydatki z poprzedniego miesiąca też wchodzą w okres.
    poczatek = _poczatek_poprzedniego_miesiaca(okres.od)
    wpisy = rdzen_zapisy.kwoty_wpisane(k, RODZAJ_POZA_CELEM, Okres(poczatek, okres.do))
    pozycje: list[tuple[int, str, Decimal, Termin]] = []
    for wpis in wpisy:
        termin = k.przepisy.termin(KLUCZ_TERMINU_POZA_CELEM, wpis.okres.od)
        if okres.od <= termin.dzien <= okres.do:
            pozycje.append((wpis.id, wpis.kod, wpis.kwota, termin))
    dzis = k.zegar.dzis()
    lata = {termin.dzien.year for _, _, _, termin in pozycje}
    przydzial = _przydziel(
        _wplaty(k, RodzajWplaty.CIT_POZA_CELEM, lata),
        tuple(kwota for _, _, kwota, _ in pozycje),
    )
    wynik: list[Zobowiazanie] = []
    for (wpis_id, opis, kwota, termin), wplaty_wpisu in zip(pozycje, przydzial, strict=True):
        zostalo = usluga_zaliczenie.stan_dlugu(k, kwota, termin.dzien, wplaty_wpisu, dzis).pozostalo
        zalatwiono = _dzien_pelnej_wplaty(kwota, wplaty_wpisu) if zostalo == 0 else None
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZOBOWIAZANIA_POZA_CELEM,
                nazwa=f"Podatek od wydatku poza celem: {opis}",
                kwota=kwota,
                termin=termin,
                encja="wydatek_poza_celem",
                encja_id=str(wpis_id),
                zostalo=zostalo,
                zalatwiono=zalatwiono,
            ),
        )
    return tuple(wynik)


def _zobowiazania_informacji(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Informacja za rok składa się do końca trzeciego miesiąca po roku, więc sprawdza się lata o jeden wstecz.
    wynik: list[Zobowiazanie] = []
    for rok in sorted({okres.od.year - 1, okres.do.year - 1}):
        if spolka_nieruchomosciowa(k, Okres.rok(rok)) is not True:
            continue
        termin = k.przepisy.termin(KLUCZ_TERMINU_INFORMACJI, date(rok, 12, 31))
        if not okres.od <= termin.dzien <= okres.do:
            continue
        zlozono = _zlozono_informacje(k, rok)
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZOBOWIAZANIA_INFORMACJI,
                nazwa=f"Informacja o spółce nieruchomościowej za {rok}",
                kwota=None,
                termin=termin,
                encja="rok",
                encja_id=f"{rok:04d}",
                zalatwiono=zlozono,
            ),
        )
    return tuple(wynik)


def _zlozono_informacje(k: Kontekst, rok: int) -> date | None:
    zlozone = tuple(
        z
        for z in rdzen_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJ_INFORMACJI, str(rok))
        if z.status is not StatusZlozenia.ODRZUCONE
    )
    return min((z.zlozono.date() for z in zlozone), default=None)


def _wplaty(k: Kontekst, rodzaj: RodzajWplaty, lata: set[int]) -> tuple[WplataNaDlug, ...]:
    # Storno i stornowana wpłata się znoszą, tak jak przy podatku wpłacanym poza rachunkiem.
    wplaty: list[WplataNaDlug] = []
    for rok in sorted(lata):
        wiersze = rdzen_zapisy.wplaty(k, rodzaj, rok)
        stornujace = {w.koryguje_id for w in wiersze if w.rodzaj_zapisu is RodzajZapisu.STORNO}
        wplaty.extend(
            WplataNaDlug(dzien=w.data, kwota=w.kwota)
            for w in wiersze
            if w.rodzaj_zapisu is not RodzajZapisu.STORNO and w.id not in stornujace
        )
    return tuple(wplaty)


def _przydziel(wplaty: tuple[WplataNaDlug, ...], potrzeby: tuple[Decimal, ...]) -> tuple[tuple[WplataNaDlug, ...], ...]:
    """Wpłaty w kolejności dnia i numeru idą do pozycji w kolejności podanej, każdej najwyżej do jej kwoty."""
    pozostalo = [w.kwota for w in wplaty]
    kolejnosc = sorted(range(len(wplaty)), key=lambda i: (wplaty[i].dzien, i))
    przydzial: list[tuple[WplataNaDlug, ...]] = []
    for potrzeba in potrzeby:
        czesci: list[WplataNaDlug] = []
        for i in kolejnosc:
            if potrzeba <= 0:
                break
            if pozostalo[i] <= 0:
                continue
            wziete = min(pozostalo[i], potrzeba)
            czesci.append(WplataNaDlug(dzien=wplaty[i].dzien, kwota=wziete))
            pozostalo[i] -= wziete
            potrzeba -= wziete
        przydzial.append(tuple(czesci))
    return tuple(przydzial)


def _dzien_pelnej_wplaty(kwota: Decimal, wplaty: tuple[WplataNaDlug, ...]) -> date:
    suma = Decimal(0)
    for wplata in sorted(wplaty, key=lambda w: w.dzien):
        suma += wplata.kwota
        if suma >= kwota:
            return wplata.dzien
    raise ValueError("Zostało zero, a wpłat nie starcza na kwotę. To błąd programu.")


def _poczatek_poprzedniego_miesiaca(dzien: date) -> date:
    if dzien.month == 1:
        return date(dzien.year - 1, 12, 1)
    return date(dzien.year, dzien.month - 1, 1)
