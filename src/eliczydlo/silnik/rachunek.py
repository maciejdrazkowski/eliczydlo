"""Rachunek: działania reguły. Każde działanie zapisuje kwotę albo ustalenie w śladzie, a klucze się nie powtarzają."""

from __future__ import annotations

import calendar
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum, auto
from typing import TYPE_CHECKING, Protocol, assert_never

from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie, wartosc_tekst
from eliczydlo.silnik.kwoty import zaokraglij as zaokraglij_wartosc
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Podstawa, Przepisy, Tabela, Termin
from eliczydlo.silnik.slad import Kwota, Obliczenie, Odcinek, Ustalenie, WierszSladu

if TYPE_CHECKING:
    from eliczydlo.silnik.wybor import Wybor

type P = tuple[Podstawa, ...]

# Mnożniki to liczby i miary. Złote przez złote nie tworzą kwoty w tej samej jednostce.
_MNOZNIKI = frozenset(
    (Jednostka.ULAMEK, Jednostka.DNI, Jednostka.MIESIACE, Jednostka.LATA, Jednostka.GODZINY, Jednostka.SZTUKI,
     Jednostka.METRY_KWADRATOWE, Jednostka.KILOMETRY, Jednostka.KILOGRAMY, Jednostka.LITRY, Jednostka.LICZBA)
)


class Relacja(Enum):
    MNIEJSZE = auto()
    NIE_WIEKSZE = auto()
    ROWNE = auto()
    NIE_MNIEJSZE = auto()
    WIEKSZE = auto()


class Liczenie(Protocol):
    """Funkcja liczenia z `silnik.licz`. Rachunek dostaje ją w konstruktorze, żeby nie importować `licz`."""

    def __call__[D](
        self, wybor: Wybor[D], dane: D, *, cechy: Cechy, na_dzien: date, przepisy: Przepisy
    ) -> Obliczenie: ...


class Rachunek:
    """Liczenie jednej reguły. Kwoty i ustalenia trafiają do śladu w kolejności powstania."""

    def __init__(self, cechy: Cechy, dzien: date, przepisy: Przepisy, regula: str, policz: Liczenie) -> None:
        self.cechy = cechy
        self.dzien = dzien
        self._przepisy = przepisy
        self._regula = regula
        self._policz = policz
        self._kwoty: list[Kwota] = []
        self._ustalenia: list[Ustalenie] = []
        self._klucze_kwot: set[str] = set()
        self._klucze_ustalen: set[str] = set()

    @property
    def kwoty(self) -> tuple[Kwota, ...]:
        return tuple(self._kwoty)

    @property
    def ustalenia(self) -> tuple[Ustalenie, ...]:
        return tuple(self._ustalenia)

    def dana(self, klucz: str, nazwa: str, wartosc: Decimal, jednostka: Jednostka) -> Kwota:
        return self._kwota(klucz, nazwa, wartosc, jednostka, wartosc_tekst(wartosc, jednostka))

    def przepis(self, klucz: str, dzien: date | None = None, *, jako: str = "") -> Kwota:
        odczyt = self._przepisy.wartosc(klucz, self._dzien_albo(dzien))
        wzor = f"z przepisu, obowiązuje od {_data(odczyt.okno.od)}"
        kl = jako or klucz
        return self._kwota(kl, odczyt.nazwa, odczyt.wartosc, odczyt.jednostka, wzor, przepisy=odczyt.podstawy)

    # Ustalenie trafia do śladu także przy „nie obowiązuje”, żeby wyjaśnienie pokazało, że przepis został sprawdzony.
    def obowiazuje(self, klucz: str, dzien: date | None = None, *, jako: str = "") -> bool:
        stosowanie = self._przepisy.obowiazuje(klucz, self._dzien_albo(dzien))
        opis = "Przepis obowiązuje." if stosowanie.obowiazuje else "Przepis nie obowiązuje."
        self._ustalenie(jako or klucz, stosowanie.nazwa, stosowanie.obowiazuje, opis, stosowanie.podstawy)
        return stosowanie.obowiazuje

    def termin(self, klucz: str, zdarzenie: date, *, jako: str = "", wersja_na: date | None = None) -> Termin:
        termin = self._przepisy.termin(klucz, zdarzenie, wersja_na)
        kl = jako or klucz
        # Najwcześniejszy dzień nie ma pola w ustaleniu, więc idzie do `dni`. `Obliczenie.termin` czyta go stamtąd.
        dni: tuple[date, ...] = () if termin.najwczesniej is None else (termin.najwczesniej,)
        self._ustalenie(kl, termin.nazwa, termin.dzien, "Dzień po przesunięciu.", termin.podstawy, dni=dni)
        self._ustalenie(
            f"{kl}.ustawowy", f"{termin.nazwa}, dzień ustawowy", termin.dzien_ustawowy, "Dzień ustawowy.",
            termin.podstawy,
        )
        return replace(termin, klucz=kl)

    def odcinki(self, klucz: str, okres: Okres, *, jako: str = "") -> tuple[Odcinek, ...]:
        # Każda wersja wartości przycięta do okresu to odcinek. Klucz niesie pierwszy dzień odcinka.
        wynik: list[Odcinek] = []
        for wersja in self._przepisy.wartosci(klucz, okres):
            czesc = okres.przytnij(wersja.okno)
            if czesc is None:
                raise ValueError(f"Wersja {klucz} nie wchodzi w okres {okres.od} do {okres.do}.")
            wzor = f"z przepisu, obowiązuje od {_data(wersja.okno.od)}"
            kwota = self._kwota(
                f"{jako or klucz}@{czesc.od.isoformat()}", wersja.nazwa, wersja.wartosc, wersja.jednostka,
                wzor, przepisy=wersja.podstawy,
            )
            wynik.append(Odcinek(czesc, kwota))
        return tuple(wynik)

    def tabela(self, klucz: str, dzien: date | None = None) -> Tabela:
        return self._przepisy.tabela(klucz, self._dzien_albo(dzien))

    def wiersz_tabeli(
        self, klucz: str, *, kwota: Kwota | None = None, kod: str | None = None, dzien: date | None = None,
        jako: str = "",
    ) -> WierszSladu:
        tabela = self._przepisy.tabela(klucz, self._dzien_albo(dzien))
        if kwota is not None:
            if kod is not None:
                raise ValueError(f"Wiersz tabeli {klucz} bierze kwotę albo kod, nie oba.")
            if kwota.jednostka != tabela.jednostka_progu:
                raise ValueError(f"Kwota {kwota.jednostka.name} nie pasuje do progu tabeli {klucz}.")
            wiersz = tabela.dla_kwoty(kwota.wartosc)
            skladniki: tuple[Kwota, ...] = (kwota,)
        elif kod is not None:
            wiersz = tabela.dla_kodu(kod)
            skladniki = ()
        else:
            raise ValueError(f"Wiersz tabeli {klucz} wymaga kwoty albo kodu.")
        baza = jako or f"{klucz}/{wiersz.kod}"
        granice: list[Kwota] = []
        for nazwa_granicy, granica in (("ponad", wiersz.ponad), ("do", wiersz.do)):
            if granica is None:
                continue
            if tabela.jednostka_progu is None:
                raise ValueError(f"Tabela {klucz} ma granicę wiersza, a nie ma jednostki progu.")
            granice.append(self._kwota(
                f"{baza}/{nazwa_granicy}", f"Granica {nazwa_granicy}", granica, tabela.jednostka_progu,
                wartosc_tekst(granica, tabela.jednostka_progu), (), tabela.podstawy,
            ))
        kolumny: list[Kwota] = []
        for wartosc in wiersz.wartosci:
            kolumna = wartosc.klucz.rpartition("/")[2]
            # Granice `ponad` i `do` są w wierszu, ale już wzięte wyżej jako granice; drugi zapis zderzyłby klucz.
            if kolumna in ("ponad", "do"):
                continue
            kolumny.append(self._kwota(
                f"{baza}/{kolumna}", wartosc.nazwa, wartosc.wartosc, wartosc.jednostka,
                f"z przepisu, obowiązuje od {_data(wartosc.okno.od)}", (), wartosc.podstawy,
            ))
        self._ustalenie(
            f"{baza}/wiersz", f"Wiersz tabeli {tabela.nazwa}", wiersz.kod, "Wiersz progu albo kodu.",
            tabela.podstawy, (*skladniki, *granice),
        )
        # Granice idą do kwot wiersza, żeby `wiersz.kwota("ponad")` je znalazł.
        # Klucze granic nie zderzają się z kolumnami, bo kolumny `ponad` i `do` są pominięte wyżej.
        return WierszSladu(kod=wiersz.kod, nazwa=wiersz.nazwa, kwoty=(*kolumny, *granice))

    def dni(self, klucz: str, nazwa: str, okres: Okres, przepisy: P = ()) -> Kwota:
        # Liczy oba końce okresu, bo odcinek 21.06 do 10.07 ma 20 dni.
        liczba = Decimal((okres.do - okres.od).days + 1)
        wzor = f"od {_data(okres.od)} do {_data(okres.do)}"
        return self._kwota(klucz, nazwa, liczba, Jednostka.DNI, wzor, (), przepisy)

    def przesun(self, klucz: str, nazwa: str, od: date, ile: Kwota, przepisy: P) -> date:
        wynik = _przesun(od, ile)
        self._ustalenie(klucz, nazwa, wynik, f"Przesunięcie o {_tekst(ile)}.", przepisy, (ile,))
        return wynik

    def koniec_roku(self, klucz: str, nazwa: str, od: date, przepisy: P) -> date:
        wynik = date(od.year, 12, 31)
        self._ustalenie(klucz, nazwa, wynik, "Ostatni dzień roku.", przepisy)
        return wynik

    def koniec_miesiaca(self, klucz: str, nazwa: str, od: date, przepisy: P) -> date:
        wynik = date(od.year, od.month, calendar.monthrange(od.year, od.month)[1])
        self._ustalenie(klucz, nazwa, wynik, "Ostatni dzień miesiąca.", przepisy)
        return wynik

    def poczatek_nastepnego_miesiaca(self, klucz: str, nazwa: str, od: date, przepisy: P) -> date:
        wynik = _dodaj_miesiace(date(od.year, od.month, 1), 1)
        self._ustalenie(klucz, nazwa, wynik, "Pierwszy dzień następnego miesiąca.", przepisy)
        return wynik

    def porownaj_dni(
        self, klucz: str, nazwa: str, lewy: date, relacja: Relacja, prawy: date, przepisy: P = (),
    ) -> bool:
        wynik = _porownaj(lewy, relacja, prawy)
        opis = f"{_data(lewy)} {_znak(relacja)} {_data(prawy)}"
        self._ustalenie(klucz, nazwa, wynik, opis, przepisy, dni=(lewy, prawy))
        return wynik

    def proporcja(
        self, klucz: str, nazwa: str, kwota: Kwota, czesc: Kwota, calosc: Kwota, przepisy: P = (),
    ) -> Kwota:
        # Mnożenie idzie przed dzieleniem: dzielenie najpierw dałoby 0,02 zł zamiast 0,03 zł po zaokrągleniu do groszy.
        _jednostka((czesc, calosc))
        wartosc = _dziel(kwota.wartosc * czesc.wartosc, calosc.wartosc)
        wzor = f"{_tekst(kwota)} × {_tekst(czesc)} ÷ {_tekst(calosc)}"
        return self._kwota(klucz, nazwa, wartosc, kwota.jednostka, wzor, (kwota, czesc, calosc), przepisy)

    def suma(
        self, klucz: str, nazwa: str, *kwoty: Kwota, przepisy: P = (), jednostka: Jednostka = Jednostka.ZL
    ) -> Kwota:
        # Bez składników suma to zero w jednostce z parametru, a ze składnikami jednostka składników.
        wartosc = sum((kwota.wartosc for kwota in kwoty), Decimal(0))
        wzor = _zlacz(" + ", kwoty) if kwoty else "brak składników"
        return self._kwota(klucz, nazwa, wartosc, _jednostka(kwoty) if kwoty else jednostka, wzor, kwoty, przepisy)

    def roznica(self, klucz: str, nazwa: str, odjemna: Kwota, *odjemniki: Kwota, przepisy: P = ()) -> Kwota:
        kwoty = (odjemna, *odjemniki)
        wartosc = odjemna.wartosc - sum((kwota.wartosc for kwota in odjemniki), Decimal(0))
        return self._kwota(klucz, nazwa, wartosc, _jednostka(kwoty), _zlacz(" − ", kwoty), kwoty, przepisy)

    def iloczyn(self, klucz: str, nazwa: str, pierwsza: Kwota, *mnozniki: Kwota, przepisy: P = ()) -> Kwota:
        _sprawdz_mnozniki(mnozniki)
        wartosc = pierwsza.wartosc
        for mnoznik in mnozniki:
            wartosc *= mnoznik.wartosc
        kwoty = (pierwsza, *mnozniki)
        return self._kwota(klucz, nazwa, wartosc, pierwsza.jednostka, _zlacz(" × ", kwoty), kwoty, przepisy)

    def iloraz(self, klucz: str, nazwa: str, dzielna: Kwota, dzielnik: Kwota, przepisy: P = ()) -> Kwota:
        if dzielna.jednostka == dzielnik.jednostka:
            jednostka = Jednostka.ULAMEK
        else:
            _sprawdz_mnozniki((dzielnik,))
            jednostka = dzielna.jednostka
        kwoty = (dzielna, dzielnik)
        wartosc = _dziel(dzielna.wartosc, dzielnik.wartosc)
        return self._kwota(klucz, nazwa, wartosc, jednostka, _zlacz(" ÷ ", kwoty), kwoty, przepisy)

    def mniejsza(self, klucz: str, nazwa: str, pierwsza: Kwota, *dalsze: Kwota, przepisy: P = ()) -> Kwota:
        kwoty = (pierwsza, *dalsze)
        wartosc = min(kwota.wartosc for kwota in kwoty)
        wzor = f"mniejsza z {_zlacz(', ', kwoty)}"
        return self._kwota(klucz, nazwa, wartosc, _jednostka(kwoty), wzor, kwoty, przepisy)

    def wieksza(self, klucz: str, nazwa: str, pierwsza: Kwota, *dalsze: Kwota, przepisy: P = ()) -> Kwota:
        kwoty = (pierwsza, *dalsze)
        wartosc = max(kwota.wartosc for kwota in kwoty)
        wzor = f"większa z {_zlacz(', ', kwoty)}"
        return self._kwota(klucz, nazwa, wartosc, _jednostka(kwoty), wzor, kwoty, przepisy)

    def przelicz(self, klucz: str, nazwa: str, kwota: Kwota, kurs: Kwota, przepisy: P = ()) -> Kwota:
        match (kwota.jednostka, kurs.jednostka):
            case (Jednostka.EUR, Jednostka.ZL_ZA_EUR) | (Jednostka.WALUTA, Jednostka.ZL_ZA_WALUTE):
                wartosc = kwota.wartosc * kurs.wartosc
            case _:
                raise ValueError(f"Kwoty {kwota.jednostka.name} nie przelicza się kursem {kurs.jednostka.name}.")
        return self._kwota(klucz, nazwa, wartosc, Jednostka.ZL, _zlacz(" × ", (kwota, kurs)), (kwota, kurs), przepisy)

    def na_euro(self, klucz: str, nazwa: str, kwota: Kwota, kurs: Kwota, przepisy: P = ()) -> Kwota:
        match (kwota.jednostka, kurs.jednostka):
            case (Jednostka.ZL, Jednostka.ZL_ZA_EUR) | (Jednostka.WALUTA, Jednostka.WALUTA_ZA_EUR):
                wartosc = _dziel(kwota.wartosc, kurs.wartosc)
            case _:
                raise ValueError(f"Kwoty {kwota.jednostka.name} nie zamienia się na euro kursem {kurs.jednostka.name}.")
        return self._kwota(klucz, nazwa, wartosc, Jednostka.EUR, _zlacz(" ÷ ", (kwota, kurs)), (kwota, kurs), przepisy)

    def zaokraglij(self, klucz: str, nazwa: str, kwota: Kwota, zaokraglenie: Zaokraglenie, przepisy: P) -> Kwota:
        wzor = f"zaokrąglenie {_opis_zaokraglenia(zaokraglenie)} z {_tekst(kwota)}"
        wartosc = zaokraglij_wartosc(kwota.wartosc, zaokraglenie)
        return self._kwota(klucz, nazwa, wartosc, kwota.jednostka, wzor, (kwota,), przepisy, zaokraglenie)

    def zero(
        self, klucz: str, nazwa: str, powod: str, przepisy: P,
        skladniki: tuple[Kwota, ...] = (), jednostka: Jednostka = Jednostka.ZL,
    ) -> Kwota:
        return self._kwota(klucz, nazwa, Decimal(0), jednostka, powod, skladniki, przepisy)

    def porownaj(self, klucz: str, nazwa: str, lewa: Kwota, relacja: Relacja, prawa: Kwota, przepisy: P = ()) -> bool:
        _jednostka((lewa, prawa))
        wynik = _porownaj(lewa.wartosc, relacja, prawa.wartosc)
        opis = f"{_tekst(lewa)} {_znak(relacja)} {_tekst(prawa)}"
        self._ustalenie(klucz, nazwa, wynik, opis, przepisy, (lewa, prawa))
        return wynik

    def ustal(
        self, klucz: str, nazwa: str, wartosc: date | bool | str, opis: str, przepisy: P,
        skladniki: tuple[Kwota, ...] = (),
    ) -> Ustalenie:
        return self._ustalenie(klucz, nazwa, wartosc, opis, przepisy, skladniki)

    def z_obliczenia(self, klucz: str, nazwa: str, obliczenie: Obliczenie, zrodlo: str) -> Kwota:
        kwota = obliczenie.kwota(zrodlo)
        return self._kwota(klucz, nazwa, kwota.wartosc, kwota.jednostka, f"z obliczenia {obliczenie.regula}", (kwota,), kwota.przepisy)

    def wynik(self, *kwoty: Kwota) -> Obliczenie:
        if not kwoty and not self._ustalenia:
            raise ValueError("Wynik bez kwot wymaga ustalenia w tym rachunku.")
        for kwota in kwoty:
            if not any(kwota is zapisana for zapisana in self._kwoty):
                raise ValueError(f"Wynik zwraca kwotę {kwota.klucz}, której nie policzono w tym rachunku.")
        return Obliczenie(
            regula=self._regula,
            dzien=self.dzien,
            kwoty=self.kwoty,
            ustalenia=self.ustalenia,
            wyniki=tuple(kwota.klucz for kwota in kwoty),
        )

    # Reguła zagnieżdżona liczy swój wybór na tym samym rachunku i przepisach. Dzień i cechy bierze z rachunku,
    # chyba że wołający poda inne. Ślad wewnętrznego liczenia wraca tylko w zwróconym Obliczeniu.
    def policz[D](
        self, wybor: Wybor[D], dane: D, *, na_dzien: date | None = None, cechy: Cechy | None = None
    ) -> Obliczenie:
        cechy_liczenia = self.cechy if cechy is None else cechy
        dzien_liczenia = self._dzien_albo(na_dzien)
        return self._policz(wybor, dane, cechy=cechy_liczenia, na_dzien=dzien_liczenia, przepisy=self._przepisy)

    def _dzien_albo(self, dzien: date | None) -> date:
        return self.dzien if dzien is None else dzien

    def _kwota(
        self, klucz: str, nazwa: str, wartosc: Decimal, jednostka: Jednostka, wzor: str,
        skladniki: tuple[Kwota, ...] = (), przepisy: P = (), zaokraglenie: Zaokraglenie | None = None,
    ) -> Kwota:
        self._zarejestruj(self._klucze_kwot, klucz)
        kwota = Kwota(klucz, nazwa, wartosc, jednostka, wzor, skladniki, przepisy, zaokraglenie)
        self._kwoty.append(kwota)
        return kwota

    def _ustalenie(
        self, klucz: str, nazwa: str, wartosc: date | bool | str, opis: str, przepisy: P,
        skladniki: tuple[Kwota, ...] = (), dni: tuple[date, ...] = (),
    ) -> Ustalenie:
        self._zarejestruj(self._klucze_ustalen, klucz)
        ustalenie = Ustalenie(klucz, nazwa, wartosc, opis, przepisy, skladniki, dni)
        self._ustalenia.append(ustalenie)
        return ustalenie

    def _zarejestruj(self, zajete: set[str], klucz: str) -> None:
        if klucz in zajete:
            raise ValueError(f"Klucz {klucz} powtarza się w rachunku {self._regula}. Drugi odczyt wymaga jako=.")
        zajete.add(klucz)


def _przesun(od: date, ile: Kwota) -> date:
    if ile.wartosc != ile.wartosc.to_integral_value():
        raise ValueError(f"Przesunięcie {ile.wartosc} nie jest liczbą całkowitą.")
    liczba = int(ile.wartosc)
    match ile.jednostka:
        case Jednostka.DNI: return od + timedelta(days=liczba)
        case Jednostka.MIESIACE: return _dodaj_miesiace(od, liczba)
        case Jednostka.LATA: return _dodaj_miesiace(od, 12 * liczba)
        case _: raise ValueError(f"Jednostka {ile.jednostka.name} nie przesuwa daty.")


def _dodaj_miesiace(od: date, miesiace: int) -> date:
    # Dzień ucina się do końca miesiąca, np. 31.01 plus miesiąc to 28.02 albo 29.02.
    rok, miesiac = divmod(od.year * 12 + (od.month - 1) + miesiace, 12)
    miesiac += 1
    return date(rok, miesiac, min(od.day, calendar.monthrange(rok, miesiac)[1]))


def _data(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w przykładach przepisów: 3.11.2026, 1.07.2027.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _tekst(kwota: Kwota) -> str:
    return wartosc_tekst(kwota.wartosc, kwota.jednostka)


def _zlacz(znak: str, kwoty: tuple[Kwota, ...]) -> str:
    return znak.join(_tekst(kwota) for kwota in kwoty)


def _jednostka(kwoty: tuple[Kwota, ...]) -> Jednostka:
    # Działania na złotych i euro nie łączą się bez kursu, więc jednostka musi być jedna.
    jednostka = kwoty[0].jednostka
    if any(kwota.jednostka != jednostka for kwota in kwoty):
        raise ValueError(f"Kwoty mają różne jednostki: {', '.join(k.jednostka.name for k in kwoty)}.")
    return jednostka


def _sprawdz_mnozniki(kwoty: tuple[Kwota, ...]) -> None:
    for kwota in kwoty:
        if kwota.jednostka not in _MNOZNIKI:
            raise ValueError(f"Jednostka {kwota.jednostka.name} nie jest mnożnikiem.")


def _dziel(licznik: Decimal, mianownik: Decimal) -> Decimal:
    if mianownik == 0:
        raise ValueError("Dzielenie przez zero to błąd programu.")
    return licznik / mianownik


def _porownaj[T: (Decimal, date)](lewa: T, relacja: Relacja, prawa: T) -> bool:
    match relacja:
        case Relacja.MNIEJSZE: return lewa < prawa
        case Relacja.NIE_WIEKSZE: return lewa <= prawa
        case Relacja.ROWNE: return lewa == prawa
        case Relacja.NIE_MNIEJSZE: return lewa >= prawa
        case Relacja.WIEKSZE: return lewa > prawa
        case _: assert_never(relacja)


def _znak(relacja: Relacja) -> str:
    match relacja:
        case Relacja.MNIEJSZE: return "<"
        case Relacja.NIE_WIEKSZE: return "≤"
        case Relacja.ROWNE: return "="
        case Relacja.NIE_MNIEJSZE: return "≥"
        case Relacja.WIEKSZE: return ">"
        case _: assert_never(relacja)


def _opis_zaokraglenia(zaokraglenie: Zaokraglenie) -> str:
    match zaokraglenie:
        case Zaokraglenie.ZLOTY_OD_50_GR: return "do pełnych złotych"
        case Zaokraglenie.GROSZ_OD_POLOWY: return "do groszy"
        case Zaokraglenie.GROSZ_W_GORE: return "do groszy w górę"
        case Zaokraglenie.GROSZ_W_DOL: return "do groszy w dół"
        case Zaokraglenie.PROCENT_W_GORE: return "do pełnego procenta w górę"
        case Zaokraglenie.DZIESIEC_GROSZY_W_DOL: return "do dziesięciu groszy w dół"
        case Zaokraglenie.TYSIAC_ZL_OD_POLOWY: return "do pełnych tysięcy złotych"
        case Zaokraglenie.SETNA_PROCENTA_OD_POLOWY: return "do 0,01 %"
        case Zaokraglenie.JEDNOSC_OD_POLOWY: return "do pełnej jednostki"
        case _: assert_never(zaokraglenie)
