"""Usługa PCC: zapis, wycofanie i odczyt czynności cywilnoprawnych oraz ich zobowiązania."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pcc import baza, usluga_zaplata
from eliczydlo.moduly.pcc.dane import (
    CofnijZbiorcza,
    Czynnosc,
    CzynnoscMiesiaca,
    DaneMajatku,
    DaneZbiorczej,
    DeklaracjaRodziny,
    FormaUmowy,
    ListaCzynnosci,
    PLATNIK_NOTARIUSZ,
    PLATNIK_WSPOLNICY,
    PodgladCzynnosci,
    PodgladZbiorczej,
    Pozyczkodawca,
    Rodzaj,
    RodzajZmiany,
    RodzajDostepny,
    WybierzZbiorcza,
    WycofajCzynnosc,
    WynikCzynnosci,
    WynikZbiorczej,
    ZapiszCzynnosc,
)
from eliczydlo.moduly.pcc.dane_zaplata import RODZAJ_DEKLARACJI
from eliczydlo.moduly.pcc.reguly import ZAKUP_OD_FIRMY, ZBIORCZA, wybor_dla
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.baza.obliczenie import wczytaj_obliczenie, zapisz_obliczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = (
    "pcc.wartosc_niedodatnia",
    "pcc.dzien_z_przyszlosci",
    "pcc.nieznana_czynnosc",
    "pcc.juz_wycofana",
    "pcc.brak_powodu_wycofania",
    "pcc.zbiorcza_juz_wybrana",
    "pcc.zbiorcza_nie_wybrana",
    "pcc.oplaty_ujemne",
    "pcc.czesc_zwolniona_ujemna",
    "pcc.pole_nie_dotyczy",
    "pcc.wczesniejsze_ujemne",
    "pcc.deklaracja_po_terminie",
    "pcc.deklaracja_jeszcze_w_terminie",
    "pcc.ma_zaplate",
    "pcc.zbiorcza_zlozona",
)

_TABELA = "czynnosc_cywilnoprawna"
_TABELA_ZBIORCZA = "pcc_deklaracja_zbiorcza"
_KLUCZ_PODATKU = "podatek"
_KLUCZ_PODATKU_BIORACEGO = "podatek_bioracego"
_KLUCZ_DRUGIEGO_ODCZYTANIA = "drugie_odczytanie"
_KLUCZ_TERMINU = "pcc.termin_zaplaty"
TEKST_PLATNIK_NOTARIUSZ = "pobiera notariusz"
TEKST_TERMIN_MINAL = "termin minął"
_KLUCZ_TERMINU_PO_POWOLANIU = "pcc.termin_po_powolaniu"
_KLUCZ_TERMINU_ZBIORCZEGO = "pcc.termin_zbiorczy"
_KLUCZ_SUMY_ZBIORCZEJ = "podatek_razem"
_KLUCZ_DEKLARACJI_ZWOLNIENIA = "deklaracja_dla_zwolnienia"
_GROSZ = Decimal("0.01")
# Uwaga przy czynności przeniesionej: stary program nie zapisał kwoty, więc nie ma ani kwoty, ani zera,
# a czynności nie ma na liście terminów. Ten sam tekst idzie do kolumny listy i do ostrzeżenia przeniesienia.
ZDANIE_BRAK_KWOTY_PODATKU = "Stary program nie zapisał kwoty podatku."
ZDANIE_BRAK_TERMINU = "Tej czynności nie ma na liście terminów, sprawdź zapłatę i PCC-3."
ZDANIE_PRZENIESIONEJ = f"{ZDANIE_BRAK_KWOTY_PODATKU} {ZDANIE_BRAK_TERMINU}"


def nazwa_rodzaju(rodzaj: Rodzaj) -> str:
    match rodzaj:
        case Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ:
            return "zakup od osoby prywatnej"
        case Rodzaj.POZYCZKA_ZACIAGNIETA:
            return "pożyczka zaciągnięta"
        case Rodzaj.POZYCZKA_UDZIELONA:
            return "pożyczka udzielona"
        case Rodzaj.UMOWA_SPOLKI:
            return "umowa spółki"
        case Rodzaj.ZMIANA_UMOWY_SPOLKI:
            return "zmiana umowy spółki"
        case Rodzaj.POZYCZKA_UJAWNIONA:
            return "pożyczka ujawniona w kontroli"
        case _:
            assert_never(rodzaj)


# Pola o osobie z I grupy; przy pożyczkach pokazuje je formularz, a `_sprawdz_pola_osoby` decyduje o ich wartości.
_POLA_OSOBY = frozenset(
    {"wczesniej_od_tej_osoby", "akt_notarialny", "osoba_z_art_4a", "pieniadze_na_rachunek", "deklaracja"}
)


_POLA_WSPOLNE = frozenset({"rodzaj", "dzien", "wartosc"})


def pola_pytane(
    forma_firmy: Forma, rodzaj: Rodzaj | None, forma: FormaUmowy | None, zmiana: RodzajZmiany | None
) -> frozenset[str]:
    """Pola, o które pyta formularz czynności. To jedyne miejsce, z którego bierze się zestaw pól.

    Zależy od formy firmy (spółka z o.o. i cywilna mają inne pytania przy zmianie umowy), formy umowy i rodzaju zmiany.
    Pole, którego reguła nie czyta, nie wchodzi do zestawu, więc formularz go nie pokazuje.
    """
    if rodzaj is None:
        return _POLA_WSPOLNE
    return _POLA_WSPOLNE | _pola_rodzaju(forma_firmy, rodzaj, forma, zmiana)


def pola_przyjmowane(
    forma_firmy: Forma, rodzaj: Rodzaj | None, forma: FormaUmowy | None, zmiana: RodzajZmiany | None
) -> frozenset[str]:
    """Pola, które zapis przyjmuje. Pole spoza zestawu to odmowa `pcc.pole_nie_dotyczy`.

    Opłaty reguła czyta zawsze, także gdy formularz ich nie pyta (np. spółka cywilna w formie pisemnej),
    więc zapis je przyjmuje i odmawia przy wartości dodatniej (`pcc.oplaty_bez_odliczenia`).
    """
    pytane = pola_pytane(forma_firmy, rodzaj, forma, zmiana)
    if rodzaj in (Rodzaj.UMOWA_SPOLKI, Rodzaj.ZMIANA_UMOWY_SPOLKI):
        return pytane | {"oplaty"}
    return pytane


def _pola_rodzaju(
    forma_firmy: Forma, rodzaj: Rodzaj, forma: FormaUmowy | None, zmiana: RodzajZmiany | None
) -> frozenset[str]:
    match rodzaj:
        case Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ:
            return frozenset()
        case Rodzaj.POZYCZKA_ZACIAGNIETA:
            # Od podatnika VAT pole oprocentowania decyduje, czy PCC się należy.
            return frozenset({"pozyczkodawca", "oprocentowana"}) | _POLA_OSOBY
        case Rodzaj.POZYCZKA_UDZIELONA:
            return frozenset({"oprocentowana"})
        case Rodzaj.UMOWA_SPOLKI:
            # Spółka z o.o. liczy opłaty zawsze. Cywilna pyta o nie tylko przy akcie notarialnym (w pisemnej nie odliczają się).
            if forma_firmy is Forma.SPOLKA_ZOO:
                return frozenset({"forma_umowy", "oplaty"})
            return frozenset({"forma_umowy"}) | (frozenset({"oplaty"}) if forma is FormaUmowy.AKT_NOTARIALNY else frozenset())
        case Rodzaj.ZMIANA_UMOWY_SPOLKI:
            return _pola_zmiany(forma_firmy, forma, zmiana)
        case Rodzaj.POZYCZKA_UJAWNIONA:
            # Odsetki decydują, czy pożyczka od podatnika VAT leży w VAT, a zapłacony podatek zmienia stawkę z art. 7 ust. 5 pkt 1.
            return frozenset({"pozyczkodawca", "dzien_umowy", "oprocentowana", "podatek_zaplacony"}) | _POLA_OSOBY
        case _:
            assert_never(rodzaj)


def _pola_zmiany(forma_firmy: Forma, forma: FormaUmowy | None, zmiana: RodzajZmiany | None) -> frozenset[str]:
    if forma_firmy is Forma.SPOLKA_ZOO:
        pola = {"forma_umowy", "rodzaj_zmiany", "oplaty"}
        if zmiana is RodzajZmiany.PODWYZSZENIE_KAPITALU:
            # Część zwolniona dotyczy każdego podwyższenia, a przewidziane w umowie tylko podwyższenia w formie pisemnej.
            pola.add("czesc_zwolniona")
            if forma is FormaUmowy.PISEMNA:
                pola.add("przewidziane_w_umowie")
        return frozenset(pola)
    # Spółka cywilna: przy nieodpłatnym używaniu pyta o czas i formę, bo od aktu podatek pobiera notariusz (art. 10 ust. 2).
    # O opłaty nie pyta także przy akcie, bo używanie nie zwiększa majątku spółki i nic się nie odlicza (art. 6 ust. 9 pkt 1).
    if zmiana is RodzajZmiany.UZYWANIE_NIEODPLATNE:
        return frozenset({"forma_umowy", "rodzaj_zmiany", "czas_uzywania"})
    pola = {"forma_umowy", "rodzaj_zmiany"}
    if forma is FormaUmowy.AKT_NOTARIALNY:
        pola.add("oplaty")
    return frozenset(pola)


def zapisz_czynnosc(k: Kontekst, p: ZapiszCzynnosc) -> WynikCzynnosci:
    _sprawdz_zapis(k, p)
    obliczenie = _policz(k, p)
    _sprawdz_deklaracji(k, p, obliczenie)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        obliczenie_id = zapisz_obliczenie(
            k.conn,
            obliczenie,
            rodzaj=wybor_dla(p.rodzaj).klucz,
            okres=Okres(p.dzien, p.dzien),
            teraz=teraz,
        )
        czynnosc_id = baza.dodaj(k.conn, p.dzien, p.dane(), obliczenie_id, teraz)
        dziennik.zapisz(k, "pcc.czynnosc_zapisz", _TABELA, czynnosc_id, None, p.dane())
    wiersz = baza.wczytaj(k.conn, czynnosc_id)
    if wiersz is None:
        raise ValueError(f"Czynność {czynnosc_id} zapisana w tej transakcji nie jest odczytywalna.")
    dzis = teraz.date()
    czynnosc = _czynnosc(k, wiersz, dzis)
    return WynikCzynnosci(czynnosc_id, czynnosc, _zdanie_zapisu(p.dzien, czynnosc, dzis))


def podglad_zapisz_czynnosc(k: Kontekst, p: ZapiszCzynnosc) -> PodgladCzynnosci:
    _sprawdz_zapis(k, p)
    obliczenie = _policz(k, p)
    _sprawdz_deklaracji(k, p, obliczenie)
    return PodgladCzynnosci(p.dzien, p.dane(), obliczenie)


def wycofaj_czynnosc(k: Kontekst, p: WycofajCzynnosc) -> WynikCzynnosci:
    wiersz = _sprawdz_wycofanie(k, p)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        nowy_id = baza.dodaj_cofniecie(k.conn, wiersz.id, p.powod, teraz)
        dziennik.zapisz(k, "pcc.czynnosc_wycofaj", _TABELA, nowy_id, wiersz.dane, None, powod=p.powod)
    return WynikCzynnosci(wiersz.id, _czynnosc(k, wiersz, k.zegar.dzis()), f"Wycofano czynność z {_data(wiersz.dzien)}.")


def lista_czynnosci(k: Kontekst) -> ListaCzynnosci:
    dzis = k.zegar.dzis()
    wiersze: list[Czynnosc] = []
    for czynnosc in czynnosci(k):
        rozliczenie = usluga_zaplata.rozlicz(k, czynnosc, dzis)
        wiersze.append(replace(czynnosc, zaplacono=rozliczenie.stan.zaplacono, zostalo=rozliczenie.stan.zostalo))
    return ListaCzynnosci(tuple(wiersze))


def czynnosci(k: Kontekst) -> tuple[Czynnosc, ...]:
    # Czynności bez wycofanych. Zapłat i reszty tu nie liczy, bo liczy je `usluga_zaplata`.
    dzis = k.zegar.dzis()
    return tuple(_czynnosc(k, wiersz, dzis) for wiersz in baza.lista(k.conn))


def czynnosc_po_numerze(k: Kontekst, czynnosc_id: int) -> Czynnosc | None:
    wiersz = baza.wczytaj(k.conn, czynnosc_id)
    if wiersz is None or wiersz.cofnieta:
        return None
    return _czynnosc(k, wiersz, k.zegar.dzis())


def zbiorcza_obejmuje(k: Kontekst, czynnosc: Czynnosc) -> bool:
    # Czynność leży w zbiorczej, gdy się do niej nadaje, a jej miesiąc ma czynny wybór zbiorczej.
    return _wchodzi_do_zbiorczej(czynnosc) and baza.aktywny_wybor(k.conn, _klucz_dnia(czynnosc.dzien)) is not None


def termin_zbiorczej(k: Kontekst, czynnosc: Czynnosc) -> Termin | None:
    if not zbiorcza_obejmuje(k, czynnosc):
        return None
    obliczenie = _obliczenie_zbiorczej(k, Okres.miesiac(czynnosc.dzien.year, czynnosc.dzien.month))
    if obliczenie is None:
        return None
    termin = obliczenie.termin(_KLUCZ_TERMINU_ZBIORCZEGO)
    if termin is None:
        raise ValueError("Zbiorcza deklaracja bez terminu to błąd programu.")
    return termin


def rodzaje(k: Kontekst, dzien: date) -> tuple[RodzajDostepny, ...]:
    cechy = k.firma.na_dzien(dzien)
    return tuple(RodzajDostepny(rodzaj, wybor_dla(rodzaj).dostepnosc(cechy, dzien)) for rodzaj in Rodzaj)


def wybierz_zbiorcza(k: Kontekst, p: WybierzZbiorcza) -> WynikZbiorczej:
    okres = Okres.miesiac(p.rok, p.miesiac)
    _sprawdz_niewybrana(k, _klucz_miesiaca(okres))
    obliczenie = _policz_zbiorcza(k, okres, _czynnosci_zbiorczej(k, okres))
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        wybor_id = baza.dodaj_zbiorcza(k.conn, _klucz_miesiaca(okres), teraz)
        dziennik.zapisz(k, "pcc.zbiorcza_wybierz", _TABELA_ZBIORCZA, wybor_id, None, p)
    return WynikZbiorczej(obliczenie, f"Wybrano zbiorczą deklarację za {_miesiac_tekst(okres)}.")


def podglad_wybierz_zbiorcza(k: Kontekst, p: WybierzZbiorcza) -> PodgladZbiorczej:
    okres = Okres.miesiac(p.rok, p.miesiac)
    _sprawdz_niewybrana(k, _klucz_miesiaca(okres))
    czynnosci = _czynnosci_zbiorczej(k, okres)
    return PodgladZbiorczej(czynnosci, _policz_zbiorcza(k, okres, czynnosci))


def cofnij_zbiorcza(k: Kontekst, p: CofnijZbiorcza) -> None:
    okres = Okres.miesiac(p.rok, p.miesiac)
    wybor_id = baza.aktywny_wybor(k.conn, _klucz_miesiaca(okres))
    if wybor_id is None:
        raise Odmowa(
            "pcc.zbiorcza_nie_wybrana",
            "Nie wybrano zbiorczej deklaracji.",
            "Nic nie trzeba cofać.",
            pole=None,
        )
    if usluga_zapisy.oswiadczenie(k, RODZAJ_DEKLARACJI, usluga_zaplata.kod_deklaracji_miesiaca(okres), okres) is not None:
        raise Odmowa(
            "pcc.zbiorcza_zlozona",
            "Ta deklaracja jest już oznaczona jako złożona.",
            "Najpierw cofnij to oznaczenie.",
            pole="miesiac",
        )
    if not p.powod.strip():
        raise Odmowa("pcc.brak_powodu_wycofania", "Podaj powód wycofania.", "Wpisz jedno zdanie.", pole="powod")
    # Cofnięcia nie sprawdza się regułą, bo wybór trzeba dać się cofnąć także wtedy, gdy warunek już nie jest spełniony.
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        cofniecie_id = baza.dodaj_cofniecie_zbiorcza(k.conn, wybor_id, p.powod, teraz)
        dziennik.zapisz(
            k,
            "pcc.zbiorcza_cofnij",
            _TABELA_ZBIORCZA,
            cofniecie_id,
            WybierzZbiorcza(p.rok, p.miesiac),
            None,
            powod=p.powod,
        )


def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Pozycja wchodzi do okresu według terminu, bo termin może wypaść w innym miesiącu niż czynność.
    wynik: list[Zobowiazanie] = []
    dzis = k.zegar.dzis()
    zbiorcze: set[str] = set()
    for klucz in baza.wybrane_miesiace(k.conn):
        # Zbiorcza liczy się za miesiąc czynności. Jej czynności nie pokazuje się osobno także wtedy, gdy termin leży poza okresem zapytania.
        zobowiazanie = _zobowiazanie_zbiorcze(k, _okres_klucza(klucz))
        if zobowiazanie is None:
            continue
        zbiorcze.add(klucz)
        if okres.od <= zobowiazanie.termin.dzien <= okres.do:
            wynik.append(zobowiazanie)
    for czynnosc in czynnosci(k):
        # Przeniesiona czynność i czynność bez terminu albo bez podatku nie mają pozycji.
        if czynnosc.podatek is None or czynnosc.termin is None:
            continue
        # Czynność zbiorczej deklaracji jest już w pozycji miesiąca, a pożyczka wspólnika zostaje osobno.
        if _klucz_dnia(czynnosc.dzien) in zbiorcze and _wchodzi_do_zbiorczej(czynnosc):
            continue
        if not okres.od <= czynnosc.termin.dzien <= okres.do:
            continue
        wynik.append(_pozycja_czynnosci(k, czynnosc, czynnosc.termin, czynnosc.podatek, dzis))
    return tuple(wynik)


def _pozycja_czynnosci(k: Kontekst, czynnosc: Czynnosc, termin: Termin, podatek: Decimal, dzis: date) -> Zobowiazanie:
    rozliczenie = usluga_zaplata.rozlicz(k, czynnosc, dzis)
    # Zwolnienie z warunkiem PCC-3 nie ma kwoty, bo podatek wynosi 0, a obowiązek złożenia deklaracji zostaje.
    if _deklaracja_dla_zwolnienia(czynnosc.obliczenie):
        return Zobowiazanie(
            klucz="pcc.zaplata",
            nazwa=f"PCC-3 bez zapłaty, warunek zwolnienia pożyczki od rodziny z {_data(czynnosc.dzien)}",
            kwota=None,
            termin=termin,
            encja=_TABELA,
            encja_id=str(czynnosc.id),
            zostalo=Decimal(0),
            zalatwiono=rozliczenie.stan.deklaracja,
        )
    # Podatek 0 zł po zaokrągleniu nadal daje obowiązek PCC-3 w terminie, bez kwoty do zapłaty.
    if podatek == 0:
        return Zobowiazanie(
            klucz="pcc.zaplata",
            nazwa=_nazwa_zobowiazania(czynnosc, zaplata=False),
            kwota=None,
            termin=termin,
            encja=_TABELA,
            encja_id=str(czynnosc.id),
            zostalo=Decimal(0),
            zalatwiono=rozliczenie.stan.deklaracja,
        )
    # Odmowa podziału rat zostawia pozycję bez kwoty i z powodem, zamiast przerywać całą listę zobowiązań.
    if rozliczenie.odmowa is not None:
        return Zobowiazanie(
            klucz="pcc.zaplata",
            nazwa=_nazwa_zobowiazania(czynnosc, zaplata=True),
            kwota=None,
            termin=termin,
            encja=_TABELA,
            encja_id=str(czynnosc.id),
            powod_braku_kwoty=rozliczenie.odmowa,
        )
    return Zobowiazanie(
        klucz="pcc.zaplata",
        nazwa=_nazwa_zobowiazania(czynnosc, zaplata=True),
        kwota=podatek,
        termin=termin,
        encja=_TABELA,
        encja_id=str(czynnosc.id),
        zostalo=rozliczenie.stan.zostalo,
        zalatwiono=usluga_zaplata.zalatwiono(rozliczenie),
    )


def _obliczenie_zbiorczej(k: Kontekst, okres: Okres) -> Obliczenie | None:
    try:
        return _policz_zbiorcza(k, okres, _czynnosci_zbiorczej(k, okres))
    except Odmowa as odmowa:
        # Gdy warunek przestał być spełniony, czynności wracają do osobnych pozycji z własnymi terminami.
        # Inna odmowa, np. brak cech firmy na koniec okresu, idzie dalej, bo program nie może po cichu pominąć zbiorczej.
        if odmowa.kod not in ("pcc.zbiorcza_za_malo", "pcc.zbiorcza_za_dlugo"):
            raise
        return None


def _zobowiazanie_zbiorcze(k: Kontekst, okres: Okres) -> Zobowiazanie | None:
    obliczenie = _obliczenie_zbiorczej(k, okres)
    if obliczenie is None:
        return None
    termin = obliczenie.termin(_KLUCZ_TERMINU_ZBIORCZEGO)
    if termin is None:
        raise ValueError("Zbiorcza deklaracja bez terminu to błąd programu.")
    nazwa = f"PCC zbiorcza za {_miesiac_tekst(okres)}"
    rozliczenia = tuple(
        usluga_zaplata.rozlicz(k, czynnosc, k.zegar.dzis()) for czynnosc in _czynnosci_zbiorczej(k, okres)
    )
    odmowa = next((rozliczenie.odmowa for rozliczenie in rozliczenia if rozliczenie.odmowa is not None), None)
    if odmowa is not None:
        # Bez podziału rat nie ma kwoty reszty, ale pozycja zostaje z powodem, a nie znika z listy.
        return Zobowiazanie(
            klucz="pcc.zaplata",
            nazwa=nazwa,
            kwota=None,
            termin=termin,
            encja=_TABELA_ZBIORCZA,
            encja_id=_klucz_miesiaca(okres),
            powod_braku_kwoty=odmowa,
        )
    reszty = [rozliczenie.stan.zostalo for rozliczenie in rozliczenia]
    zostalo = None if None in reszty else sum((reszta for reszta in reszty if reszta is not None), Decimal(0))
    zalatwione = [dzien for dzien in (usluga_zaplata.zalatwiono(r) for r in rozliczenia) if dzien is not None]
    # Zbiorcza jest załatwiona, gdy każda czynność ma złożenie i spłatę, więc liczy się najpóźniejszy z tych dni.
    zalatwiono = max(zalatwione) if zalatwione and len(zalatwione) == len(rozliczenia) else None
    return Zobowiazanie(
        klucz="pcc.zaplata",
        nazwa=nazwa,
        kwota=obliczenie.kwota(_KLUCZ_SUMY_ZBIORCZEJ).wartosc,
        termin=termin,
        encja=_TABELA_ZBIORCZA,
        encja_id=_klucz_miesiaca(okres),
        zostalo=zostalo,
        zalatwiono=zalatwiono,
    )


def _sprawdz_niewybrana(k: Kontekst, klucz: str) -> None:
    if baza.aktywny_wybor(k.conn, klucz) is not None:
        raise Odmowa(
            "pcc.zbiorcza_juz_wybrana",
            "Ta deklaracja jest już wybrana.",
            "Nic nie trzeba robić.",
            pole=None,
        )


def _czynnosci_zbiorczej(k: Kontekst, okres: Okres) -> tuple[Czynnosc, ...]:
    # Czynności idą w kolejności dnia i numeru, jak w liście czynności.
    wynik: list[Czynnosc] = []
    dzis = k.zegar.dzis()
    for wiersz in baza.lista(k.conn):
        if okres.od <= wiersz.dzien <= okres.do:
            czynnosc = _czynnosc(k, wiersz, dzis)
            if _wchodzi_do_zbiorczej(czynnosc):
                wynik.append(czynnosc)
    return tuple(wynik)


def _nazwa_zobowiazania(czynnosc: Czynnosc, *, zaplata: bool) -> str:
    opis = "PCC-3 i zapłata" if zaplata else "PCC-3 bez zapłaty"
    nazwa = f"{opis}: {nazwa_rodzaju(czynnosc.dane.rodzaj)} z {_data(czynnosc.dzien)}"
    if _platnik_wspolnicy(czynnosc.obliczenie):
        return f"{nazwa} (płacą wspólnicy solidarnie)"
    return nazwa


def _platnik_wspolnicy(obliczenie: Obliczenie | None) -> bool:
    return obliczenie is not None and any(
        ustalenie.klucz == "platnik" and ustalenie.wartosc == PLATNIK_WSPOLNICY
        for ustalenie in obliczenie.ustalenia
    )


def _deklaracja_dla_zwolnienia(obliczenie: Obliczenie | None) -> bool:
    return obliczenie is not None and any(
        ustalenie.klucz == _KLUCZ_DEKLARACJI_ZWOLNIENIA for ustalenie in obliczenie.ustalenia
    )


def _wchodzi_do_zbiorczej(czynnosc: Czynnosc) -> bool:
    # Wchodzi tylko czynność z terminem firmy, czyli z podatkiem do zapłaty. Pożyczka wspólnika spółki cywilnej
    # to zmiana umowy spółki, więc zostaje osobno. Zwolnienie z warunkiem PCC-3 ma własny termin, który deklaracja
    # miesięczna może przeoczyć, więc też zostaje osobno.
    if czynnosc.podatek is None or czynnosc.termin is None or _deklaracja_dla_zwolnienia(czynnosc.obliczenie):
        return False
    dane = czynnosc.dane
    if dane.rodzaj is Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ:
        return True
    return dane.rodzaj is Rodzaj.POZYCZKA_ZACIAGNIETA and dane.pozyczkodawca is not Pozyczkodawca.WSPOLNIK


def _policz_zbiorcza(k: Kontekst, okres: Okres, czynnosci: tuple[Czynnosc, ...]) -> Obliczenie:
    # Deklaracja zbiorcza jest za cały miesiąc, więc data obliczeń to ostatni dzień okresu.
    return policz_regule(
        ZBIORCZA,
        _dane_zbiorczej(czynnosci),
        cechy=k.firma.na_dzien(okres.do),
        na_dzien=okres.do,
        przepisy=k.przepisy,
    )


def _dane_zbiorczej(czynnosci: tuple[Czynnosc, ...]) -> DaneZbiorczej:
    wiersze: list[CzynnoscMiesiaca] = []
    for czynnosc in czynnosci:
        if czynnosc.podatek is None:
            # `_wchodzi_do_zbiorczej` nie przepuszcza czynności bez podatku, więc to błąd programu.
            raise ValueError(f"Czynność {czynnosc.id} bez podatku nie wchodzi do zbiorczej deklaracji.")
        wiersze.append(CzynnoscMiesiaca(czynnosc.id, czynnosc.dzien, czynnosc.podatek))
    return DaneZbiorczej(tuple(wiersze))


def _okres_klucza(klucz: str) -> Okres:
    return Okres.miesiac(int(klucz[:4]), int(klucz[5:]))


def _klucz_miesiaca(okres: Okres) -> str:
    return _klucz_dnia(okres.od)


def _klucz_dnia(dzien: date) -> str:
    return f"{dzien.year:04d}-{dzien.month:02d}"


def _miesiac_tekst(okres: Okres) -> str:
    return f"{okres.od.month:02d}.{okres.od.year}"


def podatek_od_firmy(k: Kontekst, rzeczy: Decimal, prawa: Decimal, dzien: date) -> Obliczenie:
    # Doradca liczy podatek kupującego od majątku firmy, więc nic tu nie zapisuje i dzień może być z przyszłości.
    _sprawdz_majatek(rzeczy, prawa)
    return policz_regule(
        ZAKUP_OD_FIRMY,
        DaneMajatku(rzeczy, prawa),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _sprawdz_majatek(rzeczy: Decimal, prawa: Decimal) -> None:
    for pole, kwota in (("rzeczy", rzeczy), ("prawa", prawa)):
        if kwota < 0 or kwota != kwota.quantize(_GROSZ):
            raise Odmowa(
                "pcc.wartosc_niedodatnia",
                "Wartość musi być większa od zera, z dokładnością do grosza.",
                "Popraw kwotę.",
                pole=pole,
            )
    if rzeczy == 0 and prawa == 0:
        raise Odmowa(
            "pcc.wartosc_niedodatnia",
            "Wartość musi być większa od zera, z dokładnością do grosza.",
            "Popraw kwotę.",
            pole="rzeczy",
        )


def _sprawdz_deklaracji(k: Kontekst, p: ZapiszCzynnosc, obliczenie: Obliczenie) -> None:
    # Stan PCC-3 wpływa na wynik tylko przy pożyczce od najbliższej rodziny z przelewem i bez aktu, więc tylko tam go sprawdzamy.
    if p.rodzaj is not Rodzaj.POZYCZKA_ZACIAGNIETA or p.deklaracja is None:
        return
    if p.akt_notarialny is not False or p.osoba_z_art_4a is not True or p.pieniadze_na_rachunek is not True:
        return
    termin = obliczenie.termin(_KLUCZ_TERMINU)
    if termin is None:
        return
    dzis = k.zegar.dzis()
    if p.deklaracja is DeklaracjaRodziny.DO_ZLOZENIA and dzis > termin.dzien:
        raise Odmowa(
            "pcc.deklaracja_po_terminie",
            "Termin 14 dni na PCC-3 już minął.",
            "Zaznacz, czy deklarację złożono w terminie.",
            pole="deklaracja",
        )
    if p.deklaracja is DeklaracjaRodziny.PO_TERMINIE and dzis <= termin.dzien:
        raise Odmowa(
            "pcc.deklaracja_jeszcze_w_terminie",
            "Termin na PCC-3 jeszcze trwa.",
            "Zaznacz „do złożenia” i złóż deklarację przed terminem.",
            pole="deklaracja",
        )


def _sprawdz_pola_osoby(p: ZapiszCzynnosc, forma_firmy: Forma) -> None:
    # Pola o osobie z I grupy dotyczą tylko pożyczki zaciągniętej albo ujawnionej od takiej osoby.
    # Akt notarialny dotyczy też pożyczki zaciągniętej od innej osoby albo podatnika VAT (art. 10 ust. 2),
    # a w spółce cywilnej także od wspólnika, bo od aktu płaci notariusz (art. 10 ust. 2).
    z_i_grupy = (
        p.rodzaj in (Rodzaj.POZYCZKA_ZACIAGNIETA, Rodzaj.POZYCZKA_UJAWNIONA)
        and p.pozyczkodawca is Pozyczkodawca.I_GRUPA
    )
    akt_dozwolony = z_i_grupy or (
        p.rodzaj is Rodzaj.POZYCZKA_ZACIAGNIETA
        and (
            p.pozyczkodawca in (Pozyczkodawca.INNY, Pozyczkodawca.PODATNIK_VAT)
            or (p.pozyczkodawca is Pozyczkodawca.WSPOLNIK and forma_firmy is Forma.SPOLKA_CYWILNA)
        )
    )
    for pole, wypelnione, dozwolone in (
        ("wczesniej_od_tej_osoby", p.wczesniej_od_tej_osoby is not None, z_i_grupy),
        ("akt_notarialny", p.akt_notarialny is not None, akt_dozwolony),
        ("osoba_z_art_4a", p.osoba_z_art_4a is not None, z_i_grupy),
        ("pieniadze_na_rachunek", p.pieniadze_na_rachunek is not None, z_i_grupy),
        ("deklaracja", p.deklaracja is not None, z_i_grupy),
    ):
        if wypelnione and not dozwolone:
            raise Odmowa("pcc.pole_nie_dotyczy", "To pole nie dotyczy wybranej czynności.", "Wyczyść pole.", pole=pole)
    wczesniej = p.wczesniej_od_tej_osoby
    if wczesniej is not None and (wczesniej < 0 or wczesniej != wczesniej.quantize(_GROSZ)):
        raise Odmowa(
            "pcc.wczesniejsze_ujemne",
            "Kwota wcześniejsza nie może być ujemna i ma mieć pełne grosze.",
            "Popraw kwotę.",
            pole="wczesniej_od_tej_osoby",
        )


def _sprawdz_zapis(k: Kontekst, p: ZapiszCzynnosc) -> None:
    if p.wartosc <= 0 or p.wartosc != p.wartosc.quantize(_GROSZ):
        raise Odmowa(
            "pcc.wartosc_niedodatnia",
            "Wartość musi być większa od zera, z dokładnością do grosza.",
            "Popraw kwotę.",
            pole="wartosc",
        )
    dozwolone = pola_przyjmowane(k.firma.na_dzien(p.dzien).forma, p.rodzaj, p.forma_umowy, p.rodzaj_zmiany)
    for pole, wypelnione in (
        ("pozyczkodawca", p.pozyczkodawca is not None),
        ("oprocentowana", p.oprocentowana is not None),
        ("forma_umowy", p.forma_umowy is not None),
        ("oplaty", p.oplaty is not None),
        ("rodzaj_zmiany", p.rodzaj_zmiany is not None),
        ("czas_uzywania", p.czas_uzywania is not None),
        ("czesc_zwolniona", p.czesc_zwolniona is not None),
        ("przewidziane_w_umowie", p.przewidziane_w_umowie is not None),
        ("dzien_umowy", p.dzien_umowy is not None),
        ("podatek_zaplacony", p.podatek_zaplacony is not None),
    ):
        if wypelnione and pole not in dozwolone:
            raise Odmowa("pcc.pole_nie_dotyczy", "To pole nie dotyczy wybranej czynności.", "Wyczyść pole.", pole=pole)
    _sprawdz_pola_osoby(p, k.firma.na_dzien(p.dzien).forma)
    if p.oplaty is not None and (p.oplaty < 0 or p.oplaty != p.oplaty.quantize(_GROSZ)):
        raise Odmowa(
            "pcc.oplaty_ujemne",
            "Opłaty nie mogą być ujemne i mają mieć pełne grosze.",
            "Popraw kwotę.",
            pole="oplaty",
        )
    if p.czesc_zwolniona is not None and (p.czesc_zwolniona < 0 or p.czesc_zwolniona != p.czesc_zwolniona.quantize(_GROSZ)):
        raise Odmowa(
            "pcc.czesc_zwolniona_ujemna",
            "Część zwolniona nie może być ujemna i ma mieć pełne grosze.",
            "Popraw kwotę.",
            pole="czesc_zwolniona",
        )
    if p.dzien > k.zegar.dzis():
        raise Odmowa("pcc.dzien_z_przyszlosci", "Ta data jeszcze nie nastąpiła.", "Wpisz dzień zawarcia umowy.", pole="dzien")


def _sprawdz_wycofanie(k: Kontekst, p: WycofajCzynnosc) -> baza.WierszCzynnosci:
    wiersz = baza.wczytaj(k.conn, p.czynnosc_id)
    if wiersz is None:
        raise Odmowa(
            "pcc.nieznana_czynnosc",
            "Nie ma czynności o tym numerze.",
            "Wybierz czynność z listy.",
            pole="czynnosc_id",
        )
    if wiersz.cofnieta:
        raise Odmowa("pcc.juz_wycofana", "Ta czynność jest już wycofana.", "Nic nie trzeba robić.", pole="czynnosc_id")
    if usluga_zaplata.zaplacono(k, wiersz.id, wiersz.dzien) > 0:
        raise Odmowa("pcc.ma_zaplate", "Ta czynność ma zapisaną zapłatę.", "Najpierw cofnij zapłatę.", pole="czynnosc_id")
    return wiersz


def _policz(k: Kontekst, p: ZapiszCzynnosc) -> Obliczenie:
    return policz_regule(
        wybor_dla(p.rodzaj),
        p.dane(),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def _czynnosc(k: Kontekst, wiersz: baza.WierszCzynnosci, dzis: date) -> Czynnosc:
    obliczenie = None if wiersz.obliczenie_id is None else wczytaj_obliczenie(k.conn, wiersz.obliczenie_id)
    if obliczenie is None:
        # Czynność przeniesiona ze starego programu nie ma śladu, więc nie ma podatku ani terminu.
        return Czynnosc(
            wiersz.id, wiersz.dzien, wiersz.dane, None, None, None, zdanie_o_podatku=ZDANIE_PRZENIESIONEJ
        )
    # Ujawniona pożyczka po końcu pięciu lat ma termin liczony od powołania, więc on wygrywa z terminem umowy.
    termin = obliczenie.termin(_KLUCZ_TERMINU_PO_POWOLANIU)
    if termin is None:
        termin = obliczenie.termin(_KLUCZ_TERMINU)
    return Czynnosc(
        wiersz.id,
        wiersz.dzien,
        wiersz.dane,
        obliczenie.kwota(_KLUCZ_PODATKU).wartosc,
        termin,
        obliczenie,
        termin_tekst=_termin_tekst(termin, obliczenie, dzis),
    )


def _termin_minal(termin: Termin, dzis: date) -> bool:
    # Dzień terminu jest ostatnim dniem na zapłatę, więc minął dopiero dzień po nim. Liczy się względem zegara programu.
    return termin.dzien < dzis


def _termin_tekst(termin: Termin | None, obliczenie: Obliczenie, dzis: date) -> str:
    # Termin liczy się dla płatnika będącego biorącym albo wspólnikami. Przy akcie płaci notariusz, więc terminu nie ma.
    # Program nie wie, czy podatek zapłacono, więc minięty termin tylko oznacza się, bez twierdzenia o zaległości.
    if termin is not None:
        if _termin_minal(termin, dzis):
            return f"{_data(termin.dzien)}, {TEKST_TERMIN_MINAL}"
        return _data(termin.dzien)
    if _platnik_notariusz(obliczenie):
        return TEKST_PLATNIK_NOTARIUSZ
    return ""


def _platnik_notariusz(obliczenie: Obliczenie) -> bool:
    return any(ustalenie.klucz == "platnik" and ustalenie.wartosc == PLATNIK_NOTARIUSZ for ustalenie in obliczenie.ustalenia)


def _wartosc_kwoty(obliczenie: Obliczenie, klucz: str) -> Decimal | None:
    # Reguła nie liczy każdej kwoty, np. podatku biorącego poza pożyczką spółki z o.o., więc brak klucza to None.
    return next((kwota.wartosc for kwota in obliczenie.kwoty if kwota.klucz == klucz), None)


def _opis_ustalenia(obliczenie: Obliczenie, klucz: str) -> str | None:
    return next((ustalenie.opis for ustalenie in obliczenie.ustalenia if ustalenie.klucz == klucz), None)


def _zdanie_zapisu(dzien: date, czynnosc: Czynnosc, dzis: date) -> str:
    # Zdanie wyniku zapisu idzie tak samo do strony i do wiersza poleceń. Kwota podatku jest zawsze, także 0 zł i przy notariuszu.
    obliczenie = czynnosc.obliczenie
    if czynnosc.podatek is None or obliczenie is None:
        raise ValueError(f"Czynność {czynnosc.id} zapisana bez podatku nie ma zdania zapisu.")
    zdanie = f"Zapisano czynność z {_data(dzien)}. Podatek: {kwota_tekst(czynnosc.podatek)} zł."
    # Spółka z o.o. nie płaci podatku od udzielonej pożyczki, ale biorący płaci go w kwocie z obliczenia.
    bioracego = _wartosc_kwoty(obliczenie, _KLUCZ_PODATKU_BIORACEGO)
    if bioracego is not None and bioracego > 0:
        zdanie = f"{zdanie} Podatek w kwocie {kwota_tekst(bioracego)} zł płaci biorący pożyczkę."
    if czynnosc.termin is not None:
        if _termin_minal(czynnosc.termin, dzis):
            zdanie = f"{zdanie} Termin zapłaty minął {_data(czynnosc.termin.dzien)}; program nie wie, czy podatek zapłacono."
        else:
            zdanie = f"{zdanie} Termin zapłaty: {_data(czynnosc.termin.dzien)}."
    elif czynnosc.termin_tekst == TEKST_PLATNIK_NOTARIUSZ:
        zdanie = f"{zdanie} Podatek pobiera notariusz."
    # Drugie odczytanie zmienia kwotę, więc zdanie podaje jego opis z obliczenia, a nie tekst na nowo.
    # Przy 0 zł kwota nie zależy od tego odczytania (kwota wolna albo podatek już zapłacony), a jego opis by jej przeczył.
    drugie_odczytanie = _opis_ustalenia(obliczenie, _KLUCZ_DRUGIEGO_ODCZYTANIA)
    if drugie_odczytanie is not None and czynnosc.podatek > 0:
        zdanie = f"{zdanie} {drugie_odczytanie}"
    return zdanie


def _data(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 3.11.2026.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"

