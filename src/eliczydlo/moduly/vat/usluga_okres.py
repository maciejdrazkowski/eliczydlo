"""Usługi okresu rozliczeniowego VAT: miesiąc czy kwartał, JPK, limit spółki, ostrzeżenie i zapisy kwartalne.

Odczyty niczego nie zapisują. Zapisy idą przez rdzeń zapisów, który pisze dziennik.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_dzialalnosc, usluga_firma, usluga_kurs, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, StatusRejestracji
from eliczydlo.moduly.vat import baza_okres, usluga_kasowa, usluga_limit
from eliczydlo.moduly.vat.dane import PokazLimit, RodzajMalego, SprawdzMalego, Zapisane
from eliczydlo.moduly.vat.dane_okres import (
    DaneLimituSpolki,
    DaneOkresu,
    DaneOstrzezenia,
    DanePowrotu,
    Droga,
    MiesiacZal15,
    OkresRozliczenia,
    PokazOkres,
    RodzajOkresu,
    ZapiszZal15,
    ZapiszZal15Brak,
    ZapiszZawiadomienie,
    ZapiszZdarzenie,
    ZdarzenieKwartalu,
)
from eliczydlo.moduly.vat.reguly_okres import (
    WYBOR_LIMIT_SPOLKI,
    WYBOR_OKRES,
    WYBOR_OSTRZEZENIE,
    WYBOR_POWROT,
)
from eliczydlo.moduly.vat.usluga_kasowa import RODZAJ_PRZYCHODU
from eliczydlo.silnik.firma import Cechy, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres, dzien_po
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Wybor

_RODZAJ_ZAWIADOMIENIA = "vat.zawiadomienie_kwartal"
_RODZAJ_NARUSZENIA = "vat.naruszenie_platnosci"
_RODZAJ_UTRATY = "vat.utrata_kwartalu"
_RODZAJ_ZAL15 = "vat.sprzedaz_zal15"
_RODZAJ_BEZ_ZAL15 = "vat.bez_zal15"
_KOD_ZLOZONE = "ZLOZONE"
_KOD_ZAL15 = "ZAL15"
_KOD_BEZ_ZAL15 = "BRAK"
_WARTOSC_BEZ_ZAL15 = "brak"
_ZRODLO_ZAL15 = "uzytkownik"
_RODZAJ_ZDARZENIA: dict[ZdarzenieKwartalu, str] = {
    ZdarzenieKwartalu.NARUSZENIE_PLATNOSCI: _RODZAJ_NARUSZENIA,
    ZdarzenieKwartalu.UTRATA_PRAWA: _RODZAJ_UTRATY,
}
# Kody odmowy rachunku, które znaczą brak danych, a nie złe dane.
_BRAK_DANYCH_SPOLKI = ("vat.sprzedaz_nieznana", "vat.kurs_nieznany")


def _miesiac_o(dzien: date, o: int) -> Okres:
    # Miesiąc oddalony od miesiąca `dzien` o `o` miesięcy, także przez granicę roku.
    rok, miesiac_0 = divmod(dzien.year * 12 + (dzien.month - 1) + o, 12)
    return Okres.miesiac(rok, miesiac_0 + 1)


def _kwartal_miesiaca(miesiac: Okres) -> Okres:
    return Okres.kwartal(miesiac.od.year, (miesiac.od.month - 1) // 3 + 1)


def _kwartal_przed(kwartal: Okres) -> Okres:
    poprzedni = _miesiac_o(kwartal.od, -3)
    return Okres.kwartal(poprzedni.od.year, (poprzedni.od.month - 1) // 3 + 1)


def _kwartal(rok: int, kwartal: int) -> Okres:
    if kwartal not in (1, 2, 3, 4):
        raise Odmowa("vat.kwartal_nieznany", "Nie ma takiego kwartału.", "Wpisz numer kwartału od 1 do 4.", pole="kwartal")
    return Okres.kwartal(rok, kwartal)


def _miesiac(rok: int, miesiac: int) -> Okres:
    if not 1 <= miesiac <= 12:
        raise Odmowa("vat.miesiac_nieznany", "Nie ma takiego miesiąca.", "Wpisz numer miesiąca od 1 do 12.", pole="miesiac")
    return Okres.miesiac(rok, miesiac)


def _sprawdz_dostepnosc[D](wybor: Wybor[D], cechy: Cechy, dzien: date) -> None:
    # Wybór sam mówi, czy czynność dotyczy firmy: brak wiersza z odmową idzie do użytkownika przed danymi.
    odmowa: OpisOdmowy | None = wybor.dostepnosc(cechy, dzien).odmowa
    if odmowa is not None:
        raise Odmowa(
            kod=odmowa.kod,
            komunikat=odmowa.komunikat,
            co_dalej=odmowa.co_dalej,
            pole=odmowa.pole,
            przepisy=odmowa.przepisy,
        )


def _droga(k: Kontekst, dzien: date) -> Droga | None:
    profil = usluga_firma.profil_vat_na_dzien(k, dzien)
    if profil is None or (profil.metoda_kasowa is None and profil.czestotliwosc is None):
        raise _brak_czestotliwosci()
    if profil.metoda_kasowa:
        return Droga.KASOWA
    if profil.czestotliwosc is None:
        raise _brak_czestotliwosci()
    if profil.czestotliwosc is Czestotliwosc.KWARTALNA:
        return Droga.ZAWIADOMIENIE
    return None


def _brak_czestotliwosci() -> Odmowa:
    return Odmowa(
        "vat.czestotliwosc_nieznana",
        "Nie wybrano, czy firma rozlicza VAT co miesiąc, czy co kwartał.",
        "Ustaw to w danych VAT firmy.",
        pole="kwartal",
    )


def _maly_podatnik(k: Kontekst, rok: int) -> bool | None:
    # Status bierze się z rozliczenia małego podatnika (N04-1-5). Gdy go nie da się ustalić, program nie zgaduje.
    try:
        obliczenie = usluga_kasowa.maly_podatnik(k, SprawdzMalego(rok=rok, rodzaj=RodzajMalego.SPRZEDAZ))
    except Odmowa:
        return None
    wartosc = obliczenie.ustalenie("maly_podatnik").wartosc
    return wartosc if isinstance(wartosc, bool) else None


def _dane_limitu(k: Kontekst, rok: int) -> DaneLimituSpolki:
    sprzedaz = usluga_zapisy.kwota_wpisana(k, RODZAJ_PRZYCHODU, RodzajMalego.SPRZEDAZ.name, Okres.rok(rok - 1))
    poczatek = date(rok, 1, 1)
    dzien_kursu = k.przepisy.termin("vat.maly_podatnik_dzien_kursu", poczatek, wersja_na=poczatek).dzien
    kurs: Decimal | None
    try:
        kurs = usluga_kurs.kurs_nbp_dnia(k, "EUR", dzien_kursu).kurs
    except Odmowa as odmowa:
        if odmowa.kod != "rdzen.brak_kursu":
            raise
        kurs = None
    return DaneLimituSpolki(sprzedaz_brutto=sprzedaz, kurs_euro=kurs)


def _spolka_w_limicie(k: Kontekst, rok: int) -> bool | None:
    # Limit dotyczy tylko spółki na ryczałcie od dochodów. Poza nią odpowiedź to „nie”, a brak danych to brak odpowiedzi.
    if k.firma.na_dzien(date(rok, 1, 1)).opodatkowanie is not Opodatkowanie.CIT_ESTONSKI:
        return False
    try:
        obliczenie = kwartalny_limit_spolki(k, rok)
    except Odmowa as odmowa:
        if odmowa.kod in _BRAK_DANYCH_SPOLKI:
            return None
        raise
    wartosc = obliczenie.ustalenie("w_limicie").wartosc
    return wartosc if isinstance(wartosc, bool) else None


def _rejestracja(k: Kontekst, dzien: date) -> date | None:
    # Rejestracja to początek ciągłej serii okien czynnych, która obejmuje dzień. Zmiana częstotliwości
    # zaczyna nowe okno, ale firma dalej jest czynna, więc nie jest to nowa rejestracja.
    profil = usluga_firma.profil_vat_na_dzien(k, dzien)
    if profil is None or profil.status is not StatusRejestracji.CZYNNY:
        return None
    poczatek = profil.od
    for od, status in reversed(baza_okres.okna_vat(k.conn)):
        if od >= poczatek:
            continue
        if status != "czynny":
            break
        poczatek = od
    return poczatek


def _zal15(k: Kontekst, kwartal: Okres) -> tuple[MiesiacZal15, ...]:
    # Dwanaście miesięcy sprzed kwartału i jego trzy miesiące. Miesiąc bez kwoty, ale z oświadczeniem „bez załącznika 15”, to zero.
    przed = tuple(_miesiac_o(kwartal.od, -krok) for krok in range(12, 0, -1))
    w_kwartale = tuple(_miesiac_o(kwartal.od, krok) for krok in range(3))
    wynik: list[MiesiacZal15] = []
    for miesiac in (*przed, *w_kwartale):
        netto = usluga_zapisy.kwota_wpisana(k, _RODZAJ_ZAL15, _KOD_ZAL15, miesiac)
        if netto is None and usluga_zapisy.oswiadczenie(k, _RODZAJ_BEZ_ZAL15, _KOD_BEZ_ZAL15, miesiac) is not None:
            netto = Decimal(0)
        if netto is not None:
            wynik.append(MiesiacZal15(miesiac=miesiac, netto=netto))
    return tuple(wynik)


def _zdarzenia(k: Kontekst, rodzaj: str, kwartal: Okres) -> tuple[date, ...]:
    wpisy = usluga_zapisy.oswiadczenia(k, rodzaj, Okres(date(1900, 1, 1), kwartal.do))
    return tuple(sorted(wpis.od for wpis in wpisy))


def _dane_okresu(k: Kontekst, kwartal: Okres, dzien: date) -> DaneOkresu:
    zawiadomienie = usluga_zapisy.oswiadczenie(k, _RODZAJ_ZAWIADOMIENIA, _KOD_ZLOZONE, kwartal)
    poprzedni_zlozony = usluga_zapisy.oswiadczenie(k, _RODZAJ_ZAWIADOMIENIA, _KOD_ZLOZONE, _kwartal_przed(kwartal))
    utraty = _zdarzenia(k, _RODZAJ_UTRATY, kwartal)
    return DaneOkresu(
        kwartal=kwartal,
        droga=_droga(k, dzien),
        zawiadomienie=None if zawiadomienie is None else zawiadomienie.data_oswiadczenia,
        pierwszy_kwartal=poprzedni_zlozony is None,
        maly_podatnik=_maly_podatnik(k, kwartal.od.year),
        spolka_w_limicie=_spolka_w_limicie(k, kwartal.od.year),
        rejestracja=_rejestracja(k, dzien),
        zal15=_zal15(k, kwartal),
        importy_33a=baza_okres.importy_33a(k.conn),
        naruszenia=_zdarzenia(k, _RODZAJ_NARUSZENIA, kwartal),
        utrata_prawa=utraty[-1] if utraty else None,
    )


def _cechy_okresu(k: Kontekst, kwartal: Okres) -> tuple[date, Cechy]:
    # Cechy bierze się z ostatniego dnia okresu, w którym firma była czynna w VAT, bo rozliczenie obejmuje też tę część okresu.
    # Gdy nie była czynna ani jednego dnia, zostają cechy z ostatniego dnia, więc reguła odmawia jak dla firmy zwolnionej.
    dzien = kwartal.do
    while dzien >= kwartal.od:
        try:
            cechy = k.firma.na_dzien(dzien)
        except Odmowa as odmowa:
            # Dzień bez okresu cech nie jest czynny, ale cofamy się dalej zamiast przerywać.
            if odmowa.kod != "firma.brak_cech":
                raise
        else:
            if cechy.vat is StatusVat.CZYNNY:
                return dzien, cechy
        dzien -= timedelta(days=1)
    return kwartal.do, k.firma.na_dzien(kwartal.do)


def okres_rozliczeniowy(k: Kontekst, kwartal: Okres) -> Obliczenie:
    dzien, cechy = _cechy_okresu(k, kwartal)
    _sprawdz_dostepnosc(WYBOR_OKRES, cechy, kwartal.do)
    return policz(WYBOR_OKRES, _dane_okresu(k, kwartal, dzien), cechy=cechy, na_dzien=kwartal.do, przepisy=k.przepisy)


def rodzaj_okresu(k: Kontekst, miesiac: Okres) -> RodzajOkresu:
    # Miesiąc ma okres taki jak jego kwartał: miesięczny albo kwartalny.
    wartosc = okres_rozliczeniowy(k, _kwartal_miesiaca(miesiac)).ustalenie("okres").wartosc
    return RodzajOkresu[str(wartosc)]


def jpk_miesieczny(k: Kontekst, dzien: date) -> bool:
    # Firma zwolniona nie składa JPK_V7M, więc odczyt okresu nie jest jej potrzebny.
    if k.firma.na_dzien(dzien).vat is StatusVat.ZWOLNIONY:
        return False
    return rodzaj_okresu(k, Okres.miesiac(dzien.year, dzien.month)) is RodzajOkresu.MIESIAC


def jpk_v7m_w_roku(k: Kontekst, rok: int) -> bool:
    return any(jpk_miesieczny(k, miesiac.od) for miesiac in Okres.rok(rok).miesiace())


def pierwszy_miesiac_po_utracie(k: Kontekst, miesiac: Okres) -> bool:
    kwartal = _kwartal_miesiaca(miesiac)
    termin = okres_rozliczeniowy(k, kwartal).termin("termin_pierwszego_miesiaca")
    return termin is not None and miesiac.od.month == kwartal.od.month


def byla_czynna(k: Kontekst, okres: Okres) -> Okres | None:
    # Dni przed początkiem działalności i po jej zakończeniu nie mają statusu i to nie jest błąd.
    # Dzień w działalności bez statusu zgłasza firma.brak_cech, bo to luka w danych firmy.
    poczatek = usluga_firma.poczatek_dzialalnosci(k)
    koniec = usluga_dzialalnosc.dzien_zaprzestania(k)
    od = max(okres.od, poczatek)
    do = okres.do if koniec is None else min(okres.do, koniec)
    if od > do:
        return None
    dzien = od
    while dzien <= do:
        k.firma.na_dzien(dzien)
        dzien = dzien_po(dzien)
    czynne = [czesc.okno for czesc in k.firma.podziel(Okres(od, do)) if czesc.cechy.vat is StatusVat.CZYNNY]
    if not czynne:
        return None
    return Okres(min(okno.od for okno in czynne), max(okno.do for okno in czynne if okno.do is not None))


def okres_rozliczenia(k: Kontekst, miesiac: Okres) -> OkresRozliczenia:
    kwartal = _kwartal_miesiaca(miesiac)
    # Firma niczynna w całym kwartale nie ma okresu VAT, więc jej deklaracja to zwykły miesiąc bez pytania o częstotliwość.
    if byla_czynna(k, kwartal) is None:
        return OkresRozliczenia(okres=miesiac, kwartalna=False, z_deklaracja=True, pierwszy_miesiac_po_utracie=False)
    if rodzaj_okresu(k, miesiac) is RodzajOkresu.MIESIAC:
        return OkresRozliczenia(
            okres=miesiac,
            kwartalna=False,
            z_deklaracja=True,
            pierwszy_miesiac_po_utracie=pierwszy_miesiac_po_utracie(k, miesiac),
        )
    # Kwartalną deklarację składa się w 3. miesiącu za cały kwartał, także gdy firma w nim straciła status.
    # Pole `pierwszy_miesiac_po_utracie` dotyczy tylko miesięcznych terminów, więc tu zostaje fałsz.
    return OkresRozliczenia(
        okres=kwartal,
        kwartalna=True,
        z_deklaracja=miesiac.od.month == kwartal.od.month + 2,
        pierwszy_miesiac_po_utracie=False,
    )


def kwartalny_limit_spolki(k: Kontekst, rok: int) -> Obliczenie:
    dzien = date(rok, 1, 1)
    cechy = k.firma.na_dzien(dzien)
    _sprawdz_dostepnosc(WYBOR_LIMIT_SPOLKI, cechy, dzien)
    return policz(WYBOR_LIMIT_SPOLKI, _dane_limitu(k, rok), cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)


def limit_ostrzezenie(k: Kontekst, rok: int) -> Obliczenie:
    dzien = date(rok, 12, 31)
    cechy = k.firma.na_dzien(dzien)
    _sprawdz_dostepnosc(WYBOR_OSTRZEZENIE, cechy, dzien)
    stan = usluga_limit.limit_zwolnienia(k, PokazLimit(rok=rok))
    if stan.wartosc_sprzedazy is None:
        raise Odmowa(
            "vat.sprzedaz_nieznana",
            "Nie podano sprzedaży z poprzedniego roku.",
            "Wpisz ją razem z podatkiem, także zero.",
            pole="rok",
        )
    return policz(
        WYBOR_OSTRZEZENIE,
        DaneOstrzezenia(sprzedaz=stan.wartosc_sprzedazy, limit=stan.limit),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def powrot_miesieczny(k: Kontekst, pierwszy_kwartalny: Okres, od_miesiaca: Okres) -> Obliczenie:
    cechy = k.firma.na_dzien(od_miesiaca.do)
    _sprawdz_dostepnosc(WYBOR_POWROT, cechy, od_miesiaca.do)
    return policz(
        WYBOR_POWROT,
        DanePowrotu(pierwszy_kwartalny=pierwszy_kwartalny, od_miesiaca=od_miesiaca),
        cechy=cechy,
        na_dzien=od_miesiaca.do,
        przepisy=k.przepisy,
    )


def pokaz_okres(k: Kontekst, p: PokazOkres) -> Obliczenie:
    return okres_rozliczeniowy(k, _kwartal(p.rok, p.kwartal))


def zapisz_zawiadomienie(k: Kontekst, p: ZapiszZawiadomienie) -> Zapisane:
    kwartal = _kwartal(p.rok, p.kwartal)
    zapisane = usluga_zapisy.zapisz_oswiadczenie(
        k, _RODZAJ_ZAWIADOMIENIA, _KOD_ZLOZONE, kwartal, p.dzien.isoformat(), p.dzien
    )
    return Zapisane(id=zapisane)


def zapisz_zdarzenie(k: Kontekst, p: ZapiszZdarzenie) -> Zapisane:
    zapisane = usluga_zapisy.zapisz_oswiadczenie(
        k, _RODZAJ_ZDARZENIA[p.rodzaj], _KOD_ZLOZONE, Okres(p.dzien, p.dzien), p.dzien.isoformat(), None
    )
    return Zapisane(id=zapisane)


def zapisz_zal15(k: Kontekst, p: ZapiszZal15) -> Zapisane:
    zapisane = usluga_zapisy.wpisz_kwote(
        k, _RODZAJ_ZAL15, _KOD_ZAL15, _miesiac(p.rok, p.miesiac), p.netto, _ZRODLO_ZAL15
    )
    return Zapisane(id=zapisane)


def zapisz_zal15_brak(k: Kontekst, p: ZapiszZal15Brak) -> Zapisane:
    if p.do < p.od:
        raise Odmowa("vat.zal15_zakres", "Koniec okresu jest przed jego początkiem.", "Popraw daty.", pole="do")
    zapisane = 0
    miesiac = Okres.miesiac(p.od.year, p.od.month)
    # Jedna transakcja na cały zakres: błąd w połowie nie może zostawić części oświadczeń.
    with transakcja(k.conn):
        while miesiac.od <= p.do:
            # Oświadczenie idzie miesiąc po miesiącu, bo odczyt dopasowuje dokładnie jeden miesiąc.
            zapisane = usluga_zapisy.zapisz_oswiadczenie(
                k, _RODZAJ_BEZ_ZAL15, _KOD_BEZ_ZAL15, miesiac, _WARTOSC_BEZ_ZAL15, None
            )
            miesiac = _miesiac_o(miesiac.od, 1)
    return Zapisane(id=zapisane)
